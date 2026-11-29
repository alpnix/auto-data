"""
Web app for the data agent. Run from the project root:  python app.py  ->  http://localhost:8080

The agent is one loop (agents/harness/). The web app runs it on a job: a built-in job from
jobs/<name>/ (faculty research, college audit), or your own job made on the Setup page. On the
Run page you pick the job, keep or change its rows and fields, pick a model and watch it work.

Pages
  /            overview.html   project overview and benchmark results
  /run         run.html        pick a job, edit rows and fields, run the agent with live progress
  /setup       setup.html      API keys; turn your own CSV + instructions into a job
  /research    redirects to /run (old links)

API
  GET  /api/models            models with credentials (request keys, or .env locally) + default
  GET  /api/jobs              built-in jobs (+ the Setup job saved on this machine)
  GET  /api/jobs/<name>       one job's default rows and fields
  POST /api/jobs/custom       {config} -> the same for a Setup config kept in the browser
  POST /api/run               {job, model, rows?, fields?, config?} -> Server-Sent Events of one run
  POST /api/setup/generate    {instructions, dataset, extra, start_row, end_row, model} -> {success, config, logs}
  POST /api/setup/apply       {config} -> write config/pipeline_config.py (local only)

Keys: every API call may carry the visitor's own credentials in the X-Auto-Data-Keys header
(base64 of a JSON object, names from core.llm.KEY_NAMES), entered on the site and stored only
in their browser. They are used for that request and never stored. Locally, .env fills the gaps.

Hosted mode (core.llm.HOSTED, i.e. on Vercel): only visitor keys are used; a submitted config is
parsed as data, never executed; runs are capped (HOSTED_MAX_ROWS) and must finish inside
HOSTED_DEADLINE_S; results go back to the browser as downloads instead of being saved.
"""

import base64
import binascii
import csv
import json
import queue
import re
import threading
import time
from datetime import datetime

from flask import Flask, Response, jsonify, redirect, render_template, request

from agents.harness.jobs import default_fields, default_rows, job_from_config, job_from_spec, list_jobs, load_job
from agents.harness.loop import run_entity
from agents.harness.task import ROOT
from agents.harness.tools import WebTools
from agents.research.config import load_config, parse_config_source
from agents.research.evaluation import Evaluator
from agents.research.setup_agent import AgenticSetup
from core.llm import DEFAULT_MODEL, HOSTED, KEY_NAMES, MODEL_CONFIGS, build_llm_client, get_available_models

# The hosted site must finish a run inside Vercel's 300 s function limit (Hobby plan).
HOSTED_MAX_ROWS = {"audit": 1}      # per job kind; anything else gets HOSTED_DEFAULT_ROWS
HOSTED_DEFAULT_ROWS = 3
HOSTED_DEADLINE_S = 240
LOCAL_MAX_ROWS = 100                # one web request; use python -m agents.bench for bigger batches
MAX_FIELDS = 60
RUNS_DIR = ROOT / "results" / "runs"

app = Flask(__name__)
evaluator = Evaluator()


def max_rows(kind: str) -> int:
    return HOSTED_MAX_ROWS.get(kind, HOSTED_DEFAULT_ROWS) if HOSTED else LOCAL_MAX_ROWS


@app.context_processor
def hosting_flags():
    return {"hosted": HOSTED, "hosted_max_entities": HOSTED_DEFAULT_ROWS}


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


@app.route("/run")
def run_page():
    return render_template("run.html")


@app.route("/research")
def research_redirect():
    return redirect("/run", code=301)


@app.route("/setup")
def setup_page():
    return render_template("setup.html")


# ── models and jobs ──────────────────────────────────────────────────────────

@app.route("/api/models")
def list_models():
    return jsonify({"models": get_available_models(request_keys()), "default": DEFAULT_MODEL})


def _local_setup_spec():
    """The job saved by Setup on this machine (config/pipeline_config.py), if any."""
    if HOSTED:
        return None
    config = load_config()
    return job_from_config(config, name="custom") if config and getattr(config, "TARGET_ENTITIES", None) else None


def _job_payload(name, title, summary, kind, rows, fields, extra=None):
    return {"name": name, "title": title, "summary": summary, "kind": kind,
            "rows": rows, "fields": fields, "max_rows": max_rows(kind), **(extra or {})}


@app.route("/api/jobs")
def jobs_index():
    jobs = [{**j, "max_rows": max_rows(j["kind"])} for j in list_jobs()]
    spec = _local_setup_spec()
    if spec:
        jobs.append({"name": "custom", "title": f"Your job: {spec['title']}", "summary": spec["summary"],
                     "kind": spec["kind"], "row_label": spec["row_label"], "rows": len(spec["rows_data"]),
                     "has_answer_key": bool(spec["answer_key_data"]), "max_rows": max_rows(spec["kind"]),
                     "source": "setup"})
    return jsonify({"jobs": jobs})


def _spec_defaults(spec):
    task = job_from_spec(spec)
    columns = list(dict.fromkeys(k for r in spec["rows_data"] for k in r)) or ["name"]
    return _job_payload("custom", spec["title"], spec["summary"], spec["kind"], spec["rows_data"],
                        [{"key": f.key, "label": f.label, "description": f.description} for f in task.fields],
                        {"row_columns": columns, "id_column": (spec.get("rows") or {}).get("id") or columns[0]})


@app.route("/api/jobs/<name>")
def job_defaults(name):
    if name == "custom":
        spec = _local_setup_spec()
        if not spec:
            return jsonify({"error": "No Setup job on this machine yet: make one on the Setup page"}), 404
        return jsonify(_spec_defaults(spec))
    info = next((j for j in list_jobs() if j["name"] == name), None)
    if not info:
        return jsonify({"error": f"Unknown job: {name}"}), 404
    return jsonify(_job_payload(name, info["title"], info["summary"], info["kind"], default_rows(name),
                                default_fields(name), {"row_columns": info["row_columns"],
                                                       "id_column": info["id_column"],
                                                       "row_label": info["row_label"],
                                                       "has_answer_key": info["has_answer_key"],
                                                       "context_files": info["context_files"]}))


@app.route("/api/jobs/custom", methods=["POST"])
def job_from_browser_config():
    code = (request.get_json(silent=True) or {}).get("config") or ""
    try:
        return jsonify(_spec_defaults(job_from_config(parse_config_source(code), name="custom")))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


# ── running a job ────────────────────────────────────────────────────────────

def _clean_rows(rows):
    """Rows from the browser: a list of flat string dicts (anything else is dropped)."""
    out = []
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict):
            row = {str(k)[:80]: str(v)[:500].strip() for k, v in r.items() if isinstance(v, (str, int, float))}
            if any(row.values()):
                out.append(row)
    return out


def _clean_fields(fields):
    out = []
    for f in fields if isinstance(fields, list) else []:
        if isinstance(f, dict) and (f.get("key") or f.get("label")):
            item = {k: str(f[k])[:1000] for k in ("key", "label", "description") if f.get(k)}
            if isinstance(f.get("allowed"), list):
                item["allowed"] = [str(v)[:200] for v in f["allowed"][:50]]
            out.append(item)
    return out[:MAX_FIELDS] or None


def build_task(body):
    """(task, notices) for a run request; raises ValueError with a message for the user."""
    name = str(body.get("job") or "")
    rows, fields = _clean_rows(body.get("rows")), _clean_fields(body.get("fields"))
    rows = rows or None
    if name == "custom":
        if body.get("config"):
            spec = job_from_config(parse_config_source(str(body["config"])), name="custom")
        else:
            spec = _local_setup_spec()
            if not spec:
                raise ValueError("No Setup job found: make one on the Setup page first")
        task = job_from_spec(spec, rows=rows, fields=fields)
    else:
        task = load_job(name, rows=rows, fields=fields)
    notices, cap = [], max_rows(task.name)
    if len(task.entities) > cap:
        task.entities = task.entities[:cap]
        where = "The hosted demo runs" if HOSTED else "One web run takes"
        notices.append(f"{where} at most {cap} {task.row_label}{'s' if cap > 1 else ''}; running the first {cap}."
                       + (" Run it locally for bigger batches." if HOSTED else " Use python -m agents.bench for more."))
    if not task.entities:
        raise ValueError("Add at least one row to research")
    return task, notices


def _score(task, entity_id, answers):
    """Answer-key comparison for one row, or None when the job has no known values for it."""
    truth = task.reference.get(entity_id)
    if not truth:
        return None
    fields = [{"key": f.key, "label": f.label} for f in task.fields]
    return evaluator.evaluate_entity(entity_id, answers, truth, fields)


def _accuracy(evaluations):
    total = {"total_fields": 0, "exact_matches": 0, "semantic_matches": 0, "misses": 0, "missing": 0, "no_ground_truth": 0}
    per_field = {}
    for ev in evaluations:
        for k in total:
            total[k] += ev["summary"].get(k, 0)
        for key, r in ev["fields"].items():
            if r["status"] == "no_ground_truth":
                continue
            c = per_field.setdefault(key, {"scored": 0, "correct": 0})
            c["scored"] += 1
            c["correct"] += r["symbol"] in ("🟢", "🟡")
    scored = total["total_fields"] - total["no_ground_truth"]
    correct = total["exact_matches"] + total["semantic_matches"]
    for c in per_field.values():
        c["accuracy"] = round(c["correct"] / c["scored"], 3)
    return {"fields_scored": scored, "correct": correct, "exact": total["exact_matches"],
            "accuracy": round(correct / scored, 3) if scored else None,
            "exact_accuracy": round(total["exact_matches"] / scored, 3) if scored else None,
            "per_field": per_field}


def _row_out(task, result):
    """The finished row as flat columns: the job's own row when it has checks, else id + answers."""
    if result.get("row"):
        return result["row"]
    entity = result["entity"]
    out = {k: v for k, v in entity.items()}
    out.update({f.key: result["answers"].get(f.key, "") for f in task.fields})
    out["sources"] = "; ".join(result.get("consulted", []))
    return out


def _save_run(task, model, results, summary):
    folder = RUNS_DIR / f"{datetime.now():%Y%m%d_%H%M%S}_{re.sub(r'[^A-Za-z0-9_-]+', '_', task.job or 'job')}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "run.json").write_text(json.dumps({"job": task.job, "title": task.title, "model": model,
                                                  "summary": summary, "results": results},
                                                 indent=2, ensure_ascii=False, default=str))
    rows = [_row_out(task, r) for r in results if "error" not in r]
    columns = list(dict.fromkeys(k for r in rows for k in r))
    with open(folder / "rows.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return folder


@app.route("/api/run", methods=["POST"])
def run_job():
    body = request.get_json(silent=True) or {}
    model = str(body.get("model") or DEFAULT_MODEL)
    keys = request_keys()

    def stream():
        try:
            task, notices = build_task(body)
        except (ValueError, KeyError) as e:
            yield sse("error", {"error": str(e)})
            return
        for n in notices:
            yield sse("notice", {"message": n})
        try:
            build_llm_client(model, keys)
        except ValueError:
            label = MODEL_CONFIGS.get(model, {}).get("label", model)
            yield sse("error", {"error": f"No credentials for {label}: add a key for it in step 01 (API keys)."})
            return
        tools = WebTools(keys=keys)
        if not tools.has_search:
            yield sse("error", {"error": "No web search key: add a Serper key in step 01 (API keys)."})
            return

        started = time.time()
        deadline = started + HOSTED_DEADLINE_S if HOSTED else None
        fields = [{"key": f.key, "label": f.label} for f in task.fields]
        yield sse("plan", {"job": task.job, "title": task.title, "kind": task.name, "model": model,
                           "fields": fields, "rows": len(task.entities), "row_label": task.row_label,
                           "ids": [task.entity_id(e) for e in task.entities],
                           "entities": task.entities, "has_answer_key": bool(task.reference),
                           "max_rounds": task.budget.max_rounds})
        results, evaluations, cost = [], [], 0.0
        for idx, entity in enumerate(task.entities):
            eid = task.entity_id(entity)
            if deadline and idx and time.time() + (time.time() - started) / idx > deadline:
                yield sse("notice", {"message": f"Stopped after {idx} of {len(task.entities)} to stay within "
                                                f"the hosted time limit."})
                break
            yield sse("start", {"index": idx, "id": eid, "entity": entity})

            # Run the row in a worker thread so its per-round progress streams live.
            events: "queue.Queue" = queue.Queue()
            box = {}

            def work(entity=entity, idx=idx):
                try:
                    box["result"] = run_entity(task, entity, build_llm_client(model, keys), model, tools,
                                               log=lambda m: None, deadline=deadline,
                                               on_round=lambda r: events.put(("round", {**r, "index": idx})))
                except Exception as exc:   # reported below; one row failing does not end the run
                    box["error"] = exc
                finally:
                    events.put(None)

            threading.Thread(target=work, daemon=True).start()
            while (item := events.get()) is not None:
                yield sse(*item)
            if "error" in box:
                result = {"entity": entity, "entity_id": eid, "error": f"{type(box['error']).__name__}: {box['error']}"}
                results.append(result)
                yield sse("row", {"index": idx, "id": eid, "error": result["error"]})
                continue

            result = box["result"]
            result["evaluation"] = _score(task, eid, result["answers"])
            if result["evaluation"]:
                evaluations.append(result["evaluation"])
            results.append(result)
            cost += result.get("cost_usd") or 0.0
            yield sse("row", {"index": idx, "id": eid, "answers": result["answers"], "confidence": result["confidence"],
                              "row": result.get("row"), "checks": result.get("checks"),
                              "evaluation": result["evaluation"], "stop_reason": result["stop_reason"],
                              "rounds": result["rounds"], "pages": result["pages_opened"],
                              "searches": result["searches"], "sources": result["consulted"],
                              "cost_usd": result.get("cost_usd"), "seconds": result["seconds"]})
            yield sse("stats", {"done": len(results), "total": len(task.entities), "cost_usd": round(cost, 6),
                                "elapsed_seconds": round(time.time() - started, 1),
                                "accuracy": _accuracy(evaluations)["accuracy"] if evaluations else None})

        ok = [r for r in results if "error" not in r]
        summary = {"rows": len(results), "finished": len(ok), "model": model,
                   "label": MODEL_CONFIGS.get(model, {}).get("label", model),
                   "cost_usd": round(cost, 6), "cost_per_row_usd": round(cost / len(ok), 6) if ok else None,
                   "seconds": round(time.time() - started, 1),
                   "searches": sum(r["searches"] for r in ok), "pages": sum(r["pages_opened"] for r in ok),
                   "input_tokens": sum(r["usage"].get("input_tokens", 0) for r in ok),
                   "output_tokens": sum(r["usage"].get("output_tokens", 0) for r in ok),
                   "accuracy": _accuracy(evaluations) if evaluations else None,
                   "needs_review": sum(1 for r in ok if (r.get("row") or {}).get("coding_status") == "Needs review"),
                   "qa_flags": sum(len((r.get("checks") or {}).get("qa_flags", [])) for r in ok)}
        yield sse("done", summary)
        rows = [_row_out(task, r) for r in ok]
        yield sse("results", {"job": task.job, "title": task.title, "summary": summary, "rows": rows,
                              "results": results})
        if not HOSTED and ok:
            folder = _save_run(task, model, results, summary)
            yield sse("saved", {"folder": str(folder.relative_to(ROOT))})

    return Response(stream(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ── setup API ────────────────────────────────────────────────────────────────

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
        return jsonify({"success": False, "error": "The hosted site keeps your job in your browser, not on the server"}), 400
    code = (request.json or {}).get("config", "")
    if not code:
        return jsonify({"success": False, "error": "No configuration provided"})
    ok, message = AgenticSetup.write_config(code)
    return jsonify({"success": ok, "message": message, "error": None if ok else message})


if __name__ == "__main__":
    print("auto-data → http://localhost:8080  (/run, /setup)")
    app.run(host="0.0.0.0", port=8080, threaded=True)
