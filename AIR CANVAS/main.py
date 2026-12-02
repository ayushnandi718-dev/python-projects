"""AIR CANVAS — draw in the air with your fingertip.

A local desktop toy: MediaPipe tracks one hand through the webcam, the index
fingertip controls a brush, and everything is drawn on an on-screen canvas.
No frames or drawings leave this computer.
"""

from __future__ import annotations

import math
import queue
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import cv2
import mediapipe as mp
import numpy as np
import tkinter as tk
from PIL import Image, ImageChops, ImageDraw, ImageTk

# ---------------------------------------------------------------- config ---

APP_DIR = Path(__file__).resolve().parent
SAVE_DIR = APP_DIR / "saves"

CANVAS_W, CANVAS_H = 700, 390
PREVIEW_W, PREVIEW_H = 300, 225

BG = "#0b0e17"
CARD = "#141a29"
CARD_ALT = "#1b2337"
BORDER = "#28324d"
TEXT = "#f4f6ff"
MUTED = "#98a2c0"
ACCENT = "#9b7bff"
PAPER = "#fbf9f4"

PALETTE: List[Tuple[str, str]] = [
    ("Ink", "#26304d"),
    ("Coral", "#ef5b5b"),
    ("Amber", "#f2a41c"),
    ("Mint", "#1cae83"),
    ("Sky", "#2f8ef4"),
    ("Violet", "#8b5cf6"),
    ("Rose", "#ec4899"),
]
BRUSH_SIZES = (3, 7, 14)

GESTURE_INFO: Dict[str, Tuple[str, str, str, str]] = {
    # gesture: (emoji, title, hint, color)
    "draw": ("✏️", "Drawing", "Index finger up — paint away", "#5ee0b0"),
    "move": ("🖐️", "Moving", "Index + middle up — reposition", "#6cc6ff"),
    "pause": ("✋", "Paused", "Fist — brush lifted", "#ffc56e"),
    "idle": ("🤚", "Waiting", "Hold one clear gesture", MUTED),
    "none": ("👀", "No hand", "Raise a hand into the camera", MUTED),
}

# ------------------------------------------------------------ pure logic ---


def _xy(point) -> Tuple[float, float]:
    """Accept a MediaPipe landmark or a plain (x, y[, z]) tuple."""
    if hasattr(point, "x"):
        return float(point.x), float(point.y)
    return float(point[0]), float(point[1])


def _dist(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def landmarks_to_gesture(
    landmarks: Sequence,
) -> Tuple[str, Optional[Tuple[float, float]]]:
    """Classify one hand into a brush gesture and return the index fingertip.

    Fingers are treated as extended when their tip is clearly farther from the
    wrist than their middle joint, which is rotation tolerant and cheap.
    """
    if len(landmarks) < 21:
        return "none", None

    wrist = _xy(landmarks[0])
    palm = _xy(landmarks[9])
    scale = max(_dist(wrist, palm), 1e-6)

    def extended(tip: int, joint: int) -> bool:
        tip_d = _dist(_xy(landmarks[tip]), wrist)
        joint_d = _dist(_xy(landmarks[joint]), wrist)
        return tip_d > joint_d + scale * 0.08

    index = extended(8, 6)
    middle = extended(12, 10)
    ring = extended(16, 14)
    pinky = extended(20, 18)

    if index and not middle and not ring and not pinky:
        gesture = "draw"
    elif index and middle and not ring and not pinky:
        gesture = "move"
    elif not (index or middle or ring or pinky):
        gesture = "pause"
    else:
        gesture = "idle"

    tip = _xy(landmarks[8])
    return gesture, tip


def map_point(nx: float, ny: float, width: int, height: int, margin: float = 10.0):
    """Map a normalized fingertip position onto canvas pixels."""
    nx = min(1.0, max(0.0, nx))
    ny = min(1.0, max(0.0, ny))
    return (
        margin + nx * (width - 2 * margin),
        margin + ny * (height - 2 * margin),
    )


class PointSmoother:
    """Exponential smoothing with a jump reset so the brush never lags far."""

    def __init__(self, alpha: float = 0.38, jump: float = 0.14) -> None:
        self.alpha = alpha
        self.jump = jump
        self.value: Optional[Tuple[float, float]] = None

    def reset(self) -> None:
        self.value = None

    def update(self, point: Tuple[float, float]) -> Tuple[float, float]:
        if self.value is None or _dist(point, self.value) > self.jump:
            self.value = point
        else:
            ax, ay = self.value
            bx, by = point
            self.value = (
                ax + (bx - ax) * self.alpha,
                ay + (by - ay) * self.alpha,
            )
        return self.value


class DrawingCanvas:
    """A PIL-backed canvas with a small undo history."""

    def __init__(self, width: int = CANVAS_W, height: int = CANVAS_H,
                 background: str = PAPER) -> None:
        self.width = width
        self.height = height
        self.background = background
        self.image = Image.new("RGB", (width, height), background)
        self.blank = Image.new("RGB", (width, height), background)
        self.undo_stack: List[Image.Image] = []
        self.history_limit = 20

    def is_empty(self) -> bool:
        return ImageChops.difference(self.image, self.blank).getbbox() is None

    def begin_stroke(self) -> None:
        self.undo_stack.append(self.image.copy())
        if len(self.undo_stack) > self.history_limit:
            self.undo_stack.pop(0)

    def line(self, start, end, color: str, width: int) -> None:
        draw = ImageDraw.Draw(self.image)
        draw.line((start, end), fill=color, width=width, joint="curve")
        radius = width / 2
        draw.ellipse(
            (end[0] - radius, end[1] - radius, end[0] + radius, end[1] + radius),
            fill=color,
        )

    def dot(self, point, color: str, width: int) -> None:
        radius = max(width / 2, 1.0)
        ImageDraw.Draw(self.image).ellipse(
            (point[0] - radius, point[1] - radius,
             point[0] + radius, point[1] + radius),
            fill=color,
        )

    def undo(self) -> bool:
        if not self.undo_stack:
            return False
        self.image = self.undo_stack.pop()
        return True

    def clear(self) -> None:
        if not self.is_empty():
            self.undo_stack.append(self.image.copy())
            if len(self.undo_stack) > self.history_limit:
                self.undo_stack.pop(0)
        self.image = Image.new("RGB", (self.width, self.height), self.background)

    def compose(self, cursor: Optional[Tuple[float, float]] = None,
                color: str = "#26304d", radius: int = 9) -> Image.Image:
        """Return the canvas plus a live brush cursor overlay."""
        view = self.image.copy()
        if cursor is not None:
            draw = ImageDraw.Draw(view)
            outer = max(radius, 9)
            draw.ellipse(
                (cursor[0] - outer, cursor[1] - outer,
                 cursor[0] + outer, cursor[1] + outer),
                outline=ACCENT, width=2,
            )
            draw.ellipse(
                (cursor[0] - 2, cursor[1] - 2,
                 cursor[0] + 2, cursor[1] + 2),
                fill=color,
            )
        return view

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.image.save(path)


# --------------------------------------------------------------- camera ---


class CameraWorker(threading.Thread):
    """Reads the webcam and publishes (frame, gesture, point, fps) tuples."""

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
            self._publish(None, "none", None, 0.0)
            return

        hands_module = mp.solutions.hands
        hands = hands_module.Hands(
            static_image_mode=False,
            max_num_hands=1,
            model_complexity=0,
            min_detection_confidence=0.6,
            min_tracking_confidence=0.5,
        )
        landmark_style = mp.solutions.drawing_styles
        frames = 0
        started = time.monotonic()
        fps = 0.0

        try:
            while not self.stop_event.is_set():
                ok, frame = camera.read()
                if not ok:
                    time.sleep(0.04)
                    continue

                frame = cv2.flip(frame, 1)  # mirror, like looking in a mirror
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                result = hands.process(rgb)

                gesture, point = "none", None
                if result.multi_hand_landmarks:
                    hand = result.multi_hand_landmarks[0]
                    gesture, point = landmarks_to_gesture(hand.landmark)
                    mp.solutions.drawing_utils.draw_landmarks(
                        frame,
                        hand,
                        hands_module.HAND_CONNECTIONS,
                        landmark_style.get_default_hand_landmarks_style(),
                        landmark_style.get_default_hand_connections_style(),
                    )
                    if point is not None:
                        tip = (int(point[0] * frame.shape[1]),
                               int(point[1] * frame.shape[0]))
                        cv2.circle(frame, tip, 10, (255, 140, 197), 2)
                        cv2.circle(frame, tip, 3, (255, 140, 197), -1)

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
                self._publish(preview, gesture, point, fps)
        except Exception as exc:  # keep the UI alive and explain the failure
            self.error = f"Camera stopped: {exc}"
            self._publish(None, "none", None, 0.0)
        finally:
            hands.close()
            camera.release()

    def _publish(self, frame, gesture, point, fps) -> None:
        try:
            self.output.put_nowait((frame, gesture, point, fps))
        except queue.Full:
            try:
                self.output.get_nowait()
            except queue.Empty:
                pass
            try:
                self.output.put_nowait((frame, gesture, point, fps))
            except queue.Full:
                pass


# ------------------------------------------------------------------- UI ---


class AirCanvasApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("AIRCANVAS · Draw in the air")
        self.root.configure(bg=BG)
        width, height = 1140, 600
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        x = max(0, (screen_w - width) // 2)
        y = max(0, min(screen_h - height - 20, 16))
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.minsize(1080, 580)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        self.canvas = DrawingCanvas()
        self.color = PALETTE[0][1]
        self.color_name = PALETTE[0][0]
        self.brush_index = 1
        self.smoother = PointSmoother()
        self.stroke_gesture: Optional[str] = None
        self.drawing = False
        self.cursor: Optional[Tuple[float, float]] = None
        self.last_point: Optional[Tuple[float, float]] = None
        self.size_buttons: List[tk.Button] = []
        self.mouse_drawing = False
        self.mouse_last: Optional[Tuple[float, float]] = None
        self.last_hand_at = 0.0
        self.gesture = "none"
        self.frames: "queue.Queue" = queue.Queue(maxsize=3)
        self.stop_event = threading.Event()
        self.worker: Optional[CameraWorker] = None
        self.preview_photo: Optional[ImageTk.PhotoImage] = None
        self.canvas_photo: Optional[ImageTk.PhotoImage] = None
        self.closed = False

        self._build_ui()
        self._bind_keys()
        self._start_camera()
        self.root.after(16, self._tick)

    # -- layout ------------------------------------------------------------

    def _build_ui(self) -> None:
        header = tk.Frame(self.root, bg=BG)
        header.pack(fill="x", padx=24, pady=(16, 10))
        tk.Label(header, text="✦  AIRCANVAS", bg=BG, fg=ACCENT,
                 font=("Segoe UI Semibold", 10)).pack(anchor="w")
        tk.Label(header, text="Draw in the air", bg=BG, fg=TEXT,
                 font=("Segoe UI Semibold", 21)).pack(anchor="w")
        tk.Label(header,
                 text="One hand, one fingertip, no mouse needed · processed locally",
                 bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w")

        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True, padx=24)

        left = tk.Frame(body, bg=BG, width=330)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)

        camera_card = self._card(left)
        camera_card.pack(fill="x")
        top_row = tk.Frame(camera_card, bg=CARD)
        top_row.pack(fill="x", padx=14, pady=(12, 8))
        tk.Label(top_row, text="CAMERA", bg=CARD, fg=MUTED,
                 font=("Segoe UI Semibold", 8)).pack(side="left")
        self.fps_label = tk.Label(top_row, text="", bg=CARD, fg=MUTED,
                                  font=("Segoe UI", 8))
        self.fps_label.pack(side="right")

        holder = tk.Frame(camera_card, bg="#070a12", width=PREVIEW_W,
                          height=PREVIEW_H)
        holder.pack(padx=14, pady=(0, 14))
        holder.pack_propagate(False)
        self.video = tk.Label(holder, bg="#070a12", fg=MUTED,
                              text="Opening camera…", font=("Segoe UI", 10))
        self.video.pack(fill="both", expand=True)

        self.gesture_card = self._card(left)
        self.gesture_card.pack(fill="both", expand=True, pady=(10, 0))
        tk.Label(self.gesture_card, text="GESTURE", bg=CARD, fg=MUTED,
                 font=("Segoe UI Semibold", 8)).pack(anchor="w", padx=16,
                                                     pady=(12, 4))
        self.gesture_emoji = tk.Label(self.gesture_card, text="👀", bg=CARD,
                                      fg=TEXT, font=("Segoe UI Emoji", 30))
        self.gesture_emoji.pack(anchor="w", padx=16)
        self.gesture_title = tk.Label(self.gesture_card, text="No hand",
                                      bg=CARD, fg=TEXT,
                                      font=("Segoe UI Semibold", 17))
        self.gesture_title.pack(anchor="w", padx=16)
        self.gesture_hint = tk.Label(self.gesture_card,
                                     text="Raise a hand into the camera",
                                     bg=CARD, fg=MUTED, justify="left",
                                     wraplength=275, font=("Segoe UI", 9))
        self.gesture_hint.pack(anchor="w", padx=16, pady=(2, 10))

        legend = tk.Frame(self.gesture_card, bg=CARD)
        legend.pack(fill="x", padx=16, pady=(0, 12))
        for emoji, caption in (("✏️", "index up — draw"),
                               ("🖐️", "index + middle — move"),
                               ("✋", "fist — pause")):
            row = tk.Frame(legend, bg=CARD)
            row.pack(fill="x", pady=2)
            tk.Label(row, text=emoji, bg=CARD, fg=TEXT,
                     font=("Segoe UI Emoji", 10)).pack(side="left")
            tk.Label(row, text=caption, bg=CARD, fg=MUTED,
                     font=("Segoe UI", 8)).pack(side="left", padx=(7, 0))

        self.canvas_card = self._card(body)
        self.canvas_card.pack(side="left", fill="both", expand=True,
                              padx=(10, 0))
        self._build_toolbar()

        self.paper = tk.Label(self.canvas_card, bg=PAPER, bd=0,
                              highlightthickness=0)
        self.paper.pack(pady=(0, 14))
        self.paper.bind("<Button-1>", self._mouse_down)
        self.paper.bind("<B1-Motion>", self._mouse_move)
        self.paper.bind("<ButtonRelease-1>", self._mouse_up)

        footer = tk.Frame(self.root, bg=BG)
        footer.pack(fill="x", padx=26, pady=(8, 10))
        tk.Label(
            footer,
            text="C clear · Z undo · S save · 1–7 colors · [ ] brush · Esc quit",
            bg=BG, fg=MUTED, font=("Segoe UI", 8),
        ).pack(side="left")
        self.toast = tk.Label(footer, text="", bg=BG, fg="#5ee0b0",
                              font=("Segoe UI", 8))
        self.toast.pack(side="right")

        self._refresh_canvas()

    def _card(self, parent) -> tk.Frame:
        return tk.Frame(parent, bg=CARD, highlightthickness=1,
                        highlightbackground=BORDER)

    def _build_toolbar(self) -> None:
        head = tk.Frame(self.canvas_card, bg=CARD)
        head.pack(fill="x", padx=18, pady=(12, 6))
        tk.Label(head, text="CANVAS", bg=CARD, fg=MUTED,
                 font=("Segoe UI Semibold", 8)).pack(side="left")
        tk.Label(head, text=f"{CANVAS_W} × {CANVAS_H} px · PNG",
                 bg=CARD, fg=MUTED, font=("Segoe UI", 8)).pack(side="right")

        bar = tk.Frame(self.canvas_card, bg=CARD)
        bar.pack(fill="x", padx=18, pady=(0, 10))

        self.swatches: List[tk.Canvas] = []
        for name, value in PALETTE:
            chip = tk.Canvas(bar, width=24, height=24, bg=CARD,
                             highlightthickness=0, cursor="hand2")
            chip.create_oval(3, 3, 21, 21, fill=value,
                             outline=BORDER if value != self.color else TEXT,
                             width=2, tags=("ring",))
            chip.pack(side="left", padx=(0, 5))
            chip.bind("<Button-1>", lambda _e, c=value, n=name: self._set_color(c, n))
            self.swatches.append(chip)

        tk.Frame(bar, bg=BORDER, width=1, height=22).pack(side="left", padx=8)

        for index, size in enumerate(BRUSH_SIZES):
            button = tk.Button(
                bar, text=str(size), width=3, relief="flat", bd=0,
                bg=CARD_ALT, fg=TEXT, activebackground=ACCENT,
                activeforeground=CARD, cursor="hand2",
                font=("Segoe UI Semibold", 8),
                command=lambda i=index: self._set_brush(i),
            )
            button.pack(side="left", padx=(0, 4))
            self.size_buttons.append(button)

        tk.Frame(bar, bg=BORDER, width=1, height=22).pack(side="left", padx=8)

        for text, command in (("Undo", self.undo), ("Clear", self.clear),
                              ("Save", self.save)):
            tk.Button(
                bar, text=text, relief="flat", bd=0, padx=9, pady=3,
                bg=CARD_ALT, fg=TEXT, activebackground=ACCENT,
                activeforeground=CARD, cursor="hand2",
                font=("Segoe UI Semibold", 8), command=command,
            ).pack(side="left", padx=(0, 5))

        self._highlight_brush()

    # -- state -------------------------------------------------------------

    def _bind_keys(self) -> None:
        self.root.bind("<Escape>", lambda _e: self.close())
        self.root.bind("<c>", lambda _e: self.clear())
        self.root.bind("<C>", lambda _e: self.clear())
        self.root.bind("<z>", lambda _e: self.undo())
        self.root.bind("<Z>", lambda _e: self.undo())
        self.root.bind("<s>", lambda _e: self.save())
        self.root.bind("<S>", lambda _e: self.save())
        self.root.bind("<bracketleft>", lambda _e: self._nudge_brush(-1))
        self.root.bind("<bracketright>", lambda _e: self._nudge_brush(1))
        for number in range(1, len(PALETTE) + 1):
            self.root.bind(str(number),
                           lambda _e, i=number - 1: self._set_color(
                               PALETTE[i][1], PALETTE[i][0]))

    def _start_camera(self) -> None:
        self.worker = CameraWorker(self.frames, self.stop_event)
        self.worker.start()

    def _set_color(self, value: str, name: str) -> None:
        self.color = value
        self.color_name = name
        for chip, (_n, swatch) in zip(self.swatches, PALETTE):
            chip.itemconfigure("ring",
                               outline=TEXT if swatch == value else BORDER)

    def _set_brush(self, index: int) -> None:
        self.brush_index = index
        self._highlight_brush()

    def _nudge_brush(self, step: int) -> None:
        self._set_brush((self.brush_index + step) % len(BRUSH_SIZES))

    def _highlight_brush(self) -> None:
        for i, button in enumerate(self.size_buttons):
            selected = i == self.brush_index
            button.configure(bg=ACCENT if selected else CARD_ALT,
                             fg=CARD if selected else TEXT)

    @property
    def brush_width(self) -> int:
        return BRUSH_SIZES[self.brush_index]

    # -- drawing -----------------------------------------------------------

    def _tick(self) -> None:
        if self.closed:
            return
        latest = None
        try:
            while True:
                latest = self.frames.get_nowait()
        except queue.Empty:
            pass

        if latest is not None:
            frame, gesture, point, fps = latest
            self.fps_label.configure(text=f"{fps:.0f} fps" if fps else "")
            if frame is not None:
                self.preview_photo = ImageTk.PhotoImage(
                    Image.fromarray(frame))
                self.video.configure(image=self.preview_photo, text="")
            elif self.worker is not None and self.worker.error:
                self.video.configure(text=self.worker.error, image="")
                self.fps_label.configure(text="")

            if point is not None:
                self.last_hand_at = time.monotonic()
            self._apply_hand(gesture, point)
            self._refresh_canvas()

        self.root.after(16, self._tick)

    def _apply_hand(self, gesture: str, point) -> None:
        if gesture != self.gesture:
            self.gesture = gesture
            info = GESTURE_INFO.get(gesture, GESTURE_INFO["idle"])
            self.gesture_emoji.configure(text=info[0])
            self.gesture_title.configure(text=info[1], fg=info[3])
            self.gesture_hint.configure(text=info[2])

        if point is None:
            self.drawing = False
            self.stroke_gesture = None
            self.last_point = None
            self.smoother.reset()
            return

        smooth = self.smoother.update(point)
        position = map_point(smooth[0], smooth[1], CANVAS_W, CANVAS_H)
        self.cursor = position if gesture in ("draw", "move") else None
        if gesture != self.stroke_gesture:
            self.stroke_gesture = gesture
            self.drawing = False
            self.last_point = None

        if gesture != "draw":
            self.drawing = False
            self.last_point = None
            return

        if not self.drawing or self.last_point is None:
            self.canvas.begin_stroke()
            self.canvas.dot(position, self.color, self.brush_width)
            self.drawing = True
            self.last_point = position
            return

        if _dist(position, self.last_point) > 70:
            self.canvas.begin_stroke()
            self.canvas.dot(position, self.color, self.brush_width)
        else:
            self.canvas.line(self.last_point, position, self.color,
                             self.brush_width)
        self.last_point = position

    def _refresh_canvas(self) -> None:
        view = self.canvas.compose(self.cursor, self.color,
                                   radius=max(8, self.brush_width // 2 + 6))
        self.canvas_photo = ImageTk.PhotoImage(view)
        self.paper.configure(image=self.canvas_photo)

    # -- commands ----------------------------------------------------------

    def undo(self) -> None:
        if self.canvas.undo():
            self._say("Undone")
        else:
            self._say("Nothing to undo")

    def clear(self) -> None:
        self.canvas.clear()
        self._say("Canvas cleared")

    def save(self) -> None:
        path = SAVE_DIR / time.strftime("aircanvas_%Y%m%d_%H%M%S.png")
        self.canvas.save(path)
        self._say(f"Saved  {path.name}")

    def _say(self, message: str) -> None:
        self.toast.configure(text=message)
        self.root.after(3500, lambda: self.toast.configure(text=""))

    # -- mouse fallback ----------------------------------------------------

    def _hand_recent(self) -> bool:
        return time.monotonic() - self.last_hand_at < 1.0

    def _mouse_down(self, event) -> None:
        if self._hand_recent():
            return
        self.mouse_drawing = True
        point = (float(event.x), float(event.y))
        self.canvas.begin_stroke()
        self.canvas.dot(point, self.color, self.brush_width)
        self.mouse_last = point

    def _mouse_move(self, event) -> None:
        if not self.mouse_drawing or self.mouse_last is None:
            return
        point = (float(event.x), float(event.y))
        self.canvas.line(self.mouse_last, point, self.color, self.brush_width)
        self.mouse_last = point
        self._refresh_canvas()

    def _mouse_up(self, _event) -> None:
        self.mouse_drawing = False
        self.mouse_last = None

    # -- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.stop_event.set()
        if self.worker is not None:
            self.worker.join(timeout=2.0)
        self.root.destroy()


def main() -> int:
    try:
        root = tk.Tk()
        AirCanvasApp(root)
        root.mainloop()
        return 0
    except tk.TclError as exc:
        print(f"Could not start the air canvas window: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
