"""
Run the college website audit agent over the coding workbook.

  python -m agents.audit --limit 3                 pilot: first 3 colleges
  python -m agents.audit --ids C001,C014           specific colleges
  python -m agents.audit                           every college
  python -m agents.audit --resume results/audit/<run>   continue a run, skipping coded colleges

Each run writes results/audit/<timestamp>/:
  rows/<institution_id>.json   row + usage + QA flags + fetched URLs (one per college; enables --resume)
  coded.csv                    all coded rows, columns in workbook (row-5 key) order
  workbook_coded.xlsx          copy of the workbook with codes filled in (no drop-downs)
"""

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

from agents.audit.coder import DEFAULT_MODEL, AuditCoder
from agents.audit.workbook import field_keys, load_allowed, load_colleges, write_outputs

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "college_audit"

# $ per 1M tokens (input, output), for the cost estimate only. Haiku 5.5 bills prompts over
# 100K tokens at the higher card; per-step prompt sizes aren't reported, so it gets a range.
PRICES = {
    "claude-haiku-5-5": [(0.10, 0.50), (0.50, 2.50)],
    "claude-sonnet-5-5": [(2.00, 10.00)],
    "claude-opus-5-5": [(4.00, 20.00)],
}


def estimate(model: str, usage: dict) -> str:
    cards = PRICES.get(model)
    if not cards:
        return "n/a"
    costs = []
    for inp, out in cards:
        tokens_cost = (usage["input_tokens"] * inp + usage["cache_creation_input_tokens"] * inp * 1.25
                       + usage["cache_read_input_tokens"] * inp * 0.1 + usage["output_tokens"] * out) / 1e6
        costs.append(tokens_cost)
    return f"${costs[0]:.2f}" if len(costs) == 1 else f"${costs[0]:.2f}–${costs[-1]:.2f}"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workbook", type=Path, default=DATA / "workbook.xlsx")
    ap.add_argument("--instructions", type=Path, default=DATA / "instructions.md")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--ids", help="comma-separated institution_ids")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=1, help="colleges coded in parallel")
    ap.add_argument("--resume", type=Path, help="existing run folder to continue")
    args = ap.parse_args()

    colleges = load_colleges(args.workbook)
    if args.ids:
        wanted = {i.strip() for i in args.ids.split(",")}
        colleges = [c for c in colleges if c["institution_id"] in wanted]
    if args.limit:
        colleges = colleges[:args.limit]

    out = args.resume or ROOT / "results" / "audit" / datetime.now().strftime("%Y%m%d_%H%M%S")
    rows_dir = out / "rows"
    rows_dir.mkdir(parents=True, exist_ok=True)
    todo = [c for c in colleges if not (rows_dir / f"{c['institution_id']}.json").exists()]
    print(f"{len(colleges)} colleges selected, {len(todo)} to code -> {out}")

    coder = AuditCoder(args.instructions, field_keys(args.workbook), load_allowed(args.workbook),
                       model=args.model, effort=args.effort)

    def run(college):
        result = coder.code_college(college)
        record = {"college": college, "row": result.row, "error": result.error, "usage": result.usage,
                  "qa_flags": result.qa_flags, "format_errors": result.format_errors,
                  "fetched_urls": result.consulted}
        if not result.error:   # failed colleges are retried on --resume
            (rows_dir / f"{college['institution_id']}.json").write_text(json.dumps(record, indent=2, ensure_ascii=False))
        return college, result

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        for future in as_completed([pool.submit(run, c) for c in todo]):
            college, r = future.result()
            u = r.usage
            status = r.error or f"{r.row.get('coding_status')}, {len(r.qa_flags)} QA flags"
            print(f"  {college['institution_id']} {college['institution_name']}: {status} | "
                  f"{u['requests']} requests, {u['web_search_requests']} searches, {len(r.consulted)} pages, "
                  f"in {u['input_tokens'] + u['cache_read_input_tokens'] + u['cache_creation_input_tokens']:,} "
                  f"/ out {u['output_tokens']:,} tokens, ~{estimate(args.model, u)}")

    records = [json.loads(p.read_text()) for p in sorted(rows_dir.glob("*.json"))]
    coded = {r["college"]["institution_id"]: r["row"] for r in records if r["row"]}
    if coded:
        files = write_outputs(args.workbook, coded, out)
        print(f"Wrote {files['csv']} and {files['xlsx']} ({len(coded)} colleges)")
    failed = len(todo) - sum(1 for c in todo if (rows_dir / f"{c['institution_id']}.json").exists())
    if failed:
        print(f"{failed} colleges failed; rerun with --resume {out} to retry them")
        sys.exit(1)


if __name__ == "__main__":
    main()
