import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { useAuth } from "../auth.jsx";
import { useLoad } from "../hooks.js";
import { Alert, ConfirmButton, Loading, StatusBadge, fmtDate, safeUrl } from "../ui.jsx";

function Report({ report }) {
  if (!report) return null;
  const skipped = Object.entries(report.skipped || {});
  return (
    <details className="report">
      <summary>
        Last crawl: {report.indexed ?? 0} pages indexed, {report.changed ?? 0} changed,{" "}
        {report.removed ?? 0} removed
      </summary>
      <ul>
        <li>Fetched {report.fetched ?? 0} pages, {report.unchanged ?? 0} unchanged</li>
        {skipped.map(([reason, n]) => (
          <li key={reason}>
            Skipped ({reason.replaceAll("_", " ")}): {n}
          </li>
        ))}
        {(report.errors || []).map((e, i) => (
          <li key={i} className="bad-text">{e}</li>
        ))}
      </ul>
    </details>
  );
}

export default function Sources() {
  const { tenant, can } = useAuth();
  const base = `/api/v1/admin/${tenant.slug}`;
  const { data, error, loading, reload } = useLoad(() => api(`${base}/sources`), [base]);
  const [message, setMessage] = useState({ tone: "good", text: "" });
  const [uploading, setUploading] = useState(false);
  const fileInput = useRef(null);
  const isAdmin = can("admin");

  const working = (data || []).some((s) => s.status === "pending" || s.status === "processing");
  useEffect(() => {
    if (!working) return undefined;
    const id = setInterval(reload, 3000); // follow processing without a manual refresh
    return () => clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [working]);

  async function act(fn, okText) {
    setMessage({ tone: "good", text: "" });
    try {
      await fn();
      if (okText) setMessage({ tone: "good", text: okText });
    } catch (e) {
      setMessage({ tone: "bad", text: e.message });
    }
    reload();
  }

  async function upload(e) {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    const form = new FormData();
    form.append("file", file);
    await act(
      () => api(`${base}/sources/upload`, { method: "POST", form }),
      `Uploaded ${file.name}. It is being processed.`,
    );
    setUploading(false);
    if (fileInput.current) fileInput.current.value = "";
  }

  return (
    <section>
      <header className="page-head">
        <h1>Knowledge sources</h1>
        {isAdmin && (
          <label className="btn btn-primary">
            {uploading ? "Uploading…" : "Upload document"}
            <input ref={fileInput} type="file" hidden disabled={uploading}
              accept=".pdf,.docx,.txt,.md,.csv" onChange={upload} />
          </label>
        )}
      </header>
      <p className="muted">
        The bot answers only from these. PDF, Word, text, Markdown and CSV files, or a verified website
        (Websites page).
      </p>
      <Alert tone={message.tone}>{message.text}</Alert>
      <Alert>{error}</Alert>
      {loading && <Loading />}
      {data && data.length === 0 && <p className="card">No sources yet. Upload a document to start.</p>}
      {data && data.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Name</th><th>Type</th><th>Status</th><th>Chunks</th><th>Last synced</th><th />
            </tr>
          </thead>
          <tbody>
            {data.map((s) => (
              <tr key={s.id}>
                <td>
                  <strong>{s.name}</strong>
                  {safeUrl(s.url) && (
                    <div><a href={s.url} target="_blank" rel="noopener noreferrer">{s.url}</a></div>
                  )}
                  {s.error && <div className="bad-text">{s.error}</div>}
                  <Report report={s.report} />
                </td>
                <td>{s.type}{s.type === "website" && s.page_count != null ? ` (${s.page_count} pages)` : ""}</td>
                <td><StatusBadge status={s.status} /></td>
                <td>{s.chunk_count ?? "—"}</td>
                <td>{fmtDate(s.last_synced_at)}</td>
                <td className="actions">
                  {isAdmin && s.type === "website" && (
                    <button className="btn btn-small" disabled={s.status === "processing"}
                      onClick={() => act(() => api(`${base}/sources/${s.id}/resync`, { method: "POST" }), "Re-crawl started.")}>
                      Re-crawl
                    </button>
                  )}{" "}
                  {isAdmin && (
                    <ConfirmButton label="Delete"
                      onConfirm={() => act(() => api(`${base}/sources/${s.id}`, { method: "DELETE" }), `Deleted ${s.name}.`)} />
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
