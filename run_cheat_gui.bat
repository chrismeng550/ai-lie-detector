@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Python virtual environment not found.
  echo Please run setup first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" cheat_gui.py
if errorlevel 1 pause
