@echo off
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" goto run

echo [1/3] 首次运行，正在创建虚拟环境 ...
set "PYEXE="
where py >nul 2>nul && set "PYEXE=py -3.12"
if not defined PYEXE where python >nul 2>nul && set "PYEXE=python"
if not defined PYEXE goto nopython

%PYEXE% -m venv --system-site-packages .venv
if exist ".venv\Scripts\python.exe" goto install

echo       3.12 不可用，改用系统默认 Python ...
py -3 -m venv --system-site-packages .venv
if exist ".venv\Scripts\python.exe" goto install
python -m venv --system-site-packages .venv
if exist ".venv\Scripts\python.exe" goto install
goto nopython

:install
echo [2/3] 正在安装依赖，第一次大约 2-5 分钟 ...
".venv\Scripts\python.exe" -m pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple
".venv\Scripts\python.exe" -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 goto pipfail

:run
echo [3/3] 启动分析 ...
echo.
".venv\Scripts\python.exe" main.py %*
echo.
pause
exit /b 0

:nopython
echo.
echo [错误] 没有找到可用的 Python 3.10+。
echo        请先安装 Python，安装时记得勾选 "Add Python to PATH"。
echo.
pause
exit /b 1

:pipfail
echo.
echo [错误] 依赖安装失败，请检查网络后重试。
echo.
pause
exit /b 1
