@echo off
setlocal DisableDelayedExpansion
python "%~dp0setup_offline.py"
if errorlevel 1 (
    pause
    exit /b 1
)
exit /b 0
