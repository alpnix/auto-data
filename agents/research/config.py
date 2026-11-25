"""
Read access to the generated config/pipeline_config.py.

The config file is rewritten by the setup agent while the server is running, so
every reader calls load_config() to get a freshly reloaded module instead of
caching it at import time.

Components:
  load_config               reload and return the pipeline_config module (None if missing/broken)
  get_entity_schema         {"primary_field": ..., "fields": [...]} with inference fallback
  get_entity_primary_value  the value that identifies one entity (e.g. the person's name)
  get_entity_display        human-readable "field1 - field2" label for logs and reports
"""

import importlib.util
from pathlib import Path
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
