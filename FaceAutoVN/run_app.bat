@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PATH=D:\LDPlayer\LDPlayer9;%~dp0scrcpy-win64-v3.3.1;%PATH%"
set "AUTO_PROFILE=1"
set "APP_START_SCRCPY=0"
set "DETECT_INTERVAL_MIN=0.8"
set "UI_DELAY_TAP=0.8"
where python >nul 2>nul
if errorlevel 1 (
    echo Khong tim thay Python trong PATH. Hay cai Python va chon Add Python to PATH.
    pause
    exit /b 1
)
python src\faceautovn\main.py %*
if errorlevel 1 (
    echo.
    echo App da dung. Neu thieu thu vien, chay: python -m pip install -r requirements.txt
    pause
    exit /b 1
)
pause
