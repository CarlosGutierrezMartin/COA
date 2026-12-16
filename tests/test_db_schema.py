import psycopg
import pytest

from coa.db import connect, migrate
from tests.conftest import ROOT

SHA = "a" * 64


def _seed_version(conn):
    conn.execute(
        """insert into sources (id, title, issuer, source_type, url, classification,
               licence_terms_url, redistribution_allowed, licence_verified, registry_entry)
           values ('s1', 't', 'i', 'regulatory_guidance', 'https://x', 'P1_public_redistributable',
                   'https://t', true, true, '{}')"""
    )
    doc = conn.execute(
        "insert into documents (source_id, url) values ('s1', 'https://x') returning id"
    ).fetchone()[0]
    return conn.execute(
        "insert into document_versions (document_id, sha256, byte_size) values (%s, %s, 10) returning id",
        (doc, SHA),
    ).fetchone()[0]


def test_migrations_are_idempotent(db_url):
    with connect(db_url, register_vector=False) as c:
        assert migrate(c, ROOT / "db" / "migrations") == []


def test_chunk_requires_page_and_classification(conn):
    vid = _seed_version(conn)
    conn.commit()
    base = dict(version_id=vid, chunk_index=0, text="x", page=1,
                classification="P1_public_redistributable", ra=True, h=SHA)
    for missing in ("page", "classification", "version_id"):
        row = dict(base)
        row[missing] = None
        with pytest.raises(psycopg.errors.NotNullViolation):
            conn.execute(
                """insert into chunks (version_id, chunk_index, text, page, classification,
                       redistribution_allowed, content_hash)
                   values (%(version_id)s, %(chunk_index)s, %(text)s, %(page)s,
                           %(classification)s, %(ra)s, %(h)s)""",
                row,
            )
        conn.rollback()


def test_non_redistributable_source_cannot_be_p1(conn):
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            """insert into sources (id, title, issuer, source_type, url, classification,
                   licence_terms_url, redistribution_allowed, licence_verified, registry_entry)
               values ('s2', 't', 'i', 'x', 'https://x', 'P1_public_redistributable',
                       'https://t', false, true, '{}')"""
        )


def test_fts_is_generated(conn):
    vid = _seed_version(conn)
    conn.execute(
        """insert into chunks (version_id, chunk_index, text, section_title, page, classification,
               redistribution_allowed, content_hash)
           values (%s, 0, 'Symptomatic adverse events with PRO-CTCAE', 'Core outcomes', 3,
                   'P1_public_redistributable', true, %s)""",
        (vid, SHA),
    )
    hit = conn.execute(
        "select count(*) from chunks where fts @@ plainto_tsquery('english', 'pro-ctcae outcome')"
    ).fetchone()[0]
    assert hit == 1
