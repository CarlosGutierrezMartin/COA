"""Cross-encoder reranking with BAAI/bge-reranker-v2-m3 at a pinned revision."""
from __future__ import annotations

from typing import Protocol

from coa.config import RERANKER_MODEL, RERANKER_REVISION
from coa.ingest.embed import pick_device
from coa.search.hybrid import Hit


class Reranker(Protocol):
    model: str

    def score(self, query: str, texts: list[str]) -> list[float]: ...


class BgeReranker:
    model = RERANKER_MODEL
    revision = RERANKER_REVISION

    def __init__(self, device: str | None = None, max_length: int = 1024, batch_size: int = 8):
        try:
            from sentence_transformers import CrossEncoder
        except ImportError as exc:  # pragma: no cover - optional extra
            raise RuntimeError(f"The reranker needs the ml extra (uv sync --extra ml): {exc}") from exc
        self.device = pick_device(device)
        self.batch_size = batch_size
        self._model = CrossEncoder(
            self.model, revision=self.revision, device=self.device, max_length=max_length
        )

    def score(self, query: str, texts: list[str]) -> list[float]:
        if not texts:
            return []
        scores = self._model.predict(
            [(query, t) for t in texts], batch_size=self.batch_size, show_progress_bar=False
        )
        return [float(s) for s in scores]


def rerank(query: str, hits: list[Hit], reranker: Reranker, top_k: int) -> list[Hit]:
    scores = reranker.score(query, [h.text for h in hits])
    for h, s in zip(hits, scores, strict=True):
        h.rerank_score = s
    return sorted(hits, key=lambda h: (-(h.rerank_score or 0.0), h.chunk_id))[:top_k]
