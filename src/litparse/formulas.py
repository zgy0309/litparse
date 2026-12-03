"""Formula and special-character handling.

The goal in this challenge is *structural* fidelity, not solving the maths:
keep the symbols that carry meaning, mark superscripts and subscripts as such,
keep the equation number, and flag anything that was probably mangled by the
font mapping instead of quietly emitting a plausible-looking string.

Display equations are separated from prose by three signals: they sit on their
own line, they are dense in mathematical glyphs, and they are usually tagged
with a right-aligned equation number.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Optional

from .model import Block, Document, Line, Word

MATH_GLYPHS = set("=+−-×÷±∓≤≥≈≠<>≪≫∑∏∐∫∬∮√∂∇∞∝∈∉⊂⊃⊆⊇∪∩∧∨¬∀∃⇒⇔→←↔↦⋅⋅∙·′″‖⟨⟩ℏℓℜℑ")
GREEK = {chr(c) for c in list(range(0x370, 0x400)) + list(range(0x3D0, 0x400))}
PUA_START, PUA_END = 0xE000, 0xF8FF
EQ_TAG = re.compile(r"[\(\[]\s*(\d{1,3}[a-z]?|[IVX]{1,5})\s*[\)\]]\s*$")
EQ_TAG_LEFT = re.compile(r"^\s*[\(\[]\s*(\d{1,3}[a-z]?|[IVX]{1,5})\s*[\)\]]\s*")


def is_garbled(text: str) -> bool:
    """True when the string smells like a broken glyph->unicode mapping."""
    if not text:
        return False
    bad = sum(1 for c in text if PUA_START <= ord(c) <= PUA_END or c in "\ufffd\u25a1\u25a0")
    return bad >= 2 or (bad and bad / max(1, len(text)) > 0.2)


def specials(text: str) -> list[dict]:
    out = []
    seen = set()
    for c in text:
        if c in seen:
            continue
        cat = unicodedata.category(c)
        interesting = (c in MATH_GLYPHS or c in GREEK or PUA_START <= ord(c) <= PUA_END
                       or cat in ("Sm", "Sk", "So") or (cat == "Mn"))
        if interesting:
            seen.add(c)
            out.append({"char": c, "codepoint": f"U+{ord(c):04X}",
                        "name": unicodedata.name(c, "unknown")})
    return out


def _word_vertical_role(w: Word, line: Line) -> str:
    if not line.words:
        return ""
    base = line.baseline
    delta = w.baseline - base
    size = line.size or w.size
    if delta < -0.22 * size and w.size <= 0.95 * size:
        return "sup"
    if delta > 0.16 * size and w.size <= 0.95 * size:
        return "sub"
    return ""


def rich_line(line: Line) -> dict:
    """Render a line with <sup>/<sub> markup, keeping the plain form alongside."""
    plain_parts: list[str] = []
    html_parts: list[str] = []
    sup = sub = 0
    prev_end: Optional[float] = None
    for w in line.words:
        role = _word_vertical_role(w, line)
        if prev_end is not None:
            gap = w.rect.x0 - prev_end
            if gap > (0.45 if _is_cjk_edge(w.text) else 0.16) * max(w.size, 6):
                plain_parts.append(" ")
                html_parts.append(" ")
        if role == "sup":
            sup += 1
            plain_parts.append("^" + w.text)
            html_parts.append(f"<sup>{w.text}</sup>")
        elif role == "sub":
            sub += 1
            plain_parts.append("_" + w.text)
            html_parts.append(f"<sub>{w.text}</sub>")
        else:
            plain_parts.append(w.text)
            html_parts.append(w.text)
        prev_end = w.rect.x1
    plain = "".join(plain_parts).strip()
    return {"plain": plain, "html": "".join(html_parts).strip(), "sup": sup, "sub": sub}


def _is_cjk_edge(text: str) -> bool:
    if not text:
        return False
    cp = ord(text[0])
    return 0x3040 <= cp <= 0x9FFF or 0xFF00 <= cp <= 0xFFEF


def math_score(text: str) -> float:
    t = text.strip()
    if not t:
        return 0.0
    glyphs = sum(1 for c in t if c in MATH_GLYPHS or c in GREEK)
    digits = sum(1 for c in t if c.isdigit())
    letters = sum(1 for c in t if c.isalpha())
    has_eq = "=" in t
    score = 0.0
    if has_eq:
        score += 0.45
    score += min(0.35, 0.05 * glyphs)
    if letters and glyphs:
        score += 0.1
    if digits and not letters:
        score -= 0.25
    if len(t) > 120:
        score -= 0.2
    return max(0.0, min(1.0, score))


def detect_formulas(doc: Document) -> None:
    """Collect display equations with their numbers, pages and symbol inventory."""
    out: list[dict] = []
    for page in doc.pages:
        for b in page.blocks:
            if b.kind in ("header", "footer", "table"):
                continue
            for ln in b.lines:
                text = ln.text.strip()
                if not text or len(text) > 220:
                    continue
                score = math_score(text)
                if score < 0.5:
                    continue
                num = ""
                m = EQ_TAG.search(text)
                if m:
                    num = m.group(1)
                rich = rich_line(ln)
                entry = {
                    "id": f"eq{len(out) + 1}", "number": num, "page": page.number,
                    "bbox": ln.rect.as_list(), "text": text,
                    "text_with_scripts": rich["plain"], "html": rich["html"],
                    "math_score": round(score, 2), "sup": rich["sup"], "sub": rich["sub"],
                    "specials": specials(text),
                    "garbled": is_garbled(text),
                    "column": ln.column, "block_order": b.order,
                }
                if entry["garbled"]:
                    entry["note"] = "symbols may be mis-mapped: characters in the private use area"
                out.append(entry)
                if b.kind == "paragraph" and len(b.text) > 3 * len(text):
                    b.meta.setdefault("contains_formula", True)
    doc.formulas = out
    doc.meta["formula_count"] = len(out)


def formula_index(doc: Document) -> str:
    lines = []
    for f in doc.formulas:
        tag = f"(eq. {f['number']})" if f["number"] else "(unnumbered)"
        lines.append(f"- p.{f['page']} {tag}: `{f['text_with_scripts'][:120]}`")
    return "\n".join(lines)


def annotate_rich_text(doc: Document) -> None:
    """Attach a sup/sub-aware rendering to every non-table block."""
    for b in doc.flow():
        if b.kind == "table" or not b.lines:
            continue
        rich = [rich_line(ln) for ln in b.lines]
        if any(r["sup"] or r["sub"] for r in rich):
            b.meta["html"] = "<br>".join(r["html"] for r in rich)
            b.meta["text_with_scripts"] = " ".join(r["plain"] for r in rich)
