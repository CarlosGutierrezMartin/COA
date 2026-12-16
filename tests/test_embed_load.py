import numpy as np

from coa.ingest import parse as parse_mod
from coa.ingest import pipeline
from coa.ingest.embed import HashingEmbedder
from coa.registry.sync import sync_sources
from tests.conftest import ROOT
from tests.docs import WhitespaceTokenizer, sample_document


def run_all(conn, tmp_path, monkeypatch, pdf_bytes=b"%PDF-1.7 v1", doc=None, source="fda-core-pros-2024"):
    pdf = tmp_path / f"{abs(hash(pdf_bytes))}.pdf"
    pdf.write_bytes(pdf_bytes)
    monkeypatch.setattr(
        pipeline, "parse", lambda p, c: parse_mod.parse(p, c, converter=lambda x: doc or sample_document())
    )
    pipeline.step_download(conn, source, tmp_path, pdf)
    ref = pipeline.latest_version(conn, source, tmp_path)
    pipeline.step_parse(conn, ref, tmp_path, 60, tokenizer=WhitespaceTokenizer())
    pipeline.step_embed(ref, tmp_path, HashingEmbedder)
    return pipeline.step_load(conn, ref, tmp_path)


def test_every_chunk_has_1024_vector_and_revision(conn, tmp_path, monkeypatch):
    sync_sources(conn, ROOT)
    r = run_all(conn, tmp_path, monkeypatch)
    assert r.inserted > 0
    rows = conn.execute(
        "select vector_dims(embedding), embedding_model, embedding_revision, embedding_device from chunks"
    ).fetchall()
    assert len(rows) == r.inserted
    assert all(d == 1024 and m and rev and dev == "cpu" for d, m, rev, dev in rows)


def test_rerun_is_idempotent_and_new_version_supersedes(conn, tmp_path, monkeypatch):
    sync_sources(conn, ROOT)
    first = run_all(conn, tmp_path, monkeypatch)
    count = conn.execute("select count(*) from chunks").fetchone()[0]
    again = run_all(conn, tmp_path, monkeypatch)
    assert again.skipped and conn.execute("select count(*) from chunks").fetchone()[0] == count
    newer = run_all(conn, tmp_path, monkeypatch, pdf_bytes=b"%PDF-1.7 v2")
    assert newer.superseded == [first.version_id]
    public = conn.execute("select count(distinct version_id) from public_chunks").fetchone()[0]
    assert public == 1


def test_embed_step_uses_cache(tmp_path, conn, monkeypatch):
    sync_sources(conn, ROOT)
    run_all(conn, tmp_path, monkeypatch)
    ref = pipeline.latest_version(conn, "fda-core-pros-2024", tmp_path)

    def boom():
        raise AssertionError("model should not load when vectors are cached")

    es = pipeline.step_embed(ref, tmp_path, boom)
    assert es.vectors.shape[1] == 1024 and np.allclose(np.linalg.norm(es.vectors, axis=1), 1, atol=1e-5)
