"""HTTP API so Bloom AI (custom action/tool, webhook step, or Zapier) can call
the scraper. Run with:  uvicorn lead_scraper.server:app --port 8000

Set LEAD_SCRAPER_TOKEN to require "Authorization: Bearer <token>" on requests.
Interactive docs and the OpenAPI schema are at /docs and /openapi.json.
"""

from __future__ import annotations

import os
import secrets
from typing import List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, model_validator

from .bloom import BloomWebhook, to_bloom_record, to_csv
from .models import Lead
from .scraper import LeadScraper, dedupe

app = FastAPI(
    title="Lead Scraper for Bloom AI",
    version="1.0.0",
    description="Find business leads with ScrapeGraphAI and hand them to Bloom.",
)

_scraper: Optional[LeadScraper] = None


def get_scraper() -> LeadScraper:
    global _scraper
    if _scraper is None:
        _scraper = LeadScraper()
    return _scraper


def check_token(authorization: Optional[str] = Header(None)) -> None:
    expected = os.getenv("LEAD_SCRAPER_TOKEN")
    if not expected:
        return
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if not secrets.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing token")


class ScrapeRequest(BaseModel):
    urls: List[str] = Field(
        default_factory=list, description="Company / directory pages to scrape"
    )
    query: Optional[str] = Field(
        None, description='Web search, e.g. "HVAC companies in Phoenix AZ"'
    )
    max_results: int = Field(5, ge=1, le=20, description="Search results to visit")
    instructions: str = Field("", description="Extra targeting, e.g. 'only owners'")
    tags: str = Field("", description="Tags to attach to each lead in Bloom")
    push_to_bloom: bool = Field(
        False, description="Also POST the leads to BLOOM_WEBHOOK_URL"
    )

    @model_validator(mode="after")
    def _need_input(self):
        if not self.urls and not self.query:
            raise ValueError("Provide urls, query, or both")
        return self


class ScrapeResponse(BaseModel):
    count: int
    leads: List[dict]
    pushed: int = 0
    push_errors: List[str] = Field(default_factory=list)


def _run(req: ScrapeRequest, scraper: LeadScraper) -> List[Lead]:
    leads: List[Lead] = []
    if req.urls:
        leads += scraper.scrape_urls(req.urls, req.instructions)
    if req.query:
        query = f"{req.query}. {req.instructions}".strip(". ")
        leads += scraper.search(query, req.max_results)
    return dedupe(leads)


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/leads/scrape", response_model=ScrapeResponse)
def scrape(
    req: ScrapeRequest,
    _: None = Depends(check_token),
    scraper: LeadScraper = Depends(get_scraper),
):
    leads = _run(req, scraper)
    response = ScrapeResponse(
        count=len(leads), leads=[to_bloom_record(lead, req.tags) for lead in leads]
    )
    if req.push_to_bloom and leads:
        try:
            result = BloomWebhook().push(leads, req.tags)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        response.pushed = result.sent
        response.push_errors = result.errors
    return response


@app.post("/leads/scrape.csv", response_class=PlainTextResponse)
def scrape_csv(
    req: ScrapeRequest,
    _: None = Depends(check_token),
    scraper: LeadScraper = Depends(get_scraper),
):
    return PlainTextResponse(
        to_csv(_run(req, scraper), req.tags),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="leads.csv"'},
    )
