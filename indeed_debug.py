# indeed_debug.py — run from COIE root
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled"])
    page = b.new_context(locale="en-IN", viewport={"width":1366,"height":768}).new_page()
    page.goto("https://in.indeed.com/jobs?q=Presales+Consultant&l=Bengaluru%2C+Karnataka&fromage=3&radius=25",
              wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(3000)
    print("TITLE:", page.title())
    for sel in ["li[data-jk]", "div[data-jk]", "h2 a[data-jk]", ".job_seen_beacon", "[data-testid='slider_item']"]:
        print(sel, "→", len(page.query_selector_all(sel)))
    open("indeed_debug.html", "w", encoding="utf-8").write(page.content())
    b.close()