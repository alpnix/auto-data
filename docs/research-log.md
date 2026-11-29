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

## 2026-11-28 · Stop threshold 0.9 instead of 0.8 (six models, same sample)

- **Setup:** the six-model comparison above, rerun with `--confident 0.9`. Same models, 20 faculty, colleges C001–C003, `--workers 6`. Not published to the site. Cost $5.87; raw output in `results/benchmark/20261128_221127_conf0.9/`.
- **Each round's merged answers, confidence, cost and time are now saved in `rounds_log`.** This lets us replay the 0.8 stop inside the 0.9 run and measure the threshold effect with no noise between runs.
- **Result: the threshold changed nothing.**
  - Replay: 0 of 138 entity runs went past the point where 0.8 would have stopped.
  - 5 research runs reached 0.8 on every field but not 0.9. In all 5 the model asked for no more searches or pages, so the loop ended in that same round, labelled `nothing_left` instead of `confident`.
  - 2 audit runs reached 0.8 but also had failed evidence checks, so they would not have stopped at 0.8 either.
- **Why it has no effect:**
  - The threshold is a stopping rule in our code; the model is never told the number.
  - Most runs end because the model stops asking for searches (about 90% of research stops at either threshold).
  - DeepSeek V3.2 and Nova Pro never gave a confidence between 0.8 and 0.9 in the 0.8 run.
- **Differences between the two whole runs are noise (search results and sampling), not the threshold:**

| Model | Correct, 0.8 → 0.9 | Cost / person | Time / person | Rounds |
|---|---|---|---|---|
| Claude Opus 5.5 | 155 → 156 of 177 | $0.078 → $0.071 | 13.7 → 11.9 s | 2.5 → 2.35 |
| Claude Haiku 5.5 | 148 → 153 of 177 | $0.0092 → $0.0085 | 15.9 → 14.7 s | 2.8 → 2.6 |
| DeepSeek V3.2 | 144 → 141 of 177 | $0.013 → $0.014 | 16.1 → 21.3 s | 2.25 → 2.45 |
| Claude Sonnet 5.5 | 144 → 140 of 177 | $0.026 → $0.024 | 10.2 → 9.4 s | 1.35 → 1.15 |
| Nova Pro | 134 → 129 of 177 | $0.010 → $0.0098 | 10.2 → 9.3 s | 1.65 → 1.5 |
| gpt-oss-120b | 127 → 128 of 177 | $0.0049 → $0.0049 | 10.3 → 9.7 s | 1.3 → 1.3 |

- **The audit moved more between runs, also as noise:**
  - Sonnet: $0.24 → $0.31 per college; Unclear 2 → 7.
  - Opus: Unclear 11 → 1, QA flags 6 → 0. It hit the cost cap on all 3 colleges in both runs.
- **Takeaway:** run-to-run noise is about ±5 fields of 177 per model, so the Haiku/DeepSeek/Sonnet ordering isn't stable. To make the threshold matter, tell the model the number in `PROTOCOL`. That is a separate experiment.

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

## 2026-11-29 · What the scores hide (analysis of the two six-model runs, no new spend)

A closer look at the 240 research runs from the 0.8 and 0.9 runs above (6 models × 20 faculty × 2 runs): what confidence means, and which "wrong" answers are really the models failing.

### Confidence vs. accuracy

- **The stop threshold almost never decides anything.**
  - Only 9 of 240 runs finished with every field at 0.9 or above; 70 finished with 5 or more fields below 0.9.
  - 218 of 240 ended because the model asked for no more searches (`nothing_left`).
  - That's why raising the bar to 0.9, or 0.95, changes nothing: the threshold only matters once the loop enforces it.
- **How well stated confidence predicts a correct answer depends on the model.** Accuracy of the final answer at each confidence level:

| Model | Below 0.8 | 0.8–0.89 | 0.9–0.99 | 1.0 |
|---|---|---|---|---|
| Claude Opus 5.5 | 46% | 90% | 99% | 100% |
| Claude Haiku 5.5 | 52% | 93% | 98% | 100% |
| Claude Sonnet 5.5 | 37% | 88% | 99% | 100% |
| gpt-oss-120b | 29% | 75% | 88% | 96% |
| DeepSeek V3.2 | 54% | – | – | 87% |
| Nova Pro | 43% | – | – | 83% |

- **Claude:** confidence is well calibrated. Answers at 0.9 or above are right about 99% of the time.
- **gpt-oss:** graded and in the right order, but less accurate at each level.
- **DeepSeek and Nova Pro:** they only ever say 1.0 or something below 0.8, and their 1.0s are wrong 13–17% of the time. For them confidence works as a yes/no flag, not a dial.
- **Where the room is:** answers below 0.8 are right only about 45% of the time. Those are the fields where more research should pay off, but the model chooses to stop. The next experiment should make the loop push on them; a higher threshold won't.
- **Cost of enforcing 0.9:** research is capped at 3 rounds per person, so the worst case adds at most one or two rounds:
  - Haiku: +$0.001 per person, since it already uses 2.7 rounds.
  - Opus: +$0.018.
  - Sonnet: +$0.035, more than doubling its cost.

### Email: Sonnet is the strictest rule-follower, not the weakest model

- Email scores in the 0.8 run: Opus 13/20, Haiku 14/20, DeepSeek 14/20, Nova Pro 11/20, **Sonnet 3/20**, gpt-oss 4/20.
- **Every email in the answer key is the profile-URL ending plus `@amherst.edu`.** For example, `.../facstaff/fgcouvares` gives `fgcouvares@amherst.edu`. This holds for all 20 people.
- **Amherst's profile pages refuse our page fetcher (HTTP 405),** so the models almost never read a page that shows an address.
- **Haiku, Opus and DeepSeek appear to build the address from the URL pattern:**
  - Haiku usually rates these 0.8–0.9 and Opus 0.4–0.95, which looks like inference rather than reading.
  - DeepSeek rates them 1.0, which is overconfident.
- **Sonnet and gpt-oss refuse to.**
  - The instructions say to write "Not available" for anything the sources don't state, and Sonnet applies that literally.
  - Sonnet got exactly the 3 people every model got right, presumably the ones whose address appeared in a search result.
  - For the other 17 it answered "Not available" at 0.0 confidence.
- **Opus vs. Haiku (13 vs. 14) is inconsistency, not skill.** Opus inferred some addresses and not others.
- **Caveat:** search snippets aren't saved, so which emails were inferred is strong circumstantial evidence, not proof.
- **Decision:** leave the email rule as it is. How strictly a model reads "only what the sources state" is itself worth measuring.

### Rank: mostly vocabulary, plus a possibly out-of-date answer key

67 of the 240 rank answers were scored wrong:

| Cause | Misses | Models |
|---|---|---|
| Wrote "Professor" where the key says "Full" | 41 | Nova Pro 18, DeepSeek 15, gpt-oss 8; **no Claude model** |
| Jerome Himmelstein: "Emeritus" vs. the key's "Full" | 7 | 6 of 6 models |
| Truly wrong | 15 | mixed |
| Blank | 3 | |

- **"Professor" is an instruction-following failure, not a scoring bug.** The field description lists the allowed values (Assistant, Associate, Full, Emeritus, Lecturer); the Claude models used them and the other three didn't. The fix is to make rank a coded field whose allowed values are enforced, not to loosen the scoring.
- **Kiara Vigil:** all three Claude models say "Full" where the key says "Associate". When every strong model disagrees with the key, the key may be out of date. See the checks below.

### Departments: mostly the answer key's conventions

Department 2 misses in the 0.8 run (17 scored per model), split into misses caused by the conventions below and genuine failures. Fong is left out of both because it's unclear what the right answer is:

| Model | Misses | Caused by the key's conventions | Real failures |
|---|---|---|---|
| Opus 5.5 | 6 | 5 | 0 |
| Sonnet 5.5 | 7 | 6 | 0 |
| Haiku 5.5 | 7 | 4 | 2, several departments in one field |
| DeepSeek V3.2 | 8 | 5 | 2 |
| Nova Pro | 7 | 3 | 3, blanks that other models found |
| gpt-oss-120b | 10 | 3 | about 6, blanks or departments crammed into Department 1 |

- **Order isn't defined.** Every model, in both runs, listed Francis Couvares as History / American Studies; the key has American Studies / History.
- **The key splits a combined department into disciplines.** Amherst's department is "Anthropology and Sociology". The key codes Gewertz and Nguyen as Anthropology / Sociology and Himmelstein as Sociology / Anthropology. Models report the real department name and leave Department 2 blank.
- **It's not defined which affiliations count.** All 6 models give Pawan Dhingra's Department 2 as Anthropology and Sociology (Haiku adds "contributing faculty"); the key says Education Studies.
- **Vanessa Fong** is genuinely unclear; every model answered differently.
- **So for the Claude models, Department 2 is almost entirely the key's conventions;** Nova Pro and gpt-oss genuinely fail on it.

### Scoring change: Department 1 and Department 2 are scored as a pair, in any order

- A job can now list fields whose order doesn't matter (`"score_unordered": [["department_1", "department_2"]]` in `jobs/faculty/job.json`). The shared evaluator pairs the answers with the known values in whichever order matches best.
- **It stays strict:**
  - Each known department must still be found once. The same department written twice counts once.
  - Wrong or missing departments still count as wrong.
  - Only fields that have a known value are re-paired, so an extra department can't stand in for one the key doesn't have.
  - Matching still uses the existing exact or token-F1 rule.
- **Both saved runs were rescored offline** with `python -m agents.bench --rescore <run>`. No model calls were made, and the old summaries are kept as `summary.prev.json`. With the rule switched off, today's scorer reproduces all 12 original totals exactly.

| Model | 0.8 run, before → after | 0.9 run, before → after |
|---|---|---|
| Claude Opus 5.5 | 155 → 158 of 177 | 156 → 159 |
| Claude Haiku 5.5 | 148 → 152 | 153 → 157 |
| Claude Sonnet 5.5 | 144 → 149 | 140 → 143 |
| DeepSeek V3.2 | 144 → 147 | 141 → 146 |
| Nova Pro | 134 → 137 | 129 → 133 |
| gpt-oss-120b | 127 → 130 | 128 → 132 |

- Couvares accounts for +2 per model.
- The rest comes from Vanessa Fong, Gabriel Arboleda, Dwight Carey and Li Zhang: in each case a model named one of the key's departments in the other field.
- The order of the models doesn't change in either run.
- **Not yet changed:** the published site snapshot (`static/benchmark/latest.json`) still shows the old scoring.

### Answer-key entries checked by hand (2026-11-29)

These are the entries where several models agreed against the key. The user checked each one:

| Person | Field | Key said | Verdict | Key now |
|---|---|---|---|---|
| Kiara Vigil | Rank | Associate | She is now a full professor; the key was out of date | **Full** |
| Jerome Himmelstein | Rank | Full | He is Professor Emeritus; the key was out of date | **Emeritus** |
| Pawan Dhingra | Department 2 | Education Studies | **The key is right.** All 6 models were wrong (Anthropology and Sociology) | unchanged |
| Vanessa Fong | Departments, Rank | Asian Studies / Anthropology, Full | **The key is right.** All 6 models missed at least one department; DeepSeek and Nova Pro were wrong on rank | unchanged |

- The two corrections are in `jobs/faculty/faculty_dataset_100.csv`. Both saved runs were rescored again.
- **The out-of-date key had been rewarding out-of-date answers.**
  - In the 0.8 run, DeepSeek, Nova Pro and gpt-oss all said Vigil was "Associate", matching the old key, so they lose that point now.
  - The Claude models had her current rank and gain it.
- This is the first sign that the stronger models find newer sources, and that a key which "agrees with the models" can be agreeing with stale web pages.

Correct fields out of 177, at each step:

| Model | 0.8 run: original → departments as a pair → key corrected | 0.9 run: same steps | Wrong / blank in the 0.8 run, now |
|---|---|---|---|
| Claude Opus 5.5 | 155 → 158 → **158** | 156 → 159 → **161** | 4 / 15 |
| Claude Haiku 5.5 | 148 → 152 → **154** | 153 → 157 → **157** | 5 / 18 |
| Claude Sonnet 5.5 | 144 → 149 → **149** | 140 → 143 → **145** | 4 / 24 |
| DeepSeek V3.2 | 144 → 147 → **146** | 141 → 146 → **146** | 17 / 14 |
| Nova Pro | 134 → 137 → **136** | 129 → 133 → **133** | 21 / 20 |
| gpt-oss-120b | 127 → 130 → **128** | 128 → 132 → **132** | 10 / 39 |

- **The Claude models are now wrong on only 2–5 fields of 177. Almost all their misses are blanks.**
  - Sonnet's 24 blanks are mostly emails it wouldn't infer.
  - So among the Claude models, the remaining accuracy gap is mostly about how much each one is willing to fill in, not about getting things wrong.
- DeepSeek and Nova Pro are wrong 4–5× as often as the Claude models.

**Rules the key follows, still to be written into the task instructions:**
- What makes a department "Department 1".
- That combined departments like "Anthropology and Sociology" are coded as separate disciplines.
- That only formal appointments count as departments. Dhingra's key entry suggests contributing affiliations don't.
- What date the key describes.

**Decision (2026-11-29):** the stop threshold is now 0.9 in code, and the rescored 0.9 run is the basis for the site's accuracy and cost figures. The overview's graphs and write-up will be updated from it in a later pass (NOTES.md #24).

## 2026-11-29 · Six-model benchmark with the current settings (published)

- **Setup:** the same 6 models, 20 faculty and colleges C001–C003, `--workers 6`, with:
  - a stop threshold of 0.9;
  - Department 1 and 2 scored as a pair;
  - the corrected answer key.
- **Cost and output:** $5.95 and no errors. Raw output is in `results/benchmark/20261129_023619_v3/`.
- **Published:** this run is now on the overview page, including the new Fig 4 (confidence vs. accuracy).

### Research: 20 faculty, 177 scored fields per model

| Model | Correct | Wrong | Blank | Cost / person | Time / person | Rounds |
|---|---|---|---|---|---|---|
| Claude Opus 5.5 | 153 (86%) | 3 | 21 | $0.073 | 12.5 s | 2.2 |
| Claude Sonnet 5.5 | 150 (85%) | 2 | 25 | $0.025 | 8.3 s | 1.2 |
| DeepSeek V3.2 | 147 (83%) | 16 | 14 | $0.014 | 18.8 s | 2.5 |
| Claude Haiku 5.5 | 146 (82%) | 10 | 21 | $0.0088 | 17.1 s | 2.75 |
| Nova Pro | 140 (79%) | 19 | 18 | $0.0099 | 8.4 s | 1.45 |
| gpt-oss-120b | 101 (57%) | 9 | 67 | $0.0045 | 8.3 s | 1.15 |

### Three runs of the same comparison, all scored by today's rules

Correct fields out of 177:

| Model | 0.8 run (Nov 28) | 0.9 run (Nov 28) | This run | Spread |
|---|---|---|---|---|
| Claude Opus 5.5 | 158 | 161 | 153 | 8 |
| Claude Haiku 5.5 | 154 | 157 | 146 | 11 |
| Claude Sonnet 5.5 | 149 | 145 | 150 | 5 |
| DeepSeek V3.2 | 146 | 146 | 147 | 1 |
| Nova Pro | 136 | 133 | 140 | 7 |
| gpt-oss-120b | 128 | 132 | 101 | 31 |

- **The order of the top four (Opus, Sonnet, DeepSeek, Haiku) changes from run to run.** Only "Claude and DeepSeek above Nova Pro, then gpt-oss" holds every time.
- **gpt-oss-120b is erratic.**
  - In this run it averaged 1.15 rounds and returned 3 of 20 rows almost entirely blank, with 1 unparseable reply.
  - Same model and same settings as the 132-field run.
- **Haiku 5.5's 10 wrong answers include 3 right values with notes written into the cell,** e.g. "Henan Normal University (B.A., Public Policy and Administration, 2009, per Amherst profile snippet)".
  - These stay wrong: the cell isn't usable as data.
  - Haiku also called Deborah Gewertz "Emeritus". Every other model, in all three runs, said Full, so this is Haiku's error, not the key's.

### Calibration in this run (Fig 4)

| Model | Below 0.8 | 0.8–0.89 | 0.9–0.99 | 1.0 |
|---|---|---|---|---|
| Claude Opus 5.5 | 9/32 | 39/39 | 75/76 | 30/30 |
| Claude Haiku 5.5 | 17/45 | 42/43 | 87/89 | – |
| Claude Sonnet 5.5 | 19/45 | 43/44 | 77/77 | 11/11 |
| DeepSeek V3.2 | 23/40 | – | – | 124/137 |
| Nova Pro | 20/38 | – | – | 120/139 |
| gpt-oss-120b | 9/77 | 2/4 | 18/20 | 72/76 |

- This matches the earlier two runs:
  - Claude's answers at 0.8 or above are right 98–99% of the time.
  - DeepSeek and Nova Pro report only 1.0 or something below 0.8.
- 114 of 120 research rows stopped because the model asked for nothing more.

### Audit: Davidson, Wake Forest, UNC Chapel Hill

- All 18 rows ended as "Needs review", as before.
- **Cost per college:** gpt-oss $0.030, Haiku $0.041, Nova Pro $0.044, DeepSeek $0.053, Sonnet $0.31, Opus $0.61.
- Opus hit the $0.50 cap on all 3 colleges again.

