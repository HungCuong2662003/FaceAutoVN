@echo off
chcp 65001 >nul
title FaceAutoVN - Test 1 Vong [127.0.0.1:5555]
cd /d "D:\ZaloCRM-main\FaceAutoVN"
"C:\Users\cuong\AppData\Local\Programs\Python\Python313\python.exe" -u reg_ig_to_fb.py --device 127.0.0.1:5555 --loops 1 --proxy-idx 0 --appeal
pause
