@echo off
chcp 65001 >nul
echo ========================================================
echo   CÁU HÌNH TỤ DỌNG LDPLAYER 9 CHO FACEAUTOVN
echo ========================================================

echo [1/4] Dang dong LDPlayer de ap dung cau hinh...
"D:\LDPlayer\LDPlayer9\ldconsole.exe" quitall
timeout /t 3 /nobreak >nul

echo [2/4] Dang chinh do phan giai 720x1280 va bat ADB Debugging...
"D:\LDPlayer\LDPlayer9\ldconsole.exe" modify --index 0 --resolution 720,1280,320
powershell -NoProfile -Command "$p='D:\LDPlayer\LDPlayer9\vms\config\leidian0.config'; $c=Get-Content $p -Raw | ConvertFrom-Json; $c | Add-Member -NotePropertyName 'basicSettings.adbDebug' -NotePropertyValue 1 -Force; $c | ConvertTo-Json -Depth 5 | Set-Content $p -Encoding UTF8"

echo [3/4] Dang khoi dong lai LDPlayer 9...
"D:\LDPlayer\LDPlayer9\ldconsole.exe" launch --index 0
echo Doi 20 giay de LDPlayer khoi dong...
timeout /t 20 /nobreak >nul

echo [4/4] Dang cai dat App Facebook (com.facebook.katana.apk) vao LDPlayer...
"D:\LDPlayer\LDPlayer9\ldconsole.exe" installapp --index 0 --filename "%~dp0apk\com.facebook.katana.apk"

echo.
echo Hoan tat! Hay mo app Facebook trong LDPlayer roi chay run_app.bat.
pause
