"""Sync registry/instruments.yaml into licensors, instruments, usage_rights and aliases."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import psycopg
import yaml

from coa.instruments.normalize import normalize, slug
from coa.registry.sync import RegistryInvalid
from coa.registry.validate import validate


@dataclass
class InstrumentSyncResult:
    changed: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)


def load_instruments(root: Path) -> list[dict]:
    with (root / "registry" / "instruments.yaml").open(encoding="utf-8") as fh:
        return (yaml.safe_load(fh) or {}).get("instruments", [])


def aliases_for(ins: dict) -> list[str]:
    names = [ins.get("acronym"), ins.get("name"), *(ins.get("aliases") or [])]
    seen, out = set(), []
    for n in names:
        if n and normalize(n) not in seen:
            seen.add(normalize(n))
            out.append(n)
    return out


def _j(o) -> str:
    return json.dumps(o, sort_keys=True, default=lambda x: x.isoformat() if isinstance(x, date) else str(x))


def sync_instruments(conn: psycopg.Connection, root: Path) -> InstrumentSyncResult:
    errors = validate(root)
    if errors:
        raise RegistryInvalid("Registry is invalid; fix it before syncing:\n" + "\n".join(errors))
    result = InstrumentSyncResult()
    with conn.transaction():
        for ins in load_instruments(root):
            iid = ins["id"]
            entry = _j(ins)
            current = conn.execute("select registry_entry::text from instruments where id = %s", (iid,)).fetchone()
            if current and json.loads(current[0]) == json.loads(entry):
                result.unchanged.append(iid)
                continue
            licensor_id = None
            if ins.get("licensor"):
                licensor_id = slug(ins["licensor"])
                conn.execute(
                    """insert into licensors (id, name) values (%s, %s)
                       on conflict (id) do update set name = excluded.name""",
                    (licensor_id, ins["licensor"]),
                )
            conn.execute(
                """insert into instruments (id, acronym, name, coa_type, licensor_id, source_ids, registry_entry)
                   values (%s, %s, %s, %s, %s, %s, %s)
                   on conflict (id) do update set acronym = excluded.acronym, name = excluded.name,
                       coa_type = excluded.coa_type, licensor_id = excluded.licensor_id,
                       source_ids = excluded.source_ids, registry_entry = excluded.registry_entry,
                       synced_at = now()""",
                (iid, ins.get("acronym"), ins.get("name"), ins["coa_type"], licensor_id,
                 ins.get("source_ids") or [], entry),
            )
            lic = ins.get("licence") or {}
            conn.execute(
                """insert into usage_rights (instrument_id, verified, licence_type, commercial_use,
                       redistribution_allowed, terms_url, verified_on, unverified_reason)
                   values (%s, %s, %s, %s, %s, %s, %s, %s)
                   on conflict (instrument_id) do update set verified = excluded.verified,
                       licence_type = excluded.licence_type, commercial_use = excluded.commercial_use,
                       redistribution_allowed = excluded.redistribution_allowed,
                       terms_url = excluded.terms_url, verified_on = excluded.verified_on,
                       unverified_reason = excluded.unverified_reason""",
                (iid, bool(lic.get("verified")), lic.get("type"), lic.get("commercial_use"),
                 lic.get("redistribution_allowed"), lic.get("terms_url"), lic.get("verified_on"),
                 lic.get("unverified_reason")),
            )
            conn.execute("delete from instrument_aliases where instrument_id = %s", (iid,))
            for alias in aliases_for(ins):
                conn.execute(
                    "insert into instrument_aliases (instrument_id, alias, normalized) values (%s, %s, %s)",
                    (iid, alias, normalize(alias)),
                )
            result.changed.append(iid)
    return result
