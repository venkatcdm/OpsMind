from functools import lru_cache
from pathlib import Path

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
    hf_api_token: str | None = Field(default=None)

    # Any OpenAI-compatible /chat/completions endpoint (see SETUP_SECRETS.md)
    llm_base_url: str = "https://router.huggingface.co/v1"
    llm_api_key: str | None = None
    llm_model: str = "Qwen/Qwen2.5-7B-Instruct"
    llm_timeout_seconds: float = 30.0
    # auto | hashing | sentence_transformers
    embedding_backend: str = "auto"
    # auto | lexical | cross_encoder
    reranker_backend: str = "auto"

    # Hashing embeddings score differently than ST models — keep lower default
    retrieval_score_threshold: float = 0.05
    # Share of meaningful question words that must appear in a chunk (lexical reranker only)
    min_lexical_relevance: float = 0.34
    retrieval_top_k: int = 20
    rerank_top_k: int = 5

    chunk_size: int = 800
    chunk_overlap: int = 120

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


@lru_cache
def get_settings() -> Settings:
    return Settings()