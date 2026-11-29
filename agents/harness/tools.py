"""
Web tools for the harness: search (Serper) and fetch (requests + BeautifulSoup).

One WebTools instance is shared by every model in a benchmark run and caches both calls, so
every model sees the same results for the same query or URL (a fairer comparison, and cheaper).
Each model is still charged for its own searches in the cost estimate; see loop.py.

The fetcher keeps up to 20,000 characters of visible text per page (the research pipeline keeps
5,000), because the audit needs whole policy pages and checks quotes against them.
"""

import os
from typing import Dict, List, Optional

import requests
from bs4 import BeautifulSoup

from core.llm import get_key

SERPER_USD_PER_CREDIT = 0.001   # same list price as agents/research/pipeline.py

SKIP_EXTENSIONS = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".zip", ".gz", ".jpg",
                   ".jpeg", ".png", ".gif", ".svg", ".mp3", ".mp4", ".css", ".js", ".json", ".xml", ".csv")


class WebTools:
    def __init__(self, keys: Optional[Dict] = None, results_per_query: int = 5, max_chars: int = 20_000):
        self.serper_key = get_key("SERPER_API_KEY", keys) or os.getenv("SERPER")
        self.results_per_query = results_per_query
        self.max_chars = max_chars
        self._search_cache: Dict[str, List[Dict]] = {}
        self._fetch_cache: Dict[str, Optional[str]] = {}
        self.failures: Dict[str, object] = {}   # url -> HTTP status or error name, for the run report

    def search(self, query: str) -> List[Dict]:
        """[{title, url, snippet}] from Serper; [] on any error (the caller records the failure)."""
        if query in self._search_cache:
            return self._search_cache[query]
        if not self.serper_key:
            raise RuntimeError("SERPER_API_KEY is not set")
        try:
            r = requests.post("https://google.serper.dev/search", timeout=15,
                              headers={"X-API-KEY": self.serper_key},
                              json={"q": query, "num": self.results_per_query})
            r.raise_for_status()
            hits = [{"title": x.get("title", ""), "url": x.get("link", ""), "snippet": x.get("snippet", "")}
                    for x in r.json().get("organic", [])]
        except Exception as e:
            print(f"[WARN] search failed for {query[:60]!r}: {type(e).__name__}")
            return []   # not cached, so a later model may retry it
        self._search_cache[query] = hits
        return hits

    def fetch(self, url: str) -> Optional[str]:
        """Visible text of an HTML page (≤ max_chars), or None if it can't be read."""
        if url in self._fetch_cache:
            return self._fetch_cache[url]
        text = None
        if not url.lower().split("?")[0].endswith(SKIP_EXTENSIONS):
            try:
                r = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0 (research data agent)"})
                r.raise_for_status()
                if "html" in r.headers.get("content-type", "").lower():
                    soup = BeautifulSoup(r.content, "lxml")
                    for tag in soup(["script", "style", "noscript", "svg"]):
                        tag.decompose()
                    text = " ".join(soup.get_text(separator=" ", strip=True).split())[: self.max_chars]
                    text = text if len(text) >= 200 else None
            except Exception as e:
                code = getattr(getattr(e, "response", None), "status_code", "")
                print(f"[WARN] fetch failed for {url[:70]}: {type(e).__name__} {code}".rstrip())
                self.failures[url] = code or type(e).__name__
        self._fetch_cache[url] = text
        return text
