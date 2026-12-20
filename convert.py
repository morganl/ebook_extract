#!/usr/bin/env python
"""电子书 → 纯文本 + 插图/表格截图。

用法示例：
    python convert.py "D:\\books\\某本书.pdf" -o out
    python convert.py "D:\\books" -o out
    python convert.py "D:\\scans\\某书图片目录" -o out --formats md,txt
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pymupdf

from book2text import assemble, config, native, ocr, postprocess, state
from book2text.model import PageResult
from book2text.util import natural_key, safe_stem, sha1_file, sha1_text

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    args = parse_args(argv)
    cfg = config.load(args.config or _default_config())
    if args.no_ocr:
        cfg.ocr.enabled = False
    if cfg.ocr.enabled and not _ocr_available():
        print(
            "[警告] 未安装 RapidOCR（pip install -r requirements.txt），扫描页将被跳过。",
            file=sys.stderr,
        )
        cfg.ocr.enabled = False
    if args.dpi:
        cfg.ocr.dpi = args.dpi
    if args.formats:
        cfg.output.formats = [x.strip() for x in args.formats.split(",") if x.strip()]

    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)

    jobs = collect_inputs(args.inputs)
    if not jobs:
        print("没有找到可处理的 PDF 或图片。", file=sys.stderr)
        return 2

    for kind, path, files in jobs:
        if kind == "pdf":
            stats = convert_pdf(path, out_root, cfg, args)
            title = safe_stem(path.stem)
        else:
            stats = convert_images(path, files, out_root, cfg, args)
            title = safe_stem(path.name)
        print(
            f"[完成] {title}: {stats['pages']} 页"
            f"（文字层 {stats['native']} / OCR {stats['ocr']}）"
            f"，图 {stats['figures']}，表 {stats['tables']}"
            f" → {out_root / title}"
        )
        if stats["low_confidence"]:
            print(f"        低置信度页: {stats['low_confidence'][:20]}")
    return 0


def parse_args(argv):
    p = argparse.ArgumentParser(description="PDF/图片电子书转文本 + 图表截图")
    p.add_argument("inputs", nargs="+", help="PDF 文件、图片目录或包含 PDF 的目录")
    p.add_argument("-o", "--out", default="out", help="输出根目录（默认 ./out）")
    p.add_argument("--config", help="配置文件路径（默认使用脚本同目录的 config.yaml）")
    p.add_argument("--formats", help="输出格式，逗号分隔：md,txt,docx")
    p.add_argument("--dpi", type=int, help="扫描页 OCR 渲染 DPI（默认 300）")
    p.add_argument("--no-ocr", action="store_true", help="禁用 OCR，只处理有文字层的页")
    p.add_argument("--from-page", type=int, help="起始页（1 开始）")
    p.add_argument("--to-page", type=int, help="结束页（含）")
    p.add_argument("--force", action="store_true", help="忽略缓存，重新处理")
    return p.parse_args(argv)


def _default_config() -> Path | None:
    path = Path(__file__).resolve().parent / "config.yaml"
    return path if path.exists() else None


def _ocr_available() -> bool:
    try:
        import rapidocr  # noqa: F401
        return True
    except ImportError:
        pass
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def collect_inputs(inputs):
    jobs = []
    for raw in inputs:
        path = Path(raw).expanduser()
        if not path.exists():
            print(f"[跳过] 路径不存在: {path}", file=sys.stderr)
            continue
        if path.is_dir():
            images = sorted(
                (f for f in path.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_EXTS),
                key=lambda f: natural_key(f.name),
            )
            if images:
                jobs.append(("images", path, images))
                continue
            pdfs = sorted(
                (f for f in path.rglob("*") if f.is_file() and f.suffix.lower() == ".pdf"),
                key=lambda f: natural_key(str(f)),
            )
            for pdf in pdfs:
                jobs.append(("pdf", pdf, None))
        elif path.suffix.lower() == ".pdf":
            jobs.append(("pdf", path, None))
        elif path.suffix.lower() in IMAGE_EXTS:
            jobs.append(("images", path.parent, [path]))
        else:
            print(f"[跳过] 不支持的文件: {path}", file=sys.stderr)
    return jobs


def convert_pdf(path: Path, out_root: Path, cfg, args) -> dict:
    title = safe_stem(path.stem)
    book_dir = out_root / title
    (book_dir / "images").mkdir(parents=True, exist_ok=True)

    cache = state.PageCache(book_dir / ".cache" / _cache_key(path, cfg))
    doc = pymupdf.open(str(path))
    try:
        total = doc.page_count
        start = max(1, args.from_page or 1)
        end = min(total, args.to_page or total)
        body_size = native.estimate_body_size(doc)
        pages = []
        for pno in range(start, end + 1):
            page = doc[pno - 1]
            pr = None
            if not args.force:
                cached = cache.get(pno)
                if cached:
                    pr = PageResult.from_dict(cached)
                    if not pr.images_exist(book_dir):
                        pr = None
            if pr is None:
                if native.text_layer_usable(page, cfg):
                    pr = native.extract_page(page, pno, book_dir, cfg, body_size)
                elif cfg.ocr.enabled:
                    png = cache.dir / "render" / f"p{pno:05d}.png"
                    if not png.exists():
                        _render_page(page, png, cfg)
                    pr = ocr.ocr_page(png, pno, book_dir, cfg)
                else:
                    pr = PageResult(
                        index=pno,
                        engine="skipped",
                        page_width=page.rect.width,
                        page_height=page.rect.height,
                        confidence=0.0,
                        notes=["no_text_layer"],
                    )
                cache.put(pno, pr.to_dict())
            pages.append(pr)
            _progress(pno, end, pr)
    finally:
        doc.close()

    return _finish(book_dir, title, pages, cfg)


def convert_images(folder: Path, files: list[Path], out_root: Path, cfg, args) -> dict:
    title = safe_stem(folder.name if len(files) > 1 else files[0].stem)
    book_dir = out_root / title
    (book_dir / "images").mkdir(parents=True, exist_ok=True)
    cache = state.PageCache(book_dir / ".cache" / _images_key(files, cfg))

    if not cfg.ocr.enabled:
        print(f"[跳过] OCR 已禁用，图片输入无法处理: {folder}", file=sys.stderr)
        return {"pages": 0, "native": 0, "ocr": 0, "figures": 0, "tables": 0, "low_confidence": []}

    pages = []
    for i, path in enumerate(files, start=1):
        pr = None
        if not args.force:
            cached = cache.get(i)
            if cached:
                pr = PageResult.from_dict(cached)
                if not pr.images_exist(book_dir):
                    pr = None
        if pr is None:
            png = cache.dir / "render" / f"p{i:05d}.png"
            if not png.exists():
                _normalize_image(path, png)
            pr = ocr.ocr_page(png, i, book_dir, cfg)
            cache.put(i, pr.to_dict())
        pages.append(pr)
        _progress(i, len(files), pr)

    return _finish(book_dir, title, pages, cfg)


def _finish(book_dir: Path, title: str, pages, cfg) -> dict:
    postprocess.drop_headers_footers(pages, cfg)
    postprocess.merge_across_pages(pages, cfg)

    formats = set(cfg.output.formats)
    if "md" in formats:
        (book_dir / f"{title}.md").write_text(
            assemble.to_markdown(title, pages), encoding="utf-8"
        )
    if "txt" in formats:
        (book_dir / f"{title}.txt").write_text(
            assemble.to_text(title, pages), encoding="utf-8"
        )
    if "docx" in formats:
        try:
            assemble.to_docx(book_dir / f"{title}.docx", title, pages, cfg, book_dir)
        except ImportError:
            print("[警告] 未安装 python-docx，跳过 DOCX 输出", file=sys.stderr)

    _write_meta(book_dir, pages)

    low = [pr.index for pr in pages if "low_confidence" in pr.notes]
    return {
        "pages": len(pages),
        "native": sum(1 for pr in pages if pr.engine == "native"),
        "ocr": sum(1 for pr in pages if pr.engine not in ("native", "skipped")),
        "figures": sum(1 for pr in pages for e in pr.elements if e.kind == "figure"),
        "tables": sum(1 for pr in pages for e in pr.elements if e.kind == "table"),
        "low_confidence": low,
    }


def _write_meta(book_dir: Path, pages) -> None:
    path = book_dir / "pages.jsonl"
    with open(path, "w", encoding="utf-8") as f:
        for pr in pages:
            f.write(
                json.dumps(
                    {
                        "page": pr.index,
                        "engine": pr.engine,
                        "confidence": round(pr.confidence, 4),
                        "notes": pr.notes,
                        "elements": len(pr.elements),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )


def _cache_key(path: Path, cfg) -> str:
    cfg_json = json.dumps(config.plain(cfg), sort_keys=True, ensure_ascii=False)
    return sha1_text(sha1_file(path) + cfg_json)[:16]


def _images_key(files, cfg) -> str:
    parts = [f"{p.name}:{p.stat().st_size}" for p in files]
    cfg_json = json.dumps(config.plain(cfg), sort_keys=True, ensure_ascii=False)
    return sha1_text("|".join(parts) + cfg_json)[:16]


def _render_page(page, dest: Path, cfg) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dpi = cfg.ocr.dpi
    zoom = dpi / 72.0

    if getattr(cfg.ocr, "use_source_res", True):
        try:
            infos = page.get_image_info()
        except Exception:
            infos = []
        if len(infos) == 1:
            info = infos[0]
            bbox = pymupdf.Rect(info["bbox"]) & page.rect
            page_area = page.rect.get_area()
            if page_area > 0 and bbox.get_area() > 0.9 * page_area:
                longest_src = max(info.get("width", 0), info.get("height", 0))
                longest_pt = max(page.rect.width, page.rect.height)
                if longest_src > 0 and longest_pt > 0:
                    zoom = longest_src / longest_pt

    max_side = getattr(cfg.ocr, "max_side_px", 0)
    if max_side:
        longest_pt = max(page.rect.width, page.rect.height)
        if longest_pt > 0 and longest_pt * zoom > max_side:
            zoom = max_side / longest_pt

    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    pix.save(str(dest))


def _normalize_image(src: Path, dest: Path) -> None:
    from PIL import Image

    dest.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as im:
        im.convert("RGB").save(dest, format="PNG")


def _progress(page_no: int, total: int, pr: PageResult) -> None:
    tag = pr.engine
    print(f"  p{page_no}/{total}  [{tag}]  {len(pr.elements)} elements", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
