"""Ren'Py 适配器。

Ren'Py 的玩家可见文字只出现在很有限的几种位置，其余双引号里的东西都是“代码参数”：
    e "这是对白"                  # 角色对白
    "这是旁白"                    # 旁白
    menu:                        # 选项
        "选项一":
    textbutton _("开始")          # 界面文字（用 _() 显式标记可翻译）

早期版本靠“行首关键字黑名单”猜，结果把资源名、屏幕名、字典键、ConditionSwitch
的判断式一起翻了，直接把游戏改坏（比如 Play("hovered") 变成 Play("悬停")，
"persistent.date=='sof_Park'" 里的单引号被译成全角引号导致 SyntaxError）。

现在的规则是白名单 + 结构校验，宁可少翻，绝不动代码：
  1. 只在“括号深度为 0”的行上动手——多行函数调用的续行整行跳过；
  2. 只认三种形态：整行就是对白、menu: 块里的选项、_("...") 里的界面文字；
  3. 行首关键字是 play/show/scene/$/label 等代码指令时一律跳过；
  4. 写回前逐行校验：引号外的内容必须一字不差，结构不对就放弃这个文件。

.rpy 可能被打包进 .rpa。Ren'Py 的加载优先级是“散文件 > 归档”，
所以从归档里抽出剧本、翻译后写成同路径的散 .rpy 就能覆盖，原归档不用动。
"""
from __future__ import annotations

import pickle
import re
import zlib
from pathlib import Path

from ..textutil import PLACEHOLDER_RE, looks_translatable
from .base import EngineAdapter, TextUnit

# 行首出现这些词，说明这行的双引号里是资源名/参数，不是对白
CODE_KEYWORDS = {
    "play", "queue", "stop", "show", "scene", "hide", "with", "voice", "image",
    "define", "transform", "init", "python", "label", "jump", "call", "menu",
    "style", "screen", "text", "window", "frame", "add", "vbox", "hbox", "fixed",
    "grid", "viewport", "drag", "if", "elif", "else", "while", "for", "return",
    "pause", "camera", "renpy", "translate", "default", "layeredimage", "at", "on",
    "use", "has", "key", "timer", "nvl", "side", "showif", "null", "bar", "imagemap",
    "hotspot", "input", "button", "imagebutton", "nearrect", "sensitive", "action",
    "background", "xpos", "ypos", "xsize", "ysize", "spacing", "padding", "anchor",
    "align", "area", "pos", "size", "color", "font", "outlines", "kerning",
    "line_spacing", "style_prefix", "config", "persistent", "store", "class",
    "early", "window_auto", "mouse", "old", "new", "textbutton", "cost", "properties",
    "translate_string", "strings", "build", "custom_bar", "selected",
}

ASSET_SUFFIX_RE = re.compile(
    r"\.(png|jpg|jpeg|webp|ogg|mp3|wav|opus|mp4|webm|rpy|rpyc|ttf|otf|json|txt)$", re.I
)

_Q = r'(?P<txt>(?:[^"\\]|\\.)*)'
# 整行就是对白：可选的角色名/表情词 + "文本" + 可选的 with 从句
SAY_RE = re.compile(
    r'^\s*(?P<pre>(?:[A-Za-z_][A-Za-z0-9_]*[ \t]+)*)"' + _Q +
    r'"(?P<post>[ \t]*(?:with[ \t]+[A-Za-z_.]+[ \t]*)?)[ \t]*$'
)
# menu: 块里的选项："文本":
CHOICE_RE = re.compile(r'^\s*"' + _Q + r'"[ \t]*:[ \t]*$')
# 界面上的可翻译文字：_("文本")
UI_CALL_RE = re.compile(r'_\("' + _Q + r'"\)')
# 引号内的内容（用于“引号外必须不变”的校验）
QUOTED_RE = re.compile(r'"(?:[^"\\]|\\.)*"')
UNESCAPED_QUOTE_RE = re.compile(r'(?<!\\)"')

FIRST_WORD_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)")


def detect(game_dir: Path) -> int:
    g = Path(game_dir)
    if (g / "game").is_dir() and ((g / "renpy").is_dir() or list(g.glob("*.rpa"))):
        return 90
    if (g / "game").is_dir() and list(g.glob("game/*.rpa")):
        return 85
    if (g / "renpy").is_dir() and (g / "game").is_dir():
        return 80
    return 0


def _strip_strings(line: str) -> str:
    """去掉双引号字符串内容，只留下代码骨架。"""
    return QUOTED_RE.sub('""', line)


def _depth_delta(line: str) -> int:
    code = _strip_strings(line)
    code = code.split("#", 1)[0]
    return code.count("(") + code.count("[") + code.count("{") \
        - code.count(")") - code.count("]") - code.count("}")


def _leading_is_code(pre: str) -> bool:
    m = FIRST_WORD_RE.match(pre.strip())
    return bool(m and m.group(1) in CODE_KEYWORDS)


# 打开新“代码域”的语句：这些块里的双引号全是参数，不是对白
BLOCK_KINDS = [
    ("screen", re.compile(r"^screen\b")),
    ("image", re.compile(r"^(image|layeredimage|composition)\b")),
    ("transform", re.compile(r"^transform\b")),
    ("style", re.compile(r"^style\b")),
    ("python", re.compile(r"^(python|init\s+python)\b")),
    ("init", re.compile(r"^init\b")),
    ("label", re.compile(r"^label\s+[A-Za-z_][A-Za-z0-9_.]*\s*(?:\([^)]*\))?\s*:")),
    ("menu", re.compile(r"^menu\b")),
]

# 这些赋值里的 _("...") 翻了会改坏游戏标识/标题，永不处理
NEVER_TRANSLATE = ("config.name", "config.save_directory", "build.name", "config.window_title")


def _block_kind(stripped: str, inherited: str | None) -> str | None:
    for kind, rx in BLOCK_KINDS:
        if rx.match(stripped):
            return kind
    return inherited


def _ui_spans(body: str):
    """只取 _("...") 里的文字，其余双引号一律不碰。"""
    return [(m.start("txt"), m.end("txt"), m.group("txt")) for m in UI_CALL_RE.finditer(body)]


class _Source:
    def __init__(self, rel: str, text: str, origin: Path | None, from_archive: bool, has_bom: bool = False):
        self.rel = rel
        self.text = text
        self.origin = origin
        self.from_archive = from_archive
        self.has_bom = has_bom
        self.replacements: list[tuple[int, int, str]] = []  # start, end, new_text
        self.lines_with_edits: set[int] = set()

    def render(self) -> str:
        out = self.text
        for start, end, new in sorted(self.replacements, key=lambda x: x[0], reverse=True):
            out = out[:start] + new + out[end:]
        return out


class RenpyAdapter(EngineAdapter):
    name = "renpy"
    label = "Ren'Py"

    def __init__(self, game_dir, config=None, log=None):
        super().__init__(game_dir, config, log)
        self.sources: dict[str, _Source] = {}
        self._seen_rel: set[str] = set()

    # ---------------- 扫描 ----------------
    def scan(self) -> list[TextUnit]:
        units: list[TextUnit] = []
        max_len = int(self.config.get("max_text_length", 500))
        src = self.config.get("source_lang", "auto")
        extra = self.config.get("extra_skip_regex") or []

        for path in self._iter_rpy():
            rel = self.rel(path)
            try:
                raw = path.read_bytes()
            except OSError as e:
                self.log("读不到 %s：%s" % (rel, e))
                continue
            has_bom = raw.startswith(b"\xef\xbb\xbf")
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("utf-8", errors="replace")
            self._scan_text(rel, text, path, units, max_len, src, extra,
                            from_archive=False, has_bom=has_bom)
            self._seen_rel.add(rel)

        self._scan_archives(units, max_len, src, extra)

        self.log("扫描 %d 个剧本文件，找到 %d 条文本" % (len(self.sources), len(units)))
        self.units = units
        return units

    def _iter_rpy(self):
        base = self.game_dir / "game"
        if not base.is_dir():
            return []
        out = []
        for p in base.rglob("*.rpy"):
            parts = {x.lower() for x in p.parts}
            if "tl" in p.relative_to(self.game_dir).parts[:3]:
                continue
            if "cache" in p.parts:
                continue
            out.append(p)
        return sorted(out)

    def _scan_text(self, rel, text, origin, units, max_len, src, extra, from_archive,
                   has_bom=False):
        source = _Source(rel, text, origin, from_archive, has_bom)
        self.sources[rel] = source
        offset = 0
        depth = 0            # 跨行的括号深度（>0 表示处在多行函数调用的参数里）
        stack: list[tuple[int, str]] = []   # (缩进, 所在代码块类型)
        for line_no, line in enumerate(text.splitlines(keepends=True), start=1):
            body = line.rstrip("\r\n")
            indent = len(body) - len(body.lstrip())
            stripped = body.strip()
            while stack and indent <= stack[-1][0] and stripped:
                stack.pop()
            scope = stack[-1][1] if stack else None

            start_depth = depth
            spans = []
            if stripped and not stripped.startswith("#") and start_depth == 0:
                code_part = _strip_strings(body)
                if stripped.startswith("$") or any(k in code_part for k in NEVER_TRANSLATE):
                    spans = []
                elif scope == "label":
                    m = SAY_RE.match(body)
                    if m and not _leading_is_code(m.group("pre") or ""):
                        spans = [(m.start("txt"), m.end("txt"), m.group("txt"))]
                    else:
                        m = CHOICE_RE.match(body)
                        if m:
                            spans = [(m.start("txt"), m.end("txt"), m.group("txt"))]
                        else:
                            spans = _ui_spans(body)
                elif scope in ("screen", "menu"):
                    m = CHOICE_RE.match(body) if scope == "menu" else None
                    if m:
                        spans = [(m.start("txt"), m.end("txt"), m.group("txt"))]
                    else:
                        spans = _ui_spans(body)

            # 打开新的代码块（必须在“本行是否对白”判断之后）
            if stripped.endswith(":") and not stripped.startswith("#"):
                kind = _block_kind(stripped, scope)
                if kind:
                    stack.append((indent, kind))
            elif stripped.endswith(":") and stripped.startswith("#"):
                pass

            for start, end, content in spans:
                if not content.strip():
                    continue
                if ASSET_SUFFIX_RE.search(content.strip()):
                    continue
                if not looks_translatable(content, src, "zh", max_len, extra):
                    continue
                units.append(
                    TextUnit(
                        uid="%s|line%d|%d" % (rel, line_no, start + offset),
                        file=origin or (self.game_dir / rel),
                        locator="第 %d 行" % line_no,
                        text=content,
                        context=stripped[:80],
                        extra={
                            "rel": rel,
                            "start": start + offset,
                            "end": end + offset,
                            "line": line_no,
                        },
                    )
                )

            depth = max(0, depth + _depth_delta(body))
            offset += len(line)

    # ---------------- .rpa ----------------
    def _scan_archives(self, units, max_len, src, extra):
        archives = sorted(self.game_dir.glob("*.rpa")) + sorted(
            (self.game_dir / "game").glob("*.rpa")
        )
        if not archives:
            return
        for arc in archives:
            try:
                info = read_rpa_index(arc)
                index = info["index"]
            except Exception as e:
                self.log("解析归档失败 %s：%s" % (arc.name, e))
                continue
            rpy_names = [n for n in index if n.lower().endswith(".rpy")]
            rpyc_names = [n for n in index if n.lower().endswith(".rpyc")]
            if not rpy_names:
                if rpyc_names:
                    self.log(
                        "%s 里只有 %d 个 .rpyc（编译后剧本），没有 .rpy。"
                        "需要先用 unrpa 解包 + unrpyc 反编译才能改文本。"
                        % (arc.name, len(rpyc_names))
                    )
                continue
            got = 0
            for name in sorted(rpy_names):
                if name in self._seen_rel:
                    continue
                data = read_rpa_file(arc, info, name)
                if data is None:
                    continue
                try:
                    text = data.decode("utf-8-sig")
                except UnicodeDecodeError:
                    continue
                self._scan_text(name, text, None, units, max_len, src, extra, from_archive=True)
                self._seen_rel.add(name)
                got += 1
            self.log("从归档 %s 抽出 %d 个 .rpy 剧本" % (arc.name, got))

    # ---------------- 写回 ----------------
    def set_text(self, unit: TextUnit, text: str) -> None:
        rel = unit.extra.get("rel")
        source = self.sources.get(rel)
        if source is None:
            return
        start = unit.extra.get("start")
        end = unit.extra.get("end")
        if start is None or end is None:
            return
        safe = (text or "").replace("\r", " ").replace("\n", " ")
        # 原文里本来就有的 {i} / [name] / %s 是 Ren'Py 的标签与插值，必须原样保留；
        # 译者新写进译文的花括号、方括号会被当成未知标签而报错，所以统一转义成字面量。
        orig_ph = [m.group(0) for m in PLACEHOLDER_RE.finditer(unit.text or "")]
        for i, ph in enumerate(orig_ph):
            safe = safe.replace(ph, "\x00%d\x00" % i, 1)
        safe = safe.replace("{", "{{").replace("[", "[[")
        for i, ph in enumerate(orig_ph):
            safe = safe.replace("\x00%d\x00" % i, ph)
        # 译文里的双引号会破坏语法，统一转义
        safe = safe.replace('"', '\\"')
        source.replacements.append((start, end, safe))
        line_no = unit.extra.get("line")
        if line_no:
            source.lines_with_edits.add(int(line_no))

    def outputs(self) -> list[Path]:
        return [self.game_dir / rel for rel, s in self.sources.items() if s.replacements]

    @staticmethod
    def _safe_rewrite(original: str, rendered: str, edited: set[int]) -> str:
        """校验只改了引号里的内容；返回 "" 表示通过，否则返回原因。"""
        a = original.splitlines()
        b = rendered.splitlines()
        if len(a) != len(b):
            return "行数变化（%d → %d）" % (len(a), len(b))
        for i, (la, lb) in enumerate(zip(a, b), start=1):
            if la == lb:
                continue
            if i not in edited:
                return "第 %d 行不在允许改写范围内却被改动" % i
            if _strip_strings(la) != _strip_strings(lb):
                return "第 %d 行引号外的代码被改动" % i
            if len(UNESCAPED_QUOTE_RE.findall(la)) != len(UNESCAPED_QUOTE_RE.findall(lb)):
                return "第 %d 行双引号数量不一致" % i
        return ""

    def save(self) -> list[Path]:
        written = []
        for rel, source in self.sources.items():
            if not source.replacements:
                continue
            rendered = source.render()
            why = self._safe_rewrite(source.text, rendered, source.lines_with_edits)
            if why:
                self.log("已放弃写入 %s：%s" % (rel, why))
                continue
            target = self.game_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            # newline="" 原样保留 CRLF/LF，别让 Python 再插一层 \r
            with open(target, "w", encoding="utf-8-sig" if source.has_bom else "utf-8",
                      newline="") as f:
                f.write(rendered)
            written.append(target)
            if source.from_archive:
                self.log("已写出散文件覆盖归档剧本：%s" % rel)
        self.log("写回 %d 个剧本文件" % len(written))
        return written


# ---------------- RPA 归档读取 ----------------
MAGIC_RE = re.compile(rb"^RPA-(\d)\.(\d) ([0-9a-fA-F]+)(?: ([0-9a-fA-F]+))?")


def read_rpa_index(path: Path):
    with open(path, "rb") as f:
        header = f.readline()
        m = MAGIC_RE.match(header)
        if not m:
            raise ValueError("不是 RPA 归档：%s" % header[:16])
        major, minor = int(m.group(1)), int(m.group(2))
        offset = int(m.group(3), 16)
        key = int(m.group(4), 16) if m.group(4) else 0
        f.seek(offset)
        raw = zlib.decompress(f.read())
        index = pickle.loads(raw)
    if not isinstance(index, dict):
        raise ValueError("归档索引格式异常")
    return {"major": major, "minor": minor, "key": key, "index": index}


def read_rpa_file(path: Path, info, name: str):
    entry = info["index"].get(name)
    if not entry:
        return None
    key = info["key"]
    major = info["major"]
    # 索引值形如 [(offset, dlen, start)]，同一文件可能有多个分片
    chunks = entry if isinstance(entry, (list, tuple)) else [entry]
    pieces = []
    for item in chunks:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        offset, dlen = int(item[0]), int(item[1])
        start = int(item[2]) if len(item) > 2 else (0 if major >= 3 else 34)
        if major >= 3 and key:
            offset ^= key
            dlen ^= key
        pieces.append((offset, dlen, start))
    if not pieces:
        return None
    offset, dlen, start = pieces[0]
    with open(path, "rb") as f:
        f.seek(offset + start)
        data = f.read(max(0, dlen - start))
    # 校验：有些归档的 start 语义不同，退一步再试
    if not _looks_like_rpy(data):
        with open(path, "rb") as f:
            f.seek(offset)
            alt = f.read(dlen)
        for skip in (start, 34, 17, 0):
            if _looks_like_rpy(alt[skip:]):
                return alt[skip:]
    return data


def _looks_like_rpy(data: bytes) -> bool:
    if not data:
        return False
    head = data[:4000]
    if b"\x00" in head[:200]:
        return False
    try:
        text = head.decode("utf-8")
    except UnicodeDecodeError:
        return False
    score = sum(
        1
        for kw in ("label ", "define ", "scene ", "show ", '"', "menu", "#")
        if kw in text
    )
    return score >= 2
