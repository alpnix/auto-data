# Research log

A dated record of every experiment run for auto-data, newest last. The overview page (`templates/overview.html`) only shows the **latest** benchmark. Older results, trials and dead ends are kept here instead.

Raw outputs live in `results/` (gitignored). The website reads only `static/benchmark/latest.json`, which `python -m agents.bench --task both --publish` overwrites.

---

## 2026-11-24 · First pilot (original pipelines)

Both agents ran end to end for the first time, each on its original code path:
- **Research** used the web app's pipeline: search, scrape, Milvus vector store, then retrieval-augmented extraction.
- **Audit** used the Claude-only command-line agent with Anthropic's server-side web tools.

### Research: 3 Amherst faculty, 27 scored fields per model

| Model | Exact | Correct | Wrong | Blank | Cost / person | Time / person |
|---|---|---|---|---|---|---|
| Claude Haiku 5.5 | 59% (16/27) | 63% (17/27) | 3 | 7 | $0.0047 | 15.8 s |
| Amazon Nova Lite | 48% (13/27) | 56% (15/27) | 8 | 4 | $0.0042 | 16.0 s |

- **The gap is small and unstable.** Haiku led by only 2 fields, and re-running Nova on one professor changed 2 of its 9 answers.
- **The models fail differently.** Haiku left fields blank rather than guessing: 3 wrong answers against Nova's 8.
- **Most of the cost was web search** (about $0.004 per person). The model itself cost $0.0002 (Nova) to $0.0007 (Haiku).
- **Results by field:**
  - Profile link was reliable for both models; email was weak for both.
  - One faculty member's email is masked on the college site.
  - One professor's two departments were listed in swapped order; scoring departments order-free lifts both models by 2 fields.

### Audit: 3 colleges with Claude Haiku 5.5

- All 36 codebook fields were filled for C001–C003, and all 3 colleges were routed to human review.
- The agent opened 34 distinct official pages (8–17 per college) and ran 28 web searches.
- Token cost was about $0.03–$0.15 per college, not counting search fees.

| College | Affordability promise | No-loan | Need-blind | Outreach (FG / LI / RU / RE) | QA flags |
|---|---|---|---|---|---|
| Davidson College | Full cost ≤ $85K income; tuition ≤ $175K | Yes | Yes | Yes / Yes / Yes / Not located | 2 quotes not verbatim |
| Wake Forest University | NC residents: full cost ≤ $100K; tuition ≤ $200K | No | Unclear | Yes / Not located / Not located / Not located | 1 quote not verbatim |
| UNC Chapel Hill | Full cost ≤ $64.3K (family of 4); tuition ≤ $80K | Partial | Not located | Unclear / Yes / Unclear / Not located | None |

The evidence check caught 3 quotes the agent couldn't show word for word on a page it had opened. Those rows were flagged, not silently corrected.

---

## 2026-11-28 · Shared agent loop built

- **Why:** the two agents couldn't be compared across models. The audit agent only works with Claude, and the research pipeline has its own fixed flow.
- **What:** a shared loop (`agents/harness/`) and a benchmark command (`agents/bench/`). Decisions are recorded in `NOTES.md`.
- **How it works:**
  - Code runs the searches and page fetches.
  - Each round, the model returns its answers, a confidence for each field, and the next searches it wants.
  - The loop stops once every field is at least 0.8 confident, or when the budget runs out.
- **Model access:**
  - GPT-6.2 (and the other GPT-5.x and 6.x models) returned "not available for this account" on Bedrock.
  - Real Gemini isn't on Bedrock.
- **Fetching:** amherst.edu returns HTTP 405 to automated page downloads, so research agents work partly from search snippets.

## 2026-11-28 · 13-model trial (3 faculty + Davidson College)

- **Scope:** every model the account could reach, one run each. It cost $2.06 including the reruns below.
- **Parser bug:** the first pass scored gpt-oss and Gemma's audit as empty. After the fix (the loop now takes the JSON object that holds "answers"), those models were re-run.
- **Still failing:** gpt-oss-20b often ends its turn with reasoning only and no answer.
- **"Legacy" errors:** Llama 3.3 70B and Bedrock Claude Sonnet 4.5 failed some calls with Bedrock's "Legacy" access error. Their research rows are incomplete: Sonnet 4.5 has 14/18, Llama 15/18.

### Research: 27 fields per model

| Model | Correct | Exact | Wrong | Blank | Cost / person |
|---|---|---|---|---|---|
| Claude Opus 5.5 | 89% (24/27) | 21 | 3 | 0 | $0.088 |
| Claude Haiku 5.5 | 85% (23/27) | 20 | 3 | 1 | $0.0097 |
| Claude Sonnet 5.5 | 82% (22/27) | 21 | 1 | 4 | $0.017 |
| Nova Pro | 78% (21/27) | 18 | 5 | 1 | $0.0084 |
| DeepSeek V3.2 | 78% (21/27) | 18 | 5 | 1 | $0.014 |
| Claude Haiku 4.5 (Bedrock) | 78% (21/27) | 18 | 3 | 3 | $0.016 |
| Nova Micro | 70% (19/27) | 17 | 6 | 2 | $0.0068 |
| gpt-oss-120b (rerun) | 67% (18/27) | 17 | 4 | 5 | $0.0040 |
| Gemma 3 27B (rerun) | 67% (18/27) | 16 | 7 | 2 | $0.0052 |
| Nova Lite | 67% (18/27) | 15 | 7 | 2 | $0.0072 |
| gpt-oss-20b (rerun) | 19% (5/27) | 4 | 2 | 20 | $0.0037 |

### Audit: Davidson College only, no answer key

- **Cost per college:**
  - $0.010–$0.025 for the Nova, gpt-oss, Gemma and Llama models.
  - $0.04–$0.08 for Haiku 5.5, Nova Pro, Haiku 4.5 and DeepSeek.
  - $0.18–$0.23 for the Sonnets.
  - $0.57 for Opus, which hit the cost cap.
- **Main codes:** nearly every model agreed on affordability "Both", no-loan "Yes" and need-blind "Yes".
- **Status:**
  - Nova Lite, gpt-oss-20b and Llama marked the row Complete.
  - The stronger models marked one item Unclear, which the codebook requires to be "Needs review".
  - This is why the audit is not ranked without an answer key.

**Dropped after this trial:** Bedrock Claude Haiku 4.5, Gemma 3 27B, Nova Lite, Nova Micro and gpt-oss-20b (user's call), plus Llama 3.3 70B and Bedrock Claude Sonnet 4.5 (the "Legacy" errors).

## 2026-11-28 · Six-model comparison (20 faculty + 3 colleges)

This run is what the overview page shows. It cost $5.89.

### Research: 20 Amherst faculty, 177 scored fields per model

| Model | Correct | Exact | Wrong | Blank | Cost / person | Time / person | Rounds |
|---|---|---|---|---|---|---|---|
| Claude Opus 5.5 | 88% (155/177) | 132 | 7 | 15 | $0.078 | 13.7 s | 2.5 |
| Claude Haiku 5.5 | 84% (148/177) | 128 | 11 | 18 | $0.0092 | 15.9 s | 2.8 |
| DeepSeek V3.2 | 81% (144/177) | 126 | 19 | 14 | $0.013 | 16.1 s | 2.25 |
| Claude Sonnet 5.5 | 81% (144/177) | 124 | 9 | 24 | $0.026 | 10.2 s | 1.35 |
| Nova Pro | 76% (134/177) | 112 | 23 | 20 | $0.010 | 10.2 s | 1.65 |
| gpt-oss-120b | 72% (127/177) | 104 | 11 | 39 | $0.0049 | 10.3 s | 1.3 |

#### Correct answers per field

| Field | Opus 5.5 | Haiku 5.5 | DeepSeek V3.2 | Sonnet 5.5 | Nova Pro | gpt-oss-120b |
|---|---|---|---|---|---|---|
| PhD | 20/20 | 19/20 | 18/20 | 19/20 | 18/20 | 18/20 |
| Bachelor's | 16/20 | 17/20 | 18/20 | 17/20 | 15/20 | 16/20 |
| Alum status | 19/20 | 19/20 | 20/20 | 19/20 | 20/20 | 19/20 |
| Email | 13/20 | 14/20 | 14/20 | 3/20 | 11/20 | 4/20 |
| Rank | 19/20 | 18/20 | 11/20 | 19/20 | 8/20 | 11/20 |
| Gender | 19/20 | 14/20 | 18/20 | 20/20 | 16/20 | 18/20 |
| Department 1 | 18/20 | 17/20 | 16/20 | 17/20 | 16/20 | 15/20 |
| Department 2 | 11/17 | 10/17 | 9/17 | 10/17 | 10/17 | 7/17 |
| Profile link | 20/20 | 20/20 | 20/20 | 20/20 | 20/20 | 19/20 |

- PhD, alum status and profile link are easy for every model. Email, rank and the second department separate them.
- A missed email is almost always left blank. Addresses rarely appear in search results, and amherst.edu blocks the page downloads that would show them.
- For rank, several models write "Professor" where the dataset expects "Full".
- Only 17 of the 20 faculty have a second department.

### Audit: Davidson, Wake Forest, UNC Chapel Hill

| Model | Cost / college | Time / college | Rounds | Pages | Data points (3 colleges) | QA flags | Unclear |
|---|---|---|---|---|---|---|---|
| gpt-oss-120b | $0.030 | 50 s | 5.0 | 14.7 | 74 | 17 | 1 |
| Nova Pro | $0.041 | 33 s | 2.0 | 9.3 | 71 | 6 | 1 |
| Claude Haiku 5.5 | $0.041 | 94 s | 5.0 | 20.3 | 81 | 8 | 5 |
| DeepSeek V3.2 | $0.060 | 130 s | 4.0 | 16.0 | 72 | 13 | 5 |
| Claude Sonnet 5.5 | $0.237 | 31 s | 3.3 | 16.0 | 63 | 1 | 2 |
| Claude Opus 5.5 | $0.615 | 69 s | 4.3 | 19.7 | 64 | 6 | 11 |

- All 18 rows ended as "Needs review".
- Opus went over the $0.50 cap. The cap is checked after each round, so the last round can overshoot it.

## 2026-11-29 · Retrieval removed: the agent loop beat the RAG pipeline

The research job used to run a fixed retrieval (RAG) pipeline: search, scrape, store pages in a Milvus vector store, retrieve, then one extraction call per person. The agent loop replaced it in PR #4, and the web app no longer does any retrieval. The same 3 Amherst faculty (Couvares, Del Moral, Dhingra) were run through both with Claude Haiku 5.5 and scored against the same answer key:

| Pipeline | Correct | Exact | Wrong | Blank | Cost / person | Time / person |
|---|---|---|---|---|---|---|
| Retrieval pipeline (2026-11-24 pilot) | 63% (17/27) | 16 | 3 | 7 | $0.0047 | 15.8 s |
| Agent loop, no retrieval (2026-11-28 trial) | 85% (23/27) | 20 | 3 | 1 | $0.0097 | 16.5 s |

- **6 more fields right, all from fewer blanks.** Blanks fell from 7 to 1, and wrong answers stayed at 3. The agent found more; it didn't guess more.
- **Cost:** about half a cent more per person, but twice as much: roughly $0.46 vs $0.96 for all 99 faculty. The agent spends it on more searching and reading (up to 3 rounds) instead of one fixed pass. **Time** was about the same.
- **It holds at a larger sample:** on 20 faculty the agent scored 84% (148/177) with Haiku (six-model comparison above).
- **Why retrieval didn't help:** the pipeline stored each page as one chunk of at most 5,000 characters, so retrieval picked which pages the model saw, not which passages. Re-fetching every page the agents opened showed that only ~1% of wrong research answers could be blamed on page truncation, so there was little for retrieval to fix.
- **Caveats:** one run each, four days apart (search results change between runs), and 27 fields. In the pilot, re-running one professor changed 2 of 9 answers, so a 6-field gap is larger than that noise but isn't a formal test.

## 2026-11-29 · New job: college honor codes (10-college pilot)

- **Data:** C2i's "HC Data Collection" form, with answers on 476 colleges' honor systems; 77 were checked in QA.
- **Job:** `jobs/honor-codes/`, built by `scripts/honor_codes_from_xlsx.py`. Personal data (emails, reviewer names) was removed. It is command-line only (`"web": false`); nothing on the site changed.
- **Answer key:** 8 fields coded conservatively from the free-text answers. Cells are left blank, and not scored, when an answer is ambiguous.
- **Pilot:** 10 QA-checked colleges, chosen at random, with Haiku 5.5 and Sonnet 5.5. Cost $0.98 in total.

| Model | Correct | Wrong | Blank | Cost / college | Time / college | Rounds | Failed page downloads / college |
|---|---|---|---|---|---|---|---|
| Claude Sonnet 5.5 | 48 of 66 | 13 | 5 | $0.082 | 23 s | 3.1 | 6.5 |
| Claude Haiku 5.5 | 46 of 66 | 18 | 2 | $0.016 | 36 s | 3.6 | 8.8 |

Correct answers by field (Haiku / Sonnet):

| Field | Haiku 5.5 | Sonnet 5.5 |
|---|---|---|
| Honor code | 6/7 | 6/7 |
| Honor council | 8/10 | 8/10 |
| Faculty involved | 8/10 | 8/10 |
| Expulsion possible | 6/8 | 7/8 |
| Year adopted | 4/7 | 5/7 |
| Students involved | 7/10 | 6/10 |
| Standard of evidence | 2/4 | 3/4 |
| Staff involved | 5/10 | 5/10 |

- **Accuracy is well below the faculty job's (86%), but much of the gap looks like the key's conventions.** In 13 cases both models gave the same answer and the key said otherwise. For example:
  - **Staff involved (5 cases):** the models count deans and conduct officers as staff taking part; the collectors mostly did not.
  - **Michigan State honor council:** the key says No, both models say Yes.
  - **Bates honor code:** the key says No, both models say Yes.
- **Pages are hard to get:**
  - 7–9 page downloads fail per college.
  - In the first test the agent read Western Michigan's policy while researching Eastern Michigan.
- **Before a bigger run:**
  - have a person check the 13 disagreements, as was done for the faculty key;
  - define "involved" and "honor council" in the instructions to match how the collectors coded them.

