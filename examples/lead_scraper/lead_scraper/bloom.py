"""Getting leads into Bloom AI: CSV import file, JSON, or a webhook push.

Bloom does not publish a fixed lead-ingest API, so the push side is a plain
JSON POST that works with whichever door your Bloom workspace has:

* a Zapier / Make / n8n "catch hook" whose next step is "Create contact in Bloom"
* a Bloom API or inbound-webhook URL, with BLOOM_API_KEY sent as a Bearer token

Field names sent to Bloom are set by FIELD_MAP and can be overridden with the
BLOOM_FIELD_MAP environment variable (JSON, e.g. '{"email": "Email Address"}').
"""

from __future__ import annotations

import csv
import io
import json
import logging
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Iterable, List, Optional

from .models import Lead

logger = logging.getLogger(__name__)

# Lead attribute -> column / key name Bloom sees.
FIELD_MAP = {
    "first_name": "First Name",
    "last_name": "Last Name",
    "full_name": "Full Name",
    "email": "Email",
    "phone": "Phone",
    "company": "Company",
    "title": "Job Title",
    "website": "Website",
    "address": "Address",
    "linkedin": "LinkedIn",
    "industry": "Industry",
    "notes": "Notes",
    "source_url": "Lead Source URL",
    "tags": "Tags",
}


def field_map() -> dict:
    mapping = dict(FIELD_MAP)
    override = os.getenv("BLOOM_FIELD_MAP")
    if override:
        mapping.update(json.loads(override))
    return mapping


def notes_with_details(lead: Lead) -> Optional[str]:
    """Notes plus title, website, LinkedIn and source.

    If Bloom's import has no matching field for a column, the column is lost.
    Copying the key details into Notes keeps them on the contact either way.
    """
    parts = [lead.notes] if lead.notes else []
    for label, value in (
        ("Title", lead.title),
        ("Website", lead.website),
        ("LinkedIn", lead.linkedin),
        ("Industry", lead.industry),
        ("Found on", lead.source_url),
    ):
        if value:
            parts.append(f"{label}: {value}")
    return " | ".join(parts) or None


def to_bloom_record(lead: Lead, tags: str = "", mapping: Optional[dict] = None):
    mapping = mapping or field_map()
    values = lead.model_dump()
    values["full_name"] = lead.full_name
    values["tags"] = tags or None
    values["notes"] = notes_with_details(lead)
    return {
        bloom_key: values.get(attr) or ""
        for attr, bloom_key in mapping.items()
        if bloom_key
    }


def to_csv(leads: Iterable[Lead], tags: str = "") -> str:
    """CSV with Bloom-style headers, ready for Bloom's contact import."""
    mapping = field_map()
    headers = [v for v in mapping.values() if v]
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=headers)
    writer.writeheader()
    for lead in leads:
        writer.writerow(to_bloom_record(lead, tags, mapping))
    return buffer.getvalue()


def to_json(leads: Iterable[Lead], tags: str = "") -> str:
    return json.dumps([to_bloom_record(lead, tags) for lead in leads], indent=2)


@dataclass
class PushResult:
    sent: int = 0
    failed: int = 0
    errors: List[str] = field(default_factory=list)


class BloomWebhook:
    """POST leads as JSON to a Bloom (or Zapier/Make/n8n) webhook URL."""

    def __init__(
        self,
        url: Optional[str] = None,
        api_key: Optional[str] = None,
        batch: Optional[bool] = None,
        retries: int = 3,
        timeout: float = 15.0,
    ):
        self.url = url or os.getenv("BLOOM_WEBHOOK_URL")
        if not self.url:
            raise ValueError("Set BLOOM_WEBHOOK_URL or pass url=")
        self.api_key = api_key or os.getenv("BLOOM_API_KEY")
        if batch is None:
            batch = os.getenv("BLOOM_BATCH", "false").lower() in {"1", "true", "yes"}
        self.batch = batch
        self.retries = max(1, retries)
        self.timeout = timeout

    def _post(self, payload) -> None:
        body = json.dumps(payload).encode()
        headers = {"Content-Type": "application/json", "User-Agent": "lead-scraper"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        last_error: Exception = RuntimeError("no attempt made")
        for attempt in range(self.retries):
            request = urllib.request.Request(
                self.url, data=body, headers=headers, method="POST"
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout):
                    return
            except urllib.error.HTTPError as exc:
                last_error = exc
                if exc.code < 500 and exc.code != 429:
                    break  # client error: retrying will not help
            except urllib.error.URLError as exc:
                last_error = exc
            time.sleep(2**attempt)
        raise last_error

    def push(self, leads: Iterable[Lead], tags: str = "") -> PushResult:
        records = [to_bloom_record(lead, tags) for lead in leads]
        result = PushResult()
        if not records:
            return result
        if self.batch:
            try:
                self._post({"leads": records, "count": len(records)})
                result.sent = len(records)
            except Exception as exc:
                result.failed = len(records)
                result.errors.append(str(exc))
            return result
        for record in records:
            try:
                self._post(record)
                result.sent += 1
            except Exception as exc:
                result.failed += 1
                result.errors.append(f"{record.get('Email') or record}: {exc}")
        if result.failed:
            logger.warning("Bloom push: %d failed", result.failed)
        return result
