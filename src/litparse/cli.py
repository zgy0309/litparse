"""Command line entry point.

    litparse parse paper.pdf --out out/            # parse a file
    litparse case /input/case.json --out /app/output   # harness entry point
    litparse check                                  # environment report
    litparse ask paper.pdf "what is the sample size?"  # retrieval for a question

Exit codes: 0 success, 2 partial, 3 stuck (encrypted / no text), 4 failed.
The codes matter: a harness that only reads stdout should still be able to tell
a partial parse from a broken one.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

from . import __version__, contract, pipeline, retrieval
from .model import Document

EXIT = {"success": 0, "partial": 2, "stuck": 3, "failed": 4}


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--out", default="output", help="output directory")
    parser.add_argument("--backend", default=None,
                        help="force a backend: pymupdf|pdfplumber|poppler|builtin")
    parser.add_argument("--ocr", default="auto", choices=["auto", "off", "force"])
    parser.add_argument("--ocr-lang", default="eng")
    parser.add_argument("--max-pages", type=int, default=None)
    parser.add_argument("--no-tables", action="store_true")
    parser.add_argument("--json", action="store_true", help="print the summary as JSON")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="litparse", description="Page-anchored PDF parsing for literature")
    ap.add_argument("--version", action="version", version=f"litparse {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_parse = sub.add_parser("parse", help="parse a PDF")
    p_parse.add_argument("pdf")
    _common(p_parse)

    p_case = sub.add_parser("case", help="run one harness case (case.json + task.md)")
    p_case.add_argument("case", nargs="?", default="/input/case.json")
    p_case.add_argument("--task", default=None)
    _common(p_case)

    p_check = sub.add_parser("check", help="report available backends and tools")
    _common(p_check)
    p_check.add_argument("pdf", nargs="?")

    p_ask = sub.add_parser("ask", help="retrieve evidence passages for a question")
    p_ask.add_argument("pdf")
    p_ask.add_argument("question", nargs="+")
    _common(p_ask)

    args = ap.parse_args(argv)
    started = time.time()

    if args.cmd == "check":
        return _check(args)

    opts = pipeline.ParseOptions(prefer=args.backend, ocr=args.ocr, ocr_lang=args.ocr_lang,
                                 max_pages=args.max_pages, tables=not args.no_tables)

    if args.cmd == "parse":
        res = pipeline.parse(args.pdf, opts)
        out = args.out
        os.makedirs(out, exist_ok=True)
        case = {"_task": "", "_pdf": args.pdf}
        result = contract.build_result(res, case, opts, started)
        written = contract.write_outputs(result, res, out)
        return _finish(args, result, res, written)

    if args.cmd == "case":
        case = contract.load_case(args.case, args.task)
        pdf = case.get("_pdf") or ""
        if not pdf or not os.path.exists(pdf):
            payload = {
                "case_id": contract.case_id(case),
                "status": "failed",
                "error": ("no PDF found for this case: looked at the case.json keys "
                          f"{contract.PDF_KEYS} and at the case directory"),
                "input": {"file": pdf},
                "searched": {"case": args.case, "dir": case.get("_dir")},
            }
            os.makedirs(args.out, exist_ok=True)
            contract.dump_json(os.path.join(args.out, "result.json"), payload)
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 4
        res = pipeline.parse(pdf, opts)
        result = contract.build_result(res, case, opts, started)
        written = contract.write_outputs(result, res, args.out)
        return _finish(args, result, res, written)

    if args.cmd == "ask":
        res = pipeline.parse(args.pdf, opts)
        answer = retrieval.answer_candidates(res.doc, " ".join(args.question), k=6)
        print(json.dumps(answer, ensure_ascii=False, indent=2))
        return 0 if answer["answered"] else 3

    return 1


def _finish(args, result: dict, res, written: list[str]) -> int:
    summary = {
        "case_id": result["case_id"],
        "status": result["status"],
        "backend": res.backend,
        "pages": result["input"]["pages"],
        "sections": len(res.doc.sections),
        "tables": len(res.doc.tables),
        "formulas": len(res.doc.formulas),
        "coverage": res.doc.audit.get("verdict"),
        "elapsed_s": result["run"]["elapsed_s"],
        "outputs": len(written),
        "error": result["run"].get("error", ""),
    }
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(f"litparse {__version__}  case={summary['case_id']}  status={summary['status']}")
        print(f"  backend      : {summary['backend']}")
        print(f"  pages        : {summary['pages']}")
        print(f"  sections     : {summary['sections']}")
        print(f"  tables       : {summary['tables']}")
        print(f"  formulas     : {summary['formulas']}")
        print(f"  coverage     : {summary['coverage']}")
        print(f"  elapsed      : {summary['elapsed_s']}s")
        print(f"  outputs      : {len(written)} files under {args.out}")
        if summary["error"]:
            print(f"  error        : {summary['error']}")
    return EXIT.get(result["status"], 1)


def _check(args) -> int:
    from . import backends, ocr

    info = {
        "version": __version__,
        "python": sys.version.split()[0],
        "backends": backends.available(),
        "ocr_engine": ocr.engine_available() or None,
        "ocr_renderer": ocr.renderer_available() or None,
    }
    if getattr(args, "pdf", None):
        pages, backend, warnings = backends.extract(args.pdf)
        info["probe"] = {"backend": backend, "pages": len(pages),
                         "words": sum(len(p.words) for p in pages),
                         "warnings": warnings}
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
