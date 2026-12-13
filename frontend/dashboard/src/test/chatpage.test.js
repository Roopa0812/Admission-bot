import fs from "node:fs";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const read = (rel) => fs.readFileSync(fileURLToPath(new URL(rel, import.meta.url)), "utf8");
const HTML = read("../../../chat/index.html");
const CHAT_JS = read("../../../chat/assets/chat.js");
const KEY = "pk_chatpagekey123456";
const CONFIG = { bot_name: "Admit Buddy", institution_name: "Demo College", welcome_message: "Hi there!", languages: ["en"] };

function page(search) {
  window.history.pushState({}, "", `/chat${search}`);
  document.body.innerHTML = HTML.match(/<body>([\s\S]*)<\/body>/)[1].replace(/<script[^>]*><\/script>/, "");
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
    const handler = routes[`${(opts.method || "GET")} ${url}`];
    if (!handler) return json({ detail: "no mock" }, 404);
    return handler(opts);
  }));
  return calls;
}
const text = () => document.getElementById("log").textContent;
const send = async (q) => {
  const input = document.getElementById("q");
  input.value = q;
  document.getElementById("f").dispatchEvent(new Event("submit", { cancelable: true, bubbles: true }));
};

beforeEach(() => sessionStorage.clear());
afterEach(() => vi.unstubAllGlobals());

describe("hosted chat page", () => {
  it("shows the bot name and welcome message", async () => {
    stubFetch({ [`GET /api/v1/public/${KEY}/config`]: () => json(CONFIG) });
    page(`?key=${KEY}`);
    await vi.waitFor(() => expect(text()).toContain("Hi there!"));
    expect(document.getElementById("title").textContent).toBe("Admit Buddy · Demo College");
  });

  it("explains a missing, unknown or unreachable setup in plain words", async () => {
    const calls = stubFetch({});
    page("");
    expect(document.getElementById("err").textContent).toContain("?key=");
    expect(calls).toHaveLength(0);

    stubFetch({ [`GET /api/v1/public/${KEY}/config`]: () => json({ detail: "Unknown site key" }, 404) });
    page(`?key=${KEY}`);
    await vi.waitFor(() => expect(document.getElementById("err").textContent).toContain("Unknown site key"));

    stubFetch({ [`GET /api/v1/public/${KEY}/config`]: () => json({ detail: "x" }, 503) });
    page(`?key=${KEY}`);
    await vi.waitFor(() => expect(document.getElementById("err").textContent).toContain("Docker"));

    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("offline")));
    page(`?key=${KEY}`);
    await vi.waitFor(() => expect(document.getElementById("err").textContent).toContain("Cannot reach"));
  });

  it("streams an answer: progress message, then text, then clickable sources", async () => {
    stubFetch({
      [`GET /api/v1/public/${KEY}/config`]: () => json(CONFIG),
      [`POST /api/v1/public/${KEY}/chat/stream`]: () =>
        Promise.resolve(sse([
          ["meta", { session_token: "tok-1" }],
          ["status", { text: "Searching the admission documents..." }],
          ["token", { text: "The open house is " }],
          ["token", { text: "on 14 February." }],
          ["done", {
            answer: "The open house is on 14 February.", escalate: false,
            citations: [
              { n: 1, source: "localhost:9000", section: "Open House", url: "http://localhost:9000/admissions/open-house" },
              { n: 2, source: "evil", section: null, url: "javascript:alert(1)" },
            ],
          }],
        ])),
    });
    page(`?key=${KEY}`);
    await vi.waitFor(() => expect(text()).toContain("Hi there!"));
    await send("when is the open house");
    await vi.waitFor(() => expect(text()).toContain("The open house is on 14 February."));
    const links = [...document.querySelectorAll("#log a")];
    expect(links).toHaveLength(1); // the javascript: URL is shown as plain text, never a link
    expect(links[0].href).toBe("http://localhost:9000/admissions/open-house");
    expect(links[0].rel).toContain("noopener");
    expect(sessionStorage.getItem(`tok:${KEY}`)).toBe("tok-1");
    expect(document.querySelector("#log .status")).toBeNull();
  });

  it("shows server errors in the chat bubble", async () => {
    stubFetch({
      [`GET /api/v1/public/${KEY}/config`]: () => json(CONFIG),
      [`POST /api/v1/public/${KEY}/chat/stream`]: () => json({ detail: "Too many requests" }, 429),
    });
    page(`?key=${KEY}`);
    await vi.waitFor(() => expect(text()).toContain("Hi there!"));
    await send("hello");
    await vi.waitFor(() => expect(text()).toContain("Too many requests"));
  });

  it("offers a human handoff when the bot cannot answer, and submits it", async () => {
    const calls = stubFetch({
      [`GET /api/v1/public/${KEY}/config`]: () => json(CONFIG),
      [`POST /api/v1/public/${KEY}/chat/stream`]: () =>
        Promise.resolve(sse([
          ["meta", { session_token: "tok-9" }],
          ["done", { answer: "I couldn't find that.", escalate: true, citations: [] }],
        ])),
      [`POST /api/v1/public/${KEY}/escalate`]: () => json({ message: "Thanks, we will contact you." }),
    });
    page(`?key=${KEY}`);
    await vi.waitFor(() => expect(text()).toContain("Hi there!"));
    await send("average package");
    await vi.waitFor(() => expect(document.querySelector(".human")).toBeTruthy());
    document.querySelector(".human").click();
    document.querySelector(".hform input").value = "me@example.com";
    [...document.querySelectorAll(".hform button")].find((b) => b.textContent === "Send").click();
    await vi.waitFor(() => expect(text()).toContain("Thanks, we will contact you."));
    const call = calls.find((c) => c.url.endsWith("/escalate"));
    expect(call.opts.headers["X-Session-Token"]).toBe("tok-9");
    expect(JSON.parse(call.opts.body).contact).toBe("me@example.com");
  });

  it("restores the earlier conversation of this session", async () => {
    sessionStorage.setItem(`tok:${KEY}`, "tok-old");
    stubFetch({
      [`GET /api/v1/public/${KEY}/config`]: () => json(CONFIG),
      [`GET /api/v1/public/${KEY}/history`]: () =>
        json([{ role: "user", content: "fees?", sources: [] }, { role: "assistant", content: "It is 1,10,000.", sources: [] }]),
    });
    page(`?key=${KEY}`);
    await vi.waitFor(() => expect(text()).toContain("It is 1,10,000."));
    expect(text()).not.toContain("Hi there!");
  });

  it("embed mode: shows only the bot name, a close button that asks the host page to close", async () => {
    stubFetch({ [`GET /api/v1/public/${KEY}/config`]: () => json(CONFIG) });
    const post = vi.spyOn(window, "postMessage").mockImplementation(() => {});
    page(`?key=${KEY}&embed=1&accent=aa3311`);
    await vi.waitFor(() => expect(text()).toContain("Hi there!"));
    expect(document.getElementById("title").textContent).toBe("Admit Buddy");
    expect(document.getElementById("close").hidden).toBe(false);
    expect(document.documentElement.style.getPropertyValue("--accent")).toBe("#aa3311");
    document.getElementById("close").click();
    expect(post).toHaveBeenCalledWith({ type: "abw:close" }, "*");
    post.mockRestore();
  });

  it("ignores a malicious accent colour", async () => {
    stubFetch({ [`GET /api/v1/public/${KEY}/config`]: () => json(CONFIG) });
    document.documentElement.style.removeProperty("--accent");
    page(`?key=${KEY}&accent=red;background:url(x)`);
    expect(document.documentElement.style.getPropertyValue("--accent")).toBe("");
  });
  describe("when streaming does not work (some tunnels and proxies block server-sent events)", () => {
    const PLAIN = {
      session_token: "tok-plain", answer: "Tuition is 1,10,000.", escalate: false,
      citations: [{ n: 1, source: "fees.md", section: "Tuition", url: null }],
    };

    it("asks again the plain way when the stream connection fails", async () => {
      const calls = stubFetch({
        [`GET /api/v1/public/${KEY}/config`]: () => json(CONFIG),
        [`POST /api/v1/public/${KEY}/chat/stream`]: () => Promise.reject(new TypeError("network error")),
        [`POST /api/v1/public/${KEY}/chat`]: () => json(PLAIN),
      });
      page(`?key=${KEY}`);
      await vi.waitFor(() => expect(text()).toContain("Hi there!"));
      await send("tuition fee");
      await vi.waitFor(() => expect(text()).toContain("Tuition is 1,10,000."));
      expect(sessionStorage.getItem(`tok:${KEY}`)).toBe("tok-plain");
      expect(document.querySelector("#log .status")).toBeNull();
      expect(calls.filter((c) => c.url.endsWith("/chat"))).toHaveLength(1);
      expect(document.getElementById("err").textContent).toBe("");
    });

    it("also falls back when the stream ends without a single event", async () => {
      stubFetch({
        [`GET /api/v1/public/${KEY}/config`]: () => json(CONFIG),
        [`POST /api/v1/public/${KEY}/chat/stream`]: () => Promise.resolve(sse([])),
        [`POST /api/v1/public/${KEY}/chat`]: () => json(PLAIN),
      });
      page(`?key=${KEY}`);
      await vi.waitFor(() => expect(text()).toContain("Hi there!"));
      await send("tuition fee");
      await vi.waitFor(() => expect(text()).toContain("Tuition is 1,10,000."));
    });

    it("shows server errors from the plain request too", async () => {
      stubFetch({
        [`GET /api/v1/public/${KEY}/config`]: () => json(CONFIG),
        [`POST /api/v1/public/${KEY}/chat/stream`]: () => Promise.reject(new TypeError("network error")),
        [`POST /api/v1/public/${KEY}/chat`]: () => json({ detail: "Too many requests" }, 429),
      });
      page(`?key=${KEY}`);
      await vi.waitFor(() => expect(text()).toContain("Hi there!"));
      await send("hello");
      await vi.waitFor(() => expect(text()).toContain("Too many requests"));
    });

    it("does not ask twice when the stream breaks half way (the question was already handled)", async () => {
      let pulls = 0; // an errored stream drops queued data, so deliver the first event, then fail
      const broken = new Response(
        new ReadableStream({
          pull(c) {
            if (pulls++ === 0) c.enqueue(enc.encode(`event: meta\ndata: ${JSON.stringify({ session_token: "tok-x" })}\n\n`));
            else c.error(new TypeError("connection reset"));
          },
        }),
        { status: 200, headers: { "Content-Type": "text/event-stream" } },
      );
      const calls = stubFetch({
        [`GET /api/v1/public/${KEY}/config`]: () => json(CONFIG),
        [`POST /api/v1/public/${KEY}/chat/stream`]: () => Promise.resolve(broken),
        [`POST /api/v1/public/${KEY}/chat`]: () => json(PLAIN),
      });
      page(`?key=${KEY}`);
      await vi.waitFor(() => expect(text()).toContain("Hi there!"));
      await send("hello");
      await vi.waitFor(() => expect(document.getElementById("err").textContent).toContain("Connection problem"));
      expect(calls.filter((c) => c.url.endsWith("/chat"))).toHaveLength(0);
    });
  });
});
