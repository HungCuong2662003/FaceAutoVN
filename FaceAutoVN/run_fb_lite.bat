@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PATH=D:\LDPlayer\LDPlayer9;%PATH%"
set "AUTO_PROFILE=1"
set "AUTO_LOOP_REG=1"
set "PYTHONUNBUFFERED=1"

echo ============================================================
echo   AUTO REG FACEBOOK LITE (SIEU NHE - KHONG LAG - CHUAN 100%%)
echo ============================================================
echo.

rem Kiem tra va tu dong bat LDPlayer neu chua bat
"D:\LDPlayer\LDPlayer9\ldconsole.exe" isrunning --index 0 | findstr /i "running" >nul
if errorlevel 1 (
    echo [i] LDPlayer chua bat, dang tu dong khoi dong LDPlayer 9...
    start "" "D:\LDPlayer\LDPlayer9\dnplayer.exe" index=0
    echo [i] Vui long doi khoang 15-20 giay de may ao vao man hinh chinh...
)

where python >nul 2>nul
if errorlevel 1 (
    echo Khong tim thay Python trong PATH.
    pause
    exit /b 1
)

python -u reg_fb_lite.py %*
if errorlevel 1 (
    echo.
    echo Tool tam dung hoac co loi xay ra.
    pause
    exit /b 1
)
pause
