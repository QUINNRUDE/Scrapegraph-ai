"""Lead scraping on top of ScrapeGraphAI's SmartScraperGraph and SearchGraph."""

from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Iterable, List, Optional

from pydantic import ValidationError

from .models import Lead, LeadList

logger = logging.getLogger(__name__)

DEFAULT_PROMPT = (
    "Extract every sales lead on this page: the business and any named people "
    "(owners, founders, executives, sales or contact staff). For each lead give "
    "company, first_name, last_name, title, email, phone, website, address, "
    "linkedin, industry and a one-sentence note on what the company does. "
    "Copy emails and phone numbers exactly as they appear; never invent or guess "
    "them. Leave a field empty when it is not on the page."
)

GraphFactory = Callable[..., Any]


def default_config() -> dict:
    """Build a ScrapeGraphAI config from environment variables.

    LEAD_LLM_MODEL  e.g. "openai/gpt-4o-mini" (default) or "ollama/llama3.2"
    LEAD_LLM_API_KEY / OPENAI_API_KEY  key for hosted models
    """
    model = os.getenv("LEAD_LLM_MODEL", "openai/gpt-4o-mini")
    llm: dict = {"model": model, "temperature": 0}
    api_key = os.getenv("LEAD_LLM_API_KEY") or os.getenv("OPENAI_API_KEY")
    if api_key:
        llm["api_key"] = api_key
    if model.startswith("ollama/"):
        llm["format"] = "json"
        llm["base_url"] = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    return {"llm": llm, "headless": True, "verbose": False}


def parse_leads(raw: Any, source_url: Optional[str] = None) -> List[Lead]:
    """Turn whatever the graph returned into validated Lead objects."""
    if raw is None:
        return []
    if hasattr(raw, "model_dump"):
        raw = raw.model_dump()
    if isinstance(raw, dict):
        for key in ("leads", "content", "answer", "result"):
            if key in raw:
                return parse_leads(raw[key], source_url)
        items: Iterable = [raw]
    elif isinstance(raw, list):
        items = raw
    else:
        return []

    leads: List[Lead] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            lead = Lead(**{k: v for k, v in item.items() if k in Lead.model_fields})
        except ValidationError as exc:
            logger.debug("Skipping invalid lead %r: %s", item, exc)
            continue
        if source_url and not lead.source_url:
            lead.source_url = source_url
        if lead.company or lead.full_name or lead.has_contact():
            leads.append(lead)
    return leads


def dedupe(leads: Iterable[Lead]) -> List[Lead]:
    """Merge duplicate leads, keeping the first value seen for each field."""
    merged: dict[str, Lead] = {}
    for lead in leads:
        key = lead.dedupe_key()
        if key not in merged:
            merged[key] = lead
            continue
        current = merged[key]
        for field in Lead.model_fields:
            if getattr(current, field) is None and getattr(lead, field) is not None:
                setattr(current, field, getattr(lead, field))
    return list(merged.values())


class LeadScraper:
    """Find leads on given URLs, or search the web for them."""

    def __init__(
        self,
        config: Optional[dict] = None,
        prompt: str = DEFAULT_PROMPT,
        require_contact: bool = True,
        max_workers: int = 4,
        smart_graph_factory: Optional[GraphFactory] = None,
        search_graph_factory: Optional[GraphFactory] = None,
    ):
        self.config = config or default_config()
        self.prompt = prompt
        self.require_contact = require_contact
        self.max_workers = max(1, max_workers)
        self._smart_factory = smart_graph_factory
        self._search_factory = search_graph_factory

    def _smart_graph(self, prompt: str, url: str):
        if self._smart_factory:
            return self._smart_factory(prompt=prompt, source=url, config=self.config)
        from scrapegraphai.graphs import SmartScraperGraph

        return SmartScraperGraph(
            prompt=prompt, source=url, config=self.config, schema=LeadList
        )

    def _search_graph(self, prompt: str, max_results: int):
        config = {**self.config, "max_results": max_results}
        if self._search_factory:
            return self._search_factory(prompt=prompt, config=config)
        from scrapegraphai.graphs import SearchGraph

        return SearchGraph(prompt=prompt, config=config, schema=LeadList)

    def _finish(self, leads: Iterable[Lead]) -> List[Lead]:
        result = dedupe(leads)
        if self.require_contact:
            result = [lead for lead in result if lead.has_contact()]
        return result

    def scrape_url(self, url: str, extra_instructions: str = "") -> List[Lead]:
        prompt = f"{self.prompt} {extra_instructions}".strip()
        try:
            raw = self._smart_graph(prompt, url).run()
        except Exception as exc:  # one bad site must not kill the batch
            logger.warning("Failed to scrape %s: %s", url, exc)
            return []
        return parse_leads(raw, source_url=url)

    def scrape_urls(
        self, urls: Iterable[str], extra_instructions: str = ""
    ) -> List[Lead]:
        urls = [u.strip() for u in urls if u and u.strip()]
        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            batches = pool.map(lambda u: self.scrape_url(u, extra_instructions), urls)
        return self._finish(lead for batch in batches for lead in batch)

    def search(self, query: str, max_results: int = 5) -> List[Lead]:
        """Search the web for e.g. "roofing companies in Denver, CO"."""
        prompt = f"Find sales leads for: {query}. {self.prompt}"
        try:
            raw = self._search_graph(prompt, max_results).run()
        except Exception as exc:
            logger.warning("Search failed for %r: %s", query, exc)
            return []
        return self._finish(parse_leads(raw))
