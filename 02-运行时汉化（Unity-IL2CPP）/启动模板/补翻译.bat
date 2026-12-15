@echo off
chcp 936 >nul
cd /d "%~dp0"
set "KIT=D:\Tools\game-hanhua-kit\02-运行时汉化（Unity-IL2CPP）\"
if exist "%~dp0预翻译填充.py" set "KIT=%~dp0"
py -3 "%KIT%预翻译填充.py" --game "%~dp0." --dry
echo.
echo 上面是统计。确认要花额度翻译就按任意键继续，按 Ctrl+C 取消。
pause >nul
py -3 "%KIT%预翻译填充.py" --game "%~dp0."
echo.
echo 完成。重新启动游戏即生效。
pause