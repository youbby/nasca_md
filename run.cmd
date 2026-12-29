@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    call setup_offline.cmd
    if errorlevel 1 goto :failed
)
".venv\Scripts\python.exe" -c "import tkinter, win32com.client, nasca_md.gui"
if errorlevel 1 goto :failed
start "" ".venv\Scripts\pythonw.exe" -m nasca_md gui
popd
exit /b 0
:failed
echo Please check the Python environment and read README.md.
pause
popd
exit /b 1
