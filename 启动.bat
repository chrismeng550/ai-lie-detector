@echo off
cd /d "%~dp0"
title AI 考试异常行为检测系统
:menu
cls
echo.
echo  ==================================================
echo    AI 考试异常行为检测系统
echo  ==================================================
echo.
echo    1  考试作弊检测（摄像头实时监控 + 录像分析）
echo    2  Web 接口服务（浏览器 H5 / 小程序调用）
echo    3  陈述可信度分析（画面 + 声音 + 文字）
echo    4  同步代码到 GitHub（手动推一次）
echo    5  自动同步 GitHub（常驻后台）
echo    6  安装 / 修复 Python 依赖
echo.
echo    0  退出
echo.
set "c="
set /p "c=  请输入序号后回车："

if "%c%"=="1" goto cheat
if "%c%"=="2" goto web
if "%c%"=="3" goto gui
if "%c%"=="4" goto syncpush
if "%c%"=="5" goto autosync
if "%c%"=="6" goto setup
if "%c%"=="0" goto end
echo  输入无效，请重新选择。
ping -n 2 127.0.0.1 >nul
goto menu

:cheat
cls
if not exist ".venv\Scripts\python.exe" goto nodeps
echo  正在启动【考试作弊检测】...
echo.
".venv\Scripts\python.exe" cheat_gui.py
goto after

:web
cls
if not exist ".venv\Scripts\python.exe" goto nodeps
echo  正在启动【Web 接口服务】...
echo  启动后浏览器打开 http://127.0.0.1:8000/app/
echo.
".venv\Scripts\python.exe" -m uvicorn web.server:app --host 0.0.0.0 --port 8000
goto after

:gui
cls
if not exist ".venv\Scripts\python.exe" goto nodeps
echo  正在启动【陈述可信度分析】...
echo.
".venv\Scripts\python.exe" gui.py
goto after

:syncpush
cls
echo  正在同步到 GitHub...
echo.
git add -A
git commit -m "sync %date% %time%"
git push
echo.
echo  同步结束。
goto after

:autosync
cls
if not exist ".venv\Scripts\python.exe" goto nodeps
echo  自动同步已启动（每 10 秒检查，文件稳定 15 秒后自动提交）
echo  按 Ctrl+C 停止后回到菜单。
echo.
".venv\Scripts\python.exe" auto_sync.py --interval 10 --stable 15
goto after

:setup
cls
echo  正在安装 / 修复依赖（首次约 2-5 分钟）...
echo.
if not exist ".venv\Scripts\python.exe" python -m venv --system-site-packages .venv
".venv\Scripts\python.exe" -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
echo.
echo  依赖处理完成。
goto after

:nodeps
echo.
echo  [错误] 没找到 .venv 虚拟环境，请先选 6 安装依赖。
echo.
pause
goto menu

:after
echo.
echo  程序已退出，按任意键回到菜单。
pause >nul
goto menu

:end
exit /b 0
