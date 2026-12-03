# Reading order: the algorithm, and the knobs

The goal is the sequence a human reads, not the sequence a PDF stores. The PDF
stores glyphs with coordinates; everything else is inference.

## Stage 1 — baselines are not lines

`layout.build_lines` clusters words by **baseline**, tolerance `0.45 × size`.
Using the baseline rather than the bounding box is what keeps a superscript on
its line: a raised `2` in `mc²` overlaps the line's box but sits 4pt above its
baseline, and a bbox-centred rule would either drop it or promote it to its own
paragraph.

Consequence: a two-column page produces **one band per baseline** containing
words from both columns. That is expected, and Stage 3 splits it.

## Stage 2 — gutters from vertical emptiness

`layout.detect_gutters` scores every x by a single question:

> over what share of the text lines is this x empty?

Implementation: a `lines × x` bitmap of glyph coverage; a position qualifies
when at least 70% of lines leave it empty and the empty run is at least `0.9em`
wide. Runs are returned as gutters; bands are the intervals between them.

Why this and not the usual projection profile (count glyphs per x, find dips):

| situation | projection profile | vertical emptiness |
|---|---|---|
| two columns, dense text | works | works |
| centred title crossing the gutter | gutter disappears → columns fused | title covers one line of ~60 → still a gutter |
| baselines fused across columns | gutter disappears → fused lines never split | each fused line still leaves the gutter empty |
| 2-column table, no rules | dip at the gap → table read column-major (**wrong**) | gap empty only over the table's own rows → rejected |

Normalising per line rather than per page height also makes it scale-free: a
sparse page and a dense page behave the same way.

Guard: bands narrower than 15% of the text measure are dropped, because that
"column" is the sliver between the end of a justified line and a right-aligned
element (a page number, a table cell). Keeping it would split one column into two.

## Stage 3 — split the fused baselines

`layout.split_lines_at_gutters` splits a baseline band **only** where the gap
between two words falls inside a detected gutter and exceeds `1.25em`. Justified
inter-word spacing is ~0.3em, so the threshold has room; a title spanning both
columns has normal spacing at the gutter and is *not* split, which is exactly
what we want.

## Stage 4 — zones, then column-major

Lines that cross a gutter ("spanners": titles, wide captions, full-width tables,
footnotes) cut the page into horizontal zones:

```
zone 1        [ spanner: title            ]
zone 2        [ col 1 | col 2 ]
spanner       [ wide figure caption       ]
zone 3        [ col 1 | col 2 ]
```

Each zone is read left column fully, then right column fully. Spanners are
emitted at the z-boundary they sit on. Consecutive spanners within `1.6×size` are
grouped so a two-line title stays one unit.

Anything not matched to a zone (floating text) is appended by `(column, y)`
rather than dropped.

## Stage 5 — margins

`layout.running_heads_and_footers` marks a margin line as header/footer when its
digit-normalised signature repeats on ≥34% of pages, or when it is a bare page
number. Headers and footers are kept as blocks (`kind: header` / `footer`) so
they are visible, but excluded from the reading flow and from the flow text.

Small type in the bottom 20% is separated into a footnote band and appended at
the end of the page, which keeps footnote text out of the last body paragraph.

## Stage 6 — paragraphs

`_group_blocks` merges consecutive lines of the same column into a block unless:
the vertical gap exceeds `1.32 × leading`, size changes by >0.8pt, bold changes
on a short line, the indent shifts by >0.75em, a list marker appears, or the line
ends a sentence *and* the gap grows.

Joining undoes typography: end-of-line hyphenation is removed (`exam-` +
`ple` → `example`), CJK lines are concatenated without spaces, Latin lines get a
single space.

## Cross-page continuation

If block *n* is the last of a page and block *n+1* the first of the next, both
paragraphs, the first does not end in terminal punctuation and the second does
not start with a capital or a reference number, they are marked
`continues_next` / `continued_from`. Text is not silently concatenated: both
blocks keep their own page and bbox, so a quote can still cite the right page.

## Knobs worth changing

| Constant | File | Effect |
|---|---|---|
| `uncovered_min` (0.70) | `layout.detect_gutters` | lower → more columns detected on sparse pages, more false gutters |
| `min_ratio` (0.15) | `layout.bands_from_gutters` | raise to reject narrow marginalia columns harder |
| `1.25em` split threshold | `layout.split_lines_at_gutters` | lower splits on wide word-spacing |
| `0.45` baseline tolerance | `layout.build_lines` | raise to keep very large superscripts attached; too high merges tight lines |
| `1.32 × leading` | `layout._should_break` | paragraph-break sensitivity |

## What this cannot do

* Text wrapped around a figure: the wrap breaks the column's line lengths and
  the figure caption may be ordered before the text that visually precedes it.
* A sidebar inside a column: it becomes part of that column's flow.
* Marginal notes outside the text measure: ordered after the column they sit
  next to.

None of these drop text, so the audit stays `ok` — they are ordering errors, and
the only defence is looking at the page image for figure-heavy pages.
