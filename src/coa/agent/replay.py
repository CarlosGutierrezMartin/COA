"""Record a run's model responses and tool results, and replay them without
the API or the database. Replays are deterministic: the harness logic
(limits, citation checks, traces) runs again on the recorded inputs."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

FORMAT = 1


class ReplayMismatch(AssertionError):
    pass


@dataclass
class Recording:
    question: str
    model: str
    effort: str
    budget: dict
    model_responses: list[dict] = field(default_factory=list)
    tool_calls: list[dict] = field(default_factory=list)
    recorded_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    synthetic: bool = False
    note: str | None = None

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"format": FORMAT, **self.__dict__}
        path.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "Recording":
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.pop("format", None) != FORMAT:
            raise ValueError(f"{path}: unsupported recording format")
        return cls(**data)


class RecordingModelClient:
    def __init__(self, inner, recording: Recording):
        self.inner, self.recording = inner, recording

    def create(self, request: dict[str, Any]) -> dict[str, Any]:
        resp = self.inner.create(request)
        self.recording.model_responses.append(resp)
        return resp


class RecordingTools:
    def __init__(self, inner, recording: Recording):
        self.inner, self.recording = inner, recording

    def run(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        result = self.inner.run(name, args)
        self.recording.tool_calls.append({"name": name, "arguments": args, "result": result})
        return result


class ReplayModelClient:
    def __init__(self, recording: Recording):
        self._responses = list(recording.model_responses)
        self.model = recording.model

    def create(self, request: dict[str, Any]) -> dict[str, Any]:
        if request["model"] != self.model:
            raise ReplayMismatch(f"model {request['model']} != recorded {self.model}")
        if not self._responses:
            raise ReplayMismatch("the harness asked for more model calls than were recorded")
        return json.loads(json.dumps(self._responses.pop(0)))

    @property
    def remaining(self) -> int:
        return len(self._responses)


class ReplayTools:
    def __init__(self, recording: Recording):
        self._calls = list(recording.tool_calls)

    def run(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if not self._calls:
            raise ReplayMismatch(f"unexpected tool call {name}")
        rec = self._calls.pop(0)
        if rec["name"] != name or rec["arguments"] != args:
            raise ReplayMismatch(f"tool call {name}({args}) != recorded {rec['name']}({rec['arguments']})")
        return json.loads(json.dumps(rec["result"]))

    @property
    def remaining(self) -> int:
        return len(self._calls)
