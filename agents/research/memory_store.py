"""
In-memory document store: the fallback when the Milvus vector store is unavailable.

Used on the hosted site (Vercel can run neither the milvus-lite server nor the PyTorch
embedding model) and locally whenever Milvus or sentence-transformers fail to load.
It has the same replace_entity_docs / search interface as VectorStore, but ranks with
BM25 keyword scoring instead of embeddings, and lives only as long as one pipeline run.
"""

import math
import re
from collections import Counter
from typing import Dict, List, Optional, Tuple

_TOKEN = re.compile(r"[a-z0-9]+")
_K1, _B = 1.5, 0.75  # standard BM25 parameters


def _tokens(text: str) -> List[str]:
    return _TOKEN.findall(text.lower())


class MemoryStore:
    uri = "memory"
    collection = "per-run (keyword ranking)"

    def __init__(self):
        self._docs: Dict[Tuple[str, str], List[Dict]] = {}

    def ensure_collection(self, dim: int = 0):
        """Nothing to create; kept for interface parity with VectorStore."""

    def replace_entity_docs(self, dataset: str, entity_id: str, docs: List[Dict]) -> int:
        self._docs[(dataset, entity_id)] = [{**d, "_tokens": Counter(_tokens(d["text"]))} for d in docs]
        return len(docs)

    def search(self, query: str, dataset: Optional[str] = None, entity_id: Optional[str] = None,
               top_k: int = 5) -> List[Dict]:
        """Top-k documents of one entity by BM25 score against `query`."""
        docs = self._docs.get((dataset, entity_id), [])
        terms = set(_tokens(query))
        if not docs or not terms:
            return []
        avg_len = sum(sum(d["_tokens"].values()) for d in docs) / len(docs) or 1
        scored = []
        for d in docs:
            tf, length, score = d["_tokens"], sum(d["_tokens"].values()), 0.0
            for t in terms:
                if not tf[t]:
                    continue
                df = sum(1 for o in docs if o["_tokens"][t])
                idf = math.log(1 + (len(docs) - df + 0.5) / (df + 0.5))
                score += idf * tf[t] * (_K1 + 1) / (tf[t] + _K1 * (1 - _B + _B * length / avg_len))
            if score > 0:
                scored.append((score, d))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [{"dataset": dataset, "entity_id": entity_id, "text": d["text"], "url": d["url"],
                 "query_type": d["query_type"], "score": round(s, 4)} for s, d in scored[:top_k]]
