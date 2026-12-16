"""ClinicalTrials.gov ingestion on hand-built API v2 pages (no network)."""
from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from coa.trials.ingest import API_URL, fetch_studies, ingest, parse_study

FIX = Path(__file__).parent / "fixtures" / "ctgov"


def pages() -> list[dict]:
    return [json.loads((FIX / f"page{i}.json").read_text(encoding="utf-8")) for i in (1, 2)]


def all_studies() -> list[dict]:
    return [s for p in pages() for s in p["studies"]]


def mock_client(seen: list[dict]) -> httpx.Client:
    p1, p2 = pages()

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url).startswith(API_URL)
        params = dict(request.url.params)
        seen.append(params)
        return httpx.Response(200, json=p2 if params.get("pageToken") == "tok2" else p1)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_follows_page_tokens_and_sends_filters():
    seen: list[dict] = []
    studies = list(fetch_studies(mock_client(seen), sleep=lambda s: None))
    assert [s["protocolSection"]["identificationModule"]["nctId"] for s in studies] == [
        "NCT00000001", "NCT00000002", "NCT00000003"]
    assert seen[0]["query.cond"] == "breast cancer"
    assert "AREA[Phase]PHASE3" in seen[0]["filter.advanced"]
    assert "AREA[StudyType]INTERVENTIONAL" in seen[0]["filter.advanced"]
    assert "pageToken" not in seen[0] and seen[1]["pageToken"] == "tok2"


def test_fetch_max_pages():
    assert len(list(fetch_studies(mock_client([]), max_pages=1, sleep=lambda s: None))) == 2


def test_fetch_backs_off_on_429():
    calls, slept = [], []
    p1 = pages()[0] | {"nextPageToken": None}

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(429, headers={"Retry-After": "7"})
        return httpx.Response(200, json=p1)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert len(list(fetch_studies(client, sleep=slept.append))) == 2
    assert slept == [7.0, 7.0]


def test_fetch_gives_up_after_retries():
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    with pytest.raises(httpx.HTTPStatusError):
        list(fetch_studies(client, retries=2, sleep=lambda s: None))


def test_parse_drops_personal_data_and_keeps_outcomes_verbatim():
    t = parse_study(all_studies()[0])
    blob = json.dumps(t.raw)
    for personal in ("Jane Example", "555-0100", "jane@example.org", "Example Hospital"):
        assert personal not in blob
    assert "resultsSection" not in t.raw and "contactsLocationsModule" not in t.raw
    assert t.lead_sponsor == "Example Oncology Group"
    assert [o.kind for o in t.outcomes] == ["primary", "secondary", "secondary"]
    # U+2011 non-breaking hyphen survives untouched.
    assert t.outcomes[2].measure == "Change from baseline in EORTC QLQ‑BR45 scale scores"
    assert t.last_update_date == date(2025, 3, 4)


def test_parse_month_only_date():
    assert parse_study(all_studies()[1]).last_update_date == date(2024, 11, 1)


def test_parse_rejects_missing_update_date():
    s = copy.deepcopy(all_studies()[0])
    del s["protocolSection"]["statusModule"]["lastUpdatePostDateStruct"]
    with pytest.raises(ValueError):
        parse_study(s)


def _counts(conn):
    return (conn.execute("select count(*) from trials").fetchone()[0],
            conn.execute("select count(*) from trial_outcomes").fetchone()[0])


def test_ingest_is_idempotent(conn):
    r = ingest(conn, all_studies())
    assert sorted(r.inserted) == ["NCT00000001", "NCT00000002", "NCT00000003"]
    assert _counts(conn) == (3, 8)
    stamp = conn.execute("select max(processed_at), max(xmin::text::bigint) from trials").fetchone()

    r2 = ingest(conn, all_studies())
    assert r2.inserted == [] and r2.updated == [] and len(r2.unchanged) == 3
    assert conn.execute("select max(processed_at), max(xmin::text::bigint) from trials").fetchone() == stamp


def test_ingest_updates_changed_trial_only(conn):
    ingest(conn, all_studies())
    studies = all_studies()
    s = studies[2]["protocolSection"]
    s["statusModule"]["lastUpdatePostDateStruct"]["date"] = "2026-06-01"
    s["outcomesModule"]["secondaryOutcomes"].append({"measure": "EQ-5D-5L index"})
    r = ingest(conn, studies)
    assert r.updated == ["NCT00000003"] and len(r.unchanged) == 2
    rows = conn.execute(
        "select kind, position, measure from trial_outcomes where nct_id = 'NCT00000003' order by kind, position"
    ).fetchall()
    assert rows[-1] == ("secondary", 1, "EQ-5D-5L index")


def test_older_record_never_replaces_newer(conn):
    studies = all_studies()
    ingest(conn, studies)
    old = copy.deepcopy(studies[0])
    old["protocolSection"]["statusModule"]["lastUpdatePostDateStruct"]["date"] = "2020-01-01"
    old["protocolSection"]["identificationModule"]["briefTitle"] = "stale"
    r = ingest(conn, [old])
    assert r.unchanged == ["NCT00000001"]
    assert conn.execute("select brief_title from trials where nct_id='NCT00000001'").fetchone()[0] == "Trial one"


def test_schema_refuses_contacts(conn):
    import psycopg

    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            """insert into trials (nct_id, brief_title, last_update_date, raw_sha256, raw)
               values ('NCT00000009', 't', '2025-01-01', repeat('a', 64), '{"contactsLocationsModule": {}}')"""
        )
