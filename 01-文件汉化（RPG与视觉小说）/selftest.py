"""自测脚本：不需要网络和密钥，用假翻译器跑通「扫描 → 翻译 → 写回 → 还原」。

运行：python selftest.py
它会临时造出三个假游戏（RPG Maker / Ren'Py+RPA / 通用文本），
逐项检查译文是否落到正确位置、资源名是否被误改、备份能否还原。
"""
from __future__ import annotations

import json
import pickle
import shutil
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from gtcore import config as cfgmod  # noqa: E402
from gtcore.baidu import DummyTranslator  # noqa: E402
from gtcore.backup import list_sessions, restore  # noqa: E402
from gtcore.pipeline import Pipeline  # noqa: E402
from gtcore.textutil import looks_translatable, mask_placeholders, unmask  # noqa: E402

PASS = []
FAIL = []


def check(name: str, ok: bool, detail: str = ""):
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (("  -> " + detail) if detail and not ok else ""))


# ---------------- 造游戏 ----------------
def make_rpgmaker(root: Path) -> Path:
    g = root / "RPGTest"
    data = g / "www" / "data"
    data.mkdir(parents=True)
    (g / "www" / "js").mkdir(parents=True)
    (g / "www" / "js" / "rpg_core.js").write_text("// stub", encoding="utf-8")
    system = {
        "gameTitle": "Test Game",
        "terms": {"basic": ["Level", "HP", "MP"], "commands": {"fight": "Fight", "escape": "Escape"}},
        "title1Name": "Title1",
    }
    (data / "System.json").write_text(json.dumps(system, ensure_ascii=False), encoding="utf-8")
    actors = [
        None,
        {"id": 1, "name": "Harold", "nickname": "Hero", "profile": "A brave knight.",
         "characterName": "Actor1", "faceName": "Face1", "note": "<battle: 1>"},
    ]
    (data / "Actors.json").write_text(json.dumps(actors, ensure_ascii=False), encoding="utf-8")
    mapdata = {
        "displayName": "Old Town",
        "events": [None, {"id": 1, "pages": [{"list": [
            {"code": 101, "indent": 0, "parameters": ["Face1", 0, 0, 2, "Welcome to the town."]},
            {"code": 401, "indent": 0, "parameters": ["It is dangerous outside."]},
            {"code": 102, "indent": 0, "parameters": [["Yes", "No"], 0, 0, 2, 0]},
            {"code": 355, "indent": 0, "parameters": ["$gameVariables.setValue(1, 2)"]},
            {"code": 0, "indent": 0, "parameters": []},
        ]}]}],
    }
    (data / "Map001.json").write_text(json.dumps(mapdata, ensure_ascii=False), encoding="utf-8")
    return g


def make_renpy(root: Path) -> Path:
    g = root / "RenPyTest"
    (g / "game").mkdir(parents=True)
    (g / "renpy").mkdir()
    script = (
        "define e = Character(\"Eileen\", color=\"#c8ffc8\")\n"
        "\n"
        "label start:\n"
        "    scene bg room with fade\n"
        "    play music \"audio/theme.ogg\"\n"
        "    e \"Hello, this is a test line.\"\n"
        "    \"Narration without speaker.\"\n"
        "    $ flag = \"internal_value\"\n"
        "    menu:\n"
        "        \"Go outside\":\n"
        "            jump outside\n"
        "        \"Stay here\":\n"
        "            return\n"
    )
    (g / "game" / "script.rpy").write_text(script, encoding="utf-8")
    s2 = "label outside:\n    \"This line comes from the archive.\"\n"
    build_rpa(g / "archive.rpa", {"game/script2.rpy": s2.encode("utf-8")})
    return g


def build_rpa(path: Path, files: dict[str, bytes]) -> None:
    key = 0x1234ABCD
    prefix = b"Made with Ren'Py."
    header_fmt = "RPA-3.0 %016x %016x\n"
    probe = (header_fmt % (0, key)).encode()
    offset = len(probe)
    body = bytearray()
    entries = {}
    for name, content in files.items():
        blob = prefix + content
        off = offset + len(body)
        entries[name] = [(off ^ key, len(blob) ^ key, len(prefix))]
        body += blob
    index_offset = offset + len(body)
    index = zlib.compress(pickle.dumps(entries, protocol=2))
    header = (header_fmt % (index_offset, key)).encode()
    path.write_bytes(header + bytes(body) + index)


def make_generic(root: Path) -> Path:
    g = root / "GenericTest"
    (g / "texts").mkdir(parents=True)
    (g / "texts" / "en.strings").write_text(
        "menu_start,Start Game\nmenu_quit,Quit Game\n", encoding="utf-8")
    (g / "texts" / "ui.json").write_text(
        json.dumps({"settings": {"title": "Options", "volume": "Volume"}}, ensure_ascii=False),
        encoding="utf-8")
    return g


# ---------------- 跑流程 ----------------
def run_game(game_dir: Path, label: str, engine: str) -> None:
    print("\n== %s ==" % label)
    work = Path(tempfile.mkdtemp(prefix="gtbackup_"))
    cfg = dict(cfgmod.DEFAULTS)
    cfg.update({"engine_override": engine, "qps": 1000})
    pipe = Pipeline(game_dir, cfg, log=lambda m: None, translator=DummyTranslator())
    units = pipe.scan()
    check("%s 抓到文本" % label, len(units) > 0, "units=%d" % len(units))
    mapping = pipe.translate()
    check("%s 全部有译文" % label, len(mapping) == len({u.uid for u in units}))
    files = pipe.apply(mapping)
    check("%s 有文件写入" % label, len(files) > 0, str(files))


def verify_rpgmaker(game_dir: Path) -> None:
    data = game_dir / "www" / "data"
    system = json.loads((data / "System.json").read_text(encoding="utf-8"))
    actors = json.loads((data / "Actors.json").read_text(encoding="utf-8"))
    mp = json.loads((data / "Map001.json").read_text(encoding="utf-8"))
    check("RPG 标题已翻译", system["gameTitle"].startswith("【译】"), system["gameTitle"])
    check("RPG 角色名已翻译", actors[1]["name"].startswith("【译】"), actors[1]["name"])
    check("RPG 立绘名未被动", actors[1]["characterName"] == "Actor1", actors[1]["characterName"])
    check("RPG note 未被动", actors[1]["note"] == "<battle: 1>", actors[1]["note"])
    check("RPG 标题图片名未被动", system["title1Name"] == "Title1", system["title1Name"])
    ev = mp["events"][1]["pages"][0]["list"]
    check("RPG 对话已翻译", ev[0]["parameters"][4].startswith("【译】"), ev[0]["parameters"][4])
    check("RPG 对话立绘名未被动", ev[0]["parameters"][0] == "Face1", str(ev[0]["parameters"][0]))
    check("RPG 选项已翻译", ev[2]["parameters"][0][0].startswith("【译】"), str(ev[2]["parameters"][0]))
    check("RPG 脚本指令未被动", ev[3]["parameters"][0] == "$gameVariables.setValue(1, 2)")


def verify_renpy(game_dir: Path) -> None:
    text = (game_dir / "game" / "script.rpy").read_text(encoding="utf-8")
    check("Ren'Py 对白已翻译", 'e "【译】Hello, this is a test line."' in text, text)
    check("Ren'Py 旁白已翻译", '"【译】Narration without speaker."' in text)
    check("Ren'Py 音乐路径未被动", '"audio/theme.ogg"' in text)
    check("Ren'Py 变量赋值未被动", '"internal_value"' in text)
    check("Ren'Py Character 定义未被动", 'Character("Eileen"' in text)
    archived = game_dir / "game" / "script2.rpy"
    check("Ren'Py 归档剧本已落盘", archived.exists(), str(archived))
    if archived.exists():
        check("Ren'Py 归档剧本已翻译", "【译】" in archived.read_text(encoding="utf-8"))


def verify_generic(game_dir: Path) -> None:
    strings = (game_dir / "texts" / "en.strings").read_text(encoding="utf-8")
    check("通用 CSV 只翻 value", "menu_start,【译】Start Game" in strings, strings)
    ui = json.loads((game_dir / "texts" / "ui.json").read_text(encoding="utf-8"))
    check("通用 JSON 已翻译", ui["settings"]["title"].startswith("【译】"), ui["settings"]["title"])


def test_restore() -> None:
    print("\n== 备份与还原 ==")
    sessions = list_sessions()
    check("存在备份记录", len(sessions) > 0)
    if not sessions:
        return
    latest = sessions[0]
    manifest = json.loads((latest / "manifest.json").read_text(encoding="utf-8"))
    game_dir = Path(manifest["game_dir"])
    restored, removed = restore(latest)
    check("还原报告成功", restored > 0, "restored=%d removed=%d" % (restored, removed))
    check("还原后文件数正常", restored == len(manifest.get("files", [])))


def test_textutil() -> None:
    print("\n== 占位符与过滤 ==")
    src = r"Hello [name], you got \C[2]100\C[0] gold."
    masked, tokens = mask_placeholders(src)
    check("占位符被替换", "⟦0⟧" in masked and tokens[0] == "[name]", masked)
    check("占位符可还原", unmask(masked, tokens) == src, str(unmask(masked, tokens)))
    check("丢哨兵时返回 None", unmask(masked.replace("⟦0⟧", ""), tokens) is None)
    check("资源名不翻", not looks_translatable("img/pictures/bg_room"))
    check("纯符号不翻", not looks_translatable("----"))
    check("已是中文不翻", not looks_translatable("你好，世界"))
    check("正常英文要翻", looks_translatable("Hello world"))


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="gttest_"))
    # 备份目录也指向临时目录，避免污染真实 backups
    cfgmod.BACKUP_DIR = root / "backups"
    cfgmod.OUTPUT_DIR = root / "output"
    cfgmod.CACHE_PATH = root / "cache.sqlite3"
    cfgmod.GLOSSARY_PATH = root / "none.csv"
    import gtcore.backup as bk
    import gtcore.pipeline as pl

    bk.BACKUP_DIR = cfgmod.BACKUP_DIR
    pl.BACKUP_DIR = cfgmod.BACKUP_DIR
    pl.OUTPUT_DIR = cfgmod.OUTPUT_DIR
    pl.CACHE_PATH = cfgmod.CACHE_PATH
    pl.GLOSSARY_PATH = cfgmod.GLOSSARY_PATH
    pl.timestamp = lambda: "20260101_000000"

    test_textutil()

    rpg = make_rpgmaker(root)
    run_game(rpg, "RPG Maker", "rpgmaker")
    verify_rpgmaker(rpg)

    ren = make_renpy(root)
    run_game(ren, "Ren'Py", "renpy")
    verify_renpy(ren)

    gen = make_generic(root)
    run_game(gen, "通用文本", "generic")
    verify_generic(gen)

    test_restore()

    print("\n结果：通过 %d 项，失败 %d 项" % (len(PASS), len(FAIL)))
    if FAIL:
        print("失败项：" + "、".join(FAIL))
    # 清理临时目录
    try:
        shutil.rmtree(root, ignore_errors=True)
    except Exception:
        pass
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
