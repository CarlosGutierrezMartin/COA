"""Read-only tools the agent may call. The harness, not the model, executes them."""
from __future__ import annotations

from typing import Any, Protocol

import psycopg

from coa.search.retrieve import Retriever


class ToolExecutor(Protocol):
    def run(self, name: str, args: dict[str, Any]) -> dict[str, Any]: ...


def _passage_row(conn: psycopg.Connection, chunk_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        """select c.id, c.text, c.section_path, c.page, c.page_end, c.bbox, c.classification,
                  d.source_id, s.title, s.issuer, s.url, v.id, v.sha256, v.retrieved_at
           from public_chunks c
           join document_versions v on v.id = c.version_id
           join documents d on d.id = v.document_id
           join sources s on s.id = d.source_id
           where c.id = %s""",
        (chunk_id,),
    ).fetchone()
    if row is None:
        return None
    (cid, text, section, page, page_end, bbox, cls, source_id, title, issuer, url, vid, sha, retrieved) = row
    return {
        "chunk_id": cid, "text": text, "section_path": section, "page": page, "page_end": page_end,
        "bbox": bbox, "classification": cls, "source_id": source_id, "source_title": title,
        "issuer": issuer, "url": url, "version_id": vid, "version_sha256": sha,
        "retrieved_at": retrieved.date().isoformat(),
    }


class DbTools:
    """Tools backed by the database. Only current P1 passages are reachable
    (``public_chunks``): v0.1 has a single public role."""

    def __init__(self, conn: psycopg.Connection, retriever: Retriever):
        self.conn = conn
        self.retriever = retriever

    def run(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "search_evidence":
            res = self.retriever.search(
                self.conn, args["query"], coa_type=args.get("coa_type"), sources=args.get("sources")
            )
            passages = []
            for h in res.hits:
                info = _passage_row(self.conn, h.chunk_id)
                if info is None:  # not public
                    continue
                info.pop("bbox", None)
                info["score"] = round(h.rerank_score if h.rerank_score is not None else h.score, 4)
                passages.append(info)
            return {"passages": passages}
        if name == "get_passage":
            info = _passage_row(self.conn, int(args["chunk_id"]))
            if info is None:
                return {"error": f"chunk_id {args['chunk_id']} not found or not accessible"}
            return {"passage": info}
        raise KeyError(name)
