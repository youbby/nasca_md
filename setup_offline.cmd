@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
if not exist "wheelhouse\pywin32-312-cp314-cp314-win_amd64.whl" goto :missing
if exist ".venv\Scripts\python.exe" goto :install
where.exe py >nul 2>nul
if errorlevel 1 goto :python
py -3.14 -m venv .venv
if not errorlevel 1 goto :install
:python
python -m venv .venv
if errorlevel 1 goto :failed
:install
".venv\Scripts\python.exe" -c "import platform, sys; sys.exit(0 if sys.version_info[:2] == (3,14) and platform.machine().upper()=='AMD64' else 1)"
if errorlevel 1 goto :failed
".venv\Scripts\python.exe" -m pip --disable-pip-version-check install --no-index --find-links=wheelhouse --only-binary=:all: --require-hashes -r requirements-offline.txt
if errorlevel 1 goto :failed
".venv\Scripts\python.exe" -m pip --disable-pip-version-check check
if errorlevel 1 goto :failed
echo Ready. Run run.cmd to open the desktop app.
popd
exit /b 0
:missing
echo The bundled wheelhouse is missing. See README.md for setup instructions.
popd
exit /b 1
:failed
echo Setup failed. This offline bundle needs Windows, Python 3.14 x64 and a writable folder.
popd
exit /b 1
