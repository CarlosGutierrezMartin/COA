"""Runtime settings, read from environment variables or a local ``.env`` file.

Secrets are never stored in the repository. On Colab they come from Colab Secrets
and are exported as environment variables by the runner notebook.
"""
from __future__ import annotations

from functools import lru_cache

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
    top_k: int = Field(default=8, validation_alias="COA_TOP_K")
    use_reranker: bool = Field(default=True, validation_alias="COA_USE_RERANKER")

    # Agent
    anthropic_api_key: str | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")
    agent_model: str = Field(default="claude-opus-5-5", validation_alias="COA_AGENT_MODEL")
    agent_effort: str = Field(default="medium", validation_alias="COA_AGENT_EFFORT")
    agent_max_model_calls: int = Field(default=8, validation_alias="COA_AGENT_MAX_MODEL_CALLS")
    agent_max_total_tokens: int = Field(default=200_000, validation_alias="COA_AGENT_MAX_TOTAL_TOKENS")
    agent_max_cost_usd: float = Field(default=0.50, validation_alias="COA_AGENT_MAX_COST_USD")


@lru_cache
def get_settings() -> Settings:
    return Settings()
