"""OpenAI-compatible chat completions client (Ollama, vLLM, llama.cpp server, ...).

The harness speaks one internal message format (content blocks: text, tool_use,
tool_result). This client translates it to /v1/chat/completions with function
tools and back, so an open model served locally can replace Claude by
configuration alone. Anthropic-only request fields (thinking, effort) are ignored.
"""
from __future__ import annotations

import json
from typing import Any

import httpx


def to_chat_messages(system: str | None, messages: list[dict]) -> list[dict]:
    out: list[dict] = [{"role": "system", "content": system}] if system else []
    for m in messages:
        content = m["content"]
        if isinstance(content, str):
            out.append({"role": m["role"], "content": content})
            continue
        if m["role"] == "assistant":
            text = "".join(b.get("text", "") for b in content if b.get("type") == "text")
            calls = [
                {"id": b["id"], "type": "function",
                 "function": {"name": b["name"], "arguments": json.dumps(b["input"], ensure_ascii=False)}}
                for b in content if b.get("type") == "tool_use"
            ]
            msg: dict[str, Any] = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
            continue
        texts = []
        for b in content:
            if b.get("type") == "tool_result":
                body = b["content"] if isinstance(b["content"], str) else json.dumps(b["content"])
                if b.get("is_error"):
                    body = "ERROR: " + body
                out.append({"role": "tool", "tool_call_id": b["tool_use_id"], "content": body})
            elif b.get("type") == "text":
                texts.append(b["text"])
        if texts:
            out.append({"role": "user", "content": "\n".join(texts)})
    return out


def to_chat_tools(tools: list[dict]) -> list[dict]:
    return [
        {"type": "function",
         "function": {"name": t["name"], "description": t.get("description", ""),
                      "parameters": t["input_schema"]}}
        for t in tools
    ]


STOP = {"tool_calls": "tool_use", "stop": "end_turn", "length": "max_tokens", "content_filter": "refusal"}


def from_chat_response(data: dict, model: str) -> dict:
    choice = data["choices"][0]
    msg = choice.get("message") or {}
    blocks: list[dict] = []
    if msg.get("content"):
        blocks.append({"type": "text", "text": msg["content"]})
    for i, call in enumerate(msg.get("tool_calls") or []):
        fn = call.get("function") or {}
        args = fn.get("arguments") or "{}"
        try:
            parsed = json.loads(args) if isinstance(args, str) else args
        except json.JSONDecodeError:
            parsed = {"_unparseable_arguments": args}
        blocks.append({"type": "tool_use", "id": call.get("id") or f"call_{i}", "name": fn.get("name"),
                       "input": parsed})
    stop = STOP.get(choice.get("finish_reason"), "end_turn")
    if any(b["type"] == "tool_use" for b in blocks):
        stop = "tool_use"
    usage = data.get("usage") or {}
    return {
        "id": data.get("id"), "type": "message", "role": "assistant",
        "model": data.get("model") or model, "content": blocks, "stop_reason": stop,
        "usage": {"input_tokens": usage.get("prompt_tokens", 0),
                  "output_tokens": usage.get("completion_tokens", 0)},
    }


class OpenAICompatibleClient:
    def __init__(self, base_url: str, api_key: str | None = None, timeout: float = 600.0, transport=None):
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = httpx.Client(base_url=base_url.rstrip("/"), headers=headers, timeout=timeout,
                                  transport=transport)

    def create(self, request: dict[str, Any]) -> dict[str, Any]:
        body = {
            "model": request["model"],
            "messages": to_chat_messages(request.get("system"), request["messages"]),
            "tools": to_chat_tools(request.get("tools") or []),
            "max_tokens": request.get("max_tokens"),
            "temperature": 0,
        }
        resp = self._http.post("/chat/completions", json=body)
        resp.raise_for_status()
        return from_chat_response(resp.json(), request["model"])
