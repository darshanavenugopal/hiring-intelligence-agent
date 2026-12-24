"""SQLite storage."""
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .matching import DEFAULT_PROFILE

SCHEMA = """
CREATE TABLE IF NOT EXISTS boards (
    id INTEGER PRIMARY KEY, ats TEXT NOT NULL, slug TEXT NOT NULL, name TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '[]', bc INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL DEFAULT 'watchlist',
    enabled INTEGER NOT NULL DEFAULT 1, canada_presence INTEGER NOT NULL DEFAULT 1,
    checked_at TEXT, error TEXT, UNIQUE (ats, slug)
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY, ats TEXT NOT NULL, board TEXT NOT NULL, external_id TEXT NOT NULL,
    title TEXT NOT NULL, company TEXT NOT NULL, url TEXT NOT NULL UNIQUE, locations TEXT NOT NULL,
    workplace TEXT NOT NULL, description TEXT NOT NULL, salaries TEXT NOT NULL,
    posted_at TEXT NOT NULL, posted_precision TEXT NOT NULL, first_seen TEXT NOT NULL,
    closed_at TEXT, applicants INTEGER,
    UNIQUE (ats, board, external_id)
);
CREATE TABLE IF NOT EXISTS profiles (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, config TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS decisions (
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('saved', 'shortlisted', 'applied', 'dismissed')),
    reason TEXT, notes TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
    PRIMARY KEY (profile_id, job_id)
);
CREATE TABLE IF NOT EXISTS feeds (id INTEGER PRIMARY KEY, url TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT, new_jobs INTEGER NOT NULL DEFAULT 0,
    boards_ok INTEGER NOT NULL DEFAULT 0, boards_failed INTEGER NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS credits (day TEXT PRIMARY KEY, used INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def path() -> Path:
    return Path(os.environ.get("DATA_DIR", "data")) / "jobs.db"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connect():
    connection = sqlite3.connect(path(), timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def init():
    path().parent.mkdir(parents=True, exist_ok=True)
    seeds = json.loads((Path(__file__).parent / "watchlist.json").read_text(encoding="utf-8"))
    with connect() as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(SCHEMA)
        db.execute("UPDATE runs SET finished_at = ?, note = 'Interrupted' WHERE finished_at IS NULL", (now(),))
        if not db.execute("SELECT 1 FROM profiles").fetchone():
            db.execute("INSERT INTO profiles (name, config) VALUES (?, ?)", ("My search", json.dumps(DEFAULT_PROFILE)))
            db.executemany(
                "INSERT OR IGNORE INTO boards (ats, slug, name, tags, bc) VALUES (?, ?, ?, ?, ?)",
                [(b["ats"], b["slug"], b["name"], json.dumps(b["tags"]), int(b["bc"])) for b in seeds],
            )


def setting(db, key, default):
    row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def set_setting(db, key, value):
    db.execute("INSERT INTO settings VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
               (key, json.dumps(value)))


def profiles(db) -> list[dict]:
    return [{"id": r["id"], "name": r["name"], "config": DEFAULT_PROFILE | json.loads(r["config"])}
            for r in db.execute("SELECT * FROM profiles ORDER BY id")]


def job_dict(row) -> dict:
    job = dict(row)
    for key in ("locations", "salaries"):
        job[key] = json.loads(job[key])
    job["tags"] = json.loads(job.get("tags") or "[]")
    job["posted_at"] = datetime.fromisoformat(job["posted_at"])
    return job
