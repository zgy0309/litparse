# Minimal call

Input: one PDF (`samples/sample_two_column.pdf`, 1 page, 2 columns, one ruled table).

## Command

```bash
python3 -m litparse.cli parse samples/sample_two_column.pdf --out out/
```

## Stdout

```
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

## What the reading order came out as (example output, abridged)

```
[paragraph] Preprint submitted to Elsevier
[title    ] Reading Order in Two-Column Articles
[paragraph] A. Author, B. Author
[paragraph] Interleaving is the commonest failure a parser shows on a two-column
            page: read in y order it alternates between columns and produces
            sentences the paper never contained. …
[caption  ] Table 1: Measured latency of three parsers
[table    ] Parser | Time | Order  ·  flat | 12.1 | no  ·  zone | 3.4 | yes …
[paragraph] A second paragraph in the left column resumes after the table and runs on.
[paragraph] On the right-hand side the text starts again at the top of the column …
[footnote ] 1 Footnote: funding was provided by the parsing fund.
```

The left column — paragraph, caption, table, paragraph — is emitted before the
right column, and the table is one block instead of nine loose numbers.

## Harness form

```bash
python3 -m litparse.cli case examples/case.example.json --out out/
```

The same run, with `output_contract.fields` filled from the parse and the
unknown fields declared unresolved
([`result.example.json`](result.example.json) is that output, trimmed).
