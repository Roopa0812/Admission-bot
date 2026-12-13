import fs from "node:fs";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// UI behaviour added with the sidebar redesign: welcome state, suggestion cards, rich answers,
// new chat, mobile menu, and the rule that answer text never becomes markup.
const read = (rel) => fs.readFileSync(fileURLToPath(new URL(rel, import.meta.url)), "utf8");
const HTML = read("../../../chat/index.html");
const CHAT_JS = read("../../../chat/assets/chat.js");
const KEY = "pk_chatuikey1234567";
const CONFIG = { bot_name: "Admit Buddy", institution_name: "Demo College", welcome_message: "Hi there!", languages: ["en"] };

function page(search) {
  window.history.pushState({}, "", `/chat${search}`);
  document.body.className = "";
  document.body.innerHTML = HTML.match(/<body>([\s\S]*)<\/body>/)[1].replace(/<script[^>]*><\/script>/g, "");
  (0, eval)(CHAT_JS);
}
const enc = new TextEncoder();
const sse = (events) =>
  new Response(
    new ReadableStream({
      start(c) {
        for (const [ev, data] of events) c.enqueue(enc.encode(`event: ${ev}\ndata: ${JSON.stringify(data)}\n\n`));
        c.close();
      },
    }),
    { status: 200, headers: { "Content-Type": "text/event-stream" } },
  );
const json = (data, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } }));
function stubFetch(routes) {
  const calls = [];
  vi.stubGlobal("fetch", vi.fn((url, opts = {}) => {
    calls.push({ url, opts });
    const handler = routes[`${opts.method || "GET"} ${url}`];
    return handler ? handler(opts) : json({ detail: "no mock" }, 404);
  }));
  return calls;
}
const $ = (id) => document.getElementById(id);
const answer = (text, citations = []) => ({
  [`GET /api/v1/public/${KEY}/config`]: () => json(CONFIG),
  [`POST /api/v1/public/${KEY}/chat/stream`]: () =>
    Promise.resolve(sse([["meta", { session_token: "t1" }], ["done", { answer: text, escalate: false, citations }]])),
});
const ask = (q) => { $("q").value = q; $("f").dispatchEvent(new Event("submit", { cancelable: true, bubbles: true })); };

beforeEach(() => { sessionStorage.clear(); localStorage.clear(); });
afterEach(() => vi.unstubAllGlobals());

describe("welcome state and suggestions", () => {
  it("starts on the welcome screen, shows the bot and college, and leaves it after the first question", async () => {
    stubFetch(answer("Fees are listed."));
    page(`?key=${KEY}`);
    await vi.waitFor(() => expect(document.body.classList.contains("fresh")).toBe(true));
    expect($("barTitle").textContent).toBe("Admit Buddy");
    expect($("logo").textContent).toBe("D");
    expect($("heroText").textContent).toBe("Hi there!");
    expect($("online").hidden).toBe(false);
    ask("fees?");
    await vi.waitFor(() => expect($("log").textContent).toContain("Fees are listed."));
    expect(document.body.classList.contains("fresh")).toBe(false);
  });

  it("does not show the welcome screen again for a returning visitor with history", async () => {
    sessionStorage.setItem(`tok:${KEY}`, "old");
    stubFetch({
      [`GET /api/v1/public/${KEY}/config`]: () => json(CONFIG),
      [`GET /api/v1/public/${KEY}/history`]: () => json([{ role: "user", content: "hi" }, { role: "assistant", content: "Hello", sources: [] }]),
    });
    page(`?key=${KEY}`);
    await vi.waitFor(() => expect($("log").textContent).toContain("Hello"));
    expect(document.body.classList.contains("fresh")).toBe(false);
  });

  it("sends the full question when a suggestion card is clicked", async () => {
    const calls = stubFetch(answer("Apply online."));
    page(`?key=${KEY}`);
    await vi.waitFor(() => expect(document.querySelectorAll("#cards .card").length).toBeGreaterThanOrEqual(4));
    const card = [...document.querySelectorAll("#cards .card")].find((b) => b.textContent.includes("How do I apply?"));
    card.click();
    await vi.waitFor(() => expect($("log").textContent).toContain("Apply online."));
    const sent = calls.find((c) => c.url.endsWith("/chat/stream"));
    expect(JSON.parse(sent.opts.body).message).toBe("How do I apply?");
  });

  it("New chat forgets the session and returns to the welcome screen", async () => {
    stubFetch(answer("Some answer."));
    page(`?key=${KEY}`);
    await vi.waitFor(() => expect(document.body.classList.contains("fresh")).toBe(true));
    ask("question");
    await vi.waitFor(() => expect(sessionStorage.getItem(`tok:${KEY}`)).toBe("t1"));
    $("newChat").click();
    expect(sessionStorage.getItem(`tok:${KEY}`)).toBeNull();
    expect(document.body.classList.contains("fresh")).toBe(true);
    expect($("log").textContent).toBe("Hi there!");
    expect($("log").textContent).not.toContain("Some answer.");
  });

  it("opens the contact form from the sidebar", async () => {
    stubFetch(answer("x"));
    page(`?key=${KEY}`);
    await vi.waitFor(() => expect($("online").hidden).toBe(false));
    $("talkBtn").click();
    expect(document.querySelector(".hform input")).toBeTruthy();
    expect(document.body.classList.contains("fresh")).toBe(false);
  });
});

describe("answers", () => {
  it("shows bullet lists, bold text and numbered steps as real list elements", async () => {
    stubFetch(answer("To apply:\n* Register online [1]\n* Pay **Rs. 1,000**\n\nThen:\n1. Appear for the test\n2. Attend counselling"));
    page(`?key=${KEY}`);
    await vi.waitFor(() => expect(document.body.classList.contains("fresh")).toBe(true));
    ask("how do i apply");
    await vi.waitFor(() => expect(document.querySelectorAll("#log .bot ul li").length).toBe(2));
    const bubble = document.querySelectorAll("#log .bot")[1];
    expect(bubble.querySelectorAll("ol li")).toHaveLength(2);
    expect(bubble.querySelector("strong").textContent).toBe("Rs. 1,000");
    expect(bubble.querySelector(".cite").textContent).toBe("[1]");
    expect(bubble.textContent).not.toContain("* ");
  });

  it("never turns answer text into markup", async () => {
    stubFetch(answer('<img src=x onerror="window.__pwned=1"> and <b>bold</b>\n* <script>window.__pwned=2</script>'));
    page(`?key=${KEY}`);
    await vi.waitFor(() => expect(document.body.classList.contains("fresh")).toBe(true));
    ask("x");
    await vi.waitFor(() => expect($("log").textContent).toContain("<img src=x"));
    expect($("log").querySelector("img")).toBeNull();
    expect($("log").querySelector("script")).toBeNull();
    expect($("log").querySelector("b")).toBeNull();
    expect(window.__pwned).toBeUndefined();
  });
});

describe("menu and colours", () => {
  it("opens and closes the mobile menu", async () => {
    stubFetch(answer("x"));
    page(`?key=${KEY}`);
    $("menuBtn").click();
    expect(document.body.classList.contains("menu-open")).toBe(true);
    expect($("menuBtn").getAttribute("aria-expanded")).toBe("true");
    $("scrim").click();
    expect(document.body.classList.contains("menu-open")).toBe(false);
  });

  it("uses readable text on a light custom accent colour and tints the sidebar with it", async () => {
    stubFetch(answer("x"));
    page(`?key=${KEY}&accent=ffd54f`);
    const style = document.documentElement.style;
    expect(style.getPropertyValue("--accent")).toBe("#ffd54f");
    expect(style.getPropertyValue("--accent-ink")).toBe("#111827");
    expect(style.getPropertyValue("--side")).toBe("#ffd54f");
    page(`?key=${KEY}&accent=0b3d91`);
    expect(document.documentElement.style.getPropertyValue("--accent-ink")).toBe("#ffffff");
  });

  it("embedded in a website: no sidebar chrome logic, close button shown", async () => {
    stubFetch(answer("x"));
    page(`?key=${KEY}&embed=1`);
    expect(document.body.classList.contains("embed")).toBe(true);
    expect($("close").hidden).toBe(false);
    await vi.waitFor(() => expect($("title").textContent).toBe("Admit Buddy"));
  });
});
