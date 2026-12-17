"""Typed tool contracts. The JSON schemas sent to the model are generated from
these Pydantic models, so validation and documentation come from one place."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchEvidenceInput(_Strict):
    query: str = Field(description="Search query in the user's words or English keywords.")
    coa_type: str | None = Field(description="Optional filter: PRO, ClinRO, ObsRO or PerfO. null for none.")
    sources: list[str] | None = Field(description="Optional list of source ids to restrict to. null for all.")


class GetPassageInput(_Strict):
    chunk_id: int = Field(description="chunk_id returned by search_evidence.")


class Claim(_Strict):
    text: str = Field(description="One factual statement, in the language of the question.")
    chunk_ids: list[int] = Field(description="chunk_ids of the passages that support this statement.")
    support: Literal["verbatim", "supported", "partial"] = Field(
        description="verbatim: the passage says practically the same (quote figures, dates, names and "
        "requirements exactly). supported: a faithful synthesis of the cited passages. partial: they "
        "support it only in part (narrower scope, other population, jurisdiction or date); say which "
        "part in the text.")


class SubmitAnswerInput(_Strict):
    abstain: bool = Field(description="true when the passages do not answer the question.")
    abstain_reason: str | None = Field(description="Why the corpus cannot answer, when abstaining; else null.")
    claims: list[Claim] = Field(description="Statements that answer the question, each with citations. Empty when abstaining.")
    not_covered: str | None = Field(
        description="What part of the question the passages do not answer, or null if fully covered.")


TOOL_DESCRIPTIONS = {
    "search_evidence": (
        "Hybrid search (full text + embeddings, reranked) over the indexed public COA documents. "
        "Returns up to 8 passages with chunk_id, source, page and text."
    ),
    "get_passage": "Full text and exact location (source, version, page, box) of one passage by chunk_id.",
    "submit_answer": (
        "Submit the final answer. Call it exactly once, at the end. Every claim must cite the chunk_ids "
        "of passages you retrieved in this conversation. Abstain when the passages do not answer."
    ),
}

CONTRACTS: dict[str, type[_Strict]] = {
    "search_evidence": SearchEvidenceInput,
    "get_passage": GetPassageInput,
    "submit_answer": SubmitAnswerInput,
}


def _clean(schema: Any) -> Any:
    if isinstance(schema, dict):
        return {k: _clean(v) for k, v in schema.items() if k != "title"}
    if isinstance(schema, list):
        return [_clean(v) for v in schema]
    return schema


def tool_definitions(names: list[str] | None = None) -> list[dict]:
    names = names or list(CONTRACTS)
    return [
        {
            "name": n,
            "description": TOOL_DESCRIPTIONS[n],
            "input_schema": _clean(CONTRACTS[n].model_json_schema()),
            "strict": True,
        }
        for n in names
    ]
