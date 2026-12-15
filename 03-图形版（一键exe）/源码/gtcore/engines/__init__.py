"""引擎注册表：按目录特征自动判断游戏引擎。"""
from __future__ import annotations

from pathlib import Path

from . import generic, renpy, rpgmaker, unity
from .base import EngineAdapter, TextUnit  # noqa: F401

MODULES = {
    rpgmaker.RPGMakerAdapter.name: rpgmaker,
    renpy.RenpyAdapter.name: renpy,
    unity.UnityAdapter.name: unity,
    generic.GenericAdapter.name: generic,
}

LABELS = {
    "rpgmaker": "RPG Maker MV/MZ",
    "renpy": "Ren'Py",
    "unity": "Unity（实验性）",
    "generic": "通用文本（兜底）",
}


def detect_engine(game_dir: Path, log=None) -> str:
    best_name, best_score = "generic", 0
    for name, mod in MODULES.items():
        try:
            score = mod.detect(Path(game_dir))
        except Exception:  # noqa: BLE001
            score = 0
        if log and score:
            log("探测 %-10s 得分 %d" % (name, score))
        if score > best_score:
            best_name, best_score = name, score
    return best_name


def create_adapter(name: str, game_dir: Path, config: dict, log=None) -> EngineAdapter:
    mod = MODULES.get(name)
    if mod is None:
        raise ValueError("未知引擎：%s" % name)
    if name == "rpgmaker":
        return mod.RPGMakerAdapter(game_dir, config, log)
    if name == "renpy":
        return mod.RenpyAdapter(game_dir, config, log)
    if name == "unity":
        return mod.UnityAdapter(game_dir, config, log)
    return mod.GenericAdapter(game_dir, config, log)
