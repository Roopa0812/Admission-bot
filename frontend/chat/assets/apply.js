// Guided application form for visitors (Phase 7). Loaded by the hosted chat page and by the widget
// iframe. No inline code (strict Content-Security-Policy); every piece of text from the server is
// put on the page with textContent, never as HTML.
//
// Privacy: nothing is sent until the visitor accepts the consent text. The draft token lives in
// sessionStorage (gone when the tab closes); "continue later" gives the visitor a private link.
(() => {
  "use strict";
  const params = new URLSearchParams(location.search);
  const key = params.get("key") || "";
  if (!/^pk_[A-Za-z0-9_-]{8,}$/.test(key)) return;
  const btn = document.getElementById("applyBtn");
  const panel = document.getElementById("apply");
  if (!btn || !panel) return;

  const api = `/api/v1/public/${key}`;
  const STORE = "app:" + key;
  const store = {
    get: () => { try { return sessionStorage.getItem(STORE); } catch { return null; } },
    set: (t) => { try { sessionStorage.setItem(STORE, t); } catch { /* storage blocked */ } },
    del: () => { try { sessionStorage.removeItem(STORE); } catch { /* storage blocked */ } },
  };

  let token = store.get();
  let form = null; // public form definition
  let answers = {};
  let checklist = {};
  let page = 0;
  let ref = "";
  let expires = "";
  let errors = {}; // field key -> message, shown next to the fields
  let banner = null; // { text, bad }

  // ---------------------------------------------------------------- tiny DOM helper
  function h(tag, props = {}, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(props)) {
      if (v == null || v === false) continue;
      if (k === "class") e.className = v;
      else if (k === "text") e.textContent = v;
      else if (k === "value") e.value = v;
      else if (k === "checked") e.checked = true;
      else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
      else e.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat()) if (kid != null && kid !== false) e.append(kid);
    return e;
  }

  // ---------------------------------------------------------------- server calls
  async function call(method, path, body) {
    const headers = { "Content-Type": "application/json" };
    if (token) headers["X-Application-Token"] = token;
    let r;
    try {
      r = await fetch(`${api}/apply${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
    } catch {
      throw { status: 0, message: "Connection problem. Please try again.", errors: {} };
    }
    let j = null;
    try { j = await r.json(); } catch { /* 204 or empty */ }
    if (!r.ok) {
      const d = j && j.detail;
      throw {
        status: r.status,
        message: (typeof d === "string" && d) || (d && d.message) || "Something went wrong. Please try again.",
        errors: (d && d.errors) || {},
      };
    }
    return j;
  }

  // ---------------------------------------------------------------- form logic
  const allFields = () => form.steps.flatMap((s, si) => s.fields.map((f) => ({ ...f, step: si })));
  function shown(item) {
    const c = item.show_if;
    if (!c) return true;
    let v = answers[c.field];
    if (typeof v === "boolean") v = v ? "true" : "false";
    return v === c.equals;
  }
  const visibleChecklist = () => (form.checklist || []).filter(shown);
  // pages: one per step, then the document checklist (if the form has one), then the review
  const pageCount = () => form.steps.length + ((form.checklist || []).length ? 1 : 0) + 1;
  const kindOf = (i) => (i < form.steps.length ? "step" : i === pageCount() - 1 ? "review" : "docs");

  function check(f, raw) {
    if (f.type === "checkbox") return f.required && raw !== true ? "This must be ticked to continue." : "";
    const v = typeof raw === "string" ? raw.trim() : "";
    if (!v) return f.required ? "This field is required." : "";
    if (f.type === "email" && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(v)) return "Enter a valid email address.";
    if (f.type === "phone" && !/^\+?[0-9][0-9 \-]{6,18}$/.test(v)) return "Enter a valid phone number (digits, spaces and dashes; + allowed).";
    if (f.type === "number") {
      if (!/^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/.test(v) || v.length > 20) return "Enter a number.";
      if (f.min_value != null && Number(v) < f.min_value) return `The smallest allowed value is ${f.min_value}.`;
      if (f.max_value != null && Number(v) > f.max_value) return `The largest allowed value is ${f.max_value}.`;
    }
    if (f.type === "date") {
      const d = new Date(v + "T00:00:00Z");
      if (!/^\d{4}-\d{2}-\d{2}$/.test(v) || Number.isNaN(d.getTime()) || d.toISOString().slice(0, 10) !== v) return "Enter a real calendar date.";
    }
    if (f.type === "select" && !f.options.includes(v)) return "Choose one of the listed options.";
    if ((f.type === "text" || f.type === "textarea")) {
      const limit = f.max_length || (f.type === "textarea" ? 2000 : 200);
      if (v.length > limit) return `Please keep this under ${limit} characters.`;
    }
    return "";
  }
  function checkStep(si) {
    const out = {};
    for (const f of form.steps[si].fields) {
      if (!shown(f)) continue;
      const m = check(f, answers[f.key]);
      if (m) out[f.key] = m;
    }
    return out;
  }
  const answerPayload = () => {
    const out = {};
    for (const f of allFields()) if (shown(f) && answers[f.key] !== undefined) out[f.key] = answers[f.key];
    return out;
  };
  const checklistPayload = () => {
    const out = {};
    for (const c of visibleChecklist()) out[c.key] = checklist[c.key] === true;
    return out;
  };

  // ---------------------------------------------------------------- screens
  function show(...nodes) {
    panel.replaceChildren(...nodes.flat().filter((n) => n != null && n !== false));
    panel.scrollTop = 0;
    const head = panel.querySelector("h2");
    if (head) head.focus();
  }
  const hint = (f) => ({
    email: "name@example.com", phone: "e.g. 98765 43210", date: "",
  }[f.type] ?? (f.use_as === "name" ? "e.g. Asha Raman" : ""));
  const head = (title) => h("h2", { tabindex: "-1", text: title });
  const bannerNode = () => (banner ? h("div", { class: "banner" + (banner.bad ? " bad" : ""), role: banner.bad ? "alert" : "status", text: banner.text }) : null);
  function say(text, bad = false) { banner = { text, bad }; }
  function takeBanner() { const b = bannerNode(); banner = null; return b; }

  const backToChat = () => { panel.hidden = true; document.body.classList.remove("applying"); btn.focus(); };
  const eraseButton = () => {
    const b = h("button", { type: "button", class: "linkish", text: "Delete my application" });
    b.addEventListener("click", () => {
      const yes = h("button", { type: "button", text: "Yes, delete everything" });
      const no = h("button", { type: "button", text: "No" });
      const box = h("span", {}, "Delete your application data now? ", yes, " ", no);
      b.replaceWith(box);
      no.addEventListener("click", () => box.replaceWith(b));
      yes.addEventListener("click", erase);
    });
    return b;
  };

  function screenIntro() {
    const agree = h("input", { type: "checkbox", id: "agree" });
    const startBtn = h("button", { type: "button", class: "primary", text: "Start application", disabled: true });
    agree.addEventListener("change", () => { startBtn.disabled = !agree.checked; });
    startBtn.addEventListener("click", start);
    show(
      head(form.title),
      form.intro ? h("p", { class: "lead", text: form.intro }) : null,
      h("p", { class: "notice", text: `What to expect: ${form.steps.length} short step${form.steps.length === 1 ? "" : "s"}${(form.checklist || []).length ? ", a list of documents to keep ready" : ""}, then a review page. You can save and continue later.` }),
      takeBanner(),
      h("div", { class: "consent", text: form.consent_text }),
      h("p", { class: "notice", text: form.retention_notice }),
      h("label", { class: "tick", for: "agree" }, agree, "I have read this and I agree."),
      h("div", { class: "actions" }, h("button", { type: "button", text: "Back to chat", onclick: backToChat }), startBtn),
    );
  }

  function fieldNode(f) {
    const id = "f_" + f.key;
    const err = errors[f.key];
    const wrap = h("div", { class: "fld" + (err ? " bad" : "") });
    const set = (v) => { answers[f.key] = v; };
    let input;
    if (f.type === "checkbox") {
      input = h("input", { type: "checkbox", id, "data-key": f.key, checked: answers[f.key] === true });
      input.addEventListener("change", () => { set(input.checked); renderPage(f.key); });
      wrap.append(h("label", { class: "tick", for: id }, input, f.label + (f.required ? " *" : "")));
    } else {
      wrap.append(h("label", { for: id, text: f.label + (f.required ? " *" : "") }));
      const cur = typeof answers[f.key] === "string" ? answers[f.key] : "";
      if (f.type === "select") {
        input = h("select", { id, "data-key": f.key }, h("option", { value: "", text: "Choose…" }), f.options.map((o) => h("option", { value: o, text: o })));
        input.value = cur;
        input.addEventListener("change", () => { set(input.value); renderPage(f.key); });
      } else if (f.type === "textarea") {
        input = h("textarea", { id, "data-key": f.key, maxlength: String(f.max_length || 2000), value: cur });
        input.addEventListener("input", () => set(input.value));
      } else {
        const type = { email: "email", phone: "tel", date: "date" }[f.type] || "text";
        const auto = { name: "name", email: "email", phone: "tel" }[f.use_as] || "off";
        input = h("input", { type, id, "data-key": f.key, value: cur, placeholder: hint(f) || null, autocomplete: auto, inputmode: f.type === "number" ? "decimal" : null, maxlength: f.type === "text" ? String(f.max_length || 200) : null });
        input.addEventListener("input", () => set(input.value));
      }
      wrap.append(input);
    }
    if (f.help) wrap.append(h("div", { class: "help", text: f.help }));
    if (err) { input.setAttribute("aria-invalid", "true"); wrap.append(h("div", { class: "msg-err", role: "alert", text: err })); }
    return wrap;
  }

  function bar() {
    const b = h("div", { class: "bar" }, h("i"));
    b.firstChild.style.width = Math.round(((page + 1) / pageCount()) * 100) + "%"; // CSSOM, allowed by the CSP
    b.setAttribute("role", "progressbar");
    b.setAttribute("aria-valuenow", String(page + 1));
    b.setAttribute("aria-valuemax", String(pageCount()));
    return b;
  }

  function actions(nextLabel, onNext, extra) {
    const next = h("button", { type: "button", class: "primary", text: nextLabel });
    next.addEventListener("click", async () => {
      next.disabled = true;
      try { await onNext(); } finally { next.disabled = false; }
    });
    return h("div", { class: "actions" },
      page > 0 ? h("button", { type: "button", text: "Back", onclick: () => go(page - 1) }) : null,
      next,
      h("span", { class: "spacer" }),
      extra || null,
      h("button", { type: "button", class: "linkish", text: "Save and continue later", onclick: saveForLater }),
      eraseButton(),
    );
  }

  function renderPage(focusKey) {
    const kind = kindOf(page);
    const of = h("p", { class: "step-of", text: `Step ${page + 1} of ${pageCount()}` });
    if (kind === "step") {
      const s = form.steps[page];
      show(head(s.title), of, bar(), s.description ? h("p", { class: "lead", text: s.description }) : null,
        h("p", { class: "notice", text: "Type your answer in each empty box. Boxes marked * are required." }), takeBanner(),
        s.fields.filter(shown).map(fieldNode), actions("Next", nextFromStep));
    } else if (kind === "docs") {
      const items = visibleChecklist();
      show(head("Documents to keep ready"), of, bar(),
        h("p", { class: "lead", text: "Tick the documents you already have. Nothing is uploaded: this only helps the admissions team prepare, and you can bring the rest later." }),
        takeBanner(),
        items.length ? items.map(docNode) : h("p", { class: "notice", text: "No documents are needed for your choices." }),
        actions("Next", async () => { await save(); go(page + 1); }));
    } else {
      const dl = h("dl", { class: "review" });
      for (const f of allFields().filter(shown)) {
        const v = answers[f.key];
        const text = f.type === "checkbox" ? (v === true ? "Yes" : "No") : (typeof v === "string" && v) || "—";
        dl.append(h("div", {}, h("dt", { text: f.label }), h("dd", { text: text })));
      }
      const have = visibleChecklist().filter((c) => checklist[c.key]).length;
      show(head("Review and submit"), of, bar(), takeBanner(), dl,
        h("p", { class: "notice", text: `Documents ticked: ${have} of ${visibleChecklist().length}.` }),
        h("p", { class: "notice", text: form.retention_notice }),
        actions("Submit application", submitAll));
    }
    if (focusKey) { const e = panel.querySelector(`[data-key="${focusKey}"]`); if (e) e.focus(); }
  }

  function docNode(c) {
    const id = "d_" + c.key;
    const input = h("input", { type: "checkbox", id, checked: checklist[c.key] === true });
    input.addEventListener("change", () => { checklist[c.key] = input.checked; });
    return h("div", { class: "fld" },
      h("label", { class: "tick", for: id }, input, h("span", {}, c.label, h("span", { class: "tag", text: c.required ? "required" : "optional" }))),
      c.help ? h("div", { class: "help", text: c.help }) : null);
  }

  // ---------------------------------------------------------------- actions
  function go(i) { errors = {}; page = Math.max(0, Math.min(i, pageCount() - 1)); renderPage(); }

  async function save() {
    const r = await call("PUT", "/application", { answers: answerPayload(), checklist: checklistPayload() });
    expires = r.expires_at || expires;
  }
  function failed(e) {
    if (e.status === 401) { store.del(); token = null; say("Your application link expired or was deleted. Please start again.", true); return begin(); }
    if (e.errors && Object.keys(e.errors).length) {
      errors = e.errors;
      const first = allFields().find((f) => errors[f.key]);
      if (first) page = first.step;
      say("Please fix the highlighted fields.", true);
    } else { say(e.message, true); }
    renderPage();
  }

  async function nextFromStep() {
    errors = checkStep(page);
    if (Object.keys(errors).length) { say("Please fix the highlighted fields.", true); renderPage(); return; }
    try { await save(); go(page + 1); } catch (e) { failed(e); }
  }
  async function submitAll() {
    try {
      const r = await call("POST", "/application/submit", { answers: answerPayload(), checklist: checklistPayload() });
      screenDone(r.ref, r.message, r.documents, r.retention_days);
    } catch (e) { failed(e); }
  }
  async function saveForLater() {
    try {
      await save();
      const link = `${location.origin}/chat?key=${key}&resume=${encodeURIComponent(token)}`;
      const box = h("input", { class: "resume", type: "text", readonly: true, value: link, "aria-label": "Your private link" });
      box.addEventListener("focus", () => box.select());
      const copy = h("button", { type: "button", text: "Copy link" });
      copy.addEventListener("click", async () => {
        try { await navigator.clipboard.writeText(link); copy.textContent = "Copied"; } catch { box.select(); }
      });
      const when = expires ? new Date(expires).toLocaleDateString() : "";
      show(head("Saved. Continue later"), h("p", { class: "lead", text: `Your reference is ${ref}. Open this link on any device to carry on.` }), box,
        h("p", { class: "notice", text: `Keep the link private: anyone who has it can open your draft.${when ? " It stops working on " + when + "." : ""}` }),
        h("div", { class: "actions" }, copy, h("button", { type: "button", class: "primary", text: "Continue now", onclick: () => go(page) }),
          h("button", { type: "button", text: "Back to chat", onclick: backToChat })));
    } catch (e) { failed(e); }
  }
  async function erase() {
    try { await call("DELETE", "/application"); } catch (e) { if (e.status !== 401) { say(e.message, true); renderPage(); return; } }
    store.del(); token = null; answers = {}; checklist = {};
    show(head("Your application was deleted"), h("p", { class: "lead", text: "Everything you entered has been removed." }),
      h("div", { class: "actions" }, h("button", { type: "button", class: "primary", text: "Back to chat", onclick: backToChat })));
  }

  function screenDone(reference, message, docs, days) {
    const bring = (docs || []).map((d) => h("li", {}, d.label, d.have ? " (ticked)" : "", d.required ? "" : " (optional)"));
    show(head("Application received"), h("p", { class: "lead", text: message }), h("div", { class: "ref", text: reference }),
      bring.length ? h("p", { class: "lead", text: "Documents to keep ready:" }) : null, bring.length ? h("ul", { class: "docs" }, bring) : null,
      h("p", { class: "notice", text: `Quote this reference when you contact the college. Your data is deleted automatically after ${days} days.` }),
      h("div", { class: "actions" }, h("button", { type: "button", class: "primary", text: "Back to chat", onclick: backToChat }),
        h("button", { type: "button", text: "Start another application", onclick: again }), eraseButton()));
  }
  function screenSubmitted(r) {
    ref = r.ref;
    const bring = (r.documents || []).map((d) => h("li", {}, d.label, d.have ? " (ticked)" : ""));
    show(head("Application already submitted"), h("div", { class: "ref", text: r.ref }),
      bring.length ? h("ul", { class: "docs" }, bring) : null,
      h("div", { class: "actions" }, h("button", { type: "button", class: "primary", text: "Back to chat", onclick: backToChat }),
        h("button", { type: "button", text: "Start another application", onclick: again }), eraseButton()));
  }
  // The first application stays as it is; this only forgets it in this tab and starts a new one.
  function again() { store.del(); token = null; answers = {}; checklist = {}; begin(); }

  async function start() {
    try {
      const r = await call("POST", "/start", { consent: true, consent_version: form.consent_version });
      token = r.token; store.set(token); ref = r.ref; expires = r.expires_at; answers = {}; checklist = {};
      go(0);
    } catch (e) {
      if (e.status === 409) { say("The consent text changed. Please read it again.", true); await begin(); return; }
      say(e.message, true); screenIntro();
    }
  }

  // ---------------------------------------------------------------- opening the panel
  async function begin() {
    show(h("p", { class: "notice", text: "Loading…" }));
    try {
      if (token) {
        try {
          const r = await call("GET", "/application");
          if (r.submitted) { screenSubmitted(r); return; }
          form = r.form; answers = r.answers || {}; checklist = r.checklist || {}; ref = r.ref; expires = r.expires_at;
          if (r.form_changed) say("The form was updated since you last saved. Please check your answers.");
          go(0);
          return;
        } catch (e) {
          if (e.status === 401) { store.del(); token = null; say("That application link is no longer valid (deleted or expired). You can start a new one.", true); }
          else if (e.status !== 409) throw e;
          else token = null; // form closed: fall through to the "not open" message below
        }
      }
      form = await call("GET", "/form");
      screenIntro();
    } catch (e) {
      show(head("Applications"), h("p", { class: "lead", text: e.status === 404 ? "Applications are not open right now." : e.message }),
        h("div", { class: "actions" }, h("button", { type: "button", class: "primary", text: "Back to chat", onclick: backToChat })));
    }
  }
  function open() { panel.hidden = false; document.body.classList.add("applying"); begin(); }

  btn.addEventListener("click", open);

  // A private "continue later" link: keep the token for this tab, remove it from the address bar.
  const resume = params.get("resume");
  if (resume) {
    store.set(resume); token = resume;
    params.delete("resume");
    try { history.replaceState(null, "", location.pathname + (params.toString() ? "?" + params : "")); } catch { /* ignore */ }
  }

  fetch(`${api}/config`).then((r) => (r.ok ? r.json() : null)).then((cfg) => {
    if (cfg && cfg.applications_open) { btn.hidden = false; if (resume) open(); }
  }).catch(() => { /* the chat page reports connection problems itself */ });
})();
