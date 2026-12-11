@echo off
chcp 65001 >nul
title AUTO FULL - REG FACEBOOK LITE VA TU DONG KHANG 282
cd /d "%~dp0"
echo =====================================================================
echo  HE THONG FULL TU DONG: DANG KY NICK FACEBOOK VA TU DONG KHANG 282
echo  Tich hop xoay IP KiotProxy, OMOCaptcha AI v2, Nop Selfie tu dong
echo =====================================================================
echo.
python -u "%~dp0reg_and_khang.py" --device 127.0.0.1:5555 --loops 20
pause
