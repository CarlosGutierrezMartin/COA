"""The agent runs unchanged against an OpenAI-compatible server (Ollama, vLLM)."""
import json

import httpx

from coa.agent.harness import Agent
from coa.agent.openai_compat import OpenAICompatibleClient, from_chat_response, to_chat_messages
from coa.agent.trace import MemoryTrace


class StubTools:
    def run(self, name, args):
        return {"passages": [{
            "chunk_id": 7, "text": "Physical function is a core outcome.", "section_path": ["Core"],
            "page": 4, "page_end": 4, "classification": "P1_public_redistributable",
            "source_id": "fda-core-pros-2024", "source_title": "Core PROs", "issuer": "FDA",
            "url": "https://example.org", "version_id": 1, "version_sha256": "a" * 64,
            "retrieved_at": "2026-12-16", "score": 0.9}]}


def test_message_translation_round_trip():
    msgs = [
        {"role": "user", "content": "Q?"},
        {"role": "assistant", "content": [
            {"type": "thinking", "thinking": "", "signature": "x"},
            {"type": "text", "text": "Searching."},
            {"type": "tool_use", "id": "t1", "name": "search_evidence", "input": {"query": "q"}}]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "data"},
            {"type": "text", "text": "Budget reached."}]},
    ]
    out = to_chat_messages("SYS", msgs)
    assert [m["role"] for m in out] == ["system", "user", "assistant", "tool", "user"]
    assert out[2]["tool_calls"][0]["function"]["arguments"] == '{"query": "q"}'
    resp = from_chat_response({"choices": [{"finish_reason": "tool_calls", "message": {
        "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {
            "name": "get_passage", "arguments": '{"chunk_id": 3}'}}]}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 2}}, "qwen3")
    assert resp["stop_reason"] == "tool_use" and resp["content"][0]["input"] == {"chunk_id": 3}
    assert resp["usage"] == {"input_tokens": 10, "output_tokens": 2}


def test_agent_loop_over_openai_compatible_server():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            tc = {"id": "c1", "type": "function", "function": {
                "name": "search_evidence",
                "arguments": json.dumps({"query": "core outcomes", "coa_type": None, "sources": None})}}
        else:
            tc = {"id": "c2", "type": "function", "function": {
                "name": "submit_answer", "arguments": json.dumps({
                    "abstain": False, "abstain_reason": None, "not_covered": None,
                    "claims": [{"text": "Physical function is a core outcome.", "chunk_ids": [7],
                                "support": "supported"}]})}}
        return httpx.Response(200, json={"model": body["model"], "choices": [{
            "finish_reason": "tool_calls", "message": {"content": None, "tool_calls": [tc]}}],
            "usage": {"prompt_tokens": 500, "completion_tokens": 50}})

    client = OpenAICompatibleClient("http://ollama.test/v1", transport=httpx.MockTransport(handler))
    ans = Agent(client, StubTools(), MemoryTrace(), model="qwen3:8b", prices=(0.0, 0.0)).ask("Core outcomes?")
    assert ans.status == "answered" and ans.cost_usd == 0.0
    assert ans.claims[0].citations[0].page == 4
    assert calls[0]["tools"][0]["type"] == "function"
    assert calls[1]["messages"][-1]["role"] == "tool"
    assert "<source_document" in calls[1]["messages"][-1]["content"]
