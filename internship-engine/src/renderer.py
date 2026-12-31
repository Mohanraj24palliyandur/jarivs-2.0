"""ATS-safe 1-page PDF renderer (via PyMuPDF Story) and outreach note drafter."""

from __future__ import annotations

import copy
import io
import logging
from pathlib import Path
from typing import Any

import fitz
from jinja2 import Environment, FileSystemLoader, select_autoescape

from src.models import MatchResult, atomic_write_bytes, atomic_write_text

logger = logging.getLogger("internship_engine.renderer")

A4_RECT = fitz.paper_rect("a4")
PAGE_MARGIN_RECT = fitz.Rect(34, 30, A4_RECT.width - 34, A4_RECT.height - 30)


def _render_html(template_dir: Path, template_name: str, context: dict[str, Any]) -> str:
    env = Environment(
        loader=FileSystemLoader(str(template_dir)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    template = env.get_template(template_name)
    return template.render(**context)


def _html_to_single_page_pdf_bytes(html_content: str) -> tuple[bytes, int, int]:
    """Render HTML into an A4 PDF in memory; return (pdf_bytes, more_flag, page_count)."""
    buf = io.BytesIO()
    story = fitz.Story(html=html_content)
    writer = fitz.DocumentWriter(buf)
    device = writer.begin_page(A4_RECT)
    more, _ = story.place(PAGE_MARGIN_RECT)
    story.draw(device, None)
    writer.end_page()
    writer.close()
    pdf_bytes = buf.getvalue()
    with fitz.open("pdf", pdf_bytes) as doc:
        page_count = len(doc)
    return pdf_bytes, more, page_count


def _trim_one_step(resume_ctx: dict[str, Any]) -> bool:
    """Trim the lowest-priority optional detail to fit within 1 page. Returns False if nothing left."""
    achievements = resume_ctx.get("achievements") or []
    if achievements:
        achievements.pop()
        return True

    projects = resume_ctx.get("projects") or []
    # First trim extra bullets from lowest-ranked projects down to 1 bullet each
    for proj in reversed(projects):
        if len(proj.get("bullets", [])) > 1:
            proj["bullets"].pop()
            return True

    # Next trim experience bullets down to 1
    for exp in reversed(resume_ctx.get("experience") or []):
        if len(exp.get("bullets", [])) > 1:
            exp["bullets"].pop()
            return True

    # Next drop lowest-ranked 3rd+ project
    if len(projects) > 2:
        projects.pop()
        return True

    # Next drop coursework line from education
    for edu in resume_ctx.get("education") or []:
        if edu.get("coursework_line"):
            edu["coursework_line"] = ""
            return True

    # Finally drop experience if still overflowing
    if resume_ctx.get("experience"):
        resume_ctx["experience"].pop()
        return True

    return False


def render_resume_pdf(
    match: MatchResult,
    template_dir: Path,
    output_pdf_path: Path,
    template_name: str = "resume_single_col.html",
) -> Path:
    """Render a tailored 1-page ATS-friendly PDF, auto-trimming if needed."""
    ctx = copy.deepcopy(match.tailored_resume)
    for attempt in range(25):
        html_content = _render_html(template_dir, template_name, ctx)
        pdf_bytes, more, page_count = _html_to_single_page_pdf_bytes(html_content)
        if more == 0 and page_count == 1:
            if attempt > 0:
                logger.info(
                    "Trimmed %d low-priority item(s) so %s fits cleanly on 1 page",
                    attempt,
                    output_pdf_path.name,
                )
            atomic_write_bytes(output_pdf_path, pdf_bytes)
            return output_pdf_path
        if not _trim_one_step(ctx):
            logger.warning(
                "Could not trim %s further to fit 1 page (writing best effort)",
                output_pdf_path.name,
            )
            atomic_write_bytes(output_pdf_path, pdf_bytes)
            return output_pdf_path

    atomic_write_bytes(output_pdf_path, pdf_bytes)
    return output_pdf_path


def build_outreach_text(match: MatchResult) -> str:
    """Draft concise human-reviewed outreach messages referencing real projects & skills."""
    job = match.job
    skills_str = ", ".join(match.matched_skills[:3]) or "software development"
    proj_name = match.top_project_name or "my recent project"
    proj_ref = f"{proj_name} ({match.top_project_url})" if match.top_project_url else proj_name
    student_name = match.tailored_resume.get("basics", {}).get("name", "Your Name")

    linkedin_dm = (
        f"Hi [Name], I just applied for the {job.role} role at {job.company}. "
        f"I've built projects using {skills_str}—most recently {proj_ref}—and would love to be "
        f"considered or learn what your team looks for in interns!"
    )

    email_subject = f"Application: {job.role} at {job.company} ({skills_str})"
    email_body = (
        f"Hi [Name],\n\n"
        f"I recently applied for the {job.role} opening at {job.company} ({job.url}). "
        f"I've been building hands-on projects with {skills_str}, including {proj_ref}.\n\n"
        f"I've attached my one-page resume tailored to your stack. If you have a minute to "
        f"review or point me to the right hiring contact, I'd really appreciate it.\n\n"
        f"Best regards,\n{student_name}"
    )

    internshala_answer = (
        f"I'm a strong fit for the {job.role} role at {job.company} because I actively build with "
        f"{skills_str}. For example, in {proj_ref}, I worked end-to-end on features directly aligned "
        f"with your requirements, and I can ramp up quickly from day one."
    )

    sections = [
        f"# Outreach Drafts — {job.company} | {job.role}",
        f"Fit Score: {match.fit_score * 100:.0f}% | Track: {match.track}",
        f"Apply Link: {job.url}",
        "",
        "## 1. LinkedIn Referral / Recruiter DM (Copy & Tweak)",
        linkedin_dm,
        "",
        "## 2. Short Cold Email",
        f"Subject: {email_subject}",
        email_body,
        "",
        "## 3. Internshala 'Why Should You Be Hired?' Snippet",
        internshala_answer,
        "",
    ]
    return "\n".join(sections)


def render_outreach_note(match: MatchResult, output_path: Path) -> Path:
    """Save outreach drafts atomically."""
    content = build_outreach_text(match)
    atomic_write_text(output_path, content)
    return output_path
