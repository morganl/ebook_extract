"""生成一个用于自测的合成 PDF：文字页 + 带表格页 + 纯图片页。"""
from __future__ import annotations

from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent


def make_image(path: Path) -> None:
    im = Image.new("RGB", (600, 300), "white")
    d = ImageDraw.Draw(im)
    d.rectangle((10, 10, 590, 290), outline="black", width=3)
    d.ellipse((60, 60, 240, 240), fill="#88aacc")
    d.rectangle((300, 80, 540, 220), fill="#ccaa88")
    im.save(path, dpi=(72, 72))


def build() -> Path:
    fig = HERE / "_fig.png"
    make_image(fig)

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)

    page.insert_text((72, 90), "第一章 测试章节", fontname="china-s", fontsize=22)
    page.insert_text((72, 130), "这是一段用于测试的正文文字，用来验证文字层提取和段落合并。", fontname="china-s", fontsize=11)
    page.insert_text((72, 150), "第二行继续补充一些内容，看看能否正确拼接。", fontname="china-s", fontsize=11)
    page.insert_text((72, 190), "## 小节标题", fontname="china-s", fontsize=15)
    page.insert_text((72, 220), "小节下面还有一段正文，长度不足以触发标题识别。", fontname="china-s", fontsize=11)

    rect = pymupdf.Rect(150, 420, 450, 600)
    page.insert_image(rect, filename=str(fig))
    page.insert_text((150, 620), "图1-1 示例插图", fontname="china-s", fontsize=10)

    page2 = doc.new_page(width=595, height=842)
    page2.insert_text((72, 90), "表1-1 示例表格", fontname="china-s", fontsize=10)
    x0, y0, x1, y1 = 72, 110, 500, 300
    cols, rows = 4, 3
    for c in range(cols + 1):
        x = x0 + (x1 - x0) * c / cols
        page2.draw_line((x, y0), (x, y1), color=(0, 0, 0), width=1)
    for r in range(rows + 1):
        y = y0 + (y1 - y0) * r / rows
        page2.draw_line((x0, y), (x1, y), color=(0, 0, 0), width=1)
    for r in range(rows):
        for c in range(cols):
            page2.insert_text(
                (x0 + (x1 - x0) * c / cols + 6, y0 + (y1 - y0) * r / rows + 22),
                f"R{r + 1}C{c + 1}",
                fontname="helv",
                fontsize=10,
            )
    page2.insert_text((72, 340), "表格下方的说明文字。", fontname="china-s", fontsize=11)

    page3 = doc.new_page(width=595, height=842)
    page3.insert_image(pymupdf.Rect(0, 0, 595, 842), filename=str(fig))

    out = HERE / "sample.pdf"
    doc.save(str(out))
    doc.close()
    fig.unlink(missing_ok=True)
    print(out)
    return out


if __name__ == "__main__":
    build()
