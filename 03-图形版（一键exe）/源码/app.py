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
import zipfile
from pathlib import Path

APP_NAME = "游戏汉化工具箱"
VERSION = "1.0.0"

HOME = Path(os.environ.get("GAMEHANHUA_HOME") or (Path(os.environ.get("APPDATA") or Path.home()) / "GameHanhuaToolkit"))
HOME.mkdir(parents=True, exist_ok=True)
os.environ["GAMEHANHUA_HOME"] = str(HOME)          # 让 gtcore 把配置 / 备份 / 输出都放到这里

FROZEN = bool(getattr(sys, "_MEIPASS", None))

# windowed 打包时没有控制台：把 fd 1 接回来，--serve / --prefill 的日志才能被父进程读到
if sys.stdout is None:
    try:
        sys.stdout = open(1, "w", encoding="utf-8", errors="replace", closefd=False)
    except Exception:  # noqa: BLE001
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = sys.stdout
for _s in (sys.stdout, sys.stderr):          # 统一 UTF-8，避免 GUI 读子进程日志变乱码
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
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
FallbackFontTextMeshPro=chinese_tmp_font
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

[Files]
Directory=Translation/{{Lang}}/Text
"""

LAUNCH_BAT = """@echo off
chcp 936 >nul
cd /d "%~dp0"
start "{title}-本地翻译服务(别关)" /min "{exe}" --serve --game "%~dp0." --port {port}
ping -n 4 127.0.0.1 >nul
start "" "%~dp0{game_exe}"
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

    log("1/6 安装 BepInEx 6（IL2CPP x64）…")
    extract_zip(res("assets/bepinex.zip"), game, log)
    log("2/6 安装 XUnity.AutoTranslator 5.6.4…")
    extract_zip(res("assets/xunity.zip"), game, log)

    log("3/6 处理多余组件…")
    rr = game / "BepInEx" / "plugins" / "XUnity.ResourceRedirector"
    if rr.exists():
        target = game / "BepInEx" / "plugins_disabled"
        target.mkdir(exist_ok=True)
        if (target / rr.name).exists():
            shutil.rmtree(rr, ignore_errors=True)
        else:
            shutil.move(str(rr), str(target / rr.name))
        log("  ResourceRedirector 已挪到 plugins_disabled（本方案用不到）")

    log("4/6 放中文字体（解决方块字）…")
    font_src = res("assets/chinese_tmp_font")
    font_dst = game / "chinese_tmp_font"
    if font_dst.exists() and font_dst.stat().st_size == font_src.stat().st_size:
        log("  已有 chinese_tmp_font，跳过")
    else:
        shutil.copy2(font_src, font_dst)
        log("  已放置 chinese_tmp_font（%.1f MB）" % (font_src.stat().st_size / 1048576))

    log("5/6 写插件配置…")
    cfg_dir = game / "BepInEx" / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    ini = cfg_dir / "AutoTranslatorConfig.ini"
    if ini.exists():
        shutil.copy2(ini, ini.with_suffix(".ini.bak_%s" % time.strftime("%Y%m%d_%H%M%S")))
    ini.write_text(INI_TEMPLATE.format(port=port), encoding="utf-8")
    log("  Endpoint=CustomTranslate → http://127.0.0.1:%d/" % port)

    log("6/6 生成一键脚本…")
    exe = sys.executable if FROZEN else res("app.py")
    game_exe = info["exe"] or "Game.exe"
    write_bat(game / "开始游戏（本地翻译）.bat",
              LAUNCH_BAT.format(title=APP_NAME, exe=exe, port=port, game_exe=game_exe))
    write_bat(game / "开关汉化.bat", TOGGLE_BAT)
    log("  开始游戏（本地翻译）.bat / 开关汉化.bat 已放到游戏根目录")
    log("完成。以后双击「开始游戏（本地翻译）.bat」即可。")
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
        bat = Path(d) / "开始游戏（本地翻译）.bat"
        if not bat.exists():
            lg("先点「一键安装」，会生成启动脚本。")
            return
        subprocess.Popen(["cmd", "/c", str(bat)], cwd=d)
        lg("已启动：服务窗口最小化在任务栏，玩的时候别关它。")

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
    ttk.Button(tab_b, text="浏览…", command=pick_b).grid(row=1, column=3, sticky="w")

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
           "配置与备份都在这台电脑上：\n  %s\n\n"
           "免责：仅用于你拥有或有权限修改的游戏副本；请遵守当地法律与游戏授权协议，\n"
           "不要分发汉化后的游戏本体。本项目不含游戏资源与任何密钥。\n\n"
           "第三方组件：BepInEx（LGPL-2.1）、XUnity.AutoTranslator（MIT）、\n"
           "中文字体包 MoeFont for XUnity（源自开源中文字体，详见上游许可）。" % (APP_NAME, VERSION, HOME))
    ttk.Label(tab_d, text=txt, justify="left", wraplength=880).pack(anchor="w")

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


def main() -> int:
    argv = sys.argv[1:]
    if argv and argv[0] == "--serve":
        return cli_serve(argv[1:])
    if argv and argv[0] == "--prefill":
        return cli_prefill(argv[1:])
    if argv and argv[0] == "--check":
        return cli_check()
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
    sys.exit(main())
