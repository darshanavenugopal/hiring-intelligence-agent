"""Hourly refresh: poll every board, then use search and alerts to discover new ones."""
import json
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import feedparser

from . import db as store
from . import sources
from .matching import is_canadian, matched_title, normalize, salaries_from_text, search_terms

log = logging.getLogger(__name__)
running = threading.Lock()

DEFAULT_DAILY_CREDITS = 24
MONTHLY_CREDITS = 950
KEEP_UNTRACKED_DAYS = 60
WORKDAY_BUSY_LIMIT = 3
SEARCH_DOMAINS = [
    "jobs.ashbyhq.com", "job-boards.greenhouse.io", "jobs.lever.co",
    "myworkdayjobs.com", "jobs.smartrecruiters.com", "builtinvancouver.org",
]


def refresh() -> bool:
    """Run one refresh. Returns False when another is already in progress."""
    if not running.acquire(blocking=False):
        return False
    try:
        with store.connect() as db:
            run_id = db.execute("INSERT INTO runs (started_at) VALUES (?)", (store.now(),)).lastrowid
        totals = {"new": 0, "ok": 0, "failed": 0}
        notes = []
        try:
            for step in (_poll_boards, _discover):
                try:
                    step(totals, notes)
                except Exception as error:
                    log.exception("Refresh step failed")
                    notes.append(f"{step.__name__.strip('_')}: {type(error).__name__}")
            _purge()
        finally:
            with store.connect() as db:
                db.execute(
                    "UPDATE runs SET finished_at = ?, new_jobs = ?, boards_ok = ?, boards_failed = ?, note = ? WHERE id = ?",
                    (store.now(), totals["new"], totals["ok"], totals["failed"], "; ".join(notes), run_id))
        return True
    finally:
        running.release()


def _configs() -> list[dict]:
    with store.connect() as db:
        return [p["config"] for p in store.profiles(db)]


def _wanted(posting, configs) -> bool:
    posted = posting.posted_at
    age = datetime.now(timezone.utc) - posted if posted else timedelta(0)
    return any(age <= timedelta(days=c["max_age_days"])
               and matched_title(posting.title, c["titles"], c["exclude_words"]) is not None for c in configs)


def _poll_boards(totals, notes):
    configs = _configs()
    terms = search_terms(configs)
    with store.connect() as db:
        boards = [dict(r) for r in db.execute(
            "SELECT * FROM boards WHERE enabled = 1 ORDER BY bc DESC, checked_at IS NOT NULL, checked_at")]
    fast = [b for b in boards if b["ats"] != "workday"]
    with ThreadPoolExecutor(8) as pool:
        futures = {pool.submit(_collect, b, configs, terms): b for b in fast}
        for future in as_completed(futures):
            _finish(futures[future], future, totals)
    busy = 0
    for board in sorted((b for b in boards if b["ats"] == "workday"), key=lambda b: b["checked_at"] or ""):
        try:
            result = _collect(board, configs, terms)
        except Exception as error:
            _record_failure(board, error, totals)
            busy = busy + 1 if isinstance(error, sources.RateLimited) else 0
            if busy == WORKDAY_BUSY_LIMIT:
                notes.append("Workday refused automated requests, so its companies were not checked; trying again next hour")
                break
            continue
        busy = 0
        _save(board, *result, totals)


def _finish(board, future, totals):
    try:
        result = future.result()
    except Exception as error:
        _record_failure(board, error, totals)
        return
    _save(board, *result, totals)


def _record_failure(board, error, totals):
    totals["failed"] += 1
    response = getattr(error, "response", None)
    message = f"HTTP {response.status_code}" if response is not None else type(error).__name__
    with store.connect() as db:
        db.execute("UPDATE boards SET checked_at = ?, error = ? WHERE id = ?", (store.now(), message, board["id"]))


def _collect(board, configs, terms):
    """Fetch a board and fill in details for new matching jobs only."""
    postings = sources.fetch_board(board["ats"], board["slug"], terms)
    with store.connect() as db:
        known = {r["external_id"] for r in db.execute(
            "SELECT external_id FROM jobs WHERE ats = ? AND board = ?", (board["ats"], board["slug"]))}
    fresh = []
    for posting in postings:
        if posting.external_id in known or not _wanted(posting, configs):
            continue
        try:
            fresh.append(sources.fill_details(board["ats"], posting))
        except sources.RateLimited:
            raise
        except Exception:
            log.warning("Skipping %s until next refresh", posting.url, exc_info=True)
    return postings, fresh


def _save(board, postings, fresh, totals):
    totals["ok"] += 1
    presence = any(is_canadian(loc) for p in postings for loc in p.locations)
    if board["ats"] == "workday":
        presence = presence or bool(board["canada_presence"])
    with store.connect() as db:
        db.execute("UPDATE boards SET checked_at = ?, error = NULL, canada_presence = ? WHERE id = ?",
                   (store.now(), int(presence), board["id"]))
        for posting in fresh:
            totals["new"] += insert_job(db, board["ats"], board["slug"], board["name"], posting)
        if board["ats"] != "workday":
            _update_known(db, board, postings)
            seen = {p.external_id for p in postings}
            truncated = board["ats"] == "smartrecruiters" and len(postings) >= sources.SMARTRECRUITERS_MAX
            for row in db.execute("SELECT id, external_id, closed_at FROM jobs WHERE ats = ? AND board = ?",
                                  (board["ats"], board["slug"])).fetchall():
                if row["external_id"] not in seen and truncated:
                    continue
                if (row["external_id"] in seen) == (row["closed_at"] is not None):
                    db.execute("UPDATE jobs SET closed_at = ? WHERE id = ?",
                               (None if row["external_id"] in seen else store.now(), row["id"]))


def _update_known(db, board, postings):
    """Apply edits to listings already stored. Pay and description need the full posting."""
    known = {r["external_id"] for r in db.execute(
        "SELECT external_id FROM jobs WHERE ats = ? AND board = ?", (board["ats"], board["slug"]))}
    for posting in postings:
        if posting.external_id not in known:
            continue
        values = {"title": posting.title.strip(), "locations": json.dumps(posting.locations), "workplace": posting.workplace}
        if not posting.detail:
            values |= {"description": posting.description, "salaries": json.dumps(_salaries(posting))}
        db.execute(f"UPDATE jobs SET {', '.join(f'{k} = ?' for k in values)} WHERE ats = ? AND board = ? AND external_id = ?",
                   (*values.values(), board["ats"], board["slug"], posting.external_id))


def _salaries(posting) -> list[dict]:
    canadian = any(is_canadian(loc) for loc in posting.locations)
    return posting.salaries or salaries_from_text(posting.description, canadian)


def insert_job(db, ats, board, company, posting) -> int:
    return db.execute(
        """INSERT OR IGNORE INTO jobs (ats, board, external_id, title, company, url, locations, workplace, description,
           salaries, posted_at, posted_precision, first_seen) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (ats, board, posting.external_id, posting.title.strip(), company, posting.url, json.dumps(posting.locations),
         posting.workplace, posting.description, json.dumps(_salaries(posting)),
         (posting.posted_at or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
         posting.posted_precision, store.now())).rowcount


def _purge():
    cutoff = (datetime.now(timezone.utc) - timedelta(days=KEEP_UNTRACKED_DAYS)).isoformat(timespec="seconds")
    with store.connect() as db:
        db.execute("DELETE FROM jobs WHERE posted_at < ? AND id NOT IN (SELECT job_id FROM decisions)", (cutoff,))


def search_queries(configs) -> list[tuple[str, str]]:
    """(query, domain) pairs. One is used per refresh, so the list rotates through the day."""
    queries = []
    for config in configs:
        places = [" OR ".join(config["locations"][:3])] if config["locations"] else []
        places += [f"remote {' OR '.join(config['remote_regions'][:2])}"] if config["remote_regions"] else []
        titles = [t for t in config["titles"] if t.strip()]
        for start in range(0, len(titles), 3):
            for place in places:
                for domain in SEARCH_DOMAINS:
                    query = f"{' OR '.join(titles[start:start + 3])} job {place}"
                    if (query, domain) not in queries:
                        queries.append((query, domain))
    return queries


def credits_used(db) -> tuple[int, int]:
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    today = db.execute("SELECT used FROM credits WHERE day = ?", (day,)).fetchone()
    month = db.execute("SELECT COALESCE(SUM(used), 0) AS used FROM credits WHERE day LIKE ?", (day[:7] + "%",)).fetchone()
    return (today["used"] if today else 0), month["used"]


def _next_query(configs):
    """Reserve one credit and return the next query, or None when search is off or the cap is reached."""
    queries = search_queries(configs)
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        today, month = credits_used(db)
        cap = store.setting(db, "daily_credits", DEFAULT_DAILY_CREDITS)
        if not queries or not os.environ.get("TAVILY_API_KEY") or today >= cap or month >= MONTHLY_CREDITS:
            return None
        position = store.setting(db, "query_position", 0)
        store.set_setting(db, "query_position", position + 1)
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        db.execute("INSERT INTO credits VALUES (?, 1) ON CONFLICT (day) DO UPDATE SET used = used + 1", (day,))
    return queries[position % len(queries)]


def _search_urls(configs, notes) -> list[str]:
    chosen = _next_query(configs)
    if not chosen:
        return []
    query, domain = chosen
    response = sources.CLIENT.post(
        "https://api.tavily.com/search",
        json={"query": query, "include_domains": [domain], "max_results": 20, "time_range": "week", "search_depth": "basic"},
        headers={"Authorization": f"Bearer {os.environ['TAVILY_API_KEY']}"})
    if response.status_code != 200:
        notes.append(f"Tavily search returned HTTP {response.status_code}")
        return []
    return [r["url"] for r in response.json().get("results", [])]


def is_alert_feed(url: str) -> bool:
    parsed = urlparse(url)
    return (parsed.scheme == "https" and parsed.hostname in {"www.google.com", "google.com", "www.google.ca", "google.ca"}
            and parsed.path.startswith("/alerts/feeds/"))


def _alert_urls(notes) -> list[str]:
    with store.connect() as db:
        feeds = [r["url"] for r in db.execute("SELECT url FROM feeds")]
    urls = []
    for feed in feeds:
        try:
            response = sources.CLIENT.get(feed)
            response.raise_for_status()
        except Exception as error:
            notes.append(f"Google Alert failed: {type(error).__name__}")
            continue
        for entry in feedparser.parse(response.content).entries:
            link = entry.get("link", "")
            urls.append((parse_qs(urlparse(link).query).get("url") or [link])[0])
    return urls


def _discover(totals, notes):
    configs = _configs()
    urls = _alert_urls(notes)
    try:
        urls += _search_urls(configs, notes)
    except Exception as error:
        notes.append(f"Tavily search failed: {type(error).__name__}")
    added = 0
    checked = set()
    for url in dict.fromkeys(urls):
        found = sources.board_from_url(url)
        try:
            if found and found not in checked:
                checked.add(found)
                added += _add_discovered(*found, configs, totals)
            elif not found:
                _add_builtin(url, configs, totals)
        except Exception as error:
            log.info("Could not read %s: %s", url, error)
    if added:
        notes.append(f"Added {added} new companies")


def _add_discovered(ats, slug, configs, totals) -> int:
    with store.connect() as db:
        if db.execute("SELECT 1 FROM boards WHERE ats = ? AND lower(slug) = lower(?)", (ats, slug)).fetchone():
            return 0
    board = add_board(ats, slug, "", "discovered", require_canada=True)
    if not board:
        return 0
    _save(board, *_collect(board, configs, search_terms(configs)), totals)
    return 1


def add_board(ats, slug, name, source, require_canada=False, tags=()) -> dict | None:
    """Check that a board is readable, then add it to the watchlist."""
    postings = sources.fetch_board(ats, slug, search_terms(_configs()))
    canadian = any(is_canadian(loc) for p in postings for loc in p.locations)
    if require_canada and not canadian:
        return None
    default = slug.split("/")[0].replace("-", " ").replace("_", " ").title()
    name = name or next((p.company for p in postings if p.company), "") or default
    with store.connect() as db:
        db.execute("INSERT OR IGNORE INTO boards (ats, slug, name, tags, source, canada_presence) VALUES (?, ?, ?, ?, ?, ?)",
                   (ats, slug, name, json.dumps(list(tags)), source, int(canadian)))
        return dict(db.execute("SELECT * FROM boards WHERE ats = ? AND slug = ?", (ats, slug)).fetchone())


def _add_builtin(url, configs, totals):
    posting = sources.fetch_builtin_job(url)
    if not posting or not _wanted(posting, configs):
        return
    with store.connect() as db:
        same_company = db.execute("SELECT title FROM jobs WHERE lower(company) = lower(?)", (posting.company,))
        if normalize(posting.title) not in {normalize(r["title"]) for r in same_company}:
            totals["new"] += insert_job(db, "builtin", "", posting.company, posting)
