@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [setup] Creating virtual environment...
    python -m venv .venv
    if errorlevel 1 goto :fail

    echo [setup] Upgrading pip...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    if errorlevel 1 goto :fail

    echo [setup] Installing dependencies. This can take a few minutes...
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto :fail
) else (
    ".venv\Scripts\python.exe" -c "import cv2, mediapipe, pycaw" 2>nul
    if errorlevel 1 (
        echo [setup] Dependencies missing, installing...
        ".venv\Scripts\python.exe" -m pip install -r requirements.txt
        if errorlevel 1 goto :fail
    )
)

".venv\Scripts\python.exe" pinch_volume.py %*
if errorlevel 1 (
    echo.
    echo The controller exited with an error. See the message above.
    pause
)
exit /b 0

:fail
echo.
echo Setup failed. Check your Python installation and internet connection.
pause
exit /b 1
