"""
The college audit's checks, named by jobs/college-audit/job.json ("checks": "college_audit").

A job file can only name checks; the code lives here and is registered by name in
agents/harness/jobs.py (CHECKS). Jobs from a request can never attach checks.

  college_audit_checks  (job spec, run fields) -> (finalize, evidence_flags, output columns)
"""

from typing import Dict, List

from agents.audit.validate import evidence_flags, make_finalize


def college_audit_checks(spec: Dict, fields: List):
    chosen = [f.key for f in fields]
    meta = [c for c in spec.get("output_columns", []) if c not in spec["_model_fields"]]
    # Output columns: the codebook's order for its own keys, then any field the run added.
    # "notes" always stays: the checks write their flags there.
    columns = [c for c in spec.get("output_columns", []) if c in meta or c in chosen or c == "notes"]
    columns += [k for k in chosen if k not in columns]
    allowed = {f.key: f.allowed for f in fields if f.allowed}
    return make_finalize(columns, allowed), evidence_flags, columns
