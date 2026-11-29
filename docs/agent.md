# The agent

The agent loop, the jobs it runs, how models are compared, and where the code lives. Setup is in [setup.md](setup.md), and every run is in [research-log.md](research-log.md).

## One agent, different jobs

The agent is one loop (`agents/harness/`). What changes from job to job is only the job definition:
- the rows and the fields to fill, with the allowed values for coded fields;
- the instructions;
- the starting searches;
- the budget;
- how answers are checked.

Two jobs, both from C2i studies, ship today:

| Job | What it collects | Rows | Checked by |
|---|---|---|---|
| **Research** | Facts about any list of people or institutions, defined by a CSV and plain-English instructions: a faculty member's PhD, rank, email, departments | 99 Amherst College faculty (`jobs/faculty/`) | Comparison with the values already in the dataset: exact match, or a close match when token F1 is at least 0.5 |
| **Audit** | Coded judgments against C2i's codebook (racial language, targeted outreach, fly-in programs, affordability promises, no-loan and need-blind policies), each backed by a word-for-word quote | 78 selective colleges (`jobs/college-audit/`) | The codebook's format rules, plus quotes and URLs that must match pages the agent opened. There is no human answer key yet |

A new C2i question becomes a new job, not a new agent. Examples: financial aid during COVID, test-optional admissions, dining options, esports programs. Each one needs a dataset and a job definition (see [Defining a job](#defining-a-job)).

The same agent runs everywhere: the web app, `python -m agents.run` for one job, and `python -m agents.bench` to compare models.

## How the agent works

Code does all the searching and page fetching, so every model gets identical tools; the model only reads, answers and decides what to look for next.

**One round** (`agents/harness/loop.py`):
1. Run the searches the model asked for. In round 1, use the job's starting searches (and, for the audit, the college's admissions URL).
2. Open the requested pages plus the top results, keeping up to 20,000 characters each. Results are cached, so every model sees the same page.
3. Send the model the fields, its best answers so far and this round's pages. It replies with JSON: `answers`, a `confidence` per field (0 to 1), and `next` searches and URLs.
4. Merge: each field keeps its most confident value, and a "not found" never replaces a value found earlier.
5. Stop when every required field is at least 0.8 confident (for the audit, every quote and URL must also check out against fetched pages), or when the budget runs out. A "not found" answer only counts from round 2 on.

**Budgets** (per row, set in each job's `job.json`):
- **Research:** 3 rounds, 10 pages.
- **Audit:** 5 rounds, 25 pages.
- **Both:** a $0.50 cost cap. It is checked after each round, so the last round can go over it.

### Defining a job

A job is one self-contained folder of plain files under `jobs/<name>/`, loaded by `agents/harness/jobs.py` into a `Task` (`agents/harness/task.py`). **To add a job, add a folder; no Python changes.** [`jobs/README.md`](../jobs/README.md) is the how-to, with every `job.json` key.

```
jobs/<name>/
  job.json         title, summary, rows (dataset + input columns), fields, starting searches and URLs,
                   budget, answer key, and optionally the name of built-in checks
  instructions.md  the instructions the agent works under
  <dataset>        the rows: .csv, .xlsx or .json
  <answer key>     optional: known values, in the dataset's own columns or a separate .csv/.xlsx/.json
  context/*.md     optional reference material, appended to the instructions in file-name order
  fields.json      optional: the fields, when there are too many for job.json
```

Without a `fields` list, every dataset column that isn't an input becomes a field, and its filled-in values become the answer key. A folder that fails to load is skipped with a warning; the other jobs still load. Files named in `job.json` must be inside the job's folder.

- **`jobs/faculty/`** reads its rows and answer key from `faculty_dataset_100.csv`.
- **`jobs/college-audit/`** uses the C2i codebook (`instructions.md`) as its instructions, and the fields, allowed values and colleges exported from `workbook.xlsx` (`python -m agents.audit.workbook` rewrites `fields.json` and `colleges.csv` after the workbook changes). Its checks (`agents/audit/checks.py`, `validate.py`) build the workbook row, check formats and allowed values, and require every quote and URL to match a page the agent opened. Checks are the one place a job uses code: a job file can only name them.

To make the agent better at a job, add Markdown to its `context/` folder (worked examples, notes on hard cases, glossaries); no code changes. A run can override a job's rows and fields: on `/try`, with `python -m agents.run --ids/--limit/--fields`, or with `load_job(name, rows=..., fields=...)`. Checks only look at the columns a run actually collects.

### Comparing models

**Scoring:**
- **Research answers** are scored against the answer key with the same `Evaluator` as the web app: exact match, or a close match when token F1 is at least 0.5.
- **The audit has no human answer key yet,** so it reports cost, time, rounds, pages, data points, format errors, QA flags and Unclear answers, without ranking the models.

**Options** for `python -m agents.bench`:

| Flag | Default | Meaning |
|---|---|---|
| `--task` | `both` | `research`, `audit` or `both` |
| `--models` | 6 models (below) | comma-separated ids from `MODEL_CONFIGS` in `core/llm.py` |
| `--limit` | `20` | research rows to run (the first N of `jobs/faculty`) |
| `--ids` | `C001,C002,C003` | audit colleges |
| `--workers` | `1` | models run in parallel (rows stay sequential within a model) |
| `--publish` | off | also write `static/benchmark/latest.json`, which the overview page renders |
| `--update` | off | with `--publish`, replace only the rows for the models re-run here |

The default models are Claude Opus 5.5, Sonnet 5.5 and Haiku 5.5 (Anthropic API), and Nova Pro, DeepSeek V3.2 and gpt-oss-120b (Bedrock). The full run costs about $6.

**Output**, in `results/benchmark/<timestamp>/`:

```
runs/<task>/<model>/<row>.json   answers, confidence, sources, every round's raw reply, usage, cost; written as each row finishes
summary.json, summary.csv        one row per (task, model)
leaderboard.md                   the same, as tables
```

**Where things are recorded:**
- `NOTES.md` explains the design decisions.
- `docs/research-log.md` keeps the dated results of every run. The website shows only the latest one.

## Earlier implementations

The two jobs were first built as separate programs, and both were removed once the shared agent ran them in the web app as well. They are in the git history (before the `feat/one-agent` merge):
- **A fixed web-app pipeline for the research job:** search → scrape → a local Milvus vector store (BGE embeddings) → one retrieval-augmented extraction call per row, plus one retry. It stored each page as one document of at most 5,000 characters, so retrieval chose which pages the model saw, not which passages. With Claude Haiku 5.5 it reached 63% on 3 faculty, against 84% on 20 faculty for the agent.
- **A Claude-only audit command:** one conversation per college with Anthropic's server-side `web_search` and `web_fetch` tools. Its checks and workbook code live on in `agents/audit/` for the audit job.

## Project layout

```
app.py                     Flask web app: overview + the Try page (routes in its docstring)

core/                      shared LLM access
  llm.py                   model registry (Bedrock, Claude, OpenAI-compatible), clients, per-request keys

agents/
  harness/                 the data agent: one loop for every job
    loop.py                rounds: search, read, answer with confidence, check; stop rule and merge rule
    task.py                Task / FieldSpec / Budget: one run, as data
    jobs.py                jobs/<name>/ -> Task, with row and field overrides; Setup configs -> jobs
    tools.py               Serper (or Google CSE) search + page fetcher, cached per run
    evaluation.py          exact-match and token-F1 scoring against an answer key
    runs.py                run output: results/runs/<timestamp>_<job>/ (run.json, rows.csv, coded workbook)
  run.py                   python -m agents.run: one job, one model, from the command line
  bench/
    __main__.py            python -m agents.bench: the jobs with several models, scores, leaderboard, site snapshot
  setup/                   "your own job": CSV + instructions -> a job (returned as config text, never saved)
    setup_agent.py         the LLM drafts, code injects the data-bearing sections
    config.py              load that config, or parse a submitted one as data (never executed)
  audit/                   the college audit's code
    checks.py              the "college_audit" checks a job can name
    validate.py            final row, allowed-value / format checks and evidence QA (quotes, URLs)
    workbook.py            the C2i workbook: export the job's fields + colleges, write coded copies

jobs/                      one folder per job, with its own data (README.md: how to add one)
  faculty/                 job.json, instructions.md, faculty_dataset_100.csv (rows + answer key), source-brief.txt
  college-audit/           job.json, instructions.md (C2i codebook), workbook.xlsx, fields.json + colleges.csv
                           (exported from the workbook), context/

tests/                     offline tests: the loop (test_harness), the job loader (test_jobs), own-job CSVs (test_setup)
docs/research-log.md       dated history of every run (the site shows only the latest)
NOTES.md                   design decisions for the harness and benchmark, with reasons
scripts/deploy_vercel.sh   hosted demo deploy (allow-listed copy)
deploy/                    hosted demo: vercel.json
templates/                 overview + try pages
static/                    shared CSS + auto-data.js (API keys card, streamed runs, browser-side jobs)
  benchmark/latest.json    latest published benchmark, rendered by the overview page
results/                   run outputs (git-ignored): runs/, benchmark/<timestamp>/
```

Each module's docstring lists its components and what they do.
