# Output schema and the case contract

## result.json

```jsonc
{
  "case_id": "string",                    // from case.json: case_id|id|name|slug
  "status": "success|partial|stuck|failed",
  "input": {"file": "", "path": "", "sha256": "", "bytes": 0, "pages": 0},

  "result": {
    "meta": {"title", "authors", "abstract", "keywords", "language",
             "page_count", "columns", "body_font_size", "sha256"},
    "sections": [section],
    "outline": "markdown one-liner per section",
    "tables": [table],
    "formulas": [formula],
    "figures": [figure],
    "references": [reference],
    "text": "full flow text (header/footer excluded)",
    "markdown": "readable reconstruction",
    "evidence": [pointer],
    "coverage": coverage
  },

  "evidence": [pointer],
  "uncertainty": [{"item", "issue", "handling"}],
  "answers": [{"question", "passages": [pointer]}],
  "run": {"tool", "version", "backend", "python", "elapsed_s",
          "started_epoch", "options", "warnings", "ocr", "error"},
  "changes": [{"at", "event", "detail"}],
  "contract": {"requested", "fields", "unresolved"}
}
```

`status` is derived, never asserted: `success` when the audit finds nothing,
`partial` when any page has a finding (orphan glyphs, suspicious ledger, PUA
characters, low-confidence table), `stuck` when there is no text and no OCR (or
the file is encrypted), `failed` for an unreadable file.

## section

```jsonc
{"id": "s3", "level": 2, "number": "2.1", "title": "Column detection",
 "heading": "2.1 Column detection", "page": 4,
 "block_order": 37, "end_block_order": 52,
 "bbox": [x0, y0, x1, y1], "chars": 2841, "children": ["s4", "s5"]}
```

`level` is normalised to start at 1 and never jump by more than 1. When the
heading carries a number, the number's depth decides the level (exact); font size
is only the fallback.

## table

```jsonc
{"table_id": "p4-t2", "page": 4, "pages": [4, 5], "bbox": [],
 "n_rows": 7, "n_cols": 4, "header_rows": 1,
 "method": "ruled|whitespace", "confidence": 0.92,
 "caption": "...", "label": "2", "notes": ["continued on page 5"],
 "cells": [{"r": 0, "c": 0, "text": "...", "rowspan": 2, "colspan": 3,
            "is_header": true, "bbox": []}],
 "markdown": "| ... |"}
```

## formula

```jsonc
{"id": "eq7", "number": "12", "page": 5, "bbox": [],
 "text": "E = mc 2", "text_with_scripts": "E = mc^2",
 "html": "E = mc<sup>2</sup>", "math_score": 0.72,
 "sup": 1, "sub": 0,
 "specials": [{"char": "α", "codepoint": "U+03B1", "name": "GREEK SMALL LETTER ALPHA"}],
 "garbled": false, "column": 0, "block_order": 61}
```

## pointer (evidence / passage)

```jsonc
{"kind": "section|table|formula", "page": 4, "bbox": [], "quote": "...",
 "section_id": "s3", "table_id": "p4-t2", "formula_id": "eq7"}
```

Retrieval passages add `score`, `section` and `order`.

## coverage

```jsonc
{"verdict": "ok|partial|no_text",
 "pages": 9, "pages_without_text": [], "words": 4211, "chars": 25410,
 "orphan_glyphs": 0, "orphan_ratio": 0.0,
 "findings": [{"page": 7, "flag": "glyph_ledger:0.81"}],
 "page_detail": [{"page": 1, "method": "builtin", "words": 512, "chars": 3104,
                  "blocks": 11, "chars_in_blocks": 3098, "orphan_glyphs": 0,
                  "ledger": {"decoded": 3204, "emitted": 3104, "ratio": 0.969},
                  "flags": []}]}
```

Flags: `no_text_layer`, `orphan_glyphs:N`, `glyph_ledger:0.81`,
`block_text_much_shorter_than_glyphs`, `private_use_glyphs`.

The glyph ledger exists only for the builtin backend, because it is the only one
that can count glyphs as they are decoded from the content stream.

## output_contract mapping

`case.json` may declare the fields the harness wants:

```json
{"output_contract": {"fields": ["title", "sections", "tables", "page_count"]}}
```

A JSON-schema shape is also accepted: `{"schema": {"properties": {...}}}`.

Requested names are resolved through this alias table (case-insensitive):

| requested | canonical |
|---|---|
| title, paper_title | `result.meta.title` |
| authors, author | `result.meta.authors` |
| abstract | `result.meta.abstract` |
| keywords | `result.meta.keywords` |
| language | `result.meta.language` |
| page_count, pages, num_pages | `result.meta.page_count` |
| sections, section_tree, structure | `result.sections` |
| outline | `result.outline` |
| tables, table | `result.tables` |
| formulas, equations, formula | `result.formulas` |
| figures, captions, figure_captions | `result.figures` |
| references, bibliography, citations | `result.references` |
| text, full_text, content | `result.text` |
| markdown | `result.markdown` |
| evidence, citations_with_pages | `result.evidence` |
| uncertainty, limitations | top-level `uncertainty` |
| status | top-level `status` |
| coverage, quality | `result.coverage` |

Anything else lands in `contract.unresolved` with a reason
(`no mapping from canonical fields`, or `parsed document has no value for this
field`). The evaluator can therefore tell a missing *capability* from a genuinely
empty *document*.

## Exit codes

| code | meaning |
|---|---|
| 0 | success |
| 2 | partial (a page or a structure has a finding) |
| 3 | stuck (encrypted, or no text and no OCR) |
| 4 | failed (unreadable / not found) |
