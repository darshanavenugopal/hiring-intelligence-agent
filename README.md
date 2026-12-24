# hiring-intelligence-agent
Finds new product management job listings directly from company job boards, with a feed, feedback and a job tracker.

## Run it

Needs Python 3.12+, Node 22+ and a Postgres database, for example `docker run -d -p 127.0.0.1:5432:5432 -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=hiring postgres:17`.

```
pip install -r requirements.txt
cd web && npm ci && npm run build && cd ..
cp .env.example .env        # then fill it in
uvicorn app.main:app --port 8000 --env-file .env
```

Open http://localhost:8000 and press **Refresh now**. The hourly check only runs for the hosted site.

`.env` is ignored by git. Never commit your keys.

## How it works

- **Company boards** (`app/watchlist.json`, free): Greenhouse, Lever, Ashby, SmartRecruiters and Workday are read directly. BC employers are checked first. The file only fills a new database; after that, edit the list in Settings.
- **Finding new companies**: each hourly check uses one Tavily credit (24 a day by default, never more than 950 a month) and reads any Google Alerts feeds you add. New companies that hire in Canada join the watchlist.
- **Matching** (`app/matching.py`): title, location, salary and age decide what is shown. Everything else only changes the order.
- **Skipped companies**: hidden from the feed and archive of that search profile. Jobs you already track stay.
- **Data**: Postgres. Exporting to Excel or CSV is optional.

LinkedIn is never read automatically because its terms forbid it. Open the search link on a job and type in the applicant count to lower crowded listings.

Workday often answers automated requests with a security check. The app does not work around it: it stops, says so, and tries again at the next check. Use Workday's own job alerts for those companies when that happens.

## Host it

The site runs on Vercel, the data is in Neon Postgres, and `.github/workflows/refresh.yml` asks the site to check for jobs every hour. All three work on free plans.

1. In Vercel, set `DATABASE_URL` (Neon's pooled connection string), `APP_PASSWORD` and `TAVILY_API_KEY`, then deploy. The site refuses to open without a password.
2. In GitHub, add the Actions secret `APP_PASSWORD` with the same password. If you host your own copy, also set the variable `SITE_URL` to its address, with no trailing slash. The hourly check starts once the workflow is on the default branch.

`regions` in `vercel.json` is Portland, next to the database in AWS US West (Oregon). Change it if the database moves.

A check must finish within Vercel's 300 second limit, so slow Workday companies and listings that do not fit wait for the next one.

## Develop

```
pip install -r requirements-dev.txt
pytest                           # needs a throwaway database, TEST_DATABASE_URL; its tables are erased
uvicorn app.main:app --reload    # API
cd web && npm run dev            # UI, proxies to port 8000
```
