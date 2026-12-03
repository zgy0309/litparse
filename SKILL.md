---
name: litparse
description: "Parse a scientific paper PDF into page-anchored, auditable structure: correct multi-column reading order, tables with merged cells, section hierarchy, formulas with superscripts/subscripts, references, and a per-page coverage audit. Use when asked to read/parse/extract a paper PDF, answer questions from a PDF with citations to page and position, reproduce or verify a paper's numbers, convert a PDF to Markdown/JSON, or check whether an extraction dropped text. Triggers: '解析这篇文献', '读取 PDF', 'parse this paper', 'extract the tables', '为什么正文缺了一段', '双栏顺序错乱', '扫描版 PDF', 'PDF to markdown', 'cite the page', '文献文档解析'."
---

# litparse — page-anchored literature PDF parsing

A PDF is not a text file. Reading one means deciding **where each glyph sits**,
**in what order a human would read it**, and **which structures the typography
encodes** — columns, tables, headings, equations, footnotes. Getting the order
wrong silently corrupts everything downstream: translation, Q&A, knowledge
extraction all inherit sentences that never existed.

This skill does that reconstruction deterministically, keeps a page + bounding
box on every unit of text, and audits its own coverage so that "I could not read
this part" is a statement in the output rather than a silent gap.

## What it produces

| Structure | Detail |
|---|---|
| reading order | column-aware; left column fully before right, spanners (title, wide figure, full-width table) cut the page into zones |
| blocks | `title / heading / paragraph / caption / table / formula / list / reference / footnote / header / footer`, each with `page` + `bbox` + `order` |
| sections | numbering-aware hierarchy (`1`, `1.2`, `1.2.3`, `第3章`, `A.`), with the page each section starts on and the block range it covers |
| tables | rows, columns, merged cells (`rowspan`/`colspan`), multi-level headers, cross-page continuation, Markdown + HTML |
| formulas | display equations with their numbers, `<sup>`/`<sub>` markup, and the special-character inventory |
| references | one record per bibliography entry with page, year and DOI when present |
| audit | per-page orphan glyphs, glyph ledger, private-use characters, no-text-layer pages |

## When to use

* a PDF must be **read** (summarised, questioned, cited, compared) rather than
  merely dumped;
* numbers, tables or equations from a paper must be **quoted with a location**;
* an extraction must be **checked** — "did anything get dropped?";
* a scan needs OCR with an honest record of what was recognised.

Not for: image-only scans with no OCR engine installed (it will say so), DRM
protected files, or PDFs whose only wanted content is a figure image.

## Quick start

`run.py` resolves the package relative to itself, so it works from any working
directory and with no install:

```bash
python3 run.py parse paper.pdf --out out/          # one file -> structured output
python3 run.py check                               # what this machine has
python3 run.py ask paper.pdf "what is the sample size?"   # evidence for a question
```

Equivalent module form if you prefer `PYTHONPATH`: `PYTHONPATH=src python3 -m
litparse.cli parse paper.pdf --out out/`.

`--backend pymupdf|pdfplumber|poppler|builtin` forces an extractor; the default
is the best available in that order, ending at the dependency-free `builtin`
reader. `--ocr auto|off|force` controls the scan fallback.

Inside a harness that supplies `case.json` + `task.md`:

```bash
python3 run.py case /input/case.json --task /input/task.md --out /app/output
```

Exit codes: `0` success, `2` partial, `3` stuck (encrypted / no text), `4` failed.

## Harness contract

`case.json` is read tolerantly: the PDF is found through `pdf`, `pdf_path`,
`file`, `path`, `input`, `source`, or as the only PDF beside the case file;
the identifier comes from `case_id` / `id` / `name`.

`result.json` always contains:

```json
{
  "case_id": "...",
  "status": "success | partial | stuck | failed",
  "input":  {"file": "...", "sha256": "...", "bytes": 0, "pages": 0},
  "result": {"meta": {...}, "sections": [], "tables": [], "formulas": [],
             "figures": [], "references": [], "text": "...", "markdown": "...",
             "evidence": [], "coverage": {}},
  "evidence":    [{"kind": "section|table|formula", "page": 3, "bbox": [], "quote": "..."}],
  "uncertainty": [{"item": "...", "issue": "...", "handling": "..."}],
  "answers":     [{"question": "...", "passages": [{"page": 4, "bbox": [], "quote": "..."}]}],
  "run":         {"backend": "...", "version": "...", "elapsed_s": 0.0, "warnings": []},
  "changes":     [{"at": "...", "event": "parse", "detail": "..."}]
}
```

If the case declares `output_contract` (a field list, or a JSON-schema whose
`properties` are the wanted fields), every requested name is filled from the
canonical result. Names that cannot be filled are listed in
`contract.unresolved` with the reason — never invented. See
`references/output-schema.md` for the full field list and the alias table.

### Run artifacts

A case run leaves behind the machine-checkable trail, not just the answer:

| File | What it records |
|---|---|
| `result.json` | the contract answer (fields above) |
| `trace.jsonl` | one line per stage: input → extract → layout → structure → audit → answer |
| `results/run.log` | status, counts, backend warnings, per-page block numbers |
| `characterization.json` | what this run actually measured (backend chain, geometry, timings) |
| `coverage.json` | per-page audit: orphan glyphs, glyph ledger, no-text-layer flags |
| `document.md`, `sections.md` | human-readable text and outline, both page-tagged |
| `text/page-NNN.txt` | exactly what was read off each page — the diff target when a page looks wrong |
| `tables/<id>.md|html` | the reconstructed grid, merged cells included |
| `src/reproduce.py` | re-runs the same parse without the agent in the loop |

The run record is written twice on purpose: `results/run.log` + `trace.jsonl` for
readability, and `execution/run.log`, `execution/results/summary.json`,
`trace/trace.jsonl` for the bundle layout that artifact checks look for. Same
bytes, so the two can never disagree.

## Pipeline

| Stage | Module | What it decides | On doubt |
|---|---|---|---|
| extract | `backends.py`, `pdfread.py` | glyph boxes, fonts, vector paths, images | falls to the next backend; records why |
| lines | `layout.build_lines` | baseline bands, sup/sub stay attached | — |
| tables | `tables.detect_page_tables` | ruled grids, whitespace grids | confidence + notes |
| columns | `layout.detect_gutters` | gutters as x-ranges empty for most *lines* | degenerate bands dropped |
| order | `layout._order_page` | zone cut at spanners, column-major inside zones | floats appended by position |
| structure | `sections.py` | headings, hierarchy, references | numbering beats font size |
| formulas | `formulas.py` | display equations, script markup | garbled symbols flagged |
| audit | `audit.py` | orphan glyphs, glyph ledger, PUA ratio | verdict degrades to `partial` |

Each stage writes into the document model (`model.py`); nothing is inferred
twice, and every stage can be run alone for debugging.

## Guarantees

1. **Every text unit is anchored.** No block exists without a page number and a
   bounding box, so any claim can be pointed back at the page.
2. **Order is column-aware.** Fused baselines are split at real gutters, and
   full-width elements cut the page into zones instead of interleaving columns.
3. **Dropped text is reported, not hidden.** The audit counts glyphs outside
   every block and prints examples with coordinates.
4. **Uncertainty is explicit.** Whitespace tables, OCR pages and private-use
   characters are flagged in `uncertainty`, and the status becomes `partial`.
5. **Deterministic.** Same input, same output; no network, no model calls.
6. **Dependency-free core.** The `builtin` reader parses PDFs with the standard
   library alone, so the skill never fails for lack of an installed package.

## Honest failure modes

| Situation | Behaviour |
|---|---|
| encrypted PDF | `status: stuck`, tells you to run `qpdf --decrypt`; produces no half-parsed text |
| no text layer, OCR available | OCR runs, words carry `flags.ocr` + confidence, page `method: ocr` |
| no text layer, no OCR | `status: stuck`, page flagged `no_text_layer` |
| rotated pages | geometry converted to the visible page; `/Rotate` recorded |
| broken font mapping | private-use glyphs counted and flagged, not guessed |
| unsupported stream filter | page reports `text may be incomplete` in warnings |
| 2-column page vs 2-column table | distinguished by column-fill ratio and cell width; a prose page is never eaten as a table |
| mixed 1-column / 2-column page | gutter must be empty for ≥70% of lines, else single-column order is used |

## Limits (read before trusting a number)

* Reading order is geometric. Pages with text wrapped around figures, or with
  sidebars inside a column, can still be ordered imperfectly; the audit will not
  catch that, because nothing was dropped.
* Whitespace tables recover the grid but not merged cells; they are marked
  `confidence 0.55` and carry a note.
* Formula output is text + script markup, not LaTeX. Symbols are preserved, the
  structure is not converted.
* OCR quality is the engine's; only the record-keeping is ours.
* RTL scripts are detected but not visually reordered.

## Self-check

```bash
python3 tests/run_all.py        # 47 tests, no network
python3 tools/benchmark.py samples   # order/cells/headings vs a naive baseline
python3 run.py check paper.pdf  # backends, OCR, and a probe parse

If a page looks wrong: `text/page-NNN.txt` (what was read), `coverage.json`
(whether anything was dropped), `document.json → pages[i].blocks` (order and
bboxes), `tables/<id>.md` (the reconstructed grid).

## Files

```
SKILL.md                  this file
run.py                    portable entry point (no install, any cwd)
src/litparse/             the parser (model, pdfread, backends, layout, tables,
                          sections, formulas, audit, retrieval, contract, cli)
references/               algorithm notes, output schema, failure modes, benchmark
examples/                 minimal call, example case.json, trimmed example result
samples/                  generated corpus + gold reading order
tools/                    corpus generator, PDF writer, benchmark,
                          gh_push.py + gh_verify.py (publish and verify the repo
                          without a git binary — REST only)
tests/                    unit + end-to-end tests
```
