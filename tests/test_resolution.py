"""Entity resolution from outcome text to registry instruments, and the review queue."""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

from coa.instruments.normalize import normalize
from coa.instruments.resolve import Alias, match_text, resolve_all
from coa.instruments.review import ReviewFileError, export_pending, import_decisions
from coa.instruments.sync import aliases_for, load_instruments, sync_instruments
from coa.trials.ingest import ingest
from tests.test_trials_ingest import all_studies

ROOT = Path(__file__).resolve().parent.parent


def registry_aliases() -> list[Alias]:
    return [Alias(i["id"], a, normalize(a)) for i in load_instruments(ROOT) for a in aliases_for(i)]


def ids(matches):
    return {(m.instrument_id, m.method) for m in matches}


@pytest.mark.parametrize("text,expected", [
    ("Change from baseline in EORTC QLQ-C30 scale scores", {("eortc-qlq-c30", "exact")}),
    ("Change from baseline in EORTC QLQ‑BR45 scale scores", {("eortc-qlq-br45", "normalized")}),
    ("Quality of life (EORTC-QLQ C30 and QLQ-BR23)", {("eortc-qlq-c30", "normalized"), ("eortc-qlq-br23", "exact")}),
    ("Quality of life (EORTC QLQ-BR45)", {("eortc-qlq-br45", "exact")}),  # not fuzzily BR23
    ("Health-related quality of life (FACT-B)", {("fact-b", "exact")}),
    ("Pain measured with the BPI", {("bpi", "exact")}),
    ("Functional Assesment of Cancer Therapy Breast", {("fact-b", "fuzzy")}),
    ("FACT-G total score", {("fact-g", "exact")}),
    ("EORTC Breast Cancer Module (BR42)", {("eortc-qlq-br42", "normalized")}),  # its own entry, not BR23/BR45
    ("EuroQol-5 Dimension 3-level (EQ-5D-3L)", {("eq-5d-3l", "exact")}),  # 3L is not 5L
    ("Functional Assessment of Cancer Therapy-Brain", set()),             # a word swapped, not misspelt
    ("European Organization for Research and Treatment of Cancer Quality of Life Questionnaire Breast", set()),
    ("EuroQuol 5-Dimension 5 Level index", {("eq-5d-5l", "fuzzy")}),
    ("HRQoL using QLQ-C30 and BR23", {("eortc-qlq-c30", "exact"), ("eortc-qlq-br23", "exact")}),
    ("Functional Assessment of Cancer Therapy-Endocrine Symptoms (FACT-ES)", {("fact-es", "exact")}),
    ("Evaluate the pharmacokinetics of BPI-16350", {("bpi", "normalized")}),  # caught, but left for review
    ("EQ-5D index", set()),
    ("Progression-free survival", set()),
])
def test_match_methods(text, expected):
    assert ids(match_text(text, registry_aliases())) == expected


def test_confidence_rules():
    al = registry_aliases()
    (c30,) = match_text("EORTC QLQ-C30", al)
    assert c30.confidence == 1.0
    (c30d,) = match_text("EORTC QLQ-C30", al, in_description=True)
    assert c30d.confidence == 0.95
    (bpi,) = match_text("BPI", al)
    assert bpi.confidence < 0.95  # short acronym: goes to review
    (fz,) = match_text("Functional Assesment of Cancer Therapy Breast", al)
    assert fz.confidence < 0.95  # fuzzy never auto-accepts
    (drug,) = match_text("Evaluate the pharmacokinetics of BPI-16350", al)
    assert drug.confidence < 0.95


def test_matched_text_is_the_upstream_span():
    (m,) = match_text("scores on the EORTC‑QLQ C30 (v3)", registry_aliases())
    assert m.matched_text == "EORTC‑QLQ C30"


@pytest.fixture
def loaded(conn):
    sync_instruments(conn, ROOT)
    conn.commit()
    studies = all_studies()
    studies[0]["protocolSection"]["outcomesModule"]["secondaryOutcomes"].append(
        {"measure": "Pain", "description": "Worst pain item of the BPI"})
    ingest(conn, studies)
    return conn


def test_resolve_links_and_queue(loaded):
    conn = loaded
    r = resolve_all(conn)
    rows = conn.execute(
        "select nct_id, instrument_id, method, review_status from outcome_instrument_links order by 1, 2"
    ).fetchall()
    assert ("NCT00000001", "eortc-qlq-c30", "exact", "auto_accepted") in rows
    assert ("NCT00000001", "bpi", "exact", "pending") in rows
    assert ("NCT00000003", "promis-pf", "exact", "auto_accepted") in rows
    resolved = {r[0] for r in conn.execute("select instrument_id from resolved_outcome_instruments").fetchall()}
    assert "bpi" not in resolved  # never shown as resolved until reviewed
    # Raw outcome text untouched.
    assert conn.execute("select count(*) from trial_outcomes where measure = 'Pain'").fetchone()[0] == 1
    # Second run writes nothing.
    r2 = resolve_all(conn)
    assert r2.written == 0 and r2.deleted == 0 and r2.links == r.links


def test_review_roundtrip(loaded, tmp_path):
    conn = loaded
    resolve_all(conn)
    out = tmp_path / "queue.csv"
    assert export_pending(conn, out) >= 1
    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    for row in rows:
        row["decision"] = "accepted" if row["instrument_id"] == "bpi" else ""
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    res = import_decisions(conn, out, reviewer="tester")
    assert res.recorded == 1
    assert "bpi" in {r[0] for r in conn.execute("select instrument_id from resolved_outcome_instruments").fetchall()}
    # The decision survives a full re-resolution.
    resolve_all(conn)
    assert conn.execute(
        "select review_status from outcome_instrument_links where instrument_id = 'bpi'").fetchone()[0] == "accepted"


def test_import_rejects_bad_file_atomically(loaded, tmp_path):
    conn = loaded
    resolve_all(conn)
    out = tmp_path / "bad.csv"
    out.write_text("text_sha256,instrument_id,decision\n" + "a" * 64 + ",bpi,accepted\n" + "b" * 64 + ",bpi,maybe\n")
    with pytest.raises(ReviewFileError):
        import_decisions(conn, out, reviewer="tester")
    assert conn.execute("select count(*) from resolution_decisions").fetchone()[0] == 0
