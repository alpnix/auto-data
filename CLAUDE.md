# auto-data (c2i-research-agent)

One LLM data agent, built for C2i (Davidson College), that fills in dataset columns from the web. The product name is **auto-data**. C2i appears
only in the explanation and the footer ("Built for C2i, Davidson College"). The repo and folder names stay as they are.

- `agents/harness/`: the agent. It runs one loop for every job: search → read pages → answer with confidence → check, round by round until confident or out of budget. `jobs.py` turns a `jobs/<name>/` folder into a `Task`; `evaluation.py` scores answers against an answer key.
- `jobs/<name>/`: a job is a self-contained folder: `job.json`, `instructions.md`, its dataset (.csv/.xlsx/.json) and an optional answer key. **New jobs are folders, not code.** `jobs/README.md` is the how-to. Built in: `faculty/` and `college-audit/`.
- `agents/audit/`: the college audit's code: `checks.py` (named by `job.json` as `"checks": "college_audit"`), `validate.py` (formats and evidence QA), `workbook.py` (exports `fields.json` and `colleges.csv` from `jobs/college-audit/workbook.xlsx`).
- `agents/setup/`: "your own job": the setup agent turns a CSV + instructions into a job config, which is kept in the browser.
- `agents/run.py` (CLI) and `agents/bench/` (model comparison) run the same agent.
- `core/llm.py`: the shared LLM layer. Holds the provider registry (Anthropic, Bedrock, OpenAI-compatible), the price table, per-client token usage, and the hosted-mode key policy.

## Run locally

- Use the venv: `.venv/bin/pip install -r requirements.txt`, or `uv venv --python 3.12 && uv pip install -r requirements.txt`. The system `python3` has no dependencies installed.
- `requirements.txt` is the only dependency file. Every version is pinned (direct dependencies first, then what they pull in), and the hosted deploy installs the same file. To change a version, edit its line, install into a fresh venv and re-run the tests.
- Put keys in `.env` (see `.env.example`). The user edits `.env` themselves. Never print, echo or commit key values. Add placeholders and name the keys only.
- Start the app: `.venv/bin/python app.py` → http://localhost:8080, with pages `/` (overview) and `/try` (keys, pick or draft a job, edit rows and fields, run with live progress). `/run`, `/setup` and `/research` redirect to `/try`.
  - Flask caches templates outside debug mode. Restart after template or CSS edits. To free the port: `lsof -tiTCP:8080 -sTCP:LISTEN | xargs kill`.
- Run a job from the command line:
  - `.venv/bin/python -m agents.run --list` lists the jobs.
  - `.venv/bin/python -m agents.run --job faculty --limit 3`, or `--job college-audit --ids C001,C014`.
  - Options: `--model`, `--fields`, `--workers 3`, `--resume results/runs/<run>`.
  - It spends real money. Ask before running more than a pilot.
- Compare models: `.venv/bin/python -m agents.bench` (full run ≈ $6; ask first). `--publish` writes `static/benchmark/latest.json`, which the overview page renders.
- After editing the C2i workbook: `.venv/bin/python -m agents.audit.workbook` rewrites `jobs/college-audit/fields.json` and `colleges.csv`.
- Outputs go to `results/runs/<ts>_<job>/` and `results/benchmark/<ts>/`. Both are gitignored.

## Hosted demo (Vercel, bring your own key)

- Deploy: `scripts/deploy_vercel.sh` builds an allow-listed staging dir (it copies `jobs/` whole) with `requirements.txt` and `deploy/vercel.json`, then runs `vercel deploy --prod`. `STAGE_ONLY=1` builds the staging dir and prints its path without deploying. Test that bundle in a fresh venv built from `requirements.txt` before a deploy. The project is not Git-connected, so pushing does not redeploy. Set `VERCEL_SCOPE` only for the first link.
- Hosted mode means `VERCEL=1`, or `AUTO_DATA_HOSTED=1` to test it locally. Rules in hosted mode:
  - Visitor keys come only from the `X-Auto-Data-Keys` header. Server env and AWS credentials are never used.
  - "Your own job" configs are parsed with `ast` (`parse_config_source`) and are never executed. Jobs from a request are data only: they can't name checks or read server files.
  - Runs are capped by job kind (`HOSTED_MAX_ROWS`: 3 rows, 1 college for the audit) and must finish inside `HOSTED_DEADLINE_S` (240 s).
  - Results go to browser downloads only.
- Keep these rules intact when you touch `core/llm.py`, `agents/setup/`, `agents/harness/jobs.py` or `app.py`.

## Testing

- `.venv/bin/python -m unittest discover -s tests -v`: stdlib `unittest`, offline, with fake LLM and search clients (`test_harness`, `test_jobs`, `test_setup`).
- Smoke checks that have been used:
  - Flask `app.test_client()` over every route, locally and with `AUTO_DATA_HOSTED=1`;
  - `STAGE_ONLY=1 scripts/deploy_vercel.sh`, then the same checks inside the staged bundle;
  - a 1–3 row run on a cheap model (about $0.01 per faculty row on Claude Haiku);
  - browser checks at 1440px and 375px (no horizontal overflow, no console errors).
- Accuracy is noisy between runs because search results change. Report it as "N of M fields correct", not a bare percentage.

## Conventions

- Commits:
  - Make granular commits split by meaning.
  - Use conventional messages with a scope, e.g. `feat(jobs): …`, `fix(deploy): …`, `docs: …`.
  - The user is the only author. No Co-Authored-By trailer.
- Branches:
  - Feature work goes on its own branch or worktree (`.claude/worktrees/`).
  - Never merge to `main` or push without asking.
  - Several sessions may edit this repo at the same time. Check `git status` and `git log` before committing, and message the other session before touching a branch it works on.
  - Before deleting a merged branch, `git fetch` and confirm its local and remote tips are in `main`: another session may have pushed after the merge.
- Never commit `.env` or `results/`. Never paste a `pip freeze` of the working venv into `requirements.txt`: it picks up leftovers. Pin from a fresh venv.
- UI:
  - `static/css/auto-data.css` styles the Try page only (same Glacier palette, top bar and 720 px column as the overview). Shared JS is `window.AutoData` (`static/js/auto-data.js`), loaded without `defer`.
  - User-facing words on both pages: "study" (a job), "columns to fill" (fields), "hand-collected answers" (answer key), "Your own spreadsheet" (the custom job). No " · " separators, no mono uppercase labels, no colons except before a list.
  - Every scraped or LLM value put into `innerHTML` goes through `AutoData.esc()`. Links are built only through `AutoData.safeUrl()`.
  - Load assets with `url_for('static', ...)`.
  - The overview page (the blog post) renders the latest published benchmark (`static/benchmark/latest.json`); `docs/research-log.md` keeps every dated run.
  - The overview has its own styles in `templates/overview.html` (Glacier: #0A1620, #2F7F8C, #E6F0F1 on white; sizes after Distill and LessWrong) and does not load `auto-data.css`. No text under 13 px.
  - The README shows the overview's two figures from `docs/img/`. After a new `--publish`, rebuild them with `python scripts/readme_figures.py` (needs Playwright and the app running).
- Prices in `core/llm.py` cite their source and date. Bedrock Claude prices are marked as inferred.
- Ask before spending money (large runs, benchmarks) and before public changes (deploys, Vercel project names, repo renames).

## Gotchas

- `load_dotenv()` can't find `.env` when a script is piped through stdin, or when run from a worktree (`.env` is only in the main checkout). Pass the path.
- macOS has no `timeout`, and `sed -i` needs the BSD form `sed -i ''`.
- Some sites (e.g. amherst.edu) return 403/405 to the page fetcher. Don't spoof user agents; the agent relies on search snippets.
- CSVs exported from Excel start with a byte-order mark. The job loader reads them as `utf-8-sig`; do the same in any new CSV code.
