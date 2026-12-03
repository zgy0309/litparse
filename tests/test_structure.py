"""Structure tests: heading hierarchy, equations, bibliography, special characters."""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, HERE)

import fixtures  # noqa: E402
from litparse import formulas, layout, sections  # noqa: E402
from litparse.formulas import formula_index  # noqa: E402
from litparse.model import Document  # noqa: E402


def build_page(blocks) -> Document:
    doc = Document(path="x.pdf")
    doc.pages.append(fixtures.make_page(1, blocks=blocks))
    layout.order_document(doc)
    return doc


class TestSections(unittest.TestCase):
    def test_numbered_hierarchy_from_numbering_not_size(self):
        doc = build_page([
            (60.0, 100.0, "1 Introduction", 12.0, True),
            (60.0, 130.0, "Body text of the introduction that runs on for a while here", 10.0),
            (60.0, 160.0, "1.1 Scope", 10.5, True),
            (60.0, 190.0, "Body text of the scope subsection is also fairly long here", 10.0),
            (60.0, 220.0, "1.1.1 Detail", 10.0, True),
            (60.0, 250.0, "Body text of the detail level paragraph goes here as well", 10.0),
            (60.0, 280.0, "2 Method", 12.0, True),
            (60.0, 310.0, "Body text of the method section that runs on for a while", 10.0),
        ])
        sections.build_sections(doc)
        levels = [(s["number"], s["level"]) for s in doc.sections if s["number"]]
        self.assertEqual(levels, [("1", 1), ("1.1", 2), ("1.1.1", 3), ("2", 1)])

    def test_section_span_covers_following_blocks(self):
        doc = build_page([
            (60.0, 100.0, "1 Introduction", 12.0, True),
            (60.0, 130.0, "Body text of the introduction that runs on for a while here", 10.0),
            (60.0, 160.0, "2 Method", 12.0, True),
            (60.0, 190.0, "Body text of the method section that runs on for a while", 10.0),
        ])
        sections.build_sections(doc)
        first = doc.sections[0]
        self.assertLess(first["block_order"], first["end_block_order"])
        self.assertGreater(first["chars"], 0)

    def test_language_agnostic_chinese_heading(self):
        doc = build_page([
            (60.0, 100.0, "第一章 绪论", 14.0, True),
            (60.0, 130.0, "这是一段正文内容，用于验证中文标题的层级识别。", 10.0),
        ])
        sections.build_sections(doc)
        self.assertTrue(doc.sections)
        self.assertEqual(doc.sections[0]["title"], "绪论")


class TestReferences(unittest.TestCase):
    def test_bibliography_entries_are_separate_records(self):
        doc = build_page([
            (60.0, 100.0, "References", 12.0, True),
            (60.0, 130.0, "[1] Author A. Reading order in two-column articles. J. Parsing, 2020.", 9.0),
            (60.0, 143.0, "[2] Author B. Table structure recovery. Proc. DocEng, 2021.", 9.0),
        ])
        sections.build_sections(doc)
        sections.extract_references(doc)
        self.assertEqual(len(doc.references), 2, doc.references)
        self.assertEqual(doc.references[0]["n"], "1")
        self.assertEqual(doc.references[1]["year"], "2021")

    def test_doi_is_extracted(self):
        doc = build_page([
            (60.0, 100.0, "References", 12.0, True),
            (60.0, 130.0, "[1] Author A. A title. 2020. doi:10.1000/xyz123", 9.0),
        ])
        sections.build_sections(doc)
        sections.extract_references(doc)
        self.assertEqual(doc.references[0]["doi"], "10.1000/xyz123")


class TestFormulas(unittest.TestCase):
    def test_display_equation_with_number(self):
        doc = build_page([
            (60.0, 100.0, "The model follows directly from the assumptions.", 10.0),
            (150.0, 140.0, "R = P / (1 + k T) (1)", 11.0),
        ])
        formulas.detect_formulas(doc)
        self.assertEqual(len(doc.formulas), 1)
        eq = doc.formulas[0]
        self.assertEqual(eq["number"], "1")
        self.assertGreaterEqual(eq["math_score"], 0.5)

    def test_superscript_is_marked(self):
        doc = build_page([(60.0, 100.0, "E = mc2", 10.0)])
        page = doc.pages[0]
        for w in page.words:
            if w.text == "mc2":
                w.text = "mc"
                w.rect = type(w.rect)(w.rect.x0, w.rect.y0, w.rect.x0 + 10, w.rect.y1)
        from litparse.model import Rect, Word
        page.words.append(Word("2", Rect(70, 91.5, 74, 95.5), size=7.0, page=1, seq=99, baseline=96.0))
        layout.order_document(doc)
        formulas.detect_formulas(doc)
        self.assertTrue(doc.formulas, "equation not detected")
        self.assertIn("<sup>", doc.formulas[0]["html"])

    def test_prose_with_an_equals_sign_is_not_an_equation(self):
        doc = build_page([
            (60.0, 100.0, "The variance is reported in the supplementary material of", 10.0),
            (60.0, 113.0, "the paper, where each value equals the median of the set.", 10.0),
        ])
        formulas.detect_formulas(doc)
        self.assertEqual(doc.formulas, [])

    def test_garbled_symbols_are_flagged(self):
        doc = build_page([(60.0, 100.0, "x = \ue001\ue002 + y", 10.0)])
        formulas.detect_formulas(doc)
        if doc.formulas:
            self.assertTrue(doc.formulas[0]["garbled"])


class TestSpecials(unittest.TestCase):
    def test_greek_and_operators_are_inventoried(self):
        items = formulas.specials("α + β ≤ 2∫")
        chars = {i["char"] for i in items}
        self.assertIn("α", chars)
        self.assertIn("≤", chars)
        self.assertIn("∫", chars)
        self.assertTrue(all(i["codepoint"].startswith("U+") for i in items))

    def test_formula_index_is_readable(self):
        doc = build_page([(150.0, 140.0, "R = P / (1 + k T) (1)", 11.0)])
        formulas.detect_formulas(doc)
        text = formula_index(doc)
        self.assertIn("eq. 1", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
