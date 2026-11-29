"""
Checks on one coded row, in the two kinds the workbook's Read Me asks for.

  format_errors    rule violations the model can fix by rewriting its JSON (missing keys,
                   blanks, values outside the drop-down lists, bad thresholds/dates,
                   Unclear without Needs review). The coder sends these back for one repair.
  evidence_flags   problems with the evidence itself: quotes not found verbatim on any page
                   the agent fetched, or URLs it never fetched. These are not re-asked; the
                   row is marked Needs review and each flag is added to notes as "[QA] ...".
  make_finalize    the college-audit job's post-processing: final workbook row + both checks.

Every check only looks at the columns present in the row, so a run that collects a subset of
the codebook (or adds its own fields) is checked on what it actually collected.
"""

import re
import unicodedata
from datetime import date
from typing import Callable, Dict, List

ENUM_SINGLE = ("coding_status", "racial_language", "outreach_first_gen", "outreach_low_income",
               "outreach_rural", "outreach_race_ethnicity", "high_touch", "affordability_promise",
               "promise_scope", "no_loan", "need_blind")
OUTREACH = {"FG": "outreach_first_gen", "LI": "outreach_low_income",
            "RU": "outreach_rural", "RE": "outreach_race_ethnicity"}
URL_FIELDS = ("admissions_url", "racial_language_url", "program_url", "affordability_url", "need_blind_url")
NOT_A_URL = {"", "n/a"}


# ── format ───────────────────────────────────────────────────────────────────

def format_errors(row: Dict, keys: List[str], allowed: Dict[str, List[str]]) -> List[str]:
    errors = [f"Missing key: {k}" for k in keys if k not in row]
    errors += [f"{k} is blank (use N/A if it does not apply)" for k in keys
               if k in row and not str(row[k]).strip()]

    for key in ENUM_SINGLE:
        if key in row and key in allowed and row[key] not in allowed[key]:
            errors.append(f"{key} = {row[key]!r} is not one of {allowed[key]}")

    if "racial_language_context" in row and "racial_language_context" in allowed:
        for part in _split(row["racial_language_context"]):
            if part not in allowed["racial_language_context"]:
                errors.append(f"racial_language_context part {part!r} is not one of {allowed['racial_language_context']}")

    for key in ("tuition_threshold_usd", "full_cost_threshold_usd"):
        value = str(row.get(key, ""))
        if value and not (value.isdigit() or value in ("No threshold", "N/A")):
            errors.append(f"{key} = {value!r} must be a whole number with no $ or commas, 'No threshold', or 'N/A'")

    if row.get("audit_date") and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(row["audit_date"])):
        errors.append("audit_date must be YYYY-MM-DD")

    unclear = [k for k in ENUM_SINGLE if row.get(k) == "Unclear"]
    if unclear and row.get("coding_status") == "Complete":
        errors.append(f"coding_status cannot be Complete when {', '.join(unclear)} is Unclear (use Needs review)")

    if row.get("racial_language") != "Named group(s)" and row.get("named_groups") not in (None, "N/A"):
        errors.append("named_groups must be N/A unless racial_language is Named group(s)")

    for prefix, key in OUTREACH.items():
        if "outreach_url" not in row:
            break
        coded_yes = row.get(key) in ("Yes", "Unclear")
        in_urls = f"{prefix}:" in str(row.get("outreach_url", ""))
        if coded_yes and not in_urls:
            errors.append(f"outreach_url needs a '{prefix}: <url>' entry because {key} = {row.get(key)}")
    return errors


# ── final row ────────────────────────────────────────────────────────────────

IDENTITY = ("institution_id", "institution_name", "state")
RUN_META = ("coder", "audit_date", "pages_consulted")


def make_finalize(output_columns: List[str], allowed: Dict[str, List[str]]) -> Callable:
    """finalize(college, answers, pages, consulted, model) -> (row, checks) for the given columns:
    strings only, identity restored, run metadata filled in, then the format and evidence checks;
    any problem turns Complete into Needs review and is written into notes."""
    def finalize(college: Dict, answers: Dict, pages: Dict[str, str], consulted: List[str], model: str):
        row = {k: " ".join(str(answers.get(k, "")).split()) for k in output_columns}
        row.update({k: college.get(k, "") for k in IDENTITY if k in row})
        if "admissions_url" in row:
            row["admissions_url"] = row["admissions_url"] or college.get("admissions_url", "")
        if "coder" in row:
            row["coder"] = f"LLM: {model} (data agent)"
        if "audit_date" in row:
            row["audit_date"] = date.today().isoformat()
        if "pages_consulted" in row:
            row["pages_consulted"] = "; ".join(consulted) or "N/A"
        if "notes" in row and not row["notes"]:
            row["notes"] = "N/A"
        errors = format_errors(row, output_columns, allowed)
        flags = evidence_flags(row, pages)
        if (errors or flags) and row.get("coding_status") == "Complete":
            row["coding_status"] = "Needs review"
        if (errors or flags) and "notes" in row:
            notes = "" if row["notes"] in ("", "N/A") else row["notes"] + " "
            row["notes"] = notes + " ".join(flags + [f"[QA] Format: {e}" for e in errors])
        return row, {"format_errors": errors, "qa_flags": flags}
    return finalize


# ── evidence ─────────────────────────────────────────────────────────────────

def evidence_flags(row: Dict, pages: Dict[str, str]) -> List[str]:
    """pages = {fetched url: page text}. Returns '[QA] ...' strings (empty when all checks pass)."""
    corpus = [_norm_text(t) for t in pages.values() if t]
    fetched = {_norm_url(u) for u in pages}
    flags = []

    quotes = [("racial_language_quote", row.get("racial_language_quote")),
              ("affordability_quote", row.get("affordability_quote"))]
    quotes += [(f"outreach_quote {p}", q) for p, q in _prefixed(row.get("outreach_quote", ""), quoted=True)]
    for label, quote in quotes:
        if quote and quote.strip() not in ("N/A", "") and not _quote_found(quote, corpus):
            flags.append(f"[QA] {label} not found verbatim on any fetched page.")

    urls = [(k, u) for k in URL_FIELDS for u in _split(row.get(k, ""))]
    urls += [(f"outreach_url {p}", u) for p, u in _prefixed(row.get("outreach_url", ""))]
    for label, url in urls:
        if url.lower() not in NOT_A_URL and _norm_url(url) not in fetched:
            flags.append(f"[QA] {label} was never fetched: {url}")
    return flags


def _split(value) -> List[str]:
    return [p.strip() for p in str(value or "").split(";") if p.strip()]


def _prefixed(value: str, quoted: bool = False):
    """Parse 'FG: x; LI: y' into [(FG, x), (LI, y)]; quotes are split on '"; XX:' to survive inner semicolons."""
    pattern = r'(FG|LI|RU|RE):\s*"(.*?)"(?=\s*;\s*(?:FG|LI|RU|RE):|\s*$)' if quoted else r'(FG|LI|RU|RE):\s*([^;\s]+)'
    return re.findall(pattern, str(value or ""), flags=re.S)


def _norm_url(url: str) -> str:
    url = url.strip().lower().split("#")[0]
    url = re.sub(r"^https?://(www\.)?", "", url)
    return url.rstrip("/")


def _norm_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\]\([^)]*\)", "]", text)                      # markdown links -> link text
    text = text.translate(str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"',
                                         "–": "-", "—": "-", " ": " "}))
    text = re.sub(r"[*_#\[\]>|`]", " ", text)                     # markdown/table syntax
    return " ".join(text.lower().split())


def _quote_found(quote: str, corpus: List[str]) -> bool:
    """Every non-trivial segment of the quote (split at ellipses) must appear in one page."""
    segments = [s for s in re.split(r"\.\.\.|…", _norm_text(quote.strip().strip('"'))) if len(s.strip()) > 3]
    return bool(segments) and any(all(s.strip() in page for s in segments) for page in corpus)
