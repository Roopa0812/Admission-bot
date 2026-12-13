import { useState } from "react";
import { api } from "../api.js";
import { useAuth } from "../auth.jsx";
import { useLoad } from "../hooks.js";
import { Alert, Badge, ConfirmButton, Loading, fmtDate } from "../ui.jsx";

export default function Users() {
  const { tenant, user: me, can } = useAuth();
  const base = `/api/v1/admin/${tenant.slug}/users`;
  const { data, error, loading, reload } = useLoad(() => api(base), [base]);
  const isOwner = can("owner");
  const roles = isOwner ? ["staff", "admin", "owner"] : ["staff"];
  const [form, setForm] = useState({ email: "", password: "", role: "staff" });
  const [msg, setMsg] = useState({ tone: "good", text: "" });

  async function act(fn, okText) {
    setMsg({ tone: "good", text: "" });
    try {
      await fn();
      if (okText) setMsg({ tone: "good", text: okText });
    } catch (e) {
      setMsg({ tone: "bad", text: e.message });
    }
    reload();
  }

  async function create(e) {
    e.preventDefault();
    await act(
      () => api(base, { method: "POST", body: form }),
      `Created ${form.email.trim().toLowerCase()}. Share the password with them securely.`,
    );
    setForm({ email: "", password: "", role: form.role });
  }

  // An admin may only manage staff; an owner may manage everyone. The server enforces this too.
  const manageable = (u) => u.id !== me.id && (isOwner || u.role === "staff");

  return (
    <section>
      <h1>Staff accounts</h1>
      <Alert tone={msg.tone}>{msg.text}</Alert>
      <Alert>{error}</Alert>
      {loading && <Loading />}
      {data && (
        <table>
          <thead><tr><th>Email</th><th>Role</th><th>Status</th><th>Created</th><th /></tr></thead>
          <tbody>
            {data.map((u) => (
              <tr key={u.id}>
                <td>{u.email}{u.id === me.id && " (you)"}</td>
                <td>
                  {manageable(u) && isOwner ? (
                    <select value={u.role} aria-label={`Role of ${u.email}`}
                      onChange={(e) => act(() => api(`${base}/${u.id}`, { method: "PATCH", body: { role: e.target.value } }))}>
                      {["staff", "admin", "owner"].map((r) => <option key={r}>{r}</option>)}
                    </select>
                  ) : u.role}
                </td>
                <td><Badge tone={u.is_active ? "good" : "bad"}>{u.is_active ? "active" : "disabled"}</Badge></td>
                <td>{fmtDate(u.created_at)}</td>
                <td className="actions">
                  {manageable(u) && (
                    <>
                      <button className="btn btn-small"
                        onClick={() => act(() => api(`${base}/${u.id}`, { method: "PATCH", body: { is_active: !u.is_active } }))}>
                        {u.is_active ? "Disable" : "Enable"}
                      </button>{" "}
                      <ConfirmButton label="Delete"
                        onConfirm={() => act(() => api(`${base}/${u.id}`, { method: "DELETE" }), `Deleted ${u.email}.`)} />
                    </>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h2>Add a person</h2>
      <form className="card form" onSubmit={create}>
        <label>
          Email
          <input type="email" required value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
        </label>
        <label>
          Temporary password (at least 10 characters)
          <input type="password" required autoComplete="new-password" value={form.password}
            onChange={(e) => setForm({ ...form, password: e.target.value })} />
        </label>
        <label>
          Role
          <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
            {roles.map((r) => <option key={r}>{r}</option>)}
          </select>
        </label>
        <button className="btn btn-primary">Create account</button>
      </form>
      <p className="muted">
        Staff can read conversations and sources. Admins can also upload, crawl websites and change
        settings. Owners can also manage admins and owners.
      </p>
    </section>
  );
}
