# 图形版（一个 exe 全部搞定）

这是把前面两套方案（文件汉化 / 运行时汉化）收进同一个图形界面的版本，给不想碰命令行的人用。

## 直接用

到 [Releases](https://github.com/qazxsw143/game-hanhua-toolkit/releases/latest) 下载
`GameHanhuaToolkit_v1.0.2.exe`，双击即可，**不需要装 Python**。

四个标签页：

| 标签 | 干什么 |
|---|---|
| 1. 设置 | 填百度翻译 APPID / 密钥（存在 `%APPDATA%\GameHanhuaToolkit\config\config.json`，不上传） |
| 2. 文件汉化 | RPG Maker / Ren'Py：选目录 → 扫描 → 翻译并写入（自动备份）→ 不满意点还原 |
| 3. 运行时汉化 | Unity：选目录 → 一键安装 → 预翻译填充 → 启动游戏；另有「配置体检」「开关汉化」「卸载汉化」 |
| 4. 本地翻译服务 | 看命中率、单独开关服务 |
| 关于 | 版本说明 + 「打开运行日志」 |

**推荐顺序**：填密钥 → 测试接口 → 一键安装 → 预翻译填充 → 双击游戏目录里的
`开始游戏（本地翻译）.bat`。跳过预翻译也能玩，剧情不会卡，但没翻过的句子第一遍是英文。

「一键安装」往游戏目录里写的东西：`BepInEx/`、`dotnet/`、`winhttp.dll`、`doorstop_config.ini`、
`.doorstop_version`、`chinese_tmp_font`、`开始游戏（本地翻译）.bat`、`开关汉化.bat`。游戏原有文件一个不改，
存档不受影响；「卸载汉化」会把它们删干净。

### 启动脚本做了什么（v1.0.1 起）

`开始游戏（本地翻译）.bat` 现在只是转调 `游戏汉化工具箱.exe --launch --game "%~dp0." --port 8765`，
由 exe 依次完成：

1. **体检插件配置** —— `Endpoint=CustomTranslate`、`Url=http://127.0.0.1:8765/`、兜底字体、批处理、句子长度上限等 12 项，
   被谁改过都自动改回来（改前备份 `AutoTranslatorConfig.ini.bak_时间戳`），并在日志里列出来；
2. **拉起本地翻译服务**（已在跑就复用，后台静默、不占 cmd 窗口）；
3. **请求 `/?ping=1` 拿到 `pong` 才启动游戏** —— 拿不到就弹窗说清楚：游戏能进、不会卡，但新句子是英文；
4. 游戏退出后确认主进程真的没了，再关掉本次拉起的服务。

## 命令行（进阶）

exe 本身也是命令行工具，方便写脚本或排查：

```bat
游戏汉化工具箱.exe --check                                     :: 自检（资源、引擎层、服务命中/直通）
游戏汉化工具箱.exe --doctor --game "D:\Games\X"                :: 体检报告（不启动游戏），可直接贴给作者
游戏汉化工具箱.exe --launch --game "D:\Games\X"                :: 体检 → 起服务 → 开游戏（启动脚本用的就是它）
游戏汉化工具箱.exe --install-runtime "D:\Games\X" --port 8765  :: 不开界面直接装
游戏汉化工具箱.exe --serve --game "D:\Games\X" --port 8765     :: 只跑本地翻译服务
游戏汉化工具箱.exe --prefill --game "D:\Games\X"               :: 预翻译填充
```

窗口版没有控制台，所有日志统一写进 `%APPDATA%\GameHanhuaToolkit\运行日志.txt`（界面「关于」页有一键打开）。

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

产物在 `dist\游戏汉化工具箱.exe`（约 92 MB，内含字体包，所以偏大）。仓库里附了 `游戏汉化工具箱.spec`，
`py -3.12 -m PyInstaller 游戏汉化工具箱.spec --noconfirm --clean` 等价。

## 结构

```
源码/
    app.py              图形界面 + 命令行模式（--launch / --doctor / --serve / --prefill / --check / --install-runtime）
    service.py          本地翻译服务（XUnity 自定义端点，含 /?ping=1 健康检查）
    prefill.py          预翻译填充
    baidu_api.py        百度接口封装
    gtcore/             文件汉化引擎（RPG Maker / Ren'Py / Unity / 通用）
    assets/说明.md       内置资源的来源与放置方式
```
