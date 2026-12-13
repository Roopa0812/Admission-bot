import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api.js";
import { useAuth } from "../auth.jsx";
import { useLoad } from "../hooks.js";
import { Alert, Badge, CopyButton, Loading, fmtDate } from "../ui.jsx";

function DomainCard({ d, base, onChange }) {
  const [result, setResult] = useState({ tone: "good", text: "" });
  const [busy, setBusy] = useState(false);

  async function verify() {
    setBusy(true);
    setResult({ tone: "good", text: "" });
    try {
      const r = await api(`${base}/domains/verify`, { method: "POST", body: { domain: d.domain } });
      setResult({ tone: r.verified ? "good" : "bad", text: r.detail });
      if (r.verified) onChange();
    } catch (e) {
      setResult({ tone: "bad", text: e.message });
    }
    setBusy(false);
  }

  return (
    <div className="card">
      <div className="row">
        <strong>{d.domain}</strong>
        <Badge tone={d.verified ? "good" : "warn"}>{d.verified ? "verified" : "not verified"}</Badge>
        {d.verified && <span className="muted">since {fmtDate(d.verified_at)}</span>}
      </div>
      {!d.verified && (
        <>
          <p>Prove you own this website with <strong>one</strong> of these:</p>
          <ol>
            <li>
              Create a file at <code>{d.instructions.file.url_path}</code> on your site containing exactly:{" "}
              <code>{d.token}</code> <CopyButton text={d.token} />
            </li>
            <li>
              Or add this tag to the <code>&lt;head&gt;</code> of your home page:{" "}
              <code>{d.instructions.meta_tag}</code> <CopyButton text={d.instructions.meta_tag} />
            </li>
          </ol>
          <button className="btn btn-primary" disabled={busy} onClick={verify}>
            {busy ? "Checking…" : "Check now"}
          </button>
        </>
      )}
      <Alert tone={result.tone}>{result.text}</Alert>
    </div>
  );
}

export default function Websites() {
  const { tenant } = useAuth();
  const base = `/api/v1/admin/${tenant.slug}`;
  const domains = useLoad(() => api(`${base}/domains`), [base]);
  const [domain, setDomain] = useState("");
  const [domainMsg, setDomainMsg] = useState("");
  const [form, setForm] = useState({ url: "", name: "", max_pages: 50, refresh_hours: 24 });
  const [crawl, setCrawl] = useState({ tone: "good", text: "" });
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });

  async function addDomain(e) {
    e.preventDefault();
    setDomainMsg("");
    try {
      await api(`${base}/domains`, { method: "POST", body: { domain } });
      setDomain("");
      domains.reload();
    } catch (err) {
      setDomainMsg(err.message);
    }
  }

  async function addWebsite(e) {
    e.preventDefault();
    setCrawl({ tone: "good", text: "" });
    try {
      await api(`${base}/sources/website`, {
        method: "POST",
        body: {
          url: form.url.trim(),
          name: form.name.trim() || null,
          max_pages: Number(form.max_pages),
          refresh_hours: Number(form.refresh_hours),
        },
      });
      setCrawl({ tone: "good", text: "Crawl started. Follow its progress on the Sources page." });
      setForm({ ...form, url: "", name: "" });
    } catch (err) {
      setCrawl({ tone: "bad", text: err.message });
    }
  }

  return (
    <section>
      <h1>Websites</h1>
      <p className="muted">
        The bot can learn from your public website. We only crawl sites you have proven you own, follow
        robots.txt, and never read private or &quot;noindex&quot; pages.
      </p>

      <h2>1. Your domains</h2>
      <form className="row" onSubmit={addDomain}>
        <input placeholder="www.yourcollege.edu" value={domain} required
          onChange={(e) => setDomain(e.target.value)} />
        <button className="btn">Add domain</button>
      </form>
      <Alert>{domainMsg}</Alert>
      <Alert>{domains.error}</Alert>
      {domains.loading && <Loading />}
      {(domains.data || []).map((d) => (
        <DomainCard key={d.domain} d={d} base={base} onChange={domains.reload} />
      ))}

      <h2>2. Add a website to the knowledge base</h2>
      <form className="card form" onSubmit={addWebsite}>
        <label>
          Start address
          <input placeholder="https://www.yourcollege.edu/admissions" required value={form.url}
            onChange={set("url")} />
        </label>
        <label>
          Name (optional)
          <input value={form.name} onChange={set("name")} />
        </label>
        <div className="row">
          <label>
            Max pages
            <input type="number" min="1" max="1000" value={form.max_pages} onChange={set("max_pages")} />
          </label>
          <label>
            Refresh every (hours, 0 = manual)
            <input type="number" min="0" max="720" value={form.refresh_hours}
              onChange={set("refresh_hours")} />
          </label>
        </div>
        <Alert tone={crawl.tone}>{crawl.text}</Alert>
        <button className="btn btn-primary">Start crawling</button>{" "}
        <Link to="/sources">See sources</Link>
      </form>
    </section>
  );
}
