"""Scripted model responses for harness tests (no API)."""
from __future__ import annotations

import itertools

_ids = itertools.count(1)


def tool_use(name: str, inp: dict) -> dict:
    return {"type": "tool_use", "id": f"toolu_{next(_ids):04d}", "name": name, "input": inp}


def response(*blocks: dict, stop: str = "tool_use", model: str = "claude-opus-5-5",
             inp: int = 1000, out: int = 200) -> dict:
    return {"id": f"msg_{next(_ids):04d}", "type": "message", "role": "assistant", "model": model,
            "content": list(blocks), "stop_reason": stop,
            "usage": {"input_tokens": inp, "output_tokens": out}}


class ScriptedModel:
    """Calls ``script(request, n)`` for the n-th call; records the requests."""

    def __init__(self, script):
        self.script, self.requests = script, []

    def create(self, request):
        self.requests.append(request)
        return self.script(request, len(self.requests) - 1)


def last_tool_results(request) -> list[dict]:
    content = request["messages"][-1]["content"]
    return [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"]


def chunk_ids_in(request) -> list[int]:
    import re

    text = " ".join(r["content"] for r in last_tool_results(request) if isinstance(r["content"], str))
    return [int(x) for x in re.findall(r'chunk_id="(\d+)"', text)]
