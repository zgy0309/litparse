# Failure modes: what breaks, what the tool does, what you should do

Every row below was reproducible with the generated corpus
(`samples/sample_encrypted.pdf`, `samples/sample_no_text_layer.pdf`) or is
exercised by the unit tests.

## Encrypted PDF

Detected at trailer level (`/Encrypt`), reported as
`status: stuck` with the message:

> encrypted PDF: PDF is encrypted. Decrypt first (qpdf --decrypt / pikepdf) and
> rerun; no partial text is produced on purpose.

Why not try harder: decrypting needs RC4/AES, and a half-decrypted file produces
plausible garbage — the worst outcome for a parsing task that must be auditable.

Fix: `qpdf --decrypt in.pdf out.pdf`, or `pikepdf.open(...).save(...)`.
If `pymupdf` is installed it handles owner-password-empty files itself and the
document parses normally.

## No text layer (scanned pages)

Two outcomes, both explicit:

| OCR available | result |
|---|---|
| yes | page `method: "ocr"`, every word flagged `flags.ocr` + `flags.conf`, `run.ocr` records engine, dpi, language and median confidence |
| no | `status: stuck`, page flagged `no_text_layer`, `uncertainty` entry explains it |

OCR never mixes silently with digital text: the per-page `method` and per-word
flag make it visible in the output.

Control it with `--ocr auto|off|force`. `force` re-OCRs pages that already have
text — useful to compare engines, not useful for accuracy.

## Garbled glyphs (broken font mapping)

Symptom: text full of `\uE0xx` private-use characters, boxes, or `?`.

The audit counts PUA characters; above 5% of a page's characters the page is
flagged `private_use_glyphs`, the document goes `partial`, and formulas touching
them get `garbled: true` with a note. The text is **kept as-is** — guessing what
a glyph means is how wrong numbers get published.

Typical cause: a subset font without a `ToUnicode` CMap. If `pymupdf` or
`pdfplumber` is installed they often do better; try `--backend pymupdf`.

## Rotated pages

`/Rotate 90|180|270` is applied to the coordinates so the model always works in
"visible page" space, and `page.rotation` records the original. Text on rotated
pages is extracted normally. Pages mixing rotations in one file are fine.

## Unsupported stream filters

`pdfread` supports FlateDecode, ASCIIHexDecode and ASCII85Decode. Anything else
(JBIG2, JPX, CCITTFax for image-only content, LZW in old files) yields:

> page N: text may be incomplete

and the page is still returned, so the audit and the coverage numbers stay
meaningful.

## A table that is really a page column

The whitespace detector's prose guard (cell width / pitch, cell length) rejects
it. Test `test_two_column_page_is_not_a_table` pins this behaviour: a two-column
page must not be folded into a table block.

## A table with sentence-length cells and no rules

Rejected by the same guard (median cell length > 40 chars). Consequence: the
table's text stays in the reading flow as paragraphs. Nothing is lost; the
structure is not extracted. Workaround: prefer a ruled table, or add rules in
the source document.

## Mixed 1-column / 2-column page

The gutter must be empty for ≥70% of the page's lines. A page with a full-width
abstract on top and two columns below fails that test if the abstract is long
enough, and the page is read single-column. Consequence: the two-column part is
read line by line (interleaved). The audit will *not* flag it — no text is lost.
For such pages, compare `document.md` against the page image.

## Huge files

No hard limit, but the builtin reader is pure Python: roughly 0.4 s per dense
page. Use `--max-pages N` for a preview, or install `pymupdf` for speed. OCR is
the slow path (≈1 s/page at 300 dpi).

## Missing PDF in the case

If `case.json` names no PDF and there is not exactly one `.pdf` beside it, the
tool writes a `result.json` with
`status: failed`, the keys it searched, and the directory it looked in. It does
not guess.

## What the tool will never do

* invent text that is not in the file;
* report `success` while a page has no text;
* silently merge OCR text into digital text;
* fill a contract field with a plausible-looking value it did not extract.
