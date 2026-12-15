@echo off
chcp 936 >nul
cd /d "%~dp0"
where py >nul 2>&1
if errorlevel 1 (
  echo 没有找到 Python。请先装 Python 3.12 并勾选 Add to PATH。
  pause
  exit /b
)
py -3.12 -m pip install --quiet --disable-pip-version-check pyinstaller
py -3.12 -m PyInstaller --noconfirm --clean --onefile --windowed --name "游戏汉化工具箱" --add-data "assets;assets" --hidden-import service --hidden-import prefill --hidden-import gtcore.engines --exclude-module numpy --exclude-module PIL --exclude-module unittest app.py
echo.
echo 构建完成：%~dp0dist\游戏汉化工具箱.exe
pause