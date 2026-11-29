"""
Jobs: what the data agent is asked to do, as data.

The agent (agents/harness/loop.py) is always the same. A job tells it which rows to research,
which fields to fill, the instructions it works under, where each row's research starts, the
budget, and (optionally) an answer key and extra checks. Built-in jobs live in jobs/<name>/:

  job.json        title, summary, kind, order, rows, fields, seed searches/URLs, budget, answer key, checks
  instructions*   the Markdown files listed in job.json, joined in order (the system prompt)
  context/*.md    optional reference material appended to the instructions (README.md is skipped);
                  drop files in here to make the agent better at this job without touching code
  fields.json     optional: the fields (and output columns) when they are too many for job.json

A run can override a job's rows and fields (the web app's Run page does): rows replace the
default rows, and fields replace the default fields (any default key keeps its description and
allowed values, new keys are added). A job can also come from a Setup-page config (job_from_config)
or from a browser (job_from_spec with trusted=False): those are pure data, never file paths or code.

Components:
  list_jobs        [{name, title, summary, kind, row_label, ...}] for every jobs/<name>/job.json
  load_job         built-in job -> Task, with optional rows / fields / ids / limit overrides
  job_from_spec    a job spec dict -> Task (the common path)
  job_from_config  a pipeline config (Setup page) -> job spec dict
  default_fields / default_rows   a job's defaults, for forms
"""

import csv
import json
import re
from pathlib import Path
from typing import Callable, Dict, List, Optional

from agents.harness.task import ROOT, Budget, FieldSpec, Task

JOBS_DIR = ROOT / "jobs"
JOB_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")


# ── checks a built-in job may name (code is never taken from a job file or a request) ──

def _college_audit_checks(spec: Dict, fields: List[FieldSpec]):
    from agents.audit.validate import evidence_flags, make_finalize
    chosen = [f.key for f in fields]
    meta = [c for c in spec.get("output_columns", []) if c not in spec["_model_fields"]]
    # Output columns: the codebook's order for its own keys, then any field the run added.
    # "notes" always stays: the checks write their flags there.
    columns = [c for c in spec.get("output_columns", []) if c in meta or c in chosen or c == "notes"]
    columns += [k for k in chosen if k not in columns]
    allowed = {f.key: f.allowed for f in fields if f.allowed}
    return make_finalize(columns, allowed), evidence_flags, columns


CHECKS: Dict[str, Callable] = {"college_audit": _college_audit_checks}


# ── reading built-in jobs ─────────────────────────────────────────────────────

def _job_dir(name: str) -> Path:
    if not JOB_NAME.match(name or "") or not (JOBS_DIR / name / "job.json").is_file():
        raise ValueError(f"Unknown job: {name!r}")
    return JOBS_DIR / name


def _read_spec(name: str) -> Dict:
    """job.json with its file references resolved (instructions text, fields, rows, answer key)."""
    base = _job_dir(name)
    spec = json.loads((base / "job.json").read_text())
    spec["name"] = name
    parts = [(base / p).read_text().rstrip() for p in spec.get("instructions", [])]
    context = sorted(p for p in (base / "context").glob("*.md") if p.name.lower() != "readme.md") \
        if (base / "context").is_dir() else []
    parts += [f"## Reference: {p.stem}\n\n{p.read_text().rstrip()}" for p in context]
    spec["instructions_text"] = "\n\n".join(parts)
    spec["context_files"] = [p.name for p in context]
    if isinstance(spec.get("fields"), str):
        fields_file = json.loads((base / spec["fields"]).read_text())
        spec["fields"], spec["output_columns"] = fields_file["fields"], fields_file.get("output_columns", [])
    rows_spec = spec.get("rows") or {}
    if rows_spec.get("file"):
        spec["rows_data"], spec["answer_key_data"] = _read_rows(base / rows_spec["file"], rows_spec,
                                                                spec.get("answer_key"))
    return spec


def _read_rows(path: Path, rows_spec: Dict, answer_key: Optional[Dict]):
    """CSV -> (rows, {row id: {field key: known value}}). `columns` maps row keys to CSV headers
    (default: every header), `clean` strips a regex from a column, `answer_key.columns` maps field
    keys to CSV headers holding the known values (headers match case-insensitively)."""
    columns = rows_spec.get("columns")
    clean = rows_spec.get("clean", {})
    key_cols = (answer_key or {}).get("columns", {})
    rows, truth = [], {}
    with open(path, encoding="utf-8") as f:
        for raw in csv.DictReader(f):
            by_lower = {h.lower(): (v or "") for h, v in raw.items() if h}
            if columns:
                row = {k: by_lower.get(h.lower(), "").strip() for k, h in columns.items()}
            else:
                row = {h: (v or "").strip() for h, v in raw.items() if h}
            for k, pattern in clean.items():
                if k in row:
                    row[k] = re.sub(pattern, "", row[k]).strip()
            rows.append(row)
            known = {k: by_lower[h.lower()].strip() for k, h in key_cols.items() if by_lower.get(h.lower(), "").strip()}
            if known:
                truth[row[rows_spec.get("id") or next(iter(row))]] = known
    return rows, truth


def list_jobs() -> List[Dict]:
    out = []
    paths = sorted(JOBS_DIR.glob("*/job.json"))
    order = {p: json.loads(p.read_text()).get("order", 99) for p in paths}
    for path in sorted(paths, key=lambda p: (order[p], p.parent.name)):
        spec = _read_spec(path.parent.name)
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
        finalize, evidence, output_columns = CHECKS[spec["checks"]](spec, field_specs)

    # Answer key for the rows in this run, limited to the fields in this run.
    in_run = {str(r.get(id_col, "")) for r in entities}
    known_keys = {f.key for f in field_specs}
    reference = {rid: {k: v for k, v in vals.items() if k in known_keys}
                 for rid, vals in (spec.get("answer_key_data") or {}).items() if rid in in_run}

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
    )


# ── jobs made on the Setup page ───────────────────────────────────────────────

def job_from_config(config, name: str = "custom") -> Dict:
    """A pipeline config (config/pipeline_config.py, or one parsed from a browser) -> job spec.
    Only its literal sections are used: dataset name/description, entity schema, rows, fields,
    search templates and ground truth."""
    from agents.research.config import get_entity_schema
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
        "row_label": schema.get("primary_field", "row"),
        "rows": {"id": schema.get("primary_field"), "column_names": schema.get("fields", [])},
        "rows_data": rows,
        "answer_key_data": dict(getattr(config, "GROUND_TRUTH", {}) or {}),
        "fields": fields,
        "instructions_text": instructions,
        "seed_queries": [str(t) for t in getattr(config, "SEARCH_QUERY_TEMPLATES", []) or []],
        "budget": {"max_rounds": 3, "max_pages": 10, "pages_per_round": 4, "queries_per_round": 3,
                   "chars_per_round": 30000, "max_output_tokens": 3000},
    }
