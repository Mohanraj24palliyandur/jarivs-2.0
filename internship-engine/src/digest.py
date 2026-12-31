"""Daily digest builder and optional Telegram / Discord / Email notifier."""

from __future__ import annotations

import logging
import os
import smtplib
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import requests

from src.models import MatchResult, atomic_write_text

logger = logging.getLogger("internship_engine.digest")


def _format_age(age_hours: float | None) -> str:
    if age_hours is None:
        return "age unknown"
    if age_hours < 24:
        return f"{age_hours:.0f}h ago"
    return f"{age_hours / 24:.1f}d ago"


def format_digest_markdown(
    run_date: str,
    shortlisted: list[MatchResult],
    skill_gaps: dict[str, Any],
    due_followups: list[dict[str, str]],
    total_fetched: int,
    total_fresh: int,
) -> str:
    """Create a concise daily digest summarizing top matches, gaps, and follow-ups."""
    lines = [
        f"# Internship Engine Daily Digest — {run_date}",
        f"Scanned: {total_fetched} listings | Fresh & relevant: {total_fresh} | Shortlisted: {len(shortlisted)}",
        "",
    ]

    if shortlisted:
        lines.append("## Top Fresh Matches")
        for idx, m in enumerate(shortlisted, start=1):
            age_label = _format_age(m.age_hours)
            matched_str = ", ".join(m.matched_skills[:5]) or "General CS"
            gap_str = ", ".join(m.missing_skills[:4]) or "None"
            lines.extend(
                [
                    f"### {idx}. {m.job.company} — {m.job.role} ({m.fit_score * 100:.0f}% fit | {age_label})",
                    f"- Track: `{m.track}` | Source: {m.job.source}",
                    f"- Matched: {matched_str}",
                    f"- Missing (gaps): {gap_str}",
                    f"- Apply: {m.job.url}",
                    f"- Tailored PDF: `{m.pdf_path}`",
                    f"- Outreach Draft: `{m.outreach_path}`",
                    f"- JD Snapshot: `{m.snapshot_path}`",
                    "",
                ]
            )
    else:
        lines.extend(["## Top Fresh Matches", "No new matching internships found today.", ""])

    if due_followups:
        lines.append("## Follow-Ups Due Today")
        for row in due_followups:
            lines.append(
                f"- **{row['company']} — {row['role']}** (applied {row['applied_date']}, due {row['followup_due_date']}) -> {row['url']}"
            )
        lines.append("")

    top_gaps = list(skill_gaps.items())[:5]
    if top_gaps:
        lines.append("## Top Recurring Skill Gaps (What to Learn Next)")
        for skill, info in top_gaps:
            lines.append(f"- **{skill}**: seen in {info.get('count', 0)} JD(s)")
        lines.append("")

    return "\n".join(lines)


def send_telegram_digest(text: str, bot_token: str, chat_id: str) -> bool:
    """Send digest to Telegram via Bot API (chunked under 4000 chars)."""
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    for start in range(0, len(text), 3800):
        chunk = text[start : start + 3800]
        resp = requests.post(
            url,
            json={"chat_id": chat_id, "text": chunk, "disable_web_page_preview": True},
            timeout=15,
        )
        resp.raise_for_status()
    return True


def send_discord_digest(text: str, webhook_url: str) -> bool:
    """Send digest to Discord webhook (chunked under 1900 chars)."""
    for start in range(0, len(text), 1900):
        chunk = text[start : start + 1900]
        resp = requests.post(webhook_url, json={"content": chunk}, timeout=15)
        resp.raise_for_status()
    return True


def send_email_digest(subject: str, body: str) -> bool:
    """Send digest via SMTP using schedule.env credentials."""
    host = os.getenv("SMTP_HOST", "").strip()
    port = int(os.getenv("SMTP_PORT", "587") or 587)
    user = os.getenv("SMTP_USER", "").strip()
    password = os.getenv("SMTP_PASSWORD", "").strip()
    to_addr = os.getenv("DIGEST_EMAIL_TO", "").strip()
    if not all([host, user, password, to_addr]):
        return False

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = to_addr
    msg.set_content(body)

    with smtplib.SMTP(host, port, timeout=20) as server:
        server.starttls()
        server.login(user, password)
        server.send_message(msg)
    return True


def deliver_digest(
    digest_path: Path,
    digest_text: str,
    run_date: str,
    dry_run: bool = False,
) -> list[str]:
    """Save digest locally and optionally dispatch to configured notification channels."""
    atomic_write_text(digest_path, digest_text)
    channels = [f"file:{digest_path}"]
    if dry_run:
        return channels

    tg_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if tg_token and tg_chat:
        try:
            send_telegram_digest(digest_text, tg_token, tg_chat)
            channels.append("telegram")
        except Exception as exc:
            logger.warning("Telegram digest failed: %s", exc)

    discord_url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
    if discord_url:
        try:
            send_discord_digest(digest_text, discord_url)
            channels.append("discord")
        except Exception as exc:
            logger.warning("Discord digest failed: %s", exc)

    if os.getenv("SMTP_USER", "").strip() and os.getenv("DIGEST_EMAIL_TO", "").strip():
        try:
            if send_email_digest(f"Internship Digest — {run_date}", digest_text):
                channels.append("email")
        except Exception as exc:
            logger.warning("Email digest failed: %s", exc)

    return channels
