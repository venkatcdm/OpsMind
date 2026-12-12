from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="OPSMIND_",
        extra="ignore",
    )

    host: str = "0.0.0.0"
    port: int = 8000
    log_level: str = "info"

    qdrant_url: str = "http://localhost:6333"
    qdrant_collection: str = "opsmind_chunks"

    redis_url: str = "redis://localhost:6379/0"
    redis_query_ttl_seconds: int = 3600
    redis_embedding_ttl_seconds: int = 86400

    embedding_model: str = "BAAI/bge-small-en-v1.5"
    reranker_model: str = "BAAI/bge-reranker-base"
    hf_inference_model: str = "meta-llama/Meta-Llama-3-8B-Instruct"
    local_llm_model: str = "Qwen/Qwen2.5-1.5B-Instruct"
    hf_api_token: str | None = Field(default=None)

    retrieval_score_threshold: float = 0.35
    retrieval_top_k: int = 20
    rerank_top_k: int = 5

    chunk_size: int = 800
    chunk_overlap: int = 120


@lru_cache
def get_settings() -> Settings:
    return Settings()