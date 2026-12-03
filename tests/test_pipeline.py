"""End-to-end tests: corpus PDFs -> pipeline -> result.json contract."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import make_corpus  # noqa: E402
from litparse import contract, pipeline, retrieval  # noqa: E402
from litparse.pdfread import EncryptedPDF, extract_pages  # noqa: E402

SAMPLES = os.path.join(ROOT, "samples")


def setUpModule() -> None:
    # The corpus PDFs are generated, not committed: `tools/make_corpus.py` rebuilds
    # them byte for byte. Presence of gold.json alone is not enough — a checkout that
    # kept the gold file but lost the binaries must still regenerate them.
    if not os.path.exists(os.path.join(SAMPLES, "sample_two_column.pdf")) or \
            not os.path.exists(os.path.join(SAMPLES, "gold.json")):
        make_corpus.OUT = SAMPLES
        make_corpus.main()


class TestPdfReader(unittest.TestCase):
    def test_words_have_positions(self):
        pages, warnings = extract_pages(os.path.join(SAMPLES, "sample_single_column.pdf"))
        self.assertEqual(len(pages), 2)
        words = pages[0].words
        self.assertTrue(words)
        first = words[0]
        self.assertLess(first.rect.x0, first.rect.x1)
        self.assertLess(first.rect.y0, first.rect.y1)
        self.assertAlmostEqual(first.rect.x0, 60.0, delta=1.0)

    def test_cjk_via_tounicode(self):
        pages, _ = extract_pages(os.path.join(SAMPLES, "sample_cjk.pdf"))
        text = "".join(w.text for w in pages[0].words)
        self.assertIn("文献", text)

    def test_encrypted_is_detected_not_parsed(self):
        with self.assertRaises(EncryptedPDF):
            extract_pages(os.path.join(SAMPLES, "sample_encrypted.pdf"))


class TestPipeline(unittest.TestCase):
    def test_two_column_reading_order(self):
        res = pipeline.parse(os.path.join(SAMPLES, "sample_two_column.pdf"))
        order = [b.kind for b in res.doc.flow()]
        self.assertIn("table", order)
        left = next(b for b in res.doc.flow() if b.text.startswith("Interleaving"))
        right = next(b for b in res.doc.flow() if b.text.startswith("On the right-hand"))
        self.assertLess(left.order, right.order)
        self.assertEqual(res.status, "success")

    def test_table_reconstructed(self):
        res = pipeline.parse(os.path.join(SAMPLES, "sample_two_column.pdf"))
        self.assertEqual(len(res.doc.tables), 1)
        t = res.doc.tables[0]
        self.assertEqual((t["n_rows"], t["n_cols"]), (4, 3))
        self.assertEqual(t["cells"][0]["text"], "Parser")
        self.assertEqual(t["method"], "ruled")

    def test_sections_and_headings(self):
        res = pipeline.parse(os.path.join(SAMPLES, "sample_single_column.pdf"))
        numbers = [s["number"] for s in res.doc.sections if s["number"]]
        self.assertIn("1", numbers)
        self.assertIn("2", numbers)

    def test_no_text_layer_is_stuck_not_empty_success(self):
        res = pipeline.parse(os.path.join(SAMPLES, "sample_no_text_layer.pdf"))
        self.assertEqual(res.status, "stuck")
        self.assertIn("no text", res.error.lower())

    def test_encrypted_status_has_advice(self):
        res = pipeline.parse(os.path.join(SAMPLES, "sample_encrypted.pdf"))
        self.assertEqual(res.status, "stuck")
        self.assertIn("qpdf", res.error)

    def test_audit_reports_no_orphans(self):
        res = pipeline.parse(os.path.join(SAMPLES, "sample_two_column.pdf"))
        self.assertEqual(res.doc.audit["verdict"], "ok")
        self.assertEqual(res.doc.audit["orphan_glyphs"], 0)

    def test_every_block_is_page_anchored(self):
        res = pipeline.parse(os.path.join(SAMPLES, "sample_single_column.pdf"))
        for b in res.doc.flow():
            self.assertGreaterEqual(b.page, 1)
            self.assertTrue(b.rect.as_list())


class TestContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="litparse-case-")
        shutil.copy(os.path.join(SAMPLES, "sample_two_column.pdf"),
                    os.path.join(self.tmp, "paper.pdf"))
        self.case = {
            "case_id": "unit-case-1",
            "input": {"pdf": "paper.pdf"},
            "output_contract": {"fields": ["title", "tables", "page_count", "nonsense_field"]},
        }
        with open(os.path.join(self.tmp, "case.json"), "w", encoding="utf-8") as fh:
            json.dump(self.case, fh)
        with open(os.path.join(self.tmp, "task.md"), "w", encoding="utf-8") as fh:
            fh.write("What are the latencies in the table?\n")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_contract_fields_filled_and_gaps_declared(self):
        loaded = contract.load_case(os.path.join(self.tmp, "case.json"))
        res = pipeline.parse(loaded["_pdf"])
        result = contract.build_result(res, loaded, pipeline.ParseOptions(), 0.0)
        self.assertEqual(result["case_id"], "unit-case-1")
        fields = result["contract"]["fields"]
        self.assertEqual(fields["page_count"], 1)
        self.assertEqual(fields["title"], "Reading Order in Two-Column Articles")
        self.assertEqual(len(fields["tables"]), 1)
        unresolved = {u["field"] for u in result["contract"]["unresolved"]}
        self.assertIn("nonsense_field", unresolved)

    def test_outputs_written(self):
        loaded = contract.load_case(os.path.join(self.tmp, "case.json"))
        res = pipeline.parse(loaded["_pdf"])
        result = contract.build_result(res, loaded, pipeline.ParseOptions(), 0.0)
        out = os.path.join(self.tmp, "out")
        written = contract.write_outputs(result, res, out)
        for name in ("result.json", "document.json", "coverage.json", "trace.jsonl",
                     "arm_manifest.json", "characterization.json", "document.md",
                     "text/full.txt"):
            self.assertTrue(os.path.exists(os.path.join(out, name)), name)
        with open(os.path.join(out, "result.json"), encoding="utf-8") as fh:
            payload = json.load(fh)
        self.assertEqual(payload["status"], "success")
        self.assertGreater(len(written), 8)

    def test_retrieval_finds_the_table_row(self):
        loaded = contract.load_case(os.path.join(self.tmp, "case.json"))
        res = pipeline.parse(loaded["_pdf"])
        hits = retrieval.retrieve(res.doc, "hybrid latency 2.9", k=3)
        self.assertTrue(hits)
        self.assertTrue(any("2.9" in h["quote"] for h in hits), hits)


if __name__ == "__main__":
    unittest.main(verbosity=2)
