@echo off
chcp 936 >nul
cd /d "%~dp0"
where py >nul 2>&1
if errorlevel 1 goto trypython
py -3 "汉化工具.py"
goto end

:trypython
where python >nul 2>&1
if errorlevel 1 goto nopython
python "汉化工具.py"
goto end

:nopython
echo 没有找到 Python。请先安装 Python 3.9 或更高版本（安装时勾选 Add Python to PATH）。
pause

:end
