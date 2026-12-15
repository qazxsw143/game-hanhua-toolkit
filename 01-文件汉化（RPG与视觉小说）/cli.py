"""命令行版（不想开界面时用）。

    python cli.py scan      "D:\\Games\\SomeGame"      # 只扫描，看到多少条文本
    python cli.py translate "D:\\Games\\SomeGame"      # 扫描 + 翻译 + 写入（自动备份）
    python cli.py translate "D:\\Games\\SomeGame" -y   # 不再确认直接写
    python cli.py restore                              # 列出备份并还原最近一次
    python cli.py restore 2                            # 还原倒数第 2 次的备份
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_DIR))

from gtcore.backup import list_sessions, restore  # noqa: E402
from gtcore.config import ensure_dirs, load_config  # noqa: E402
from gtcore.pipeline import Pipeline  # noqa: E402


def _log(msg: str) -> None:
    print(msg, flush=True)


def cmd_scan(args) -> int:
    pipe = Pipeline(Path(args.game), load_config(), log=_log)
    pipe.scan()
    print(pipe.summary())
    return 0


def cmd_translate(args) -> int:
    cfg = load_config()
    if not cfg.get("appid") or not cfg.get("key"):
        print("还没配置 APPID / 密钥，请先运行图形界面填好，或直接编辑 config/config.json")
        return 2
    pipe = Pipeline(Path(args.game), cfg, log=_log)
    pipe.scan()
    mapping = pipe.translate()
    if not mapping:
        print("没有得到任何译文")
        return 1
    touched = sorted({u.file for u in pipe.units if u.uid in mapping})
    print("将改写 %d 个文件" % len(touched))
    if not args.yes:
        if input("继续？(y/N) ").strip().lower() not in ("y", "yes"):
            print("已取消")
            return 0
    written = pipe.apply(mapping)
    report = pipe.write_report(mapping)
    print("写入 %d 个文件，对照表：%s" % (len(written), report))
    print(pipe.summary())
    return 0


def cmd_restore(args) -> int:
    sessions = list_sessions()
    if not sessions:
        print("没有备份记录")
        return 1
    for i, s in enumerate(sessions, start=1):
        print("%d) %s" % (i, s.name))
    idx = args.index or 1
    target = sessions[min(max(idx, 1), len(sessions)) - 1]
    restored, removed = restore(target)
    print("还原 %s：%d 个文件，删除 %d 个新建文件" % (target.name, restored, removed))
    return 0


def main() -> int:
    ensure_dirs()
    ap = argparse.ArgumentParser(description="游戏文本汉化工具（命令行版）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("scan", help="只扫描文本")
    p1.add_argument("game")
    p1.set_defaults(func=cmd_scan)

    p2 = sub.add_parser("translate", help="翻译并写入")
    p2.add_argument("game")
    p2.add_argument("-y", "--yes", action="store_true", help="不确认直接写")
    p2.set_defaults(func=cmd_translate)

    p3 = sub.add_parser("restore", help="还原备份")
    p3.add_argument("index", nargs="?", type=int, default=1, help="第几个备份（1=最近）")
    p3.set_defaults(func=cmd_restore)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
