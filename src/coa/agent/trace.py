"""Trace sinks: where agent runs and steps are written."""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

import psycopg


class TraceSink(Protocol):
    def start(self, run_id: uuid.UUID, question: str, model: str, budget: dict, replayed: bool) -> None: ...
    def step(self, run_id: uuid.UUID, index: int, **fields: Any) -> None: ...
    def finish(self, run_id: uuid.UUID, **fields: Any) -> None: ...


@dataclass
class MemoryTrace:
    runs: dict[uuid.UUID, dict] = field(default_factory=dict)
    steps: list[dict] = field(default_factory=list)

    def start(self, run_id, question, model, budget, replayed):
        self.runs[run_id] = {"question": question, "model": model, "budget": budget, "replayed": replayed}

    def step(self, run_id, index, **fields):
        self.steps.append({"run_id": run_id, "step_index": index, **fields})

    def finish(self, run_id, **fields):
        self.runs[run_id].update(fields)


class DbTrace:
    """Writes to agent_runs / agent_steps; each write commits so a crash keeps the partial trace."""

    def __init__(self, conn: psycopg.Connection):
        self.conn = conn

    def start(self, run_id, question, model, budget, replayed):
        with self.conn.transaction():
            self.conn.execute(
                """insert into agent_runs (id, question, model, budget, replayed)
                   values (%s, %s, %s, %s, %s)""",
                (run_id, question, model, json.dumps(budget), replayed),
            )

    def step(self, run_id, index, **f):
        with self.conn.transaction():
            self.conn.execute(
                """insert into agent_steps (run_id, step_index, kind, name, arguments, result, is_error,
                       input_tokens, output_tokens, latency_ms, model)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (run_id, index, f["kind"], f.get("name"), _j(f.get("arguments")), _j(f.get("result")),
                 f.get("is_error", False), f.get("input_tokens"), f.get("output_tokens"),
                 f.get("latency_ms"), f.get("model")),
            )

    def finish(self, run_id, **f):
        with self.conn.transaction():
            self.conn.execute(
                """update agent_runs set status = %s, partial = %s, usage = %s, cost_usd = %s,
                       answer = %s, error = %s, finished_at = now()
                   where id = %s""",
                (f["status"], f["partial"], json.dumps(f["usage"]), f["cost_usd"], _j(f.get("answer")),
                 f.get("error"), run_id),
            )


def _j(v: Any) -> str | None:
    return None if v is None else json.dumps(v, default=str)
