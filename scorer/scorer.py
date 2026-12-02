from sentence_transformers import SentenceTransformer, util
from scorer.resume_parser import extract_resume_text
from storage.models import Job
from scorer.profile import build_profile
from scorer.judge import judge_jobs, JUDGE_TOP_N
from loguru import logger
import re

model = SentenceTransformer("all-MiniLM-L6-v2")

SENIOR_KEYWORDS = ["senior", "lead", "staff", "principal", "director", "head of", "vp ", "vice president", "group pm"]

WORD_TO_NUM = {
    "one":1, "two":2, "three":3, "four":4, "five":5,
    "six":6, "seven":7, "eight":8, "nine":9, "ten":10,
    "eleven":11, "twelve":12, "fifteen":15, "twenty":20
}

def extract_required_experience(text: str) -> int | None:
    t = text.lower()

    # Replace word numbers with digits first
    for word, num in WORD_TO_NUM.items():
        t = re.sub(rf'\b{word}\b', str(num), t)

    patterns = [
        # Ranges — always take lower bound
        r'(\d+)\s*(?:–|-|to)\s*\d+\s*(?:\+)?\s*(?:years?|yrs?)',            # "7-8 Yrs", "7–10 years"

        # Explicit minimums
        r'minimum\s*(?:of\s*)?(\d+)\s*(?:years?|yrs?)',                     # "minimum of 5 years"
        r'at\s*least\s*(\d+)\s*(?:years?|yrs?)',                            # "at least 8 years"

        # "N+ years of [ANYTHING UP TO 4 WORDS] experience"
        r'(\d+)\+?\s*(?:years?|yrs?)\s*of\s*(?:\w+\s*){0,4}experience',     # "12+ years of IT experience"

        # "N years [verb] in/as/at ..." — working, serving, leading etc.
        r'(\d+)\+?\s*(?:years?|yrs?)\s*(?:working|serving|leading|managing|building|developing)',

        # "experience of N years"
        r'experience\s*of\s*(\d+)\s*(?:\+)?\s*(?:years?|yrs?)',

        # Standard "N years of experience" / "N years experience"
        r'(\d+)\+?\s*(?:years?|yrs?)\s*(?:of\s*)?(?:relevant\s*|work\s*|total\s*)?experience',

        # Last resort — any standalone "N+ years" or "N yrs"
        r'(\d+)\s*\+\s*(?:years?|yrs?)',                                    # "5+ yrs"
        r'\b(\d{1,2})\s*(?:years?|yrs?)\b',                                 # "15 years" anywhere
    ]

    for pat in patterns:
        m = re.search(pat, t)
        if m:
            return int(m.group(1))

    return None

EXP_CAP = 25.0   # jobs needing far more experience than you have can never rank high

def experience_penalty(required: int | None, years: float) -> tuple[float, bool]:
    """Returns (multiplier, hard_gate). Gate = requirement is 3+ years above yours."""
    if required is None:
        return 1.0, False
    gap = required - years
    if gap <= 0.5:  return 1.0, False
    if gap <= 1.5:  return 0.90, False
    if gap < 3:     return 0.70, False
    return 0.50, True

def seniority_penalty(title: str, level: str) -> float:
    """Title only. Descriptions say 'lead teams' and 'senior stakeholders' even for mid roles."""
    if level == "senior":
        return 1.0
    t = f" {title.lower()} "
    return 0.60 if any(f" {kw.strip()} " in t or t.strip().startswith(kw.strip() + " ")
                       for kw in SENIOR_KEYWORDS) else 1.0

def skill_overlap(text: str, skills: list[str]) -> tuple[float, list[str]]:
    """Which of your skills does this JD mention? Returns (0-100 score, matched list)."""
    t = text.lower()
    matched = [s for s in skills
               if 2 < len(s) <= 40 and re.search(rf"(?<![a-z0-9]){re.escape(s)}(?![a-z0-9])", t)]
    return min(len(matched) / 6, 1.0) * 100, matched   # 6+ matching skills = full marks

def score_jobs(jobs: list[Job], match_threshold: float = 75) -> list[Job]:
    resume_text = extract_resume_text()
    resume_emb  = model.encode(resume_text, convert_to_tensor=True)
    profile = build_profile(resume_text)
    years, level, skills = profile["years"], profile.get("level", "mid"), profile["skills"]
    logger.info(f"Scoring as: {years} yrs, level={level}, {len(skills)} skills")
    scored, passed = [], 0

    eligible = []
    for job in jobs:
        if not job.description or len(job.description) < 50:
            job.match_score = 0.0
            logger.warning(f"  SKIP (no desc) — {job.title} @ {job.company}")
            scored.append(job)
            continue

        jd_emb     = model.encode(job.description, convert_to_tensor=True)
        similarity = util.cos_sim(resume_emb, jd_emb).item()
        base_score = ((similarity + 1) / 2) * 100

        # Apply penalties
        required_exp = extract_required_experience(job.description)
        exp_mult, exp_gate = experience_penalty(required_exp, years)
        sen_mult = seniority_penalty(job.title, level)
        skill_pct, matched = skill_overlap(job.title + " " + job.description, skills)

        blended = 0.5 * base_score + 0.5 * skill_pct
        final_score = round(blended * exp_mult * sen_mult, 1)
        if exp_gate:
            final_score = min(final_score, EXP_CAP)

        job.match_score = final_score

        if not exp_gate:
            eligible.append(job)

        if final_score >= match_threshold:
            passed += 1

        logger.info(
            f"  {final_score}% (emb:{round(base_score,1)} skills:{round(skill_pct)}[{len(matched)}] "
            f"exp_req:{required_exp} vs {years} gate:{exp_gate} sen:{sen_mult}) "
            f"— {job.title} @ {job.company} | matched: {', '.join(matched[:6])}"
        )

        scored.append(job)

    # LLM judge on the best cheap-score candidates; everything else is capped below the threshold
    pool   = sorted(eligible, key=lambda j: j.match_score, reverse=True)[:JUDGE_TOP_N]
    judged = judge_jobs(pool, profile, resume_text)
    if judged:
        judged_ids = {id(j) for j in judged}
        for job in scored:
            if id(job) not in judged_ids and job.match_score > 0:
                job.match_score = min(job.match_score, 39.0)
    else:
        logger.warning("Judge returned nothing — keeping cheap scores")

    passed = sum(1 for j in scored if j.match_score >= match_threshold)
    logger.info(f"Scoring complete: {passed}/{len(scored)} above {match_threshold}%")

    return sorted(scored, key=lambda j: j.match_score, reverse=True)
