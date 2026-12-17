"""Model client boundary. Responses are normalised to plain dicts so a run can
be recorded to JSON and replayed without the API."""
from __future__ import annotations

from typing import Any, Protocol

# USD per million tokens (input, output), from Anthropic's pricing table
# (checked 2026-12-16). Used only for the per-question cost budget and traces.
PRICES: dict[str, tuple[float, float]] = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-fable-5-2": (8.0, 40.0),
}


def cost_usd(model: str, usage: dict[str, Any], prices: tuple[float, float] | None = None) -> float:
    """Cost of one call. ``prices`` overrides the table (e.g. 0 for a local model);
    an unknown model without override is priced as the most expensive Claude model."""
    pin, pout = prices or PRICES.get(model, (8.0, 40.0))
    inp = (
        usage.get("input_tokens", 0)
        + 1.25 * (usage.get("cache_creation_input_tokens") or 0)
        + 0.1 * (usage.get("cache_read_input_tokens") or 0)
    )
    return (inp * pin + usage.get("output_tokens", 0) * pout) / 1_000_000


class ModelClient(Protocol):
    def create(self, request: dict[str, Any]) -> dict[str, Any]: ...


class AnthropicModelClient:
    """Claude via the Messages API.

    Uses server-side refusal fallbacks ("default" routing): if the model declines
    for a safety reason, the API re-runs the request on a fallback model in the
    same call. The trace records which model actually answered.
    """

    def __init__(self, api_key: str | None = None):
        """Credentials: an explicit key (ANTHROPIC_API_KEY in .env), otherwise whatever the SDK
        resolves from the environment, including an ``ant auth login`` profile."""
        import anthropic

        self._client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()

    def create(self, request: dict[str, Any]) -> dict[str, Any]:
        resp = self._client.beta.messages.create(
            **request,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        return resp.to_dict()


def make_client(settings) -> tuple[ModelClient, tuple[float, float] | None]:
    """Build the configured model client and its price override."""
    override = None
    if settings.llm_price_input is not None or settings.llm_price_output is not None:
        override = (settings.llm_price_input or 0.0, settings.llm_price_output or 0.0)
    if settings.llm_provider == "openai_compatible":
        from coa.agent.openai_compat import OpenAICompatibleClient

        return OpenAICompatibleClient(settings.llm_base_url, settings.llm_api_key), override or (0.0, 0.0)
    return AnthropicModelClient(settings.anthropic_api_key), override
