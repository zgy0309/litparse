"""Benchmark: litparse versus the naive reading order a base agent produces.

Baseline definition (deliberately fair, not a straw man): sort every word on
the page by y then x and join per baseline. That is exactly what a text dump
without layout analysis does, and it is what an agent gets when it pastes
extracted text into its context.

Metrics
-------
order_score   share of consecutive gold lines that stay consecutive and in
              order in the candidate - 1.0 means the reading order is right.
matched       share of gold lines found in the candidate text at all.
char_recall   share of gold characters preserved (catches dropped text).
cell_accuracy table cells matching the gold grid (cell-level, exact text).
headings_f1   heading detection against the gold heading list.
seconds       wall clock, single run.

Run: python3 tools/benchmark.py samples/
"""

from __future__ import annotations

import difflib
import glob
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

from litparse import pipeline  # noqa: E402


def norm(s: str) -> str:
    s = s.replace("\u00ad", "")
    s = re.sub(r"\s+", " ", s)
    return s.strip().lower()


def naive_lines(pages) -> list[str]:
    out = []
    for page in pages:
        rows: dict[int, list] = {}
        for w in page.words:
            rows.setdefault(int(round(w.baseline)), []).append(w)
        for key in sorted(rows):
            words = sorted(rows[key], key=lambda w: w.rect.x0)
            out.append(" ".join(w.text for w in words))
    return out


def _flat(text: str) -> str:
    """Collapse to a comparable stream: no spaces, lower case, common marks unified."""
    t = text.lower()
    t = t.replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    return re.sub(r"[\s\u00a0]+", "", t)


def score_order(gold: list[str], cand: str) -> dict:
    """Locate every gold line in the candidate stream and check the sequence.

    Matching a *line* is too brittle (a good parser merges lines into
    paragraphs, a bad one fuses two columns), so each gold line is located by
    its opening characters inside the flattened candidate text and scored by the
    position it lands at. Order score = share of consecutive gold lines whose
    positions increase; that is exactly the "did the columns get interleaved"
    question.
    """
    flat = _flat(cand)
    pos: list[int] = []
    matched = 0
    cursor = 0
    for g in gold:
        probe_src = _flat(g)
        found = -1
        for length in (16, 12, 8, 6):
            probe = probe_src[:length]
            if len(probe) < 4:
                continue
            hit = flat.find(probe, cursor)
            if hit < 0:
                hit = flat.find(probe)
            if hit >= 0:
                found = hit
                break
        if found >= 0:
            pos.append(found)
            matched += 1
            cursor = max(cursor, found + 1)
    pairs = list(zip(pos, pos[1:]))
    ordered = sum(1 for a, b in pairs if a < b)
    return {
        "order_score": round(ordered / len(pairs), 3) if pairs else 0.0,
        "matched": round(matched / max(1, len(gold)), 3),
        "comparable_pairs": len(pairs),
    }


def line_purity(gold: list[str], cand_lines: list[str]) -> float:
    """How clean is the best candidate line for each gold line?

    For every gold line we take the candidate line that matches it best and use
    that similarity as the score. A clean parse gives ~1.0; a naive dump that
    fuses the left and right column of one baseline gives ~0.5, because half of
    that line belongs to the other column. Header and footer lines do not
    penalise the score - they are not part of the gold sequence.
    """
    cand_n = [norm(c) for c in cand_lines if len(norm(c)) > 8]
    if not cand_n:
        return 0.0
    scores = []
    for g in gold:
        gn = norm(g)
        if len(gn) < 8:
            continue
        scores.append(max(difflib.SequenceMatcher(None, gn, c).ratio() for c in cand_n))
    return round(sum(scores) / len(scores), 3) if scores else 1.0


def text_similarity(gold: list[str], cand: str) -> float:
    return round(difflib.SequenceMatcher(None, _flat("".join(gold)), _flat(cand)).ratio(), 3)


def char_recall(gold: list[str], cand: str) -> float:
    g = re.sub(r"\s+", "", "".join(gold))
    c = re.sub(r"\s+", "", cand)
    if not g:
        return 1.0
    return round(sum(1 for ch in g if ch in c) / len(g), 3)


def cell_accuracy(gold_tables: list, doc) -> float:
    if not gold_tables:
        return 1.0
    if not doc.tables:
        return 0.0
    total = hit = 0
    for gi, gtable in enumerate(gold_tables):
        if gi >= len(doc.tables):
            total += sum(len(r) for r in gtable)
            continue
        got = doc.tables[gi]
        grid = {}
        for c in got["cells"]:
            grid[(c["r"], c["c"])] = norm(c["text"])
        for r, row in enumerate(gtable):
            for c, val in enumerate(row):
                total += 1
                if grid.get((r, c)) == norm(val):
                    hit += 1
    return round(hit / max(1, total), 3)


def headings_f1(gold: list[str], doc) -> float:
    if not gold:
        return 1.0
    skip = {"abstract", "references", "bibliography", "摘要", "参考文献"}
    title = norm(doc.meta.get("title", ""))
    gt = [norm(g) for g in gold]
    got = []
    for sec in doc.sections:
        label = norm(f"{sec.get('number', '')} {sec['title']}".strip())
        if label in skip or (label == title and label not in gt):
            continue
        got.append(label)
    tp = sum(1 for g in gt if any(difflib.SequenceMatcher(None, g, x).ratio() > 0.75 for x in got))
    fp = max(0, len(got) - tp)
    fn = len(gt) - tp
    if tp == 0:
        return 0.0
    precision = tp / (tp + fp)
    recall = tp / (tp + fn)
    return round(2 * precision * recall / (precision + recall), 3)


def run(sample_dir: str) -> dict:
    gold = json.load(open(os.path.join(sample_dir, "gold.json"), encoding="utf-8"))
    rows = []
    totals = {"naive": {"order": [], "recall": [], "chars": [], "purity": [], "sim": []},
              "litparse": {"order": [], "recall": [], "chars": [], "purity": [], "sim": []}}
    for name, spec in sorted(gold.items()):
        path = os.path.join(sample_dir, name)
        if not os.path.exists(path):
            continue
        t0 = time.time()
        res = pipeline.parse(path)
        elapsed = time.time() - t0
        doc = res.doc

        naive = naive_lines(doc.pages)
        ours = [ln.text for b in doc.flow() for ln in b.lines]
        p_naive = line_purity(spec["reading_order"], naive)
        p_ours = line_purity(spec["reading_order"], ours)

        s_naive = score_order(spec["reading_order"], "\n".join(naive))
        s_ours = score_order(spec["reading_order"], "\n".join(ours))
        r_naive = char_recall(spec["reading_order"], "\n".join(naive))
        r_ours = char_recall(spec["reading_order"], "\n".join(ours))
        cells = cell_accuracy(spec.get("tables") or [], doc)
        heads = headings_f1(spec.get("headings") or [], doc)

        totals["naive"]["order"].append(s_naive["order_score"])
        totals["naive"]["recall"].append(s_naive["matched"])
        totals["naive"]["chars"].append(r_naive)
        totals["naive"]["purity"].append(p_naive)
        totals["naive"]["sim"].append(text_similarity(spec["reading_order"], "\n".join(naive)))
        totals["litparse"]["order"].append(s_ours["order_score"])
        totals["litparse"]["recall"].append(s_ours["matched"])
        totals["litparse"]["chars"].append(r_ours)
        totals["litparse"]["purity"].append(p_ours)
        totals["litparse"]["sim"].append(text_similarity(spec["reading_order"], "\n".join(ours)))

        rows.append({
            "sample": name,
            "pages": len(doc.pages),
            "columns": spec.get("columns", 1),
            "naive": {**s_naive, "char_recall": r_naive, "line_purity": p_naive,
                      "cell_accuracy": 0.0 if spec.get("tables") else 1.0,
                      "text_similarity": text_similarity(spec["reading_order"], "\n".join(naive))},
            "litparse": {**s_ours, "char_recall": r_ours, "line_purity": p_ours, "cell_accuracy": cells,
                         "headings_f1": heads,
                         "text_similarity": text_similarity(spec["reading_order"], "\n".join(ours))},
            "seconds": round(elapsed, 3),
            "status": res.status,
        })

    def mean(xs: list[float]) -> float:
        return round(sum(xs) / len(xs), 3) if xs else 0.0

    summary = {
        "samples": len(rows),
        "naive": {
            "order_score": mean(totals["naive"]["order"]),
            "char_recall": mean(totals["naive"]["chars"]),
            "line_purity": mean(totals["naive"]["purity"]),
            "text_similarity": mean(totals["naive"]["sim"]),
        },
        "litparse": {
            "order_score": mean(totals["litparse"]["order"]),
            "char_recall": mean(totals["litparse"]["chars"]),
            "line_purity": mean(totals["litparse"]["purity"]),
            "text_similarity": mean(totals["litparse"]["sim"]),
        },
        "seconds_total_litparse": round(sum(r["seconds"] for r in rows), 3),
    }
    return {"summary": summary, "rows": rows}


def markdown(report: dict) -> str:
    lines = [
        "| sample | cols | purity naive | purity litparse | cells naive | cells litparse | headings F1 | s |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in report["rows"]:
        lines.append(
            f"| {r['sample']} | {r['columns']} | {r['naive']['line_purity']:.2f} | "
            f"{r['litparse']['line_purity']:.2f} | {r['naive']['cell_accuracy']:.2f} | "
            f"{r['litparse']['cell_accuracy']:.2f} | "
            f"{r['litparse']['headings_f1']:.2f} | {r['seconds']:.3f} |")
    s = report["summary"]
    lines.append("")
    lines.append(f"Mean line purity: naive **{s['naive']['line_purity']:.2f}** vs "
                 f"litparse **{s['litparse']['line_purity']:.2f}**  ·  "
                 f"total parse time {s['seconds_total_litparse']:.2f}s for {s['samples']} documents")
    return "\n".join(lines)


if __name__ == "__main__":
    sample_dir = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "samples")
    report = run(sample_dir)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print()
    md = markdown(report)
    print(md)
    if "--write" in sys.argv:
        with open(os.path.join(ROOT, "benchmark.json"), "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
        with open(os.path.join(ROOT, "benchmark.md"), "w", encoding="utf-8") as fh:
            fh.write("# Benchmark: litparse vs naive baseline\n\n")
            fh.write("Generated by `python3 tools/benchmark.py samples --write`.\n\n")
            fh.write(md + "\n")
