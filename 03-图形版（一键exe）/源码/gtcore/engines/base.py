"""引擎适配器的公共接口。

思路：扫描（scan）只读地把所有玩家可见文本抽出来，每条文本带一个稳定的
ID 和一个“写回句柄”；翻译完成后 set_text 写回内存，save 才真正落盘。
这样中途取消不会把游戏改成半截状态。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class TextUnit:
    uid: str                 # 稳定唯一 ID：相对路径 + 定位串
    file: Path               # 所属文件
    locator: str             # 文件内定位（JSON 路径 / 行号 / 对象名）
    text: str                # 原文
    context: str = ""        # 上下文提示（给人工校对看）
    extra: dict = field(default_factory=dict)


class EngineAdapter:
    name = "base"
    label = "未知引擎"

    def __init__(self, game_dir: Path, config: dict | None = None, log=None):
        self.game_dir = Path(game_dir)
        self.config = config or {}
        self._log = log or (lambda _msg: None)
        self.units: list[TextUnit] = []

    # --- 子类实现 ---
    def scan(self) -> list[TextUnit]:
        raise NotImplementedError

    def set_text(self, unit: TextUnit, text: str) -> None:
        raise NotImplementedError

    def outputs(self) -> list[Path]:
        """本次可能被写入的文件列表（用于备份）。"""
        return []

    def save(self) -> list[Path]:
        """把内存中的改动落盘，返回真正写过的文件。"""
        raise NotImplementedError

    # --- 工具 ---
    def log(self, msg: str) -> None:
        self._log("[%s] %s" % (self.label, msg))

    def rel(self, path: Path) -> str:
        try:
            return str(Path(path).resolve().relative_to(self.game_dir.resolve()))
        except ValueError:
            return str(path)
