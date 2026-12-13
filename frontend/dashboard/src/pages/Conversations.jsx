import { useState } from "react";
import { api } from "../api.js";
import { useAuth } from "../auth.jsx";
import { useLoad } from "../hooks.js";
import { Alert, Badge, Loading, fmtDate, safeUrl } from "../ui.jsx";

function Transcript({ base, id }) {
  const { data, error, loading } = useLoad(() => api(`${base}/conversations/${id}`), [base, id]);
  if (loading) return <Loading what="Loading conversation" />;
  return (
    <div className="transcript">
      <Alert>{error}</Alert>
      {(data || []).map((m, i) => (
        <div key={i} className={`bubble bubble-${m.role}`}>
          <div className="bubble-meta">
            {m.role === "user" ? "Applicant" : "Bot"} · {fmtDate(m.created_at)}
            {m.confidence != null && ` · confidence ${m.confidence.toFixed(2)}`}
          </div>
          <div>{m.content}</div>
          {m.sources?.length > 0 && (
            <ul className="sources">
              {m.sources.map((s, j) => (
                <li key={j}>
                  [{s.n}] {safeUrl(s.url) ? (
                    <a href={s.url} target="_blank" rel="noopener noreferrer">{s.source}</a>
                  ) : s.source}
                  {s.section ? ` › ${s.section}` : ""}
                </li>
              ))}
            </ul>
          )}
        </div>
      ))}
    </div>
  );
}

export default function Conversations() {
  const { tenant } = useAuth();
  const base = `/api/v1/admin/${tenant.slug}`;
  const [onlyEscalated, setOnlyEscalated] = useState(false);
  const [open, setOpen] = useState(null);
  const q = onlyEscalated ? "?escalated=true" : "";
  const { data, error, loading, reload } = useLoad(() => api(`${base}/conversations${q}`), [base, q]);

  return (
    <section>
      <header className="page-head">
        <h1>Conversations</h1>
        <button className="btn" onClick={reload}>Refresh</button>
      </header>
      <label className="check">
        <input type="checkbox" checked={onlyEscalated} onChange={(e) => setOnlyEscalated(e.target.checked)} />
        Only conversations that asked for a person
      </label>
      <Alert>{error}</Alert>
      {loading && <Loading />}
      {data && data.length === 0 && <p className="card">No conversations yet.</p>}
      <div className="split">
        <div>
          {(data || []).map((c) => (
            <button key={c.id} className={`conv ${open === c.id ? "active" : ""}`} onClick={() => setOpen(c.id)}>
              <strong>{c.first_question || "(no question)"}</strong>
              <span className="muted">
                {c.message_count} messages · {fmtDate(c.last_active_at)}
              </span>
              {c.escalated && (
                <Badge tone="warn">
                  wants a person{c.handoff?.contact ? `: ${c.handoff.contact}` : ""}
                </Badge>
              )}
            </button>
          ))}
        </div>
        <div>{open ? <Transcript base={base} id={open} /> : <p className="muted">Select a conversation.</p>}</div>
      </div>
    </section>
  );
}
