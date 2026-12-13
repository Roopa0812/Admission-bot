import { useEffect, useState } from "react";
import { api } from "../api.js";
import { useAuth } from "../auth.jsx";
import { useLoad } from "../hooks.js";
import { Alert, CopyButton, Loading } from "../ui.jsx";

const LANGS = { en: "English", ta: "Tamil", hi: "Hindi" };

export default function Settings() {
  const { tenant, can } = useAuth();
  const base = `/api/v1/admin/${tenant.slug}/settings`;
  const { data, error, loading } = useLoad(() => api(base), [base]);
  const [form, setForm] = useState(null);
  const [msg, setMsg] = useState({ tone: "good", text: "" });
  const isAdmin = can("admin");
  const isOwner = can("owner");

  useEffect(() => {
    if (data) {
      setForm({
        institution_name: data.institution_name,
        bot_name: data.bot_name,
        welcome_message: data.welcome_message,
        escalation_email: data.escalation_email || "",
        languages: data.languages,
        allowed_origins: (data.allowed_origins || []).join("\n"),
      });
    }
  }, [data]);

  if (loading || !form) return error ? <Alert>{error}</Alert> : <Loading />;
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });
  const toggleLang = (code) =>
    setForm({
      ...form,
      languages: form.languages.includes(code)
        ? form.languages.filter((l) => l !== code)
        : [...form.languages, code],
    });

  async function save(e) {
    e.preventDefault();
    setMsg({ tone: "good", text: "" });
    const body = {
      bot_name: form.bot_name,
      welcome_message: form.welcome_message,
      escalation_email: form.escalation_email.trim(),
      languages: form.languages,
      allowed_origins: form.allowed_origins.split("\n").map((s) => s.trim()).filter(Boolean),
    };
    if (isOwner && form.institution_name !== data.institution_name) {
      body.institution_name = form.institution_name;
    }
    try {
      await api(base, { method: "PUT", body });
      setMsg({ tone: "good", text: "Settings saved." });
    } catch (err) {
      setMsg({ tone: "bad", text: err.message });
    }
  }

  const chatLink = `${window.location.origin}/chat?key=${data.site_key}`;
  const snippet = `<script src="${window.location.origin}/widget.js" data-key="${data.site_key}" defer></script>`;
  return (
    <section>
      <h1>Bot settings</h1>
      {!isAdmin && <Alert tone="warn">Only admins and owners can change settings.</Alert>}
      <form className="card form" onSubmit={save}>
        <fieldset disabled={!isAdmin}>
          <label>
            Institution name {isOwner ? "" : "(owners can rename)"}
            <input value={form.institution_name} disabled={!isOwner} onChange={set("institution_name")} />
          </label>
          <label>
            Bot name
            <input value={form.bot_name} maxLength={60} required onChange={set("bot_name")} />
          </label>
          <label>
            Welcome message
            <textarea value={form.welcome_message} maxLength={300} rows={2} required
              onChange={set("welcome_message")} />
          </label>
          <label>
            Admissions email (shown when the bot cannot answer)
            <input type="email" value={form.escalation_email} onChange={set("escalation_email")} />
          </label>
          <div>
            Languages
            <div className="row">
              {Object.entries(LANGS).map(([code, name]) => (
                <label key={code} className="check">
                  <input type="checkbox" checked={form.languages.includes(code)}
                    onChange={() => toggleLang(code)} />
                  {name}
                </label>
              ))}
            </div>
          </div>
          <label>
            Websites allowed to show the chat (one origin per line, e.g. https://www.college.edu)
            <textarea rows={3} value={form.allowed_origins} onChange={set("allowed_origins")} />
          </label>
        </fieldset>
        <Alert tone={msg.tone}>{msg.text}</Alert>
        {isAdmin && <button className="btn btn-primary">Save settings</button>}
      </form>

      <div className="card">
        <h2>Add the chat to your website</h2>
        <p>
          Paste this line just before <code>&lt;/body&gt;</code> on every page where the chat bubble
          should appear:
        </p>
        <pre className="snippet"><code>{snippet}</code></pre>
        <CopyButton text={snippet} label="Copy snippet" />
        <p className="muted">
          Your website must be listed under &quot;Websites allowed to show the chat&quot; above, or the
          browser will refuse to show it. Optional attributes: <code>data-position=&quot;left&quot;</code>,{" "}
          <code>data-color=&quot;#2f5bea&quot;</code>, <code>data-label=&quot;Chat with us&quot;</code>.
        </p>
      </div>

      <div className="card">
        <h2>Your hosted chat page</h2>
        <p>
          Share this link anywhere (no website needed):{" "}
          <a href={chatLink} target="_blank" rel="noopener noreferrer">{chatLink}</a>{" "}
          <CopyButton text={chatLink} />
        </p>
        <p>Public site key: <code>{data.site_key}</code> <CopyButton text={data.site_key} /></p>
      </div>
    </section>
  );
}
