import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field, field_validator

from src.agent.backend import LLMError, model_label, run_agent
from src.app import PAGE_HTML
from src.cache.semantic_cache import SemanticCache, embed
from src.config import settings

cache = SemanticCache()
stats_lock = threading.Lock()
stats = {"total": 0, "hits": 0, "misses": 0, "bypasses": 0, "latency_saved_ms": 0.0, "dollars_saved": 0.0}


@asynccontextmanager
async def lifespan(app: FastAPI):
    for _ in range(3):
        embed("warm up the embedding model")  # so the first real request is not slow
    try:
        cache.ensure_index()
    except Exception:
        pass  # /health will show that Redis is down
    yield


app = FastAPI(title="Production LLMOps", lifespan=lifespan)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=500)
    session_id: str = Field("demo-session", min_length=1, max_length=100)
    force_refresh: bool = False

    @field_validator("message")
    @classmethod
    def not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("message cannot be blank")
        return v.strip()


@app.get("/", response_class=HTMLResponse)
def home():
    return PAGE_HTML.replace("__MODEL_LABEL__", model_label())


@app.post("/api/chat")
def chat(req: ChatRequest):
    try:
        result = run_agent(req.message, req.session_id, req.force_refresh, cache)
    except LLMError as e:
        raise HTTPException(status_code=502, detail=f"Model call failed, nothing was cached. ({e})")

    with stats_lock:
        stats["total"] += 1
        if result["cache_status"] == "HIT":
            stats["hits"] += 1
            stats["latency_saved_ms"] += max(result["latency_saved_ms"] - (result["latency_ms"] or 0), 0)
            stats["dollars_saved"] += result["cost_saved_usd"]
        elif result["cache_status"] == "MISS":
            stats["misses"] += 1
        else:
            stats["bypasses"] += 1
    return result


@app.get("/health")
def health():
    try:
        cache.ping()
        return {"status": "ok", "redis": "connected", "llm_backend": settings.llm_backend}
    except Exception as e:
        return JSONResponse(status_code=503, content={"status": "error", "redis": type(e).__name__})


@app.get("/metrics")
def metrics():
    with stats_lock:
        data = dict(stats)
    data["hit_rate"] = round(data["hits"] / data["total"], 3) if data["total"] else 0.0
    data["latency_saved_ms"] = round(data["latency_saved_ms"], 1)
    data["dollars_saved"] = round(data["dollars_saved"], 6)
    return data


@app.post("/api/cache/clear")
def clear_cache():
    removed = cache.clear()
    with stats_lock:
        for k in stats:
            stats[k] = 0 if isinstance(stats[k], int) else 0.0
    return {"removed": removed}
