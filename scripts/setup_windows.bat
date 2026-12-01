@echo off
echo === CouchStream Windows One-Click Setup ===
cd /d "%~dp0\.."

where python >nul 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] Python 3.10+ not found. Please install Python from https://www.python.org/downloads/ and check "Add Python to PATH".
    pause
    exit /b 1
)

if not exist ".venv" (
    echo Creating virtual environment...
    python -m venv .venv
)

call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements-windows.txt

echo.
echo [DONE] Setup complete!
echo Note: For 2-player virtual Xbox controllers on Windows, install ViGEmBus driver once from:
echo https://github.com/nefarius/ViGEmBus/releases
echo.
echo To start hosting: double-click scripts\start_host_windows.bat
echo To join as client: double-click scripts\start_client_windows.bat
pause
