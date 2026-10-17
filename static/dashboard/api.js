// Talks to the FastAPI backend. Every route is the staff member's own shop (docs/plans/vendor-dashboard-api.md).

const TOKEN_KEY = 'tapntray_token';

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
  return `Request failed (${status}).`;
}

export async function api(path, { method = 'GET', body, keepalive = false } = {}) {
  let resp;
  try {
    resp = await fetch(path, {
      method,
      keepalive,
      headers: {
        ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        ...(auth.token ? { Authorization: `Bearer ${auth.token}` } : {}),
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError(0, 'No connection. Check the internet and try again.');
  }
  if (resp.status === 401 && path !== '/auth/login') {
    onUnauthorized();
    throw new ApiError(401, 'Signed out. Sign in again.');
  }
  const text = await resp.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = null; }
  if (!resp.ok) throw new ApiError(resp.status, detailText(data, resp.status));
  return data;
}

export const post = (path, body) => api(path, { method: 'POST', body: body ?? {} });
export const put = (path, body) => api(path, { method: 'PUT', body });
export const patch = (path, body) => api(path, { method: 'PATCH', body });
export const del = path => api(path, { method: 'DELETE' });

export async function login(username, password) {
  const data = await api('/auth/login', { method: 'POST', body: { username, password } });
  auth.set(data.access_token);
}

/**
 * Live updates over SSE (app/core/events.py sends "refresh"). EventSource can't send headers, so the
 * token goes in the query, as the old dashboard did. Reconnects with backoff; onState gets
 * "live" | "reconnecting" | "offline".
 */
export function connectEvents(onMessage, onState) {
  let source = null;
  let attempt = 0;
  let retryTimer = null;
  let stopped = false;

  const open = () => {
    if (stopped || !auth.token) return;
    source?.close();
    source = new EventSource(`/orders/events?token=${encodeURIComponent(auth.token)}`);
    source.onopen = () => { attempt = 0; onState('live'); };
    source.onmessage = e => { if (e.data !== 'connected') onMessage(e.data); else onState('live'); };
    source.onerror = () => {
      source.close();
      onState(navigator.onLine ? 'reconnecting' : 'offline');
      clearTimeout(retryTimer);
      const delay = [1000, 2000, 5000, 10000, 15000][Math.min(attempt++, 4)];
      retryTimer = setTimeout(open, delay);
    };
  };

  const reconnectNow = () => { attempt = 0; clearTimeout(retryTimer); open(); };
  window.addEventListener('online', reconnectNow);
  // A page kept in the back/forward cache must not hold the stream open: browsers allow only
  // six connections per host, and stale streams would starve the API calls.
  window.addEventListener('pagehide', () => { clearTimeout(retryTimer); source?.close(); });
  window.addEventListener('pageshow', e => { if (e.persisted) reconnectNow(); });
  window.addEventListener('offline', () => onState('offline'));
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && (!source || source.readyState === EventSource.CLOSED)) reconnectNow();
  });
  open();
  return {
    stop() { stopped = true; clearTimeout(retryTimer); source?.close(); },
    reconnectNow,
  };
}
