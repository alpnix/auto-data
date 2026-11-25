"""
Local Milvus vector store for the research pipeline.

Milvus Lite runs as its own local gRPC server process (`milvus-lite server`), not
inside the Flask/pipeline process. Two reasons:
  1. milvus-lite's faiss and PyTorch each ship their own OpenMP runtime; loading
     both in one process segfaults on macOS (OMP Error #179) when an index is built.
  2. A real server on 127.0.0.1:19530 can be browsed with Attu, the official Milvus
     GUI, besides the built-in /vectordb page.

ensure_server() reuses a server already listening on MILVUS_URI, or starts one on
MILVUS_DATA_DIR and stops it again when this process exits. Data persists on disk.

Environment
  MILVUS_URI       default http://127.0.0.1:19530 (any Milvus works, e.g. Docker standalone)
  MILVUS_DATA_DIR  default data/vectordb (only used when this module starts the server)

Collection `research_data`: one row per document (search snippet or scraped page),
keyed by (dataset, entity_id), cosine similarity over BGE-small embeddings.
"""

import atexit
import logging
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlparse

from dotenv import load_dotenv
from pymilvus import DataType, MilvusClient

load_dotenv()

ROOT = Path(__file__).resolve().parents[2]
MILVUS_URI = os.getenv("MILVUS_URI", "http://127.0.0.1:19530")
MILVUS_DATA_DIR = Path(os.getenv("MILVUS_DATA_DIR", ROOT / "data" / "vectordb"))
COLLECTION = "research_data"

EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
# BGE retrieval: queries (not passages) get this instruction prefix.
QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "

# VARCHAR limits are in bytes; values are truncated on UTF-8 boundaries to fit.
MAX_BYTES = {"dataset": 256, "entity_id": 512, "text": 16384, "url": 2048, "query_type": 128}

class _MvccWarningFilter(logging.Filter):
    """milvus-lite has no MVCC timestamps; pymilvus warns about it on every query_iterator."""
    def filter(self, record):
        return "mvccTs" not in record.getMessage()


logging.getLogger("pymilvus.client.iterator.query_iterator").addFilter(_MvccWarningFilter())

_server_proc: Optional[subprocess.Popen] = None
_server_lock = threading.Lock()
_embedder = None
_embedder_lock = threading.Lock()


# ── server lifecycle ─────────────────────────────────────────────────────────

def _host_port(uri: str):
    parsed = urlparse(uri)
    return parsed.hostname or "127.0.0.1", parsed.port or 19530


def _is_local(uri: str) -> bool:
    return _host_port(uri)[0] in ("127.0.0.1", "localhost")


def server_listening(uri: str = MILVUS_URI, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection(_host_port(uri), timeout=timeout):
            return True
    except OSError:
        return False


def ensure_server(uri: str = MILVUS_URI, wait: float = 30.0) -> str:
    """Make sure a Milvus server answers at `uri`; start a local milvus-lite one if needed."""
    global _server_proc
    with _server_lock:
        if server_listening(uri):
            return "external" if _server_proc is None else "started"
        if not _is_local(uri):
            raise ConnectionError(f"Milvus is not reachable at {uri}")

        host, port = _host_port(uri)
        MILVUS_DATA_DIR.mkdir(parents=True, exist_ok=True)
        log = open(MILVUS_DATA_DIR.parent / "vectordb-server.log", "ab")
        print(f"[VDB] Starting milvus-lite server on {host}:{port} (data: {MILVUS_DATA_DIR})")
        _server_proc = subprocess.Popen(
            [sys.executable, "-m", "milvus_lite", "server", "--data-dir", str(MILVUS_DATA_DIR),
             "--host", "127.0.0.1", "--port", str(port)],
            stdout=log, stderr=subprocess.STDOUT, cwd=ROOT,
        )
        atexit.register(stop_server)
        _exit_on_termination_signals()

        deadline = time.time() + wait
        while time.time() < deadline:
            if _server_proc.poll() is not None:
                raise RuntimeError(f"milvus-lite server exited (code {_server_proc.returncode}); "
                                   f"see {MILVUS_DATA_DIR.parent / 'vectordb-server.log'}")
            if server_listening(uri):
                print(f"[VDB] milvus-lite server ready at {uri}")
                return "started"
            time.sleep(0.3)
        raise TimeoutError(f"milvus-lite server did not start within {wait:.0f}s")


def _exit_on_termination_signals():
    """Turn SIGTERM/SIGHUP into a normal exit so atexit stops the server we started
    (by default Python dies on SIGTERM without running atexit, orphaning it)."""
    if threading.current_thread() is not threading.main_thread():
        return
    for sig in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(sig) == signal.SIG_DFL:
            signal.signal(sig, lambda signum, _frame: sys.exit(128 + signum))


def stop_server():
    """Stop the milvus-lite server if this process started it."""
    global _server_proc
    proc, _server_proc = _server_proc, None
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


# ── embeddings ───────────────────────────────────────────────────────────────

def get_embedder():
    """Shared SentenceTransformer instance (loaded once per process)."""
    global _embedder
    with _embedder_lock:
        if _embedder is None:
            from sentence_transformers import SentenceTransformer
            print(f"[INIT] Loading embedding model {EMBEDDING_MODEL}...")
            _embedder = SentenceTransformer(EMBEDDING_MODEL)
        return _embedder


def embed_passages(texts: List[str]) -> List[List[float]]:
    return get_embedder().encode(texts, normalize_embeddings=True, batch_size=32).tolist()


def embed_query(text: str) -> List[float]:
    return get_embedder().encode(QUERY_INSTRUCTION + text, normalize_embeddings=True).tolist()


def _clip(field: str, value) -> str:
    """Truncate to the field's byte limit without splitting a UTF-8 character."""
    data = str(value or "").encode("utf-8")[: MAX_BYTES[field]]
    return data.decode("utf-8", errors="ignore")


# ── store ────────────────────────────────────────────────────────────────────

class VectorStore:
    """Thin wrapper over MilvusClient for the research_data collection."""

    def __init__(self, uri: str = MILVUS_URI, collection: str = COLLECTION):
        ensure_server(uri)
        self.uri = uri
        self.collection = collection
        self.client = MilvusClient(uri=uri)
        self._loaded = False

    def _ready(self) -> bool:
        """True if the collection exists; loads it into memory once (a restarted server
        brings collections back 'released', and released collections can't be queried)."""
        if not self.client.has_collection(self.collection):
            return False
        if not self._loaded:
            self.client.load_collection(self.collection)
            self._loaded = True
        return True

    def ensure_collection(self, dim: int):
        if self._ready():
            return
        schema = MilvusClient.create_schema(auto_id=True, enable_dynamic_field=False)
        schema.add_field("id", DataType.INT64, is_primary=True)
        for field in ("dataset", "entity_id", "text", "url", "query_type"):
            schema.add_field(field, DataType.VARCHAR, max_length=MAX_BYTES[field])
        schema.add_field("embedding", DataType.FLOAT_VECTOR, dim=dim)
        # FLAT = exact search. Each entity has tens of documents, so an approximate
        # index (IVF etc.) buys nothing and costs recall.
        index = MilvusClient.prepare_index_params()
        index.add_index("embedding", index_type="FLAT", metric_type="COSINE")
        self.client.create_collection(self.collection, schema=schema, index_params=index)
        self._ready()
        print(f"[VDB] Created collection '{self.collection}' (dim={dim}, FLAT/COSINE)")

    @staticmethod
    def _filter(dataset: Optional[str], entity_id: Optional[str]) -> str:
        """Boolean filter expression; values are escaped string literals.
        (milvus-lite does not support filter_params templating, so we escape ourselves.)"""
        def literal(field: str, value: str) -> str:
            v = _clip(field, value).replace("\\", "\\\\").replace('"', '\\"')
            return f'"{v}"'
        clauses = []
        if dataset is not None:
            clauses.append(f"dataset == {literal('dataset', dataset)}")
        if entity_id is not None:
            clauses.append(f"entity_id == {literal('entity_id', entity_id)}")
        return " and ".join(clauses)

    def replace_entity_docs(self, dataset: str, entity_id: str, docs: List[Dict]) -> int:
        """Delete the entity's previous documents, then insert `docs` ({text, url, query_type})."""
        if not docs:
            return 0
        vectors = embed_passages([d["text"] for d in docs])
        self.delete_entity(dataset, entity_id)
        rows = [{
            "dataset": _clip("dataset", dataset),
            "entity_id": _clip("entity_id", entity_id),
            "text": _clip("text", d["text"]),
            "url": _clip("url", d["url"]),
            "query_type": _clip("query_type", d["query_type"]),
            "embedding": vec,
        } for d, vec in zip(docs, vectors)]
        self.client.insert(self.collection, rows)
        self.client.flush(self.collection)
        return len(rows)

    def delete_entity(self, dataset: str, entity_id: str) -> int:
        if not self._ready():
            return 0
        result = self.client.delete(self.collection, filter=self._filter(dataset, entity_id))
        # pymilvus returns either the deleted primary keys (list) or {"delete_count": n}.
        if isinstance(result, list):
            return len(result)
        return result.get("delete_count", 0) if isinstance(result, dict) else 0

    def search(self, query: str, dataset: Optional[str] = None, entity_id: Optional[str] = None,
               top_k: int = 5) -> List[Dict]:
        """Top-k documents for `query`, optionally scoped to one dataset / entity."""
        if not self._ready():
            return []
        hits = self.client.search(
            self.collection, data=[embed_query(query)], anns_field="embedding", limit=top_k,
            filter=self._filter(dataset, entity_id),
            search_params={"metric_type": "COSINE"},
            output_fields=["dataset", "entity_id", "text", "url", "query_type"],
        )[0]
        return [{**h["entity"], "id": h["id"], "score": round(h["distance"], 4)} for h in hits]

    def docs(self, dataset: Optional[str] = None, entity_id: Optional[str] = None,
             limit: int = 200) -> List[Dict]:
        if not self._ready():
            return []
        return self.client.query(
            self.collection, filter=self._filter(dataset, entity_id) or "id >= 0", limit=limit,
            output_fields=["id", "dataset", "entity_id", "text", "url", "query_type"],
        )

    def summary(self) -> Dict:
        """Counts per dataset and entity, for the /vectordb page."""
        info = {"uri": self.uri, "collection": self.collection, "exists": False,
                "total": 0, "datasets": {}, "data_dir": str(MILVUS_DATA_DIR),
                "managed_server": _server_proc is not None}
        if not self._ready():
            return info
        desc = self.client.describe_collection(self.collection)
        dim = next((f.get("params", {}).get("dim") for f in desc.get("fields", [])
                    if f.get("name") == "embedding"), None)
        counts: Counter = Counter()
        for batch in self._iter_rows(["dataset", "entity_id"]):
            counts.update((r["dataset"], r["entity_id"]) for r in batch)
        datasets: Dict[str, Dict[str, int]] = {}
        for (ds, ent), n in sorted(counts.items()):
            datasets.setdefault(ds, {})[ent] = n
        info.update(exists=True, dim=dim, total=sum(counts.values()), datasets=datasets,
                    index="FLAT / COSINE", embedding_model=EMBEDDING_MODEL)
        return info

    def _iter_rows(self, fields: List[str], batch_size: int = 1000):
        it = self.client.query_iterator(self.collection, batch_size=batch_size,
                                        filter="id >= 0", output_fields=fields)
        try:
            while True:
                batch = it.next()
                if not batch:
                    break
                yield batch
        finally:
            it.close()


_store: Optional[VectorStore] = None
_store_lock = threading.Lock()


def get_store() -> VectorStore:
    """Process-wide VectorStore (starts the local server on first use)."""
    global _store
    with _store_lock:
        if _store is None:
            _store = VectorStore()
        return _store
