"""Synthetic page builders for tests.

Real PDFs are the ground truth, but geometry bugs in the reading-order engine
are much cheaper to find on pages whose *intended* order is known by
construction. These builders let the test suite assert order directly.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from litparse.model import Document, Graphic, Page, Rect, Word  # noqa: E402


def make_line(x: float, y: float, text: str, size: float = 10.0, bold: bool = False,
              char_w: float = 0.5, page: int = 1, seq_start: int = 0) -> list[Word]:
    """Lay a string out as words starting at (x, y) on the baseline."""
    words: list[Word] = []
    cx = x
    seq = seq_start
    for token in text.split(" "):
        if not token:
            cx += size * char_w
            continue
        w = size * char_w * len(token)
        words.append(Word(token, Rect(cx, y - size * 0.78, cx + w, y + size * 0.22), size=size,
                          bold=bold, page=page, seq=seq, baseline=y))
        cx += w + size * 0.28
        seq += 1
    return words


def make_page(number: int, width: float = 595, height: float = 842,
              blocks: list[tuple] = (), rotation: int = 0) -> Page:
    """blocks: list of (x, y, text, size, bold) tuples."""
    page = Page(number=number, width=width, height=height, rotation=rotation,
                method="synthetic")
    seq = 0
    for spec in blocks:
        x, y, text, size = spec[0], spec[1], spec[2], spec[3]
        bold = spec[4] if len(spec) > 4 else False
        words = make_line(x, y, text, size=size, bold=bold, page=number, seq_start=seq)
        seq += len(words) + 1
        page.words.extend(words)
    return page


def two_column_page(number: int = 1) -> Page:
    """Left column lines L1..L5, right column R1..R5, at identical heights."""
    blocks = []
    y = 120.0
    for i in range(5):
        blocks.append((60.0, y, f"LEFT{i + 1} " + "alpha beta gamma delta epsilon zeta eta theta",
                       10.0))
        blocks.append((320.0, y, f"RIGHT{i + 1} " + "omega sigma tau upsilon phi chi psi omicron",
                       10.0))
        y += 13.0
    return make_page(number, blocks=blocks)


def spanning_title_page(number: int = 1) -> Page:
    blocks = [
        (60.0, 90.0, "A Very Long Spanning Title Across Both Columns", 17.0, True),
        (60.0, 110.0, "Author One, Author Two, Author Three", 11.0),
        (60.0, 140.0, "LEFT1 first line of left column here", 10.0),
        (60.0, 153.0, "LEFT2 second line of the left column", 10.0),
        (60.0, 166.0, "LEFT3 third line of the left column", 10.0),
        (320.0, 140.0, "RIGHT1 first line of right column", 10.0),
        (320.0, 153.0, "RIGHT2 second line of the right column", 10.0),
        (320.0, 166.0, "RIGHT3 third line of the right column", 10.0),
    ]
    return make_page(number, blocks=blocks)


def mid_page_spanner(number: int = 1) -> Page:
    """Two-column text, a full-width figure caption in the middle, more text."""
    blocks = [
        (60.0, 100.0, "A1 upper left text line one of body", 10.0),
        (60.0, 113.0, "A2 upper left text line two of body", 10.0),
        (320.0, 100.0, "B1 upper right text line one of body", 10.0),
        (320.0, 113.0, "B2 upper right text line two of body", 10.0),
        (60.0, 300.0, "Figure 2: A wide caption that spans across the whole page width of both columns", 9.0),
        (60.0, 330.0, "C1 lower left text line one of body", 10.0),
        (320.0, 330.0, "D1 lower right text line one of body", 10.0),
    ]
    return make_page(number, blocks=blocks)


def three_page_with_running_heads() -> Document:
    doc = Document(path="synthetic.pdf")
    for i in range(1, 4):
        page = make_page(i, blocks=[
            (60.0, 40.0, "Journal of Synthetic Results 12(3) 2024", 8.0),
            (60.0, 120.0, f"Body paragraph on page {i} telling the reader something", 10.0),
            (60.0, 133.0, "and continuing the sentence across the following line", 10.0),
            (60.0, 800.0, str(i), 9.0),
        ])
        doc.pages.append(page)
    return doc


def superscript_page() -> Page:
    page = make_page(1, blocks=[(60.0, 120.0, "Einstein showed that E mc2 in 1905", 10.0)])
    # carve a superscript token out of the text and lift its baseline
    sup = Word("2", Rect(0, 0, 0, 0), size=7.0, page=1, seq=99, baseline=0)
    page.words.append(sup)
    base = [w for w in page.words if w.text == "mc2"]
    if base:
        b = base[0]
        page.words.remove(b)
        page.words.append(Word("mc", Rect(b.rect.x0, b.rect.y0, b.rect.x0 + 10, b.rect.y1),
                               size=10.0, page=1, seq=b.seq, baseline=b.baseline))
        sup.rect = Rect(b.rect.x0 + 10, b.rect.y0 - 4, b.rect.x0 + 14, b.rect.y1 - 4)
        sup.baseline = b.baseline - 4
    return page


def add_h(page: Page, x0: float, x1: float, y: float, width: float = 0.6) -> None:
    page.graphics.append(Graphic(kind="h", rect=Rect(x0, y - 0.3, x1, y + 0.3), page=page.number,
                                 width=width))


def add_v(page: Page, x: float, y0: float, y1: float, width: float = 0.6) -> None:
    page.graphics.append(Graphic(kind="v", rect=Rect(x - 0.3, y0, x + 0.3, y1), page=page.number,
                                 width=width))


def cell_text(page: Page, x: float, y: float, text: str, size: float = 8.5, bold: bool = False) -> None:
    page.words.extend(make_line(x + 2, y, text, size=size, bold=bold, page=page.number,
                                seq_start=len(page.words)))


def ruled_table_page(number: int = 1) -> Page:
    """3x3 ruled table, header row plus a cell merged across columns 2-3."""
    page = make_page(number, blocks=[(60.0, 80.0, "Table 1: Measured parameters of the sample", 9.0)])
    xs = [60.0, 180.0, 290.0, 400.0]
    ys = [100.0, 130.0, 160.0, 190.0]
    for y in ys:
        add_h(page, xs[0], xs[-1], y)
    for x in xs:
        add_v(page, x, ys[0], ys[-1])
    # remove the rule between column 1 and 2 on the middle row -> merged cell
    page.graphics = [g for g in page.graphics
                     if not (g.kind == "v" and abs(g.rect.x0 - xs[1]) < 2 and g.rect.y0 < 135 and g.rect.y1 > 155)]
    for y in ys[:-1]:
        add_v(page, xs[1], y, y + 30)
    page.graphics = [g for g in page.graphics
                     if not (g.kind == "v" and abs(g.rect.x0 - xs[1]) < 2 and 128 < g.rect.y0 < 132)]
    page.graphics.append(Graphic(kind="v", rect=Rect(xs[1] - 0.3, ys[0], xs[1] + 0.3, ys[1]), page=number))
    page.graphics.append(Graphic(kind="v", rect=Rect(xs[1] - 0.3, ys[2], xs[1] + 0.3, ys[3]), page=number))
    cell_text(page, xs[0], 118, "Sample", bold=True)
    cell_text(page, xs[1], 118, "Value", bold=True)
    cell_text(page, xs[2], 118, "Units", bold=True)
    cell_text(page, xs[0], 148, "merged across two columns", size=7.0)
    cell_text(page, xs[0], 178, "Beta", bold=False)
    cell_text(page, xs[1], 178, "12.5")
    cell_text(page, xs[2], 178, "mm")
    return page


def whitespace_table_page(number: int = 1) -> Page:
    page = make_page(number, blocks=[])
    cell_text(page, 60.0, 110.0, "Sample", bold=True)
    cell_text(page, 200.0, 110.0, "Value", bold=True)
    cell_text(page, 320.0, 110.0, "Units", bold=True)
    rows = [("Alpha", "3.2", "mm"), ("Beta", "12.5", "mm"), ("Gamma", "0.8", "mm"),
            ("Delta", "44.0", "mm")]
    for i, (a, b, c) in enumerate(rows):
        y = 125.0 + 14 * i
        cell_text(page, 60.0, y, a)
        cell_text(page, 200.0, y, b)
        cell_text(page, 320.0, y, c)
    return page


def prose_page(number: int = 1) -> Page:
    body = [
        "This paragraph is ordinary running text with no tabular structure at all",
        "and it continues on the next line in the usual way for a journal article",
        "with justified margins that line up only on the left and right extremes",
        "of the text measure so that no column starts can be clustered at all",
    ]
    return make_page(number, blocks=[(60.0, 110.0 + 13 * i, t, 10.0) for i, t in enumerate(body)])
