# Hand Distance Volume (Windows)

Control the **real Windows master volume slider** by moving your hand nearer
or farther from the webcam. A closer hand raises the volume; a farther hand
lowers it. No volume-up/down key taps: the script writes directly to the Windows audio
endpoint through `pycaw`, so the slider moves smoothly instead of jumping in
keyboard-sized steps.

MediaPipe tracks one hand from your webcam and draws a live volume bar over the
feed. A **pinky lock** prevents the volume from jumping when your hand leaves
the frame.

## Features

- Direct master-volume control via `IAudioEndpointVolume` (pycaw)
- Linear 0-100 % mapping from apparent palm size to the Windows volume slider
- Pinky lock with **hysteresis and debounce**, so tracking noise cannot flicker it
- **Adaptive smoothing**: fast movements follow immediately, small movements stay steady
- **Frame-rate independent**: behaves the same at 15 or 60 FPS
- Re-syncs the bar if the volume or mute state is changed outside the app
- Mute / unmute from the keyboard
- Background mode with global shortcuts, so gestures work while another app is active
- Automatic camera fallback (DirectShow -> Media Foundation -> default) and auto-reconnect
- Works at any webcam resolution (palm-size range is normalised to 640 px)
- Polished HUD: gradient volume bar, target marker, lock/status badges, FPS
- No camera needed for `--check` setup diagnostics

## Requirements

- Windows 10 or 11
- A webcam
- Python **3.9 - 3.12** (3.11 recommended; MediaPipe has no 3.13 wheels yet)

The project pins `mediapipe==0.10.21`: it is the last release that still ships
the legacy `mp.solutions` API used here (0.10.30+ removed it). That version
needs NumPy 1.x, so always install into a virtual environment instead of your
global Python.

## Quick start

Double-click **`run.bat`**, or from PowerShell:

```powershell
.\run.bat
```

On first run it creates `.venv`, installs the dependencies, and starts the
controller. Later runs go straight to the app.

### Manual setup

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python pinch_volume.py
```

To keep gesture control active while using other apps, run without the camera
preview:

```powershell
python pinch_volume.py --background
```

Background mode uses global shortcuts: `Ctrl+Alt+Q` quits, `Ctrl+Alt+M`
mutes/unmutes, and `Ctrl+Alt+L` toggles the pinky lock. `Ctrl+C` in the
terminal also stops it. Keep the process running; minimizing its terminal does
not stop camera tracking.

If activation is blocked by PowerShell's execution policy, run this once for
the current user and reopen the terminal:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

## Gestures and controls

| Input | Action |
| --- | --- |
| Move hand closer, pinky tucked in | Raise volume |
| Move hand farther, pinky tucked in | Lower volume |
| Pinky extended | Hold volume (lock engaged) |
| `M` | Mute / unmute |
| `L` | Toggle pinky lock on/off |
| `Q` or `Esc` | Quit |

Move your hand closer to the camera for louder volume and farther away for
quieter volume. The app estimates distance from the apparent width of your
palm, so you do not need to pinch or spread your fingers. Tuck your pinky
toward your palm to unlock adjusting. Move your hand out of frame and the
volume stays where it was.

## Command-line options

```text
--camera N        Camera index (default 0)
--far-px PX       Palm width mapped to 0 % (default 70, at 640 px width)
--near-px PX      Palm width mapped to 100 % (default 180, at 640 px width)
--smoothing F     Base smoothing 0.05 - 1.0, higher = snappier (default 0.35)
--no-lock         Adjust volume without tucking the pinky
--no-mirror       Show the raw camera image instead of a mirror
--background     Hide the preview; keep controlling volume in other apps
--check           Diagnose the audio endpoint + MediaPipe, then exit
--version         Print the version
```

Examples:

```powershell
# Second webcam
python pinch_volume.py --camera 1

# Wider movement range and a smoother response
python pinch_volume.py --far-px 55 --near-px 210 --smoothing 0.2

# Check audio + MediaPipe without opening the camera
python pinch_volume.py --check
```

## How it works

1. **Audio.** `pycaw` opens `IAudioEndpointVolume` on the default speakers.
   Volume is read/written with `GetMasterVolumeLevelScalar` and
   `SetMasterVolumeLevelScalar`, the same 0.0-1.0 value the Windows volume
   slider uses. Both the current pycaw API (`AudioDevice.EndpointVolume`) and
   the older `Activate` API are supported.
2. **Hand tracking.** MediaPipe returns 21 landmarks per hand. Palm width is
   measured between the index knuckle (5) and pinky knuckle (17). The pinky
   lock uses landmarks 0, 18 and 20.
3. **Hand distance -> volume.** The pixel width between the index and pinky
   knuckles estimates palm size, then is scaled to a 640 px reference width.
   A larger palm means the hand is closer. `--far-px` maps to 0 % and
   `--near-px` maps to 100 %.
4. **Adaptive smoothing.** The level is smoothed with a time-normalised
   exponential filter. Big changes get an extra responsiveness boost; small
   changes stay calm. A 0.4 % deadband stops the slider from buzzing.
5. **Pinky lock.** The pinky counts as folded when `tip->wrist` is less than
   92 % of `PIP->wrist`; it counts as open above 108 %. Between those values
   the previous state is kept (hysteresis), and two consistent frames are
   required (debounce). This is rotation independent, unlike `tip.y > pip.y`.
6. **External changes.** When idle, the app re-reads the real volume and mute
   state every ~½ second, so the on-screen bar stays truthful if you use the
   keyboard or tray.
7. **Camera resilience.** If a frame read fails, the app retries the preferred
   camera and backend up to three times before giving up.

## Tuning

| Symptom | Fix |
| --- | --- |
| Volume maxes out while your hand is still far away | Decrease `--near-px` |
| Volume changes too much with small movements | Increase `--near-px` or decrease `--far-px` |
| Bar still feels laggy | Increase `--smoothing` (e.g. 0.6) |
| Bar jitters | Decrease `--smoothing` (e.g. 0.15) |
| Lock engages too often | Curl the pinky more clearly toward the palm |
| Lock will not engage | Keep the whole pinky curled, not just the tip |

The target marker (thin white line across the bar) shows the volume level your
current hand distance is requesting while the fill smoothly catches up.

## Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The tests cover hand-size mapping at multiple resolutions, pinky hysteresis, the
adaptive smoothing math, and the drawing widgets.

## Project layout

```text
pinch_volume.py       # controller, UI, gesture logic
requirements.txt      # pinned dependencies
run.bat               # one-click launcher / first-time setup
tests/test_logic.py   # unit tests for pure logic + drawing
README.md
```

## Troubleshooting

**Black webcam feed**

The script tries DirectShow first, then Media Foundation, then the default
backend, and retries automatically if a frame read fails. If it still fails:

- Close Zoom/Teams/Camera/OBS and any other app using the camera.
- Check **Settings > Privacy & security > Camera** and enable desktop app access.
- Try another index: `python pinch_volume.py --camera 1`.

**`ModuleNotFoundError: No module named 'pycaw'` / `cv2` / `mediapipe`**

Run `run.bat` (it repairs the venv), or activate and reinstall:

```powershell
.venv\Scripts\activate
pip install -r requirements.txt
```

**`AttributeError: module 'mediapipe' has no attribute 'solutions'`**

MediaPipe 0.10.30+ removed the legacy Solutions API. Reinstall the pinned
version from `requirements.txt`:

```powershell
pip install "mediapipe==0.10.21"
```

**`ImportError: cannot import name 'IAudioEndpointVolume'`**

Upgrade pycaw and comtypes, and make sure you are on 64-bit Python. The script
supports both pycaw release lines:

```powershell
pip install --upgrade pycaw comtypes
```

**`ImportError: DLL load failed` when importing MediaPipe**

Install the Microsoft Visual C++ Redistributable (x64), then reinstall
MediaPipe.

**`pip` cannot install MediaPipe**

MediaPipe does not publish wheels for Python 3.13+ on Windows. Create the venv
with Python 3.11 or 3.12:

```powershell
py -3.11 -m venv .venv
```

**Volume jumps when I move my hand away**

That is what the pinky lock is for: keep your pinky curled while adjusting and
extend it (or drop your hand) when done. Press `L` to see the difference.

**No sound change at all**

Run `python pinch_volume.py --check` to confirm pycaw and MediaPipe. If both are
healthy, check that the output device in the tray is the one you expect (pycaw
follows the default speakers).

## Notes

- The app keeps adjusting while your pinky is folded, so the lock is a *hold*
  gesture, not a one-shot capture.
- Volume changes made outside the app are picked up when you are idle, but not
  while you are actively adjusting.
- Only one hand is tracked, which is enough and keeps latency low.
