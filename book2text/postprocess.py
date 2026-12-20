from __future__ import annotations

import re
from collections import Counter

from .util import (
    CHAPTER_RE,
    is_caption,
    is_numeric_line,
    normalize_for_repeat,
    smart_join,
    TERMINAL_PUNCT,
)

# “译者序 1 003”“· 12 ·”这类页脚
_PAGE_NUM_RE = re.compile(r"^[^\d]{0,10}\d+(?:\s+\d+)*$")
# 页眉把页码一起识别进来时的尾巴，如 “……方法论丨011”
_PAGE_TAIL_RE = re.compile(r"[丨|｜·.．\s]\d{1,4}\s*$")


def drop_headers_footers(pages, cfg) -> None:
    if not cfg.layout.drop_headers_footers or not pages:
        return
    band = max(cfg.layout.band_ratio, 0.12)

    counts: Counter = Counter()
    for pr in pages:
        h = pr.page_height or 1
        for el in pr.elements:
            if el.kind not in ("para", "heading") or not el.bbox:
                continue
            y0, y1 = el.bbox[1], el.bbox[3]
            if y0 > h * band and y1 < h * (1 - band):
                continue
            text = el.text.strip()
            if len(text) <= 50:
                counts[normalize_for_repeat(text)] += 1

    threshold = max(3, min(30, int(len(pages) * cfg.layout.repeat_ratio)))
    repeated = {k for k, v in counts.items() if k and v >= threshold}

    kept_headings: set[str] = set()
    for pr in pages:
        h = pr.page_height or 1
        kept = []
        for el in pr.elements:
            if el.kind == "heading" and _looks_like_body(el.text):
                el.kind = "para"
                el.level = 0
            if el.kind in ("para", "heading") and el.bbox:
                y0, y1 = el.bbox[1], el.bbox[3]
                in_band = y0 < h * band or y1 > h * (1 - band)
                text = el.text.strip()
                if in_band:
                    key = normalize_for_repeat(text)
                    # “第X章 标题 + 页码”形式的页眉，直接丢
                    if CHAPTER_RE.match(text) and _PAGE_TAIL_RE.search(text):
                        continue
                    if key and key in repeated:
                        if (
                            el.kind == "heading"
                            and key not in kept_headings
                            and not _PAGE_TAIL_RE.search(text)
                        ):
                            el.text = _strip_trailing_page_no(text)
                            kept_headings.add(key)
                        else:
                            continue
                    elif is_numeric_line(text) or _PAGE_NUM_RE.match(text):
                        continue
            if el.kind == "heading" and CHAPTER_RE.match(el.text.strip()):
                el.text = _strip_trailing_page_no(el.text)
            kept.append(el)
        pr.elements = kept


def _strip_trailing_page_no(text: str) -> str:
    return re.sub(r"[\s丨|｜·.．,，、」』】》]*\d{1,4}\s*$", "", text).rstrip()


def _looks_like_body(text: str) -> bool:
    t = text.strip()
    if len(t) > 32 or len(t) <= 1:
        return True
    if t.endswith(("。", "，", "；", ")", "）", ",", ";")):
        return True
    if re.search(r"[\[\]]", t):
        return True
    return False


def merge_across_pages(pages, cfg) -> None:
    if not cfg.layout.merge_paragraphs:
        return
    band = max(cfg.layout.band_ratio, 0.12)
    prev = None
    prev_page = None
    for pr in pages:
        kept = []
        for el in pr.elements:
            if (
                prev is not None
                and el.kind == "para"
                and prev.kind == "para"
                and prev.page != el.page
                and len(prev.text) >= 10
                and not prev.text.rstrip().endswith(TERMINAL_PUNCT)
                and not is_caption(el.text)
                and not _in_band(prev, prev_page, band)
                and not _in_band(el, pr, band)
            ):
                prev.text = smart_join([prev.text, el.text])
                continue
            kept.append(el)
            prev = el
            prev_page = pr
        pr.elements = kept


def _in_band(el, pr, band: float) -> bool:
    if not el.bbox or not pr or not pr.page_height:
        return False
    h = pr.page_height
    return el.bbox[1] <= h * band or el.bbox[3] >= h * (1 - band)
