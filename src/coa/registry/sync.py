"""Upsert registry/sources.yaml into the ``sources`` table.

Idempotent: a row is only written when its content differs, so running it twice
reports zero changes the second time.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import psycopg
import yaml

from coa.registry.validate import validate

COLUMNS = (
    "id", "title", "issuer", "source_type", "jurisdiction", "status", "url", "download_url",
    "format", "phase", "publication_date", "classification", "licence_summary",
    "licence_terms_url", "redistribution_allowed", "attribution_required", "licence_verified",
    "verified_on", "registry_entry",
)


class RegistryInvalid(RuntimeError):
    pass


@dataclass
class SyncResult:
    inserted: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)

    @property
    def changed(self) -> int:
        return len(self.inserted) + len(self.updated)


def _json_default(o):
    if isinstance(o, date):
        return o.isoformat()
    raise TypeError(type(o))


def load_sources(root: Path) -> list[dict]:
    with (root / "registry" / "sources.yaml").open(encoding="utf-8") as fh:
        return (yaml.safe_load(fh) or {}).get("sources", [])


def to_row(s: dict) -> dict:
    lic = s.get("licence") or {}
    pub = s.get("publication_date") or s.get("effective_date")
    return {
        "id": s["id"],
        "title": s["title"],
        "issuer": s["issuer"],
        "source_type": s["source_type"],
        "jurisdiction": s.get("jurisdiction"),
        "status": s.get("status"),
        "url": s["url"],
        "download_url": s.get("download_url"),
        "format": s.get("format"),
        "phase": s.get("phase"),
        "publication_date": str(pub) if pub is not None else None,
        "classification": s["classification"],
        "licence_summary": lic.get("summary"),
        "licence_terms_url": lic["terms_url"],
        "redistribution_allowed": bool(lic["redistribution_allowed"]),
        "attribution_required": bool(lic.get("attribution_required", False)),
        "licence_verified": bool(lic.get("verified", False)),
        "verified_on": s.get("verified_on"),
        "registry_entry": json.dumps(s, default=_json_default, sort_keys=True),
    }


def sync_sources(conn: psycopg.Connection, root: Path) -> SyncResult:
    errors = validate(root)
    if errors:
        raise RegistryInvalid("Registry is invalid; fix it before syncing:\n" + "\n".join(errors))
    result = SyncResult()
    cols = ", ".join(COLUMNS)
    vals = ", ".join(f"%({c})s" for c in COLUMNS)
    updates = ", ".join(f"{c} = excluded.{c}" for c in COLUMNS if c != "id")
    distinct = " or ".join(f"sources.{c} is distinct from excluded.{c}" for c in COLUMNS if c != "id")
    sql = f"""
        insert into sources ({cols}) values ({vals})
        on conflict (id) do update set {updates}, synced_at = now()
        where {distinct}
        returning (xmax = 0) as inserted
    """
    with conn.transaction():
        for s in load_sources(root):
            row = conn.execute(sql, to_row(s)).fetchone()
            if row is None:
                result.unchanged.append(s["id"])
            elif row[0]:
                result.inserted.append(s["id"])
            else:
                result.updated.append(s["id"])
    return result
