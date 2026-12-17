import re

import yaml

from coa.config import Settings
from coa.eval.retrieval import (
    anchor_hits,
    bootstrap_ci,
    evaluate,
    load_v1,
    normalise,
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


# --- v0.3 chunk-level questions -------------------------------------------------

V1 = ROOT / "eval" / "v1"
TYPES = {"factual", "comparative", "numeric", "multi_hop", "metadata", "unanswerable", "adversarial"}


def test_anchor_matching_ignores_case_and_whitespace():
    rel = [{"source": "s1", "anchor": "Assessment  frequency\nshould be HIGHER"}, {"source": "s2", "anchor": "absent"}]
    hits = [("s2", "nothing here"), ("s1", "x assessment frequency should be higher y"), ("s1", "other")]
    flags, first = anchor_hits(rel, hits)
    assert flags == [False, True, False]
    assert first == [2, 0]
    # the same text from another source does not count
    flags, _ = anchor_hits(rel[:1], [("s9", "assessment frequency should be higher")])
    assert flags == [False]
    assert normalise(" A \n b ") == "a b"


def test_v1_question_set_is_well_formed():
    registry = {s["id"]: s for s in yaml.safe_load((ROOT / "registry" / "sources.yaml").read_text())["sources"]}
    sources = set(registry)
    qs = load_v1(V1)
    assert 80 <= len(qs) <= 150
    for q in qs:
        assert q["type"] in TYPES, q["id"]
        assert q["question"].strip().endswith("?") or q["type"] == "adversarial", q["id"]
        if q["type"] in {"unanswerable", "adversarial"}:
            assert not q["relevant"], q["id"]
            continue
        assert q["relevant"], q["id"]
        if q["type"] == "metadata":
            # answered from the registry; the anchor only records where the
            # document itself states it
            (src,) = q["expected_sources"]
            assert registry[src].get(q["registry_field"]), q["id"]
        for r in q["relevant"]:
            assert r["source"] in sources, (q["id"], r["source"])
            assert len(normalise(r["anchor"])) >= 12, q["id"]
    unanswerable = [q for q in qs if not q["answerable"]]
    assert len(unanswerable) >= 8
    multi = [q for q in qs if len(q["expected_sources"]) > 1]
    assert len(multi) >= 8


def test_v1_selection_skips_unanswerable_and_missing_sources(tmp_path):
    (tmp_path / "a.yaml").write_text(
        "- {id: a1, question: 'q?', type: factual, relevant: [{source: s1, anchor: 'some anchor text'}]}\n"
        "- {id: a2, question: 'q?', type: factual, relevant: [{source: s2, anchor: 'some anchor text'}]}\n"
        "- {id: a3, question: 'q?', type: unanswerable, relevant: []}\n"
        "- {id: a4, question: 'q?', type: metadata, registry_field: status, relevant: [{source: s1, anchor: 'some anchor text'}]}\n"
    )
    chosen, skipped = select_questions(tmp_path, {"s1"})
    assert [q["id"] for q in chosen] == ["a1"]
    assert {s[0] for s in skipped} == {"a2", "a3", "a4"}
    assert "registry (status)" in dict(skipped)["a4"]


def test_chunk_level_report_on_fixture(conn, tmp_path):
    load_fixture_corpus(conn, tmp_path, HashingEmbedder())
    qdir = tmp_path / "v1"
    qdir.mkdir()
    (qdir / "q.yaml").write_text(
        "- id: f1\n  question: Which core patient-reported outcomes should sponsors collect?\n  type: factual\n"
        "  relevant:\n    - {source: fda-core-pros-2024, anchor: 'Sponsors should collect a core set of patient-reported outcomes'}\n"
    )
    chosen, skipped = select_questions(qdir, {"fda-core-pros-2024", "fda-pfdd3-2025", "ema-pro-oncology-appendix2"})
    retr = Retriever(Settings(use_reranker=False), HashingEmbedder())
    res = evaluate(conn, retr, chosen, ["fts", "hybrid"])
    md = report(res, skipped, 8, {"run": "test"}, chunk_level=True)
    assert "chunk-level" in md and "## By question type" in md
    assert res[0].results[0].recall == 1.0
    assert re.search(r"\| fts \| 1 \| 1\.000", md)


def test_experiment_configs_and_halves():
    import inspect

    from coa.eval.retrieval import EXPERIMENTS, ConfigResult, QuestionResult, half_means
    from coa.search.retrieve import Retriever

    allowed = set(inspect.signature(Retriever.search).parameters)
    for configs in EXPERIMENTS.values():
        for cfg in configs.values():
            assert set(cfg) <= allowed
    cr = ConfigResult("x", [QuestionResult(q, "", [], [], 1.0, rr) for q, rr in
                            [("b", 0.0), ("a", 1.0), ("d", 0.5), ("c", 0.5)]])
    assert half_means(cr) == (0.75, 0.25)  # a, c | b, d
