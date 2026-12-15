"""Ren'Py 适配器。

Ren'Py 的文本都在 .rpy 剧本里，语法是：
    e "这是对白"
    "这是旁白"
    menu:
        "选项一":
判断哪些双引号是玩家可见文字，是本适配器的主要工作：按语句首关键字排除
play/show/scene/$ 之类的指令行，只取对白与选项。

.rpy 可能被打包进 .rpa。Ren'Py 的加载优先级是“散文件 > 归档”，
所以从归档里抽出剧本、翻译后写成同路径的散 .rpy 就能覆盖，原归档不用动。
"""
from __future__ import annotations

import pickle
import re
import zlib
from pathlib import Path

from ..textutil import looks_translatable
from .base import EngineAdapter, TextUnit

# 这些语句开头的行，双引号里是资源名/参数，不是对白
BLACKLIST = {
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
    "early", "window_auto", "mouse", "label", "call", "jump", "python",
}

ASSET_SUFFIX_RE = re.compile(
    r"\.(png|jpg|jpeg|webp|ogg|mp3|wav|opus|mp4|webm|rpy|rpyc|ttf|otf|json|txt)$", re.I
)
FIRST_WORD_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\b")


def detect(game_dir: Path) -> int:
    g = Path(game_dir)
    if (g / "game").is_dir() and ((g / "renpy").is_dir() or list(g.glob("*.rpa"))):
        return 90
    if (g / "game").is_dir() and list(g.glob("game/*.rpa")):
        return 85
    if (g / "renpy").is_dir() and (g / "game").is_dir():
        return 80
    return 0


class _Source:
    def __init__(self, rel: str, text: str, origin: Path | None, from_archive: bool):
        self.rel = rel
        self.text = text
        self.origin = origin
        self.from_archive = from_archive
        self.replacements: list[tuple[int, int, str]] = []  # start, end, new_text

    def render(self) -> str:
        out = self.text
        for start, end, new in sorted(self.replacements, key=lambda x: x[0], reverse=True):
            out = out[:start] + new + out[end:]
        return out


def _string_spans(line: str, base_offset: int):
    """返回 [(start, end, content)]，处理转义引号。"""
    spans = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch in "\"'":
            quote = ch
            j = i + 1
            buf = []
            closed = False
            while j < n:
                c = line[j]
                if c == "\\" and j + 1 < n:
                    buf.append(line[j : j + 2])
                    j += 2
                    continue
                if c == quote:
                    closed = True
                    break
                buf.append(c)
                j += 1
            if closed:
                spans.append((base_offset + i + 1, base_offset + j, "".join(buf)))
                i = j + 1
                continue
            return spans
        i += 1
    return spans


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
                text = path.read_text(encoding="utf-8-sig")
            except UnicodeDecodeError:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError as e:
                self.log("读不到 %s：%s" % (rel, e))
                continue
            self._scan_text(rel, text, path, units, max_len, src, extra, from_archive=False)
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

    def _scan_text(self, rel, text, origin, units, max_len, src, extra, from_archive):
        source = _Source(rel, text, origin, from_archive)
        self.sources[rel] = source
        offset = 0
        for line_no, line in enumerate(text.splitlines(keepends=True), start=1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or '"""' in stripped:
                offset += len(line)
                continue
            has_wrapper = "_(" in stripped
            if stripped.startswith("$"):
                offset += len(line)
                continue
            if not has_wrapper:
                m = FIRST_WORD_RE.match(stripped)
                if m and m.group(1) in BLACKLIST:
                    offset += len(line)
                    continue
            for start, end, content in _string_spans(line, offset):
                if not content.strip():
                    continue
                if ASSET_SUFFIX_RE.search(content.strip()):
                    continue
                if not looks_translatable(content, src, "zh", max_len, extra):
                    continue
                units.append(
                    TextUnit(
                        uid="%s|line%d|%d" % (rel, line_no, start),
                        file=origin or (self.game_dir / rel),
                        locator="第 %d 行" % line_no,
                        text=content,
                        context=stripped[:80],
                        extra={"rel": rel, "start": start, "end": end},
                    )
                )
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
        # 译文里的双引号会破坏语法，统一转义
        safe = text.replace('"', '\\"')
        source.replacements.append((start, end, safe))

    def outputs(self) -> list[Path]:
        return [self.game_dir / rel for rel, s in self.sources.items() if s.replacements]

    def save(self) -> list[Path]:
        written = []
        for rel, source in self.sources.items():
            if not source.replacements:
                continue
            target = self.game_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(source.render(), encoding="utf-8")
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
