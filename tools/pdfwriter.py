"""Generate small, hand-written PDFs for tests and for the public sample corpus.

Writing the PDFs by hand keeps the fixtures honest: every glyph position is
known because we placed it, so a parser bug shows up as a wrong reading order
rather than as an ambiguous "looks plausible" output. No third-party writer is
involved, which also means the corpus can be regenerated anywhere.
"""

from __future__ import annotations

import os
import zlib


def _esc(text: str) -> str:
    out = []
    for ch in text:
        o = ord(ch)
        if ch in "()\\":
            out.append("\\" + ch)
        elif 32 <= o < 127:
            out.append(ch)
        elif o < 256:
            out.append("\\%03o" % o)
        else:
            out.append("?")
    return "".join(out)


class Page:
    def __init__(self, width: float = 595, height: float = 842):
        self.width, self.height = width, height
        self.ops: list[str] = []

    def text(self, x: float, y_top: float, s: str, size: float = 10, font: str = "F1") -> None:
        """Place a baseline at y_top measured from the top of the page."""
        y = self.height - y_top
        self.ops.append(f"BT /{font} {size} Tf 1 0 0 1 {x:.2f} {y:.2f} Tm ({_esc(s)}) Tj ET")

    def text_hex(self, x: float, y_top: float, hexstr: str, size: float = 10, font: str = "F2") -> None:
        y = self.height - y_top
        self.ops.append(f"BT /{font} {size} Tf 1 0 0 1 {x:.2f} {y:.2f} Tm <{hexstr}> Tj ET")

    def hline(self, x0: float, x1: float, y_top: float, lw: float = 0.7) -> None:
        y = self.height - y_top
        self.ops.append(f"{lw:.2f} w {x0:.2f} {y:.2f} m {x1:.2f} {y:.2f} l S")

    def vline(self, x: float, y0_top: float, y1_top: float, lw: float = 0.7) -> None:
        ya, yb = self.height - y0_top, self.height - y1_top
        self.ops.append(f"{lw:.2f} w {x:.2f} {ya:.2f} m {x:.2f} {yb:.2f} l S")

    def content(self) -> bytes:
        return "\n".join(self.ops).encode("latin-1")


class PDFWriter:
    def __init__(self) -> None:
        self.pages: list[Page] = []
        self.encrypt = False
        self._cmap: dict[int, str] = {}

    # -- text helpers -------------------------------------------------------
    def add_page(self, page: Page) -> Page:
        self.pages.append(page)
        return page

    def add_cid_text(self, page: Page, x: float, y: float, text: str, size: float = 10) -> None:
        """Write text through the Identity-H font, with a matching ToUnicode CMap."""
        codes, mapping = [], []
        base = 0x1000 + len(self._cmap)
        for i, ch in enumerate(text):
            code = base + i
            codes.append(code)
            mapping.append((code, ch))
        page.text_hex(x, y, "".join(f"{c:04X}" for c in codes), size=size)
        for code, ch in mapping:
            self._cmap[code] = ch

    # -- assembly -----------------------------------------------------------
    def _numbers(self) -> dict[str, int]:
        n = len(self.pages)
        return {"catalog": 1, "pages": 2, "first_page": 3,
                "F1": 3 + 2 * n, "F2": 4 + 2 * n,
                "cmap": 5 + 2 * n, "encrypt": 6 + 2 * n}

    def _objects(self) -> dict[int, bytes]:
        nums = self._numbers()
        objs: dict[int, bytes] = {}
        kids = " ".join(f"{nums['first_page'] + 2 * i} 0 R" for i in range(len(self.pages)))
        objs[nums["catalog"]] = b"<< /Type /Catalog /Pages 2 0 R >>"
        objs[nums["pages"]] = f"<< /Type /Pages /Kids [{kids}] /Count {len(self.pages)} >>".encode()
        for i, page in enumerate(self.pages):
            page_num = nums["first_page"] + 2 * i
            content_num = page_num + 1
            objs[page_num] = (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page.width:.0f} {page.height:.0f}] "
                f"/Resources << /Font << /F1 {nums['F1']} 0 R /F2 {nums['F2']} 0 R >> >> "
                f"/Contents {content_num} 0 R >>").encode()
            data = zlib.compress(page.content())
            objs[content_num] = (b"<< /Length " + str(len(data)).encode()
                                 + b" /Filter /FlateDecode >>\nstream\n" + data + b"\nendstream")
        objs[nums["F1"]] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
        objs[nums["F2"]] = (
            b"<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light /Encoding /Identity-H "
            b"/DescendantFonts [<< /Type /Font /Subtype /CIDFontType2 /BaseFont /STSong-Light "
            b"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> /DW 1000 >>] "
            + f"/ToUnicode {nums['cmap']} 0 R >>".encode())
        if self._cmap:
            entries = "\n".join(
                f"<{c:04X}> <{''.join('%04X' % ord(x) for x in t)}>"
                for c, t in sorted(self._cmap.items()))
            cmap = ("/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
                    "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
                    "/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
                    "1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
                    f"{len(self._cmap)} beginbfchar\n{entries}\nendbfchar\n"
                    "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend")
            objs[nums["cmap"]] = (b"<< /Length " + str(len(cmap)).encode() + b" >>\nstream\n"
                                  + cmap.encode() + b"\nendstream")
        if self.encrypt:
            objs[nums["encrypt"]] = b"<< /Filter /Standard /V 1 /R 2 /O <00> /U <00> /P -1 >>"
        return objs

    def to_bytes(self) -> bytes:
        objs = self._objects()
        out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
        highest = max(objs)
        offsets = [0] * (highest + 1)
        for num in sorted(objs):
            offsets[num] = len(out)
            out += f"{num} 0 obj\n".encode() + objs[num] + b"\nendobj\n"
        xref_pos = len(out)
        out += f"xref\n0 {highest + 1}\n".encode()
        out += b"0000000000 65535 f \n"
        for num in range(1, highest + 1):
            off = offsets[num]
            out += (f"{off:010d} 00000 n \n" if off else "0000000000 65535 f \n").encode()
        trailer = f"<< /Size {highest + 1} /Root 1 0 R "
        if self.encrypt:
            trailer += f"/Encrypt {self._numbers()['encrypt']} 0 R "
        trailer += ">>"
        out += f"trailer\n{trailer}\nstartxref\n{xref_pos}\n%%EOF\n".encode()
        return bytes(out)

    def write(self, path: str) -> str:
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(self.to_bytes())
        return path
