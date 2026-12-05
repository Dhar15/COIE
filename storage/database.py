# storage/database.py
import sqlite3, os
from storage.models import Job
from config import DB_PATH
from loguru import logger

def get_conn():
    os.makedirs("data", exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_conn() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            hash_id      TEXT PRIMARY KEY,
            title        TEXT,
            company      TEXT,
            location     TEXT,
            source       TEXT,
            url          TEXT,
            description  TEXT,
            posted_text  TEXT,
            scraped_at   TEXT,
            match_score  REAL DEFAULT 0,
            recruiter    TEXT DEFAULT '',
            recruiter_title   TEXT DEFAULT '',
            recruiter_email   TEXT DEFAULT '',
            recruiter_linkedin TEXT DEFAULT '',
            email_subject     TEXT DEFAULT '',
            email_body        TEXT DEFAULT '',
            status            TEXT DEFAULT 'New',
            match_reason      TEXT DEFAULT ''
        )""")

        # Add new columns to existing DB if running on old schema
        for col, definition in [
            ("recruiter_title",    "TEXT DEFAULT ''"),
            ("recruiter_linkedin", "TEXT DEFAULT ''"),
            ("email_subject",      "TEXT DEFAULT ''"),
            ("email_body",         "TEXT DEFAULT ''"),
            ("match_reason",       "TEXT DEFAULT ''"),
        ]:
            try:
                conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} {definition}")
            except Exception:
                pass  # Column already exists

def insert_job(job):
    with get_conn() as conn:
        conn.execute("""
            INSERT OR IGNORE INTO jobs (
                hash_id, title, company, location, source,
                url, description, posted_text, scraped_at,
                match_score, recruiter, recruiter_title,
                recruiter_email, recruiter_linkedin,
                email_subject, email_body, status, match_reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            str(job.hash_id   or ""),
            str(job.title     or ""),   
            str(job.company   or ""),
            str(job.location  or ""),
            str(job.source    or ""),
            str(job.url       or ""),
            str(job.description or ""),
            str(job.posted_text or ""),
            str(job.scraped_at  or ""),
            float(job.match_score or 0),
            "",   # recruiter
            "",   # recruiter_title
            "",   # recruiter_email
            "",   # recruiter_linkedin
            "",   # email_subject
            "",   # email_body
            "New", # status
            str(getattr(job, "match_reason", "") or ""),
        ))

def cleanup_old_jobs(days: int = 7):
    """Remove jobs older than N days that haven't been acted on."""
    with get_conn() as conn:
        deleted = conn.execute("""
            DELETE FROM jobs
            WHERE scraped_at < datetime('now', ? || ' days')
            AND status IN ('New', 'Skipped', 'Expired')
        """, (f"-{days}",)).rowcount
    logger.info(f"Cleaned up {deleted} stale jobs older than {days} days")

def update_score(hash_id: str, score: float, reason: str = ""):
    with get_conn() as conn:
        conn.execute(
            "UPDATE jobs SET match_score=?, match_reason=? WHERE hash_id=?",
            (float(score), str(reason or ""), str(hash_id)))

def get_all_jobs() -> list:
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT hash_id, title, company, location, source,
                   url, description, posted_text, scraped_at,
                   match_score, recruiter, recruiter_title,
                   recruiter_email, recruiter_linkedin,
                   email_subject, email_body, status, match_reason
            FROM jobs
        """).fetchall()
    return [Job(**dict(r)) for r in rows]

def update_outreach(hash_id: str, recruiter: dict, email: dict):
    with get_conn() as conn:
        conn.execute("""
            UPDATE jobs SET
                recruiter          = ?,
                recruiter_title    = ?,
                recruiter_email    = ?,
                recruiter_linkedin = ?,
                email_subject      = ?,
                email_body         = ?
            WHERE hash_id = ?
        """, (
            recruiter.get("name", ""),
            recruiter.get("title", ""),
            recruiter.get("email", ""),
            recruiter.get("linkedin", ""),
            email.get("subject", ""),
            email.get("body", ""),
            hash_id
        ))

def mark_expired(hash_ids: list):
    with get_conn() as conn:
        conn.executemany("UPDATE jobs SET status='Expired' WHERE hash_id=?",
                         [(str(h),) for h in hash_ids])
    logger.info(f"Marked {len(hash_ids)} jobs as Expired")