@echo off
cd /d "%~dp0"
python -c "import telethon, pystray, PIL" 2>nul || (
    echo Installing Telethon, pystray and Pillow, one time only...
    python -m pip install telethon pystray pillow || (echo Install failed. & pause & exit /b 1)
)
start "" pythonw gui.py
