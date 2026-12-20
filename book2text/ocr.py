from __future__ import annotations

import statistics
from dataclasses import dataclass
from pathlib import Path

from .model import Element, PageResult
from .util import (
    CHAPTER_RE,
    TERMINAL_PUNCT,
    is_caption,
    is_numeric_line,
    is_table_caption,
    smart_join,
)


@dataclass
class OcrLine:
    text: str
    score: float
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def bbox(self) -> tuple:
        return (self.x0, self.y0, self.x1, self.y1)


class RapidOCRBackend:
    name = "rapidocr"

    def __init__(self):
        self._engine = None

    def _load(self):
        if self._engine is not None:
            return
        try:
            from rapidocr import RapidOCR  # rapidocr >= 2.0
        except ImportError:
            from rapidocr_onnxruntime import RapidOCR  # rapidocr-onnxruntime 1.x
        self._engine = RapidOCR()

    def recognize(self, image_path) -> list[OcrLine]:
        self._load()
        return _normalize(self._engine(str(image_path)))


_BACKEND: RapidOCRBackend | None = None


def get_backend() -> RapidOCRBackend:
    global _BACKEND
    if _BACKEND is None:
        _BACKEND = RapidOCRBackend()
    return _BACKEND


def _normalize(out) -> list[OcrLine]:
    items = []
    if hasattr(out, "txts"):
        txts = getattr(out, "txts", None) or []
        boxes = getattr(out, "boxes", None)
        scores = getattr(out, "scores", None)
        if boxes is not None:
            if scores is None:
                scores = [1.0] * len(txts)
            items = list(zip(boxes, txts, scores))
    elif isinstance(out, tuple) and out and isinstance(out[0], (list, tuple, type(None))):
        items = out[0] or []
    elif isinstance(out, list):
        items = out

    lines = []
    for item in items:
        line = _to_line(item)
        if line:
            lines.append(line)
    return lines


def _to_line(item) -> OcrLine | None:
    try:
        box, text, score = item[0], item[1], item[2]
    except (TypeError, IndexError, KeyError):
        return None
    text = str(text).strip() if text is not None else ""
    if not text:
        return None
    try:
        pts = [(float(p[0]), float(p[1])) for p in box]
    except (TypeError, IndexError, ValueError):
        return None
    if not pts:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    try:
        s = float(score)
    except (TypeError, ValueError):
        s = 1.0
    return OcrLine(text, s, min(xs), min(ys), max(xs), max(ys))


def ocr_page(png_path: Path, page_no: int, book_dir: Path, cfg):
    backend = get_backend()
    lines = backend.recognize(png_path)
    height, width = _image_size(png_path)
    res = PageResult(
        index=page_no,
        engine=backend.name,
        page_width=width,
        page_height=height,
    )
    if not lines:
        res.confidence = 0.0
        res.notes.append("no_text")
        return res

    res.confidence = sum(l.score for l in lines) / len(lines)
    if res.confidence < cfg.ocr.flag_below_score:
        res.notes.append("low_confidence")

    crops = detect_crops(png_path, lines, cfg)
    captions = _attach_captions(crops, lines, height)
    consumed = {id(c[2]) for c in captions if c[2] is not None}

    visible = [
        l
        for l in lines
        if id(l) not in consumed and not _line_inside(l, [c[0] for c in captions])
    ]
    paragraphs = group_paragraphs(visible, width, height)

    elements: list[Element] = []
    for kind, text, bbox in paragraphs:
        level = 0
        if kind == "heading":
            level = 1
        elements.append(
            Element(kind=kind, text=text, level=level, bbox=bbox, page=page_no, engine=backend.name)
        )

    counters = {"figure": 0, "table": 0}
    for (x0, y0, x1, y1), kind, cap_line in captions:
        counters[kind] += 1
        tag = "f" if kind == "figure" else "t"
        rel = f"images/p{page_no:04d}_{tag}{counters[kind]}.png"
        if _save_crop(png_path, (x0, y0, x1, y1), Path(book_dir) / rel):
            elements.append(
                Element(
                    kind=kind,
                    image=rel,
                    caption=cap_line.text if cap_line else "",
                    bbox=(x0, y0, x1, y1),
                    page=page_no,
                    engine=backend.name,
                )
            )

    elements.sort(key=lambda e: (round(e.bbox[1], 1), e.bbox[0]))
    res.elements = elements
    return res


# ---------------------------------------------------------------- 版面重建


def group_paragraphs(
    lines: list[OcrLine], page_width: float, page_height: float | None = None
) -> list[tuple[str, str, tuple]]:
    out = []
    for column in _split_columns(lines, page_width):
        out.extend(_column_to_paragraphs(column, page_width, page_height))
    return out


def _split_columns(lines: list[OcrLine], page_width: float) -> list[list[OcrLine]]:
    if not lines:
        return []
    mid = page_width / 2
    tol = page_width * 0.03
    left = [l for l in lines if l.x1 <= mid + tol]
    right = [l for l in lines if l.x0 >= mid - tol]
    cross = [l for l in lines if not (l.x1 <= mid + tol or l.x0 >= mid - tol)]
    if len(left) >= 4 and len(right) >= 4 and len(cross) <= max(2, int(0.05 * len(lines))):
        return [left, right]
    return [lines]


def _rows(lines: list[OcrLine]) -> list[list[OcrLine]]:
    ordered = sorted(lines, key=lambda l: (l.y0, l.x0))
    rows: list[list[OcrLine]] = []
    for line in ordered:
        if rows:
            row = rows[-1]
            last = row[-1]
            min_h = max(1.0, min(last.height, line.height))
            overlap = min(last.y1, line.y1) - max(last.y0, line.y0)
            ratio = max(last.height, line.height) / min_h
            gap = line.x0 - max(l.x1 for l in row)
            # 字号差太多或水平间隔太大的，不并成同一行（章标题 vs 小节标题）
            if overlap > 0.6 * min_h and ratio < 1.5 and gap < 2.5 * min_h:
                row.append(line)
                continue
        rows.append([line])
    return [sorted(r, key=lambda l: l.x0) for r in rows]


def _column_to_paragraphs(
    lines: list[OcrLine],
    page_width: float | None = None,
    page_height: float | None = None,
) -> list[tuple[str, str, tuple]]:
    if not lines:
        return []
    rows = _rows(lines)
    heights = [r[0].height for r in rows if r[0].height > 0]
    if not heights:
        return []
    med = statistics.median(heights)
    col_left = min(r[0].x0 for r in rows)
    col_right = max(r[-1].x1 for r in rows)
    col_width = max(1.0, col_right - col_left)

    out: list[tuple[str, str, tuple]] = []
    buf: list[list[OcrLine]] = []
    prev = None

    def flush():
        nonlocal buf
        if not buf:
            return
        text = smart_join([smart_join([l.text for l in row]) for row in buf])
        if text:
            kinds = {_row_kind(row, med, col_width) for row in buf}
            kind = "heading" if kinds == {"heading"} else "para"
            if len(buf) == 1 and is_caption(text):
                kind = "caption"
            bbox = (
                min(l.x0 for row in buf for l in row),
                min(l.y0 for row in buf for l in row),
                max(l.x1 for row in buf for l in row),
                max(l.y1 for row in buf for l in row),
            )
            out.append((kind, text, bbox))
        buf = []

    for row in rows:
        if page_width:
            row = _strip_edge_numbers(row, page_width)
        first, last = row[0], row[-1]
        # 页边上的小字号行是页眉/页脚，先于“第X章”规则判定，避免误当标题
        if (
            page_height
            and _is_margin_row(row, page_height)
            and max(l.height for l in row) < 1.15 * med
        ):
            flush()
            out.append(
                (
                    "margin",
                    smart_join([l.text for l in row]),
                    (first.x0, first.y0, last.x1, last.y1),
                )
            )
            prev = last
            continue
        if prev is not None:
            gap = first.y0 - prev.y1
            short_prev = prev.x1 < col_right - 2.5 * med
            indented = first.x0 > col_left + 1.3 * med
            if gap > 0.9 * med or short_prev or indented:
                flush()
        if _row_kind(row, med, col_width) == "heading":
            flush()
            out.append(
                (
                    "heading",
                    smart_join([l.text for l in row]),
                    (first.x0, first.y0, last.x1, last.y1),
                )
            )
            prev = last
            continue
        if page_height and _is_margin_row(row, page_height):
            flush()
            out.append(
                (
                    "margin",
                    smart_join([l.text for l in row]),
                    (first.x0, first.y0, last.x1, last.y1),
                )
            )
            prev = last
            continue
        buf.append(row)
        prev = last
    flush()

    # 没有句末标点的“段落”多半是版面规则误切，按标点再合一次
    merged: list[list] = []
    for kind, text, bbox in out:
        if (
            merged
            and kind == "para"
            and merged[-1][0] == "para"
            and not merged[-1][1].rstrip().endswith(TERMINAL_PUNCT)
            and not is_caption(text)
        ):
            prev_el = merged[-1]
            prev_el[1] = smart_join([prev_el[1], text])
            prev_el[2] = (
                min(prev_el[2][0], bbox[0]),
                min(prev_el[2][1], bbox[1]),
                max(prev_el[2][2], bbox[2]),
                max(prev_el[2][3], bbox[3]),
            )
            continue
        merged.append([kind, text, bbox])
    return [("para" if k == "margin" else k, t, b) for k, t, b in merged]


_SENTENCE_END = ("。", "，", "；", "：", "！", "？", ".", ",", ";", ":", "”", "’", "）", ")")


def _row_kind(row: list[OcrLine], med: float, col_width: float) -> str:
    text = smart_join([l.text for l in row])
    if CHAPTER_RE.match(text) and len(text) <= 40:
        return "heading"
    height = max(l.height for l in row)
    width = row[-1].x1 - row[0].x0
    if (
        height >= 1.35 * med
        and len(text) <= 40
        and width < 0.85 * col_width
        and not text.endswith(_SENTENCE_END)
    ):
        return "heading"
    return "text"


def _is_margin_row(row: list[OcrLine], page_height: float) -> bool:
    text = smart_join([l.text for l in row])
    if len(text) > 40:
        return False
    top = row[0].y0
    bottom = row[-1].y1
    return bottom <= page_height * 0.12 or top >= page_height * 0.88


def _strip_edge_numbers(row: list[OcrLine], page_width: float) -> list[OcrLine]:
    if len(row) < 2:
        return row
    kept = [
        l
        for l in row
        if not (
            is_numeric_line(l.text)
            and (l.x0 > page_width * 0.80 or l.x1 < page_width * 0.20)
        )
    ]
    return kept or row


# ---------------------------------------------------------------- 图表检测


def detect_crops(png_path: Path, lines: list[OcrLine], cfg) -> list[tuple]:
    h, w = _image_size(png_path)

    regions: list[tuple[tuple, str, int]] = []

    # 1) 题注驱动：图在题注上方，表在题注下方（优先级最高）
    for line in lines:
        if not is_caption(line.text):
            continue
        near = [l for l in lines if l.x1 > line.x0 - 20 and l.x0 < line.x1 + 20]
        col_x0 = min((l.x0 for l in near), default=line.x0)
        col_x1 = max((l.x1 for l in near), default=line.x1)
        if is_table_caption(line.text):
            below = [l.y0 for l in lines if l.y0 > line.y1 + 2]
            top = line.y1 + 2
            bottom = min(below) if below else h
            bottom = min(bottom, top + 0.55 * h)
            kind = "table"
        else:
            above = [l.y1 for l in lines if l.y1 < line.y0 - 2]
            bottom = line.y0 - 2
            top = max(above) if above else 0
            top = max(top, bottom - 0.60 * h)
            kind = "figure"
        if bottom - top >= 0.05 * h:
            regions.append((_clamp_rect((col_x0, top, col_x1, bottom), w, h), kind, 2))

    # 2)、3) 依赖 OpenCV；缺失时退化为仅题注驱动
    try:
        import cv2
        import numpy as np  # noqa: F401
    except ImportError:
        cv2 = None

    if cv2 is not None:
        gray = _imread_gray(png_path)
        if gray is not None:
            for rect in _table_line_regions(gray):
                regions.append((rect, "table", 1))
            if cfg.figures.detect_uncaptioned:
                for rect in _edge_regions(gray, lines, cfg):
                    if _text_overlap(rect, lines) > 0.5:
                        continue
                    regions.append((rect, "figure", 0))

    merged = _merge_regions(regions)
    out = []
    for rect, kind in merged:
        area = max(0, rect[2] - rect[0]) * max(0, rect[3] - rect[1])
        if area < w * h * cfg.crops.min_area_ratio:
            continue
        if area > w * h * cfg.crops.max_area_ratio:
            continue
        out.append((rect, kind))
    return out


def _imread_gray(path: Path):
    import cv2
    import numpy as np

    try:
        data = np.fromfile(str(path), dtype=np.uint8)
        if data.size == 0:
            return None
        return cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
    except Exception:
        return None


def _table_line_regions(gray) -> list[tuple]:
    import cv2
    import numpy as np

    h, w = gray.shape
    inv = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 15, 10
    )
    hor = cv2.morphologyEx(
        inv, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(30, w // 20), 1))
    )
    ver = cv2.morphologyEx(
        inv, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(30, h // 20)))
    )
    grid = cv2.bitwise_or(hor, ver)
    grid = cv2.dilate(grid, np.ones((7, 7), np.uint8))
    grid = cv2.morphologyEx(grid, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(grid, 8)
    out = []
    for i in range(1, n):
        x, y, ww, hh, area = stats[i]
        if ww < w * 0.20 or hh < h * 0.05:
            continue
        if area < ww * hh * 0.02:
            continue
        # 边框矩形的判据不够：必须有内部网格线
        h_count = _band_count(hor[y : y + hh, x : x + ww], axis=1, min_frac=0.5)
        v_count = _band_count(ver[y : y + hh, x : x + ww], axis=0, min_frac=0.5)
        if not ((h_count >= 3 and v_count >= 2) or (v_count >= 3 and h_count >= 2)):
            continue
        out.append((int(x), int(y), int(x + ww), int(y + hh)))
    return out


def _band_count(mask, axis: int, min_frac: float) -> int:
    import numpy as np

    if mask.size == 0:
        return 0
    total = mask.shape[1] if axis == 1 else mask.shape[0]
    proj = np.count_nonzero(mask, axis=axis)
    active = proj > total * min_frac
    count = 0
    prev = False
    for a in active:
        if a and not prev:
            count += 1
        prev = bool(a)
    return count


def _edge_regions(gray, lines: list[OcrLine], cfg) -> list[tuple]:
    import cv2
    import numpy as np

    h, w = gray.shape
    mask = np.zeros((h, w), np.uint8)
    for line in lines:
        cv2.rectangle(
            mask,
            (int(line.x0) - 6, int(line.y0) - 6),
            (int(line.x1) + 6, int(line.y1) + 6),
            255,
            -1,
        )
    edges = cv2.Canny(gray, 60, 180)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8))
    cand = cv2.bitwise_and(edges, cv2.bitwise_not(mask))
    k = max(9, int(min(h, w) * 0.02)) | 1
    cand = cv2.morphologyEx(cand, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(cand, 8)
    out = []
    for i in range(1, n):
        x, y, ww, hh, area = stats[i]
        if ww < w * 0.12 or hh < h * 0.05:
            continue
        box = ww * hh
        if box < w * h * cfg.crops.min_area_ratio or box > w * h * cfg.crops.max_area_ratio:
            continue
        if area / box < cfg.figures.edge_threshold:
            continue
        if ww / max(hh, 1) > 12 or hh / max(ww, 1) > 12:
            continue
        out.append((int(x), int(y), int(x + ww), int(y + hh)))
    return out


def _merge_regions(regions: list[tuple[tuple, str, int]]) -> list[tuple]:
    items = [(tuple(map(int, r)), k, p) for r, k, p in regions]
    changed = True
    while changed:
        changed = False
        out = []
        while items:
            a, ka, pa = items.pop()
            for i, (b, kb, pb) in enumerate(items):
                if _rect_overlap_frac(a, b) > 0.4:
                    kind, prio = (ka, pa) if pa >= pb else (kb, pb)
                    items[i] = (
                        (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])),
                        kind,
                        prio,
                    )
                    changed = True
                    break
            else:
                out.append((a, ka, pa))
        items = out
    return [(r, k) for r, k, _ in items]


def _rect_overlap_frac(a, b) -> float:
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    inter = (x1 - x0) * (y1 - y0)
    denom = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return inter / denom if denom > 0 else 0.0


def _text_overlap(rect, lines: list[OcrLine]) -> float:
    area = (rect[2] - rect[0]) * (rect[3] - rect[1])
    if area <= 0:
        return 1.0
    covered = 0.0
    for line in lines:
        x0, y0 = max(rect[0], line.x0), max(rect[1], line.y0)
        x1, y1 = min(rect[2], line.x1), min(rect[3], line.y1)
        if x1 > x0 and y1 > y0:
            covered += (x1 - x0) * (y1 - y0)
    return min(1.0, covered / area)


def _line_inside(line: OcrLine, rects) -> bool:
    area = max(0.0, line.width) * max(0.0, line.height)
    if area <= 0:
        return False
    for r in rects:
        x0, y0 = max(line.x0, r[0]), max(line.y0, r[1])
        x1, y1 = min(line.x1, r[2]), min(line.y1, r[3])
        if x1 > x0 and y1 > y0 and (x1 - x0) * (y1 - y0) / area > 0.6:
            return True
    return False


def _attach_captions(regions, lines, page_h):
    used = set()
    out = []
    for rect, kind in regions:
        best = None
        best_gap = 1e9
        for line in lines:
            if id(line) in used or not is_caption(line.text):
                continue
            x_overlap = min(rect[2], line.x1) - max(rect[0], line.x0)
            if x_overlap <= 0:
                continue
            if line.y0 >= rect[3] - 2:
                gap = line.y0 - rect[3]
            elif line.y1 <= rect[1] + 2:
                gap = rect[1] - line.y1
            else:
                continue
            if gap > 0.08 * page_h:
                continue
            if gap < best_gap:
                best_gap = gap
                best = line
        if best is not None:
            used.add(id(best))
        out.append((rect, kind, best))
    return out


def _save_crop(png_path: Path, rect, dest: Path) -> bool:
    from PIL import Image

    x0, y0, x1, y1 = rect
    if x1 - x0 < 8 or y1 - y0 < 8:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(png_path) as im:
        crop = im.crop((x0, y0, x1, y1))
        mask = crop.convert("L").point(lambda p: 255 if p < 240 else 0)
        bbox = mask.getbbox()
        if bbox and bbox[2] - bbox[0] >= 8 and bbox[3] - bbox[1] >= 8:
            pad = 6
            crop = crop.crop(
                (
                    max(0, bbox[0] - pad),
                    max(0, bbox[1] - pad),
                    min(crop.width, bbox[2] + pad),
                    min(crop.height, bbox[3] + pad),
                )
            )
        crop.save(dest)
    return True


def _clamp_rect(rect, w, h):
    return (
        max(0, min(w, rect[0])),
        max(0, min(h, rect[1])),
        max(0, min(w, rect[2])),
        max(0, min(h, rect[3])),
    )


def _image_size(png_path: Path) -> tuple[int, int]:
    from PIL import Image

    with Image.open(png_path) as im:
        return im.height, im.width
