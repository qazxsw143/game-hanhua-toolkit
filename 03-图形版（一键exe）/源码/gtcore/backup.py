"""改写前的自动备份与一键还原。

游戏目录里每个被改动的文件都会先原样复制到
backups/<游戏名>_<时间戳>/files/<相对路径>，
另外记录本次“新建”的文件（比如从 .rpa 里导出的剧本），还原时一并删掉。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from .config import BACKUP_DIR, timestamp


class BackupSession:
    def __init__(self, game_dir: Path, root: Path | None = None):
        self.game_dir = Path(game_dir)
        self.name = "%s_%s" % (self.game_dir.name or "game", timestamp())
        self.dir = Path(root or BACKUP_DIR) / self.name
        (self.dir / "files").mkdir(parents=True, exist_ok=True)
        self.manifest = {
            "game_dir": str(self.game_dir),
            "time": self.name,
            "files": [],
            "created": [],
        }
        self._backed = set()

    def _rel(self, path: Path) -> str:
        return str(Path(path).resolve().relative_to(self.game_dir.resolve()))

    def backup(self, path: Path) -> None:
        path = Path(path)
        rel = self._rel(path)
        if rel in self._backed:
            return
        if not path.exists():
            self.manifest["created"].append(rel)
            self._backed.add(rel)
            return
        dst = self.dir / "files" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dst)
        self.manifest["files"].append({"rel": rel, "size": path.stat().st_size})
        self._backed.add(rel)

    def finish(self) -> Path:
        mf = self.dir / "manifest.json"
        mf.write_text(json.dumps(self.manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return mf


def list_sessions(root: Path | None = None) -> list[Path]:
    root = Path(root or BACKUP_DIR)
    if not root.exists():
        return []
    return sorted([p for p in root.iterdir() if (p / "manifest.json").exists()], reverse=True)


def restore(session_dir: Path) -> tuple[int, int]:
    """返回 (还原文件数, 删除新建文件数)。"""
    session_dir = Path(session_dir)
    manifest = json.loads((session_dir / "manifest.json").read_text(encoding="utf-8"))
    game_dir = Path(manifest["game_dir"])
    restored = 0
    for item in manifest.get("files", []):
        src = session_dir / "files" / item["rel"]
        dst = game_dir / item["rel"]
        if src.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            restored += 1
    removed = 0
    for rel in manifest.get("created", []):
        dst = game_dir / rel
        if dst.exists():
            try:
                dst.unlink()
                removed += 1
            except OSError:
                pass
    return restored, removed
