"""Mood Popup: local, real-time facial-expression companion."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Dict, Optional, Tuple

import cv2
import mediapipe as mp
import numpy as np
import tkinter as tk
from PIL import Image, ImageTk


APP_DIR = Path(__file__).resolve().parent
MODEL_PATH = APP_DIR / "models" / "emotion-ferplus-8.onnx"
WINDOW_BG = "#0d1020"
CARD_BG = "#171b31"
CARD_ALT = "#202641"
TEXT = "#f5f4ff"
MUTED = "#a6acc8"
ACCENT = "#bd8cff"

MOODS: Dict[str, Tuple[str, str, str]] = {
    "Happy": ("😊", "A little brightness is showing", "Keep a little space for what feels good."),
    "Surprised": ("😮", "Something caught your attention", "Take a breath and notice what changed."),
    "Sad": ("🌧️", "Your expression looks a little down", "Be gentle with yourself. Small steps count."),
    "Angry": ("🌿", "Your expression looks tense", "Try unclenching your jaw and taking one slow breath."),
    "Disgusted": ("🌙", "You look a little unsettled", "A small pause can help you reset."),
    "Fearful": ("🫧", "Your expression seems a little worried", "Take a slow breath and find one thing that feels steady."),
    "Contempt": ("💭", "A strong expression is showing", "Pause for a moment and check in with yourself."),
    "Neutral": ("✨", "A calm, neutral expression", "A quiet moment is a good place to begin."),
}


EMOTION_LABELS = (
    "Neutral", "Happy", "Surprised", "Sad", "Angry", "Disgusted", "Fearful", "Contempt"
)


def emotion_scores(net: cv2.dnn_Net, face_gray: np.ndarray) -> Dict[str, float]:
    """Classify a cropped face with the local FER+ ONNX model."""
    face = cv2.resize(face_gray, (64, 64), interpolation=cv2.INTER_AREA)
    blob = cv2.dnn.blobFromImage(face, scalefactor=1.0, size=(64, 64), swapRB=False)
    net.setInput(blob)
    logits = np.asarray(net.forward(), dtype=np.float32).reshape(-1)
    logits -= float(logits.max())
    probabilities = np.exp(logits)
    probabilities /= max(float(probabilities.sum()), 1e-8)
    return {label: float(score) for label, score in zip(EMOTION_LABELS, probabilities)}


class MoodPopup:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Moodlight · Face Expression Check-in")
        self.root.configure(bg=WINDOW_BG)
        self.root.geometry("1120x760")
        self.root.minsize(940, 660)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        self.camera: Optional[cv2.VideoCapture] = None
        self.face_detector = None
        self.emotion_net = None
        self.photo = None
        self.closed = False
        self.last_timestamp = 0
        self.smoothed: Dict[str, float] = {}
        self.candidate = "Neutral"
        self.candidate_frames = 0
        self.current_mood = "Neutral"
        self.last_toast_at = 0.0
        self._build_ui()
        self._start_detector_and_camera()
        self.root.after(20, self.update_frame)

    def _build_ui(self) -> None:
        header = tk.Frame(self.root, bg=WINDOW_BG)
        header.pack(fill="x", padx=28, pady=(22, 16))
        tk.Label(
            header, text="✦  MOODLIGHT", bg=WINDOW_BG, fg=ACCENT,
            font=("Segoe UI Semibold", 11),
        ).pack(anchor="w")
        tk.Label(
            header, text="A gentle check-in with yourself", bg=WINDOW_BG, fg=TEXT,
            font=("Segoe UI Semibold", 23),
        ).pack(anchor="w", pady=(4, 1))
        tk.Label(
            header,
            text="Live facial-expression cues · processed on this computer · nothing is recorded",
            bg=WINDOW_BG, fg=MUTED, font=("Segoe UI", 10),
        ).pack(anchor="w")

        body = tk.Frame(self.root, bg=WINDOW_BG)
        body.pack(fill="both", expand=True, padx=28, pady=(0, 18))
        body.columnconfigure(0, weight=7, uniform="panel")
        body.columnconfigure(1, weight=4, uniform="panel")
        body.rowconfigure(0, weight=1)

        video_card = tk.Frame(body, bg=CARD_BG, highlightthickness=1, highlightbackground="#282e4b")
        video_card.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        tk.Label(video_card, text="LIVE CAMERA", bg=CARD_BG, fg=MUTED,
                 font=("Segoe UI Semibold", 9)).pack(anchor="w", padx=18, pady=(15, 8))
        self.video_label = tk.Label(video_card, bg="#090b14", fg=MUTED,
                                    text="Starting camera…", font=("Segoe UI", 12))
        self.video_label.pack(fill="both", expand=True, padx=14, pady=(0, 14))

        side = tk.Frame(body, bg=WINDOW_BG)
        side.grid(row=0, column=1, sticky="nsew")
        side.rowconfigure(0, weight=1)

        self.mood_card = tk.Frame(side, bg=CARD_ALT, highlightthickness=1, highlightbackground="#343b60")
        self.mood_card.pack(fill="x", pady=(0, 12))
        self.emoji_label = tk.Label(self.mood_card, text="✨", bg=CARD_ALT, fg=TEXT,
                                    font=("Segoe UI Emoji", 44))
        self.emoji_label.pack(anchor="w", padx=20, pady=(18, 0))
        self.mood_label = tk.Label(self.mood_card, text="Waiting for a face", bg=CARD_ALT,
                                   fg=TEXT, font=("Segoe UI Semibold", 21))
        self.mood_label.pack(anchor="w", padx=20, pady=(2, 0))
        self.message_label = tk.Label(self.mood_card, text="Look toward the camera when you’re ready.",
                                      bg=CARD_ALT, fg=MUTED, justify="left", wraplength=310,
                                      font=("Segoe UI", 11))
        self.message_label.pack(anchor="w", padx=20, pady=(6, 18))

        signals_card = tk.Frame(side, bg=CARD_BG, highlightthickness=1, highlightbackground="#282e4b")
        signals_card.pack(fill="both", expand=True)
        tk.Label(signals_card, text="EXPRESSION SIGNALS", bg=CARD_BG, fg=MUTED,
                 font=("Segoe UI Semibold", 9)).pack(anchor="w", padx=18, pady=(15, 3))
        tk.Label(signals_card, text="Visible cues, not a measure of how you feel", bg=CARD_BG,
                 fg="#858cac", font=("Segoe UI", 9)).pack(anchor="w", padx=18, pady=(0, 10))
        self.signal_bars: Dict[str, tk.Canvas] = {}
        for name in ("Happy", "Surprised", "Sad", "Angry", "Disgusted", "Fearful", "Contempt"):
            row = tk.Frame(signals_card, bg=CARD_BG)
            row.pack(fill="x", padx=18, pady=5)
            tk.Label(row, text=name, width=11, anchor="w", bg=CARD_BG, fg=TEXT,
                     font=("Segoe UI", 10)).pack(side="left")
            bar = tk.Canvas(row, height=9, bg="#2b3049", highlightthickness=0)
            bar.pack(side="left", fill="x", expand=True, padx=(5, 8))
            value = tk.Label(row, text="—", width=4, anchor="e", bg=CARD_BG, fg=MUTED,
                             font=("Segoe UI", 9))
            value.pack(side="right")
            self.signal_bars[name] = bar
            setattr(self, f"{name.lower()}_value", value)

        self.status_label = tk.Label(self.root, text="Starting…", bg=WINDOW_BG, fg=MUTED,
                                     font=("Segoe UI", 9))
        self.status_label.pack(anchor="w", padx=30, pady=(0, 12))

    def _start_detector_and_camera(self) -> None:
        try:
            if not MODEL_PATH.exists():
                raise FileNotFoundError(f"Place emotion-ferplus-8.onnx in {MODEL_PATH.parent}")
            self.emotion_net = cv2.dnn.readNetFromONNX(str(MODEL_PATH))
            self.face_detector = mp.solutions.face_detection.FaceDetection(
                model_selection=0, min_detection_confidence=0.6
            )
        except Exception as exc:
            self.status_label.configure(text=f"Could not load expression model: {exc}", fg="#ff929e")
            self.video_label.configure(text="Model setup failed. Check the models folder and restart.")
            return

        for backend in (getattr(cv2, "CAP_DSHOW", 0), getattr(cv2, "CAP_MSMF", 1400), None):
            cam = cv2.VideoCapture(0) if backend is None else cv2.VideoCapture(0, backend)
            if cam.isOpened():
                cam.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                cam.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                self.camera = cam
                break
            cam.release()

        if self.camera is None:
            self.status_label.configure(text="Camera unavailable · enable camera access and close other camera apps.", fg="#ff929e")
            self.video_label.configure(text="No camera found")
        else:
            self.status_label.configure(text="Camera ready · local processing enabled", fg="#8ee6c2")

    def _render_signals(self, scores: Dict[str, float]) -> None:
        colors = {"Happy": "#ffc56e", "Surprised": "#70d8ff", "Sad": "#839cff",
                  "Angry": "#ff8f9d", "Disgusted": "#c49aff", "Fearful": "#8ee6c2",
                  "Contempt": "#ffb58a"}
        for name, canvas in self.signal_bars.items():
            canvas.delete("all")
            width = max(1, canvas.winfo_width())
            amount = max(0.0, min(1.0, scores.get(name, 0.0)))
            canvas.create_rectangle(0, 0, int(width * amount), 9, fill=colors[name], outline="")
            value = getattr(self, f"{name.lower()}_value")
            value.configure(text=f"{round(amount * 100)}%" if scores else "—")

    def _classify(self, raw: Dict[str, float]) -> Tuple[str, float, Dict[str, float]]:
        if not raw:
            return "Neutral", 0.0, {}
        for name, value in raw.items():
            self.smoothed[name] = self.smoothed.get(name, value) * 0.72 + value * 0.28
        mood = max(self.smoothed, key=self.smoothed.get)
        return mood, self.smoothed[mood], self.smoothed

    def _show_mood(self, mood: str, strength: float) -> None:
        emoji, title, message = MOODS[mood]
        self.emoji_label.configure(text=emoji)
        self.mood_label.configure(text=title)
        self.message_label.configure(text=message)
        self.current_mood = mood
        if mood == self.candidate:
            self.candidate_frames += 1
        else:
            self.candidate = mood
            self.candidate_frames = 1

        now = time.monotonic()
        if (self.candidate_frames == 8 and mood != "Neutral" and strength >= 0.34
                and now - self.last_toast_at > 10):
            self._show_toast(mood, title, message)
            self.last_toast_at = now

    def _show_toast(self, mood: str, title: str, message: str) -> None:
        popup = tk.Toplevel(self.root)
        popup.title("Moodlight check-in")
        popup.configure(bg=CARD_ALT)
        popup.resizable(False, False)
        popup.attributes("-topmost", True)
        width, height = 350, 150
        x = self.root.winfo_screenwidth() - width - 28
        y = 38
        popup.geometry(f"{width}x{height}+{x}+{y}")
        tk.Label(popup, text=f"{MOODS[mood][0]}  {title}", bg=CARD_ALT, fg=TEXT,
                 font=("Segoe UI Semibold", 13), wraplength=310, justify="left").pack(
                     anchor="w", padx=18, pady=(17, 6))
        tk.Label(popup, text=message, bg=CARD_ALT, fg=MUTED, font=("Segoe UI", 10),
                 wraplength=310, justify="left").pack(anchor="w", padx=18)
        popup.after(5000, popup.destroy)

    def update_frame(self) -> None:
        if self.closed:
            return
        if self.camera is not None and self.face_detector is not None and self.emotion_net is not None:
            ok, frame = self.camera.read()
            if ok:
                frame = cv2.flip(frame, 1)
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                try:
                    detection_result = self.face_detector.process(rgb)
                    if detection_result.detections:
                        detection = max(detection_result.detections, key=lambda item: item.score[0])
                        box = detection.location_data.relative_bounding_box
                        ih, iw = frame.shape[:2]
                        pad_x, pad_y = int(box.width * iw * 0.12), int(box.height * ih * 0.12)
                        left = max(0, int(box.xmin * iw) - pad_x)
                        top = max(0, int(box.ymin * ih) - pad_y)
                        right = min(iw, int((box.xmin + box.width) * iw) + pad_x)
                        bottom = min(ih, int((box.ymin + box.height) * ih) + pad_y)
                        face_gray = cv2.cvtColor(frame[top:bottom, left:right], cv2.COLOR_BGR2GRAY)
                        scores = emotion_scores(self.emotion_net, face_gray)
                        mood, strength, smooth = self._classify(scores)
                        self._show_mood(mood, strength)
                        self._render_signals(smooth)
                        cv2.rectangle(frame, (left, top), (right, bottom), (194, 140, 255), 2)
                        self.status_label.configure(
                            text=f"Face tracked · model score {strength:.0%} · local only",
                            fg="#8ee6c2",
                        )
                    else:
                        self._render_signals({})
                        self.status_label.configure(text="No face in view · camera frames are not saved", fg=MUTED)

                    image_pil = Image.fromarray(rgb)
                    max_w = max(320, self.video_label.winfo_width())
                    max_h = max(240, self.video_label.winfo_height())
                    image_pil.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
                    self.photo = ImageTk.PhotoImage(image_pil)
                    self.video_label.configure(image=self.photo, text="")
                except Exception as exc:
                    self.status_label.configure(text=f"Face analysis paused: {exc}", fg="#ff929e")
        self.root.after(20, self.update_frame)

    def close(self) -> None:
        self.closed = True
        if self.camera is not None:
            self.camera.release()
        if self.face_detector is not None:
            self.face_detector.close()
        self.root.destroy()


def main() -> int:
    try:
        root = tk.Tk()
        MoodPopup(root)
        root.mainloop()
        return 0
    except tk.TclError as exc:
        print(f"Could not start the mood window: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
