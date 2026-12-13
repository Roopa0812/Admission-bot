import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import App from "../App.jsx";
import { mockFetch, tokens } from "./helpers.jsx";

const BASE = "/api/v1/admin/demo-college";
const baseRoutes = (role) => ({
  "POST /api/v1/auth/login": tokens(role),
  [`GET ${BASE}/sources`]: [],
});

async function signIn(role, extra = {}) {
  const m = mockFetch({ ...baseRoutes(role), ...extra });
  render(<App />);
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("Email"), "owner@demo.test");
  await user.type(screen.getByLabelText("Password"), "Admit#Buddy2027");
  await user.click(screen.getByRole("button", { name: "Sign in" }));
  return { m, user };
}

describe("login and navigation", () => {
  it("signs in and shows the dashboard and sources page", async () => {
    const { m } = await signIn("owner");
    expect(await screen.findByText("Admission Bot")).toBeInTheDocument();
    expect(screen.queryByText("Demo College")).not.toBeInTheDocument(); // the institution name is not repeated
    expect(await screen.findByText("Knowledge sources")).toBeInTheDocument();
    const login = m.calls.find((c) => c.key === "POST /api/v1/auth/login");
    expect(JSON.parse(login.opts.body)).toEqual({
      email: "owner@demo.test",
      password: "Admit#Buddy2027",
    });
    expect(sessionStorage.getItem("ab_refresh")).toBe("refresh-1");
  });

  it("shows the server's message for a wrong password", async () => {
    mockFetch({ "POST /api/v1/auth/login": [{ detail: "Incorrect email or password." }, 401] });
    render(<App />);
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Email"), "a@b.test");
    await user.type(screen.getByLabelText("Password"), "wrongwrongwrong");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Incorrect email or password.");
  });

  it("hides admin-only pages and buttons from staff", async () => {
    await signIn("staff");
    await screen.findByText("Knowledge sources");
    expect(screen.queryByRole("link", { name: "Websites" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Staff" })).toBeNull();
    expect(screen.queryByText("Upload document")).toBeNull();
    expect(screen.getByRole("link", { name: "Conversations" })).toBeInTheDocument();
  });

  it("shows every page to an owner and lets them sign out", async () => {
    const { user } = await signIn("owner");
    await screen.findByText("Knowledge sources");
    for (const name of ["Websites", "Staff", "Settings", "Unanswered"]) {
      expect(screen.getByRole("link", { name })).toBeInTheDocument();
    }
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByText("Staff sign in")).toBeInTheDocument();
    expect(sessionStorage.getItem("ab_refresh")).toBeNull();
  });

  it("restores the session from the stored refresh token on reload", async () => {
    sessionStorage.setItem("ab_refresh", "refresh-1");
    mockFetch({ "POST /api/v1/auth/refresh": tokens("admin"), [`GET ${BASE}/sources`]: [] });
    render(<App />);
    expect(await screen.findByText("Knowledge sources")).toBeInTheDocument();
  });
});

describe("sources page", () => {
  const sources = [
    {
      id: "s1", type: "document", name: "fees.md", status: "ready", error: null,
      chunk_count: 8, last_synced_at: "2026-11-26T04:55:01Z", created_at: "2026-11-26T04:54:55Z",
      url: null, page_count: 1, report: null,
    },
    {
      id: "s2", type: "website", name: "localhost:9000", status: "failed", error: "Site is down",
      chunk_count: 6, last_synced_at: null, created_at: "2026-11-26T04:54:55Z",
      url: "http://localhost:9000/", page_count: 5,
      report: { fetched: 6, indexed: 5, changed: 5, removed: 0, unchanged: 0, skipped: { robots: 2 }, errors: [] },
    },
  ];

  it("lists documents and websites, with the crawl report", async () => {
    await signIn("admin", { [`GET ${BASE}/sources`]: sources });
    expect(await screen.findByText("fees.md")).toBeInTheDocument();
    expect(screen.getByText("Site is down")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "http://localhost:9000/" })).toHaveAttribute(
      "href", "http://localhost:9000/");
    expect(screen.getByText(/5 pages indexed/)).toBeInTheDocument();
    expect(screen.getByText(/Skipped \(robots\): 2/)).toBeInTheDocument();
  });

  it("uploads a document as multipart form data", async () => {
    const { m, user } = await signIn("admin", {
      [`POST ${BASE}/sources/upload`]: [{ ...sources[0], id: "s9", name: "new.pdf", status: "pending" }, 202],
    });
    await screen.findByText("Knowledge sources");
    const file = new File(["hello"], "new.pdf", { type: "application/pdf" });
    await user.upload(document.querySelector('input[type="file"]'), file);
    await waitFor(() => expect(m.calls.some((c) => c.key === `POST ${BASE}/sources/upload`)).toBe(true));
    const call = m.calls.find((c) => c.key === `POST ${BASE}/sources/upload`);
    expect(call.opts.body).toBeInstanceOf(FormData);
    expect(call.opts.body.get("file").name).toBe("new.pdf");
    expect(await screen.findByText(/Uploaded new.pdf/)).toBeInTheDocument();
  });

  it("asks for confirmation before deleting", async () => {
    const { m, user } = await signIn("admin", {
      [`GET ${BASE}/sources`]: [sources[0]],
      [`DELETE ${BASE}/sources/s1`]: [null, 204],
    });
    await screen.findByText("fees.md");
    await user.click(screen.getByRole("button", { name: "Delete" }));
    expect(m.calls.some((c) => c.key.startsWith("DELETE"))).toBe(false);
    await user.click(screen.getByRole("button", { name: "Yes" }));
    await waitFor(() => expect(m.calls.some((c) => c.key === `DELETE ${BASE}/sources/s1`)).toBe(true));
  });
});
