import { useEffect, useState } from "react";
import { ago, api } from "./api.js";
import { Labelled, Message, TAGS } from "./shared.jsx";

const PLACES = '("Vancouver" OR "Burnaby" OR "British Columbia" OR "Canada" OR "Remote")';
const ROLES = '("Product Manager" OR "Product Builder")';
const ALERTS = ["jobs.ashbyhq.com", "job-boards.greenhouse.io", "jobs.lever.co", "myworkdayjobs.com", "jobs.smartrecruiters.com", "builtinvancouver.org"]
  .map((site) => `site:${site} ${ROLES} ${PLACES}`);

export function Boards() {
  const [boards, setBoards] = useState([]);
  const [search, setSearch] = useState("");
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState(null);
  const load = () => api("/boards").then(setBoards).catch((e) => setMessage({ error: true, text: e.message }));
  useEffect(() => { load(); }, []);

  async function add(event) {
    event.preventDefault();
    setBusy(true);
    try {
      const board = await api("/boards", "POST", { url });
      setMessage({ text: `Watching ${board.name}. Its jobs appear after the next refresh.` });
      setUrl("");
      await load();
    } catch (e) { setMessage({ error: true, text: e.message }); }
    setBusy(false);
  }
  const change = async (board, body) => {
    try { await api(`/boards/${board.id}`, "PATCH", body); await load(); } catch (e) { setMessage({ error: true, text: e.message }); }
  };
  const toggleTag = (board, tag) => change(board, { tags: board.tags.includes(tag) ? board.tags.filter((t) => t !== tag) : [...board.tags, tag] });
  const shown = boards.filter((b) => b.name.toLowerCase().includes(search.toLowerCase()));

  return (
    <section className="panel space-y-3">
      <h2 className="font-semibold">Companies watched ({boards.filter((b) => b.enabled).length})</h2>
      <form className="flex flex-wrap gap-2" onSubmit={add}>
        <input className="field min-w-64 flex-1" type="url" required placeholder="Paste any job link from Greenhouse, Lever, Ashby, SmartRecruiters or Workday" aria-label="Job board link" value={url} onChange={(e) => setUrl(e.target.value)} />
        <button className="btn-main" disabled={busy}>{busy ? "Checking…" : "Add company"}</button>
      </form>
      <Message value={message} />
      <input className="field" type="search" placeholder="Find a company" aria-label="Find a company" value={search} onChange={(e) => setSearch(e.target.value)} />
      <ul className="max-h-96 divide-y divide-stone-100 overflow-y-auto text-sm">
        {shown.map((board) => (
          <li key={board.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
            <label className="flex min-w-48 flex-1 items-center gap-2">
              <input type="checkbox" checked={!!board.enabled} onChange={() => change(board, { enabled: !board.enabled })} />
              <span>{board.name}{!!board.bc && <span className="text-stone-500"> (BC)</span>}</span>
            </label>
            {Object.entries(TAGS).map(([tag, label]) => (
              <button key={tag} title={label} aria-pressed={board.tags.includes(tag)} onClick={() => toggleTag(board, tag)}
                className={`rounded px-2 py-0.5 text-xs ${board.tags.includes(tag) ? "bg-teal-100 text-teal-900" : "text-stone-500 hover:bg-stone-100"}`}>{tag}</button>
            ))}
            <span className="w-40 text-right text-stone-500">{board.error ? `Failed: ${board.error}` : board.checked_at ? `Checked ${ago(board.checked_at)}` : "Not checked yet"}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function Discovery({ status, loadStatus }) {
  const [feeds, setFeeds] = useState([]);
  const [url, setUrl] = useState("");
  const [cap, setCap] = useState(null);
  const [message, setMessage] = useState(null);
  const load = () => api("/feeds").then(setFeeds);
  const run = async (task, text) => {
    try { await task(); setMessage(text ? { text } : null); } catch (e) { setMessage({ error: true, text: e.message }); }
  };
  useEffect(() => { run(load); }, []);
  if (!status) return null;

  return (
    <section className="panel space-y-4">
      <h2 className="font-semibold">Finding new companies</h2>
      <p className="text-sm text-stone-600">
        {status.search_enabled
          ? `Tavily search is on: ${status.credits_today} of ${status.daily_credits} credits used today, ${status.credits_month} of ${status.monthly_limit} this month. Each refresh uses one.`
          : "Tavily search is off. Set TAVILY_API_KEY where the app runs to turn it on."}
      </p>
      <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); run(async () => { await api("/settings", "PUT", { daily_credits: Number(cap ?? status.daily_credits) }); await loadStatus(); }, "Saved."); }}>
        <Labelled label="Daily credit limit"><input className="field" type="number" min="0" max="200" value={cap ?? status.daily_credits} onChange={(e) => setCap(e.target.value)} /></Labelled>
        <button className="btn">Save</button>
      </form>
      <div className="space-y-2 text-sm">
        <h3 className="font-medium">Google Alerts (free, optional)</h3>
        <p className="text-stone-600">Create each alert at <a className="underline" href="https://www.google.com/alerts" target="_blank" rel="noreferrer">google.com/alerts</a> with "As-it-happens" and "Deliver to: RSS feed", then paste the feed link below.</p>
        <ul className="space-y-1">{ALERTS.map((query) => (
          <li key={query} className="flex items-start gap-2">
            <code className="flex-1 rounded bg-stone-100 px-2 py-1 text-xs break-words">{query}</code>
            <button className="btn" onClick={() => run(() => navigator.clipboard.writeText(query), "Copied.")}>Copy</button>
          </li>
        ))}</ul>
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); run(async () => { await api("/feeds", "POST", { url }); setUrl(""); await load(); }, "Alert added."); }}>
          <input className="field" type="url" required placeholder="https://www.google.com/alerts/feeds/…" aria-label="Google Alerts RSS link" value={url} onChange={(e) => setUrl(e.target.value)} />
          <button className="btn">Add alert</button>
        </form>
        <ul>{feeds.map((feed) => (
          <li key={feed.id} className="flex items-center gap-2 py-1"><span className="flex-1 truncate">{feed.url}</span>
            <button className="underline" onClick={() => run(async () => { await api(`/feeds/${feed.id}`, "DELETE"); await load(); })}>Remove</button></li>
        ))}</ul>
      </div>
      <Message value={message} />
    </section>
  );
}
