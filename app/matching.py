"""Profile rules: which postings qualify, and how they rank."""
import re
from datetime import datetime, timedelta, timezone

DEFAULT_PROFILE = {
    "titles": [
        "Senior Product Manager",
        "AI Product Manager",
        "AI Native Product Manager",
        "Founding Product Manager",
        "Staff Product Manager",
        "Lead Product Manager",
        "Ecommerce Product Manager",
        "AI Product Builder",
        "Product Builder",
    ],
    "exclude_words": ["Junior", "Associate", "Intern", "Internship", "Co-op"],
    "locations": ["Vancouver", "Burnaby", "British Columbia"],
    "remote_regions": ["Canada", "United States"],
    "require_canada_presence": True,
    "salary": {"CAD": [130000, 400000], "USD": [90000, 400000]},
    "include_unlisted_salary": True,
    "skip_companies": [],
    "industries": ["retail", "startup", "tech"],
    "max_age_days": 7,
    "applicant_limit": 100,
}

INDUSTRIES = {
    "retail": "Retail / e-commerce / consumer",
    "startup": "Startup / high-growth",
    "tech": "Major tech employer",
}

SYNONYMS = {
    "ai": {"ai", "genai", "ml", "llm", "llms", "agentic", "agent", "agents"},
    "ecommerce": {"ecommerce", "commerce"},
}

PROVINCES = r"ontario|quebec|québec|alberta|manitoba|saskatchewan|nova scotia|new brunswick|newfoundland"
CANADA_CASE = re.compile(r"\b(BC|ON|QC|AB|MB|SK|NS|NB|CAN)\b")
CANADA_WORDS = re.compile(
    rf"\b(canada|british columbia|{PROVINCES}|toronto|vancouver|burnaby|montr[eé]al|ottawa|calgary|edmonton|"
    r"waterloo|kitchener|mississauga|winnipeg|halifax)\b", re.I)
VANCOUVER_WA = re.compile(r"vancouver,?\s*(wa\b|washington)", re.I)
US_WORDS = re.compile(
    r"\b(?i:united states|usa|u\.s\.a?\.?|new york|nyc|san francisco|los angeles|seattle|boston|chicago|austin|denver|"
    r"atlanta|miami|california|texas|washington|bay area)(?=\W|$)|\bUS\b|,\s*(A[KLRZ]|C[AOT]|DC|DE|FL|GA|HI|I[ADLN]|K[SY]|LA|"
    r"M[ADEINOST]|N[CDEHJMVY]|O[HKR]|PA|RI|S[CD]|T[NX]|UT|V[AT]|W[AIVY])\b")
OPEN_REGION = re.compile(r"\b(north america|americas|anywhere|worldwide|global|amer)\b", re.I)
REMOTE = re.compile(r"\b(remote|distributed|work from home|anywhere)\b", re.I)
HYBRID = re.compile(r"\bhybrid\b", re.I)


def normalize(title: str) -> str:
    text = title.lower().replace("e-commerce", "ecommerce").replace("e commerce", "ecommerce")
    text = text.replace("artificial intelligence", "ai").replace("machine learning", "ml")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\bsr\b", "senior", text).strip()


def matched_title(title: str, targets: list[str], excluded: list[str]) -> int | None:
    """Index of the best matching target. The last two words must appear together, the rest anywhere."""
    text = f" {normalize(title)} "
    if any(f" {normalize(word)} " in text for word in excluded if normalize(word)):
        return None
    words = set(text.split())
    for index, target in enumerate(targets):
        tokens = normalize(target).split()
        if not tokens:
            continue
        core = " ".join(tokens[-2:])
        if f" {core} " in text and all(words & SYNONYMS.get(t, {t}) for t in tokens[:-2]):
            return index
    return None


def search_terms(profiles: list[dict]) -> list[str]:
    return sorted({" ".join(normalize(t).split()[-2:]) for p in profiles for t in p["titles"] if t.strip()})


def is_canadian(location: str) -> bool:
    location = VANCOUVER_WA.sub("", location)
    return bool(CANADA_WORDS.search(location) or CANADA_CASE.search(location))


def _is_american(location: str) -> bool:
    return bool(US_WORDS.search(location) or VANCOUVER_WA.search(location))


def _is_preferred(location: str, names: list[str]) -> bool:
    location = VANCOUVER_WA.sub("", location)
    for name in names:
        if re.search(rf"\b{re.escape(name)}\b", location, re.I):
            return True
        if name.lower() == "british columbia" and re.search(r"\bB\.?C\b", location):
            return True
    return False


def work_mode(locations: list[str], workplace: str, title: str = "") -> str:
    if workplace:
        return workplace
    text = " ".join(locations + [title])
    if HYBRID.search(text):
        return "hybrid"
    return "remote" if REMOTE.search(text) else ""


def location_match(job: dict, profile: dict) -> tuple[int, str] | None:
    """(points, label) when the job's location qualifies, else None."""
    locations = [loc for loc in job["locations"] if loc] or [""]
    if any(_is_preferred(loc, profile["locations"]) for loc in locations):
        return 25, "Preferred location"
    regions = {r.lower() for r in profile["remote_regions"]}
    if not regions:
        return None
    mode = work_mode(locations, job["workplace"], job["title"])
    country_only = any(re.fullmatch(r"\W*(canada|united states|usa?)\W*", loc, re.I) for loc in locations)
    if mode != "remote" and not (country_only and not mode):
        return None
    if "canada" in regions and any(is_canadian(loc) for loc in locations):
        return 18, "Remote in Canada"
    american = any(_is_american(loc) for loc in locations)
    cleaned = [REMOTE.sub("", loc).strip(" -–,()/") for loc in locations]
    open_region = any(not text or OPEN_REGION.search(loc) for loc, text in zip(locations, cleaned))
    others = regions - {"canada", "united states"}
    if any(region in loc.lower() for region in others for loc in locations):
        return 18, "Remote in your region"
    if not (open_region or (american and "united states" in regions)):
        return None
    if profile["require_canada_presence"] and not (
        job.get("canada_presence") or CANADA_WORDS.search(job["description"])
    ):
        return None
    return (14, "Remote, region not stated") if open_region else (9, "US remote, check Canada eligibility")


_AMOUNT = r"(?:(CAD|USD|CA|US|C)\s*)?\$?\s*(\d{2,3}(?:,\d{3})+|\d{5,6}|\d{2,3}(?:\.\d+)?\s*[kK])(?:\.\d{2})?\s*(CAD|USD)?"
_RANGE = re.compile(rf"{_AMOUNT}\s*(?:/\s*(?:yr|year)|per year|annually)?\s*(?:-|–|—|\bto\b|\band\b)\s*{_AMOUNT}", re.I)


def _amount(text: str) -> float:
    text = text.replace(",", "").strip()
    return float(text[:-1]) * 1000 if text[-1] in "kK" else float(text)


def salaries_from_text(text: str, canadian: bool) -> list[dict]:
    found = []
    for match in _RANGE.finditer(text):
        low, high = _amount(match.group(2)), _amount(match.group(5))
        around = text[max(0, match.start() - 40):match.end() + 25]
        if not (30000 <= low <= high <= 1_500_000) or not re.search(r"\$|CAD|USD", match.group(0) + text[match.end():match.end() + 5]):
            continue
        codes = [c.upper() for c in (match.group(1), match.group(3), match.group(4), match.group(6)) if c]
        after = re.match(r"\W{0,3}(CAD|USD)\b", text[match.end():], re.I)
        if after:
            codes.append(after.group(1).upper())
        if codes:
            currency = "CAD" if codes[0] in {"CAD", "CA", "C"} else "USD"
        elif near := re.search(r"\b(CAD|USD)\b", around, re.I):
            currency = near.group(1).upper()
        else:
            currency = "CAD" if canadian else "USD"
        entry = {"min": low, "max": high, "currency": currency}
        if entry not in found:
            found.append(entry)
    return found


def salary_match(salaries: list[dict], profile: dict) -> bool | None:
    """True or False against the profile's ranges, None when no usable salary is listed."""
    usable = [s for s in salaries if s["currency"] in profile["salary"]]
    if not usable:
        return None
    return any(
        s["max"] >= profile["salary"][s["currency"]][0] and s["min"] <= profile["salary"][s["currency"]][1]
        for s in usable
    )


def feedback_terms(title: str, profile: dict) -> set[str]:
    ignore = {t for target in profile["titles"] for t in normalize(target).split()}
    ignore |= {word for t in ignore for word in SYNONYMS.get(t, ())}
    ignore |= {"and", "for", "the", "remote", "hybrid", "canada", "usa", "vancouver", "burnaby", "toronto", "iii"}
    return {w for w in normalize(title).split() if w not in ignore and len(w) > 2}


def feedback_penalty(job: dict, profile: dict, dismissed: list[dict]) -> int:
    """dismissed holds the title, company and reason of jobs this profile rejected."""
    terms, role, company = feedback_terms(job["title"], profile), 0, 0
    for item in dismissed:
        same_company = item["company"].lower() == job["company"].lower()
        same_title = normalize(item["title"]) == normalize(job["title"])
        if item["reason"] == "company" and same_company:
            company += 25
        elif item["reason"] == "role" and (terms & feedback_terms(item["title"], profile) or (same_company and same_title)):
            role += 8
    return min(company, 40) + min(role, 24)


def evaluate(job: dict, profile: dict, dismissed=(), now: datetime | None = None) -> dict | None:
    """Score a job from 0 to 100, or None when it does not fit the profile."""
    now = now or datetime.now(timezone.utc)
    if normalize(job["company"]) in {normalize(c) for c in profile["skip_companies"]}:
        return None
    title = matched_title(job["title"], profile["titles"], profile["exclude_words"])
    if title is None:
        return None
    location = location_match(job, profile)
    if location is None:
        return None
    pay = salary_match(job["salaries"], profile)
    if pay is False or (pay is None and not profile["include_unlisted_salary"]):
        return None

    age = now - job["posted_at"]
    title_points = max(20, 40 - title * 3)
    if title == 0 and matched_title(job["title"], profile["titles"][1:], []) is not None:
        title_points += 3
    reasons = [f"Matches {profile['titles'][title]}", location[1]]
    ranked = [i for i in profile["industries"] if i in job["tags"]]
    industry_points = 0
    if ranked:
        industry_points = max(4, 12 - 4 * profile["industries"].index(ranked[0]))
        reasons.append(INDUSTRIES.get(ranked[0], ranked[0]))
    pay_points = 8 if pay else 3
    max_age = max(1, profile["max_age_days"])
    fresh_points = 12 if age < timedelta(hours=24) else max(0, round(9 * (1 - age.days / max_age)))
    score = title_points + location[0] + industry_points + pay_points + fresh_points
    penalty = feedback_penalty(job, profile, list(dismissed))
    if penalty:
        reasons.append("Lowered by your dismissals")
    if (job.get("applicants") or 0) > profile["applicant_limit"]:
        penalty += 40
        reasons.append(f"Over {profile['applicant_limit']} applicants")
    return {"score": max(0, min(100, score - penalty)), "reasons": reasons}


def is_stale(posted_at: datetime, profile: dict, now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    return now - posted_at > timedelta(days=profile["max_age_days"])
