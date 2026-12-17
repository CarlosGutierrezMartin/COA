import pytest

from coa.ingest.chunk import chunk_document, read_jsonl, write_jsonl
from coa.ingest.parse import ParseQualityError, check_coverage, parse
from coa.ingest.tag import coa_types
from tests.docs import WhitespaceTokenizer, sample_document


def test_long_table_repeats_header_in_every_chunk():
    chunks = chunk_document(sample_document(table_rows=60), WhitespaceTokenizer(max_tokens=60))
    table_chunks = [c for c in chunks if "| r" in c.text]
    assert len(table_chunks) >= 3
    for c in table_chunks:
        assert c.text.startswith("| Instrument"), c.text[:80]
        assert c.section_path[-1] == "Instruments table"


def test_every_chunk_has_section_path_page_and_bbox():
    chunks = chunk_document(sample_document(), WhitespaceTokenizer(max_tokens=60))
    for c in chunks:
        assert c.section_path, c
        assert c.page >= 1 and c.page_end >= c.page
        assert c.bbox and all({"page", "l", "t", "r", "b"} <= set(b) for b in c.bbox)
        assert len(c.content_hash) == 64
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    # Context (headings) is prepended for embedding only.
    assert chunks[0].embed_text.startswith("Core patient-reported outcomes")


def test_coverage_below_95_percent_fails():
    doc = sample_document(pages=20, text_pages=set(range(1, 19)), table_rows=0)  # 18/20 = 90 %
    with pytest.raises(ParseQualityError, match="18/20"):
        check_coverage(doc)
    ok = sample_document(pages=20, text_pages=set(range(1, 21)), table_rows=0)
    assert check_coverage(ok) == (20, 20)


def test_parse_uses_cache_and_checks_coverage(tmp_path):
    calls = []

    def fake_converter(path):
        calls.append(path)
        return sample_document()

    r1 = parse(tmp_path / "x.pdf", tmp_path / "cache", converter=fake_converter)
    r2 = parse(tmp_path / "x.pdf", tmp_path / "cache", converter=fake_converter)
    assert len(calls) == 1 and r1.json_path.exists()
    assert r2.page_count == 3 and r2.coverage == 1.0


def test_jsonl_round_trip(tmp_path):
    chunks = chunk_document(sample_document(), WhitespaceTokenizer())
    write_jsonl(chunks, tmp_path / "c.jsonl")
    assert read_jsonl(tmp_path / "c.jsonl") == chunks


def test_coa_type_rules():
    assert coa_types("Patient-reported outcome (PRO) measures") == ["PRO"]
    assert coa_types("clinician-reported and performance outcome") == ["ClinRO", "PerfO"]
    assert coa_types("progression-free survival") == []


def test_pipeline_parse_step_records_page_count(conn, tmp_path, monkeypatch):
    from coa.ingest import parse as parse_mod
    from coa.ingest import pipeline
    from coa.registry.sync import sync_sources
    from tests.conftest import ROOT

    sync_sources(conn, ROOT)
    pdf = tmp_path / "in.pdf"
    pdf.write_bytes(b"%PDF-1.7 fake")
    pipeline.step_download(conn, "fda-core-pros-2024", tmp_path, pdf)
    ref = pipeline.latest_version(conn, "fda-core-pros-2024", tmp_path)
    monkeypatch.setattr(parse_mod, "convert_pdf", lambda p: sample_document())
    monkeypatch.setattr(pipeline, "parse", lambda p, c: parse_mod.parse(p, c, converter=lambda x: sample_document()))
    chunks = pipeline.step_parse(conn, ref, tmp_path, 60, tokenizer=WhitespaceTokenizer())
    assert chunks and (ref.cache_dir(tmp_path) / "chunks.jsonl").exists()
    assert conn.execute("select page_count, parser from document_versions where id = %s",
                        (ref.version_id,)).fetchone() == (3, "docling")
