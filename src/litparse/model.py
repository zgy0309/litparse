"""Geometry and text primitives for litparse.

Coordinate convention (enforced by every backend):
    origin = top-left of the *visible* page, y grows downward,
    units = PDF points (1/72 inch). A backend that reads PDF space
    (origin bottom-left) must flip y before handing words to this layer.

Keeping one convention is what makes column detection, table grids and
"is this line above that table" comparisons trustworthy.
"""

from __future__ import annotations

import hashlib
import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

CJK_RANGES = (
    (0x2E80, 0x2EFF), (0x3000, 0x303F), (0x3040, 0x30FF), (0x3100, 0x312F),
    (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF), (0xFE30, 0xFE4F),
    (0xFF00, 0xFFEF), (0x20000, 0x2FA1F),
)
RTL_RANGES = ((0x0590, 0x05FF), (0x0600, 0x06FF), (0x0700, 0x074F), (0x0750, 0x077F),
              (0x08A0, 0x08FF), (0xFB1D, 0xFB4F), (0xFB50, 0xFDFF), (0xFE70, 0xFEFF))


def is_cjk(ch: str) -> bool:
    if not ch:
        return False
    cp = ord(ch)
    for a, b in CJK_RANGES:
        if a <= cp <= b:
            return True
    return False


def is_rtl(ch: str) -> bool:
    cp = ord(ch)
    return any(a <= cp <= b for a, b in RTL_RANGES)


def has_cjk(s: str) -> bool:
    return any(is_cjk(c) for c in s)


def text_direction(s: str) -> str:
    """'rtl' when RTL letters dominate, else 'ltr'."""
    rtl = sum(1 for c in s if is_rtl(c))
    ltr = sum(1 for c in s if c.isalpha() and not is_rtl(c) and not is_cjk(c))
    return "rtl" if rtl > ltr else "ltr"


LIGATURES = {
    "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl",
    "\ufb05": "st", "\ufb06": "st", "\u00a0": " ", "\u2007": " ", "\u202f": " ",
    "\u2010": "-", "\u2011": "-", "\ufb1d": "\u05d0",
}
# Glyph-name -> character for the /Differences subset we can trust.
GLYPH_NAMES = {
    "space": " ", "exclam": "!", "quotedbl": '"', "numbersign": "#", "dollar": "$",
    "percent": "%", "ampersand": "&", "quotesingle": "'", "quoteright": "\u2019",
    "quoteleft": "\u2018", "parenleft": "(", "parenright": ")", "asterisk": "*",
    "plus": "+", "comma": ",", "hyphen": "-", "minus": "\u2212", "period": ".",
    "slash": "/", "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9", "colon": ":",
    "semicolon": ";", "less": "<", "equal": "=", "greater": ">", "question": "?",
    "at": "@", "bracketleft": "[", "backslash": "\\", "bracketright": "]",
    "asciicircum": "^", "underscore": "_", "grave": "`", "braceleft": "{", "bar": "|",
    "braceright": "}", "asciitilde": "~", "endash": "\u2013", "emdash": "\u2014",
    "quotedblleft": "\u201c", "quotedblright": "\u201d", "bullet": "\u2022",
    "dagger": "\u2020", "daggerdbl": "\u2021", "ellipsis": "\u2026",
    "perthousand": "\u2030", "guilsinglleft": "\u2039", "guilsinglright": "\u203a",
    "fi": "fi", "fl": "fl", "ff": "ff", "ffi": "ffi", "ffl": "ffl", "dotlessi": "\u0131",
    "degree": "\u00b0", "plusminus": "\u00b1", "multiply": "\u00d7", "divide": "\u00f7",
    "mu": "\u00b5", "periodcentered": "\u00b7", "section": "\u00a7", "paragraph": "\u00b6",
    "alpha": "\u03b1", "beta": "\u03b2", "gamma": "\u03b3", "delta": "\u03b4",
    "epsilon": "\u03b5", "zeta": "\u03b6", "eta": "\u03b7", "theta": "\u03b8",
    "iota": "\u03b9", "kappa": "\u03ba", "lambda": "\u03bb", "nu": "\u03bd", "xi": "\u03be",
    "omicron": "\u03bf", "pi": "\u03c0", "rho": "\u03c1", "sigma": "\u03c3", "tau": "\u03c4",
    "upsilon": "\u03c5", "phi": "\u03c6", "chi": "\u03c7", "psi": "\u03c8", "omega": "\u03c9",
    "Gamma": "\u0393", "Delta": "\u0394", "Theta": "\u0398", "Lambda": "\u039b",
    "Xi": "\u039e", "Pi": "\u03a0", "Sigma": "\u03a3", "Phi": "\u03a6", "Psi": "\u03a8",
    "Omega": "\u03a9", "summation": "\u2211", "product": "\u220f", "integral": "\u222b",
    "radical": "\u221a", "infinity": "\u221e", "partialdiff": "\u2202",
    "notequal": "\u2260", "lessequal": "\u2264", "greaterequal": "\u2265",
    "approxequal": "\u2248", "arrowright": "\u2192", "arrowleft": "\u2190",
}
ACCENTED = {
    "aacute": "á", "agrave": "à", "acircumflex": "â", "adieresis": "ä", "atilde": "ã",
    "aring": "å", "ccedilla": "ç", "eacute": "é", "egrave": "è", "ecircumflex": "ê",
    "edieresis": "ë", "iacute": "í", "igrave": "ì", "icircumflex": "î", "idieresis": "ï",
    "ntilde": "ñ", "oacute": "ó", "ograve": "ò", "ocircumflex": "ô", "odieresis": "ö",
    "otilde": "õ", "oslash": "ø", "uacute": "ú", "ugrave": "ù", "ucircumflex": "û",
    "udieresis": "ü", "yacute": "ý", "ydieresis": "ÿ", "germandbls": "ß",
    "AE": "Æ", "ae": "æ", "OE": "Œ", "oe": "œ", "Ccedilla": "Ç", "Eacute": "É",
}


def glyph_to_unicode(name: str) -> Optional[str]:
    """Best-effort reverse of a PostScript glyph name (no font tables needed)."""
    if name in GLYPH_NAMES:
        return GLYPH_NAMES[name]
    if name in ACCENTED:
        return ACCENTED[name]
    if len(name) == 1:
        return name
    m = re.fullmatch(r"uni([0-9A-Fa-f]{4})", name)
    if m:
        return chr(int(m.group(1), 16))
    m = re.fullmatch(r"u([0-9A-Fa-f]{4,6})", name)
    if m:
        return chr(int(m.group(1), 16))
    base = name.split(".")[0]
    if base != name:
        return glyph_to_unicode(base)
    return GLYPH_NAMES.get(base)


def normalize_text(s: str) -> str:
    if not s:
        return ""
    for k, v in LIGATURES.items():
        if k in s:
            s = s.replace(k, v)
    s = unicodedata.normalize("NFC", s)
    s = re.sub(r"[ \t\u00a0]{2,}", " ", s)
    return s.strip()


@dataclass
class Rect:
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def w(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def h(self) -> float:
        return max(0.0, self.y1 - self.y0)

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0

    def union(self, other: "Rect") -> "Rect":
        return Rect(min(self.x0, other.x0), min(self.y0, other.y0),
                    max(self.x1, other.x1), max(self.y1, other.y1))

    def intersects(self, other: "Rect", tol: float = 0.0) -> bool:
        return not (self.x1 + tol < other.x0 or other.x1 + tol < self.x0
                    or self.y1 + tol < other.y0 or other.y1 + tol < self.y0)

    def overlap_x(self, other: "Rect") -> float:
        return max(0.0, min(self.x1, other.x1) - max(self.x0, other.x0))

    def overlap_y(self, other: "Rect") -> float:
        return max(0.0, min(self.y1, other.y1) - max(self.y0, other.y0))

    def contains_point(self, x: float, y: float) -> bool:
        return self.x0 <= x <= self.x1 and self.y0 <= y <= self.y1

    def as_list(self, nd: int = 1) -> list:
        return [round(v, nd) for v in (self.x0, self.y0, self.x1, self.y1)]

    @staticmethod
    def from_points(xs: Iterable[float], ys: Iterable[float]) -> "Rect":
        xs, ys = list(xs), list(ys)
        return Rect(min(xs), min(ys), max(xs), max(ys))


SUP_SUB_NONE = ""


@dataclass
class Word:
    text: str
    rect: Rect
    size: float = 10.0
    font: str = ""
    bold: bool = False
    italic: bool = False
    page: int = 0
    seq: int = 0
    baseline: float = 0.0
    flags: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.text = normalize_text(self.text)
        if not self.baseline:
            self.baseline = self.rect.y1 - 0.2 * self.size

    def to_json(self) -> dict:
        d = {
            "text": self.text, "bbox": self.rect.as_list(), "size": round(self.size, 1),
            "page": self.page, "seq": self.seq,
        }
        if self.font:
            d["font"] = self.font
        style = "".join([("b" if self.bold else ""), ("i" if self.italic else "")])
        if style:
            d["style"] = style
        if self.flags:
            d["flags"] = {k: v for k, v in self.flags.items() if v}
        return d


SPACE_RATIO_LATIN = 0.16
SPACE_RATIO_CJK = 0.45


def join_words(words: list[Word]) -> str:
    """Assemble a line of words, inserting spaces only where the gap says so."""
    out: list[str] = []
    prev: Optional[Word] = None
    for w in words:
        if not w.text:
            continue
        if prev is not None:
            gap = w.rect.x0 - prev.rect.x1
            em = max(1.0, min(prev.size, w.size))
            need = SPACE_RATIO_CJK if (is_cjk(prev.text[-1:]) or is_cjk(w.text[:1])) else SPACE_RATIO_LATIN
            explicit_space = prev.text.endswith(" ") or w.text.startswith(" ")
            if gap > need * em or explicit_space:
                if not out or not out[-1].endswith(" "):
                    out.append(" ")
        out.append(w.text)
        prev = w
    return normalize_text("".join(out))


@dataclass
class Line:
    words: list[Word]
    page: int = 0
    column: int = -1
    span: bool = False
    kind: str = "text"
    meta: dict = field(default_factory=dict)

    @property
    def rect(self) -> Rect:
        if not self.words:
            bb = self.meta.get("bbox")
            return Rect(*bb) if bb else Rect(0.0, 0.0, 0.0, 0.0)
        r = self.words[0].rect
        for w in self.words[1:]:
            r = r.union(w.rect)
        return r

    @property
    def text(self) -> str:
        if "text" in self.meta:
            return self.meta["text"]
        return join_words(self.words)

    @property
    def size(self) -> float:
        sizes = sorted(w.size for w in self.words) or [10.0]
        return sizes[len(sizes) // 2]

    @property
    def baseline(self) -> float:
        bs = sorted(w.baseline for w in self.words) or [0.0]
        return bs[len(bs) // 2]

    @property
    def bold(self) -> bool:
        if not self.words:
            return False
        return sum(1 for w in self.words if w.bold) >= max(1, len(self.words) // 2)

    def to_json(self) -> dict:
        return {"text": self.text, "bbox": self.rect.as_list(), "size": round(self.size, 1),
                "column": self.column}


@dataclass
class Block:
    lines: list[Line]
    kind: str = "paragraph"           # title|heading|paragraph|caption|table|formula|list|reference|header|footer|footnote|figure|abstract
    order: int = -1
    column: int = -1
    page: int = 0
    meta: dict = field(default_factory=dict)

    @property
    def rect(self) -> Rect:
        bb = self.meta.get("bbox")
        if not self.lines or not any(ln.words for ln in self.lines):
            if bb:
                return Rect(*bb)
            return Rect(0.0, 0.0, 0.0, 0.0)
        r = self.lines[0].rect
        for ln in self.lines[1:]:
            r = r.union(ln.rect)
        return r

    @property
    def text(self) -> str:
        if "text" in self.meta:
            return self.meta["text"]
        return assemble_block_text(self.lines)

    @property
    def size(self) -> float:
        if not self.lines:
            return float(self.meta.get("size", 10.0))
        sizes = sorted(ln.size for ln in self.lines)
        return sizes[len(sizes) // 2]

    @property
    def bold(self) -> bool:
        return bool(self.lines) and sum(1 for ln in self.lines if ln.bold) > len(self.lines) / 2

    def to_json(self, with_lines: bool = True) -> dict:
        d = {
            "kind": self.kind, "order": self.order, "column": self.column,
            "page": self.page, "bbox": self.rect.as_list(), "text": self.text,
            "size": round(self.size, 1),
        }
        if self.meta:
            d.update({k: v for k, v in self.meta.items() if k != "text"})
        if with_lines:
            d["lines"] = [ln.to_json() for ln in self.lines]
        return d


SENT_END = ".!?:;。？！：；…"


def assemble_block_text(lines: list[Line]) -> str:
    """Join line texts, undoing end-of-line hyphenation and CJK line breaks."""
    if not lines:
        return ""
    parts: list[str] = []
    for i, ln in enumerate(lines):
        t = ln.text
        if i == 0:
            parts.append(t)
            continue
        prev = parts[-1]
        if not prev:
            parts.append(t)
            continue
        if prev.endswith("-") and len(prev) > 1 and not prev.endswith("--"):
            nxt = t[:1]
            if nxt.islower() or is_cjk(nxt):
                parts[-1] = prev[:-1]
                parts.append(t)
                continue
        if is_cjk(prev[-1:]) or is_cjk(t[:1]):
            parts[-1] = prev + t            # no space in CJK runs
            continue
        parts[-1] = prev + " " + t
    return normalize_text("".join(parts))


@dataclass
class Graphic:
    """A vector primitive: horizontal rule, vertical rule, rectangle, or path bbox."""
    kind: str            # 'h' | 'v' | 'rect' | 'path'
    rect: Rect
    page: int = 0
    width: float = 0.0

    def to_json(self) -> dict:
        return {"kind": self.kind, "bbox": self.rect.as_list(), "lw": round(self.width, 2)}


@dataclass
class ImageRef:
    rect: Rect
    page: int = 0
    name: str = ""

    def to_json(self) -> dict:
        return {"bbox": self.rect.as_list(), "name": self.name}


@dataclass
class Page:
    number: int
    width: float
    height: float
    words: list[Word] = field(default_factory=list)
    graphics: list[Graphic] = field(default_factory=list)
    images: list[ImageRef] = field(default_factory=list)
    rotation: int = 0
    method: str = ""
    lines: list[Line] = field(default_factory=list)
    blocks: list[Block] = field(default_factory=list)
    columns: list[dict] = field(default_factory=list)
    meta: dict = field(default_factory=dict)

    @property
    def text_chars(self) -> int:
        return sum(len(w.text) for w in self.words)

    def to_json(self) -> dict:
        return {
            "page": self.number, "width": round(self.width, 1), "height": round(self.height, 1),
            "rotation": self.rotation, "method": self.method, "columns": self.columns,
            "chars": self.text_chars,
            "blocks": [b.to_json() for b in self.blocks],
            "images": [i.to_json() for i in self.images],
            "graphics": [g.to_json() for g in self.graphics if g.kind in ("h", "v", "rect")][:400],
        }


@dataclass
class Document:
    path: str
    pages: list[Page] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    backend: str = ""
    warnings: list[str] = field(default_factory=list)
    sections: list[dict] = field(default_factory=list)
    tables: list[dict] = field(default_factory=list)
    formulas: list[dict] = field(default_factory=list)
    figures: list[dict] = field(default_factory=list)
    references: list[dict] = field(default_factory=list)
    audit: dict = field(default_factory=dict)
    stats: dict = field(default_factory=dict)

    @property
    def n_pages(self) -> int:
        return len(self.pages)

    def sha256(self) -> str:
        h = hashlib.sha256()
        try:
            with open(self.path, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
        except OSError:
            return ""
        return h.hexdigest()

    def flow(self) -> list[Block]:
        blocks: list[Block] = []
        for p in self.pages:
            blocks.extend(b for b in p.blocks if b.kind not in ("header", "footer"))
        return blocks

    def full_text(self, kinds: Optional[set] = None) -> str:
        out = []
        for b in self.flow():
            if kinds and b.kind not in kinds:
                continue
            if b.text:
                out.append(b.text)
        return "\n\n".join(out)
