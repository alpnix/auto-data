"""
Run the data agent on a job from the command line (the web app's /try page, without the page).

  python -m agents.run --list                                          the built-in jobs
  python -m agents.run --job college-audit --ids C001,C014             two colleges
  python -m agents.run --job college-audit --limit 5 --workers 3       first 5 colleges, 3 at a time
  python -m agents.run --job faculty --limit 10 --model deepseek.v3.2
  python -m agents.run --job college-audit --fields need_blind,need_blind_url,no_loan
  python -m agents.run --job college-audit --resume results/runs/<run>  skip rows already done

Writes results/runs/<timestamp>_<job>/ (see agents/harness/runs.py): one rows/<id>.json per row as
soon as it finishes (what --resume reads), then run.json and rows.csv; the college audit also gets
coded.csv and workbook_coded.xlsx, a copy of the C2i workbook with the codes filled in.
To compare models on the same rows, use python -m agents.bench.
"""

import argparse
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from dotenv import load_dotenv

from agents.harness.jobs import list_jobs, load_job
from agents.harness.loop import run_entity
from agents.harness.runs import run_folder, save_run
from agents.harness.tools import WebTools
from agents.harness.evaluation import Evaluator
from core.llm import DEFAULT_MODEL, MODEL_CONFIGS, build_llm_client

load_dotenv()


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true", help="list the built-in jobs and exit")
    ap.add_argument("--job", help="job name (jobs/<name>/)")
    ap.add_argument("--model", default=DEFAULT_MODEL, help="model id (core/llm.py)")
    ap.add_argument("--ids", help="comma-separated row ids")
    ap.add_argument("--limit", type=int, help="first N rows")
    ap.add_argument("--fields", help="comma-separated field keys to collect (default: all of the job's)")
    ap.add_argument("--workers", type=int, default=1, help="rows researched in parallel")
    ap.add_argument("--resume", type=Path, help="an earlier run folder: skip its finished rows and add to it")
    args = ap.parse_args()

    if args.list or not args.job:
        on_web = {j["name"] for j in list_jobs()}
        for j in list_jobs(include_cli_only=True):
            print(f"{j['name']:<16} {j['rows']:>4} {j['row_label']}s  {j['title']}"
                  f"{' · answer key' if j['has_answer_key'] else ''}{' · evidence checks' if j['checks'] else ''}"
                  f"{'' if j['name'] in on_web else ' · command line only'}")
        return
    if args.model not in MODEL_CONFIGS:
        sys.exit(f"Unknown model {args.model!r}. Add it to MODEL_CONFIGS in core/llm.py.")

    fields = [{"key": k.strip()} for k in args.fields.split(",") if k.strip()] if args.fields else None
    task = load_job(args.job, fields=fields, ids=[i.strip() for i in args.ids.split(",")] if args.ids else None,
                    limit=args.limit)
    folder = args.resume or run_folder(task)
    done = {}
    for path in (folder / "rows").glob("*.json") if (folder / "rows").is_dir() else []:
        r = json.loads(path.read_text())
        if "error" not in r:
            done[r["entity_id"]] = r
    todo = [e for e in task.entities if task.entity_id(e) not in done]
    n = len(task.entities)
    print(f"{task.title}: {n} {task.row_label}{'' if n == 1 else 's'} ({len(done)} already done) with "
          f"{MODEL_CONFIGS[args.model]['label']} -> {folder}")
    build_llm_client(args.model)            # fail early on missing credentials
    tools, evaluator = WebTools(), Evaluator()

    def work(entity):
        eid = task.entity_id(entity)
        try:
            result = run_entity(task, entity, build_llm_client(args.model), args.model, tools,
                                log=lambda m: print(f"[{eid}]{m}"))
            truth = task.reference.get(eid)
            if truth:
                result["evaluation"] = evaluator.evaluate_entity(
                    eid, result["answers"], truth, [{"key": f.key, "label": f.label} for f in task.fields])
        except Exception as e:   # one row failing must not end the run
            result = {"entity": entity, "entity_id": eid, "error": f"{type(e).__name__}: {e}"}
        path = folder / "rows" / f"{_slug(eid)}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, indent=2, ensure_ascii=False, default=str))
        if "error" in result:
            print(f"[{eid}] ERROR {result['error'][:200]}")
        else:
            status = (result.get("row") or {}).get("coding_status")
            ev = (result.get("evaluation") or {}).get("summary")
            detail = status or (f"{ev['exact_matches'] + ev['semantic_matches']}/{ev['total_fields'] - ev['no_ground_truth']} "
                                "match the answer key" if ev else "done")
            print(f"[{eid}] {detail} | {result['stop_reason']} after {result['rounds']} rounds, "
                  f"{result['pages_opened']} pages | ${result['cost_usd'] or 0:.4f} | {result['seconds']}s")
        return result

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        new = list(pool.map(work, todo))
    by_id = {**done, **{r["entity_id"]: r for r in new}}
    results = [by_id[task.entity_id(e)] for e in task.entities if task.entity_id(e) in by_id]
    ok = [r for r in results if "error" not in r]
    costs = [r["cost_usd"] for r in ok if r.get("cost_usd") is not None]
    summary = {"rows": len(results), "finished": len(ok), "model": args.model,
               "cost_usd": round(sum(costs), 4) if costs else None,
               "needs_review": sum(1 for r in ok if (r.get("row") or {}).get("coding_status") == "Needs review")}
    save_run(task, args.model, results, summary, folder)
    print(f"\n{len(ok)}/{len(results)} rows · ${summary['cost_usd'] or 0:.4f}"
          + (f" · {summary['needs_review']} need review" if task.finalize else "") + f"\nSaved to {folder}")


if __name__ == "__main__":
    main()
