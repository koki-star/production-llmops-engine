from src.agent.backend import run_agent

STAGING = "How do I request access to the staging Kubernetes cluster?"


def test_exact_match_hit(cache):
    cache.set(STAGING, "Open a ticket in the Access Portal.", tokens_used=120)
    found = cache.get(STAGING)
    assert found is not None
    assert found["cached"] is True
    assert found["similarity"] > 0.99


def test_paraphrase_hit(cache):
    cache.set("How do I reset my password?", "Use the Self-Service page.", tokens_used=80)
    found = cache.get("How can I reset my password?")
    assert found is not None
    assert found["cached"] is True
    assert found["similarity"] >= 0.95


def test_canvas_paraphrase_is_below_threshold(cache):
    # the Canvas example pair scores about 0.76 with all-MiniLM-L6-v2, so at 0.95 it is a miss, not a false hit
    cache.set("How do I reset my password?", "Use the Self-Service page.", tokens_used=80)
    found = cache.lookup("What are the steps to change my login password?")
    assert found["cached"] is False
    assert found["similarity"] < 0.95


def test_dissimilar_miss(cache):
    cache.set("How do I reset my password?", "Use the Self-Service page.", tokens_used=80)
    found = cache.lookup("Where is the on-call schedule for incidents?")
    assert found["cached"] is False
    assert found["similarity"] < 0.80


def test_miss_then_hit(cache):
    first = run_agent(STAGING, "s1", False, cache)
    second = run_agent("How do I get access to the staging Kubernetes cluster?", "s1", False, cache)
    assert first["cache_status"] == "MISS" and first["llm_called"] is True
    assert second["cache_status"] == "HIT" and second["llm_called"] is False
    assert second["answer"] == first["answer"]
    assert second["latency_ms"] < 25


def test_force_refresh_bypass(cache):
    run_agent(STAGING, "s1", False, cache)
    fresh = run_agent(STAGING, "s1", True, cache)
    assert fresh["cache_status"] == "BYPASS"
    assert fresh["bypass_reason"] == "force_refresh"
    assert fresh["llm_called"] is True


def test_personal_and_time_questions_are_not_cached(cache):
    private = "My employee id is 48213, how do I reset my password?"
    r1 = run_agent(private, "s1", False, cache)
    r2 = run_agent(private, "s1", False, cache)
    clock = run_agent("What time is it right now on the server?", "s1", False, cache)
    assert r1["bypass_reason"] == "personal_data" and r2["cache_status"] == "BYPASS"
    assert clock["bypass_reason"] == "time_sensitive"
    assert cache.clear() == 0  # nothing was saved
