"""
Task: one run of the data agent, as data.

A Task is pure data: which entities to research, which fields to fill (with descriptions and,
for coded fields, the allowed values), the instructions the model works under, where the first
round starts (seed searches and URLs), the budget, and the answer key if there is one.
The loop in agents/harness/loop.py runs any Task the same way. Tasks are built from jobs
(agents/harness/jobs.py, jobs/<name>/).

Components:
  FieldSpec / Budget / Task   the data structures
  is_missing                  whether a value means "nothing found"
"""

from dataclasses import dataclass, field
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
    name: str                                  # the job's kind: "research", "audit", ... (benchmark key)
    instructions: str                          # system prompt (task part; the loop adds the round protocol)
    fields: List[FieldSpec]
    entities: List[Dict]
    budget: Budget
    entity_id: Callable[[Dict], str]
    seed_queries: Callable[[Dict], List[str]]
    seed_urls: Callable[[Dict], List[str]] = lambda e: []
    reference: Dict[str, Dict] = field(default_factory=dict)   # entity id -> {field key: known value}
    # Optional job checks (built-in jobs only): build the final row and run format / evidence checks.
    finalize: Optional[Callable] = None
    evidence_flags: Optional[Callable[[Dict, Dict[str, str]], List[str]]] = None
    title: str = ""
    job: str = ""                              # jobs/<job>/ it came from ("" for an ad-hoc job)
    row_label: str = "row"
    output_columns: List[str] = field(default_factory=list)   # columns of a finished row, in order
    unordered: List[List[str]] = field(default_factory=list)  # field groups scored in any order (job's score_unordered)
