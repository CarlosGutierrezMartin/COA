import pytest

from coa.config import Settings
from coa.ingest.embed import HashingEmbedder
from coa.search.retrieve import Retriever
from tests.corpus import load_fixture_corpus


class KeywordReranker:
    """Scores by occurrences of 'missing' to make the reorder visible."""

    model = "test/keyword"

    def __init__(self):
        self.calls = 0

    def score(self, query, texts):
        self.calls += 1
        return [t.lower().count("missing") for t in texts]


@pytest.fixture
def corpus(conn, tmp_path):
    load_fixture_corpus(conn, tmp_path, HashingEmbedder())
    return conn


def test_reranker_reorders_and_keeps_top_k(corpus):
    rr = KeywordReranker()
    r = Retriever(Settings(top_k=3), HashingEmbedder(), rr).search(corpus, "symptoms of patients")
    assert rr.calls == 1 and r.reranked and len(r.hits) <= 3
    assert "rerank_ms" in r.timings_ms
    scores = [h.rerank_score for h in r.hits]
    assert scores == sorted(scores, reverse=True)


def test_reranker_can_be_switched_off_by_config(corpus):
    rr = KeywordReranker()
    r = Retriever(Settings(use_reranker=False), HashingEmbedder(), rr).search(corpus, "missing data")
    assert rr.calls == 0 and not r.reranked
    assert all(h.rerank_score is None for h in r.hits)


def test_reranker_can_be_switched_off_per_call(corpus):
    rr = KeywordReranker()
    r = Retriever(Settings(), HashingEmbedder(), rr).search(corpus, "missing data", rerank_on=False)
    assert rr.calls == 0 and not r.reranked
