# Running inside a harness

The evaluation platform supplies `/input/case.json` and `/input/task.md`, and
reads `/app/output/result.json`. This file is what to check when a run inside a
harness behaves differently from a local run.

## Invocation

```bash
python3 -m litparse.cli case /input/case.json --task /input/task.md --out /app/output
```

Equivalent: `PYTHONPATH=src python3 -m litparse.cli case ...` from a checkout,
or `litparse case ...` after `pip install -e .`.

Exit codes: `0` success, `2` partial, `3` stuck, `4` failed. A harness that only
reads stdout still gets a JSON summary with `--json`.

## case.json shapes that work

All of these resolve to the same PDF:

```json
{"case_id": "c1", "pdf": "paper.pdf"}
{"case_id": "c1", "input": {"pdf": "/input/paper.pdf"}}
{"case_id": "c1", "input": {"files": [{"path": "materials/paper.pdf"}]}}
{"id": "c1", "document": "paper.pdf"}
{"case_id": "c1"}                      // single PDF next to case.json
```

Relative paths are resolved against: the case file's directory, its parent,
`/input`, then the current directory. The identifier comes from `case_id`,
`caseId`, `id`, `name`, `slug`, then the PDF's basename.

Field requests:

```json
{"output_contract": {"fields": ["title", "sections", "tables"]}}
{"output_contract": {"schema": {"properties": {"title": {}, "tables": {}}}}}
{"required_fields": ["title"]}
```

Ambiguous or unknown names are reported in `contract.unresolved`; see
`output-schema.md` for the alias table.

## Outputs written

| file | purpose |
|---|---|
| `result.json` | the contract document; start here |
| `document.json` | full parse: pages, blocks, lines, words, graphics, tables, audit |
| `document.md` | readable reconstruction (headings, tables, equations, footnotes) |
| `sections.md` | outline with page numbers |
| `tables/<id>.md`, `tables/<id>.html` | per-table Markdown and HTML (with spans) |
| `tables.json`, `references.json` | structured lists |
| `text/full.txt`, `text/page-NNN.txt` | plain text, page by page |
| `coverage.json` | audit: verdict, orphans, per-page ledger |
| `trace.jsonl` | six steps with the values each stage produced |
| `characterization.json` | modality/structure summary of the input |
| `arm_manifest.json` | ARM-style manifest describing method, environment, outputs |
| `README.md` | human summary of this run, including uncertainty |
| `src/reproduce.py` | re-runs the parse without the agent |

`trace.jsonl` is a real trace of this run (input hash, backend, counts, verdict,
timings) — not a narrative reconstructed afterwards.

## What the harness should inspect

1. `status` — `partial` means something is flagged; read `uncertainty`.
2. `coverage.verdict` and `coverage.orphan_glyphs` — did anything get dropped?
3. `coverage.page_detail[*].flags` — which pages, which problem.
4. `result.meta.columns` — did the layout actually see the columns?
5. `run.warnings` — why a backend was skipped.

## Determinism

Same file, same flags → byte-identical `document.json`. Timings and timestamps
(`run.elapsed_s`, `run.started_epoch`, `changes[].at`) vary by design; nothing
else does. No network access is used anywhere in the parse path.

## Resource use

* no subprocesses except `pdftotext` / `pdftoppm` / `tesseract` when those
  backends or OCR are chosen;
* memory is linear in page count; the builtin reader holds one page's node graph
  at a time and caches objects for the file;
* default timeout guidance: 5 s per born-digital page is generous, 30 s per OCR
  page is generous.

## If a run inside the harness fails but local runs succeed

| symptom | likely cause |
|---|---|
| `no PDF found for this case` | the case names the file differently; check `result.searched` |
| `no backend could read this file` | a filter the builtin reader does not support and no library installed; install `pymupdf` |
| empty `text` but `status: success` | impossible by construction — check `coverage.verdict`; if it is `no_text`, the status is `stuck` |
| `ModuleNotFoundError: litparse` | `PYTHONPATH` does not include `src/`; run from the repo root or `pip install -e .` |
| OCR fields empty | no `tesseract` in the image; `run.ocr[].error` says so |
