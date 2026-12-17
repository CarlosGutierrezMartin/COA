"""ClinicalTrials.gov API v2 ingestion: phase 3 interventional breast cancer trials.

Terms of use (registry/sources.yaml, source ctgov-api-v2) ask users
of the data to attribute the source, show the date the data were processed and
state any modification. ``ATTRIBUTION`` and ``MODIFICATIONS`` are the text we
show; ``trials.processed_at`` is the processing date.
"""
from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date

import httpx
import psycopg

API_URL = "https://clinicaltrials.gov/api/v2/studies"
QUERY = {
    "query.cond": "breast cancer",
    "filter.advanced": "AREA[Phase]PHASE3 AND AREA[StudyType]INTERVENTIONAL",
}
ATTRIBUTION = "Source: ClinicalTrials.gov, U.S. National Library of Medicine (https://clinicaltrials.gov)."
MODIFICATIONS = (
    "Only the identification, status, sponsor, conditions, design and outcomes "
    "modules of each record are kept; contact and location details and posted "
    "results are dropped. Outcome measures are stored verbatim."
)
# Protocol modules kept. contactsLocationsModule (names, phones, e-mails) and
# responsibleParty (investigator names) are deliberately absent.
KEPT_MODULES = (
    "identificationModule",
    "statusModule",
    "conditionsModule",
    "designModule",
    "outcomesModule",
)
OUTCOME_KINDS = (("primaryOutcomes", "primary"), ("secondaryOutcomes", "secondary"), ("otherOutcomes", "other"))


class TrialParseError(ValueError):
    pass


@dataclass(frozen=True)
class Outcome:
    kind: str
    position: int
    measure: str
    description: str | None
    time_frame: str | None


@dataclass(frozen=True)
class Trial:
    nct_id: str
    brief_title: str
    official_title: str | None
    overall_status: str | None
    study_type: str | None
    phases: tuple[str, ...]
    lead_sponsor: str | None
    last_update_date: date
    raw: dict
    raw_sha256: str
    outcomes: tuple[Outcome, ...]


def _date(value: str) -> date:
    # The API gives YYYY-MM-DD, or YYYY-MM for some historical dates.
    parts = value.split("-")
    if len(parts) == 2:
        parts.append("01")
    return date(int(parts[0]), int(parts[1]), int(parts[2]))


def keep(study: dict) -> dict:
    """The subset of a study record that we store."""
    protocol = study.get("protocolSection") or {}
    kept = {m: protocol[m] for m in KEPT_MODULES if m in protocol}
    sponsors = protocol.get("sponsorCollaboratorsModule") or {}
    if sponsors:
        # Organisations only: responsibleParty can name a person.
        kept["sponsorCollaboratorsModule"] = {
            k: sponsors[k] for k in ("leadSponsor", "collaborators") if k in sponsors
        }
    return kept


def canonical_sha256(obj: dict) -> str:
    blob = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def parse_study(study: dict) -> Trial:
    raw = keep(study)
    ident = raw.get("identificationModule") or {}
    status = raw.get("statusModule") or {}
    design = raw.get("designModule") or {}
    nct = ident.get("nctId")
    if not nct:
        raise TrialParseError("study without identificationModule.nctId")
    last = (status.get("lastUpdatePostDateStruct") or {}).get("date")
    if not last:
        raise TrialParseError(f"{nct}: no statusModule.lastUpdatePostDateStruct.date")
    outcomes: list[Outcome] = []
    om = raw.get("outcomesModule") or {}
    for key, kind in OUTCOME_KINDS:
        for i, o in enumerate(om.get(key) or []):
            if not o.get("measure"):
                raise TrialParseError(f"{nct}: {key}[{i}] has no measure")
            outcomes.append(Outcome(kind, i, o["measure"], o.get("description"), o.get("timeFrame")))
    lead = ((raw.get("sponsorCollaboratorsModule") or {}).get("leadSponsor") or {}).get("name")
    return Trial(
        nct_id=nct,
        brief_title=ident.get("briefTitle") or nct,
        official_title=ident.get("officialTitle"),
        overall_status=status.get("overallStatus"),
        study_type=design.get("studyType"),
        phases=tuple(design.get("phases") or ()),
        lead_sponsor=lead,
        last_update_date=_date(last),
        raw=raw,
        raw_sha256=canonical_sha256(raw),
        outcomes=tuple(outcomes),
    )


RETRY_STATUSES = {429, 500, 502, 503, 504}


def _get(client: httpx.Client, params: dict, *, retries: int, sleep: Callable[[float], None]) -> httpx.Response:
    """GET with backoff on rate limits and transient errors, honouring Retry-After."""
    for attempt in range(retries + 1):
        try:
            r = client.get(API_URL, params=params)
        except httpx.TransportError:
            if attempt == retries:
                raise
            sleep(min(2 ** attempt * 2, 60))
            continue
        if r.status_code not in RETRY_STATUSES or attempt == retries:
            r.raise_for_status()
            return r
        after = r.headers.get("Retry-After", "")
        sleep(float(after) if after.isdigit() else min(2 ** attempt * 2, 60))
    raise AssertionError("unreachable")


def fetch_studies(
    client: httpx.Client | None = None,
    *,
    page_size: int = 200,
    max_pages: int | None = None,
    params: dict | None = None,
    retries: int = 6,
    min_interval: float = 1.5,
    sleep: Callable[[float], None] = time.sleep,
) -> Iterator[dict]:
    """Yield raw study records, following nextPageToken.

    Pages are requested at most once every ``min_interval`` seconds to stay
    well under the API's rate limit.
    """
    own = client is None
    client = client or httpx.Client(timeout=60, headers={"Accept": "application/json"})
    try:
        token, pages = None, 0
        while True:
            q = {**QUERY, **(params or {}), "pageSize": page_size, "format": "json"}
            if token:
                q["pageToken"] = token
            if pages:
                sleep(min_interval)
            body = _get(client, q, retries=retries, sleep=sleep).json()
            yield from body.get("studies") or []
            pages += 1
            token = body.get("nextPageToken")
            if not token or (max_pages is not None and pages >= max_pages):
                return
    finally:
        if own:
            client.close()


@dataclass
class TrialIngestResult:
    inserted: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)  # parse errors, with reason

    @property
    def seen(self) -> int:
        return len(self.inserted) + len(self.updated) + len(self.unchanged) + len(self.rejected)


def upsert_trial(conn: psycopg.Connection, t: Trial) -> str:
    """Write one trial; returns inserted, updated or unchanged.

    A trial is rewritten only when upstream changed it: a newer last-update
    date, or the same date with different content (a correction that kept
    the date). Otherwise nothing is written.
    """
    with conn.transaction():
        row = conn.execute(
            "select last_update_date, raw_sha256 from trials where nct_id = %s for update", (t.nct_id,)
        ).fetchone()
        if row and row[0] == t.last_update_date and row[1] == t.raw_sha256:
            return "unchanged"
        if row and row[0] > t.last_update_date:
            return "unchanged"  # never replace a newer record with an older one
        conn.execute(
            """insert into trials (nct_id, brief_title, official_title, overall_status, study_type,
                                   phases, lead_sponsor, last_update_date, raw_sha256, raw, processed_at)
               values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, now())
               on conflict (nct_id) do update set
                 brief_title = excluded.brief_title, official_title = excluded.official_title,
                 overall_status = excluded.overall_status, study_type = excluded.study_type,
                 phases = excluded.phases, lead_sponsor = excluded.lead_sponsor,
                 last_update_date = excluded.last_update_date, raw_sha256 = excluded.raw_sha256,
                 raw = excluded.raw, processed_at = now()""",
            (t.nct_id, t.brief_title, t.official_title, t.overall_status, t.study_type,
             list(t.phases), t.lead_sponsor, t.last_update_date, t.raw_sha256,
             json.dumps(t.raw, ensure_ascii=False)),
        )
        conn.execute("delete from trial_outcomes where nct_id = %s", (t.nct_id,))
        with conn.cursor() as cur:
            cur.executemany(
                """insert into trial_outcomes (nct_id, kind, position, measure, description, time_frame)
                   values (%s, %s, %s, %s, %s, %s)""",
                [(t.nct_id, o.kind, o.position, o.measure, o.description, o.time_frame) for o in t.outcomes],
            )
    return "updated" if row else "inserted"


def ingest(
    conn: psycopg.Connection,
    studies: Iterable[dict],
    *,
    on_progress: Callable[[int], None] | None = None,
) -> TrialIngestResult:
    result = TrialIngestResult()
    for study in studies:
        try:
            t = parse_study(study)
        except TrialParseError as exc:
            result.rejected.append(str(exc))
            continue
        getattr(result, upsert_trial(conn, t)).append(t.nct_id)
        if on_progress and result.seen % 200 == 0:
            on_progress(result.seen)
    conn.commit()
    return result
