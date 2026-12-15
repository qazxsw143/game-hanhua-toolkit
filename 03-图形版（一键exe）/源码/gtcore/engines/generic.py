"""通用文本适配器（兜底方案）。

当没识别出具体引擎时，就按“扫目录里的纯文本/JSON/CSV/INI/XML”来干：
  * .json  -> 解析后遍历所有字符串字段
  * .csv/.tsv -> 按 key,value 表格逐行只翻 value
  * .ini/.conf -> 只翻等号右边
  * .xml   -> 只翻标签之间的文字
  * .txt/.lang -> 逐行翻
命中率不如专门适配器，但什么游戏都能试一把，适合小游戏和同人作品。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..textutil import looks_translatable
from .base import EngineAdapter, TextUnit

TEXT_EXTS = {".txt", ".json", ".csv", ".tsv", ".ini", ".conf", ".cfg",
             ".xml", ".lang", ".strings", ".yaml", ".yml"}
SKIP_DIRS = {"node_modules", ".git", "__pycache__", "cache", "logs", "shader",
             "shaders", "mono", "unity default resources"}
SKIP_JSON_KEYS = {"id", "guid", "path", "url", "file", "filename", "texture",
                  "audio", "note", "meta", "icon", "prefab", "asset", "assetbundle"}
KEY_LINE_RE = re.compile(r"^([A-Za-z0-9_.\-]{1,48})([,\t;])(.*)$")
INI_RE = re.compile(r"^([^=:#]{1,60})([=:])(.*)$")
XML_TEXT_RE = re.compile(r">([^<>]{2,})<")
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_FILES = 2000


def detect(_game_dir: Path) -> int:
    return 5


class _LineDoc:
    def __init__(self, path: Path, text: str):
        self.path = path
        self.original = text
        self.lines = text.split("\n")
        self.replacements: dict[int, str] = {}

    def render(self) -> str:
        out = []
        for i, line in enumerate(self.lines):
            out.append(self.replacements.get(i, line))
        return "\n".join(out)


class GenericAdapter(EngineAdapter):
    name = "generic"
    label = "通用文本"

    def __init__(self, game_dir, config=None, log=None):
        super().__init__(game_dir, config, log)
        self._line_docs: dict[Path, _LineDoc] = {}
        self._json_docs: dict[Path, dict] = {}
        self._changed: set[Path] = set()

    # ---------------- 扫描 ----------------
    def _iter_files(self):
        count = 0
        for path in self.game_dir.rglob("*"):
            if count >= MAX_FILES:
                break
            if not path.is_file():
                continue
            if any(part.lower() in SKIP_DIRS for part in path.parts):
                continue
            if path.suffix.lower() not in TEXT_EXTS:
                continue
            try:
                if path.stat().st_size > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            count += 1
            yield path

    def scan(self) -> list[TextUnit]:
        units: list[TextUnit] = []
        max_len = int(self.config.get("max_text_length", 500))
        src = self.config.get("source_lang", "auto")
        extra = self.config.get("extra_skip_regex") or []
        files = 0
        for path in self._iter_files():
            files += 1
            rel = self.rel(path)
            try:
                text = path.read_text(encoding="utf-8-sig")
            except (UnicodeDecodeError, OSError):
                continue
            if path.suffix.lower() == ".json":
                try:
                    doc = json.loads(text)
                except Exception:
                    doc = None
                if doc is not None:
                    self._json_docs[path] = doc
                    self._walk_json(doc, path.stem, rel, path, units,
                                    max_len, src, extra, None, None)
                    continue
            self._scan_lines(path, text, rel, units, max_len, src, extra)
        self.log("扫描 %d 个文本文件，找到 %d 条文本" % (files, len(units)))
        self.units = units
        return units

    def _walk_json(self, node, path_str, rel, path, units, max_len, src, extra, parent, key):
        if isinstance(node, dict):
            for k, v in node.items():
                if isinstance(k, str) and k.lower() in SKIP_JSON_KEYS:
                    continue
                self._walk_json(v, "%s.%s" % (path_str, k), rel, path, units,
                                max_len, src, extra, node, k)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                self._walk_json(v, "%s[%d]" % (path_str, i), rel, path, units,
                                max_len, src, extra, node, i)
        elif isinstance(node, str):
            if looks_translatable(node, src, "zh", max_len, extra):
                units.append(
                    TextUnit(
                        uid="%s|%s" % (rel, path_str),
                        file=path,
                        locator=path_str,
                        text=node,
                        context=rel,
                        extra={"json": True, "parent": parent, "key": key},
                    )
                )

    def _scan_lines(self, path, text, rel, units, max_len, src, extra):
        doc = _LineDoc(path, text)
        self._line_docs[path] = doc
        lines = doc.lines
        table_mode = self._is_table(lines)
        for idx, line in enumerate(lines):
            s = line.rstrip("\r")
            if not s.strip():
                continue
            prefix, body, suffix = _split_line(s, table_mode, path.suffix.lower())
            if not body.strip():
                continue
            body_clean = body
            if not looks_translatable(body_clean, src, "zh", max_len, extra):
                continue
            units.append(
                TextUnit(
                    uid="%s|line%d" % (rel, idx + 1),
                    file=path,
                    locator="第 %d 行" % (idx + 1),
                    text=body_clean,
                    context=s[:80],
                    extra={"json": False, "line": idx, "prefix": prefix, "suffix": suffix},
                )
            )

    @staticmethod
    def _is_table(lines) -> bool:
        candidates = 0
        total = 0
        keys = set()
        for line in lines:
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

    # ---------------- 写回 ----------------
    def set_text(self, unit: TextUnit, text: str) -> None:
        if unit.extra.get("json"):
            parent = unit.extra.get("parent")
            key = unit.extra.get("key")
            if parent is not None:
                try:
                    parent[key] = text
                    self._changed.add(unit.file)
                except Exception:
                    pass
            return
        doc = self._line_docs.get(unit.file)
        if doc is None:
            return
        idx = unit.extra.get("line")
        prefix = unit.extra.get("prefix", "")
        suffix = unit.extra.get("suffix", "")
        cr = "\r" if doc.lines[idx].endswith("\r") else ""
        doc.replacements[idx] = prefix + text + suffix + cr
        self._changed.add(unit.file)

    def outputs(self) -> list[Path]:
        return sorted(self._changed)

    def save(self) -> list[Path]:
        written = []
        for path in sorted(self._changed):
            try:
                if path in self._json_docs:
                    path.write_text(
                        json.dumps(self._json_docs[path], ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                elif path in self._line_docs:
                    path.write_text(self._line_docs[path].render(), encoding="utf-8")
                else:
                    continue
                written.append(path)
            except OSError as e:
                self.log("写入失败 %s：%s" % (self.rel(path), e))
        self.log("写回 %d 个文本文件" % len(written))
        return written


def _split_line(line: str, table_mode: bool, suffix: str) -> tuple[str, str, str]:
    """返回 (要保留的前缀, 可翻译的主体, 要保留的后缀)。"""
    if suffix in (".csv", ".tsv") or table_mode:
        m = KEY_LINE_RE.match(line)
        if m and " " not in m.group(1):
            return m.group(1) + m.group(2), m.group(3), ""
        return "", line, ""
    if suffix in (".ini", ".conf", ".cfg"):
        m = INI_RE.match(line)
        if m:
            return m.group(1) + m.group(2), m.group(3), ""
        return "", line, ""
    if suffix == ".xml":
        m = XML_TEXT_RE.search(line)
        if m:
            return line[: m.start(1)], m.group(1), line[m.end(1):]
        return "", line, ""
    return "", line, ""
