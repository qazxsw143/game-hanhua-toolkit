# 图形版（一个 exe 全部搞定）

这是把前面两套方案（文件汉化 / 运行时汉化）收进同一个图形界面的版本，给不想碰命令行的人用。

## 直接用

从仓库的 `dist/` 目录下载 `游戏汉化工具箱_v1.0.0.exe`，双击即可，**不需要装 Python**。

四个标签页：

| 标签 | 干什么 |
|---|---|
| 1. 设置 | 填百度翻译 APPID / 密钥（存在 `%APPDATA%\GameHanhuaToolkit\config\config.json`，不上传） |
| 2. 文件汉化 | RPG Maker / Ren'Py：选目录 → 扫描 → 翻译并写入（自动备份）→ 不满意点还原 |
| 3. 运行时汉化 | Unity：选目录 → 一键安装（BepInEx + XUnity + 中文字体 + 配置 + 启动脚本）→ 启动游戏 |
| 4. 本地翻译服务 | 看命中率、单独开关服务 |

「一键安装」往游戏目录里写的东西：`BepInEx/`、`dotnet/`、`winhttp.dll`、`doorstop_config.ini`、
`.doorstop_version`、`chinese_tmp_font`、`开始游戏（本地翻译）.bat`、`开关汉化.bat`。游戏原有文件一个不改，
存档不受影响；「卸载汉化」会把它们删干净。

## 命令行（进阶）

exe 本身也是命令行工具，方便写脚本或排查：

```bat
游戏汉化工具箱.exe --check                                  :: 自检（资源、引擎层、服务命中/直通）
游戏汉化工具箱.exe --install-runtime "D:\Games\X" --port 8765  :: 不开界面直接装
游戏汉化工具箱.exe --serve --game "D:\Games\X" --port 8765      :: 只跑本地翻译服务
游戏汉化工具箱.exe --prefill --game "D:\Games\X"                :: 预翻译填充
```

## 自己构建

`源码/` 里是完整工程。内置资源（BepInEx、XUnity、中文字体包）体积太大不入库，按 `源码/assets/说明.md` 放进去后：

```bat
py -3.12 -m pip install pyinstaller
py -3.12 -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name "游戏汉化工具箱" --add-data "assets;assets" ^
  --hidden-import service --hidden-import prefill --hidden-import gtcore.engines ^
  --exclude-module numpy --exclude-module PIL --exclude-module unittest ^
  app.py
```

产物在 `dist\游戏汉化工具箱.exe`（约 92 MB，内含字体包，所以偏大）。

## 结构

```
源码/
    app.py              图形界面 + 三种命令行模式 + 运行时安装逻辑
    service.py          本地翻译服务（XUnity 自定义端点）
    prefill.py          预翻译填充
    baidu_api.py        百度接口封装
    gtcore/             文件汉化引擎（RPG Maker / Ren'Py / Unity / 通用）
    assets/说明.md       内置资源的来源与放置方式
```
