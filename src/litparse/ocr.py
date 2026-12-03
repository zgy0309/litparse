"""OCR fallback for pages without a text layer.

Two-stage, and honest about which stage ran:

1. render the page to PNG (pdftoppm, else pymupdf);
2. recognise it (tesseract, else pytesseract if present).

The result is never silently mixed with digital text: OCR words are tagged with
``flags['ocr']`` and a per-word confidence percentile, the page records
``method='ocr'``, and the run report says so. If no OCR engine exists the page
stays empty and the document reports ``no_text_layer`` instead of guessing.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from typing import Optional

from .model import Page, Rect, Word


def engine_available() -> str:
    if shutil.which("tesseract"):
        return "tesseract"
    try:
        import pytesseract  # noqa: F401
        return "pytesseract"
    except Exception:
        return ""


def renderer_available() -> str:
    if shutil.which("pdftoppm"):
        return "pdftoppm"
    try:
        import fitz  # noqa: F401
        return "pymupdf"
    except Exception:
        return ""


def _render(path: str, page: int, dpi: int, outdir: str) -> Optional[str]:
    if shutil.which("pdftoppm"):
        base = os.path.join(outdir, f"page-{page:04d}")
        cmd = ["pdftoppm", "-f", str(page), "-l", str(page), "-r", str(dpi),
               "-gray", "-png", "-singlefile", path, base]
        subprocess.run(cmd, capture_output=True, timeout=180, check=False)
        png = base + ".png"
        return png if os.path.exists(png) else None
    try:
        import fitz  # type: ignore
        doc = fitz.open(path)
        pg = doc[page - 1]
        pix = pg.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
        png = os.path.join(outdir, f"page-{page:04d}.png")
        pix.save(png)
        doc.close()
        return png
    except Exception:
        return None


TSV_LINE = re.compile(r"^(\d+)\t(\d+)\t(\d+)\t(\d+)\t(\d+)\t(\d+)\t(\d+)\t([\d.]+)\t(-?\d+)\t(\d+)\t(.*)$")


def _tesseract_words(png: str, lang: str = "eng", dpi: int = 300) -> list[Word]:
    """Run tesseract in TSV mode so every word keeps its box and confidence."""
    words: list[Word] = []
    if shutil.which("tesseract"):
        cmd = ["tesseract", png, "stdout", "-l", lang, "--psm", "3", "tsv"]
        try:
            out = subprocess.run(cmd, capture_output=True, timeout=300, check=False)
        except subprocess.TimeoutExpired:
            return words
        text = out.stdout.decode("utf-8", "ignore")
    else:
        try:
            import pytesseract  # type: ignore
            from PIL import Image  # type: ignore
            text = pytesseract.image_to_data(Image.open(png), lang=lang,
                                             output_type=pytesseract.Output.TSV)
        except Exception:
            return words
    scale = 72.0 / float(dpi)
    for line in text.splitlines()[1:]:
        m = TSV_LINE.match(line)
        if not m:
            continue
        left, top, width, height = (int(m.group(k)) for k in (7, 8, 9, 10))
        conf = float(m.group(11))
        word = m.group(12).strip()
        if not word or conf < 0:
            continue
        words.append(Word(
            word,
            Rect(left * scale, top * scale, (left + width) * scale, (top + height) * scale),
            size=max(1.0, height * scale), font="ocr", page=0, seq=len(words),
            baseline=(top + height) * scale - 0.2 * height * scale,
            flags={"ocr": True, "conf": round(conf, 1)}))
    return words


def ocr_page(path: str, page_no: int, size: tuple[float, float], dpi: int = 300,
             lang: str = "eng", workdir: Optional[str] = None) -> tuple[list[Word], dict]:
    """OCR one page. Returns (words, info) with info recording what actually ran."""
    info: dict = {"engine": engine_available(), "renderer": renderer_available(), "dpi": dpi,
                  "lang": lang}
    if not info["engine"]:
        info["error"] = "no OCR engine found (install tesseract); page left empty"
        return [], info
    if not info["renderer"]:
        info["error"] = "no renderer found (install poppler-utils or pymupdf)"
        return [], info
    tmp = workdir or tempfile.mkdtemp(prefix="litparse-ocr-")
    png = _render(path, page_no, dpi, tmp)
    if not png:
        info["error"] = "page render failed"
        return [], info
    words = _tesseract_words(png, lang=lang, dpi=dpi)
    for w in words:
        w.page = page_no
    confs = [w.flags.get("conf", 0.0) for w in words]
    info["words"] = len(words)
    info["confidence_median"] = round(sorted(confs)[len(confs) // 2], 1) if confs else 0.0
    if workdir is None:
        shutil.rmtree(tmp, ignore_errors=True)
    return words, info


def augment(doc_pages: list[Page], path: str, max_pages: Optional[int] = None,
            dpi: int = 300, lang: str = "eng") -> list[dict]:
    """OCR every page that has no text. Mutates the pages in place."""
    reports: list[dict] = []
    for page in doc_pages:
        if page.words:
            continue
        if max_pages is not None and page.number > max_pages:
            continue
        size = (page.width, page.height)
        words, info = ocr_page(path, page.number, size, dpi=dpi, lang=lang)
        info["page"] = page.number
        reports.append(info)
        if words:
            page.words = words
            page.method = "ocr"
            page.meta["ocr"] = info
    return reports
