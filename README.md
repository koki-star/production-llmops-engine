# Production LLMOps

This project is a small internal ops helper with a semantic cache and tracing. When a question is new, it calls the model (a cache MISS). When a question means the same thing as an old one, it answers from Redis and skips the model (a cache HIT). Every request makes a trace, so I can see each step and how long it took.

The runbook data is made up for this demo. It runs on my computer with Docker. The model is a local model in Ollama (qwen2.5vl:3b), so there is no API key. The cost numbers are estimates only, because the local model is free.

## Architecture

```mermaid
flowchart LR
    U[Client user] --> LB[Load balancer, only in a cloud setup]
    LB --> API[FastAPI app container]
    API --> P{Cache policy check}
    P -- force_refresh, personal data or time words --> T
    P -- ok to cache --> C{Semantic cache check<br/>Redis vector search}
    C -- Hit, similarity >= 0.95 --> R[Immediate response]
    C -- Miss --> T[Tool dispatch: runbook search]
    T --> L[LLM gateway: Ollama]
    L --> S[Cache update in Redis]
    S --> R2[Response]
    API -. OpenTelemetry spans .-> X[Batch span exporter]
    X -.-> PH[Arize Phoenix]
```

Right now the load balancer is not used, because the app only runs locally.

## Project files

- `src/config.py`: settings from environment variables, checked with Pydantic
- `src/cache/semantic_cache.py`: Redis vector index, `get`, `lookup` and `set`
- `src/telemetry/tracing.py`: OpenTelemetry setup, export to Phoenix, and the waterfall data for the web page
- `src/agent/backend.py`: bypass rules, cache check, tool call and model call, with one span for each step
- `src/agent/tools.py`: made-up runbook search and a server clock tool
- `src/main.py`: FastAPI with `POST /api/chat`, `GET /health`, `GET /metrics` and the web page
- `src/app.py`: the web page (LLMOps Live Operations Cockpit)
- `tests/`: pytest tests

## Containers

- `Dockerfile` has 2 stages. The first stage installs the packages with uv and downloads the embedding model. The second stage copies only the virtual environment, the model and `src`, and runs as a normal user called `appuser`, not root.
- `.dockerignore` keeps `.env`, `.venv`, cache folders and tests out of the image.
- `docker-compose.yml` runs 3 services:
  - `api` on port 8000. It starts after Redis is healthy and has its own health check on `/health`.
  - `redis` (`redis/redis-stack-server`, with RediSearch) on port 6379 with the `redis_data` volume and a `redis-cli ping` health check.
  - `phoenix` (Arize Phoenix) on port 6006 with the `phoenix_data` volume. Login is turned off because it is a local demo only.
- Network isolation: Redis is only on `cache_net` and Phoenix is only on `telemetry_net`. Only the api is on both. The ports are bound to 127.0.0.1, so only my computer can open them.

## Semantic cache spec

- Embedding model: `sentence-transformers/all-MiniLM-L6-v2`, 384 dimensions, vectors are normalized.
- Index: RediSearch HNSW, `M = 16`, `EF_CONSTRUCTION = 200`, `DISTANCE_METRIC = COSINE`, FLOAT32.
- Redis returns cosine distance, and distance = 1 - similarity. A hit needs similarity >= 0.95, so distance <= 0.05.
- Each entry has a 24 hour TTL (86400 seconds).
- Bypass rules: `force_refresh = true` skips the cache read and saves a fresh answer. Questions with personal data (email, phone number, employee id) or time words (now, today, latest) are never read from or saved to the cache.
- I tested the Canvas paraphrase pair ("How do I reset my password?" and "What are the steps to change my login password?"). With this model the similarity is about 0.76, so at 0.95 it is a miss. Closer paraphrases like "How can I reset my password?" score about 0.99 and hit.

## Tracing

Each request has a root span `chat_request` with the session id and the cache status. The child spans are `cache_policy_check`, `semantic_cache_lookup` (with `embedding_generation` inside), `tool_execution`, `llm_generation` (model name, prompt and completion tokens, estimated cost) and `semantic_cache_store`. A cache hit has no tool or model span. The spans go to Phoenix at http://localhost:6006 in the project `production-llmops`.

## Environment variables

All variables are in `.env.example`. No real secret is needed.

| Variable | What it does |
|---|---|
| REDIS_URL | Redis address |
| SEMANTIC_CACHE_THRESHOLD | Similarity needed for a hit (0.95) |
| CACHE_TTL_SECONDS | How long an answer stays in the cache |
| EMBEDDING_MODEL | Embedding model name |
| LLM_BACKEND | `ollama` for the real local model, `mock` for a fake model used in tests |
| OLLAMA_URL, OLLAMA_MODEL | Where Ollama runs and which model |
| PRICE_PER_1K_PROMPT_TOKENS, PRICE_PER_1K_COMPLETION_TOKENS | Prices used only to estimate cost |
| PHOENIX_COLLECTOR_URL, PHOENIX_UI_URL | Where spans are sent and where the Phoenix page is |

## How to run

You need Docker Desktop, [uv](https://docs.astral.sh/uv/), and Ollama with `qwen2.5vl:3b`.

```bash
docker compose up --build -d
docker compose ps
curl -f http://localhost:8000/health
uv sync
uv run pytest -v
```

- Web page: http://localhost:8000
- Phoenix: http://localhost:6006
- Stop everything: `docker compose down`

There are 14 tests. They use the Redis container on port 6379 and the mock model, so Ollama is not needed for the tests. They use their own index, so they do not touch the demo cache.

## Cloud

This project runs locally with Docker Compose on my computer. It was not deployed to the cloud, so there is no live URL.

## AI Audit Log Summary

I started from the assignment prompt and then ran the app and the tests. I found 2 real problems. Phoenix rejected all spans with 401 Unauthorized, so no traces showed up until I turned off login for the local Phoenix. Cache hits were also slower than 25 ms in the container, so I set the embedding model to use one thread. Most hits are now about 16 to 20 ms, but the first hit after a pause can still take 35 to 60 ms. I also checked distance vs similarity, orphan spans, cache pollution and the Docker user. The details are in `ai_prompt_log.md`.

## AI Transparency

AI was used to create part of this file and to clean up its writing and formatting.
