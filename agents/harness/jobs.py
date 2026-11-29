"""
Jobs: what the data agent is asked to do, as data.

The agent (agents/harness/loop.py) is always the same. A job tells it which rows to research,
which fields to fill, the instructions it works under, where each row's research starts, the
budget, and (optionally) an answer key and extra checks. Each built-in job is one folder,
jobs/<name>/, holding everything it needs; adding a folder adds a job, with no code changes
(jobs/README.md is the how-to):

  job.json          title, summary, kind, order, rows, fields, seed searches/URLs, budget, answer key, checks
  instructions.md   the instructions (the system prompt); job.json can list other files instead
  <dataset>         the rows to research: .csv, .xlsx (first sheet) or .json (a list of objects)
  <answer key>      optional known values: in the dataset's own columns or in a separate file
  context/*.md      optional reference material appended to the instructions (README.md is skipped)
  fields.json       optional: the fields (and output columns) when they are too many for job.json

Defaults, so a job.json can stay short: instructions come from instructions.md; without "fields",
every dataset column that is not a row input (rows.columns) becomes a field to fill, and its
filled-in values become the answer key. A folder that fails to load is skipped with a warning,
so one bad job never hides the others. File references must stay inside the job's folder.

A run can override a job's rows and fields (the web app's /try page does): rows replace the
default rows, and fields replace the default fields (any default key keeps its description and
allowed values, new keys are added). A job can also come from a Setup-page config (job_from_config)
or from a browser (job_from_spec with trusted=False): those are pure data, never file paths or code.

Components:
  list_jobs        [{name, title, summary, kind, row_label, ...}] for every loadable jobs/<name>/job.json
  load_job         built-in job -> Task, with optional rows / fields / ids / limit overrides
  job_from_spec    a job spec dict -> Task (the common path)
  job_from_config  a pipeline config (Setup page) -> job spec dict
  default_fields / default_rows   a job's defaults, for forms
  read_table       a .csv / .xlsx / .json file -> list of {column header: text}
"""

import csv
import importlib
import json
import re
import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional

from agents.harness.task import ROOT, Budget, FieldSpec, Task

JOBS_DIR = ROOT / "jobs"
JOB_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
TABLE_FORMATS = (".csv", ".xlsx", ".json")


# ── checks a built-in job may name (code is never taken from a job file or a request) ──
# Job-specific code lives with that job's package; the loader only maps a name to it.

CHECKS: Dict[str, str] = {"college_audit": "agents.audit.checks:college_audit_checks"}


def _check(name: str) -> Callable:
    module, func = CHECKS[name].split(":")
    return getattr(importlib.import_module(module), func)


# ── reading files ─────────────────────────────────────────────────────────────

def _column_id(text) -> str:
    """Header matching ignores case, spaces and punctuation: "Bachelor's" == "bachelors"."""
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def _snake(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", re.sub(r"['’]", "", str(text).lower())).strip("_")


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():   # Excel stores 164465 as 164465.0
        value = int(value)
    return str(value).strip()


def read_table(path: Path) -> List[Dict[str, str]]:
    """A .csv, .xlsx (first sheet, header in row 1) or .json (list of objects) file -> rows of
    {column header: text}. Blank rows are dropped."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with open(path, encoding="utf-8-sig", newline="") as f:   # utf-8-sig: Excel CSVs start with a BOM
            rows = [{h.strip(): _cell(v) for h, v in r.items() if h} for r in csv.DictReader(f)]
    elif suffix == ".xlsx":
        from openpyxl import load_workbook
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            values = list(wb.worksheets[0].iter_rows(values_only=True))
        finally:
            wb.close()
        header = [_cell(h) for h in (values[0] if values else [])]
        rows = [{h: _cell(v) for h, v in zip(header, r) if h} for r in values[1:]]
    elif suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
            raise ValueError(f"{path.name}: expected a list of objects")
        rows = [{str(h): _cell(v) for h, v in r.items()} for r in data]
    else:
        raise ValueError(f"{path.name}: unsupported format (use {', '.join(TABLE_FORMATS)})")
    return [r for r in rows if any(r.values())]


def _job_file(base: Path, ref: str) -> Path:
    """A file named in job.json, which must exist inside the job's own folder."""
    path = (base / str(ref)).resolve()
    if not path.is_relative_to(base.resolve()):
        raise ValueError(f"{ref}: job files must be inside jobs/{base.name}/")
    if not path.is_file():
        raise ValueError(f"{ref}: not found in jobs/{base.name}/")
    return path


# ── reading built-in jobs ─────────────────────────────────────────────────────

def _job_dir(name: str) -> Path:
    if not JOB_NAME.match(name or "") or not (JOBS_DIR / name / "job.json").is_file():
        raise ValueError(f"Unknown job: {name!r}")
    return JOBS_DIR / name


def _read_spec(name: str) -> Dict:
    """job.json with its file references resolved (instructions text, fields, rows, answer key)."""
    base = _job_dir(name)
    try:
        spec = json.loads((base / "job.json").read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ValueError(f"jobs/{name}/job.json is not valid JSON ({e})") from e
    spec["name"] = name

    instructions = spec.get("instructions")
    if instructions is None:
        instructions = ["instructions.md"] if (base / "instructions.md").is_file() else []
    parts = [_job_file(base, p).read_text(encoding="utf-8").rstrip() for p in instructions]
    context = sorted(p for p in (base / "context").glob("*.md") if p.name.lower() != "readme.md") \
        if (base / "context").is_dir() else []
    parts += [f"## Reference: {p.stem}\n\n{p.read_text(encoding='utf-8').rstrip()}" for p in context]
    spec["instructions_text"] = "\n\n".join(parts)
    spec["context_files"] = [p.name for p in context]

    if isinstance(spec.get("fields"), str):
        fields_file = json.loads(_job_file(base, spec["fields"]).read_text(encoding="utf-8"))
        spec["fields"], spec["output_columns"] = fields_file["fields"], fields_file.get("output_columns", [])

    rows_spec = spec.get("rows") or {}
    table = read_table(_job_file(base, rows_spec["file"])) if rows_spec.get("file") else []
    if rows_spec.get("file"):
        spec["rows_data"] = _rows(table, rows_spec)
    derived = "fields" not in spec
    if derived:
        spec["fields"] = _fields_from_table(table, rows_spec, name)
    answer_key = spec.get("answer_key", derived)   # derived fields: their filled values are the key
    spec["answer_key_data"] = _answer_key(base, answer_key, table, rows_spec, spec["fields"]) if answer_key else {}
    return spec


def _rows(table: List[Dict], rows_spec: Dict) -> List[Dict]:
    """Dataset rows -> row inputs. `columns` maps row keys to headers (default: every column);
    `clean` strips a regex from a column."""
    columns, clean = rows_spec.get("columns"), rows_spec.get("clean", {})
    rows = []
    for raw in table:
        by_id = {_column_id(h): v for h, v in raw.items()}
        row = {k: by_id.get(_column_id(h), "") for k, h in columns.items()} if columns else dict(raw)
        for k, pattern in clean.items():
            if k in row:
                row[k] = re.sub(pattern, "", row[k]).strip()
        rows.append(row)
    return rows


def _fields_from_table(table: List[Dict], rows_spec: Dict, name: str) -> List[Dict]:
    """No "fields" in job.json: every dataset column that is not a row input is a field."""
    inputs = {_column_id(h) for h in (rows_spec.get("columns") or {}).values()}
    if not inputs:
        raise ValueError(f"jobs/{name}/job.json: list \"fields\", or set rows.columns so the other "
                         "dataset columns can be the fields")
    headers = list(table[0]) if table else []
    return [{"key": _snake(h), "label": h, "description": h} for h in headers
            if _column_id(h) not in inputs and _snake(h)]


def _answer_key(base: Path, answer_key, table: List[Dict], rows_spec: Dict, fields: List[Dict]) -> Dict:
    """{row id: {field key: known value}}. `answer_key` is true (the dataset's own columns) or
    {"file": separate .csv/.xlsx/.json, "id": its id column, "columns": {field key: header}}.
    Without "columns", headers are matched to each field's key or label. A .json file may also be
    {row id: {field key: value}}. Blank values are left out: they are unknown, not expected blanks."""
    spec = answer_key if isinstance(answer_key, dict) else {}
    field_keys = [f["key"] for f in fields]
    row_id = rows_spec.get("id") or next(iter(rows_spec.get("columns") or {}), None)
    id_header = spec.get("id") or (rows_spec.get("columns") or {}).get(row_id, row_id)
    clean_id = (rows_spec.get("clean") or {}).get(row_id)

    if spec.get("file"):
        path = _job_file(base, spec["file"])
        if path.suffix.lower() == ".json":
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(rid): {k: _cell(v) for k, v in vals.items() if k in field_keys and _cell(v)}
                        for rid, vals in data.items() if isinstance(vals, dict)}
        table = read_table(path)
    if not table or not id_header:
        return {}

    headers = {_column_id(h): h for h in table[0]}
    if _column_id(id_header) not in headers:
        raise ValueError(f"answer key: no id column {id_header!r}")
    columns = spec.get("columns")
    if not columns:   # match headers to each field's key, then its label
        columns = {}
        for f in fields:
            match = [headers[c] for c in (_column_id(f["key"]), _column_id(f.get("label", ""))) if c and c in headers]
            if match:
                columns[f["key"]] = match[0]
    truth = {}
    for raw in table:
        by_id = {_column_id(h): v for h, v in raw.items()}
        rid = by_id.get(_column_id(id_header), "")
        if clean_id:
            rid = re.sub(clean_id, "", rid).strip()
        known = {k: by_id.get(_column_id(h), "") for k, h in columns.items() if by_id.get(_column_id(h), "")}
        if rid and known:
            truth[rid] = known
    return truth


def list_jobs() -> List[Dict]:
    """Every loadable job, in "order". A folder that fails to load is skipped with a warning."""
    specs = []
    for path in sorted(JOBS_DIR.glob("*/job.json")):
        try:
            specs.append(_read_spec(path.parent.name))
        except Exception as e:  # one bad folder must not hide the other jobs
            print(f"[WARN] skipping jobs/{path.parent.name}: {e}", file=sys.stderr)
    out = []
    for spec in sorted(specs, key=lambda s: (s.get("order", 99), s["name"])):
        out.append({"name": spec["name"], "title": spec.get("title", spec["name"]),
                    "summary": spec.get("summary", ""), "kind": spec.get("kind", spec["name"]),
                    "row_label": spec.get("row_label", "row"),
                    "row_columns": row_columns(spec), "id_column": _id_column(spec),
                    "rows": len(spec.get("rows_data", [])), "has_answer_key": bool(spec.get("answer_key_data")),
                    "context_files": spec.get("context_files", []), "checks": spec.get("checks")})
    return out


def default_fields(name: str) -> List[Dict]:
    return [_field_dict(f) for f in _read_spec(name)["fields"]]


def default_rows(name: str, limit: Optional[int] = None) -> List[Dict]:
    rows = _read_spec(name).get("rows_data", [])
    return rows[:limit] if limit else rows


def load_job(name: str, rows: Optional[List[Dict]] = None, fields: Optional[List[Dict]] = None,
             ids: Optional[List[str]] = None, limit: Optional[int] = None) -> Task:
    """A built-in job as a Task. `rows` / `fields` override the defaults; `ids` / `limit` pick rows."""
    return job_from_spec(_read_spec(name), rows=rows, fields=fields, ids=ids, limit=limit, trusted=True)


# ── spec -> Task ─────────────────────────────────────────────────────────────

def _field_dict(f: Dict) -> Dict:
    out = {"key": str(f["key"]), "label": str(f.get("label") or f["key"]), "description": str(f.get("description", ""))}
    if f.get("example"):
        out["example"] = str(f["example"])
    if f.get("allowed"):
        out["allowed"] = [str(v) for v in f["allowed"]]
    if f.get("required") is False:
        out["required"] = False
    return out


def _id_column(spec: Dict) -> str:
    rows_spec = spec.get("rows") or {}
    return rows_spec.get("id") or (row_columns(spec) or ["name"])[0]


def row_columns(spec: Dict) -> List[str]:
    rows_spec = spec.get("rows") or {}
    if rows_spec.get("columns"):
        return list(rows_spec["columns"])
    data = spec.get("rows_data") or []
    return list(data[0]) if data else list(rows_spec.get("column_names", ["name"]))


def _merge_fields(defaults: List[Dict], chosen: Optional[List[Dict]]) -> List[Dict]:
    """The run's fields: chosen keys in the chosen order; a default key keeps its own definition
    unless the run gives a description of its own; new keys are taken as given."""
    if not chosen:
        return [_field_dict(f) for f in defaults]
    by_key = {f["key"]: f for f in defaults}
    out, seen = [], set()
    for f in chosen:
        key = re.sub(r"[^a-z0-9_]+", "_", str(f.get("key") or f.get("label") or "").strip().lower()).strip("_")
        if not key or key in seen:
            continue
        seen.add(key)
        base = dict(by_key.get(key, {"key": key}))
        if f.get("label"):
            base["label"] = f["label"]
        if f.get("description"):
            base["description"] = f["description"]
        if f.get("allowed"):
            base["allowed"] = f["allowed"]
        base["key"] = key
        out.append(_field_dict(base))
    return out


def _fill(template: str, row: Dict) -> str:
    for k, v in row.items():
        template = template.replace("{{%s}}" % k, str(v)).replace("{%s}" % k, str(v))
    return template


def _unordered_groups(groups, known_keys) -> List[List[str]]:
    """`score_unordered`: [[field key, ...], ...], groups of 2-4 fields that are scored in any order.
    Fields not in this run are dropped; anything malformed is rejected (specs can come from a request)."""
    if not groups:
        return []
    if not isinstance(groups, list) or not all(isinstance(g, list) and all(isinstance(k, str) for k in g) for g in groups):
        raise ValueError("score_unordered must be a list of lists of field keys")
    out = []
    for g in groups:
        if not 2 <= len(set(g)) == len(g) <= 4:
            raise ValueError(f"score_unordered groups need 2-4 different field keys: {g}")
        kept = [k for k in g if k in known_keys]
        if len(kept) >= 2:
            out.append(kept)
    return out


def job_from_spec(spec: Dict, rows: Optional[List[Dict]] = None, fields: Optional[List[Dict]] = None,
                  ids: Optional[List[str]] = None, limit: Optional[int] = None, trusted: bool = False) -> Task:
    """A job spec -> Task. Untrusted specs (from a request) may not name checks; their
    instructions, fields and rows are plain data either way."""
    id_col = _id_column(spec)
    entities = [dict(r) for r in (rows if rows is not None else spec.get("rows_data", []))]
    for i, r in enumerate(entities, 1):   # rows typed by hand may lack an id: number them
        if not str(r.get(id_col, "")).strip():
            r[id_col] = f"row-{i}"
    if ids:
        wanted = set(ids)
        entities = [r for r in entities if r[id_col] in wanted]
    if limit:
        entities = entities[:limit]

    field_dicts = _merge_fields(spec.get("fields", []), fields)
    field_specs = [FieldSpec(f["key"], f["label"],
                             f["description"] + (f" (e.g. {f['example']})" if f.get("example") else ""),
                             allowed=f.get("allowed"), required=f.get("required", True))
                   for f in field_dicts]
    spec = {**spec, "_model_fields": {f["key"] for f in spec.get("fields", [])}}

    finalize = evidence = None
    output_columns = [f.key for f in field_specs]
    if spec.get("checks"):
        if not trusted or spec["checks"] not in CHECKS:
            raise ValueError(f"Checks {spec['checks']!r} are only available to built-in jobs")
        finalize, evidence, output_columns = _check(spec["checks"])(spec, field_specs)

    # Answer key for the rows in this run, limited to the fields in this run.
    in_run = {str(r.get(id_col, "")) for r in entities}
    known_keys = {f.key for f in field_specs}
    reference = {rid: {k: v for k, v in vals.items() if k in known_keys}
                 for rid, vals in (spec.get("answer_key_data") or {}).items() if rid in in_run}

    unordered = _unordered_groups(spec.get("score_unordered"), known_keys)
    seeds, seed_urls = spec.get("seed_queries", []), spec.get("seed_urls", [])
    b = spec.get("budget", {})
    return Task(
        name=spec.get("kind") or spec.get("name", "job"),
        instructions=spec.get("instructions_text", ""),
        fields=field_specs,
        entities=entities,
        budget=Budget(**{k: int(v) if k != "max_cost_usd" else float(v) for k, v in b.items()}) if b
        else Budget(max_rounds=3, max_pages=10, pages_per_round=4, queries_per_round=3, chars_per_round=30_000),
        entity_id=lambda e: str(e.get(id_col, "")),
        seed_queries=lambda e: [q for q in (_fill(t, e).strip() for t in seeds) if q],
        seed_urls=lambda e: [u for u in (_fill(t, e).strip() for t in seed_urls) if u.startswith("http")],
        reference=reference,
        finalize=finalize,
        evidence_flags=evidence,
        title=spec.get("title", spec.get("name", "")),
        job=spec.get("name", ""),
        row_label=spec.get("row_label", "row"),
        output_columns=output_columns,
        unordered=unordered,
    )


# ── jobs made on the Setup page ───────────────────────────────────────────────

def job_from_config(config, name: str = "custom") -> Dict:
    """A pipeline config (config/pipeline_config.py, or one parsed from a browser) -> job spec.
    Only its literal sections are used: dataset name/description, entity schema, rows, fields,
    search templates and ground truth."""
    from agents.setup.config import get_entity_schema
    schema = get_entity_schema(config)
    dataset = getattr(config, "DATASET_NAME", "") or name
    description = getattr(config, "DATASET_DESCRIPTION", "")
    instructions = (
        "You are a careful research assistant collecting structured data from official web pages.\n"
        f"Dataset: {dataset}. {description}\n"
        'Use only what the sources shown to you support. Write "Not available" for a field the sources do '
        "not state. Prefer the institution's own pages (faculty profiles, CVs, department pages)."
    )
    fields = [_field_dict(f) for f in getattr(config, "EXTRACTION_FIELDS", []) if isinstance(f, dict) and f.get("key")]
    rows = [dict(e) for e in getattr(config, "TARGET_ENTITIES", []) if isinstance(e, dict)]
    return {
        "name": name, "title": dataset.replace("_", " ").capitalize(), "summary": description, "kind": "research",
        "row_label": "row",
        "rows": {"id": schema.get("primary_field"), "column_names": schema.get("fields", [])},
        "rows_data": rows,
        "answer_key_data": dict(getattr(config, "GROUND_TRUTH", {}) or {}),
        "fields": fields,
        "instructions_text": instructions,
        "seed_queries": [str(t) for t in getattr(config, "SEARCH_QUERY_TEMPLATES", []) or []],
        "budget": {"max_rounds": 3, "max_pages": 10, "pages_per_round": 4, "queries_per_round": 3,
                   "chars_per_round": 30000, "max_output_tokens": 3000},
    }
