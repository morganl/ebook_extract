from __future__ import annotations

import csv
import re
from collections import Counter
from pathlib import Path

import pymupdf

from .model import Element, PageResult
from .util import (
    CHAPTER_RE,
    good_char_ratio,
    is_caption,
    smart_join,
)


def text_layer_stats(page) -> tuple[int, float]:
    text = page.get_text("text") or ""
    compact = re.sub(r"\s", "", text)
    if not compact:
        return 0, 0.0
    return len(compact), good_char_ratio(text)


def text_layer_usable(page, cfg) -> bool:
    n, ratio = text_layer_stats(page)
    return n >= cfg.text_layer.min_chars and ratio >= cfg.text_layer.good_char_ratio


def estimate_body_size(doc, max_pages: int = 15) -> float:
    """按字符数加权，取全书出现最多的字号作为正文字号。"""
    sizes: Counter = Counter()
    for i in range(min(len(doc), max_pages)):
        try:
            blocks = doc[i].get_text("dict").get("blocks", [])
        except Exception:
            continue
        for b in blocks:
            if b.get("type") != 0:
                continue
            for line in b.get("lines", []):
                for span in line.get("spans", []):
                    n = len(span.get("text", "").strip())
                    if n:
                        sizes[round(float(span.get("size", 0)), 1)] += n
    if not sizes:
        return 10.5
    return sizes.most_common(1)[0][0]


def extract_page(page, page_no: int, book_dir: Path, cfg, body_size: float) -> PageResult:
    res = PageResult(
        index=page_no,
        engine="native",
        page_width=page.rect.width,
        page_height=page.rect.height,
    )
    book_dir = Path(book_dir)
    images_dir = book_dir / "images"
    stem = book_dir.name

    blocks = page.get_text("dict").get("blocks", [])
    records = []
    for idx, b in enumerate(blocks):
        if b.get("type") != 0:
            continue
        text = _block_text(b)
        if not text.strip():
            continue
        size, bold = _block_style(b)
        records.append(
            {
                "idx": idx,
                "rect": pymupdf.Rect(b["bbox"]),
                "text": text,
                "size": size,
                "bold": bold,
            }
        )

    tables = _find_tables(page, cfg) if cfg.tables.native_detect else []
    table_rects = [r for r, _ in tables]
    figures = _find_figure_rects(page, cfg, exclude=table_rects)

    used_captions: set[int] = set()
    table_captions = [_nearest_caption(r, records, used_captions, prefer_above=True) for r, _ in tables]
    figure_captions = [_nearest_caption(r, records, used_captions, prefer_above=False) for r in figures]
    for rec in table_captions + figure_captions:
        if rec:
            used_captions.add(rec["idx"])

    elements: list[Element] = []

    # 正文 / 标题
    for rec in records:
        if rec["idx"] in used_captions:
            continue
        if _center_inside(rec["rect"], table_rects + figures):
            continue
        kind, level = _classify(rec["text"], rec["size"], rec["bold"], body_size)
        elements.append(
            Element(
                kind=kind,
                text=rec["text"],
                level=level,
                bbox=tuple(rec["rect"]),
                page=page_no,
                engine="native",
            )
        )

    # 表格：截图 + 可选 CSV
    for n, ((rect, rows), cap_rec) in enumerate(zip(tables, table_captions), start=1):
        rel = f"images/p{page_no:04d}_t{n}.png"
        if not _crop(page, rect, book_dir / rel, cfg.crops.dpi, cfg.crops.padding):
            continue
        caption = cap_rec["text"] if cap_rec else ""
        elements.append(
            Element(
                kind="table",
                image=rel,
                caption=caption,
                bbox=tuple(rect),
                page=page_no,
                engine="native",
            )
        )
        if cfg.tables.save_csv and rows:
            _write_csv(book_dir / "tables" / f"{stem}_p{page_no:04d}_t{n}.csv", rows)

    # 插图
    for n, (rect, cap_rec) in enumerate(zip(figures, figure_captions), start=1):
        rel = f"images/p{page_no:04d}_f{n}.png"
        if not _crop(page, rect, book_dir / rel, cfg.crops.dpi, cfg.crops.padding):
            continue
        caption = cap_rec["text"] if cap_rec else ""
        elements.append(
            Element(
                kind="figure",
                image=rel,
                caption=caption,
                bbox=tuple(rect),
                page=page_no,
                engine="native",
            )
        )

    elements.sort(key=lambda e: (round(e.bbox[1], 1), e.bbox[0]))
    res.elements = elements
    return res


def _block_text(block: dict) -> str:
    lines = []
    for line in block.get("lines", []):
        s = "".join(span.get("text", "") for span in line.get("spans", []))
        if s.strip():
            lines.append(s)
    return smart_join(lines)


def _block_style(block: dict) -> tuple[float, bool]:
    sizes: Counter = Counter()
    total = 0
    bold = 0
    for line in block.get("lines", []):
        for span in line.get("spans", []):
            n = len(span.get("text", "").strip())
            if not n:
                continue
            sizes[round(float(span.get("size", 0)), 1)] += n
            total += n
            if int(span.get("flags", 0)) & 16:
                bold += n
    if not sizes:
        return 0.0, False
    size = sizes.most_common(1)[0][0]
    return size, total > 0 and bold / total > 0.6


def _classify(text: str, size: float, bold: bool, body: float) -> tuple[str, int]:
    t = text.strip()
    short = len(t) <= 40
    if CHAPTER_RE.match(t) and size >= body * 0.98:
        return "heading", 1
    if body > 0 and size >= body * 1.5 and short:
        return "heading", 1
    if body > 0 and size >= body * 1.25 and short:
        return "heading", 2
    if body > 0 and size >= body * 1.1 and bold and short:
        return "heading", 3
    return "para", 0


def _find_tables(page, cfg):
    try:
        finder = page.find_tables()
    except Exception:
        return []
    page_area = page.rect.get_area()
    out = []
    for table in getattr(finder, "tables", []):
        try:
            rect = pymupdf.Rect(table.bbox) & page.rect
        except Exception:
            continue
        if rect.is_empty:
            continue
        ratio = rect.get_area() / page_area
        if ratio < 0.01 or ratio > 0.80:
            continue
        try:
            rows = table.extract() or []
        except Exception:
            rows = []
        if len(rows) < 2 or max((len(r) for r in rows), default=0) < 2:
            continue
        out.append((rect, rows))
    return out


def _find_figure_rects(page, cfg, exclude) -> list[pymupdf.Rect]:
    page_area = page.rect.get_area()
    rects = []
    try:
        infos = page.get_image_info()
    except Exception:
        return []
    for info in infos:
        bbox = info.get("bbox")
        if not bbox:
            continue
        r = pymupdf.Rect(bbox) & page.rect
        if r.is_empty or r.width < 24 or r.height < 24:
            continue
        ratio = r.get_area() / page_area
        if ratio < cfg.crops.min_area_ratio or ratio > cfg.crops.max_area_ratio:
            continue
        if any(_overlap_frac(r, ex) > 0.6 for ex in exclude):
            continue
        rects.append(r)
    return _merge_rects(rects)


def _merge_rects(rects: list[pymupdf.Rect]) -> list[pymupdf.Rect]:
    merged = list(rects)
    changed = True
    while changed:
        changed = False
        out = []
        while merged:
            a = merged.pop()
            for i, b in enumerate(merged):
                if _overlap_frac(a, b) > 0.5:
                    merged[i] = a | b
                    changed = True
                    break
            else:
                out.append(a)
        merged = out
    return merged


def _overlap_frac(a: pymupdf.Rect, b: pymupdf.Rect) -> float:
    inter = a & b
    if inter.is_empty:
        return 0.0
    denom = min(a.get_area(), b.get_area())
    return inter.get_area() / denom if denom > 0 else 0.0


def _center_inside(rect: pymupdf.Rect, regions) -> bool:
    cx = (rect.x0 + rect.x1) / 2
    cy = (rect.y0 + rect.y1) / 2
    for r in regions:
        if r.x0 - 2 <= cx <= r.x1 + 2 and r.y0 - 2 <= cy <= r.y1 + 2:
            return True
    return False


def _nearest_caption(rect, records, used, prefer_above: bool, max_gap: float = 70):
    best = None
    best_score = 1e9
    for rec in records:
        if rec["idx"] in used or not is_caption(rec["text"]):
            continue
        br = rec["rect"]
        x_overlap = min(br.x1, rect.x1) - max(br.x0, rect.x0)
        if x_overlap <= 0 or x_overlap < 0.15 * min(br.width, rect.width):
            continue
        if br.y0 >= rect.y1 - 8:
            gap = br.y0 - rect.y1
            prio = 0 if not prefer_above else 1
        elif br.y1 <= rect.y0 + 8:
            gap = rect.y0 - br.y1
            prio = 0 if prefer_above else 1
        else:
            continue
        if gap > max_gap:
            continue
        score = gap + (0 if prio == 0 else 30)
        if score < best_score:
            best_score = score
            best = rec
    return best


def _crop(page, rect: pymupdf.Rect, path: Path, dpi: float, padding: float) -> bool:
    clip = pymupdf.Rect(
        rect.x0 - padding, rect.y0 - padding, rect.x1 + padding, rect.y1 + padding
    ) & page.rect
    if clip.is_empty or clip.width < 2 or clip.height < 2:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    pix = page.get_pixmap(clip=clip, dpi=dpi, alpha=False)
    pix.save(str(path))
    return True


def _write_csv(path: Path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        for row in rows:
            w.writerow(["" if c is None else c for c in row])
