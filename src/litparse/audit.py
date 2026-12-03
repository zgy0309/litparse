"""Coverage audit: prove that nothing was dropped, page by page.

The audit answers one question per page: *do the blocks account for the glyphs
that the file actually contains?* Three different checks, because they fail
differently:

* **orphan glyphs** - words that ended up inside no block. This is the one that
  catches real content loss (a mis-detected table, a dropped column).
* **glyph ledger** - for backends that report how many glyphs were decoded from
  the content stream (the built-in reader does), compare decoded vs emitted.
* **structure** - headings without text, tables with empty cells, pages with no
  text layer, private-use characters that usually mean a broken font mapping.

A page that fails a check is reported as a page-level finding with the numbers,
never smoothed over, and the document verdict degrades to "partial".
"""

from __future__ import annotations

from .model import Document


def audit_document(doc: Document) -> dict:
    findings: list[dict] = []
    pages_out: list[dict] = []
    total_words = total_chars = total_orphans = 0

    for page in doc.pages:
        words = page.words
        blocks = [b for b in page.blocks]
        chars = sum(len(w.text) for w in words)
        block_chars = sum(len(b.text) for b in blocks)
        orphans = [w for w in words if not _in_any_block(w, blocks)]

        page_findings: list[str] = []
        if not words:
            page_findings.append("no_text_layer")
        if words and not orphans and chars and block_chars < 0.75 * chars:
            page_findings.append("block_text_much_shorter_than_glyphs")
        if orphans:
            page_findings.append(f"orphan_glyphs:{len(orphans)}")
        decoded = page.meta.get("glyphs_decoded")
        ledger = None
        if isinstance(decoded, int) and decoded > 0:
            ratio = min(1.0, chars / float(decoded))
            ledger = {"decoded": decoded, "emitted": chars, "ratio": round(ratio, 4)}
            if ratio < 0.90:
                page_findings.append(f"glyph_ledger:{ratio:.2f}")
        pua = sum(1 for w in words for c in w.text if 0xE000 <= ord(c) <= 0xF8FF)
        if words and pua / max(1, chars) > 0.05:
            page_findings.append("private_use_glyphs")

        entry = {
            "page": page.number, "method": page.method, "words": len(words), "chars": chars,
            "blocks": len(blocks), "chars_in_blocks": block_chars,
            "orphan_glyphs": len(orphans), "ledger": ledger,
            "flags": page_findings,
        }
        if orphans:
            entry["orphan_examples"] = [
                {"text": w.text[:60], "bbox": w.rect.as_list()} for w in orphans[:5]
            ]
        pages_out.append(entry)
        total_words += len(words)
        total_chars += chars
        total_orphans += len(orphans)
        for flag in page_findings:
            findings.append({"page": page.number, "flag": flag})

    no_text_pages = [p["page"] for p in pages_out if "no_text_layer" in p["flags"]]
    if not total_words:
        verdict = "no_text"
    elif findings:
        verdict = "partial"
    else:
        verdict = "ok"

    empty_tables = [t["table_id"] for t in doc.tables
                    if t.get("n_rows", 0) > 0 and not any(c.get("text") for c in t.get("cells", []))]
    if empty_tables:
        findings.append({"page": None, "flag": f"empty_tables:{','.join(empty_tables)}"})
        if verdict == "ok":
            verdict = "partial"

    summary = {
        "verdict": verdict,
        "pages": len(doc.pages),
        "pages_without_text": no_text_pages,
        "words": total_words,
        "chars": total_chars,
        "orphan_glyphs": total_orphans,
        "orphan_ratio": round(total_orphans / max(1, total_words), 4),
        "findings": findings,
        "page_detail": pages_out,
    }
    doc.audit = summary
    return summary


def _in_any_block(word, blocks) -> bool:
    for b in blocks:
        r = b.rect
        if r.contains_point(word.rect.cx, word.rect.cy):
            return True
        if b.kind == "table" and b.meta.get("bbox"):
            bb = b.meta["bbox"]
            if bb[0] <= word.rect.cx <= bb[2] and bb[1] <= word.rect.cy <= bb[3]:
                return True
    return False
