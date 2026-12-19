"""配置读写。所有配置放在工具目录下的 config/config.json。"""
from __future__ import annotations

import json
import os
from pathlib import Path

APP_DIR = Path(os.environ.get("GAMEHANHUA_HOME") or Path(__file__).resolve().parent.parent)
CONFIG_DIR = APP_DIR / "config"
CONFIG_PATH = CONFIG_DIR / "config.json"
CACHE_PATH = CONFIG_DIR / "translations.sqlite3"
GLOSSARY_PATH = CONFIG_DIR / "术语表.csv"
OUTPUT_DIR = APP_DIR / "output"
BACKUP_DIR = APP_DIR / "backups"
WORK_DIR = APP_DIR / "work"      # 反编译缓存、临时解包

DEFAULTS = {
    "appid": "",
    "key": "",
    "source_lang": "auto",     # auto / en / jp / kr / ru ...
    "target_lang": "zh",       # zh 简体中文
    "qps": 1.0,                # 百度标准版 1 次/秒，高级版可填 10
    "max_text_length": 500,    # 超过这个长度的长文跳过，避免浪费额度
    "engine_override": "",     # 手动指定引擎：rpgmaker / renpy / unity / generic
    "use_glossary": True,
    "extra_skip_regex": [],
    "inject_font": True,       # 汉化后自动换中文字库（否则中文全是方框）
    "merge_tl": True,          # 合并游戏自带的 game/tl 翻译
    "cjk_font": "",            # 指定用哪款中文字体（留空＝自动挑本机黑体/雅黑）
    "mode": "local",           # 运行时翻译方式：local=本地服务优先（稳）/ direct=直连百度（快）
}

# 百度翻译支持的语言代码（常用）
SOURCE_LANGS = [
    ("自动检测", "auto"),
    ("英语", "en"),
    ("日语", "jp"),
    ("韩语", "kor"),
    ("俄语", "ru"),
    ("法语", "fra"),
    ("德语", "de"),
    ("西班牙语", "spa"),
    ("葡萄牙语", "pt"),
    ("意大利语", "it"),
    ("繁体中文", "cht"),
]


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg.update(data)
        except Exception:
            pass
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def ensure_dirs() -> None:
    for d in (CONFIG_DIR, OUTPUT_DIR, BACKUP_DIR, WORK_DIR):
        d.mkdir(parents=True, exist_ok=True)


def timestamp() -> str:
    from datetime import datetime

    return datetime.now().strftime("%Y%m%d_%H%M%S")
