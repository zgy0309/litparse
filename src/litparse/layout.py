"""Page layout analysis: line building, column detection, reading order.

The reading-order core is a column-aware XY-cut:

1. Line building clusters words by baseline so superscripts stay with their
   line instead of becoming their own paragraph.
2. Column detection uses *aligned edges*, not just whitespace: a real column
   boundary has many lines ending at x=a and many starting at x=b just to the
   right of a. That survives ragged-right text, where a pure whitespace gutter
   detector fails, and it does not get fooled by a centred title.
3. Lines that cross a gutter ("spanners": titles, wide figures, full-width
   tables, footnotes) cut the page into horizontal zones. Each zone is read
   column by column, left to right. This is what prevents the classic
   "left column + right column interleaved" failure.
"""

from __future__ import annotations

import re
import statistics
from typing import Iterable, Optional

from .model import (Block, Document, Graphic, Line, Page, Rect, Word, has_cjk,
                    is_cjk, normalize_text)

BULLET_RE = re.compile(r"^\s*([•·▪◦‣∙\-–—*]|\(?\d{1,2}[.)]|\(?[a-zA-Z][.)])\s+")
SENT_END = ".!?:;。？！：；…\"')]”’"
CAPTION_RE = re.compile(
    r"^\s*(fig(?:ure)?\.?|tab(?:le)?\.?|scheme|chart|algorithm|listing|图|表|附图)\s*"
    r"(\d+|[IVXLC]+)\b", re.I)
EQ_NUM_RE = re.compile(r"[\(\[]\s*(\d{1,3}[a-z]?|[IVX]{1,5})\s*[\)\]]\s*$")
MATH_CHARS = set("=+−-×÷±≤≥≈≠<>∑∏∫√∂∇∞∝∈∉⊂⊃∪∩→←↔⇒⇔αβγδεζηθικλμνξοπρστυφχψωΓΔΘΛΞΠΣΦΨΩ^_{}|∕⋅∙·")


def build_lines(page: Page, y_tol: float = 0.45) -> list[Line]:
    """Cluster words into baseline bands (sup/sub stay attached to their line)."""
    words = [w for w in page.words if w.text]
    if not words:
        return []
    words.sort(key=lambda w: (w.baseline, w.rect.x0))
    lines: list[Line] = []
    for w in words:
        best: Optional[Line] = None
        best_d = 1e9
        for ln in lines[-8:]:
            d = abs(ln.baseline - w.baseline)
            if d <= y_tol * max(ln.size, w.size) + 0.4 and d < best_d:
                best, best_d = ln, d
        if best is not None:
            best.words.append(w)
        else:
            lines.append(Line([w], page=page.number))
    for ln in lines:
        ln.words.sort(key=lambda w: w.rect.x0)
    lines.sort(key=lambda l: (round(l.baseline, 1), l.rect.x0))
    return lines


def detect_gutters(page: Page, lines: list[Line], gap_share_min: float = 0.70) -> list[tuple[float, float]]:
    """Find column gutters as x ranges that most *lines* leave empty.

    Score(x) = share of text lines that have a horizontal gap at x. A real
    gutter scores ~1.0 (every line of both columns stops before it), a title
    crossing it costs one line, and the gap between two table columns scores
    low because the full-width prose above and below the table runs through x.

    Normalising per line rather than per page height is what makes the measure
    scale-free: sparse pages, dense pages and pages with a big figure hole all
    behave the same way. It also survives baselines fused across two columns,
    since the fused line still has its gutter gap.
    """
    lines = [l for l in lines if l.words]
    if len(lines) < 4:
        return []
    W = int(page.width) + 2
    n = len(lines)
    grid = [bytearray(W) for _ in range(n)]
    for r, ln in enumerate(lines):
        row = grid[r]
        for w in ln.words:
            c0 = max(0, int(w.rect.x0))
            c1 = min(W - 1, int(w.rect.x1))
            if c1 <= c0:
                c1 = min(W - 1, c0 + 1)
            row[c0:c1 + 1] = b"\x01" * (c1 - c0 + 1)

    gap_count = [0] * W
    for row in grid:
        for c in range(W):
            if not row[c]:
                gap_count[c] += 1

    size = statistics.median([w.size for ln in lines for w in ln.words]) or 10.0
    min_w = max(0.9 * size, 8.0)
    need = gap_share_min * n

    lo, hi = int(0.08 * page.width), int(0.94 * page.width)
    out: list[tuple[float, float]] = []
    i = lo
    while i < hi:
        if gap_count[i] >= need:
            j = i
            while j < hi and gap_count[j] >= need:
                j += 1
            if j - i >= min_w:
                out.append((float(i), float(j)))
            i = j
        else:
            i += 1
    return out


def bands_from_gutters(gutters: list[tuple[float, float]], left: float, right: float,
                       min_ratio: float = 0.15) -> list[dict]:
    """Turn gutter positions into column bands, dropping degenerate 'columns'.

    A band much narrower than the text measure is not a column - it is the
    sliver between the end of a prose line and a right-aligned element (a
    table cell, a page number, a marginal note). Keeping such a band would
    turn one text column into two and destroy the reading order, so the bands
    are filtered and the survivor expands to the full measure.
    """
    measure = max(1.0, right - left)
    edges = [left] + [v for g in sorted(gutters) for v in g] + [right]
    raw: list[dict] = []
    for i in range(0, len(edges) - 1, 2):
        if edges[i + 1] - edges[i] > 12:
            raw.append({"x0": edges[i], "x1": edges[i + 1]})
    keep = [b for b in raw if (b["x1"] - b["x0"]) >= max(min_ratio * measure, 8.0)]
    if len(keep) <= 1:
        return [{"index": 0, "x0": round(left, 1), "x1": round(right, 1)}]
    return [{"index": i, "x0": round(b["x0"], 1), "x1": round(b["x1"], 1)} for i, b in enumerate(keep)]


def split_lines_at_gutters(lines: list[Line], gutters: list[tuple[float, float]]) -> list[Line]:
    """Split a baseline band where a wide gap falls inside a real gutter."""
    if not gutters:
        return lines
    out: list[Line] = []
    for ln in lines:
        if len(ln.words) < 2:
            out.append(ln)
            continue
        segs: list[list[Word]] = [[ln.words[0]]]
        for w in ln.words[1:]:
            prev = segs[-1][-1]
            gap = w.rect.x0 - prev.rect.x1
            mid = (prev.rect.x1 + w.rect.x0) / 2.0
            in_gutter = any(a - 1 <= mid <= b + 1 for a, b in gutters)
            if in_gutter and gap > max(1.25 * max(prev.size, w.size), 4.5):
                segs.append([w])
            else:
                segs[-1].append(w)
        if len(segs) == 1:
            out.append(ln)
        else:
            out.extend(Line(seg, page=ln.page, meta=dict(ln.meta)) for seg in segs)
    return out


def detect_columns(page: Page, lines: list[Line]) -> list[dict]:
    if not lines:
        return []
    left = min(l.rect.x0 for l in lines)
    right = max(l.rect.x1 for l in lines)
    return bands_from_gutters(detect_gutters(page, lines), left, right)


def _spans_gutter(line: Line, bands: list[dict]) -> int:
    """How many column bands this line reaches into (>1 means it spans)."""
    count = 0
    for b in bands:
        ov = min(line.rect.x1, b["x1"]) - max(line.rect.x0, b["x0"])
        if ov > max(0.28 * (b["x1"] - b["x0"]), 0.5 * line.size):
            count += 1
    return count


def _band_of(line: Line, bands: list[dict]) -> int:
    best, best_ov = -1, 0.0
    for b in bands:
        ov = min(line.rect.x1, b["x1"]) - max(line.rect.x0, b["x0"])
        if ov > best_ov:
            best, best_ov = b["index"], ov
    return best


def running_heads_and_footers(doc: Document) -> None:
    """Mark repeating margin lines as header/footer and bare page numbers."""
    if not doc.pages:
        return
    sig_count: dict[str, int] = {}
    per_page: list[list[tuple[int, Line, str]]] = []

    for page in doc.pages:
        top = 0.085 * page.height
        bottom = page.height - 0.075 * page.height
        rows: list[tuple[int, Line, str]] = []
        for ln in page.lines:
            if ln.rect.cy <= top or ln.rect.cy >= bottom:
                sig = re.sub(r"\d+", "#", ln.text.strip().lower())
                sig = re.sub(r"\s+", " ", sig)[:80]
                if sig:
                    rows.append((page.number, ln, sig))
                    sig_count[sig] = sig_count.get(sig, 0) + 1
        per_page.append(rows)

    npages = len(doc.pages)
    repeat_need = max(2, int(0.34 * npages))
    for rows in per_page:
        for pno, ln, sig in rows:
            is_page_number = bool(re.fullmatch(r"(page\s*)?[ivxlcdm]{1,6}|(page\s*)?\d{1,4}(\s*(/|of)\s*\d{1,4})?",
                                               ln.text.strip(), re.I))
            if sig_count.get(sig, 0) >= repeat_need or (is_page_number and len(ln.words) <= 3):
                ln.meta["kind"] = "header" if ln.rect.cy <= 0.085 * doc.pages[pno - 1].height else "footer"
                for w in ln.words:
                    w.flags["margin"] = True


def order_document(doc: Document, with_tables: bool = True) -> None:
    """Full layout pass: lines -> tables -> gutters -> ordered blocks."""
    from . import tables as _tables

    for page in doc.pages:
        page.lines = build_lines(page)
    running_heads_and_footers(doc)
    if with_tables:
        for page in doc.pages:
            _tables.detect_page_tables(page)
    for page in doc.pages:
        _order_page(page)
    if with_tables:
        _tables.finalize_tables(doc)
    _number_blocks(doc)
    classify_blocks(doc)
    _mark_continuations(doc)
    doc.stats["block_count"] = sum(len(p.blocks) for p in doc.pages)


def _order_page(page: Page) -> None:
    table_boxes = [t.bbox for t in (page.meta.get("_tables") or [])]
    body_lines = [l for l in page.lines
                  if l.meta.get("kind") not in ("header", "footer")
                  and not any(b.contains_point(l.rect.cx, l.rect.cy) for b in table_boxes)]
    gutters = detect_gutters(page, body_lines)
    if body_lines:
        bands = bands_from_gutters(gutters, min(l.rect.x0 for l in body_lines),
                                   max(l.rect.x1 for l in body_lines))
    else:
        bands = []
    # split only at gutters that survived band filtering: a right-aligned
    # equation number or page number must not become a column of its own
    real_gutters = [(bands[i]["x1"], bands[i + 1]["x0"]) for i in range(len(bands) - 1)]
    page.lines = split_lines_at_gutters(page.lines, real_gutters)
    gutters = real_gutters
    page.meta["gutters"] = [[round(a, 1), round(b, 1)] for a, b in gutters]

    margins = [l for l in page.lines if l.meta.get("kind") in ("header", "footer")]
    body = [l for l in page.lines
            if l.meta.get("kind") not in ("header", "footer")
            and not any(b.contains_point(l.rect.cx, l.rect.cy) for b in table_boxes)]
    if not body:
        page.blocks = []
        return

    # footnote band: small text in the bottom strip, separated from the body
    body_size = _median([l.size for l in body for _ in l.text]) or 10.0
    low = page.height * 0.80
    foot_cand = [l for l in body if l.rect.y0 > low and l.size < 0.94 * body_size]
    if foot_cand:
        cut = min(l.rect.y0 for l in foot_cand)
        upper = [l for l in body if l.rect.y1 < cut + 1]
        if len(upper) >= 3 and len(foot_cand) >= 1:
            body, footnote_lines = upper, foot_cand
        else:
            footnote_lines = []
    else:
        footnote_lines = []

    page.columns = bands

    if len(bands) == 1:
        ordered = sorted(body, key=lambda l: (l.rect.cy, l.rect.x0))
        for l in ordered:
            l.column, l.span = 0, True
        units = ordered
    else:
        for l in body:
            l.span = _spans_gutter(l, bands) > 1
            l.column = _band_of(l, bands)
        spanners = [l for l in body if l.span]
        content = [l for l in body if not l.span]

        groups: list[list[Line]] = []
        for l in sorted(spanners, key=lambda x: x.rect.cy):
            if groups and l.rect.cy - groups[-1][-1].rect.cy <= 1.6 * max(l.size, groups[-1][-1].size):
                groups[-1].append(l)
            else:
                groups.append([l])
        groups.sort(key=lambda g: g[0].rect.cy)

        top = min(l.rect.y0 for l in body)
        bottom = max(l.rect.y1 for l in body)
        bounds = [top - 1.0] + [g[0].rect.cy for g in groups] + [bottom + 1.0]
        ordered: list[Line] = []
        for zi in range(len(bounds) - 1):
            zone_lo, zone_hi = bounds[zi], bounds[zi + 1]
            for b in bands:
                zone = [l for l in content
                        if l.column == b["index"] and zone_lo <= l.rect.cy < zone_hi]
                ordered.extend(sorted(zone, key=lambda l: (l.rect.cy, l.rect.x0)))
            if zi < len(groups):
                ordered.extend(groups[zi])
        # anything outside the computed zones (floating text) appended by position
        seen = {id(l) for l in ordered}
        rest = [l for l in content if id(l) not in seen]
        ordered.extend(sorted(rest, key=lambda l: (l.column, l.rect.cy)))

    blocks = _group_blocks(ordered, body_size)
    if footnote_lines:
        for l in footnote_lines:
            l.kind = "footnote"
        blocks = blocks + _group_blocks(sorted(footnote_lines, key=lambda l: l.rect.cy), body_size,
                                        force_kind="footnote")
    heads = [l for l in margins if l.meta.get("kind") == "header"]
    feet = [l for l in margins if l.meta.get("kind") == "footer"]
    page.blocks = (_group_blocks(sorted(heads, key=lambda l: l.rect.cy), body_size, force_kind="header")
                   + blocks
                   + _group_blocks(sorted(feet, key=lambda l: l.rect.cy), body_size, force_kind="footer"))


def _median(vals: Iterable[float]) -> float:
    vals = [v for v in vals if v]
    return statistics.median(vals) if vals else 0.0


BULLET_RE_S = re.compile(r"^[\-\u2022\u00b7\u25aa\u25e6\u2023\u2219]\s|^\(?\d{1,2}[.)]\s|^[a-zA-Z][.)]\s")


def _group_blocks(lines: list[Line], body_size: float, force_kind: Optional[str] = None) -> list[Block]:
    if not lines:
        return []
    gaps = []
    for i in range(1, len(lines)):
        if lines[i].column == lines[i - 1].column or lines[i].column < 0:
            g = lines[i].baseline - lines[i - 1].baseline
            if 0 < g < 4 * body_size:
                gaps.append(g)
    leading = _median(gaps) or 1.25 * body_size

    blocks: list[Block] = []
    cur: list[Line] = [lines[0]]
    for prev, ln in zip(lines, lines[1:]):
        brk = _should_break(prev, ln, leading, body_size)
        if brk:
            blocks.append(Block(cur, kind=force_kind or "paragraph", column=cur[0].column, page=cur[0].page))
            cur = [ln]
        else:
            cur.append(ln)
    blocks.append(Block(cur, kind=force_kind or "paragraph", column=cur[0].column, page=cur[0].page))
    for b in blocks:
        b.meta.setdefault("leading", round(leading, 1))
    return blocks


def _should_break(prev: Line, ln: Line, leading: float, body_size: float) -> bool:
    if ln.column != prev.column:
        return True
    if abs(ln.size - prev.size) > 0.8:
        return True
    if ln.bold != prev.bold and max(len(prev.text), len(ln.text)) < 80:
        return True
    gap = ln.baseline - prev.baseline
    if gap <= 0:
        return True
    if gap > max(1.32 * leading, leading + 2.0):
        return True
    indent = ln.rect.x0 - prev.rect.x0
    if indent > 0.75 * max(body_size, 6) and not prev.text.endswith(","):
        return True
    if indent < -0.75 * max(body_size, 6) and len(prev.text) < 0.6 * max(1, len(ln.text)):
        return True
    if BULLET_RE_S.match(ln.text or "") and not BULLET_RE_S.match(prev.text or ""):
        return True
    if re.match(r"^\s*(keywords?|key\s*words|关键词|abstract|摘要)\s*[:：]", ln.text or "", re.I):
        return True
    pt = (prev.text or "").rstrip()
    nt = (ln.text or "").lstrip()
    if pt.endswith((".", "。", "!", "！", "?", "？")) and gap > 1.18 * leading:
        return True
    if len(prev.words) <= 3 and prev.size > 1.05 * body_size:
        return True
    return False


def _number_blocks(doc: Document) -> int:
    n = 0
    for page in doc.pages:
        for b in page.blocks:
            b.order = n
            n += 1
    return n


CONT_TAIL = tuple(".,;:。，；：、")


def _mark_continuations(doc: Document) -> None:
    """Flag paragraphs that continue across a page break (and merge their text)."""
    blocks = [b for b in doc.flow() if b.kind not in ("header", "footer")]
    for a, b in zip(blocks, blocks[1:]):
        if a.kind != b.kind or a.kind not in ("paragraph", "abstract", "list"):
            continue
        if b.page != a.page + 1:
            continue
        ta = (a.text or "").rstrip()
        tb = (b.text or "").lstrip()
        if not ta or not tb:
            continue
        if ta.endswith(CONT_TAIL) or ta.endswith("-"):
            continue
        if tb[:1].isupper() and not has_cjk(tb):
            continue
        if re.match(r"^\[?\d{1,3}[\]\).]?\s", tb):
            continue
        a.meta["continues_next"] = True
        b.meta["continued_from"] = a.page
        if abs(a.column - b.column) <= 1:
            b.meta["joined_with_previous_text"] = True


def classify_blocks(doc: Document) -> None:
    """Assign block kinds using document-level font statistics."""
    all_sizes: list[float] = []
    for p in doc.pages:
        for b in p.blocks:
            if b.kind not in ("header", "footer"):
                all_sizes.extend([b.size] * max(1, len(b.text)))
    body_size = _median(all_sizes) or 10.0
    doc.meta["body_font_size"] = round(body_size, 1)

    max_size = max((b.size for b in doc.flow()), default=body_size)
    for page in doc.pages:
        in_refs = False
        for b in page.blocks:
            if b.kind in ("header", "footer", "footnote", "table"):
                continue
            text = b.text.strip()
            if not text:
                b.kind = "empty"
                continue
            first = text[:1]
            is_short = len(text) <= max(90, 0.5 * page.width / max(b.size, 1) * 1.1)
            numbered = bool(re.match(r"^\s*(\d{1,2}(\.\d{1,2}){0,3}\.?|[IVX]{1,5}\.|[A-Z]\.)\s+\S", text))
            headingish = (is_short and (b.size >= body_size * 1.08 or (b.bold and b.size >= body_size * 0.99))
                          and not text.endswith((",", "，", ";", "；")))
            if re.match(r"^\s*(abstract|摘要|summary)\b", text, re.I) and len(text) < 40:
                b.kind = "abstract-heading"
                continue
            if re.match(r"^\s*(references|bibliography|参考文献|literature cited)\s*$", text, re.I):
                b.kind = "references-heading"
                in_refs = True
                continue
            if re.match(r"^\s*(keywords?|key words|关键词)\b", text, re.I) and len(text) < 80:
                b.kind = "keywords"
                continue
            if CAPTION_RE.match(text) and len(text) < 400:
                b.kind = "caption"
                continue
            if (b.page == doc.pages[0].number and b.size >= max_size - 0.6 and len(text) < 300
                    and b.rect.cy < 0.45 * page.height):
                b.kind = "title"
                continue
            if in_refs or (re.match(r"^\s*(\[\d{1,3}\]|\d{1,3}\.)\s", text) and b.size < body_size * 1.02
                           and len(text) > 40 and b.rect.cy > 0.5 * page.height):
                b.kind = "reference"
                continue
            if _looks_math(text):
                b.kind = "formula"
                continue
            if numbered and re.match(r"^\s*[A-Z]\.\s", text) and text.count(",") >= 1 \
                    and b.page == doc.pages[0].number and b.rect.cy < 0.35 * page.height:
                b.kind = "paragraph"      # "A. Author, B. Author" is an author line
                continue
            if headingish or numbered:
                b.kind = "heading" if (b.size < max_size - 0.6 or b.rect.cy > 0.4 * page.height) else "title"
                b.meta["numbered"] = numbered
                continue
            if BULLET_RE_S.match(text):
                b.kind = "list"
                continue
            b.kind = "paragraph"
    doc.meta["title"] = next((b.text for b in doc.flow() if b.kind == "title"), "")


def _looks_math(text: str) -> bool:
    t = text.strip()
    if len(t) < 2 or len(t) > 160:
        return False
    if not re.search(r"[=<>≤≥≈∑∏∫√]", t):
        return False
    letters = sum(1 for c in t if c.isalpha())
    mathy = sum(1 for c in t if c in MATH_CHARS)
    return mathy >= 2 and letters <= max(6, 0.5 * len(t))


def page_text_map(doc: Document) -> dict[int, str]:
    return {p.number: "\n".join(b.text for b in p.blocks if b.kind not in ("header", "footer"))
            for p in doc.pages}
