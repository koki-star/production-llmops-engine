from fastapi.testclient import TestClient

from src import main


def test_health_ok_with_redis():
    with TestClient(main.app) as client:
        r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["redis"] == "connected"


def test_blank_message_returns_422():
    with TestClient(main.app) as client:
        r = client.post("/api/chat", json={"message": "   "})
    assert r.status_code == 422


def test_too_long_message_returns_422():
    with TestClient(main.app) as client:
        r = client.post("/api/chat", json={"message": "a" * 501})
    assert r.status_code == 422


def test_model_down_returns_502(monkeypatch):
    from src.agent import backend

    def broken(question, context):
        raise backend.LLMError("ConnectError: model is not running")

    monkeypatch.setattr(backend, "call_llm", broken)
    with TestClient(main.app) as client:
        r = client.post("/api/chat", json={"message": "How do I set up the VPN at home?"})
    assert r.status_code == 502


def test_redis_down_health_503_and_chat_still_answers(monkeypatch):
    from src.cache.semantic_cache import SemanticCache

    import redis

    down = SemanticCache(client=redis.Redis.from_url("redis://localhost:6390/0", socket_connect_timeout=0.2))
    monkeypatch.setattr(main, "cache", down)
    with TestClient(main.app) as client:
        health = client.get("/health")
        chat = client.post("/api/chat", json={"message": "How do I set up the VPN at home?"})
    assert health.status_code == 503
    assert chat.status_code == 200
    assert chat.json()["cache_error"] is not None
