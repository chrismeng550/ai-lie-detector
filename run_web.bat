@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Python virtual environment not found.
  echo Please run setup first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m uvicorn web.server:app --host 0.0.0.0 --port 8000
pause
