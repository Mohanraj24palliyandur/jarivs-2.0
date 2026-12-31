"""Shared data models and atomic file/date utilities for internship-engine."""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup

IST = timezone(timedelta(hours=5, minutes=30))


@dataclass
class JobPosting:
    """Normalized representation of a job/internship listing."""

    job_key: str
    company: str
    role: str
    source: str
    url: str
    location: str = ""
    posted_at: str | None = None
    description: str = ""
    is_manual: bool = False
    raw_meta: dict[str, Any] = field(default_factory=dict)

    @property
    def dedupe_sig(self) -> str:
        """Canonical signature to catch reposted listings across dates/URLs."""
        norm_company = re.sub(r"[^a-z0-9]+", "", self.company.lower())
        norm_role = re.sub(r"[^a-z0-9]+", "", self.role.lower())
        return f"{norm_company}::{norm_role}"

    @property
    def short_id(self) -> str:
        return hashlib.sha1(self.job_key.encode("utf-8")).hexdigest()[:6]

    @property
    def file_stem(self) -> str:
        comp = slugify(self.company)[:28] or "company"
        role = slugify(self.role)[:36] or "intern"
        return f"{comp}_{role}_{self.short_id}"


@dataclass
class MatchResult:
    """Deterministic match output for a single JobPosting against master_resume.json."""

    job: JobPosting
    fit_score: float
    track: str
    matched_skills: list[str]
    missing_skills: list[str]
    age_hours: float | None
    tailored_resume: dict[str, Any]
    top_project_name: str
    top_project_url: str
    snapshot_path: str = ""
    pdf_path: str = ""
    outreach_path: str = ""


def slugify(text: str) -> str:
    """Convert text to a safe lowercase filename slug."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", text.strip().lower())
    return cleaned.strip("_")


def html_to_text(raw_html: str) -> str:
    """Convert HTML job descriptions into clean, readable plain text."""
    if not raw_html:
        return ""
    unescaped = html.unescape(raw_html)
    soup = BeautifulSoup(unescaped, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    text = soup.get_text(separator="\n")
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Write text atomically via temp file + os.replace in the target directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as handle:
            handle.write(content)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def atomic_write_json(path: Path, data: Any) -> None:
    """Write JSON atomically with stable formatting."""
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write binary data atomically via temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def add_business_days(start: date, business_days: int) -> date:
    """Advance `start` by `business_days` weekdays (Mon-Fri)."""
    current = start
    added = 0
    while added < business_days:
        current += timedelta(days=1)
        if current.weekday() < 5:
            added += 1
    return current


def parse_iso_datetime(value: str | None) -> datetime | None:
    """Parse ISO-8601 or RFC-2822 timestamp strings into timezone-aware UTC datetimes."""
    if not value:
        return None
    val = value.strip()
    if not val:
        return None
    # Handle numeric epoch seconds/ms if provided by ATS JSON
    if val.isdigit():
        num = int(val)
        if num > 10_000_000_000:
            num = num // 1000
        return datetime.fromtimestamp(num, tz=timezone.utc)
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass
    from email.utils import parsedate_to_datetime

    try:
        dt = parsedate_to_datetime(val)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None
