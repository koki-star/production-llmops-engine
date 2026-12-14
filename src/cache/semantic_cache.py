import hashlib
from functools import lru_cache
from typing import Optional

import numpy as np
import redis
from redis.commands.search.field import NumericField, TextField, VectorField
from redis.commands.search.index_definition import IndexDefinition, IndexType
from redis.commands.search.query import Query
from redis.exceptions import ResponseError

from src.config import settings

EMBEDDING_DIM = 384  # all-MiniLM-L6-v2 makes 384 numbers per text
HNSW_M = 16
HNSW_EF_CONSTRUCTION = 200


@lru_cache
def get_embedder():
    import torch
    from sentence_transformers import SentenceTransformer

    # one thread is faster for one short question
    torch.set_num_threads(1)
    return SentenceTransformer(settings.embedding_model, device="cpu")


def embed(text: str) -> np.ndarray:
    vector = get_embedder().encode(text, normalize_embeddings=True)
    return np.asarray(vector, dtype=np.float32)


class SemanticCache:
    def __init__(self, client=None, threshold=None, ttl=None, index_name=None, prefix=None):
        self.r = client or redis.Redis.from_url(settings.redis_url, decode_responses=True)
        self.threshold = threshold if threshold is not None else settings.semantic_cache_threshold
        # Redis gives cosine DISTANCE (1 - similarity), so 0.95 similarity means distance <= 0.05
        self.max_distance = 1.0 - self.threshold
        self.ttl = ttl or settings.cache_ttl_seconds
        self.index_name = index_name or settings.cache_index_name
        self.prefix = prefix or settings.cache_prefix
        self._index_ready = False

    def ensure_index(self):
        if self._index_ready:
            return
        try:
            self.r.ft(self.index_name).info()
        except ResponseError:
            schema = (
                TextField("question"),
                TextField("response"),
                NumericField("tokens"),
                VectorField(
                    "embedding",
                    "HNSW",
                    {
                        "TYPE": "FLOAT32",
                        "DIM": EMBEDDING_DIM,
                        "DISTANCE_METRIC": "COSINE",
                        "M": HNSW_M,
                        "EF_CONSTRUCTION": HNSW_EF_CONSTRUCTION,
                    },
                ),
            )
            definition = IndexDefinition(prefix=[self.prefix], index_type=IndexType.HASH)
            self.r.ft(self.index_name).create_index(schema, definition=definition)
        self._index_ready = True

    def lookup(self, query_text: str, vector: Optional[np.ndarray] = None) -> dict:
        """Find the closest cached question. Always returns the similarity, hit or miss."""
        self.ensure_index()
        if vector is None:
            vector = embed(query_text)
        q = (
            Query("*=>[KNN 1 @embedding $vec AS distance]")
            .sort_by("distance")
            .return_fields("question", "response", "tokens", "llm_latency_ms", "cost_usd", "distance")
            .dialect(2)
        )
        result = self.r.ft(self.index_name).search(q, query_params={"vec": vector.tobytes()})
        if not result.docs:
            return {"cached": False, "similarity": None, "distance": None}

        doc = result.docs[0]
        distance = float(doc.distance)
        similarity = round(1.0 - distance, 4)
        if distance <= self.max_distance:
            return {
                "cached": True,
                "similarity": similarity,
                "distance": round(distance, 4),
                "response": doc.response,
                "tokens_saved": int(float(doc.tokens)),
                "matched_question": doc.question,
                "llm_latency_ms": float(getattr(doc, "llm_latency_ms", 0) or 0),
                "cost_usd": float(getattr(doc, "cost_usd", 0) or 0),
            }
        return {"cached": False, "similarity": similarity, "distance": round(distance, 4)}

    def get(self, query_text: str) -> Optional[dict]:
        found = self.lookup(query_text)
        return found if found["cached"] else None

    def set(self, query_text: str, response_text: str, tokens_used: int, ttl: Optional[int] = None,
            vector: Optional[np.ndarray] = None, llm_latency_ms: float = 0, cost_usd: float = 0):
        self.ensure_index()
        if vector is None:
            vector = embed(query_text)
        key = self.prefix + hashlib.sha256(query_text.strip().lower().encode()).hexdigest()[:16]
        pipe = self.r.pipeline()
        pipe.hset(key, mapping={
            "question": query_text,
            "response": response_text,
            "tokens": tokens_used,
            "llm_latency_ms": llm_latency_ms,
            "cost_usd": cost_usd,
            "embedding": vector.tobytes(),
        })
        pipe.expire(key, ttl or self.ttl)
        pipe.execute()
        return key

    def clear(self) -> int:
        keys = list(self.r.scan_iter(match=self.prefix + "*"))
        if keys:
            self.r.delete(*keys)
        return len(keys)

    def ping(self) -> bool:
        return bool(self.r.ping())
