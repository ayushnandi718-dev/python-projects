# Python Projects

A collection of small, local-first Windows desktop projects built with Python
3.11, OpenCV, MediaPipe and Tkinter. Everything runs on your own computer —
camera frames are processed in memory and are never uploaded.

## Projects

| Project | What it does |
| --- | --- |
| [AIR GESTURE](AIR%20GESTURE) | Control system volume by pinching and moving your hand. |
| [MOOD POPUP](MOOD%20POPUP) | Reads facial-expression cues and shows a matching mood card and popup. |
| [AIR CANVAS](AIR%20CANVAS) | Draw on a canvas with your fingertip; save your art as PNG. |
| [AIR MOUSE](AIR%20MOUSE) | Move the real Windows cursor with your hand; pinch to click, two fingers to scroll. |

## Requirements

- Windows 10 or 11
- A webcam
- Python 3.11 (for the first setup only)

Each project has its own folder, virtual environment, `requirements.txt`,
`run.bat` launcher and README. Double-click a project's `run.bat` to create its
environment and start it.

## Safety and privacy

- AIR MOUSE starts disarmed; a fist instantly pauses control.
- Camera input never leaves the machine and is never recorded.
- The only files written are the drawings you explicitly save in AIR CANVAS.

## Notes

These are playful experiments, not medical or measurement tools. Facial
expression and hand-tracking estimates can be wrong.
