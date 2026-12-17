"""Step 1 of ingestion: download a registered source, hash it and version it.

A new ``document_version`` is created only when the content hash changes, so
re-running on an unchanged source writes nothing.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import httpx
import psycopg

from coa import __version__

USER_AGENT = f"coa-evidence-atlas/{__version__} (+https://github.com/CarlosGutierrezMartin/COA)"


class IngestRefused(RuntimeError):
    """The source may not be ingested (unknown, unverified licence or not redistributable)."""


@dataclass(frozen=True)
class SourceInfo:
    id: str
    url: str
    format: str | None
    classification: str
    redistribution_allowed: bool
    licence_verified: bool


@dataclass(frozen=True)
class DownloadResult:
    source_id: str
    version_id: int
    sha256: str
    path: Path
    created: bool


def get_source(conn: psycopg.Connection, source_id: str) -> SourceInfo:
    row = conn.execute(
        """select id, coalesce(download_url, url), format, classification,
                  redistribution_allowed, licence_verified
           from sources where id = %s""",
        (source_id,),
    ).fetchone()
    if row is None:
        raise IngestRefused(
            f"Source '{source_id}' is not in the database. Add it to registry/sources.yaml "
            "and run `coa registry sync`."
        )
    return SourceInfo(*row)


def check_ingestable(src: SourceInfo) -> None:
    if not src.licence_verified:
        raise IngestRefused(f"Source '{src.id}': licence not verified; refusing to ingest.")
    if not src.redistribution_allowed or src.classification == "P2_public_restricted":
        raise IngestRefused(
            f"Source '{src.id}' is {src.classification} and not redistributable: "
            "only metadata and links are kept, its text is never ingested."
        )


def fetch(url: str, timeout: float = 120.0) -> tuple[bytes, str | None]:
    with httpx.Client(
        follow_redirects=True, timeout=timeout, headers={"User-Agent": USER_AGENT}
    ) as client:
        resp = client.get(url)
        resp.raise_for_status()
        return resp.content, resp.headers.get("content-type")


def store(data: bytes, data_dir: Path, source_id: str, ext: str) -> tuple[str, Path]:
    sha = hashlib.sha256(data).hexdigest()
    path = data_dir / "raw" / source_id / f"{sha}.{ext}"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return sha, path


def register_version(
    conn: psycopg.Connection, src: SourceInfo, sha: str, size: int, content_type: str | None, path: Path
) -> tuple[int, bool]:
    with conn.transaction():
        doc_id = conn.execute(
            """insert into documents (source_id, url) values (%s, %s)
               on conflict (source_id, url) do update set url = excluded.url
               returning id""",
            (src.id, src.url),
        ).fetchone()[0]
        row = conn.execute(
            """insert into document_versions (document_id, sha256, byte_size, content_type, storage_path)
               values (%s, %s, %s, %s, %s)
               on conflict (document_id, sha256) do nothing
               returning id""",
            (doc_id, sha, size, content_type, str(path)),
        ).fetchone()
        if row:
            return row[0], True
        existing = conn.execute(
            "select id from document_versions where document_id = %s and sha256 = %s",
            (doc_id, sha),
        ).fetchone()[0]
        return existing, False


def download(
    conn: psycopg.Connection,
    source_id: str,
    data_dir: Path,
    *,
    local_file: Path | None = None,
    fetcher=fetch,
) -> DownloadResult:
    src = get_source(conn, source_id)
    check_ingestable(src)
    if local_file is not None:
        data, ctype = local_file.read_bytes(), None
    else:
        data, ctype = fetcher(src.url)
    ext = (src.format or "bin").lower()
    if ext == "pdf" and not data.startswith(b"%PDF"):
        raise IngestRefused(
            f"Source '{src.id}': expected a PDF from {src.url} but got {ctype or 'unknown content'}. "
            "If the site blocks automated downloads, download it in a browser and pass --file."
        )
    sha, path = store(data, data_dir, src.id, ext)
    version_id, created = register_version(conn, src, sha, len(data), ctype, path)
    return DownloadResult(src.id, version_id, sha, path, created)
