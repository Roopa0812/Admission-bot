import { useState } from "react";
import { api, apiDownload, saveBlob } from "../api.js";
import { useAuth } from "../auth.jsx";
import { useLoad } from "../hooks.js";
import { Alert, Badge, ConfirmButton, Loading, fmtDate } from "../ui.jsx";

const STATUS = {
  new: ["New", "warn"],
  in_review: ["In review", "neutral"],
  needs_info: ["Needs info", "bad"],
  done: ["Done", "good"],
};
const StatusPill = ({ status }) => {
  const [label, tone] = STATUS[status] || [status, "neutral"];
  return <Badge tone={tone}>{label}</Badge>;
};

function Detail({ base, id, canDelete, onChanged, onDeleted }) {
  const { data, error, loading, reload } = useLoad(() => api(`${base}/applications/${id}`), [base, id]);
  const [note, setNote] = useState(null); // null = not edited yet
  const [msg, setMsg] = useState({ tone: "good", text: "" });
  if (loading) return <Loading what="Loading application" />;
  if (!data) return <Alert>{error}</Alert>;
  const noteValue = note ?? data.staff_note ?? "";

  async function patch(body, done) {
    setMsg({ tone: "good", text: "" });
    try {
      await api(`${base}/applications/${id}`, { method: "PATCH", body });
      setMsg({ tone: "good", text: done });
      reload();
      onChanged();
    } catch (e) {
      setMsg({ tone: "bad", text: e.message });
    }
  }
  async function remove() {
    try {
      await api(`${base}/applications/${id}`, { method: "DELETE" });
      onDeleted();
    } catch (e) {
      setMsg({ tone: "bad", text: e.message });
    }
  }

  return (
    <div className="card">
      <div className="row">
        <h2 style={{ margin: 0 }}>{data.name || data.ref}</h2>
        <StatusPill status={data.status} />
        <span className="muted">{data.ref}</span>
      </div>
      <p className="muted">
        Submitted {fmtDate(data.submitted_at)} · deleted automatically on {fmtDate(data.expires_at)}
      </p>
      <label>
        Review status{" "}
        <select
          aria-label="Review status"
          value={data.status}
          onChange={(e) => patch({ status: e.target.value }, "Status updated.")}
        >
          {Object.entries(STATUS).map(([value, [label]]) => (
            <option key={value} value={value}>{label}</option>
          ))}
        </select>
      </label>
      <Alert tone={msg.tone}>{msg.text}</Alert>

      {data.steps.map((step) => (
        <section key={step.title}>
          <h3>{step.title}</h3>
          <dl className="kv">
            {step.fields.map((f) => (
              <div key={f.key} style={{ display: "contents" }}>
                <dt>{f.label}</dt>
                <dd>{f.type === "checkbox" ? (f.value ? "Yes" : "No") : f.value || "—"}</dd>
              </div>
            ))}
          </dl>
        </section>
      ))}

      {data.documents.length > 0 && (
        <section>
          <h3>Documents (ticked by the applicant, not verified)</h3>
          <ul className="doc-list">
            {data.documents.map((d) => (
              <li key={d.key}>
                {d.have ? "✔" : "○"} {d.label}{" "}
                <Badge tone={d.required ? "warn" : "neutral"}>{d.required ? "required" : "optional"}</Badge>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section>
        <h3>Staff note</h3>
        <textarea
          aria-label="Staff note"
          rows={3}
          maxLength={1000}
          value={noteValue}
          onChange={(e) => setNote(e.target.value)}
          style={{ width: "100%" }}
        />
        <div className="row">
          <button className="btn btn-small" onClick={() => patch({ staff_note: noteValue }, "Note saved.")}>
            Save note
          </button>
          <span className="muted">Visible to staff only. Do not put sensitive details here.</span>
        </div>
      </section>

      <p className="muted">
        Consent given {fmtDate(data.consent_at)} (wording version {data.consent_version}).
      </p>
      {data.consent_text && (
        <details>
          <summary>Consent text the applicant accepted</summary>
          <p>{data.consent_text}</p>
        </details>
      )}
      {canDelete && (
        <p>
          <ConfirmButton label="Delete this application now" onConfirm={remove} />
        </p>
      )}
    </div>
  );
}

export default function Applications() {
  const { tenant, can } = useAuth();
  const base = `/api/v1/admin/${tenant.slug}`;
  const [status, setStatus] = useState("");
  const [typed, setTyped] = useState("");
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(null);
  const [exportError, setExportError] = useState("");
  const params = new URLSearchParams();
  if (status) params.set("status", status);
  if (q) params.set("q", q);
  const qs = params.toString() ? `?${params}` : "";
  const { data, error, loading, reload } = useLoad(() => api(`${base}/applications${qs}`), [base, qs]);

  async function exportCsv() {
    setExportError("");
    try {
      const { blob, filename } = await apiDownload(`${base}/applications/export.csv`, "applications.csv");
      saveBlob(blob, filename);
    } catch (e) {
      setExportError(e.message);
    }
  }

  return (
    <section>
      <header className="page-head">
        <h1>Applications</h1>
        <div className="row">
          <button className="btn" onClick={reload}>Refresh</button>
          {can("admin") && <button className="btn" onClick={exportCsv}>Download CSV</button>}
        </div>
      </header>
      <Alert>{exportError}</Alert>
      <Alert>{error}</Alert>
      {data && (
        <div className="statline">
          {Object.entries(STATUS).map(([value, [label, tone]]) => (
            <Badge key={value} tone={tone}>{label}: {data.counts[value] ?? 0}</Badge>
          ))}
          {data.open_drafts > 0 && (
            <span className="muted">
              {data.open_drafts} unfinished draft{data.open_drafts === 1 ? "" : "s"} (private to the applicant,
              deleted automatically)
            </span>
          )}
        </div>
      )}
      <form
        className="filters"
        onSubmit={(e) => {
          e.preventDefault();
          setQ(typed.trim());
        }}
      >
        <label>
          Status
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">All</option>
            {Object.entries(STATUS).map(([value, [label]]) => (
              <option key={value} value={value}>{label}</option>
            ))}
          </select>
        </label>
        <label>
          Search name, email, phone or reference
          <input value={typed} onChange={(e) => setTyped(e.target.value)} maxLength={100} />
        </label>
        <button className="btn" type="submit">Search</button>
      </form>
      {loading && <Loading />}
      {data && data.items.length === 0 && (
        <p className="card">No applications yet. Open the form under “Application form” so visitors can apply.</p>
      )}
      <div className="split">
        <div>
          {(data?.items || []).map((a) => (
            <button key={a.id} className={`conv ${open === a.id ? "active" : ""}`} onClick={() => setOpen(a.id)}>
              <strong>{a.name || a.ref}</strong>
              <span className="muted">
                {[a.email, a.phone].filter(Boolean).join(" · ") || a.ref} · {fmtDate(a.submitted_at)}
              </span>
              <span>
                <StatusPill status={a.status} />{" "}
                <span className="muted">
                  {a.documents_ready}/{a.documents_total} documents
                </span>
              </span>
            </button>
          ))}
        </div>
        <div>
          {open && (
            <Detail
              key={open}
              base={base}
              id={open}
              canDelete={can("admin")}
              onChanged={reload}
              onDeleted={() => {
                setOpen(null);
                reload();
              }}
            />
          )}
        </div>
      </div>
    </section>
  );
}
