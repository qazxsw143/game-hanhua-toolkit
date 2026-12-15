"""RPG Maker MV / MZ 适配器。

这类游戏全部文本都在 data/*.json 里，直接改 JSON 即可，最干净。
策略：
  * 普通字段（角色名、物品名、说明、系统用语…）逐条抽
  * 事件指令按 code 精确取文本槽位（101 显示文章的 faceName 就不能动）
  * 注释(note/meta)、图片音频文件名一律跳过
写回时直接用扫描阶段拿到的父容器引用改值，不依赖字符串反解析，稳定性最高。
"""
from __future__ import annotations

import json
from pathlib import Path

from ..textutil import looks_translatable
from .base import EngineAdapter, TextUnit

SKIP_KEYS = {
    "note", "meta", "id", "iconIndex", "animationId", "tilesetId",
    "characterName", "faceName", "battlerName", "battleback1Name", "battleback2Name",
    "parallaxName", "title1Name", "title2Name", "animation1Name", "animation2Name",
    "tilesetNames", "fileName", "key", "symbol",
}

# 事件指令 -> 含玩家可见文本的参数下标
EVENT_TEXT_SLOTS = {
    101: (4,),    # 显示文章：parameters[4] 是正文
    401: (0,),    # 正文续行
    405: (0,),    # 滚动文章
    102: (0,),    # 显示选项：parameters[0] 是选项数组
    320: (1,),    # 更改名字
    324: (1,),    # 更改昵称
    325: (1,),    # 更改简介
}


def detect(game_dir: Path) -> int:
    g = Path(game_dir)
    for cand in (g / "www" / "data", g / "data"):
        if (cand / "System.json").exists():
            return 95
    if (g / "www" / "js" / "rpg_core.js").exists():
        return 70
    if (g / "js" / "rmmz_core.js").exists():
        return 70
    return 0


class RPGMakerAdapter(EngineAdapter):
    name = "rpgmaker"
    label = "RPG Maker MV/MZ"

    def __init__(self, game_dir, config=None, log=None):
        super().__init__(game_dir, config, log)
        self.data_dir = self._find_data_dir()
        self._docs: dict[Path, dict] = {}
        self._changed: set[Path] = set()

    def _find_data_dir(self) -> Path | None:
        for cand in (self.game_dir / "www" / "data", self.game_dir / "data"):
            if (cand / "System.json").exists():
                return cand
        for cand in (self.game_dir / "www" / "data", self.game_dir / "data"):
            if cand.is_dir():
                return cand
        return None

    # ---------------- 扫描 ----------------
    def scan(self) -> list[TextUnit]:
        units: list[TextUnit] = []
        if not self.data_dir or not self.data_dir.is_dir():
            self.log("没找到 data 目录，可能不是 MV/MZ 游戏")
            return units
        max_len = int(self.config.get("max_text_length", 500))
        src = self.config.get("source_lang", "auto")
        extra = self.config.get("extra_skip_regex") or []

        json_files = sorted(self.data_dir.glob("*.json"))
        for path in json_files:
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
            except Exception as e:
                self.log("跳过无法解析的 %s：%s" % (path.name, e))
                continue
            self._docs[path] = data
            rel = self.rel(path)
            self._walk(
                data, path.stem, rel, path, units, max_len, src, extra, None, None
            )
        self.log("扫描 %d 个数据文件，找到 %d 条文本" % (len(json_files), len(units)))
        self.units = units
        return units

    def _walk(self, node, path_str, rel, path, units, max_len, src, extra, parent, key):
        if isinstance(node, dict):
            if "volume" in node and "name" in node:  # 音频对象 {name,volume,pitch,pan}
                return
            if "code" in node and "parameters" in node:  # 事件指令
                self._scan_event(node, path_str, rel, path, units, max_len, src, extra)
                return
            for k, v in node.items():
                if isinstance(k, str) and k in SKIP_KEYS:
                    continue
                self._walk(v, "%s.%s" % (path_str, k), rel, path, units,
                           max_len, src, extra, node, k)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                self._walk(v, "%s[%d]" % (path_str, i), rel, path, units,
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
                        extra={"parent": parent, "key": key},
                    )
                )

    def _scan_event(self, node, path_str, rel, path, units, max_len, src, extra):
        code = node.get("code")
        slots = EVENT_TEXT_SLOTS.get(code)
        if not slots:
            return
        params = node.get("parameters") or []
        for slot in slots:
            if slot >= len(params):
                continue
            value = params[slot]
            if isinstance(value, list):
                for i, item in enumerate(value):
                    if isinstance(item, str) and looks_translatable(item, src, "zh", max_len, extra):
                        units.append(
                            TextUnit(
                                uid="%s|%s.parameters[%d][%d]" % (rel, path_str, slot, i),
                                file=path,
                                locator="%s.parameters[%d][%d]" % (path_str, slot, i),
                                text=item,
                                context="事件指令 code=%s" % code,
                                extra={"parent": value, "key": i},
                            )
                        )
            elif isinstance(value, str) and looks_translatable(value, src, "zh", max_len, extra):
                units.append(
                    TextUnit(
                        uid="%s|%s.parameters[%d]" % (rel, path_str, slot),
                        file=path,
                        locator="%s.parameters[%d]" % (path_str, slot),
                        text=value,
                        context="事件指令 code=%s" % code,
                        extra={"parent": params, "key": slot},
                    )
                )

    # ---------------- 写回 ----------------
    def set_text(self, unit: TextUnit, text: str) -> None:
        parent = unit.extra.get("parent")
        key = unit.extra.get("key")
        if parent is None or key is None:
            return
        try:
            parent[key] = text
            self._changed.add(unit.file)
        except Exception as e:  # noqa: BLE001
            self.log("写回失败 %s：%s" % (unit.locator, e))

    def outputs(self) -> list[Path]:
        return sorted(self._changed)

    def save(self) -> list[Path]:
        written = []
        for path in sorted(self._changed):
            doc = self._docs.get(path)
            if doc is None:
                continue
            path.write_text(
                json.dumps(doc, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
            )
            written.append(path)
        self.log("写回 %d 个 JSON 文件" % len(written))
        return written
