"""翻译记忆库：同样的原文只花一次额度，断点续翻也不会重复扣费。"""
from __future__ import annotations

import hashlib
import sqlite3
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS translations (
    key TEXT PRIMARY KEY,
    src TEXT NOT NULL,
    dst TEXT NOT NULL,
    frm TEXT,
    to_lang TEXT,
    updated_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_src ON translations(src);
"""


class TranslationCache:
    def __init__(self, path: Path, source_lang: str = "auto", target_lang: str = "zh"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.source_lang = source_lang
        self.target_lang = target_lang
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def key(self, text: str) -> str:
        raw = "%s|%s|%s" % (self.source_lang, self.target_lang, text)
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()

    def get(self, text: str) -> str | None:
        k = self.key(text)
        with self._lock:
            row = self._conn.execute(
                "SELECT dst FROM translations WHERE key=?", (k,)
            ).fetchone()
        return row[0] if row else None

    def put(self, text: str, dst: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO translations(key, src, dst, frm, to_lang) "
                "VALUES (?,?,?,?,?)",
                (self.key(text), text, dst, self.source_lang, self.target_lang),
            )
            self._conn.commit()

    def count(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM translations").fetchone()[0]

    def close(self) -> None:
        with self._lock:
            self._conn.close()
