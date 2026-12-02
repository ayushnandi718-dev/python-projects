#!/usr/bin/env python3
"""Hand Distance Volume - control Windows master volume by moving a hand.

How it works
------------
* MediaPipe Hands tracks a single hand from the webcam.
* The apparent width of the palm (index MCP to pinky MCP) estimates hand
  distance: a larger palm means the hand is closer and raises the volume.
  That value controls the Windows master volume through
  IAudioEndpointVolume.SetMasterVolumeLevelScalar.
* A pinky lock stops the volume jumping when your hand leaves the frame:
  adjustments only happen while your pinky is tucked in. Press L to toggle.
* Adaptive smoothing follows fast movements immediately while keeping small
  movements steady, and the on-screen bar re-syncs if the volume is changed
  with the keyboard or the tray.

Controls
--------
    Q / Esc   quit
    M         mute / unmute
    L         toggle pinky lock

Run `python pinch_volume.py --help` for tuning options.
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

try:
    import cv2
    import numpy as np
except ImportError as exc:  # pragma: no cover - friendly setup error
    sys.exit(
        f"Missing dependency: {exc}\n"
        "Install the project requirements first:\n"
        "    pip install -r requirements.txt"
    )

__version__ = "1.2.0"

# --------------------------------------------------------------------------- #
# Tunables (also exposed as command-line flags where useful)
# --------------------------------------------------------------------------- #
REFERENCE_WIDTH = 640.0     # hand-size thresholds are tuned for 640 px frames
HAND_FAR_PX = 70.0          # palm width at/below this maps to 0 %
HAND_NEAR_PX = 180.0        # palm width at/above this maps to 100 %
SMOOTHING = 0.35            # base 0..1; higher = snappier, lower = smoother
DEADBAND = 0.004            # ignore volume changes smaller than 0.4 %
FAST_MOVE_THRESHOLD = 0.12  # a jump this big gets a responsiveness boost
FAST_MOVE_BOOST = 0.35      # extra smoothing alpha for fast moves
TARGET_FPS = 30.0           # reference frame rate for time-normalised smoothing
PINKY_FOLD_RATIO = 0.92     # tip/pip distance ratio below this = folded
PINKY_OPEN_RATIO = 1.08     # ratio above this = extended (hysteresis band)
PINKY_DEBOUNCE_FRAMES = 2   # frames the pinky must stay folded/unfolded
SYNC_INTERVAL_FRAMES = 15   # how often to re-read mute / outside volume changes
IDLE_FRAMES_BEFORE_SYNC = 20
CAMERA_RETRY_DELAY = 0.4    # seconds between camera reconnects
MAX_CAMERA_RETRIES = 3

WINDOW_NAME = "Hand Distance Volume - Windows"

# UI colours (BGR)
COLOR_GREEN = (80, 230, 80)
COLOR_YELLOW = (80, 210, 255)
COLOR_RED = (80, 80, 255)
COLOR_GRAY = (150, 150, 150)
COLOR_WHITE = (240, 240, 240)
COLOR_MAGENTA = (255, 0, 255)
COLOR_BADGE = (48, 48, 48)
COLOR_MUTED_BADGE = (60, 45, 160)


# --------------------------------------------------------------------------- #
# Windows audio
# --------------------------------------------------------------------------- #
class WindowsVolume:
    """Thin wrapper around the Windows master volume endpoint (pycaw)."""

    def __init__(self) -> None:
        from ctypes import POINTER, cast

        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

        speakers = AudioUtilities.GetSpeakers()

        # pycaw 2025+ exposes the endpoint directly on AudioDevice; older
        # releases only expose the device, which has to be activated first.
        endpoint = getattr(speakers, "EndpointVolume", None)
        if endpoint is None:
            interface = speakers.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            endpoint = cast(interface, POINTER(IAudioEndpointVolume))
        if endpoint is None:
            raise RuntimeError("Windows did not return a master volume endpoint.")
        self._endpoint = endpoint

    @property
    def level(self) -> float:
        """Master volume as 0.0 - 1.0 (matches the Windows slider)."""
        return float(self._endpoint.GetMasterVolumeLevelScalar())

    @level.setter
    def level(self, value: float) -> None:
        value = float(min(1.0, max(0.0, value)))
        self._endpoint.SetMasterVolumeLevelScalar(value, None)

    @property
    def muted(self) -> bool:
        return bool(self._endpoint.GetMute())

    def set_muted(self, muted: bool) -> None:
        self._endpoint.SetMute(1 if muted else 0, None)


# --------------------------------------------------------------------------- #
# Gesture + smoothing helpers (pure functions, unit-tested)
# --------------------------------------------------------------------------- #
def hand_size_to_level(
    palm_width_px: float, frame_width: int, far_px: float, near_px: float
) -> float:
    """Map apparent palm width to volume: farther/smaller is quieter."""
    if frame_width <= 0 or near_px <= far_px:
        return 0.0
    scaled = palm_width_px * (REFERENCE_WIDTH / float(frame_width))
    return float(np.clip((scaled - far_px) / (near_px - far_px), 0.0, 1.0))


def pinky_is_folded(points: np.ndarray, previously_folded: bool) -> bool:
    """Return True when the pinky tip is tucked toward the palm.

    Uses the tip-to-wrist / PIP-to-wrist distance ratio, which is rotation
    independent (unlike a plain ``tip.y > pip.y`` check). Two different
    thresholds create a hysteresis band so a pinky resting near the boundary
    cannot flicker the lock on and off.
    """
    wrist = points[0]
    pip = points[18]
    tip = points[20]

    pip_distance = float(np.linalg.norm(pip - wrist))
    if pip_distance < 1e-6:
        return previously_folded

    ratio = float(np.linalg.norm(tip - wrist)) / pip_distance
    if ratio <= PINKY_FOLD_RATIO:
        return True
    if ratio >= PINKY_OPEN_RATIO:
        return False
    return previously_folded


def smooth_toward(current: float, target: float, alpha: float, dt: float) -> float:
    """Frame-rate independent exponential smoothing with a fast-move boost."""
    alpha = min(1.0, max(0.01, float(alpha)))
    dt = min(max(float(dt), 0.0), 0.25)
    if dt <= 0.0:
        return current

    alpha_dt = 1.0 - (1.0 - alpha) ** (dt * TARGET_FPS)
    if abs(target - current) > FAST_MOVE_THRESHOLD:
        alpha_dt = min(1.0, alpha_dt + FAST_MOVE_BOOST)
    return current + alpha_dt * (target - current)


def apply_volume(audio: WindowsVolume, state: "UiState") -> None:
    """Push the smoothed level to Windows, respecting the deadband."""
    if abs(state.smoothed - state.applied) < DEADBAND:
        return
    audio.level = state.smoothed
    state.applied = state.smoothed


# --------------------------------------------------------------------------- #
# UI
# --------------------------------------------------------------------------- #
@dataclass
class UiState:
    level: float = 0.0
    target: float = 0.0
    smoothed: float = 0.0
    applied: float = 0.0
    adjusting: bool = False
    hand_seen: bool = False
    lock_enabled: bool = True
    pinky_folded: bool = False
    pinky_raw_folded: bool = False
    folded_streak: int = 0
    muted: bool = False
    idle_frames: int = 0
    fps: float = 0.0


_GRADIENT_CACHE: Dict[Tuple[int, int], np.ndarray] = {}


def _volume_gradient(height: int, width: int) -> np.ndarray:
    """Cached vertical green gradient used to fill the volume bar."""
    height = max(height, 1)
    width = max(width, 1)
    key = (height, width)
    cached = _GRADIENT_CACHE.get(key)
    if cached is not None:
        return cached

    top = np.array([120, 255, 140], dtype=np.float64)     # BGR, bright mint
    bottom = np.array([55, 175, 65], dtype=np.float64)    # BGR, deep green
    t = np.linspace(0.0, 1.0, height)[:, None, None]
    column = top * (1.0 - t) + bottom * t
    gradient = np.repeat(column.astype(np.uint8), width, axis=1)
    _GRADIENT_CACHE[key] = gradient
    return gradient


def draw_text(
    frame: np.ndarray,
    text: str,
    position: Tuple[int, int],
    font_scale: float,
    color: Tuple[int, int, int],
    thickness: int = 1,
) -> Tuple[int, int]:
    """Draw text with a soft black shadow for readability on any background."""
    x, y = position
    scale = max(1, thickness // 2 + 1)
    cv2.putText(
        frame,
        text,
        (x + scale, y + scale),
        cv2.FONT_HERSHEY_SIMPLEX,
        font_scale,
        (0, 0, 0),
        thickness + 2,
        cv2.LINE_AA,
    )
    cv2.putText(
        frame,
        text,
        position,
        cv2.FONT_HERSHEY_SIMPLEX,
        font_scale,
        color,
        thickness,
        cv2.LINE_AA,
    )
    (text_w, text_h), _ = cv2.getTextSize(
        text, cv2.FONT_HERSHEY_SIMPLEX, font_scale, thickness
    )
    return text_w, text_h


def draw_badge(
    frame: np.ndarray,
    x: int,
    y: int,
    label: str,
    color: Tuple[int, int, int],
    font_scale: float,
    fill: Tuple[int, int, int] = COLOR_BADGE,
) -> int:
    """Draw a small pill badge and return the x position after it."""
    (text_w, text_h), _ = cv2.getTextSize(
        label, cv2.FONT_HERSHEY_SIMPLEX, font_scale, 1
    )
    pad_x = max(6, int(round(9 * font_scale / 0.5)))
    badge_h = text_h + max(8, int(round(14 * font_scale / 0.5)))
    badge_w = text_w + 2 * pad_x
    radius = badge_h // 2

    if badge_w > 2 * radius:
        cv2.rectangle(
            frame,
            (x + radius, y),
            (x + badge_w - radius, y + badge_h),
            fill,
            cv2.FILLED,
            cv2.LINE_AA,
        )
    cv2.circle(frame, (x + radius, y + radius), radius, fill, cv2.FILLED, cv2.LINE_AA)
    cv2.circle(
        frame,
        (x + badge_w - radius, y + radius),
        radius,
        fill,
        cv2.FILLED,
        cv2.LINE_AA,
    )

    baseline_y = y + (badge_h + text_h) // 2
    cv2.putText(
        frame,
        label,
        (x + pad_x, baseline_y),
        cv2.FONT_HERSHEY_SIMPLEX,
        font_scale,
        color,
        1,
        cv2.LINE_AA,
    )
    return x + badge_w + max(5, int(round(7 * font_scale / 0.5)))


def draw_hand_scale(
    frame: np.ndarray, index_mcp: np.ndarray, pinky_mcp: np.ndarray, active: bool
) -> None:
    p1 = (int(index_mcp[0]), int(index_mcp[1]))
    p2 = (int(pinky_mcp[0]), int(pinky_mcp[1]))
    line_color = COLOR_GREEN if active else COLOR_GRAY
    cv2.line(frame, p1, p2, line_color, 2, cv2.LINE_AA)
    cv2.circle(frame, p1, 7, COLOR_MAGENTA, cv2.FILLED, cv2.LINE_AA)
    cv2.circle(frame, p2, 7, COLOR_MAGENTA, cv2.FILLED, cv2.LINE_AA)


def draw_volume_bar(
    frame: np.ndarray,
    level: float,
    muted: bool,
    target: Optional[float] = None,
    show_target: bool = False,
) -> None:
    h, w = frame.shape[:2]
    x0, x1 = int(w * 0.065), int(w * 0.105)
    y0, y1 = int(h * 0.27), int(h * 0.75)
    thickness = max(2, w // 320)
    level = float(np.clip(level, 0.0, 1.0))

    # Track and "VOL" caption.
    cv2.rectangle(frame, (x0, y0), (x1, y1), COLOR_WHITE, thickness, cv2.LINE_AA)
    cv2.putText(
        frame,
        "VOL",
        (x0, y0 - max(5, int(h * 0.015))),
        cv2.FONT_HERSHEY_SIMPLEX,
        max(0.35, h / 1600.0),
        COLOR_GRAY,
        1,
        cv2.LINE_AA,
    )

    inner_x0, inner_x1 = x0 + thickness, x1 - thickness
    inner_y0, inner_y1 = y0 + thickness, y1 - thickness
    fill_top = int(round(inner_y1 - (inner_y1 - inner_y0) * level))

    if fill_top < inner_y1 and inner_x1 > inner_x0:
        if muted:
            cv2.rectangle(
                frame,
                (inner_x0, max(fill_top, inner_y0)),
                (inner_x1, inner_y1),
                COLOR_GRAY,
                cv2.FILLED,
                cv2.LINE_AA,
            )
        else:
            gradient = _volume_gradient(inner_y1 - inner_y0, inner_x1 - inner_x0)
            visible_top = max(fill_top, inner_y0)
            frame[visible_top:inner_y1, inner_x0:inner_x1] = gradient[
                visible_top - inner_y0 :, :
            ]

    # Small tick marks at 25 / 50 / 75 %.
    for pct in (25, 50, 75):
        tick_y = int(round(inner_y1 - (inner_y1 - inner_y0) * pct / 100.0))
        cv2.line(
            frame,
            (x1 + 4, tick_y),
            (x1 + 11, tick_y),
            COLOR_GRAY,
            1,
            cv2.LINE_AA,
        )

    # Show the requested level while the bar fill smoothly catches up.
    if show_target and target is not None and abs(target - level) > 0.015:
        target_y = int(
            round(inner_y1 - (inner_y1 - inner_y0) * float(np.clip(target, 0.0, 1.0)))
        )
        cv2.line(
            frame,
            (x0 - 5, target_y),
            (x1 + 5, target_y),
            COLOR_WHITE,
            1,
            cv2.LINE_AA,
        )

    font = max(0.62, h / 600.0)
    label = "MUTED" if muted else f"{int(round(level * 100))}%"
    color = COLOR_RED if muted else COLOR_GREEN
    (text_w, text_h), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, font, 2)
    text_x = x0 + ((x1 - x0) - text_w) // 2
    text_y = y1 + text_h + int(h * 0.03)
    draw_text(frame, label, (text_x, text_y), font, color, 2)


def draw_hud(frame: np.ndarray, state: UiState, camera_label: str) -> None:
    h, w = frame.shape[:2]
    header_h = int(h * 0.095)

    overlay = frame.copy()
    cv2.rectangle(overlay, (0, 0), (w, header_h), (12, 12, 12), cv2.FILLED)
    cv2.addWeighted(overlay, 0.72, frame, 0.28, 0, frame)

    font = max(0.42, h / 1100.0)
    (title_w, title_h), _ = cv2.getTextSize(
        "Hand Distance Volume", cv2.FONT_HERSHEY_SIMPLEX, font, 1
    )
    baseline_y = (header_h + title_h) // 2
    x = int(w * 0.022)
    cv2.putText(
        frame,
        "Hand Distance Volume",
        (x, baseline_y),
        cv2.FONT_HERSHEY_SIMPLEX,
        font,
        COLOR_WHITE,
        1,
        cv2.LINE_AA,
    )
    x += title_w + int(w * 0.022)

    badge_h = title_h + max(8, int(round(14 * font / 0.5)))
    badge_y = (header_h - badge_h) // 2

    lock_color = COLOR_GREEN if state.lock_enabled else COLOR_GRAY
    lock_label = "LOCK ON" if state.lock_enabled else "LOCK OFF"
    x = draw_badge(frame, x, badge_y, lock_label, lock_color, font)

    if state.adjusting:
        status, status_color = "ADJUSTING", COLOR_GREEN
    elif state.hand_seen:
        status, status_color = "TUCK PINKY", COLOR_YELLOW
    else:
        status, status_color = "NO HAND", COLOR_GRAY
    x = draw_badge(frame, x, badge_y, status, status_color, font)

    if state.muted:
        draw_badge(
            frame,
            x,
            badge_y,
            "MUTED",
            COLOR_WHITE,
            font,
            fill=COLOR_MUTED_BADGE,
        )

    footer_font = max(0.4, h / 1250.0)
    footer_y = h - int(h * 0.025)
    cv2.putText(
        frame,
        "Q quit   M mute   L lock",
        (int(w * 0.022), footer_y),
        cv2.FONT_HERSHEY_SIMPLEX,
        footer_font,
        COLOR_WHITE,
        1,
        cv2.LINE_AA,
    )

    right_text = camera_label
    if state.fps > 0:
        right_text = f"{camera_label}   {state.fps:4.0f} FPS"
    (right_w, _), _ = cv2.getTextSize(
        right_text, cv2.FONT_HERSHEY_SIMPLEX, footer_font, 1
    )
    cv2.putText(
        frame,
        right_text,
        (w - right_w - int(w * 0.022), footer_y),
        cv2.FONT_HERSHEY_SIMPLEX,
        footer_font,
        COLOR_GRAY,
        1,
        cv2.LINE_AA,
    )


# --------------------------------------------------------------------------- #
# Camera + argument handling
# --------------------------------------------------------------------------- #
def open_camera(
    preferred_index: int, quick: bool = False
) -> Tuple[Optional[cv2.VideoCapture], str]:
    """Try DirectShow, then Media Foundation, then the default backend.

    ``quick`` only probes the preferred index, which keeps automatic
    reconnects fast.
    """
    backends = [
        (getattr(cv2, "CAP_DSHOW", None), "DirectShow"),
        (getattr(cv2, "CAP_MSMF", None), "Media Foundation"),
        (None, "default backend"),
    ]
    if quick:
        indices = [preferred_index]
    else:
        indices = [preferred_index] + [
            i for i in range(3) if i != preferred_index
        ]

    for index in indices:
        for backend, backend_name in backends:
            cap = (
                cv2.VideoCapture(index, backend)
                if backend is not None
                else cv2.VideoCapture(index)
            )
            label = f"camera {index} ({backend_name})"
            if not cap.isOpened():
                cap.release()
                continue

            # Some backends open the device but fail the very first read.
            ok = False
            for _ in range(5):
                ok, _frame = cap.read()
                if ok:
                    break
            if not ok:
                cap.release()
                continue

            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            cap.set(cv2.CAP_PROP_FPS, 30)
            return cap, label

    return None, ""


def register_background_hotkeys() -> bool:
    """Register global Ctrl+Alt shortcuts used when the preview is hidden."""
    import ctypes

    user32 = ctypes.windll.user32
    modifiers = 0x0002 | 0x0001 | 0x4000  # CTRL | ALT | MOD_NOREPEAT
    shortcuts = ((1, ord("Q")), (2, ord("M")), (3, ord("L")))
    ok = True
    for hotkey_id, key in shortcuts:
        if not user32.RegisterHotKey(None, hotkey_id, modifiers, key):
            print(
                f"Could not register Ctrl+Alt+{chr(key)} (it may be in use).",
                file=sys.stderr,
                flush=True,
            )
            ok = False
    return ok


def poll_background_hotkeys() -> set:
    """Return IDs for pending global hotkeys without blocking the frame loop."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    message = wintypes.MSG()
    pressed = set()
    while user32.PeekMessageW(ctypes.byref(message), None, 0x0312, 0x0312, 0x0001):
        pressed.add(int(message.wParam))
    return pressed


def unregister_background_hotkeys() -> None:
    import ctypes

    for hotkey_id in (1, 2, 3):
        ctypes.windll.user32.UnregisterHotKey(None, hotkey_id)


def parse_args(argv: Optional[list] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Control Windows master volume by moving your hand nearer or farther from the camera."
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    parser.add_argument("--camera", type=int, default=0, help="camera index (default: 0)")
    parser.add_argument(
        "--far-px",
        type=float,
        default=HAND_FAR_PX,
        help="palm width mapped to 0%% volume (default: 70, at 640 px width)",
    )
    parser.add_argument(
        "--near-px",
        type=float,
        default=HAND_NEAR_PX,
        help="palm width mapped to 100%% volume (default: 180, at 640 px width)",
    )
    parser.add_argument(
        "--smoothing",
        type=float,
        default=SMOOTHING,
        help="base smoothing 0.05 - 1.0; higher is snappier (default: 0.35)",
    )
    parser.add_argument(
        "--no-lock",
        action="store_true",
        help="adjust volume even when the pinky is extended",
    )
    parser.add_argument(
        "--no-mirror",
        action="store_true",
        help="show the raw camera image instead of a mirror",
    )
    parser.add_argument(
        "--background",
        action="store_true",
        help="hide the preview and control volume while using other apps",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="debug audio + MediaPipe setup, then exit",
    )
    args = parser.parse_args(argv)

    if args.near_px <= args.far_px:
        parser.error("--near-px must be greater than --far-px")
    if not 0.05 <= args.smoothing <= 1.0:
        parser.error("--smoothing must be between 0.05 and 1.0")
    return args


# --------------------------------------------------------------------------- #
# Main loop
# --------------------------------------------------------------------------- #
def main(argv: Optional[list] = None) -> int:
    args = parse_args(argv)

    # 1. Windows audio endpoint.
    try:
        audio = WindowsVolume()
    except ImportError as exc:
        print(
            f"Windows audio library is missing: {exc}\n"
            "Install the requirements:\n"
            "    pip install -r requirements.txt",
            file=sys.stderr,
        )
        return 1
    except Exception as exc:  # noqa: BLE001 - show a useful setup message
        print(
            f"Could not open the Windows master volume endpoint: {exc}\n"
            "Try: pip install --upgrade pycaw comtypes",
            file=sys.stderr,
        )
        return 1

    if args.check:
        print(f"Master volume: {audio.level * 100:.0f}%   muted: {audio.muted}")
        try:
            import mediapipe as mp

            has_solutions = hasattr(mp, "solutions")
            print(
                f"MediaPipe: {getattr(mp, '__version__', 'unknown')}   "
                f"legacy solutions API: {'yes' if has_solutions else 'NO'}"
            )
            if not has_solutions:
                print('Fix with: pip install "mediapipe==0.10.21"')
        except ImportError:
            print("MediaPipe: NOT INSTALLED (pip install -r requirements.txt)")
        return 0

    # 2. MediaPipe.
    try:
        import mediapipe as mp
    except ImportError:
        print(
            "MediaPipe is not installed. Install the requirements:\n"
            "    pip install -r requirements.txt",
            file=sys.stderr,
        )
        return 1

    try:
        mp_hands = mp.solutions.hands
        mp_draw = mp.solutions.drawing_utils
    except AttributeError:
        print(
            "This MediaPipe build does not include the legacy 'solutions' API.\n"
            'Pin a version that does:  pip install "mediapipe==0.10.21"',
            file=sys.stderr,
        )
        return 1

    hands = mp_hands.Hands(
        static_image_mode=False,
        max_num_hands=1,
        model_complexity=0,  # lite model = lower latency
        min_detection_confidence=0.7,
        min_tracking_confidence=0.7,
    )
    try:
        landmark_spec = mp_draw.DrawingSpec(
            color=(0, 200, 255), thickness=1, circle_radius=2
        )
        connection_spec = mp_draw.DrawingSpec(
            color=(0, 130, 200), thickness=1, circle_radius=1
        )
    except AttributeError:
        landmark_spec = connection_spec = None

    # 3. Webcam.
    cap, camera_label = open_camera(args.camera)
    if cap is None:
        hands.close()
        print(
            "Could not open a webcam.\n"
            "Check that no other app is using it and that camera access is enabled in\n"
            "Windows Settings > Privacy & security > Camera. You can also try\n"
            "    python pinch_volume.py --camera 1",
            file=sys.stderr,
        )
        return 1

    state = UiState(
        level=audio.level,
        target=audio.level,
        smoothed=audio.level,
        applied=audio.level,
        muted=audio.muted,
        lock_enabled=not args.no_lock,
    )

    print(f"Hand Distance Volume {__version__}", flush=True)
    print(
        f"Master volume: {state.applied * 100:.0f}%   "
        f"{'muted' if state.muted else 'unmuted'}",
        flush=True,
    )
    print(f"Using {camera_label}.", flush=True)
    if args.background:
        print(
            "Background mode: Ctrl+Alt+Q quit | Ctrl+Alt+M mute | "
            "Ctrl+Alt+L pinky lock | Ctrl+C quit",
            flush=True,
        )
        register_background_hotkeys()
    else:
        print("Controls: Q/Esc quit | M mute | L pinky lock", flush=True)

    last_time = time.perf_counter()
    frame_count = 0
    failed_reads = 0

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                failed_reads += 1
                if failed_reads <= MAX_CAMERA_RETRIES:
                    print(
                        f"Camera read failed; reconnecting "
                        f"({failed_reads}/{MAX_CAMERA_RETRIES})...",
                        flush=True,
                    )
                    cap.release()
                    time.sleep(CAMERA_RETRY_DELAY)
                    cap, new_label = open_camera(args.camera, quick=True)
                    if cap is not None:
                        camera_label = new_label
                        state.hand_seen = False
                        state.adjusting = False
                        last_time = time.perf_counter()
                        continue
                print("Camera lost; stopping.", file=sys.stderr)
                break
            failed_reads = 0
            frame_count += 1

            now = time.perf_counter()
            dt = max(now - last_time, 1e-6)
            last_time = now
            instant_fps = 1.0 / dt
            state.fps = (
                instant_fps
                if state.fps == 0.0
                else state.fps * 0.9 + instant_fps * 0.1
            )

            if not args.no_mirror:
                frame = cv2.flip(frame, 1)
            h, w = frame.shape[:2]

            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            rgb.flags.writeable = False
            results = hands.process(rgb)

            state.hand_seen = bool(results.multi_hand_landmarks)
            state.adjusting = False

            if results.multi_hand_landmarks:
                hand_landmarks = results.multi_hand_landmarks[0]

                if landmark_spec is not None and not args.background:
                    try:
                        mp_draw.draw_landmarks(
                            frame,
                            hand_landmarks,
                            mp_hands.HAND_CONNECTIONS,
                            landmark_spec,
                            connection_spec,
                        )
                    except AttributeError:
                        pass

                points = np.array(
                    [(lm.x * w, lm.y * h) for lm in hand_landmarks.landmark],
                    dtype=np.float64,
                )
                index_mcp, pinky_mcp = points[5], points[17]

                # Pinky lock: hysteresis + a short debounce so tracking noise
                # cannot flicker it between frames.
                folded = pinky_is_folded(points, state.pinky_raw_folded)
                state.pinky_raw_folded = folded
                if folded:
                    state.folded_streak = min(
                        state.folded_streak + 1, PINKY_DEBOUNCE_FRAMES
                    )
                else:
                    state.folded_streak = max(
                        state.folded_streak - 1, -PINKY_DEBOUNCE_FRAMES
                    )
                state.pinky_folded = state.folded_streak >= PINKY_DEBOUNCE_FRAMES

                palm_width = float(np.linalg.norm(index_mcp - pinky_mcp))
                target = hand_size_to_level(
                    palm_width, w, args.far_px, args.near_px
                )
                state.level = target
                state.target = target

                can_adjust = (not state.lock_enabled) or state.pinky_folded
                if can_adjust:
                    state.smoothed = smooth_toward(
                        state.smoothed, target, args.smoothing, dt
                    )
                    apply_volume(audio, state)
                    state.adjusting = True
                    state.idle_frames = 0
                else:
                    state.idle_frames += 1

                if not args.background:
                    draw_hand_scale(frame, index_mcp, pinky_mcp, state.adjusting)
            else:
                # Hand gone: hold the last volume and require a fresh pinky
                # debounce when it comes back.
                state.folded_streak = 0
                state.pinky_folded = False
                state.pinky_raw_folded = False
                state.idle_frames += 1

            # Keep the UI honest if the volume/mute is changed outside the app.
            if frame_count % SYNC_INTERVAL_FRAMES == 0:
                try:
                    state.muted = audio.muted
                    if state.idle_frames >= IDLE_FRAMES_BEFORE_SYNC:
                        actual = audio.level
                        if abs(actual - state.applied) > 0.005:
                            state.applied = actual
                            state.smoothed = actual
                            state.target = actual
                            state.level = actual
                except Exception:  # noqa: BLE001 - never kill the loop over a COM hiccup
                    pass

            if args.background:
                pressed = poll_background_hotkeys()
                if 1 in pressed:
                    break
                if 2 in pressed:
                    state.muted = not state.muted
                    audio.set_muted(state.muted)
                if 3 in pressed:
                    state.lock_enabled = not state.lock_enabled
                    state.folded_streak = 0
                    state.pinky_folded = False
                    state.pinky_raw_folded = False
            else:
                draw_volume_bar(
                    frame,
                    state.applied,
                    state.muted,
                    target=state.target,
                    show_target=state.adjusting,
                )
                draw_hud(frame, state, camera_label)

                cv2.imshow(WINDOW_NAME, frame)
                key = cv2.waitKey(1) & 0xFF
                if key in (27, ord("q"), ord("Q")):
                    break
                if key in (ord("m"), ord("M")):
                    state.muted = not state.muted
                    audio.set_muted(state.muted)
                if key in (ord("l"), ord("L")):
                    state.lock_enabled = not state.lock_enabled
                    state.folded_streak = 0
                    state.pinky_folded = False
                    state.pinky_raw_folded = False

                # Also exit if the user closes the window with the X button.
                try:
                    if cv2.getWindowProperty(WINDOW_NAME, cv2.WND_PROP_VISIBLE) < 1:
                        break
                except cv2.error:
                    break
    except KeyboardInterrupt:
        pass
    finally:
        cap.release()
        hands.close()
        cv2.destroyAllWindows()
        if args.background:
            unregister_background_hotkeys()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
