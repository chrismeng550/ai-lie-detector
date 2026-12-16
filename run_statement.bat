@echo off
cd /d "%~dp0"

set "V=%~1"
if "%V%"=="" set /p V=把视频文件拖到这里，然后回车：

if "%V%"=="" goto nofile
if not exist "%V%" goto nofile
if not exist ".venv\Scripts\python.exe" goto nodeps

echo.
".venv\Scripts\python.exe" analyze_statement.py -v "%V%"
echo.
pause
exit /b 0

:nofile
echo.
echo [错误] 没有拿到有效的视频文件路径。
echo.
pause
exit /b 1

:nodeps
echo.
echo [错误] 还没安装依赖，请先双击运行 run.bat。
echo.
pause
exit /b 1
