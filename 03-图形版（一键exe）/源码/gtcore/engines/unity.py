"""Unity 适配器（实验性，依赖第三方库 UnityPy）。

Unity 游戏的可翻译文本大多躺在 TextAsset 里（.txt / .csv / .json / .bytes），
.TextAsset 就是“打进资源包的文本文件”，改它不影响贴图和代码。

用法前提：pip install UnityPy
  * TextAsset 单行 -> 整条翻译
  * 多行文本     -> 逐行翻译（自动识别 "key,value" 形式的本地化表，只翻 value）
  * 其他资源（贴图上的美术字、MonoBehaviour 里的字符串）暂不处理
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..textutil import looks_translatable
from .base import EngineAdapter, TextUnit

ASSET_EXTS = {".assets", ".bundle", ".unity3d", ".resource", ".bytes"}
# Unity 2020+ 的场景文件没有扩展名（level0、level1…），必须单独收进来
SKIP_SUFFIX = {".ress", ".resource", ".dll", ".json", ".txt", ".config", ".info",
               ".dm", ".bin", ".xml", ".exe", ".pdb", ".log", ".ini", ".bat"}
MAX_TEXTASSET_BYTES = 1_500_000
KEY_LINE_RE = re.compile(r"^([A-Za-z0-9_.\-]{1,48})([,\t;])(.*)$")


def detect(game_dir: Path) -> int:
    g = Path(game_dir)
    data_dirs = [d for d in g.glob("*_Data") if d.is_dir()]
    for d in data_dirs:
        if (d / "globalgamemanagers").exists() or (d / "data.unity3d").exists():
            return 88
        if list(d.glob("*.assets")):
            return 82
    if (g / "UnityPlayer.dll").exists():
        return 55
    return 0


class _Doc:
    """一个 TextAsset 的内存副本。"""

    def __init__(self, path: Path, env, data, text: str):
        self.path = path
        self.env = env
        self.data = data
        self.original = text
        self.raw_lines = text.split("\n")
        self.replacements: dict[int, str] = {}
        self.table_mode = self._detect_table()
        self.key = (path, "")

    def _detect_table(self) -> bool:
        candidates = 0
        total = 0
        keys = set()
        for line in self.raw_lines:
            s = line.rstrip("\r")
            if not s.strip():
                continue
            total += 1
            m = KEY_LINE_RE.match(s)
            if m and " " not in m.group(1):
                candidates += 1
                keys.add(m.group(1))
        if total < 2:
            return False
        return candidates / total >= 0.6 and len(keys) >= total * 0.6

    def render(self) -> str:
        if not self.replacements:
            return self.original
        out = []
        for idx, line in enumerate(self.raw_lines):
            if idx not in self.replacements:
                out.append(line)
                continue
            cr = "\r" if line.endswith("\r") else ""
            s = line.rstrip("\r")
            new_body = self.replacements[idx]
            if self.table_mode:
                m = KEY_LINE_RE.match(s)
                if m:
                    out.append(m.group(1) + m.group(2) + new_body + cr)
                    continue
            out.append(new_body + cr)
        return "\n".join(out)


class UnityAdapter(EngineAdapter):
    name = "unity"
    label = "Unity"

    def __init__(self, game_dir, config=None, log=None):
        super().__init__(game_dir, config, log)
        self._docs: dict[Path, _Doc] = {}
        self._changed: set[Path] = set()
        self._unitypy = None

    def _load_unitypy(self):
        if self._unitypy is None:
            try:
                import UnityPy  # noqa: PLC0415

                self._unitypy = UnityPy
            except Exception as exc:  # noqa: BLE001 - 缺包或依赖 DLL 加载失败
                import sys

                frozen = bool(getattr(sys, "frozen", False))
                if frozen:
                    raise RuntimeError(
                        "Unity 资源库加载失败（打包版缺依赖）。\n\n"
                        "当前程序：%s\n"
                        "原因：%s: %s\n\n"
                        "这是发行版自身的打包问题，装 pip 包修不了。\n"
                        "请到 GitHub 下载 v1.0.4 或更新版本：\n"
                        "https://github.com/qazxsw143/game-hanhua-toolkit/releases\n\n"
                        "急着用可以先换成源码版运行：python app.py"
                        % (sys.executable, type(exc).__name__, exc)
                    ) from exc
                raise RuntimeError(
                    "缺 UnityPy，无法读 Unity 资源。\n\n"
                    "当前解释器：%s\n"
                    "原因：%s: %s\n\n"
                    "点界面下方的「安装依赖」自动装，或手动执行：\n"
                    "%s -m pip install UnityPy"
                    % (
                        sys.executable,
                        type(exc).__name__,
                        exc,
                        '& "%s"' % sys.executable if " " in sys.executable else sys.executable,
                    )
                ) from exc
        return self._unitypy

    def _asset_files(self) -> list[Path]:
        files: list[Path] = []
        data_dirs = [d for d in self.game_dir.glob("*_Data") if d.is_dir()]
        if not data_dirs:
            return files
        for data_dir in data_dirs:
            for p in data_dir.iterdir():
                if p.is_file() and p.suffix.lower() not in SKIP_SUFFIX:
                    files.append(p)
            for ext in ASSET_EXTS:
                files.extend(sorted(data_dir.rglob("*%s" % ext)))
            sa = data_dir / "StreamingAssets"
            if sa.is_dir():
                for p in sa.rglob("*"):
                    if p.is_file() and p.suffix.lower() in (".bundle", ".unity3d", ".assets"):
                        files.append(p)
        seen = set()
        uniq = []
        for f in files:
            key = str(f).lower()
            if key in seen or not f.is_file():
                continue
            seen.add(key)
            uniq.append(f)
        return uniq

    # ---------------- 扫描 ----------------
    def scan(self) -> list[TextUnit]:
        UnityPy = self._load_unitypy()
        units: list[TextUnit] = []
        max_len = int(self.config.get("max_text_length", 500))
        src = self.config.get("source_lang", "auto")
        extra = self.config.get("extra_skip_regex") or []

        files = self._asset_files()
        self.log("待解析资源文件 %d 个" % len(files))
        textasset_count = 0
        mono_total = 0
        typetree_ok = 0
        read_fail = 0
        for path in files:
            try:
                env = UnityPy.load(str(path))
            except Exception as e:  # noqa: BLE001
                continue
            rel = self.rel(path)
            mono_checked = 0
            for obj in env.objects:
                if obj.type.name == "MonoBehaviour":
                    mono_total += 1
                    if mono_checked < 5:  # 抽样看类型信息有没有被剥离
                        mono_checked += 1
                        try:
                            obj.read_typetree()
                            typetree_ok += 1
                        except Exception:  # noqa: BLE001
                            pass
                    continue
                if obj.type.name != "TextAsset":
                    continue
                try:
                    data = obj.read()
                    text = getattr(data, "m_Script", None)
                    name = getattr(data, "m_Name", "") or ""
                except Exception as e:  # noqa: BLE001 - 单个对象坏了不影响整体
                    if read_fail < 3:
                        read_fail += 1
                        self.log(
                            "读取 TextAsset 失败（path_id=%s）：%s: %s"
                            % (getattr(obj, "path_id", "?"), type(e).__name__, e)
                        )
                    continue
                if isinstance(text, bytes):
                    try:
                        text = text.decode("utf-8-sig")
                    except UnicodeDecodeError:
                        continue
                if not isinstance(text, str) or not text.strip():
                    continue
                if len(text.encode("utf-8", "ignore")) > MAX_TEXTASSET_BYTES:
                    self.log("跳过超大 TextAsset %s（%s）" % (name, rel))
                    continue
                textasset_count += 1
                key = (path, getattr(obj, "path_id", name))
                doc = _Doc(path, env, data, text)
                doc.key = key
                doc.asset_name = name
                self._docs[key] = doc
                self._build_units(doc, rel, name, units, max_len, src, extra)
        self.log("解析到 %d 个 TextAsset，提取 %d 条文本" % (textasset_count, len(units)))
        if textasset_count == 0:
            self.log("这个 Unity 游戏里没有可改的 TextAsset。")
            if mono_total:
                self.log(
                    "资源里有 %d 个 MonoBehaviour，抽检 %d 个成分能读到字段（类型信息%s）。"
                    % (mono_total, typetree_ok,
                       "完整" if typetree_ok >= 3 else "基本被剥离")
                )
            self.log(
                "说明：IL2CPP 发行的 Unity 游戏，对白往往编译进 GameAssembly.dll 或裸序列化对象，"
                "改资源文件需要精确类型信息，剥离后不可行。这类游戏建议走运行时翻译："
                "BepInEx + XUnity.AutoTranslator（可接入百度翻译），显示时替换，不动资源。"
            )
        self.units = units
        return units

    def _build_units(self, doc: _Doc, rel, name, units, max_len, src, extra):
        lines = doc.raw_lines
        single = len(lines) == 1
        for idx, line in enumerate(lines):
            s = line.rstrip("\r")
            if not s.strip():
                continue
            body = s
            if doc.table_mode and not single:
                m = KEY_LINE_RE.match(s)
                if m:
                    body = m.group(3)
            body = _unquote(body)
            if not looks_translatable(body, src, "zh", max_len, extra):
                continue
            units.append(
                TextUnit(
                    uid="%s|%s|%d" % (rel, name, idx),
                    file=doc.path,
                    locator="%s 第 %d 行" % (name or doc.path.name, idx + 1),
                    text=body,
                    context=(name or "")[:60],
                    extra={"doc_key": doc.key, "line": idx},
                )
            )

    # ---------------- 写回 ----------------
    def set_text(self, unit: TextUnit, text: str) -> None:
        doc = self._docs.get(unit.extra.get("doc_key"))
        if doc is None:
            return
        idx = unit.extra.get("line")
        original_line = doc.raw_lines[idx]
        quoted = original_line.strip().startswith('"')
        doc.replacements[idx] = _requote(text, quoted) if quoted else text
        self._changed.add(doc.path)

    def outputs(self) -> list[Path]:
        return sorted(self._changed)

    def save(self) -> list[Path]:
        written = []
        by_path: dict[Path, list[_Doc]] = {}
        for doc in self._docs.values():
            if doc.replacements:
                by_path.setdefault(doc.path, []).append(doc)
        for path, docs in by_path.items():
            try:
                for doc in docs:
                    new_text = doc.render()
                    try:
                        doc.data.m_Script = new_text
                    except Exception:
                        doc.data.m_Script = new_text.encode("utf-8")
                    doc.data.save()
                raw = docs[0].env.file.save()
                if isinstance(raw, str):
                    raw = raw.encode("utf-8")
                path.write_bytes(raw)
                written.append(path)
            except Exception as e:  # noqa: BLE001
                self.log("保存失败 %s：%s" % (self.rel(path), e))
        self.log("写回 %d 个 Unity 资源文件" % len(written))
        return written


def _unquote(s: str) -> str:
    t = s.strip()
    if len(t) >= 2 and t[0] == '"' and t[-1] == '"':
        return t[1:-1].replace('""', '"')
    return s


def _requote(text: str, quoted: bool) -> str:
    if not quoted:
        return text
    escaped = text.replace('"', '""')
    return '"%s"' % escaped
