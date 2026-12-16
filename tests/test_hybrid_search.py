import pytest

from coa.ingest.embed import HashingEmbedder
from coa.search.hybrid import hybrid_search
from tests.corpus import load_fixture_corpus


@pytest.fixture
def corpus(conn, tmp_path):
    load_fixture_corpus(conn, tmp_path, HashingEmbedder())
    return conn


def test_exact_acronym_in_top_3(corpus):
    hits = hybrid_search(corpus, "Which PRO-CTCAE items should be used?", HashingEmbedder(), match_count=8)
    assert "PRO-CTCAE" in " ".join(h.text for h in hits[:3])


def test_fts_only_and_vector_only_modes(corpus):
    fts = hybrid_search(corpus, "PRO-CTCAE", None, mode="fts")
    assert fts and all(h.vector_rank is None for h in fts) and "PRO-CTCAE" in fts[0].text
    vec = hybrid_search(corpus, "missing questionnaires analysis", HashingEmbedder(), mode="vector", match_count=3)
    assert len(vec) == 3 and all(h.fts_rank is None for h in vec)
    assert "Missing questionnaires" in vec[0].text


def test_filters_apply_before_ranking(corpus):
    hits = hybrid_search(corpus, "patient-reported outcome", HashingEmbedder(),
                         sources=["ema-pro-oncology-appendix2"])
    assert hits and {h.source_id for h in hits} == {"ema-pro-oncology-appendix2"}
    pro = hybrid_search(corpus, "symptoms", HashingEmbedder(), coa_type="PRO")
    assert pro and all("patient-reported" in h.text.lower() or "PRO" in h.text for h in pro)
    none = hybrid_search(corpus, "symptoms", HashingEmbedder(), classifications=["P3_proprietary_synthetic"])
    assert none == []


def test_superseded_versions_are_not_searched(corpus):
    corpus.execute("update document_versions set superseded_at = now()")
    assert hybrid_search(corpus, "PRO-CTCAE", HashingEmbedder()) == []


def test_stopword_only_query_does_not_fail(corpus):
    assert hybrid_search(corpus, "the of and", None, mode="fts") == []
