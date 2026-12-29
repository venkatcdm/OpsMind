from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="OPSMIND_",
        extra="ignore",
    )

    host: str = "0.0.0.0"
    port: int = 8000
    ui_port: int = 7860
    log_level: str = "info"
    api_base_url: str = "http://127.0.0.1:8000"

    qdrant_url: str = "http://localhost:6333"
    qdrant_collection: str = "opsmind_chunks"

    redis_url: str = "redis://localhost:6379/0"
    redis_query_ttl_seconds: int = 3600
    redis_embedding_ttl_seconds: int = 86400

    embedding_model: str = "BAAI/bge-small-en-v1.5"
    reranker_model: str = "BAAI/bge-reranker-base"
    # HF token: downloads embedding/reranker weights and auth for the Inference router (SETUP_SECRETS.md).
    hf_api_token: str | None = Field(default=None)

    # Any OpenAI-compatible /chat/completions endpoint (default: Hugging Face Inference router)
    llm_base_url: str = "https://router.huggingface.co/v1"
    llm_api_key: str | None = None
    llm_model: str = "Qwen/Qwen2.5-7B-Instruct"
    llm_timeout_seconds: float = 90.0
    # Writes and grades evaluation questions; empty = llm_model. A stronger model here gives fairer grades.
    eval_model: str | None = None
    # Default mode; each request can override it.
    # rag: fixed retrieve-then-answer pipeline. agent: LangChain agent that calls retrieval as a tool.
    answer_mode: Literal["rag", "agent"] = "rag"
    agent_max_searches: int = 2
    # auto | hashing | openai (auto = sentence-transformers on this machine when HF hub is reachable)
    embedding_backend: str = "auto"
    embedding_base_url: str | None = None  # defaults to llm_base_url
    embedding_api_key: str | None = None
    # auto | lexical | cross_encoder | none (rank by vector similarity only)
    reranker_backend: str = "lexical"

    # bge-small on-topic chunks typically score 0.55–0.85; run scripts/calibrate_threshold.py after model changes
    retrieval_score_threshold: float = 0.42
    # Share of meaningful question words that must appear in a chunk (lexical reranker only)
    min_lexical_relevance: float = 0.34
    # Without a reranker, chunks down to (threshold - context_slack) are passed to the LLM
    context_slack: float = 0.12
    retrieval_top_k: int = 20
    rerank_top_k: int = 5

    chunk_size: int = 800
    chunk_overlap: int = 120

    # Comma-separated keys clients send as X-API-Key. Empty = auth off (local dev only).
    api_keys: str = ""
    # Client-side key the UI / evals send to the API
    api_key: str | None = None
    ui_username: str | None = None
    ui_password: str | None = None
    rate_limit_per_minute: int = 60
    max_upload_mb: int = 25
    max_upload_files: int = 20
    cors_origins: str = ""
    # Shared secret Alertmanager sends as a bearer token; empty accepts any caller (local dev).
    alert_webhook_token: str | None = None

    seed_on_startup: bool = True
    seed_runbooks_dir: Path = Field(default=PROJECT_ROOT / "data" / "seed_runbooks")
    test_mode: bool = False

    sharepoint_tenant_id: str | None = None
    sharepoint_client_id: str | None = None
    sharepoint_client_secret: str | None = None
    sharepoint_site_url: str | None = None
    sharepoint_drive_path: str | None = None

    google_service_account_json: Path | None = None
    google_drive_folder_id: str | None = None

    confluence_url: str | None = None
    confluence_email: str | None = None
    confluence_api_token: str | None = None
    confluence_space_key: str | None = None


    @property
    def api_key_set(self) -> set[str]:
        return {k.strip() for k in self.api_keys.split(",") if k.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()