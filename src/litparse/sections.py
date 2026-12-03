"""Section hierarchy and reference list extraction.

Headings are decided by three signals that survive format changes: explicit
numbering (1, 1.2, 1.2.3, 第3章, A.), relative font size against the body size,
and typographic isolation. When numbering exists it wins, because it is exact;
font size alone cannot tell "1.1" from "1.1.1" in a paper that uses one size for
both levels.

Every section keeps the page and the reading-order span it covers, which is what
makes "cite the evidence" possible later in the pipeline.
"""

from __future__ import annotations

import re
from typing import Optional

from .model import Block, Document

NUM_HEAD = re.compile(r"^\s*(\d{1,2}(?:\.\d{1,3}){0,3})\.?\s+(\S.*)$")
ROMAN_HEAD = re.compile(r"^\s*([IVX]{1,5})\.\s+(\S.*)$")
LETTER_HEAD = re.compile(r"^\s*([A-Z])\.\s+(\S.*)$")
CN_HEAD = re.compile(r"^\s*(第[一二三四五六七八九十百零\d]{1,4}[章节篇部分])\s*[、.]?\s*(\S.*)$")
REF_HEAD = re.compile(r"^\s*(references|bibliography|literature cited|参考文献|引用文献)\s*$", re.I)
ABS_HEAD = re.compile(r"^\s*(abstract|摘要)\s*[:：]?\s*$", re.I)
KW_HEAD = re.compile(r"^\s*(key\s*words?|关键词)\s*[:：]?", re.I)
REF_ITEM = re.compile(r"^\s*(?:\[(\d{1,3})\]|(\d{1,3})[.)])\s+(.*)$", re.S)
DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)")
YEAR_RE = re.compile(r"\b(19|20)\d{2}[a-z]?\b")


def _heading_level(block: Block, body_size: float, size_rank: dict[float, int]) -> Optional[int]:
    text = block.text.strip()
    if not text:
        return None
    m = NUM_HEAD.match(text)
    if m and len(text) < 200:
        depth = m.group(1).count(".") + 1
        return min(depth, 4)
    if ROMAN_HEAD.match(text) and len(text) < 120:
        return 1
    if CN_HEAD.match(text):
        return 1
    if LETTER_HEAD.match(text) and len(text) < 120:
        return 2
    if block.size >= body_size * 1.06:
        return size_rank.get(round(block.size, 1), 2)
    return None


def _size_ranks(doc: Document, body_size: float) -> dict[float, int]:
    sizes = sorted({round(b.size, 1) for b in doc.flow() if b.size > body_size * 1.02}, reverse=True)
    return {s: min(i + 1, 3) for i, s in enumerate(sizes)}


def build_sections(doc: Document) -> None:
    body_size = float(doc.meta.get("body_font_size") or 10.0)
    ranks = _size_ranks(doc, body_size)
    blocks = [b for b in doc.flow() if b.kind not in ("header", "footer", "footnote")]
    if not blocks:
        doc.sections = []
        return

    headings: list[dict] = []
    for b in blocks:
        if b.kind in ("heading", "title", "references-heading", "abstract-heading"):
            level = 1 if b.kind in ("title", "references-heading", "abstract-heading") else (
                _heading_level(b, body_size, ranks) or 2)
            headings.append({"block": b, "level": level, "title": b.text.strip()})

    if not headings:
        doc.sections = [{
            "id": "s0", "level": 1, "number": "", "title": doc.meta.get("title") or "(untitled)",
            "page": doc.pages[0].number if doc.pages else 1,
            "block_order": blocks[0].order, "end_block_order": blocks[-1].order,
            "bbox": None, "children": [],
        }]
        return

    # normalise levels so that the document starts at 1 and never jumps by >1
    prev = 0
    for h in headings:
        lvl = max(1, min(4, h["level"]))
        if prev and lvl > prev + 1:
            lvl = prev + 1
        h["level"] = lvl
        prev = lvl

    order_index = {id(b): i for i, b in enumerate(blocks)}
    out: list[dict] = []
    stack: list[dict] = []
    for i, h in enumerate(headings):
        b = h["block"]
        idx = order_index.get(id(b), 0)
        nxt = order_index.get(id(headings[i + 1]["block"]), len(blocks) - 1) if i + 1 < len(headings) else len(blocks) - 1
        m = NUM_HEAD.match(h["title"]) or CN_HEAD.match(h["title"]) or ROMAN_HEAD.match(h["title"])
        number = ""
        name = h["title"]
        if m:
            number = m.group(1).strip()
            name = m.group(2).strip()
        sec = {
            "id": f"s{i + 1}", "level": h["level"], "number": number, "title": name,
            "heading": h["title"], "page": b.page,
            "block_order": b.order, "end_block_order": blocks[nxt].order if nxt < len(blocks) else b.order,
            "bbox": b.rect.as_list(),
            "chars": sum(len(x.text) for x in blocks[idx:nxt]) if nxt > idx else 0,
            "children": [],
        }
        while stack and stack[-1]["level"] >= sec["level"]:
            stack.pop()
        if stack:
            stack[-1]["children"].append(sec["id"])
        stack.append(sec)
        out.append(sec)

    doc.sections = out
    doc.meta["section_count"] = len(out)


def outline(doc: Document, max_level: int = 4) -> str:
    lines = []
    for s in doc.sections:
        if s["level"] > max_level:
            continue
        num = (s["number"] + " ") if s["number"] else ""
        lines.append(f"{'  ' * (s['level'] - 1)}- {num}{s['title']}  (p.{s['page']})")
    return "\n".join(lines)


def section_at_page(doc: Document, page: int) -> list[dict]:
    return [s for s in doc.sections if s["page"] <= page]


def extract_references(doc: Document) -> None:
    """Collect bibliography entries as individual, page-anchored records."""
    refs: list[dict] = []
    in_refs = False
    for b in doc.flow():
        if b.kind == "references-heading" or REF_HEAD.match(b.text.strip()):
            in_refs = True
            continue
        if not in_refs:
            continue
        if b.kind in ("header", "footer", "footnote", "table"):
            continue
        text = b.text.strip()
        if not text:
            continue
        for part in _split_refs(text):
            m = REF_ITEM.match(part)
            num = (m.group(1) or m.group(2)) if m else ""
            body = (m.group(3) if m else part).strip()
            if len(body) < 8:
                continue
            refs.append({
                "n": num or str(len(refs) + 1), "text": body, "page": b.page,
                "doi": (DOI_RE.search(body).group(1) if DOI_RE.search(body) else ""),
                "year": (YEAR_RE.search(body).group(0) if YEAR_RE.search(body) else ""),
                "bbox": b.rect.as_list(),
            })
    doc.references = refs
    doc.meta["reference_count"] = len(refs)


def _split_refs(text: str) -> list[str]:
    """Split a run of bibliography entries that the layout merged into one block."""
    starts = [m.start() for m in re.finditer(r"(?:^|\s)\[\d{1,3}\]", text)]
    if len(starts) >= 2:
        return [text[a:b].strip() for a, b in zip(starts, starts[1:] + [len(text)])]
    starts = [m.start() for m in re.finditer(r"(?:^|\n)\s*\d{1,3}[.)]\s", text)]
    if len(starts) >= 2:
        return [text[a:b].strip() for a, b in zip(starts, starts[1:] + [len(text)])]
    return [text]


def abstract_and_keywords(doc: Document) -> dict:
    out = {"abstract": "", "keywords": []}
    grab = False
    for b in doc.flow():
        t = b.text.strip()
        if b.kind == "abstract-heading" or re.match(r"^\s*abstract\b", t, re.I):
            grab = True
            tail = re.sub(r"^\s*abstract\s*[:：]?\s*", "", t, flags=re.I).strip()
            if tail:
                out["abstract"] = tail
            continue
        if grab:
            if KW_HEAD.match(t) or b.kind in ("keywords", "heading", "references-heading"):
                grab = False
            elif len(t) > 40:
                out["abstract"] = (out["abstract"] + " " + t).strip()
    for b in doc.flow():
        t = b.text.strip()
        m = KW_HEAD.match(t)
        if m:
            out["keywords"] = [k.strip() for k in re.split(r"[;,；，]", t[m.end():]) if k.strip()]
    return out
