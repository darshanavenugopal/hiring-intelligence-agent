import io
import os
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app import db, refresh, sources
from app.main import app
from app.sources import Posting

NOW = datetime.now(timezone.utc)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:5432/hiring_test"))
    with db.connect() as connection:
        connection.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("APP_PASSWORD", raising=False)
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    with TestClient(app) as test_client:
        with db.connect() as connection:
            connection.execute("DELETE FROM boards")
            connection.execute("INSERT INTO boards (ats, slug, name, tags) VALUES ('lever', 'acme', 'Acme', '[\"retail\"]')")
        yield test_client


def posting(key, title="Senior Product Manager", days=1, **extra):
    return Posting(key, title, f"https://jobs.lever.co/acme/{key}", ["Vancouver, BC"], posted_at=NOW - timedelta(days=days), **extra)


def run(monkeypatch, postings):
    monkeypatch.setattr(sources, "fetch_board", lambda *_: postings)
    assert refresh.refresh()


def jobs(client, view="feed", profile=1):
    return client.get("/api/jobs", params={"profile_id": profile, "view": view}).json()


def decide(client, job, **body):
    return client.put(f"/api/jobs/{job['id']}/decision", json={"profile_id": 1} | body)


def test_refresh_adds_matching_fresh_jobs_once(client, monkeypatch):
    found = [posting("1"), posting("2", "Accountant"), posting("3", "AI Product Manager", days=9)]
    run(monkeypatch, found)
    run(monkeypatch, found)
    assert [j["url"] for j in jobs(client)] == ["https://jobs.lever.co/acme/1"]


def test_old_jobs_move_to_archive_but_tracked_jobs_stay(client, monkeypatch):
    run(monkeypatch, [posting("1"), posting("2", "Staff Product Manager")])
    saved = next(j for j in jobs(client) if j["title"].startswith("Senior"))
    decide(client, saved, status="shortlisted")
    with db.connect() as connection:
        connection.execute("UPDATE jobs SET posted_at = %s", ((NOW - timedelta(days=8)).isoformat(),))
    assert jobs(client) == []
    assert [j["title"] for j in jobs(client, "archive")] == ["Staff Product Manager"]
    assert [j["status"] for j in jobs(client, "tracker")] == ["shortlisted"]


def test_removed_listing_is_closed_and_can_reopen(client, monkeypatch):
    run(monkeypatch, [posting("1")])
    run(monkeypatch, [])
    assert jobs(client) == [] and jobs(client, "archive")[0]["closed"]
    run(monkeypatch, [posting("1")])
    assert len(jobs(client)) == 1


def test_failed_board_does_not_close_jobs(client, monkeypatch):
    run(monkeypatch, [posting("1")])

    def fail(*_):
        raise ValueError("bad response")

    monkeypatch.setattr(sources, "fetch_board", fail)
    refresh.refresh()
    assert len(jobs(client)) == 1
    assert client.get("/api/status").json()["last_run"]["boards_failed"] == 1


def test_decisions_notes_and_undo(client, monkeypatch):
    run(monkeypatch, [posting("1")])
    job = jobs(client)[0]
    decide(client, job, status="saved")
    decide(client, job, status="applied")
    assert client.put(f"/api/jobs/{job['id']}/notes", json={"profile_id": 1, "notes": "Ask Sam"}).status_code == 200
    assert (jobs(client, "tracker")[0]["status"], jobs(client, "tracker")[0]["notes"]) == ("applied", "Ask Sam")
    decide(client, job, status="dismissed", reason="stale")
    assert jobs(client, "tracker") == [] and jobs(client, "dismissed")[0]["reason"] == "stale"
    client.delete(f"/api/jobs/{job['id']}/decision", params={"profile_id": 1})
    assert len(jobs(client)) == 1


def test_profiles_are_independent(client, monkeypatch):
    run(monkeypatch, [posting("1")])
    config = client.get("/api/profiles").json()["default"]
    other = client.post("/api/profiles", json={"name": "Friend", "config": config}).json()["id"]
    decide(client, jobs(client)[0], status="dismissed", reason="role")
    assert jobs(client) == [] and len(jobs(client, profile=other)) == 1
    bad = config | {"titles": ["Manager"]}
    assert client.put("/api/profiles/1", json={"name": "x", "config": bad}).status_code == 422


def test_export(client, monkeypatch):
    run(monkeypatch, [posting("1", "=Senior Product Manager")])
    sheet = load_workbook(io.BytesIO(client.get("/api/export.xlsx?profile_id=1").content)).active
    assert sheet["B2"].value == "'=Senior Product Manager"
    assert b"'=Senior Product Manager" in client.get("/api/export.csv?profile_id=1").content


def test_password_protects_everything(client, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "s3cret")
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/status", auth=("me", "wrong")).status_code == 401
    assert client.get("/api/status", auth=("me", "s3cret")).status_code == 200


def test_search_stops_at_the_daily_cap(client, monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    client.put("/api/settings", json={"daily_credits": 2})
    configs = refresh._configs()
    picks = [refresh._next_query(configs) for _ in range(3)]
    assert picks[0] != picks[1] and picks[2] is None


@pytest.mark.parametrize("url,expected", [
    ("https://jobs.lever.co/acme/123?x=1", ("lever", "acme")),
    ("https://aritzia.wd3.myworkdayjobs.com/en-US/External/job/Vancouver/PM_R1", ("workday", "aritzia/wd3/External")),
    ("https://job-boards.greenhouse.io/later/jobs/1", ("greenhouse", "later")),
    ("https://jobs.lever.co.evil.com/acme", None),
    ("https://example.com/acme", None),
])
def test_board_links(url, expected):
    assert sources.board_from_url(url) == expected


def test_only_google_alert_feeds_are_accepted(client):
    assert client.post("/api/feeds", json={"url": "http://169.254.169.254/latest"}).status_code == 400
    assert client.post("/api/feeds", json={"url": "https://www.google.com/alerts/feeds/1/2"}).status_code == 201


def test_edited_listing_is_updated(client, monkeypatch):
    run(monkeypatch, [posting("1")])
    run(monkeypatch, [posting("1", "Staff Product Manager", salaries=[{"min": 150000, "max": 180000, "currency": "CAD"}])])
    job = jobs(client)[0]
    assert (job["title"], job["salaries"][0]["min"]) == ("Staff Product Manager", 150000)


def test_same_title_in_another_place_is_a_separate_opening(client, monkeypatch):
    burnaby, repost = posting("2"), posting("3")
    burnaby.locations = ["Burnaby, BC"]
    run(monkeypatch, [posting("1"), burnaby, repost])
    found = jobs(client)
    assert sorted(j["locations"][0] for j in found) == ["Burnaby, BC", "Vancouver, BC"]
    decide(client, next(j for j in found if j["locations"] == ["Vancouver, BC"]), status="saved")
    assert [j["locations"] for j in jobs(client)] == [["Burnaby, BC"]]


def test_job_beyond_the_page_limit_is_not_closed(client, monkeypatch):
    with db.connect() as connection:
        connection.execute("UPDATE boards SET ats = 'smartrecruiters'")
    run(monkeypatch, [posting("1")])
    monkeypatch.setattr(sources, "SMARTRECRUITERS_MAX", 1)
    run(monkeypatch, [posting("2", "Accountant")])
    assert len(jobs(client)) == 1


def test_no_remote_regions_means_no_remote_jobs(client, monkeypatch):
    remote = posting("1", workplace="remote")
    remote.locations = ["Remote"]
    canadian = posting("2")
    run(monkeypatch, [remote, canadian])
    assert len(jobs(client)) == 2
    config = client.get("/api/profiles").json()["default"] | {"remote_regions": []}
    client.put("/api/profiles/1", json={"name": "x", "config": config})
    assert [j["locations"] for j in jobs(client)] == [["Vancouver, BC"]]


def test_site_stays_shut_on_vercel_without_a_password(client, monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    assert client.get("/api/status").status_code == 503


def test_skipped_company_is_hidden_until_unskipped(client, monkeypatch):
    run(monkeypatch, [posting("1"), posting("2", "Staff Product Manager")])
    decide(client, jobs(client)[0], status="saved")
    client.put("/api/profiles/1/skipped", json={"company": "ACME"})
    assert jobs(client) == [] and len(jobs(client, "tracker")) == 1
    client.put("/api/profiles/1/skipped", json={"company": "Acme", "skip": False})
    assert len(jobs(client)) == 1


def test_only_one_refresh_at_a_time_and_a_dead_one_expires(client, monkeypatch):
    monkeypatch.setattr(sources, "fetch_board", lambda *_: [])
    assert refresh._begin()
    assert client.get("/api/status").json()["running"]
    assert client.post("/api/refresh").json() == {"started": False}
    with db.connect() as connection:
        connection.execute("UPDATE runs SET started_at = %s", ((NOW - timedelta(minutes=7)).isoformat(),))
    assert not client.get("/api/status").json()["running"]
    assert client.post("/api/refresh").json() == {"started": True}


def test_big_workday_board_is_read_over_several_checks(client, monkeypatch):
    with db.connect() as connection:
        connection.execute("UPDATE boards SET ats = 'workday'")
    monkeypatch.setattr(sources, "fill_details", lambda _ats, found: found)
    monkeypatch.setattr(refresh, "WORKDAY_DETAILS", 2)
    found = [posting(str(n), f"Senior Product Manager, Team {n}") for n in range(3)]
    run(monkeypatch, found)
    assert len(jobs(client)) == 2
    run(monkeypatch, found)
    assert len(jobs(client)) == 3
