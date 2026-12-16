"""Shared fixtures. Database tests need COA_TEST_DATABASE_URL pointing to an
empty Postgres with pgvector; each test gets a fresh database cloned from a
migrated template."""
from __future__ import annotations

import os
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

ROOT = Path(__file__).resolve().parent.parent
TEST_DB_URL = os.environ.get("COA_TEST_DATABASE_URL")


def _admin(url: str) -> psycopg.Connection:
    return psycopg.connect(url, autocommit=True)


def _with_db(url: str, dbname: str) -> str:
    params = conninfo_to_dict(url)
    params["dbname"] = dbname
    return make_conninfo(**params)


@pytest.fixture(scope="session")
def template_db():
    if not TEST_DB_URL:
        pytest.skip("COA_TEST_DATABASE_URL not set")
    from coa.db import connect, migrate

    name = f"coa_tpl_{uuid.uuid4().hex[:8]}"
    with _admin(TEST_DB_URL) as admin:
        admin.execute(f'create database "{name}"')
    url = _with_db(TEST_DB_URL, name)
    with connect(url, register_vector=False) as conn:
        migrate(conn, ROOT / "db" / "migrations")
    yield name
    with _admin(TEST_DB_URL) as admin:
        admin.execute(f'drop database if exists "{name}" with (force)')


@pytest.fixture
def db_url(template_db, monkeypatch):
    name = f"coa_t_{uuid.uuid4().hex[:8]}"
    with _admin(TEST_DB_URL) as admin:
        admin.execute(f'create database "{name}" template "{template_db}"')
    url = _with_db(TEST_DB_URL, name)
    monkeypatch.setenv("COA_DATABASE_URL", url)
    from coa.config import get_settings

    get_settings.cache_clear()
    yield url
    get_settings.cache_clear()
    with _admin(TEST_DB_URL) as admin:
        admin.execute(f'drop database if exists "{name}" with (force)')


@pytest.fixture
def conn(db_url):
    from coa.db import connect

    with connect(db_url) as c:
        yield c
