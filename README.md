# auto-data

**Data agents for higher-education research.**

Higher-education research runs on facts scattered across thousands of institutional websites: who teaches where and where they trained, what a college promises families about cost, whether it recruits first-generation or rural students, how its admissions pages talk about race. Collecting that by hand means weeks of clicking through faculty directories and admissions sites, copying quotes into spreadsheets, and checking each other's work.

auto-data hands that work to an LLM *data agent*. You describe a job: the rows (colleges, faculty, programs), the fields to fill, and the research question in plain English. The agent searches the web, reads the institutions' own pages, decides when it knows enough, and returns structured, source-linked data ready for analysis and human review. It was built for C2i, a higher-education research group at Davidson College.

The project is also a study of that agent: how accurate it is, what it costs, and which models are worth using. The [overview page](https://auto-data-c2i.vercel.app) presents the current results.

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

**Latest results** (research job, 20 Amherst faculty, 177 scored fields per model, one run each):
- Claude Opus 5.5 was the most accurate: 153 of 177 fields (86%) at $0.073 per person.
- Sonnet 5.5, DeepSeek V3.2 and Haiku 5.5 finished within 7 fields of it. Haiku 5.5 (146, $0.0088 per person) costs about an eighth as much. Repeating a run moves a model by up to 11 fields, so the order of these four isn't settled.
- The Claude models' own confidence is a good guide: answers rated 0.8 or higher were right 98–99% of the time.
- Full results are on the [overview page](https://auto-data-c2i.vercel.app). Every earlier run is logged in [`docs/research-log.md`](docs/research-log.md).

**Try it online:** [auto-data-c2i.vercel.app/try](https://auto-data-c2i.vercel.app/try) runs either job, or one of your own.
- Bring your own keys in step 01: a language model provider and a web search provider, e.g. Anthropic plus Serper. They stay in your browser and are sent only with your own requests.
- Pick a job, keep or change its rows (e.g. your list of colleges) and the fields to collect (tick the codebook fields you want, or add your own), and watch each row round by round.
- Or pick *Your own job*: upload a CSV and plain-English instructions, and the setup agent drafts the job on the same page.
- The demo runs up to 3 rows per run (1 college for the audit) and returns results as a download.
- For everything else, run it yourself (below).

---

## Quick start

```bash
pip install -r requirements.txt   # Python 3.12, every version pinned; or: uv pip install -r requirements.txt
cp .env.example .env              # fill in the keys you need (see below)
```

**Web app**

```bash
python app.py                 # http://localhost:8080
```

- **`/try`** (*try it*): pick one of C2i's jobs, or *Your own job*: upload a CSV and plain-English instructions and the setup agent drafts the job (rows, fields to collect, starting searches, and an answer key from any filled-in values) on the same page. Then keep or edit the rows and fields, pick a model and *Start*. Each row streams round by round: the answers so far with their confidence, answer-key matches, the coding status and evidence flags (audit), and the pages read. Results land in `results/runs/<timestamp>_<job>/`. Your own job is kept in your browser and sent with each run.

**Command line**

```bash
python -m agents.run --list                                          # the built-in jobs
python -m agents.run --job college-audit --ids C001,C014             # two colleges; writes the coded workbook too
python -m agents.run --job college-audit --limit 10 --fields need_blind,need_blind_url,no_loan
python -m agents.run --job faculty --limit 5 --model deepseek.v3.2
python -m agents.run --job college-audit --resume results/runs/<run>  # continue, skipping finished rows

python -m agents.bench --task research --models claude-haiku-5-5 --limit 3    # compare models: 3 faculty
python -m agents.bench --task audit --models claude-haiku-5-5 --ids C001      # one college
python -m agents.bench --task both --workers 6 --publish                      # the default 6 models; updates the site

python -m unittest tests.test_harness tests.test_jobs tests.test_setup         # offline tests (fake model, no network)
```

### Environment variables

```env
# Claude (direct API)
ANTHROPIC_API_KEY=...

# web search (the agent and the web app)
SERPER_API_KEY=...             # primary (free tier at serper.dev)
GOOGLE_CUSTOM_SEARCH_KEY=...   # fallback
GOOGLE_CSE_ID=...

# Amazon Bedrock models: any standard AWS credential source works
AWS_PROFILE=admin
AWS_REGION=us-east-1
# AWS_BEARER_TOKEN_BEDROCK=... # alternative: a Bedrock API key instead of a profile

# other vendor APIs (optional)
DEEPSEEK_API_KEY=...
OPENAI_API_KEY=...
```

The web app's model dropdowns only list models whose credentials are present. Keys entered in the *API keys* step of `/try` are stored in your browser and override `.env` for your requests.

### Hosted demo (Vercel)

`scripts/deploy_vercel.sh` deploys the web app as a bring-your-own-key demo (`VERCEL_PROJECT=<name>` to deploy your own copy; needs the Vercel CLI, logged in). It deploys an allow-listed copy of the app (the agent, the jobs and their data files) with the same pinned `requirements.txt` and `deploy/vercel.json`, never `.env`, and sets no server-side keys. On Vercel (`VERCEL=1`; force it locally with `AUTO_DATA_HOSTED=1`) the app runs in hosted mode:

- only keys sent by the visitor's browser are used, never server environment variables or AWS roles; Bedrock needs a Bedrock API key;
- *your own job* is kept in the visitor's browser and parsed as data (`parse_config_source`), never executed; jobs from the browser can't attach code (checks are only for built-in jobs);
- runs are capped at 3 rows (1 college for the audit), and no round starts that would not finish within about 240 s (Vercel Hobby functions stop at 300 s);
- results come back as JSON/CSV downloads instead of files under `results/`.

---

## How the agent works

Code does all the searching and page fetching, so every model gets identical tools; the model only reads, answers and decides what to look for next.

**One round** (`agents/harness/loop.py`):
1. Run the searches the model asked for. In round 1, use the job's starting searches (and, for the audit, the college's admissions URL).
2. Open the requested pages plus the top results, keeping up to 20,000 characters each. Results are cached, so every model sees the same page.
3. Send the model the fields, its best answers so far and this round's pages. It replies with JSON: `answers`, a `confidence` per field (0 to 1), and `next` searches and URLs.
4. Merge: each field keeps its most confident value, and a "not found" never replaces a value found earlier.
5. Stop when every required field is at least 0.9 confident (for the audit, every quote and URL must also check out against fetched pages), or when the budget runs out. A "not found" answer only counts from round 2 on.

**Budgets** (per row, set in each job's `job.json`):
- **Research:** 3 rounds, 10 pages.
- **Audit:** 5 rounds, 25 pages.
- **Both:** a $0.50 cost cap. It is checked after each round, so the last round can go over it.

### Defining a job

A job is one self-contained folder of plain files under `jobs/<name>/`, loaded by `agents/harness/jobs.py` into a `Task` (`agents/harness/task.py`). **To add a job, add a folder; no Python changes.** [`jobs/README.md`](jobs/README.md) is the how-to, with every `job.json` key.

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
- **Research answers** are scored against the answer key with the same `Evaluator` as the web app: exact match, or a close match when token F1 is at least 0.5. Fields a job lists in `score_unordered` (the faculty job's two departments) count in either order, but each known value must still be found once.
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
| `--confident` | `0.9` | stop once every required field is at least this confident |
| `--rescore <run>` | off | re-score a saved run with today's answer keys and scoring, with no model calls (add `--publish` to publish it) |

The default models are Claude Opus 5.5, Sonnet 5.5 and Haiku 5.5 (Anthropic API), and Nova Pro, DeepSeek V3.2 and gpt-oss-120b (Bedrock). The full run costs about $6.

**Output**, in `results/benchmark/<timestamp>/`:

```
runs/<task>/<model>/<row>.json   answers, confidence, sources, every round's raw reply, usage, cost; written as each row finishes
summary.json, summary.csv        one row per (task, model)
summary.prev.json                the summary before the first --rescore
leaderboard.md                   the same, as tables
```

**Where things are recorded:**
- `NOTES.md` explains the design decisions.
- `docs/research-log.md` keeps the dated results of every run. The website shows only the latest one.

---

## Earlier implementations

The two jobs were first built as separate programs, and both were removed once the shared agent ran them in the web app as well. They are in the git history (before the `feat/one-agent` merge):
- **A fixed web-app pipeline for the research job:** search → scrape → a local Milvus vector store (BGE embeddings) → one retrieval-augmented extraction call per row, plus one retry. It stored each page as one document of at most 5,000 characters, so retrieval chose which pages the model saw, not which passages. With Claude Haiku 5.5 it reached 63% on 3 faculty, against 84% on 20 faculty for the agent.
- **A Claude-only audit command:** one conversation per college with Anthropic's server-side `web_search` and `web_fetch` tools. Its checks and workbook code live on in `agents/audit/` for the audit job.

---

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

---

## Models (core/llm.py)

| Model id | Provider | Credentials | Notes |
|---|---|---|---|
| `claude-haiku-5-5` | Anthropic | `ANTHROPIC_API_KEY` | Cheapest Claude; best value in the latest comparison |
| `claude-sonnet-5-5`, `claude-opus-5-5` | Anthropic | `ANTHROPIC_API_KEY` | Stronger judgment, higher cost |
| `us.amazon.nova-micro-v1:0` | Bedrock | AWS | Cheapest; fine for extraction of short pages |
| `us.amazon.nova-lite-v1:0` | Bedrock | AWS | Web app default |
| `us.amazon.nova-pro-v1:0` | Bedrock | AWS | Stronger Nova tier |
| `us.anthropic.claude-haiku-4-5-20251001-v1:0` | Bedrock | AWS | Good at drafting *your own job* (clean configs) |
| `us.anthropic.claude-sonnet-4-5-20250929-v1:0` | Bedrock | AWS | Marked *Legacy* by Bedrock: may refuse calls if unused for 30 days |
| `deepseek.v3.2` | Bedrock | AWS | Open-weight; 83% in the latest benchmark at $0.014 per person, but confidence is always 1.0 or low |
| `openai.gpt-oss-120b-1:0`, `openai.gpt-oss-20b-1:0` | Bedrock | AWS | OpenAI open-weight. 20b often stops after reasoning with no answer |
| `google.gemma-3-27b-it` | Bedrock | AWS | Google open-weight (Gemini itself is not on Bedrock) |
| `us.meta.llama3-3-70b-instruct-v1:0` | Bedrock | AWS | Marked *Legacy* by Bedrock: may refuse calls |
| `deepseek-chat` | DeepSeek | `DEEPSEEK_API_KEY` | Direct API |
| `gpt-4o-mini`, `gpt-5-nano` | OpenAI | `OPENAI_API_KEY` | Direct API |

Everything goes through `core/llm.py`. Add a model by appending to `MODEL_CONFIGS`, with a `price` (USD per 1M input and output tokens) so costs and the benchmark's cost cap work. Prices for the Bedrock open-weight models come from the AWS Price List API. OpenAI's GPT-5.x and GPT-6.x models are listed on Bedrock but need account access before they answer.

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| Dropdown shows "No models available" | No credentials in `.env` (`ANTHROPIC_API_KEY`, `AWS_PROFILE`, or a vendor key) |
| `AccessDeniedException` from Bedrock | Enable the model in the Bedrock console for your region, or pick another model |
| Empty or truncated generated config | Switch the setup model to Claude Haiku 4.5 or a direct Claude model |
| No search results | Check `SERPER_API_KEY`, or set the Google CSE pair |
| Bedrock `ResourceNotFoundException: ... marked by provider as Legacy` | The model is being retired; pick an active one (Llama 3.3 70B and Bedrock Claude Sonnet 4.5 hit this) |
| Many `fetch failed ... 403/405` | The site blocks automated page downloads (amherst.edu does); the agent falls back on search snippets |
| A model scores near zero with blank answers | Look at `raw_reply` in its `runs/.../<row>.json`; some models (gpt-oss-20b) end with reasoning only |
| No answer-key matches on `/try` | Only rows whose id is in the job's answer key are scored (for the faculty job, the name must match the CSV) |
| Audit: many `[QA] … not found verbatim` | Pages may be PDFs (the fetcher skips them) or render text differently; review those rows, or try a stronger model |
| Your own job is gone | It is kept in that browser's storage; a private window or cleared site data loses it. Draft it again, or save the drafted job text (*See the job the agent drafted*) |

---

Built for C2i, Davidson College.
