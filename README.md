# hiring-intelligence-agent
Finds new product management job listings directly from company job boards, with a feed, feedback and a job tracker.

## Run it

Needs Python 3.12+ and Node 22+.

```
pip install -r requirements.txt
cd web && npm ci && npm run build && cd ..
cp .env.example .env        # then fill it in
uvicorn app.main:app --port 8000 --env-file .env
```

Open http://localhost:8000. The first check starts straight away, then repeats every hour while the app is running.

`.env` and `data/` are ignored by git. Never commit your Tavily key.

## How it works

- **Company boards** (`app/watchlist.json`, free): Greenhouse, Lever, Ashby, SmartRecruiters and Workday are read directly. BC employers are checked first. The file only fills a new database; after that, edit the list in Settings.
- **Finding new companies**: each hourly check uses one Tavily credit (24 a day by default, never more than 950 a month) and reads any Google Alerts feeds you add. New companies that hire in Canada join the watchlist.
- **Matching** (`app/matching.py`): title, location, salary and age decide what is shown. Everything else only changes the order.
- **Data**: one SQLite file, `data/jobs.db`. Export to Excel or CSV from the app.

LinkedIn is never read automatically because its terms forbid it. Open the search link on a job and type in the applicant count to lower crowded listings.

Workday often answers automated requests with a security check. The app does not work around it: it stops, says so, and tries again at the next check. Use Workday's own job alerts for those companies when that happens.

## Host it

Use a host with a persistent disk, or your tracker is lost on restart. Build the `Dockerfile`, mount the disk at `/data`, set `APP_PASSWORD` and `TAVILY_API_KEY` as secrets, and keep exactly one instance running all the time. The container speaks plain HTTP, so only expose it through the host's HTTPS address. Never publish port 8000 directly, or the password can be read in transit.

## Develop

```
pip install -r requirements-dev.txt
pytest
uvicorn app.main:app --reload    # API
cd web && npm run dev            # UI, proxies to port 8000
```
