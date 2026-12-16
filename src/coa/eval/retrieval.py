"""Retrieval evaluation on eval/questions_v0.yaml.

v0.1 relevance is source-level: a retrieved chunk is relevant when it comes from
one of the question's ``expected_sources``. Chunk-level labels arrive in v0.3.
Only answerable questions whose expected sources are all ingested are scored;
the rest are listed as skipped, so the denominator is explicit.
"""
from __future__ import annotations

import random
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


@dataclass
class QuestionResult:
    qid: str
    question: str
    expected: list[str]
    retrieved_sources: list[str]
    recall: float
    reciprocal_rank: float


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
    questions = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("questions", [])
    chosen, skipped = [], []
    for q in questions:
        exp = q.get("expected_sources") or []
        if not q.get("answerable"):
            skipped.append((q["id"], "unanswerable (scored for abstention in v0.3)"))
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
) -> list[ConfigResult]:
    out = []
    for name in configs:
        cfg = CONFIGS[name]
        cr = ConfigResult(name)
        for q in questions:
            res = retriever.search(conn, q["question"], top_k=k, **cfg)
            srcs = [h.source_id for h in res.hits]
            cr.results.append(
                QuestionResult(q["id"], q["question"], q["expected_sources"], srcs,
                               recall_at_k(q["expected_sources"], srcs, k),
                               reciprocal_rank(q["expected_sources"], srcs))
            )
        out.append(cr)
    return out


def report(results: list[ConfigResult], skipped: list[tuple[str, str]], k: int, meta: dict) -> str:
    lines = [
        "# Retrieval evaluation",
        "",
        f"Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC. "
        + " · ".join(f"{a}: {b}" for a, b in meta.items()),
        "",
        f"Relevance is **source-level** in v0.1: a chunk counts as relevant when it comes from one of the "
        f"question's expected sources. recall@{k} is the share of expected sources found in the top {k}; "
        "MRR uses the rank of the first relevant chunk. Intervals are 95 % percentile bootstrap over "
        "questions (2,000 resamples); with this few questions they are wide.",
        "",
        f"| Configuration | Questions | recall@{k} | 95 % CI | MRR | 95 % CI |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for cr in results:
        rl, rh = bootstrap_ci([r.recall for r in cr.results])
        ml, mh = bootstrap_ci([r.reciprocal_rank for r in cr.results])
        lines.append(
            f"| {cr.name} | {len(cr.results)} | {cr.mean('recall'):.3f} | {rl:.2f}–{rh:.2f} "
            f"| {cr.mean('reciprocal_rank'):.3f} | {ml:.2f}–{mh:.2f} |"
        )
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
