"""游戏汉化工具 · 图形界面入口。

纯 tkinter 实现，双击「启动工具.bat」或命令行 `python 汉化工具.py` 都能开。

流程：选目录 → ①扫描（只读，不改游戏） → ②翻译并写入（自动备份） → ③导出对照表 / ④还原备份。
"""
from __future__ import annotations

import queue
import sys
import threading
import traceback
from pathlib import Path
from tkinter import (
    BOTH, END, LEFT, RIGHT, X, BooleanVar, StringVar, Tk, Toplevel, filedialog,
    messagebox,
)
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

APP_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_DIR))

from gtcore.baidu import TranslationError  # noqa: E402
from gtcore.backup import list_sessions, restore  # noqa: E402
from gtcore.config import (  # noqa: E402
    BACKUP_DIR, SOURCE_LANGS, ensure_dirs, load_config, save_config,
)
from gtcore.engines import LABELS  # noqa: E402
from gtcore.pipeline import Pipeline  # noqa: E402

ENGINE_CHOICES = [
    ("自动识别", ""),
    ("RPG Maker MV/MZ", "rpgmaker"),
    ("Ren'Py", "renpy"),
    ("Unity（实验性）", "unity"),
    ("通用文本（兜底）", "generic"),
]
ENGINE_LABEL_TO_CODE = dict(ENGINE_CHOICES)
ENGINE_CODE_TO_LABEL = {v: k for k, v in ENGINE_CHOICES}
FONT = ("Microsoft YaHei UI", 10)
PREVIEW_ROWS = 3000


class App:
    def __init__(self, root: Tk):
        self.root = root
        self.q: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.busy = False
        self.pipeline: Pipeline | None = None
        self.mapping: dict[str, str] = {}
        self.row_index: dict[str, str] = {}   # uid -> tree item
        self.confirm_var = BooleanVar(value=True)
        self.confirm_event = threading.Event()
        self.confirm_answer = False
        self.config = load_config()
        ensure_dirs()
        self._build_ui()
        self._load_into_ui()
        self.root.after(120, self._drain)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------------- 界面 ----------------
    def _build_ui(self):
        self.root.title("游戏汉化工具 · 百度翻译版")
        self.root.geometry("1080x800")
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(".", font=FONT)
        style.configure("Treeview", rowheight=24, font=("Microsoft YaHei UI", 9))
        style.configure("Treeview.Heading", font=("Microsoft YaHei UI", 9, "bold"))

        top = ttk.LabelFrame(self.root, text=" 1. 游戏目录（选含游戏 exe 的那一层文件夹） ")
        top.pack(fill=X, padx=10, pady=(10, 4))
        row = ttk.Frame(top)
        row.pack(fill=X, padx=8, pady=6)
        self.var_dir = StringVar()
        ttk.Entry(row, textvariable=self.var_dir).pack(side=LEFT, fill=X, expand=True)
        ttk.Button(row, text="浏览…", width=8, command=self._pick_dir).pack(side=LEFT, padx=6)
        self.lbl_engine = ttk.Label(row, text="引擎：未检测", width=26)
        self.lbl_engine.pack(side=LEFT)

        conf = ttk.LabelFrame(self.root, text=" 2. 百度翻译 API（开放平台控制台 → 开发者信息 里能看到） ")
        conf.pack(fill=X, padx=10, pady=4)
        g = ttk.Frame(conf)
        g.pack(fill=X, padx=8, pady=6)
        ttk.Label(g, text="APPID：").grid(row=0, column=0, sticky="w")
        self.var_appid = StringVar()
        ttk.Entry(g, textvariable=self.var_appid, width=24).grid(row=0, column=1, sticky="w")
        ttk.Label(g, text="密钥：").grid(row=0, column=2, sticky="e", padx=(14, 0))
        self.var_key = StringVar()
        ttk.Entry(g, textvariable=self.var_key, width=30, show="*").grid(row=0, column=3, sticky="w")
        ttk.Button(g, text="保存配置", width=10, command=self._save_cfg_clicked).grid(
            row=0, column=4, sticky="w", padx=(12, 0))

        ttk.Label(g, text="源语言：").grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.var_from_label = StringVar(value="自动检测")
        ttk.Combobox(g, textvariable=self.var_from_label, width=12, state="readonly",
                     values=[n for n, _ in SOURCE_LANGS]).grid(row=1, column=1, sticky="w", pady=(8, 0))

        ttk.Label(g, text="速度(次/秒)：").grid(row=1, column=2, sticky="e", padx=(14, 0), pady=(8, 0))
        self.var_qps = StringVar(value="1")
        ttk.Combobox(g, textvariable=self.var_qps, width=6, state="readonly",
                     values=["1", "2", "5", "10"]).grid(row=1, column=3, sticky="w", pady=(8, 0))
        ttk.Label(g, text="标准版填 1，高级版可填 10", foreground="#666").grid(
            row=2, column=3, sticky="w", pady=(2, 0))

        ttk.Label(g, text="引擎：").grid(row=2, column=0, sticky="w", pady=(2, 0))
        self.var_engine = StringVar(value="自动识别")
        ttk.Combobox(g, textvariable=self.var_engine, width=18, state="readonly",
                     values=[n for n, _ in ENGINE_CHOICES]).grid(row=2, column=1, sticky="w", pady=(2, 0))
        ttk.Checkbutton(g, text="写入前确认", variable=self.confirm_var).grid(
            row=2, column=2, sticky="e", padx=(14, 0), pady=(2, 0))

        btn = ttk.Frame(self.root)
        btn.pack(fill=X, padx=10, pady=8)
        self.btns = {}
        for key, text, cmd in [
            ("scan", "① 扫描文本", self._click_scan),
            ("run", "② 翻译并写入", self._click_run),
            ("report", "③ 导出对照表", self._click_report),
            ("restore", "④ 还原备份", self._click_restore),
            ("install", "安装依赖", self._click_install),
        ]:
            b = ttk.Button(btn, text=text, width=14, command=cmd)
            b.pack(side=LEFT, padx=(0, 8))
            self.btns[key] = b
        self.btn_stop = ttk.Button(btn, text="停止", width=8, state="disabled", command=self._click_stop)
        self.btn_stop.pack(side=LEFT)
        self.lbl_stat = ttk.Label(btn, text="就绪", foreground="#0a58ca")
        self.lbl_stat.pack(side=LEFT, padx=12)

        self.pb = ttk.Progressbar(self.root, mode="determinate", maximum=100)
        self.pb.pack(fill=X, padx=10)

        mid = ttk.LabelFrame(self.root, text=" 3. 文本预览（最多 3000 条，完整清单请导出对照表） ")
        mid.pack(fill=BOTH, expand=True, padx=10, pady=(8, 4))
        wrap = ttk.Frame(mid)
        wrap.pack(fill=BOTH, expand=True, padx=6, pady=6)
        cols = ("file", "loc", "src", "dst")
        self.tree = ttk.Treeview(wrap, columns=cols, show="headings", height=11)
        for c, t, w in [("file", "文件", 190), ("loc", "定位", 140),
                        ("src", "原文", 380), ("dst", "译文", 380)]:
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w")
        vs = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        hs = ttk.Scrollbar(wrap, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        hs.grid(row=1, column=0, sticky="ew")
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)

        logf = ttk.LabelFrame(self.root, text=" 运行日志 ")
        logf.pack(fill=BOTH, expand=False, padx=10, pady=(0, 10))
        self.logbox = ScrolledText(logf, height=10, font=("Consolas", 9))
        self.logbox.pack(fill=BOTH, expand=True, padx=6, pady=6)
        self.logbox.configure(state="disabled")
        self._append_log("提示：第一次用先点「① 扫描文本」，只读不写，先看看能抓到多少文本。")

    def _load_into_ui(self):
        cfg = self.config
        self.var_appid.set(cfg.get("appid", ""))
        self.var_key.set(cfg.get("key", ""))
        self.var_qps.set(str(cfg.get("qps", 1)))
        code = cfg.get("source_lang", "auto")
        for name, c in SOURCE_LANGS:
            if c == code:
                self.var_from_label.set(name)
                break
        self.var_engine.set(ENGINE_CODE_TO_LABEL.get(cfg.get("engine_override", ""), "自动识别"))
        last = cfg.get("last_game_dir", "")
        self.var_dir.set(last)
        if last:
            self._refresh_engine_hint()

    def _collect_cfg(self) -> dict:
        cfg = dict(self.config)
        cfg["appid"] = self.var_appid.get().strip()
        cfg["key"] = self.var_key.get().strip()
        cfg["source_lang"] = next(
            (c for n, c in SOURCE_LANGS if n == self.var_from_label.get()), "auto")
        cfg["target_lang"] = "zh"
        try:
            cfg["qps"] = float(self.var_qps.get())
        except ValueError:
            cfg["qps"] = 1.0
        cfg["engine_override"] = ENGINE_LABEL_TO_CODE.get(self.var_engine.get(), "")
        cfg["last_game_dir"] = self.var_dir.get().strip()
        return cfg

    def _save_cfg_clicked(self):
        self.config = self._collect_cfg()
        save_config(self.config)
        self.log("配置已保存到 config/config.json")

    # ---------------- 日志与队列 ----------------
    def log(self, msg: str):
        self.q.put(("log", str(msg)))

    def _append_log(self, msg: str):
        self.logbox.configure(state="normal")
        self.logbox.insert(END, msg + "\n")
        self.logbox.see(END)
        self.logbox.configure(state="disabled")

    def _drain(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self._append_log(payload)
                elif kind == "progress":
                    done, total, msg = payload
                    self.pb.configure(maximum=max(total, 1), value=done)
                    self.lbl_stat.configure(text=msg)
                elif kind == "status":
                    self.lbl_stat.configure(text=payload)
                elif kind == "error":
                    self._append_log("出错：%s" % payload)
                    self.lbl_stat.configure(text="出错")
                    messagebox.showerror("出错了", payload)
                elif kind == "scan_done":
                    self._on_scan_done(*payload)
                elif kind == "mapping":
                    self._on_mapping(*payload)
                elif kind == "ask_confirm":
                    self._on_ask_confirm(*payload)
                elif kind == "run_done":
                    self._on_run_done(*payload)
                elif kind == "idle":
                    self._set_busy(False)
        except queue.Empty:
            pass
        self.root.after(120, self._drain)

    def _set_busy(self, busy: bool):
        self.busy = busy
        state = "disabled" if busy else "normal"
        for k in ("scan", "run", "report", "restore", "install"):
            self.btns[k].configure(state=state)
        self.btn_stop.configure(state="normal" if busy else "disabled")

    # ---------------- 线程 ----------------
    def _start(self, fn, *args):
        if self.busy:
            return
        self.cancel.clear()
        self.confirm_event.clear()
        self._set_busy(True)
        threading.Thread(target=self._worker, args=(fn, args), daemon=True).start()

    def _worker(self, fn, args):
        try:
            fn(*args)
        except TranslationError as e:
            self.q.put(("error", str(e.msg if getattr(e, "fatal", False) else e)))
        except Exception as e:  # noqa: BLE001
            self.q.put(("log", traceback.format_exc(limit=8)))
            self.q.put(("error", str(e)))
        finally:
            self.q.put(("idle", None))

    # ---------------- 选择目录 ----------------
    def _pick_dir(self):
        d = filedialog.askdirectory(title="选择游戏目录（含 exe 的那一层）")
        if d:
            self.var_dir.set(d)
            self._refresh_engine_hint()

    def _refresh_engine_hint(self):
        path = Path(self.var_dir.get().strip())
        if not path.is_dir():
            self.lbl_engine.configure(text="引擎：目录不存在")
            return
        from gtcore.engines import detect_engine

        self.lbl_engine.configure(text="引擎：%s" % LABELS.get(detect_engine(path), "未知"))

    def _game_dir(self) -> Path | None:
        raw = self.var_dir.get().strip()
        if not raw:
            messagebox.showwarning("提示", "请先选择游戏目录")
            return None
        path = Path(raw)
        if not path.is_dir():
            messagebox.showwarning("提示", "目录不存在：%s" % raw)
            return None
        return path

    def _new_pipeline(self, game_dir: Path) -> Pipeline:
        return Pipeline(
            game_dir,
            self._collect_cfg(),
            log=self.log,
            progress=lambda d, t, m: self.q.put(("progress", (d, t, m))),
            cancel=self.cancel,
        )

    # ---------------- ① 扫描 ----------------
    def _click_scan(self):
        game_dir = self._game_dir()
        if not game_dir:
            return
        self.config = self._collect_cfg()
        save_config(self.config)
        self.tree.delete(*self.tree.get_children())
        self.row_index.clear()
        self.pb.configure(value=0)
        self.q.put(("status", "正在扫描文本…"))
        self._start(self._do_scan, game_dir)

    def _do_scan(self, game_dir: Path):
        pipe = self._new_pipeline(game_dir)
        pipe.scan()
        self.q.put(("scan_done", (pipe, pipe.units)))

    def _on_scan_done(self, pipe: Pipeline, units):
        self.pipeline = pipe
        self.mapping = {}
        self.row_index.clear()
        for u in units[:PREVIEW_ROWS]:
            item = self.tree.insert("", END, values=(
                pipe.adapter.rel(u.file) if pipe.adapter else u.file.name,
                u.locator, u.text[:200], ""))
            self.row_index[u.uid] = item
        self.lbl_engine.configure(text="引擎：%s" % pipe.stats["engine"])
        msg = "扫描完成：%d 条文本（去重 %d）" % (len(units), pipe.stats["unique"])
        self.lbl_stat.configure(text=msg)
        self.log(msg)

    # ---------------- ② 翻译并写入 ----------------
    def _click_run(self):
        game_dir = self._game_dir()
        if not game_dir:
            return
        if not self.var_appid.get().strip() or not self.var_key.get().strip():
            messagebox.showwarning("缺少密钥", "请先填写百度翻译的 APPID 和密钥（填完点保存配置）")
            return
        self.config = self._collect_cfg()
        save_config(self.config)
        self.pb.configure(value=0)
        self.q.put(("status", "正在准备…"))
        self._start(self._do_run, game_dir)

    def _do_run(self, game_dir: Path):
        pipe = self.pipeline
        if pipe is None or Path(pipe.game_dir) != game_dir:
            pipe = self._new_pipeline(game_dir)
            pipe.scan()
            self.q.put(("scan_done", (pipe, pipe.units)))
        self.q.put(("status", "正在翻译…"))
        mapping = pipe.translate()
        self.q.put(("mapping", (pipe, mapping)))
        if self.cancel.is_set():
            self.q.put(("run_done", (pipe, [], None, True)))
            return
        if not mapping:
            self.q.put(("run_done", (pipe, [], None, False)))
            return
        touched = sorted({u.file for u in pipe.units if u.uid in mapping})
        if self.confirm_var.get():
            rels = [pipe.adapter.rel(p) for p in touched]
            self.q.put(("ask_confirm", (rels,)))
            self.confirm_event.wait()
            if not self.confirm_answer:
                self.q.put(("run_done", (pipe, [], None, True)))
                return
        self.q.put(("status", "正在备份并写入…"))
        written = pipe.apply(mapping)
        report = pipe.write_report(mapping)
        self.q.put(("run_done", (pipe, written, report, False)))

    def _on_mapping(self, pipe: Pipeline, mapping: dict):
        self.pipeline = pipe
        self.mapping = mapping
        for uid, item in self.row_index.items():
            new = mapping.get(uid)
            if not new:
                continue
            vals = list(self.tree.item(item, "values"))
            if len(vals) >= 4:
                vals[3] = new[:200]
                self.tree.item(item, values=vals)
        self.log(pipe.summary())

    def _on_ask_confirm(self, rels: list[str]):
        preview = "\n".join(rels[:12]) + ("\n…" if len(rels) > 12 else "")
        self.confirm_answer = messagebox.askyesno(
            "确认写入",
            "将改写 %d 个文件：\n\n%s\n\n原件会自动备份到 backups 目录，可随时点「④ 还原备份」。要继续吗？"
            % (len(rels), preview),
        )
        self.confirm_event.set()

    def _on_run_done(self, pipe, written, report, cancelled):
        if cancelled:
            self.lbl_stat.configure(text="已取消，未写入任何文件")
            self.log("已取消，游戏文件没有改动")
            return
        if not written:
            self.lbl_stat.configure(text="没有可写入的改动")
            self.log("没有可写入的改动")
            return
        self.lbl_stat.configure(text="完成：写入 %d 个文件" % len(written))
        self.log("写入完成：%d 个文件；对照表：%s" % (len(written), report))
        messagebox.showinfo(
            "完成",
            "已写入 %d 个文件。\n\n对照表：\n%s\n\n如果游戏里显示异常，点「④ 还原备份」即可回到原样。"
            % (len(written), report),
        )

    # ---------------- ③ 对照表 ----------------
    def _click_report(self):
        if not self.pipeline:
            messagebox.showinfo("提示", "先点「① 扫描文本」")
            return
        path = self.pipeline.write_report(self.mapping)
        self.log("对照表：%s" % path)
        self.lbl_stat.configure(text="对照表已导出")
        messagebox.showinfo("完成", "已导出：\n%s" % path)

    # ---------------- ④ 还原 ----------------
    def _click_restore(self):
        sessions = list_sessions()
        if not sessions:
            messagebox.showinfo("提示", "还没有任何备份记录（备份只在真正写入前生成）")
            return
        picker = PickerDialog(self.root, [p.name for p in sessions])
        self.root.wait_window(picker.top)
        if picker.result is None:
            return
        target = sessions[picker.index]
        if not messagebox.askyesno(
            "确认还原",
            "把 %s 备份的原件写回游戏目录，并删除当时新建的文件。继续？" % target.name):
            return
        try:
            restored, removed = restore(target)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("还原失败", str(e))
            return
        msg = "还原 %d 个文件，删除 %d 个新建文件" % (restored, removed)
        self.log(msg)
        self.lbl_stat.configure(text=msg)
        messagebox.showinfo("完成", msg)

    # ---------------- 安装依赖 ----------------
    def _click_install(self):
        if not messagebox.askyesno(
            "安装依赖",
            "用当前 Python 安装 UnityPy（读 Unity 资源用，约 20MB，需要联网）。\n\n"
            "当前解释器：\n%s\n\n继续？" % sys.executable):
            return
        self._start(self._do_install)

    def _do_install(self):
        import importlib
        import subprocess

        self.log("正在安装 UnityPy，解释器：%s" % sys.executable)
        self.q.put(("status", "正在安装依赖…"))
        proc = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--upgrade", "UnityPy"],
            capture_output=True, text=True, encoding="utf-8", errors="replace")
        out = (proc.stdout or "").strip().splitlines()
        err = (proc.stderr or "").strip().splitlines()
        for line in out[-5:]:
            self.log(line)
        if proc.returncode != 0:
            for line in err[-8:]:
                self.log(line)
            raise RuntimeError(
                "安装失败（pip 返回 %s）。可手动执行：\n%s -m pip install UnityPy" % (
                    proc.returncode,
                    ('& "%s"' % sys.executable) if " " in sys.executable else sys.executable))
        importlib.invalidate_caches()
        for name in [k for k in list(sys.modules) if k.startswith("UnityPy")]:
            del sys.modules[name]
        try:
            import UnityPy  # noqa: PLC0415

            ver = getattr(UnityPy, "__version__", "?")
            self.log("安装完成，UnityPy %s 可用，现在可以点「① 扫描文本」了。" % ver)
            self.q.put(("status", "依赖就绪"))
        except Exception as e:  # noqa: BLE001
            self.log("装完但仍导入失败：%s: %s" % (type(e).__name__, e))
            self.q.put(("status", "依赖导入失败"))

    def _click_stop(self):
        self.cancel.set()
        self.confirm_answer = False
        self.confirm_event.set()
        self._append_log("已请求停止：等当前这批接口请求返回后停下，进度已存进本地记忆库。")

    def _on_close(self):
        try:
            self.config = self._collect_cfg()
            save_config(self.config)
        except Exception:
            pass
        self.root.destroy()


class PickerDialog:
    """备份列表选择窗。"""

    def __init__(self, parent, names: list[str]):
        self.result = None
        self.index = 0
        self.top = Toplevel(parent)
        self.top.title("选择要还原的备份")
        self.top.geometry("470x380")
        self.top.transient(parent)
        ttk.Label(self.top, text="备份时间（新的在上面）：", font=FONT).pack(anchor="w", padx=10, pady=(10, 4))
        self.listbox = ttk.Treeview(self.top, columns=("name",), show="headings", height=12)
        self.listbox.heading("name", text="备份目录")
        self.listbox.column("name", width=430, anchor="w")
        for n in names:
            self.listbox.insert("", "end", values=(n,))
        kids = self.listbox.get_children()
        if kids:
            self.listbox.selection_set(kids[0])
        self.listbox.pack(fill=BOTH, expand=True, padx=10)
        bar = ttk.Frame(self.top)
        bar.pack(fill=X, padx=10, pady=10)
        ttk.Button(bar, text="取消", command=self._cancel).pack(side=RIGHT)
        ttk.Button(bar, text="确定还原", command=self._ok).pack(side=RIGHT, padx=8)
        self.top.grab_set()

    def _ok(self):
        sel = self.listbox.selection()
        if sel:
            self.index = self.listbox.index(sel[0])
        self.result = True
        self.top.destroy()

    def _cancel(self):
        self.result = None
        self.top.destroy()


def main():
    root = Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
