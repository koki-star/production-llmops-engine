import json
import re
import time

import httpx
from opentelemetry.trace import Status, StatusCode

from src.agent.tools import get_server_time, search_runbook
from src.cache.semantic_cache import SemanticCache, embed
from src.config import settings
from src.telemetry.tracing import collector, current_trace_id, trace_url, tracer

TIME_WORDS = re.compile(
    r"\b(now|today|tonight|tomorrow|yesterday|current time|right now|latest|this week|what time)\b", re.I
)
PERSONAL_DATA = [
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),                  # email
    re.compile(r"\b\d{3}[-.\s]?\d{3}[-.\s]?\d{4}\b"),         # phone number
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),                       # SSN style number
    re.compile(r"\b(employee id|my salary|my address|my badge)\b", re.I),
]


class LLMError(Exception):
    pass


def bypass_reason(message: str, force_refresh: bool) -> str | None:
    if force_refresh:
        return "force_refresh"
    if any(p.search(message) for p in PERSONAL_DATA):
        return "personal_data"
    if TIME_WORDS.search(message):
        return "time_sensitive"
    return None


def model_label() -> str:
    if settings.llm_backend == "mock":
        return "MOCK MODEL (not a real LLM)"
    return f"{settings.ollama_model} (local Ollama)"


def estimate_cost(prompt_tokens: int, completion_tokens: int) -> dict:
    prompt = prompt_tokens / 1000 * settings.price_per_1k_prompt_tokens
    completion = completion_tokens / 1000 * settings.price_per_1k_completion_tokens
    return {"prompt": round(prompt, 6), "completion": round(completion, 6), "total": round(prompt + completion, 6)}


def call_llm(question: str, context: str) -> dict:
    system = "You are an internal IT ops helper. Answer in 2 short sentences using only the runbook text."
    user = f"Runbook: {context}\nQuestion: {question}"
    if settings.llm_backend == "mock":
        time.sleep(settings.mock_latency_seconds)
        text = f"[MOCK MODEL] {context}"
        return {"text": text, "prompt_tokens": len((system + user).split()) * 4 // 3,
                "completion_tokens": len(text.split()) * 4 // 3}
    try:
        r = httpx.post(
            f"{settings.ollama_url}/api/chat",
            json={
                "model": settings.ollama_model,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "stream": False,
                "options": {"temperature": 0, "num_predict": 120},
            },
            timeout=settings.llm_timeout_seconds,
        )
        r.raise_for_status()
        data = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise LLMError(f"{type(e).__name__}: {e}") from e
    return {
        "text": data["message"]["content"].strip(),
        "prompt_tokens": int(data.get("prompt_eval_count", 0)),
        "completion_tokens": int(data.get("eval_count", 0)),
    }


def run_agent(message: str, session_id: str, force_refresh: bool, cache: SemanticCache) -> dict:
    result = {"llm_called": False, "similarity": None, "bypass_reason": None, "cache_error": None,
              "prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0, "model": None}
    vector = None
    with tracer.start_as_current_span("chat_request") as root:
        trace_id = current_trace_id()
        root.set_attribute("openinference.span.kind", "AGENT")
        root.set_attribute("session.id", session_id)
        root.set_attribute("input.value", message)

        with tracer.start_as_current_span("cache_policy_check") as span:
            reason = bypass_reason(message, force_refresh)
            span.set_attribute("openinference.span.kind", "GUARDRAIL")
            span.set_attribute("cache.bypass", reason is not None)
            span.set_attribute("cache.bypass_reason", reason or "none")
        result["bypass_reason"] = reason

        if reason is None:
            with tracer.start_as_current_span("semantic_cache_lookup") as span:
                span.set_attribute("openinference.span.kind", "RETRIEVER")
                span.set_attribute("cache.threshold", cache.threshold)
                try:
                    with tracer.start_as_current_span("embedding_generation") as emb:
                        emb.set_attribute("openinference.span.kind", "EMBEDDING")
                        emb.set_attribute("embedding.model_name", settings.embedding_model)
                        vector = embed(message)
                    found = cache.lookup(message, vector=vector)
                    span.set_attribute("cache.hit", found["cached"])
                    if found["similarity"] is not None:
                        span.set_attribute("cache.similarity", found["similarity"])
                        span.set_attribute("cache.distance", found["distance"])
                    result["similarity"] = found["similarity"]
                except Exception as e:  # if Redis is down, keep answering without the cache
                    span.record_exception(e)
                    span.set_status(Status(StatusCode.ERROR, "cache unavailable"))
                    result["cache_error"] = type(e).__name__
                    found = {"cached": False}

            if found["cached"]:
                root.set_attribute("cache.status", "HIT")
                root.set_attribute("output.value", found["response"])
                result.update({
                    "cache_status": "HIT",
                    "answer": found["response"],
                    "tokens_saved": found["tokens_saved"],
                    "matched_question": found["matched_question"],
                    "latency_saved_ms": found["llm_latency_ms"],
                    "cost_saved_usd": found["cost_usd"],
                })

        if "answer" not in result:
            result["cache_status"] = "BYPASS" if reason else "MISS"
            root.set_attribute("cache.status", result["cache_status"])

            with tracer.start_as_current_span("tool_execution") as span:
                use_clock = reason == "time_sensitive"
                tool_name = "get_server_time" if use_clock else "search_runbook"
                tool_out = get_server_time() if use_clock else search_runbook(message)
                span.set_attribute("openinference.span.kind", "TOOL")
                span.set_attribute("tool.name", tool_name)
                span.set_attribute("tool.parameters", json.dumps({"question": message}))
                span.set_attribute("output.value", json.dumps(tool_out))

            llm_start = time.perf_counter()
            with tracer.start_as_current_span("llm_generation") as span:
                span.set_attribute("openinference.span.kind", "LLM")
                span.set_attribute("llm.provider", settings.llm_backend)
                span.set_attribute("llm.model_name", model_label())
                try:
                    out = call_llm(message, tool_out["text"])
                except LLMError as e:
                    span.record_exception(e)
                    span.set_status(Status(StatusCode.ERROR, str(e)))
                    root.set_status(Status(StatusCode.ERROR, "model call failed"))
                    raise
                cost = estimate_cost(out["prompt_tokens"], out["completion_tokens"])
                span.set_attribute("llm.token_count.prompt", out["prompt_tokens"])
                span.set_attribute("llm.token_count.completion", out["completion_tokens"])
                span.set_attribute("llm.token_count.total", out["prompt_tokens"] + out["completion_tokens"])
                span.set_attribute("llm.cost.prompt", cost["prompt"])
                span.set_attribute("llm.cost.completion", cost["completion"])
                span.set_attribute("llm.cost.total", cost["total"])
                span.set_attribute("llm.cost.is_estimate", True)
                span.set_attribute("output.value", out["text"])
            llm_ms = (time.perf_counter() - llm_start) * 1000

            result.update({
                "answer": out["text"],
                "llm_called": True,
                "model": model_label(),
                "prompt_tokens": out["prompt_tokens"],
                "completion_tokens": out["completion_tokens"],
                "cost_usd": cost["total"],
            })
            root.set_attribute("output.value", out["text"])

            # personal and time-sensitive answers are never saved
            if reason in (None, "force_refresh") and result["cache_error"] is None:
                with tracer.start_as_current_span("semantic_cache_store") as span:
                    span.set_attribute("cache.ttl_seconds", cache.ttl)
                    try:
                        cache.set(message, out["text"], out["prompt_tokens"] + out["completion_tokens"],
                                  vector=vector, llm_latency_ms=round(llm_ms, 1), cost_usd=cost["total"])
                    except Exception as e:
                        span.record_exception(e)
                        span.set_status(Status(StatusCode.ERROR, "cache store failed"))

    spans = collector.waterfall(trace_id)
    result["trace_id"] = trace_id
    result["trace_url"] = trace_url(trace_id)
    result["spans"] = spans
    result["latency_ms"] = spans[0]["duration_ms"] if spans else None
    return result
