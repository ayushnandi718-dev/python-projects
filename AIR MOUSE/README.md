# Air Mouse

Steer the real Windows cursor with your hand through the webcam. Tracking runs
locally with MediaPipe; clicks and scrolls are sent to Windows with `ctypes`, so
there are no extra automation dependencies.

## Start

Double-click `run.bat`, or in PowerShell:

```powershell
.\run.bat
```

The first launch creates `.venv` and installs the dependencies.

## Safety first

The app starts **disarmed** and never touches the cursor until you enable it.

- Click **ENABLE CONTROL**, press `Space`, or use the global `Ctrl+Shift+M`.
- A **fist instantly pauses** control and releases any drag.
- Closing the window always releases the mouse and unregisters the hotkey.
- `Esc` closes the app.

The global hotkey works even while another window is focused.

## Gestures

| Gesture | Action |
| --- | --- |
| Index finger up | Move the cursor |
| Thumb + index pinch | Left click |
| Hold the pinch ~0.4 s | Drag (release to drop) |
| Thumb + middle pinch | Right click |
| Index + middle, move up/down | Scroll |
| Fist | Stop control immediately |

Keep your hand about arm's length from the camera. The outer edges of the camera
frame are ignored; **Sensitivity** controls how much hand travel maps to the
screen, and **Smoothing** trades cursor speed for steadiness.

## Tips

- Good, even lighting beats a high-resolution camera.
- If the pointer shakes, raise **Smoothing** and lower **Sensitivity**.
- If clicks are hard, pinch deliberately and hold for a split second.
- The cursor only updates while a hand is tracked; remove your hand to park it.

## Privacy

Camera frames are processed in memory and never saved or uploaded. The app only
sends mouse moves, clicks, and wheel events to this computer.

## Troubleshooting

- **No camera found** — close apps that use the webcam; check Windows Settings →
  Privacy → Camera.
- **Hotkey unavailable** — another app already owns `Ctrl+Shift+M`; use the
  button instead.
- **Cursor drifts when idle** — increase Smoothing, or make a fist to pause.
