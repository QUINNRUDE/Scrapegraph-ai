"""Lead data model shared by the scraper, exporters and the HTTP API."""

from __future__ import annotations

import re
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
_PLACEHOLDER_EMAILS = {"example.com", "domain.com", "email.com", "yourdomain.com"}
_EMPTY = {"", "na", "n/a", "none", "null", "unknown", "-"}


def _clean(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    value = str(value).strip()
    return None if value.lower() in _EMPTY else value


class Lead(BaseModel):
    """One prospect: a person at a company, or the company itself."""

    company: Optional[str] = Field(None, description="Company or business name")
    first_name: Optional[str] = Field(None, description="Contact's first name")
    last_name: Optional[str] = Field(None, description="Contact's last name")
    title: Optional[str] = Field(None, description="Contact's job title or role")
    email: Optional[str] = Field(None, description="Email address, exactly as shown")
    phone: Optional[str] = Field(None, description="Phone number, exactly as shown")
    website: Optional[str] = Field(None, description="Company website URL")
    address: Optional[str] = Field(None, description="Street address or city/state")
    linkedin: Optional[str] = Field(None, description="LinkedIn profile or page URL")
    industry: Optional[str] = Field(None, description="Industry or business category")
    notes: Optional[str] = Field(
        None, description="One short sentence on what the company does"
    )
    source_url: Optional[str] = Field(None, description="Page the lead was found on")

    @field_validator("*", mode="before")
    @classmethod
    def _strip(cls, value):
        return _clean(value) if isinstance(value, str) or value is None else value

    @field_validator("email")
    @classmethod
    def _valid_email(cls, value: Optional[str]) -> Optional[str]:
        if not value:
            return None
        value = value.lower().removeprefix("mailto:").split("?")[0]
        if not _EMAIL_RE.match(value):
            return None
        if value.split("@", 1)[1] in _PLACEHOLDER_EMAILS:
            return None
        return value

    @field_validator("phone")
    @classmethod
    def _valid_phone(cls, value: Optional[str]) -> Optional[str]:
        if not value:
            return None
        value = value.removeprefix("tel:")
        digits = re.sub(r"\D", "", value)
        return value if 7 <= len(digits) <= 15 else None

    @property
    def full_name(self) -> Optional[str]:
        parts = [p for p in (self.first_name, self.last_name) if p]
        return " ".join(parts) or None

    def has_contact(self) -> bool:
        """True when Bloom can reach this lead (email, phone or LinkedIn)."""
        return bool(self.email or self.phone or self.linkedin)

    def dedupe_key(self) -> str:
        if self.email:
            return f"email:{self.email}"
        if self.phone:
            return "phone:" + re.sub(r"\D", "", self.phone)
        return "name:" + "|".join(
            (p or "").lower() for p in (self.company, self.first_name, self.last_name)
        )


class LeadList(BaseModel):
    """Schema handed to ScrapeGraphAI so the LLM returns structured leads."""

    leads: List[Lead] = Field(default_factory=list)
