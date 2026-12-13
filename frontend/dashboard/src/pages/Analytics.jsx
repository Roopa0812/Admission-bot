import { useState } from "react";
import { api } from "../api.js";
import { useAuth } from "../auth.jsx";
import { useLoad } from "../hooks.js";
import { Alert, Loading } from "../ui.jsx";

const RANGES = [7, 30, 90];

const REASONS = {
  no_relevant_context: "Nothing relevant in the knowledge base",
  model_declined: "Documents did not contain the answer",
  llm_error: "The language model had an error",
  user_requested_human: "Asked to talk to a person",
  unknown: "Reason not recorded",
};

const pct = (n, total) => (total ? Math.round((n / total) * 100) : 0);

function Stat({ label, value, total }) {
  return (
    <div className="card stat">
      <span className="muted">{label}</span>
      <strong>{value}</strong>
      {total !== undefined && <span className="muted">{pct(value, total)}% of questions</span>}
    </div>
  );
}

export default function Analytics() {
  const { tenant } = useAuth();
  const base = `/api/v1/admin/${tenant.slug}`;
  const [days, setDays] = useState(30);
  const { data, error, loading, reload } = useLoad(
    () => api(`${base}/analytics?days=${days}`),
    [base, days],
  );
  const total = data ? data.total_questions : 0;
  const topics = data ? data.by_topic.filter((t) => t.count > 0) : [];
  const top = topics.reduce((m, t) => Math.max(m, t.count), 0);

  return (
    <section>
      <header className="page-head">
        <h1>Analytics</h1>
        <button className="btn" onClick={reload}>Refresh</button>
      </header>
      <div className="range" role="group" aria-label="Time range">
        {RANGES.map((d) => (
          <button
            key={d}
            className={d === days ? "btn btn-primary" : "btn"}
            aria-pressed={d === days}
            onClick={() => setDays(d)}
          >
            Last {d} days
          </button>
        ))}
      </div>
      <Alert>{error}</Alert>
      {loading && !data && <Loading />}
      {data && total === 0 && (
        <p className="card">No questions in the last {data.days} days.</p>
      )}
      {data && total > 0 && (
        <>
          <div className="stats">
            <Stat label="Questions" value={total} />
            <Stat label="Answered from the database" value={data.by_source.database} total={total} />
            <Stat label="Answered from documents" value={data.by_source.documents} total={total} />
            <Stat label="Not answered" value={data.by_source.not_answered} total={total} />
          </div>

          <h2>Questions by topic</h2>
          <ul className="bars" aria-label="Questions by topic">
            {topics.map((t) => (
              <li key={t.topic}>
                <span className="bar-label">{t.label}</span>
                <span className="bar-track">
                  <span className="bar-fill" style={{ width: `${pct(t.count, top)}%` }} />
                </span>
                <span className="bar-count">{t.count}</span>
              </li>
            ))}
          </ul>

          <h2>Why questions were not answered</h2>
          {data.unanswered_by_reason.length === 0 ? (
            <p className="card">Every question in this period was answered.</p>
          ) : (
            <table>
              <thead><tr><th>Reason</th><th>Questions</th></tr></thead>
              <tbody>
                {data.unanswered_by_reason.map((r) => (
                  <tr key={r.reason}>
                    <td>{REASONS[r.reason] || r.reason}</td>
                    <td>{r.count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {data.truncated && (
            <Alert tone="warn">Very many chats: only the newest part was counted.</Alert>
          )}
        </>
      )}
      <p className="muted notice-box">
        Topics come from simple keyword rules (English and Hindi), so they are a good guide, not
        exact. Only chats that are still stored are counted, so deleted old chats are missing.
      </p>
    </section>
  );
}
