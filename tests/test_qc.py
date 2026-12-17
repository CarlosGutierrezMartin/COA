from coa.ingest.embed import HashingEmbedder
from coa.qc import report, run_checks
from tests.corpus import load_fixture_corpus


def _failed(conn, **kw):
    return {c.name for c in run_checks(conn, **kw) if c.blocking and not c.passed}


def test_fixture_corpus_passes_all_blocking_checks(conn, tmp_path):
    load_fixture_corpus(conn, tmp_path, HashingEmbedder())
    checks = run_checks(conn)
    assert not [c for c in checks if c.blocking and not c.passed]
    md = report(checks)
    assert "**PASSED**" in md and "fda-core-pros-2024" in md


def test_chunk_without_page_or_classification_fails(conn, tmp_path):
    load_fixture_corpus(conn, tmp_path, HashingEmbedder())
    # Simulate a schema regression that let a bad row in: the QC still catches it.
    conn.execute("alter table chunks alter column page drop not null, drop constraint chunks_page_check")
    conn.execute("alter table chunks alter column classification drop not null")
    conn.execute("update chunks set page = null where id = (select min(id) from chunks)")
    conn.execute("update chunks set classification = null where id = (select max(id) from chunks)")
    failed = _failed(conn)
    assert any("page" in n for n in failed)
    md = report(run_checks(conn))
    assert "**FAILED**" in md and "classification" in md


def test_restricted_text_and_missing_embeddings_fail(conn, tmp_path):
    load_fixture_corpus(conn, tmp_path, HashingEmbedder())
    conn.execute("update chunks set embedding = null where id = (select min(id) from chunks)")
    conn.execute("alter table sources drop constraint sources_licence_matches_class")
    conn.execute("update sources set redistribution_allowed = false where id = 'fda-pfdd3-2025'")
    failed = _failed(conn)
    assert any("vector" in n for n in failed)
    assert any("P2/P3" in n for n in failed)


def test_chunk_count_drop_fails_unless_explained(conn, tmp_path):
    load_fixture_corpus(conn, tmp_path, HashingEmbedder())
    # New version of one source with far fewer chunks.
    from coa.ingest.download import download
    from coa.ingest.embed import embed_records
    from coa.ingest.load import load_version
    from tests.corpus import fixture_records

    pdf = tmp_path / "v2.pdf"
    pdf.write_bytes(b"%PDF-1.7 second version")
    dl = download(conn, "fda-core-pros-2024", tmp_path, local_file=pdf)
    recs = fixture_records([{"section": ["Only"], "page": 1, "text": "A single remaining passage."}])
    load_version(conn, dl.version_id, recs, embed_records([r.embed_text for r in recs], HashingEmbedder()))
    assert any("drop" in n for n in _failed(conn))
    assert not _failed(conn, allow_drop={"fda-core-pros-2024"})


def test_empty_corpus_fails(conn):
    from coa.qc import run_checks

    checks = run_checks(conn)
    assert not checks[0].passed and "no chunks" in checks[0].detail


def test_personal_data_check_blocks_emails_and_author_sections(conn, tmp_path):
    from coa.qc import check_personal_data
    from coa.ingest.embed import HashingEmbedder
    from tests.corpus import load_fixture_corpus

    load_fixture_corpus(conn, tmp_path, HashingEmbedder())
    conn.commit()
    assert check_personal_data(conn).passed
    cid = conn.execute("select id from chunks order by id limit 1").fetchone()[0]
    conn.execute("update chunks set text = text || ' Contact a.person@example.org' where id = %s", (cid,))
    cid2 = conn.execute("select id from chunks order by id desc limit 1").fetchone()[0]
    conn.execute("update chunks set section_title = 'Front matter > Affiliations' where id = %s", (cid2,))
    chk = check_personal_data(conn)
    assert not chk.passed and {r[1] for r in chk.rows} == {cid, cid2}
