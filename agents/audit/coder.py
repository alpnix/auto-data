"""
Audit agent: codes one college by browsing its official admissions and aid sites with Claude,
following the C2i Selective College Access coding instructions.

One conversation per college, as the workbook's Read Me prescribes:
  system   the full coding instructions (data/college_audit/instructions.md) + a short run header
  user     the college's prefilled row, asking for the Section 10 JSON object
  tools    Anthropic's server-side web_search and web_fetch (they run on Anthropic's servers,
           so there is no tool code here); fetched page text is kept for quote checking

Components:
  AuditCoder.code_college   browse -> parse JSON -> one repair round for format errors ->
                            evidence QA -> final row + usage
  parse_json_object         last top-level {...} in the model's text
"""

import json
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional

import anthropic
from dotenv import load_dotenv

from agents.audit.validate import evidence_flags, format_errors

load_dotenv()

DEFAULT_MODEL = "claude-haiku-5-5"
# Basic tool versions: the dynamic-filtering _20260209 versions are not available on Haiku.
WEB_SEARCH = {"type": "web_search_20250305", "name": "web_search", "max_uses": 12}
WEB_FETCH = {"type": "web_fetch_20250910", "name": "web_fetch", "max_uses": 30,
             "max_content_tokens": 6000}   # caps each page; keeps the context (and the bill) small
MAX_TOKENS = 32000
MAX_CONTINUATIONS = 6   # pause_turn resumes per college (each one is a new, full-context request)
MAX_REPAIRS = 1


@dataclass
class CollegeResult:
    row: Dict
    pages: Dict[str, str] = field(default_factory=dict)   # url -> text (requested and final URLs, for QA)
    consulted: List[str] = field(default_factory=list)    # final URL of each successful fetch, in order
    usage: Dict[str, int] = field(default_factory=lambda: {
        "requests": 0, "input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0, "web_search_requests": 0, "web_fetch_requests": 0})
    error: Optional[str] = None
    qa_flags: List[str] = field(default_factory=list)
    format_errors: List[str] = field(default_factory=list)


def parse_json_object(text: str) -> Optional[Dict]:
    """The last top-level JSON object in the text (code fences and prose around it are ignored)."""
    text = re.sub(r"```(?:json)?", "", text)
    depth, start, last = 0, None, None
    for i, ch in enumerate(text):
        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0:
                last = text[start:i + 1]
    try:
        return json.loads(last) if last else None
    except json.JSONDecodeError:
        return None


class AuditCoder:
    def __init__(self, instructions_path: Path, field_keys: List[str], allowed: Dict[str, List[str]],
                 model: str = DEFAULT_MODEL, effort: str = "medium"):
        self.client = anthropic.Anthropic()
        self.model, self.effort = model, effort
        self.field_keys, self.allowed = field_keys, allowed
        self.coder_label = f"LLM: {model}"
        self.today = date.today().isoformat()
        header = (
            "\n\n---\n\n## Run details (from the application)\n\n"
            "- You have a live browser in the form of two tools: `web_search` (web search) and "
            "`web_fetch` (open a URL and read its text). Opening a page means fetching it with `web_fetch`; "
            "search result snippets alone do not count as opened pages.\n"
            f"- `coder` = `{self.coder_label}`; `audit_date` = `{self.today}`.\n"
            "- `pages_consulted` is filled in by the application from your actual `web_fetch` calls.\n"
            "- When you finish, reply with only the Section 10 JSON object, all values as strings."
        )
        # Instructions first and identical for every college, so the prefix is cached across the run.
        self.system = [{"type": "text", "text": instructions_path.read_text() + header,
                        "cache_control": {"type": "ephemeral"}}]

    # ── one API round, resuming pause_turn ───────────────────────────────────

    def _run(self, messages: List[Dict], result: CollegeResult) -> anthropic.types.Message:
        for _ in range(MAX_CONTINUATIONS + 1):
            with self.client.messages.stream(
                model=self.model, max_tokens=MAX_TOKENS, system=self.system,
                tools=[WEB_SEARCH, WEB_FETCH], messages=messages,
                output_config={"effort": self.effort},
            ) as stream:
                response = stream.get_final_message()
            self._record(response, result)
            messages.append({"role": "assistant", "content": response.content})
            if response.stop_reason != "pause_turn":
                return response
        return response

    @staticmethod
    def _record(response, result: CollegeResult):
        u, total = response.usage, result.usage
        total["requests"] += 1
        for key in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
            total[key] += getattr(u, key, 0) or 0
        if u.server_tool_use:
            total["web_search_requests"] += u.server_tool_use.web_search_requests or 0
            total["web_fetch_requests"] += getattr(u.server_tool_use, "web_fetch_requests", 0) or 0
        requested = {b.id: (b.input or {}).get("url") for b in response.content
                     if b.type == "server_tool_use" and b.name == "web_fetch"}
        for block in response.content:
            if block.type == "web_fetch_tool_result" and block.content.type == "web_fetch_result":
                source = block.content.content.source
                text = source.data if source.type == "text" else ""
                if block.content.url not in result.consulted:
                    result.consulted.append(block.content.url)
                # Register under the requested URL too, in case the fetch followed a redirect.
                for url in {block.content.url, requested.get(block.tool_use_id)} - {None}:
                    result.pages[url] = text

    # ── public ───────────────────────────────────────────────────────────────

    def code_college(self, college: Dict) -> CollegeResult:
        result = CollegeResult(row={})
        self._consulted = result.consulted
        task = ("Code this college following the instructions. Prefilled row:\n"
                + json.dumps(college, indent=2)
                + "\n\nWork through the search protocol, then reply with only the Section 10 JSON object.")
        messages = [{"role": "user", "content": task}]
        try:
            response = self._run(messages, result)
            for attempt in range(MAX_REPAIRS + 1):
                if response.stop_reason == "refusal":
                    result.error = "Model declined the request (stop_reason=refusal)"
                    return result
                text = "".join(b.text for b in response.content if b.type == "text")
                row = parse_json_object(text)
                errors = (["Reply did not contain a parseable JSON object."] if row is None
                          else format_errors(self._normalise(row, college), self.field_keys, self.allowed))
                if not errors or attempt == MAX_REPAIRS:
                    break
                messages.append({"role": "user", "content":
                                 "Your JSON breaks these rules. Fix them (search more only if needed) and reply "
                                 "with only the corrected JSON object:\n- " + "\n- ".join(errors)})
                response = self._run(messages, result)
        except anthropic.APIError as e:
            result.error = f"{type(e).__name__}: {getattr(e, 'message', e)}"
            return result

        if row is None:
            result.error = "No parseable JSON after repair"
            return result
        row = self._normalise(row, college)
        result.format_errors = errors
        result.qa_flags = evidence_flags(row, result.pages)
        problems = result.qa_flags + [f"[QA] Format: {e}" for e in errors]
        if problems:
            if row.get("coding_status") == "Complete":
                row["coding_status"] = "Needs review"
            notes = "" if row.get("notes") in (None, "", "N/A") else row["notes"] + " "
            row["notes"] = notes + " ".join(problems)
        result.row = row
        return result

    def _normalise(self, row: Dict, college: Dict) -> Dict:
        """Strings only, one line per field, prefilled identity restored, run metadata set."""
        clean = {k: " ".join(str(v).split()) if v is not None else "" for k, v in row.items()}
        clean.update({k: college[k] for k in ("institution_id", "institution_name", "state")})
        clean["coder"], clean["audit_date"] = self.coder_label, self.today
        clean["pages_consulted"] = "; ".join(self._consulted) or "N/A"   # from the fetch log, never the model
        return clean
