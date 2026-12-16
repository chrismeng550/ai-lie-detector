@echo off
cd /d "%~dp0"

echo ============================================
echo   Sync project to GitHub (one-shot)
echo ============================================
echo.

echo [1/3] Staging changes...
git add -A
if errorlevel 1 goto fail

echo [2/3] Committing...
git commit -m "sync %date% %time%"
if errorlevel 1 echo       (nothing to commit, that is OK)

echo [3/3] Pushing to GitHub...
git push
if errorlevel 1 goto fail

echo.
echo Sync complete.
goto end

:fail
echo.
echo Sync FAILED. Check:
echo   1. proxy: 127.0.0.1:7890 is running
echo   2. GitHub credentials (first push pops a login window)
echo   3. remote: git remote -v
echo.

:end
pause
