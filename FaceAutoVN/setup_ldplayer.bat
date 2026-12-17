@echo off
chcp 65001 >nul
echo ========================================================
echo   CÁU HÌNH TỤ DỌNG LDPLAYER 9 CHO FACEAUTOVN
echo ========================================================

set "LD_DIR="
if defined LDPLAYER_DIR if exist "%LDPLAYER_DIR%\ldconsole.exe" set "LD_DIR=%LDPLAYER_DIR%"
if not defined LD_DIR if exist "D:\LDPlayer\LDPlayer9\ldconsole.exe" set "LD_DIR=D:\LDPlayer\LDPlayer9"
if not defined LD_DIR if exist "C:\LDPlayer\LDPlayer14\ldconsole.exe" set "LD_DIR=C:\LDPlayer\LDPlayer14"
if not defined LD_DIR if exist "C:\LDPlayer\LDPlayer9\ldconsole.exe" set "LD_DIR=C:\LDPlayer\LDPlayer9"
if not defined LD_DIR if exist "D:\LDPlayer\LDPlayer14\ldconsole.exe" set "LD_DIR=D:\LDPlayer\LDPlayer14"
if not defined LD_DIR set "LD_DIR=D:\LDPlayer\LDPlayer9"

echo [1/4] Dang dong LDPlayer de ap dung cau hinh...
"%LD_DIR%\ldconsole.exe" quitall
timeout /t 3 /nobreak >nul

echo [2/4] Dang chinh do phan giai 720x1280 va bat ADB Debugging...
"%LD_DIR%\ldconsole.exe" modify --index 0 --resolution 720,1280,320
powershell -NoProfile -Command "$p='%LD_DIR%\vms\config\leidian0.config'; $c=Get-Content $p -Raw | ConvertFrom-Json; $c | Add-Member -NotePropertyName 'basicSettings.adbDebug' -NotePropertyValue 1 -Force; $c | ConvertTo-Json -Depth 5 | Set-Content $p -Encoding UTF8"

echo [3/4] Dang khoi dong lai LDPlayer...
"%LD_DIR%\ldconsole.exe" launch --index 0
echo Doi 20 giay de LDPlayer khoi dong...
timeout /t 20 /nobreak >nul

echo [4/4] Dang cai dat App Facebook (com.facebook.katana.apk) vao LDPlayer...
"%LD_DIR%\ldconsole.exe" installapp --index 0 --filename "%~dp0apk\com.facebook.katana.apk"

echo.
echo Hoan tat! Hay mo app Facebook trong LDPlayer roi chay run_app.bat.
pause
