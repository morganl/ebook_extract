from __future__ import annotations

import re
from pathlib import Path


def _elements(pages):
    for pr in pages:
        for el in pr.elements:
            yield el


def to_markdown(title: str, pages) -> str:
    out = [f"# {title}\n"]
    for el in _elements(pages):
        if el.kind == "heading":
            level = min(max(el.level, 1), 5) + 1
            out.append("#" * level + " " + el.text.strip() + "\n")
        elif el.kind == "para":
            text = el.text.strip()
            if re.match(r"^[#>\-+*|]", text):
                text = "\\" + text
            out.append(text + "\n")
        elif el.kind in ("figure", "table"):
            caps = el.caption.strip()
            alt = caps or ("表格" if el.kind == "table" else "插图")
            out.append(f"![{alt}]({el.image})\n")
            if caps:
                out.append(f"*{caps}*\n")
    return "\n".join(out).rstrip() + "\n"


def to_text(title: str, pages) -> str:
    out = [title, ""]
    for el in _elements(pages):
        if el.kind in ("heading", "para"):
            out.append(el.text.strip())
            out.append("")
        elif el.kind in ("figure", "table"):
            label = "表" if el.kind == "table" else "图"
            cap = el.caption.strip() or Path(el.image).name
            out.append(f"［{label}：{cap}］")
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def to_docx(path: Path, title: str, pages, cfg, book_dir: Path) -> None:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Inches, Pt, RGBColor
    from PIL import Image

    font = cfg.output.docx_font
    size = Pt(cfg.output.docx_size)
    max_in = float(cfg.output.docx_image_max_width_in)

    doc = Document()

    def set_style(name: str, set_size: bool = False) -> None:
        try:
            style = doc.styles[name]
        except KeyError:
            return
        style.font.name = font
        if set_size:
            style.font.size = size
        style.font.color.rgb = RGBColor(0, 0, 0)
        rpr = style.element.get_or_add_rPr()
        rpr.get_or_add_rFonts().set(qn("w:eastAsia"), font)

    set_style("Normal", set_size=True)
    for name in ("Title", "Heading 1", "Heading 2", "Heading 3", "Heading 4"):
        set_style(name)

    doc.add_heading(title, level=0)

    for el in _elements(pages):
        if el.kind == "heading":
            doc.add_heading(el.text.strip(), level=min(max(el.level, 1), 4))
        elif el.kind == "para":
            p = doc.add_paragraph(el.text.strip())
            p.paragraph_format.space_after = Pt(6)
        elif el.kind in ("figure", "table"):
            img_path = book_dir / el.image
            if not img_path.exists():
                continue
            width_in = max_in
            try:
                with Image.open(img_path) as im:
                    dpi = (im.info.get("dpi") or (96, 96))[0] or 96
                    width_in = im.width / float(dpi)
            except Exception:
                pass
            width_in = max(0.5, min(max_in, width_in))
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.add_run().add_picture(str(img_path), width=Inches(width_in))
            if el.caption.strip():
                cap = doc.add_paragraph()
                cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
                run = cap.add_run(el.caption.strip())
                run.italic = True
                run.font.size = Pt(9)
                run.font.color.rgb = RGBColor(0x55, 0x55, 0x55)

    doc.save(str(path))
