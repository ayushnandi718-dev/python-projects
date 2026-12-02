@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [setup] Creating virtual environment...
    python -m venv .venv
    if errorlevel 1 goto :fail
)

".venv\Scripts\python.exe" -c "import cv2, mediapipe, numpy, PIL" 2>nul
if errorlevel 1 (
    echo [setup] Installing dependencies. This may take several minutes...
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto :fail
)

".venv\Scripts\python.exe" main.py
if errorlevel 1 (
    echo.
    echo Air Canvas exited with an error. See the message above.
    pause
)
exit /b 0

:fail
echo.
echo Setup failed. Install Python 3.11 and check your internet connection.
pause
exit /b 1
