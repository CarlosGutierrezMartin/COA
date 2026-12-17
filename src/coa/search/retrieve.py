"""Retrieval entry point used by the CLI, the agent and the evaluation:
hybrid candidates (default 40) -> optional reranker -> top k (default 8)."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import psycopg

from coa.config import Settings
from coa.search.hybrid import FtsRanking, Hit, Mode, QueryEmbedder, hybrid_search
from coa.search.rerank import Reranker, rerank


@dataclass
class RetrievalResult:
    hits: list[Hit]
    timings_ms: dict[str, float] = field(default_factory=dict)
    reranked: bool = False


class Retriever:
    def __init__(
        self,
        settings: Settings,
        embedder: QueryEmbedder | None,
        reranker: Reranker | None = None,
    ):
        self.settings = settings
        self.embedder = embedder
        self.reranker = reranker if settings.use_reranker is not False else None

    def search(
        self,
        conn: psycopg.Connection,
        query: str,
        *,
        mode: Mode = "hybrid",
        top_k: int | None = None,
        rerank_on: bool | None = None,
        coa_type: str | None = None,
        sources: list[str] | None = None,
        fts_ranking: FtsRanking | None = None,
        fts_weight: float | None = None,
    ) -> RetrievalResult:
        top_k = top_k or self.settings.top_k
        if rerank_on and self.reranker is None:
            raise ValueError("Reranking requested but no reranker is configured (COA_USE_RERANKER=false?)")
        use_rr = (self.reranker is not None) if rerank_on is None else rerank_on
        t0 = time.perf_counter()
        hits = hybrid_search(
            conn, query, self.embedder,
            match_count=self.settings.hybrid_candidates if use_rr else top_k,
            rrf_k=self.settings.rrf_k, mode=mode, coa_type=coa_type, sources=sources,
            fts_ranking=fts_ranking or self.settings.fts_ranking,
            fts_weight=self.settings.fts_weight if fts_weight is None else fts_weight,
        )
        timings = {"search_ms": (time.perf_counter() - t0) * 1000}
        if use_rr and hits:
            t1 = time.perf_counter()
            hits = rerank(query, hits, self.reranker, top_k)
            timings["rerank_ms"] = (time.perf_counter() - t1) * 1000
        return RetrievalResult(hits[:top_k], timings, reranked=use_rr)
