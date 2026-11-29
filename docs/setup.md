# Setup and running

How to try auto-data online, run it on your own machine, pick a model and fix common problems. The agent itself is described in [agent.md](agent.md).

## Try it online

[auto-data-c2i.vercel.app/try](https://auto-data-c2i.vercel.app/try) runs either job, or one of your own.
- Bring your own keys in step 1, one for a language model provider and one for a web search provider, for example Anthropic and Serper. They stay in your browser and are sent only with your own requests.
- Pick a job, keep or change its rows (e.g. your list of colleges) and the fields to collect (tick the codebook fields you want, or add your own), and watch each row round by round.
- Or pick *Your own spreadsheet*, upload a CSV file and plain-English instructions, and the setup step drafts the study on the same page.
- The demo runs up to 3 rows per run (1 college for the audit) and returns results as a download.
- For everything else, run it yourself (below).


## Quick start

```bash
pip install -r requirements.txt   # Python 3.12, every version pinned; or: uv pip install -r requirements.txt
cp .env.example .env              # fill in the keys you need (see below)
```

**Web app**

```bash
python app.py                 # http://localhost:8080
```

- **`/try`** (*Try it*): pick one of C2i's studies, or *Your own spreadsheet*. For your own spreadsheet, upload a CSV file and plain-English instructions, and the setup step drafts the study on the same page (the rows, the columns to fill, the first searches, and the answers to score against from any filled-in values). Then keep or edit the rows and columns, pick a model and click *Start*. Each row updates round by round with the answers so far, their confidence, matches with the hand-collected answers, the coding status and quote flags for the audit, and the pages read. Results land in `results/runs/<timestamp>_<job>/`. Your own spreadsheet's study is kept in your browser and sent with each run.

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
| `deepseek.v3.2` | Bedrock | AWS | Open-weight; 81% in the benchmark at $0.013 per person |
| `openai.gpt-oss-120b-1:0`, `openai.gpt-oss-20b-1:0` | Bedrock | AWS | OpenAI open-weight. 20b often stops after reasoning with no answer |
| `google.gemma-3-27b-it` | Bedrock | AWS | Google open-weight (Gemini itself is not on Bedrock) |
| `us.meta.llama3-3-70b-instruct-v1:0` | Bedrock | AWS | Marked *Legacy* by Bedrock: may refuse calls |
| `deepseek-chat` | DeepSeek | `DEEPSEEK_API_KEY` | Direct API |
| `gpt-4o-mini`, `gpt-5-nano` | OpenAI | `OPENAI_API_KEY` | Direct API |

Everything goes through `core/llm.py`. Add a model by appending to `MODEL_CONFIGS`, with a `price` (USD per 1M input and output tokens) so costs and the benchmark's cost cap work. Prices for the Bedrock open-weight models come from the AWS Price List API. OpenAI's GPT-5.x and GPT-6.x models are listed on Bedrock but need account access before they answer.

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
| No matches with the hand-collected answers on `/try` | Only rows whose id is in the job's answer key are scored (for the faculty study, the name must match the CSV) |
| Audit: many `[QA] … not found verbatim` | Pages may be PDFs (the fetcher skips them) or render text differently; review those rows, or try a stronger model |
| Your own spreadsheet's study is gone | It is kept in that browser's storage, so a private window or cleared site data loses it. Set it up again, or save the drafted text (*See the setup that the agent drafted*) |
