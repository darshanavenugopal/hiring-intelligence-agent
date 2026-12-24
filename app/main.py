"""HTTP API and static UI."""
import base64
import csv
import io
import json
import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.staticfiles import StaticFiles
from openpyxl import Workbook
from openpyxl.styles import Font
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, Field, field_validator

from . import db as store
from . import refresh as refresher
from . import sources
from .matching import DEFAULT_PROFILE, INDUSTRIES, evaluate, is_stale, normalize, work_mode

REPOST_WINDOW = timedelta(days=14)
WEB = Path(__file__).parent.parent / "web" / "dist"


@asynccontextmanager
async def lifespan(_app):
    store.init()
    yield


app = FastAPI(title="Hiring intelligence agent", lifespan=lifespan)


@app.middleware("http")
async def require_password(request: Request, call_next):
    password = os.environ.get("APP_PASSWORD")
    if not password and os.environ.get("VERCEL"):
        return Response("Set APP_PASSWORD to open this site", 503)
    if password and request.url.path != "/healthz":
        scheme, _, value = request.headers.get("authorization", "").partition(" ")
        try:
            given = base64.b64decode(value).decode().partition(":")[2] if scheme.lower() == "basic" else ""
        except ValueError:
            given = ""
        if not secrets.compare_digest(given.encode(), password.encode()):
            return Response("Password required", 401, {"WWW-Authenticate": 'Basic realm="Hiring agent"'})
    return await call_next(request)


@app.get("/healthz")
def healthz():
    return {"ok": True}


class Profile(BaseModel):
    titles: list[str] = Field(min_length=1)
    exclude_words: list[str]
    locations: list[str]
    remote_regions: list[str]
    require_canada_presence: bool
    salary: dict[Literal["CAD", "USD"], tuple[int, int]]
    include_unlisted_salary: bool
    skip_companies: list[str] = []
    industries: list[Literal["retail", "startup", "tech"]]
    max_age_days: int = Field(ge=1, le=30)
    applicant_limit: int = Field(ge=0)

    @field_validator("titles", "exclude_words", "locations", "remote_regions", "skip_companies")
    @classmethod
    def clean(cls, values):
        return list(dict.fromkeys(v.strip() for v in values if v.strip()))

    @field_validator("titles")
    @classmethod
    def titles_have_two_words(cls, values):
        if not values or any(len(normalize(v).split()) < 2 for v in values):
            raise ValueError("Each title needs at least two words, for example Product Manager")
        return values

    @field_validator("salary")
    @classmethod
    def ordered(cls, value):
        if any(low > high for low, high in value.values()):
            raise ValueError("Salary minimum must not be above the maximum")
        return value


class NamedProfile(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    config: Profile


class Skip(BaseModel):
    company: str = Field(min_length=1, max_length=200)
    skip: bool = True


class Decision(BaseModel):
    profile_id: int
    status: Literal["saved", "shortlisted", "applied", "dismissed"]
    reason: Literal["role", "company", "stale", "other"] | None = None


class Notes(BaseModel):
    profile_id: int
    notes: str = Field(max_length=5000)


class Applicants(BaseModel):
    count: int | None = Field(None, ge=0, le=1_000_000)


class NewBoard(BaseModel):
    url: str
    name: str = ""
    tags: list[Literal["retail", "startup", "tech"]] = []


class BoardChange(BaseModel):
    enabled: bool | None = None
    tags: list[Literal["retail", "startup", "tech"]] | None = None


class NewFeed(BaseModel):
    url: str


class Settings(BaseModel):
    daily_credits: int = Field(ge=0, le=200)


def _profile(db, profile_id: int) -> dict:
    found = next((p for p in store.profiles(db) if p["id"] == profile_id), None)
    if not found:
        raise HTTPException(404, "Profile not found")
    return found


def _opening(row) -> tuple:
    """Same employer, title and places: treated as one opening that was reposted."""
    return row["company"].lower(), normalize(row["title"]), tuple(sorted(loc.lower() for loc in row["locations"]))


def _view(profile_id: int, view: str) -> list[dict]:
    now = datetime.now(timezone.utc)
    with store.connect() as db:
        config = _profile(db, profile_id)["config"]
        cutoff = (now - timedelta(days=config["max_age_days"] + 1)).isoformat()
        rows = [store.job_dict(r) for r in db.execute(
            """SELECT jobs.*, boards.tags, COALESCE(boards.canada_presence, 0) AS canada_presence,
                      d.status, d.reason, d.notes, d.updated_at AS decided_at
               FROM jobs LEFT JOIN boards ON boards.ats = jobs.ats AND boards.slug = jobs.board
               LEFT JOIN decisions d ON d.job_id = jobs.id AND d.profile_id = %s
               WHERE d.status IS NOT NULL OR %s OR (%s AND jobs.closed_at IS NULL AND jobs.posted_at >= %s)""",
            (profile_id, view == "archive", view == "feed", cutoff))]
    decided = [r for r in rows if r["status"]]
    dismissed = [r for r in decided if r["status"] == "dismissed"]
    handled = {}
    for row in decided:
        handled.setdefault(_opening(row), []).append(row["posted_at"])

    chosen, seen = [], set()
    for row in rows:
        result = evaluate(row, config, dismissed, now)
        if view == "tracker":
            keep = row["status"] in ("saved", "shortlisted", "applied")
        elif view == "dismissed":
            keep = row["status"] == "dismissed"
        else:
            old = is_stale(row["posted_at"], config, now) or row["closed_at"] is not None
            keep = not row["status"] and result is not None and old == (view == "archive")
        if keep:
            row |= result or {"score": 0, "reasons": []}
            chosen.append(row)
    if view in ("feed", "archive"):
        chosen.sort(key=lambda r: (r["score"], r["posted_at"]), reverse=True)
        unique = []
        for row in chosen:
            key = _opening(row)
            repeat = any(abs(row["posted_at"] - at) <= REPOST_WINDOW for at in handled.get(key, []))
            if key not in seen and not repeat:
                seen.add(key)
                unique.append(row)
        chosen = unique
    else:
        chosen.sort(key=lambda r: r["decided_at"], reverse=True)
    return [_public(row, now) for row in chosen]


def _public(row, now) -> dict:
    keys = ("id", "title", "company", "url", "locations", "salaries", "posted_precision", "first_seen", "applicants",
            "status", "reason", "notes", "score", "reasons", "description")
    job = {k: row[k] for k in keys}
    job["source"] = row["ats"]
    job["mode"] = work_mode(row["locations"], row["workplace"], row["title"])
    job["posted_at"] = row["posted_at"].isoformat()
    job["is_new"] = now - row["posted_at"] < timedelta(hours=24)
    job["closed"] = row["closed_at"] is not None
    job["notes"] = row["notes"] or ""
    return job


@app.get("/api/jobs")
def list_jobs(profile_id: int, view: Literal["feed", "tracker", "archive", "dismissed"] = "feed"):
    return _view(profile_id, view)


@app.put("/api/jobs/{job_id}/decision")
def decide(job_id: int, body: Decision):
    reason = (body.reason or "other") if body.status == "dismissed" else None
    with store.connect() as db:
        _profile(db, body.profile_id)
        if not db.execute("SELECT 1 FROM jobs WHERE id = %s", (job_id,)).fetchone():
            raise HTTPException(404, "Job not found")
        db.execute(
            """INSERT INTO decisions VALUES (%s, %s, %s, %s, '', %s)
               ON CONFLICT (profile_id, job_id) DO UPDATE SET status = excluded.status, reason = excluded.reason,
               updated_at = excluded.updated_at""",
            (body.profile_id, job_id, body.status, reason, store.now()))
    return {"ok": True}


@app.put("/api/jobs/{job_id}/notes")
def set_notes(job_id: int, body: Notes):
    with store.connect() as db:
        if not db.execute("UPDATE decisions SET notes = %s WHERE profile_id = %s AND job_id = %s",
                          (body.notes, body.profile_id, job_id)).rowcount:
            raise HTTPException(404, "Track this job before adding notes")
    return {"ok": True}


@app.delete("/api/jobs/{job_id}/decision")
def undo_decision(job_id: int, profile_id: int):
    with store.connect() as db:
        db.execute("DELETE FROM decisions WHERE profile_id = %s AND job_id = %s", (profile_id, job_id))
    return {"ok": True}


@app.put("/api/jobs/{job_id}/applicants")
def set_applicants(job_id: int, body: Applicants):
    with store.connect() as db:
        if not db.execute("UPDATE jobs SET applicants = %s WHERE id = %s", (body.count, job_id)).rowcount:
            raise HTTPException(404, "Job not found")
    return {"ok": True}


@app.get("/api/profiles")
def list_profiles():
    with store.connect() as db:
        return {"profiles": store.profiles(db), "default": DEFAULT_PROFILE, "industries": INDUSTRIES}


@app.post("/api/profiles", status_code=201)
def create_profile(body: NamedProfile):
    try:
        with store.connect() as db:
            return {"id": db.execute("INSERT INTO profiles (name, config) VALUES (%s, %s) RETURNING id",
                                     (body.name.strip(), body.config.model_dump_json())).fetchone()["id"]}
    except UniqueViolation:
        raise HTTPException(409, "A profile with that name already exists")


@app.put("/api/profiles/{profile_id}")
def update_profile(profile_id: int, body: NamedProfile):
    try:
        with store.connect() as db:
            _profile(db, profile_id)
            db.execute("UPDATE profiles SET name = %s, config = %s WHERE id = %s",
                       (body.name.strip(), body.config.model_dump_json(), profile_id))
    except UniqueViolation:
        raise HTTPException(409, "A profile with that name already exists")
    return {"ok": True}


@app.put("/api/profiles/{profile_id}/skipped")
def skip_company(profile_id: int, body: Skip):
    with store.connect() as db:
        store.lock(db, "profiles")
        config = _profile(db, profile_id)["config"]
        others = [c for c in config["skip_companies"] if normalize(c) != normalize(body.company)]
        config["skip_companies"] = others + [body.company.strip()] * body.skip
        db.execute("UPDATE profiles SET config = %s WHERE id = %s", (json.dumps(config), profile_id))
    return {"ok": True}


@app.delete("/api/profiles/{profile_id}")
def delete_profile(profile_id: int):
    with store.connect() as db:
        _profile(db, profile_id)
        if len(store.profiles(db)) == 1:
            raise HTTPException(400, "Keep at least one profile")
        db.execute("DELETE FROM profiles WHERE id = %s", (profile_id,))
    return {"ok": True}


@app.get("/api/boards")
def list_boards():
    with store.connect() as db:
        rows = db.execute("SELECT * FROM boards ORDER BY bc DESC, lower(name)").fetchall()
    return [dict(r) | {"tags": json.loads(r["tags"])} for r in rows]


@app.post("/api/boards", status_code=201)
def create_board(body: NewBoard):
    found = sources.board_from_url(body.url)
    if not found:
        raise HTTPException(400, "Paste a link from Greenhouse, Lever, Ashby, SmartRecruiters or Workday")
    try:
        board = refresher.add_board(*found, body.name.strip(), "manual", tags=body.tags)
    except sources.RateLimited:
        raise HTTPException(503, "That job site is busy. Try again in a few minutes")
    except (httpx.HTTPError, KeyError, ValueError):
        raise HTTPException(400, "Could not read jobs from that board. Check the link")
    return {"id": board["id"], "name": board["name"]}


@app.patch("/api/boards/{board_id}")
def change_board(board_id: int, body: BoardChange):
    with store.connect() as db:
        if body.enabled is not None:
            db.execute("UPDATE boards SET enabled = %s WHERE id = %s", (int(body.enabled), board_id))
        if body.tags is not None:
            db.execute("UPDATE boards SET tags = %s WHERE id = %s", (json.dumps(body.tags), board_id))
    return {"ok": True}


@app.get("/api/feeds")
def list_feeds():
    with store.connect() as db:
        return [dict(r) for r in db.execute("SELECT * FROM feeds ORDER BY id")]


@app.post("/api/feeds", status_code=201)
def create_feed(body: NewFeed):
    url = body.url.strip()
    if not refresher.is_alert_feed(url):
        raise HTTPException(400, "Paste a Google Alerts RSS link (https://www.google.com/alerts/feeds/...)")
    with store.connect() as db:
        db.execute("INSERT INTO feeds (url) VALUES (%s) ON CONFLICT DO NOTHING", (url,))
    return {"ok": True}


@app.delete("/api/feeds/{feed_id}")
def delete_feed(feed_id: int):
    with store.connect() as db:
        db.execute("DELETE FROM feeds WHERE id = %s", (feed_id,))
    return {"ok": True}


@app.get("/api/status")
def status():
    with store.connect() as db:
        last = db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        today, month = refresher.credits_used(db)
        cap = store.setting(db, "daily_credits", refresher.DEFAULT_DAILY_CREDITS)
    return {"running": refresher.is_running(last), "last_run": dict(last) if last else None,
            "search_enabled": bool(os.environ.get("TAVILY_API_KEY")),
            "credits_today": today, "credits_month": month, "daily_credits": cap,
            "monthly_limit": refresher.MONTHLY_CREDITS}


@app.put("/api/settings")
def update_settings(body: Settings):
    with store.connect() as db:
        store.set_setting(db, "daily_credits", body.daily_credits)
    return {"ok": True}


@app.post("/api/refresh")
def run_refresh():
    """Answers when the check ends, because Vercel stops work once a request is answered."""
    return {"started": refresher.refresh()}


COLUMNS = ["Status", "Title", "Company", "Location", "Work mode", "Salary", "Posted", "Source", "Score",
           "LinkedIn applicants", "Dismiss reason", "Notes", "Link"]


def _export_rows(profile_id):
    rows = []
    for view in ("tracker", "feed", "archive", "dismissed"):
        for job in _view(profile_id, view):
            pay = "; ".join(f"{s['currency']} {s['min']:,.0f} to {s['max']:,.0f}" for s in job["salaries"])
            label = job["status"] or ("archived" if view == "archive" else "new")
            values = [label, job["title"], job["company"], "; ".join(job["locations"]), job["mode"],
                      pay or "Not listed", job["posted_at"][:10], job["source"], job["score"], job["applicants"],
                      job["reason"], job["notes"], job["url"]]
            rows.append(["'" + v if isinstance(v, str) and v[:1] in tuple("=+-@\t\r") else v for v in values])
    return rows


@app.get("/api/export.{kind}")
def export(kind: Literal["csv", "xlsx"], profile_id: int):
    rows = _export_rows(profile_id)
    if kind == "csv":
        text = io.StringIO()
        csv.writer(text).writerows([COLUMNS, *rows])
        content, media = text.getvalue().encode("utf-8-sig"), "text/csv"
    else:
        book = Workbook()
        sheet = book.active
        sheet.title = "Jobs"
        sheet.append(COLUMNS)
        for row in rows:
            sheet.append(row)
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        for column, width in zip("ABCDEFGHIJKLM", (12, 44, 24, 36, 12, 28, 12, 16, 8, 12, 14, 40, 60)):
            sheet.column_dimensions[column].width = width
        sheet.freeze_panes = "A2"
        buffer = io.BytesIO()
        book.save(buffer)
        content = buffer.getvalue()
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(content, media_type=media, headers={"Content-Disposition": f'attachment; filename="jobs.{kind}"'})


if WEB.exists():
    app.mount("/", StaticFiles(directory=WEB, html=True))
