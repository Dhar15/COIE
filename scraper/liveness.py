# scraper/liveness.py
"""Checks whether shortlisted job links are still live. Conservative: only marks a job expired
when the top of the page contains a known 'expired / no longer accepting' phrase."""
import time, random
from loguru import logger

EXPIRED_PHRASES = [
    "no longer accepting applications",
    "no longer accepting",
    "this job has expired",
    "job has expired",
    "job is expired",
    "this job is no longer available",
    "job is no longer available",
    "the job you are looking for is no longer",
    "this job has been closed",
    "job has been closed",
    "position has been filled",
    "this position is closed",
    "applications are closed",
]
BLOCK_SIGNS = ["just a moment", "access denied", "blocked", "captcha", "sign in", "log in", "authwall"]
TOP_CHARS = 1500   # the notice is at the top; ignore the JD body below


def classify(title: str, body_top: str) -> tuple[str, str]:
    """Returns (status, reason): status is 'expired', 'alive' or 'unknown'."""
    t, b = (title or "").lower(), (body_top or "").lower()
    if any(s in t for s in BLOCK_SIGNS):
        return "unknown", f"blocked/login page ('{title}')"
    for p in EXPIRED_PHRASES:
        if p in b or p in t:
            return "expired", p
    return "alive", ""


def check_alive(jobs: list) -> list[str]:
    """Visits each job URL. Returns hash_ids of jobs that are expired."""
    if not jobs:
        return []
    from playwright.sync_api import sync_playwright
    expired = []
    logger.info(f"[Liveness] Checking {len(jobs)} job links")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False, args=["--no-sandbox", "--window-position=-2400,-2400", "--window-size=1366,768"])
        ctx = browser.new_context(
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
            viewport={"width": 1366, "height": 768}, locale="en-IN", timezone_id="Asia/Kolkata")
        ctx.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
        page = ctx.new_page()
        for job in jobs:
            try:
                page.goto(job.url, wait_until="domcontentloaded", timeout=25000)
                time.sleep(random.uniform(1.5, 2.5))
                title = page.title()
                body = page.evaluate("() => (document.body ? document.body.innerText : '')")[:TOP_CHARS]
                status, reason = classify(title, body)
                snippet = " ".join(body.split())[:90]
                logger.info(f"[Liveness] {status.upper():8} {job.source:8} {job.title[:40]} @ {job.company[:25]}"
                            f" | {reason or snippet}")
                if status == "expired":
                    expired.append(job.hash_id)
            except Exception as e:
                logger.warning(f"[Liveness] Could not check {job.title} @ {job.company}: {e}")
            time.sleep(random.uniform(0.5, 1.0))
        browser.close()
    logger.info(f"[Liveness] {len(expired)}/{len(jobs)} expired")
    return expired