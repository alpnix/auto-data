<h1 align="center">auto-data</h1>

<p align="center">Data agents that fill in research spreadsheets from the web, with a source for every answer.<br>Built for C2i, a higher-education research group at Davidson College.</p>

<p align="center">
  <a href="https://auto-data-c2i.vercel.app"><img alt="Blog post" src="https://img.shields.io/badge/blog_post-read-2F7F8C?style=for-the-badge&labelColor=0A1620"></a>
  <a href="https://auto-data-c2i.vercel.app/try"><img alt="Try it" src="https://img.shields.io/badge/demo-try_it-2F7F8C?style=for-the-badge&labelColor=0A1620"></a>
  <a href="docs/research-log.md"><img alt="Research log" src="https://img.shields.io/badge/results-research_log-E6F0F1?style=for-the-badge&labelColor=0A1620"></a>
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-Apache_2.0-E6F0F1?style=for-the-badge&labelColor=0A1620"></a>
</p>

auto-data fills in research spreadsheets with facts from the web, a task that C2i's research assistants do by hand. For each study, they get a list of instructions that says what to collect, for example the COVID policies of each college. They search the web, open the college's own website and check which facts it confirms and which it does not. Then they enter the answers in a Google Form, which feeds an Excel spreadsheet with one row for each college.

This search is repetitive and slow, so we built auto-data to do it alongside the assistants. A team can then test a new data collection idea quickly before it commits money and people, and the assistants get more time for analysis. auto-data gives the same instructions and spreadsheet to a *data agent*, a language model that searches the web and decides what to look up next. The agent fills in each empty cell and records a link to the page that the answer came from, and a person checks the filled spreadsheet at the end. The [blog post](https://auto-data-c2i.vercel.app) describes this exploratory study and its results.

<p align="center"><img src="docs/img/agent-loop.png" alt="The agent loop: instructions and a spreadsheet go in, the agent repeats search, read, fill in and check until it is confident, and a filled sheet with source links comes out." width="100%"></p>

Only the teal step uses the language model, and code does the other steps. The loop repeats until the model reports high confidence for every cell, or until the agent reaches its limit of rounds and cost.

## Results

<p align="center"><img src="docs/img/accuracy-cost.png" alt="Share of answers correct against cost per person for six models." width="100%"></p>

We compared six language models on 20 faculty members against C2i's hand-collected answers, and each model ran once. Claude Opus 5.5 was the most accurate, with 88% of the answers correct for $0.078 per person, while Claude Haiku 5.5 got 84% for $0.0092 per person, about an eighth of the cost. Table 1 in the [blog post](https://auto-data-c2i.vercel.app) has every model, and the [research log](docs/research-log.md) has the results for each field and all earlier runs.

## Quick start

```bash
pip install -r requirements.txt     # Python 3.12
cp .env.example .env                # add your API keys
python app.py                       # web app on http://localhost:8080
python -m agents.run --job faculty --limit 3
```

## Where things are

| Path | What it holds |
|---|---|
| [`docs/setup.md`](docs/setup.md) | API keys, the command line, the hosted demo, models and troubleshooting |
| [`docs/agent.md`](docs/agent.md) | How the loop works, the jobs, scoring and the project layout |
| [`docs/research-log.md`](docs/research-log.md) | Every run, with full tables |
| [`NOTES.md`](NOTES.md) | Design decisions and their reasons |
| [`agents/harness/`](agents/harness/) | The agent loop |
| [`jobs/`](jobs/) | One folder per job. [How to add a job](jobs/README.md) |
| [`agents/bench/`](agents/bench/) | The model comparison |
| `app.py`, [`templates/`](templates/) | The web app and the blog post |

Built for C2i, Davidson College. Apache-2.0 license.
