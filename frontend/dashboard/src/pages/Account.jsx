import { useState } from "react";
import { useAuth } from "../auth.jsx";
import { Alert } from "../ui.jsx";

export default function Account() {
  const { user, changePassword } = useAuth();
  const [f, setF] = useState({ current: "", next: "", again: "" });
  const [msg, setMsg] = useState({ tone: "good", text: "" });

  async function submit(e) {
    e.preventDefault();
    if (f.next !== f.again) {
      setMsg({ tone: "bad", text: "The two new passwords differ." });
      return;
    }
    try {
      await changePassword(f.current, f.next);
      setF({ current: "", next: "", again: "" });
      setMsg({ tone: "good", text: "Password changed. Other devices were signed out." });
    } catch (err) {
      setMsg({ tone: "bad", text: err.message });
    }
  }

  return (
    <section>
      <h1>My account</h1>
      <p>Signed in as <strong>{user.email}</strong> ({user.role})</p>
      <form className="card form" onSubmit={submit}>
        <h2>Change password</h2>
        <label>
          Current password
          <input type="password" autoComplete="current-password" required value={f.current}
            onChange={(e) => setF({ ...f, current: e.target.value })} />
        </label>
        <label>
          New password (at least 10 characters, not your email)
          <input type="password" autoComplete="new-password" required value={f.next}
            onChange={(e) => setF({ ...f, next: e.target.value })} />
        </label>
        <label>
          New password again
          <input type="password" autoComplete="new-password" required value={f.again}
            onChange={(e) => setF({ ...f, again: e.target.value })} />
        </label>
        <Alert tone={msg.tone}>{msg.text}</Alert>
        <button className="btn btn-primary">Change password</button>
      </form>
    </section>
  );
}
