"""Ingestion pipeline: download -> parse -> chunk -> embed -> load.

Each step reads the previous step's output from ``<data_dir>/cache/<source>/<sha256>/``
and is idempotent: everything is keyed by the content hash.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import psycopg

from coa.ingest.chunk import ChunkRecord, chunk_document, embedding_tokenizer, read_jsonl, write_jsonl
from coa.ingest.download import DownloadResult, download
from coa.ingest.parse import parse


@dataclass(frozen=True)
class VersionRef:
    source_id: str
    version_id: int
    sha256: str
    raw_path: Path
    status: str

    def cache_dir(self, data_dir: Path) -> Path:
        return data_dir / "cache" / self.source_id / self.sha256


def latest_version(conn: psycopg.Connection, source_id: str, data_dir: Path) -> VersionRef:
    row = conn.execute(
        """select v.id, v.sha256, v.storage_path, v.status
           from document_versions v join documents d on d.id = v.document_id
           where d.source_id = %s
           order by v.retrieved_at desc, v.id desc limit 1""",
        (source_id,),
    ).fetchone()
    if row is None:
        raise RuntimeError(f"No downloaded version for '{source_id}'. Run the download step first.")
    vid, sha, storage, status = row
    raw = Path(storage) if storage and Path(storage).exists() else None
    if raw is None:
        matches = sorted((data_dir / "raw" / source_id).glob(f"{sha}.*"))
        raw = matches[0] if matches else Path(storage or "")
    return VersionRef(source_id, vid, sha, raw, status)


def step_download(conn, source_id: str, data_dir: Path, local_file: Path | None = None) -> DownloadResult:
    return download(conn, source_id, data_dir, local_file=local_file)


def step_parse(conn, ref: VersionRef, data_dir: Path, max_tokens: int, tokenizer=None) -> list[ChunkRecord]:
    """Parse with Docling and chunk; writes chunks.jsonl to the cache."""
    cache = ref.cache_dir(data_dir)
    chunks_path = cache / "chunks.jsonl"
    if chunks_path.exists():
        return read_jsonl(chunks_path)
    if not ref.raw_path.exists():
        raise RuntimeError(f"Raw file for {ref.source_id} ({ref.sha256[:12]}) not found; re-run download.")
    result = parse(ref.raw_path, cache)
    records = chunk_document(result.document, tokenizer or embedding_tokenizer(max_tokens))
    write_jsonl(records, chunks_path)
    with conn.transaction():
        conn.execute(
            "update document_versions set page_count = %s, parser = 'docling', parser_version = %s where id = %s",
            (result.page_count, result.parser_version, ref.version_id),
        )
    return records
