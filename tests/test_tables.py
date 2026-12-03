"""Table reconstruction tests: rulings, merged cells, whitespace grids, page breaks."""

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


def build(*pages: object) -> Document:
    doc = Document(path="x.pdf")
    doc.pages.extend(pages)
    layout.order_document(doc)
    return doc


class TestRuledTables(unittest.TestCase):
    def test_grid_shape_and_header(self):
        doc = build(fixtures.ruled_table_page())
        self.assertEqual(len(doc.tables), 1)
        t = doc.tables[0]
        self.assertEqual((t["n_rows"], t["n_cols"]), (3, 3))
        self.assertEqual(t["method"], "ruled")
        self.assertEqual(t["header_rows"], 1)
        self.assertEqual(t["cells"][0]["text"], "Sample")
        self.assertTrue(t["cells"][0].get("is_header"))

    def test_merged_cell_spans_columns(self):
        doc = build(fixtures.ruled_table_page())
        merged = [c for c in doc.tables[0]["cells"] if c.get("colspan", 1) > 1]
        self.assertEqual(len(merged), 1, doc.tables[0]["cells"])
        self.assertEqual(merged[0]["colspan"], 2)
        self.assertEqual(merged[0]["r"], 1)

    def test_markdown_is_well_formed(self):
        doc = build(fixtures.ruled_table_page())
        md = doc.tables[0]["markdown"].splitlines()
        self.assertTrue(md[0].startswith("|"))
        self.assertTrue(set(md[1].replace("|", "").replace(" ", "")) == {"-"})
        self.assertEqual(len(md), 4)

    def test_caption_attached(self):
        doc = build(fixtures.ruled_table_page())
        self.assertIn("Measured parameters", doc.tables[0]["caption"])

    def test_table_replaces_lines_in_flow(self):
        doc = build(fixtures.ruled_table_page())
        kinds = [b.kind for b in doc.flow()]
        self.assertIn("table", kinds, kinds)
        table_blocks = [b for b in doc.flow() if b.kind == "table"]
        self.assertEqual(len(table_blocks), 1)
        self.assertEqual(table_blocks[0].meta["n_rows"], 3)


class TestWhitespaceTables(unittest.TestCase):
    def test_detected_without_rulings(self):
        doc = build(fixtures.whitespace_table_page())
        self.assertEqual(len(doc.tables), 1)
        t = doc.tables[0]
        self.assertEqual(t["method"], "whitespace")
        self.assertEqual((t["n_rows"], t["n_cols"]), (5, 3))
        self.assertGreater(len(t["notes"]), 0)
        self.assertLess(t["confidence"], 0.9)

    def test_prose_is_not_a_table(self):
        doc = build(fixtures.prose_page())
        self.assertEqual(doc.tables, [])

    def test_two_column_page_is_not_a_table(self):
        """A 2-column page is structurally a 2-column table - must not be eaten."""
        doc = build(fixtures.two_column_page())
        self.assertEqual(doc.tables, [])
        self.assertGreater(len(doc.flow()), 0)


class TestCrossPage(unittest.TestCase):
    def _ruled(self, page, y0, rows):
        xs = [60.0, 180.0, 290.0, 400.0]
        ys = [y0 + 30 * i for i in range(len(rows) + 1)]
        for y in ys:
            fixtures.add_h(page, xs[0], xs[-1], y)
        for x in xs:
            fixtures.add_v(page, x, ys[0], ys[-1])
        for r, row in enumerate(rows):
            for c, val in enumerate(row):
                fixtures.cell_text(page, xs[c], ys[r] + 12, val)

    def test_continuation_merged_without_duplicate_header(self):
        p1 = fixtures.make_page(1, blocks=[])
        self._ruled(p1, 400.0, [("Hdr", "A", "B"), ("1.0", "2.0", "3.0"), ("4.0", "5.0", "6.0")])
        p2 = fixtures.make_page(2, blocks=[])
        self._ruled(p2, 60.0, [("Hdr", "A", "B"), ("7.0", "8.0", "9.0")])
        doc = build(p1, p2)
        self.assertEqual(len(doc.tables), 1)
        t = doc.tables[0]
        self.assertEqual(t["n_rows"], 4)
        self.assertEqual(t["pages"], [1, 2])
        self.assertIn("continued on page 2", t["notes"])
        last = [c for c in t["cells"] if c["r"] == 3]
        self.assertEqual(sorted(c["text"] for c in last), ["7.0", "8.0", "9.0"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
