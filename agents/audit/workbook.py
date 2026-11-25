"""
Read the college-audit coding workbook (C2i codebook) and write coded rows back out.

Workbook layout (see the workbook's Read Me sheet):
  LLM Coding Sheet  row 5 = machine field keys, row 6 = human headers, data from row 7
  Lists             hidden sheet; one column per drop-down (header in row 1)

Components:
  FIELD_KEYS        the 36 output keys, in column order (from row 5)
  load_colleges     prefilled rows (institution_id, institution_name, state, admissions_url)
  load_allowed      {field key: [allowed values]} from the Lists sheet
  write_outputs     coded.csv (row-5 key order) + an .xlsx copy with the codes filled in

openpyxl cannot keep this workbook's drop-down extension, so the .xlsx copy has
no drop-downs. The original workbook is never modified.
"""

import csv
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
