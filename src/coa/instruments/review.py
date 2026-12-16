"""Review queue: export pending links to CSV, import a person's decisions."""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

import psycopg

EXPORT_COLUMNS = [
    "text_sha256", "instrument_id", "decision", "note",
    "method", "confidence", "matched_text", "field", "text", "example_nct_id", "trials",
]
DECISIONS = {"accepted", "rejected"}


def export_pending(conn: psycopg.Connection, path: Path) -> int:
    """One row per (text, instrument) pair awaiting review; fill in ``decision``."""
    rows = conn.execute(
        """select l.text_sha256, l.instrument_id, l.method, max(l.confidence), min(l.matched_text),
                  min(l.field),
                  min(case when l.field = 'measure' then o.measure else o.description end),
                  min(l.nct_id), count(distinct l.nct_id)
           from outcome_instrument_links l
           join trial_outcomes o using (nct_id, kind, position)
           where l.review_status = 'pending'
           group by l.text_sha256, l.instrument_id, l.method
           order by max(l.confidence) desc, l.instrument_id"""
    ).fetchall()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(EXPORT_COLUMNS)
        for sha, iid, method, c, span, fld, text, nct, n in rows:
            w.writerow([sha, iid, "", "", method, f"{float(c):.3f}", span, fld, text, nct, n])
    return len(rows)


class ReviewFileError(ValueError):
    pass


@dataclass
class ImportResult:
    recorded: int = 0
    skipped_blank: int = 0
    errors: list[str] = field(default_factory=list)


def import_decisions(conn: psycopg.Connection, path: Path, reviewer: str) -> ImportResult:
    """Record decisions from a filled-in export. Blank decisions are skipped.

    The whole file is checked first; if any row is invalid nothing is written.
    """
    if not reviewer.strip():
        raise ReviewFileError("a reviewer name is required")
    res = ImportResult()
    todo = []
    known = {r[0] for r in conn.execute("select id from instruments").fetchall()}
    with path.open(newline="", encoding="utf-8") as fh:
        for i, row in enumerate(csv.DictReader(fh), start=2):
            d = (row.get("decision") or "").strip().lower()
            if not d:
                res.skipped_blank += 1
                continue
            if d not in DECISIONS:
                res.errors.append(f"line {i}: decision must be accepted or rejected, got {d!r}")
            if row.get("instrument_id") not in known:
                res.errors.append(f"line {i}: unknown instrument {row.get('instrument_id')!r}")
            if len(row.get("text_sha256") or "") != 64:
                res.errors.append(f"line {i}: bad text_sha256")
            todo.append((row.get("text_sha256"), row.get("instrument_id"), d, reviewer, (row.get("note") or None)))
    if res.errors:
        raise ReviewFileError("\n".join(res.errors))
    with conn.transaction():
        for t in todo:
            conn.execute(
                """insert into resolution_decisions (text_sha256, instrument_id, decision, reviewer, note)
                   values (%s, %s, %s, %s, %s)
                   on conflict (text_sha256, instrument_id) do update set
                     decision = excluded.decision, reviewer = excluded.reviewer,
                     note = excluded.note, decided_at = now()""", t)
            # Apply at once; the next resolve run keeps it.
            conn.execute(
                """update outcome_instrument_links set review_status = %s
                   where text_sha256 = %s and instrument_id = %s""", (t[2], t[0], t[1]))
            res.recorded += 1
    conn.commit()
    return res
