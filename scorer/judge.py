# scorer/judge.py
"""LLM judge: scores shortlisted jobs against the candidate profile, with a one-line reason."""
import os, re, json, time
from loguru import logger

GROQ_MODEL   = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
JUDGE_TOP_N  = int(os.getenv("JUDGE_TOP_N", "60"))   # how many shortlisted jobs go to the LLM
BATCH_SIZE   = 5
DESC_CHARS   = 1200

PROMPT = """You are a strict recruiter screening jobs for ONE candidate.

CANDIDATE
- Experience: {years} years full-time, level: {level}
- Past/target titles: {titles}
- Domains: {domains}
- Skills: {skills}
- Resume excerpt:
{resume}

SCORING RUBRIC (0-100)
- 80-100: same function and level, most key skills match, required experience within ~1 year of the candidate's.
- 60-79: right function, partial skill match or slight stretch in level/domain.
- 40-59: adjacent function; would need to pivot.
- 0-39: different function (sales, recruiting, infrastructure/ops, audit, tax, travel, retail...), or requires 3+ more years than the candidate has, or skills clearly absent.
Judge the ACTUAL work described, not just the title. Be strict; most jobs deserve under 50.

- "Presales"/"pre-sales" in real estate, interiors, lifestyle, retail or consumer sales means selling units or products to buyers. It is NOT technology solution presales. Score it under 30.
- Only credit a skill or domain match if it is explicitly stated in the job text. Never infer one from the title.
- A generic title ("Consultant", "Sr Consultant") with no specifics in the text cannot score above 60.

JOBS
{jobs}

Return ONLY a JSON array, one object per job, in this form:
[{{"id": 0, "score": 72, "reason": "max 15 words, naming matched skills or the key mismatch"}}]
"""


def _format_jobs(batch) -> str:
    out = []
    for i, job in enumerate(batch):
        desc = re.sub(r"\s+", " ", job.description or "")[:DESC_CHARS]
        out.append(f"[{i}] {job.title} @ {job.company}\n{desc}")
    return "\n\n".join(out)


def _parse(raw: str) -> list[dict]:
    raw = re.sub(r"^```(?:json)?|```$", "", (raw or "").strip(), flags=re.M).strip()
    s, e = raw.find("["), raw.rfind("]")
    if s == -1 or e == -1:
        return []
    try:
        data = json.loads(raw[s:e + 1])
    except json.JSONDecodeError:
        return []
    return [d for d in data if isinstance(d, dict) and "id" in d and "score" in d]


def _call(client, prompt: str, retries: int = 3) -> str:
    for attempt in range(1, retries + 1):
        try:
            resp = client.chat.completions.create(
                model=GROQ_MODEL, messages=[{"role": "user", "content": prompt}], max_tokens=4000)
            content = resp.choices[0].message.content or ""
            if content.strip():
                return content
            logger.warning(f"[Judge] Empty reply (attempt {attempt}/{retries}) — retrying")
            continue
        except Exception as e:
            wait = 10 * attempt
            logger.warning(f"[Judge] Groq call failed (attempt {attempt}/{retries}): {e} — retrying in {wait}s")
            time.sleep(wait)
    return ""


def judge_jobs(jobs: list, profile: dict, resume_text: str, client=None) -> list:
    """Sets job.match_score and job.match_reason on each judged job. Returns the judged jobs."""
    if not jobs:
        return []
    if client is None:
        from groq import Groq
        client = Groq(api_key=os.getenv("GROQ_API_KEY"))

    head = dict(
        years=profile["years"], level=profile.get("level", "mid"),
        titles=", ".join(profile.get("titles", [])[:10]),
        domains=", ".join(profile.get("domains", [])[:8]),
        skills=", ".join(profile["skills"][:40]),
        resume=resume_text[:2500],
    )
    judged = []
    logger.info(f"[Judge] Judging {len(jobs)} jobs in batches of {BATCH_SIZE} with {GROQ_MODEL}")
    for start in range(0, len(jobs), BATCH_SIZE):
        batch = jobs[start:start + BATCH_SIZE]
        raw = _call(client, PROMPT.format(jobs=_format_jobs(batch), **head))
        results = _parse(raw)
        if not results:
            logger.warning(f"[Judge] Batch {start//BATCH_SIZE + 1}: unusable response: {raw[:150]!r}")
            continue
        for r in results:
            try:
                job = batch[int(r["id"])]
                job.match_score  = max(0.0, min(100.0, float(r["score"])))
                job.match_reason = str(r.get("reason", ""))[:200]
            except (IndexError, ValueError, TypeError):
                continue
            judged.append(job)
            logger.info(f"  [Judge] {job.match_score:.0f}% — {job.title} @ {job.company} | {job.match_reason}")
        time.sleep(1)   # stay under free-tier rate limits
    logger.info(f"[Judge] Done: {len(judged)}/{len(jobs)} judged")
    return judged