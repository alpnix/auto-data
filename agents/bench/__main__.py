"""
Benchmark LLMs on the data agent (agents/harness/) with the built-in jobs: --task research runs
jobs/faculty, --task audit runs jobs/college-audit.

  python -m agents.bench --task research --models us.amazon.nova-lite-v1:0 --limit 1     # smoke test
  python -m agents.bench --task both                                                     # default 6 models
  python -m agents.bench --task audit --ids C001 --models claude-haiku-5-5,deepseek.v3.2
  python -m agents.bench --task both --publish        # also write static/benchmark/latest.json for /benchmark
  python -m agents.bench --rescore results/benchmark/<run>   # re-score a saved run with today's scoring
  python -m agents.bench --rescore results/benchmark/<run> --publish   # ...and publish it as the snapshot

Research is scored against the faculty job's answer key (exact match + token F1, the same
Evaluator the web app uses). The audit has no human answer key yet, so it is compared on cost,
format errors, evidence (QA) flags and Unclear answers only.

Writes results/benchmark/<timestamp>/:
  runs/<task>/<model>/<entity>.json   one file per entity, written as soon as it finishes
  summary.json, summary.csv           one row per (task, model)
  leaderboard.md                      the same, as tables
"""

import argparse
import csv
import json
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

import agents.harness.loop as harness_loop
from agents.harness.loop import run_entity
from agents.harness.jobs import load_job
from agents.harness.task import ROOT, is_missing
from agents.harness.tools import WebTools
from agents.harness.evaluation import Evaluator
from core.llm import MODEL_CONFIGS, build_llm_client

load_dotenv()

# Kept after the 13-model pilot of 2026-11-28 (see NOTES.md #15 for the ones dropped and why).
DEFAULT_MODELS = [
    "us.amazon.nova-pro-v1:0",
    "deepseek.v3.2",
    "openai.gpt-oss-120b-1:0",
    "claude-haiku-5-5",
    "claude-sonnet-5-5",
    "claude-opus-5-5",
]
# Benchmark task -> built-in job (jobs/<name>/). The task name is the key the published snapshot uses.
JOBS = {"research": "faculty", "audit": "college-audit"}
SNAPSHOT = ROOT / "static" / "benchmark" / "latest.json"


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_")


def score(task, result) -> dict:
    """Per-entity score block added to the result."""
    if task.name == "research":
        fields = [{"key": f.key, "label": f.label} for f in task.fields]
        ev = Evaluator().evaluate_entity(result["entity_id"], result["answers"],
                                         task.reference.get(result["entity_id"]), fields, unordered=task.unordered)
        return {"summary": ev["summary"],
                "fields": {k: {"extracted": r["extracted"], "truth": r["ground_truth"], "symbol": r["symbol"],
                               "exact": r.get("exact_match"), "f1": r.get("f1_score"),
                               **({"paired_with": r["paired_with"]} if "paired_with" in r else {})}
                           for k, r in ev["fields"].items()}}
    checks, row = result.get("checks", {}), result.get("row", {})
    coded = [f.key for f in task.fields if f.allowed]
    filled = [f.key for f in task.fields if str(row.get(f.key, "")).strip() not in ("", "N/A") and f.key != "notes"]
    return {"data_points": len(filled), "findings": sum(not is_missing(row.get(k)) and row.get(k) != "Unclear" for k in coded),"format_errors": len(checks.get("format_errors", [])), "qa_flags": len(checks.get("qa_flags", [])),
            "unclear": sum(row.get(k) == "Unclear" for k in coded), "coding_status": row.get("coding_status")}


def summarize(task_name: str, model: str, results: list) -> dict:
    ok = [r for r in results if "error" not in r]
    costs = [r["cost_usd"] for r in ok if r.get("cost_usd") is not None]
    s = {"task": task_name, "model": model, "label": MODEL_CONFIGS.get(model, {}).get("label", model),
         "entities": len(results), "errors": len(results) - len(ok),
         "cost_usd": round(sum(costs), 4) if costs else None,
         "cost_per_entity_usd": round(sum(costs) / len(costs), 4) if costs else None,
         "avg_rounds": round(sum(r["rounds"] for r in ok) / len(ok), 2) if ok else None,
         "avg_pages": round(sum(r["pages_opened"] for r in ok) / len(ok), 1) if ok else None,
         "avg_seconds": round(sum(r["seconds"] for r in ok) / len(ok), 1) if ok else None,
         "stop_reasons": dict(Counter(r["stop_reason"] for r in ok))}
    if task_name == "research":
        t = Counter()
        for r in ok:
            t.update({k: v for k, v in r["score"]["summary"].items() if isinstance(v, int)})
        scored = t["total_fields"] - t["no_ground_truth"]
        correct = t["exact_matches"] + t["semantic_matches"]
        s.update(fields_scored=scored, exact=t["exact_matches"], close=t["semantic_matches"],
                 wrong=t["misses"], blank=t["missing"],
                 accuracy=round(correct / scored, 3) if scored else None,
                 exact_accuracy=round(t["exact_matches"] / scored, 3) if scored else None,
                 cost_per_correct_usd=round(sum(costs) / correct, 5) if costs and correct else None)
    else:
        s.update(data_points=sum(r["score"]["data_points"] for r in ok),
                 findings=sum(r["score"]["findings"] for r in ok),
                 format_errors=sum(r["score"]["format_errors"] for r in ok),
                 qa_flags=sum(r["score"]["qa_flags"] for r in ok),
                 unclear=sum(r["score"]["unclear"] for r in ok),
                 statuses=dict(Counter(r["score"]["coding_status"] for r in ok)))
    return s


def _fmt(v, kind=""):
    if v is None:
        return "–"
    if kind == "usd":
        return f"${v:.4f}"
    if kind == "pct":
        return f"{v * 100:.0f}%"
    return str(v)


def leaderboard(summaries: list, meta: dict) -> str:
    out = [f"# Model benchmark · {meta['started']}", "",
           f"Pilot sample: {meta['sample']}. Stop threshold: confidence ≥ {meta.get('confident', 0.8)}. One run per model; not statistically meaningful.", ""]
    research = [s for s in summaries if s["task"] == "research"]
    if research:
        out += ["## Research (scored against the CSV's known answers)", "",
                "| Model | Correct | Exact | Close | Wrong | Blank | Cost / entity | Cost / correct field | Rounds | Pages | s / entity | Stops |",
                "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for s in sorted(research, key=lambda s: -(s.get("accuracy") or 0)):
            out.append(f"| {s['label']} | {_fmt(s.get('accuracy'), 'pct')} ({s.get('exact', 0) + s.get('close', 0)}/{s.get('fields_scored', 0)}) "
                       f"| {s.get('exact')} | {s.get('close')} | {s.get('wrong')} | {s.get('blank')} "
                       f"| {_fmt(s['cost_per_entity_usd'], 'usd')} | {_fmt(s.get('cost_per_correct_usd'), 'usd')} "
                       f"| {s['avg_rounds']} | {s['avg_pages']} | {s['avg_seconds']} | {s['stop_reasons']} |")
        out.append("")
    audit = [s for s in summaries if s["task"] == "audit"]
    if audit:
        out += ["## College audit (no answer key yet: quality checks only)", "",
                "| Model | Status | Format errors | QA flags | Unclear | Cost / college | Rounds | Pages | s / college | Stops |",
                "|---|---|---|---|---|---|---|---|---|---|"]
        for s in sorted(audit, key=lambda s: (s.get("format_errors", 0) + s.get("qa_flags", 0), s["cost_per_entity_usd"] or 9)):
            out.append(f"| {s['label']} | {s.get('statuses')} | {s.get('format_errors')} | {s.get('qa_flags')} | {s.get('unclear')} "
                       f"| {_fmt(s['cost_per_entity_usd'], 'usd')} | {s['avg_rounds']} | {s['avg_pages']} | {s['avg_seconds']} | {s['stop_reasons']} |")
    return "\n".join(out) + "\n"


def write_outputs(out: Path, meta: dict, summaries: list):
    (out / "summary.json").write_text(json.dumps({"meta": meta, "summaries": summaries}, indent=2, default=str))
    with open(out / "summary.csv", "w", newline="") as f:
        cols = sorted({k for s in summaries for k in s})
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for s in summaries:
            w.writerow({k: json.dumps(v) if isinstance(v, dict) else v for k, v in s.items()})
    board = leaderboard(summaries, meta)
    (out / "leaderboard.md").write_text(board)
    print("\n" + board)


# Confidence bands for the calibration figure: how often a model's final answer was right when it
# reported this much confidence. The top two bands sit above the stop threshold.
CONFIDENCE_BANDS = [("below 0.8", 0.0, 0.8), ("0.8–0.89", 0.8, 0.9), ("0.9–0.99", 0.9, 1.0), ("1.0", 1.0, 1.01)]


def publish(meta: dict, summaries: list, all_results: dict, update: bool = False):
    """Write the snapshot the overview page renders: summaries, per-field counts and calibration."""
    per_field, calibration = {}, {}
    for (tname, model), results in all_results.items():
        if tname != "research":
            continue
        bands = calibration.setdefault(model, {b: [0, 0] for b, _, _ in CONFIDENCE_BANDS})
        for r in results:
            for k, fr in (r.get("score", {}).get("fields") or {}).items():
                if fr["truth"] in (None, ""):
                    continue
                ok = fr["symbol"] in ("🟢", "🟡")
                c = per_field.setdefault(model, {}).setdefault(k, [0, 0])
                c[0] += ok
                c[1] += 1
                conf = float((r.get("confidence") or {}).get(k, 0.0) or 0.0)
                band = next(b for b, lo, hi in CONFIDENCE_BANDS if lo <= conf < hi)
                bands[band][0] += ok
                bands[band][1] += 1
    snapshot = {"meta": meta, "summaries": summaries, "research_per_field": per_field,
                "research_calibration": calibration}
    if update and SNAPSHOT.exists():
        old = json.loads(SNAPSHOT.read_text())
        rerun = {(s["task"], s["model"]) for s in summaries}
        kept = [s for s in old.get("summaries", []) if (s["task"], s["model"]) not in rerun]
        keep = lambda block: {m: v for m, v in old.get(block, {}).items() if ("research", m) not in rerun}
        snapshot = {"meta": {**old.get("meta", {}), "updated": meta["started"],
                             "rerun": sorted(set(old.get("meta", {}).get("rerun", []))
                                             | {f"{MODEL_CONFIGS[m]['label']} ({t})" for t, m in rerun})},
                    "summaries": kept + summaries,
                    "research_per_field": {**keep("research_per_field"), **per_field},
                    "research_calibration": {**keep("research_calibration"), **calibration}}
    SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT.write_text(json.dumps(snapshot, indent=2, default=str))
    print(f"Published snapshot -> {SNAPSHOT.relative_to(ROOT)}")


def rescore(folder: Path, publish_snapshot: bool = False):
    """Re-score every saved entity of a run with the current answer keys and scoring rules.
    The answers are not touched; the first rescore keeps the old summary as summary.prev.json."""
    meta = json.loads((folder / "summary.json").read_text())["meta"]
    if not (folder / "summary.prev.json").exists():
        (folder / "summary.prev.json").write_text((folder / "summary.json").read_text())
    summaries, all_results = [], {}
    for task_dir in sorted(p for p in (folder / "runs").iterdir() if p.is_dir()):
        task = load_job(JOBS[task_dir.name])
        for model_dir in sorted(p for p in task_dir.iterdir() if p.is_dir()):
            results = []
            for path in sorted(model_dir.glob("*.json")):
                r = json.loads(path.read_text())
                if "error" not in r:
                    r["score"] = score(task, r)
                    path.write_text(json.dumps(r, indent=2, ensure_ascii=False, default=str))
                results.append(r)
            model = next((r["model"] for r in results if r.get("model")), model_dir.name)
            summaries.append(summarize(task.name, model, results))
            all_results[(task.name, model)] = results
    meta["rescored"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    write_outputs(folder, meta, summaries)
    if publish_snapshot:
        publish(meta, summaries, all_results)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--task", choices=["research", "audit", "both"], default="both")
    ap.add_argument("--models", default=",".join(DEFAULT_MODELS), help="comma-separated model ids (core/llm.py)")
    ap.add_argument("--limit", type=int, default=20, help="research: first N faculty from jobs/faculty")
    ap.add_argument("--ids", default="C001,C002,C003", help="audit: comma-separated institution_ids")
    ap.add_argument("--out", type=Path, help="output folder (default results/benchmark/<timestamp>)")
    ap.add_argument("--workers", type=int, default=1, help="models run in parallel (entities stay sequential per model)")
    ap.add_argument("--update", action="store_true",
                    help="with --publish: replace only the (task, model) rows re-run here, keep the rest of the snapshot")
    ap.add_argument("--publish", action="store_true", help=f"also write {SNAPSHOT.relative_to(ROOT)} for the /benchmark page")
    ap.add_argument("--confident", type=float, default=harness_loop.CONFIDENT,
                    help="stop once every required field is at least this confident (default %(default)s)")
    ap.add_argument("--rescore", type=Path, metavar="RUN_DIR",
                    help="re-score a saved run (results/benchmark/<run>) with today's answer keys and scoring; no model calls")
    args = ap.parse_args()
    if args.rescore:
        return rescore(args.rescore, publish_snapshot=args.publish)
    harness_loop.CONFIDENT = args.confident

    models = [m.strip() for m in args.models.split(",") if m.strip()]
    unknown = [m for m in models if m not in MODEL_CONFIGS]
    if unknown:
        sys.exit(f"Unknown model(s): {unknown}. Add them to MODEL_CONFIGS in core/llm.py.")
    tasks = []
    if args.task in ("research", "both"):
        tasks.append(load_job(JOBS["research"], limit=args.limit))
    if args.task in ("audit", "both"):
        tasks.append(load_job(JOBS["audit"], ids=[i.strip() for i in args.ids.split(",")]))

    started = datetime.now()
    out = args.out or ROOT / "results" / "benchmark" / started.strftime("%Y%m%d_%H%M%S")
    tools = WebTools()
    meta = {"started": started.strftime("%Y-%m-%d %H:%M"), "models": models, "confident": args.confident,
            "sample": "; ".join(f"{t.name}: {len(t.entities)} {'faculty' if t.name == 'research' else 'college(s)'}"
                                for t in tasks)}
    print(f"Benchmark -> {out}\n{meta['sample']} × {len(models)} models")

    def run_model(task, model):
        label, results = MODEL_CONFIGS[model]["label"], []
        for entity in task.entities:
            eid = task.entity_id(entity)
            print(f"[{task.name}] {label} · {eid}: started")
            try:
                result = run_entity(task, entity, build_llm_client(model), model, tools,
                                    log=lambda m, p=f"[{task.name}] {label} · {eid}": print(p + m))
                result["score"] = score(task, result)
            except Exception as e:   # one failure must not end the run
                result = {"entity_id": eid, "model": model, "task": task.name, "error": f"{type(e).__name__}: {e}"}
                print(f"[{task.name}] {label} · {eid}: ERROR {result['error'][:160]}")
            path = out / "runs" / task.name / _slug(model) / f"{_slug(eid)}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(result, indent=2, ensure_ascii=False, default=str))
            if "error" not in result:
                sc = result["score"]
                detail = (f"{sc['summary']['exact_matches'] + sc['summary']['semantic_matches']}/"
                          f"{sc['summary']['total_fields'] - sc['summary']['no_ground_truth']} correct"
                          if task.name == "research" else
                          f"{sc['coding_status']}, {sc['format_errors']} format errors, {sc['qa_flags']} QA flags")
                print(f"[{task.name}] {label} · {eid}: {detail} | {result['stop_reason']} after {result['rounds']} rounds, "
                      f"{result['pages_opened']} pages | ${result['cost_usd'] or 0:.4f} | {result['seconds']}s")
            results.append(result)
        return task, model, results

    summaries, all_results = [], {}
    jobs = [(task, model) for task in tasks for model in models]
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        for task, model, results in pool.map(lambda j: run_model(*j), jobs):
            summaries.append(summarize(task.name, model, results))
            all_results[(task.name, model)] = results

    write_outputs(out, meta, summaries)

    if args.publish:
        publish(meta, summaries, all_results, update=args.update)


if __name__ == "__main__":
    main()
