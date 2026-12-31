"""Deterministic JD matcher, skill-gap logger, and fail-closed resume tailor.

Rules:
- Never invents skills, projects, or metrics not present in master_resume.json.
- Reorders existing skills, highlights JD matches, and prioritizes the most relevant
  projects and bullets for the target track (e.g., fullstack, backend, frontend).
"""

from __future__ import annotations

import copy
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.aggregator import compute_age_hours
from src.models import JobPosting, MatchResult, atomic_write_json

# Canonical tech taxonomy for accurate skill extraction & gap logging.
# Maps canonical display name -> list of literal matching patterns (case-insensitive).
TECH_TAXONOMY: dict[str, list[str]] = {
    "Java": ["java", "core java", "jdk"],
    "Python": ["python", "python3"],
    "JavaScript": ["javascript", "es6", "ecmascript"],
    "TypeScript": ["typescript"],
    "C++": ["c++"],
    "C#": ["c#"],
    "Go": ["golang"],
    "SQL": ["sql", "t-sql", "pl/sql"],
    "HTML/CSS": ["html", "html5", "css", "css3"],
    "Tailwind CSS": ["tailwind", "tailwindcss"],
    "React": ["react", "reactjs", "react.js"],
    "Next.js": ["next.js", "nextjs"],
    "Angular": ["angular", "angularjs"],
    "Vue.js": ["vue", "vuejs", "vue.js"],
    "Node.js": ["node.js", "nodejs", "node js"],
    "Express": ["express", "expressjs", "express.js"],
    "FastAPI": ["fastapi"],
    "Flask": ["flask"],
    "Django": ["django"],
    "Spring Boot": ["spring boot", "springboot", "spring framework"],
    "REST APIs": ["rest api", "rest apis", "restful", "rest"],
    "GraphQL": ["graphql"],
    "PostgreSQL": ["postgresql", "postgres"],
    "MySQL": ["mysql"],
    "MongoDB": ["mongodb", "mongo"],
    "SQLite": ["sqlite"],
    "Redis": ["redis"],
    "Git": ["git", "github", "gitlab"],
    "Docker": ["docker", "containers", "containerization"],
    "Kubernetes": ["kubernetes", "k8s"],
    "AWS": ["aws", "amazon web services"],
    "GCP": ["gcp", "google cloud"],
    "Azure": ["azure"],
    "Linux": ["linux", "bash", "shell scripting"],
    "CI/CD": ["ci/cd", "github actions", "jenkins"],
    "Pytest": ["pytest", "unit testing", "automated testing"],
    "Jest": ["jest", "vitest", "react testing library"],
    "Data Structures & Algorithms": ["data structures", "algorithms", "dsa", "oop", "object-oriented"],
    "System Design": ["system design", "microservices", "distributed systems"],
    "Pandas": ["pandas", "numpy"],
    "Machine Learning": ["machine learning", "scikit-learn", "pytorch", "tensorflow"],
}

TRACK_KEYWORDS: dict[str, list[str]] = {
    "fullstack": ["full stack", "full-stack", "fullstack", "mern", "mean", "frontend and backend"],
    "backend": ["backend", "back-end", "back end", "api", "microservices", "server-side", "distributed"],
    "frontend": ["frontend", "front-end", "front end", "ui developer", "react", "angular", "vue"],
}


def _compile_alias_pattern(alias: str) -> re.Pattern[str]:
    """Compile a boundary-safe regex that handles symbols like C++, C#, Node.js."""
    escaped = re.escape(alias.strip().lower())
    return re.compile(rf"(?<![a-z0-9_+#]){escaped}(?![a-z0-9_+#])", re.IGNORECASE)


def extract_jd_skills(
    jd_text: str,
    master_resume: dict[str, Any],
) -> tuple[set[str], set[str]]:
    """Return (taxonomy_skills_found, user_skill_names_matched) from the JD text."""
    text = jd_text or ""
    found_canonical: set[str] = set()
    for canonical, aliases in TECH_TAXONOMY.items():
        for alias in aliases:
            if _compile_alias_pattern(alias).search(text):
                found_canonical.add(canonical)
                break

    matched_user_skills: set[str] = set()
    for group in master_resume.get("skills", []):
        for item in group.get("items", []):
            name = item["name"]
            aliases = list(item.get("aliases", [])) + [name]
            for alias in aliases:
                if _compile_alias_pattern(alias).search(text):
                    matched_user_skills.add(name)
                    break

    return found_canonical, matched_user_skills


def detect_track(job: JobPosting) -> str:
    """Detect the primary engineering track for the posting."""
    title = job.role.lower()
    combined = f"{title}\n{job.description.lower()[:2500]}"
    # Prioritize explicit title match first
    for track, kws in TRACK_KEYWORDS.items():
        if any(kw in title for kw in kws):
            return track
    # Fallback to description counts
    best_track = "default"
    best_hits = 0
    for track, kws in TRACK_KEYWORDS.items():
        hits = sum(combined.count(kw) for kw in kws)
        if hits > best_hits:
            best_hits = hits
            best_track = track
    return best_track if best_hits > 0 else "default"


def _user_has_canonical_skill(canonical: str, master_resume: dict[str, Any]) -> bool:
    """Check if any real skill in master_resume.json maps to `canonical`."""
    canon_aliases = {a.lower() for a in TECH_TAXONOMY.get(canonical, [canonical])}
    canon_aliases.add(canonical.lower())
    for group in master_resume.get("skills", []):
        for item in group.get("items", []):
            user_aliases = {a.lower() for a in item.get("aliases", [])}
            user_aliases.add(item["name"].lower())
            if canon_aliases & user_aliases:
                return True
    return False


def _score_bullet(bullet: dict[str, Any], jd_lower: str, track: str, jd_tokens: set[str]) -> float:
    score = 0.0
    tags = {t.lower() for t in bullet.get("tags", [])}
    keywords = {k.lower() for k in bullet.get("keywords", [])}
    if track in tags:
        score += 3.0
    if "default" in tags:
        score += 0.5
    for kw in keywords:
        if kw in jd_lower:
            score += 2.0
    for tok in jd_tokens:
        if tok in tags or tok in keywords:
            score += 1.0
    return score


def build_tailored_resume(
    master_resume: dict[str, Any],
    job: JobPosting,
    track: str,
    matched_user_skills: set[str],
    jd_canonical_skills: set[str],
) -> tuple[dict[str, Any], str, str]:
    """Build a tailored resume dict strictly from existing master_resume.json entries."""
    resume = copy.deepcopy(master_resume)
    basics = resume.get("basics", {})
    headlines = basics.get("headlines", {})
    headline = headlines.get(track) or headlines.get("default") or ""

    contact_parts = [
        basics.get("location", ""),
        basics.get("phone", ""),
        basics.get("email", ""),
        basics.get("github", ""),
        basics.get("linkedin", ""),
        basics.get("portfolio", ""),
    ]
    contact_line = " | ".join(p for p in contact_parts if p)

    # 1. Reorder skill groups and items so matched/track-relevant skills appear first
    jd_lower = f"{job.role}\n{job.description}".lower()
    jd_tokens = {s.lower() for s in jd_canonical_skills}

    tailored_skill_groups: list[dict[str, Any]] = []
    for group in resume.get("skills", []):
        scored_items = []
        group_hits = 0
        for idx, item in enumerate(group.get("items", [])):
            is_matched = item["name"] in matched_user_skills
            tags = {t.lower() for t in item.get("tags", [])}
            track_hit = 1 if track in tags else 0
            if is_matched:
                group_hits += 1
            scored_items.append(
                (
                    (1 if is_matched else 0, track_hit, -idx),
                    {"name": item["name"], "matched": is_matched},
                )
            )
        scored_items.sort(key=lambda x: x[0], reverse=True)
        tailored_skill_groups.append(
            {
                "category": group["category"],
                "items": [s[1] for s in scored_items],
                "_group_score": (group_hits, sum(1 for s in scored_items if s[0][1] > 0)),
            }
        )
    tailored_skill_groups.sort(key=lambda g: g["_group_score"], reverse=True)
    for g in tailored_skill_groups:
        g.pop("_group_score", None)

    # 2. Prioritize projects and bullets most aligned to JD & track
    scored_projects = []
    for idx, proj in enumerate(resume.get("projects", [])):
        proj_tags = {t.lower() for t in proj.get("tags", [])}
        proj_score = 4.0 if track in proj_tags else 0.0
        stack_hits = sum(1 for tech in proj.get("tech_stack", []) if tech.lower() in jd_lower)
        proj_score += stack_hits * 2.5

        scored_bullets = []
        for b_idx, b in enumerate(proj.get("bullets", [])):
            b_score = _score_bullet(b, jd_lower, track, jd_tokens)
            proj_score += b_score * 0.5
            scored_bullets.append(((b_score, -b_idx), b["text"]))
        scored_bullets.sort(key=lambda x: x[0], reverse=True)

        # Highlight matched tech in project tech stack order
        tech_ordered = sorted(
            proj.get("tech_stack", []),
            key=lambda t: (1 if t.lower() in jd_lower else 0),
            reverse=True,
        )
        scored_projects.append(
            (
                (proj_score, -idx),
                {
                    "name": proj["name"],
                    "tech_line": ", ".join(tech_ordered),
                    "url": proj.get("url", ""),
                    "bullets": [b[1] for b in scored_bullets],
                },
            )
        )
    scored_projects.sort(key=lambda p: p[0], reverse=True)
    ordered_projects = [p[1] for p in scored_projects]
    top_proj_name = ordered_projects[0]["name"] if ordered_projects else ""
    top_proj_url = ordered_projects[0]["url"] if ordered_projects else ""

    # 3. Education coursework sorted by relevance
    tailored_edu = []
    for edu in resume.get("education", []):
        courses = edu.get("coursework", [])
        ordered_courses = sorted(
            courses,
            key=lambda c: (1 if track in {t.lower() for t in c.get("tags", [])} else 0),
            reverse=True,
        )
        tailored_edu.append(
            {
                "degree": edu.get("degree", ""),
                "institution": edu.get("institution", ""),
                "location": edu.get("location", ""),
                "graduation": edu.get("graduation", ""),
                "gpa": edu.get("gpa", ""),
                "coursework_line": ", ".join(c["name"] for c in ordered_courses),
            }
        )

    # 4. Experience & Achievements
    tailored_exp = []
    for exp in resume.get("experience", []):
        bullets = [
            b["text"]
            for b in sorted(
                exp.get("bullets", []),
                key=lambda item: _score_bullet(item, jd_lower, track, jd_tokens),
                reverse=True,
            )
        ]
        tailored_exp.append(
            {
                "role": exp.get("role", ""),
                "organization": exp.get("organization", ""),
                "period": exp.get("period", ""),
                "bullets": bullets,
            }
        )

    tailored_ach = [
        a["text"]
        for a in sorted(
            resume.get("achievements", []),
            key=lambda a: (1 if track in {t.lower() for t in a.get("tags", [])} else 0),
            reverse=True,
        )
    ]

    tailored_dict = {
        "basics": basics,
        "headline": headline,
        "contact_line": contact_line,
        "education": tailored_edu,
        "skill_groups": tailored_skill_groups,
        "projects": ordered_projects,
        "experience": tailored_exp,
        "achievements": tailored_ach,
    }
    return tailored_dict, top_proj_name, top_proj_url


def score_job(
    job: JobPosting,
    master_resume: dict[str, Any],
    filters: dict[str, Any],
    now: datetime | None = None,
) -> MatchResult:
    """Score a job deterministically and produce a fail-closed tailored resume."""
    full_text = f"{job.role}\n{job.description}"
    jd_canonical, matched_user_skills = extract_jd_skills(full_text, master_resume)
    track = detect_track(job)

    missing_skills = sorted(
        canon for canon in jd_canonical if not _user_has_canonical_skill(canon, master_resume)
    )
    matched_canonical = sorted(canon for canon in jd_canonical if canon not in missing_skills)

    # Combine canonical matches with any user-specific skill matches
    matched_display = sorted(set(matched_canonical) | matched_user_skills)

    if jd_canonical:
        skill_ratio = len(matched_canonical) / len(jd_canonical)
    else:
        skill_ratio = 0.25 if matched_user_skills else 0.1

    # Role keyword alignment
    target_roles = [r.lower() for r in filters.get("target_roles", [])]
    title_lower = job.role.lower()
    role_match = 1.0 if any(r in title_lower for r in target_roles) else 0.3

    # Freshness boost (<48h default)
    age_h = compute_age_hours(job.posted_at, now=now)
    fresh_hours = float(filters.get("fresh_boost_hours", 48))
    fresh_score = 1.0 if (age_h is not None and age_h <= fresh_hours) else 0.4

    fit_score = min(1.0, (0.65 * skill_ratio) + (0.20 * role_match) + (0.15 * fresh_score))

    tailored_resume, top_proj_name, top_proj_url = build_tailored_resume(
        master_resume=master_resume,
        job=job,
        track=track,
        matched_user_skills=matched_user_skills,
        jd_canonical_skills=jd_canonical,
    )

    return MatchResult(
        job=job,
        fit_score=round(fit_score, 4),
        track=track,
        matched_skills=matched_display,
        missing_skills=missing_skills,
        age_hours=age_h,
        tailored_resume=tailored_resume,
        top_project_name=top_proj_name,
        top_project_url=top_proj_url,
    )


def update_skill_gaps(
    skill_gaps_path: Path,
    results: list[MatchResult],
    now: datetime | None = None,
) -> dict[str, Any]:
    """Increment running frequency counters for missing JD skills atomically."""
    if skill_gaps_path.exists():
        try:
            data = json.loads(skill_gaps_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            data = {}
    else:
        data = {}

    today_str = (now or datetime.now(timezone.utc)).date().isoformat()
    for res in results:
        role_label = f"{res.job.company}: {res.job.role}"
        for skill in res.missing_skills:
            entry = data.get(skill, {"count": 0, "last_seen": today_str, "sample_roles": []})
            entry["count"] = int(entry.get("count", 0)) + 1
            entry["last_seen"] = today_str
            samples = list(entry.get("sample_roles", []))
            if role_label not in samples:
                samples.append(role_label)
            entry["sample_roles"] = samples[-5:]
            data[skill] = entry

    # Sort descending by count for easy reading
    sorted_data = dict(
        sorted(data.items(), key=lambda kv: (-int(kv[1].get("count", 0)), kv[0].lower()))
    )
    atomic_write_json(skill_gaps_path, sorted_data)
    return sorted_data
