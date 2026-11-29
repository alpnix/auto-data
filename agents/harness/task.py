"""
Task definitions for the shared data-agent harness.

A Task is pure data: which entities to research, which fields to fill (with descriptions and,
for coded fields, the allowed values), the instructions the model works under, where the first
round starts (seed searches and URLs), the budget, and the answer key if there is one.
The loop in agents/harness/loop.py runs any Task the same way, which is what makes models
comparable across the two very different jobs.

Components:
  FieldSpec / Budget / Task   the data structures
  research_task               from the research pipeline's config (any CSV the Setup page turned into a config)
  audit_task                  from the C2i college-audit workbook + coding instructions
"""

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]

# Values that mean "nothing found". Accepting one of these as final requires a second round.
MISSING_VALUES = {"", "not available", "unable to retrieve", "unknown", "n/a", "not located",
                  "none located", "not stated"}


def is_missing(value) -> bool:
    return value is None or str(value).strip().lower() in MISSING_VALUES


@dataclass
class FieldSpec:
    key: str
    label: str = ""
    description: str = ""
    allowed: Optional[List[str]] = None   # coded fields: the only values the model may use
    required: bool = True                 # counts toward the "all fields confident" stop rule


@dataclass
class Budget:
    max_rounds: int
    max_pages: int            # pages fetched per entity, across all rounds
    pages_per_round: int
    queries_per_round: int
    max_cost_usd: float = 0.50
    chars_per_page: int = 20_000
    chars_per_round: int = 40_000   # all page text sent in one round, shared between that round's pages
    max_output_tokens: int = 3000


@dataclass
class Task:
    name: str                                  # "research" or "audit"
    instructions: str                          # system prompt (task part; the loop adds the round protocol)
    fields: List[FieldSpec]
    entities: List[Dict]
    budget: Budget
    entity_id: Callable[[Dict], str]
    seed_queries: Callable[[Dict], List[str]]
    seed_urls: Callable[[Dict], List[str]] = lambda e: []
    reference: Dict[str, Dict] = field(default_factory=dict)   # entity id -> {field key: known value}
    # Audit only: build the final row and run the format / evidence checks on it.
    finalize: Optional[Callable] = None
    evidence_flags: Optional[Callable[[Dict, Dict[str, str]], List[str]]] = None


# ── research task (any CSV, via the pipeline config) ─────────────────────────

def _rows_from_csv(csv_path: Path, config, limit: int):
    """Entities + answer key straight from a CSV whose headers match the config's field labels
    (e.g. data/faculty/faculty_dataset_100.csv), so more rows can be scored than the config lists."""
    import csv
    schema_fields = getattr(config, "ENTITY_SCHEMA", {}).get("fields", ["name"])
    label_to_key = {f.get("label", f["key"]).lower(): f["key"] for f in getattr(config, "EXTRACTION_FIELDS", [])}
    entities, truth = [], {}
    for row in list(csv.DictReader(open(csv_path, encoding="utf-8")))[:limit]:
        by_lower = {h.lower(): v for h, v in row.items()}
        entity = {k: (by_lower.get(k) or "").strip() for k in schema_fields}
        if "institution" in entity:   # "164465 - Amherst College (MA)" -> "Amherst College"
            entity["institution"] = re.sub(r"^\d+\s*-\s*|\s*\([A-Z]{2}\)$", "", entity["institution"]).strip()
        entities.append(entity)
        truth[entity[schema_fields[0]]] = {key: by_lower[label].strip() for label, key in label_to_key.items()
                                           if (by_lower.get(label) or "").strip()}
    return entities, truth


def research_task(config=None, limit: int = 3, csv_path: Optional[Path] = None) -> Task:
    from agents.research.config import get_entity_primary_value, load_config

    config = config or load_config()
    if config is None:
        raise ValueError("config/pipeline_config.py is missing or invalid; run Setup first")
    if csv_path:
        entities, reference = _rows_from_csv(Path(csv_path), config, limit)
    else:
        entities = list(getattr(config, "TARGET_ENTITIES", []))[:limit]
        reference = dict(getattr(config, "GROUND_TRUTH", {}) or {})
    fields = [FieldSpec(f["key"], f.get("label", f["key"]),
                        f.get("description", "") + (f" (e.g. {f['example']})" if f.get("example") else ""))
              for f in getattr(config, "EXTRACTION_FIELDS", [])]
    templates = getattr(config, "SEARCH_QUERY_TEMPLATES", []) or []

    def seed_queries(entity):
        out = []
        for t in templates:
            for k, v in entity.items():
                t = t.replace("{{%s}}" % k, str(v)).replace("{%s}" % k, str(v))
            out.append(t)
        return out

    instructions = (
        "You are a careful research assistant collecting structured data from official web pages.\n"
        f"Dataset: {getattr(config, 'DATASET_NAME', '')}. {getattr(config, 'DATASET_DESCRIPTION', '')}\n"
        'Use only what the sources shown to you support. Write "Not available" for a field the sources do '
        "not state. Prefer the institution's own pages (faculty profiles, CVs, department pages)."
    )
    return Task(
        name="research",
        instructions=instructions,
        fields=fields,
        entities=entities,
        budget=Budget(max_rounds=3, max_pages=10, pages_per_round=4, queries_per_round=3,
                      chars_per_round=30_000, max_output_tokens=3000),
        entity_id=lambda e: get_entity_primary_value(e, config),
        seed_queries=seed_queries,
        reference=reference,
    )


# ── audit task (C2i selective-college-access workbook) ───────────────────────

AUDIT_DIR = ROOT / "data" / "college_audit"
PREFILLED = ("institution_id", "institution_name", "state")
# Filled in by code, not the model (identity, run metadata, fetch log).
AUDIT_META = PREFILLED + ("coder", "audit_date", "pages_consulted")
NOT_REQUIRED = AUDIT_META + ("admissions_url", "notes")


def _audit_field_descriptions(instructions: str) -> Dict[str, str]:
    """`field key` -> format text, from the Section 7 table of the coding instructions."""
    out = {}
    for m in re.finditer(r"^\|\s*[A-Z]{1,2}\s*\|\s*`(\w+)`\s*\|\s*(.+?)\s*\|\s*$", instructions, flags=re.M):
        out[m.group(1)] = m.group(2).replace("`", "")
    return out


def audit_task(ids: Optional[List[str]] = None, limit: Optional[int] = None,
               workbook: Path = AUDIT_DIR / "workbook.xlsx",
               instructions_path: Path = AUDIT_DIR / "instructions.md") -> Task:
    from agents.audit.validate import evidence_flags, format_errors
    from agents.audit.workbook import field_keys, load_allowed, load_colleges

    instructions = instructions_path.read_text()
    keys, allowed = field_keys(workbook), load_allowed(workbook)
    descriptions = _audit_field_descriptions(instructions)
    colleges = load_colleges(workbook)
    if ids:
        colleges = [c for c in colleges if c["institution_id"] in set(ids)]
    if limit:
        colleges = colleges[:limit]

    # racial_language_context may hold several allowed values, "; "-separated (its description says so).
    fields = [FieldSpec(k, k, descriptions.get(k, ""), allowed=allowed.get(k), required=k not in NOT_REQUIRED)
              for k in keys if k not in AUDIT_META]

    def seed_queries(c):
        n = c["institution_name"]
        return [f"{n} financial aid no-loan tuition promise income",
                f"{n} admissions need-blind",
                f"{n} admissions first-generation low-income rural outreach",
                f"{n} admissions fly-in diversity visit program"]

    def finalize(college: Dict, answers: Dict, pages: Dict[str, str], consulted: List[str], model: str):
        """Same post-processing as agents/audit/coder.py: strings only, identity restored, metadata
        from the run, then format + evidence checks; any problem turns Complete into Needs review."""
        row = {k: " ".join(str(answers.get(k, "")).split()) for k in keys}
        row.update({k: college[k] for k in PREFILLED})
        row["admissions_url"] = row.get("admissions_url") or college.get("admissions_url", "")
        row["coder"], row["audit_date"] = f"LLM: {model} (bench harness)", date.today().isoformat()
        row["pages_consulted"] = "; ".join(consulted) or "N/A"
        if not row.get("notes"):
            row["notes"] = "N/A"
        errors = format_errors(row, keys, allowed)
        flags = evidence_flags(row, pages)
        if (errors or flags) and row.get("coding_status") == "Complete":
            row["coding_status"] = "Needs review"
        if errors or flags:
            notes = "" if row["notes"] in ("", "N/A") else row["notes"] + " "
            row["notes"] = notes + " ".join(flags + [f"[QA] Format: {e}" for e in errors])
        return row, {"format_errors": errors, "qa_flags": flags}

    return Task(
        name="audit",
        instructions=instructions,
        fields=fields,
        entities=colleges,
        budget=Budget(max_rounds=5, max_pages=25, pages_per_round=6, queries_per_round=4,
                      chars_per_round=60_000, max_output_tokens=5000),
        entity_id=lambda c: c["institution_id"],
        seed_queries=seed_queries,
        seed_urls=lambda c: [c["admissions_url"]] if c.get("admissions_url") else [],
        finalize=finalize,
        evidence_flags=evidence_flags,
    )
