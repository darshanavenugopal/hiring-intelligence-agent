"""Connectors for public job board APIs. Each returns a list of Posting."""
import html
import json
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, unquote, urlparse

import httpx

CLIENT = httpx.Client(
    timeout=25,
    follow_redirects=True,
    headers={"User-Agent": "hiring-intelligence-agent/1.0 (personal job search)"},
)
WORKDAY_DELAY_SECONDS = 5
WORKDAY_PAGES = 2
SMARTRECRUITERS_MAX = 1000


class RateLimited(Exception):
    pass


@dataclass
class Posting:
    external_id: str
    title: str
    url: str
    locations: list[str] = field(default_factory=list)
    workplace: str = ""  # remote | hybrid | onsite | "" when the board does not say
    description: str = ""
    salaries: list[dict] = field(default_factory=list)
    posted_at: datetime | None = None
    posted_precision: str = "time"  # time | day
    company: str = ""
    detail: str = ""  # URL holding the description when the listing call omits it


def html_to_text(raw: str) -> str:
    text = html.unescape(html.unescape(raw or ""))
    text = re.sub(r"</?(p|div|li|br|h\d|ul|ol|tr)[^>]*>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t\xa0]+", " ", text)).strip()


def parse_time(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, timezone.utc)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def parse_workday_posted(text: str, now: datetime) -> datetime | None:
    text = (text or "").lower()
    if "today" in text:
        days = 0
    elif "yesterday" in text:
        days = 1
    elif match := re.search(r"(\d+)\+?\s+day", text):
        days = int(match.group(1))
    else:
        return None
    return now - timedelta(days=days)


def _json(url: str, **kwargs):
    response = CLIENT.request("POST" if "json" in kwargs else "GET", url, **kwargs)
    if response.status_code == 429:
        raise RateLimited(url)
    response.raise_for_status()
    return response.json()


def _workplace(value: str | None) -> str:
    value = re.sub(r"[^a-z]", "", (value or "").lower())
    return value if value in {"remote", "hybrid", "onsite"} else ""


def fetch_greenhouse(slug, _searches=()):
    data = _json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
    return [
        Posting(
            external_id=str(job["id"]),
            title=job["title"],
            url=job["absolute_url"],
            locations=[p.strip() for p in re.split(r"[;|]", (job.get("location") or {}).get("name") or "") if p.strip()],
            posted_at=parse_time(job.get("first_published") or job.get("updated_at")),
            company=(job.get("company_name") or "").strip(),
            detail=f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{job['id']}?pay_transparency=true",
        )
        for job in data["jobs"]
    ]


def fetch_lever(slug, _searches=()):
    postings = []
    for job in _json(f"https://api.lever.co/v0/postings/{slug}?mode=json"):
        categories = job.get("categories") or {}
        body = [job.get("descriptionPlain") or ""]
        body += [f"{part['text']}\n{html_to_text(part['content'])}" for part in job.get("lists") or []]
        body.append(job.get("additionalPlain") or "")
        pay = job.get("salaryRange") or {}
        postings.append(Posting(
            external_id=job["id"],
            title=job["text"],
            url=job["hostedUrl"],
            locations=categories.get("allLocations") or [categories.get("location") or ""],
            workplace=_workplace(job.get("workplaceType")),
            description="\n".join(body),
            salaries=[{"min": pay["min"], "max": pay["max"], "currency": pay.get("currency", "")}]
            if pay.get("min") and pay.get("max") and "year" in (pay.get("interval") or "year") else [],
            posted_at=parse_time(job.get("createdAt")),
        ))
    return postings


def fetch_ashby(slug, _searches=()):
    postings = []
    for job in _json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true")["jobs"]:
        if job.get("isListed") is False:
            continue
        places = [{"location": job.get("location"), "address": job.get("address")}] + (job.get("secondaryLocations") or [])
        locations = []
        for place in places:
            address = ((place.get("address") or {}).get("postalAddress")) or {}
            extra = [address.get(k) for k in ("addressLocality", "addressRegion", "addressCountry")]
            parts = [place.get("location") or ""]
            parts += [p for p in extra if p and p.lower() not in parts[0].lower()]
            locations.append(", ".join(p for p in parts if p))
        salaries = [
            {"min": c["minValue"], "max": c["maxValue"], "currency": c.get("currencyCode") or ""}
            for c in (job.get("compensation") or {}).get("summaryComponents") or []
            if c.get("compensationType") == "Salary" and c.get("minValue") and c.get("maxValue")
            and "YEAR" in (c.get("interval") or "1 YEAR")
        ]
        postings.append(Posting(
            external_id=job["id"],
            title=job["title"].strip(),
            url=job["jobUrl"],
            locations=locations,
            workplace=_workplace(job.get("workplaceType")) or ("remote" if job.get("isRemote") else ""),
            description=job.get("descriptionPlain") or "",
            salaries=salaries,
            posted_at=parse_time(job.get("publishedAt")),
        ))
    return postings


def fetch_smartrecruiters(slug, _searches=()):
    base = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings"
    postings, offset = [], 0
    while offset < SMARTRECRUITERS_MAX:
        data = _json(base, params={"limit": 100, "offset": offset})
        for job in data["content"]:
            place = job.get("location") or {}
            postings.append(Posting(
                external_id=job["id"],
                title=job["name"],
                url=f"https://jobs.smartrecruiters.com/{slug}/{job['id']}",
                locations=[place.get("fullLocation") or ", ".join(filter(None, [place.get("city"), place.get("region"), (place.get("country") or "").upper()]))],
                workplace="remote" if place.get("remote") else "hybrid" if place.get("hybrid") else "",
                posted_at=parse_time(job.get("releasedDate")),
                company=(job.get("company") or {}).get("name") or "",
                detail=f"{base}/{job['id']}",
            ))
        offset += 100
        if offset >= data.get("totalFound", 0):
            break
    return postings


_workday_lock = threading.Lock()
_workday_last = 0.0


def _workday(url, **kwargs):
    """Workday throttles bursts across all tenants, so every call is spaced out."""
    global _workday_last
    with _workday_lock:
        time.sleep(max(0.0, _workday_last + WORKDAY_DELAY_SECONDS - time.monotonic()))
        try:
            return _json(url, **kwargs)
        finally:
            _workday_last = time.monotonic()


def fetch_workday(slug, searches=("product manager",)):
    tenant, shard, site = slug.split("/")
    host = f"https://{tenant}.{shard}.myworkdayjobs.com"
    now = datetime.now(timezone.utc)
    found = {}
    for search in searches:
        for page in range(WORKDAY_PAGES):
            data = _workday(f"{host}/wday/cxs/{tenant}/{site}/jobs",
                            json={"appliedFacets": {}, "limit": 20, "offset": page * 20, "searchText": search})
            for job in data.get("jobPostings") or []:
                path = job.get("externalPath")
                if not path or not job.get("title"):
                    continue
                found[path] = Posting(
                    external_id=path.rsplit("_", 1)[-1] if "_" in path else path,
                    title=job["title"],
                    url=f"{host}/{site}{path}",
                    locations=[job.get("locationsText") or ""],
                    workplace=_workplace(job.get("remoteType")),
                    posted_at=parse_workday_posted(job.get("postedOn"), now),
                    posted_precision="day",
                    detail=f"{host}/wday/cxs/{tenant}/{site}{path}",
                )
            if (page + 1) * 20 >= (data.get("total") or 0):
                break
    return list(found.values())


FETCHERS = {
    "greenhouse": fetch_greenhouse,
    "lever": fetch_lever,
    "ashby": fetch_ashby,
    "smartrecruiters": fetch_smartrecruiters,
    "workday": fetch_workday,
}


def fetch_board(ats, slug, searches=()):
    return FETCHERS[ats](slug, searches or ("product manager",))


def fill_details(ats, posting: Posting) -> Posting:
    if not posting.detail:
        return posting
    if ats == "workday":
        info = _workday(posting.detail).get("jobPostingInfo") or {}
        posting.description = html_to_text(info.get("jobDescription"))
        country = (info.get("country") or {}).get("descriptor") or ""
        posting.locations = [info.get("location") or posting.locations[0]] + (info.get("additionalLocations") or [])
        if country and country.lower() not in posting.locations[0].lower():
            posting.locations[0] += f", {country}"
        posting.workplace = _workplace(info.get("remoteType")) or posting.workplace
        return posting
    data = _json(posting.detail)
    if ats == "greenhouse":
        posting.description = html_to_text(data.get("content"))
        posting.salaries = [
            {"min": pay["min_cents"] / 100, "max": pay["max_cents"] / 100, "currency": pay.get("currency_type") or ""}
            for pay in data.get("pay_input_ranges") or [] if pay.get("min_cents") and pay.get("max_cents")
        ]
    elif ats == "smartrecruiters":
        sections = ((data.get("jobAd") or {}).get("sections") or {}).values()
        posting.description = "\n".join(html_to_text(s.get("text")) for s in sections if s)
    return posting


_SLUG = r"[A-Za-z0-9][A-Za-z0-9._%+-]*"


def board_from_url(url: str) -> tuple[str, str] | None:
    """Turn any job or careers URL on a supported board into (ats, slug)."""
    parsed = urlparse(url.strip())
    host, parts = (parsed.hostname or "").lower(), [p for p in parsed.path.split("/") if p]
    slug = unquote(parts[0]) if parts else ""
    if host in {"job-boards.greenhouse.io", "boards.greenhouse.io"}:
        if slug == "embed":
            slug = (parse_qs(parsed.query).get("for") or [""])[0]
        ats = "greenhouse"
    elif host == "jobs.lever.co":
        ats = "lever"
    elif host == "jobs.ashbyhq.com":
        ats = "ashby"
    elif host in {"jobs.smartrecruiters.com", "careers.smartrecruiters.com"}:
        ats = "smartrecruiters"
    elif match := re.fullmatch(r"([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com", host):
        if parts and re.fullmatch(r"[a-z]{2}-[A-Z]{2}", parts[0]):
            parts = parts[1:]
        if not parts or not re.fullmatch(_SLUG, parts[0]):
            return None
        return "workday", f"{match.group(1)}/{match.group(2)}/{parts[0]}"
    else:
        return None
    return (ats, slug) if re.fullmatch(_SLUG, slug) else None


def fetch_builtin_job(url: str) -> Posting | None:
    """Read the structured data on one Built In Vancouver job page."""
    parsed = urlparse(url)
    match = re.fullmatch(r"/job/[^/]+/(\d+)/?", parsed.path)
    if (parsed.hostname or "").removeprefix("www.") != "builtinvancouver.org" or not match:
        return None
    response = CLIENT.get(f"https://builtinvancouver.org{parsed.path}")
    if response.status_code >= 400:
        return None
    for block in re.findall(r'<script type="application/ld[^"]*json"[^>]*>(.*?)</script>', response.text, re.S):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        nodes = data.get("@graph", [data]) if isinstance(data, dict) else data
        for node in nodes:
            if node.get("@type") == "JobPosting":
                return _builtin_posting(node, match.group(1), f"https://builtinvancouver.org{parsed.path}")
    return None


def _builtin_posting(node, job_id, url):
    places = node.get("jobLocation") or []
    locations = []
    for place in places if isinstance(places, list) else [places]:
        address = place.get("address") or {}
        country = address.get("addressCountry")
        country = {"CAN": "Canada", "USA": "United States"}.get(country, country)
        locations.append(", ".join(filter(None, [address.get("addressLocality"), address.get("addressRegion"), country])))
    pay = node.get("baseSalary") or {}
    value = pay.get("value") or {}
    yearly = value.get("minValue") and value.get("maxValue") and value.get("unitText", "YEAR") == "YEAR"
    return Posting(
        external_id=job_id,
        title=html.unescape(node.get("title") or ""),
        url=url,
        locations=locations,
        workplace="remote" if node.get("jobLocationType") == "TELECOMMUTE" else "",
        description=html_to_text(node.get("description")),
        salaries=[{"min": value["minValue"], "max": value["maxValue"], "currency": pay.get("currency") or ""}] if yearly else [],
        posted_at=parse_time(node.get("datePosted")),
        posted_precision="day",
        company=(node.get("hiringOrganization") or {}).get("name") or "",
    )
