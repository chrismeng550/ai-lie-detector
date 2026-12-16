@echo off
cd /d "%~dp0"
title Auto Sync to GitHub
echo Starting auto sync to GitHub...
echo Interval 10s, commit after files stable 15s.
echo Press Ctrl+C to stop.
echo.
".venv\Scripts\python.exe" auto_sync.py --interval 10 --stable 15
pause
