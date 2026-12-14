import os

# tests use the mock model and their own Redis index, so the demo cache is not touched
os.environ["REDIS_URL"] = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/0")
os.environ["LLM_BACKEND"] = "mock"
os.environ["MOCK_LATENCY_SECONDS"] = "0.2"
os.environ["CACHE_INDEX_NAME"] = "idx:test_llm_cache"
os.environ["CACHE_PREFIX"] = "testcache:"
os.environ["PHOENIX_COLLECTOR_URL"] = ""

import pytest  # noqa: E402

from src.cache.semantic_cache import SemanticCache  # noqa: E402


@pytest.fixture
def cache():
    c = SemanticCache()
    c.clear()
    yield c
    c.clear()
