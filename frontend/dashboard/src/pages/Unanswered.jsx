import { api } from "../api.js";
import { useAuth } from "../auth.jsx";
import { useLoad } from "../hooks.js";
import { Alert, Loading, fmtDate } from "../ui.jsx";

const REASONS = {
  no_relevant_context: "Nothing relevant in the knowledge base",
  model_declined: "Documents did not contain the answer",
  llm_error: "The language model had an error",
  user_requested_human: "Asked to talk to a person",
};

export default function Unanswered() {
  const { tenant } = useAuth();
  const base = `/api/v1/admin/${tenant.slug}`;
  const { data, error, loading, reload } = useLoad(() => api(`${base}/unanswered`), [base]);
  return (
    <section>
      <header className="page-head">
        <h1>Unanswered questions</h1>
        <button className="btn" onClick={reload}>Refresh</button>
      </header>
      <p className="muted">
        Questions the bot declined to answer. Each one is a gap: upload a document or crawl a page that
        covers it.
      </p>
      <Alert>{error}</Alert>
      {loading && <Loading />}
      {data && data.length === 0 && <p className="card">Nothing here. The bot answered everything so far.</p>}
      {data && data.length > 0 && (
        <table>
          <thead><tr><th>Question</th><th>Why</th><th>When</th></tr></thead>
          <tbody>
            {data.map((u, i) => (
              <tr key={i}>
                <td>{u.question}</td>
                <td>{REASONS[u.reason] || u.reason || "—"}</td>
                <td>{fmtDate(u.at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
