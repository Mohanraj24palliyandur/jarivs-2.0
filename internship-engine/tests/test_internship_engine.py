"""Unit and end-to-end tests for internship-engine."""

from __future__ import annotations

import json
import logging
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import fitz

ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

from src.aggregator import (  # noqa: E402
    JobDatabase,
    parse_arbeitnow_payload,
    parse_manual_jd_file,
    parse_remotive_payload,
    parse_rss_xml,
    passes_filters,
)
from src.matcher import extract_jd_skills, score_job  # noqa: E402
from src.models import JobPosting, add_business_days  # noqa: E402
from src.pipeline import run_pipeline, tailor_single_jd  # noqa: E402
from src.renderer import render_resume_pdf  # noqa: E402
from src.tracker import TRACKER_COLUMNS, get_due_followups, mark_applied, mark_followup_sent  # noqa: E402


class InternshipEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.master_resume = json.loads(
            (ENGINE_ROOT / "data" / "master_resume.json").read_text(encoding="utf-8")
        )

    def tearDown(self) -> None:
        logger = logging.getLogger("internship_engine")
        for h in list(logger.handlers):
            logger.removeHandler(h)
            h.close()

    def _make_workspace(self, tmp_dir: Path) -> Path:
        for sub in ("config", "data", "templates", "manual_jds", "snapshots", "builds", "logs"):
            (tmp_dir / sub).mkdir(parents=True, exist_ok=True)
        shutil.copy(ENGINE_ROOT / "config" / "feeds.yaml", tmp_dir / "config" / "feeds.yaml")
        shutil.copy(ENGINE_ROOT / "data" / "master_resume.json", tmp_dir / "data" / "master_resume.json")
        (tmp_dir / "data" / "tracker.csv").write_text(",".join(TRACKER_COLUMNS) + "\n", encoding="utf-8")
        (tmp_dir / "data" / "skill_gaps.json").write_text("{}\n", encoding="utf-8")
        shutil.copy(
            ENGINE_ROOT / "templates" / "resume_single_col.html",
            tmp_dir / "templates" / "resume_single_col.html",
        )
        return tmp_dir

    def test_skill_extraction_word_boundaries_and_gaps(self) -> None:
        jd = (
            "We need a Full Stack Intern familiar with React, Node.js, PostgreSQL, "
            "REST APIs, Docker, and Kubernetes. JavaScript is required (Java is not required)."
        )
        canonical, user_skills = extract_jd_skills(jd, self.master_resume)
        self.assertIn("React", canonical)
        self.assertIn("Node.js", canonical)
        self.assertIn("PostgreSQL", canonical)
        self.assertIn("Docker", canonical)
        self.assertIn("Kubernetes", canonical)
        self.assertIn("JavaScript", user_skills)

        job = JobPosting(
            job_key="test:1",
            company="Acme",
            role="Full Stack Developer Intern",
            source="Test",
            url="https://example.com/1",
            posted_at=datetime.now(timezone.utc).isoformat(),
            description=jd,
        )
        match = score_job(
            job,
            self.master_resume,
            {"target_roles": ["full stack"], "fresh_boost_hours": 48},
        )
        self.assertEqual(match.track, "fullstack")
        self.assertIn("Docker", match.missing_skills)
        self.assertIn("Kubernetes", match.missing_skills)
        all_rendered_skills = [
            item["name"]
            for grp in match.tailored_resume["skill_groups"]
            for item in grp["items"]
        ]
        self.assertNotIn("Docker", all_rendered_skills)
        self.assertNotIn("Kubernetes", all_rendered_skills)
        self.assertIn("TaskFlow", match.top_project_name)

    def test_filters_drop_senior_and_stale_jobs(self) -> None:
        now = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
        filters = {
            "intern_keywords": ["intern", "internship"],
            "exclude_title_keywords": ["senior", "lead"],
            "max_age_days": 7,
            "preferred_locations": ["remote", "bengaluru"],
        }
        senior_job = JobPosting(
            job_key="j1",
            company="Co",
            role="Senior Software Engineer",
            source="RSS",
            url="https://x/1",
            posted_at=now.isoformat(),
            description="Internship mentorship available",
        )
        ok, reason = passes_filters(senior_job, filters, now=now)
        self.assertFalse(ok)
        self.assertIn("excluded_title", reason)

        stale_job = JobPosting(
            job_key="j2",
            company="Co",
            role="Backend Intern",
            source="RSS",
            url="https://x/2",
            posted_at=(now - timedelta(days=10)).isoformat(),
            description="Backend intern",
        )
        ok, reason = passes_filters(stale_job, filters, now=now)
        self.assertFalse(ok)
        self.assertTrue(reason.startswith("stale:"))

        fresh_job = JobPosting(
            job_key="j3",
            company="Co",
            role="Backend Intern",
            source="RSS",
            url="https://x/3",
            location="Remote - India",
            posted_at=(now - timedelta(hours=12)).isoformat(),
            description="Python FastAPI intern",
        )
        ok, reason = passes_filters(fresh_job, filters, now=now)
        self.assertTrue(ok)
        self.assertEqual(reason, "ok")

    def test_repost_deduplication(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = JobDatabase(Path(tmp) / "seen.sqlite")
            j1 = JobPosting(job_key="gh:101", company="Acme", role="Backend Intern", source="GH", url="https://a/1")
            j2 = JobPosting(job_key="gh:999", company="Acme", role="Backend Intern", source="GH", url="https://a/2")
            self.assertEqual(db.is_seen_or_repost(j1), (False, ""))
            db.record_job(j1)
            self.assertTrue(db.is_seen_or_repost(j1)[0])
            seen, reason = db.is_seen_or_repost(j2)
            self.assertTrue(seen)
            self.assertTrue(reason.startswith("repost_of:"))

    def test_rss_parsing(self) -> None:
        rss = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel><title>Jobs</title>
        <item>
          <title>Full Stack Intern - StartupXYZ</title>
          <link>https://example.com/jobs/42</link>
          <pubDate>Fri, 25 Dec 2026 10:00:00 GMT</pubDate>
          <description>&lt;p&gt;React and Node.js internship&lt;/p&gt;</description>
        </item>
        </channel></rss>"""
        jobs = parse_rss_xml(rss, "TestRSS")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].company, "StartupXYZ")
        self.assertEqual(jobs[0].role, "Full Stack Intern")
        self.assertIn("React and Node.js", jobs[0].description)

    def test_remotive_and_arbeitnow_payload_parsing(self) -> None:
        remotive_data = {
            "jobs": [
                {
                    "id": 123,
                    "title": "Software Engineering Intern",
                    "company_name": "RemoteCo",
                    "url": "https://remotive.com/jobs/123",
                    "candidate_required_location": "Anywhere",
                    "publication_date": "2026-12-26T10:00:00",
                    "description": "<p>Python and SQL</p>",
                }
            ]
        }
        r_jobs = parse_remotive_payload(remotive_data)
        self.assertEqual(len(r_jobs), 1)
        self.assertEqual(r_jobs[0].job_key, "remotive:123")
        self.assertEqual(r_jobs[0].company, "RemoteCo")
        self.assertIn("Python and SQL", r_jobs[0].description)

        arbeitnow_data = {
            "data": [
                {
                    "slug": "backend-intern-1",
                    "title": "Backend Intern",
                    "company_name": "EuroTech",
                    "url": "https://www.arbeitnow.com/jobs/backend-intern-1",
                    "location": "Berlin",
                    "remote": True,
                    "created_at": 1766700000,
                    "description": "<p>FastAPI &amp; PostgreSQL</p>",
                }
            ]
        }
        a_jobs = parse_arbeitnow_payload(arbeitnow_data)
        self.assertEqual(len(a_jobs), 1)
        self.assertEqual(a_jobs[0].job_key, "arbeitnow:backend-intern-1")
        self.assertIn("Remote", a_jobs[0].location)
        self.assertIn("FastAPI & PostgreSQL", a_jobs[0].description)

    def test_pdf_renders_one_page_and_trims_overflow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workspace = self._make_workspace(Path(tmp))
            heavy_resume = json.loads(json.dumps(self.master_resume))
            for i in range(5):
                heavy_resume["projects"].append(
                    {
                        "id": f"extra_{i}",
                        "name": f"Extra Project {i}",
                        "tech_stack": ["Python", "SQL"],
                        "url": f"github.com/user/extra-{i}",
                        "tags": ["backend"],
                        "bullets": [
                            {
                                "text": f"Bullet {j} describing backend work for project {i} " * 2,
                                "tags": ["backend"],
                                "keywords": ["python"],
                            }
                            for j in range(4)
                        ],
                    }
                )
            job = JobPosting(
                job_key="pdf:1",
                company="Acme",
                role="Backend Intern",
                source="Manual",
                url="https://example.com",
                description="Python FastAPI SQLite REST APIs",
            )
            match = score_job(job, heavy_resume, {"target_roles": ["backend"]})
            pdf_path = workspace / "builds" / "test_resume.pdf"
            render_resume_pdf(match, workspace / "templates", pdf_path)
            self.assertTrue(pdf_path.exists())
            with fitz.open(pdf_path) as doc:
                self.assertEqual(len(doc), 1)
                extracted = doc[0].get_text()
                self.assertTrue("TaskFlow" in extracted or "QuickLink" in extracted)

    def test_end_to_end_offline_pipeline_and_tracker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workspace = self._make_workspace(Path(tmp))
            jd_file = workspace / "manual_jds" / "acme__fullstack_intern.txt"
            jd_file.write_text(
                "Company: Acme Labs\n"
                "Role: Full Stack Developer Intern\n"
                "URL: https://wellfound.com/jobs/999\n"
                "Location: Remote, India\n\n"
                "Looking for a CS intern with React, Node.js, PostgreSQL, REST APIs, Git, and Docker.",
                encoding="utf-8",
            )
            parsed = parse_manual_jd_file(jd_file)
            self.assertEqual(parsed.company, "Acme Labs")
            self.assertEqual(parsed.role, "Full Stack Developer Intern")

            summary = run_pipeline(base_dir=workspace, offline=True, run_date_str="2026-12-26")
            self.assertEqual(summary["fetched"], 1)
            self.assertEqual(summary["shortlisted"], 1)

            pdf_files = list((workspace / "builds" / "2026-12-26").glob("*.pdf"))
            outreach_files = list((workspace / "builds" / "2026-12-26").glob("*_outreach.txt"))
            snap_files = list((workspace / "snapshots" / "2026-12-26").glob("*.txt"))
            self.assertEqual(len(pdf_files), 1)
            self.assertEqual(len(outreach_files), 1)
            self.assertEqual(len(snap_files), 1)
            self.assertIn("Hi [Name]", outreach_files[0].read_text(encoding="utf-8"))

            gaps = json.loads((workspace / "data" / "skill_gaps.json").read_text(encoding="utf-8"))
            self.assertEqual(gaps["Docker"]["count"], 1)

            tracker_csv = workspace / "data" / "tracker.csv"
            updated = mark_applied(
                tracker_csv,
                "Acme Labs",
                applied_on=date(2026, 12, 26),
                followup_business_days=5,
            )
            self.assertIsNotNone(updated)
            assert updated is not None
            self.assertEqual(
                updated["followup_due_date"],
                add_business_days(date(2026, 12, 26), 5).isoformat(),
            )
            due = get_due_followups(tracker_csv, today=date(2027, 1, 5))
            self.assertEqual(len(due), 1)
            mark_followup_sent(tracker_csv, "Acme Labs")
            self.assertEqual(get_due_followups(tracker_csv, today=date(2027, 1, 5)), [])

            summary2 = run_pipeline(base_dir=workspace, offline=True, run_date_str="2026-12-26")
            self.assertEqual(summary2["shortlisted"], 0)

            ondemand = tailor_single_jd(
                company="Razorpay",
                role="Backend Engineering Intern",
                jd_text="Build REST APIs using Python, FastAPI, SQL, and Redis.",
                base_dir=workspace,
            )
            self.assertEqual(ondemand.track, "backend")
            self.assertTrue((workspace / ondemand.pdf_path).exists())


if __name__ == "__main__":
    unittest.main()
