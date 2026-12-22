@echo off
rem Set up the app on a new Windows computer:   setup.bat     (options: see scripts\setup_computer.py)
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist .venv\Scripts\python.exe (
  py -3 -m venv .venv || python -m venv .venv
)
if not exist .venv\Scripts\python.exe (
  echo Python 3.10 or newer is needed: https://www.python.org/downloads/
  exit /b 1
)
echo Installing packages ...
.venv\Scripts\python -m pip install -q -r requirements.txt || exit /b 1
.venv\Scripts\python scripts\setup_computer.py %*
