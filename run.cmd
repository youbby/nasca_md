@echo off
setlocal DisableDelayedExpansion
python "%~dp0run.py"
if errorlevel 1 (
    pause
    exit /b 1
)
exit /b 0
