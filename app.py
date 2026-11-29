"""
Flask UI for the research agent (agents/research). Run from the project root:  python app.py  ->  http://localhost:8080

Pages
  /            overview.html   project overview
  /setup       setup.html      drop CSV + instructions, generate and save config/pipeline_config.py
  /research    research.html   run the pipeline with live progress and evaluation
  /vectordb    vectordb.html   browse the local Milvus vector store and test semantic search

API
  GET  /api/models            models with an API key configured (+ default)
  POST /api/setup/generate    {instructions, dataset, extra, start_row, end_row, model} -> {success, config, logs}
  POST /api/setup/apply       {config} -> write config/pipeline_config.py (local only)
  GET  /api/config            config/pipeline_config.py contents for the dashboard
  POST /api/config            {config} -> the same, for config text kept in the browser
  POST /api/research/process  {model, limit, config?} -> Server-Sent Events stream of one run
  GET  /api/sessions          saved runs under results/research/
  GET  /api/vectordb/summary  collection info + document counts per dataset / entity
  GET  /api/vectordb/docs     stored documents (?dataset=&entity=&limit=)
  POST /api/vectordb/search   {query, dataset?, entity?, top_k?} -> semantic search hits
  POST /api/vectordb/delete   {dataset, entity} -> remove one entity's documents

The vector store is a local milvus-lite server (agents/research/vectordb.py) that app.py
starts on 127.0.0.1:19530 if none is running; Attu can connect to the same address.

Keys: every API call may carry the visitor's own credentials in the X-Auto-Data-Keys header
(base64 of a JSON object, names from core.llm.KEY_NAMES), entered on the site and stored only
in their browser. They are used for that request and never stored. Locally, .env fills the gaps.

Hosted mode (core.llm.HOSTED, i.e. on Vercel): only visitor keys are used; a submitted config is
parsed as data, never executed; runs are capped at HOSTED_MAX_ENTITIES and HOSTED_DEADLINE_S;
documents stay in memory (no vector store) and results are returned to the browser, not saved.
"""

import base64
import binascii
import json
import queue
import threading
import time

from flask import Flask, Response, jsonify, render_template, request

from agents.research.config import get_entity_primary_value, get_entity_schema, load_config, parse_config_source
from agents.research.evaluation import Evaluator
from agents.research.pipeline import ResearchPipeline
from agents.research.results import ResultsManager
from agents.research.setup_agent import AgenticSetup
from core.llm import DEFAULT_MODEL, HOSTED, KEY_NAMES, get_available_models

# The hosted site must finish a run inside Vercel's 300 s function limit (Hobby plan).
HOSTED_MAX_ENTITIES = 3
HOSTED_DEADLINE_S = 240  # no new entity starts after this many seconds

app = Flask(__name__)
evaluator = Evaluator()


@app.context_processor
def hosting_flags():
    return {"hosted": HOSTED, "hosted_max_entities": HOSTED_MAX_ENTITIES}


def request_keys() -> dict:
    """The visitor's credentials from the X-Auto-Data-Keys header (allow-listed names only)."""
    raw = request.headers.get("X-Auto-Data-Keys", "")
    if not raw:
        return {}
    try:
        data = json.loads(base64.b64decode(raw, validate=True).decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v.strip() for k, v in data.items()
            if k in KEY_NAMES and isinstance(v, str) and v.strip() and len(v) <= 4096}


def sse(event: str, data) -> str:
    """Format one Server-Sent Event."""
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


# ── pages ────────────────────────────────────────────────────────────────────

@app.route("/")
def overview():
    return render_template("overview.html")


@app.route("/setup")
def setup_page():
    return render_template("setup.html")


@app.route("/research")
def research_page():
    return render_template("research.html")


@app.route("/vectordb")
def vectordb_page():
    return render_template("vectordb.html")


# ── setup API ────────────────────────────────────────────────────────────────

@app.route("/api/models")
def list_models():
    return jsonify({"models": get_available_models(request_keys()), "default": DEFAULT_MODEL})


@app.route("/api/setup/generate", methods=["POST"])
def generate_config():
    body = request.json or {}
    if not body.get("instructions") or not body.get("dataset"):
        return jsonify({"success": False, "error": "Both instructions and dataset are required", "logs": []})
    agent = AgenticSetup(model=body.get("model") or DEFAULT_MODEL, keys=request_keys())
    return jsonify(agent.process(
        dataset_csv=body["dataset"],
        instructions_text=body["instructions"],
        extra=body.get("extra", ""),
        start_row=int(body.get("start_row") or 0),
        end_row=body.get("end_row"),
    ))


@app.route("/api/setup/apply", methods=["POST"])
def apply_config():
    if HOSTED:
        return jsonify({"success": False, "error": "The hosted site keeps configs in your browser, not on the server"}), 400
    code = (request.json or {}).get("config", "")
    if not code:
        return jsonify({"success": False, "error": "No configuration provided"})
    ok, message = AgenticSetup.write_config(code)
    return jsonify({"success": ok, "message": message, "error": None if ok else message})


# ── research API ─────────────────────────────────────────────────────────────

def submitted_config():
    """(config, error) from the request body's "config" text; (None, None) if none was sent."""
    code = (request.get_json(silent=True) or {}).get("config")
    if not code:
        return None, None
    try:
        return parse_config_source(code), None
    except ValueError as e:
        return None, str(e)


@app.route("/api/config", methods=["GET", "POST"])
def get_config():
    config, error = submitted_config() if request.method == "POST" else (None, None)
    config = config or (None if error else load_config())
    if not config:
        return jsonify({"error": error or "config/pipeline_config.py not found or invalid", "entities": [], "fields": []})
    return jsonify({
        "dataset_name": getattr(config, "DATASET_NAME", ""),
        "dataset_description": getattr(config, "DATASET_DESCRIPTION", ""),
        "entity_schema": get_entity_schema(config),
        "entities": getattr(config, "TARGET_ENTITIES", []),
        "fields": getattr(config, "EXTRACTION_FIELDS", []),
        "ground_truth": getattr(config, "GROUND_TRUTH", {}),
    })


def _accuracy_report(results, ground_truth, fields, config):
    """Overall + per-field accuracy over the entities that have ground truth."""
    report = evaluator.evaluate_batch(results, ground_truth, fields, config)
    per_field = {}
    for ev in report["entities"]:
        for key, r in ev["fields"].items():
            if r["status"] == "no_ground_truth":
                continue
            c = per_field.setdefault(key, {"scored": 0, "exact": 0, "semantic": 0, "f1_sum": 0.0})
            c["scored"] += 1
            c["exact"] += bool(r.get("exact_match"))
            c["semantic"] += bool(r.get("f1_match")) and not r.get("exact_match")
            c["f1_sum"] += r.get("f1_score") or 0.0
    for c in per_field.values():
        c["accuracy"] = round((c["exact"] + c["semantic"]) / c["scored"], 3)
        c["avg_f1"] = round(c.pop("f1_sum") / c["scored"], 3)
    o = report["overall_summary"]
    return {
        "exact_accuracy": None if o.get("exact_accuracy") is None else round(o["exact_accuracy"], 3),
        "overall_accuracy": None if o.get("overall_accuracy") is None else round(o["overall_accuracy"], 3),
        "fields_scored": o.get("total_fields", 0) - o.get("no_ground_truth", 0),
        "exact_matches": o.get("exact_matches", 0),
        "semantic_matches": o.get("semantic_matches", 0),
        "misses": o.get("misses", 0),
        "missing": o.get("missing", 0),
        "per_field": per_field,
    }, report


@app.route("/api/research/process", methods=["POST"])
def research_process():
    body = request.get_json(silent=True) or {}
    model = body.get("model") or DEFAULT_MODEL
    try:
        limit = int(body.get("limit") or 0)
    except (TypeError, ValueError):
        limit = 0
    keys = request_keys()
    submitted, config_error = submitted_config()
    config = submitted or (None if config_error else load_config())

    def stream():
        if config_error:
            yield sse("error", {"error": config_error})
            return
        entities = list(getattr(config, "TARGET_ENTITIES", []) or []) if config else []
        fields = getattr(config, "EXTRACTION_FIELDS", []) if config else []
        ground_truth = getattr(config, "GROUND_TRUTH", {}) if config else {}
        if limit > 0:
            entities = entities[:limit]
        if HOSTED and len(entities) > HOSTED_MAX_ENTITIES:
            entities = entities[:HOSTED_MAX_ENTITIES]
            yield sse("notice", {"message": f"Hosted demo: running the first {HOSTED_MAX_ENTITIES} entities. "
                                            "Run it locally for larger batches."})
        if not entities:
            yield sse("error", {"error": "No entities configured — run Setup first"})
            return

        pipeline = ResearchPipeline(model=model, keys=keys, config=config)
        results, sources, started = [], set(), time.time()
        try:
            pipeline.initialize()
            if pipeline.store_notice:
                yield sse("notice", {"message": pipeline.store_notice})
            if not pipeline.llm:
                yield sse("notice", {"message": f"No credentials for {model}: add a key under 'keys' to extract fields."})
            if not (pipeline.serper_key or (pipeline.google_key and pipeline.google_cse)):
                yield sse("notice", {"message": "No search key (Serper or Google CSE): searches will return nothing."})
            for idx, entity in enumerate(entities):
                if HOSTED and time.time() - started > HOSTED_DEADLINE_S:
                    yield sse("notice", {"message": f"Stopped after {idx} entities to stay within the hosted time limit."})
                    break
                yield sse("start", {"index": idx, "entity": entity})
                entity_started, cost_before = time.time(), pipeline.metrics()

                # Run the entity in a worker thread so its progress events stream live.
                events: "queue.Queue" = queue.Queue()
                box = {}

                def work(entity=entity, idx=idx):
                    try:
                        box["result"] = pipeline.process_entity(
                            entity, on_event=lambda t, d: events.put((t, {**d, "index": idx})))
                    except Exception as exc:  # surfaced below, in the request thread
                        box["error"] = exc
                    finally:
                        events.put(None)

                threading.Thread(target=work, daemon=True).start()
                while (item := events.get()) is not None:
                    yield sse(*item)
                if "error" in box:
                    raise box["error"]
                result = box["result"]

                entity_id = get_entity_primary_value(entity, config)
                evaluation = None
                if entity_id in ground_truth and "error" not in result["extracted_info"]:
                    evaluation = evaluator.evaluate_entity(entity_id, result["extracted_info"], ground_truth[entity_id], fields)

                now = pipeline.metrics()
                result["metrics"] = {
                    "seconds": round(time.time() - entity_started, 1),
                    "llm_calls": now["llm_calls"] - cost_before["llm_calls"],
                    "input_tokens": now["input_tokens"] - cost_before["input_tokens"],
                    "output_tokens": now["output_tokens"] - cost_before["output_tokens"],
                    "serper_credits": now["serper_credits"] - cost_before["serper_credits"],
                    "cost_usd": None if now["total_cost_usd"] is None
                    else round(now["total_cost_usd"] - (cost_before["total_cost_usd"] or 0), 6),
                }
                results.append(result)
                sources.update(s["url"] for s in result["sources"])
                accuracy, _ = _accuracy_report(results, ground_truth, fields, config)
                yield sse("complete", {"index": idx, "documents": result["documents_collected"],
                                       "extracted_info": result["extracted_info"], "evaluation": evaluation,
                                       "metrics": result["metrics"]})
                yield sse("stats", {"total_documents": sum(r["documents_collected"] for r in results),
                                    "unique_sources": len(sources),
                                    "completion": int((idx + 1) / len(entities) * 100),
                                    "elapsed_seconds": round(time.time() - started, 1),
                                    "accuracy": accuracy["overall_accuracy"],
                                    "exact_accuracy": accuracy["exact_accuracy"],
                                    **now})

            if not results:
                yield sse("error", {"error": "No entity finished within the time limit"})
                return
            metrics = pipeline.metrics()
            accuracy, report = _accuracy_report(results, ground_truth, fields, config)
            elapsed = time.time() - started
            stats = {"total_entities": len(results),
                     "total_documents": sum(r["documents_collected"] for r in results),
                     "unique_sources": len(sources),
                     "total_searches": pipeline.search_count,
                     "processing_time": f"{elapsed:.1f} seconds",
                     "seconds_per_entity": round(elapsed / len(results), 1),
                     "document_store": pipeline.store.uri,
                     **metrics,
                     "cost_per_entity_usd": None if metrics["total_cost_usd"] is None
                     else round(metrics["total_cost_usd"] / len(results), 6),
                     "exact_accuracy": accuracy["exact_accuracy"],
                     "overall_accuracy": accuracy["overall_accuracy"],
                     "fields_scored": accuracy["fields_scored"]}
            evaluation = {"summary": accuracy, "entities": report["entities"]}
            yield sse("done", {"total": len(results), "searches": pipeline.search_count,
                               "stats": stats, "per_field": accuracy["per_field"]})
            # The full run, for the browser's download button (the only copy on the hosted site).
            yield sse("results", {"results": results, "stats": stats, "evaluation": evaluation})
            if not HOSTED:
                manager = ResultsManager()
                folder = manager.create_session_folder()
                files = manager.save_session(results, stats, folder, config)
                (folder / "evaluation.json").write_text(json.dumps(evaluation, indent=2, ensure_ascii=False, default=str))
                files["evaluation"] = str(folder / "evaluation.json")
                yield sse("saved", {"session_folder": str(folder), "files": files})
        except Exception as e:
            import traceback
            traceback.print_exc()
            yield sse("error", {"error": str(e)})
        finally:
            pipeline.cleanup()

    return Response(stream(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.route("/api/sessions")
def list_sessions():
    return jsonify([] if HOSTED else ResultsManager().list_sessions())


# ── vector store API ─────────────────────────────────────────────────────────

def _vdb_error(e: Exception):
    return jsonify({"error": f"{type(e).__name__}: {e}"}), 500


def _vdb_store():
    """The local Milvus store (imported lazily: pymilvus and torch are not on the hosted site)."""
    if HOSTED:
        raise RuntimeError("The vector store runs only locally; it is not part of the hosted demo")
    from agents.research import vectordb
    return vectordb.get_store()


@app.route("/api/vectordb/summary")
def vectordb_summary():
    try:
        return jsonify(_vdb_store().summary())
    except Exception as e:
        return _vdb_error(e)


@app.route("/api/vectordb/docs")
def vectordb_docs():
    try:
        limit = min(int(request.args.get("limit", 200)), 1000)
        docs = _vdb_store().docs(request.args.get("dataset"), request.args.get("entity"), limit)
        return jsonify({"docs": docs})
    except Exception as e:
        return _vdb_error(e)


@app.route("/api/vectordb/search", methods=["POST"])
def vectordb_search():
    body = request.json or {}
    if not (body.get("query") or "").strip():
        return jsonify({"error": "query is required"}), 400
    try:
        hits = _vdb_store().search(body["query"], body.get("dataset") or None,
                                           body.get("entity") or None, min(int(body.get("top_k") or 10), 50))
        return jsonify({"hits": hits})
    except Exception as e:
        return _vdb_error(e)


@app.route("/api/vectordb/delete", methods=["POST"])
def vectordb_delete():
    body = request.json or {}
    if not body.get("dataset") or not body.get("entity"):
        return jsonify({"error": "dataset and entity are required"}), 400
    try:
        return jsonify({"deleted": _vdb_store().delete_entity(body["dataset"], body["entity"])})
    except Exception as e:
        return _vdb_error(e)


if __name__ == "__main__":
    from agents.research import vectordb
    vectordb.ensure_server()  # local milvus-lite on 127.0.0.1:19530 (reused if already running)
    print("Research pipeline server → http://localhost:8080  (/setup, /research, /vectordb)")
    app.run(host="0.0.0.0", port=8080, threaded=True)
