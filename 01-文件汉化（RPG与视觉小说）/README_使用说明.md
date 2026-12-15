# 游戏汉化工具（百度翻译版）

把 Windows 单机游戏里的外文文本就地替换成简体中文：扫描 → 百度翻译 → 自动备份 → 写回原文件 → 出对照表。
纯 Python 标准库实现，**不需要 pip 安装任何东西**就能跑（Unity 资源支持是可选扩展）。

---

## 一、快速开始

1. 双击 **`启动工具.bat`**（也可以用 `py -3 汉化工具.py`）。
2. 填百度翻译的 **APPID** 和 **密钥**，点「保存配置」。
3. 「浏览…」选中**游戏 exe 所在的那一层文件夹**，工具会自动识别引擎。
4. 先点 **① 扫描文本**（只读，不改游戏），看日志里抓到多少条、预览表里的原文对不对。
5. 点 **② 翻译并写入**。第一次会弹窗列出将被改写的文件，确认后自动备份再写入。
6. 进游戏看效果。不满意就点 **④ 还原备份**，一键回到原样。

抓到文本数为 0，或者全是乱码/资源名 → 在下拉里换一个「引擎」再扫一次，或在 `config/config.json` 里把 `max_text_length` 调大。

---

## 二、支持的引擎

| 引擎 | 处理方式 | 成熟度 |
|---|---|---|
| **RPG Maker MV / MZ** | 直接改 `data/*.json` 里的名字、说明、事件对白、选项、系统用语；事件指令按 code 精确取文本槽位，图片/音频文件名、`note` 注释一律不碰 | 稳定 |
| **Ren'Py** | 改 `.rpy` 剧本里的对白与选项；`.rpa` 归档会被抽出剧本、翻译后以散文件写回（Ren'Py 的规则是散文件优先于归档，原归档不用动） | 稳定 |
| **Unity** | 改资源包里 `TextAsset`（.txt/.csv/.json/.bytes）的文本，支持 `key,value` 本地化表；2020 以后的无扩展名 `level0/level1` 也会扫 | 实验性，需 UnityPy（点界面「安装依赖」即可） |
| **通用文本（兜底）** | 扫目录里的 `.json/.csv/.tsv/.ini/.xml/.txt/.lang/.strings`，按行或字段翻译 | 通用但可能误伤 |

其他引擎（Unreal / Godot / KiriKiri / Wolf RPG / RPG Maker XP-VX 的 `.rxdata`）暂未支持。把游戏名告诉我，可以针对性加适配器。

---

## 三、百度翻译的申请与额度

1. 打开 <https://fanyi-api.baidu.com/>，注册/登录，进入「管理控制台」。
2. 开通「**通用文本翻译**」服务，在「开发者信息」里拿到 **APPID** 和 **密钥**。
3. 计费：
   - **标准版**：免费额度（每月若干万字符，以官网为准），限速 **1 次/秒** → 界面上「速度」选 1。
   - **高级版**：更快、额度更大，可把速度调到 10。
4. 签名规则工具已实现：`sign = md5(appid + q + salt + 密钥)`。
5. 常见报错工具会直接翻译成人话，例如：
   - `52003` APPID 无效 → 检查 appid
   - `54001` 签名错误 → 密钥填错（注意别带空格）
   - `54004` 余额不足 → 控制台充值
   - `58002` 服务已关闭 → 控制台开启通用文本翻译

**省钱机制**：所有译文都会存进 `config/translations.sqlite3` 本地记忆库，同一句原文只花一次钱；重复的台词（RPG Maker 里非常常见）会自动去重；中断后重跑会从断点继续，不重复扣费。

---

## 四、安全设计

- **写入前先备份**：原件按相对路径复制到 `backups/<游戏名>_<时间戳>/files/`，同时用 `manifest.json` 记录本次新建的文件（比如从 `.rpa` 抽出来的剧本）。
- **还原**：图形界面「④ 还原备份」或 `python cli.py restore`，会写回原件并删除新建文件。
- **扫描阶段绝不写盘**，翻译中途点「停止」也不会改动游戏文件。
- 只处理明确是文本的位置，资源名、路径、URL、纯数字、注释字段都会跳过。

---

## 五、已知限制

- **需要写权限**：游戏装在 `C:\Program Files` 下时要以管理员身份运行工具，否则写不进去。
- **写入前先关闭游戏**：游戏运行时文件被占用，写回会失败或只写一半。
- **贴图上的美术字**、把文字烘焙进图片的 UI、加密资源（Unity 的 `data.unity3d` 部分情况、RPG Maker MV 的 `.rpgmvp` 图片）无法处理。
- **Ren'Py** 只翻 `.rpy` 源剧本；如果游戏只带 `.rpyc` 编译文件，需要用 unrpa + unrpyc 反编译后再放进 `game/` 目录。角色名在 `define e = Character("Eileen")` 里定义，默认保留原文。
- **Unity** 走 UnityPy 重打包，少数游戏会校验文件或用了自定义压缩，写回后可能启动失败 —— 出问题直接还原备份。

### 关于 UnityPy 依赖

读 Unity 资源要靠第三方的 `UnityPy`。不同版本的 Python 各装各的，装在 3.15 里不等于 3.12 也能用，
所以如果点了「① 扫描文本」弹“缺 UnityPy”，先看弹窗里写的**当前解释器**路径，再点界面上的
**「安装依赖」**按钮 —— 它会用你正在跑的这个 Python 去装，装完立刻在同一个进程里验证，不用重启工具。

手动装也可以：

```
py -3 -m pip install UnityPy        # 默认最高版本
py -3.12 -m pip install UnityPy     # 指定 3.12
```

判断工具到底用的哪个 Python：弹窗里那行「当前解释器」就是答案，直接照它装。

- 译文质量是机翻水平，专有名词建议先写进 `config/术语表.csv`（两列：原文,译文，命中整句时优先用你的译法）。
- 只替换文本，不改字体。若游戏字体缺中文字形，中文会显示成方块，需要额外换字体（这是另一个工作量）。

---

## 六、文件结构

```
游戏汉化工具/
├─ 启动工具.bat            # 双击启动（找 py / python 都能跑）
├─ 汉化工具.py             # 图形界面入口
├─ cli.py                  # 命令行版：scan / translate / restore
├─ selftest.py             # 自测：断网造三个假游戏跑完整流程（当前 37 项全过）
├─ config/
│  ├─ config.json          # APPID、密钥、语言、速度（界面里保存）
│  ├─ 术语表.csv           # 自定义译名，优先级最高
│  └─ translations.sqlite3 # 本地翻译记忆库（自动生成）
├─ backups/                # 每次写入前的原件备份
├─ output/                 # 导出的对照表 CSV（Excel 可直接打开）
└─ gtcore/
   ├─ baidu.py             # 百度翻译客户端：签名、限速、重试、批量
   ├─ textutil.py          # 文本过滤 + 占位符保护（\C[1]、[name]、<color>、%s）
   ├─ cache.py             # 翻译记忆库
   ├─ backup.py            # 备份 / 还原
   ├─ pipeline.py          # 扫描 → 翻译 → 备份 → 写回 → 对照表
   └─ engines/
      ├─ rpgmaker.py       # RPG Maker MV/MZ
      ├─ renpy.py          # Ren'Py（含 .rpa 读取）
      ├─ unity.py          # Unity TextAsset（UnityPy 可选）
      └─ generic.py        # 通用文本兜底
```

命令行用法：

```bat
py -3 cli.py scan "D:\Games\SomeGame"
py -3 cli.py translate "D:\Games\SomeGame" -y
py -3 cli.py restore
py -3 selftest.py
```

---

## 七、想加新引擎怎么办

在 `gtcore/engines/` 下新建一个模块，实现四个方法即可被自动识别：

```python
def detect(game_dir) -> int:      # 目录特征打分，0 表示不是这个引擎
    ...
class XxxAdapter(EngineAdapter):
    def scan(self) -> list[TextUnit]: ...      # 只读，返回要翻的文本
    def set_text(self, unit, text): ...        # 写进内存
    def outputs(self) -> list[Path]: ...       # 将要写的文件（用于备份）
    def save(self) -> list[Path]: ...          # 落盘
```

然后在 `gtcore/engines/__init__.py` 的 `MODULES` 里注册一行。

---

## 八、Unity IL2CPP 游戏（无 TextAsset）怎么办

很多商业 Unity 游戏是 **IL2CPP + 剥离类型信息** 的发行版：资源里没有可改的 `TextAsset`，
对白编译进 `GameAssembly.dll` 或裸序列化对象，改资源文件需要精确类型信息，剥离后不可行
（本工具扫到这种游戏时会在日志里直接给出这个判断）。

这类游戏改用**运行时翻译**，效果一样是"游戏里显示中文"，但不动游戏资源：

1. **BepInEx 6（IL2CPP 版）** 解压到游戏根目录（`winhttp.dll`、`doorstop_config.ini`、`dotnet/`、`BepInEx/`）。
2. **XUnity.AutoTranslator（BepInEx-IL2CPP 版）** 解压后把它的 `BepInEx/` 合并进游戏的 `BepInEx/`。
3. 编辑 `BepInEx/config/AutoTranslatorConfig.ini`：

```ini
[Service]
Endpoint=BaiduTranslate
[General]
Language=zh-CN
FromLanguage=en
[Baidu]
BaiduAppId=你的APPID
BaiduAppSecret=你的密钥
```

4. 第一次启动游戏会生成 IL2CPP 的 interop 程序集（几十秒到几分钟，窗口像卡住，别关）。
5. 译文自动缓存在 `BepInEx/Translation/zh-CN/Text/_AutoGeneratedTranslations.txt`，
   想改哪个词就直接改这个文件；常用界面词写在 `_Substitutions.txt`（优先级更高）。
6. 卸载 = 删掉 `winhttp.dll`、`doorstop_config.ini`、`.doorstop_version`、`changelog.txt`、`BepInEx/`、`dotnet/`，以及下面第 7 步加的字体文件，游戏恢复原样。

7. **中文显示成方块（几乎必遇）**：这类游戏用 TextMesh Pro，自带字体里没有汉字，翻出来的中文是"□□□"。
   解决办法是放一个含中文的 TMP 字体包进游戏根目录，并在同一个 ini 的 `[Behaviour]` 里指向它：

```ini
[Behaviour]
FallbackFontTextMeshPro=chinese_tmp_font
OverrideFont=Microsoft YaHei
```

   字体包可以从 `github.com/sorrowmoil/sorrowmoil-MoeFont-for-XUnity.AutoTranslator`（选和游戏 Unity 版本
   同世代的 zip）拿，里面是几个无扩展名的资源包，拷一个进游戏根目录并改成上面的文件名即可。

   注意**不要**用 `OverrideFontTextMeshPro=微软雅黑` 这种系统字体名——IL2CPP 会把
   `Font.CreateDynamicFontFromOSFont` 剥掉，这条路必然失败。

8. 单条文本太长会跳过不翻，上限是 `[Behaviour] MaxCharactersPerTranslation`（默认 300 字符），
   遇到整段说明文字可以调到 800。
