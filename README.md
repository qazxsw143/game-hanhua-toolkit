# 游戏汉化工具箱

把英文（或日文）游戏变成中文的两个方案，外加一个专门解决「汉化后剧情卡住」的运行时兜底服务。
全部 Python 标准库实现，不需要 pip 装任何东西。

> 只给自己拥有或有权修改的副本用。翻译走你自己申请的百度翻译 API 账号，译文只存在本地。

## 怎么选

**懒得折腾：** 打开 [Releases](https://github.com/qazxsw143/game-hanhua-toolkit/releases/latest) 下载
`GameHanhuaToolkit_v1.0.0.exe`（约 92 MB，内置 BepInEx + XUnity + 中文字体），双击就能用，不用装 Python。
四个标签页里点点就行，细节见 [`03-图形版（一键exe）`](03-图形版（一键exe）/README.md)。

**想看代码/自己搭：** 按下面两张表选。

| 你的游戏 | 用哪个方案 | 一句话原理 |
|---|---|---|
| RPG Maker（XP/VX/VA/MV/MZ）、Ren'Py 视觉小说、文本存在 json/csv/txt/数据表里 | **方案一：文件汉化** | 扫描文本 → 百度翻译 → 写回文件，自动备份，随时还原 |
| Unity 游戏（尤其 IL2CPP）、剧本文本是资源文件里的二进制、改完就坏档 | **方案二：运行时汉化** | 装 BepInEx + XUnity.AutoTranslator，在游戏运行时替换文字，不动资源文件 |
| Unity + 文字逐字显示（Febucci Text Animator / DOTween 打字机），汉化后**剧情卡住、NPC 发呆、选项不弹** | **方案二 + 本地翻译服务** | 让"没翻过的句子"以直通方式返回，杜绝"打字打到一半被换文本"导致的卡死 |

判断口诀：

1. 游戏目录里能看到 `*.rpy`、`*.rpyc`、`data/*.json`、`www/data/*.json`、`Map*.json` 之类 → 方案一。
2. 只有 `GameName_Data/` 一堆 `.assets` 文件、还有个几十 MB 的 `GameAssembly.dll` → 方案二。
3. 方案二装好之后，纯对话正常、但需要"走到 NPC 旁边交互"的地方卡住 → 加上本地翻译服务。

## 目录

```
01-文件汉化（RPG与视觉小说）/
    汉化工具.py            tkinter 图形界面：选目录 → 扫描 → 翻译写入 → 导出对照表 / 还原
    cli.py                 命令行版，适合批量
    selftest.py            自检（37 项，含翻译接口的离线模拟）
    gtcore/                引擎适配层：rpgmaker / renpy / unity / generic
    config/术语表.csv       术语表与人工优先表

02-运行时汉化（Unity-IL2CPP）/
    本地翻译服务.py         本机中转站：命中秒回中文，未命中直通英文 + 后台补译（防卡死核心）
    baidu_api.py           百度翻译接口最小封装（签名 / 批量 / 限速）
    预翻译填充.py           把资源里能静态提取的台词提前翻好，让运行时零请求
    预翻译提取.py           只统计不花钱，先看看能提取多少
    启动模板/               放到游戏根目录即可用的一键脚本

03-图形版（一键exe）/
    README.md              图形版用法与命令行参数
    源码/                   PyInstaller 工程（app.py + service.py + prefill.py + gtcore）

案例-Unity打字机游戏/
    Unity打字机游戏 汉化记录.md  一个 Unity IL2CPP + 打字机游戏的完整排查记录（含踩过的坑）
```

## 密钥怎么放（重要）

仓库里**没有任何真实密钥**，只有 `config.example.json` 模板（值是中文占位文字）。三种用法各自把密钥放在自己机器上：

- 图形版：界面里填，存到 `%APPDATA%\GameHanhuaToolkit\config\config.json`
- 方案一：`config/config.json`（`.gitignore` 已挡掉，不会被提交）
- 方案二：exe 同目录 `config.json`，或环境变量 `BAIDU_APPID` / `BAIDU_KEY`


## 快速开始

### 方案一（RPG Maker / Ren'Py）

1. 装 Python 3.9+（Windows 勾选 PATH）。
2. 双击 `01-文件汉化（RPG与视觉小说）/启动工具.bat`。
3. 界面里填百度 APPID / 密钥，选游戏目录，按顺序点：**扫描 → 翻译写入**。
4. 想改词就在 `config/术语表.csv` 里加一行，人工优先于机器翻译。不满意随时点「还原备份」。

命令行等价：

```bash
py -3 cli.py scan   "D:\Games\SomeGame"
py -3 cli.py apply  "D:\Games\SomeGame"
py -3 cli.py export "D:\Games\SomeGame"
py -3 cli.py revert "D:\Games\SomeGame"
```

### 方案二（Unity / IL2CPP）

完整步骤见 [`02-运行时汉化（Unity-IL2CPP）/README.md`](02-运行时汉化（Unity-IL2CPP）/README.md)，核心是三步：

1. 装 BepInEx 6（IL2CPP x64）+ XUnity.AutoTranslator 5.6.4，填中文兜底字体解决"方块字"。
2. 日常玩：`Endpoint=CustomTranslate` 指向本地服务，双击一键脚本启动游戏。
3. 想更完整：用 `预翻译填充.py` 先把台词扫出来翻好，再玩。

## 为什么会有「本地翻译服务」这一层

这是本项目里最有价值的一块，也是踩了最多坑才定位到的。

带打字机的 Unity 游戏（常见于 Febucci Text Animator）靠"这句话打完"这个事件推进剧情。插件遇到没翻过的
句子时，会先塞英文让游戏开始逐字播放，等接口返回（几百毫秒）再把中文顶上去 —— 打字机已经按英文字符数
在播了，中途字符串被换掉，"播完"条件永远不成立。表现就是：NPC 转头看你、没有后续选项、画面能动但剧情
不往下走，而**日志里一行异常都没有**。

更迷惑的是"每次重启能往前推一点"：上次卡住时译文其实已写进缓存，这次命中就过去了，再卡在下一句新的。
所以越调开关越像玄学。

本地服务把"迟到的替换"这件事从根上消掉：

| 情况 | 服务行为 |
|---|---|
| 句子在缓存里 | 立刻返回中文（同一帧替换，游戏状态不错位） |
| 句子没见过 | **原样返回英文** → 插件判定"未翻译"不替换 → 不可能卡 |
| 同时 | 后台翻好写进 `本地补齐.txt`，同一句再出现就是中文 |

代价：新句子第一眼是英文。换来的是绝不卡死，且玩得越久中文越全。

## 常见问题

| 现象 | 处理 |
|---|---|
| 中文全是「□□□」 | 缺中文 TMP 字体，见方案二 README 的「中文字体」一节 |
| 汉化后剧情卡住 / NPC 发呆 / 选项不弹 | 用方案二的本地翻译服务，别直连接口 |
| 忘了用一键脚本，直接双击 exe | 服务没起 → 插件请求不到译文 → 界面全英文（不卡）。用脚本重开 |
| 百度报 `54003` / `54004` | 限速或额度用完。标准版 1 次/秒，`qps` 别乱调高 |
| 图片上的美术字不翻 | 文字烘进贴图了，本工具不处理 |
| 想彻底卸载 | 删 `winhttp.dll`、`doorstop_config.ini`、`.doorstop_version`、`BepInEx\`、`dotnet\`、字体文件即可，存档不受影响 |

## 免责

- 本工具只做这件事：把文本发给你自己的翻译 API 账号、把译文写回你自己的游戏副本。
- 请遵守你所在地区的法律与游戏的授权协议，不要分发汉化后的游戏本体。
- 项目不含任何游戏资源、字体文件或 API 密钥。
