@echo off
cd /d "%~dp0"
title AI ºÏ≤‚œµÕ≥
if exist ".venv\Scripts\python.exe" (
  start "" ".venv\Scripts\python.exe" app.py
) else (
  echo Python environment not found. Please install dependencies first.
  pause
)
