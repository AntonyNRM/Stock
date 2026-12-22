@echo off
rem Start the dashboard. Close this window or press Ctrl+C to stop it. Open http://localhost:8000
cd /d "%~dp0"
set PYTHONUTF8=1
.venv\Scripts\python scripts\serve.py %*
