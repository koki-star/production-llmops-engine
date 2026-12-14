from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    redis_url: str = "redis://localhost:6379/0"
    semantic_cache_threshold: float = Field(0.95, ge=0.5, le=1.0)
    cache_ttl_seconds: int = Field(86400, gt=0)
    cache_index_name: str = "idx:llm_cache"
    cache_prefix: str = "llmcache:"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"

    llm_backend: Literal["mock", "ollama"] = "mock"
    mock_latency_seconds: float = 1.5
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5vl:3b"
    llm_timeout_seconds: float = 120

    # estimated prices, the local model does not really cost money
    price_per_1k_prompt_tokens: float = 0.0025
    price_per_1k_completion_tokens: float = 0.01

    phoenix_collector_url: str = ""
    phoenix_ui_url: str = "http://localhost:6006"
    phoenix_project: str = "production-llmops"


settings = Settings()
