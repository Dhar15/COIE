# scorer/profile.py
"""Builds a structured candidate profile (years + skills) from resume text."""
import re
from datetime import date
from loguru import logger

MONTHS = {m: i for i, m in enumerate(
    ["jan","feb","mar","apr","may","jun","jul","aug","sep","oct","nov","dec"], 1)}

SECTION_HEADERS = ["PROFESSIONAL SUMMARY", "EXPERIENCE", "PROJECTS", "EDUCATION",
                   "CERTIFICATIONS", "SKILLS"]


def _split_top_level(text: str) -> list[str]:
    """Split on commas that are not inside parentheses."""
    parts, depth, buf = [], 0, ""
    for ch in text:
        if ch == "(":   depth += 1
        elif ch == ")": depth = max(depth - 1, 0)
        if ch == "," and depth == 0:
            parts.append(buf); buf = ""
        else:
            buf += ch
    parts.append(buf)
    return [p.strip() for p in parts if p.strip()]


def get_section(text: str, name: str) -> str:
    """Return the text under a header like 'SKILLS' up to the next header."""
    others = "|".join(h for h in SECTION_HEADERS if h != name)
    m = re.search(rf"^{name}\s*$(.*?)(?=^(?:{others})\s*$|\Z)", text, re.M | re.S)
    return m.group(1).strip() if m else ""


def extract_skills(text: str) -> list[str]:
    """Skills = every comma-separated item in the SKILLS section (+ names inside brackets)."""
    section = get_section(text, "SKILLS")
    skills = []
    # Re-join wrapped lines: a line without "Label:" continues the previous one
    lines = []
    for raw in section.split("\n"):
        if ":" in raw.split(",")[0] or not lines:
            lines.append(raw)
        else:
            lines[-1] += " " + raw.strip()
    for line in lines:
        if ":" not in line:
            continue
        _, items = line.split(":", 1)
        for item in _split_top_level(items):
            skills.append(item.lower())
            inner = re.search(r"\((.*?)\)", item)       # "ETRM/CTRM systems (Endur, Allegro)"
            if inner:
                skills.extend(s.strip().lower() for s in inner.group(1).split(","))
                skills.append(re.sub(r"\(.*?\)", "", item).strip().lower())
    # Certifications and project stacks also prove skills
    for cert in get_section(text, "CERTIFICATIONS").split("\n"):
        for tool in ("databricks", "snowflake", "snowpro", "pega", "python", "six sigma"):
            if tool in cert.lower():
                skills.append(tool)
    for m in re.finditer(r"\(Skills:\s*(.*?)\)", text):
        skills.extend(s.strip().lower() for s in m.group(1).split(","))
    seen, out = set(), []
    for s in skills:
        if s and s not in seen:
            seen.add(s); out.append(s)
    return out


def extract_years(text: str) -> float:
    """Years of experience: stated in summary ('3+ years') or computed from job date ranges."""
    stated = None
    m = re.search(r"(\d+)\s*\+?\s*years", get_section(text, "PROFESSIONAL SUMMARY") or text[:800], re.I)
    if m:
        stated = float(m.group(1))

    # Compute from date ranges in the EXPERIENCE section, skipping internships
    today = date.today()
    spans = []
    for line in get_section(text, "EXPERIENCE").split("\n"):
        if "intern" in line.lower():
            continue
        r = re.search(r"\(([A-Za-z]{3})[a-z]*\s+(\d{4})\s*[–-]\s*(?:([A-Za-z]{3})[a-z]*\s+(\d{4})|Present)\)", line)
        if not r:
            continue
        start = int(r.group(2)) * 12 + MONTHS.get(r.group(1).lower()[:3], 1)
        end = (today.year * 12 + today.month) if not r.group(3) else \
              int(r.group(4)) * 12 + MONTHS.get(r.group(3).lower()[:3], 1)
        spans.append((start, end))
    months = 0
    for s, e in sorted(spans):          # merge overlaps
        months += max(e - s, 0)
    computed = round(months / 12, 1) if months else None

    logger.info(f"[Profile] years stated={stated} computed={computed}")
    return stated if stated is not None else (computed or 0.0)


def _heuristic_profile(text: str) -> dict:
    """Layout-dependent fallback — only used if the LLM parse fails."""
    return {"years": extract_years(text), "skills": extract_skills(text),
            "titles": [], "domains": [], "source": "heuristic"}


# ── Generic LLM-based extraction (works on any resume layout) ─────────────────
import os, json, hashlib
from datetime import date as _date

PROFILE_CACHE = "data/resume_profile.json"
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")

PROMPT = """You are parsing a resume into structured data for job matching.
Today's date is {today}. Return ONLY a JSON object, no prose, with exactly these keys:
{{
  "years": <number: total professional full-time experience in years, computed from the
            employment dates; EXCLUDE internships and education; merge overlapping jobs;
            treat 'Present' as today>,
  "level": "junior" | "mid" | "senior",
  "titles": [<job titles held, plus 3-6 closely related titles this person should apply for>],
  "skills": [<concrete skills, tools, technologies, methodologies and domain terms; lowercase;
              1-4 words each. Do NOT include project names, certification titles (use the
              underlying skill instead, e.g. 'snowflake' not 'snowpro core certification'),
              company names or sentences>],
  "domains": [<industries / business domains, lowercase>]
}}

RESUME:
{resume}
"""


def _parse_json(raw: str) -> dict | None:
    raw = (raw or "").strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.M).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end == -1:
        return None
    try:
        return json.loads(raw[start:end + 1])
    except json.JSONDecodeError:
        return None


def _validate(d: dict) -> dict | None:
    try:
        years = float(d["years"])
        skills = [str(s).lower().strip() for s in d["skills"] if str(s).strip()]
    except (KeyError, TypeError, ValueError):
        return None
    if not skills or not (0 <= years <= 50):
        return None
    return {
        "years":   years,
        "level":   d.get("level") if d.get("level") in ("junior", "mid", "senior") else "mid",
        "titles":  [str(t).lower().strip() for t in d.get("titles", [])],
        "skills":  list(dict.fromkeys(skills)),
        "domains": [str(x).lower().strip() for x in d.get("domains", [])],
        "source":  "llm",
    }


def _llm_profile(text: str) -> dict | None:
    from groq import Groq
    client = Groq(api_key=os.getenv("GROQ_API_KEY"))
    resp = client.chat.completions.create(
        model=GROQ_MODEL,
        messages=[{"role": "user", "content": PROMPT.format(today=_date.today(), resume=text[:12000])}],
        max_tokens=3000,
    )
    raw = resp.choices[0].message.content or ""
    logger.info(f"[Profile] LLM returned {len(raw)} chars (finish={resp.choices[0].finish_reason})")
    parsed = _parse_json(raw)
    if not parsed:
        logger.warning(f"[Profile] Unparseable LLM output: {raw[:200]}")
        return None
    return _validate(parsed)


def build_profile(text: str, force: bool = False) -> dict:
    """Cached per resume text. Call with force=True after a resume upload."""
    digest = hashlib.sha256(text.encode()).hexdigest()[:16]
    if not force and os.path.exists(PROFILE_CACHE):
        try:
            cached = json.load(open(PROFILE_CACHE))
            if cached.get("hash") == digest:
                logger.info("[Profile] Using cached profile")
                return cached["profile"]
        except (OSError, json.JSONDecodeError):
            pass

    profile = None
    try:
        profile = _llm_profile(text)
    except Exception as e:
        logger.error(f"[Profile] LLM extraction failed: {e}")
    if not profile:
        logger.warning("[Profile] Falling back to heuristic extraction")
        profile = _heuristic_profile(text)

    os.makedirs("data", exist_ok=True)
    json.dump({"hash": digest, "profile": profile}, open(PROFILE_CACHE, "w"), indent=2)
    logger.info(f"[Profile] {profile['source']}: {profile['years']} yrs, "
                f"{len(profile['skills'])} skills, level={profile.get('level','?')}")
    return profile