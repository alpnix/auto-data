# College honor codes

C2i's hand-collected dataset on academic honor systems at 476 US colleges. For each college it records:
- whether it has an honor code, and when it was adopted;
- whether an honor council hears cases, and who takes part;
- the standard of evidence;
- the most severe sanction;
- any way to resolve a case without the council.

**This job runs from the command line and the benchmark only.** `"web": false` in `job.json` keeps it off the web app's job list. Run it with:

```
python -m agents.run --job honor-codes --ids 110583,204024
python -m agents.run --job honor-codes --limit 5      # the first rows are the QA-checked colleges
```

## Where the data comes from

- **Source:** a Google Form, "HC Data Collection", filled in by student researchers at Davidson, one row per college, from July 2025.
- **QA:** a reviewer checked 77 colleges and corrected 7 of them. Those rows have `qa_checked = yes` and come first in the CSV.
- **Rebuilding the CSV:** `honor_codes.csv` is built from the workbook's "QA for HC" sheet by `scripts/honor_codes_from_xlsx.py`. Run that script to rebuild it from a new copy of the workbook.
- **Privacy:**
  - removed: responder emails, reviewer names, timestamps and free-text notes;
  - kept: the college and the answers about its public policies.

## Columns

| Column | What it is |
|---|---|
| `institution_id`, `institution`, `state` | IPEDS UnitID, name and state: the inputs the agent gets |
| `qa_checked` | `yes` for the 77 colleges a reviewer checked |
| `honor_code`, `year_adopted`, `honor_council`, `students_involved`, `faculty_involved`, `staff_involved`, `standard_of_evidence`, `expulsion_possible` | **The answer key**, coded from the form's free-text answers |
| `answer_*` | The form's answers as collected, kept so every coding can be checked |

## How the answer key was coded

Most form answers are free text, so the scored columns are coded from them, conservatively. A cell is left blank, and that field isn't scored for that college, unless the answer is unambiguous.

- **Honor code:**
  - "Yes" or "No" from the answer's first word, e.g. "Yes, Spartan Code of Honor" or "No".
  - Answers that only name a policy are not coded (110 colleges).
  - Collectors were not consistent:
    - a named academic integrity policy was usually counted as an honor code (70 Yes, 25 No);
    - a general student conduct code was split (24 Yes, 18 No).
  - The instructions use the majority reading, so expect some disagreement on this field.
- **Year adopted:** only four-digit years are coded (147 colleges).
- **Students, faculty, staff involved:**
  - coded from the multiple-choice "who is involved" answer;
  - not coded when that answer is N/A or unknown.
- **Standard of evidence:**
  - coded when the answer names exactly one of preponderance of the evidence, clear and convincing evidence, or beyond a reasonable doubt;
  - "N/A", "unspecified" and descriptions are not coded.
- **Expulsion possible:**
  - **Yes** when the most severe sanction mentions expulsion, dismissal, permanent separation, permanent suspension, or removal or termination from the institution.
  - **No** only when it names a milder sanction (suspension, course failure, a grade change, probation, a reprimand).
  - Degree revocation, unclear removals or withdrawals, and unsure answers are not coded.
  - "No" (21 colleges) is the weakest coding: a collector may have listed only the sanctions they found.

The answers in `honor_code_name`, `council_name`, `most_severe_sanction`, `bypass_processes` and `source_url` are collected but not scored.
