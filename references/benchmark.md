# Benchmark method and numbers

```bash
python3 tools/make_corpus.py samples     # regenerate the corpus
python3 tools/benchmark.py samples --write
```

## Corpus

Five files, written byte-by-byte by `tools/pdfwriter.py` (no third-party PDF
library), with `gold.json` carrying the intended reading order:

| file | what it exercises |
|---|---|
| `sample_single_column.pdf` | 2 pages, running head, page number, two headings, hyphenation |
| `sample_two_column.pdf` | spanning title, 2 columns, ruled table with a caption inside a column, footnote |
| `sample_cjk.pdf` | Chinese via Type0 / Identity-H + ToUnicode CMap |
| `sample_structure.pdf` | abstract, keywords, `1`/`1.1`/`2` headings, numbered equation, reference list |
| `sample_no_text_layer.pdf` | image-only page (OCR trigger) |
| `sample_encrypted.pdf` | `/Encrypt` in the trailer (refusal path) |

Because the PDFs are generated, the gold order is known by construction, not by
eyeballing — which is the only way an order metric means anything.

## Baseline

Deliberately fair: **every word sorted by y then x, joined per baseline**. That
is what a text dump produces and what an agent gets when it pastes extracted
text into its context. It is not a straw man built to lose.

## Metrics

**line purity** — for each gold line, the similarity (difflib ratio on
whitespace-free lowercase text) of its best matching output line. A clean parse
scores ~1.0. When a naive dump fuses the left and right column of one baseline,
half of that line belongs to the other column and the similarity drops to ~0.5.

Chosen over "order score" because order-by-position is a weak signal: an
interleaved dump still contains the left-column lines in the right relative
order, only with foreign text between them. Purity measures the pollution
directly.

**cells** — exact text match against the gold grid, cell by cell. The baseline
produces no table structure at all, hence 0.

**headings F1** — heading strings against the gold heading list, matched at
similarity > 0.75.

**seconds** — wall clock for one full parse including writing outputs.

## Results (this machine, builtin backend, no PDF library installed)

| sample | cols | purity naive | purity litparse | cells naive | cells litparse | headings F1 |
|---|---|---|---|---|---|---|
| sample_cjk.pdf | 1 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| sample_single_column.pdf | 1 | 0.93 | 0.93 | 1.00 | 1.00 | 1.00 |
| sample_structure.pdf | 1 | 0.93 | 0.93 | 1.00 | 1.00 | 1.00 |
| sample_two_column.pdf | 2 | 0.79 | 1.00 | 0.00 | 1.00 | 1.00 |

Mean purity: naive **0.91**, litparse **0.96**. Total parse time 0.11 s for
four documents.

## Reading these numbers honestly

* On a single-column page the baseline is already correct — 0.93 vs 0.93. Any
  tool claiming a large gain there is measuring something else.
* The gap appears exactly where the structure is: two columns (0.79 → 1.00) and
  tables (0.00 → 1.00).
* 0.79 rather than ~0.5 for the naive two-column case is arithmetic: the gold
  lines are shorter than the fused lines, so `2·M/(|a|+|b|)` stays relatively
  high even though every fused line mixes both columns. Reading a few rows of
  the naive output makes the failure obvious in a way the number understates.
* The corpus is small and synthetic. It proves the mechanisms work and pins
  regressions; it is not a claim about arbitrary publisher PDFs. For those, run
  `litparse parse` and read `coverage.json` first — it says whether anything was
  dropped, which is the failure that matters most.

## Reproducing a number

```bash
python3 tools/benchmark.py samples --write   # rewrites benchmark.json + benchmark.md
python3 -c "import json;print(json.load(open('benchmark.json'))['summary'])"
```
