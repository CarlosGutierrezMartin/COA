"""Step 3 of ingestion: structure- and token-aware chunking with Docling's HybridChunker.

Tables are serialised as Markdown so that, when a long table is split, every
chunk repeats the header row. Each chunk keeps its section path, page range and
the bounding boxes of the items it came from.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from docling_core.transforms.chunker.hierarchical_chunker import (
    ChunkingDocSerializer,
    ChunkingSerializerProvider,
)
from docling_core.transforms.chunker.hybrid_chunker import HybridChunker
from docling_core.transforms.chunker.tokenizer.base import BaseTokenizer
from docling_core.transforms.serializer.markdown import MarkdownTableSerializer
from docling_core.types.doc import DoclingDocument

from coa.config import EMBEDDING_MODEL, EMBEDDING_REVISION
from coa.ingest.clean import clean_document, is_personal_section, redact_emails
from coa.ingest.tag import coa_types


FRONT_MATTER = "Front matter"
# Bump when chunking output changes; loaded versions with an older value are re-chunked.
# 1: HybridChunker on the parsed document. 2: running headers and line numbers removed
# first; author, affiliation, interest and acknowledgement sections dropped; emails redacted.
CHUNKER_VERSION = "2"


class ChunkingError(RuntimeError):
    pass


@dataclass
class ChunkRecord:
    chunk_index: int
    text: str
    embed_text: str
    section_path: list[str]
    page: int
    page_end: int
    bbox: list[dict[str, Any]]
    content_hash: str
    token_count: int
    coa_types: list[str] = field(default_factory=list)

    @property
    def section_title(self) -> str:
        return " > ".join(self.section_path)


class _MarkdownTables(ChunkingSerializerProvider):
    def get_serializer(self, doc: DoclingDocument) -> ChunkingDocSerializer:
        return ChunkingDocSerializer(doc=doc, table_serializer=MarkdownTableSerializer())


def embedding_tokenizer(max_tokens: int) -> BaseTokenizer:
    """The bge-m3 tokenizer at the pinned revision (downloaded from Hugging Face once)."""
    from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer
    from transformers import AutoTokenizer

    tok = AutoTokenizer.from_pretrained(EMBEDDING_MODEL, revision=EMBEDDING_REVISION)
    return HuggingFaceTokenizer(tokenizer=tok, max_tokens=max_tokens)


def chunk_document(doc: DoclingDocument, tokenizer: BaseTokenizer) -> list[ChunkRecord]:
    clean_document(doc)
    chunker = HybridChunker(tokenizer=tokenizer, serializer_provider=_MarkdownTables())
    records: list[ChunkRecord] = []
    seen: set[str] = set()
    for chunk in chunker.chunk(doc):
        headings = list(chunk.meta.headings or []) or [FRONT_MATTER]
        if is_personal_section(headings):
            continue
        text = redact_emails(chunk.text.strip())
        if not text:
            continue
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if digest in seen:
            # Repeated boilerplate (running headers, footers): keep the first occurrence.
            continue
        seen.add(digest)
        boxes = []
        for item in chunk.meta.doc_items:
            for prov in item.prov or []:
                b = prov.bbox
                boxes.append({"page": prov.page_no, "l": b.l, "t": b.t, "r": b.r, "b": b.b,
                              "origin": b.coord_origin.value})
        pages = sorted({b["page"] for b in boxes})
        if not pages:
            raise ChunkingError(f"Chunk without page provenance: {text[:80]!r}")
        embed_text = redact_emails(chunker.contextualize(chunk=chunk))
        records.append(
            ChunkRecord(
                chunk_index=len(records),
                text=text,
                embed_text=embed_text,
                # Text before the first heading (cover, preamble) gets an explicit label
                # so every chunk has a section path.
                section_path=headings,
                page=pages[0],
                page_end=pages[-1],
                bbox=boxes,
                content_hash=digest,
                token_count=tokenizer.count_tokens(embed_text),
                coa_types=coa_types(embed_text),
            )
        )
    if not records:
        raise ChunkingError("Document produced no chunks.")
    return records


def write_jsonl(records: list[ChunkRecord], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(asdict(r), ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[ChunkRecord]:
    with path.open(encoding="utf-8") as fh:
        return [ChunkRecord(**json.loads(line)) for line in fh if line.strip()]
