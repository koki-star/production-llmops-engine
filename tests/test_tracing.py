import pytest

from src.agent import backend
from src.agent.backend import LLMError, run_agent


def test_span_context_integrity(cache):
    result = run_agent("How do I request access to the staging Kubernetes cluster?", "s2", False, cache)
    spans = {s["name"]: s for s in result["spans"]}
    root = result["spans"][0]
    assert root["name"] == "chat_request" and root["parent_id"] is None
    assert "semantic_cache_lookup" in spans and "llm_generation" in spans and "tool_execution" in spans
    llm = spans["llm_generation"]
    assert llm["attributes"]["llm.token_count.prompt"] > 0
    assert llm["attributes"]["llm.token_count.completion"] > 0
    for s in result["spans"]:
        assert s["duration_ms"] > 0
        if s["name"] != "chat_request":
            assert s["parent_id"] is not None  # no orphan spans


def test_model_error_is_not_cached(cache, monkeypatch):
    def broken(question, context):
        raise LLMError("ConnectError: model is not running")

    monkeypatch.setattr(backend, "call_llm", broken)
    with pytest.raises(LLMError):
        run_agent("How do I set up the VPN at home?", "s3", False, cache)
    assert cache.clear() == 0
