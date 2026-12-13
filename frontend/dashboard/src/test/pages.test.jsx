import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import App from "../App.jsx";
import { mockFetch, tokens } from "./helpers.jsx";

const BASE = "/api/v1/admin/demo-college";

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

describe("conversations", () => {
  it("lists conversations and opens a transcript with a source link", async () => {
    const { user } = await openPage("staff", "#/conversations", {
      [`GET ${BASE}/conversations`]: [
        { id: "c1", created_at: "2026-11-28T09:00:00Z", last_active_at: "2026-11-28T09:01:00Z",
          message_count: 6, escalated: true, handoff: { contact: "a@b.test" }, first_question: "when is the open house" },
      ],
      [`GET ${BASE}/conversations/c1`]: [
        { role: "user", content: "when is the open house", sources: [], confidence: null, created_at: "2026-11-28T09:00:00Z" },
        { role: "assistant", content: "On 14 Feb.", confidence: 0.71, created_at: "2026-11-28T09:00:30Z",
          sources: [{ n: 1, source: "localhost:9000", section: "Open House", url: "http://localhost:9000/admissions/open-house" },
                    { n: 2, source: "evil", section: null, url: "javascript:alert(1)" }] },
      ],
    });
    await user.click(await screen.findByText("when is the open house", { selector: "strong" }));
    expect(await screen.findByText("On 14 Feb.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "localhost:9000" })).toHaveAttribute(
      "href", "http://localhost:9000/admissions/open-house");
    expect(screen.queryByRole("link", { name: "evil" })).toBeNull(); // javascript: is never a link
    expect(screen.getByText(/wants a person: a@b.test/)).toBeInTheDocument();
  });

  it("filters to escalated conversations", async () => {
    const { m, user } = await openPage("staff", "#/conversations", { [`GET ${BASE}/conversations`]: [] });
    await user.click(await screen.findByLabelText(/Only conversations that asked/));
    await waitFor(() => expect(m.calls.some((c) => c.url.endsWith("conversations?escalated=true"))).toBe(true));
  });
});

describe("unanswered", () => {
  it("shows declined questions with a readable reason", async () => {
    await openPage("staff", "#/unanswered", {
      [`GET ${BASE}/unanswered`]: [
        { question: "average placement package", reason: "no_relevant_context", at: "2026-11-28T09:00:00Z" },
      ],
    });
    expect(await screen.findByText("average placement package")).toBeInTheDocument();
    expect(screen.getByText("Nothing relevant in the knowledge base")).toBeInTheDocument();
  });
});

describe("settings", () => {
  const data = {
    institution_name: "Demo College", institution_type: "college", site_key: "pk_test",
    bot_name: "Admit Buddy", welcome_message: "Hi!", escalation_email: "adm@demo.test",
    languages: ["en"], allowed_origins: ["http://localhost:3000"],
  };

  it("lets an admin save changes (and not rename the institution)", async () => {
    const { m, user } = await openPage("admin", "#/settings", {
      [`GET ${BASE}/settings`]: data, [`PUT ${BASE}/settings`]: data,
    });
    const bot = await screen.findByLabelText("Bot name");
    expect(screen.getByLabelText(/Institution name/)).toBeDisabled();
    await user.clear(bot);
    await user.type(bot, "Helper");
    await user.click(screen.getByLabelText("Hindi"));
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    await screen.findByText("Settings saved.");
    const put = m.calls.find((c) => c.key === `PUT ${BASE}/settings`);
    const body = JSON.parse(put.opts.body);
    expect(body.bot_name).toBe("Helper");
    expect(body.languages).toEqual(["en", "hi"]);
    expect(body.allowed_origins).toEqual(["http://localhost:3000"]);
    expect(body.institution_name).toBeUndefined();
  });

  it("shows the one-line embed snippet and the hosted chat link", async () => {
    await openPage("staff", "#/settings", { [`GET ${BASE}/settings`]: data });
    const code = await screen.findByText(/widget\.js/);
    expect(code.textContent).toBe(
      `<script src="${window.location.origin}/widget.js" data-key="pk_test" defer></script>`);
    expect(screen.getByRole("link", { name: `${window.location.origin}/chat?key=pk_test` })).toBeInTheDocument();
  });

  it("is read-only for staff", async () => {
    await openPage("staff", "#/settings", { [`GET ${BASE}/settings`]: data });
    expect(await screen.findByText(/Only admins and owners can change settings/)).toBeInTheDocument();
    expect(screen.getByLabelText("Bot name")).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Save settings" })).toBeNull();
  });
});

describe("staff accounts", () => {
  const users = [
    { id: "u-1", email: "me@demo.test", role: "admin", is_active: true, created_at: "2026-11-01T00:00:00Z" },
    { id: "u-2", email: "staffer@demo.test", role: "staff", is_active: true, created_at: "2026-11-02T00:00:00Z" },
    { id: "u-3", email: "boss@demo.test", role: "owner", is_active: true, created_at: "2026-11-03T00:00:00Z" },
  ];

  it("an admin can create only staff and manage only staff", async () => {
    const { m, user } = await openPage("admin", "#/users", {
      [`GET ${BASE}/users`]: users,
      [`POST ${BASE}/users`]: [{ ...users[1], id: "u-4", email: "new@demo.test" }, 201],
    });
    await screen.findByText("staffer@demo.test");
    expect(screen.getAllByRole("button", { name: "Disable" })).toHaveLength(1); // not self, not the owner
    const roleSelect = screen.getByLabelText("Role");
    expect(Array.from(roleSelect.options).map((o) => o.value)).toEqual(["staff"]);
    await user.type(screen.getByLabelText("Email"), "New@Demo.test");
    await user.type(screen.getByLabelText(/Temporary password/), "Another#Pass99");
    await user.click(screen.getByRole("button", { name: "Create account" }));
    await screen.findByText(/Created new@demo.test/);
    const post = m.calls.find((c) => c.key === `POST ${BASE}/users`);
    expect(JSON.parse(post.opts.body)).toEqual({
      email: "New@Demo.test", password: "Another#Pass99", role: "staff" });
  });

  it("an owner can pick any role and change someone's role", async () => {
    const { m, user } = await openPage("owner", "#/users", {
      [`GET ${BASE}/users`]: users, [`PATCH ${BASE}/users/u-2`]: users[1],
    });
    await screen.findByText("staffer@demo.test");
    expect(Array.from(screen.getByLabelText("Role").options).map((o) => o.value))
      .toEqual(["staff", "admin", "owner"]);
    await user.selectOptions(screen.getByLabelText("Role of staffer@demo.test"), "admin");
    await waitFor(() => expect(m.calls.some((c) => c.key === `PATCH ${BASE}/users/u-2`)).toBe(true));
    const patch = m.calls.find((c) => c.key === `PATCH ${BASE}/users/u-2`);
    expect(JSON.parse(patch.opts.body)).toEqual({ role: "admin" });
  });

  it("shows the server's error, e.g. weak password", async () => {
    const { user } = await openPage("admin", "#/users", {
      [`GET ${BASE}/users`]: users,
      [`POST ${BASE}/users`]: [{ detail: "Password must be at least 10 characters." }, 422],
    });
    await screen.findByText("staffer@demo.test");
    await user.type(screen.getByLabelText("Email"), "x@demo.test");
    await user.type(screen.getByLabelText(/Temporary password/), "short");
    await user.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("at least 10 characters");
  });
});

describe("websites", () => {
  const domain = {
    domain: "college.edu", verified: false, verified_at: null, token: "tok123",
    instructions: { file: { url_path: "/.well-known/admissionbot-verify.txt", content: "tok123" },
                    meta_tag: '<meta name="admissionbot-verification" content="tok123">' },
  };

  it("shows ownership instructions and verifies a domain", async () => {
    const { m, user } = await openPage("admin", "#/websites", {
      [`GET ${BASE}/domains`]: [domain],
      [`POST ${BASE}/domains/verify`]: { domain: "college.edu", verified: false, detail: "Token file not found." },
    });
    expect(await screen.findByText("college.edu")).toBeInTheDocument();
    expect(screen.getAllByText("tok123").length).toBeGreaterThan(0);
    await user.click(screen.getByRole("button", { name: "Check now" }));
    expect(await screen.findByText("Token file not found.")).toBeInTheDocument();
    const call = m.calls.find((c) => c.key === `POST ${BASE}/domains/verify`);
    expect(JSON.parse(call.opts.body)).toEqual({ domain: "college.edu" });
  });

  it("starts a crawl and explains an unverified-domain refusal", async () => {
    const { user } = await openPage("admin", "#/websites", {
      [`GET ${BASE}/domains`]: [],
      [`POST ${BASE}/sources/website`]: [{ detail: "Verify ownership of college.edu first." }, 403],
    });
    await user.type(await screen.findByLabelText("Start address"), "https://college.edu/admissions");
    await user.click(screen.getByRole("button", { name: "Start crawling" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Verify ownership of college.edu first.");
  });
});

describe("account", () => {
  it("rejects mismatching new passwords without calling the server", async () => {
    const { m, user } = await openPage("staff", "#/account", {});
    await user.type(await screen.findByLabelText("Current password"), "Admit#Buddy2027");
    await user.type(screen.getByLabelText(/^New password \(/), "NewPassword#1");
    await user.type(screen.getByLabelText("New password again"), "different#1");
    await user.click(screen.getByRole("button", { name: "Change password" }));
    expect(await screen.findByText("The two new passwords differ.")).toBeInTheDocument();
    expect(m.calls.some((c) => c.key.includes("change-password"))).toBe(false);
  });
});
