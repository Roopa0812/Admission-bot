// Tiny API client: bearer token in memory, refresh token in sessionStorage (cleared when the
// tab closes), one automatic refresh + retry on 401, readable error messages.
const BASE = import.meta.env.VITE_API_URL ?? "";
const REFRESH_KEY = "ab_refresh";

let accessToken = null;
let refreshing = null;
let authLost = () => {};

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

export const setAuthLostHandler = (fn) => {
  authLost = fn;
};
export const hasStoredSession = () => !!sessionStorage.getItem(REFRESH_KEY);

export function storeTokens(t) {
  accessToken = t.access_token;
  if (t.refresh_token) sessionStorage.setItem(REFRESH_KEY, t.refresh_token);
}

export function clearTokens() {
  accessToken = null;
  sessionStorage.removeItem(REFRESH_KEY);
}

function messageFrom(body, status) {
  const d = body && body.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) {
    const msgs = d.map((e) => String(e.msg || "").replace(/^Value error, /, "")).filter(Boolean);
    return msgs.join(" ") || "Some fields are invalid.";
  }
  if (status === 429) return "Too many requests. Please wait a minute.";
  if (status === 503) return "The service is temporarily unavailable. Is the database running?";
  return `Request failed (${status}).`;
}

async function parse(res) {
  if (res.status === 204) return null;
  try {
    return await res.json();
  } catch {
    return null;
  }
}

async function send(path, { method = "GET", body, form, auth = true } = {}) {
  const headers = {};
  if (auth && accessToken) headers.Authorization = `Bearer ${accessToken}`;
  let payload;
  if (form) {
    payload = form; // the browser sets the multipart boundary itself
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  try {
    return await fetch(BASE + path, { method, headers, body: payload });
  } catch {
    throw new ApiError(0, "Cannot reach the server. Is it running?");
  }
}

export function refreshSession() {
  if (!refreshing) {
    refreshing = (async () => {
      const token = sessionStorage.getItem(REFRESH_KEY);
      if (!token) throw new ApiError(401, "Please sign in.");
      const res = await send("/api/v1/auth/refresh", {
        method: "POST",
        body: { refresh_token: token },
        auth: false,
      });
      const data = await parse(res);
      if (!res.ok) {
        clearTokens();
        throw new ApiError(res.status, messageFrom(data, res.status));
      }
      storeTokens(data);
      return data;
    })().finally(() => {
      refreshing = null;
    });
  }
  return refreshing;
}

/** One request with the automatic refresh + retry on 401. Returns the raw Response. */
async function request(path, opts = {}) {
  let res = await send(path, opts);
  if (res.status === 401 && opts.auth !== false) {
    try {
      await refreshSession();
    } catch {
      authLost();
      throw new ApiError(401, "Your session expired. Please sign in again.");
    }
    res = await send(path, opts);
    if (res.status === 401) {
      authLost();
      throw new ApiError(401, "Your session expired. Please sign in again.");
    }
  }
  return res;
}

export async function api(path, opts = {}) {
  const res = await request(path, opts);
  const data = await parse(res);
  if (!res.ok) throw new ApiError(res.status, messageFrom(data, res.status));
  return data;
}

/** Download a file the API sends (e.g. the CSV export). The login token goes in a header, so a
 *  plain link would not work: fetch it, then hand the bytes to the browser as a download. */
export async function apiDownload(path, fallbackName = "download") {
  const res = await request(path);
  if (!res.ok) throw new ApiError(res.status, messageFrom(await parse(res), res.status));
  const blob = await res.blob();
  const named = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") || "");
  return { blob, filename: named ? named[1] : fallbackName };
}

export function saveBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
