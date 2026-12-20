from __future__ import annotations

import hashlib
import re

_CJK_RE = re.compile(
    r"[㐀-䶿一-鿿豈-﫿\U00020000-\U0002fa1f]"
)
_GOOD_CHAR_RE = re.compile(
    r"[㐀-䶿一-鿿豈-﫿　-〿＀-￯A-Za-z0-9\s]"
)
_NUMERIC_LINE_RE = re.compile(r"^[\s\dIVXivx\-—–·.．、|丨｜」』】》()（）]+$")
CAPTION_RE = re.compile(
    r"^\s*(?:"
    r"(?:图|圖|图版|表|表格|插图|附图)\s*[0-9一二三四五六七八九十百零〇]+(?:[.\-－—–·][0-9]+)*"
    r"|(?:Figure|Fig\.?|Table|Plate)\s*[0-9IVXivx]+(?:[.\-][0-9]+)*"
    r")"
)
TABLE_CAPTION_RE = re.compile(r"^\s*(?:表|表格|Table)\s*[0-9一二三四五六七八九十百零〇IVXivx]")
CHAPTER_RE = re.compile(r"^(第[一二三四五六七八九十百千零〇\d]+[章节篇卷部回]|Chapter\s+\d+)", re.I)
TERMINAL_PUNCT = tuple("。！？；：…”’）】》!?.;:")

_CJK_RANGES = (
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xF900, 0xFAFF),
    (0x20000, 0x2FA1F),
)


def is_cjk(ch: str) -> bool:
    if not ch:
        return False
    o = ord(ch[0])
    return any(lo <= o <= hi for lo, hi in _CJK_RANGES)


def has_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text))


def good_char_ratio(text: str) -> float:
    """合法字符占比，用于识别乱码文本层（如 CID 字体未映射）。"""
    compact = re.sub(r"\s", "", text)
    if not compact:
        return 0.0
    return len(_GOOD_CHAR_RE.findall(compact)) / len(compact)


def is_caption(text: str) -> bool:
    t = text.strip()
    return len(t) <= 80 and bool(CAPTION_RE.match(t))


def is_table_caption(text: str) -> bool:
    return bool(TABLE_CAPTION_RE.match(text.strip()))


def is_numeric_line(text: str) -> bool:
    return bool(_NUMERIC_LINE_RE.match(text.strip()))


def smart_join(lines: list[str]) -> str:
    """把同段落的若干行拼起来，处理中英文空格、行尾连字符。"""
    out = ""
    for raw in lines:
        s = raw.strip()
        if not s:
            continue
        if not out:
            out = s
            continue
        if out.endswith("-") and s[:1].islower():
            out = out[:-1] + s
        elif out[-1] in "([{“‘":
            out += s
        elif is_cjk(out[-1]) or is_cjk(s[0]):
            out += s
        else:
            out += " " + s
    return out


def natural_key(name: str):
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", str(name))]


def sha1_text(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def sha1_file(path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def safe_stem(name: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return s or "book"


def normalize_for_repeat(text: str) -> str:
    """只保留汉字和拉丁字母，用来识别页码不同但内容相同的页眉。"""
    return re.sub(r"[^㐀-䶿一-鿿豈-﫿A-Za-z]", "", text)
