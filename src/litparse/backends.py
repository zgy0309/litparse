"""PDF text backends, tried in order of expected fidelity.

Order and rationale:

1. ``pymupdf``   - one pass gives glyph boxes, fonts, vector paths and images.
2. ``pdfplumber`` - slower, but very faithful char/path geometry.
3. ``poppler``   - ``pdftotext -bbox-layout``; words only, no vector paths.
4. ``builtin``   - this package's own reader; no dependencies at all.

The first backend that returns pages with real text wins. If every backend
finds no text, the page still exists with its geometry so the OCR stage can
run and the result can honestly say "no text layer".
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from typing import Optional

from .model import Graphic, ImageRef, Page, Rect, Word
from .pdfread import EncryptedPDF, PDFError, extract_pages as builtin_extract

BACKENDS = ("pymupdf", "pdfplumber", "poppler", "builtin")


def _flag(value: bool) -> bool:
    return bool(value)


def _pymupdf(path: str) -> tuple[list[Page], list[str]]:
    import fitz  # type: ignore

    warnings: list[str] = []
    pages: list[Page] = []
    doc = fitz.open(path)
    if doc.needs_pass:
        raise EncryptedPDF("PDF is password protected")
    for i, page in enumerate(doc, start=1):
        words: list[Word] = []
        data = page.get_text("dict")
        for block in data.get("blocks", []):
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    text = span.get("text", "")
                    if not text.strip():
                        continue
                    size = float(span.get("size") or 10.0)
                    flags = int(span.get("flags") or 0)
                    font = str(span.get("font") or "")
                    x0, y0, x1, y1 = [float(v) for v in span.get("bbox")]
                    words.extend(_split_span(text, x0, y0, x1, y1, size, font,
                                             bool(flags & 16) or "bold" in font.lower(),
                                             bool(flags & 2) or "italic" in font.lower(), i))
        graphics: list[Graphic] = []
        try:
            for d in page.get_drawings():
                for item in d.get("items", []):
                    kind = item[0]
                    if kind == "l":
                        p1, p2 = item[1], item[2]
                        graphics.append(_graphic_from_points(p1.x, p1.y, p2.x, p2.y, i))
                    elif kind == "re":
                        r = item[1]
                        graphics.append(_graphic_from_rect(r.x0, r.y0, r.x1, r.y1, i))
        except Exception:
            warnings.append(f"page {i}: vector paths unavailable")
        images = []
        try:
            for info in page.get_image_info():
                b = info.get("bbox")
                if b:
                    images.append(ImageRef(Rect(*[float(v) for v in b]), i))
        except Exception:
            pass
        pages.append(Page(number=i, width=float(page.rect.width), height=float(page.rect.height),
                          words=words, graphics=graphics, images=images,
                          rotation=int(page.rotation or 0), method="pymupdf"))
    doc.close()
    return pages, warnings


def _split_span(text: str, x0: float, y0: float, x1: float, y1: float, size: float,
                font: str, bold: bool, italic: bool, page: int) -> list[Word]:
    """Split a span into words, interpolating x linearly across the string."""
    out: list[Word] = []
    if not text.strip():
        return out
    width = max(0.1, x1 - x0)
    n = len(text)
    per = width / max(1, n)
    for m in re.finditer(r"\S+", text):
        a, b = m.start(), m.end()
        out.append(Word(m.group(0), Rect(x0 + a * per, y0, x0 + b * per, y1), size=size,
                        font=font, bold=bold, italic=italic, page=page, seq=len(out),
                        baseline=y1 - 0.2 * size))
    return out


def _graphic_from_points(x0: float, y0: float, x1: float, y1: float, page: int) -> Graphic:
    if abs(y0 - y1) <= 1.2:
        return Graphic("h", Rect(min(x0, x1), y0 - 0.4, max(x0, x1), y0 + 0.4), page, 0.6)
    if abs(x0 - x1) <= 1.2:
        return Graphic("v", Rect(x0 - 0.4, min(y0, y1), x0 + 0.4, max(y0, y1)), page, 0.6)
    return Graphic("path", Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)), page, 0.6)


def _graphic_from_rect(x0: float, y0: float, x1: float, y1: float, page: int) -> Graphic:
    r = Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    if r.h <= 2.5 and r.w >= 6:
        return Graphic("h", Rect(r.x0, r.cy - 0.4, r.x1, r.cy + 0.4), page, 0.6)
    if r.w <= 2.5 and r.h >= 6:
        return Graphic("v", Rect(r.cx - 0.4, r.y0, r.cx + 0.4, r.y1), page, 0.6)
    return Graphic("rect", r, page, 0.6)


def _merge_chars(chars: list[dict], page_no: int) -> list[Word]:
    """pdfplumber exposes one char at a time; glue them back into words."""
    words: list[Word] = []
    buf: list[dict] = []

    def flush() -> None:
        if not buf:
            return
        text = "".join(c["text"] for c in buf)
        if text.strip():
            size = float(buf[0].get("size") or 10.0)
            rect = Rect(min(float(c["x0"]) for c in buf), min(float(c["top"]) for c in buf),
                        max(float(c["x1"]) for c in buf), max(float(c["bottom"]) for c in buf))
            font = str(buf[0].get("fontname") or "")
            words.append(Word(text, rect, size=size, font=font, page=page_no, seq=len(words),
                              baseline=rect.y1 - 0.2 * size))
        buf.clear()

    for ch in chars:
        t = ch.get("text") or ""
        if not t.strip():
            flush()
            continue
        if buf:
            prev = buf[-1]
            if abs(float(ch["bottom"]) - float(prev["bottom"])) > 0.6 * float(ch.get("size") or 10):
                flush()
            elif float(ch["x0"]) - float(prev["x1"]) > 0.35 * float(ch.get("size") or 10):
                flush()
        buf.append(ch)
    flush()
    return words


def _pdfplumber(path: str) -> tuple[list[Page], list[str]]:
    import pdfplumber  # type: ignore

    warnings: list[str] = []
    pages: list[Page] = []
    with pdfplumber.open(path) as pdf:
        if getattr(pdf, "is_encrypted", False) and not pdf.pages:
            raise EncryptedPDF("PDF is encrypted")
        for i, page in enumerate(pdf.pages, start=1):
            words: list[Word] = _merge_chars(page.chars, i)
            graphics: list[Graphic] = []
            for ln in page.lines:
                graphics.append(_graphic_from_points(ln["x0"], ln["top"], ln["x1"], ln["bottom"], i))
            for rc in page.rects:
                graphics.append(_graphic_from_rect(rc["x0"], rc["top"], rc["x1"], rc["bottom"], i))
            images = [ImageRef(Rect(im["x0"], im["top"], im["x1"], im["bottom"]), i)
                      for im in page.images]
            pages.append(Page(number=i, width=float(page.width), height=float(page.height),
                              words=words, graphics=graphics, images=images, method="pdfplumber"))
    return pages, warnings


BBOX_PAGE = re.compile(r'<page width="([\d.]+)" height="([\d.]+)"')
BBOX_WORD = re.compile(r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</word>', re.S)


def _poppler(path: str) -> tuple[list[Page], list[str]]:
    exe = shutil.which("pdftotext")
    if not exe:
        raise PDFError("pdftotext not installed")
    out = subprocess.run([exe, "-bbox-layout", "-q", path, "-"], capture_output=True,
                         timeout=180, check=False)
    if out.returncode != 0:
        err = out.stderr.decode("utf-8", "ignore").strip()
        if "password" in err.lower() or "encrypted" in err.lower():
            raise EncryptedPDF(err or "PDF is encrypted")
        raise PDFError(err or "pdftotext failed")
    html = out.stdout.decode("utf-8", "ignore")
    pages: list[Page] = []
    chunks = re.split(r"(?=<page )", html)
    for i, chunk in enumerate([c for c in chunks if c.startswith("<page ")], start=1):
        m = BBOX_PAGE.search(chunk)
        width = float(m.group(1)) if m else 612.0
        height = float(m.group(2)) if m else 792.0
        words = []
        for wm in BBOX_WORD.finditer(chunk):
            text = re.sub(r"<[^>]+>", "", wm.group(5))
            text = (text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
                    .replace("&quot;", '"').replace("&apos;", "'"))
            if not text.strip():
                continue
            x0, y0, x1, y1 = [float(wm.group(k)) for k in (1, 2, 3, 4)]
            size = max(1.0, y1 - y0)
            words.append(Word(text, Rect(x0, y0, x1, y1), size=size, page=i,
                              seq=len(words), baseline=y1 - 0.2 * size))
        pages.append(Page(number=i, width=width, height=height, words=words,
                          method="poppler"))
    return pages, []


_EXTRACTORS = {
    "pymupdf": _pymupdf,
    "pdfplumber": _pdfplumber,
    "poppler": _poppler,
    "builtin": builtin_extract,
}


def extract(path: str, prefer: Optional[str] = None) -> tuple[list[Page], str, list[str]]:
    """Return (pages, backend_name, warnings). Raises EncryptedPDF if unreadable."""
    order = [prefer] if prefer else list(BACKENDS)
    env = os.environ.get("LITPARSE_BACKEND")
    if env and not prefer:
        order = [env] + [b for b in BACKENDS if b != env]
    warnings: list[str] = []
    locked: Optional[Exception] = None
    fallback: Optional[tuple[list[Page], str]] = None
    for name in order:
        fn = _EXTRACTORS.get(name)
        if fn is None:
            warnings.append(f"unknown backend {name!r} skipped")
            continue
        try:
            pages, warns = fn(path)
        except EncryptedPDF as exc:
            locked = exc
            warnings.append(f"{name}: {exc}")
            continue
        except Exception as exc:  # missing library, unreadable file, timeout
            warnings.append(f"{name}: {type(exc).__name__}: {exc}")
            continue
        if not pages:
            warnings.append(f"{name}: produced no pages")
            continue
        if any(p.words for p in pages):
            return pages, name, warnings
        warnings.append(f"{name}: no text layer found")
        fallback = (pages, name)
    if locked is not None:
        raise EncryptedPDF(str(locked))
    if fallback is not None:
        warnings.append("no text layer on any page: OCR fallback applies")
        return fallback[0], fallback[1], warnings
    raise PDFError("no backend could read this file")


def available() -> dict[str, bool]:
    status: dict[str, bool] = {}
    for name in ("pymupdf", "pdfplumber", "poppler"):
        try:
            status[name] = bool(_EXTRACTORS[name]) and _probe(name)
        except Exception:
            status[name] = False
    status["builtin"] = True
    return status


def _probe(name: str) -> bool:
    if name == "pymupdf":
        try:
            import fitz  # noqa: F401
            return True
        except Exception:
            return False
    if name == "pdfplumber":
        try:
            import pdfplumber  # noqa: F401
            return True
        except Exception:
            return False
    if name == "poppler":
        return shutil.which("pdftotext") is not None
    return False
