# Air Canvas

Draw on screen with your fingertip. The webcam tracks one hand locally with
MediaPipe, and the index fingertip moves a brush across a paper canvas.

## Start

Double-click `run.bat`, or in PowerShell:

```powershell
.\run.bat
```

The first launch creates `.venv` and installs the dependencies.

## Gestures

| Gesture | Action |
| --- | --- |
| Index finger up | Draw |
| Index + middle finger up | Move the brush without drawing |
| Fist | Pause |

Tip: keep your hand about arm's length from the camera with the palm facing it,
and use slow, deliberate movements. Good light helps a lot.

## Shortcuts

| Key | Action |
| --- | --- |
| `1`–`7` | Pick a color |
| `[` / `]` | Smaller / bigger brush |
| `Z` | Undo |
| `C` | Clear |
| `S` | Save a PNG to `saves/` |
| `Esc` | Quit |

You can also draw with the mouse when no hand is in view — handy for testing
without a camera.

## Privacy

Everything runs on this computer. Camera frames are processed in memory and are
never written to disk or uploaded. Only the drawings you explicitly save are
written, as PNG files in `saves/`.

## Troubleshooting

- **No camera found** — close other apps that use the webcam, then reopen the app.
  Check Windows Settings → Privacy → Camera.
- **Hand not detected** — move closer, face the palm toward the camera, and add
  light. Very dark rooms and strong backlight hurt tracking.
- **Brush feels laggy** — keep the window focused and close heavy background apps.
