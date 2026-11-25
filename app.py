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
  POST /api/setup/apply       {config} -> write config/pipeline_config.py
  GET  /api/config            current pipeline_config contents for the dashboard
  GET  /api/research/process  Server-Sent Events stream of one full run (?model=&limit=N first entities)
  GET  /api/sessions          saved runs under results/research/
  GET  /api/vectordb/summary  collection info + document counts per dataset / entity
  GET  /api/vectordb/docs     stored documents (?dataset=&entity=&limit=)
  POST /api/vectordb/search   {query, dataset?, entity?, top_k?} -> semantic search hits
  POST /api/vectordb/delete   {dataset, entity} -> remove one entity's documents

The vector store is a local milvus-lite server (agents/research/vectordb.py) that app.py
starts on 127.0.0.1:19530 if none is running; Attu can connect to the same address.
"""

import json
import queue
import threading
import time

from flask import Flask, Response, jsonify, render_template, request

from agents.research.config import get_entity_primary_value, get_entity_schema, load_config
from agents.research.evaluation import Evaluator
from agents.research.pipeline import ResearchPipeline
from agents.research.results import ResultsManager
from agents.research.setup_agent import AgenticSetup
from agents.research import vectordb
from core.llm import DEFAULT_MODEL, get_available_models

app = Flask(__name__)
evaluator = Evaluator()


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
    return jsonify({"models": get_available_models(), "default": DEFAULT_MODEL})


@app.route("/api/setup/generate", methods=["POST"])
def generate_config():
    body = request.json or {}
    if not body.get("instructions") or not body.get("dataset"):
        return jsonify({"success": False, "error": "Both instructions and dataset are required", "logs": []})
    agent = AgenticSetup(model=body.get("model") or DEFAULT_MODEL)
    return jsonify(agent.process(
        dataset_csv=body["dataset"],
        instructions_text=body["instructions"],
        extra=body.get("extra", ""),
        start_row=int(body.get("start_row") or 0),
        end_row=body.get("end_row"),
    ))


@app.route("/api/setup/apply", methods=["POST"])
def apply_config():
    code = (request.json or {}).get("config", "")
    if not code:
        return jsonify({"success": False, "error": "No configuration provided"})
    ok, message = AgenticSetup.write_config(code)
    return jsonify({"success": ok, "message": message, "error": None if ok else message})


# ── research API ─────────────────────────────────────────────────────────────

@app.route("/api/config")
def get_config():
    config = load_config()
    if not config:
        return jsonify({"error": "config/pipeline_config.py not found or invalid", "entities": [], "fields": []})
    return jsonify({
        "dataset_name": getattr(config, "DATASET_NAME", ""),
        "dataset_description": getattr(config, "DATASET_DESCRIPTION", ""),
        "entity_schema": get_entity_schema(config),
        "entities": getattr(config, "TARGET_ENTITIES", []),
        "fields": getattr(config, "EXTRACTION_FIELDS", []),
        "ground_truth": getattr(config, "GROUND_TRUTH", {}),
    })


@app.route("/api/research/process")
def research_process():
    model = request.args.get("model", DEFAULT_MODEL)
    limit = request.args.get("limit", type=int)

    def stream():
        config = load_config()
        entities = getattr(config, "TARGET_ENTITIES", []) if config else []
        fields = getattr(config, "EXTRACTION_FIELDS", []) if config else []
        ground_truth = getattr(config, "GROUND_TRUTH", {}) if config else {}
        if limit and limit > 0:
            entities = entities[:limit]
        if not entities:
            yield sse("error", {"error": "No entities configured — run Setup first"})
            return

        pipeline, manager = ResearchPipeline(model=model), ResultsManager()
        results, sources, started = [], set(), time.time()
        try:
            pipeline.initialize()
            folder = manager.create_session_folder()
            for idx, entity in enumerate(entities):
                yield sse("start", {"index": idx, "entity": entity})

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

                results.append(result)
                sources.update(s["url"] for s in result["sources"])
                yield sse("complete", {"index": idx, "documents": result["documents_collected"],
                                       "extracted_info": result["extracted_info"], "evaluation": evaluation})
                yield sse("stats", {"total_documents": sum(r["documents_collected"] for r in results),
                                    "unique_sources": len(sources),
                                    "completion": int((idx + 1) / len(entities) * 100)})

            stats = {"total_entities": len(results),
                     "total_documents": sum(r["documents_collected"] for r in results),
                     "unique_sources": len(sources),
                     "total_searches": pipeline.search_count,
                     "processing_time": f"{time.time() - started:.1f} seconds"}
            files = manager.save_session(results, stats, folder)
            yield sse("done", {"total": len(results), "searches": pipeline.search_count})
            yield sse("saved", {"session_folder": str(folder), "files": files})
        except Exception as e:
            import traceback
            traceback.print_exc()
            yield sse("error", {"error": str(e)})
        finally:
            pipeline.cleanup()

    return Response(stream(), mimetype="text/event-stream")


@app.route("/api/sessions")
def list_sessions():
    return jsonify(ResultsManager().list_sessions())


# ── vector store API ─────────────────────────────────────────────────────────

def _vdb_error(e: Exception):
    return jsonify({"error": f"{type(e).__name__}: {e}"}), 500


@app.route("/api/vectordb/summary")
def vectordb_summary():
    try:
        return jsonify(vectordb.get_store().summary())
    except Exception as e:
        return _vdb_error(e)


@app.route("/api/vectordb/docs")
def vectordb_docs():
    try:
        limit = min(int(request.args.get("limit", 200)), 1000)
        docs = vectordb.get_store().docs(request.args.get("dataset"), request.args.get("entity"), limit)
        return jsonify({"docs": docs})
    except Exception as e:
        return _vdb_error(e)


@app.route("/api/vectordb/search", methods=["POST"])
def vectordb_search():
    body = request.json or {}
    if not (body.get("query") or "").strip():
        return jsonify({"error": "query is required"}), 400
    try:
        hits = vectordb.get_store().search(body["query"], body.get("dataset") or None,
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
        return jsonify({"deleted": vectordb.get_store().delete_entity(body["dataset"], body["entity"])})
    except Exception as e:
        return _vdb_error(e)


if __name__ == "__main__":
    vectordb.ensure_server()  # local milvus-lite on 127.0.0.1:19530 (reused if already running)
    print("Research pipeline server → http://localhost:8080  (/setup, /research, /vectordb)")
    app.run(host="0.0.0.0", port=8080, threaded=True)
