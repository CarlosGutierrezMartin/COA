"""Load the synthetic fixture corpus through the real download and load steps."""
from __future__ import annotations

import hashlib
from pathlib import Path

import yaml

from coa.ingest.chunk import ChunkRecord
from coa.ingest.download import download
from coa.ingest.embed import embed_records
from coa.ingest.load import load_version
from coa.ingest.tag import coa_types
from coa.registry.sync import sync_sources

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def fixture_records(passages: list[dict]) -> list[ChunkRecord]:
    out = []
    for i, p in enumerate(passages):
        text = p["text"].strip()
        out.append(
            ChunkRecord(
                chunk_index=i, text=text, embed_text=" > ".join(p["section"]) + "\n" + text,
                section_path=p["section"], page=p["page"], page_end=p["page"],
                bbox=[{"page": p["page"], "l": 72, "t": 700, "r": 540, "b": 600, "origin": "BOTTOMLEFT"}],
                content_hash=hashlib.sha256(text.encode()).hexdigest(), token_count=len(text.split()),
                coa_types=coa_types(text),
            )
        )
    return out


def load_fixture_corpus(conn, data_dir: Path, embedder) -> dict[str, int]:
    sync_sources(conn, ROOT)
    corpus = yaml.safe_load((HERE / "fixtures" / "corpus.yaml").read_text())
    versions = {}
    for source_id, passages in corpus.items():
        pdf = data_dir / f"{source_id}.pdf"
        pdf.write_bytes(b"%PDF-1.7 fixture " + source_id.encode())
        dl = download(conn, source_id, data_dir, local_file=pdf)
        records = fixture_records(passages)
        load_version(conn, dl.version_id, records, embed_records([r.embed_text for r in records], embedder))
        versions[source_id] = dl.version_id
    return versions
