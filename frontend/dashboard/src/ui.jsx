import { useState } from "react";

export function Badge({ tone = "neutral", children }) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}

const STATUS_TONE = { ready: "good", failed: "bad", pending: "warn", processing: "warn" };
export const StatusBadge = ({ status }) => (
  <Badge tone={STATUS_TONE[status] || "neutral"}>{status}</Badge>
);

export function Alert({ tone = "bad", children }) {
  if (!children) return null;
  return (
    <div className={`alert alert-${tone}`} role={tone === "bad" ? "alert" : "status"}>
      {children}
    </div>
  );
}

export function Loading({ what = "Loading" }) {
  return <p className="muted">{what}…</p>;
}

/** Two-step confirmation without a browser popup: Delete -> "Sure? Yes / No". */
export function ConfirmButton({ label, onConfirm, disabled }) {
  const [asking, setAsking] = useState(false);
  if (!asking) {
    return (
      <button type="button" className="btn btn-danger btn-small" disabled={disabled} onClick={() => setAsking(true)}>
        {label}
      </button>
    );
  }
  return (
    <span className="confirm">
      Sure?{" "}
      <button
        type="button"
        className="btn btn-danger btn-small"
        onClick={() => {
          setAsking(false);
          onConfirm();
        }}
      >
        Yes
      </button>{" "}
      <button type="button" className="btn btn-small" onClick={() => setAsking(false)}>
        No
      </button>
    </span>
  );
}

export function CopyButton({ text, label = "Copy" }) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button"
      className="btn btn-small"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setDone(true);
          setTimeout(() => setDone(false), 1500);
        } catch {
          /* clipboard blocked: the text is visible, the user can select it */
        }
      }}
    >
      {done ? "Copied" : label}
    </button>
  );
}

export const fmtDate = (iso) => (iso ? new Date(iso).toLocaleString() : "—");

/** Only http(s) links are rendered as links (a source URL must never become javascript:). */
export const safeUrl = (u) => (typeof u === "string" && /^https?:\/\//i.test(u) ? u : null);
