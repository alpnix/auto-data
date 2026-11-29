# Jobs

Each folder here is one job for the data agent: the rows to research, the fields to fill, and the
instructions to follow. **To add a job, add a folder.** You don't need to change any Python: the
web app (`/try`) and the command line (`python -m agents.run --job <folder name>`) pick it up.
The model benchmark (`python -m agents.bench`) only runs the two built-in jobs.

## The smallest job

```
jobs/museums/
  job.json
  instructions.md
  museums.csv
```

`job.json`:

```json
{
  "title": "Museum directors",
  "summary": "Who runs each museum, and when it was founded.",
  "rows": {"file": "museums.csv", "columns": {"museum": "Museum"}}
}
```

`museums.csv`:

```
Museum,Director,Founded
The Met,Max Hollein,1870
MoMA,,1929
```

`rows.columns` names the **inputs**: the columns the agent is given (here `Museum`, as the key `museum`).
Without a `"fields"` list, every other column becomes a field to fill (`director`, `founded`), and
any values already filled in become the **answer key** that runs are scored against. Blank cells are
unknown, not expected blanks, so they're not scored.

The folder name is the job's id. Use lowercase letters, digits and dashes (`museums`, `college-audit`).

## What a folder can hold

| File | Required | What it is |
|---|---|---|
| `job.json` | yes | Title, summary, rows, fields, searches, budget, answer key (below) |
| `instructions.md` | recommended | The instructions the agent works under. `"instructions": ["a.md", "b.md"]` uses other files, joined in order |
| the dataset | usually | The rows: `.csv`, `.xlsx` (first sheet, headers in row 1) or `.json` (a list of objects) |
| an answer key file | no | Known values, if they're not in the dataset's own columns: `.csv`, `.xlsx` or `.json` |
| `context/*.md` | no | Reference material (worked examples, hard cases, glossaries), appended to the instructions in file-name order. `context/README.md` is skipped |
| `fields.json` | no | The fields, when there are too many for `job.json` (`"fields": "fields.json"`) |

Every file `job.json` names must be inside the job's own folder. A folder that fails to load (bad
JSON, a missing file, a bad name) is skipped with a `[WARN] skipping jobs/<name>: …` line in the
server log; the other jobs still load.

## `job.json` keys

| Key | Default | Meaning |
|---|---|---|
| `title`, `summary` | folder name, empty | Shown in the web app and the CLI |
| `order` | 99 | Sort order in lists |
| `kind` | folder name | Groups runs in the benchmark (`research`, `audit`, …) |
| `row_label` | `row` | What one row is called in the UI (`faculty member`, `college`) |
| `instructions` | `["instructions.md"]` | Instruction files, joined in order |
| `rows.file` | none | The dataset. Without it, rows are typed in on `/try` |
| `rows.columns` | every column | `{row key: column header}`: the inputs the agent is given |
| `rows.id` | first row key | The row key that identifies a row (and matches the answer key) |
| `rows.clean` | none | `{row key: regex}` stripped from a value, e.g. `"164465 - Amherst College (MA)"` → `"Amherst College"` |
| `fields` | the non-input columns | `[{key, label, description, example, allowed, required}]`, or `"fields.json"` |
| `answer_key` | `true` when `fields` is left out, else none | `true`: the dataset's own columns. Or `{"file": …, "id": …, "columns": {field key: header}}` |
| `seed_queries` | none | First searches, with `{row key}` placeholders: `"{name} {institution} faculty profile"` |
| `seed_urls` | none | First pages to open, e.g. `"{admissions_url}"` |
| `budget` | 3 rounds, 10 pages, 4 pages and 3 searches per round | `max_rounds`, `max_pages`, `pages_per_round`, `queries_per_round`, `chars_per_round`, `max_output_tokens`, `max_cost_usd` |
| `checks` | none | Built-in code checks, by name (see below) |
| `web` | `true` | `false` keeps the job off the web app (its job list and runs); `python -m agents.run` and the benchmark can still run it. `agents.run --list` marks it "command line only" |

Column headers are matched ignoring case, spaces and punctuation, so `Bachelor's` matches the field key `bachelors`.

### Answer keys

- **In the dataset:** list the columns, as the faculty job does: `"answer_key": {"columns": {"phd": "PhD", "bachelors": "Bachelor's"}}`.
- **In a separate file:** `"answer_key": {"file": "key.xlsx", "id": "Full Name"}`. `id` is the column that holds the row id. It defaults to the dataset's id column. Without `columns`, headers are matched to each field's key or label.
- **As JSON:** a file shaped `{"<row id>": {"<field key>": "<value>"}}` is read as is.

## The two built-in jobs

- **`faculty/`**: 99 Amherst College faculty. The rows and the answer key both come from `faculty_dataset_100.csv`. `source-brief.txt` is C2i's original brief; `instructions.md` is what the agent reads.
- **`college-audit/`**: 78 selective colleges coded against C2i's codebook (`instructions.md`). `fields.json` and `colleges.csv` are exported from `workbook.xlsx` by `python -m agents.audit.workbook`; re-run it after editing the workbook. This job names `"checks": "college_audit"`.

## When code is involved

Only for `checks`: code that validates or reshapes answers, such as the audit's evidence rules
(every quote must appear on a page the agent opened). The code lives with the job's package
(`agents/audit/checks.py`) and is registered by name in `CHECKS` in `agents/harness/jobs.py`. A
job file only names it. Jobs submitted from a browser can't name checks or read files.
