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


def test_bm25_matches_a_reference_implementation(corpus):
    """The SQL BM25 ranking equals a plain Python Okapi BM25 over the same
    tsvectors (k1 = 1.2, b = 0.75)."""
    import math

    query = "missing PRO data in cancer trials"
    rows = corpus.execute(
        """select c.id, c.fts::text, c.fts_length from chunks c
           join document_versions v on v.id = c.version_id where v.superseded_at is null"""
    ).fetchall()
    qlex = {r[0] for r in corpus.execute("select lexeme from unnest(to_tsvector('english', %s))", (query,))}
    docs = {}
    for cid, _, length in rows:
        tf = dict(corpus.execute("select lexeme, cardinality(positions) from unnest(%s::tsvector)",
                                 (next(r[1] for r in rows if r[0] == cid),)).fetchall())
        docs[cid] = (tf, length)
    n = len(docs)
    avgdl = sum(l for _, l in docs.values()) / n
    df = {t: sum(1 for tf, _ in docs.values() if t in tf) for t in qlex}
    score = {}
    for cid, (tf, length) in docs.items():
        s = sum(math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5)) * tf[t] * 2.2
                / (tf[t] + 1.2 * (0.25 + 0.75 * length / avgdl)) for t in qlex if t in tf)
        if s:
            score[cid] = s
    expected = sorted(score, key=lambda c: (-score[c], c))[:8]
    got = [h.chunk_id for h in hybrid_search(corpus, query, None, mode="fts", match_count=8)]
    assert got == expected


def test_ts_rank_cd_is_still_available(corpus):
    hits = hybrid_search(corpus, "PRO-CTCAE", None, mode="fts", fts_ranking="ts_rank_cd")
    assert hits and "PRO-CTCAE" in hits[0].text


def test_fts_weight_zero_gives_vector_order(corpus):
    q = "missing questionnaires analysis"
    vec = hybrid_search(corpus, q, HashingEmbedder(), mode="vector", match_count=5)
    hyb = hybrid_search(corpus, q, HashingEmbedder(), match_count=5, fts_weight=0.0)
    assert [h.chunk_id for h in hyb] == [h.chunk_id for h in vec]
