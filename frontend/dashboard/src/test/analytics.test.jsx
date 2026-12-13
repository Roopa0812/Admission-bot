import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import App from "../App.jsx";
import { mockFetch, tokens } from "./helpers.jsx";

const BASE = "/api/v1/admin/demo-college";

const topic = (key, label, count) => ({ topic: key, label, count });
const REPORT = (days = 30, total = 10) => ({
  days,
  since: "2026-11-13T00:00:00Z",
  total_questions: total,
  by_topic: [
    topic("scholarships", "Scholarships", 1),
    topic("hostel", "Hostel", 0),
    topic("dates", "Dates", 0),
    topic("fees", "Fees", 4),
    topic("eligibility", "Eligibility", 2),
    topic("how_to_apply", "How to apply", 1),
    topic("placements", "Placements", 0),
    topic("programmes", "Programmes", 0),
    topic("other", "Other", 2),
  ],
  by_source: { database: 3, documents: 5, not_answered: 2 },
  unanswered_by_reason: [
    { reason: "no_relevant_context", count: 1 },
    { reason: "user_requested_human", count: 1 },
  ],
  truncated: false,
  topics_are_estimates: true,
});

async function openAnalytics(role, analytics) {
  const m = mockFetch({
    "POST /api/v1/auth/login": tokens(role),
    [`GET ${BASE}/sources`]: [],
    [`GET ${BASE}/analytics`]: analytics,
  });
  render(<App />);
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("Email"), "me@demo.test");
  await user.type(screen.getByLabelText("Password"), "Admit#Buddy2027");
  await user.click(screen.getByRole("button", { name: "Sign in" }));
  await screen.findByText("Knowledge sources");
  await user.click(screen.getByRole("link", { name: "Analytics" }));
  return { m, user };
}

describe("analytics page", () => {
  it("shows totals, the source split, topics and reasons", async () => {
    const { m } = await openAnalytics("staff", REPORT());
    expect(await screen.findByRole("heading", { name: "Analytics" })).toBeInTheDocument();
    expect(await screen.findByText("Answered from the database")).toBeInTheDocument();
    expect(screen.getByText("30% of questions")).toBeInTheDocument(); // 3 of 10
    expect(screen.getByText("50% of questions")).toBeInTheDocument(); // 5 of 10
    expect(screen.getByText("20% of questions")).toBeInTheDocument(); // 2 of 10
    const topics = within(screen.getByRole("list", { name: "Questions by topic" }));
    expect(topics.getByText("Fees")).toBeInTheDocument();
    expect(topics.queryByText("Hostel")).toBeNull(); // topics with 0 questions are hidden
    expect(screen.getByText("Nothing relevant in the knowledge base")).toBeInTheDocument();
    expect(screen.getByText("Asked to talk to a person")).toBeInTheDocument();
    expect(screen.getByText(/good guide, not\s+exact/)).toBeInTheDocument();
    expect(m.calls.some((c) => c.url === `${BASE}/analytics?days=30`)).toBe(true);
  });

  it("switches between 7, 30 and 90 days and asks the server again", async () => {
    let seen = [];
    const { m, user } = await openAnalytics("staff", (opts) => REPORT(30));
    await screen.findByText("Answered from the database");
    expect(screen.getByRole("button", { name: "Last 30 days" })).toHaveAttribute("aria-pressed", "true");
    await user.click(screen.getByRole("button", { name: "Last 7 days" }));
    await waitFor(() => expect(m.calls.some((c) => c.url.endsWith("analytics?days=7"))).toBe(true));
    expect(screen.getByRole("button", { name: "Last 7 days" })).toHaveAttribute("aria-pressed", "true");
    await user.click(screen.getByRole("button", { name: "Last 90 days" }));
    await waitFor(() => expect(m.calls.some((c) => c.url.endsWith("analytics?days=90"))).toBe(true));
    seen = m.calls.filter((c) => c.key === `GET ${BASE}/analytics`).map((c) => c.url);
    expect(seen.length).toBeGreaterThanOrEqual(3);
  });

  it("says so when there were no questions", async () => {
    await openAnalytics("staff", { ...REPORT(7, 0), by_source: { database: 0, documents: 0, not_answered: 0 }, unanswered_by_reason: [] });
    expect(await screen.findByText("No questions in the last 7 days.")).toBeInTheDocument();
    expect(screen.queryByText("Answered from the database")).toBeNull();
  });

  it("says when every question was answered", async () => {
    await openAnalytics("staff", { ...REPORT(), by_source: { database: 3, documents: 7, not_answered: 0 }, unanswered_by_reason: [] });
    expect(await screen.findByText("Every question in this period was answered.")).toBeInTheDocument();
  });

  it("shows the server's error message", async () => {
    await openAnalytics("staff", [{ detail: "The service is temporarily unavailable." }, 503]);
    expect(await screen.findByText(/temporarily unavailable/)).toBeInTheDocument();
  });

  it("is in the menu for staff", async () => {
    mockFetch({ "POST /api/v1/auth/login": tokens("staff"), [`GET ${BASE}/sources`]: [] });
    render(<App />);
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Email"), "me@demo.test");
    await user.type(screen.getByLabelText("Password"), "Admit#Buddy2027");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await screen.findByText("Knowledge sources");
    expect(screen.getByRole("link", { name: "Analytics" })).toBeInTheDocument();
  });
});
