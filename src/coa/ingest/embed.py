"""Step 4 of ingestion: dense embeddings with BAAI/bge-m3 at a pinned revision.

The model id, revision and device are stored with every vector: GPU and CPU
embeddings can differ in the last decimals, so the device is part of lineage.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np

from coa.config import EMBEDDING_DIM, EMBEDDING_MODEL, EMBEDDING_REVISION


class Embedder(Protocol):
    model: str
    revision: str
    device: str

    def embed(self, texts: list[str]) -> np.ndarray: ...


def pick_device(preferred: str | None = None) -> str:
    if preferred:
        return preferred
    try:
        import torch

        if torch.cuda.is_available():
            return "cuda"
    except ImportError:
        pass
    return "cpu"


class BgeM3Embedder:
    """Dense bge-m3 vectors (1024 dims, L2-normalised) via sentence-transformers."""

    model = EMBEDDING_MODEL
    revision = EMBEDDING_REVISION

    def __init__(self, device: str | None = None, batch_size: int | None = None):
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:  # pragma: no cover - optional extra
            raise RuntimeError(f"Embeddings need the ml extra (uv sync --extra ml): {exc}") from exc
        self.device = pick_device(device)
        self.batch_size = batch_size or (32 if self.device == "cuda" else 8)
        self._model = SentenceTransformer(self.model, revision=self.revision, device=self.device)

    def embed(self, texts: list[str]) -> np.ndarray:
        vecs = self._model.encode(
            texts,
            batch_size=self.batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=len(texts) > 50,
        )
        return np.asarray(vecs, dtype=np.float32)


class HashingEmbedder:
    """Deterministic bag-of-words hashing vectors for tests and the CI fixture corpus.

    Not a semantic model: it only lets the pipeline, SQL and QC run without
    downloading bge-m3. Rows embedded with it are labelled as such.
    """

    model = "test/hashing-bow"
    revision = "1"
    device = "cpu"

    def embed(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), EMBEDDING_DIM), dtype=np.float32)
        for i, t in enumerate(texts):
            for tok in re.findall(r"[a-z0-9]+", t.lower()):
                h = int.from_bytes(hashlib.md5(tok.encode()).digest()[:4], "little")
                out[i, h % EMBEDDING_DIM] += 1.0
            n = np.linalg.norm(out[i])
            if n:
                out[i] /= n
        return out


@dataclass(frozen=True)
class EmbeddingSet:
    vectors: np.ndarray
    model: str
    revision: str
    device: str


def embed_records(texts: list[str], embedder: Embedder) -> EmbeddingSet:
    vecs = embedder.embed(texts)
    if vecs.shape != (len(texts), EMBEDDING_DIM):
        raise RuntimeError(f"Expected {len(texts)}x{EMBEDDING_DIM} embeddings, got {vecs.shape}")
    if not np.isfinite(vecs).all():
        raise RuntimeError("Embeddings contain NaN or infinite values")
    return EmbeddingSet(vecs, embedder.model, embedder.revision, embedder.device)


def save(es: EmbeddingSet, cache_dir: Path) -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    np.save(cache_dir / "embeddings.npy", es.vectors)
    (cache_dir / "embeddings.json").write_text(
        json.dumps({"model": es.model, "revision": es.revision, "device": es.device}), encoding="utf-8"
    )


def load(cache_dir: Path) -> EmbeddingSet | None:
    npy, meta = cache_dir / "embeddings.npy", cache_dir / "embeddings.json"
    if not (npy.exists() and meta.exists()):
        return None
    m = json.loads(meta.read_text(encoding="utf-8"))
    return EmbeddingSet(np.load(npy), m["model"], m["revision"], m["device"])
