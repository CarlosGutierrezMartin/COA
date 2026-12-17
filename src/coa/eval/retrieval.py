"""Retrieval evaluation.

Two question formats are supported:

* ``eval/questions_v0.yaml`` (v0.1): relevance is source-level; a retrieved
  chunk is relevant when it comes from one of the question's
  ``expected_sources``.
* ``eval/v1/`` (v0.3): a directory of YAML lists. Each answerable question
  names its relevant passages as ``{source, anchor}`` pairs, where the anchor is
  verbatim text from the passage. A retrieved chunk is relevant when it comes
  from that source and its whitespace-normalised, lower-cased text contains the
  anchor. Anchors survive re-chunking, unlike chunk ids. recall@k is the share of
  anchors found in the top k; MRR uses the first relevant chunk. Source-level
  recall is reported alongside for comparison with v0.1.

Only answerable questions whose sources are all ingested are scored; the rest
are listed as skipped, so the denominator is explicit.
"""
from __future__ import annotations

import random
import re
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import psycopg
import yaml

from coa.search.retrieve import Retriever

CONFIGS: dict[str, dict] = {
    "fts": {"mode": "fts", "rerank_on": False},
    "vector": {"mode": "vector", "rerank_on": False},
    "hybrid": {"mode": "hybrid", "rerank_on": False},
    "hybrid+rerank": {"mode": "hybrid", "rerank_on": True},
}

# Pre-registered experiments (docs/experiments/). Each is a fixed list of
# configurations; the report adds MRR on the two halves of the question set.
def _h(ranking: str, weight: float, rerank: bool) -> dict:
    return {"mode": "hybrid", "rerank_on": rerank, "fts_ranking": ranking, "fts_weight": weight}


EXPERIMENTS: dict[str, dict[str, dict]] = {
    # docs/experiments/2026-12-fts-and-fusion.md
    "fusion-2026-12": {
        "fts ts_rank_cd": {"mode": "fts", "rerank_on": False, "fts_ranking": "ts_rank_cd"},
        "fts bm25": {"mode": "fts", "rerank_on": False, "fts_ranking": "bm25"},
        "vector": {"mode": "vector", "rerank_on": False},
        "H0": _h("ts_rank_cd", 1.0, False),
        "H1": _h("ts_rank_cd", 0.5, False),
        "H2": _h("bm25", 1.0, False),
        "H3": _h("bm25", 0.5, False),
        "H0+rerank": _h("ts_rank_cd", 1.0, True),
        "H1+rerank": _h("ts_rank_cd", 0.5, True),
        "H2+rerank": _h("bm25", 1.0, True),
        "H3+rerank": _h("bm25", 0.5, True),
    },
}


@dataclass
class QuestionResult:
    qid: str
    question: str
    expected: list[str]
    retrieved_sources: list[str]
    recall: float
    reciprocal_rank: float
    source_recall: float | None = None
    qtype: str = ""


@dataclass
class ConfigResult:
    name: str
    results: list[QuestionResult] = field(default_factory=list)

    def mean(self, attr: str) -> float:
        vals = [getattr(r, attr) for r in self.results]
        return statistics.fmean(vals) if vals else 0.0


def recall_at_k(expected: list[str], retrieved_sources: list[str], k: int) -> float:
    if not expected:
        return 0.0
    top = set(retrieved_sources[:k])
    return sum(1 for s in expected if s in top) / len(expected)


def reciprocal_rank(expected: list[str], retrieved_sources: list[str]) -> float:
    for i, s in enumerate(retrieved_sources, 1):
        if s in expected:
            return 1.0 / i
    return 0.0


def normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def anchor_hits(relevant: list[dict], hits: list[tuple[str, str]]) -> tuple[list[bool], list[int]]:
    """Return, per retrieved (source, text), whether it is relevant, and the
    rank (1-based) at which each anchor is first found (0 if not found)."""
    anchors = [(r["source"], normalise(r["anchor"])) for r in relevant]
    norm = [(src, normalise(t)) for src, t in hits]
    flags = [any(src == a_src and a in t for a_src, a in anchors) for src, t in norm]
    first = []
    for a_src, a in anchors:
        rank = next((i for i, (src, t) in enumerate(norm, 1) if src == a_src and a in t), 0)
        first.append(rank)
    return flags, first


def load_v1(path: Path) -> list[dict]:
    out: list[dict] = []
    for f in sorted(path.glob("*.yaml")):
        for q in yaml.safe_load(f.read_text(encoding="utf-8")) or []:
            q = dict(q)
            q["relevant"] = q.get("relevant") or []
            q["answerable"] = bool(q["relevant"])
            q["expected_sources"] = sorted({r["source"] for r in q["relevant"]})
            out.append(q)
    ids = [q["id"] for q in out]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        raise ValueError(f"duplicate question ids: {sorted(dup)}")
    return out


def bootstrap_ci(values: list[float], n: int = 2000, seed: int = 0) -> tuple[float, float]:
    """95 % percentile bootstrap interval of the mean over questions."""
    if not values:
        return (0.0, 0.0)
    rng = random.Random(seed)
    means = sorted(statistics.fmean(rng.choices(values, k=len(values))) for _ in range(n))
    return means[int(0.025 * n)], means[int(0.975 * n) - 1]


def ingested_sources(conn: psycopg.Connection) -> set[str]:
    rows = conn.execute(
        """select distinct d.source_id from document_versions v join documents d on d.id = v.document_id
           where v.status = 'loaded' and v.superseded_at is null"""
    ).fetchall()
    return {r[0] for r in rows}


def select_questions(path: Path, available: set[str]) -> tuple[list[dict], list[tuple[str, str]]]:
    if path.is_dir():
        questions = load_v1(path)
    else:
        questions = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("questions", [])
    chosen, skipped = [], []
    for q in questions:
        exp = q.get("expected_sources") or []
        if q.get("type") == "metadata":
            skipped.append((q["id"], f"metadata: answered from the source registry "
                                     f"({q.get('registry_field', '?')}), not retrieval"))
        elif not q.get("answerable"):
            skipped.append((q["id"], f"{q.get('type', 'unanswerable')}: scored for abstention, not retrieval"))
        elif not exp or any(e == "registry" or e.startswith("registry:") for e in exp):
            skipped.append((q["id"], "needs the instrument registry (v0.2)"))
        elif not set(exp) <= available:
            skipped.append((q["id"], f"source not ingested: {', '.join(sorted(set(exp) - available))}"))
        else:
            chosen.append(q)
    return chosen, skipped


def evaluate(
    conn: psycopg.Connection,
    retriever: Retriever,
    questions: list[dict],
    configs: list[str],
    k: int = 8,
    table: dict[str, dict] | None = None,
) -> list[ConfigResult]:
    table = table or CONFIGS
    out = []
    for name in configs:
        cfg = table[name]
        cr = ConfigResult(name)
        for q in questions:
            res = retriever.search(conn, q["question"], top_k=k, **cfg)
            srcs = [h.source_id for h in res.hits]
            src_recall = recall_at_k(q["expected_sources"], srcs, k)
            if q.get("relevant"):
                flags, first = anchor_hits(q["relevant"], [(h.source_id, h.text) for h in res.hits[:k]])
                recall = sum(1 for r in first if r) / len(first)
                rr = next((1.0 / i for i, f in enumerate(flags, 1) if f), 0.0)
            else:
                recall, rr = src_recall, reciprocal_rank(q["expected_sources"], srcs)
            cr.results.append(
                QuestionResult(q["id"], q["question"], q["expected_sources"], srcs, recall, rr,
                               source_recall=src_recall, qtype=q.get("type", ""))
            )
        out.append(cr)
    return out


def half_means(cr: ConfigResult, attr: str = "reciprocal_rank") -> tuple[float, float]:
    """Mean of ``attr`` over questions in odd and even positions of the sorted id list."""
    ids = sorted(r.qid for r in cr.results)
    first = set(ids[0::2])
    a = [getattr(r, attr) for r in cr.results if r.qid in first]
    b = [getattr(r, attr) for r in cr.results if r.qid not in first]
    return (statistics.fmean(a) if a else 0.0, statistics.fmean(b) if b else 0.0)


def report(results: list[ConfigResult], skipped: list[tuple[str, str]], k: int, meta: dict,
           chunk_level: bool = False, halves: bool = False) -> str:
    if chunk_level:
        how = (
            f"Relevance is **chunk-level**: each question names its relevant passages by a verbatim anchor; "
            f"a retrieved chunk is relevant when it contains one. recall@{k} is the share of anchors found in "
            f"the top {k}; MRR uses the rank of the first relevant chunk; source recall@{k} is the v0.1 "
            "source-level measure, for comparison. Intervals are 95 % percentile bootstrap over questions "
            "(2,000 resamples). Anchors were written by Claude from the source text and are pending review."
        )
    else:
        how = (
            f"Relevance is **source-level** in v0.1: a chunk counts as relevant when it comes from one of the "
            f"question's expected sources. recall@{k} is the share of expected sources found in the top {k}; "
            "MRR uses the rank of the first relevant chunk. Intervals are 95 % percentile bootstrap over "
            "questions (2,000 resamples); with this few questions they are wide."
        )
    lines = [
        "# Retrieval evaluation",
        "",
        f"Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC. "
        + " · ".join(f"{a}: {b}" for a, b in meta.items()),
        "",
        how,
        "",
        f"| Configuration | Questions | recall@{k} | 95 % CI | MRR | 95 % CI |"
        + (f" source recall@{k} |" if chunk_level else ""),
        "| --- | --- | --- | --- | --- | --- |" + (" --- |" if chunk_level else ""),
    ]
    for cr in results:
        rl, rh = bootstrap_ci([r.recall for r in cr.results])
        ml, mh = bootstrap_ci([r.reciprocal_rank for r in cr.results])
        lines.append(
            f"| {cr.name} | {len(cr.results)} | {cr.mean('recall'):.3f} | {rl:.2f}–{rh:.2f} "
            f"| {cr.mean('reciprocal_rank'):.3f} | {ml:.2f}–{mh:.2f} |"
            + (f" {cr.mean('source_recall'):.3f} |" if chunk_level else "")
        )
    if halves and results:
        lines += ["", "## Halves of the question set",
                  "",
                  "Questions in odd and even positions of the sorted id list, to check that a difference "
                  "holds on both halves rather than on one set of questions.",
                  "",
                  "| Configuration | MRR half 1 | MRR half 2 | recall@%d half 1 | recall@%d half 2 |" % (k, k),
                  "| --- | --- | --- | --- | --- |"]
        for cr in results:
            m1, m2 = half_means(cr)
            r1, r2 = half_means(cr, "recall")
            lines.append(f"| {cr.name} | {m1:.3f} | {m2:.3f} | {r1:.3f} | {r2:.3f} |")
    if chunk_level and results:
        types = sorted({r.qtype for r in results[0].results})
        lines += ["", "## By question type (MRR)", "",
                  "| Type | Questions | " + " | ".join(c.name for c in results) + " |",
                  "| --- | --- | " + " | ".join("---" for _ in results) + " |"]
        for t in types:
            n = sum(1 for r in results[0].results if r.qtype == t)
            vals = " | ".join(
                f"{statistics.fmean(r.reciprocal_rank for r in c.results if r.qtype == t):.3f}" for c in results
            )
            lines.append(f"| {t} | {n} | {vals} |")
    if results:
        lines += ["", "## Per question", "",
                  "| Question | Expected | " + " | ".join(f"{c.name} RR" for c in results) + " |",
                  "| --- | --- | " + " | ".join("---" for _ in results) + " |"]
        for i, qr in enumerate(results[0].results):
            rrs = " | ".join(f"{c.results[i].reciprocal_rank:.2f}" for c in results)
            lines.append(f"| {qr.qid} {qr.question} | {', '.join(qr.expected)} | {rrs} |")
    if skipped:
        lines += ["", "## Not scored", ""] + [f"- {qid}: {why}" for qid, why in skipped]
    return "\n".join(lines) + "\n"
