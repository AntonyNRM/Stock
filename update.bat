@echo off
rem Get the latest version. Stop the dashboard first, then run start.bat again.
cd /d "%~dp0"
set PYTHONUTF8=1
(
  git pull --ff-only || exit /b 1
  .venv\Scripts\python -m pip install -q -r requirements.txt || exit /b 1
  .venv\Scripts\python -m pytest -q
  exit /b
)
