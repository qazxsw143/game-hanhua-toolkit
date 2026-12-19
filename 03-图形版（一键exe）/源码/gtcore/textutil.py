"""文本判定与占位符保护。

游戏文本里大量出现控制符/变量，比如 RPG Maker 的 \\C[1]、Ren'Py 的 [name]、
Unity 富文本 <color=#fff>、C 风格 %s。直接丢给翻译接口会被拆坏，
所以这里先把它们替换成 ⟦0⟧ ⟦1⟧ 这种哨兵，翻译后再还原。
"""
from __future__ import annotations

import re

HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
KANA_RE = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff]")
HANGUL_RE = re.compile(r"[\uac00-\ud7af\u1100-\u11ff]")
LETTER_RE = re.compile(
    r"[A-Za-z\u00c0-\u024f\u0370-\u03ff\u0400-\u04ff"
    r"\u3040-\u30ff\u31f0-\u31ff\uac00-\ud7af\u4e00-\u9fff\uf900-\ufaff]"
)

# 按“长模式优先”排列，避免 {name} 被 <> 之类的规则抢走
PLACEHOLDER_PATTERNS = [
    r"\\u[0-9a-fA-F]{4}",                       # \u4e2d
    r"\\[nrt\"'\\$]",                            # \n \t \" \\
    r"\\[A-Za-z]{1,3}\[[^\]\n]{0,24}\]",        # \C[1] \V[12] \FS[24] \PX[10]
    r"\\[A-Za-z]{1,3}",                          # \c \. \|
    r"\{\{[^{}\n]{0,48}\}\}",                    # {{count}}
    r"</?[A-Za-z][^<>\n]{0,110}/?>",             # <color=#ff0000> </b> <size=30>
    r"%\{[^}\n]{0,48}\}",                        # %{name}
    r"%[0-9]+\$[sd]",                            # %1$s
    r"%[0-9]*[sdifxX@]",                         # %s %d
    r"\{[^{}\n]{0,48}\}",                        # {0} {name} {GOLD}
    r"\[[A-Za-z_][A-Za-z0-9_.\-:!]{0,32}\]",      # [name] [player.name] [config.version!t]
    r"\$[A-Za-z_][A-Za-z0-9_]{0,24}\$?",         # $var
    r"<[0-9]{1,2}>",                             # <0> 占位
]
PLACEHOLDER_RE = re.compile("|".join("(?:%s)" % p for p in PLACEHOLDER_PATTERNS))

TOKEN_OPEN, TOKEN_CLOSE = "⟦", "⟧"

# 明显是资源名/标识符，不该翻
ASSET_NAME_RE = re.compile(r"^[A-Za-z0-9_.\-\\/]+$")
PURE_SYMBOL_RE = re.compile(r"^[\s0-9\-+*/=<>%×xX#@_.,:;!?()\[\]{}\"'`~|\\^&$]*$")
URL_RE = re.compile(r"(https?://|www\.|\.com\b|\.org\b|\.net\b)", re.I)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PATH_RE = re.compile(r"[A-Za-z]:\\|\\\\[A-Za-z]|/[\w.\-]+/")
NUM_UNIT_RE = re.compile(r"^[\d\s.,+\-]*\s*(%|fps|px|ms|kb|mb|gb|hp|mp|sp|lv)?$", re.I)


def mask_placeholders(text: str):
    """把占位符换成 ⟦n⟧，返回 (掩码文本, 占位符列表)。"""
    tokens: list[str] = []

    def _sub(m):
        tokens.append(m.group(0))
        return "%s%d%s" % (TOKEN_OPEN, len(tokens) - 1, TOKEN_CLOSE)

    return PLACEHOLDER_RE.sub(_sub, text), tokens


def unmask(masked: str, tokens: list[str]):
    """还原占位符；若译文把哨兵弄丢了，返回 None（调用方退回分段翻译）。"""
    if not tokens:
        return masked
    for i in range(len(tokens)):
        if "%s%d%s" % (TOKEN_OPEN, i, TOKEN_CLOSE) not in masked:
            return None
    out = masked
    for i, tok in enumerate(tokens):
        out = out.replace("%s%d%s" % (TOKEN_OPEN, i, TOKEN_CLOSE), tok)
    return out


def _han_ratio(text: str) -> float:
    total = len([c for c in text if not c.isspace()])
    if not total:
        return 0.0
    return len(HAN_RE.findall(text)) / total


def looks_translatable(
    text: str,
    source_lang: str = "auto",
    target_lang: str = "zh",
    max_len: int = 500,
    extra_skip=None,
) -> bool:
    """判断这段文本是不是“值得送去翻译的玩家可见文字”。"""
    if text is None:
        return False
    t = text.strip()
    if len(t) < 1:
        return False
    if len(t) > max_len:
        return False
    if not LETTER_RE.search(t):
        return False
    if PURE_SYMBOL_RE.match(t):
        return False
    if NUM_UNIT_RE.match(t):
        return False
    if URL_RE.search(t) or EMAIL_RE.search(t):
        return False

    # 已经是中文（且不含假名/谚文）就不必再翻
    if target_lang.startswith("zh") and not KANA_RE.search(t) and not HANGUL_RE.search(t):
        # 只要已经出现汉字就当作“译过了”：短句（"页{}"）按比例算会漏判，
        # 反复翻会把中文再翻一遍，越翻越乱。
        if HAN_RE.search(t) or _han_ratio(t) >= 0.35:
            return False

    # 资源名：无空格且带分隔符的纯 ASCII
    if " " not in t and ASSET_NAME_RE.match(t):
        if re.search(r"[_.\\/\-]", t):
            return False

    # 形如 "snd_battle_01"、"$gameVariables" 这种明显是代码
    if t.startswith("$") and " " not in t:
        return False
    if PATH_RE.search(t) and " " not in t:
        return False

    for pat in extra_skip or []:
        try:
            if re.search(pat, t):
                return False
        except re.error:
            continue
    return True


def has_letters(text: str) -> bool:
    return bool(LETTER_RE.search(text or ""))


def split_mixed(text: str):
    """把文本切成 (是否可翻译, 片段) 序列，用于占位符哨兵失效时的兜底。"""
    parts = []
    pos = 0
    for m in PLACEHOLDER_RE.finditer(text):
        if m.start() > pos:
            parts.append((True, text[pos:m.start()]))
        parts.append((False, m.group(0)))
        pos = m.end()
    if pos < len(text):
        parts.append((True, text[pos:]))
    return parts
