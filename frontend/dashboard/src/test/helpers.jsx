import { vi } from "vitest";

export const TENANT = { slug: "demo-college", name: "Demo College", site_key: "pk_test" };
export const tokens = (role = "owner", email = "owner@demo.test") => ({
  access_token: "access-1",
  refresh_token: "refresh-1",
  token_type: "bearer",
  expires_in: 1800,
  user: { id: "u-1", email, role },
  tenant: TENANT,
});

export function jsonResponse(data, status = 200) {
  return Promise.resolve(
    new Response(status === 204 ? null : JSON.stringify(data), {
      status,
      headers: { "Content-Type": "application/json" },
    }),
  );
}

/** Install a fetch mock. `routes` maps "METHOD /path" to a body, a [body, status] pair or a function. */
export function mockFetch(routes) {
  const calls = [];
  const fn = vi.fn((url, opts = {}) => {
    const method = (opts.method || "GET").toUpperCase();
    const path = String(url).split("?")[0];
    const key = `${method} ${path}`;
    calls.push({ key, url: String(url), opts });
    const handler = routes[key];
    if (handler === undefined) return jsonResponse({ detail: `no mock for ${key}` }, 404);
    const out = typeof handler === "function" ? handler(opts) : handler;
    // [data, status] pair, e.g. [{ detail: "nope" }, 401]; any other value is the 200 body
    const isPair = Array.isArray(out) && out.length === 2 && typeof out[1] === "number";
    return isPair ? jsonResponse(out[0], out[1]) : jsonResponse(out);
  });
  vi.stubGlobal("fetch", fn);
  return { calls, fn };
}
