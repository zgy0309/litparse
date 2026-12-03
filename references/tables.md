# Tables: ruled, whitespace, merged cells, page breaks

Two detectors run on every page, in this order, because they fail differently.

## Ruled tables — cells are faces of the ruling arrangement

`tables._table_from_rulings` does not guess a grid from a bounding box. It:

1. collects ruling segments (`h` / `v` graphics, including thin filled rects);
2. clusters their positions into `xs` and `ys`;
3. builds the grid of faces;
4. **unions two adjacent faces when no segment separates them**;
5. reads words into each merged region.

Step 4 is the merged-cell story. A cell spanning two columns is simply a face
that no vertical segment cuts, so `colspan` falls out of the geometry:

```
+-------+-------+-------+        xs = [60,180,290,400]
| Sample| Value | Units |        the v-segment at x=180
+-------+-------+-------+        exists for rows 0 and 2 only
| merged across two    |  <- no v-segment at x=180 on this row
+-------+-------+-------+        => faces (1,0) and (1,1) are one cell
| Beta  | 12.5  |  mm   |           colspan = 2
+-------+-------+-------+
```

Words are assigned by the centre point of the word box, so a word hanging over a
cell boundary still lands in the cell it belongs to.

Header rows: leading rows whose cells are mostly non-numeric, while the body is
mostly numeric, are accepted as header (`header_rows`), capped at 2.

## Whitespace tables — aligned starts, short cells

`tables._whitespace_tables` splits lines into cell candidates on gaps > 1.6em,
then keeps runs of ≥3 rows with ≥2 candidates each. Columns are the starts that
at least two rows agree on (±4pt).

The hard part is not finding the grid, it is **not eating prose**. A two-column
page is structurally identical to a two-column table. Two guards:

| guard | prose | table |
|---|---|---|
| median cell width / column pitch ≤ 0.72 | ~0.95 (justified text fills its column) | ~0.15 |
| median cell length ≤ 40 chars | 40–80 | 3–20 |

Both are checked; failing either rejects the candidate. A text-heavy table with
sentence-length cells will be rejected too — that is a deliberate trade: dropping
a column of body text into a "table" destroys the flow, while missing one table
only costs that table.

Whitespace tables get `confidence 0.55` and a note saying merged cells were not
detected.

## Order of operations (matters)

```
build lines -> detect tables -> detect gutters (excluding table regions)
            -> split lines -> order -> fold tables into the flow
```

If tables were detected after the columns, a full-page ruled table would be read
as a multi-column page (cells become columns), and a table inside a column would
have its cells fused with the neighbouring prose. Detecting first also means the
caption above a table can be attached before anything is reordered.

Folding replaces the blocks inside the table region with a single `kind: table`
block at the position of the table's top edge, keeping `markdown`, `cells`,
`n_rows`, `n_cols`, `header_rows` and the caption in the block metadata.

## Cross-page continuation

A table continuing on the next page is merged when:

* the next page's table starts in the top ~260pt;
* `n_cols` matches and the left/right edges agree within 8pt;
* **and** the first row repeats the previous header, or the continuation carries
  its own `Table N` caption.

When the header repeats it is dropped from the second part, so the merged table
has one header and no duplicated row. The merged table records
`pages: [1, 2]` and a note `continued on page 2`.

## Output

```json
{
  "table_id": "p1-t1", "page": 1, "pages": [1], "bbox": [60,210,290,274],
  "n_rows": 4, "n_cols": 3, "header_rows": 1, "method": "ruled",
  "confidence": 0.92, "caption": "Table 1: Measured latency of three parsers",
  "cells": [{"r": 0, "c": 0, "text": "Parser", "is_header": true,
             "bbox": [60,210,160,226]},
            {"r": 1, "c": 0, "text": "merged", "colspan": 2}],
  "markdown": "| Parser | Time | Order |\n| --- | --- | --- |\n..."
}
```

`rowspan` / `colspan` appear only when > 1, so the default JSON stays small.

## Checking a table by hand

1. `tables/<id>.md` — the Markdown, for reading.
2. `tables/<id>.html` — same cells with `rowspan`/`colspan`, for a browser.
3. `document.json → pages[i].graphics` — the ruling segments the detector saw.
4. `coverage.json` — a table whose cells all came out empty is flagged as
   `empty_tables:<id>`.

If a table looks wrong, the usual causes are: ruling drawn as one big rectangle
(everything merges into one cell — visible as `n_rows: 1`), or a table with no
rules whose cells are longer than 40 characters (rejected by the prose guard).
