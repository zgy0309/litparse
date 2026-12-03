"""The parse pipeline: file -> Document -> audited, page-anchored structures."""

from __future__ import annotations

import hashlib
import os
import time
from dataclasses import dataclass, field
from typing import Optional

from . import audit, backends, formulas, layout, ocr, sections
from .model import Document


@dataclass
class ParseOptions:
    prefer: Optional[str] = None
    ocr: str = "auto"            # auto | off | force
    ocr_lang: str = "eng"
    ocr_dpi: int = 300
    max_pages: Optional[int] = None
    tables: bool = True


@dataclass
class ParseResult:
    doc: Document
    backend: str
    warnings: list[str] = field(default_factory=list)
    elapsed: float = 0.0
    ocr_reports: list[dict] = field(default_factory=list)
    error: str = ""
    status: str = "success"


def _detect_language(doc: Document) -> str:
    sample = doc.full_text()[:4000]
    cjk = sum(1 for c in sample if 0x4E00 <= ord(c) <= 0x9FFF)
    latin = sum(1 for c in sample if c.isalpha() and ord(c) < 0x250)
    if not sample:
        return "unknown"
    if cjk > 0.2 * (cjk + latin):
        return "zh" if cjk > 0 else "unknown"
    return "en" if latin else "unknown"


def _detect_authors(doc: Document) -> list[str]:
    """Authors sit between the title and the abstract on page one."""
    blocks = [b for b in doc.pages[0].blocks if b.kind not in ("header", "footer")] if doc.pages else []
    if not blocks:
        return []
    title_idx = next((i for i, b in enumerate(blocks) if b.kind == "title"), None)
    if title_idx is None:
        return []
    out: list[str] = []
    for b in blocks[title_idx + 1: title_idx + 4]:
        t = b.text.strip()
        if not t or len(t) > 300:
            continue
        if b.kind in ("abstract-heading", "paragraph") and len(t) > 180:
            break
        if any(k in t.lower() for k in ("abstract", "摘要", "keywords", "关键词", "@", "university")):
            break
        if "," in t or " and " in t or "、" in t:
            out.append(t)
            if len(out) >= 2:
                break
    return out


def parse(path: str, options: Optional[ParseOptions] = None) -> ParseResult:
    opts = options or ParseOptions()
    t0 = time.time()
    result = ParseResult(doc=Document(path=path), backend="")

    try:
        pages, backend, warns = backends.extract(path, prefer=opts.prefer)
    except backends.EncryptedPDF as exc:
        result.status = "stuck"
        result.error = (f"encrypted PDF: {exc}. Decrypt first (qpdf --decrypt / "
                        f"pikepdf) and rerun; no partial text is produced on purpose.")
        result.doc.audit = {"verdict": "no_text", "reason": result.error}
        result.elapsed = time.time() - t0
        return result
    except Exception as exc:
        result.status = "failed"
        result.error = f"{type(exc).__name__}: {exc}"
        result.elapsed = time.time() - t0
        return result

    result.backend = backend
    result.warnings = warns
    doc = result.doc
    doc.backend = backend
    doc.pages = pages
    if opts.max_pages:
        doc.pages = [p for p in doc.pages if p.number <= opts.max_pages]

    if opts.ocr in ("auto", "force"):
        targets = [p for p in doc.pages if not p.words] if opts.ocr == "auto" else doc.pages
        if targets:
            reports = ocr.augment(doc.pages if opts.ocr == "force" else targets, path,
                                  max_pages=opts.max_pages, dpi=opts.ocr_dpi, lang=opts.ocr_lang)
            result.ocr_reports = reports

    layout.order_document(doc, with_tables=opts.tables)
    sections.build_sections(doc)
    sections.extract_references(doc)
    abstract = sections.abstract_and_keywords(doc)
    formulas.detect_formulas(doc)
    formulas.annotate_rich_text(doc)
    audit.audit_document(doc)

    doc.meta.update({
        "title": doc.meta.get("title") or (doc.flow()[0].text[:200] if doc.flow() else ""),
        "authors": _detect_authors(doc),
        "abstract": abstract["abstract"][:2000],
        "keywords": abstract["keywords"],
        "language": _detect_language(doc),
        "page_count": len(doc.pages),
        "backend": backend,
        "sha256": doc.sha256(),
        "file_size": os.path.getsize(path) if os.path.exists(path) else 0,
        "columns": max((len(p.columns) for p in doc.pages), default=1),
    })

    result.elapsed = time.time() - t0
    if doc.audit.get("verdict") == "no_text":
        result.status = "stuck"
        result.error = ("no text could be extracted from any page: no text layer and no OCR "
                        "engine available")
    elif doc.audit.get("verdict") == "partial":
        result.status = "partial"
    else:
        result.status = "success"
    return result


def summarize(result: ParseResult) -> dict:
    doc = result.doc
    return {
        "status": result.status,
        "backend": result.backend,
        "pages": len(doc.pages),
        "words": doc.audit.get("words", 0),
        "sections": len(doc.sections),
        "tables": len(doc.tables),
        "formulas": len(doc.formulas),
        "references": len(doc.references),
        "audit_verdict": doc.audit.get("verdict"),
        "elapsed_s": round(result.elapsed, 2),
        "warnings": result.warnings[:8],
        "error": result.error,
    }
