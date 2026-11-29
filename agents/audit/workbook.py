"""
Read the college-audit coding workbook (C2i codebook) and write coded rows back out.

Workbook layout (see the workbook's Read Me sheet):
  LLM Coding Sheet  row 5 = machine field keys, row 6 = human headers, data from row 7
  Lists             hidden sheet; one column per drop-down (header in row 1)

Components:
  field_keys        the 36 output keys, in column order (from row 5)
  load_colleges     prefilled rows (institution_id, institution_name, state, admissions_url)
  load_allowed      {field key: [allowed values]} from the Lists sheet
  export_job        writes the college-audit job's fields.json and colleges.csv from the workbook
                    (python -m agents.audit.workbook), so the agent never needs openpyxl at run time
  write_outputs     coded.csv (row-5 key order) + an .xlsx copy with the codes filled in

openpyxl cannot keep this workbook's drop-down extension, so the .xlsx copy has
no drop-downs. The original workbook is never modified.
"""

import csv
import json
import re
import warnings
from pathlib import Path
from typing import Dict, List

import openpyxl

SHEET = "LLM Coding Sheet"
KEY_ROW, FIRST_DATA_ROW = 5, 7
PREFILLED = ("institution_id", "institution_name", "state", "admissions_url")

# Lists-sheet column header -> the field keys that draw on it.
LIST_FIELDS = {
    "status": ["coding_status"],
    "racial": ["racial_language"],
    "outreach": ["outreach_first_gen", "outreach_low_income", "outreach_rural", "outreach_race_ethnicity"],
    "hightouch": ["high_touch"],
    "promise": ["affordability_promise"],
    "scope": ["promise_scope"],
    "noloan": ["no_loan"],
    "needblind": ["need_blind"],
    "context": ["racial_language_context"],
}


# openpyxl warns (lazily, while reading sheets) that it can't keep the drop-down extension.
warnings.filterwarnings("ignore", message="Data Validation extension is not supported")


def _open(path: Path, **kwargs):
    return openpyxl.load_workbook(path, **kwargs)


def _field_keys(ws) -> List[str]:
    return [c.value for c in ws[KEY_ROW] if c.value]


def load_colleges(path: Path) -> List[Dict]:
    """One dict of prefilled fields per college; rows with a blank institution_name are skipped."""
    ws = _open(path, read_only=True)[SHEET]
    keys = _field_keys(ws)
    rows = []
    for values in ws.iter_rows(min_row=FIRST_DATA_ROW, values_only=True):
        row = dict(zip(keys, values))
        if row.get("institution_name"):
            rows.append({k: str(row.get(k) or "").strip() for k in PREFILLED})
    return rows


def load_allowed(path: Path) -> Dict[str, List[str]]:
    ws = _open(path, read_only=True)["Lists"]
    columns = list(zip(*ws.iter_rows(values_only=True)))
    allowed = {}
    for col in columns:
        header, values = col[0], [str(v) for v in col[1:] if v is not None]
        for key in LIST_FIELDS.get(header, []):
            allowed[key] = values
    return allowed


def field_keys(path: Path) -> List[str]:
    return _field_keys(_open(path, read_only=True)[SHEET])


def write_outputs(path: Path, coded: Dict[str, Dict], out_dir: Path) -> Dict[str, Path]:
    """Write coded rows (keyed by institution_id) to CSV and to a copy of the workbook."""
    wb = _open(path)
    ws = wb[SHEET]
    keys = _field_keys(ws)
    col_of = {c.value: c.column for c in ws[KEY_ROW] if c.value}

    for r in range(FIRST_DATA_ROW, ws.max_row + 1):
        row = coded.get(str(ws.cell(r, col_of["institution_id"]).value or "").strip())
        if not row:
            continue
        for key in keys:
            if key not in PREFILLED[:3] and key in row:
                ws.cell(r, col_of[key]).value = row[key]

    xlsx = out_dir / "workbook_coded.xlsx"
    wb.save(xlsx)

    csv_path = out_dir / "coded.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        for row in coded.values():
            w.writerow(row)
    return {"csv": csv_path, "xlsx": xlsx}


# ── export for the college-audit job (jobs/college-audit/) ───────────────────

ROOT = Path(__file__).resolve().parents[2]
AUDIT_DATA = ROOT / "jobs" / "college-audit"   # the workbook, codebook and exported rows live with the job
JOB_DIR = ROOT / "jobs" / "college-audit"
# Output columns the code fills in (identity, run metadata, fetch log); the model never sees them as fields.
FILLED_BY_CODE = ("institution_id", "institution_name", "state", "coder", "audit_date", "pages_consulted")
OPTIONAL = ("admissions_url", "notes")


def field_descriptions(instructions: str) -> Dict[str, str]:
    """`field key` -> format text, from the Section 7 table of the coding instructions."""
    out = {}
    for m in re.finditer(r"^\|\s*[A-Z]{1,2}\s*\|\s*`(\w+)`\s*\|\s*(.+?)\s*\|\s*$", instructions, flags=re.M):
        out[m.group(1)] = m.group(2).replace("`", "")
    return out


def export_job(workbook: Path = AUDIT_DATA / "workbook.xlsx", instructions: Path = AUDIT_DATA / "instructions.md",
               job_dir: Path = JOB_DIR) -> Dict[str, Path]:
    """Workbook -> jobs/college-audit/fields.json (model fields, allowed values, descriptions) and
    jobs/college-audit/colleges.csv (the prefilled rows). Re-run after editing the workbook."""
    keys, allowed = field_keys(workbook), load_allowed(workbook)
    descriptions = field_descriptions(instructions.read_text())
    fields = []
    for k in keys:
        if k in FILLED_BY_CODE:
            continue
        f = {"key": k, "label": k, "description": descriptions.get(k, "")}
        if allowed.get(k):
            f["allowed"] = allowed[k]
        if k in OPTIONAL:
            f["required"] = False
        fields.append(f)
    fields_path = job_dir / "fields.json"
    fields_path.write_text(json.dumps({"output_columns": keys, "fields": fields}, indent=2, ensure_ascii=False) + "\n")
    rows_path = workbook.parent / "colleges.csv"
    with open(rows_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(PREFILLED))
        w.writeheader()
        w.writerows(load_colleges(workbook))
    return {"fields": fields_path, "rows": rows_path}


if __name__ == "__main__":
    for kind, path in export_job().items():
        print(f"wrote {kind}: {path.relative_to(ROOT)}")
