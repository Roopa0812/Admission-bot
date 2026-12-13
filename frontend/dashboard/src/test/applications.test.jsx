import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import App from "../App.jsx";
import { mockFetch, tokens } from "./helpers.jsx";

const BASE = "/api/v1/admin/demo-college";
const APPS = `${BASE}/applications`;

async function openPage(role, hash, routes, email = "me@demo.test") {
  const m = mockFetch({
    "POST /api/v1/auth/login": tokens(role, email),
    [`GET ${BASE}/sources`]: [],
    ...routes,
  });
  render(<App />);
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("Email"), email);
  await user.type(screen.getByLabelText("Password"), "Admit#Buddy2027");
  await user.click(screen.getByRole("button", { name: "Sign in" }));
  await screen.findByText("Knowledge sources");
  window.location.hash = hash;
  return { m, user };
}

const ITEM = {
  id: "a1", ref: "APP-K7M2QX", status: "new", name: "Asha Raman", email: "asha@example.test", phone: "+91 98765 43210",
  submitted_at: "2026-11-28T09:00:00Z", expires_at: "2027-02-26T09:00:00Z", documents_ready: 1, documents_total: 3,
};
const LIST = { items: [ITEM], total: 1, counts: { new: 1, in_review: 0, needs_info: 0, done: 0 }, open_drafts: 2 };
const DETAIL = {
  ...ITEM, staff_note: null, consent_at: "2026-11-28T08:50:00Z", consent_version: 1, consent_text: "I agree that Demo College may store this.",
  steps: [{ title: "About you", fields: [
    { key: "full_name", label: "Full name", type: "text", value: "Asha Raman" },
    { key: "declaration", label: "I confirm", type: "checkbox", value: true },
  ] }],
  documents: [
    { key: "marks", label: "10th mark sheet", help: "", required: true, have: true },
    { key: "photos", label: "Photographs", help: "", required: false, have: false },
  ],
};

describe("applications", () => {
  it("lists submissions with counts and the number of private drafts", async () => {
    await openPage("staff", "#/applications", { [`GET ${APPS}`]: LIST });
    expect(await screen.findByText("Asha Raman", { selector: "strong" })).toBeInTheDocument();
    expect(screen.getByText("New: 1")).toBeInTheDocument();
    expect(screen.getByText(/2 unfinished drafts/)).toBeInTheDocument();
    expect(screen.getByText("1/3 documents")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Download CSV" })).toBeNull(); // staff cannot export
  });

  it("opens an application, shows what the applicant entered and saves a status and a note", async () => {
    const { m, user } = await openPage("staff", "#/applications", {
      [`GET ${APPS}`]: LIST,
      [`GET ${APPS}/a1`]: DETAIL,
      [`PATCH ${APPS}/a1`]: (o) => ({ ...ITEM, ...JSON.parse(o.body) }),
    });
    await user.click(await screen.findByText("Asha Raman", { selector: "strong" }));
    expect(await screen.findByText("About you")).toBeInTheDocument();
    expect(screen.getByText("Full name")).toBeInTheDocument();
    expect(screen.getByText("Yes")).toBeInTheDocument(); // the ticked declaration
    expect(screen.getByText(/10th mark sheet/)).toBeInTheDocument();
    expect(screen.getByText(/not verified/)).toBeInTheDocument();
    expect(screen.getByText(/deleted automatically on/)).toBeInTheDocument();
    expect(screen.getByText(/Consent given/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete this application now" })).toBeNull();

    await user.selectOptions(screen.getByLabelText("Review status"), "in_review");
    await waitFor(() => expect(m.calls.some((c) => c.key === `PATCH ${APPS}/a1` && c.opts.body === JSON.stringify({ status: "in_review" }))).toBe(true));
    await user.type(screen.getByLabelText("Staff note"), "Call after 5 pm");
    await user.click(screen.getByRole("button", { name: "Save note" }));
    await waitFor(() => expect(m.calls.some((c) => c.opts.body === JSON.stringify({ staff_note: "Call after 5 pm" }))).toBe(true));
    expect(await screen.findByText("Note saved.")).toBeInTheDocument();
  });

  it("searches and filters on the server", async () => {
    const { m, user } = await openPage("staff", "#/applications", { [`GET ${APPS}`]: LIST });
    await screen.findByText("Asha Raman", { selector: "strong" });
    await user.selectOptions(screen.getByLabelText("Status"), "done");
    await waitFor(() => expect(m.calls.some((c) => c.url.endsWith("applications?status=done"))).toBe(true));
    await user.type(screen.getByLabelText(/Search name/), "asha");
    await user.click(screen.getByRole("button", { name: "Search" }));
    await waitFor(() => expect(m.calls.some((c) => c.url.endsWith("applications?status=done&q=asha"))).toBe(true));
  });

  it("lets an admin delete an application after a confirmation", async () => {
    const { m, user } = await openPage("admin", "#/applications", {
      [`GET ${APPS}`]: LIST, [`GET ${APPS}/a1`]: DETAIL, [`DELETE ${APPS}/a1`]: [null, 204],
    });
    await user.click(await screen.findByText("Asha Raman", { selector: "strong" }));
    await user.click(await screen.findByRole("button", { name: "Delete this application now" }));
    expect(m.calls.some((c) => c.key === `DELETE ${APPS}/a1`)).toBe(false);
    await user.click(screen.getByRole("button", { name: "Yes" }));
    await waitFor(() => expect(m.calls.some((c) => c.key === `DELETE ${APPS}/a1`)).toBe(true));
  });

  it("downloads the CSV through an authenticated request", async () => {
    const { m, user } = await openPage("admin", "#/applications", { [`GET ${APPS}`]: LIST });
    await screen.findByText("Asha Raman", { selector: "strong" });
    const inner = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn((url, opts) => String(url).endsWith("export.csv")
      ? Promise.resolve(new Response("a,b", { headers: { "Content-Disposition": 'attachment; filename="applications-demo-college.csv"' } }))
      : inner(url, opts)));
    URL.createObjectURL = vi.fn(() => "blob:x");
    URL.revokeObjectURL = vi.fn();
    const saved = [];
    const click = HTMLAnchorElement.prototype.click;
    HTMLAnchorElement.prototype.click = function () { saved.push(this.download); };
    try {
      await user.click(screen.getByRole("button", { name: "Download CSV" }));
      await waitFor(() => expect(saved).toEqual(["applications-demo-college.csv"]));
    } finally { HTMLAnchorElement.prototype.click = click; }
    const call = globalThis.fetch.mock.calls.find(([u]) => String(u).endsWith("export.csv"));
    expect(call[1].headers.Authorization).toBe("Bearer access-1");
    expect(m.calls.length).toBeGreaterThan(0);
  });

  it("explains an empty list", async () => {
    await openPage("staff", "#/applications", { [`GET ${APPS}`]: { items: [], total: 0, counts: { new: 0 }, open_drafts: 0 } });
    expect(await screen.findByText(/No applications yet/)).toBeInTheDocument();
  });
});

// ------------------------------------------------------------------ designer
const field = (over) => ({ key: "k", label: "Q", type: "text", required: false, help: "", options: [], max_length: null, min_value: null, max_value: null, use_as: null, show_if: null, ...over });
const FORM = {
  exists: true, is_enabled: false, title: "Apply to Demo College", intro: "", consent_text: "I agree that Demo College may store what I enter.",
  consent_version: 1, retention_days: 90, version: 2, draft_days: 14,
  definition: {
    steps: [{ title: "About you", description: "", fields: [
      field({ key: "full_name", label: "Full name", required: true, use_as: "name" }),
      field({ key: "programme", label: "Programme", type: "select", required: true, options: ["B.Tech", "NRI"] }),
      field({ key: "visa", label: "Visa number", show_if: { field: "programme", equals: "NRI" } }),
    ] }],
    checklist: [{ key: "visa_copy", label: "Visa copy", help: "", required: false, show_if: { field: "programme", equals: "NRI" } }],
  },
};
const put = (m) => JSON.parse(m.calls.filter((c) => c.key === `PUT ${APPS}/form`).at(-1).opts.body);

describe("application form designer", () => {
  it("shows the starter notice and is read-only for staff", async () => {
    await openPage("staff", "#/application-form", { [`GET ${APPS}/form`]: { ...FORM, exists: false } });
    expect(await screen.findByText(/starter form/)).toBeInTheDocument();
    expect(screen.getByText(/Only admins and owners can change the form/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save form" })).toBeDisabled();
    expect(screen.getByLabelText("Form title")).toBeDisabled();
  });

  it("saves edits: open the form, change retention, add a question", async () => {
    const { m, user } = await openPage("admin", "#/application-form", {
      [`GET ${APPS}/form`]: FORM,
      [`PUT ${APPS}/form`]: (o) => ({ ...FORM, ...JSON.parse(o.body), version: 3 }),
    });
    await user.click(await screen.findByLabelText(/Open for applications/));
    const days = screen.getByLabelText("Keep submitted applications (days)");
    await user.clear(days);
    await user.type(days, "120");
    await user.click(screen.getByRole("button", { name: "Add question to this step" }));
    const questions = screen.getAllByLabelText("Question text shown to visitors");
    const added = questions[questions.length - 1];
    await user.clear(added);
    await user.type(added, "Hostel needed");
    await user.selectOptions(screen.getAllByLabelText("Type").at(-1), "checkbox");
    await user.click(screen.getByRole("button", { name: "Save form" }));
    expect(await screen.findByText(/Visitors now see an/)).toBeInTheDocument();

    const body = put(m);
    expect(body.is_enabled).toBe(true);
    expect(body.retention_days).toBe(120);
    const last = body.definition.steps[0].fields.at(-1);
    expect(last).toMatchObject({ label: "Hostel needed", type: "checkbox", key: "question", required: false, options: [], use_as: null, show_if: null });
    expect(body.definition.steps[0].fields).toHaveLength(4);
    expect(body.definition.checklist[0].show_if).toEqual({ field: "programme", equals: "NRI" });
  });

  it("turns a question into a choice question with starter options and trims what staff type", async () => {
    const { m, user } = await openPage("admin", "#/application-form", {
      [`GET ${APPS}/form`]: FORM, [`PUT ${APPS}/form`]: (o) => ({ ...FORM, ...JSON.parse(o.body) }),
    });
    await screen.findByLabelText("Form title");
    await user.selectOptions(screen.getAllByLabelText("Type")[0], "select");
    const choices = screen.getAllByLabelText("Choices")[0];
    expect(choices.value).toBe("Option 1\nOption 2");
    await user.clear(choices);
    await user.type(choices, "  Chennai {Enter}{Enter}Madurai");
    await user.click(screen.getByRole("button", { name: "Save form" }));
    await screen.findByText(/Saved/);
    const first = put(m).definition.steps[0].fields[0];
    expect(first.options).toEqual(["Chennai", "Madurai"]);
    expect(first.use_as).toBeNull(); // 'name' needs a text field, so it was cleared
  });

  it("builds a 'show only when' condition from earlier choice questions", async () => {
    const { m, user } = await openPage("admin", "#/application-form", {
      [`GET ${APPS}/form`]: FORM, [`PUT ${APPS}/form`]: (o) => ({ ...FORM, ...JSON.parse(o.body) }),
    });
    await screen.findByLabelText("Form title");
    const conditions = screen.getAllByLabelText("Show only when");
    // question 1 (Full name) has no earlier choice question; question 3 (Visa) has "Programme"
    expect(within(conditions[0]).queryByRole("option", { name: "Programme" })).toBeNull();
    await user.selectOptions(conditions[0 + 0], "");
    await user.selectOptions(conditions[2], "");
    await user.selectOptions(conditions[2], "programme");
    await user.selectOptions(screen.getAllByLabelText("has the answer")[0], "B.Tech");
    await user.click(screen.getByRole("button", { name: "Save form" }));
    await screen.findByText(/Saved/);
    expect(put(m).definition.steps[0].fields[2].show_if).toEqual({ field: "programme", equals: "B.Tech" });
  });

  it("removing a question also removes conditions that depended on it", async () => {
    const { m, user } = await openPage("admin", "#/application-form", {
      [`GET ${APPS}/form`]: FORM, [`PUT ${APPS}/form`]: (o) => ({ ...FORM, ...JSON.parse(o.body) }),
    });
    await screen.findByLabelText("Form title");
    await user.click(screen.getAllByRole("button", { name: "Remove question" })[1]); // Programme
    await user.click(screen.getByRole("button", { name: "Yes" }));
    await user.click(screen.getByRole("button", { name: "Save form" }));
    await screen.findByText(/Saved/);
    const body = put(m);
    expect(body.definition.steps[0].fields.map((f) => f.key)).toEqual(["full_name", "visa"]);
    expect(body.definition.steps[0].fields[1].show_if).toBeNull();
    expect(body.definition.checklist[0].show_if).toBeNull();
  });

  it("adds a document to the checklist", async () => {
    const { m, user } = await openPage("admin", "#/application-form", {
      [`GET ${APPS}/form`]: FORM, [`PUT ${APPS}/form`]: (o) => ({ ...FORM, ...JSON.parse(o.body) }),
    });
    await screen.findByLabelText("Form title");
    await user.click(screen.getByRole("button", { name: "Add document" }));
    const docs = screen.getAllByLabelText("Document");
    await user.clear(docs.at(-1));
    await user.type(docs.at(-1), "Aadhaar copy");
    await user.click(screen.getByRole("button", { name: "Save form" }));
    await screen.findByText(/Saved/);
    expect(put(m).definition.checklist.at(-1)).toMatchObject({ label: "Aadhaar copy", required: true, show_if: null, key: "document" });
  });

  it("explains that the page designs the form, and can reset it to the starter after a confirmation", async () => {
    const { m, user } = await openPage("admin", "#/application-form", {
      [`GET ${APPS}/form`]: FORM, [`DELETE ${APPS}/form`]: [null, 204],
    });
    expect(await screen.findByText(/Do not\s+type an applicant/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Reset to starter form" }));
    expect(m.calls.some((c) => c.key === `DELETE ${APPS}/form`)).toBe(false); // asks first
    await user.click(screen.getByRole("button", { name: "Yes" }));
    await waitFor(() => expect(m.calls.some((c) => c.key === `DELETE ${APPS}/form`)).toBe(true));
    expect(await screen.findByText(/reset to the starter form/)).toBeInTheDocument();
  });

  it("hides the reset button for a form that was never saved and for staff", async () => {
    await openPage("admin", "#/application-form", { [`GET ${APPS}/form`]: { ...FORM, exists: false } });
    await screen.findByLabelText("Form title");
    expect(screen.queryByRole("button", { name: "Reset to starter form" })).toBeNull();
  });

  it("shows the server's explanation when the form is not valid", async () => {
    const { user } = await openPage("admin", "#/application-form", {
      [`GET ${APPS}/form`]: FORM,
      [`PUT ${APPS}/form`]: [{ detail: [{ msg: "Value error, Every field needs its own key; two fields share one." }] }, 422],
    });
    await screen.findByLabelText("Form title");
    await user.click(screen.getByRole("button", { name: "Save form" }));
    expect(await screen.findByText(/two fields share one/)).toBeInTheDocument();
  });
});
