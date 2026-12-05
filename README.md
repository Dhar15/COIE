# COIE - Career Outreach Intelligence Engine

> A personal job search automation system that scrapes, scores, and surfaces the best roles for you - then helps you reach out to the right recruiter.

![Pipeline Overview](screenshots/Pipeline%20Overview.png)
![Job Feed](screenshots/Job%20Feed.png)
![Outreach Engine](screenshots/Outreach%20Queue.png)

---

## What It Does

COIE runs automatically twice a day and:

1. **Scrapes** LinkedIn, Naukri, and Indeed in parallel for desired roles at desired locations (last 3 days only)
2. **Scores** each job against your resume: a profile (years of experience, skills) is extracted from the resume, jobs are shortlisted by cheap signals, and an LLM judge scores the shortlist with a one-line reason
3. **Checks** that the top matches are still live and drops expired listings
4. **Surfaces** high-match jobs in a live dashboard with filters, status tracking, a "why this score" hover, and Excel export
5. **Emails** you a digest with the top 10 matches and direct apply links - readable on your phone
6. **Discovers** recruiter contacts via Hunter.io (India-filtered) when you decide to pursue a role
7. **Drafts** a personalized 4-6 line outreach email via Groq - opens pre-filled in Gmail

---

## Architecture

```
Windows Task Scheduler (9am + 6pm)
        ↓
scheduler/runner.py            ← orchestrates the pipeline
    ├── scraper/                ← Playwright scrapers, run in parallel (LinkedIn + Naukri + Indeed)
    ├── scorer/                 ← resume profile + cheap shortlist + LLM judge
    ├── scraper/liveness.py     ← expired-link check on top matches
    ├── storage/                ← SQLite database (auto-cleans stale jobs)
    └── scheduler/notify.py    ← Gmail HTML digest (top 10 matches)

FastAPI (uvicorn, always-on)
    └── api/main.py             ← REST API + serves React dashboard

React Dashboard (dashboard/)
    └── src/App.jsx             ← Pipeline, Job Feed, Outreach Queue, Settings

On-demand (user-triggered)
    ├── recruiter/hunter.py     ← Hunter.io recruiter discovery (India-filtered)
    └── outreach/generator.py  ← Groq email generation
```

---

## Tech Stack

| Layer | Technology |
|-------|------------|
| Scraping | Playwright (Python), browsers run off-screen |
| Resume profile | Groq LLM (cached), with a layout-based fallback |
| Scoring | sentence-transformers (all-MiniLM-L6-v2) + skill overlap shortlist, Groq LLM judge |
| Backend | FastAPI + uvicorn |
| Database | SQLite |
| Frontend | React + Vite |
| LLM (profile, judge, emails) | Groq API, `openai/gpt-oss-20b` by default (configurable) - free |
| Recruiter Search | Hunter.io - free tier |
| Notifications | Python smtplib + Gmail |
| Scheduling | Windows Task Scheduler |
| Logging | Loguru (7-day rotation) |

---

## Setup

### 1. Clone and create virtual environment

```bash
git clone https://github.com/yourusername/COIE.git
cd COIE
python -m venv env
env\Scripts\activate
pip install -r requirements.txt
playwright install chromium
```

### 2. Configure environment

```bash
cp .env.example .env
# Edit .env with your API keys
```

| Variable | Purpose | Default |
|----------|---------|---------|
| `GROQ_API_KEY` | Groq access (profile, judge, emails) | required |
| `GROQ_MODEL` | Model used for all LLM steps | `openai/gpt-oss-20b` |
| `JUDGE_TOP_N` | How many shortlisted jobs go to the LLM judge | `60` |
| `HUNTER_API_KEY` | Recruiter discovery | required for outreach |

> The old default `llama-3.1-8b-instant` has been retired by Groq. Set `GROQ_MODEL=openai/gpt-oss-120b` for a stronger (and more rate-limited) judge.

### 3. Add your resume

Upload it from **Settings → Resume** in the dashboard (PDF only), or place it at `scorer/resume.pdf`. A new resume is picked up on the next run and a new profile is extracted automatically.

### 4. Run the pipeline

```bash
python -m scheduler.runner
```

### 5. Start the API server

```bash
python -m uvicorn api.main:app --port 8000
```

(`python -m` avoids Windows policies that block the `uvicorn.exe` launcher.)

### 6. Build and open the dashboard

```bash
cd dashboard
npm install
npm run build
# Then open http://localhost:8000
```

---

## Configuration

All user-facing settings are configurable from the **Settings panel** in the dashboard - no code changes needed. Settings are saved to `data/config.json` and take effect on the next pipeline run.

| Setting | Description | Default |
|---------|-------------|---------|
| Keywords | Job titles to search for | Product Manager, APM |
| Locations | Cities to search in | Bengaluru, Hyderabad |
| Match Threshold | Minimum score to show in Job Feed | 75% |
| Outreach Threshold | Minimum score for Outreach Queue | 75% |
| Resume | Uploaded PDF used for matching | scorer/resume.pdf |

Static configuration lives in `config.py`:

```python
RESUME_PATH = "scorer/resume.pdf"
DB_PATH     = "data/coie.db"
RUN_TIME1   = "09:00"
RUN_TIME2   = "18:00"
```

Your years of experience, seniority level and skills are **no longer hard-coded**: they are extracted from your resume (see below).

---

## Scoring System

Scoring runs in four stages:

1. **Resume profile** (`scorer/profile.py`) - the resume text is sent once to Groq, which returns a structured profile: total full-time years (internships excluded), level, past/related titles, skills and domains. It works on any resume layout. The result is cached in `data/resume_profile.json` against a hash of the resume, so a new profile is only generated when the resume changes. If the LLM fails, a layout-based extractor is used as a fallback.
2. **Cheap shortlist score** (`scorer/scorer.py`) - for every job:
   - semantic similarity (resume vs JD embeddings), blended 50/50 with
   - skill overlap (how many of your profile skills appear in the JD)
   - multiplied by an **experience penalty** (graded; a requirement 3+ years above yours is a hard gate that caps the job at 25% and keeps it out of the judge) and a **seniority penalty** (title only: Senior/Lead/Principal/Director etc.)
   - Naukri's experience range (e.g. "5-8 Yrs") is injected into the description so the gate sees it
3. **LLM judge** (`scorer/judge.py`) - the top `JUDGE_TOP_N` jobs that pass the gate are sent to Groq in batches of 5 with your profile and resume excerpt. The judge returns a 0-100 score and a one-line reason using a strict rubric (same function and level, skill match, required experience, wrong-function roles score low). Judged jobs take the judge's score; jobs outside the shortlist are capped at 39% so they can never outrank judged ones. If the judge fails entirely, the cheap scores are kept.
4. **Liveness check** (`scraper/liveness.py`) - jobs above threshold are opened and checked for "expired / no longer accepting" wording. Expired jobs get status `Expired` and disappear from the feed, export and email.

The judge's reason is stored per job and shown in the dashboard behind a small `?` icon next to the score.

---

## Freshness

- Naukri: `jobAge=3`, Indeed: `fromage=3`, LinkedIn: last 24 hours
- Posted dates are stored as absolute timestamps and the label ("5 hours ago", "2 days ago") is computed when the page loads, so it never goes stale
- Indeed does not show a posting date, so its jobs show an honest estimate such as "≤3 days ago" (or the real date when the job panel shows one)

---

## Dashboard

| View | Description |
|------|-------------|
| Pipeline Overview | Stats, conversion funnel, top 5 matches by source |
| Job Feed | Scored jobs with filters (score, source, location, recency), match-reason hover, Excel export |
| Outreach Queue | High-match jobs - recruiter finder + email draft on demand |
| Settings | Edit keywords, locations, thresholds and upload your resume |

### Job Feed Features
- Filters: score threshold, source, location, posted date (Today / Last 3 days / This week)
- `?` icon next to each judged score - hover to see why the job scored what it did
- Status dropdown including **Expired** - mark a dead link yourself and it leaves the feed
- Skipped jobs accordion - review and un-skip jobs without losing them
- Unscored jobs accordion - jobs with no description (authwall or JS-rendered)
- One-click Excel export with color-coded match scores

---

## API Keys Required

| Service | Use | Cost |
|---------|-----|------|
| [Hunter.io](https://hunter.io) | Recruiter email discovery | Free (25/month) |
| [Groq](https://console.groq.com) | Profile extraction, job judging, email generation | Free (rate-limited) |
| Gmail App Password | Email notifications | Free |

---

## Project Structure

```
COIE/
├── api/
│   └── main.py              ← FastAPI endpoints + config + resume + Excel export
├── dashboard/
│   ├── src/
│   │   └── App.jsx          ← React dashboard
│   └── dist/                ← created by npm run build
├── scraper/
│   ├── base_scraper.py      ← job factory + absolute posted-date normalisation
│   ├── linkedin_scraper.py
│   ├── naukri_scraper.py
│   ├── indeed_scraper.py
│   ├── liveness.py          ← expired-link check
│   └── deduplicator.py      ← URL normalization + hash dedup
├── scorer/
│   ├── resume_parser.py
│   ├── profile.py           ← LLM resume profile (years, skills, titles), cached
│   ├── scorer.py            ← embeddings + skill overlap + experience/seniority gates
│   └── judge.py             ← Groq LLM judge with per-job reason
├── recruiter/
│   └── hunter.py            ← India-filtered recruiter discovery
├── outreach/
│   └── generator.py
├── scheduler/
│   ├── runner.py            ← parallel scraping + pipeline orchestration
│   └── notify.py            ← HTML email digest (top 10 matches)
├── storage/
│   ├── models.py
│   └── database.py          ← schema, migrations, stale-job cleanup (7 days)
├── data/
│   ├── config.json          ← user settings (auto-created)
│   ├── coie.db              ← job database
│   ├── resume_profile.json  ← cached resume profile
│   └── seen_hashes.json     ← dedup memory (auto-resets every 7 days)
├── logs/                    ← created automatically
├── config.py                ← static config (paths, schedule times)
├── .env.example
└── requirements.txt
```

---

## Data Management

**`seen_hashes.json`** - prevents duplicate jobs across pipeline runs. Automatically resets every 7 days so fresh listings are always re-evaluated. If you change keywords, locations or want every job re-scored, delete this file manually.

**`coie.db`** - stores all jobs, scores, match reasons, recruiter info, and outreach history. Never deleted automatically - your tracking data (Outreach Sent, Replied, Interview statuses) is preserved. Jobs with `New`, `Skipped` or `Expired` status older than 7 days are cleaned up automatically. Jobs already in the database are not re-scored (inserts ignore existing ids), so delete the database for a fully fresh scoring pass.

**`resume_profile.json`** - cached resume profile. Delete it to force re-extraction.

To fully reset and start fresh:
```bash
del data\coie.db
del data\seen_hashes.json
```

---

## Scheduling (Windows)

COIE uses Windows Task Scheduler for automation:

- **Pipeline**: runs `python -m scheduler.runner` at 09:00 and 18:00 daily (configurable in `config.py`). A full run takes roughly 10 minutes; browser windows open off-screen.
- **API server**: runs `python -m uvicorn api.main:app --port 8000` at system logon with a 15-second delay

See the [PRD](https://docs.google.com/document/d/1rMvi75cmF6aAds87U7vJeawMMEE4AJGu/edit?usp=sharing&ouid=108416860697060075917&rtpof=true&sd=true) for detailed Task Scheduler configuration.

---

## Known Limitations

- LinkedIn jobs often lack full descriptions due to the authwall - many appear in the Unscored section, and the liveness check cannot verify LinkedIn links (login wall)
- LinkedIn occasionally fails a search with "Execution context was destroyed" (page navigates mid-read); that search is skipped for the run
- Indeed changes its markup periodically; the scraper depends on the job panel containing `.simple-job-description-html`. If it returns 0 jobs, check `data/indeed_debug.html` / `data/indeed_panel.html`, which are saved on failure
- Indeed shows no posting date, so its jobs display an estimate ("≤3 days ago")
- The LLM judge only sees the top `JUDGE_TOP_N` jobs by the cheap score, and Groq's free tier rate-limits it (calls are spaced and retried). Smaller models can occasionally credit a skill that is not in the JD - use a larger `GROQ_MODEL` if this matters
- The expired-link check uses known "expired" phrases per site and only marks a job on a match; unverified pages are left alone
- Naukri and Indeed need a real (headed) browser to avoid bot detection; COIE opens them off-screen
- Hunter.io free tier gives 25 recruiter searches/month - credits only consumed when you click "Perform Outreach"
- Config changes take effect on the next scheduled pipeline run, not immediately
- Adding a new location requires it to exist in the LinkedIn geoId map and Indeed location map - unknown locations fall back to India-wide search