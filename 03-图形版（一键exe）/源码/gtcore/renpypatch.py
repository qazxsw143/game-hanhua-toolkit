"""Ren'Py 通用补丁。

这几件事以前是“换一款游戏手工做一遍”，现在都收在这里做成通用流程：

1. 剧本只有 .rpyc（编译后）时，用内置的 unrpyc（MIT，见 vendor/unrpyc/LICENSE-unrpyc.txt）
   反编译成 .rpy —— 没有源码就翻不了，这是绕不过去的一步。
2. 任何 Ren'Py 游戏要显示中文都必须换字库，否则整屏方框。这里自动从玩家自己的系统里
   挑一款中文字体（不外带字体文件，避免版权问题），生成 zzz_hanhua_font.rpy 做
   config.font_replacement_map 替换；游戏里用到的字体名靠扫描 .rpy 自动认。
3. 游戏自带 game/tl/<语言>/ 的官方/半官方翻译，直接并进来当预置译文，不再重复调接口。

设计原则和文件汉化一致：只写“新增的补丁文件”和“抽出/反编译出来的散剧本”，
不动 .rpa 归档、不动图片音频；所有写入都进备份，可一键还原。
"""
from __future__ import annotations

import io
import os
import re
import sys
import tempfile
from pathlib import Path

# ---------------- unrpyc（内置反编译） ----------------
_VENDOR = Path(__file__).resolve().parent / "vendor" / "unrpyc"


def _load_unrpyc():
    """把 vendor 目录塞进 sys.path 再导入；打包成 exe 后同样有效。"""
    if not _VENDOR.is_dir():
        return None
    p = str(_VENDOR)
    if p not in sys.path:
        sys.path.insert(0, p)
    try:
        import unrpyc  # noqa: WPS433 (运行时导入)
        return unrpyc
    except Exception:  # noqa: BLE001
        return None


def unrpyc_available() -> bool:
    return _load_unrpyc() is not None


def decompile_rpyc(path: Path, log=None) -> Path | None:
    """把一个 .rpyc 反编译成同目录同名 .rpy；失败返回 None。"""
    mod = _load_unrpyc()
    path = Path(path)
    if mod is None:
        if log:
            log("内置反编译器不可用，跳过 %s" % path.name)
        return None
    out = path.with_suffix(".rpy")
    if out.exists():
        return out
    ctx = mod.Context()
    try:
        mod.decompile_rpyc(path, ctx, overwrite=True, try_harder=True)
    except Exception as e:  # noqa: BLE001
        if log:
            log("反编译失败 %s：%s" % (path.name, e))
        return None
    if ctx.state == "ok" and out.exists():
        return out
    if log:
        detail = (ctx.log_contents or [""])[-1]
        log("反编译未成功 %s（%s）%s" % (path.name, ctx.state, detail))
    return None


def decompile_rpyc_bytes(data: bytes, name: str, log=None) -> str | None:
    """内存里的 .rpyc 字节 → .rpy 源码文本（用于归档里的编译剧本）。"""
    if not data:
        return None
    tmpdir = tempfile.mkdtemp(prefix="hanhua_rpyc_")
    try:
        tmp = Path(tmpdir) / (Path(name).name or "script.rpyc")
        if not tmp.name.lower().endswith(".rpyc"):
            tmp = tmp.with_suffix(".rpyc")
        tmp.write_bytes(data)
        out = decompile_rpyc(tmp, log=log)
        if out is None:
            return None
        return out.read_text(encoding="utf-8", errors="replace")
    finally:
        for p in Path(tmpdir).glob("*"):
            try:
                p.unlink()
            except OSError:
                pass
        try:
            os.rmdir(tmpdir)
        except OSError:
            pass


# ---------------- 字体 ----------------
# 只用玩家本机系统里已有的字体，不随安装包分发字体文件
CJK_FONT_CANDIDATES = (
    "simhei.ttf",     # 黑体：Win 自带，单文件 TTF，最稳
    "Deng.ttf",       # 等线
    "simkai.ttf",     # 楷体
    "simfang.ttf",    # 仿宋
    "msyh.ttf",       # 微软雅黑（部分版本是 TTF）
    "msyh.ttc",
    "simsun.ttc",
    "msyhl.ttc",
)

FONT_DIRS = (
    Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts",
)


def pick_cjk_font(preferred: str | None = None, log=None) -> Path | None:
    """挑一款本机中文字体：优先用户指定，其次黑体/等线，最后雅黑/宋体。"""
    if preferred:
        p = Path(preferred)
        if p.is_file():
            return p
        if log:
            log("指定的字体不存在：%s，改用系统字体" % preferred)
    seen = set()
    for d in FONT_DIRS:
        if not d.is_dir():
            continue
        lowered = {}
        for f in d.glob("*"):
            if f.suffix.lower() in (".ttf", ".ttc", ".otf"):
                lowered.setdefault(f.name.lower(), f)
        for name in CJK_FONT_CANDIDATES:
            key = name.lower()
            if key in lowered and key not in seen:
                seen.add(key)
                return lowered[key]
    return None


# 游戏里声明的字体名：font "xxx.ttf" / define gui.text_font = "xxx.ttf"
FONT_PROP_RE = re.compile(r'\bfont\s+"([^"\\\n]{1,120})"')
FONT_VAR_RE = re.compile(r'\b[A-Za-z_][\w.]*font[\w.]*\s*=\s*"([^"\\\n]{1,120})"', re.I)
# 这些不是字体文件，是样式名/系统字体别名
FONT_SKIP_RE = re.compile(r"[\\/]|^#|^[a-z_]+$")


def detect_font_names(texts) -> list[str]:
    """从若干段 .rpy 源码里收集用到的字体名。"""
    names: list[str] = []
    for text in texts:
        if not text:
            continue
        for rx in (FONT_PROP_RE, FONT_VAR_RE):
            for m in rx.finditer(text):
                name = m.group(1).strip()
                if not name or name.lower().startswith(("fonts/cnfix", "cnfix")):
                    continue
                if "." not in Path(name).name:
                    continue
                if name not in names:
                    names.append(name)
    return names


FONT_PATCH_FILE = "zzz_hanhua_font.rpy"
FONT_TARGET = "fonts/CnFix.ttf"


def font_patch_source(font_names, target: str = FONT_TARGET) -> str:
    listing = ", ".join('"%s"' % n.replace('"', '\\"') for n in font_names)
    return (
        "# 中文字体补丁（游戏汉化工具箱自动生成，删掉本文件即可还原原字体）\n"
        "# 原字体不含汉字，不替换的话译文会显示成方框。\n"
        "\n"
        "init 999 python:\n"
        "    _hanhua_cjk_font = %r\n"
        "    _hanhua_orig_fonts = [%s]\n"
        "    for _f in _hanhua_orig_fonts:\n"
        "        for _b in (False, True):\n"
        "            for _i in (False, True):\n"
        "                config.font_replacement_map[_f, _b, _i] = (_hanhua_cjk_font, _b, _i)\n"
    ) % (target, listing)


def write_font_patch(game_dir: Path, font_names, font_src: Path | None, log=None) -> Path | None:
    """复制字体 + 写替换补丁。返回补丁文件路径（没做成返回 None）。"""
    game_dir = Path(game_dir)
    game = game_dir / "game"
    if not game.is_dir():
        return None
    if font_src is None:
        if log:
            log("本机没找到可用的中文字体，跳过字体注入（否则中文会是方框）")
        return None
    target_dir = game / "fonts"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / "CnFix.ttf"
    try:
        if not target.exists() or target.stat().st_size != Path(font_src).stat().st_size:
            target.write_bytes(Path(font_src).read_bytes())
    except OSError as e:
        if log:
            log("复制字体失败：%s" % e)
        return None

    names = list(font_names) or []
    # 兜底：常见默认字体名，即便没扫到也映射上，成本为零
    for extra in ("DejaVuSans.ttf", "Arial.ttf", "BRLNSDB.TTF", "BRLNSB.TTF"):
        if extra not in names:
            names.append(extra)
    patch = game / FONT_PATCH_FILE
    src = font_patch_source(names)
    if patch.exists() and patch.read_text(encoding="utf-8", errors="replace") == src:
        if log:
            log("字体补丁已是最新：game/%s" % FONT_PATCH_FILE)
        return patch
    patch.write_text(src, encoding="utf-8-sig")
    if log:
        log("已注入中文字体：game/%s（%d 个原字体名 → %s）" % (FONT_PATCH_FILE, len(names), FONT_TARGET))
    return patch


# ---------------- 已有 tl 翻译 ----------------
_TL_BLOCK_RE = re.compile(
    r"translate\s+([\w.@]+)\s+strings\s*:\s*(.*?)(?=^\S|\Z)", re.S | re.M
)
_TL_PAIR_RE = re.compile(
    r'^\s*old\s+"((?:[^"\\]|\\.)*)"\s*\n\s*new\s+"((?:[^"\\]|\\.)*)"', re.M
)
_HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


def load_tl_strings(game_dir: Path, log=None, target_lang: str = "zh") -> dict[str, str]:
    """读出 game/tl/**/*.rpy 里 translate ... strings: 的 old→new。

    只收“真的翻过”的条目：
      * translate None strings 是游戏默认语言的模板，old 和 new 一模一样，收进来
        会把原文当成译文，导致永远不再翻译 —— 必须跳过；
      * old == new 的（Ren'Py 自动生成的空翻译）同样跳过；
      * 目标语言是中文时，new 里没有汉字的（意大利语占位、英文原串）也跳过。
    """
    out: dict[str, str] = {}
    tl_root = game_dir / "game" / "tl"
    if not tl_root.is_dir():
        return out
    want_zh = str(target_lang or "").lower().startswith("zh")
    skip_dirs = {"none", "english", "en"}
    for path in sorted(tl_root.rglob("*.rpy")):
        try:
            rel_parts = path.relative_to(tl_root).parts
        except ValueError:
            rel_parts = ()
        if rel_parts and rel_parts[0].lower() in skip_dirs:
            continue
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        for block in _TL_BLOCK_RE.finditer(text):
            lang = block.group(1).lower()
            if lang in ("none", "english", "en"):
                continue
            for m in _TL_PAIR_RE.finditer(block.group(2)):
                old, new = m.group(1), m.group(2)
                if not old or not new or old == new:
                    continue
                if want_zh and not _HAN_RE.search(new):
                    continue
                if old not in out:
                    out[old] = new
    if out and log:
        log("合并了游戏自带的 tl 翻译 %d 条" % len(out))
    return out


def tl_languages(game_dir: Path) -> list[str]:
    root = Path(game_dir) / "game" / "tl"
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if p.is_dir())


__all__ = [
    "unrpyc_available",
    "decompile_rpyc",
    "decompile_rpyc_bytes",
    "pick_cjk_font",
    "detect_font_names",
    "font_patch_source",
    "write_font_patch",
    "load_tl_strings",
    "tl_languages",
    "FONT_PATCH_FILE",
    "FONT_TARGET",
]
