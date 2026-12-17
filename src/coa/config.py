"""Runtime settings, read from environment variables or a local ``.env`` file.

Secrets are never stored in the repository. On Colab they come from Colab Secrets
and are exported as environment variables by the runner notebook.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

EMBEDDING_MODEL = "BAAI/bge-m3"
# Pinned Hugging Face commit (checked 2026-12-16 at https://huggingface.co/api/models/BAAI/bge-m3).
EMBEDDING_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
EMBEDDING_DIM = 1024

RERANKER_MODEL = "BAAI/bge-reranker-v2-m3"
# Pinned Hugging Face commit (checked 2026-12-16 at https://huggingface.co/api/models/BAAI/bge-reranker-v2-m3).
RERANKER_REVISION = "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=True)

    database_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices("COA_DATABASE_URL", "SUPABASE_DB_URL", "DATABASE_URL"),
    )
    data_dir: str = Field(default="data", validation_alias="COA_DATA_DIR")
    device: str | None = Field(default=None, validation_alias="COA_DEVICE")

    # Chunking
    chunk_max_tokens: int = Field(default=512, validation_alias="COA_CHUNK_MAX_TOKENS")

    # Retrieval
    hybrid_candidates: int = Field(default=40, validation_alias="COA_HYBRID_CANDIDATES")
    rrf_k: int = Field(default=50, validation_alias="COA_RRF_K")
    # Full-text ranking and its weight in fusion (docs/experiments/2026-12-fts-and-fusion.md)
    fts_ranking: Literal["bm25", "ts_rank_cd"] = Field(default="bm25", validation_alias="COA_FTS_RANKING")
    fts_weight: float = Field(default=1.0, validation_alias="COA_FTS_WEIGHT")
    top_k: int = Field(default=8, validation_alias="COA_TOP_K")
    # "auto": rerank only when a GPU is available. On CPU, bge-reranker-v2-m3 takes
    # about 49 s per query for 40 candidates (measured in the ml CI job, 4 CPUs).
    use_reranker: bool | Literal["auto"] = Field(default="auto", validation_alias="COA_USE_RERANKER")

    @property
    def agent_model(self) -> str:
        """COA_AGENT_MODEL, or the default for the provider: an open-weights model
        served by Ollama/vLLM, or Claude Opus 5.5 for the Claude API."""
        if self.agent_model_override:
            return self.agent_model_override
        return "claude-opus-5-5" if self.llm_provider == "anthropic" else "qwen3:8b"

    def reranker_enabled(self) -> bool:
        if self.use_reranker == "auto":
            from coa.ingest.embed import pick_device

            return pick_device(self.device) == "cuda"
        return bool(self.use_reranker)

    # Agent / LLM. provider "anthropic" (Claude API) or "openai_compatible"
    # (Ollama, vLLM or any /v1/chat/completions server with function tools).
    llm_provider: Literal["anthropic", "openai_compatible"] = Field(
        default="openai_compatible", validation_alias="COA_LLM_PROVIDER")
    llm_base_url: str = Field(default="http://localhost:11434/v1", validation_alias="COA_LLM_BASE_URL")
    llm_api_key: str | None = Field(default=None, validation_alias="COA_LLM_API_KEY")
    # USD per million tokens for providers outside the built-in Claude price table
    # (a local model costs 0).
    llm_price_input: float | None = Field(default=None, validation_alias="COA_LLM_PRICE_INPUT")
    llm_price_output: float | None = Field(default=None, validation_alias="COA_LLM_PRICE_OUTPUT")
    anthropic_api_key: str | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")
    agent_model_override: str | None = Field(default=None, validation_alias="COA_AGENT_MODEL")
    agent_effort: str = Field(default="medium", validation_alias="COA_AGENT_EFFORT")
    agent_max_model_calls: int = Field(default=8, validation_alias="COA_AGENT_MAX_MODEL_CALLS")
    agent_max_total_tokens: int = Field(default=200_000, validation_alias="COA_AGENT_MAX_TOTAL_TOKENS")
    agent_max_cost_usd: float = Field(default=0.50, validation_alias="COA_AGENT_MAX_COST_USD")


@lru_cache
def get_settings() -> Settings:
    return Settings()
