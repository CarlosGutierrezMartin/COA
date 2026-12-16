from coa.config import Settings
from coa.eval.retrieval import (
    bootstrap_ci,
    evaluate,
    recall_at_k,
    reciprocal_rank,
    report,
    select_questions,
)
from coa.ingest.embed import HashingEmbedder
from coa.search.retrieve import Retriever
from tests.conftest import ROOT
from tests.corpus import load_fixture_corpus


def test_metrics():
    assert recall_at_k(["a", "b"], ["c", "a", "x"], 8) == 0.5
    assert recall_at_k(["a"], ["c", "x", "a"], 2) == 0.0
    assert reciprocal_rank(["a"], ["c", "x", "a"]) == 1 / 3
    assert reciprocal_rank(["a"], ["c"]) == 0.0
    lo, hi = bootstrap_ci([1.0, 0.0, 1.0, 1.0])
    assert 0 <= lo <= 0.75 <= hi <= 1


def test_question_selection_lists_skips():
    available = {"fda-core-pros-2024", "fda-pfdd3-2025", "ema-pro-oncology-appendix2"}
    chosen, skipped = select_questions(ROOT / "eval" / "questions_v0.yaml", available)
    ids = {q["id"] for q in chosen}
    assert {"q001", "q003", "q007", "q008"} <= ids
    assert "q005" not in ids and "q018" not in ids
    assert len(chosen) + len(skipped) == 30


def test_report_end_to_end_on_fixture(conn, tmp_path):
    load_fixture_corpus(conn, tmp_path, HashingEmbedder())
    chosen, skipped = select_questions(
        ROOT / "eval" / "questions_v0.yaml",
        {"fda-core-pros-2024", "fda-pfdd3-2025", "ema-pro-oncology-appendix2"},
    )
    retr = Retriever(Settings(use_reranker=False), HashingEmbedder())
    res = evaluate(conn, retr, chosen, ["fts", "vector", "hybrid"])
    md = report(res, skipped, 8, {"run": "test"})
    assert "| hybrid |" in md and "## Not scored" in md
    assert 0 < res[2].mean("recall") <= 1
