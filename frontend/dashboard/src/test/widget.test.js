import fs from "node:fs";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const read = (rel) => fs.readFileSync(fileURLToPath(new URL(rel, import.meta.url)), "utf8");
const WIDGET = read("../../../widget/widget.js");
const HOST = "https://bot.example.com";
const KEY = "pk_testkey1234567890";

function load(attrs = {}) {
  const s = document.createElement("script");
  s.setAttribute("src", `${HOST}/widget.js`);
  s.setAttribute("data-key", attrs.key ?? KEY);
  for (const [k, v] of Object.entries(attrs)) if (k !== "key") s.setAttribute(`data-${k}`, v);
  document.body.appendChild(s);
  new Function(WIDGET)(); // document.currentScript is null here, so the widget finds the tag itself
  return {
    root: document.querySelector("[data-admission-bot]"),
    button: document.querySelector("[data-admission-bot] button"),
    frame: document.querySelector("[data-admission-bot] iframe"),
  };
}

beforeEach(() => {
  document.body.innerHTML = "";
  delete window.AdmissionBot;
  window.innerWidth = 1200;
  window.innerHeight = 800;
});
afterEach(() => vi.restoreAllMocks());

describe("widget loader", () => {
  it("adds an accessible launcher and does not load the chat yet", () => {
    const { button, frame } = load();
    expect(button).toBeTruthy();
    expect(button.getAttribute("aria-label")).toBe("Chat with us");
    expect(button.getAttribute("aria-expanded")).toBe("false");
    expect(frame.getAttribute("src")).toBeNull(); // lazy: no request until someone opens it
    expect(frame.style.display).toBe("none");
  });

  it("opens the hosted chat in a sandboxed iframe and closes again", () => {
    const { button, frame } = load();
    button.click();
    expect(frame.getAttribute("src")).toBe(`${HOST}/chat?key=${KEY}&embed=1`);
    expect(frame.style.display).toBe("block");
    expect(button.getAttribute("aria-expanded")).toBe("true");
    expect(frame.getAttribute("sandbox")).toContain("allow-scripts");
    expect(frame.getAttribute("sandbox")).not.toContain("allow-top-navigation");
    button.click();
    expect(frame.style.display).toBe("none");
    expect(button.getAttribute("aria-expanded")).toBe("false");
  });

  it("applies position, label and colour options, and rejects a bad colour", () => {
    const a = load({ position: "left", label: "Ask admissions", color: "#aa3311" });
    expect(a.root.style.left).toBe("20px");
    expect(a.button.getAttribute("aria-label")).toBe("Ask admissions");
    a.button.click();
    expect(a.frame.getAttribute("src")).toContain("&accent=aa3311");

    document.body.innerHTML = "";
    delete window.AdmissionBot;
    const b = load({ color: "red; background:url(x)" });
    b.button.click();
    expect(b.frame.getAttribute("src")).not.toContain("accent");
  });

  it("does nothing (and says why) without a valid site key", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    for (const key of ["", "abc", "pk_short", '"><img src=x onerror=alert(1)>']) {
      document.body.innerHTML = "";
      const { root } = load({ key });
      expect(root).toBeNull();
    }
    expect(warn).toHaveBeenCalled();
  });

  it("only listens to the chat iframe of its own bot host", () => {
    const { button, frame } = load();
    button.click();
    const send = (origin, source, data) =>
      window.dispatchEvent(new MessageEvent("message", { origin, source, data }));
    send("https://evil.example", frame.contentWindow, { type: "abw:close" });
    expect(frame.style.display).toBe("block"); // wrong origin ignored
    send(HOST, window, { type: "abw:close" });
    expect(frame.style.display).toBe("block"); // right origin but not from the iframe: ignored
    send(HOST, frame.contentWindow, { type: "something-else" });
    expect(frame.style.display).toBe("block");
    send(HOST, frame.contentWindow, { type: "abw:close" });
    expect(frame.style.display).toBe("none");
  });

  it("closes on Escape", () => {
    const { button, frame } = load();
    button.click();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(frame.style.display).toBe("none");
  });

  it("is added only once, and can be driven from the page", () => {
    load();
    new Function(WIDGET)();
    expect(document.querySelectorAll("[data-admission-bot]")).toHaveLength(1);
    window.AdmissionBot.open();
    expect(document.querySelector("iframe").style.display).toBe("block");
    window.AdmissionBot.close();
    expect(document.querySelector("iframe").style.display).toBe("none");
  });

  it("opens by itself with data-open", () => {
    const { frame } = load({ open: "true" });
    expect(frame.style.display).toBe("block");
  });

  it("goes full screen on phones and hides the bubble meanwhile", () => {
    window.innerWidth = 400;
    const { button, frame } = load();
    button.click();
    expect(frame.style.position).toBe("fixed");
    expect(frame.style.width).toBe("100%");
    expect(button.style.display).toBe("none");
    window.AdmissionBot.close();
    expect(button.style.display).toBe("flex");
  });

  it("never injects <style> tags or inline HTML (works under strict site CSPs)", () => {
    load();
    expect(document.querySelectorAll("style")).toHaveLength(0);
    expect(WIDGET).not.toMatch(/innerHTML|document\.write|eval\(/);
  });
});
