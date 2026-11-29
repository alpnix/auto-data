# auto-data

**Automated research data collection about schools and colleges.**

Higher-education research runs on facts scattered across thousands of institutional websites: who teaches where and where they trained, what a college promises families about cost, whether it recruits first-generation or rural students, how its admissions pages talk about race. Collecting that by hand means weeks of clicking through faculty directories and admissions sites, copying quotes into spreadsheets, and checking each other's work.

auto-data hands that work to LLM agents. You bring the list (colleges, faculty, programs) and the research question in plain English; the agents search the web, read the institutions' own pages, and return structured, source-linked data ready for analysis and human review. It was built for C2i, a higher-education research group at Davidson College, and its two shipped datasets come from C2i studies: faculty education and demographics, and an audit of selective-college access policies.

| Agent | What it does | Entry point | Needs |
|---|---|---|---|
| **Research** (`agents/research/`) | Any CSV + plain-English instructions → generated config → web search → vector store → RAG extraction → scored output. Built around entities like faculty members, departments and institutions. | `python app.py` (web UI) | a search key + any LLM |
| **College audit** (`agents/audit/`) | Codes a website audit of colleges against a codebook: one college per conversation, Claude browses the official admissions and financial-aid sites and fills a 36-column workbook row (racial language, targeted outreach, fly-in programs, affordability promises, no-loan and need-blind policies), with every quote checked against the pages it read | `python -m agents.audit` (CLI) | `ANTHROPIC_API_KEY` only |

**Try it online:** [auto-data-c2i.vercel.app](https://auto-data-c2i.vercel.app) is a hosted demo of the research agent. Bring your own keys (the *API keys* step on the Setup page: pick a language model provider and a web search provider, e.g. Anthropic plus Serper); they stay in your browser and are sent only with your own requests. The demo runs up to 3 entities per run, keeps documents in memory instead of the vector store, and returns results as a download. For everything else, run it yourself (below).

---

## Quick start

```bash
pip install -r requirements.txt
cp .env.example .env          # fill in the keys you need (see below)
```

**College audit agent**

```bash
python -m agents.audit --limit 3          # pilot on the first 3 colleges; check cost and QA flags
python -m agents.audit                    # all colleges
python -m agents.audit --resume results/audit/<run>   # continue / retry failures
python -m agents.audit --ids C001,C014 --model claude-sonnet-5-5
```

**Research agent**

```bash
python app.py                 # http://localhost:8080
```

1. **`/setup`**: drop your CSV and instruction text, pick a model, click *Generate*. Review the generated config, then *Apply & Save* (writes `config/pipeline_config.py`).
2. **`/research`**: pick a model and *Start*. Progress streams live; results land in `results/research/<timestamp>/`.
3. **`/vectordb`**: browse what the pipeline stored (documents per dataset / entity) and try semantic searches against it.

The repo ships with a working `config/pipeline_config.py` for the sample faculty dataset in `data/faculty/`, so step 2 works immediately.

### Environment variables

```env
# Claude (direct API): the audit agent; also selectable in the research UI
ANTHROPIC_API_KEY=...

# research agent web search
SERPER_API_KEY=...             # primary (free tier at serper.dev)
GOOGLE_CUSTOM_SEARCH_KEY=...   # fallback
GOOGLE_CSE_ID=...

# research agent LLM via Amazon Bedrock: any standard AWS credential source works
AWS_PROFILE=admin
AWS_REGION=us-east-1
# AWS_BEARER_TOKEN_BEDROCK=... # alternative: a Bedrock API key instead of a profile

# research agent LLM via other vendor APIs (optional)
DEEPSEEK_API_KEY=...
OPENAI_API_KEY=...
```

The research UI's model dropdowns only list models whose credentials are present. Keys entered in the *API keys* step on the Setup page are stored in your browser and override `.env` for your requests.

### Hosted demo (Vercel)

`scripts/deploy_vercel.sh` deploys the research UI as a bring-your-own-key demo (`VERCEL_PROJECT=<name>` to deploy your own copy; needs the Vercel CLI, logged in). It deploys a clean copy of the app with `deploy/requirements-vercel.txt` (no torch or Milvus) and `deploy/vercel.json`, never `.env`, and sets no server-side keys. On Vercel (`VERCEL=1`; force it locally with `AUTO_DATA_HOSTED=1`) the app runs in hosted mode:

- only keys sent by the visitor's browser are used, never server environment variables or AWS roles; Bedrock needs a Bedrock API key;
- the config generated on `/setup` is kept in the visitor's browser and parsed as data (`parse_config_source`), never executed;
- runs are capped at 3 entities and about 240 s (Vercel Hobby functions stop at 300 s);
- documents are ranked by BM25 keyword match in memory (`agents/research/memory_store.py`) instead of embeddings in Milvus, `/vectordb` is disabled, and results come back as JSON/CSV downloads instead of files under `results/`.

---

## Project layout

```
app.py                     Flask UI for the research agent (routes listed in its docstring)

core/                      shared by both agents
  llm.py                   model registry (Bedrock, Claude, OpenAI-compatible), clients, chat_text / chat_json

agents/
  research/                config-driven RAG research
    setup_agent.py         CSV + instructions → config/pipeline_config.py (LLM drafts, code injects data)
    pipeline.py            search → scrape → Milvus → RAG extraction → retry
    vectordb.py            local Milvus: starts the milvus-lite server, BGE embeddings, store / search / browse
    memory_store.py        per-run BM25 keyword store: the fallback when Milvus is unavailable (and when hosted)
    config.py              load config/pipeline_config.py (or parse a submitted one as data) and read the entity schema
    evaluation.py          exact-match and token-F1 scoring against ground truth
    results.py             writes one results/research/<timestamp>/ folder per run
  audit/                   college website audit coder
    __main__.py            CLI: select colleges, run, resume, write outputs, cost estimate
    coder.py               one college = one Claude conversation with web_search + web_fetch
    validate.py            allowed-value / format checks and evidence QA (quotes, URLs)
    workbook.py            read colleges + drop-down lists from the workbook, write coded copies

config/
  pipeline_config.py       research agent's generated config (entities, fields, templates, prompt, ground truth)

data/
  faculty/                 sample CSV + instructions behind the shipped research config
  vectordb/                Milvus data (git-ignored), created on first start
  college_audit/           C2i codebook: instructions.md (system prompt) + workbook.xlsx (78 colleges, codebook, lists)

scripts/                   research-run utilities (view_sessions.py, compare_results.py), deploy_vercel.sh
deploy/                    hosted demo: requirements-vercel.txt (slim deps) + vercel.json
templates/                 research UI pages
static/                    shared CSS + auto-data.js (API keys card, streamed runs, browser-side config)
results/                   run outputs (git-ignored): research/<timestamp>/, audit/<timestamp>/
```

Each module's docstring lists its components and what they do.

---

## College audit agent

The shipped audit is C2i's *Selective College Access Website Audit*: for each of 78 selective colleges, what a prospective student can readily find on official pages about racial language (M2), targeted outreach to first-generation, low-income, rural and racial/ethnic-minority students (M3), high-touch programs such as fly-ins (M4), and affordability, no-loan and need-blind policies (M6). `data/college_audit/instructions.md` is the complete rule set; swap in another codebook and workbook to audit something else. The agent follows the workbook's own *Read Me* plan:

1. **One college per call.** The instructions are the system prompt (cached across colleges). The college's prefilled row (`institution_id`, `institution_name`, `state`, `admissions_url`) is the task.
2. **Browsing.** Claude uses Anthropic's server-side `web_search` and `web_fetch` tools. Each fetched page is capped at about 6K tokens, with at most 30 fetches and 12 searches per request, to keep context and cost bounded.
3. **Structured return.** The reply is the Section 10 JSON object. Values outside the drop-down lists, blank fields, malformed thresholds or dates, and `Unclear` with `Complete` are sent back once for repair.
4. **Evidence QA.** Every quote must appear verbatim on a page the agent actually fetched, and every URL field must be a fetched page. Failures are not rewritten. The row becomes `Needs review` and each problem is appended to `notes` as `[QA] …`. `pages_consulted` is filled from the real fetch log, not from the model.
5. **Human review.** As the Read Me says: review every `Needs review` / `Could not access` row and a ~20% sample of `Complete` rows. Never give the agent the human coder sheet.

Output per run, in `results/audit/<timestamp>/`:

```
rows/<institution_id>.json             row, token usage, QA flags, fetched URLs (resume skips these)
coded.csv                              all rows, columns in workbook order
workbook_coded.xlsx                    workbook copy with codes filled in
```

The `.xlsx` copy loses the workbook's drop-downs (openpyxl can't preserve that Excel extension). The original `data/college_audit/workbook.xlsx` is never modified. To keep the drop-downs, paste `coded.csv` into the original.

Default model: `claude-haiku-5-5` (cheapest). `--model claude-sonnet-5-5` or `claude-opus-5-5` apply the nuanced rules more reliably at higher cost. The CLI prints a per-college token count and cost estimate. Run a pilot before a full run.

---

## Research agent

### How a run works

For each entity in `TARGET_ENTITIES`:

| Step | What happens | Where |
|---|---|---|
| 1. Query | Fill `SEARCH_QUERY_TEMPLATES` placeholders with the entity's fields | `pipeline.generate_search_queries` |
| 2. Search | Serper, falling back to Google CSE; 3 results per query | `pipeline.search` |
| 3. Scrape | Fetch full pages for profile / site-specific hits (max 5 per entity), skip PDFs and file dumps | `pipeline.scrape_content` |
| 4. Store | Embed snippets and pages with BGE-small and replace the entity's previous documents in the local Milvus (tagged by dataset + entity) | `pipeline.store_in_vector_db` → `vectordb.VectorStore` |
| 5. Extract | One vector query per field → deduplicated context → one LLM call → JSON with per-field confidence | `pipeline.extract_entity_info` |
| 6. Retry | Fields that came back empty or low-confidence get a second, focused retrieval + LLM pass (no new web searches) | `pipeline.vdb_retry_missing_fields` |
| 7. Score | If ground truth exists for the entity, exact match and token F1 per field | `evaluation.Evaluator` |
| 8. Save | JSON, CSV, sources, stats, summary | `results.ResultsManager` |

### Vector store

A local [Milvus](https://milvus.io) server (milvus-lite) holds every snippet and page the pipeline collects, in the `research_data` collection: one row per document with `dataset`, `entity_id`, `text`, `url`, `query_type` and a 384-d BGE-small embedding, exact (FLAT) cosine search.

- `python app.py` starts it on `127.0.0.1:19530` with data in `data/vectordb/`, and stops it on exit. If a Milvus server is already listening there, the app uses it instead. To run it yourself: `python -m milvus_lite server --data-dir data/vectordb --host 127.0.0.1`.
- It runs as a separate process on purpose: milvus-lite (faiss) and PyTorch each bundle an OpenMP runtime, and loading both in one process segfaults on macOS (`OMP: Error #179`).
- Re-running an entity replaces its documents; a run that finds nothing keeps the old ones.
- **Browse it** at `/vectordb` (entities, stored documents, semantic search, delete an entity), or in **Attu**, the Milvus GUI: `docker run -d --name attu -p 8000:3000 zilliz/attu:v3.0.1`, open http://localhost:8000, create a local admin, then *Add Connection* → `host.docker.internal:19530`, auth *None*. Attu's cluster *Overview* page shows a metrics error with milvus-lite; *Explorer* (schema, data, search) works.
- Point `MILVUS_URI` at any other Milvus (e.g. Docker standalone) to use that instead; `MILVUS_DATA_DIR` changes where the local server keeps its data.
- If Milvus or the embedding model can't be loaded, a run falls back to the in-memory keyword store and says so in the UI.

### config/pipeline_config.py contract

The generated file must define:

```python
DATASET_NAME, DATASET_DESCRIPTION          # strings
ENTITY_SCHEMA  = {"primary_field": "name", "fields": ["name", "institution"]}
TARGET_ENTITIES = [{"name": ..., "institution": ...}, ...]
EXTRACTION_FIELDS = [{"key": "phd", "label": "PhD", "description": ..., "example": ...}, ...]
SEARCH_QUERY_TEMPLATES = ["{{name}} {{institution}} profile", ...]
def get_extraction_prompt(entity: dict, context: str) -> str: ...
GROUND_TRUTH = {"<primary value>": {"<field key>": "<expected>", ...}, ...}
```

`EXTRACTION_FIELDS` keys, the JSON keys requested by `get_extraction_prompt`, and `GROUND_TRUTH` keys must all match. The setup agent enforces the data-bearing sections (entities, schema, fields, ground truth) in code after the LLM has drafted the rest, and appends any section the model left out.

### Output

```
results/research/<timestamp>/
  full_results.json     everything, including every source document
  extracted_data.json   entity + extracted fields only
  entity_data.csv       one row per entity
  sources.txt           unique URLs per entity
  stats.json            counts, searches, timing
  SUMMARY.txt           readable recap
```

---

## Models (core/llm.py)

| Model id | Provider | Credentials | Notes |
|---|---|---|---|
| `claude-haiku-5-5` | Anthropic | `ANTHROPIC_API_KEY` | Cheapest Claude; audit agent default |
| `claude-sonnet-5-5`, `claude-opus-5-5` | Anthropic | `ANTHROPIC_API_KEY` | Stronger judgment, higher cost |
| `us.amazon.nova-micro-v1:0` | Bedrock | AWS | Cheapest; fine for extraction of short pages |
| `us.amazon.nova-lite-v1:0` | Bedrock | AWS | **Research default.** Good cost/quality for extraction |
| `us.amazon.nova-pro-v1:0` | Bedrock | AWS | Stronger Nova tier |
| `us.anthropic.claude-haiku-4-5-20251001-v1:0` | Bedrock | AWS | Recommended for the Setup page (writes clean configs) |
| `us.anthropic.claude-sonnet-4-5-20250929-v1:0` | Bedrock | AWS | Highest quality, highest cost |
| `deepseek.v3.2`, `us.meta.llama3-3-70b-instruct-v1:0` | Bedrock | AWS | Open-weight alternatives |
| `deepseek-chat` | DeepSeek | `DEEPSEEK_API_KEY` | Direct API |
| `gpt-4o-mini`, `gpt-5-nano` | OpenAI | `OPENAI_API_KEY` | Direct API |

The audit agent calls the Anthropic SDK directly (it needs server-side tools); the research agent goes through `core/llm.py`. Add a model by appending to `MODEL_CONFIGS`.

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| Dropdown shows "No models available" | No credentials in `.env` (`ANTHROPIC_API_KEY`, `AWS_PROFILE`, or a vendor key) |
| `AccessDeniedException` from Bedrock | Enable the model in the Bedrock console for your region, or pick another model |
| Empty or truncated generated config | Switch the setup model to Claude Haiku 4.5 or a direct Claude model |
| Milvus errors after changing schema | Stop the app and delete `data/vectordb/` (or drop `research_data` in Attu) |
| `milvus-lite server exited` on start | See `data/vectordb-server.log`; another process may hold `data/vectordb/LOCK` or port 19530 |
| No search results | Check `SERPER_API_KEY`, or set the Google CSE pair |
| Scores not shown on the dashboard | Entity's primary value must be a key in `GROUND_TRUTH` |
| Audit: `AuthenticationError` | `ANTHROPIC_API_KEY` missing or still the placeholder in `.env` |
| Audit: many `[QA] … not found verbatim` | Pages may be PDFs or render text differently; review those rows, or try a stronger `--model` |

---

Built for C2i, Davidson College.
