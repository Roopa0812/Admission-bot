import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, clearTokens, storeTokens, setAuthLostHandler } from "../api.js";
import { jsonResponse, mockFetch, tokens } from "./helpers.jsx";

beforeEach(() => clearTokens());

describe("api client", () => {
  it("sends the bearer token and parses JSON", async () => {
    storeTokens(tokens());
    const m = mockFetch({ "GET /api/v1/thing": { ok: 1 } });
    expect(await api("/api/v1/thing")).toEqual({ ok: 1 });
    expect(m.calls[0].opts.headers.Authorization).toBe("Bearer access-1");
  });

  it("turns FastAPI validation errors into readable text", async () => {
    mockFetch({
      "POST /x": [{ detail: [{ msg: "Value error, Password is too short" }] }, 422],
    });
    await expect(api("/x", { method: "POST", body: {} })).rejects.toThrow("Password is too short");
  });

  it("shows a friendly message when the server is unreachable", async () => {
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")));
    await expect(api("/x")).rejects.toThrow("Cannot reach the server");
  });

  it("refreshes once on 401 and retries the request", async () => {
    storeTokens(tokens());
    let first = true;
    const m = mockFetch({
      "GET /api/v1/data": () => {
        if (first) {
          first = false;
          return [{ detail: "expired" }, 401];
        }
        return { fine: true };
      },
      "POST /api/v1/auth/refresh": { ...tokens(), access_token: "access-2" },
    });
    expect(await api("/api/v1/data")).toEqual({ fine: true });
    expect(m.calls.filter((c) => c.key === "POST /api/v1/auth/refresh")).toHaveLength(1);
    expect(m.calls.at(-1).opts.headers.Authorization).toBe("Bearer access-2");
  });

  it("shares ONE refresh between parallel requests", async () => {
    storeTokens(tokens());
    const seen = new Set();
    const handler = () => {
      const token = fetch.mock.calls.at(-1)[1].headers.Authorization;
      if (token === "Bearer access-1") return [{ detail: "expired" }, 401];
      seen.add(token);
      return { ok: true };
    };
    const m = mockFetch({
      "GET /a": handler,
      "GET /b": handler,
      "POST /api/v1/auth/refresh": { ...tokens(), access_token: "access-2" },
    });
    await Promise.all([api("/a"), api("/b")]);
    expect(m.calls.filter((c) => c.key === "POST /api/v1/auth/refresh")).toHaveLength(1);
  });

  it("signs out when the refresh token is rejected", async () => {
    storeTokens(tokens());
    const lost = vi.fn();
    setAuthLostHandler(lost);
    mockFetch({
      "GET /api/v1/data": [{ detail: "expired" }, 401],
      "POST /api/v1/auth/refresh": [{ detail: "Please sign in again." }, 401],
    });
    await expect(api("/api/v1/data")).rejects.toThrow("session expired");
    expect(lost).toHaveBeenCalled();
    expect(sessionStorage.getItem("ab_refresh")).toBeNull();
  });

  it("does not try to refresh a failed login", async () => {
    const m = mockFetch({ "POST /api/v1/auth/login": [{ detail: "Incorrect email or password." }, 401] });
    await expect(
      api("/api/v1/auth/login", { method: "POST", body: {}, auth: false }),
    ).rejects.toThrow("Incorrect email or password.");
    expect(m.calls).toHaveLength(1);
  });
});

it("jsonResponse helper returns 204 without a body", async () => {
  const r = await jsonResponse(null, 204);
  expect(r.status).toBe(204);
});
