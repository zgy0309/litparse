"""Table reconstruction.

Two detectors run, because real papers contain both kinds:

* **Ruled tables** - decided by the actual ruling segments, not by a bounding
  box. Cells are the faces of the line arrangement, so a merged cell is simply
  a face that no internal segment cuts: rowspan/colspan fall out of the geometry
  instead of being guessed.
* **Whitespace tables** - no rules at all; columns are recovered from segment
  starts that agree across at least three rows. Requires aligned starts, short
  cells and a minimum column count, which keeps ordinary justified prose out.

Anything the detector could not decide (merged cells in a whitespace table,
an ambiguous header) is recorded in the cell/table metadata rather than
silently filled in.
"""

from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field
from typing import Optional

from .model import Block, Document, Graphic, Line, Page, Rect, Word, assemble_block_text, normalize_text

NUM_RE = re.compile(r"^[-+(]?\s*[\d.,]+\s*(?:[eE][-+]?\d+)?\s*[%)]?$")


@dataclass
class Cell:
    r: int
    c: int
    text: str = ""
    bbox: Optional[Rect] = None
    rowspan: int = 1
    colspan: int = 1
    is_header: bool = False

    def to_json(self) -> dict:
        d = {"r": self.r, "c": self.c, "text": self.text}
        if self.rowspan > 1:
            d["rowspan"] = self.rowspan
        if self.colspan > 1:
            d["colspan"] = self.colspan
        if self.is_header:
            d["is_header"] = True
        if self.bbox is not None:
            d["bbox"] = self.bbox.as_list()
        return d


@dataclass
class Table:
    page: int
    bbox: Rect
    n_rows: int
    n_cols: int
    cells: list[Cell] = field(default_factory=list)
    header_rows: int = 0
    method: str = "ruled"
    confidence: float = 0.9
    caption: str = ""
    label: str = ""
    pages: list[int] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    table_id: str = ""

    def grid(self) -> list[list[str]]:
        g = [["" for _ in range(self.n_cols)] for _ in range(self.n_rows)]
        for cell in self.cells:
            if 0 <= cell.r < self.n_rows and 0 <= cell.c < self.n_cols:
                g[cell.r][cell.c] = cell.text
        return g

    def to_markdown(self) -> str:
        g = self.grid()
        if not g:
            return ""
        width = self.n_cols
        out = ["| " + " | ".join(_md_cell(x) for x in g[0]) + " |",
               "|" + "|".join([" --- "] * width) + "|"]
        for row in g[1:]:
            out.append("| " + " | ".join(_md_cell(x) for x in row) + " |")
        return "\n".join(out)

    def to_html(self) -> str:
        grid = {(c.r, c.c): c for c in self.cells}
        parts = ["<table>"]
        if self.caption:
            parts.append(f"<caption>{_esc(self.caption)}</caption>")
        for r in range(self.n_rows):
            parts.append("<tr>")
            for c in range(self.n_cols):
                cell = grid.get((r, c))
                if cell is None:
                    continue
                tag = "th" if (r < self.header_rows or cell.is_header) else "td"
                attrs = ""
                if cell.rowspan > 1:
                    attrs += f' rowspan="{cell.rowspan}"'
                if cell.colspan > 1:
                    attrs += f' colspan="{cell.colspan}"'
                parts.append(f"<{tag}{attrs}>{_esc(cell.text)}</{tag}>")
            parts.append("</tr>")
        parts.append("</table>")
        return "\n".join(parts)

    def linear_text(self) -> str:
        rows = []
        for row in self.grid():
            rows.append(" \t ".join(x for x in row if x))
        return "\n".join(rows)

    def to_json(self) -> dict:
        return {
            "table_id": self.table_id, "page": self.page, "pages": self.pages or [self.page],
            "bbox": self.bbox.as_list(), "n_rows": self.n_rows, "n_cols": self.n_cols,
            "header_rows": self.header_rows, "method": self.method,
            "confidence": round(self.confidence, 2), "caption": self.caption,
            "label": self.label, "notes": self.notes,
            "cells": [c.to_json() for c in self.cells],
            "markdown": self.to_markdown(),
        }

    def to_block(self, order: int = -1, column: int = -1) -> Block:
        ln = Line([], page=self.page)
        b = Block([ln], kind="table", order=order, column=column, page=self.page)
        b.meta.update({
            "table_id": self.table_id, "n_rows": self.n_rows, "n_cols": self.n_cols,
            "header_rows": self.header_rows, "method": self.method,
            "confidence": round(self.confidence, 2), "caption": self.caption,
            "cells": [c.to_json() for c in self.cells], "markdown": self.to_markdown(),
            "bbox": self.bbox.as_list(),
        })
        b.meta["text"] = self.linear_text()
        return b


def _md_cell(s: str) -> str:
    return (s or "").replace("|", "\\|").replace("\n", " ")


def _esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _is_num(s: str) -> bool:
    return bool(NUM_RE.match((s or "").strip()))


# ---------------------------------------------------------------- rulings ----

def _segments(page: Page) -> tuple[list[tuple[float, float, float]], list[tuple[float, float, float]]]:
    """Return horizontal and vertical ruling segments as (pos, start, end)."""
    hs: list[tuple[float, float, float]] = []
    vs: list[tuple[float, float, float]] = []
    for g in page.graphics:
        r = g.rect
        if g.kind in ("h", "rect") and r.h <= 2.5 and r.w >= 10:
            hs.append(((r.y0 + r.y1) / 2.0, r.x0, r.x1))
        elif g.kind in ("v", "rect") and r.w <= 2.5 and r.h >= 10:
            vs.append(((r.x0 + r.x1) / 2.0, r.y0, r.y1))
        elif g.kind == "path" and (r.h <= 2.5 and r.w >= 10):
            hs.append(((r.y0 + r.y1) / 2.0, r.x0, r.x1))
        elif g.kind == "path" and (r.w <= 2.5 and r.h >= 10):
            vs.append(((r.x0 + r.x1) / 2.0, r.y0, r.y1))
    return hs, vs


def _cluster_positions(values: list[float], tol: float = 3.0) -> list[float]:
    if not values:
        return []
    vals = sorted(values)
    out = [[vals[0]]]
    for v in vals[1:]:
        if v - out[-1][-1] <= tol:
            out[-1].append(v)
        else:
            out.append([v])
    return [sum(g) / len(g) for g in out]


def _ruled_tables(page: Page) -> list[Table]:
    hs, vs = _segments(page)
    if len(hs) < 2 or len(vs) < 2:
        return []

    # group segments that touch each other into one table
    groups: list[dict] = []
    for y, x0, x1 in hs:
        for g in groups:
            if g["x0"] - 6 <= x0 and x1 <= g["x1"] + 6 and g["y0"] - 40 <= y <= g["y1"] + 40:
                g["x0"], g["x1"] = min(g["x0"], x0), max(g["x1"], x1)
                g["y0"], g["y1"] = min(g["y0"], y), max(g["y1"], y)
                g["hs"].append((y, x0, x1))
                break
        else:
            groups.append({"x0": x0, "x1": x1, "y0": y, "y1": y, "hs": [(y, x0, x1)], "vs": []})
    for x, y0, y1 in vs:
        for g in groups:
            if g["y0"] - 6 <= y0 and y1 <= g["y1"] + 6 and g["x0"] - 40 <= x <= g["x1"] + 40:
                g["x0"], g["x1"] = min(g["x0"], x), max(g["x1"], x)
                g["y0"], g["y1"] = min(g["y0"], y0), max(g["y1"], y1)
                g["vs"].append((x, y0, y1))
                break

    tables: list[Table] = []
    for g in groups:
        if len(g["hs"]) < 2 or len(g["vs"]) < 2:
            continue
        if (g["x1"] - g["x0"]) * (g["y1"] - g["y0"]) < 2500:
            continue
        t = _table_from_rulings(page, g["hs"], g["vs"])
        if t is not None and t.n_rows >= 1 and t.n_cols >= 2:
            tables.append(t)
    return tables


def _table_from_rulings(page: Page, hs, vs) -> Optional[Table]:
    ys = _cluster_positions([y for y, _, _ in hs])
    xs = _cluster_positions([x for x, _, _ in vs])
    if len(ys) < 2 or len(xs) < 2:
        return None
    n_rows, n_cols = len(ys) - 1, len(xs) - 1
    if n_rows < 1 or n_cols < 2 or n_rows > 200 or n_cols > 40:
        return None

    def h_present(y: float, x0: float, x1: float) -> bool:
        for yy, a, b in hs:
            if abs(yy - y) <= 3 and a <= x0 + 4 and b >= x1 - 4:
                return True
        return False

    def v_present(x: float, y0: float, y1: float) -> bool:
        for xx, a, b in vs:
            if abs(xx - x) <= 3 and a <= y0 + 4 and b >= y1 - 4:
                return True
        return False

    # union-find over grid faces: a face pair merges when no segment separates them
    parent = list(range(n_rows * n_cols))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for r in range(n_rows):
        for c in range(n_cols):
            i = r * n_cols + c
            if c + 1 < n_cols and not v_present(xs[c + 1], ys[r], ys[r + 1]):
                union(i, i + 1)
            if r + 1 < n_rows and not h_present(ys[r + 1], xs[c], xs[c + 1]):
                union(i, i + n_cols)

    bbox = Rect(xs[0], ys[0], xs[-1], ys[-1])
    words = [w for w in page.words if bbox.contains_point(w.rect.cx, w.rect.cy)]
    if not words:
        return None

    buckets: dict[int, list[Word]] = {}
    for w in words:
        c = _index_between(w.rect.cx, xs)
        r = _index_between(w.rect.cy, ys)
        if r < 0 or c < 0:
            continue
        buckets.setdefault(find(r * n_cols + c), []).append(w)

    roots: dict[int, list[int]] = {}
    for i in range(n_rows * n_cols):
        roots.setdefault(find(i), []).append(i)

    cells: list[Cell] = []
    for root, members in roots.items():
        ws = buckets.get(root, [])
        rs = [i // n_cols for i in members]
        cs = [i % n_cols for i in members]
        r0, r1, c0, c1 = min(rs), max(rs), min(cs), max(cs)
        ws.sort(key=lambda w: (round(w.baseline, 1), w.rect.x0))
        lines: list[list[Word]] = []
        for w in ws:
            if lines and abs(w.baseline - lines[-1][0].baseline) <= 0.5 * w.size + 1:
                lines[-1].append(w)
            else:
                lines.append([w])
        text = assemble_block_text([Line(l, page=page.number) for l in lines])
        cells.append(Cell(r=r0, c=c0, text=normalize_text(text),
                          bbox=Rect(xs[c0], ys[r0], xs[c1 + 1], ys[r1 + 1]),
                          rowspan=r1 - r0 + 1, colspan=c1 - c0 + 1))
    if not cells:
        return None
    cells.sort(key=lambda c: (c.r, c.c))

    header_rows = _guess_header_rows(cells, n_rows)
    for cell in cells:
        cell.is_header = cell.r < header_rows
    t = Table(page=page.number, bbox=bbox, n_rows=n_rows, n_cols=n_cols, cells=cells,
              header_rows=header_rows, method="ruled", confidence=0.92)
    _annotate(t, page, xs)
    return t


def _index_between(v: float, cuts: list[float]) -> int:
    for i in range(len(cuts) - 1):
        if cuts[i] <= v <= cuts[i + 1]:
            return i
    return -1


def _guess_header_rows(cells: list[Cell], n_rows: int) -> int:
    rows_text: dict[int, list[str]] = {}
    for c in cells:
        rows_text.setdefault(c.r, []).append(c.text)
    if not rows_text:
        return 0
    numeric = {r: sum(1 for t in ts if _is_num(t)) / max(1, len(ts)) for r, ts in rows_text.items()}
    body = [numeric[r] for r in sorted(numeric) if r > 0]
    if body and statistics.mean(body) > 0.4:
        k = 0
        for r in sorted(numeric):
            if numeric[r] < 0.25 and r == k:
                k += 1
            else:
                break
        return max(0, min(k, 2))
    return 1 if len(rows_text) > 1 else 0


# ------------------------------------------------------------- whitespace ----

def _row_cells(line: Line, size: float) -> list[tuple[float, float, str]]:
    """Split one line into cell candidates on wide gaps; drop prose-length runs."""
    segs: list[list[Word]] = [[line.words[0]]]
    for w in line.words[1:]:
        prev = segs[-1][-1]
        if w.rect.x0 - prev.rect.x1 > 1.6 * size:
            segs.append([w])
        else:
            segs[-1].append(w)
    out: list[tuple[float, float, str]] = []
    for seg in segs:
        text = " ".join(w.text for w in seg)
        out.append((seg[0].rect.x0, seg[-1].rect.x1, text))
    return out


def _whitespace_tables(page: Page, exclude: list[Rect]) -> list[Table]:
    lines = sorted([l for l in page.lines if l.words], key=lambda l: l.rect.cy)
    if len(lines) < 3:
        return []
    size = statistics.median([l.size for l in lines]) or 10.0
    rows_cells = [_row_cells(l, size) for l in lines]
    is_cell = [[(len(t) <= 60 and not t.endswith((".", "。", ",", "，"))) for _, _, t in rc] for rc in rows_cells]

    tables: list[Table] = []
    used: set[int] = set()
    i = 0
    while i < len(lines):
        if i in used:
            i += 1
            continue
        j = i
        while j < len(lines) and sum(is_cell[j]) >= 2:
            j += 1
        if j - i < 3:
            i += 1
            continue
        rows = list(range(i, j))
        starts = [rc[k][0] for r in rows for k, rc in enumerate([rows_cells[r]]) for k in range(len(rows_cells[r]))
                  if is_cell[r][k]]
        cols = _cluster_positions(starts, tol=4.0)
        backed = [c for c in cols
                  if sum(1 for r in rows if any(is_cell[r][k] and abs(rows_cells[r][k][0] - c) <= 4
                                                for k in range(len(rows_cells[r])))) >= 2]
        if len(backed) < 2:
            i += 1
            continue
        bbox = Rect(min(lines[r].rect.x0 for r in rows), min(lines[r].rect.y0 for r in rows),
                    max(lines[r].rect.x1 for r in rows), max(lines[r].rect.y1 for r in rows))
        if any(bbox.overlap_x(x) > 20 and bbox.overlap_y(x) > 20 for x in exclude):
            i += 1
            continue
        table = _table_from_whitespace(page, [lines[r] for r in rows], backed, bbox, size)
        if table is not None:
            tables.append(table)
            used.update(rows)
        i = j
    return tables


def _table_from_whitespace(page: Page, lines: list[Line], cols: list[float], bbox: Rect,
                           size: float = 10.0) -> Optional[Table]:
    cols = sorted(cols)
    cells: list[Cell] = []
    for r, ln in enumerate(lines):
        for x0, x1, text in _row_cells(ln, size):
            if len(text) > 60:
                continue
            c = min(range(len(cols)), key=lambda k: abs(cols[k] - x0))
            if abs(cols[c] - x0) > 40:
                continue
            cells.append(Cell(r=r, c=c, text=text, bbox=Rect(x0, ln.rect.y0, x1, ln.rect.y1)))
    if len(cells) < 4:
        return None
    n_cols = max(c.c for c in cells) + 1

    # Guard against the main false positive: a multi-column *page* is
    # structurally identical to a table with no rules. The distinguishing
    # property is that prose fills its column, while a table cell is much
    # narrower than the column pitch, and prose cells are sentence-length.
    pitch = max(1.0, bbox.w / max(1, n_cols))
    widths = sorted(c.bbox.w for c in cells if c.bbox is not None)
    lens = sorted(len(c.text) for c in cells)
    med_w = widths[len(widths) // 2] if widths else 0.0
    med_len = lens[len(lens) // 2] if lens else 0
    if med_w / pitch > 0.72 or med_len > 40:
        return None
    t = Table(page=page.number, bbox=bbox, n_rows=len(lines), n_cols=n_cols, cells=cells,
              header_rows=1, method="whitespace", confidence=0.55,
              notes=["no ruling lines: column boundaries inferred from aligned starts; "
                     "merged cells cannot be detected reliably in this mode"])
    t.label = ""
    return t


# ---------------------------------------------------------------- helpers ----

CAPTION_LABEL = re.compile(r"^\s*(Table|TABLE|Tab\.|表)\s*([0-9]+[a-zA-Z]?|[IVX]+)", re.I)


def _annotate(table: Table, page: Page, xs: list[float]) -> None:
    """Attach a caption/label from the lines directly above or below the table."""
    cands = [l for l in page.lines if l.words]
    above = [l for l in cands if l.rect.y1 <= table.bbox.y0 + 2 and table.bbox.y0 - l.rect.y1 < 30]
    below = [l for l in cands if l.rect.y0 >= table.bbox.y1 - 2 and l.rect.y0 - table.bbox.y1 < 30]
    for group in (above, below):
        for ln in sorted(group, key=lambda l: -l.rect.y1):
            m = CAPTION_LABEL.match(ln.text)
            if m:
                table.caption = ln.text.strip()
                table.label = m.group(2)
                return


def detect_page_tables(page: Page) -> list[Table]:
    """Detect tables on one page, before column detection sees the lines.

    Order matters: a full-page ruled table looks exactly like a multi-column
    page to a gutter detector, and a table inside a column fuses its cells into
    the neighbouring prose. Detecting the table first lets the layout pass
    exclude those lines from the column statistics.
    """
    ruled = _ruled_tables(page)
    wl = _whitespace_tables(page, exclude=[t.bbox for t in ruled])
    page_tables = sorted(ruled + wl, key=lambda t: t.bbox.y0)
    for k, t in enumerate(page_tables, start=1):
        t.table_id = f"p{page.number}-t{k}"
    page.meta["_tables"] = page_tables
    return page_tables


def finalize_tables(doc: Document) -> None:
    """Merge cross-page continuations and publish the table list on the doc."""
    all_tables: list[Table] = []
    for page in doc.pages:
        page_tables = page.meta.get("_tables") or []
        _fold_into_flow(page, page_tables)
        all_tables.extend(page_tables)
    _merge_cross_page(all_tables)
    doc.tables = [t.to_json() for t in all_tables]
    doc.meta["table_count"] = len(all_tables)


def _fold_into_flow(page: Page, tables: list[Table]) -> None:
    if not tables:
        return
    for t in tables:
        hit_idx = None
        keep: list[Block] = []
        for b in page.blocks:
            inside = [ln for ln in b.lines if t.bbox.contains_point(ln.rect.cx, ln.rect.cy)]
            mostly = len(inside) >= max(1, len(b.lines) * 0.5) and b.kind != "table"
            if mostly:
                if hit_idx is None:
                    hit_idx = len(keep)
                continue
            keep.append(b)
        if hit_idx is None:
            hit_idx = len(keep)
            for k, b in enumerate(keep):
                if b.rect.y0 > t.bbox.y0 and b.rect.overlap_x(t.bbox) > 0.25 * min(
                        max(b.rect.w, 1.0), max(t.bbox.w, 1.0)):
                    hit_idx = k
                    break
        col = -1
        for band in page.columns:
            if band["x0"] <= t.bbox.cx <= band["x1"]:
                col = band["index"]
                break
        keep.insert(hit_idx, t.to_block(order=0, column=col))
        page.blocks = keep


def _merge_cross_page(tables: list[Table]) -> None:
    """Join a table that continues on the following page with its first part."""
    tables.sort(key=lambda t: (t.page, t.bbox.y0))
    for a, b in zip(tables, tables[1:]):
        if b.page != a.page + 1:
            continue
        if a.n_cols != b.n_cols:
            continue
        if abs(a.bbox.x0 - b.bbox.x0) > 8 or abs(a.bbox.x1 - b.bbox.x1) > 8:
            continue
        if b.bbox.y0 > 260:          # continuation must start near the page top
            continue
        first_row = " ".join(b.grid()[0])[:60]
        top_row_a = " ".join(a.grid()[0])[:60]
        last_header = " ".join(a.grid()[min(a.header_rows, a.n_rows - 1)])[:60]
        same_header = _similar(first_row, top_row_a) or _similar(first_row, last_header)
        b_has_caption = bool(CAPTION_LABEL.match(b.caption or ""))
        if not (same_header or b_has_caption):
            continue
        drop = b.header_rows if same_header else 0
        data = [c for c in b.cells if c.r >= drop]
        for cell in data:
            cell.r = a.n_rows + (cell.r - drop)
        a.cells.extend(data)
        a.n_rows += b.n_rows - drop
        a.bbox = Rect(min(a.bbox.x0, b.bbox.x0), a.bbox.y0, max(a.bbox.x1, b.bbox.x1), b.bbox.y1)
        a.pages = sorted(set((a.pages or [a.page]) + [b.page]))
        a.notes.append(f"continued on page {b.page}")
        a.confidence = max(0.5, a.confidence - 0.05)
        b.n_rows = 0
        b.cells = []
        b.notes.append(f"merged into {a.table_id}")
    tables[:] = [t for t in tables if t.n_rows > 0]


def _similar(a: str, b: str) -> bool:
    a, b = a.lower().strip(), b.lower().strip()
    if not a or not b:
        return False
    sa, sb = set(a.split()), set(b.split())
    if not sa or not sb:
        return False
    return len(sa & sb) / max(1, len(sa | sb)) >= 0.5


DETECTION_ORDER = ("ruled", "whitespace")
