import { useEffect, useState } from "react";
import { api } from "../api.js";
import { useAuth } from "../auth.jsx";
import { useLoad } from "../hooks.js";
import { Alert, Badge, ConfirmButton, Loading } from "../ui.jsx";

const TYPES = [
  ["text", "Short text"],
  ["textarea", "Long text"],
  ["email", "Email address"],
  ["phone", "Phone number"],
  ["number", "Number"],
  ["date", "Date"],
  ["select", "Choice (dropdown)"],
  ["checkbox", "Tick box"],
];
const TYPE_LABEL = Object.fromEntries(TYPES);
const USE_AS = [
  ["", "Nothing special"],
  ["name", "The applicant's name"],
  ["email", "The applicant's email"],
  ["phone", "The applicant's phone"],
];
const USE_AS_TYPE = { name: "text", email: "email", phone: "phone" };
const CONTROLLERS = ["select", "checkbox"];

const clone = (x) => JSON.parse(JSON.stringify(x));

function uniqueKey(base, taken) {
  let key = base;
  for (let n = 2; taken.has(key); n++) {
    const suffix = `_${n}`;
    key = base.slice(0, 40 - suffix.length) + suffix;
  }
  return key;
}
const flat = (def) => def.steps.flatMap((s) => s.fields);
const num = (v) => (v === "" || v == null ? null : Number(v));

function toPayload(f) {
  return {
    is_enabled: f.is_enabled,
    title: f.title.trim(),
    intro: (f.intro || "").trim(),
    consent_text: f.consent_text.trim(),
    retention_days: Number(f.retention_days),
    definition: {
      steps: f.definition.steps.map((s) => ({
        title: s.title.trim(),
        description: (s.description || "").trim(),
        fields: s.fields.map((x) => ({
          key: x.key,
          label: x.label.trim(),
          type: x.type,
          required: !!x.required,
          help: (x.help || "").trim(),
          options: x.type === "select" ? x.options.map((o) => o.trim()).filter(Boolean) : [],
          max_length: x.type === "text" || x.type === "textarea" ? num(x.max_length) : null,
          min_value: x.type === "number" ? num(x.min_value) : null,
          max_value: x.type === "number" ? num(x.max_value) : null,
          use_as: x.use_as || null,
          show_if: x.show_if && x.show_if.field ? x.show_if : null,
        })),
      })),
      checklist: f.definition.checklist.map((c) => ({
        key: c.key,
        label: c.label.trim(),
        help: (c.help || "").trim(),
        required: !!c.required,
        show_if: c.show_if && c.show_if.field ? c.show_if : null,
      })),
    },
  };
}

/** "Show only when …" picker: an earlier choice/tick-box question and the answer that shows this. */
function ShowIf({ value, controllers, onChange }) {
  const current = controllers.find((c) => c.key === value?.field);
  const answers = current ? (current.type === "checkbox" ? ["true", "false"] : current.options.filter(Boolean)) : [];
  return (
    <div className="row">
      <label>
        Show only when
        <select
          aria-label="Show only when"
          value={value?.field || ""}
          onChange={(e) => {
            const target = controllers.find((c) => c.key === e.target.value);
            onChange(
              target
                ? { field: target.key, equals: target.type === "checkbox" ? "true" : target.options.filter(Boolean)[0] || "" }
                : null,
            );
          }}
        >
          <option value="">Always show</option>
          {controllers.map((c) => (
            <option key={c.key} value={c.key}>{c.label}</option>
          ))}
        </select>
      </label>
      {current && (
        <label>
          is
          <select
            aria-label="has the answer"
            value={value.equals}
            onChange={(e) => onChange({ field: value.field, equals: e.target.value })}
          >
            {answers.map((a) => (
              <option key={a} value={a}>{current.type === "checkbox" ? (a === "true" ? "ticked" : "not ticked") : a}</option>
            ))}
          </select>
        </label>
      )}
    </div>
  );
}

export default function ApplicationForm() {
  const { tenant, can } = useAuth();
  const base = `/api/v1/admin/${tenant.slug}/applications/form`;
  const load = useLoad(() => api(base), [base]);
  const { data, error, loading } = load;
  const [form, setForm] = useState(null);
  const [exists, setExists] = useState(true);
  const [msg, setMsg] = useState({ tone: "good", text: "" });
  const [saving, setSaving] = useState(false);
  const [newest, setNewest] = useState(""); // the question just added opens expanded
  const isAdmin = can("admin");
  const { reload } = load;

  useEffect(() => {
    if (data) {
      setExists(data.exists);
      setForm({
        is_enabled: data.is_enabled,
        title: data.title,
        intro: data.intro || "",
        consent_text: data.consent_text,
        retention_days: data.retention_days,
        definition: clone(data.definition),
        draft_days: data.draft_days,
        version: data.version,
      });
    }
  }, [data]);

  if (loading || !form) return error ? <Alert>{error}</Alert> : <Loading />;

  const edit = (fn) =>
    setForm((f) => {
      const next = clone(f);
      fn(next);
      return next;
    });
  const top = (k) => (e) => edit((f) => { f[k] = e.target.value; });
  const allKeys = (f) => new Set(flat(f.definition).map((x) => x.key));

  const removeReferences = (f, key) => {
    for (const x of flat(f.definition)) if (x.show_if?.field === key) x.show_if = null;
    for (const c of f.definition.checklist) if (c.show_if?.field === key) c.show_if = null;
  };
  const renameKey = (f, from, to) => {
    for (const x of flat(f.definition)) if (x.show_if?.field === from) x.show_if.field = to;
    for (const c of f.definition.checklist) if (c.show_if?.field === from) c.show_if.field = to;
  };
  const swap = (list, i, d) => {
    const j = i + d;
    if (j < 0 || j >= list.length) return;
    [list[i], list[j]] = [list[j], list[i]];
  };

  async function save(e) {
    e.preventDefault();
    setSaving(true);
    setMsg({ tone: "good", text: "" });
    try {
      const saved = await api(base, { method: "PUT", body: toPayload(form) });
      setExists(true);
      setForm((f) => ({ ...f, definition: clone(saved.definition), version: saved.version }));
      setMsg({
        tone: "good",
        text: saved.is_enabled
          ? "Saved. Visitors now see an “Apply now” button in the chat."
          : "Saved. The form is closed: visitors do not see it yet.",
      });
    } catch (err) {
      setMsg({ tone: "bad", text: err.message });
    } finally {
      setSaving(false);
    }
  }

  async function resetToStarter() {
    setMsg({ tone: "good", text: "" });
    try {
      await api(base, { method: "DELETE" });
      reload();
      setMsg({ tone: "good", text: "The form was reset to the starter form. Submitted applications were not changed." });
    } catch (err) {
      setMsg({ tone: "bad", text: err.message });
    }
  }

  const def = form.definition;
  let index = -1; // position of a question in the whole form: a question may only depend on earlier ones
  return (
    <section className="designer">
      <h1>Application form</h1>
      <p className="notice-box">
        This page <strong>designs</strong> the form: the boxes here hold the <em>questions</em> visitors will see. Do not
        type an applicant's answers here. Visitors fill the form in on the chat page, under “Apply now”.
      </p>
      {!isAdmin && <Alert tone="warn">Only admins and owners can change the form. You can look at it here.</Alert>}
      {!exists && (
        <Alert tone="warn">
          This is a starter form for your kind of institution. Nothing is saved until you press “Save form”.
        </Alert>
      )}
      <form onSubmit={save}>
        <fieldset disabled={!isAdmin || saving} style={{ border: 0, padding: 0 }}>
          <div className="card form">
            <label className="check">
              <input
                type="checkbox"
                checked={form.is_enabled}
                onChange={(e) => edit((f) => { f.is_enabled = e.target.checked; })}
              />
              Open for applications (visitors see an “Apply now” button)
            </label>
            <label>
              Form title
              <input aria-label="Form title" value={form.title} maxLength={120} required onChange={top("title")} />
            </label>
            <label>
              Short introduction (optional)
              <textarea aria-label="Introduction" rows={2} maxLength={600} value={form.intro} onChange={top("intro")} />
            </label>
          </div>

          <div className="card form">
            <h2>Privacy</h2>
            <label>
              Consent text (applicants must accept it before anything is saved)
              <textarea
                aria-label="Consent text"
                rows={3}
                minLength={20}
                maxLength={1500}
                required
                value={form.consent_text}
                onChange={top("consent_text")}
              />
            </label>
            <label>
              Keep submitted applications for (days, 30 to 365)
              <input
                aria-label="Keep submitted applications (days)"
                type="number"
                min={30}
                max={365}
                required
                value={form.retention_days}
                onChange={top("retention_days")}
              />
            </label>
            <p className="notice-box">
              Applicants are told these days automatically. Unfinished drafts are deleted after {form.draft_days} days
              without changes. A shorter number also applies to applications already received. Changing the consent
              text makes new applicants accept it again. Ask only for what you really need.
            </p>
          </div>

          <h2>Questions</h2>
          {def.steps.map((step, si) => (
            <div className="step-card" key={si}>
              <div className="row">
                <strong>Step {si + 1}</strong>
                <input
                  aria-label={`Step ${si + 1} title`}
                  value={step.title}
                  maxLength={80}
                  required
                  onChange={(e) => edit((f) => { f.definition.steps[si].title = e.target.value; })}
                />
                <button type="button" className="btn btn-small" onClick={() => edit((f) => swap(f.definition.steps, si, -1))}>
                  Move up
                </button>
                <button type="button" className="btn btn-small" onClick={() => edit((f) => swap(f.definition.steps, si, 1))}>
                  Move down
                </button>
                {def.steps.length > 1 && (
                  <ConfirmButton
                    label="Remove step"
                    onConfirm={() =>
                      edit((f) => {
                        for (const x of f.definition.steps[si].fields) removeReferences(f, x.key);
                        f.definition.steps.splice(si, 1);
                      })
                    }
                  />
                )}
              </div>
              <label>
                Short explanation shown above this step (optional)
                <input
                  aria-label={`Step ${si + 1} explanation`}
                  value={step.description || ""}
                  maxLength={300}
                  onChange={(e) => edit((f) => { f.definition.steps[si].description = e.target.value; })}
                />
              </label>

              {step.fields.map((fld, fi) => {
                index += 1;
                const earlier = flat(def).slice(0, index).filter((x) => CONTROLLERS.includes(x.type));
                const setF = (patch) => edit((f) => Object.assign(f.definition.steps[si].fields[fi], patch));
                return (
                  <details className="field-card" key={`${si}-${fi}`} open={newest === `${si}-${fi}`}>
                    <summary>
                      {fld.label || "(no label)"} <Badge>{TYPE_LABEL[fld.type]}</Badge>
                      {fld.required && <Badge tone="warn">required</Badge>}
                    </summary>
                    <div className="grid2">
                      <label>
                        Question text shown to visitors
                        <input aria-label="Question text shown to visitors" value={fld.label} maxLength={120} required onChange={(e) => setF({ label: e.target.value })} />
                      </label>
                      <label>
                        Type
                        <select
                          aria-label="Type"
                          value={fld.type}
                          onChange={(e) =>
                            edit((f) => {
                              const x = f.definition.steps[si].fields[fi];
                              x.type = e.target.value;
                              if (x.type !== "select") x.options = [];
                              else if (x.options.length < 2) x.options = ["Option 1", "Option 2"];
                              if (x.type !== "text" && x.type !== "textarea") x.max_length = null;
                              if (x.type !== "number") { x.min_value = null; x.max_value = null; }
                              if (x.use_as && USE_AS_TYPE[x.use_as] !== x.type) x.use_as = null;
                              removeReferences(f, x.key); // others may no longer depend on it
                            })
                          }
                        >
                          {TYPES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                        </select>
                      </label>
                      <label className="check">
                        <input type="checkbox" checked={!!fld.required} onChange={(e) => setF({ required: e.target.checked })} />
                        Required
                      </label>
                      <label>
                        Help text (optional)
                        <input aria-label="Help text" value={fld.help || ""} maxLength={200} onChange={(e) => setF({ help: e.target.value })} />
                      </label>
                      <label>
                        Used by staff as
                        <select aria-label="Used as" value={fld.use_as || ""} onChange={(e) => setF({ use_as: e.target.value || null })}>
                          {USE_AS.filter(([v]) => !v || USE_AS_TYPE[v] === fld.type).map(([v, l]) => (
                            <option key={v} value={v}>{l}</option>
                          ))}
                        </select>
                      </label>
                      <label>
                        Internal key
                        <input
                          aria-label="Key"
                          value={fld.key}
                          maxLength={40}
                          pattern="[a-z][a-z0-9_]*"
                          title="Lowercase letters, digits and _, starting with a letter"
                          onChange={(e) =>
                            edit((f) => {
                              const x = f.definition.steps[si].fields[fi];
                              renameKey(f, x.key, e.target.value);
                              x.key = e.target.value;
                            })
                          }
                        />
                      </label>
                    </div>
                    {fld.type === "select" && (
                      <label>
                        Choices (one per line, at least two)
                        <textarea
                          aria-label="Choices"
                          rows={4}
                          value={fld.options.join("\n")}
                          onChange={(e) => setF({ options: e.target.value.split("\n") })}
                        />
                      </label>
                    )}
                    {(fld.type === "text" || fld.type === "textarea") && (
                      <label>
                        Longest answer (characters, optional)
                        <input aria-label="Longest answer" type="number" min={1} max={2000} value={fld.max_length ?? ""} onChange={(e) => setF({ max_length: num(e.target.value) })} />
                      </label>
                    )}
                    {fld.type === "number" && (
                      <div className="row">
                        <label>
                          Smallest value
                          <input aria-label="Smallest value" type="number" value={fld.min_value ?? ""} onChange={(e) => setF({ min_value: num(e.target.value) })} />
                        </label>
                        <label>
                          Largest value
                          <input aria-label="Largest value" type="number" value={fld.max_value ?? ""} onChange={(e) => setF({ max_value: num(e.target.value) })} />
                        </label>
                      </div>
                    )}
                    <ShowIf value={fld.show_if} controllers={earlier} onChange={(v) => setF({ show_if: v })} />
                    <div className="toolbar">
                      <button type="button" className="btn btn-small" onClick={() => edit((f) => swap(f.definition.steps[si].fields, fi, -1))}>Move up</button>
                      <button type="button" className="btn btn-small" onClick={() => edit((f) => swap(f.definition.steps[si].fields, fi, 1))}>Move down</button>
                      <ConfirmButton
                        label="Remove question"
                        onConfirm={() =>
                          edit((f) => {
                            removeReferences(f, fld.key);
                            f.definition.steps[si].fields.splice(fi, 1);
                          })
                        }
                      />
                    </div>
                  </details>
                );
              })}
              <button
                type="button"
                className="btn btn-small"
                disabled={step.fields.length >= 15}
                onClick={() => {
                  setNewest(`${si}-${step.fields.length}`);
                  edit((f) => {
                    const key = uniqueKey("question", allKeys(f));
                    f.definition.steps[si].fields.push({
                      key, label: "New question", type: "text", required: false, help: "", options: [],
                      max_length: null, min_value: null, max_value: null, use_as: null, show_if: null,
                    });
                  });
                }}
              >
                Add question to this step
              </button>
            </div>
          ))}
          <button
            type="button"
            className="btn"
            disabled={def.steps.length >= 8}
            onClick={() =>
              edit((f) => {
                const key = uniqueKey("question", allKeys(f));
                f.definition.steps.push({
                  title: "New step",
                  description: "",
                  fields: [{
                    key, label: "New question", type: "text", required: false, help: "", options: [],
                    max_length: null, min_value: null, max_value: null, use_as: null, show_if: null,
                  }],
                });
              })
            }
          >
            Add step
          </button>

          <h2>Document checklist</h2>
          <p className="notice-box">
            A list of documents to keep ready. Applicants only tick what they have: nothing is uploaded. “Required”
            is a label for the applicant and for you; it never stops anyone from submitting.
          </p>
          {def.checklist.map((c, ci) => {
            const setC = (patch) => edit((f) => Object.assign(f.definition.checklist[ci], patch));
            const controllers = flat(def).filter((x) => CONTROLLERS.includes(x.type));
            return (
              <div className="field-card" key={ci}>
                <div className="grid2">
                  <label>
                    Document
                    <input aria-label="Document" value={c.label} maxLength={150} required onChange={(e) => setC({ label: e.target.value })} />
                  </label>
                  <label className="check">
                    <input type="checkbox" checked={!!c.required} onChange={(e) => setC({ required: e.target.checked })} />
                    Required
                  </label>
                  <label>
                    Note for the applicant (optional)
                    <input aria-label="Document note" value={c.help || ""} maxLength={200} onChange={(e) => setC({ help: e.target.value })} />
                  </label>
                </div>
                <ShowIf value={c.show_if} controllers={controllers} onChange={(v) => setC({ show_if: v })} />
                <div className="toolbar">
                  <button type="button" className="btn btn-small" onClick={() => edit((f) => swap(f.definition.checklist, ci, -1))}>Move up</button>
                  <button type="button" className="btn btn-small" onClick={() => edit((f) => swap(f.definition.checklist, ci, 1))}>Move down</button>
                  <ConfirmButton label="Remove document" onConfirm={() => edit((f) => { f.definition.checklist.splice(ci, 1); })} />
                </div>
              </div>
            );
          })}
          <button
            type="button"
            className="btn btn-small"
            disabled={def.checklist.length >= 30}
            onClick={() =>
              edit((f) => {
                const taken = new Set(f.definition.checklist.map((x) => x.key));
                f.definition.checklist.push({ key: uniqueKey("document", taken), label: "New document", help: "", required: true, show_if: null });
              })
            }
          >
            Add document
          </button>

          <div className="row" style={{ marginTop: "1rem" }}>
            <button className="btn btn-primary" type="submit" disabled={!isAdmin || saving}>
              {saving ? "Saving…" : "Save form"}
            </button>
            <Alert tone={msg.tone}>{msg.text}</Alert>
          </div>
          {exists && (
            <p className="notice-box">
              Made a mess? <ConfirmButton label="Reset to starter form" onConfirm={resetToStarter} /> Submitted
              applications keep the questions their applicants saw.
            </p>
          )}
        </fieldset>
      </form>
    </section>
  );
}
