// Visitor chat page. Used standalone (/chat?key=...) and inside the website widget (embed=1).
// No inline code anywhere: the page is served with a strict Content-Security-Policy.
(() => {
  "use strict";
  const params = new URLSearchParams(location.search);
  const key = params.get("key") || "";
  const embed = params.get("embed") === "1";
  const accent = params.get("accent") || "";
  const $ = (id) => document.getElementById(id);
  const log = $("log"), err = $("err"), form = $("f"), input = $("q"), sendBtn = $("send");
  const api = `/api/v1/public/${key}`;
  const store = {
    get: () => { try { return sessionStorage.getItem("tok:" + key); } catch { return null; } },
    set: (t) => { try { sessionStorage.setItem("tok:" + key, t); } catch { /* storage blocked */ } },
  };
  let token = store.get();

  const root = document.documentElement;
  // black or white text, whichever reads better on the given colour
  const inkFor = (hex) => {
    const n = parseInt(hex, 16);
    return 0.299 * (n >> 16 & 255) + 0.587 * (n >> 8 & 255) + 0.114 * (n & 255) > 150 ? "#111827" : "#ffffff";
  };
  if (/^[0-9a-fA-F]{6}$/.test(accent)) {
    root.style.setProperty("--accent", "#" + accent);
    root.style.setProperty("--accent-ink", inkFor(accent));
    root.style.setProperty("--side", "#" + accent); // the college's colour also tints the sidebar
    root.style.setProperty("--side-ink", inkFor(accent));
  }

  const setMenu = (open) => {
    document.body.classList.toggle("menu-open", open);
    $("menuBtn").setAttribute("aria-expanded", String(open));
  };
  $("menuBtn").addEventListener("click", () => setMenu(!document.body.classList.contains("menu-open")));
  $("scrim").addEventListener("click", () => setMenu(false));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") setMenu(false); });
  // "fresh" = nothing asked yet: show the welcome and suggestions instead of the empty conversation
  const setFresh = (on) => document.body.classList.toggle("fresh", on);
  let welcome = "";
  if (embed) {
    document.body.classList.add("embed");
    const close = $("close");
    close.hidden = false;
    close.addEventListener("click", () => parent.postMessage({ type: "abw:close" }, "*"));
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") parent.postMessage({ type: "abw:close" }, "*"); });
  }

  function add(role, text) {
    const d = document.createElement("div");
    d.className = "msg " + role;
    d.textContent = text;
    log.appendChild(d);
    log.scrollTop = log.scrollHeight;
    return d;
  }
  // Bot text may contain "* item" / "1. item" lines, **bold** and [1] markers. Rendered with DOM
  // nodes only, so nothing the model (or a document) says can ever become markup.
  function inline(parent, s) {
    const re = /\*\*([^*\n]+)\*\*|\[(\d{1,2})\]/g;
    let last = 0, m;
    while ((m = re.exec(s))) {
      if (m.index > last) parent.append(s.slice(last, m.index));
      const n = document.createElement(m[1] !== undefined ? "strong" : "span");
      if (m[1] === undefined) n.className = "cite";
      n.textContent = m[1] !== undefined ? m[1] : m[0];
      parent.append(n);
      last = re.lastIndex;
    }
    if (last < s.length) parent.append(s.slice(last));
  }
  function renderRich(el, text) {
    el.textContent = "";
    el.classList.add("rich");
    let list = null, para = null;
    for (const line of String(text).split("\n")) {
      const bullet = line.match(/^\s*[*\u2022-]\s+(.*)$/), num = line.match(/^\s*\d{1,2}[.)]\s+(.*)$/);
      if (bullet || num) {
        const tag = bullet ? "UL" : "OL";
        if (!list || list.tagName !== tag) { list = document.createElement(tag.toLowerCase()); el.appendChild(list); }
        para = null;
        const li = document.createElement("li");
        inline(li, (bullet || num)[1]);
        list.appendChild(li);
      } else if (!line.trim()) {
        list = null; para = null;
      } else {
        list = null;
        if (!para) { para = document.createElement("p"); el.appendChild(para); } else { para.appendChild(document.createElement("br")); }
        inline(para, line);
      }
    }
    return el;
  }
  function ready(bubble) { bubble.classList.remove("status", "pending"); }
  function safeUrl(u) {
    try { const x = new URL(u); return x.protocol === "http:" || x.protocol === "https:" ? x.href : null; }
    catch { return null; }
  }
  function addSources(el, cites) {
    if (!cites || !cites.length) return;
    const s = document.createElement("div");
    s.className = "src";
    s.append("Sources: ");
    cites.forEach((c) => {
      const label = `[${c.n}] ${c.source}${c.section ? " > " + c.section : ""}`;
      const href = c.url ? safeUrl(c.url) : null;
      if (href) {
        const a = document.createElement("a");
        a.href = href; a.target = "_blank"; a.rel = "noopener noreferrer"; a.textContent = label; a.title = label;
        s.append(a);
      } else {
        const pill = document.createElement("span");
        pill.className = "pill"; pill.textContent = label; pill.title = label;
        s.append(pill);
      }
    });
    el.appendChild(s);
  }
  function addHumanButton(el) {
    const b = document.createElement("button");
    b.className = "human"; b.type = "button"; b.textContent = "Talk to a person";
    b.addEventListener("click", () => { b.remove(); showHandoffForm(el); });
    el.appendChild(b);
  }
  function showHandoffForm(el) {
    {
      const f = document.createElement("div"); f.className = "hform";
      const contact = document.createElement("input"); contact.placeholder = "Your email or phone number";
      const note = document.createElement("input"); note.placeholder = "Anything to add? (optional)"; note.maxLength = 500;
      const row = document.createElement("div"); row.className = "row";
      const go = document.createElement("button"); go.type = "button"; go.textContent = "Send";
      const msg = document.createElement("div"); msg.className = "src";
      go.addEventListener("click", async () => {
        if (!contact.value.trim()) { msg.textContent = "Please enter an email or phone number."; return; }
        go.disabled = true; msg.textContent = "Sending...";
        try {
          const r = await fetch(api + "/escalate", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-Session-Token": token || "" },
            body: JSON.stringify({ contact: contact.value.trim(), note: note.value.trim() || null }),
          });
          const j = await r.json().catch(() => ({}));
          if (r.ok) { f.remove(); add("bot", j.message); }
          else { msg.textContent = typeof j.detail === "string" ? j.detail : "Please check the details and try again."; go.disabled = false; }
        } catch { msg.textContent = "Connection problem. Please try again."; go.disabled = false; }
      });
      row.append(go); f.append(contact, note, row, msg); el.appendChild(f); contact.focus();
    }
  }

  async function init() {
    if (!/^pk_[A-Za-z0-9_-]{8,}$/.test(key)) { err.textContent = "Add ?key=YOUR_SITE_KEY to the page address."; return; }
    let r;
    try { r = await fetch(api + "/config"); }
    catch { err.textContent = "Cannot reach the server. Is it running (uvicorn)?"; return; }
    if (r.status === 503) { err.textContent = "The service is temporarily unavailable. Is Docker Desktop (the database) running?"; return; }
    if (r.status === 404) { err.textContent = "Unknown site key. Check the ?key=... in the address."; return; }
    if (!r.ok) { err.textContent = "Could not load the chat (error " + r.status + ")."; return; }
    const cfg = await r.json();
    $("title").textContent = embed ? cfg.bot_name : cfg.bot_name + " · " + cfg.institution_name;
    document.title = cfg.bot_name + " · " + cfg.institution_name;
    const inst = (cfg.institution_name || "").trim();
    const letter = (inst[0] || (cfg.bot_name || "A")[0]).toUpperCase();
    $("logo").textContent = letter;
    $("emptyLogo").textContent = letter;
    $("barTitle").textContent = cfg.bot_name;
    if (cfg.welcome_message) $("heroText").textContent = cfg.welcome_message;
    welcome = cfg.welcome_message || "";
    $("online").hidden = false;
    if (token) {
      const h = await fetch(api + "/history", { headers: { "X-Session-Token": token } });
      if (h.ok) {
        for (const m of await h.json()) {
          const el = add(m.role === "user" ? "user" : "bot", m.content);
          if (m.role !== "user") renderRich(el, m.content);
          if (m.sources && m.sources.length) addSources(el, m.sources);
        }
      } else { token = null; }
    }
    if (!log.children.length) renderRich(add("bot", cfg.welcome_message), cfg.welcome_message);
    setFresh(!log.querySelector(".msg.user"));
  }

  function finish(bubble, answer, citations, escalate) {
    ready(bubble);
    renderRich(bubble, answer);
    addSources(bubble, citations);
    if (escalate) addHumanButton(bubble);
    log.scrollTop = log.scrollHeight;
  }
  function showHttpError(bubble, resp, j) {
    ready(bubble);
    bubble.textContent = (typeof j.detail === "string" && j.detail) || "Something went wrong.";
    if (resp.status === 401) token = null;
  }

  // Streamed answer (server-sent events). state.seen becomes true once anything arrived, so the
  // caller knows whether it is safe to ask again. Throws if the connection itself fails.
  async function sendStreamed(text, bubble, state) {
    let full = "";
    const resp = await fetch(api + "/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text, session_token: token }),
    });
    if (!resp.ok) { showHttpError(bubble, resp, await resp.json().catch(() => ({}))); state.seen = true; return; }
    const reader = resp.body.getReader(), dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const raw = buf.slice(0, i); buf = buf.slice(i + 2);
        const ev = (raw.match(/^event: (.*)$/m) || [])[1];
        let data = {};
        try { data = JSON.parse((raw.match(/^data: (.*)$/m) || [, "{}"])[1]); } catch { continue; }
        state.seen = true;
        if (ev === "meta") { token = data.session_token; store.set(token); }
        else if (ev === "status") { if (!full) { bubble.textContent = data.text; bubble.classList.add("status"); } }
        else if (ev === "token") { ready(bubble); full += data.text; bubble.textContent = full; log.scrollTop = log.scrollHeight; }
        else if (ev === "done") finish(bubble, data.answer, data.citations, data.escalate);
        else if (ev === "error") { ready(bubble); bubble.textContent = data.message; }
      }
    }
  }

  // Same question, one complete answer. Used when streaming does not work at all (some proxies and
  // tunnels, e.g. Cloudflare quick tunnels, do not pass server-sent events through).
  async function sendPlain(text, bubble) {
    bubble.textContent = "Thinking... this can take up to a minute.";
    bubble.classList.add("status");
    const resp = await fetch(api + "/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Session-Token": token || "" },
      body: JSON.stringify({ message: text, session_token: token }),
    });
    const j = await resp.json().catch(() => ({}));
    if (!resp.ok) { showHttpError(bubble, resp, j); return; }
    token = j.session_token; store.set(token);
    finish(bubble, j.answer, j.citations, j.escalate);
  }

  async function send(text) {
    err.textContent = "";
    setFresh(false);
    add("user", text);
    const bubble = add("bot", "…");
    bubble.classList.add("pending");
    const state = { seen: false };
    try { await sendStreamed(text, bubble, state); }
    catch (e) { if (state.seen) throw e; }  // broke off half way: do not ask (and bill the LLM) twice
    // Nothing at all came back through the stream (network error or an empty reply): the question
    // was not answered, so it is safe to ask once more the plain way.
    if (!state.seen) await sendPlain(text, bubble);
  }

  async function submit(text, focus) {
    sendBtn.disabled = true;
    try { await send(text); } catch { err.textContent = "Connection problem. Please try again."; }
    sendBtn.disabled = false;
    if (focus) input.focus();
  }
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    input.value = "";
    submit(text, true);
  });

  // Suggested questions: plain questions, sent exactly as if typed.
  const SUGGESTED = [
    ["How do I apply?", "How do I apply?"],
    ["Tuition fees", "What are the tuition fees?"],
    ["Seats in each programme", "How many seats are there in each programme?"],
    ["Hostel fees", "What are the hostel fees?"],
    ["Important dates", "What are the important dates?"],
    ["Documents I need", "Which documents do I need?"],
  ];
  const svg = (d) => {
    const ns = "http://www.w3.org/2000/svg";
    const el = document.createElementNS(ns, "svg");
    el.setAttribute("viewBox", "0 0 24 24"); el.setAttribute("width", "18"); el.setAttribute("height", "18");
    el.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", d); path.setAttribute("fill", "none"); path.setAttribute("stroke", "currentColor");
    path.setAttribute("stroke-width", "2"); path.setAttribute("stroke-linecap", "round"); path.setAttribute("stroke-linejoin", "round");
    el.appendChild(path);
    return el;
  };
  for (const [label, question] of SUGGESTED) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "card"; b.title = question;
    const arrow = svg("M5 12h14M13 6l6 6-6 6"); arrow.setAttribute("class", "arrow");
    b.append(svg("M9 18h6M10 21h4M12 3a6 6 0 0 0-3.5 10.9c.6.5 1 1.2 1 2.1h5c0-.9.4-1.6 1-2.1A6 6 0 0 0 12 3z"), label, arrow);
    b.addEventListener("click", () => { if (!sendBtn.disabled) submit(question, false); });
    $("cards").appendChild(b);
  }
  $("newChat").addEventListener("click", () => {
    token = null;
    try { sessionStorage.removeItem("tok:" + key); } catch { /* storage blocked */ }
    log.textContent = ""; err.textContent = "";
    if (welcome) renderRich(add("bot", welcome), welcome);
    setFresh(true); setMenu(false);
  });
  $("talkBtn").addEventListener("click", () => {
    setMenu(false); setFresh(false);
    const open = document.querySelector(".hform input");
    if (open) { open.focus(); return; }
    const b = add("bot", "Leave your email or phone number and someone from the admissions team will get back to you.");
    showHandoffForm(b);
  });
  init();
})();
