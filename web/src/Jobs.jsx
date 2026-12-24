import { useCallback, useEffect, useState } from "react";
import { ago, api, pay } from "./api.js";

const REASONS = [["role", "Irrelevant role"], ["company", "Not the right company"], ["stale", "Stale listing"], ["other", "Other"]];
const STAGES = [["saved", "Saved"], ["shortlisted", "Shortlisted to apply"], ["applied", "Applied"]];
const ACTIONS = { saved: "Save", shortlisted: "Shortlist", applied: "Applied" };
const MODES = { remote: "Remote", hybrid: "Hybrid", onsite: "On-site" };
const SOURCES = { greenhouse: "Greenhouse", lever: "Lever", ashby: "Ashby", smartrecruiters: "SmartRecruiters", workday: "Workday", builtin: "Built In Vancouver" };
const EMPTY = {
  feed: "No open jobs match this profile right now. The next check runs within the hour.",
  tracker: "Nothing tracked yet. Save, shortlist or mark a job as applied from the feed.",
  archive: "Nothing here yet. Jobs move here when they pass your age limit or the company closes them.",
  dismissed: "You have not dismissed any jobs.",
};

export default function Jobs({ view, profileId, version, loadProfiles }) {
  const [jobs, setJobs] = useState(null);
  const [error, setError] = useState("");
  const [undo, setUndo] = useState(null);
  const [search, setSearch] = useState("");

  const load = useCallback(
    () => api(`/jobs?profile_id=${profileId}&view=${view}`).then(setJobs).catch((e) => setError(e.message)),
    [profileId, view],
  );
  useEffect(() => { load(); }, [load, version]);

  async function act(run) {
    setError("");
    try { await run(); await load(); } catch (e) { setError(e.message); }
  }
  const decide = (job, status, reason) => act(async () => {
    await api(`/jobs/${job.id}/decision`, "PUT", { profile_id: profileId, status, reason });
    setUndo(view === "tracker" && status !== "dismissed" ? null : { job, status, was: job.status && { status: job.status, reason: job.reason } });
  });
  const restore = (job, was) => act(async () => {
    if (was) await api(`/jobs/${job.id}/decision`, "PUT", { profile_id: profileId, ...was });
    else await api(`/jobs/${job.id}/decision?profile_id=${profileId}`, "DELETE");
    setUndo(null);
  });

  const skip = (company, on = true) => act(async () => {
    await api(`/profiles/${profileId}/skipped`, "PUT", { company, skip: on });
    await loadProfiles();
    setUndo(on ? { skipped: company } : null);
  });

  const text = search.trim().toLowerCase();
  const shown = (jobs || []).filter((j) => `${j.title} ${j.company} ${j.locations.join(" ")}`.toLowerCase().includes(text));
  const card = (job) => <Job key={job.id} {...{ job, view, decide, restore, skip, act, profileId }} />;

  return (
    <>
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <input className="field w-64!" type="search" placeholder="Filter by title, company or place" aria-label="Filter jobs" value={search} onChange={(e) => setSearch(e.target.value)} />
        <span className="mr-auto text-sm text-muted">{jobs && `${shown.length} job${shown.length === 1 ? "" : "s"}`}</span>
        <a className="btn" href={`/api/export.xlsx?profile_id=${profileId}`}>Export Excel</a>
        <a className="btn" href={`/api/export.csv?profile_id=${profileId}`}>Export CSV</a>
      </div>
      {error && <p role="alert" className="mb-4 rounded-md bg-danger-soft p-3 text-sm text-danger">{error}</p>}
      {undo && (
        <p role="status" className="mb-4 flex items-center gap-3 rounded-md border border-accent bg-soft px-4 py-2 text-sm">
          <span className="mr-auto">{undo.skipped ? `Skipping ${undo.skipped}. Change this in Settings.` : `${undo.job.title} at ${undo.job.company}: ${undo.status}`}</span>
          <button className="font-medium underline" onClick={() => (undo.skipped ? skip(undo.skipped, false) : restore(undo.job, undo.was))}>Undo</button>
        </p>
      )}
      {!jobs && !error && <p className="text-sm text-muted">Loading jobs…</p>}
      {jobs && !shown.length && <p className="panel text-sm text-muted">{text ? "No jobs match that filter." : EMPTY[view]}</p>}
      {view === "tracker" && shown.length > 0
        ? STAGES.map(([stage, label]) => {
          const inStage = shown.filter((j) => j.status === stage);
          return (
            <section key={stage} className="mb-8">
              <h2 className="mb-2 text-sm font-semibold text-muted">{label} ({inStage.length})</h2>
              <ul className="space-y-3">{inStage.map(card)}</ul>
            </section>
          );
        })
        : <ul className="space-y-3">{shown.map(card)}</ul>}
    </>
  );
}

function Job({ job, view, decide, restore, skip, act, profileId }) {
  const [dismissing, setDismissing] = useState(false);
  const [open, setOpen] = useState(false);
  const [notes, setNotes] = useState(job.notes);
  const [count, setCount] = useState(job.applicants ?? "");
  const linkedin = `https://www.linkedin.com/jobs/search/?keywords=${encodeURIComponent(`"${job.title}" ${job.company}`)}`;
  const places = job.locations.filter(Boolean);

  const saveCount = () => {
    const next = count === "" ? null : Number(count);
    if (next !== job.applicants) act(() => api(`/jobs/${job.id}/applicants`, "PUT", { count: next }));
  };
  const saveNotes = () => {
    if (notes !== job.notes) act(() => api(`/jobs/${job.id}/notes`, "PUT", { profile_id: profileId, notes }));
  };

  return (
    <li className="panel">
      <div className="flex items-start gap-4">
        <div className="min-w-0 flex-1">
          <h3 className="font-semibold">
            <a className="hover:underline" href={job.url} target="_blank" rel="noreferrer">{job.title}</a>
            {job.is_new && <span className="ml-2 rounded bg-warm px-1.5 py-0.5 text-xs font-medium text-on-warm">{job.posted_precision === "day" ? "Within about a day" : "Under 24 h"}</span>}
            {job.closed && <span className="ml-2 rounded bg-soft px-1.5 py-0.5 text-xs font-medium">Closed</span>}
          </h3>
          <p className="mt-0.5 text-sm">{job.company}</p>
          <p className="mt-1 text-sm text-muted">
            {places.slice(0, 2).join("; ") || "Location not listed"}{places.length > 2 && ` and ${places.length - 2} more`}
            {" · "}{MODES[job.mode] || "Work mode not listed"}{" · "}{pay(job.salaries)}
          </p>
          <p className="mt-1 text-sm text-muted">Posted {ago(job.posted_at, job.posted_precision)} on {SOURCES[job.source] || job.source}</p>
          {job.reasons.length > 0 && <p className="mt-1 text-sm text-muted">{job.reasons.join(", ")}</p>}
          {view === "dismissed" && <p className="mt-1 text-sm text-muted">Dismissed: {REASONS.find(([id]) => id === job.reason)?.[1]}</p>}
        </div>
        <div className="text-right" title="Fit score out of 100"><span className="text-2xl font-semibold text-score tabular-nums">{job.score}</span><span className="block text-xs text-muted">fit</span></div>
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <a className="btn-main" href={job.url} target="_blank" rel="noreferrer">Open listing</a>
        {view === "dismissed"
          ? <button className="btn" onClick={() => restore(job, job.notes ? { status: "saved" } : null)}>Restore</button>
          : <>
            {STAGES.filter(([id]) => id !== job.status).map(([id]) => <button key={id} className="btn" onClick={() => decide(job, id)}>{ACTIONS[id]}</button>)}
            <button className="btn" aria-expanded={dismissing} onClick={() => setDismissing(!dismissing)}>Dismiss</button>
            {view !== "tracker" && <button className="btn" onClick={() => skip(job.company)}>Skip company</button>}
          </>}
        {job.description && <button className="px-2 text-sm text-muted underline" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Hide description" : "Description"}</button>}
        <span className="ml-auto flex items-center gap-2 text-sm text-muted">
          <a className="underline" href={linkedin} target="_blank" rel="noreferrer">Check on LinkedIn</a>
          <input className="field w-28!" type="number" min="0" placeholder="Applicants" aria-label="LinkedIn applicant count" value={count}
            onChange={(e) => setCount(e.target.value)} onBlur={saveCount} onKeyDown={(e) => e.key === "Enter" && e.target.blur()} />
        </span>
      </div>
      {dismissing && (
        <div className="mt-3 flex flex-wrap items-center gap-2 rounded-md bg-soft p-3 text-sm">
          <span className="mr-1">Why?</span>
          {REASONS.map(([id, label]) => <button key={id} className="btn" onClick={() => decide(job, "dismissed", id)}>{label}</button>)}
          <span className="w-full text-muted">The first two lower similar jobs. The others only hide this one.</span>
        </div>
      )}
      {view === "tracker" && <textarea className="field mt-3" rows="2" placeholder="Notes" aria-label="Notes" value={notes} onChange={(e) => setNotes(e.target.value)} onBlur={saveNotes} />}
      {open && <p className="mt-3 max-h-80 overflow-y-auto whitespace-pre-line border-t border-line pt-3 text-sm leading-relaxed">{job.description}</p>}
    </li>
  );
}
