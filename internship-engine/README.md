# Internship Engine

A fast, safe, human-in-the-loop internship search engine built to eliminate zero-reply portal spam without violating platform Terms of Service.

## Folder Structure

```text
internship-engine/
├── config/
│   ├── feeds.yaml             # Public ATS boards (Greenhouse/Lever/Ashby), RSS feeds, filters
│   └── schedule.env.example   # Optional Telegram / Discord / SMTP email digest credentials
├── data/
│   ├── master_resume.json     # Your real skills, projects, bullets, coursework (source of truth)
│   ├── seen_jobs.sqlite       # Deduplication & repost detection store
│   ├── skill_gaps.json        # Running count of missing JD skills across listings
│   └── tracker.csv            # Application tracker & 5-business-day follow-up queue
├── manual_jds/                # Drop copied JDs (.txt/.md) from Internshala / LinkedIn / Wellfound
├── snapshots/                 # Dated plain-text JD archives for interview prep
├── builds/                    # Dated 1-page ATS-safe PDFs, outreach drafts, and digest.md
├── templates/
│   └── resume_single_col.html # Clean 1-column ATS-safe template
├── src/
│   ├── aggregator.py          # Fetches feeds, drops >7d & reposts, saves JD snapshots
│   ├── matcher.py             # Deterministic JD scoring, skill-gap logger, fail-closed tailoring
│   ├── renderer.py            # 1-page PDF generator (auto-trims overflow) + outreach drafter
│   ├── tracker.py             # CSV tracker & business-day follow-up reminders
│   ├── digest.py              # Builds digest.md & dispatches optional Telegram/Discord/Email
│   └── pipeline.py            # CLI & daily orchestrator
├── logs/
│   └── pipeline.log
├── setup_scheduler.ps1        # Registers daily 07:30 Windows Task Scheduler job
└── tests/
```

## Quick Start (5 Minutes)

1. **Edit your real resume data** in [data/master_resume.json](data/master_resume.json) and verify with:
   ```powershell
   cd d:\jarvis\internship-engine
   python -m src.pipeline validate
   ```
2. **Add company boards or RSS feeds** in [config/feeds.yaml](config/feeds.yaml) (Greenhouse, Lever, Ashby, RSS) and/or drop copied JDs into `manual_jds/`.
3. **Run the pipeline**:
   ```powershell
   # Offline test on manual_jds/ only
   python -m src.pipeline run --offline

   # Full run (fetches enabled online feeds + manual_jds/)
   python -m src.pipeline run
   ```
4. **Tailor instantly for a single Internshala/LinkedIn/Wellfound JD**:
   ```powershell
   python -m src.pipeline tailor --company "Acme" --role "Full Stack Intern" --jd-text "Looking for React, Node.js, PostgreSQL, Docker..."
   ```
5. **Track applications & follow-ups** (auto-schedules +5 business days):
   ```powershell
   python -m src.pipeline mark-applied "Acme"
   python -m src.pipeline followups
   python -m src.pipeline gaps
   ```
6. **Optional Daily Automation at 07:30**:
   - Copy `config/schedule.env.example` to `config/schedule.env` and add Telegram/Discord/SMTP credentials if you want mobile/email digests.
   - Run `.\setup_scheduler.ps1` in PowerShell to register the daily Windows Scheduled Task.
