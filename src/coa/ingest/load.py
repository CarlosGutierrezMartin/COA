"""Step 5 of ingestion: load a version's chunks and vectors in one transaction.

Loading marks the previous current version of the same document as superseded.
Re-loading an already loaded version does nothing.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

import psycopg

from coa.ingest.chunk import ChunkRecord
from coa.ingest.embed import EmbeddingSet


@dataclass(frozen=True)
class LoadResult:
    version_id: int
    inserted: int
    superseded: list[int]
    skipped: bool


def load_version(
    conn: psycopg.Connection, version_id: int, records: list[ChunkRecord], emb: EmbeddingSet
) -> LoadResult:
    if len(records) != len(emb.vectors):
        raise RuntimeError(f"{len(records)} chunks but {len(emb.vectors)} vectors")
    with conn.transaction():
        row = conn.execute(
            """select v.status, v.document_id, s.classification, s.redistribution_allowed
               from document_versions v
               join documents d on d.id = v.document_id
               join sources s on s.id = d.source_id
               where v.id = %s for update of v""",
            (version_id,),
        ).fetchone()
        if row is None:
            raise RuntimeError(f"Unknown document version {version_id}")
        status, document_id, classification, redistributable = row
        if status == "loaded":
            return LoadResult(version_id, 0, [], skipped=True)
        if not redistributable:
            raise RuntimeError("Refusing to store text of a non-redistributable source")
        with conn.cursor() as cur:
            cur.executemany(
                """insert into chunks (version_id, chunk_index, text, section_path, section_title,
                       page, page_end, bbox, classification, redistribution_allowed, content_hash,
                       token_count, coa_types, embedding, embedding_model, embedding_revision,
                       embedding_device)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                [
                    (version_id, r.chunk_index, r.text, r.section_path, r.section_title, r.page,
                     r.page_end, json.dumps(r.bbox), classification, redistributable,
                     r.content_hash, r.token_count, r.coa_types, emb.vectors[i], emb.model,
                     emb.revision, emb.device)
                    for i, r in enumerate(records)
                ],
            )
        superseded = [
            r[0]
            for r in conn.execute(
                """update document_versions set superseded_at = now(), superseded_by = %s
                   where document_id = %s and id <> %s and superseded_at is null and status = 'loaded'
                   returning id""",
                (version_id, document_id, version_id),
            ).fetchall()
        ]
        conn.execute(
            "update document_versions set status = 'loaded', loaded_at = now() where id = %s",
            (version_id,),
        )
    return LoadResult(version_id, len(records), superseded, skipped=False)
