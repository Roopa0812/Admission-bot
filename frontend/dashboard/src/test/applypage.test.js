import fs from "node:fs";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const read = (rel) => fs.readFileSync(fileURLToPath(new URL(rel, import.meta.url)), "utf8");
const HTML = read("../../../chat/index.html");
const APPLY_JS = read("../../../chat/assets/apply.js");
const KEY = "pk_applypagekey12345";
const API = `/api/v1/public/${KEY}`;

const FORM = {
  title: "Apply to Demo College",
  intro: "It takes about five minutes.",
  consent_text: "I agree that Demo College may store what I enter.",
  consent_version: 3,
  retention_notice: "After you submit, your application is kept for 90 days and then deleted automatically.",
  version: 1,
  steps: [
    { title: "About you", description: "", fields: [
      { key: "full_name", label: "Full name", type: "text", required: true, help: "", options: [], use_as: "name", show_if: null },
      { key: "email", label: "Email address", type: "email", required: true, help: "", options: [], use_as: "email", show_if: null },
    ] },
    { title: "Programme", description: "", fields: [
      { key: "programme", label: "Programme", type: "select", required: true, help: "", options: ["B.Tech", "NRI"], show_if: null },
      { key: "visa", label: "Visa number", type: "text", required: true, help: "", options: [], show_if: { field: "programme", equals: "NRI" } },
      { key: "agree", label: "I confirm this is correct", type: "checkbox", required: true, help: "", options: [], show_if: null },
    ] },
  ],
  checklist: [
    { key: "marks", label: "10th mark sheet", help: "", required: true, show_if: null },
    { key: "passport", label: "Passport copy", help: "", required: false, show_if: { field: "programme", equals: "NRI" } },
  ],
};
const CONFIG = { bot_name: "Admit Buddy", institution_name: "Demo College", welcome_message: "Hi", languages: ["en"], applications_open: true };

const json = (data, status = 200) =>
  Promise.resolve(status === 204 ? new Response(null, { status }) : new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } }));

let calls;
function stubFetch(routes) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn((url, opts = {}) => {
    calls.push({ url, opts, method: (opts.method || "GET").toUpperCase(), body: opts.body ? JSON.parse(opts.body) : null });
    const handler = routes[`${(opts.method || "GET").toUpperCase()} ${url}`];
    if (!handler) return json({ detail: "no mock" }, 404);
    return handler(opts);
  }));
}
function page(search = "") {
  window.history.pushState({}, "", `/chat?key=${KEY}${search}`);
  document.body.innerHTML = HTML.match(/<body>([\s\S]*)<\/body>/)[1].replace(/<script[^>]*><\/script>/g, "");
  (0, eval)(APPLY_JS);
}
const panel = () => document.getElementById("apply");
const btn = (label) => [...panel().querySelectorAll("button")].find((b) => b.textContent === label);
const field = (key) => panel().querySelector(`[data-key="${key}"]`);
const type = (key, value) => { const e = field(key); e.value = value; e.dispatchEvent(new Event("input", { bubbles: true })); };
const choose = (key, value) => { const e = field(key); e.value = value; e.dispatchEvent(new Event("change", { bubbles: true })); };
const tick = (key) => { const e = field(key); e.checked = true; e.dispatchEvent(new Event("change", { bubbles: true })); };
const click = (label) => btn(label).click();
const heading = () => panel().querySelector("h2")?.textContent;

const base = (extra = {}) => ({
  [`GET ${API}/config`]: () => json(CONFIG),
  [`GET ${API}/apply/form`]: () => json(FORM),
  [`POST ${API}/apply/start`]: () => json({ token: "tok-123", ref: "APP-K7M2QX", expires_at: "2026-12-13T10:00:00Z" }, 201),
  [`PUT ${API}/apply/application`]: () => json({ saved: true, expires_at: "2026-12-13T10:00:00Z" }),
  ...extra,
});

async function openForm() {
  await vi.waitFor(() => expect(document.getElementById("applyBtn").hidden).toBe(false));
  document.getElementById("applyBtn").click();
  await vi.waitFor(() => expect(heading()).toBe("Apply to Demo College"));
}
async function startForm() {
  await openForm();
  panel().querySelector("#agree").click();
  click("Start application");
  await vi.waitFor(() => expect(heading()).toBe("About you"));
}

beforeEach(() => sessionStorage.clear());
afterEach(() => { vi.unstubAllGlobals(); document.body.className = ""; });

describe("apply button", () => {
  it("stays hidden while applications are closed", async () => {
    stubFetch({ [`GET ${API}/config`]: () => json({ ...CONFIG, applications_open: false }) });
    page();
    await vi.waitFor(() => expect(calls.length).toBeGreaterThan(0));
    await new Promise((r) => setTimeout(r, 20));
    expect(document.getElementById("applyBtn").hidden).toBe(true);
  });

  it("does nothing without a valid site key", () => {
    stubFetch({});
    window.history.pushState({}, "", "/chat");
    document.body.innerHTML = HTML.match(/<body>([\s\S]*)<\/body>/)[1];
    (0, eval)(APPLY_JS);
    expect(calls).toHaveLength(0);
  });
});

describe("consent", () => {
  it("shows the consent text and retention notice and sends nothing until the box is ticked", async () => {
    stubFetch(base());
    page();
    await openForm();
    expect(panel().textContent).toContain("may store what I enter");
    expect(panel().textContent).toContain("kept for 90 days");
    expect(btn("Start application").disabled).toBe(true);
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    panel().querySelector("#agree").click();
    expect(btn("Start application").disabled).toBe(false);
  });

  it("starts with the consent version it showed and keeps the token for this tab only", async () => {
    stubFetch(base());
    page();
    await startForm();
    const start = calls.find((c) => c.url.endsWith("/apply/start"));
    expect(start.body).toEqual({ consent: true, consent_version: 3 });
    expect(sessionStorage.getItem(`app:${KEY}`)).toBe("tok-123");
    expect(localStorage.length).toBe(0);
  });

  it("asks again when the consent text changed meanwhile", async () => {
    stubFetch(base({ [`POST ${API}/apply/start`]: () => json({ detail: "The consent text changed." }, 409) }));
    page();
    await openForm();
    panel().querySelector("#agree").click();
    click("Start application");
    await vi.waitFor(() => expect(panel().textContent).toContain("consent text changed"));
    expect(panel().querySelector("#agree")).not.toBeNull();
  });

  it("says so plainly when applications are closed", async () => {
    stubFetch(base({ [`GET ${API}/apply/form`]: () => json({ detail: "closed" }, 404) }));
    page();
    await vi.waitFor(() => expect(document.getElementById("applyBtn").hidden).toBe(false));
    document.getElementById("applyBtn").click();
    await vi.waitFor(() => expect(panel().textContent).toContain("not open right now"));
  });
});

describe("guidance for visitors", () => {
  it("says what to expect before starting, and what * means while filling in", async () => {
    stubFetch(base());
    page();
    await openForm();
    expect(panel().textContent).toContain("What to expect: 2 short steps, a list of documents to keep ready, then a review page.");
    panel().querySelector("#agree").click();
    click("Start application");
    await vi.waitFor(() => expect(heading()).toBe("About you"));
    expect(panel().textContent).toContain("Boxes marked * are required.");
  });

  it("shows example text inside the empty boxes", async () => {
    stubFetch(base());
    page();
    await startForm();
    expect(field("full_name").placeholder).toBe("e.g. Asha Raman");
    expect(field("email").placeholder).toBe("name@example.com");
    expect(field("full_name").value).toBe("");
  });

  it("lets the visitor start another application after submitting, keeping the first", async () => {
    stubFetch(base({ [`GET ${API}/apply/application`]: () => json({ ref: "APP-DONE22", status: "new", submitted: true, documents: [] }) }));
    page("&resume=tok-x");
    await vi.waitFor(() => expect(heading()).toBe("Application already submitted"));
    click("Start another application");
    await vi.waitFor(() => expect(heading()).toBe("Apply to Demo College"));
    expect(sessionStorage.getItem(`app:${KEY}`)).toBeNull();
    expect(calls.some((c) => c.method === "DELETE")).toBe(false); // the first one is not erased
  });
});

describe("filling in the form", () => {
  it("does not go on while a required field is empty or invalid, and sends nothing", async () => {
    stubFetch(base());
    page();
    await startForm();
    click("Next");
    await vi.waitFor(() => expect(panel().textContent).toContain("This field is required."));
    type("full_name", "Asha Raman");
    type("email", "not-an-email");
    click("Next");
    await vi.waitFor(() => expect(panel().textContent).toContain("Enter a valid email address."));
    expect(calls.some((c) => c.method === "PUT")).toBe(false);
    expect(field("email").getAttribute("aria-invalid")).toBe("true");
  });

  it("walks through every step, shows conditional questions and documents, and submits", async () => {
    stubFetch(base({
      [`POST ${API}/apply/application/submit`]: () => json({
        ref: "APP-K7M2QX", retention_days: 90, message: "Thank you! Your application reference is APP-K7M2QX.",
        documents: [{ key: "marks", label: "10th mark sheet", required: true, have: true }, { key: "passport", label: "Passport copy", required: false, have: false }],
      }),
    }));
    page();
    await startForm();
    type("full_name", "Asha Raman");
    type("email", "asha@example.test");
    click("Next");
    await vi.waitFor(() => expect(heading()).toBe("Programme"));
    const put1 = calls.filter((c) => c.method === "PUT").at(-1);
    expect(put1.body.answers).toEqual({ full_name: "Asha Raman", email: "asha@example.test" });
    expect(put1.opts.headers["X-Application-Token"]).toBe("tok-123");

    expect(field("visa")).toBeNull(); // hidden until NRI is chosen
    choose("programme", "NRI");
    expect(field("visa")).not.toBeNull();
    choose("programme", "B.Tech");
    expect(field("visa")).toBeNull();
    choose("programme", "NRI");
    type("visa", "V-123");
    tick("agree");
    click("Next");
    await vi.waitFor(() => expect(heading()).toBe("Documents to keep ready"));
    expect(panel().textContent).toContain("Passport copy"); // conditional document appears
    expect(panel().textContent).toContain("Nothing is uploaded");
    panel().querySelector("#d_marks").click();
    click("Next");
    await vi.waitFor(() => expect(heading()).toBe("Review and submit"));
    expect(panel().textContent).toContain("Asha Raman");
    expect(panel().textContent).toContain("V-123");
    expect(panel().textContent).toContain("Documents ticked: 1 of 2.");

    click("Submit application");
    await vi.waitFor(() => expect(heading()).toBe("Application received"));
    expect(panel().querySelector(".ref").textContent).toBe("APP-K7M2QX");
    expect(panel().textContent).toContain("deleted automatically after 90 days");
    const submit = calls.find((c) => c.url.endsWith("/application/submit"));
    expect(submit.body.answers.visa).toBe("V-123");
    expect(submit.body.checklist).toEqual({ marks: true, passport: false });
  });

  it("does not send answers to fields that are hidden again", async () => {
    stubFetch(base());
    page();
    await startForm();
    type("full_name", "Asha"); type("email", "a@b.co"); click("Next");
    await vi.waitFor(() => expect(heading()).toBe("Programme"));
    choose("programme", "NRI"); type("visa", "SECRET-VISA"); choose("programme", "B.Tech"); tick("agree");
    click("Next");
    await vi.waitFor(() => expect(heading()).toBe("Documents to keep ready"));
    const put = calls.filter((c) => c.method === "PUT").at(-1);
    expect(put.body.answers.visa).toBeUndefined();
    expect(put.body.checklist).toEqual({ marks: false });
  });

  it("shows the server's field errors next to the fields", async () => {
    stubFetch(base({ [`PUT ${API}/apply/application`]: () => json({ detail: { message: "Please fix the highlighted fields.", errors: { email: "Enter a valid email address." } } }, 422) }));
    page();
    await startForm();
    type("full_name", "Asha"); type("email", "a@b.co");
    click("Next");
    await vi.waitFor(() => expect(panel().textContent).toContain("Enter a valid email address."));
    expect(heading()).toBe("About you");
  });
});

describe("continue later, resume and delete", () => {
  it("gives a private link that contains the token", async () => {
    stubFetch(base());
    page();
    await startForm();
    type("full_name", "Asha");
    click("Save and continue later");
    await vi.waitFor(() => expect(heading()).toBe("Saved. Continue later"));
    const link = panel().querySelector("input.resume").value;
    expect(link).toContain(`/chat?key=${KEY}&resume=tok-123`);
    expect(panel().textContent).toContain("APP-K7M2QX");
    expect(panel().textContent).toContain("Keep the link private");
  });

  it("resumes from the link, fills the saved answers and removes the token from the address bar", async () => {
    stubFetch(base({
      [`GET ${API}/apply/application`]: () => json({ ref: "APP-K7M2QX", status: "draft", submitted: false, expires_at: "2026-12-13T10:00:00Z",
        answers: { full_name: "Asha Raman" }, checklist: { marks: true }, form_changed: false, form: FORM }),
    }));
    page("&resume=tok-abc");
    expect(location.search).not.toContain("resume");
    expect(location.search).toContain(`key=${KEY}`);
    await vi.waitFor(() => expect(heading()).toBe("About you"));
    expect(field("full_name").value).toBe("Asha Raman");
    const get = calls.find((c) => c.url.endsWith("/apply/application"));
    expect(get.opts.headers["X-Application-Token"]).toBe("tok-abc");
  });

  it("falls back to a fresh start when the saved link is dead", async () => {
    stubFetch(base({ [`GET ${API}/apply/application`]: () => json({ detail: "expired" }, 401) }));
    page("&resume=old");
    await vi.waitFor(() => expect(panel().textContent).toContain("no longer valid"));
    expect(panel().querySelector("#agree")).not.toBeNull();
    expect(sessionStorage.getItem(`app:${KEY}`)).toBeNull();
  });

  it("shows an already submitted application instead of an empty form", async () => {
    stubFetch(base({
      [`GET ${API}/apply/application`]: () => json({ ref: "APP-DONE22", status: "new", submitted: true, documents: [{ key: "marks", label: "10th mark sheet", required: true, have: true }] }),
    }));
    page("&resume=tok-x");
    await vi.waitFor(() => expect(heading()).toBe("Application already submitted"));
    expect(panel().textContent).toContain("APP-DONE22");
  });

  it("deletes the applicant's data after a confirmation", async () => {
    stubFetch(base({ [`DELETE ${API}/apply/application`]: () => json(null, 204) }));
    page();
    await startForm();
    click("Delete my application");
    expect(calls.some((c) => c.method === "DELETE")).toBe(false); // asks first
    click("Yes, delete everything");
    await vi.waitFor(() => expect(heading()).toBe("Your application was deleted"));
    expect(calls.some((c) => c.method === "DELETE")).toBe(true);
    expect(sessionStorage.getItem(`app:${KEY}`)).toBeNull();
  });
});

describe("safety", () => {
  it("shows text from the server as text, never as HTML", async () => {
    const evil = "<img src=x onerror=alert(1)>";
    stubFetch(base({ [`GET ${API}/apply/form`]: () => json({ ...FORM, title: evil, intro: evil, consent_text: evil,
      steps: [{ title: evil, description: evil, fields: [{ key: "a", label: evil, type: "select", required: false, help: evil, options: [evil, "b"], show_if: null }] }] }) }));
    page();
    await vi.waitFor(() => expect(document.getElementById("applyBtn").hidden).toBe(false));
    document.getElementById("applyBtn").click();
    await vi.waitFor(() => expect(heading()).toBe(evil));
    expect(panel().querySelector("img")).toBeNull();
    panel().querySelector("#agree").click();
    click("Start application");
    await vi.waitFor(() => expect(panel().querySelector("select")).not.toBeNull());
    expect(panel().querySelector("img")).toBeNull();
  });

  it("keeps the chat hidden while the form is open and brings it back", async () => {
    stubFetch(base());
    page();
    await openForm();
    expect(document.body.classList.contains("applying")).toBe(true);
    click("Back to chat");
    expect(document.body.classList.contains("applying")).toBe(false);
    expect(panel().hidden).toBe(true);
  });

  it("explains a connection problem instead of failing silently", async () => {
    stubFetch(base({ [`PUT ${API}/apply/application`]: () => Promise.reject(new TypeError("offline")) }));
    page();
    await startForm();
    type("full_name", "Asha"); type("email", "a@b.co");
    click("Next");
    await vi.waitFor(() => expect(panel().textContent).toContain("Connection problem"));
  });
});
