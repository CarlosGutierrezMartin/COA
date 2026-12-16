"""Read-side queries for ``coa instruments`` and ``coa trials``."""
from __future__ import annotations

from dataclasses import dataclass

import psycopg


@dataclass(frozen=True)
class InstrumentRow:
    id: str
    label: str
    coa_type: str
    licensor: str | None
    licence: str  # "verified: ..." or "unverified"
    primary_trials: int
    secondary_trials: int
    any_trials: int
    pending: int


def instrument_rows(conn: psycopg.Connection) -> list[InstrumentRow]:
    rows = conn.execute(
        """
        select i.id, coalesce(i.acronym, i.name), i.coa_type, l.name,
               u.verified, u.licence_type, u.redistribution_allowed,
               count(distinct r.nct_id) filter (where r.kind = 'primary'),
               count(distinct r.nct_id) filter (where r.kind = 'secondary'),
               count(distinct r.nct_id),
               (select count(*) from outcome_instrument_links p
                 where p.instrument_id = i.id and p.review_status = 'pending')
        from instruments i
        left join licensors l on l.id = i.licensor_id
        left join usage_rights u on u.instrument_id = i.id
        left join resolved_outcome_instruments r on r.instrument_id = i.id
        group by i.id, i.acronym, i.name, i.coa_type, l.name, u.verified, u.licence_type, u.redistribution_allowed
        order by count(distinct r.nct_id) desc, i.id
        """
    ).fetchall()
    out = []
    for iid, label, typ, licensor, verified, ltype, redis, p, s, a, pend in rows:
        if verified:
            licence = f"verified: {ltype or 'see terms'}; items {'redistributable' if redis else 'not redistributable'}"
        else:
            licence = "unverified (no licence claim shown)"
        out.append(InstrumentRow(iid, label, typ, licensor, licence, p, s, a, pend))
    return out


@dataclass(frozen=True)
class TrialOutcomeRow:
    nct_id: str
    brief_title: str
    kind: str
    measure: str
    time_frame: str | None
    method: str
    review_status: str


def trials_for_instrument(conn: psycopg.Connection, instrument_id: str) -> list[TrialOutcomeRow]:
    rows = conn.execute(
        """select r.nct_id, t.brief_title, r.kind, r.measure, r.time_frame, r.method, r.review_status
           from resolved_outcome_instruments r join trials t using (nct_id)
           where r.instrument_id = %s
           order by r.nct_id, r.kind, r.position""",
        (instrument_id,),
    ).fetchall()
    return [TrialOutcomeRow(*r) for r in rows]


def data_freshness(conn: psycopg.Connection) -> tuple[int, str | None]:
    n, last = conn.execute("select count(*), max(processed_at)::date::text from trials").fetchone()
    return n, last
