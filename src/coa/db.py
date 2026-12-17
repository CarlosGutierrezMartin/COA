"""Database connection and the versioned migration runner.

Migrations live in ``db/migrations/NNNN_name.sql`` and are applied in order, each
in its own transaction. Applied files are recorded with their hash; editing an
applied migration is an error (write a new one instead).
"""
from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import psycopg

from coa.config import get_settings


class DatabaseNotConfigured(RuntimeError):
    pass


def database_url(url: str | None = None) -> str:
    url = url or get_settings().database_url
    if not url:
        raise DatabaseNotConfigured(
            "No database URL. Set COA_DATABASE_URL (or SUPABASE_DB_URL) to a Postgres "
            "connection string; on Colab use the Supabase session pooler string."
        )
    return url


@contextmanager
def connect(url: str | None = None, *, register_vector: bool = True) -> Iterator[psycopg.Connection]:
    # prepare_threshold=None: prepared statements break behind poolers in
    # transaction mode; harmless on a direct or session connection.
    conn = psycopg.connect(database_url(url), prepare_threshold=None)
    try:
        if register_vector:
            try:
                from pgvector.psycopg import register_vector as _reg

                _reg(conn)
            except psycopg.ProgrammingError:
                # Extension not created yet (before the first migration).
                conn.rollback()
        yield conn
        # Commit what the caller left open: a command that returns normally
        # has finished its work. On an exception, close() discards it.
        if not conn.closed and conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
            conn.commit()
    finally:
        conn.close()


@dataclass(frozen=True)
class Migration:
    version: str
    path: Path

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.path.read_bytes()).hexdigest()


def discover(migrations_dir: Path) -> list[Migration]:
    files = sorted(migrations_dir.glob("[0-9][0-9][0-9][0-9]_*.sql"))
    return [Migration(version=f.stem, path=f) for f in files]


def migrate(conn: psycopg.Connection, migrations_dir: Path) -> list[str]:
    """Apply pending migrations; return the versions applied.

    Each migration commits on its own, so the connection is switched to autocommit
    and ``conn.transaction()`` opens real transactions.
    """
    conn.rollback()
    conn.autocommit = True
    with conn.transaction():
        conn.execute(
            """create table if not exists schema_migrations (
                   version text primary key,
                   sha256 text not null,
                   applied_at timestamptz not null default now())"""
        )
        conn.execute("alter table schema_migrations enable row level security")
    applied = {
        v: h for v, h in conn.execute("select version, sha256 from schema_migrations").fetchall()
    }
    done: list[str] = []
    for m in discover(migrations_dir):
        if m.version in applied:
            if applied[m.version] != m.sha256:
                raise RuntimeError(
                    f"Migration {m.version} was edited after being applied. "
                    "Write a new migration instead."
                )
            continue
        with conn.transaction():
            conn.execute(m.path.read_text(encoding="utf-8"))
            conn.execute(
                "insert into schema_migrations (version, sha256) values (%s, %s)",
                (m.version, m.sha256),
            )
        done.append(m.version)
    return done
