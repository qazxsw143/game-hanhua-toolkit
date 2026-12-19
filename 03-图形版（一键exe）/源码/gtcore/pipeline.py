"""流水线：识别引擎 -> 抽取文本 -> 调百度翻译 -> 备份 -> 写回 -> 出对照表。"""
from __future__ import annotations

import csv
import threading
import time
from pathlib import Path

from .backup import BackupSession
from .baidu import BaiduTranslator, TranslationError, Translator
from .cache import TranslationCache
from .config import BACKUP_DIR, CACHE_PATH, GLOSSARY_PATH, OUTPUT_DIR, timestamp
from .engines import LABELS, create_adapter, detect_engine
from .engines.base import TextUnit
from .textutil import has_letters, mask_placeholders, split_mixed, unmask

SLICE = 40


def load_glossary(path: Path | None = None) -> dict:
    path = Path(path or GLOSSARY_PATH)
    table: dict[str, str] = {}
    if not path.exists():
        return table
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            for row in csv.reader(f):
                if len(row) >= 2 and row[0].strip():
                    table[row[0].strip()] = row[1].strip()
    except OSError:
        pass
    return table


class Pipeline:
    def __init__(
        self,
        game_dir: Path,
        config: dict,
        log=print,
        progress=None,
        cancel: threading.Event | None = None,
        translator: Translator | None = None,
    ):
        self.game_dir = Path(game_dir)
        self.config = config
        self.log = log
        self.progress = progress or (lambda *a, **k: None)
        self.cancel = cancel or threading.Event()
        self.translator = translator
        self.adapter = None
        self.engine = ""
        self.units: list[TextUnit] = []
        self.stats = {
            "engine": "",
            "units": 0,
            "unique": 0,
            "cached": 0,
            "preset": 0,
            "translated": 0,
            "failed": 0,
            "written": 0,
            "api_calls": 0,
            "chars": 0,
        }

    # ---------------- 扫描 ----------------
    def scan(self, engine: str | None = None) -> list[TextUnit]:
        engine = engine or self.config.get("engine_override") or detect_engine(self.game_dir, self.log)
        self.engine = engine
        self.stats["engine"] = LABELS.get(engine, engine)
        self.log("使用适配器：%s" % LABELS.get(engine, engine))
        self.adapter = create_adapter(engine, self.game_dir, self.config, self.log)
        units = self.adapter.scan()
        seen = set()
        uniq_units = []
        for u in units:
            if u.uid in seen:
                continue
            seen.add(u.uid)
            uniq_units.append(u)
        self.units = uniq_units
        self.stats["units"] = len(uniq_units)
        self.stats["unique"] = len({u.text for u in uniq_units})
        self.log("共 %d 条待翻译文本（去重后 %d 条）" % (len(uniq_units), self.stats["unique"]))
        return uniq_units

    # ---------------- 翻译 ----------------
    def _make_translator(self) -> Translator:
        if self.translator is not None:
            return self.translator
        appid = (self.config.get("appid") or "").strip()
        key = (self.config.get("key") or "").strip()
        if not appid or not key:
            raise TranslationError("nokey", "还没填 APPID / 密钥，请先在界面里填写并保存", fatal=True)
        return BaiduTranslator(
            appid,
            key,
            source_lang=self.config.get("source_lang", "auto"),
            target_lang=self.config.get("target_lang", "zh"),
            qps=float(self.config.get("qps", 1.0)),
        )

    def translate(self) -> dict[str, str]:
        """返回 {unit.uid: 译文}。只有拿到译文的条目才会出现。"""
        translator = self._make_translator()
        cache = TranslationCache(
            CACHE_PATH,
            self.config.get("source_lang", "auto"),
            self.config.get("target_lang", "zh"),
        )
        glossary = load_glossary() if self.config.get("use_glossary", True) else {}
        preset: dict[str, str] = {}
        getter = getattr(self.adapter, "preset_translations", None)
        if getter:
            try:
                preset = getter() or {}
            except Exception:  # noqa: BLE001
                preset = {}
        if preset:
            self.log("游戏自带翻译 %d 条，优先采用" % len(preset))

        texts: list[str] = []
        seen = set()
        for u in self.units:
            if u.text not in seen:
                seen.add(u.text)
                texts.append(u.text)

        result: dict[str, str] = {}
        pending: list[str] = []
        for t in texts:
            if t in glossary:
                result[t] = glossary[t]
                continue
            if t in preset:
                result[t] = preset[t]
                self.stats["preset"] += 1
                continue
            hit = cache.get(t)
            if hit is not None:
                result[t] = hit
                self.stats["cached"] += 1
            else:
                pending.append(t)
        self.log("命中本地记忆 %d 条，还需调接口 %d 条" % (self.stats["cached"], len(pending)))

        total = len(pending)
        done = 0
        for start in range(0, total, SLICE):
            if self.cancel.is_set():
                self.log("已取消翻译")
                break
            chunk = pending[start : start + SLICE]
            masked, tokens = [], []
            for t in chunk:
                m, tok = mask_placeholders(t)
                masked.append(m)
                tokens.append(tok)
            try:
                outs = translator.translate_many(masked)
            except TranslationError as e:
                if e.fatal:
                    cache.close()
                    raise
                self.log("这批翻译失败，跳过：%s" % e)
                outs = [None] * len(chunk)
            for text, out, tok in zip(chunk, outs, tokens):
                if not out:
                    self.stats["failed"] += 1
                    continue
                final = unmask(out, tok)
                if final is None:  # 占位符被翻译丢了，退回分段翻译
                    final = self._segment_translate(translator, text)
                if not final:
                    self.stats["failed"] += 1
                    continue
                final = final.strip()
                cache.put(text, final)
                result[text] = final
                self.stats["translated"] += 1
            done += len(chunk)
            self.progress(done, total, "已翻译 %d/%d 条" % (done, total))

        self.stats["api_calls"] = getattr(translator, "request_count", 0)
        self.stats["chars"] = getattr(translator, "char_count", 0)
        cache.close()

        mapping: dict[str, str] = {}
        for u in self.units:
            if u.text in result:
                mapping[u.uid] = result[u.text]
        return mapping

    def _segment_translate(self, translator: Translator, text: str) -> str:
        parts = split_mixed(text)
        idxs = [i for i, (ok, chunk) in enumerate(parts) if ok and has_letters(chunk)]
        if not idxs:
            return text
        try:
            outs = translator.translate_many([parts[i][1] for i in idxs])
        except TranslationError:
            return ""
        out_parts = [chunk for _ok, chunk in parts]
        for k, i in enumerate(idxs):
            if outs[k]:
                out_parts[i] = outs[k]
        return "".join(out_parts)

    # ---------------- 写回 ----------------
    def apply(self, mapping: dict[str, str], do_backup: bool = True) -> list[Path]:
        if self.adapter is None:
            raise RuntimeError("还没扫描")
        for u in self.units:
            new = mapping.get(u.uid)
            if new is None or new == u.text:
                continue
            self.adapter.set_text(u, new)
        targets = self.adapter.outputs()
        if not targets:
            self.log("没有文件需要写入")
            return []
        if do_backup:
            session = BackupSession(self.game_dir, BACKUP_DIR)
            for path in targets:
                session.backup(path)
            mf = session.finish()
            self.log("原件已备份：%s" % mf.parent.name)
        written = self.adapter.save()
        self.stats["written"] = len(written)
        return written

    # ---------------- 对照表 ----------------
    def write_report(self, mapping: dict[str, str]) -> Path:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        out = OUTPUT_DIR / ("对照表_%s_%s.csv" % (self.game_dir.name or "game", timestamp()))
        with open(out, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["序号", "文件", "定位", "原文", "译文", "状态"])
            for i, u in enumerate(self.units, start=1):
                new = mapping.get(u.uid)
                status = "已翻译" if new else "未翻译"
                w.writerow([i, self.adapter.rel(u.file) if self.adapter else u.file.name,
                            u.locator, u.text, new or "", status])
        self.log("对照表已导出：%s" % out)
        return out

    def summary(self) -> str:
        s = self.stats
        return (
            "引擎 %(engine)s｜文本 %(units)d 条（去重 %(unique)d）｜"
            "新译 %(translated)d｜缓存 %(cached)d｜自带 %(preset)d｜失败 %(failed)d｜"
            "接口调用 %(api_calls)d 次 / %(chars)d 字符｜写回 %(written)d 个文件"
        ) % s
