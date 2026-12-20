from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw

from book2text import config, ocr
from book2text.ocr import OcrLine, _normalize
from book2text.model import Element, PageResult


class FakeBackend:
    name = "fake"

    def __init__(self, lines):
        self.lines = lines

    def recognize(self, image_path):
        return self.lines


class OcrPlumbingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.book = Path(self.tmp.name) / "book"
        (self.book / "images").mkdir(parents=True)
        self.png = Path(self.tmp.name) / "page.png"
        im = Image.new("RGB", (1200, 1600), "white")
        d = ImageDraw.Draw(im)
        d.rectangle((200, 400, 1000, 900), fill=(120, 150, 180))
        im.save(self.png)
        self.cfg = config.load(Path(__file__).resolve().parents[1] / "config.yaml")

    def tearDown(self):
        ocr._BACKEND = None
        self.tmp.cleanup()

    def test_caption_crop_and_paragraphs(self):
        lines = [
            OcrLine("正文第一行。", 0.9, 150, 200, 1050, 240),
            OcrLine("图2-1 示意图", 0.92, 200, 940, 900, 980),
            OcrLine("正文第二段。", 0.9, 150, 1040, 1050, 1080),
        ]
        ocr._BACKEND = FakeBackend(lines)
        res = ocr.ocr_page(self.png, 7, self.book, self.cfg)

        self.assertIsInstance(res, PageResult)
        self.assertEqual(res.engine, "fake")
        figures = [e for e in res.elements if e.kind == "figure"]
        self.assertEqual(len(figures), 1)
        fig = figures[0]
        self.assertEqual(fig.caption, "图2-1 示意图")
        self.assertTrue((self.book / fig.image).exists())

        texts = [e.text for e in res.elements if e.kind in ("para", "heading")]
        self.assertIn("正文第一行。", texts)
        self.assertIn("正文第二段。", texts)
        self.assertNotIn("图2-1 示意图", texts)

    def test_normalize_old_style(self):
        box = [[10, 20], [110, 20], [110, 50], [10, 50]]
        lines = _normalize(([[box, "测试", 0.88]], 0.1))
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0].text, "测试")
        self.assertEqual((lines[0].x0, lines[0].y1), (10.0, 50.0))

    def test_normalize_new_style(self):
        class Out:
            txts = ["甲", "乙"]
            boxes = [
                [[0, 0], [10, 0], [10, 10], [0, 10]],
                [[0, 20], [10, 20], [10, 30], [0, 30]],
            ]
            scores = [0.9, 0.8]

        lines = _normalize(Out())
        self.assertEqual([l.text for l in lines], ["甲", "乙"])


if __name__ == "__main__":
    unittest.main()
