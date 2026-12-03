# litparse

**Page-anchored parsing of scientific PDFs — deterministic, dependency-free, and honest about what it could not read.**

Most "PDF to text" tools give you a river of characters. That is enough to
search, and not enough to *read*: a two-column paper read line by line produces
sentences stitched from two columns, a table becomes a paragraph of numbers, and
a superscript silently becomes a normal digit. Downstream — translation, Q&A,
knowledge extraction, reproduction — inherits the damage and no one notices
until a number is wrong.

`litparse` rebuilds the page instead: it knows where every word sits, what
typography is doing, and it keeps a page number and a bounding box on every
unit of text. When it cannot tell, it says so.

```
$ python3 -m litparse.cli parse samples/sample_two_column.pdf --out out/

litparse 1.0.0  case=sample_two_column  status=success
  backend      : builtin
  pages        : 1
  sections     : 1
  tables       : 1
  formulas     : 0
  coverage     : ok
  elapsed      : 0.058s
  outputs      : 16 files under out/
```

## Install

Nothing to install. Python 3.9+ and its standard library are enough — the
built-in PDF reader handles objects, streams, fonts, ToUnicode CMaps and vector
paths on its own.

Optional, used when present:

| Package / binary | What it adds |
|---|---|
| `pymupdf` | fastest path, gives glyph boxes + drawings + images in one pass |
| `pdfplumber` | alternative char-level extraction |
| `poppler-utils` (`pdftotext`, `pdftoppm`) | word boxes for text, and page rendering for OCR |
| `tesseract` | OCR for pages without a text layer |

`python3 -m litparse.cli check` prints what this machine actually has.

## Use

```bash
python3 run.py parse paper.pdf --out out/                 # parse a file
python3 run.py case /input/case.json --out /app/output    # harness entry
python3 run.py ask paper.pdf "sample size?"               # evidence retrieval
python3 run.py check paper.pdf                            # environment + probe
```

`run.py` adds `src/` to `sys.path` relative to itself, so it works from any
directory with nothing installed. `pip install -e .` also gives you a `litparse`
command.

```python
from litparse import pipeline

res = pipeline.parse("paper.pdf")
res.doc.sections        # hierarchy with page numbers
res.doc.tables          # cells incl. rowspan/colspan, plus markdown
res.doc.formulas        # equations with <sup>/<sub> and their numbers
res.doc.audit           # coverage verdict, orphan glyphs, per-page detail
```

## What comes out

`result.json` (harness contract), `document.json` (everything the parser knows),
`document.md` (readable reconstruction), `sections.md`, `tables/<id>.md|html`,
`text/page-NNN.txt`, `coverage.json`, `trace.jsonl`, `arm_manifest.json`,
`characterization.json`, `README.md`, `src/reproduce.py`.

Every block carries `page`, `bbox`, `order`, `column` and a `kind`, so a claim
can always be pointed back at the page it came from.

## How it works, and why

Three decisions carry most of the quality:

**Columns are found from vertical emptiness, not horizontal whitespace.** For
each x position the parser asks: over what share of *text lines* is this x
empty? A real gutter is empty for ~100% of lines; a title crossing it costs one;
a gap between two table columns is empty only where the table is, so it fails.
This single change fixes the two classic failures — a title that "covers" the
gutter, and baselines fused across both columns.

**Baselines are not lines.** Words are clustered by baseline first (so
superscripts stay attached), then a baseline that runs across a real gutter is
split there — and only there. Without that split the column detector never sees
a gutter at all.

**Tables are found before columns.** A full-page ruled table looks exactly like
a two-column page to a gutter detector, and a table inside a column fuses its
cells into the neighbouring prose. Detecting the table first lets the layout
pass exclude those lines from the column statistics, and lets merged cells be
recovered from the actual ruling segments (a face that no segment cuts *is* a
merged cell) instead of being guessed.

The rest is bookkeeping with the same principle: record what was decided, and
record what was not.

## Measured

Generated corpus, gold reading order, `python3 tools/benchmark.py samples`: the
corpus PDFs are **built, not committed** (they contain compressed binary streams),
so run `python3 tools/make_corpus.py` once first — or just `python3 tests/run_all.py`,
which regenerates anything missing before it asserts.

| sample | cols | purity naive | purity litparse | cells naive | cells litparse | headings F1 |
|---|---|---|---|---|---|---|
| sample_cjk.pdf | 1 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| sample_single_column.pdf | 1 | 0.93 | 0.93 | 1.00 | 1.00 | 1.00 |
| sample_structure.pdf | 1 | 0.93 | 0.93 | 1.00 | 1.00 | 1.00 |
| sample_two_column.pdf | 2 | 0.79 | 1.00 | 0.00 | 1.00 | 1.00 |

*Baseline* = every word sorted by y then x — what a text dump does. *Purity* =
for each gold line, the similarity of its best matching output line; interleaved
columns drag it down, a clean parse scores 1.0. On a single-column page there is
nothing to win, which is the honest result and is reported as such.

Mean purity: naive **0.91**, litparse **0.96**; total parse time 0.11 s for four
documents. The table column is the structural gap: a dump has no table at all
(0.00), the parser recovers all 12 cells including the merged one (1.00).

Full method and numbers: [`references/benchmark.md`](references/benchmark.md).

## Repository

```
SKILL.md              skill manifest: when to use, contract, guarantees, limits
run.py                portable entry point (no install, any cwd)
src/litparse/
  model.py            geometry + text primitives (Rect, Word, Line, Block, Page)
  pdfread.py          dependency-free PDF reader (objects, fonts, CMaps, paths)
  backends.py         pymupdf / pdfplumber / poppler / builtin, with fallback
  layout.py           lines, gutters, column-aware reading order
  tables.py           ruled + whitespace grids, merged cells, cross-page merge
  sections.py         heading hierarchy, references, abstract/keywords
  formulas.py         display equations, sup/sub markup, symbol inventory
  audit.py            coverage ledger, orphan glyphs, verdict
  retrieval.py        BM25-style passage retrieval with page anchors
  contract.py         case.json -> result.json + all artifacts
  pipeline.py         wiring, status, provenance
  cli.py              parse | case | ask | check
references/           algorithm notes, schema, failure modes, benchmark method
examples/             minimal call, example case.json, trimmed example result
samples/              generated corpus + gold.json (regenerate with tools/)
tools/                pdfwriter.py, make_corpus.py, benchmark.py,
                      gh_push.py, gh_verify.py (publish + verify without git)
tests/                47 tests: layout, tables, structure, reader, pipeline, contract
```

## Tests

```bash
python3 tests/run_all.py
# Ran 47 tests in 0.38s — OK
```

The corpus is generated byte-by-byte by `tools/pdfwriter.py`, so every glyph
position is known and a regression shows up as a wrong reading order rather than
a vague "looks different".

## Limits

* Geometry-driven order cannot follow text wrapped around a figure, or sidebars
  inside a column. Nothing is dropped, so the audit stays green; the order can
  still be wrong. Check pages with heavy figure wrapping.
* Whitespace tables: grid recovered, merged cells not. Marked `confidence 0.55`.
* Formulas are preserved as text + `<sup>`/`<sub>`, not converted to LaTeX.
* OCR quality belongs to tesseract; this tool only records what happened.
* RTL detection exists; visual reordering does not.
* Encrypted files are refused with instructions rather than half-parsed.

## License

MIT — see [LICENSE](LICENSE).
