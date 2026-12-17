@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "LD_DIR="
if defined LDPLAYER_DIR if exist "%LDPLAYER_DIR%\adb.exe" set "LD_DIR=%LDPLAYER_DIR%"
if not defined LD_DIR if exist "D:\LDPlayer\LDPlayer9\adb.exe" set "LD_DIR=D:\LDPlayer\LDPlayer9"
if not defined LD_DIR if exist "C:\LDPlayer\LDPlayer14\adb.exe" set "LD_DIR=C:\LDPlayer\LDPlayer14"
if not defined LD_DIR if exist "C:\LDPlayer\LDPlayer9\adb.exe" set "LD_DIR=C:\LDPlayer\LDPlayer9"
if not defined LD_DIR if exist "D:\LDPlayer\LDPlayer14\adb.exe" set "LD_DIR=D:\LDPlayer\LDPlayer14"
if defined LD_DIR (
    set "PATH=%LD_DIR%;%~dp0scrcpy-win64-v3.3.1;%PATH%"
) else (
    set "PATH=%~dp0scrcpy-win64-v3.3.1;%PATH%"
)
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
