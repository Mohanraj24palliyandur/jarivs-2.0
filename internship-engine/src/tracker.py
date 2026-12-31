"""Application tracker CSV management and business-day follow-up queue."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timezone
from pathlib import Path

from src.models import MatchResult, add_business_days, atomic_write_text

TRACKER_COLUMNS = [
    "job_key",
    "company",
    "role",
    "source",
    "url",
    "fit_score",
    "posted_at",
    "discovered_at",
    "status",
    "applied_date",
    "followup_due_date",
    "followup_sent",
    "pdf_path",
    "snapshot_path",
    "notes",
]


def load_tracker(tracker_path: Path) -> list[dict[str, str]]:
    """Read all rows from data/tracker.csv."""
    if not tracker_path.exists():
        return []
    with tracker_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        return [dict(row) for row in reader]


def save_tracker(tracker_path: Path, rows: list[dict[str, str]]) -> None:
    """Write all tracker rows atomically."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=TRACKER_COLUMNS)
    writer.writeheader()
    for row in rows:
        writer.writerow({col: row.get(col, "") for col in TRACKER_COLUMNS})
    atomic_write_text(tracker_path, buf.getvalue())


def upsert_shortlisted_rows(
    tracker_path: Path,
    matches: list[MatchResult],
    now: datetime | None = None,
) -> int:
    """Add newly shortlisted roles to tracker.csv without overwriting applied rows."""
    rows = load_tracker(tracker_path)
    existing_keys = {r.get("job_key", "") for r in rows}
    today_iso = (now or datetime.now(timezone.utc)).date().isoformat()
    added = 0
    for m in matches:
        if m.job.job_key in existing_keys:
            continue
        rows.append(
            {
                "job_key": m.job.job_key,
                "company": m.job.company,
                "role": m.job.role,
                "source": m.job.source,
                "url": m.job.url,
                "fit_score": f"{m.fit_score * 100:.0f}%",
                "posted_at": m.job.posted_at or "",
                "discovered_at": today_iso,
                "status": "shortlisted",
                "applied_date": "",
                "followup_due_date": "",
                "followup_sent": "no",
                "pdf_path": m.pdf_path,
                "snapshot_path": m.snapshot_path,
                "notes": f"track={m.track}; gaps={','.join(m.missing_skills[:3])}",
            }
        )
        existing_keys.add(m.job.job_key)
        added += 1
    if added or not tracker_path.exists():
        save_tracker(tracker_path, rows)
    return added


def mark_applied(
    tracker_path: Path,
    query: str,
    applied_on: date | None = None,
    followup_business_days: int = 5,
    notes: str = "",
) -> dict[str, str] | None:
    """Mark the first matching row as applied and schedule a business-day follow-up."""
    rows = load_tracker(tracker_path)
    q_lower = query.strip().lower()
    app_date = applied_on or date.today()
    due_date = add_business_days(app_date, followup_business_days)

    for row in rows:
        haystack = f"{row.get('job_key', '')} {row.get('company', '')} {row.get('role', '')}".lower()
        if q_lower in haystack:
            row["status"] = "applied"
            row["applied_date"] = app_date.isoformat()
            row["followup_due_date"] = due_date.isoformat()
            if not row.get("followup_sent"):
                row["followup_sent"] = "no"
            if notes:
                row["notes"] = notes
            save_tracker(tracker_path, rows)
            return row
    return None


def mark_followup_sent(tracker_path: Path, query: str) -> dict[str, str] | None:
    """Mark follow-up as sent for a matching applied row."""
    rows = load_tracker(tracker_path)
    q_lower = query.strip().lower()
    for row in rows:
        haystack = f"{row.get('job_key', '')} {row.get('company', '')} {row.get('role', '')}".lower()
        if q_lower in haystack:
            row["followup_sent"] = "yes"
            save_tracker(tracker_path, rows)
            return row
    return None


def get_due_followups(tracker_path: Path, today: date | None = None) -> list[dict[str, str]]:
    """Return applied rows whose follow-up date is today or earlier and not yet sent."""
    ref = today or date.today()
    due: list[dict[str, str]] = []
    for row in load_tracker(tracker_path):
        if (row.get("status") or "").lower() != "applied":
            continue
        if (row.get("followup_sent") or "").lower() == "yes":
            continue
        due_str = (row.get("followup_due_date") or "").strip()
        if not due_str:
            continue
        try:
            due_dt = date.fromisoformat(due_str)
        except ValueError:
            continue
        if due_dt <= ref:
            due.append(row)
    return due
