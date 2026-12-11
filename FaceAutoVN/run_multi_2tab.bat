@echo off
chcp 65001 >nul
title KHOI DONG SONG SONG 2 TAB REG VA KHANG 282
cd /d "%~dp0"

echo =====================================================================
echo  KHOI DONG SONG SONG 2 TAB LDPLAYER REG NICK VA KHANG 282 TU DONG
echo  Tab 0 (127.0.0.1:5555) -> Su dung Key Proxy 1
echo  Tab 1 (127.0.0.1:5557) -> Su dung Key Proxy 2
echo =====================================================================
echo.

start "Tab 0 - LDPlayer (Key 1)" cmd /k "title Tab 0 - LDPlayer (Key 1) & chcp 65001 >nul & python -u reg_and_khang.py --device 127.0.0.1:5555 --loops 20"
timeout /t 3 >nul
start "Tab 1 - LDPlayer-1 (Key 2)" cmd /k "title Tab 1 - LDPlayer-1 (Key 2) & chcp 65001 >nul & python -u reg_and_khang.py --device 127.0.0.1:5557 --loops 20"

echo.
echo Da khoi dong 2 cua so doc lap cho ca 2 Tab!
echo Theo doi tien do truc tiep tren tung cua so CMD.
timeout /t 5
