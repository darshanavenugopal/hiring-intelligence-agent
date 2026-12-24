import { useState } from "react";
import { api } from "./api.js";
import { Labelled, Message, TAGS } from "./shared.jsx";
import { Boards, Discovery } from "./Sources.jsx";

const lines = (text) => text.split("\n").map((s) => s.trim()).filter(Boolean);

function toForm(config) {
  return {
    ...config,
    titles: config.titles.join("\n"),
    exclude_words: config.exclude_words.join("\n"),
    locations: config.locations.join("\n"),
    skip_companies: config.skip_companies.join("\n"),
    remote_regions: config.remote_regions.join("\n"),
  };
}

function toConfig(form) {
  return {
    ...form,
    titles: lines(form.titles), exclude_words: lines(form.exclude_words),
    locations: lines(form.locations), remote_regions: lines(form.remote_regions), skip_companies: lines(form.skip_companies),
    salary: Object.fromEntries(Object.entries(form.salary).map(([c, range]) => [c, range.map(Number)])),
    max_age_days: Number(form.max_age_days), applicant_limit: Number(form.applicant_limit),
  };
}

export default function Settings(props) {
  return (
    <div className="space-y-6">
      <ProfileForm {...props} />
      <Boards />
      <Discovery {...props} />
    </div>
  );
}

function ProfileForm({ profiles, profileId, setProfileId, loadProfiles }) {
  const profile = profiles.profiles.find((p) => p.id === profileId);
  const [name, setName] = useState(profile.name);
  const [form, setForm] = useState(() => toForm(profile.config));
  const [message, setMessage] = useState(null);
  const set = (key) => (e) => setForm({ ...form, [key]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  const setSalary = (currency, index) => (e) => {
    const range = [...form.salary[currency]];
    range[index] = e.target.value;
    setForm({ ...form, salary: { ...form.salary, [currency]: range } });
  };
  const run = (task, text) => async () => {
    try { await task(); setMessage(text && { text }); } catch (e) { setMessage({ error: true, text: e.message }); }
  };
  const save = run(async () => {
    await api(`/profiles/${profileId}`, "PUT", { name, config: toConfig(form) });
    await loadProfiles();
  }, "Saved. New titles are picked up at the next refresh.");
  const copy = run(async () => {
    const { id } = await api("/profiles", "POST", { name: `${name} copy`, config: toConfig(form) });
    await loadProfiles();
    setProfileId(id);
  });
  const remove = run(async () => {
    if (!window.confirm(`Delete "${profile.name}" and its tracker?`)) return;
    await api(`/profiles/${profileId}`, "DELETE");
    await loadProfiles();
  });
  const industries = [...form.industries, ...Object.keys(TAGS).filter((t) => !form.industries.includes(t))];
  const promote = (tag) => setForm({ ...form, industries: [tag, ...industries.filter((t) => t !== tag)] });

  return (
    <section className="panel space-y-4">
      <h2 className="font-semibold">Search profile</h2>
      <Labelled label="Name"><input className="field" value={name} onChange={(e) => setName(e.target.value)} /></Labelled>
      <div className="grid gap-4 sm:grid-cols-2">
        <Labelled label="Job titles" hint="One per line, most wanted first."><textarea className="field" rows="9" value={form.titles} onChange={set("titles")} /></Labelled>
        <Labelled label="Skip titles containing" hint="One word per line."><textarea className="field" rows="9" value={form.exclude_words} onChange={set("exclude_words")} /></Labelled>
        <Labelled label="Preferred locations" hint="Any work mode. Ranked highest."><textarea className="field" rows="3" value={form.locations} onChange={set("locations")} /></Labelled>
        <Labelled label="Remote from" hint="Countries where remote jobs count."><textarea className="field" rows="3" value={form.remote_regions} onChange={set("remote_regions")} /></Labelled>
        <Labelled label="Companies to skip" hint="One full name per line, as shown on the listing. Jobs you track stay in Tracker."><textarea className="field" rows="4" value={form.skip_companies} onChange={set("skip_companies")} /></Labelled>
        {["CAD", "USD"].map((currency) => (
          <fieldset key={currency} className="text-sm">
            <legend className="font-medium">Yearly salary, {currency}</legend>
            <div className="mt-1 flex items-center gap-2">
              <input className="field" type="number" min="0" aria-label={`Minimum ${currency}`} value={form.salary[currency][0]} onChange={setSalary(currency, 0)} />
              to
              <input className="field" type="number" min="0" aria-label={`Maximum ${currency}`} value={form.salary[currency][1]} onChange={setSalary(currency, 1)} />
            </div>
          </fieldset>
        ))}
        <Labelled label="Archive after (days)"><input className="field" type="number" min="1" max="30" value={form.max_age_days} onChange={set("max_age_days")} /></Labelled>
        <Labelled label="Rank lower above this many LinkedIn applicants"><input className="field" type="number" min="0" value={form.applicant_limit} onChange={set("applicant_limit")} /></Labelled>
      </div>
      <div className="text-sm">
        <p className="font-medium">Industry order</p>
        <ol className="mt-1 space-y-1">{industries.map((tag, i) => (
          <li key={tag}>{i + 1}. {TAGS[tag]}{i > 0 && <button className="ml-2 text-link underline" onClick={() => promote(tag)}>Move to top</button>}</li>
        ))}</ol>
      </div>
      <label className="flex gap-2 text-sm"><input type="checkbox" checked={form.include_unlisted_salary} onChange={set("include_unlisted_salary")} />Show jobs with no listed salary</label>
      <label className="flex gap-2 text-sm"><input type="checkbox" checked={form.require_canada_presence} onChange={set("require_canada_presence")} />US remote jobs only when the company also hires in Canada</label>
      <div className="flex flex-wrap items-center gap-2">
        <button className="btn-main" onClick={save}>Save profile</button>
        <button className="btn" onClick={copy}>Duplicate</button>
        <button className="btn" onClick={remove} disabled={profiles.profiles.length === 1}>Delete</button>
        <Message value={message} />
      </div>
    </section>
  );
}
