# Moodlight — face expression check-in

A small Windows desktop app that watches one face through your webcam and shows
a live, polished expression card with a gentle popup when the estimated facial
expression changes. It uses MediaPipe to find the face and the local FER+ ONNX
model in `models/emotion-ferplus-8.onnx` to classify eight expression labels.

## Start

Double-click `run.bat`, or open PowerShell in this folder and run:

```powershell
.\run.bat
```

The first launch creates a local `.venv` and installs the dependencies. The
expression model is already in the `models` folder; later launches reuse the
same environment and model.

## What it shows

- A live camera preview and current expression estimate
- Score bars for neutral, happy, surprised, sad, angry, disgusted, fearful and contempt expressions
- A small popup after a clear expression has held for a moment
- Gentle check-in text; no mood history or camera frames are stored

Close the app window to stop the camera and release it for other apps.

## Privacy and limits

Face analysis runs locally. Camera frames are processed in memory and are not
written to disk or uploaded by this app. The bundled FER+ model is from the
[ONNX Model Zoo](https://github.com/onnx/models/tree/main/validated/vision/body_analysis/emotion_ferplus).

These results describe facial-expression cues, not a person's true internal
emotion. Lighting, camera angle, facial movement, culture and individual
differences can all affect the estimate. Use it as a playful visual check-in,
not as a diagnosis or a way to make decisions about anyone.

The classifier returns one of eight facial-expression categories. Its scores
are estimates, not calibrated certainty. Facial expression alone cannot tell
you what someone truly feels; the result is a playful check-in, not a diagnosis
or a way to make decisions about anyone.
