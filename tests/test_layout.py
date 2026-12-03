"""Reading-order, column-detection and block-grouping tests on synthetic geometry.

These assert on *lines in reading order*, not on blocks: paragraph grouping is
allowed to merge neighbouring lines, and a test that froze block boundaries
would break every time the grouper improves.
"""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
sys.path.insert(0, HERE)

import fixtures  # noqa: E402
from litparse import layout  # noqa: E402
from litparse.model import Document  # noqa: E402


def tokens(doc: Document) -> list[str]:
    out = []
    for b in doc.flow():
        for ln in b.lines:
            t = ln.text.split()
            if t:
                out.append(t[0])
    return out


def block_texts(doc: Document) -> list[str]:
    return [b.text for b in doc.flow()]


class TestLineBuilding(unittest.TestCase):
    def test_shared_baselines_fuse_until_columns_split_them(self):
        """A baseline is not a line; the column pass is what separates columns."""
        page = fixtures.two_column_page()
        lines = layout.build_lines(page)
        self.assertEqual(len(lines), 5)
        self.assertGreater(len(lines[0].words), 8)   # both columns on one band

    def test_superscript_stays_on_its_line(self):
        page = fixtures.superscript_page()
        lines = layout.build_lines(page)
        self.assertEqual(len(lines), 1, [l.text for l in lines])
        self.assertIn("mc2", lines[0].text)


class TestColumns(unittest.TestCase):
    def test_two_columns_detected(self):
        page = fixtures.two_column_page()
        lines = layout.build_lines(page)
        cols = layout.detect_columns(page, lines)
        self.assertEqual(len(cols), 2, cols)
        self.assertLess(cols[0]["x1"], cols[1]["x0"])

    def test_single_column_not_split(self):
        page = fixtures.make_page(1, blocks=[
            (60.0, 100.0 + 13 * i, "A body line that reaches nearly the full text width here", 10.0)
            for i in range(8)])
        lines = layout.build_lines(page)
        cols = layout.detect_columns(page, lines)
        self.assertEqual(len(cols), 1, cols)

    def test_table_like_page_not_mistaken_for_columns(self):
        """Two columns inside a table must not become two reading columns."""
        blocks = [(60.0, 100.0 + 13 * i, "Prose that runs across the entire text measure width of the body text block", 10.0)
                  for i in range(6)]
        for r in range(4):
            blocks.append((80.0, 200.0 + 16 * r, "value", 9.0))
            blocks.append((430.0, 200.0 + 16 * r, "number", 9.0))
        page = fixtures.make_page(1, blocks=blocks)
        lines = layout.build_lines(page)
        cols = layout.detect_columns(page, lines)
        self.assertEqual(len(cols), 1, cols)


class TestReadingOrder(unittest.TestCase):
    def test_left_column_before_right(self):
        doc = Document(path="x.pdf")
        doc.pages.append(fixtures.two_column_page())
        layout.order_document(doc)
        self.assertEqual(tokens(doc),
                         [f"LEFT{i}" for i in range(1, 6)] + [f"RIGHT{i}" for i in range(1, 6)])

    def test_spanning_title_comes_first(self):
        doc = Document(path="x.pdf")
        doc.pages.append(fixtures.spanning_title_page())
        layout.order_document(doc)
        got = tokens(doc)
        self.assertEqual(got[0], "A")
        self.assertLess(got.index("LEFT1"), got.index("RIGHT1"))
        self.assertLess(got.index("LEFT3"), got.index("RIGHT1"))

    def test_mid_page_spanner_splits_zones(self):
        doc = Document(path="x.pdf")
        doc.pages.append(fixtures.mid_page_spanner())
        layout.order_document(doc)
        self.assertEqual(tokens(doc), ["A1", "A2", "B1", "B2", "Figure", "C1", "D1"])

    def test_running_head_and_footer_detected(self):
        doc = fixtures.three_page_with_running_heads()
        layout.order_document(doc)
        for page in doc.pages:
            kinds = [b.kind for b in page.blocks]
            self.assertIn("header", kinds, kinds)
            self.assertIn("footer", kinds, kinds)
            body = [b for b in page.blocks if b.kind not in ("header", "footer")]
            self.assertTrue(body[0].text.startswith("Body paragraph"), body[0].text)

    def test_naive_y_order_would_interleave(self):
        doc = Document(path="x.pdf")
        doc.pages.append(fixtures.two_column_page())
        layout.order_document(doc)
        got = tokens(doc)
        naive = [w.text for w in sorted(doc.pages[0].words, key=lambda w: (round(w.baseline, 1), w.rect.x0))]
        self.assertEqual(got[:6], ["LEFT1", "LEFT2", "LEFT3", "LEFT4", "LEFT5", "RIGHT1"])
        self.assertNotEqual(got[1], naive[1])


class TestBlockGrouping(unittest.TestCase):
    def test_hyphenated_line_is_joined(self):
        page = fixtures.make_page(1, blocks=[
            (60.0, 120.0, "a hyphenated exam-", 10.0),
            (60.0, 133.0, "ple continues here", 10.0),
        ])
        doc = Document(path="x.pdf")
        doc.pages.append(page)
        layout.order_document(doc)
        self.assertEqual(doc.flow()[0].text, "a hyphenated example continues here")

    def test_cjk_lines_join_without_spaces(self):
        page = fixtures.make_page(1, blocks=[
            (60.0, 120.0, "本研究提出了一种新的", 10.0),
            (60.0, 133.0, "文档解析方法。", 10.0),
        ])
        doc = Document(path="x.pdf")
        doc.pages.append(page)
        layout.order_document(doc)
        self.assertEqual(doc.flow()[0].text, "本研究提出了一种新的文档解析方法。")

    def test_paragraph_break_on_large_gap(self):
        page = fixtures.make_page(1, blocks=[
            (60.0, 120.0, "first paragraph line one of the text body", 10.0),
            (60.0, 133.0, "first paragraph line two of the text body", 10.0),
            (60.0, 160.0, "second paragraph starts after a bigger vertical gap", 10.0),
        ])
        doc = Document(path="x.pdf")
        doc.pages.append(page)
        layout.order_document(doc)
        self.assertEqual(len(doc.flow()), 2, block_texts(doc))


class TestContinuation(unittest.TestCase):
    def test_paragraph_continuing_across_page_break_is_flagged(self):
        doc = Document(path="x.pdf")
        p1 = fixtures.make_page(1, blocks=[(60.0, 700.0, "the sentence runs off the page and", 10.0)])
        p2 = fixtures.make_page(2, blocks=[(60.0, 100.0, "continues at the top of the next page", 10.0)])
        doc.pages.extend([p1, p2])
        layout.order_document(doc)
        blocks = doc.flow()
        self.assertTrue(blocks[0].meta.get("continues_next"), blocks[0].meta)
        self.assertEqual(blocks[1].meta.get("continued_from"), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
