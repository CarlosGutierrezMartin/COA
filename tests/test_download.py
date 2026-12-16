import pytest

from coa.ingest.download import IngestRefused, download
from coa.registry.sync import sync_sources
from tests.conftest import ROOT

PDF_V1 = b"%PDF-1.7\nfirst version\n"
PDF_V2 = b"%PDF-1.7\nsecond version\n"


def _count(conn):
    return conn.execute(
        "select (select count(*) from documents), (select count(*) from document_versions)"
    ).fetchone()


def test_unchanged_source_creates_no_rows(conn, tmp_path):
    sync_sources(conn, ROOT)
    r1 = download(conn, "fda-core-pros-2024", tmp_path, fetcher=lambda url: (PDF_V1, "application/pdf"))
    assert r1.created and r1.path.exists()
    before = _count(conn)
    r2 = download(conn, "fda-core-pros-2024", tmp_path, fetcher=lambda url: (PDF_V1, "application/pdf"))
    assert not r2.created and r2.version_id == r1.version_id
    assert _count(conn) == before == (1, 1)
    r3 = download(conn, "fda-core-pros-2024", tmp_path, fetcher=lambda url: (PDF_V2, "application/pdf"))
    assert r3.created and _count(conn) == (1, 2)


def test_ema_uses_download_url(conn, tmp_path):
    sync_sources(conn, ROOT)
    seen = []
    download(conn, "ema-pro-oncology-appendix2", tmp_path,
             fetcher=lambda url: (seen.append(url), (PDF_V1, None))[1])
    assert seen[0].endswith("_en.pdf")


def test_unverified_licence_is_refused(conn, tmp_path):
    sync_sources(conn, ROOT)
    conn.execute("update sources set licence_verified = false where id = 'fda-core-pros-2024'")
    with pytest.raises(IngestRefused, match="not verified"):
        download(conn, "fda-core-pros-2024", tmp_path, fetcher=lambda url: (PDF_V1, None))


def test_restricted_source_is_refused(conn, tmp_path):
    sync_sources(conn, ROOT)
    with pytest.raises(IngestRefused, match="not redistributable"):
        download(conn, "nci-pro-ctcae", tmp_path, fetcher=lambda url: (b"", None))


def test_non_pdf_response_is_refused(conn, tmp_path):
    sync_sources(conn, ROOT)
    with pytest.raises(IngestRefused, match="expected a PDF"):
        download(conn, "fda-core-pros-2024", tmp_path, fetcher=lambda url: (b"<html>", "text/html"))


def test_cli_unverified_exits_non_zero(conn, tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from coa.cli import app

    sync_sources(conn, ROOT)
    conn.execute("update sources set licence_verified = false where id = 'fda-core-pros-2024'")
    conn.commit()
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(PDF_V1)
    monkeypatch.setenv("COA_DATA_DIR", str(tmp_path))
    res = CliRunner().invoke(app, ["ingest", "--source", "fda-core-pros-2024", "--file", str(pdf)])
    assert res.exit_code == 2
    assert "not verified" in res.output
