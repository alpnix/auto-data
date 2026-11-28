"""
Read access to the generated config/pipeline_config.py.

The config file is rewritten by the setup agent while the server is running, so
every reader calls load_config() to get a freshly reloaded module instead of
caching it at import time.

A config can also arrive as text with a request (the hosted site keeps each visitor's
config in their browser). That text is never executed: parse_config_source() reads only
the literal assignments and pairs them with the standard extraction prompt.

Components:
  load_config               reload and return the pipeline_config module (None if missing/broken)
  parse_config_source       config text -> namespace of its literal values (no code is run)
  STANDARD_PROMPT_FUNCTION  source of the default get_extraction_prompt (reads EXTRACTION_FIELDS)
  get_entity_schema         {"primary_field": ..., "fields": [...]} with inference fallback
  get_entity_primary_value  the value that identifies one entity (e.g. the person's name)
  get_entity_display        human-readable "field1 - field2" label for logs and reports
"""

import ast
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Dict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = PROJECT_ROOT / "config" / "pipeline_config.py"


def load_config():
    """Execute config/pipeline_config.py fresh and return it as a module (None if missing/broken)."""
    try:
        spec = importlib.util.spec_from_file_location("pipeline_config", CONFIG_PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception:
        return None


# Default get_extraction_prompt. The setup agent appends this source verbatim when the LLM's
# version fails validation; parse_config_source() uses it for every submitted config.
STANDARD_PROMPT_FUNCTION = '''
def get_extraction_prompt(entity: dict, context: str) -> str:
    identity = " | ".join(f"{k}: {v}" for k, v in entity.items())
    field_lines = "\\n".join(
        f"- {f['key']}: {f.get('description', f.get('label', f['key']))}"
        + (f" (e.g. {f['example']})" if f.get("example") else "")
        for f in EXTRACTION_FIELDS
    )
    json_keys = ",\\n".join(f'  "{f["key"]}": ""' for f in EXTRACTION_FIELDS)
    return f"""Extract information about the entity below from the provided sources.

ENTITY: {identity}

SOURCES:
{context}

FIELDS:
{field_lines}

Rules: use only what the sources support; write "Not available" for anything you cannot find.
Return ONLY a JSON object with exactly these keys:
{{
{json_keys}
}}"""
'''

# Sections parse_config_source() reads (everything else in the text is ignored).
CONFIG_SECTIONS = ("DATASET_NAME", "DATASET_DESCRIPTION", "ENTITY_SCHEMA", "TARGET_ENTITIES",
                   "EXTRACTION_FIELDS", "SEARCH_QUERY_TEMPLATES", "GROUND_TRUTH")


def parse_config_source(code: str) -> SimpleNamespace:
    """
    Config text -> namespace with its literal sections, without executing anything.
    Values must be literals (Python or JSON style: the setup agent writes json.dumps output,
    which may contain true/false/null). Non-literal sections are skipped, so the pipeline's
    defaults apply. get_extraction_prompt is always the standard one, built from the
    parsed EXTRACTION_FIELDS. Raises ValueError if the text is not valid Python.
    """
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        raise ValueError(f"Invalid config syntax: {e}") from e
    values = {}
    for node in tree.body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id in CONFIG_SECTIONS):
            continue
        try:
            values[node.targets[0].id] = ast.literal_eval(node.value)
        except Exception:  # not a Python literal: maybe JSON (true/false/null), else skip it
            try:
                values[node.targets[0].id] = json.loads(ast.get_source_segment(code, node.value) or "")
            except Exception:
                pass
    # The prompt function's source is the trusted constant above, never the submitted text.
    namespace = {"EXTRACTION_FIELDS": values.get("EXTRACTION_FIELDS") or []}
    exec(STANDARD_PROMPT_FUNCTION, namespace)
    return SimpleNamespace(**values, get_extraction_prompt=namespace["get_extraction_prompt"])


def get_entity_schema(config=None) -> Dict:
    """Explicit ENTITY_SCHEMA if present, otherwise inferred from the first entity's keys."""
    config = config or load_config()
    schema = getattr(config, "ENTITY_SCHEMA", None)
    if schema:
        return schema
    entities = getattr(config, "TARGET_ENTITIES", [])
    if entities:
        keys = list(entities[0].keys())
        primary = next((k for k in keys if "name" in k.lower()), keys[0])
        return {"primary_field": primary, "fields": keys}
    return {"primary_field": "name", "fields": ["name"]}


def get_entity_primary_value(entity: Dict, config=None) -> str:
    return str(entity.get(get_entity_schema(config)["primary_field"], entity))


def get_entity_display(entity: Dict, config=None) -> str:
    parts = [str(entity[f]) for f in get_entity_schema(config)["fields"] if entity.get(f)]
    return " - ".join(parts) or str(entity)
