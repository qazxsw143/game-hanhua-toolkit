# -*- coding: utf-8 -*-
"""游戏汉化工具箱（图形版）

一个 exe 里放下两套方案：
  1) 文件汉化：RPG Maker / Ren'Py / 文本在文件里的游戏，直接改写文本文件（自动备份、可还原）
  2) 运行时汉化：Unity（含 IL2CPP）游戏，装入 BepInEx + XUnity.AutoTranslator + 中文字体，
     并配好「本地翻译服务」——未收录的句子原样返回，杜绝汉化导致的剧情卡死

命令行模式（也发给子进程用）：
  游戏汉化工具箱.exe --serve   --game "D:\\Games\\X" [--port 8765]   # 只跑本地翻译服务
  游戏汉化工具箱.exe --prefill --game "D:\\Games\\X" [--all]         # 预翻译填充
  游戏汉化工具箱.exe --check                                        # 自检
"""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

APP_NAME = "游戏汉化工具箱"
VERSION = "1.0.7"

HOME = Path(os.environ.get("GAMEHANHUA_HOME") or (Path(os.environ.get("APPDATA") or Path.home()) / "GameHanhuaToolkit"))
HOME.mkdir(parents=True, exist_ok=True)
os.environ["GAMEHANHUA_HOME"] = str(HOME)          # 让 gtcore 把配置 / 备份 / 输出都放到这里

FROZEN = bool(getattr(sys, "_MEIPASS", None))

LOG_FILE = HOME / "运行日志.txt"


def _open_log():
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        return open(LOG_FILE, "a", encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        return open(os.devnull, "w", encoding="utf-8")


# windowed 打包没有控制台：sys.stdout 是 None，直接 print 会抛 Errno 22。
# 所以没有 stdout 时接到日志文件（不开 fd 1 —— 那种句柄是无效的，一写就崩）。
if sys.stdout is None:
    sys.stdout = _open_log()
if sys.stderr is None:
    sys.stderr = sys.stdout
for _s in (sys.stdout, sys.stderr):          # 统一 UTF-8，避免 GUI 读子进程日志变乱码
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass


def say(msg) -> None:
    """任何情况下都不许因为输出失败把程序带崩。"""
    line = str(msg)
    try:
        print(line, flush=True)
    except Exception:  # noqa: BLE001
        pass
    try:
        if sys.stdout is not None and sys.stdout.name != str(LOG_FILE):
            with LOG_FILE.open("a", encoding="utf-8") as f:
                f.write("%s %s\n" % (time.strftime("%H:%M:%S"), line))
    except Exception:  # noqa: BLE001
        pass


def res(*parts) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base.joinpath(*parts)


sys.path.insert(0, str(res()))

from gtcore.backup import list_sessions, restore                     # noqa: E402
from gtcore.config import (CONFIG_PATH, DEFAULTS, ensure_dirs,       # noqa: E402
                           load_config, save_config)
from gtcore.engines import LABELS, detect_engine                     # noqa: E402
from gtcore.pipeline import Pipeline                                 # noqa: E402

INI_TEMPLATE = """[Service]
Endpoint=CustomTranslate
FallbackEndpoint=

[General]
Language=zh-CN
FromLanguage=en
EnableTranslation=True

[Behaviour]
FallbackFontTextMeshPro=
OverrideFont=
OverrideFontTextMeshPro=
MaxCharactersPerTranslation=800
EnableBatching=True
EnableSilentMode=True
HandleRichText=False
DisableTextMeshProScrollInEffects=True
ReloadTranslationsOnFileChange=True
EnableUIResizing=False
ResizeUI=False
ForceUIResizing=False

[TextFrameworks]
EnableTextMeshPro=True
EnableUGUI=False
EnableNGUI=False
EnableTextMesh=False
EnableIMGUI=False
EnableUIElements=False
EnableFairyGUI=False

[Custom]
Url=http://127.0.0.1:{port}/
DisableSpamChecks=True

[Baidu]
BaiduAppId=
BaiduAppSecret=

[Files]
Directory=Translation/{{Lang}}/Text
"""

LAUNCH_BAT = """@echo off
chcp 936 >nul
cd /d "%~dp0"
start "" {cmd} --launch --game "%~dp0." --port {port}
exit
"""

TOGGLE_BAT = """@echo off
chcp 936 >nul
cd /d "%~dp0"
if exist "winhttp.dll" (
  if exist "winhttp.dll.off" del "winhttp.dll.off"
  ren "winhttp.dll" "winhttp.dll.off"
  echo 汉化已关闭（再次运行本脚本可恢复）。
) else (
  if exist "winhttp.dll.off" ren "winhttp.dll.off" "winhttp.dll"
  echo 汉化已恢复。
)
timeout /t 2 >nul
"""


def write_bat(path: Path, text: str) -> None:
    """cmd 只认带 BOM 或 GBK 的批处理；统一写 CRLF + GBK。"""
    body = "\r\n".join(text.replace("\r\n", "\n").split("\n"))
    path.write_bytes(body.encode("gbk", errors="replace"))


# ---------------------------------------------------------------- 配置体检（防卡死）
# Endpoint / Url / 字体 / 批处理 这几项是「不卡死」的前提：
# 一旦被改回百度直连，插件又会先塞英文再顶中文，打字机游戏的“播完”事件就不触发了。
REQUIRED_INI = [
    ("Service", "FallbackEndpoint", ""),
    ("General", "EnableTranslation", "True"),
    ("General", "Language", "zh-CN"),
    ("Behaviour", "FallbackFontTextMeshPro", ""),
    ("Behaviour", "MaxCharactersPerTranslation", "800"),
    ("Behaviour", "EnableBatching", "True"),
    ("Behaviour", "ReloadTranslationsOnFileChange", "True"),
    ("Behaviour", "HandleRichText", "False"),
    ("Behaviour", "OverrideFont", ""),
    ("Behaviour", "OverrideFontTextMeshPro", ""),
    ("Custom", "DisableSpamChecks", "True"),
    ("TextFrameworks", "EnableTextMeshPro", "True"),
]


def _ini_sections(lines):
    """返回 [(节名, 标题行号, 正文起, 正文止)]。"""
    heads = []
    for i, ln in enumerate(lines):
        s = ln.strip().lstrip("\ufeff")
        if s.startswith("[") and s.endswith("]"):
            heads.append((i, s[1:-1].strip()))
    out = []
    for n, (i, name) in enumerate(heads):
        out.append((name, i, i + 1, heads[n + 1][0] if n + 1 < len(heads) else len(lines)))
    return out


def patch_ini(text: str, section: str, key: str, value: str):
    """把某节某键改成 value，保留文件里其它一切内容。返回 (新文本, 是否改动)。"""
    text = text.lstrip("\ufeff")
    lines = text.splitlines()
    for name, _hidx, bs, be in _ini_sections(lines):
        if name.lower() != section.lower():
            continue
        for i in range(bs, be):
            raw = lines[i]
            s = raw.strip()
            if not s or s[0] in ";#" or "=" not in s:
                continue
            if s.split("=", 1)[0].strip().lower() == key.lower():
                if s.split("=", 1)[1].strip() == value:
                    return text, False
                lines[i] = "%s=%s" % (key, value)
                return "\n".join(lines) + "\n", True
        at = bs
        for i in range(be - 1, bs - 1, -1):
            if lines[i].strip():
                at = i + 1
                break
        lines.insert(at, "%s=%s" % (key, value))
        return "\n".join(lines) + "\n", True
    tail = "\n".join(lines).rstrip("\n")
    block = "[%s]\n%s=%s\n" % (section, key, value)
    return (tail + "\n\n" + block) if tail else block, True


MODE_LABELS = {
    "local": "本地优先（稳，不卡）",
    "direct": "直连百度（快，打字机剧情可能卡）",
}


def get_mode(cfg=None) -> str:
    cfg = cfg if cfg is not None else load_config()
    mode = (cfg.get("mode") or "local").strip().lower()
    return mode if mode in MODE_LABELS else "local"


def ensure_ini(game: Path, port: int, log=print, write: bool = True, mode: str = None):
    """体检并修复插件配置。mode=local 走本机服务，mode=direct 走百度直连。"""
    cfg = load_config()
    mode = mode or get_mode(cfg)
    ini = game / "BepInEx" / "config" / "AutoTranslatorConfig.ini"
    want = [(s, k, v) for s, k, v in REQUIRED_INI]
    if mode == "direct":
        want.append(("Service", "Endpoint", "BaiduTranslate"))
        want.append(("Baidu", "BaiduAppId", cfg.get("appid", "") or ""))
        want.append(("Baidu", "BaiduAppSecret", cfg.get("key", "") or ""))
    else:
        want.append(("Service", "Endpoint", "CustomTranslate"))
        want.append(("Custom", "Url", "http://127.0.0.1:%d/" % port))
    if not ini.exists():
        if write:
            ini.parent.mkdir(parents=True, exist_ok=True)
            ini.write_text(INI_TEMPLATE.format(port=port), encoding="utf-8")
            log("  没找到插件配置，已按模板生成（%s）" % MODE_LABELS[mode])
        text = INI_TEMPLATE.format(port=port)
    else:
        text = ini.read_text(encoding="utf-8-sig", errors="replace")
    fixed = []
    for section, key, value in want:
        text, changed = patch_ini(text, section, key, value)
        if changed:
            fixed.append("%s / %s = %s" % (section, key, value or "(空)"))
    if mode == "direct" and not (cfg.get("appid") and cfg.get("key")):
        log("  注意：直连百度需要 appid/key，现在配置里是空的，插件会一直显示英文。")
    if fixed and write:
        shutil.copy2(ini, ini.with_name(ini.name + ".bak_" + time.strftime("%Y%m%d_%H%M%S")))
        ini.write_text(text, encoding="utf-8")
        if mode == "direct":
            log("  已按「直连百度」修正插件配置 %d 处（打字机剧情有卡的风险）：" % len(fixed))
        else:
            log("  已修正插件配置 %d 处（Endpoint 被改回百度直连会导致剧情卡死）：" % len(fixed))
        for f in fixed:
            log("    · %s" % f)
    return ini, fixed


def probe_service(port: int, timeout: float = 1.5) -> bool:
    """探一下本地翻译服务是否活着、是否本工具这一版。"""
    base = "http://127.0.0.1:%d/" % port
    try:
        with urllib.request.urlopen(base + "?ping=1", timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace").strip()
        if body == "pong":
            return True
    except Exception:  # noqa: BLE001
        return False
    try:                                    # 老版本服务没有 ping，退回回显测试
        with urllib.request.urlopen("%s?text=%s" % (base, urllib.parse.quote("__hh_ping__")),
                                    timeout=timeout) as r:
            return r.read().decode("utf-8", "replace").strip() == "__hh_ping__"
    except Exception:  # noqa: BLE001
        return False


def alert(title: str, msg: str) -> None:
    """windowed 打包没有控制台，用系统弹窗把问题说出来。"""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, msg, title, 0x40)
    except Exception:  # noqa: BLE001
        print(msg, flush=True)


def cache_size(game: Path) -> int:
    text_dir = game / "BepInEx" / "Translation" / "zh-CN" / "Text"
    n = 0
    if text_dir.exists():
        for p in text_dir.glob("*.txt"):
            try:
                for line in p.read_text(encoding="utf-8-sig", errors="replace").splitlines():
                    if "=" in line and not line.lstrip().startswith("//"):
                        n += 1
            except OSError:
                pass
    return n


# ---------------------------------------------------------------- 运行时安装
def find_game_exe(game: Path):
    if not game or not game.is_dir():
        return None
    skip = ("unitycrashhandler", "unins", "setup", "vcredist", "dxsetup")
    cands = [p for p in game.glob("*.exe") if p.is_file() and not p.name.lower().startswith(skip)]
    if len(cands) == 1:
        return cands[0]
    stem = game.name.lower().split("_v")[0]
    for p in cands:
        if p.stem.lower() == stem or p.stem.lower() in game.name.lower():
            return p
    return cands[0] if cands else None


def inspect_game(game: Path) -> dict:
    info = {"unity": False, "il2cpp": False, "installed": False, "exe": None}
    if not game or not game.is_dir():
        return info
    info["unity"] = any(game.glob("*_Data")) or (game / "UnityPlayer.dll").exists()
    info["il2cpp"] = (game / "GameAssembly.dll").exists()
    info["installed"] = (game / "BepInEx" / "plugins" / "XUnity.AutoTranslator").exists()
    exe = find_game_exe(game)
    info["exe"] = exe.name if exe else None
    return info


def extract_zip(zip_path: Path, dest: Path, log) -> int:
    n = 0
    with zipfile.ZipFile(zip_path) as z:
        for item in z.infolist():
            z.extract(item, dest)
            n += 1
    log("  解压 %s（%d 项）" % (zip_path.name, n))
    return n


def ensure_unity_libs(game: Path, log) -> bool:
    """补齐 IL2CPP 版 BepInEx 生成 interop 所需的 Unity 基础库。

    很多整合包里 BepInEx.cfg 的 UnityBaseLibrariesSource 指向第三方镜像，
    对非热门 Unity 版本直接 404，结果 interop 生成失败、插件全部不加载。
    这里从 BepInEx 官方 NuGet 源取对应版本，落成本地 {版本}.zip，配置改成只认本地文件。
    """
    libs = game / "BepInEx" / "unity-libs"
    cfg = game / "BepInEx" / "config" / "BepInEx.cfg"
    if not (game / "GameAssembly.dll").exists():
        return True                      # Mono 版用不上

    ver = None
    for data in game.glob("*_Data"):
        ggm = data / "globalgamemanagers"
        if not ggm.exists():
            continue
        try:
            head = ggm.read_bytes()[:8192]
        except OSError:
            continue
        m = re.search(rb"(\d{4}\.\d+\.\d+[abfp]\d+)", head)
        if m:
            ver = m.group(1).decode("ascii")
            break
    if not ver:
        log("  没能从 globalgamemanagers 读出 Unity 版本，跳过基础库；若插件全不加载，请手动放基础库。")
        return False

    short = re.sub(r"[abfp]\d+$", "", ver)
    zip_name = "%s.zip" % short
    libs.mkdir(parents=True, exist_ok=True)
    zip_path = libs / zip_name

    ok = zip_path.exists() and zip_path.stat().st_size > 20000
    if ok:
        log("  Unity %s 的基础库已存在：%s" % (ver, zip_name))
    else:
        url = ("https://nuget.bepinex.dev/v3/package/unityengine.modules/%s/"
               "unityengine.modules.%s.nupkg" % (short, short))
        log("  下载 Unity %s 基础库（BepInEx 官方源）…" % ver)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "GameHanhuaToolkit"})
            with urllib.request.urlopen(req, timeout=90) as r:
                blob = r.read()
            import io
            names = []
            with zipfile.ZipFile(io.BytesIO(blob)) as z:
                for item in z.infolist():
                    if item.filename.startswith("lib/netstandard2.0/") and item.filename.endswith(".dll"):
                        names.append(item.filename)
                        if not (libs / Path(item.filename).name).exists():
                            (libs / Path(item.filename).name).write_bytes(z.read(item))
            if not names:
                log("  下载到的包里没有程序集，放弃。")
                return False
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
                for name in names:
                    z.write(libs / Path(name).name, Path(name).name)
            log("  已写入 %d 个基础库程序集 → %s" % (len(names), zip_name))
            ok = True
        except Exception as e:                       # noqa: BLE001
            log("  下载失败：%s" % e)
            log("  办法：手动下载 %s 放进 %s，或把 BepInEx.cfg 里 UnityBaseLibrariesSource 改成可用地址。" % (zip_name, libs))

    if cfg.exists():
        try:
            text = cfg.read_text(encoding="utf-8-sig", errors="replace")
            new = re.sub(r"(?m)^(\s*UnityBaseLibrariesSource\s*=\s*).*$",
                         lambda m: m.group(1) + zip_name, text)
            if new != text:
                cfg.write_text(new, encoding="utf-8")
                log("  BepInEx.cfg：UnityBaseLibrariesSource → %s" % zip_name)
        except OSError as e:
            log("  改 BepInEx.cfg 失败：%s" % e)

    return ok


def install_font_fix(game: Path, log) -> bool:
    """放入中文字体修复插件 + 一份 TTF。

    说明：不少 IL2CPP 游戏把 AssetBundle / 系统字体相关接口裁掉了，
    XUnity 自带的 FallbackFontTextMeshPro 会直接 NRE，界面全是方块。
    HanhuaTmpFontFix 走 Font.Internal_CreateFontFromPath + TMP_FontAsset.CreateFontAsset，
    在主线程生成动态中文图集并挂到所有字体资源的 fallback 表上。
    """
    dll = res("assets/hanhua_tmpfont.dll")
    if not dll.exists():
        log("  内置字体插件缺失（assets/hanhua_tmpfont.dll），跳过")
        return False
    dst = game / "BepInEx" / "plugins" / "HanhuaTmpFontFix.dll"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(dll, dst)
    log("  已放入字体修复插件 HanhuaTmpFontFix.dll")

    font_dst = game / "hanhua_font.ttf"
    if font_dst.exists() and font_dst.stat().st_size > 1024 * 1024:
        log("  已有 hanhua_font.ttf，跳过")
        return True
    windir = Path(os.environ.get("WINDIR") or r"C:\Windows")
    for name in ("simhei.ttf", "Deng.ttf", "simkai.ttf", "simfang.ttf", "simsunb.ttf"):
        src = windir / "Fonts" / name
        if src.exists():
            shutil.copy2(src, font_dst)
            log("  已复制系统字体 %s → hanhua_font.ttf（%.1f MB）" % (name, src.stat().st_size / 1048576))
            return True
    log("  系统里没找到黑体/等线等中文字体，请自行放一个 hanhua_font.ttf 到游戏根目录")
    return False


def install_runtime(game: Path, port: int, log) -> bool:
    info = inspect_game(game)
    if not info["unity"]:
        log("这个目录不像 Unity 游戏（没找到 *_Data 或 UnityPlayer.dll），先确认路径。")
        return False
    for need in ("assets/bepinex.zip", "assets/xunity.zip", "assets/chinese_tmp_font"):
        if not res(need).exists():
            log("内置资源缺失：%s" % need)
            return False
    if not info["il2cpp"]:
        log("提示：没找到 GameAssembly.dll —— 这是 Mono 版 Unity，BepInEx 需要换成 Mono 的包，")
        log("      本 exe 内置的是 IL2CPP 包。Mono 游戏建议走「文件汉化」或手动换包。")

    log("1/8 安装 BepInEx 6（IL2CPP x64）…")
    extract_zip(res("assets/bepinex.zip"), game, log)
    log("2/8 安装 XUnity.AutoTranslator 5.6.4…")
    extract_zip(res("assets/xunity.zip"), game, log)

    log("3/8 处理多余组件…")
    rr = game / "BepInEx" / "plugins" / "XUnity.ResourceRedirector"
    if rr.exists():
        target = game / "BepInEx" / "plugins_disabled"
        target.mkdir(exist_ok=True)
        if (target / rr.name).exists():
            shutil.rmtree(rr, ignore_errors=True)
        else:
            shutil.move(str(rr), str(target / rr.name))
        log("  ResourceRedirector 已挪到 plugins_disabled（本方案用不到）")

    log("4/8 补齐 Unity 基础库（interop 生成必需）…")
    ensure_unity_libs(game, log)

    log("5/8 放中文字体（解决方块字）…")
    font_src = res("assets/chinese_tmp_font")
    font_dst = game / "chinese_tmp_font"
    if font_src.exists():
        if font_dst.exists() and font_dst.stat().st_size == font_src.stat().st_size:
            log("  已有 chinese_tmp_font，跳过")
        else:
            shutil.copy2(font_src, font_dst)
            log("  已放置 chinese_tmp_font（%.1f MB）" % (font_src.stat().st_size / 1048576))
    install_font_fix(game, log)

    log("6/8 写插件配置…")
    mode = get_mode()
    cfg_dir = game / "BepInEx" / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    ini = cfg_dir / "AutoTranslatorConfig.ini"
    if ini.exists():
        shutil.copy2(ini, ini.with_suffix(".ini.bak_%s" % time.strftime("%Y%m%d_%H%M%S")))
    ini.write_text(INI_TEMPLATE.format(port=port), encoding="utf-8")
    ensure_ini(game, port, log, mode=mode)
    if mode == "direct":
        log("  翻译方式：直连百度（中文来得快，但打字机剧情有卡的风险）")
    else:
        log("  Endpoint=CustomTranslate → http://127.0.0.1:%d/" % port)

    log("7/8 生成一键脚本…")
    cmd = ('"%s"' % sys.executable) if FROZEN else ('"%s" "%s"' % (sys.executable, res("app.py")))
    write_bat(game / "开始游戏（本地翻译）.bat",
              LAUNCH_BAT.format(cmd=cmd, port=port))
    write_bat(game / "开关汉化.bat", TOGGLE_BAT)
    log("  开始游戏（本地翻译）.bat / 开关汉化.bat 已放到游戏根目录")
    log("  启动脚本会自动体检配置、拉起服务、确认服务通了再开游戏。")
    log("8/8 完成。以后双击「开始游戏（本地翻译）.bat」即可。")
    log("  首次启动 BepInEx 要生成 interop，会慢 1~3 分钟并自动重启一次，属正常。")
    return True


def prefill_pending(game: Path):
    text_dir = game / "BepInEx" / "Translation" / "zh-CN" / "Text"
    known = 0
    if text_dir.exists():
        for p in text_dir.glob("*.txt"):
            try:
                known += sum(1 for line in p.read_text(encoding="utf-8-sig", errors="replace").splitlines()
                             if "=" in line)
            except OSError:
                pass
    return text_dir, known


# ---------------------------------------------------------------- 图形界面
def run_gui() -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    ensure_dirs()
    cfg = load_config()

    root = tk.Tk()
    root.title("%s v%s" % (APP_NAME, VERSION))
    root.geometry("980x720")
    root.minsize(860, 620)

    state = {"game": Path(cfg.get("last_game") or "") if cfg.get("last_game") else None,
             "proc": None, "port": int(cfg.get("port") or 8765)}
    q = queue.Queue()

    style = ttk.Style()
    try:
        style.theme_use("vista")
    except tk.TclError:
        pass

    head = ttk.Frame(root, padding=(12, 10, 12, 0))
    head.pack(fill="x")
    ttk.Label(head, text="游戏汉化工具箱", font=("Microsoft YaHei UI", 15, "bold")).pack(side="left")
    ttk.Label(head, text="v%s · 两套方案可选" % VERSION, foreground="#666").pack(side="left", padx=10)

    nb = ttk.Notebook(root)
    nb.pack(fill="both", expand=True, padx=12, pady=10)

    # ---------------- 设置
    tab_cfg = ttk.Frame(nb, padding=16)
    nb.add(tab_cfg, text=" 1. 设置（百度翻译） ")
    ttk.Label(tab_cfg, text="百度翻译开放平台 → 管理控制台 → 开发者信息，把 APPID 和密钥填在这里。\n"
                            "只有你自己的电脑存着它，工具不会上传到任何地方。",
              foreground="#555").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 14))
    ttk.Label(tab_cfg, text="APPID").grid(row=1, column=0, sticky="w", pady=6)
    e_appid = ttk.Entry(tab_cfg, width=48)
    e_appid.grid(row=1, column=1, sticky="w", padx=8)
    ttk.Label(tab_cfg, text="密钥").grid(row=2, column=0, sticky="w", pady=6)
    e_key = ttk.Entry(tab_cfg, width=48, show="*")
    e_key.grid(row=2, column=1, sticky="w", padx=8)
    ttk.Label(tab_cfg, text="每秒请求数").grid(row=3, column=0, sticky="w", pady=6)
    e_qps = ttk.Entry(tab_cfg, width=8)
    e_qps.grid(row=3, column=1, sticky="w", padx=8)
    ttk.Label(tab_cfg, text="标准版填 1，高级版可填 10", foreground="#888").grid(row=3, column=2, sticky="w")
    ttk.Label(tab_cfg, text="本地服务端口").grid(row=4, column=0, sticky="w", pady=6)
    e_port = ttk.Entry(tab_cfg, width=8)
    e_port.grid(row=4, column=1, sticky="w", padx=8)

    e_appid.insert(0, cfg.get("appid", ""))
    e_key.insert(0, cfg.get("key", ""))
    e_qps.insert(0, str(cfg.get("qps", 1.0)))
    e_port.insert(0, str(state["port"]))

    ttk.Label(tab_cfg, text="Ren'Py 增强").grid(row=5, column=0, sticky="w", pady=(10, 0))
    opt = ttk.Frame(tab_cfg)
    opt.grid(row=5, column=1, columnspan=2, sticky="w", padx=8, pady=(10, 0))
    var_font = tk.BooleanVar(value=bool(cfg.get("inject_font", True)))
    var_tl = tk.BooleanVar(value=bool(cfg.get("merge_tl", True)))
    ttk.Checkbutton(opt, text="自动换中文字体（不勾＝中文全是方框）",
                    variable=var_font).pack(side="left")
    ttk.Checkbutton(opt, text="合并游戏自带 tl 翻译",
                    variable=var_tl).pack(side="left", padx=12)

    def pick_font():
        p = filedialog.askopenfilename(
            title="选一款中文字体（.ttf/.ttc/.otf）",
            filetypes=[("字体文件", "*.ttf *.ttc *.otf"), ("所有文件", "*.*")])
        if p:
            c1 = load_config()
            c1["cjk_font"] = p
            save_config(c1)
            log_to(cfg_log)("已指定字体：%s" % p)

    ttk.Button(opt, text="指定字体…", command=pick_font).pack(side="left", padx=12)

    cfg_log = tk.Text(tab_cfg, height=10, wrap="word", font=("Consolas", 9))
    cfg_log.grid(row=7, column=0, columnspan=3, sticky="nsew", pady=(16, 0))
    tab_cfg.rowconfigure(7, weight=1)
    tab_cfg.columnconfigure(1, weight=1)

    def log_to(box):
        def _log(msg):
            q.put((box, str(msg)))
        return _log

    def flush():
        while True:
            try:
                box, msg = q.get_nowait()
            except queue.Empty:
                break
            box.insert("end", msg.rstrip() + "\n")
            box.see("end")

    def save_settings(quiet=False):
        c = load_config()
        c["appid"] = e_appid.get().strip()
        c["key"] = e_key.get().strip()
        try:
            c["qps"] = float(e_qps.get().strip() or 1)
        except ValueError:
            c["qps"] = 1.0
        try:
            c["port"] = int(e_port.get().strip() or 8765)
            state["port"] = c["port"]
        except ValueError:
            c["port"] = 8765
        c["inject_font"] = bool(var_font.get())
        c["merge_tl"] = bool(var_tl.get())
        c["last_game"] = str(state["game"]) if state["game"] else ""
        save_config(c)
        if not quiet:
            log_to(cfg_log)("已保存 → %s" % CONFIG_PATH)
        return c

    def test_api():
        c = save_settings(quiet=True)
        lg = log_to(cfg_log)
        if not c["appid"] or not c["key"]:
            lg("先填 APPID 和密钥。")
            return

        def work():
            from gtcore.baidu import BaiduTranslator
            tr = BaiduTranslator(c["appid"], c["key"], c.get("source_lang") or "auto",
                                 c.get("target_lang") or "zh", c.get("qps", 1.0))
            try:
                out = tr.translate_one("Hello, this is a test.")
                lg("测试结果：%s" % out)
            except Exception as e:  # noqa: BLE001
                lg("失败：%s" % e)

        threading.Thread(target=work, daemon=True).start()

    bar = ttk.Frame(tab_cfg)
    bar.grid(row=5, column=0, columnspan=3, sticky="w", pady=10)
    ttk.Button(bar, text="保存", command=save_settings).pack(side="left")
    ttk.Button(bar, text="测试接口", command=test_api).pack(side="left", padx=8)
    ttk.Label(tab_cfg, text="配置文件：%s" % CONFIG_PATH, foreground="#888").grid(
        row=6, column=0, columnspan=3, sticky="w")

    # ---------------- 文件汉化
    tab_a = ttk.Frame(nb, padding=16)
    nb.add(tab_a, text=" 2. 文件汉化（RPG / 视觉小说） ")
    ttk.Label(tab_a, text="适用于 RPG Maker（XP~MZ）、Ren'Py、文本存在 json/csv/txt 里的游戏。\n"
                          "Ren'Py 会自动做三件事：解包 .rpa、反编译只有 .rpyc 的剧本、换中文字体（不然是方框）。\n"
                          "改的是游戏文件本身，工具每次都会先做备份，随时可还原。",
              foreground="#555").grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 12))
    ttk.Label(tab_a, text="游戏目录").grid(row=1, column=0, sticky="w")
    e_dir_a = ttk.Entry(tab_a, width=70)
    e_dir_a.grid(row=1, column=1, columnspan=2, sticky="we", padx=8)
    lbl_engine = ttk.Label(tab_a, text="识别结果：—", foreground="#0a6")
    lbl_engine.grid(row=2, column=1, sticky="w", padx=8, pady=(4, 0))
    log_a = tk.Text(tab_a, height=18, wrap="word", font=("Consolas", 9))
    log_a.grid(row=4, column=0, columnspan=4, sticky="nsew", pady=(12, 0))
    tab_a.rowconfigure(4, weight=1)
    tab_a.columnconfigure(1, weight=1)

    def pick_a():
        d = filedialog.askdirectory(title="选游戏根目录（里面有 exe 的那一层）")
        if d:
            e_dir_a.delete(0, "end")
            e_dir_a.insert(0, d)
            state["game"] = Path(d)
            refresh_engine()
            save_settings(quiet=True)

    def refresh_engine():
        d = e_dir_a.get().strip()
        if not d or not Path(d).is_dir():
            lbl_engine.config(text="识别结果：—")
            return
        eng = detect_engine(Path(d))
        lbl_engine.config(text="识别结果：%s" % LABELS.get(eng, eng))

    def busy(btn_list, on):
        for b in btn_list:
            b.config(state="disabled" if on else "normal")

    def do_scan():
        d = e_dir_a.get().strip()
        lg = log_to(log_a)
        if not Path(d).is_dir():
            lg("先选游戏目录。")
            return
        btns = [b1, b2]
        busy(btns, True)

        def work():
            try:
                pipe = Pipeline(Path(d), load_config(), log=lg)
                pipe.scan()
                lg(pipe.summary())
            except Exception:  # noqa: BLE001
                lg(traceback.format_exc())
            finally:
                q.put(("__enable__", btns))

        threading.Thread(target=work, daemon=True).start()

    def do_translate():
        d = e_dir_a.get().strip()
        lg = log_to(log_a)
        c = save_settings(quiet=True)
        if not c.get("appid") or not c.get("key"):
            messagebox.showwarning(APP_NAME, "还没填百度 APPID / 密钥，先去「设置」页填好。")
            return
        if not Path(d).is_dir():
            lg("先选游戏目录。")
            return
        if not messagebox.askyesno(APP_NAME, "会改写 %s 里的文本文件（先自动备份）。继续？" % d):
            return
        btns = [b1, b2, b3]
        busy(btns, True)

        def work():
            try:
                pipe = Pipeline(Path(d), c, log=lg)
                pipe.scan()
                lg(pipe.summary())
                mapping = pipe.translate()
                if not mapping:
                    lg("没有拿到任何译文，可能是语言检测或网络问题。")
                    return
                written = pipe.apply(mapping)
                report = pipe.write_report(mapping)
                lg("写入 %d 个文件；对照表：%s" % (len(written), report))
                lg("不满意随时点「还原最近一次备份」。")
            except Exception:  # noqa: BLE001
                lg(traceback.format_exc())
            finally:
                q.put(("__enable__", btns))

        threading.Thread(target=work, daemon=True).start()

    def do_restore():
        lg = log_to(log_a)
        sessions = list_sessions()
        if not sessions:
            lg("没有备份记录。")
            return
        s = sessions[0]
        if not messagebox.askyesno(APP_NAME, "还原最近一次备份？\n%s" % s.name):
            return
        try:
            restored, removed = restore(s)
            lg("已还原 %s：%d 个文件，删除 %d 个新建文件" % (s.name, restored, removed))
        except Exception:  # noqa: BLE001
            lg(traceback.format_exc())

    row = ttk.Frame(tab_a)
    row.grid(row=3, column=0, columnspan=4, sticky="w", pady=(10, 0))
    b1 = ttk.Button(row, text="扫描文本", command=do_scan)
    b1.pack(side="left")
    b2 = ttk.Button(row, text="翻译并写入", command=do_translate)
    b2.pack(side="left", padx=8)
    b3 = ttk.Button(row, text="还原最近一次备份", command=do_restore)
    b3.pack(side="left")
    ttk.Button(tab_a, text="浏览…", command=pick_a).grid(row=1, column=3, sticky="w")

    # ---------------- 运行时汉化
    tab_b = ttk.Frame(nb, padding=16)
    nb.add(tab_b, text=" 3. 运行时汉化（Unity） ")
    ttk.Label(tab_b, text="适用于 Unity 游戏（含 IL2CPP，有 GameAssembly.dll 的那种），尤其是汉化后剧情会卡住的类型。\n"
                          "一键做完：装 BepInEx + XUnity + 中文字体 + 配好本地翻译服务 + 生成启动脚本。",
              foreground="#555").grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 12))
    ttk.Label(tab_b, text="游戏目录").grid(row=1, column=0, sticky="w")
    e_dir_b = ttk.Entry(tab_b, width=70)
    e_dir_b.grid(row=1, column=1, columnspan=2, sticky="we", padx=8)
    lbl_unity = ttk.Label(tab_b, text="检测：—", foreground="#0a6")
    lbl_unity.grid(row=2, column=1, sticky="w", padx=8, pady=(4, 0))
    log_b = tk.Text(tab_b, height=16, wrap="word", font=("Consolas", 9))
    log_b.grid(row=4, column=0, columnspan=4, sticky="nsew", pady=(12, 0))
    tab_b.rowconfigure(4, weight=1)
    tab_b.columnconfigure(1, weight=1)

    def refresh_unity():
        d = e_dir_b.get().strip()
        info = inspect_game(Path(d)) if d else {"unity": False}
        if not d:
            lbl_unity.config(text="检测：—")
        elif not info["unity"]:
            lbl_unity.config(text="检测：不像 Unity 游戏", foreground="#c60")
        else:
            lbl_unity.config(
                text="检测：Unity%s%s · 主程序 %s" % (" IL2CPP" if info["il2cpp"] else "（Mono）",
                                                 " · 已装汉化" if info["installed"] else "",
                                                 info["exe"] or "未找到"),
                foreground="#0a6")

    def pick_b():
        d = filedialog.askdirectory(title="选 Unity 游戏根目录（有 GameAssembly.dll / *_Data 那一层）")
        if d:
            e_dir_b.delete(0, "end")
            e_dir_b.insert(0, d)
            state["game"] = Path(d)
            refresh_unity()
            save_settings(quiet=True)

    def install():
        d = e_dir_b.get().strip()
        lg = log_to(log_b)
        if not Path(d).is_dir():
            lg("先选游戏目录。")
            return
        if not messagebox.askyesno(APP_NAME, "会在 %s 里写入 BepInEx / 字体 / 几个 bat，不动游戏原有文件。\n继续？" % d):
            return
        btns = [bi, bl, bo, bu]
        busy(btns, True)

        def work():
            try:
                install_runtime(Path(d), state["port"], lg)
            except Exception:  # noqa: BLE001
                lg(traceback.format_exc())
            finally:
                q.put(("__enable__", btns))
                q.put(("__unity__", None))

        threading.Thread(target=work, daemon=True).start()

    def play():
        d = e_dir_b.get().strip()
        lg = log_to(log_b)
        if not Path(d).is_dir():
            lg("先选游戏目录。")
            return
        game = Path(d)
        info = inspect_game(game)
        if not info["installed"]:
            messagebox.showwarning(APP_NAME, "这个目录还没装汉化，先点「一键安装汉化」。")
            return
        c = save_settings(quiet=True)
        if not (c.get("appid") and c.get("key")):
            if not messagebox.askyesno(APP_NAME, "还没填百度 APPID / 密钥。\n\n"
                                                "现在玩不会卡，但没翻过的句子会一直是英文。\n仍然启动吗？"):
                nb.select(tab_cfg)
                return
        else:
            n = cache_size(game)
            if n < 50 and not messagebox.askyesno(
                    APP_NAME, "译文词库几乎是空的（%d 条）。\n\n"
                              "现在进游戏，第一遍读到的都是英文，同一句第二次出现才会变中文；"
                              "剧情是一遍过的，等于看不到中文。\n\n建议先点「预翻译填充」把整部游戏翻完再玩。\n\n仍然直接启动吗？" % n):
                return
        bat = game / "开始游戏（本地翻译）.bat"
        if not bat.exists():
            lg("这个目录没有启动脚本，先点「一键安装」生成一份。")
            return
        subprocess.Popen(["cmd", "/c", str(bat)], cwd=d)
        lg("已启动：脚本会先体检配置、拉起本地翻译服务，确认服务通了才开游戏。")

    def toggle():
        d = e_dir_b.get().strip()
        bat = Path(d) / "开关汉化.bat"
        if not bat.exists():
            log_to(log_b)("先点「一键安装」。")
            return
        subprocess.Popen(["cmd", "/c", str(bat)], cwd=d)

    def uninstall():
        d = Path(e_dir_b.get().strip())
        if not d.is_dir():
            return
        if not messagebox.askyesno(APP_NAME, "删除 %s 里的汉化文件？\n（删 BepInEx / 字体 / 几个 bat / winhttp.dll，存档不动）" % d):
            return
        lg = log_to(log_b)
        for name in ("BepInEx", "dotnet", "chinese_tmp_font", "winhttp.dll", "winhttp.dll.off",
                     "doorstop_config.ini", ".doorstop_version", "开始游戏（本地翻译）.bat", "开关汉化.bat"):
            p = d / name
            try:
                if p.is_dir():
                    shutil.rmtree(p)
                elif p.exists():
                    p.unlink()
                lg("已删除 %s" % name)
            except Exception as e:  # noqa: BLE001
                lg("删不掉 %s（%s），可能游戏还开着" % (name, e))
        q.put(("__unity__", None))

    def prefill():
        d = e_dir_b.get().strip()
        lg = log_to(log_b)
        if not Path(d).is_dir():
            lg("先选游戏目录。")
            return
        c = save_settings(quiet=True)
        if not c.get("appid"):
            lg("先填 APPID / 密钥。")
            return
        btns = [bi, bp]
        busy(btns, True)

        def work():
            try:
                lg("开始预翻译（先统计，再逐批翻，可随时关窗中断）…")
                cmd = ([sys.executable] if FROZEN else [sys.executable, str(res("app.py"))]) + \
                      ["--prefill", "--game", d]
                p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, encoding="utf-8", errors="replace")
                for line in p.stdout:
                    lg(line.rstrip())
                p.wait()
                lg("预翻译结束（返回码 %s）" % p.returncode)
            except Exception:  # noqa: BLE001
                lg(traceback.format_exc())
            finally:
                q.put(("__enable__", btns))

        threading.Thread(target=work, daemon=True).start()

    def doctor():
        lg = log_to(log_b)
        d = e_dir_b.get().strip()
        if not Path(d).is_dir():
            lg("先选游戏目录。")
            return

        def work():
            try:
                cmd = ([sys.executable] if FROZEN else [sys.executable, str(res("app.py"))]) + \
                      ["--doctor", "--game", d, "--port", str(state["port"])]
                p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, encoding="utf-8", errors="replace")
                for line in p.stdout:
                    lg(line.rstrip())
                p.wait()
                q.put(("__unity__", None))
            except Exception:  # noqa: BLE001
                lg(traceback.format_exc())

        threading.Thread(target=work, daemon=True).start()

    rowb = ttk.Frame(tab_b)
    rowb.grid(row=3, column=0, columnspan=4, sticky="w", pady=(10, 0))
    bi = ttk.Button(rowb, text="一键安装汉化", command=install)
    bi.pack(side="left")
    bl = ttk.Button(rowb, text="启动游戏", command=play)
    bl.pack(side="left", padx=6)
    bp = ttk.Button(rowb, text="预翻译填充", command=prefill)
    bp.pack(side="left", padx=6)
    bo = ttk.Button(rowb, text="开关汉化", command=toggle)
    bo.pack(side="left", padx=6)
    bu = ttk.Button(rowb, text="卸载汉化", command=uninstall)
    bu.pack(side="left")
    ttk.Button(rowb, text="配置体检", command=doctor).pack(side="left", padx=6)
    ttk.Button(tab_b, text="浏览…", command=pick_b).grid(row=1, column=3, sticky="w")

    # ---------------- 翻译方式（本地优先 / 直连百度）
    rowm = ttk.LabelFrame(tab_b, text=" 翻译方式 ", padding=(10, 6))
    rowm.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(10, 0))
    v_mode = tk.StringVar(value=get_mode())

    def apply_mode():
        m = v_mode.get()
        cfg = load_config()
        cfg["mode"] = m
        save_config(cfg)
        lg = log_to(log_b)
        lg("翻译方式：%s" % MODE_LABELS[m])
        d = e_dir_b.get().strip()
        if Path(d).is_dir():
            try:
                ensure_ini(Path(d), state["port"], lg, mode=m)
            except Exception:  # noqa: BLE001
                lg(traceback.format_exc())

    ttk.Radiobutton(rowm, text="本地优先（稳，不卡）", value="local",
                    variable=v_mode, command=apply_mode).pack(side="left")
    ttk.Radiobutton(rowm, text="直连百度（中文更快，打字机剧情可能卡）", value="direct",
                    variable=v_mode, command=apply_mode).pack(side="left", padx=(16, 0))
    ttk.Label(rowm, text="切换后重新启动游戏生效；切回「本地优先」可随时消除卡顿。",
              foreground="#777").pack(side="left", padx=(16, 0))

    # ---------------- 本地服务
    tab_c = ttk.Frame(nb, padding=16)
    nb.add(tab_c, text=" 4. 本地翻译服务 ")
    ttk.Label(tab_c, text="运行时装好之后，游戏是通过 http://127.0.0.1:<端口>/ 拿译文的。\n"
                          "命中缓存 → 立刻中文；没收录 → 立刻返回英文（所以不会卡）并在后台补译。\n"
                          "平时用「启动游戏」自动拉起本服务，也可以在这里单独开关、看命中率。",
              foreground="#555").grid(row=0, column=0, columnspan=3, sticky="w")
    log_c = tk.Text(tab_c, height=20, wrap="word", font=("Consolas", 9))
    log_c.grid(row=3, column=0, columnspan=3, sticky="nsew", pady=(12, 0))
    tab_c.rowconfigure(3, weight=1)
    tab_c.columnconfigure(0, weight=1)
    lbl_srv = ttk.Label(tab_c, text="状态：未启动", foreground="#c00")
    lbl_srv.grid(row=1, column=0, sticky="w", pady=8)

    def start_srv():
        lg = log_to(log_c)
        d = e_dir_b.get().strip() or e_dir_a.get().strip()
        if not Path(d).is_dir():
            lg("先在第 2 或第 3 页选个游戏目录（服务要按它找译文目录）。")
            return
        if state["proc"] and state["proc"].poll() is None:
            lg("已经在跑了。")
            return
        save_settings(quiet=True)
        cmd = ([sys.executable] if FROZEN else [sys.executable, str(res("app.py"))]) + \
              ["--serve", "--game", d, "--port", str(state["port"])]
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, encoding="utf-8", errors="replace", bufsize=1)
        state["proc"] = p
        lbl_srv.config(text="状态：运行中 · http://127.0.0.1:%d/" % state["port"], foreground="#0a6")

        def pump():
            for line in p.stdout:
                q.put((log_c, line))
            q.put((log_c, "服务进程已退出。"))
            q.put(("__srv_stop__", None))

        threading.Thread(target=pump, daemon=True).start()

    def stop_srv():
        p = state["proc"]
        if p and p.poll() is None:
            p.terminate()
            q.put((log_c, "已停止服务。"))
        lbl_srv.config(text="状态：未启动", foreground="#c00")

    rowc = ttk.Frame(tab_c)
    rowc.grid(row=2, column=0, columnspan=3, sticky="w")
    ttk.Button(rowc, text="启动服务", command=start_srv).pack(side="left")
    ttk.Button(rowc, text="停止服务", command=stop_srv).pack(side="left", padx=8)

    # ---------------- 关于
    tab_d = ttk.Frame(nb, padding=16)
    nb.add(tab_d, text=" 关于 ")
    txt = ("%s v%s\n\n"
           "两套方案放在同一个 exe 里：\n"
           "  · 文件汉化：RPG Maker / Ren'Py / 文本在文件里 —— 直接改写并备份\n"
           "  · 运行时汉化：Unity（含 IL2CPP）—— BepInEx + XUnity + 本地翻译服务\n\n"
           "为什么 Unity 那套要多一个「本地翻译服务」：\n"
           "  带打字机（Febucci Text Animator 之类）的游戏靠“这句话打完”事件推进剧情。\n"
           "  插件遇到没翻过的句子会先塞英文，几百毫秒后把中文顶上去——打字机已经按英文字符数\n"
           "  在播了，中途换字符串，“播完”条件永远不成立。表现是 NPC 发呆、没有选项、画面能动\n"
           "  但剧情不走，日志里还一行异常都没有。服务让未收录的句子原样返回，从根上消除这次替换。\n\n"
           "v1.0.1 起的三道保险：\n"
           "  · 每次启动先体检插件配置，Endpoint / Url 被改回百度直连会自动修回来\n"
           "  · 先拉起本地翻译服务并确认真的通了，再开游戏；服务随游戏退出自动关掉\n"
           "  · 没填密钥、或词库还是空的时候会明显提醒，避免“进游戏发现全是英文”\n\n"
           "配置与备份都在这台电脑上：\n  %s\n\n"
           "免责：仅用于你拥有或有权限修改的游戏副本；请遵守当地法律与游戏授权协议，\n"
           "不要分发汉化后的游戏本体。本项目不含游戏资源与任何密钥。\n\n"
           "第三方组件：BepInEx（LGPL-2.1）、XUnity.AutoTranslator（MIT）、\n"
           "中文字体包 MoeFont for XUnity（源自开源中文字体，详见上游许可）。" % (APP_NAME, VERSION, HOME))
    ttk.Label(tab_d, text=txt, justify="left", wraplength=880).pack(anchor="w")

    def open_log():
        try:
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            LOG_FILE.touch(exist_ok=True)
            os.startfile(str(LOG_FILE))  # noqa: S606
        except Exception as e:  # noqa: BLE001
            messagebox.showinfo(APP_NAME, "日志文件：%s\n（%s）" % (LOG_FILE, e))

    ttk.Button(tab_d, text="打开运行日志", command=open_log).pack(anchor="w", pady=(14, 0))

    # ---------------- 事件循环
    def pump_queue():
        while True:
            try:
                box, msg = q.get_nowait()
            except queue.Empty:
                break
            if box == "__enable__":
                for b in msg:
                    b.config(state="normal")
                continue
            if box == "__unity__":
                refresh_unity()
                continue
            if box == "__srv_stop__":
                lbl_srv.config(text="状态：未启动", foreground="#c00")
                continue
            box.insert("end", str(msg).rstrip() + "\n")
            box.see("end")
        root.after(120, pump_queue)

    root.after(120, pump_queue)

    if state["game"] and state["game"].is_dir():
        for e in (e_dir_a, e_dir_b):
            e.insert(0, str(state["game"]))
        refresh_engine()
        refresh_unity()

    if not (cfg.get("appid") and cfg.get("key")):
        nb.select(tab_cfg)

        def _first_run():
            messagebox.showinfo(APP_NAME, "第一次用，照这个顺序走：\n\n"
                                          "1. 现在这一页填百度 APPID 和密钥，点「测试接口」，能返回中文就说明通了\n"
                                          "2. 切到「运行时汉化」，选游戏目录（有 GameAssembly.dll 那一层）→ 一键安装汉化\n"
                                          "3. 点「预翻译填充」，让它把整部游戏翻完（关窗口就停，可以分几次跑）\n"
                                          "4. 以后直接双击游戏目录里的「开始游戏（本地翻译）.bat」\n\n"
                                          "不填密钥也能进游戏：剧情不会卡住，但没翻过的句子会一直是英文。")
        root.after(400, _first_run)

    def on_close():
        stop_srv()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.mainloop()
    return 0


# ---------------------------------------------------------------- 命令行模式
def cli_serve(argv) -> int:
    sys.argv = ["service"] + argv
    import service
    return service.main()


def cli_prefill(argv) -> int:
    sys.argv = ["prefill"] + argv
    import prefill
    return prefill.main()


def cli_selftest() -> int:
    """无人值守自检：把结果同时打印并写进文件，用来验证打包后的 exe。"""
    lines = []
    def put(msg):
        lines.append(str(msg))
        print(msg, flush=True)

    put("%s v%s (frozen=%s)" % (APP_NAME, VERSION, FROZEN))
    put("python %s" % sys.version.split()[0])
    try:
        from gtcore.renpypatch import (  # noqa: F401
            FONT_PATCH_FILE, decompile_rpyc_bytes, pick_cjk_font,
            detect_font_names, unrpyc_available,
        )
        put("renpypatch import: OK")
        put("unrpyc available: %s" % unrpyc_available())
        font = pick_cjk_font(None)
        put("cjk font: %s" % font)
        put("font names demo: %s" % detect_font_names(['font "BRLNSDB.TTF"']))
    except Exception as e:  # noqa: BLE001
        put("renpypatch: FAIL %s" % e)
    try:
        from gtcore.engines import detect_engine
        put("engine detect: %s" % detect_engine(HOME if Path(HOME).is_dir() else Path(".")))
    except Exception as e:  # noqa: BLE001
        put("engine: FAIL %s" % e)
    # Unity 链路：UnityPy → PIL → astc_encoder / texture2ddecoder
    try:
        import UnityPy  # noqa: F401
        put("UnityPy import: OK")
        import PIL
        put("PIL: %s" % PIL.__version__)
        import astc_encoder  # noqa: F401
        put("astc_encoder: OK")
        import texture2ddecoder  # noqa: F401
        put("texture2ddecoder: OK")
        from gtcore.engines.unity import UnityAdapter
        put("unity adapter: %s" % UnityAdapter.name)
    except Exception as e:  # noqa: BLE001
        put("unity chain: FAIL %s: %s" % (type(e).__name__, e))
    out = HOME / "自检结果.txt"
    try:
        out.write_text("\n".join(lines), encoding="utf-8")
        put("written -> %s" % out)
    except OSError:
        pass
    return 0


def cli_scan(argv) -> int:
    """只扫描、不写入：验证某个游戏目录能被正确解析（排查报错用）。"""
    from gtcore.config import load_config
    from gtcore.pipeline import Pipeline

    if not argv:
        print("用法：游戏汉化工具箱.exe --scan <游戏目录> [--engine unity|renpy|generic]")
        return 2
    game = Path(argv[0])
    if not game.is_dir():
        print("目录不存在：%s" % game)
        return 2
    engine = argv[argv.index("--engine") + 1] if "--engine" in argv else None
    pipe = Pipeline(game, load_config(), log=lambda m: print(m, flush=True))
    units = pipe.scan(engine)
    print("引擎：%s" % pipe.stats["engine"])
    print("条目：%d（去重 %d）" % (len(units), pipe.stats["unique"]))
    for u in units[:10]:
        print("  - %s" % u.text.replace("\n", " ")[:60])
    return 0


def cli_check() -> int:
    ok = True
    print("%s v%s  (frozen=%s)" % (APP_NAME, VERSION, FROZEN))
    print("python %s" % sys.version.split()[0])
    for name in ("assets/bepinex.zip", "assets/xunity.zip", "assets/chinese_tmp_font"):
        p = res(name)
        print("  资源 %-24s %s %.1f MB" % (name, "OK" if p.exists() else "缺失",
                                          p.stat().st_size / 1048576 if p.exists() else 0))
        ok = ok and p.exists()
    try:
        from gtcore.engines import LABELS, detect_engine  # noqa: F401
        print("  引擎适配层 OK：%s" % ", ".join(sorted(set(LABELS.values()))))
    except Exception as e:  # noqa: BLE001
        print("  引擎适配层失败：%s" % e)
        ok = False

    tmp = HOME / "_check_tmp"
    tdir = tmp / "BepInEx" / "Translation" / "zh-CN" / "Text"
    tdir.mkdir(parents=True, exist_ok=True)
    (tdir / "_AutoGeneratedTranslations.txt").write_text("Hello there=你好啊\n", encoding="utf-8")
    p = subprocess.Popen([sys.executable] + ([] if FROZEN else [str(res("app.py"))]) +
                         ["--serve", "--game", str(tmp), "--port", "8799"],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding="utf-8", errors="replace")
    time.sleep(3)
    try:
        import urllib.request
        url = "http://127.0.0.1:8799/?from=en&to=zh&text=Hello%20there"
        body = urllib.request.urlopen(url, timeout=5).read().decode("utf-8")
        print("  服务命中测试：%r %s" % (body, "OK" if body.strip() == "你好啊" else "异常"))
        ok = ok and body.strip() == "你好啊"
        url2 = "http://127.0.0.1:8799/?text=Never%20seen%20line"
        body2 = urllib.request.urlopen(url2, timeout=5).read().decode("utf-8")
        print("  服务直通测试：%r %s" % (body2, "OK" if body2.strip() == "Never seen line" else "异常"))
        ok = ok and body2.strip() == "Never seen line"
    except Exception as e:  # noqa: BLE001
        print("  服务测试失败：%s" % e)
        ok = False
    finally:
        p.terminate()
    shutil.rmtree(tmp, ignore_errors=True)
    print("自检结果：%s" % ("通过" if ok else "有问题"))
    return 0 if ok else 1


def _opt(argv, name, default=None):
    if name in argv:
        i = argv.index(name)
        if i + 1 < len(argv):
            return argv[i + 1]
    return default


def _service_cmd(game: Path, port: int):
    return ([sys.executable] if FROZEN else [sys.executable, str(res("app.py"))]) + \
           ["--serve", "--game", str(game), "--port", str(port)]


def cli_launch(argv) -> int:
    """启动前先体检：配置修好 → 服务拉起并确认通了 → 才开游戏；游戏退了顺手关服务。"""
    game = Path(_opt(argv, "--game", ".")).resolve()
    port = int(_opt(argv, "--port", "8765") or 8765)
    no_start = "--no-start" in argv
    started = None

    say("=== %s v%s 启动检查 ===" % (APP_NAME, VERSION))
    if not game.is_dir():
        alert(APP_NAME, "找不到游戏目录：\n%s" % game)
        return 2
    info = inspect_game(game)
    if not info["installed"]:
        alert(APP_NAME, "这个目录还没装汉化插件。\n\n请先打开「游戏汉化工具箱」→ 运行时汉化 → 一键安装汉化，"
                        "装完再用游戏目录里的启动脚本进游戏。")
        return 3
    if not (game / "chinese_tmp_font").exists():
        say("提醒：目录里没有 chinese_tmp_font，中文可能显示成方框，重新点一次「一键安装」可以补上。")

    ensure_ini(game, port, say)                  # ← 体检 + 修复 endpoint
    mode = get_mode()

    if mode == "direct":
        say("翻译方式：直连百度（不走本机服务；中文来得快，打字机剧情可能卡）。")
    elif probe_service(port):
        say("本地翻译服务已在运行（端口 %d）。" % port)
    else:
        say("本地翻译服务没在跑，正在拉起…")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            started = subprocess.Popen(_service_cmd(game, port),
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, creationflags=flags)
        except Exception as e:  # noqa: BLE001
            say("拉起失败：%s" % e)
        for _ in range(40):
            if probe_service(port, 1.0):
                break
            if started is not None and started.poll() is not None:
                break
            time.sleep(0.5)
        if probe_service(port, 1.5):
            say("服务已就绪，进游戏后不会再出现译文迟到的卡死。")
        else:
            say("服务没起来。")
            alert(APP_NAME, "本地翻译服务没能启动。\n\n"
                            "游戏可以照常玩、剧情不会卡住，但没翻过的句子会显示英文。\n\n"
                            "常见原因：端口 %d 被占用，或被杀毒软件拦了。\n"
                            "可以先在工具箱「本地翻译服务」页手动启动确认。\n\n"
                            "日志：%s" % (port, LOG_FILE))

    if info["exe"] is None:
        alert(APP_NAME, "这个目录里没找到游戏主程序 exe，启动脚本没法用。")
        return 4
    if no_start:
        say("（--no-start）按测试模式结束，不启动游戏。")
        if started is not None and started.poll() is None:
            started.terminate()
        return 0
    say("启动游戏：%s" % info["exe"])
    try:
        proc = subprocess.Popen([str(game / info["exe"])], cwd=str(game))
    except Exception as e:  # noqa: BLE001
        alert(APP_NAME, "游戏启动失败：%s" % e)
        return 5
    proc.wait()
    if started is not None and started.poll() is None:
        # 有些游戏的主程序是个启动器，会另起进程继续跑；等几秒确认真的退了再关服务
        time.sleep(3)
        if not _proc_running(info["exe"]):
            started.terminate()
            say("游戏已退出，同时关掉本次拉起的翻译服务。")
        else:
            say("游戏窗口关了但进程还在，翻译服务先留着。")
    return 0


def _proc_running(name: str) -> bool:
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq %s" % name, "/NH"],
                             capture_output=True, text=True, timeout=10).stdout
        return name.lower() in out.lower()
    except Exception:  # noqa: BLE001
        return False


def cli_doctor(argv) -> int:
    """不启动游戏，只输出一份体检报告，方便远程排查。"""
    game = Path(_opt(argv, "--game", ".")).resolve()
    port = int(_opt(argv, "--port", "8765") or 8765)
    problems = []
    print("=== %s v%s 体检报告 ===" % (APP_NAME, VERSION), flush=True)
    print("游戏目录：%s" % game)
    if not game.is_dir():
        print("  目录不存在")
        return 2
    info = inspect_game(game)
    print("  主程序：%s" % (info["exe"] or "未找到"))
    print("  引擎：%s" % ("Unity IL2CPP" if info["il2cpp"] else ("Unity（Mono）" if info["unity"] else "不像 Unity")))
    print("  插件已装：%s" % ("是" if info["installed"] else "否"))
    print("  winhttp.dll：%s" % ("在" if (game / "winhttp.dll").exists() else "不在（汉化没启用）"))
    print("  中文字体：%s" % ("在" if (game / "chinese_tmp_font").exists() else "缺失（会显示方框）"))
    ini, fixed = ensure_ini(game, port, lambda m: print(m, flush=True))
    print("  配置文件：%s" % ini)
    print("  本次修正：%s" % ("、".join(fixed) if fixed else "无需修正"))
    print("  服务状态：%s" % ("运行中，端口 %d" % port if probe_service(port) else "未运行（启动游戏时会自动拉起）"))
    print("  译文词库：%d 条" % cache_size(game))
    c = load_config()
    has_key = bool(c.get("appid") and c.get("key"))
    print("  百度密钥：%s" % ("已填" if has_key else "未填（新句子会保持英文）"))
    if not info["installed"]:
        problems.append("插件没装：点「一键安装汉化」")
    if not (game / "chinese_tmp_font").exists():
        problems.append("字体缺失：点「一键安装汉化」补上，否则方框字")
    if not has_key:
        problems.append("密钥没填：设置页填 APPID/密钥，否则不会自动补译")
    if cache_size(game) < 50:
        problems.append("词库几乎是空的：先跑「预翻译填充」，否则第一遍是英文")
    print("结论：%s" % ("一切正常" if not problems else "；".join(problems)))
    return 0 if not problems else 1


def cli_mode(argv) -> int:
    cfg = load_config()
    if "--set" not in argv:
        print("当前翻译方式：%s（%s）" % (get_mode(cfg), MODE_LABELS[get_mode(cfg)]))
        print("用法：--mode --set <local|direct> [--game <游戏目录>] [--port 8765]")
        for k, v in MODE_LABELS.items():
            print("  %-7s %s" % (k, v))
        return 0
    want = (argv[argv.index("--set") + 1] if argv.index("--set") + 1 < len(argv) else "").strip().lower()
    if want not in MODE_LABELS:
        print("只能填 local 或 direct。")
        return 2
    cfg["mode"] = want
    save_config(cfg)
    print("翻译方式已设为：%s" % MODE_LABELS[want])
    g = _opt(argv, "--game", "")
    if g:
        port = int(_opt(argv, "--port", "8765") or 8765)
        ini, fixed = ensure_ini(Path(g), port, print, mode=want)
        print("已更新 %s（改动 %d 处）" % (ini, len(fixed)))
    else:
        print("游戏目录里的 AutoTranslatorConfig.ini 下次启动会自动按新模式体检修正。")
    return 0


def main() -> int:
    argv = sys.argv[1:]
    if argv and argv[0] == "--mode":
        return cli_mode(argv[1:])
    if argv and argv[0] == "--serve":
        return cli_serve(argv[1:])
    if argv and argv[0] == "--prefill":
        return cli_prefill(argv[1:])
    if argv and argv[0] == "--check":
        return cli_check()
    if argv and argv[0] == "--selftest":
        return cli_selftest()
    if argv and argv[0] == "--scan":
        return cli_scan(argv[1:])
    if argv and argv[0] == "--launch":
        return cli_launch(argv[1:])
    if argv and argv[0] == "--doctor":
        return cli_doctor(argv[1:])
    if argv and argv[0] == "--install-runtime":
        game = Path(argv[1])
        port = 8765
        if "--port" in argv:
            port = int(argv[argv.index("--port") + 1])
        ok = install_runtime(game, port, lambda m: print(m, flush=True))
        print("安装结果：%s" % ("成功" if ok else "失败"))
        return 0 if ok else 1
    return run_gui()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001
        _tb = traceback.format_exc()
        say(_tb)
        alert(APP_NAME, "工具出错了，详细信息已写进运行日志：\n%s\n\n%s" % (LOG_FILE, _tb[-500:]))
        sys.exit(1)
