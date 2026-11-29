"""
Setup agent: turns a CSV + plain-English instructions into a job for the data agent ("your own
job" on the web app's Try page), written as a pipeline config module.

It writes no files: the config text is returned to the caller, who keeps it (the browser does)
and sends it with each run, where it is parsed as data (agents/setup/config.py) and turned into
a job (agents/harness/jobs.py job_from_config).

Components (in the order process() runs them):
  parse_csv_dataset   split CSV columns into entity-identifying fields vs. fields to extract,
                      and lift any filled-in target columns into ground truth
  parse_instructions  LLM summarises the instruction text into goal / hints / field guidance
  generate_config     LLM drafts the config module; the fixed parts are then injected by code
  _finalize_config    deterministic post-processing: entities, schema, fields, ground truth, braces
  verify_config       independent LLM review of the final config (results go to the log)
"""

import csv
import json
import re
from dataclasses import dataclass
from typing import Dict, List, Optional

from agents.setup.config import CONFIG_PATH, STANDARD_PROMPT_FUNCTION
from core.llm import DEFAULT_MODEL, HOSTED, MODEL_CONFIGS, build_llm_client, chat_json, chat_text

CONFIG_FILENAME = CONFIG_PATH.name

# Column names containing one of these are treated as identifying the entity
# (what we search for) rather than as a value to extract.
# Header words that mark a column as identifying the row (matched as whole words: "program_name" has "name").
ENTITY_HINTS = {"name", "institution", "university", "college", "school", "organization", "company",
                "state", "country", "city", "id"}


def _identity_columns(headers: List[str], rows: List[Dict]) -> List[str]:
    """Columns that identify a row (the rest are fields to collect): the leading columns that are
    filled in on every row and look like identifiers (or are the very first column), e.g.
    Institution, Name | PhD ... or college, state | esports_program ... ; falls back to any
    identifier-like headers, then to the first column."""
    def hinted(h):
        return bool(ENTITY_HINTS & set(re.findall(r"[a-z]+", h.lower())))
    def filled(h):
        return all((r.get(h) or "").strip() for r in rows) if rows else True
    leading = []
    for i, h in enumerate(headers):
        if filled(h) and (hinted(h) or i == 0) and len(leading) < 5:
            leading.append(h)
        else:
            break
    return leading or [h for h in headers if hinted(h)][:5] or headers[:1]


@dataclass
class DatasetSchema:
    entity_type: str            # "person", "institution", "company", ... (only used in prompts)
    entity_fields: List[str]    # original CSV headers that identify an entity
    target_fields: List[Dict]   # [{key, label}] columns the pipeline should fill in
    entities: List[Dict]        # one dict per selected row, keyed by snake_case entity field
    ground_truth: Dict          # {primary value: {field key: known value}} for evaluation


@dataclass
class Instructions:
    goal: str
    hints: List[str]
    field_descriptions: Dict[str, str]


def snake_case(text: str) -> str:
    return re.sub(r"\s+", "_", re.sub(r"[^\w\s]", "", text).strip()).lower()


class AgenticSetup:
    def __init__(self, model: str = None, keys: Optional[Dict] = None):
        self.model_id = model or DEFAULT_MODEL
        self.logs: List[str] = []
        try:
            self.client = build_llm_client(self.model_id, keys)
        except ValueError as e:
            self.client = None
            print(f"[WARN] {e} — setup agent will fall back to rule-based parsing")

    def log(self, message: str, level: str = "INFO"):
        entry = f"[{level}] {message}"
        self.logs.append(entry)
        print(entry)

    # ── 1. inputs ────────────────────────────────────────────────────────────

    def parse_csv_dataset(self, csv_text: str, start_row: int = 0, end_row: int = None) -> DatasetSchema:
        rows = list(csv.DictReader(csv_text.strip().splitlines()))
        headers = list(rows[0].keys()) if rows else []
        rows = rows[start_row:end_row]

        entity_fields = _identity_columns(headers, rows)
        # The primary identifier should be the name column when there is one.
        entity_fields.sort(key=lambda h: "name" not in re.findall(r"[a-z]+", h.lower()))
        target_fields = [{"key": snake_case(h), "label": h} for h in headers if h not in entity_fields]

        first = entity_fields[0].lower() if entity_fields else ""
        entity_type = ("person" if first == "name" else "institution" if any(w in first for w in ("institution", "university", "college", "school"))
                       else "company" if "company" in first else "entity")

        entities, ground_truth = [], {}
        for row in rows:
            entities.append({snake_case(f): row.get(f, "") for f in entity_fields})
            key = row.get(entity_fields[0], "") if entity_fields else ""
            truth = {t["key"]: row[t["label"]] for t in target_fields if row.get(t["label"])}
            if key and truth:
                ground_truth[key] = truth

        self.log(f"CSV: {len(headers)} columns, using {len(rows)} rows "
                 f"(entity fields {entity_fields}, {len(target_fields)} target fields)")
        return DatasetSchema(entity_type, entity_fields, target_fields, entities, ground_truth)

    def parse_instructions(self, text: str) -> Instructions:
        fallback = Instructions(
            goal=text[:200].strip(),
            hints=[l.strip().lstrip("-•*").strip() for l in text.splitlines() if l.strip().startswith(("-", "•", "*"))][:10],
            field_descriptions={},
        )
        if not self.client:
            return fallback
        self.log("Parsing instructions with LLM...")
        prompt = (f"Analyze these research instructions.\n\n{text[:3000]}\n\n"
                  'Return JSON: {"goal": "...", "hints": ["..."], "field_descriptions": {"field": "guidance"}}')
        try:
            data = chat_json(self.client, self.model_id, "Return ONLY a raw JSON object.", prompt, 800)
        except Exception as e:
            self.log(f"Instruction parsing failed: {e} — using rule-based fallback", "WARN")
            return fallback
        if not data:
            return fallback
        return Instructions(data.get("goal", ""), data.get("hints", []), data.get("field_descriptions", {}))

    # ── 2. generation ────────────────────────────────────────────────────────

    def generate_config(self, schema: DatasetSchema, instr: Instructions, extra: str = "") -> Optional[str]:
        """Ask the LLM for the creative parts (descriptions, templates, prompt); inject the rest."""
        if not self.client:
            self.log("No LLM client — cannot generate config", "ERROR")
            return None
        keys = [snake_case(f) for f in schema.entity_fields]
        placeholders = ", ".join("{{%s}}" % k for k in keys)
        prompt = f"""Generate a Python configuration file for a research data pipeline.

DATASET
- Entity type: {schema.entity_type}
- Entity fields: {keys}
- Fields to extract: {[t['key'] for t in schema.target_fields]}
- Sample entities (3 of {len(schema.entities)}): {json.dumps(schema.entities[:3])}

RESEARCH GOAL: {instr.goal[:300]}
HINTS: {json.dumps(instr.hints[:5])}
FIELD GUIDANCE: {json.dumps(dict(list(instr.field_descriptions.items())[:8]))}
{f"EXTRA: {extra[:300]}" if extra else ""}

The file must define, in this order:
1. DATASET_NAME, DATASET_DESCRIPTION (strings)
2. ENTITY_SCHEMA = {{"primary_field": "{keys[0] if keys else 'name'}", "fields": {keys}}}
3. TARGET_ENTITIES = []  (left empty; filled in automatically)
4. EXTRACTION_FIELDS: list of {{"key", "label", "description", "example"}} using EXACTLY the field keys above
5. SEARCH_QUERY_TEMPLATES: 4-6 strings using double-brace placeholders: {placeholders}
6. def get_extraction_prompt(entity: dict, context: str) -> str — per-field guidance, asks for a JSON
   object whose keys are exactly the EXTRACTION_FIELDS keys, "Not available" when absent
7. GROUND_TRUTH = {{}}  (filled in automatically)

Return ONLY valid Python code."""
        self.log(f"Generating config with {MODEL_CONFIGS[self.model_id]['label']}...")
        try:
            code = chat_text(self.client, self.model_id,
                             "You are a Python developer. Return ONLY raw Python code, no fences, no prose.",
                             prompt, 3000)
        except Exception as e:
            self.log(f"Config generation failed: {e}", "ERROR")
            return None
        if not code.strip():
            self.log("LLM returned an empty config", "ERROR")
            return None
        return self._finalize_config(code, schema)

    def _finalize_config(self, code: str, schema: DatasetSchema) -> str:
        """Overwrite the data-bearing sections with values derived from the CSV itself."""
        keys = list(schema.entities[0].keys()) if schema.entities else []
        primary = next((k for k in keys if "name" in k.lower()), keys[0] if keys else "name")

        def set_section(name: str, body_pattern: str, value) -> None:
            """Replace `NAME = <literal>` with our value, or append it if the LLM left it out."""
            nonlocal code
            replacement = f"{name} = {json.dumps(value, indent=4)}"
            pattern = rf"{name}\s*=\s*(?:{body_pattern})"
            if re.search(pattern, code):
                code = re.sub(pattern, lambda _: replacement, code, count=1)
            else:
                code += f"\n\n{replacement}\n"
                self.log(f"{name} was missing from the generated config; appended it", "WARN")

        set_section("ENTITY_SCHEMA", r"\{[^}]*\}", {"primary_field": primary, "fields": keys})
        set_section("TARGET_ENTITIES", r"\[\s*\]|\[[\s\S]*?\n\]", schema.entities)
        if "EXTRACTION_FIELDS" not in code:
            set_section("EXTRACTION_FIELDS", r"(?!)", [
                {"key": t["key"], "label": t["label"], "description": t["label"], "example": ""}
                for t in schema.target_fields
            ])
        if schema.ground_truth:
            set_section("GROUND_TRUTH", r"\{\s*\}|\{[\s\S]*?\n\}", schema.ground_truth)

        # Normalise {field} -> {{field}} inside the templates list so substitution always works.
        code = re.sub(r"SEARCH_QUERY_TEMPLATES\s*=\s*\[[\s\S]*?\]",
                      lambda m: re.sub(r"(?<!\{)\{([a-zA-Z_]\w*)\}(?!\})", r"{{\1}}", m.group(0)), code, count=1)
        code = self._ensure_prompt_function(code, schema)
        self.log(f"Injected {len(schema.entities)} entities and {len(schema.ground_truth)} ground-truth rows")
        return code

    def _ensure_prompt_function(self, code: str, schema: DatasetSchema) -> str:
        """
        Smaller models often return a dict, forget the context, or drop field keys from
        get_extraction_prompt. Exercise it once; if the result is not a prompt string that
        includes the context and every field key, replace it with a deterministic version
        that is built from EXTRACTION_FIELDS at run time.
        """
        if HOSTED:
            # Never execute generated code on the shared public server: the instructions that
            # steer the LLM come from a visitor. Hosted runs use the standard prompt anyway.
            return self._with_standard_prompt(code)
        keys = [t["key"] for t in schema.target_fields]
        try:
            ns: Dict = {}
            exec(compile(code, CONFIG_FILENAME, "exec"), ns)
            sample = schema.entities[0] if schema.entities else {}
            out = ns["get_extraction_prompt"](sample, "__CONTEXT__")
            ok = isinstance(out, str) and "__CONTEXT__" in out and all(f'"{k}"' in out for k in keys)
        except Exception as e:
            ok, out = False, e
        if ok:
            return code
        self.log("Generated get_extraction_prompt was unusable; replaced with the standard template", "WARN")
        return self._with_standard_prompt(code)

    @staticmethod
    def _with_standard_prompt(code: str) -> str:
        """Drop the generated get_extraction_prompt and append the standard one."""
        code = re.sub(r"\ndef get_extraction_prompt\([\s\S]*?(?=\n(?:[A-Z_]+\s*=|def |$))", "\n", code, count=1)
        return code.rstrip() + "\n\n" + STANDARD_PROMPT_FUNCTION

    # ── 3. review & save ─────────────────────────────────────────────────────

    def verify_config(self, code: str, schema: DatasetSchema) -> Dict:
        """Second LLM opinion on the generated file; findings are logged for the user."""
        if not self.client:
            return {"valid": True, "issues": []}
        prompt = f"""Review this pipeline configuration for bugs.

```python
{code[:6000]}
```

Expected: entity fields {schema.entity_fields}; extraction keys {[t['key'] for t in schema.target_fields]};
{len(schema.entities)} entities. Check that EXTRACTION_FIELDS keys match the JSON keys requested in
get_extraction_prompt, that templates use {{{{double_braces}}}}, and that the file is valid Python.

Return JSON: {{"valid": true/false, "issues": ["..."]}}"""
        try:
            result = chat_json(self.client, self.model_id, "You are a strict code reviewer. Return only JSON.", prompt, 800)
        except Exception as e:
            self.log(f"Verification skipped: {e}", "WARN")
            return {"valid": True, "issues": []}
        result = result or {"valid": True, "issues": []}
        for issue in result.get("issues", []):
            self.log(f"Review: {issue}", "WARN")
        return result

    # ── workflow ─────────────────────────────────────────────────────────────

    def process(self, dataset_csv: str, instructions_text: str, extra: str = "",
                start_row: int = 0, end_row: int = None) -> Dict:
        """Parse -> generate -> verify. Returns {success, config, logs}; the caller decides when to save."""
        self.logs = []
        self.log(f"Starting setup with model {self.model_id}")
        try:
            schema = self.parse_csv_dataset(dataset_csv, start_row, end_row)
            instr = self.parse_instructions(instructions_text)
            code = self.generate_config(schema, instr, extra)
            if not code:
                return {"success": False, "error": "Config generation failed", "logs": self.logs}
            self.verify_config(code, schema)
            self.log("Setup complete")
            return {"success": True, "config": code, "logs": self.logs}
        except Exception as e:
            self.log(f"Setup failed: {e}", "ERROR")
            return {"success": False, "error": str(e), "logs": self.logs}
