@echo off
rem Back up or restore:   backup.bat   or   backup.bat list   or   backup.bat restore
cd /d "%~dp0"
set PYTHONUTF8=1
.venv\Scripts\python scripts\backup.py %*
