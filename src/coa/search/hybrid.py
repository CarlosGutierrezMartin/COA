"""Hybrid retrieval: call the ``hybrid_search`` SQL function, then optionally rerank."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

import numpy as np
import psycopg

Mode = Literal["hybrid", "fts", "vector"]
FtsRanking = Literal["bm25", "ts_rank_cd"]


@dataclass
class Hit:
    chunk_id: int
    version_id: int
    source_id: str
    text: str
    section_path: list[str]
    page: int
    page_end: int | None
    score: float
    fts_rank: int | None
    vector_rank: int | None
    rerank_score: float | None = None
    extra: dict = field(default_factory=dict)


class QueryEmbedder(Protocol):
    def embed(self, texts: list[str]) -> np.ndarray: ...


def hybrid_search(
    conn: psycopg.Connection,
    query: str,
    embedder: QueryEmbedder | None,
    *,
    match_count: int = 40,
    rrf_k: int = 50,
    mode: Mode = "hybrid",
    coa_type: str | None = None,
    sources: list[str] | None = None,
    classifications: list[str] | None = None,
    fts_ranking: FtsRanking = "bm25",
    fts_weight: float = 1.0,
) -> list[Hit]:
    vec = None
    if mode != "fts":
        if embedder is None:
            raise ValueError(f"mode={mode!r} needs a query embedder")
        vec = embedder.embed([query])[0]
    rows = conn.execute(
        """select * from hybrid_search(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (query, vec, match_count, rrf_k, mode, coa_type, sources, classifications, fts_ranking, fts_weight),
    ).fetchall()
    return [Hit(*r) for r in rows]
