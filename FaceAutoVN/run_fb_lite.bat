@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "LD_DIR="
if defined LDPLAYER_DIR if exist "%LDPLAYER_DIR%\ldconsole.exe" set "LD_DIR=%LDPLAYER_DIR%"
if not defined LD_DIR if exist "D:\LDPlayer\LDPlayer9\ldconsole.exe" set "LD_DIR=D:\LDPlayer\LDPlayer9"
if not defined LD_DIR if exist "C:\LDPlayer\LDPlayer14\ldconsole.exe" set "LD_DIR=C:\LDPlayer\LDPlayer14"
if not defined LD_DIR if exist "C:\LDPlayer\LDPlayer9\ldconsole.exe" set "LD_DIR=C:\LDPlayer\LDPlayer9"
if not defined LD_DIR if exist "D:\LDPlayer\LDPlayer14\ldconsole.exe" set "LD_DIR=D:\LDPlayer\LDPlayer14"
if not defined LD_DIR set "LD_DIR=D:\LDPlayer\LDPlayer9"
set "PATH=%LD_DIR%;%PATH%"
set "AUTO_PROFILE=1"
set "AUTO_LOOP_REG=1"
set "PYTHONUNBUFFERED=1"

echo ============================================================
echo   AUTO REG FACEBOOK LITE (SIEU NHE - KHONG LAG - CHUAN 100%%)
echo ============================================================
echo.

rem Kiem tra va tu dong bat LDPlayer neu chua bat
"%LD_DIR%\ldconsole.exe" isrunning --index 0 | findstr /i "running" >nul
if errorlevel 1 (
    echo [i] LDPlayer chua bat, dang tu dong khoi dong LDPlayer...
    start "" "%LD_DIR%\dnplayer.exe" index=0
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
