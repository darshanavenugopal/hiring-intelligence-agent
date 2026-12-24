import { useCallback, useEffect, useRef, useState } from "react";
import { ago, api } from "./api.js";
import Jobs from "./Jobs.jsx";
import Settings from "./Settings.jsx";

const TABS = [["feed", "Feed"], ["tracker", "Tracker"], ["archive", "Archive"], ["dismissed", "Dismissed"], ["settings", "Settings"]];

export default function App() {
  const [tab, setTab] = useState("feed");
  const [profiles, setProfiles] = useState(null);
  const [profileId, setProfileId] = useState(() => Number(localStorage.getItem("profile")) || null);
  const [status, setStatus] = useState(null);
  const [version, setVersion] = useState(0);
  const [error, setError] = useState("");
  const [theme, setTheme] = useState(document.documentElement.dataset.theme);
  const [requested, setRequested] = useState(false);
  const wasRunning = useRef(false);

  const loadProfiles = useCallback(async () => {
    const data = await api("/profiles");
    setProfiles(data);
    setProfileId((id) => (data.profiles.some((p) => p.id === id) ? id : data.profiles[0].id));
  }, []);

  const loadStatus = useCallback(async () => {
    const next = await api("/status");
    if (wasRunning.current && !next.running) setVersion((v) => v + 1);
    wasRunning.current = next.running;
    setStatus(next);
  }, []);

  useEffect(() => { loadProfiles().catch((e) => setError(e.message)); }, [loadProfiles]);
  useEffect(() => {
    const load = () => loadStatus().catch(() => {});
    load();
    const timer = setInterval(() => document.hidden || load(), status?.running ? 4000 : 30000);
    return () => clearInterval(timer);
  }, [loadStatus, status?.running]);
  useEffect(() => { if (profileId) localStorage.setItem("profile", profileId); }, [profileId]);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("theme", theme);
  }, [theme]);

  async function refreshNow() {
    setError("");
    wasRunning.current = true;
    setRequested(true);
    try { await api("/refresh", "POST"); } catch (e) { setError(e.message); }
    wasRunning.current = true;
    await loadStatus().catch(() => {});
    setRequested(false);
  }

  const last = status?.last_run;
  const checking = requested || status?.running;
  return (
    <div className="mx-auto max-w-5xl px-4 py-6">
      <header className="flex flex-wrap items-center gap-3">
        <h1 className="mr-auto text-xl font-semibold">Hiring intelligence agent</h1>
        {profiles && (
          <select aria-label="Search profile" className="field w-auto!" value={profileId ?? ""} onChange={(e) => setProfileId(Number(e.target.value))}>
            {profiles.profiles.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        )}
        <select aria-label="Theme" className="field w-auto!" value={theme} onChange={(e) => setTheme(e.target.value)}>
          <option value="dark">Dark</option>
          <option value="light">Light</option>
        </select>
        <button className="btn-main" onClick={refreshNow} disabled={!status || checking}>{checking ? "Checking boards…" : "Refresh now"}</button>
      </header>
      <p className="mt-1 text-sm text-muted" aria-live="polite">
        {checking ? "Checking every job board. New jobs appear when this finishes."
          : last?.finished_at ? `Checked ${last.boards_ok} boards ${ago(last.finished_at)}, ${last.new_jobs} new. New jobs appear only when you refresh.` : "Not checked yet."}
        {!checking && last?.boards_failed > 0 && ` ${last.boards_failed} could not be read.`}
        {!checking && last?.note && ` ${last.note}.`}
      </p>
      <nav className="mt-5 flex sm:gap-1 overflow-x-auto border-b border-line">
        {TABS.map(([id, label]) => (
          <button key={id} onClick={() => setTab(id)} aria-current={tab === id ? "page" : undefined}
            className={`border-b-2 px-2 sm:px-3 py-2 text-sm font-medium ${tab === id ? "border-accent text-link" : "border-transparent text-muted hover:text-ink"}`}>{label}</button>
        ))}
      </nav>
      {error && <p role="alert" className="mt-4 rounded-md bg-danger-soft p-3 text-sm text-danger">{error}</p>}
      <main className="mt-5">
        {profiles && profileId && (tab === "settings"
          ? <Settings key={profileId} {...{ profiles, profileId, setProfileId, loadProfiles, status, loadStatus }} />
          : <Jobs key={`${tab}-${profileId}`} view={tab} profileId={profileId} version={version} loadProfiles={loadProfiles} />)}
      </main>
    </div>
  );
}
