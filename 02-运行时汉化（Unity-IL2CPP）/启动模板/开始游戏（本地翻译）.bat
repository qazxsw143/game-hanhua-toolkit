@echo off
chcp 936 >nul
cd /d "%~dp0"

rem ===== 只用改这两行 =====
set "EXE=Game.exe"
set "KIT=D:\Tools\game-hanhua-kit\02-运行时汉化（Unity-IL2CPP）\"
rem ========================

if exist "%~dp0本地翻译服务.py" set "KIT=%~dp0"
if not exist "%KIT%本地翻译服务.py" (
  echo 找不到 本地翻译服务.py，请把上面 KIT 改成它的所在目录。
  pause
  exit /b
)
if not exist "%~dp0%EXE%" (
  echo 游戏根目录里没找到 %EXE%，请改上面 EXE 这一行。
  pause
  exit /b
)

start "本地翻译服务-玩的时候别关这个窗口" /min py -3 "%KIT%本地翻译服务.py" --game "%~dp0."
ping -n 5 127.0.0.1 >nul
start "" "%~dp0%EXE%"
exit