"""Build the sample corpus and its gold reading order.

The corpus is deliberately small but covers the failure modes the skill claims
to handle: two columns with a spanning title, a ruled table between columns,
running heads, footnotes, CJK text with a ToUnicode CMap, a page with no text
layer at all, and an encrypted file.

Run: python3 tools/make_corpus.py samples/
"""

from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from pdfwriter import PDFWriter, Page  # noqa: E402


def single_column() -> tuple[PDFWriter, list[str]]:
    w = PDFWriter()
    gold: list[str] = []
    body = [
        ("1 Introduction", 15, True),
        ("This paper studies how a document parser keeps", 10, False),
        ("page-anchored evidence while restoring the reading", 10, False),
        ("order of a multi-column page. The method", 10, False),
        ("separates glyph geometry from typographic intent.", 10, False),
    ]
    for page_no in (1, 2):
        p = Page()
        w.add_page(p)
        p.text(60, 40, "Journal of Parsing 12 (2024) 1-9", 8)
        y = 90.0
        if page_no == 1:
            for text, size, bold in body:
                p.text(60, y, text, size)
                if size == 15:
                    gold.append(text)
                else:
                    gold.append(text)
                y += 20
        else:
            for line in [
                ("2 Method", 15),
                ("The parser rebuilds columns from aligned glyph", 10),
                ("edges rather than whitespace alone, which keeps", 10),
                ("ragged text inside a single column.", 10),
            ]:
                p.text(60, y, line[0], line[1])
                gold.append(line[0])
                y += 20
        p.text(290, 800, str(page_no), 9)
    w.write(os.path.join(OUT, "sample_single_column.pdf"))
    return w, gold


def two_column() -> list[str]:
    w = PDFWriter()
    p = Page()
    w.add_page(p)
    gold: list[str] = []

    p.text(150, 60, "Reading Order in Two-Column Articles", 16)
    gold.append("Reading Order in Two-Column Articles")
    p.text(180, 80, "A. Author, B. Author", 10)
    gold.append("A. Author, B. Author")
    p.text(60, 40, "Preprint submitted to Elsevier", 7)

    left = [
        ("Interleaving is the commonest failure a", 10),
        ("parser shows on a two-column page: read", 10),
        ("in y order it alternates between columns", 10),
        ("and produces sentences the paper never", 10),
        ("contained. The fix is to cut the page at", 10),
        ("full-width elements and read each zone", 10),
        ("column by column, from left to right.", 10),
    ]
    y = 110.0
    for text, size in left:
        p.text(60, y, text, size)
        gold.append(text)
        y += 13
    p.text(60, 200, "Table 1: Measured latency of three parsers", 8)
    gold.append("Table 1: Measured latency of three parsers")

    # ruled table inside the left column
    xs = [60, 160, 230, 290]
    ys = [210, 226, 242, 258, 274]
    for yy in ys:
        p.hline(xs[0], xs[-1], yy)
    for xx in xs:
        p.vline(xx, ys[0], ys[-1])
    cells = [["Parser", "Time", "Order"], ["flat", "12.1", "no"], ["zone", "3.4", "yes"],
             ["hybrid", "2.9", "yes"]]
    for r, row in enumerate(cells):
        for c, val in enumerate(row):
            p.text(xs[c] + 3, ys[r] + 11, val, 8)
            gold.append(val)

    y = 320.0
    p.text(60, y, "A second paragraph in the left column", 10)
    gold.append("A second paragraph in the left column")
    y += 13
    p.text(60, y, "resumes after the table and runs on.", 10)
    gold.append("resumes after the table and runs on.")

    right = [
        ("On the right-hand side the text starts", 10),
        ("again at the top of the column and must", 10),
        ("not be interleaved with the left column.", 10),
        ("Measuring reading order needs a gold", 10),
        ("sequence, which is why this corpus ships", 10),
        ("one for every sample it contains.", 10),
    ]
    y = 110.0
    for text, size in right:
        p.text(320, y, text, size)
        gold.append(text)
        y += 13

    p.text(60, 760, "1 Footnote: funding was provided by the parsing fund.", 7)
    gold.append("1 Footnote: funding was provided by the parsing fund.")
    p.text(290, 800, "1", 9)
    w.write(os.path.join(OUT, "sample_two_column.pdf"))
    return gold


def cjk() -> list[str]:
    w = PDFWriter()
    p = Page()
    w.add_page(p)
    lines = ["文献文档解析方法研究", "本文提出了一种双栏阅读顺序恢复方法。",
             "该方法以字形几何为依据，而非依赖空白间隙。"]
    y = 100.0
    for i, line in enumerate(lines):
        w.add_cid_text(p, 80, y, line, 14 if i == 0 else 11)
        y += 26
    w.write(os.path.join(OUT, "sample_cjk.pdf"))
    return lines


def structure() -> tuple[list[str], list[str], int, int]:
    """Numbers, headings, a display equation and a reference list on one page."""
    w = PDFWriter()
    p = Page()
    w.add_page(p)
    gold: list[str] = []

    def line(x, y, text, size=10):
        p.text(x, y, text, size)
        gold.append(text)

    line(120, 60, "Structure and Numbers in a Paper", 15)
    line(150, 78, "C. Author, D. Author", 10)
    line(60, 108, "Abstract", 10)
    line(60, 122, "We test whether a parser can recover headings, equations and", 9)
    line(60, 134, "references without losing their numbering or their page.", 9)
    line(60, 152, "Keywords: parsing, layout, evaluation", 9)
    line(60, 180, "1 Introduction", 12)
    line(60, 196, "Papers carry structure in their typography: a heading is larger,", 10)
    line(60, 209, "an equation is isolated, a reference is numbered. Recovering that", 10)
    line(60, 222, "structure is what separates reading from dumping characters.", 10)
    line(60, 250, "1.1 Scope", 11)
    line(60, 266, "We limit the study to born-digital two-column and single-column", 10)
    line(60, 279, "articles published between 2015 and 2024.", 10)
    line(150, 320, "R = P / (1 + k T)", 11)
    p.text(470, 320, "(1)", 10)
    gold.append("(1)")
    line(60, 370, "2 Method", 12)
    line(60, 386, "Each page is segmented into columns, then into zones at full-width", 10)
    line(60, 399, "elements, and each zone is read column by column.", 10)
    line(60, 600, "References", 11)
    line(60, 616, "[1] Author A. Reading order in two-column articles. J. Parsing, 2020.", 9)
    line(60, 629, "[2] Author B. Table structure recovery. Proc. DocEng, 2021.", 9)

    w.write(os.path.join(OUT, "sample_structure.pdf"))
    headings = ["1 Introduction", "1.1 Scope", "2 Method"]
    return gold, headings, 1, 2


def no_text_layer() -> None:
    """A page whose only content is an image: the OCR trigger case."""
    w = PDFWriter()
    p = Page()
    w.add_page(p)
    p.ops.append("q 500 0 0 700 47 70 cm /Im1 Do Q")
    w.write(os.path.join(OUT, "sample_no_text_layer.pdf"))


def encrypted() -> None:
    w = PDFWriter()
    p = Page()
    w.add_page(p)
    p.text(72, 100, "This file is encrypted and must not be half parsed.", 11)
    w.encrypt = True
    w.write(os.path.join(OUT, "sample_encrypted.pdf"))


def main() -> None:
    global OUT
    OUT = sys.argv[1] if len(sys.argv) > 1 else "samples"
    os.makedirs(OUT, exist_ok=True)
    _, g1 = single_column()
    g2 = two_column()
    g3 = cjk()
    g4, heads4, eq4, refs4 = structure()
    no_text_layer()
    encrypted()
    gold = {
        "sample_single_column.pdf": {
            "reading_order": g1, "columns": 1,
            "headings": ["1 Introduction", "2 Method"],
        },
        "sample_two_column.pdf": {
            "reading_order": g2, "columns": 2,
            "headings": [],
            "tables": [[["Parser", "Time", "Order"], ["flat", "12.1", "no"],
                        ["zone", "3.4", "yes"], ["hybrid", "2.9", "yes"]]],
        },
        "sample_cjk.pdf": {"reading_order": g3, "columns": 1, "headings": []},
        "sample_structure.pdf": {"reading_order": g4, "columns": 1, "headings": heads4,
                                 "formulas": eq4, "references": refs4},
    }
    with open(os.path.join(OUT, "gold.json"), "w", encoding="utf-8") as fh:
        json.dump(gold, fh, ensure_ascii=False, indent=2)
    print("wrote corpus to", OUT)


if __name__ == "__main__":
    main()
