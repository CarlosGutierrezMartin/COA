import socket

import pytest

from coa.agent.harness import Agent, Budget, render
from coa.agent.replay import (
    Recording,
    RecordingModelClient,
    RecordingTools,
    ReplayMismatch,
    ReplayModelClient,
    ReplayTools,
)
from coa.agent.tools import DbTools
from coa.agent.trace import DbTrace, MemoryTrace
from coa.config import Settings
from coa.ingest.embed import HashingEmbedder
from coa.search.retrieve import Retriever
from tests.agent_helpers import ScriptedModel, chunk_ids_in, last_tool_results, response, tool_use
from tests.conftest import ROOT
from tests.corpus import load_fixture_corpus

Q = "Which core patient-reported outcomes does FDA recommend collecting in cancer clinical trials?"


@pytest.fixture
def tools(conn, tmp_path):
    load_fixture_corpus(conn, tmp_path, HashingEmbedder())
    return DbTools(conn, Retriever(Settings(use_reranker=False), HashingEmbedder()))


def search_then_answer(request, n):
    if n == 0:
        return response(tool_use("search_evidence", {"query": "core patient-reported outcomes cancer trials",
                                                     "coa_type": None, "sources": None}))
    cid = chunk_ids_in(request)[0]
    return response(tool_use("submit_answer", {"abstain": False, "abstain_reason": None, "not_covered": None, "claims": [
        {"text": "FDA recommends a core set of PROs including symptoms and physical function.",
         "chunk_ids": [cid], "support": "supported"}]}))


def test_answer_cites_page_and_version_and_trace_is_stored(conn, tools):
    model = ScriptedModel(search_then_answer)
    ans = Agent(model, tools, DbTrace(conn), model="claude-opus-5-5").ask(Q)
    assert ans.status == "answered" and not ans.partial
    cit = ans.claims[0].citations[0]
    assert cit.page >= 1 and len(cit.version_sha256) == 64 and cit.source_id
    out = render(ans)
    assert "p. " in out and "version " in out
    run = conn.execute("select status, partial, cost_usd > 0, answer is not null from agent_runs").fetchone()
    assert run == ("answered", False, True, True)
    kinds = [r[0] for r in conn.execute("select kind from agent_steps order by step_index").fetchall()]
    assert kinds == ["model", "tool", "model", "tool"]
    # Tools are typed and strict; retrieved text is wrapped as source data.
    assert all(t["strict"] for t in model.requests[0]["tools"])
    assert "<source_document" in last_tool_results(model.requests[1])[0]["content"]


def test_unverifiable_citation_is_repaired_or_dropped(tools):
    def script(request, n):
        if n == 0:
            return response(tool_use("search_evidence", {"query": "PRO-CTCAE", "coa_type": None, "sources": None}))
        return response(tool_use("submit_answer", {"abstain": False, "abstain_reason": None, "not_covered": None, "claims": [
            {"text": "Invented claim.", "chunk_ids": [999999], "support": "supported"}]}))

    model = ScriptedModel(script)
    ans = Agent(model, tools, MemoryTrace(), model="claude-opus-5-5").ask(Q)
    # First bad submission gets a repair request; the second is accepted with the claim dropped.
    repair = last_tool_results(model.requests[2])[0]
    assert repair.get("is_error") and "not retrieved" in repair["content"]
    assert ans.status == "abstained" and ans.dropped_claims == ["Invented claim."] and not ans.claims


def test_budget_exhaustion_returns_flagged_partial_answer(tools):
    def script(request, n):
        if [t["name"] for t in request["tools"]] == ["submit_answer"]:
            cids = [int(x) for x in __import__("re").findall(
                r'chunk_id="(\d+)"', str(request["messages"]))]
            return response(tool_use("submit_answer", {"abstain": False, "abstain_reason": None, "not_covered": None, "claims": [
                {"text": "Partial claim.", "chunk_ids": [cids[0]], "support": "supported"}]}))
        return response(tool_use("search_evidence", {"query": f"q{n}", "coa_type": None, "sources": None}))

    trace = MemoryTrace()
    model = ScriptedModel(script)
    ans = Agent(model, tools, trace, model="claude-opus-5-5", budget=Budget(max_model_calls=2)).ask(Q)
    assert ans.partial and ans.status == "incomplete" and ans.claims
    assert len(model.requests) == 3
    assert any(s["kind"] == "harness" and s["name"] == "budget_exhausted" for s in trace.steps)
    assert render(ans).startswith("[INCOMPLETE ANSWER")


def test_budget_exhaustion_without_submission_is_partial_and_empty(tools):
    def script(request, n):
        return response(tool_use("search_evidence", {"query": "x", "coa_type": None, "sources": None}))

    ans = Agent(ScriptedModel(script), tools, MemoryTrace(), model="claude-opus-5-5",
                budget=Budget(max_model_calls=1)).ask(Q)
    assert ans.partial and ans.status == "incomplete" and not ans.claims


def test_cost_budget_counts(tools):
    def script(request, n):
        return response(tool_use("search_evidence", {"query": "x", "coa_type": None, "sources": None}),
                        inp=100_000, out=10_000)

    ans = Agent(ScriptedModel(script), tools, MemoryTrace(), model="claude-opus-5-5",
                budget=Budget(max_cost_usd=0.5)).ask(Q)
    assert ans.partial and ans.model_calls == 2  # 0.6 USD after the first call, then one final call


def test_tool_limit_is_enforced(tools):
    def script(request, n):
        if n < 6:
            return response(tool_use("search_evidence", {"query": f"x{n}", "coa_type": None, "sources": None}))
        return response(tool_use("submit_answer", {"abstain": True, "abstain_reason": "test", "not_covered": None, "claims": []}))

    model = ScriptedModel(script)
    ans = Agent(model, tools, MemoryTrace(), model="claude-opus-5-5", budget=Budget(max_model_calls=10)).ask(Q)
    fifth = last_tool_results(model.requests[5])[0]
    assert fifth.get("is_error") and "Limit reached" in fifth["content"]
    assert ans.status == "abstained"


def test_record_and_replay_without_network(tools, tmp_path, monkeypatch):
    rec = Recording(Q, "claude-opus-5-5", "medium", Budget().__dict__)
    live = Agent(RecordingModelClient(ScriptedModel(search_then_answer), rec), RecordingTools(tools, rec),
                 MemoryTrace(), model="claude-opus-5-5").ask(Q)
    path = tmp_path / "run.json"
    rec.save(path)

    def no_network(*a, **k):
        raise OSError("network disabled in replay test")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    loaded = Recording.load(path)
    replayed = Agent(ReplayModelClient(loaded), ReplayTools(loaded), MemoryTrace(), model=loaded.model,
                     replayed=True).ask(loaded.question)
    assert [c.text for c in replayed.claims] == [c.text for c in live.claims]
    assert [[x.__dict__ for x in c.citations] for c in replayed.claims] == \
           [[x.__dict__ for x in c.citations] for c in live.claims]


def test_replay_detects_divergence():
    rec = Recording(Q, "claude-opus-5-5", "medium", Budget().__dict__,
                    tool_calls=[{"name": "search_evidence", "arguments": {"query": "a"}, "result": {}}])
    with pytest.raises(ReplayMismatch):
        ReplayTools(rec).run("search_evidence", {"query": "b"})


def test_committed_fixture_replays_deterministically(monkeypatch):
    """CI: a recorded run replays with no network and gives the same answer twice."""
    monkeypatch.setattr(socket.socket, "connect", lambda *a, **k: (_ for _ in ()).throw(OSError("no network")))
    fixtures = sorted((ROOT / "tests" / "fixtures" / "agent_runs").glob("*.json"))
    assert fixtures
    for path in fixtures:
        outs = []
        for _ in range(2):
            rec = Recording.load(path)
            client, tools_ = ReplayModelClient(rec), ReplayTools(rec)
            ans = Agent(client, tools_, MemoryTrace(), model=rec.model, effort=rec.effort,
                        budget=Budget(**rec.budget), replayed=True).ask(rec.question)
            assert client.remaining == 0 and tools_.remaining == 0
            assert ans.status in ("answered", "partially_answered", "abstained", "incomplete")
            for c in ans.claims:
                assert c.citations and all(x.page >= 1 and x.version_sha256 for x in c.citations)
            d = ans.to_dict()
            d.pop("run_id")
            outs.append(d)
        assert outs[0] == outs[1]


def test_partial_support_is_delimited(tools):
    def script(request, n):
        if n == 0:
            return response(tool_use("search_evidence", {"query": "missing data", "coa_type": None, "sources": None}))
        cid = chunk_ids_in(request)[0]
        return response(tool_use("submit_answer", {
            "abstain": False, "abstain_reason": None,
            "not_covered": "The sources do not give thresholds for acceptable missingness.",
            "claims": [{"text": "EMA notes missing questionnaires are frequent in oncology.",
                        "chunk_ids": [cid], "support": "partial"}]}))

    ans = Agent(ScriptedModel(script), tools, MemoryTrace(), model="claude-opus-5-5").ask(
        "What missing-data threshold invalidates a PRO analysis?")
    assert ans.status == "partially_answered" and not ans.partial
    out = render(ans)
    assert "(partial support)" in out and "Not covered by the sources:" in out


def test_system_prompt_asks_for_care_without_blanket_abstention():
    from coa.agent.harness import SYSTEM_PROMPT

    assert "answer that part" in SYSTEM_PROMPT and "does not give clinical advice" in SYSTEM_PROMPT
