@echo off
chcp 65001 >nul
cd /d "%~dp0"
python check_live_gui.py
if %ERRORLEVEL% NEQ 0 pause
