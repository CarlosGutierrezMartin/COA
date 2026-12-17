"""Ingestion pipeline: download -> parse -> chunk -> embed -> load.

Each step reads the previous step's output from ``<data_dir>/cache/<source>/<sha256>/``
and is idempotent: everything is keyed by the content hash.
"""
from __future__ import annotations

import json

from dataclasses import dataclass
from pathlib import Path

import psycopg

from coa.ingest.chunk import (
    CHUNKER_VERSION,
    ChunkRecord,
    chunk_document,
    embedding_tokenizer,
    read_jsonl,
    write_jsonl,
)
from coa.ingest import embed as embed_mod
from coa.ingest.download import DownloadResult, download
from coa.ingest.load import LoadResult, load_version
from coa.ingest.parse import parse


@dataclass(frozen=True)
class VersionRef:
    source_id: str
    version_id: int
    sha256: str
    raw_path: Path
    status: str
    chunker_version: str | None = None

    def cache_dir(self, data_dir: Path) -> Path:
        return data_dir / "cache" / self.source_id / self.sha256


def latest_version(conn: psycopg.Connection, source_id: str, data_dir: Path) -> VersionRef:
    row = conn.execute(
        """select v.id, v.sha256, v.storage_path, v.status, v.chunker_version
           from document_versions v join documents d on d.id = v.document_id
           where d.source_id = %s
           order by v.retrieved_at desc, v.id desc limit 1""",
        (source_id,),
    ).fetchone()
    if row is None:
        raise RuntimeError(f"No downloaded version for '{source_id}'. Run the download step first.")
    vid, sha, storage, status, chunker = row
    raw = Path(storage) if storage and Path(storage).exists() else None
    if raw is None:
        matches = sorted((data_dir / "raw" / source_id).glob(f"{sha}.*"))
        raw = matches[0] if matches else Path(storage or "")
    return VersionRef(source_id, vid, sha, raw, status, chunker)


def step_download(conn, source_id: str, data_dir: Path, local_file: Path | None = None) -> DownloadResult:
    return download(conn, source_id, data_dir, local_file=local_file)


def step_parse(conn, ref: VersionRef, data_dir: Path, max_tokens: int, tokenizer=None) -> list[ChunkRecord]:
    """Parse with Docling and chunk; writes chunks.jsonl to the cache."""
    cache = ref.cache_dir(data_dir)
    chunks_path = cache / "chunks.jsonl"
    meta_path = cache / "parse_meta.json"
    meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    if chunks_path.exists() and meta.get("chunker_version", "1") == CHUNKER_VERSION:
        records = read_jsonl(chunks_path)
    else:
        # New version, or chunks from an older chunker: (re)chunk the cached parse and
        # drop vectors computed for the old chunks.
        for stale in ("embeddings.npy", "embeddings.json"):
            (cache / stale).unlink(missing_ok=True)
        if not ref.raw_path.exists() and not (cache / "docling.json").exists():
            raise RuntimeError(f"Raw file for {ref.source_id} ({ref.sha256[:12]}) not found; re-run download.")
        result = parse(ref.raw_path, cache)
        records = chunk_document(result.document, tokenizer or embedding_tokenizer(max_tokens))
        write_jsonl(records, chunks_path)
        meta_path.write_text(json.dumps({"page_count": result.page_count, "parser_version": result.parser_version,
                                         "chunker_version": CHUNKER_VERSION}))
    # Recorded on every run, cached or not, so a version registered after the
    # cache was written still gets its parse metadata.
    if meta_path.exists():
        meta = json.loads(meta_path.read_text())
        with conn.transaction():
            conn.execute(
                """update document_versions set page_count = %s, parser = 'docling', parser_version = %s
                   where id = %s and page_count is distinct from %s""",
                (meta["page_count"], meta["parser_version"], ref.version_id, meta["page_count"]),
            )
    return records


def step_embed(ref: VersionRef, data_dir: Path, embedder_factory=None) -> embed_mod.EmbeddingSet:
    """Embed the cached chunks (contextualised text); writes embeddings.npy to the cache.

    ``embedder_factory`` is only called when vectors are missing, so a cached run
    never loads the model.
    """
    cache = ref.cache_dir(data_dir)
    chunks_path = cache / "chunks.jsonl"
    if not chunks_path.exists():
        raise RuntimeError(f"No chunks for {ref.source_id} ({ref.sha256[:12]}); run the parse step first.")
    records = read_jsonl(chunks_path)
    cached = embed_mod.load(cache)
    if cached is not None and len(cached.vectors) == len(records):
        return cached
    embedder = (embedder_factory or embed_mod.BgeM3Embedder)()
    es = embed_mod.embed_records([r.embed_text for r in records], embedder)
    embed_mod.save(es, cache)
    return es


def step_load(conn, ref: VersionRef, data_dir: Path) -> LoadResult:
    cache = ref.cache_dir(data_dir)
    if ref.status == "loaded" and ref.chunker_version == CHUNKER_VERSION:
        return LoadResult(ref.version_id, 0, [], skipped=True)
    es = embed_mod.load(cache)
    if es is None:
        raise RuntimeError(f"No embeddings for {ref.source_id} ({ref.sha256[:12]}); run the embed step first.")
    return load_version(conn, ref.version_id, read_jsonl(cache / "chunks.jsonl"), es, CHUNKER_VERSION)
