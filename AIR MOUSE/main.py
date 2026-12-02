"""AIR MOUSE — steer the real cursor with your hand.

Hold up your index finger to move the Windows cursor, pinch thumb + index to
click (hold the pinch to drag), pinch thumb + middle for a right click, and
scroll with two fingers. A fist instantly stops control.

Everything is processed locally. The app starts disarmed.
"""

from __future__ import annotations

import ctypes
import math
import queue
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import mediapipe as mp
import numpy as np
import tkinter as tk
from PIL import Image, ImageTk

# ---------------------------------------------------------------- config ---

APP_DIR = Path(__file__).resolve().parent

PREVIEW_W, PREVIEW_H = 360, 270

BG = "#0b0e17"
CARD = "#141a29"
CARD_ALT = "#1b2337"
BORDER = "#28324d"
TEXT = "#f4f6ff"
MUTED = "#98a2c0"
ACCENT = "#7c9cff"
GREEN = "#1f9d6b"
RED = "#c2455a"
AMBER = "#f2a41c"

HOTKEY_TEXT = "Ctrl+Shift+M"

GESTURE_INFO: Dict[str, Tuple[str, str, str]] = {
    # gesture: (emoji, title, hint)
    "move": ("☝️", "Moving", "Point to steer the cursor"),
    "left": ("🤏", "Left pinch", "Release to click · hold to drag"),
    "right": ("🤏", "Right pinch", "Thumb + middle finger"),
    "scroll": ("✌️", "Scrolling", "Move your hand up or down"),
    "stop": ("✊", "Fist", "Control stopped"),
    "palm": ("🖐️", "Open hand", "No action while open"),
    "idle": ("🤚", "Tracking", "Hold one clear gesture"),
    "none": ("👀", "No hand", "Raise a hand into the camera"),
}

MOUSE_LEFT_DOWN = 0x0002
MOUSE_LEFT_UP = 0x0004
MOUSE_RIGHT_DOWN = 0x0008
MOUSE_RIGHT_UP = 0x0010
MOUSE_WHEEL = 0x0800

user32 = ctypes.windll.user32
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL


# ------------------------------------------------------------ pure logic ---


@dataclass
class Pose:
    gesture: str = "none"
    tip: Optional[Tuple[float, float]] = None


def _xy(point) -> Tuple[float, float]:
    if hasattr(point, "x"):
        return float(point.x), float(point.y)
    return float(point[0]), float(point[1])


def _dist(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def analyze_hand(landmarks) -> Pose:
    """Turn 21 hand landmarks into a mouse gesture and fingertip position."""
    if landmarks is None or len(landmarks) < 21:
        return Pose()

    wrist = _xy(landmarks[0])
    palm = _xy(landmarks[9])
    scale = max(_dist(wrist, palm), 1e-6)

    def extended(tip: int, joint: int) -> bool:
        return (_dist(_xy(landmarks[tip]), wrist)
                > _dist(_xy(landmarks[joint]), wrist) + scale * 0.08)

    index = extended(8, 6)
    middle = extended(12, 10)
    ring = extended(16, 14)
    pinky = extended(20, 18)

    tip = _xy(landmarks[8])
    thumb = _xy(landmarks[4])
    pinch_index = _dist(thumb, tip) < scale * 0.42
    pinch_middle = _dist(thumb, _xy(landmarks[12])) < scale * 0.42

    if not (index or middle or ring or pinky):
        gesture = "stop"
    elif pinch_index:
        gesture = "left"
    elif pinch_middle:
        gesture = "right"
    elif index and middle and not ring and not pinky:
        gesture = "scroll"
    elif index and not middle and not ring and not pinky:
        gesture = "move"
    elif index and middle and ring and pinky:
        gesture = "palm"
    else:
        gesture = "idle"

    return Pose(gesture, tip)


def map_to_screen(nx: float, ny: float, width: int, height: int,
                  margin: float) -> Tuple[float, float]:
    """Map the normalized fingertip from an active camera zone to the screen."""
    span = max(0.05, 1.0 - 2.0 * margin)
    fx = (min(max(nx, margin), 1.0 - margin) - margin) / span
    fy = (min(max(ny, margin), 1.0 - margin) - margin) / span
    return fx * (width - 1), fy * (height - 1)


class ClickController:
    """Turns a held pinch into click / drag events with no double clicks."""

    def __init__(self, hold: float = 0.42, right_cooldown: float = 0.7) -> None:
        self.hold = hold
        self.right_cooldown = right_cooldown
        self.pinch_since: Optional[float] = None
        self.dragging = False
        self.right_active = False
        self.last_right = -1e9

    def update(self, gesture: str, now: float) -> List[str]:
        events: List[str] = []
        if gesture == "left":
            if self.pinch_since is None:
                self.pinch_since = now
            elif not self.dragging and now - self.pinch_since >= self.hold:
                self.dragging = True
                events.append("down")
        else:
            if self.pinch_since is not None:
                if self.dragging:
                    self.dragging = False
                    events.append("up")
                elif now - self.pinch_since < self.hold:
                    events.append("click")
                self.pinch_since = None

        if gesture == "right":
            if not self.right_active and now - self.last_right >= self.right_cooldown:
                self.right_active = True
                self.last_right = now
                events.append("right")
        else:
            self.right_active = False
        return events

    def reset(self) -> List[str]:
        events = ["up"] if self.dragging else []
        self.dragging = False
        self.pinch_since = None
        self.right_active = False
        return events


class ScrollAccumulator:
    """Converts small hand movements into mouse wheel notches."""

    def __init__(self, step: float = 0.030) -> None:
        self.step = step
        self.accum = 0.0
        self.last: Optional[float] = None

    def reset(self) -> None:
        self.last = None
        self.accum = 0.0

    def feed(self, y: float) -> int:
        if self.last is None:
            self.last = y
            return 0
        self.accum += self.last - y  # hand up => positive => scroll up
        self.last = y
        notches = int(self.accum / self.step)
        if notches:
            self.accum -= notches * self.step
        return notches


class HotkeyThread(threading.Thread):
    """Global Ctrl+Shift+M toggle, independent of window focus."""

    MOD_CONTROL = 0x0002
    MOD_SHIFT = 0x0004
    VK_M = 0x4D
    WM_HOTKEY = 0x0312
    WM_QUIT = 0x0012

    def __init__(self, events: "queue.Queue") -> None:
        super().__init__(daemon=True)
        self.events = events
        self.thread_id: Optional[int] = None
        self.ready = threading.Event()

    def run(self) -> None:
        self.thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        if not user32.RegisterHotKey(None, 1, self.MOD_CONTROL | self.MOD_SHIFT,
                                     self.VK_M):
            self.events.put("hotkey_unavailable")
            self.ready.set()
            return
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # create the queue
        self.ready.set()
        while True:
            result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if result in (0, -1):
                break
            if msg.message == self.WM_HOTKEY:
                self.events.put("toggle")
        user32.UnregisterHotKey(None, 1)

    def stop(self) -> None:
        self.ready.wait(timeout=0.5)
        if self.thread_id:
            user32.PostThreadMessageW(self.thread_id, self.WM_QUIT, 0, 0)


# --------------------------------------------------------------- camera ---


class CameraWorker(threading.Thread):
    def __init__(self, output: "queue.Queue", stop_event: threading.Event) -> None:
        super().__init__(daemon=True)
        self.output = output
        self.stop_event = stop_event
        self.error: Optional[str] = None

    def _open_camera(self) -> Optional[cv2.VideoCapture]:
        for backend in (getattr(cv2, "CAP_DSHOW", 0), None):
            cam = cv2.VideoCapture(0) if backend is None else cv2.VideoCapture(0, backend)
            if cam.isOpened():
                cam.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                cam.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                cam.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                return cam
            cam.release()
        return None

    def run(self) -> None:
        camera = self._open_camera()
        if camera is None:
            self.error = "No camera found. Close other camera apps and try again."
            self._publish(None, Pose(), 0.0)
            return

        hands_module = mp.solutions.hands
        hands = hands_module.Hands(
            static_image_mode=False,
            max_num_hands=1,
            model_complexity=0,
            min_detection_confidence=0.6,
            min_tracking_confidence=0.5,
        )
        styles = mp.solutions.drawing_styles
        frames = 0
        started = time.monotonic()
        fps = 0.0

        try:
            while not self.stop_event.is_set():
                ok, frame = camera.read()
                if not ok:
                    time.sleep(0.04)
                    continue

                frame = cv2.flip(frame, 1)
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                result = hands.process(rgb)

                pose = Pose()
                if result.multi_hand_landmarks:
                    hand = result.multi_hand_landmarks[0]
                    pose = analyze_hand(hand.landmark)
                    mp.solutions.drawing_utils.draw_landmarks(
                        frame, hand, hands_module.HAND_CONNECTIONS,
                        styles.get_default_hand_landmarks_style(),
                        styles.get_default_hand_connections_style(),
                    )
                    if pose.tip:
                        tip = (int(pose.tip[0] * frame.shape[1]),
                               int(pose.tip[1] * frame.shape[0]))
                        color = (255, 150, 190) if pose.gesture in (
                            "left", "right") else (255, 190, 130)
                        cv2.circle(frame, tip, 11, color, 2)
                        cv2.circle(frame, tip, 3, color, -1)
                    if pose.gesture in ("left", "right") and pose.tip:
                        thumb = hand.landmark[4]
                        p1 = (int(thumb.x * frame.shape[1]),
                              int(thumb.y * frame.shape[0]))
                        p2 = (int(pose.tip[0] * frame.shape[1]),
                              int(pose.tip[1] * frame.shape[0]))
                        cv2.line(frame, p1, p2, (120, 220, 160), 2)

                frames += 1
                elapsed = time.monotonic() - started
                if elapsed >= 0.5:
                    fps = frames / elapsed
                    frames, started = 0, time.monotonic()

                preview = cv2.cvtColor(
                    cv2.resize(frame, (PREVIEW_W, PREVIEW_H),
                               interpolation=cv2.INTER_AREA),
                    cv2.COLOR_BGR2RGB,
                )
                self._publish(preview, pose, fps)
        except Exception as exc:
            self.error = f"Camera stopped: {exc}"
            self._publish(None, Pose(), 0.0)
        finally:
            hands.close()
            camera.release()

    def _publish(self, frame, pose: Pose, fps: float) -> None:
        try:
            self.output.put_nowait((frame, pose, fps))
        except queue.Full:
            try:
                self.output.get_nowait()
            except queue.Empty:
                pass
            try:
                self.output.put_nowait((frame, pose, fps))
            except queue.Full:
                pass


# ------------------------------------------------------------------- UI ---


class AirMouseApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("AIR MOUSE · Hand cursor")
        self.root.configure(bg=BG)
        width, height = 1000, 600
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2 - 10)
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.minsize(940, 560)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        self.screen_w = screen_w
        self.screen_h = screen_h

        self.armed = False
        self.pose = Pose()
        self.last_gesture = ""
        self.cursor: Optional[Tuple[float, float]] = None
        self.controller = ClickController()
        self.scroll = ScrollAccumulator()
        self.frames: "queue.Queue" = queue.Queue(maxsize=3)
        self.hotkey_events: "queue.Queue" = queue.Queue()
        self.stop_event = threading.Event()
        self.worker: Optional[CameraWorker] = None
        self.hotkey: Optional[HotkeyThread] = None
        self.preview_photo: Optional[ImageTk.PhotoImage] = None
        self.closed = False
        self.toast_timer: Optional[str] = None
        self.fps = 0.0

        self._build_ui()
        self._bind_keys()
        self._start_workers()
        self.root.after(16, self._tick)

    # -- layout ------------------------------------------------------------

    def _build_ui(self) -> None:
        header = tk.Frame(self.root, bg=BG)
        header.pack(fill="x", padx=24, pady=(14, 8))
        tk.Label(header, text="✦  AIR MOUSE", bg=BG, fg=ACCENT,
                 font=("Segoe UI Semibold", 10)).pack(anchor="w")
        tk.Label(header, text="Your hand is the mouse", bg=BG, fg=TEXT,
                 font=("Segoe UI Semibold", 21)).pack(anchor="w")
        tk.Label(header,
                 text="Local tracking · starts disarmed · fist stops instantly",
                 bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w")

        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True, padx=24)

        left = tk.Frame(body, bg=BG, width=388)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)

        camera_card = self._card(left)
        camera_card.pack(fill="x")
        top = tk.Frame(camera_card, bg=CARD)
        top.pack(fill="x", padx=14, pady=(11, 7))
        tk.Label(top, text="CAMERA", bg=CARD, fg=MUTED,
                 font=("Segoe UI Semibold", 8)).pack(side="left")
        self.fps_label = tk.Label(top, text="", bg=CARD, fg=MUTED,
                                  font=("Segoe UI", 8))
        self.fps_label.pack(side="right")

        holder = tk.Frame(camera_card, bg="#070a12", width=PREVIEW_W,
                          height=PREVIEW_H)
        holder.pack(padx=14, pady=(0, 13))
        holder.pack_propagate(False)
        self.video = tk.Label(holder, bg="#070a12", fg=MUTED,
                              text="Opening camera…", font=("Segoe UI", 10))
        self.video.pack(fill="both", expand=True)

        current = self._card(left)
        current.pack(fill="both", expand=True, pady=(10, 0))
        tk.Label(current, text="CURRENT GESTURE", bg=CARD, fg=MUTED,
                 font=("Segoe UI Semibold", 8)).pack(anchor="w", padx=16,
                                                     pady=(11, 2))
        self.gesture_emoji = tk.Label(current, text="👀", bg=CARD, fg=TEXT,
                                      font=("Segoe UI Emoji", 30))
        self.gesture_emoji.pack(anchor="w", padx=16)
        self.gesture_title = tk.Label(current, text="No hand", bg=CARD,
                                      fg=TEXT, font=("Segoe UI Semibold", 17))
        self.gesture_title.pack(anchor="w", padx=16)
        self.gesture_hint = tk.Label(current, text="Raise a hand into the camera",
                                     bg=CARD, fg=MUTED, justify="left",
                                     wraplength=330, font=("Segoe UI", 9))
        self.gesture_hint.pack(anchor="w", padx=16, pady=(2, 10))

        side = tk.Frame(body, bg=BG)
        side.pack(side="left", fill="both", expand=True, padx=(12, 0))

        status = self._card(side)
        status.pack(fill="x")
        self.state_label = tk.Label(status, text="● PAUSED", bg=CARD, fg=AMBER,
                                    font=("Segoe UI Semibold", 18))
        self.state_label.pack(anchor="w", padx=18, pady=(14, 0))
        self.state_hint = tk.Label(
            status, text="Enable control when your hand is ready",
            bg=CARD, fg=MUTED, font=("Segoe UI", 9),
        )
        self.state_hint.pack(anchor="w", padx=18, pady=(1, 10))
        self.arm_button = tk.Button(
            status, text="ENABLE CONTROL", relief="flat", bd=0,
            bg=GREEN, fg="#ffffff", activebackground="#27b37c",
            activeforeground="#ffffff", cursor="hand2",
            font=("Segoe UI Semibold", 11), pady=7,
            command=self.toggle_control,
        )
        self.arm_button.pack(fill="x", padx=18, pady=(0, 8))
        self.hotkey_label = tk.Label(
            status, text=f"or press {HOTKEY_TEXT}", bg=CARD, fg=MUTED,
            font=("Segoe UI", 8),
        )
        self.hotkey_label.pack(pady=(0, 12))

        guide = self._card(side)
        guide.pack(fill="both", expand=True, pady=(10, 0))
        tk.Label(guide, text="GESTURES", bg=CARD, fg=MUTED,
                 font=("Segoe UI Semibold", 8)).pack(anchor="w", padx=18,
                                                     pady=(11, 6))
        rows = [
            ("☝️", "Move", "index finger"),
            ("🤏", "Left click", "thumb + index pinch"),
            ("🤏", "Drag", "hold the pinch"),
            ("🤏", "Right click", "thumb + middle pinch"),
            ("✌️", "Scroll", "two fingers, move up/down"),
            ("✊", "Stop", "fist — instantly pauses"),
        ]
        for emoji, title, detail in rows:
            row = tk.Frame(guide, bg=CARD)
            row.pack(fill="x", padx=18, pady=2)
            tk.Label(row, text=emoji, bg=CARD, fg=TEXT,
                     font=("Segoe UI Emoji", 10)).pack(side="left")
            tk.Label(row, text=title, width=11, anchor="w", bg=CARD, fg=TEXT,
                     font=("Segoe UI Semibold", 9)).pack(side="left", padx=(8, 0))
            tk.Label(row, text=detail, bg=CARD, fg=MUTED,
                     font=("Segoe UI", 8)).pack(side="left")

        tuning = tk.Frame(guide, bg=CARD)
        tuning.pack(fill="x", padx=18, pady=(8, 12))
        tk.Frame(tuning, bg=BORDER, height=1).pack(fill="x", pady=(0, 8))
        self.sensitivity = tk.Scale(
            tuning, from_=1, to=10, orient="horizontal", label="Sensitivity",
            bg=CARD, fg=MUTED, troughcolor=CARD_ALT, highlightthickness=0,
            bd=0, sliderrelief="flat", activebackground=ACCENT,
            font=("Segoe UI", 8), length=180,
        )
        self.sensitivity.set(6)
        self.sensitivity.pack(side="left", expand=True, fill="x", padx=(0, 14))
        self.smoothness = tk.Scale(
            tuning, from_=10, to=60, orient="horizontal", label="Smoothing",
            bg=CARD, fg=MUTED, troughcolor=CARD_ALT, highlightthickness=0,
            bd=0, sliderrelief="flat", activebackground=ACCENT,
            font=("Segoe UI", 8), length=180,
        )
        self.smoothness.set(38)
        self.smoothness.pack(side="left", expand=True, fill="x")

        footer = tk.Frame(self.root, bg=BG)
        footer.pack(fill="x", padx=26, pady=(6, 9))
        tk.Label(
            footer,
            text=("Move index finger to steer · pinch to click · hold pinch to drag · "
                  f"{HOTKEY_TEXT} pause · Esc close"),
            bg=BG, fg=MUTED, font=("Segoe UI", 8),
        ).pack(side="left")
        self.toast = tk.Label(footer, text="", bg=BG, fg=AMBER,
                              font=("Segoe UI", 8))
        self.toast.pack(side="right")

    def _card(self, parent) -> tk.Frame:
        return tk.Frame(parent, bg=CARD, highlightthickness=1,
                        highlightbackground=BORDER)

    # -- setup -------------------------------------------------------------

    def _bind_keys(self) -> None:
        self.root.bind("<Escape>", lambda _e: self.close())
        self.root.bind("<space>", lambda _e: self.toggle_control())

    def _start_workers(self) -> None:
        self.worker = CameraWorker(self.frames, self.stop_event)
        self.worker.start()
        self.hotkey = HotkeyThread(self.hotkey_events)
        self.hotkey.start()

    # -- control state -----------------------------------------------------

    def toggle_control(self) -> None:
        self.set_armed(not self.armed)

    def set_armed(self, armed: bool) -> None:
        if armed == self.armed:
            return
        self.armed = armed
        if not armed:
            for event in self.controller.reset():
                self._send_mouse(event)
            self.scroll.reset()
            self.cursor = None
            self.state_label.configure(text="● PAUSED", fg=AMBER)
            self.state_hint.configure(text="Enable control when your hand is ready")
            self.arm_button.configure(text="ENABLE CONTROL", bg=GREEN,
                                      activebackground="#27b37c")
        else:
            self.cursor = None
            self.scroll.reset()
            self.controller.reset()
            self.state_label.configure(text="● ACTIVE", fg="#5ee0b0")
            self.state_hint.configure(text="Fist stops instantly · cursor is live")
            self.arm_button.configure(text="PAUSE CONTROL", bg=RED,
                                      activebackground="#d8576d")

    # -- main loop ---------------------------------------------------------

    def _tick(self) -> None:
        if self.closed:
            return

        try:
            while True:
                event = self.hotkey_events.get_nowait()
                if event == "toggle":
                    self.toggle_control()
                elif event == "hotkey_unavailable":
                    self._say(f"{HOTKEY_TEXT} is taken — use the button")
        except queue.Empty:
            pass

        latest = None
        try:
            while True:
                latest = self.frames.get_nowait()
        except queue.Empty:
            pass

        if latest is not None:
            frame, pose, fps = latest
            self.fps = fps
            self.fps_label.configure(text=f"{fps:.0f} fps" if fps else "")
            if frame is not None:
                self.preview_photo = ImageTk.PhotoImage(
                    Image.fromarray(frame))
                self.video.configure(image=self.preview_photo, text="")
            elif self.worker is not None and self.worker.error:
                self.video.configure(text=self.worker.error, image="")

            self.pose = pose
            self._handle_pose(pose)

        self.root.after(16, self._tick)

    def _handle_pose(self, pose: Pose) -> None:
        if pose.gesture != self.last_gesture:
            self.last_gesture = pose.gesture
            info = GESTURE_INFO.get(pose.gesture, GESTURE_INFO["idle"])
            self.gesture_emoji.configure(text=info[0])
            self.gesture_title.configure(text=info[1])
            self.gesture_hint.configure(text=info[2])

        if pose.gesture == "stop" and self.armed:
            self.set_armed(False)
            self._say("Stopped by fist — control paused")
            return

        if not self.armed:
            return

        now = time.monotonic()

        if pose.gesture == "move" and pose.tip is not None:
            self._move_cursor(pose.tip)
        elif pose.gesture == "left" and pose.tip is not None and self.controller.dragging:
            self._move_cursor(pose.tip)

        if pose.gesture == "scroll" and pose.tip is not None:
            notches = self.scroll.feed(pose.tip[1])
            if notches:
                self._send_wheel(notches)
        else:
            self.scroll.reset()

        for event in self.controller.update(pose.gesture, now):
            self._send_mouse(event)

    # -- mouse actions -----------------------------------------------------

    def _move_cursor(self, tip: Tuple[float, float]) -> None:
        margin = 0.30 - 0.02 * float(self.sensitivity.get())
        target_x, target_y = map_to_screen(
            tip[0], tip[1], self.screen_w, self.screen_h, margin)

        if self.cursor is None:
            self.cursor = (target_x, target_y)
        elif (abs(target_x - self.cursor[0]) > 450
              or abs(target_y - self.cursor[1]) > 450):
            self.cursor = (target_x, target_y)
        else:
            alpha = float(self.smoothness.get()) / 100.0
            cx, cy = self.cursor
            self.cursor = (cx + (target_x - cx) * alpha,
                           cy + (target_y - cy) * alpha)

        x, y = int(round(self.cursor[0])), int(round(self.cursor[1]))
        user32.SetCursorPos(max(0, min(self.screen_w - 1, x)),
                            max(0, min(self.screen_h - 1, y)))

    def _send_mouse(self, event: str) -> None:
        if event == "click":
            user32.mouse_event(MOUSE_LEFT_DOWN, 0, 0, 0, 0)
            user32.mouse_event(MOUSE_LEFT_UP, 0, 0, 0, 0)
        elif event == "down":
            user32.mouse_event(MOUSE_LEFT_DOWN, 0, 0, 0, 0)
        elif event == "up":
            user32.mouse_event(MOUSE_LEFT_UP, 0, 0, 0, 0)
        elif event == "right":
            user32.mouse_event(MOUSE_RIGHT_DOWN, 0, 0, 0, 0)
            user32.mouse_event(MOUSE_RIGHT_UP, 0, 0, 0, 0)

    def _send_wheel(self, notches: int) -> None:
        delta = int(notches * 120)
        user32.mouse_event(MOUSE_WHEEL, 0, 0,
                           delta & 0xFFFFFFFF, 0)

    def _say(self, message: str) -> None:
        self.toast.configure(text=message)
        if self.toast_timer is not None:
            self.root.after_cancel(self.toast_timer)
        self.toast_timer = self.root.after(
            4000, lambda: self.toast.configure(text=""))

    # -- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if self.armed:
            self.armed = False
            for event in self.controller.reset():
                self._send_mouse(event)
        self.stop_event.set()
        if self.hotkey is not None:
            self.hotkey.stop()
        if self.worker is not None:
            self.worker.join(timeout=2.0)
        self.root.destroy()


def main() -> int:
    try:
        root = tk.Tk()
        AirMouseApp(root)
        root.mainloop()
        return 0
    except tk.TclError as exc:
        print(f"Could not start the air mouse window: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
