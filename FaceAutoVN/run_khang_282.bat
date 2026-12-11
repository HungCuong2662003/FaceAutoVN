@echo off
chcp 65001 >nul
title AUTO KHÁNG 282 FACEBOOK LITE - TRAN DANG KHOA
cd /d "%~dp0"

echo ============================================================
echo      AUTO KHÁNG 282 FACEBOOK LITE (TỰ ĐỘNG 100%%)
echo ============================================================
echo.
echo [1] Tự động giải Captcha hình ảnh nếu có.
echo [2] Tự động cấp quyền thư viện ảnh.
echo [3] Tự động chọn ảnh selfie, biến đổi hạt nhiễu chống trùng.
echo [4] Tự động nạp vào LDPlayer và bấm Submit kháng nghị.
echo.

python khang_282.py --device 127.0.0.1:5555

echo.
pause
