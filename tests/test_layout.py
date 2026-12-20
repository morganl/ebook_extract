from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from book2text.ocr import OcrLine, _split_columns, group_paragraphs  # noqa: E402


def line(text, x0, y0, x1, y1, score=0.95):
    return OcrLine(text, score, x0, y0, x1, y1)


class LayoutTest(unittest.TestCase):
    def test_single_column_paragraphs_join_cjk(self):
        lines = [
            line("这是第一段的第一行，", 80, 100, 500, 120),
            line("这是第一段的第二行。", 80, 124, 500, 144),
            line("这是第二段，首行缩进。", 120, 180, 500, 200),
        ]
        paras = group_paragraphs(lines, 595)
        self.assertEqual(len(paras), 2)
        self.assertEqual(paras[0][1], "这是第一段的第一行，这是第一段的第二行。")
        self.assertEqual(paras[1][0], "para")

    def test_two_columns(self):
        left = [line(f"L{i}", 60, 100 + i * 30, 280, 120 + i * 30) for i in range(6)]
        right = [line(f"R{i}", 320, 100 + i * 30, 540, 120 + i * 30) for i in range(6)]
        cols = _split_columns(left + right, 595)
        self.assertEqual(len(cols), 2)
        self.assertEqual(sum(len(c) for c in cols), 12)

    def test_heading_by_height(self):
        lines = [
            line("第一章 绪论", 80, 80, 300, 112),
            line("正文第一行", 80, 140, 500, 158),
            line("正文第二行。", 80, 162, 500, 180),
        ]
        paras = group_paragraphs(lines, 595)
        self.assertEqual(paras[0][0], "heading")

    def test_ragged_lines_merge_by_punctuation(self):
        lines = [
            line("第一行没有句末标点，", 80, 100, 400, 120),
            line("第二行接着说完。", 80, 180, 500, 200),
        ]
        paras = group_paragraphs(lines, 595)
        self.assertEqual(len(paras), 1)
        self.assertEqual(paras[0][1], "第一行没有句末标点，第二行接着说完。")


if __name__ == "__main__":
    unittest.main()
