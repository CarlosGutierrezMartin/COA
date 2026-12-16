import psycopg
import pytest

from coa.instruments.normalize import normalize
from coa.instruments.sync import sync_instruments
from coa.registry.sync import sync_sources
from coa.registry.validate import check_instruments
from tests.conftest import ROOT


def test_normalize_variants_collapse():
    assert normalize("EORTC QLQ-C30") == normalize("eortc qlq c30") == normalize("EORTC-QLQ C 30")
    assert normalize("EQ-5D-5L") == normalize("EQ5D5L")
    assert normalize("Calidad de vida (FACT‑B)") == "calidad de vida fact b"


def test_instrument_sync_is_idempotent_and_shows_licence_state(conn):
    sync_sources(conn, ROOT)
    first = sync_instruments(conn, ROOT)
    assert first.changed and not first.unchanged
    second = sync_instruments(conn, ROOT)
    assert not second.changed and len(second.unchanged) == len(first.changed)
    rows = dict(conn.execute("select instrument_id, verified from usage_rights").fetchall())
    assert rows["eortc-qlq-c30"] is True and rows["eq-5d-5l"] is False
    reason = conn.execute(
        "select unverified_reason from usage_rights where instrument_id = 'bpi'").fetchone()[0]
    assert reason
    alias = conn.execute(
        "select instrument_id from instrument_aliases where normalized = %s", (normalize("QLQ C30"),)
    ).fetchone()
    assert alias == ("eortc-qlq-c30",)


def test_database_refuses_item_text(conn):
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            """insert into instruments (id, acronym, coa_type, registry_entry)
               values ('x', 'X', 'PRO', '{"items": ["How tired were you?"]}')""")


def test_validator_rejects_shared_alias_and_missing_reason():
    a = {"id": "a", "coa_type": "PRO", "acronym": "AB-C", "licence": {"verified": False, "unverified_reason": "r"}}
    b = {"id": "b", "coa_type": "PRO", "acronym": "AB C", "licence": {"verified": False}}
    errs = check_instruments([a, b], set())
    assert any("also names a" in e for e in errs)
    assert any("unverified_reason" in e for e in errs)
