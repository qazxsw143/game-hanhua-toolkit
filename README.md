# 游戏汉化工具箱

把英文（或日文）游戏变成中文的两个方案，外加一个专门解决「汉化后剧情卡住」的运行时兜底服务。
全部 Python 标准库实现，不需要 pip 装任何东西。

> 只给自己拥有或有权修改的副本用。翻译走你自己申请的百度翻译 API 账号，译文只存在本地。

## 怎么选

**懒得折腾：** 打开 [Releases](https://github.com/qazxsw143/game-hanhua-toolkit/releases/latest) 下载
`GameHanhuaToolkit_v1.0.7.exe`（约 100 MB，内置 BepInEx + XUnity + 中文字体 + Ren'Py 反编译器 + UnityPy 全依赖），双击就能用，不用装 Python。
四个标签页里点点就行，细节见 [`03-图形版（一键exe）`](03-图形版（一键exe）/README.md)。

**下完先按这个顺序走（新手 3 步）：**

1. 「设置」页填自己的百度 APPID / 密钥 → 点「测试接口」，返回中文就说明通了；
2. 「运行时汉化」页选游戏目录 → 「一键安装汉化」；
3. 点「预翻译填充」把整部游戏先翻完（关窗口就停，可分几次跑），再双击游戏目录里的
   `开始游戏（本地翻译）.bat`。

跳过第 3 步也能玩：剧情**不会卡**，但没翻过的句子第一遍是英文，同一句第二次出现才变中文。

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
    开始游戏（本地翻译）.bat  放到游戏根目录即可用的一键脚本
    补翻译.bat              手动把未收录句子补翻进词库

03-图形版（一键exe）/
    README.md              图形版用法与命令行参数
    源码/                   PyInstaller 工程（app.py + service.py + prefill.py + gtcore）
    字体插件源码/            HanhuaTmpFontFix（C# / BepInEx 插件，补 TMP 中文字体），dotnet build 即可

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

**Ren'Py（视觉小说）注意**：v1.0.3 起 Ren'Py 是"开箱即用"的，不用再为每款游戏单独配：

| 情况 | 工具自动做的事 |
|---|---|
| 剧本打成 `.rpa` 归档，里面是 `.rpy` | 直接从归档里读，译文写成散 `.rpy` 覆盖（归档一个字节不动） |
| 剧本只有 `.rpyc`（编译后），无论在归档里还是散着 | 用内置的 [unrpyc](https://github.com/CensoredUsername/unrpyc)（MIT）反编译成 `.rpy` 再翻，缓存放 `work/` 不污染游戏 |
| 任何 Ren'Py 游戏 | 自动从你本机系统字体里挑一款中文字库（黑体→等线→雅黑），生成 `game/zzz_hanhua_font.rpy` 做字体替换；不换字库中文必然是方框 |
| 游戏自带 `game/tl/<语言>/` 翻译 | 自动合并已有译文当预置，不重复调接口；`tl/None`（原文模板）和 old==new 的空翻译会跳过 |

翻哪些文字：`label:` 里的对白、`menu:` 选项、`_("...")`、以及 screen 里 `text "..."` / `textbutton "..."` / `Confirm("...")` 这类能看见的字符串。
代码参数（资源名、屏幕名、字典键、`ConditionSwitch` 判断式）一律不碰；写回前逐行核对"引号外一字未变"，
不过关时只丢掉那一行并写日志（v1.0.3 起不再整文件放弃）。

**注意**：主菜单这种把文字画进 PNG 的界面（比如标题、Play/Quit 按钮），是图片上的像素，文本层永远翻不到，需要改图才行。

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

一键安装会顺手做两件以前要手工折腾的事（v1.0.5 起）：

- **补齐 Unity 基础库**：整合包里的 `UnityBaseLibrariesSource` 常指向第三方镜像，冷门 Unity 版本直接 404，
  于是 Il2CppInterop 生成不出来、`UnityEngine.CoreModule` 加载失败、日志里 `Unable to execute IL2CPP chainloader`。
  现在按游戏的 Unity 版本去 BepInEx 官方 NuGet 取 `UnityEngine.Modules`，落成 `BepInEx/unity-libs/<版本>.zip`，
  并把配置改成只认本地文件。
- **装字体修复插件**：不少 IL2CPP 游戏把 `AssetBundle.*` 和 `Font.CreateDynamicFontFromOSFont` 裁掉了，
  XUnity 自带的 `FallbackFontTextMeshPro` 必然 `NullReferenceException`，界面全是方块。
  `HanhuaTmpFontFix.dll` 改走 `Font.Internal_CreateFontFromPath` + `TMP_FontAsset.CreateFontAsset`，
  在主线程造一份动态中文图集，挂到 `TMP_Settings` 和每个字体资源的 fallback 表上（默认用系统黑体，
  复制成游戏根目录的 `hanhua_font.ttf`，不随包分发字体文件）。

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

## v1.0.1：把「别人用也不会翻车」做成硬约束

上面那套机制只要没人动配置就是稳的，但 ini 是明文的，谁都能改回去。v1.0.1 加了三道保险：

| 保险 | 做的是什么 | 挡掉的坑 |
|---|---|---|
| **启动前体检** | 每次启动都读 `AutoTranslatorConfig.ini`，把 `Endpoint`、`Url`、`FallbackFontTextMeshPro`、`MaxCharactersPerTranslation`、`EnableBatching` 等 12 项按标准值校正（改前自动备份），发现被改过会在日志里逐条列出 | 有人把 Endpoint 改回百度直连 → 几百毫秒的"迟到替换"复活 → 打字机游戏重新卡死 |
| **服务先通再开游戏** | 启动脚本不再"ping 4 秒再猜"，而是真的请求 `/?ping=1` 拿到 `pong` 才拉起游戏；没起来就弹窗明说，游戏仍可进（只是英文） | 服务没起来、端口被占用时，用户一脸茫然地看全英文界面 |
| **首次使用引导** | 没填密钥时自动停在设置页并弹一次说明；密钥有了但词库还空着，点「启动游戏」会提醒先跑预翻译 | 下完就进游戏，以为"这工具没用" |

配套变化：

- 启动脚本简化成「调 exe 的 `--launch`」，服务改为后台静默运行（不再占一个 cmd 窗口），**游戏退出后自动关掉**；游戏若是"启动器 + 主进程"的形态，会确认主进程真的退了再关。
- 服务新增 `/?ping=1` → `pong` 健康检查；老版本服务没有这个接口时自动退回"回显测试"，不会误判。
- 图形版新增「配置体检」按钮和 `--doctor` 命令行，输出一份可贴给我的报告；所有日志统一写进 `%APPDATA%\GameHanhuaToolkit\运行日志.txt`，无关卡不关卡都不会再有裸 traceback 弹窗。

## 更新日志

- **v1.0.7**：新增「翻译方式」开关（工具箱第 3 页单选，或 `--mode --set local|direct --game <目录>`）。`local`（默认）走本机服务：命中缓存秒回中文，未收录先回英文、后台补译，绝不卡打字机剧情；`direct` 让插件直接调百度，新句子也很快出中文，但替换发生在打字机播放期间，剧情有卡的风险，可一键切回。另修掉 ini 带 BOM 时首个 `[Service]` 匹配不到、导致重复追加段落的问题。
- **v1.0.6**：把 `FallbackFontTextMeshPro` 默认置空。在剥离了 `AssetBundle` 接口的 IL2CPP 游戏里，XUnity 每次启动都会打印 `An error occurred while loading text mesh pro fallback font: chinese_tmp_font` + `NullReferenceException`，中文显示其实早就由 `HanhuaTmpFontFix.dll` 接管，这条只是日志噪音；现在安装模板与体检项都改为空值，日志干净了。功能与 v1.0.5 完全一致。
- **v1.0.5**：把 IL2CPP Unity 游戏从"能装"做到"真能用"。① 自动补齐 Unity 基础库：整合包里的镜像地址对 2020.3.35 这类版本返回 404，interop 生成失败导致所有插件不加载（日志里是 `Unable to execute IL2CPP chainloader` / 找不到 `UnityEngine.CoreModule`），现在按游戏 Unity 版本从 BepInEx 官方 NuGet 下载 `UnityEngine.Modules`，落成本地 `<版本>.zip` 并改写 `UnityBaseLibrariesSource`；② 新增 `HanhuaTmpFontFix.dll` 字体修复插件：针对被裁掉 `AssetBundle.*` / `Font.CreateDynamicFontFromOSFont` 的游戏，用 `Font.Internal_CreateFontFromPath` + `TMP_FontAsset.CreateFontAsset` 在主线程生成动态中文图集并挂进所有字体资源的 fallback 表，彻底解决"译文有了但界面全是方块"；③ 本地翻译服务不再因为 `BepInEx/Translation/zh-CN/Text` 不存在就直接退出，改为自动创建，并按 `AutoTranslatorConfig.ini` 里的 `Language` / `Directory` 定位译文目录。
- **v1.0.4**：修掉「Unity 游戏一点扫描就报 `ModuleNotFoundError: No module named 'PIL'`」——打 v1.0.3 时为了压体积把 Pillow 写进了 PyInstaller 的 `excludes`，而 UnityPy 在 import 阶段就要用它，所以打包版一碰 Unity 游戏必崩。现在把 UnityPy → PIL → `astc_encoder` / `texture2ddecoder` 整条链完整收进包里，`archspec` 的 CPU 数据表也一并带上（缺了会在 import 时抛 `FileNotFoundError`，比缺模块更难查）。同时：打包版报错文案不再让你「pip 安装」，直接指到 Releases；新增 `--scan <游戏目录>` 只扫描不写入，方便确认某个游戏到底能不能解析。
- **v1.0.3**：Ren'Py 做成通用流程，新游戏不用再单独配置——① 归档里只有 `.rpyc` 时内置 unrpyc（MIT）自动反编译，`work/` 做缓存，不污染游戏目录；② 自动注入中文字体（从本机系统字体挑，生成 `zzz_hanhua_font.rpy`，不随包分发字体文件），解决"中文全是方框"；③ 自动合并游戏自带 `game/tl` 翻译，并过滤 `tl/None` 与 old==new 的空翻译；④ screen 里没包 `_()` 的 `text/textbutton/Confirm` 文字也能扫到；⑤ 写回校验改成逐行抢救，坏一行不再丢掉整个文件；⑥ 新增 `--selftest` 自检。
- **v1.0.2**：重写 Ren'Py（视觉小说）适配器 —— 从「行首关键字黑名单」改成「代码块作用域 + 白名单」，只翻对白、menu 选项和 `_("...")` 界面文字，写回前逐行校验"引号外一个字符都不许变"，校验不过就整个文件放弃写入；修补 CRLF/BOM 被改写、译文里的 `{}` `[]` 被当成文本标签、引号未转义等问题。
- **v1.0.1**：加启动前配置体检、服务健康检查、首次使用引导；修掉窗口版在无控制台环境下 `print` 抛 `Errno 22` 导致启动检查崩溃的问题；启动脚本改为后台服务 + 游戏退出自动关闭服务。
- **v1.0.0**：首个单文件 exe，两套方案 + 本地翻译服务打包在一起。

## 常见问题

| 现象 | 处理 |
|---|---|
| 中文全是「□□□」 | 缺中文 TMP 字体，见方案二 README 的「中文字体」一节 |
| 汉化后剧情卡住 / NPC 发呆 / 选项不弹 | 用方案二的本地翻译服务，别直连接口；v1.0.1 起启动脚本会自动把 Endpoint 修回来 |
| 启动时弹「本地翻译服务没能启动」 | 端口被占用或被杀软拦了。换个端口，或到「本地翻译服务」页手动启动看看报什么 |
| 忘了用一键脚本，直接双击 exe | 服务没起 → 插件请求不到译文 → 界面全英文（不卡）。用脚本重开 |
| 出了奇怪的错，想看现场 | 「关于」页点「打开运行日志」，或看 `%APPDATA%\GameHanhuaToolkit\运行日志.txt` |
| 百度报 `54003` / `54004` | 限速或额度用完。标准版 1 次/秒，`qps` 别乱调高 |
| 图片上的美术字不翻 | 文字烘进贴图了，本工具不处理（主菜单按钮大多是这种） |
| Ren'Py 翻完还是英文 | 先看日志有没有「反编译失败」；再看是不是界面文字画在 PNG 里 |
| Ren'Py 中文全是方框 | 「设置」页确认勾了「自动换中文字体」，或手动「指定字体…」挑一款中文字体后重新翻译写入 |
| 想彻底卸载 | 删 `winhttp.dll`、`doorstop_config.ini`、`.doorstop_version`、`BepInEx\`、`dotnet\`、字体文件即可，存档不受影响；Ren'Py 删 `game/zzz_hanhua_font.rpy`、`game/fonts/CnFix.ttf` 并还原备份 |

## 免责

- 本工具只做这件事：把文本发给你自己的翻译 API 账号、把译文写回你自己的游戏副本。
- 请遵守你所在地区的法律与游戏的授权协议，不要分发汉化后的游戏本体。
- 项目不含任何游戏资源、字体文件或 API 密钥；中文字体取自玩家本机系统字体，不随包分发。
- 内置的 `.rpyc` 反编译器是 [unrpyc](https://github.com/CensoredUsername/unrpyc)（MIT，© 2012-2024 Yuri K. Schlesner, CensoredUsername, Jackmcbarn），
  许可全文见 `03-图形版（一键exe）/源码/gtcore/vendor/unrpyc/LICENSE-unrpyc.txt`。

