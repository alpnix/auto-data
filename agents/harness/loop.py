"""
The shared data-agent loop: research one entity in rounds until confident or out of budget.

Each round:
  1. run the searches and open the URLs asked for (round 1: the task's seed searches and URLs)
  2. send the model the entity, the fields, its best answers so far, this round's search
     results and the text of the pages opened this round
  3. the model replies with one JSON object: answers, a confidence per field, and next steps
     {"answers": {...}, "confidence": {...}, "next": {"queries": [...], "urls": [...]}}
  4. merge (a field keeps its most confident value; "not found" never replaces a real value)
  5. stop when every required field is settled (confidence ≥ 0.9; a "not found" answer only from
     round 2 on; audit: every quote/URL checks out against fetched pages), or when the rounds,
     pages or cost budget runs out, or when the model asks for nothing new, or (web app) when
     another round would not finish before the caller's deadline.

Code does all searching and fetching, so every model gets identical tools and budgets.
Callers follow a run through `log` (one line per round, for terminals) and `on_round` (a dict
per round: what was searched and opened, the answers so far, cost; the web app streams these).
"""

import json
import re
import time
from typing import Callable, Dict, List, Optional, Tuple

from agents.harness.task import Task, is_missing
from agents.harness.tools import WebTools
from core.llm import estimate_cost

CONFIDENT = 0.9   # 2026-11-29: was 0.8; the two gave the same results (docs/research-log.md)

PROTOCOL = """

---

## How this run works (from the application)

You research ONE entity in rounds. You cannot browse yourself. Each round the application gives you
the fields to fill, your best answers so far (with confidence), this round's web search results
(title, URL, snippet) and the full text of the pages it opened for you this round. You then ask for
what you want next.

Reply with ONLY one JSON object, no prose before or after it:
{"answers": {"<field key>": "<value>", ...}, "confidence": {"<field key>": 0.0-1.0, ...},
 "next": {"queries": ["web searches to run next"], "urls": ["URLs to open next"]}}

- Include every field key in "answers" and "confidence", even ones you are not sure about yet.
- Values come only from the pages and snippets shown to you in this run, never from memory.
- Confidence: 1.0 = stated explicitly on a page you have read; 0.7 = strongly implied; 0.4 = a
  guess; 0.0 = not found yet. For something that may not exist, give the "not found" value and a
  confidence that reflects how thoroughly you have looked for it.
- URLs you cite must be pages you were shown in full, or ask to open them in "next".
- In "next", ask for at most {queries} searches and {urls} URLs. Leave both lists empty when every
  field is confident."""


def _is_settled(task: Task, answers: Dict, confidence: Dict, round_no: int) -> bool:
    for f in task.fields:
        if not f.required:
            continue
        value, conf = answers.get(f.key), confidence.get(f.key, 0.0)
        if value is None or conf < CONFIDENT:
            return False
        if is_missing(value) and round_no < 2:
            return False
    return True


def merge(answers: Dict, confidence: Dict, new_answers: Dict, new_conf: Dict, keys: List[str]):
    """Keep each field's most confident value; a "not found" value never replaces a real one."""
    for k in keys:
        if k not in new_answers:
            continue
        value, given_conf = new_answers[k], new_conf.get(k, 0.0)
        # Some models echo the "[value, confidence]" pairs they were shown; unpack them.
        if isinstance(value, list) and len(value) == 2 and isinstance(value[1], (int, float)) and k not in new_conf:
            value, given_conf = value
        if isinstance(value, (list, dict)):
            value = "; ".join(map(str, value)) if isinstance(value, list) else json.dumps(value)
        try:
            conf = max(0.0, min(1.0, float(given_conf)))
        except (TypeError, ValueError):
            conf = 0.0
        old = answers.get(k)
        if old is None or (not (is_missing(value) and not is_missing(old)) and conf >= confidence.get(k, 0.0)):
            answers[k], confidence[k] = str(value), conf


def _round_prompt(task: Task, entity: Dict, round_no: int, answers: Dict, confidence: Dict,
                  hits: List[Dict], new_pages: Dict[str, str], earlier: List[str]) -> str:
    b = task.budget
    lines = [f"ROUND {round_no} of {b.max_rounds}.", "", "ENTITY:", json.dumps(entity, ensure_ascii=False), "", "FIELDS:"]
    for f in task.fields:
        allowed = f" | allowed: {' · '.join(f.allowed)}" if f.allowed else ""
        lines.append(f"- {f.key}: {f.description}{allowed}")
    so_far = {"answers": answers, "confidence": {k: confidence.get(k, 0.0) for k in answers}}
    lines += ["", "YOUR ANSWERS SO FAR (same shape as your reply; keep or improve them):",
              json.dumps(so_far, ensure_ascii=False) if answers else "none yet"]
    if earlier:
        lines += ["", "PAGES OPENED IN EARLIER ROUNDS (already read; their text is not repeated):"] + earlier
    lines += ["", "SEARCH RESULTS THIS ROUND:"]
    lines += [f"- {h['title']} | {h['url']} | {h['snippet']}" for h in hits] or ["(none)"]
    lines += ["", "PAGES OPENED THIS ROUND:"]
    share = b.chars_per_round // max(1, len(new_pages))
    for url, text in new_pages.items():
        lines += [f"=== {url} ===", text[: min(b.chars_per_page, share)], ""]
    if not new_pages:
        lines.append("(none)")
    return "\n".join(lines)


def _json_objects(text: str) -> List[Dict]:
    """Every top-level JSON object in the text, in order (code fences and prose are ignored)."""
    text = re.sub(r"```(?:json)?", "", text or "")
    out, depth, start, in_str, escape = [], 0, None, False, False
    for i, ch in enumerate(text):
        if in_str:
            in_str = not (ch == '"' and not escape)
            escape = ch == "\\" and not escape
            continue
        if ch == '"' and depth:
            in_str = True
        elif ch == "{":
            start = i if depth == 0 else start
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0:
                try:
                    obj = json.loads(text[start:i + 1])
                    if isinstance(obj, dict):
                        out.append(obj)
                except json.JSONDecodeError:
                    pass
    return out


def parse_reply(text: str, keys: List[str]) -> Optional[Dict]:
    """The reply object: the last one holding "answers"; else a flat object of field keys
    (some models drop the wrapper), with confidence from "confidence" or "_confidence"."""
    objs = _json_objects(text)
    for obj in reversed(objs):
        if isinstance(obj.get("answers"), dict):
            return obj
    for obj in reversed(objs):
        flat = {k: obj[k] for k in keys if k in obj}
        if flat:
            conf = obj.get("confidence") or obj.get("_confidence") or {}
            return {"answers": flat, "confidence": conf if isinstance(conf, dict) else {}, "next": obj.get("next") or {}}
    return None


def _ask(client, system: str, prompt: str, max_tokens: int, keys: List[str]) -> Tuple[Optional[Dict], str]:
    """One model call; if the reply has no usable JSON object, ask once more. Returns (parsed, raw text)."""
    raw = client.complete(system, prompt, max_tokens)
    parsed = parse_reply(raw, keys)
    if parsed is None:
        raw = client.complete(system, prompt + "\n\nYour previous reply did not contain the JSON object described "
                              "above. Reply with ONLY that JSON object.", max_tokens)
        parsed = parse_reply(raw, keys)
    return parsed, raw


def run_entity(task: Task, entity: Dict, client, model: str, tools: WebTools,
               log: Callable[[str], None] = print, on_round: Optional[Callable[[Dict], None]] = None,
               deadline: Optional[float] = None) -> Dict:
    """Research one entity; returns answers, confidence, stop reason, usage and cost.
    `deadline` (a time.time() value): no new round starts unless it should finish before then."""
    b, keys = task.budget, [f.key for f in task.fields]
    system = task.instructions + PROTOCOL.replace("{queries}", str(b.queries_per_round)).replace("{urls}", str(b.pages_per_round))
    started = time.time()
    answers, confidence = {}, {}
    pages: Dict[str, str] = {}          # url -> text, everything opened for this entity
    consulted: List[str] = []           # opened URLs in order
    tried, searched = set(), set()
    searches = failed_fetches = bad_replies = 0
    rounds_log, stop_reason = [], "budget_rounds"
    queries, urls = task.seed_queries(entity), task.seed_urls(entity)

    def cost_so_far():
        llm = estimate_cost(model, client.usage)
        return None if llm is None else llm + searches * tools.usd_per_search

    round_no = 0
    for round_no in range(1, b.max_rounds + 1):
        if deadline and round_no > 1:
            per_round = (time.time() - started) / (round_no - 1)
            if time.time() + per_round > deadline:
                round_no -= 1
                stop_reason = "time_limit"
                break
        # 1. search, then choose pages: the ones asked for first, then top search hits
        hits = []
        round_queries = [q for q in dict.fromkeys(queries) if q and q not in searched][: b.queries_per_round]
        for q in round_queries:
            searched.add(q)
            searches += 1
            hits += tools.search(q)
        room = min(b.pages_per_round, b.max_pages - len(pages))
        new_pages: Dict[str, str] = {}
        for url in list(dict.fromkeys(list(urls) + [h["url"] for h in hits])):
            if len(new_pages) >= room:
                break
            if not url or url in tried:
                continue
            tried.add(url)
            text = tools.fetch(url)
            if text:
                pages[url] = new_pages[url] = text
                consulted.append(url)
            else:
                failed_fetches += 1

        # 2-3. ask the model
        earlier = [u for u in consulted if u not in new_pages]
        prompt = _round_prompt(task, entity, round_no, answers, confidence, hits, new_pages, earlier)
        parsed, raw = _ask(client, system, prompt, b.max_output_tokens, keys)
        if parsed is None:
            bad_replies += 1
            parsed = {}

        # 4. merge
        merge(answers, confidence, parsed.get("answers") or {}, parsed.get("confidence") or {}, keys)
        nxt = parsed.get("next") or {}
        low = sorted(f.key for f in task.fields if f.required and confidence.get(f.key, 0.0) < CONFIDENT)
        cost = cost_so_far()
        flags = []
        if task.evidence_flags:
            flags = task.evidence_flags({k: answers.get(k, "") for k in keys}, pages)
        # The merged state after each round is kept so a lower stop threshold can be replayed offline.
        rounds_log.append({"round": round_no, "searched": round_queries,
                           "opened": list(new_pages), "low_confidence": low, "reply_ok": bool(parsed),
                           "answers": dict(answers), "confidence": dict(confidence),
                           "evidence_flags": len(flags), "pages_total": len(pages),
                           "cost_usd": cost, "seconds": round(time.time() - started, 1),
                           "raw_reply": (raw or "")[:2000]})
        log(f"    round {round_no}: {len(hits)} hits, {len(new_pages)} pages, {len(low)} fields below {CONFIDENT}")
        if on_round:
            on_round({"round": round_no, "max_rounds": b.max_rounds, "searched": round_queries,
                      "opened": list(new_pages), "low_confidence": low, "reply_ok": bool(parsed),
                      "answers": dict(answers), "confidence": dict(confidence), "cost_usd": cost})

        # 5. stop?
        if _is_settled(task, answers, confidence, round_no) and not flags:
            stop_reason = "confident"
            break
        if cost is not None and cost >= b.max_cost_usd:
            stop_reason = "cost_cap"
            break
        if len(pages) >= b.max_pages:
            stop_reason = "budget_pages"
            break
        queries = [q for q in (nxt.get("queries") or []) if isinstance(q, str)]
        # Also open any URL the model cited but never saw in full, so its evidence can be checked.
        cited = [u for f in task.fields if "url" in f.key for u in str(answers.get(f.key, "")).replace("; ", " ").split()
                 if u.startswith("http")]
        urls = [u for u in (nxt.get("urls") or []) + cited if isinstance(u, str) and u.startswith("http")]
        if not [q for q in queries if q not in searched] and not [u for u in urls if u not in tried]:
            stop_reason = "nothing_left"
            break

    llm_cost = estimate_cost(model, client.usage)
    result = {
        "entity": entity, "entity_id": task.entity_id(entity), "model": model, "task": task.name,
        "answers": answers, "confidence": confidence, "stop_reason": stop_reason, "rounds": round_no,
        "searches": searches, "pages_opened": len(pages), "failed_fetches": failed_fetches,
        "bad_replies": bad_replies, "consulted": consulted, "usage": dict(client.usage),
        "llm_cost_usd": llm_cost, "search_cost_usd": round(searches * tools.usd_per_search, 6),
        "cost_usd": None if llm_cost is None else round(llm_cost + searches * tools.usd_per_search, 6),
        "seconds": round(time.time() - started, 1), "rounds_log": rounds_log,
    }
    if task.finalize:
        result["row"], result["checks"] = task.finalize(entity, answers, pages, consulted, model)
    return result
