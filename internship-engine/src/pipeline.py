"""Main orchestrator and CLI for internship-engine."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

from src.aggregator import (
    JobDatabase,
    collect_jobs,
    passes_filters,
    save_jd_snapshot,
)
from src.digest import deliver_digest, format_digest_markdown
from src.matcher import score_job, update_skill_gaps
from src.models import IST, JobPosting, MatchResult
from src.renderer import render_outreach_note, render_resume_pdf
from src.tracker import get_due_followups, mark_applied, mark_followup_sent, upsert_shortlisted_rows

BASE_DIR = Path(__file__).resolve().parent.parent


def configure_logging(log_path: Path) -> tuple[logging.Logger, logging.Handler]:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("internship_engine")
    logger.setLevel(logging.INFO)
    for h in list(logger.handlers):
        logger.removeHandler(h)
        h.close()
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    fh = logging.FileHandler(log_path, encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(fh)
    logger.addHandler(sh)
    return logger, fh


def _close_file_handler(logger: logging.Logger, fh: logging.Handler) -> None:
    logger.removeHandler(fh)
    fh.close()


def load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle) or {}


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def validate_master_resume(resume: dict[str, Any]) -> list[str]:
    """Return warnings for missing fields or unedited template placeholders."""
    warnings: list[str] = []
    basics = resume.get("basics", {})
    if resume.get("_meta", {}).get("is_template"):
        warnings.append("master_resume.json still has '_meta.is_template: true'.")
    if "YOUR FULL NAME" in (basics.get("name") or "") or "example.com" in (basics.get("email") or ""):
        warnings.append("Replace placeholder name/email/phone/links in data/master_resume.json.")
    if not resume.get("skills"):
        warnings.append("No skills configured in data/master_resume.json.")
    if not resume.get("projects"):
        warnings.append("No projects configured in data/master_resume.json.")
    return warnings


def run_pipeline(
    base_dir: Path = BASE_DIR,
    offline: bool = False,
    dry_run: bool = False,
    run_date_str: str | None = None,
) -> dict[str, Any]:
    """Execute the full daily pipeline: aggregate -> match -> render -> track -> digest."""
    env_file = base_dir / "config" / "schedule.env"
    if env_file.exists():
        load_dotenv(env_file)

    logger, fh = configure_logging(base_dir / "logs" / "pipeline.log")
    try:
        config = load_yaml(base_dir / "config" / "feeds.yaml")
        filters = config.get("filters", {})
        master_resume = load_json(base_dir / "data" / "master_resume.json")

        for w in validate_master_resume(master_resume):
            logger.warning("Resume check: %s", w)

        now_ist = datetime.now(IST)
        run_date = run_date_str or now_ist.date().isoformat()
        snapshot_dir = base_dir / "snapshots" / run_date
        build_dir = base_dir / "builds" / run_date
        template_dir = base_dir / "templates"
        db = JobDatabase(base_dir / "data" / "seen_jobs.sqlite")
        skill_gaps_path = base_dir / "data" / "skill_gaps.json"
        tracker_path = base_dir / "data" / "tracker.csv"

        raw_jobs = collect_jobs(base_dir, config, offline=offline)
        fresh_jobs: list[JobPosting] = []

        for job in raw_jobs:
            seen, reason = db.is_seen_or_repost(job)
            if seen:
                logger.debug("Skipping %s (%s): %s", job.company, job.role, reason)
                continue
            ok, filter_reason = passes_filters(job, filters, now=now_ist)
            if not ok:
                logger.debug("Filtered out %s (%s): %s", job.company, job.role, filter_reason)
                continue
            fresh_jobs.append(job)

        scored: list[MatchResult] = []
        min_score = float(filters.get("min_fit_score", 0.15))
        for job in fresh_jobs:
            match = score_job(job, master_resume, filters, now=now_ist)
            snap_path = save_jd_snapshot(
                snapshot_dir=snapshot_dir,
                job=job,
                fit_score=match.fit_score,
                matched_skills=match.matched_skills,
                missing_skills=match.missing_skills,
            )
            match.snapshot_path = str(snap_path.relative_to(base_dir))
            if match.fit_score >= min_score or job.is_manual:
                scored.append(match)
            else:
                if not dry_run:
                    db.record_job(
                        job,
                        status="below_threshold",
                        fit_score=match.fit_score,
                        snapshot_path=match.snapshot_path,
                    )

        scored.sort(key=lambda m: (1 if m.job.is_manual else 0, m.fit_score), reverse=True)
        top_n = int(filters.get("top_n_shortlist", 5))
        shortlisted = scored[:top_n]

        updated_gaps = update_skill_gaps(skill_gaps_path, scored, now=now_ist) if not dry_run else {}

        for match in shortlisted:
            pdf_out = build_dir / f"{match.job.file_stem}.pdf"
            outreach_out = build_dir / f"{match.job.file_stem}_outreach.txt"
            render_resume_pdf(match, template_dir, pdf_out)
            render_outreach_note(match, outreach_out)
            match.pdf_path = str(pdf_out.relative_to(base_dir))
            match.outreach_path = str(outreach_out.relative_to(base_dir))
            if not dry_run:
                db.record_job(
                    match.job,
                    status="shortlisted",
                    fit_score=match.fit_score,
                    snapshot_path=match.snapshot_path,
                    pdf_path=match.pdf_path,
                )

        if not dry_run:
            upsert_shortlisted_rows(tracker_path, shortlisted, now=now_ist)

        due_followups = get_due_followups(tracker_path, today=now_ist.date())
        digest_text = format_digest_markdown(
            run_date=run_date,
            shortlisted=shortlisted,
            skill_gaps=updated_gaps,
            due_followups=due_followups,
            total_fetched=len(raw_jobs),
            total_fresh=len(fresh_jobs),
        )
        digest_path = build_dir / "digest.md"
        channels = deliver_digest(digest_path, digest_text, run_date, dry_run=dry_run)

        logger.info(
            "Run complete: fetched=%d fresh=%d shortlisted=%d channels=%s",
            len(raw_jobs),
            len(fresh_jobs),
            len(shortlisted),
            ",".join(channels),
        )
        return {
            "run_date": run_date,
            "fetched": len(raw_jobs),
            "fresh": len(fresh_jobs),
            "shortlisted": len(shortlisted),
            "digest_path": str(digest_path),
            "channels": channels,
            "digest_text": digest_text,
        }
    finally:
        _close_file_handler(logger, fh)


def tailor_single_jd(
    company: str,
    role: str,
    jd_text: str,
    url: str = "",
    base_dir: Path = BASE_DIR,
) -> MatchResult:
    """Tailor a 1-page PDF + outreach draft on demand for any pasted JD."""
    logger, fh = configure_logging(base_dir / "logs" / "pipeline.log")
    try:
        config = load_yaml(base_dir / "config" / "feeds.yaml")
        filters = config.get("filters", {})
        master_resume = load_json(base_dir / "data" / "master_resume.json")
        now_ist = datetime.now(IST)
        run_date = now_ist.date().isoformat()

        digest_hash = hashlib.sha1(f"{company}:{role}:{jd_text}".encode("utf-8")).hexdigest()[:8]
        job = JobPosting(
            job_key=f"ondemand:{digest_hash}",
            company=company,
            role=role,
            source="On-Demand Tailor",
            url=url or "manual-paste",
            posted_at=now_ist.isoformat(),
            description=jd_text,
            is_manual=True,
        )
        match = score_job(job, master_resume, filters, now=now_ist)
        snap_path = save_jd_snapshot(
            base_dir / "snapshots" / run_date,
            job,
            fit_score=match.fit_score,
            matched_skills=match.matched_skills,
            missing_skills=match.missing_skills,
        )
        match.snapshot_path = str(snap_path.relative_to(base_dir))

        build_dir = base_dir / "builds" / run_date
        pdf_path = render_resume_pdf(match, base_dir / "templates", build_dir / f"{job.file_stem}.pdf")
        outreach_path = render_outreach_note(match, build_dir / f"{job.file_stem}_outreach.txt")
        match.pdf_path = str(pdf_path.relative_to(base_dir))
        match.outreach_path = str(outreach_path.relative_to(base_dir))

        update_skill_gaps(base_dir / "data" / "skill_gaps.json", [match], now=now_ist)
        upsert_shortlisted_rows(base_dir / "data" / "tracker.csv", [match], now=now_ist)
        logger.info(
            "Tailored on-demand PDF for %s - %s (fit=%.0f%%): %s",
            company,
            role,
            match.fit_score * 100,
            match.pdf_path,
        )
        return match
    finally:
        _close_file_handler(logger, fh)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="internship-engine", description="Safe internship search automation")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run the daily aggregator, matcher, PDF builder, and digest")
    p_run.add_argument("--offline", action="store_true", help="Only read local manual_jds/ without network calls")
    p_run.add_argument("--dry-run", action="store_true", help="Do not update seen_jobs, gaps, tracker, or send webhooks")
    p_run.add_argument("--date", help="Override YYYY-MM-DD output folder date")

    p_tailor = sub.add_parser("tailor", help="Tailor a 1-page resume PDF & outreach note for a pasted JD")
    p_tailor.add_argument("--company", required=True)
    p_tailor.add_argument("--role", required=True)
    p_tailor.add_argument("--url", default="")
    jd_group = p_tailor.add_mutually_exclusive_group(required=True)
    jd_group.add_argument("--jd-file", type=Path)
    jd_group.add_argument("--jd-text")

    p_applied = sub.add_parser("mark-applied", help="Mark a shortlisted role as applied & schedule follow-up")
    p_applied.add_argument("query", help="Company, role, or job_key substring")
    p_applied.add_argument("--date", help="Applied date YYYY-MM-DD (default: today)")
    p_applied.add_argument("--days", type=int, default=5, help="Business days until follow-up (default: 5)")
    p_applied.add_argument("--notes", default="")

    p_sent = sub.add_parser("mark-followup-sent", help="Mark a due follow-up as sent")
    p_sent.add_argument("query", help="Company, role, or job_key substring")

    sub.add_parser("followups", help="Show applications due for follow-up today")

    p_gaps = sub.add_parser("gaps", help="Show top missing skills across scanned JDs")
    p_gaps.add_argument("--top", type=int, default=10)

    sub.add_parser("validate", help="Validate master_resume.json and config")

    args = parser.parse_args(argv)

    if args.command == "run":
        result = run_pipeline(offline=args.offline, dry_run=args.dry_run, run_date_str=args.date)
        print(result["digest_text"])
        return 0

    if args.command == "tailor":
        text = args.jd_file.read_text(encoding="utf-8") if args.jd_file else args.jd_text
        match = tailor_single_jd(company=args.company, role=args.role, jd_text=text, url=args.url)
        print(f"Fit: {match.fit_score * 100:.0f}% | Track: {match.track}")
        print(f"Matched: {', '.join(match.matched_skills) or 'None'}")
        print(f"Gaps: {', '.join(match.missing_skills) or 'None'}")
        print(f"PDF: {BASE_DIR / match.pdf_path}")
        print(f"Outreach: {BASE_DIR / match.outreach_path}")
        return 0

    if args.command == "mark-applied":
        app_date = date.fromisoformat(args.date) if args.date else date.today()
        row = mark_applied(
            BASE_DIR / "data" / "tracker.csv",
            args.query,
            applied_on=app_date,
            followup_business_days=args.days,
            notes=args.notes,
        )
        if not row:
            print(f"No matching row found for '{args.query}' in data/tracker.csv")
            return 1
        print(f"Marked applied: {row['company']} - {row['role']} | Follow-up due: {row['followup_due_date']}")
        return 0

    if args.command == "mark-followup-sent":
        row = mark_followup_sent(BASE_DIR / "data" / "tracker.csv", args.query)
        if not row:
            print(f"No matching row found for '{args.query}'")
            return 1
        print(f"Follow-up marked sent: {row['company']} - {row['role']}")
        return 0

    if args.command == "followups":
        due = get_due_followups(BASE_DIR / "data" / "tracker.csv")
        if not due:
            print("No follow-ups due today.")
            return 0
        for r in due:
            print(f"- {r['company']} | {r['role']} | applied {r['applied_date']} | due {r['followup_due_date']} | {r['url']}")
        return 0

    if args.command == "gaps":
        gaps_file = BASE_DIR / "data" / "skill_gaps.json"
        gaps = load_json(gaps_file) if gaps_file.exists() else {}
        if not gaps:
            print("No skill gaps recorded yet.")
            return 0
        for skill, info in list(gaps.items())[: args.top]:
            print(f"- {skill}: {info.get('count', 0)} JD(s) (last: {info.get('last_seen', '')})")
        return 0

    if args.command == "validate":
        resume = load_json(BASE_DIR / "data" / "master_resume.json")
        warnings = validate_master_resume(resume)
        if not warnings:
            print("master_resume.json looks good and customized!")
            return 0
        for w in warnings:
            print(f"WARNING: {w}")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
