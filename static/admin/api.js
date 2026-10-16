// Talks to the super admin API (docs/plans/admin-panel.md). Every path here is relative to /admin.
// The admin token lives under its own key, so a vendor login on the same browser never mixes with it.

const TOKEN_KEY = 'tapntray_admin_token';
const BASE = '/admin';

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

export const auth = {
  get token() { try { return localStorage.getItem(TOKEN_KEY); } catch { return null; } },
  set(token) { try { localStorage.setItem(TOKEN_KEY, token); } catch { /* private mode: session only */ } },
  clear() { try { localStorage.removeItem(TOKEN_KEY); } catch { /* ignore */ } },
};

let onUnauthorized = () => {};
export function setUnauthorizedHandler(fn) { onUnauthorized = fn; }

/** FastAPI errors: {"detail": "text"} or {"detail": [{msg, loc}, ...]} for validation. */
function detailText(body, status) {
  const d = body?.detail;
  if (typeof d === 'string') return d;
  if (Array.isArray(d) && d.length) return d.map(e => String(e.msg || '').replace(/^Value error, /, '')).join('. ');
  if (status >= 500) return 'The server had a problem. Try again in a moment.';
  if (status === 413) return 'That file is too big. The limit is 2 MB.';
  return `Request failed (${status}).`;
}

/** One fetch for JSON, raw uploads and file downloads. 401 (except on login) signs the admin out. */
async function send(path, { method = 'GET', json, raw, headers = {} } = {}) {
  const h = { ...headers };
  if (json !== undefined) h['Content-Type'] = 'application/json';
  if (raw !== undefined) h['Content-Type'] = 'application/octet-stream';
  if (auth.token) h.Authorization = `Bearer ${auth.token}`;
  let resp;
  try {
    resp = await fetch(BASE + path, {
      method,
      headers: h,
      body: json !== undefined ? JSON.stringify(json) : raw,
    });
  } catch {
    throw new ApiError(0, 'No connection. Check the internet and try again.');
  }
  if (resp.status === 401 && path !== '/login') {
    onUnauthorized();
    throw new ApiError(401, 'Signed out. Sign in again.');
  }
  return resp;
}

async function readJson(resp) {
  const text = await resp.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = null; }
  if (!resp.ok) throw new ApiError(resp.status, detailText(data, resp.status));
  return data;
}

export async function api(path, { method = 'GET', body } = {}) {
  return readJson(await send(path, { method, json: body }));
}

export const post = (path, body) => api(path, { method: 'POST', body: body ?? {} });
export const put = (path, body) => api(path, { method: 'PUT', body });
export const patch = (path, body) => api(path, { method: 'PATCH', body });
export const del = path => api(path, { method: 'DELETE' });

/** Builds "?a=1&b=2", leaving out empty values. */
export function qs(params) {
  const s = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== '') s.set(k, String(v));
  const text = s.toString();
  return text ? `?${text}` : '';
}

/** POST a file's raw bytes (application/octet-stream), e.g. a menu import. */
export async function upload(path, file) {
  return readJson(await send(path, { method: 'POST', raw: file }));
}

/** Fetch a CSV with the auth header and save it. The server's filename wins when it sends one. */
export async function download(path, fallbackName) {
  const resp = await send(path);
  if (!resp.ok) await readJson(resp);   // throws with the server's message
  const blob = await resp.blob();
  const disposition = resp.headers.get('Content-Disposition') || '';
  const match = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(disposition);
  const name = match ? decodeURIComponent(match[1]) : fallbackName;
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

export async function login(username, password, totp_code) {
  const data = await api('/login', { method: 'POST', body: { username, password, totp_code } });
  auth.set(data.access_token);
}
