"""CLI commands must persist their work: each opens its own connection."""
from __future__ import annotations

from pathlib import Path

import psycopg
from typer.testing import CliRunner

from coa.cli import app

runner = CliRunner()


def test_ingest_download_is_committed(db_url, tmp_path: Path, monkeypatch):
    monkeypatch.setenv("COA_DATA_DIR", str(tmp_path / "data"))
    from coa.config import get_settings

    get_settings.cache_clear()
    assert runner.invoke(app, ["registry", "sync"]).exit_code == 0
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-1.7 persisted")
    r = runner.invoke(app, ["ingest", "--source", "fda-core-pros-2024", "--step", "download", "--file", str(pdf)])
    assert r.exit_code == 0, r.output
    with psycopg.connect(db_url) as other:
        assert other.execute("select count(*) from document_versions").fetchone()[0] == 1
