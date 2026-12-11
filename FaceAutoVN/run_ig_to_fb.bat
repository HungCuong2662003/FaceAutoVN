@echo off
chcp 65001 >nul
title FaceAutoVN - Reg Instagram to Facebook (Tut Meta)
cd /d "%~dp0"

echo =========================================================================
echo   FaceAutoVN - TUT REG INSTAGRAM ➔ TẠO HỒ SƠ FACEBOOK (META SIÊU SẠCH)
echo =========================================================================
echo Đang khởi chạy luồng reg...
python reg_ig_to_fb.py %*
pause
