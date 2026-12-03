"""Evidence retrieval: map a question back to page-anchored passages.

A document parser that cannot point at the passage it used is not auditable.
This module builds a tiny BM25 index over the parsed blocks - word tokens for
Latin scripts, character bigrams for CJK, because there are no spaces to split
on - and returns the top passages with their page, bbox and block kind.

It is deliberately small: no embeddings, no model call, no network. It runs in
milliseconds on a few hundred blocks and its scores are reproducible.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Iterable, Optional

from .model import Document

WORD_RE = re.compile(r"[A-Za-z][A-Za-z\-']+|\d+(?:\.\d+)?")
STOP = set("""a an the of and or to in on for with by is are was were be been this that these those
from as at it its their our we they which such can may not also than then there here into""".split())


def tokenize(text: str) -> list[str]:
    tokens = [w.lower() for w in WORD_RE.findall(text) if w.lower() not in STOP]
    cjk = [c for c in text if 0x4E00 <= ord(c) <= 0x9FFF]
    tokens.extend("".join(cjk[i:i + 2]) for i in range(len(cjk) - 1))
    return tokens


class Index:
    def __init__(self, docs: list[list[str]]):
        self.docs = docs
        self.tf = [Counter(d) for d in docs]
        self.df: Counter = Counter()
        for tf in self.tf:
            self.df.update(tf.keys())
        self.n = max(1, len(docs))
        self.avg = max(1.0, sum(len(d) for d in docs) / self.n)

    def score(self, query: list[str], i: int, k1: float = 1.4, b: float = 0.75) -> float:
        tf = self.tf[i]
        dl = sum(tf.values()) or 1
        s = 0.0
        for q in query:
            f = tf.get(q, 0)
            if not f:
                continue
            idf = math.log(1 + (self.n - self.df[q] + 0.5) / (self.df[q] + 0.5))
            s += idf * (f * (k1 + 1)) / (f + k1 * (1 - b + b * dl / self.avg))
        return s


def retrieve(doc: Document, question: str, k: int = 5) -> list[dict]:
    blocks = [b for b in doc.flow() if b.text.strip() and b.kind not in ("header", "footer")]
    if not blocks:
        return []
    index = Index([tokenize(b.text) for b in blocks])
    query = tokenize(question)
    if not query:
        return []
    scored = sorted(((index.score(query, i), i) for i in range(len(blocks))), reverse=True)
    out: list[dict] = []
    seen_pages: Counter = Counter()
    for score, i in scored[: k * 3]:
        if score <= 0:
            continue
        b = blocks[i]
        if seen_pages[b.page] >= max(2, k // 2):
            continue
        seen_pages[b.page] += 1
        out.append({
            "score": round(score, 3),
            "page": b.page,
            "bbox": b.rect.as_list(),
            "kind": b.kind,
            "section": _section_for(doc, b),
            "quote": b.text.strip()[:600],
            "order": b.order,
        })
        if len(out) >= k:
            break
    return out


def _section_for(doc: Document, block) -> Optional[str]:
    best = None
    for s in doc.sections:
        if s["block_order"] <= block.order:
            best = s
    if not best:
        return None
    num = (best.get("number") + " ") if best.get("number") else ""
    return f"{num}{best.get('title', '')}".strip()


def answer_candidates(doc: Document, question: str, k: int = 5) -> dict:
    """Return passages plus an explicit statement of what is *not* answered."""
    passages = retrieve(doc, question, k=k)
    return {
        "question": question,
        "passages": passages,
        "answered": bool(passages),
        "note": ("passages are retrieval results for the agent to reason over; "
                 "this tool does not assert an answer"),
    }
