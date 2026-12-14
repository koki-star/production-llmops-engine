# AI Prompt Log

## Initial prompt

```txt
You are a Principal AI Platform and LLMOps Infrastructure Architect.
Build a production-grade, containerized LLMOps service in Python 3.11+ featuring distributed tracing with Langfuse, an in-memory semantic cache using Redis Vector Similarity Search, and a FastAPI backend.

Architecture & Requirements:
Semantic Cache (src/cache/semantic_cache.py):
   - Ingest user query strings, generate dense embeddings using `text-embedding-3-small` or `sentence-transformers/all-MiniLM-L6-v2`.
   - Connect to Redis. Implement index creation with RediSearch vector indexing (HNSW or FLAT index, COSINE distance metric).
   - Method `get(query_text: str) -> Optional[dict]`:
     * Embed query; run KNN vector query against Redis.
     * If nearest neighbor cosine similarity >= 0.95 (distance <= 0.05), return cached response payload with metadata: `{"cached": True, "similarity": float, "response": str, "tokens_saved": int}`.
   - Method `set(query_text: str, response_text: str, tokens_used: int, ttl: int = 86400)`:
     * Store embedding vector, text, and response with a 24-hour TTL.

Distributed Tracing (src/telemetry/tracing.py):
   - Initialize Langfuse (or OpenTelemetry) client.
   - Instrument the agent workflow:
     * Root Trace: User Session ID, input prompt, metadata (cache hit vs miss).
     * Child Span 1: "Semantic Cache Lookup" (records duration, score, hit/miss status).
     * Child Span 2: "LLM Generation" (records model name, input/output token counts, calculated USD cost, latency).
     * Child Span 3: "Tool Execution" (records tool name, arguments, and return payload).

FastAPI Backend (src/main.py):
   - Endpoint `POST /api/chat`: Ingests `{"message": str, "session_id": str, "force_refresh": bool}`.
   - Checks semantic cache (unless `force_refresh=True`).
   - If hit: emits trace with cache metadata and returns response in <25ms.
   - If miss: invokes LLM agent, stores result in semantic cache, logs full waterfall trace, and returns response.
   - Endpoint `GET /health`: Checks Redis connection and returns system status.

Containerization:
   - Provide a multi-stage `Dockerfile` for the Python FastAPI application using `uv`.
   - Provide a `docker-compose.yml` orchestrating:
     * `api`: The FastAPI backend running on port 8000.
     * `redis`: Official `redis/redis-stack-server:latest` (with RediSearch enabled) on port 6379 with persistent volume.

Provide clean, modular, production-ready code split across the designated files.
```

I did not use a paid model API key or a Langfuse account. I used the local model in Ollama and Arize Phoenix running in Docker. The assignment allows Phoenix for tracing and all-MiniLM-L6-v2 for embeddings.

## What the first version had

I did not save a separate copy of the first generated version, so I do not paste it here. The files in this project are that first version plus the fixes below. It had the files from the assignment layout: a Redis cache with an HNSW index, OpenTelemetry spans, the FastAPI endpoints, a 2 stage Dockerfile and a docker-compose.yml with api, redis and phoenix. The tests all passed on the first run. The 2 problems below only showed up when I ran the real containers.

## Code audit

### 1. Real bug: Phoenix rejected every trace (401 Unauthorized)

The newest Phoenix image turns on login by default. My app sent spans without a key, so Phoenix answered 401 and no traces showed up. The app log said:

```txt
Failed to export spans batch code: 401, reason: Unauthorized
```

Before (docker-compose.yml):

```yaml
  phoenix:
    image: arizephoenix/phoenix:latest
    environment:
      PHOENIX_WORKING_DIR: /mnt/data
```

After:

```yaml
  phoenix:
    image: arizephoenix/phoenix:latest
    environment:
      PHOENIX_WORKING_DIR: /mnt/data
      # local demo only: no login, and no usage data sent out
      PHOENIX_ENABLE_AUTH: "false"
      PHOENIX_TELEMETRY_ENABLED: "false"
```

After the change Phoenix answered 200 OK and the traces showed up in the `production-llmops` project. This is only OK because Phoenix runs on my computer and the port is bound to 127.0.0.1. A shared or cloud Phoenix should keep login on and send an API key from a secret.

### 2. Real bug: cache hits were slower than 25 ms in the container

The first cache hit in the container took 55 ms, and the next ones took about 22 to 25 ms before the change. Almost all of the time was the embedding step. I tested the embedding speed in the container: 23 ms with 10 threads and 17 ms with 1 thread.

Before (`src/cache/semantic_cache.py` and `src/main.py`):

```python
@lru_cache
def get_embedder():
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(settings.embedding_model, device="cpu")
```

```python
    embed("warm up")  # load the embedding model once so the first hit is fast
```

After:

```python
@lru_cache
def get_embedder():
    import torch
    from sentence_transformers import SentenceTransformer

    # one thread is faster for one short question, and keeps cache hits under 25 ms
    torch.set_num_threads(1)
    return SentenceTransformer(settings.embedding_model, device="cpu")
```

```python
    for _ in range(3):
        embed("warm up the embedding model")  # so the first real request is not slow
```

After the fix, most hits took about 15 to 20 ms. The first hit after a pause of 5 seconds or more still took about 35 to 60 ms. I tried a small loop that keeps the model warm and a single thread for all embedding work. Neither made the first hit after a pause reliably faster, so I removed both. This part is better but not fixed.

## Other things I checked

- Distance vs similarity: Redis gives cosine distance, not similarity. The code uses `distance <= 1 - 0.95`. A test checks that a different question is a miss (similarity under 0.80).
- The Canvas paraphrase pair scores about 0.76 with all-MiniLM-L6-v2, so it is a miss at 0.95. A test checks this so it is not a false hit.
- Orphan spans: the endpoint is a normal (not async) function, so every step runs in the same thread and the same trace. A test checks that every span except the root has a parent.
- Cache pollution: personal data and time questions are never saved, and a failed model call saves nothing. Tests check both.
- Docker: the image runs as `appuser`, and `.dockerignore` keeps `.env` and `.venv` out.
