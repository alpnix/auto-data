"""
Build jobs/honor-codes/honor_codes.csv from C2i's "HC Data Collection (Responses).xlsx".

  .venv/bin/python -I scripts/honor_codes_from_xlsx.py "path/to/HC Data Collection (Responses).xlsx"

The workbook is a Google Form (one row per college, filled in by student researchers) plus a
"QA for HC" sheet where reviewers checked and corrected rows. This reads the QA sheet, which has
every college once and the corrected values.

Privacy: the CSV keeps no responder emails, reviewer names, timestamps or free-text notes. Only
the college and the answers about its public policies are kept.

Answer key: the form's answers are mostly free text, so the scored columns are coded from them
here, conservatively. A value is coded only when the answer is unambiguous; otherwise the cell is
left blank and that field is not scored for that college. The original answers are kept next to
the coded ones (answer_* columns) so every coding can be checked by eye.
"""

import csv
import re
import sys
from pathlib import Path

import openpyxl

OUT = Path(__file__).resolve().parent.parent / "jobs" / "honor-codes" / "honor_codes.csv"
UNKNOWN = re.compile(r"^(n/?a|none|unknown|unspecified|could ?n[o']?t find|couldn[’']t find|not found|not specified|-|\?)\.?$", re.I)

COLUMNS = [
    "institution_id", "institution", "state", "qa_checked",
    # coded answer key (scored)
    "honor_code", "year_adopted", "honor_council", "students_involved", "faculty_involved",
    "staff_involved", "standard_of_evidence", "expulsion_possible",
    # the form's answers as collected (not scored; for checking the coding and for reference)
    "answer_honor_code", "answer_year", "answer_council_name", "answer_who_involved",
    "answer_standard_of_evidence", "answer_most_severe_sanction", "answer_bypass_processes", "answer_links",
]


def clean(v) -> str:
    return re.sub(r"\s+", " ", str(v if v is not None else "")).strip()


def known(text: str) -> bool:
    return bool(text) and not UNKNOWN.match(text)


def yes_no_first_word(text: str) -> str:
    m = re.match(r"(?i)(yes|no)\b", text)
    return m.group(1).capitalize() if m else ""


def year(text: str) -> str:
    m = re.fullmatch(r"(\d{4})(\.0)?", text)
    return m.group(1) if m and 1700 <= int(m.group(1)) <= 2026 else ""


def involved(text: str, word: str) -> str:
    if not known(text):
        return ""
    return "Yes" if re.search(rf"(?i)\b{word}", text) else "No"


def standard(text: str) -> str:
    t = text.lower()
    found = [name for pat, name in [(r"preponderance", "Preponderance of the evidence"),
                                    (r"clear and convincing", "Clear and convincing evidence"),
                                    (r"beyond (a )?reasonable doubt", "Beyond a reasonable doubt")]
             if re.search(pat, t)]
    return found[0] if len(found) == 1 else ""   # none, or several standards named: not coded


def expulsion(text: str) -> str:
    t = text.lower()
    if not known(text):
        return ""
    if re.search(r"dismiss\w* from (a|the|their|his|her) (unit|program|course|class|major)", t):
        return ""                                  # dismissal from a program is not expulsion: not coded
    if (re.search(r"expel|expulsion|dismiss|permanent (separation|suspension)|separation from the (university|college|institution)"
                  r"|terminat\w* (of enrollment|from)|remov\w* from (the )?(university|college|institution|school)", t)
            or re.search(r"[Rr]emov\w* from [A-Z]{2,}\b", text)):          # e.g. "removal from CSU"
        return "Yes"
    if re.search(r"revo|rescind|remov|withdrawal|unclear|not clear|not much information|not specified|unknown|depends", t):
        return ""                                  # degree revocation, an unclear removal, or an unsure collector: not coded
    if re.search(r"suspen|fail|grade|\bf\b|zero|\b0\b|probation|reprimand|censure|warning|no credit", t):
        return "No"                                # a named, milder most-severe sanction
    return ""


def main(path: str):
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    rows = list(wb["QA for HC"].iter_rows(values_only=True))
    seen, out = set(), []
    for r in rows[1:]:
        college = clean(r[4])
        m = re.match(r"(\d+)\s*-\s*(.+?)\s*\(([A-Z]{2})\)$", college)
        if not m or m.group(1) in seen:
            continue
        seen.add(m.group(1))
        hc, yr, council, name, who, ev, sanction, bypass, links = (clean(r[i]) for i in range(5, 14))
        out.append({
            "institution_id": m.group(1), "institution": m.group(2), "state": m.group(3),
            "qa_checked": "yes" if str(r[1]).lower() == "true" else "no",
            "honor_code": yes_no_first_word(hc), "year_adopted": year(yr),
            "honor_council": council if council in ("Yes", "No") else "",
            "students_involved": involved(who, "student"), "faculty_involved": involved(who, "faculty"),
            "staff_involved": involved(who, "staff"),
            "standard_of_evidence": standard(ev), "expulsion_possible": expulsion(sanction),
            "answer_honor_code": hc, "answer_year": yr, "answer_council_name": name, "answer_who_involved": who,
            "answer_standard_of_evidence": ev, "answer_most_severe_sanction": sanction,
            "answer_bypass_processes": bypass, "answer_links": links,
        })
    out.sort(key=lambda d: (d["qa_checked"] != "yes", d["institution"]))   # QA-checked colleges first
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(out)
    coded = {c: sum(bool(d[c]) for d in out) for c in COLUMNS[4:12]}
    print(f"{len(out)} colleges ({sum(d['qa_checked'] == 'yes' for d in out)} QA-checked) -> {OUT}")
    print("coded (scored) values per column:", coded)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
