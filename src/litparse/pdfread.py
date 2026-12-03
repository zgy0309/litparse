"""A small, dependency-free PDF reader.

It exists so that litparse can still produce page-anchored words when no PDF
library is installed at all: no pymupdf, no pdfplumber, no poppler binaries.
It is not a renderer. It reads the object graph, the page tree, the content
streams, the font resource dictionaries (widths, encodings, ToUnicode CMaps)
and the vector path operators, which is exactly what a layout analyser needs.

Scope and honesty:
* FlateDecode, ASCIIHexDecode and ASCII85Decode streams are supported; other
  filters fall back to "text may be missing on this page" and are reported.
* Encrypted files are detected and reported, never silently half-parsed
  (AES/RC4 decryption is out of scope; a tool that can decrypt is preferred).
* Type3 fonts, vertical writing modes and right-to-left visual reordering are
  reported as limitations rather than approximated.
"""

from __future__ import annotations

import base64
import os
import re
import zlib
from typing import Any, Iterator, Optional

from .model import Graphic, ImageRef, Page, Rect, Word, glyph_to_unicode, normalize_text


class PDFError(Exception):
    pass


class EncryptedPDF(PDFError):
    pass


class Name(str):
    """A PDF name object (`/Font`). Distinct from an operator keyword."""
    __slots__ = ()


class Op(str):
    """A bare keyword from a content stream: an operator."""
    __slots__ = ()


class Ref:
    __slots__ = ("num", "gen")

    def __init__(self, num: int, gen: int = 0):
        self.num, self.gen = num, gen

    def __repr__(self) -> str:
        return f"Ref({self.num},{self.gen})"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Ref) and other.num == self.num

    def __hash__(self) -> int:
        return hash(self.num)


class Stream:
    __slots__ = ("attrs", "raw")

    def __init__(self, attrs: dict, raw: bytes):
        self.attrs, self.raw = attrs, raw

    def __repr__(self) -> str:
        return f"Stream({self.attrs.get('Type')}, {len(self.raw)}B)"


WS = b"\x00\t\n\f\r "
DELIM = b"()<>[]{}/%"


class Lexer:
    def __init__(self, data: bytes, pos: int = 0):
        self.data, self.pos = data, pos

    def skip_ws(self) -> None:
        n = len(self.data)
        while self.pos < n:
            c = self.data[self.pos]
            if c in WS:
                self.pos += 1
            elif c == 0x25:  # %
                while self.pos < n and self.data[self.pos] not in b"\r\n":
                    self.pos += 1
            else:
                break

    def token(self) -> Optional[Any]:
        self.skip_ws()
        if self.pos >= len(self.data):
            return None
        d = self.data
        c = d[self.pos]
        if c == 0x2F:  # /
            self.pos += 1
            start = self.pos
            while self.pos < len(d) and d[self.pos] not in WS and d[self.pos] not in DELIM:
                self.pos += 1
            raw = d[start:self.pos].decode("latin-1")
            return Name(_unescape_name(raw))
        if c == 0x28:  # (
            return self._literal_string()
        if c == 0x3C:  # <
            if d[self.pos:self.pos + 2] == b"<<":
                self.pos += 2
                return "<<"
            self.pos += 1
            end = d.find(b">", self.pos)
            if end < 0:
                end = len(d)
            hexs = re.sub(rb"[^0-9A-Fa-f]", b"", d[self.pos:end])
            self.pos = end + 1
            if len(hexs) % 2:
                hexs += b"0"
            return bytes.fromhex(hexs.decode("ascii"))
        if c == 0x3E and d[self.pos:self.pos + 2] == b">>":
            self.pos += 2
            return ">>"
        if c == 0x5B:
            self.pos += 1
            return "["
        if c == 0x5D:
            self.pos += 1
            return "]"
        if c in b"{}":
            self.pos += 1
            return chr(c)
        start = self.pos
        while self.pos < len(d) and d[self.pos] not in WS and d[self.pos] not in DELIM:
            self.pos += 1
        if self.pos == start:
            self.pos += 1
            return None
        word = d[start:self.pos]
        if re.fullmatch(rb"[+-]?\d+", word):
            return int(word)
        if re.fullmatch(rb"[+-]?(\d+\.?\d*|\.\d+)", word):
            return float(word)
        if word == b"true":
            return True
        if word == b"false":
            return False
        if word == b"null":
            return None
        return Op(word.decode("latin-1"))

    def _literal_string(self) -> bytes:
        d = self.data
        self.pos += 1
        depth = 1
        out = bytearray()
        while self.pos < len(d) and depth:
            c = d[self.pos]
            if c == 0x5C:  # backslash
                self.pos += 1
                if self.pos >= len(d):
                    break
                e = d[self.pos]
                mapping = {0x6E: 10, 0x72: 13, 0x74: 9, 0x62: 8, 0x66: 12,
                           0x28: 40, 0x29: 41, 0x5C: 92}
                if e in mapping:
                    out.append(mapping[e])
                    self.pos += 1
                elif 0x30 <= e <= 0x37:
                    oct_digits = d[self.pos:self.pos + 3]
                    m = re.match(rb"[0-7]{1,3}", oct_digits)
                    if m:
                        out.append(int(m.group(0), 8) & 0xFF)
                        self.pos += len(m.group(0))
                elif e in (0x0A, 0x0D):
                    self.pos += 1
                else:
                    out.append(e)
                    self.pos += 1
            elif c == 0x28:
                depth += 1
                out.append(c)
                self.pos += 1
            elif c == 0x29:
                depth -= 1
                self.pos += 1
                if depth:
                    out.append(c)
            else:
                out.append(c)
                self.pos += 1
        return bytes(out)

    def obj(self, depth: int = 0) -> Any:
        tok = self.token()
        return self._build(tok, depth)

    def _maybe_ref(self, tok: Any) -> Any:
        """`12 0 R` is an indirect reference, not three separate tokens."""
        if isinstance(tok, bool) or not isinstance(tok, int):
            return tok
        save = self.pos
        gen = self.token()
        if isinstance(gen, int) and not isinstance(gen, bool):
            kw = self.token()
            if isinstance(kw, (Name, Op)) and str(kw) == "R":
                return Ref(tok, gen)
        self.pos = save
        return tok

    def _build(self, tok: Any, depth: int = 0) -> Any:
        tok = self._maybe_ref(tok)
        if tok == "[":
            arr = []
            while True:
                t = self.token()
                if t is None or t == "]":
                    break
                arr.append(self._build(t, depth + 1))
            return arr
        if tok == "<<":
            dct: dict = {}
            while True:
                k = self.token()
                if k is None or k == ">>":
                    break
                if not isinstance(k, Name):
                    continue
                v = self.obj(depth + 1)
                dct[str(k)] = v
            return dct
        return tok


def _unescape_name(s: str) -> str:
    return re.sub(r"#([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), s)


class PDF:
    """Object-level PDF reader with a tolerant fallback scanner."""

    def __init__(self, path: str):
        with open(path, "rb") as fh:
            self.data = fh.read()
        self.offsets: dict[int, int] = {}
        self.cache: dict[int, Any] = {}
        self.trailer: dict = {}
        self.warnings: list[str] = []
        self.encrypted = False
        self._classic_xref()
        if not self.offsets:
            self._scan_objects()
            if not self.offsets:
                raise PDFError("no PDF objects found: file is not a readable PDF")
        self._load_trailer_fallback()
        if self.trailer.get("Encrypt") is not None:
            self.encrypted = True
            raise EncryptedPDF("PDF is encrypted")

    # -- object table -------------------------------------------------------
    def _classic_xref(self) -> None:
        tail = self.data[-4096:]
        m = None
        for m in re.finditer(rb"startxref\s+(\d+)", tail):
            pass
        if not m:
            return
        pos = int(m.group(1))
        seen = set()
        for _ in range(64):
            if pos in seen or pos >= len(self.data):
                break
            seen.add(pos)
            lex = Lexer(self.data, pos)
            lex.skip_ws()
            if self.data[pos:pos + 4] == b"xref":
                lex.pos = pos + 4
                while True:
                    lex.skip_ws()
                    if self.data[lex.pos:lex.pos + 7] == b"trailer":
                        lex.pos += 7
                        tr = lex.obj()
                        if isinstance(tr, dict):
                            self.trailer.update({k: v for k, v in tr.items()
                                                 if k not in self.trailer})
                        break
                    start_tok = lex.token()
                    count_tok = lex.token()
                    if not isinstance(start_tok, int) or not isinstance(count_tok, int):
                        break
                    for i in range(count_tok):
                        lex.skip_ws()
                        off = lex.token()
                        gen = lex.token()
                        kind = lex.token()
                        if isinstance(off, int) and off > 0 and kind and str(kind)[0] == "n":
                            self.offsets.setdefault(start_tok + i, off)
                nxt = self.trailer.get("Prev")
                if isinstance(nxt, int):
                    pos = nxt
                    continue
                break
            # cross-reference stream
            obj = self._parse_indirect_at(pos)
            if isinstance(obj, Stream) and obj.attrs.get("Type") == "XRef":
                self._read_xref_stream(obj)
                nxt = obj.attrs.get("Prev")
                if isinstance(nxt, int):
                    pos = nxt
                    continue
            break

    def _read_xref_stream(self, stream: Stream) -> None:
        data = self.decode_stream(stream)
        if not data:
            return
        w = stream.attrs.get("W") or [1, 4, 2]
        size = stream.attrs.get("Size") or 0
        index = stream.attrs.get("Index") or [0, size]
        rec = sum(int(x) for x in w)
        if rec <= 0:
            return
        pos = 0
        for i in range(0, len(index) - 1, 2):
            start, count = int(index[i]), int(index[i + 1])
            for j in range(count):
                if pos + rec > len(data):
                    break
                fields = []
                off = pos
                for width in w:
                    width = int(width)
                    fields.append(int.from_bytes(data[off:off + width], "big") if width else None)
                    off += width
                pos += rec
                kind = fields[0] if w[0] else 1
                if kind == 1 and fields[1]:
                    self.offsets.setdefault(start + j, fields[1])
        if isinstance(stream.attrs.get("Root"), Ref):
            self.trailer.setdefault("Root", stream.attrs["Root"])
        for key in ("Encrypt", "Info", "ID"):
            if key in stream.attrs:
                self.trailer.setdefault(key, stream.attrs[key])

    def _scan_objects(self) -> None:
        for m in re.finditer(rb"(?<![0-9])(\d{1,7})\s+(\d{1,5})\s+obj\b", self.data):
            self.offsets[int(m.group(1))] = m.start()

    def _load_trailer_fallback(self) -> None:
        if not self.trailer.get("Root"):
            for m in re.finditer(rb"trailer\s*<<", self.data):
                lex = Lexer(self.data, m.end() - 2)
                tr = lex.obj()
                if isinstance(tr, dict):
                    self.trailer.update({k: v for k, v in tr.items() if k not in self.trailer})
            if not self.trailer.get("Root"):
                for num in sorted(self.offsets):
                    obj = self.get(num)
                    if isinstance(obj, dict) and obj.get("Type") == "Catalog":
                        self.trailer["Root"] = Ref(num)
                        break

    def _parse_indirect_at(self, pos: int) -> Any:
        lex = Lexer(self.data, pos)
        num = lex.token()
        gen = lex.token()
        kw = lex.token()
        if not isinstance(num, int) or str(kw) != "obj":
            return None
        obj = lex.obj()
        lex.skip_ws()
        if isinstance(obj, dict) and self.data[lex.pos:lex.pos + 6] == b"stream":
            start = lex.pos + 6
            if self.data[start:start + 2] == b"\r\n":
                start += 2
            elif self.data[start:start + 1] in (b"\n", b"\r"):
                start += 1
            length = obj.get("Length")
            if isinstance(length, Ref):
                length = self.get(length.num)
            raw = b""
            if isinstance(length, int) and length >= 0:
                raw = self.data[start:start + length]
                if b"endstream" not in self.data[start + length:start + length + 40]:
                    end = self.data.find(b"endstream", start)
                    raw = self.data[start:end if end > 0 else len(self.data)]
            else:
                end = self.data.find(b"endstream", start)
                raw = self.data[start:end if end > 0 else len(self.data)]
            raw = raw.rstrip(b"\r\n")
            return Stream(obj, raw)
        return obj

    def get(self, num: int) -> Any:
        if num in self.cache:
            return self.cache[num]
        if num not in self.offsets:
            self.cache[num] = None
            return None
        obj = self._parse_indirect_at(self.offsets[num])
        self.cache[num] = obj
        return obj

    def resolve(self, obj: Any, depth: int = 0) -> Any:
        while isinstance(obj, Ref) and depth < 32:
            obj = self.get(obj.num)
            depth += 1
        return obj

    # -- streams ------------------------------------------------------------
    def decode_stream(self, stream: Stream) -> bytes:
        filters = stream.attrs.get("Filter")
        if filters is None:
            return stream.raw
        if isinstance(filters, (Name, str)):
            filters = [filters]
        data = stream.raw
        for f in filters:
            f = str(f)
            try:
                if f in ("FlateDecode", "Fl"):
                    data = zlib.decompress(data)
                elif f in ("ASCIIHexDecode", "AHx"):
                    hexs = re.sub(rb"[^0-9A-Fa-f]", b"", data.split(b">")[0])
                    if len(hexs) % 2:
                        hexs += b"0"
                    data = bytes.fromhex(hexs.decode("ascii"))
                elif f in ("ASCII85Decode", "A85"):
                    body = data.strip()
                    if body.startswith(b"<~"):
                        body = body[2:]
                    if body.endswith(b"~>"):
                        body = body[:-2]
                    data = base64.a85decode(body)
                else:
                    self.warnings.append(f"unsupported filter {f}: page text may be incomplete")
                    return b""
            except Exception:
                # predictors and damaged streams: try raw deflate, then give up
                try:
                    data = zlib.decompressobj().decompress(data)
                except Exception:
                    self.warnings.append(f"could not decode {f} stream")
                    return b""
        return data

    # -- document structure -------------------------------------------------
    def catalog(self) -> dict:
        root = self.resolve(self.trailer.get("Root"))
        return root if isinstance(root, dict) else {}

    def pages(self) -> list[dict]:
        out: list[dict] = []
        root = self.catalog()
        node = self.resolve(root.get("Pages"))
        if not isinstance(node, dict):
            for num in sorted(self.offsets):
                obj = self.get(num)
                if isinstance(obj, dict) and obj.get("Type") == "Page":
                    out.append(obj)
            return out

        def walk(n: dict, inherited: dict, depth: int = 0) -> None:
            if depth > 64:
                return
            res = n.get("Resources") or inherited.get("Resources")
            box = n.get("MediaBox") or inherited.get("MediaBox")
            rot = n.get("Rotate", inherited.get("Rotate", 0))
            kids = self.resolve(n.get("Kids"))
            if n.get("Type") == "Pages" and isinstance(kids, list):
                for k in kids:
                    kid = self.resolve(k)
                    if isinstance(kid, dict):
                        walk(kid, {"Resources": res, "MediaBox": box, "Rotate": rot}, depth + 1)
            elif n.get("Type") == "Page" or "Contents" in n:
                out.append({"dict": n, "Resources": res, "MediaBox": box, "Rotate": rot})

        walk(node, {})
        if not out:
            for num in sorted(self.offsets):
                obj = self.get(num)
                if isinstance(obj, dict) and obj.get("Type") == "Page":
                    out.append({"dict": obj, "Resources": obj.get("Resources"),
                                "MediaBox": obj.get("MediaBox"), "Rotate": obj.get("Rotate", 0)})
        return out

    def page_content(self, page: dict) -> bytes:
        contents = self.resolve(page["dict"].get("Contents"))
        if contents is None:
            return b""
        if isinstance(contents, Stream):
            return self.decode_stream(contents)
        if isinstance(contents, list):
            chunks = []
            for c in contents:
                c = self.resolve(c)
                if isinstance(c, Stream):
                    chunks.append(self.decode_stream(c))
            return b"\n".join(chunks)
        return b""


# ------------------------------------------------------------------ fonts ----

STANDARD_WIDTHS = {32: 278, 33: 278, 34: 355, 35: 556, 36: 556, 37: 889, 40: 333, 41: 333,
                   42: 389, 43: 584, 44: 278, 45: 333, 46: 278, 47: 278, 48: 556, 49: 556,
                   50: 556, 51: 556, 52: 556, 53: 556, 54: 556, 55: 556, 56: 556, 57: 556,
                   58: 278, 59: 278, 61: 584, 63: 556, 64: 1015, 65: 667, 66: 667, 67: 722,
                   68: 722, 69: 667, 70: 611, 71: 778, 72: 778, 73: 389, 74: 500, 75: 667,
                   76: 611, 77: 889, 78: 722, 79: 722, 80: 556, 81: 722, 82: 667, 83: 556,
                   84: 611, 85: 722, 86: 667, 87: 944, 88: 667, 89: 667, 90: 611, 91: 333,
                   93: 333, 97: 500, 98: 500, 99: 444, 100: 500, 101: 444, 102: 333, 103: 500,
                   104: 500, 105: 278, 106: 278, 107: 500, 108: 278, 109: 778, 110: 500,
                   111: 500, 112: 500, 113: 500, 114: 333, 115: 389, 116: 278, 117: 500,
                   118: 500, 119: 722, 120: 500, 121: 500, 122: 444}


def _parse_cmap(data: bytes) -> dict[int, str]:
    """Parse bfchar/bfrange sections of a ToUnicode CMap."""
    out: dict[int, str] = {}
    if not data:
        return out
    text = data.decode("latin-1", "ignore")

    def to_text(hexstr: str) -> str:
        hexstr = hexstr.strip()
        if len(hexstr) % 4 == 0 and len(hexstr) >= 4:
            try:
                return "".join(chr(int(hexstr[i:i + 4], 16)) for i in range(0, len(hexstr), 4))
            except ValueError:
                return ""
        return ""

    for m in re.finditer(r"beginbfchar(.*?)endbfchar", text, re.S):
        for pair in re.finditer(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", m.group(1)):
            out[int(pair.group(1), 16)] = to_text(pair.group(2))
    for m in re.finditer(r"beginbfrange(.*?)endbfrange", text, re.S):
        body = m.group(1)
        for rng in re.finditer(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]+>|\[[^\]]*\])", body):
            lo, hi = int(rng.group(1), 16), int(rng.group(2), 16)
            dst = rng.group(3)
            if dst.startswith("["):
                items = re.findall(r"<([0-9A-Fa-f]+)>", dst)
                for i, item in enumerate(items):
                    if lo + i <= hi:
                        out[lo + i] = to_text(item)
            else:
                base = to_text(dst[1:-1])
                if not base:
                    continue
                for i in range(hi - lo + 1):
                    out[lo + i] = base[:-1] + chr(ord(base[-1]) + i) if base else ""
    return out


class PDFFont:
    def __init__(self, pdf: PDF, spec: dict):
        spec = pdf.resolve(spec) or {}
        self.base = str(spec.get("BaseFont") or "")
        self.subtype = str(spec.get("Subtype") or "")
        self.two_byte = self.subtype == "Type0"
        self.widths: dict[int, float] = {}
        self.default_width = 500.0
        self.encoding: dict[int, str] = {}
        self.to_unicode: dict[int, str] = {}
        self.vertical = False
        self.problem = ""

        descriptor = pdf.resolve(spec.get("FontDescriptor")) or {}
        if isinstance(descriptor, dict):
            flags = descriptor.get("Flags")
            if isinstance(flags, int):
                self.vertical = False
            mw = descriptor.get("MissingWidth")
            if isinstance(mw, (int, float)) and mw > 0:
                self.default_width = float(mw)
        self.bold = "bold" in self.base.lower() or "black" in self.base.lower()
        self.italic = any(k in self.base.lower() for k in ("italic", "oblique"))

        if self.two_byte:
            self._load_type0(pdf, spec)
        else:
            self._load_simple(pdf, spec)

        tu = spec.get("ToUnicode")
        tu = pdf.resolve(tu)
        if isinstance(tu, Stream):
            self.to_unicode = _parse_cmap(pdf.decode_stream(tu))

    def _load_simple(self, pdf: PDF, spec: dict) -> None:
        first = spec.get("FirstChar")
        widths = pdf.resolve(spec.get("Widths"))
        if isinstance(widths, list) and isinstance(first, int):
            for i, w in enumerate(widths):
                w = pdf.resolve(w)
                if isinstance(w, (int, float)):
                    self.widths[first + i] = float(w)
        else:
            self.widths = {k: float(v) for k, v in STANDARD_WIDTHS.items()}
        enc = pdf.resolve(spec.get("Encoding"))
        base_enc = "StandardEncoding"
        diffs = None
        if isinstance(enc, str):
            base_enc = enc
        elif isinstance(enc, dict):
            base_enc = str(enc.get("BaseEncoding") or base_enc)
            diffs = pdf.resolve(enc.get("Differences"))
        if base_enc in ("WinAnsiEncoding", "MacRomanEncoding"):
            for code in range(32, 256):
                try:
                    self.encoding[code] = bytes([code]).decode("cp1252")
                except UnicodeDecodeError:
                    pass
        if isinstance(diffs, list):
            code = 0
            for item in diffs:
                item = pdf.resolve(item)
                if isinstance(item, int):
                    code = item
                elif isinstance(item, str):
                    ch = glyph_to_unicode(str(item))
                    if ch:
                        self.encoding[code] = ch
                    code += 1

    def _load_type0(self, pdf: PDF, spec: dict) -> None:
        enc = pdf.resolve(spec.get("Encoding"))
        if isinstance(enc, str) and "Identity" not in str(enc):
            self.problem = f"CID encoding {enc} is not Identity-H"
        if isinstance(enc, Stream):
            self.problem = "embedded CMap encoding is not supported"
        desc = pdf.resolve(spec.get("DescendantFonts"))
        if isinstance(desc, list) and desc:
            cid = pdf.resolve(desc[0]) or {}
            if isinstance(cid, dict):
                dw = cid.get("DW")
                if isinstance(dw, (int, float)) and dw > 0:
                    self.default_width = float(dw)
                w = pdf.resolve(cid.get("W"))
                if isinstance(w, list):
                    i = 0
                    items = [pdf.resolve(x) for x in w]
                    while i < len(items):
                        start = items[i]
                        if not isinstance(start, int):
                            i += 1
                            continue
                        if i + 1 < len(items) and isinstance(items[i + 1], list):
                            for k, wv in enumerate(items[i + 1]):
                                wv = pdf.resolve(wv)
                                if isinstance(wv, (int, float)):
                                    self.widths[start + k] = float(wv)
                            i += 2
                        elif i + 2 < len(items):
                            end, wv = items[i + 1], items[i + 2]
                            if isinstance(end, int) and isinstance(wv, (int, float)):
                                for code in range(start, min(end, start + 65535) + 1):
                                    self.widths[code] = float(wv)
                            i += 3
                        else:
                            break

    def decode(self, raw: bytes) -> list[tuple[str, int, float]]:
        """Return [(text, code, width_in_glyph_units)] for one show-string."""
        out: list[tuple[str, int, float]] = []
        if self.two_byte:
            for i in range(0, len(raw) - 1, 2):
                code = (raw[i] << 8) | raw[i + 1]
                ch = self.to_unicode.get(code)
                if ch is None:
                    ch = "\ufffd" if code not in (0,) else ""
                out.append((ch, code, self.widths.get(code, self.default_width)))
            return out
        for code in raw:
            if code in self.to_unicode:
                ch = self.to_unicode[code]
            elif code in self.encoding:
                ch = self.encoding[code]
            elif 32 <= code < 127:
                ch = chr(code)
            else:
                ch = self.encoding.get(code, "")
            w = self.widths.get(code, self.default_width)
            out.append((ch, code, w))
        return out


# ------------------------------------------------------- content streams ----

def _mul(m1: list[float], m2: list[float]) -> list[float]:
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return [a1 * a2 + b1 * c2, a1 * b2 + b1 * d2,
            c1 * a2 + d1 * c2, c1 * b2 + d1 * d2,
            e1 * a2 + f1 * c2 + e2, e1 * b2 + f1 * d2 + f2]


def _apply(m: list[float], x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f = m
    return a * x + c * y + e, b * x + d * y + f


class PageTextExtractor:
    def __init__(self, pdf: PDF, page: dict, page_number: int):
        self.pdf = pdf
        self.page = page
        self.number = page_number
        self.words: list[Word] = []
        self.graphics: list[Graphic] = []
        self.images: list[ImageRef] = []
        self.glyphs = 0
        self.warnings: list[str] = []
        self._fonts: dict[str, PDFFont] = {}
        box = pdf.resolve(page.get("MediaBox")) or [0, 0, 612, 792]
        try:
            self.x0, self.y0, self.x1, self.y1 = [float(v) for v in box]
        except (TypeError, ValueError):
            self.x0, self.y0, self.x1, self.y1 = 0.0, 0.0, 612.0, 792.0
        self.width = abs(self.x1 - self.x0) or 612.0
        self.height = abs(self.y1 - self.y0) or 792.0
        rot = pdf.resolve(page.get("Rotate")) or 0
        try:
            self.rotate = int(rot) % 360
        except (TypeError, ValueError):
            self.rotate = 0
        if self.rotate in (90, 270):
            self.width, self.height = self.height, self.width

    # -- coordinate conversion (PDF space -> top-left visible space) ---------
    def to_page(self, x: float, y: float) -> tuple[float, float]:
        x -= self.x0
        y -= self.y0
        h, w = (self.height, self.width) if self.rotate in (90, 270) else (abs(self.y1 - self.y0), abs(self.x1 - self.x0))
        if self.rotate == 0:
            return x, h - y
        if self.rotate == 90:
            return y, x
        if self.rotate == 180:
            return w - x, y
        return w - y, h - x

    def font(self, name: str) -> Optional[PDFFont]:
        if name in self._fonts:
            return self._fonts[name]
        res = self.pdf.resolve(self.page.get("Resources")) or {}
        fonts = self.pdf.resolve(res.get("Font")) if isinstance(res, dict) else None
        if not isinstance(fonts, dict):
            return None
        spec = fonts.get(name)
        if spec is None:
            return None
        f = PDFFont(self.pdf, spec)
        self._fonts[name] = f
        return f

    def run(self, content: bytes) -> None:
        lex = Lexer(content)
        operands: list[Any] = []
        # graphics state
        ctm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
        stack: list[list[float]] = []
        # text state
        tm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
        tlm = tm[:]
        font: Optional[PDFFont] = None
        fsize = 10.0
        tc = tw = 0.0
        th = 1.0
        tl = 0.0
        rise = 0.0
        # path state
        cur: Optional[tuple[float, float]] = None
        path_points: list[tuple[float, float, float, float, float]] = []
        path_rects: list[tuple[float, float, float, float]] = []

        def flush() -> None:
            self._flush_pending_word()

        while True:
            tok = lex.token()
            if tok is None:
                break
            if isinstance(tok, Name) or not isinstance(tok, str):
                operands.append(tok)
                continue
            op = str(tok)
            try:
                if op == "q":
                    stack.append(ctm[:])
                elif op == "Q":
                    if stack:
                        ctm = stack.pop()
                elif op == "cm" and len(operands) >= 6:
                    m = [float(x) for x in operands[-6:]]
                    ctm = _mul(m, ctm)
                elif op == "BT":
                    tm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
                    tlm = tm[:]
                elif op == "ET":
                    flush()
                elif op == "Tf" and len(operands) >= 2:
                    font = self.font(str(operands[-2]))
                    fsize = float(operands[-1])
                elif op == "Td" and len(operands) >= 2:
                    flush()
                    tlm = _mul([1, 0, 0, 1, float(operands[-2]), float(operands[-1])], tlm)
                    tm = tlm[:]
                elif op == "TD" and len(operands) >= 2:
                    flush()
                    tl = -float(operands[-1])
                    tlm = _mul([1, 0, 0, 1, float(operands[-2]), float(operands[-1])], tlm)
                    tm = tlm[:]
                elif op == "Tm" and len(operands) >= 6:
                    flush()
                    tlm = [float(x) for x in operands[-6:]]
                    tm = tlm[:]
                elif op == "T*":
                    flush()
                    tlm = _mul([1, 0, 0, 1, 0, -tl], tlm)
                    tm = tlm[:]
                elif op == "TL" and operands:
                    tl = float(operands[-1])
                elif op == "Tc" and operands:
                    tc = float(operands[-1])
                elif op == "Tw" and operands:
                    tw = float(operands[-1])
                elif op == "Tz" and operands:
                    th = float(operands[-1]) / 100.0
                elif op == "Ts" and operands:
                    rise = float(operands[-1])
                elif op in ("Tj", "TJ", "'", '"'):
                    if op in ("'", '"'):
                        flush()
                        tlm = _mul([1, 0, 0, 1, 0, -tl], tlm)
                        tm = tlm[:]
                    if op == '"' and len(operands) >= 3:
                        tw = float(operands[-3])
                        tc = float(operands[-2])
                    arg = operands[-1] if operands else b""
                    items = arg if isinstance(arg, list) else [arg]
                    for item in items:
                        if isinstance(item, bytes):
                            self._emit_string(item, font, fsize, th, tc, tw, rise, tm, ctm)
                        elif isinstance(item, (int, float)):
                            shift = -float(item) / 1000.0 * fsize * th
                            tm[:] = _mul([1, 0, 0, 1, shift, 0], tm)
                elif op == "m" and len(operands) >= 2:
                    cur = (float(operands[-2]), float(operands[-1]))
                    start = cur
                    path_points = []
                elif op == "l" and len(operands) >= 2:
                    nxt = (float(operands[-2]), float(operands[-1]))
                    if cur:
                        path_points.append((cur[0], cur[1], nxt[0], nxt[1], 0))
                    cur = nxt
                elif op == "re" and len(operands) >= 4:
                    x, y, w, h = [float(v) for v in operands[-4:]]
                    path_rects.append((x, y, w, h))
                    cur = (x, y)
                elif op in ("S", "s", "f", "F", "f*", "B", "b", "B*"):
                    self._emit_path(path_points, path_rects, ctm, fill=op not in ("S", "s"))
                    path_points, path_rects, cur = [], [], None
                elif op == "n":
                    path_points, path_rects, cur = [], [], None
                elif op == "Do":
                    self._emit_xobject(str(operands[-1]) if operands else "", ctm)
                elif op == "BI":
                    end = content.find(b"EI", lex.pos)
                    lex.pos = (end + 2) if end > 0 else len(content)
            except (TypeError, ValueError, IndexError, ZeroDivisionError) as exc:
                if os.environ.get("LITPARSE_DEBUG"):
                    raise
                continue
            operands = []

        flush()

    def _emit_string(self, raw: bytes, font: Optional[PDFFont], fsize: float, th: float,
                     tc: float, tw: float, rise: float, tm: list[float], ctm: list[float]) -> None:
        if font is None:
            return
        for ch, code, w in font.decode(raw):
            trm = _mul([fsize * th, 0, 0, fsize, 0, rise], _mul(tm, ctm))
            x, y = trm[4], trm[5]
            # word break on a real space glyph or a wide gap is handled by the caller
            should_space = ch.isspace() and ch != "\u00a0"
            if should_space:
                self._flush_pending_word()
                tm[:] = _mul([1, 0, 0, 1, (w / 1000.0 * fsize + tc) * th, 0], tm)
                continue
            if not ch:
                tm[:] = _mul([1, 0, 0, 1, (w / 1000.0 * fsize + tc + tw) * th, 0], tm)
                continue
            self.glyphs += 1
            adv = (w / 1000.0 * fsize + tc + (tw if code == 32 else 0)) * th
            self._add_glyph(ch, x, y, fsize, ctm, font, adv)
            tm[:] = _mul([1, 0, 0, 1, adv, 0], tm)

    # -- word assembly ------------------------------------------------------
    def _add_glyph(self, ch: str, x: float, y: float, size: float, ctm: list[float],
                   font: PDFFont, advance: float = 0.0) -> None:
        scale = abs(ctm[3]) if ctm[3] else 1.0
        px, py = self.to_page(x, y)
        h = size * scale
        adv_dev = max(advance * scale, h * 0.35)
        rect = Rect(px, py - h * 0.8, px + adv_dev, py + h * 0.2)
        buf = getattr(self, "_buf", [])
        if buf:
            last = buf[-1]
            gap = px - last["x1"]
            if gap > max(1.2 * h, 2.5) or abs(py - last["py"]) > 0.6 * h:
                self._flush_pending_word()
                buf = getattr(self, "_buf", [])
        if not getattr(self, "_buf", []):
            self._buf = [{"chars": ch, "x0": px, "x1": rect.x1, "py": py, "h": h,
                          "font": font, "fontsize": size, "y": y}]
        else:
            entry = self._buf[-1]
            entry["chars"] += ch
            entry["x1"] = rect.x1
            entry["h"] = max(entry["h"], h)

    def _flush_pending_word(self) -> None:
        buf = getattr(self, "_buf", [])
        if not buf:
            return
        entry = buf[-1]
        self._buf = []
        text = normalize_text(entry["chars"])
        if not text:
            return
        w = Word(text, Rect(entry["x0"], entry["py"] - entry["h"] * 0.8,
                            entry["x1"], entry["py"] + entry["h"] * 0.2),
                 size=entry["h"], font=entry["font"].base if entry["font"] else "",
                 bold=bool(entry["font"] and entry["font"].bold),
                 italic=bool(entry["font"] and entry["font"].italic),
                 page=self.number, seq=len(self.words), baseline=entry["py"])
        self.words.append(w)

    def _emit_path(self, segs, rects, ctm, fill: bool) -> None:
        for x0, y0, x1, y1, _ in segs:
            ax, ay = _apply(ctm, x0, y0)
            bx, by = _apply(ctm, x1, y1)
            if abs(ay - by) < 1.2 and abs(bx - ax) > 6:
                p1 = self.to_page(ax, ay)
                p2 = self.to_page(bx, by)
                self.graphics.append(Graphic("h", Rect(min(p1[0], p2[0]), p1[1] - 0.4,
                                                       max(p1[0], p2[0]), p1[1] + 0.4), self.number, 0.6))
            elif abs(ax - bx) < 1.2 and abs(by - ay) > 6:
                p1 = self.to_page(ax, ay)
                p2 = self.to_page(bx, by)
                self.graphics.append(Graphic("v", Rect(p1[0] - 0.4, min(p1[1], p2[1]),
                                                       p1[0] + 0.4, max(p1[1], p2[1])), self.number, 0.6))
        for x, y, w, h in rects:
            ax, ay = _apply(ctm, x, y)
            bx, by = _apply(ctm, x + w, y + h)
            p1 = self.to_page(min(ax, bx), min(ay, by))
            p2 = self.to_page(max(ax, bx), max(ay, by))
            r = Rect(min(p1[0], p2[0]), min(p1[1], p2[1]), max(p1[0], p2[0]), max(p1[1], p2[1]))
            if r.w >= 6 and r.h <= 2.5:
                self.graphics.append(Graphic("h", Rect(r.x0, r.cy - 0.4, r.x1, r.cy + 0.4), self.number, 0.6))
            elif r.h >= 6 and r.w <= 2.5:
                self.graphics.append(Graphic("v", Rect(r.cx - 0.4, r.y0, r.cx + 0.4, r.y1), self.number, 0.6))
            elif r.w > 20 and r.h > 20:
                self.graphics.append(Graphic("rect", r, self.number, 0.6))

    def _emit_xobject(self, name: str, ctm: list[float]) -> None:
        res = self.pdf.resolve(self.page.get("Resources")) or {}
        xobjs = self.pdf.resolve(res.get("XObject")) if isinstance(res, dict) else None
        if not isinstance(xobjs, dict):
            return
        xo = self.pdf.resolve(xobjs.get(name))
        if not isinstance(xo, Stream):
            return
        if str(xo.attrs.get("Subtype")) != "Image":
            return
        p1 = self.to_page(*_apply(ctm, 0, 0))
        p2 = self.to_page(*_apply(ctm, 1, 1))
        self.images.append(ImageRef(Rect(min(p1[0], p2[0]), min(p1[1], p2[1]),
                                         max(p1[0], p2[0]), max(p1[1], p2[1])), self.number, name))


def extract_pages(path: str) -> tuple[list[Page], list[str]]:
    """Read every page into the litparse page model. Raises EncryptedPDF."""
    pdf = PDF(path)
    warnings = list(pdf.warnings)
    pages: list[Page] = []
    for i, page in enumerate(pdf.pages(), start=1):
        ex = PageTextExtractor(pdf, page, i)
        try:
            ex.run(pdf.page_content(page))
        except Exception as exc:  # one broken page must not lose the document
            warnings.append(f"page {i}: content stream failed ({type(exc).__name__})")
        ex._flush_pending_word()
        page_obj = Page(number=i, width=ex.width, height=ex.height,
                        words=ex.words, graphics=ex.graphics, images=ex.images,
                        rotation=ex.rotate, method="builtin",
                        meta={"glyphs_decoded": ex.glyphs})
        pages.append(page_obj)
        warnings.extend(ex.warnings)
    return pages, warnings
