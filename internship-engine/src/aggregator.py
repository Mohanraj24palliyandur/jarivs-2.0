"""Job aggregator: fetches official ATS APIs, RSS/Atom feeds, and manual JDs,
filters stale/senior listings, deduplicates reposts in SQLite, and saves JD snapshots.
"""

from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
import xml.etree.ElementTree as ET
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from src.models import JobPosting, atomic_write_text, html_to_text, parse_iso_datetime

logger = logging.getLogger("internship_engine.aggregator")

REQUEST_TIMEOUT = 15
USER_AGENT = "InternshipEngine/1.0 (+personal-job-tracker)"


class JobDatabase:
    """SQLite store for deduplication, repost detection, and snapshot/build tracking."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS seen_jobs (
                    job_key TEXT PRIMARY KEY,
                    dedupe_sig TEXT NOT NULL,
                    company TEXT NOT NULL,
                    role TEXT NOT NULL,
                    url TEXT NOT NULL,
                    source TEXT NOT NULL,
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    posted_at TEXT,
                    status TEXT NOT NULL DEFAULT 'discovered',
                    fit_score REAL,
                    snapshot_path TEXT,
                    pdf_path TEXT
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_seen_dedupe ON seen_jobs (dedupe_sig)"
            )

    def is_seen_or_repost(self, job: JobPosting) -> tuple[bool, str]:
        """Return (True, reason) if this exact key or company+role signature was already seen."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT job_key, first_seen_at FROM seen_jobs WHERE job_key = ?",
                (job.job_key,),
            ).fetchone()
            if row:
                return True, "already_seen"
            repost = conn.execute(
                "SELECT job_key, first_seen_at FROM seen_jobs WHERE dedupe_sig = ?",
                (job.dedupe_sig,),
            ).fetchone()
            if repost:
                return True, f"repost_of:{repost[0]}"
        return False, ""

    def record_job(
        self,
        job: JobPosting,
        status: str = "discovered",
        fit_score: float | None = None,
        snapshot_path: str = "",
        pdf_path: str = "",
    ) -> None:
        """Insert or update a seen job record."""
        now_iso = datetime.now(timezone.utc).isoformat()
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO seen_jobs (
                    job_key, dedupe_sig, company, role, url, source,
                    first_seen_at, last_seen_at, posted_at, status,
                    fit_score, snapshot_path, pdf_path
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_key) DO UPDATE SET
                    last_seen_at = excluded.last_seen_at,
                    status = excluded.status,
                    fit_score = COALESCE(excluded.fit_score, seen_jobs.fit_score),
                    snapshot_path = CASE
                        WHEN excluded.snapshot_path != '' THEN excluded.snapshot_path
                        ELSE seen_jobs.snapshot_path
                    END,
                    pdf_path = CASE
                        WHEN excluded.pdf_path != '' THEN excluded.pdf_path
                        ELSE seen_jobs.pdf_path
                    END
                """,
                (
                    job.job_key,
                    job.dedupe_sig,
                    job.company,
                    job.role,
                    job.url,
                    job.source,
                    now_iso,
                    now_iso,
                    job.posted_at,
                    status,
                    fit_score,
                    snapshot_path,
                    pdf_path,
                ),
            )


def _http_get(url: str) -> requests.Response:
    resp = requests.get(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json, application/xml, text/xml, */*"},
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    return resp


def fetch_greenhouse(board_token: str, source_name: str) -> list[JobPosting]:
    """Fetch jobs from Greenhouse's official public job board JSON API."""
    url = f"https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true"
    data = _http_get(url).json()
    postings: list[JobPosting] = []
    for item in data.get("jobs", []):
        job_id = str(item.get("id", ""))
        title = (item.get("title") or "").strip()
        abs_url = (item.get("absolute_url") or "").strip()
        loc = ((item.get("location") or {}).get("name") or "").strip()
        updated_at = item.get("updated_at")
        desc = html_to_text(item.get("content") or "")
        if not title or not abs_url:
            continue
        postings.append(
            JobPosting(
                job_key=f"greenhouse:{board_token}:{job_id}",
                company=source_name,
                role=title,
                source=f"Greenhouse ({source_name})",
                url=abs_url,
                location=loc,
                posted_at=updated_at,
                description=desc,
            )
        )
    return postings


def fetch_lever(company_slug: str, source_name: str) -> list[JobPosting]:
    """Fetch jobs from Lever's official public postings JSON API."""
    url = f"https://api.lever.co/v0/postings/{company_slug}?mode=json"
    items = _http_get(url).json()
    postings: list[JobPosting] = []
    for item in items:
        job_id = str(item.get("id", ""))
        title = (item.get("text") or "").strip()
        hosted_url = (item.get("hostedUrl") or "").strip()
        cats = item.get("categories") or {}
        loc = (cats.get("location") or "").strip()
        created_at = item.get("createdAt")
        posted_iso = str(created_at) if created_at is not None else None
        parts = [
            html_to_text(item.get("description") or ""),
            html_to_text(item.get("additional") or ""),
        ]
        for lst in item.get("lists") or []:
            parts.append(f"{lst.get('text', '')}\n{html_to_text(lst.get('content') or '')}")
        desc = "\n".join(p for p in parts if p)
        if not title or not hosted_url:
            continue
        postings.append(
            JobPosting(
                job_key=f"lever:{company_slug}:{job_id}",
                company=source_name,
                role=title,
                source=f"Lever ({source_name})",
                url=hosted_url,
                location=loc,
                posted_at=posted_iso,
                description=desc,
            )
        )
    return postings


def fetch_ashby(board_name: str, source_name: str) -> list[JobPosting]:
    """Fetch jobs from Ashby's official public job board JSON API."""
    url = f"https://api.ashbyhq.com/posting-api/job-board/{board_name}"
    data = _http_get(url).json()
    postings: list[JobPosting] = []
    for item in data.get("jobs", []):
        job_id = str(item.get("id") or item.get("jobUrl") or "")
        title = (item.get("title") or "").strip()
        job_url = (item.get("jobUrl") or "").strip()
        loc = (item.get("location") or "").strip()
        published = item.get("publishedAt")
        desc = html_to_text(item.get("descriptionHtml") or item.get("descriptionPlain") or "")
        if not title or not job_url:
            continue
        postings.append(
            JobPosting(
                job_key=f"ashby:{board_name}:{job_id}",
                company=source_name,
                role=title,
                source=f"Ashby ({source_name})",
                url=job_url,
                location=loc,
                posted_at=published,
                description=desc,
            )
        )
    return postings


def parse_rss_xml(xml_text: str, source_name: str) -> list[JobPosting]:
    """Parse RSS 2.0 or Atom XML feed text into normalized JobPosting records."""
    root = ET.fromstring(xml_text)
    postings: list[JobPosting] = []

    def _strip_ns(tag: str) -> str:
        return tag.split("}", 1)[-1] if "}" in tag else tag

    root_name = _strip_ns(root.tag).lower()
    if root_name == "rss" or root.find("./channel") is not None:
        channel = root.find("./channel")
        items = channel.findall("./item") if channel is not None else []
        for item in items:
            fields = {_strip_ns(child.tag).lower(): (child.text or "").strip() for child in item}
            title = fields.get("title", "")
            link = fields.get("link", "")
            guid = fields.get("guid") or link or title
            pub_date = fields.get("pubdate") or fields.get("date")
            raw_desc = fields.get("encoded") or fields.get("description") or ""
            company = fields.get("company") or ""
            role = title
            if not company and " - " in title:
                # Common feed format: "Role - Company" or "Company - Role"
                left, right = [p.strip() for p in title.split(" - ", 1)]
                role, company = left, right
            company = company or source_name
            if not role or not link:
                continue
            postings.append(
                JobPosting(
                    job_key=f"rss:{hashlib.sha1(guid.encode('utf-8')).hexdigest()[:12]}",
                    company=company,
                    role=role,
                    source=source_name,
                    url=link,
                    location=fields.get("location", ""),
                    posted_at=pub_date or None,
                    description=html_to_text(raw_desc),
                )
            )
    elif root_name == "feed":
        for entry in root:
            if _strip_ns(entry.tag).lower() != "entry":
                continue
            title = ""
            link = ""
            entry_id = ""
            pub_date = None
            raw_desc = ""
            for child in entry:
                cname = _strip_ns(child.tag).lower()
                if cname == "title":
                    title = (child.text or "").strip()
                elif cname == "id":
                    entry_id = (child.text or "").strip()
                elif cname in ("published", "updated") and not pub_date:
                    pub_date = (child.text or "").strip()
                elif cname in ("content", "summary"):
                    raw_desc = (child.text or "").strip()
                elif cname == "link":
                    href = child.attrib.get("href", "").strip()
                    if href and not link:
                        link = href
            if not title or not link:
                continue
            key_src = entry_id or link
            postings.append(
                JobPosting(
                    job_key=f"atom:{hashlib.sha1(key_src.encode('utf-8')).hexdigest()[:12]}",
                    company=source_name,
                    role=title,
                    source=source_name,
                    url=link,
                    posted_at=pub_date,
                    description=html_to_text(raw_desc),
                )
            )
    return postings


def fetch_rss(url: str, source_name: str) -> list[JobPosting]:
    """Fetch and parse an RSS 2.0 or Atom feed."""
    resp = _http_get(url)
    return parse_rss_xml(resp.text, source_name)


def parse_remotive_payload(data: dict[str, Any], source_name: str = "Remotive") -> list[JobPosting]:
    """Parse Remotive public JSON API payload into JobPosting records."""
    postings: list[JobPosting] = []
    for item in data.get("jobs", []):
        job_id = str(item.get("id", ""))
        title = (item.get("title") or "").strip()
        company = (item.get("company_name") or source_name).strip()
        url = (item.get("url") or "").strip()
        loc = (item.get("candidate_required_location") or "Remote").strip()
        pub_date = item.get("publication_date")
        desc = html_to_text(item.get("description") or "")
        if not title or not url:
            continue
        postings.append(
            JobPosting(
                job_key=f"remotive:{job_id}",
                company=company,
                role=title,
                source=source_name,
                url=url,
                location=loc,
                posted_at=pub_date,
                description=desc,
            )
        )
    return postings


def fetch_remotive(category: str = "software-dev", source_name: str = "Remotive") -> list[JobPosting]:
    """Fetch jobs from Remotive's official public JSON API."""
    url = f"https://remotive.com/api/remote-jobs?category={category}" if category else "https://remotive.com/api/remote-jobs"
    return parse_remotive_payload(_http_get(url).json(), source_name)


def parse_arbeitnow_payload(data: dict[str, Any], source_name: str = "Arbeitnow") -> list[JobPosting]:
    """Parse Arbeitnow public JSON API payload into JobPosting records."""
    postings: list[JobPosting] = []
    for item in data.get("data", []):
        slug = str(item.get("slug") or item.get("url") or "")
        title = (item.get("title") or "").strip()
        company = (item.get("company_name") or source_name).strip()
        url = (item.get("url") or "").strip()
        loc = (item.get("location") or "").strip()
        if item.get("remote") and "remote" not in loc.lower():
            loc = f"Remote, {loc}".strip(", ")
        created_at = item.get("created_at")
        posted_iso = str(created_at) if created_at is not None else None
        desc = html_to_text(item.get("description") or "")
        if not title or not url:
            continue
        postings.append(
            JobPosting(
                job_key=f"arbeitnow:{slug}",
                company=company,
                role=title,
                source=source_name,
                url=url,
                location=loc,
                posted_at=posted_iso,
                description=desc,
            )
        )
    return postings


def fetch_arbeitnow(source_name: str = "Arbeitnow") -> list[JobPosting]:
    """Fetch jobs from Arbeitnow's public JSON API."""
    return parse_arbeitnow_payload(
        _http_get("https://www.arbeitnow.com/api/job-board-api").json(),
        source_name,
    )


def parse_manual_jd_file(file_path: Path, source_name: str = "Manual JD") -> JobPosting:
    """Parse a local .txt or .md job description file with optional metadata headers."""
    raw = file_path.read_text(encoding="utf-8")
    lines = raw.splitlines()
    meta: dict[str, str] = {}
    body_start = 0
    header_pattern = re.compile(r"^(Company|Role|Title|URL|Location|Posted)\s*:\s*(.+)$", re.IGNORECASE)
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            if meta:
                body_start = idx + 1
                break
            continue
        match = header_pattern.match(stripped)
        if match:
            meta[match.group(1).lower()] = match.group(2).strip()
            body_start = idx + 1
        else:
            break

    body = "\n".join(lines[body_start:]).strip()
    stem = file_path.stem
    fallback_company = "Manual Company"
    fallback_role = stem.replace("_", " ").replace("-", " ").title()
    if "__" in stem:
        parts = stem.split("__", 1)
        fallback_company = parts[0].replace("_", " ").title()
        fallback_role = parts[1].replace("_", " ").title()

    company = meta.get("company") or fallback_company
    role = meta.get("role") or meta.get("title") or fallback_role
    url = meta.get("url") or str(file_path)
    location = meta.get("location", "")
    posted_at = meta.get("posted") or datetime.fromtimestamp(
        file_path.stat().st_mtime, tz=timezone.utc
    ).isoformat()

    content_hash = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]
    return JobPosting(
        job_key=f"manual:{file_path.name}:{content_hash}",
        company=company,
        role=role,
        source=source_name,
        url=url,
        location=location,
        posted_at=posted_at,
        description=body,
        is_manual=True,
    )


def fetch_manual_dir(dir_path: Path, source_name: str = "Manual JD") -> list[JobPosting]:
    """Read all .txt and .md job files from the manual_jds directory."""
    if not dir_path.exists():
        return []
    postings: list[JobPosting] = []
    for path in sorted(dir_path.iterdir()):
        if not path.is_file():
            continue
        if path.suffix.lower() not in (".txt", ".md"):
            continue
        if path.name.lower() == "readme.md":
            continue
        try:
            postings.append(parse_manual_jd_file(path, source_name))
        except Exception as exc:
            logger.warning("Failed to parse manual JD %s: %s", path.name, exc)
    return postings


def compute_age_hours(posted_at: str | None, now: datetime | None = None) -> float | None:
    """Return age in hours since `posted_at`, or None if unparseable."""
    dt = parse_iso_datetime(posted_at)
    if dt is None:
        return None
    ref = now or datetime.now(timezone.utc)
    delta = (ref - dt).total_seconds() / 3600.0
    return max(0.0, delta)


def passes_filters(
    job: JobPosting,
    filters: dict[str, Any],
    now: datetime | None = None,
) -> tuple[bool, str]:
    """Apply intern-level, senior-exclusion, location, and max_age_days filters."""
    title_lower = job.role.lower()
    desc_lower = job.description.lower()

    # 1. Exclude senior/lead/manager roles by title
    for bad in filters.get("exclude_title_keywords", []):
        if re.search(rf"\b{re.escape(bad.lower())}\b", title_lower):
            return False, f"excluded_title:{bad}"

    # 2. Require internship signal (manual JDs are assumed intentional if user dropped them in)
    if not job.is_manual:
        intern_kws = [k.lower() for k in filters.get("intern_keywords", ["intern", "internship"])]
        combined = f"{title_lower}\n{desc_lower[:1200]}"
        if intern_kws and not any(re.search(rf"\b{re.escape(kw)}\b", combined) for kw in intern_kws):
            return False, "not_internship"

    # 3. Freshness / Ghost-job cutoff
    max_age_days = float(filters.get("max_age_days", 7))
    age_h = compute_age_hours(job.posted_at, now=now)
    if age_h is not None and age_h > max_age_days * 24.0:
        return False, f"stale:{age_h / 24.0:.1f}d"

    # 4. Preferred locations (only filter when job actually specifies a non-empty location)
    pref_locs = [loc.lower() for loc in filters.get("preferred_locations", [])]
    if pref_locs and job.location.strip() and not job.is_manual:
        loc_lower = job.location.lower()
        if not any(loc in loc_lower for loc in pref_locs):
            return False, f"location_mismatch:{job.location}"

    return True, "ok"


def collect_jobs(
    base_dir: Path,
    config: dict[str, Any],
    offline: bool = False,
) -> list[JobPosting]:
    """Fetch jobs from all enabled sources in config/feeds.yaml."""
    all_jobs: list[JobPosting] = []
    for src in config.get("sources", []):
        if not src.get("enabled", True):
            continue
        stype = (src.get("type") or "").lower()
        sname = src.get("name") or stype

        if offline and stype != "manual_dir":
            continue

        try:
            if stype == "manual_dir":
                rel = src.get("path", "manual_jds")
                found = fetch_manual_dir(base_dir / rel, sname)
            elif stype == "greenhouse":
                found = fetch_greenhouse(src["board_token"], sname)
            elif stype == "lever":
                found = fetch_lever(src["company_slug"], sname)
            elif stype == "ashby":
                found = fetch_ashby(src["board_name"], sname)
            elif stype == "rss":
                found = fetch_rss(src["url"], sname)
            elif stype == "remotive":
                found = fetch_remotive(src.get("category", "software-dev"), sname)
            elif stype == "arbeitnow":
                found = fetch_arbeitnow(sname)
            else:
                logger.warning("Unknown source type '%s' for %s", stype, sname)
                continue
            logger.info("Fetched %d listings from %s", len(found), sname)
            all_jobs.extend(found)
        except Exception as exc:
            logger.warning("Source '%s' failed (continuing): %s", sname, exc)
    return all_jobs


def save_jd_snapshot(
    snapshot_dir: Path,
    job: JobPosting,
    fit_score: float | None = None,
    matched_skills: list[str] | None = None,
    missing_skills: list[str] | None = None,
) -> Path:
    """Save plain-text JD snapshot with metadata header atomically."""
    snapshot_path = snapshot_dir / f"{job.file_stem}.txt"
    header_lines = [
        f"Company: {job.company}",
        f"Role: {job.role}",
        f"Source: {job.source}",
        f"URL: {job.url}",
        f"Location: {job.location or 'Not specified'}",
        f"Posted At: {job.posted_at or 'Unknown'}",
        f"Job Key: {job.job_key}",
    ]
    if fit_score is not None:
        header_lines.append(f"Fit Score: {fit_score * 100:.0f}%")
    if matched_skills is not None:
        header_lines.append(f"Matched Skills: {', '.join(matched_skills) or 'None'}")
    if missing_skills is not None:
        header_lines.append(f"Missing Skills (Gaps): {', '.join(missing_skills) or 'None'}")

    content = "\n".join(header_lines) + "\n" + ("=" * 60) + "\n\n" + job.description.strip() + "\n"
    atomic_write_text(snapshot_path, content)
    return snapshot_path
