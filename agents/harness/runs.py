"""
Run output shared by the web app and the command line: one finished row per entity, and the
run folder under results/runs/.

Components:
  row_out    a result -> flat output row (the job's own row when it has checks, else the row's
             columns + one column per field + sources)
  save_run   results/runs/<timestamp>_<job>/: run.json (everything), rows.csv, and for the college
             audit a copy of the C2i workbook with the codes filled in
"""

import csv
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from agents.harness.task import ROOT, Task

RUNS_DIR = ROOT / "results" / "runs"


def row_out(task: Task, result: Dict) -> Dict:
    if result.get("row"):
        return result["row"]
    out = dict(result["entity"])
    out.update({f.key: result["answers"].get(f.key, "") for f in task.fields})
    out["sources"] = "; ".join(result.get("consulted", []))
    return out


def run_folder(task: Task) -> Path:
    folder = RUNS_DIR / f"{datetime.now():%Y%m%d_%H%M%S}_{re.sub(r'[^A-Za-z0-9_-]+', '_', task.job or 'job')}"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def save_run(task: Task, model: str, results: List[Dict], summary: Dict, folder: Optional[Path] = None) -> Path:
    folder = folder or run_folder(task)
    (folder / "run.json").write_text(json.dumps({"job": task.job, "title": task.title, "model": model,
                                                  "summary": summary, "results": results},
                                                 indent=2, ensure_ascii=False, default=str))
    rows = [row_out(task, r) for r in results if "error" not in r]
    columns = task.output_columns if task.finalize else list(dict.fromkeys(k for r in rows for k in r))
    with open(folder / "rows.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    if task.job == "college-audit" and rows:
        try:   # the coded workbook needs openpyxl (local installs have it; the hosted site never saves)
            from agents.audit.workbook import AUDIT_DATA, write_outputs
            write_outputs(AUDIT_DATA / "workbook.xlsx", {r["institution_id"]: r for r in rows}, folder)
        except ImportError:
            pass
    return folder
