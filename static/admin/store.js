// Small shared state: the shop and area lists (used by pickers on several screens) and the
// platform "ordering paused" flag that drives the banner under the top bar.
import { api } from './api.js';

let shopsPromise = null;
let areasPromise = null;

/** GET /admin/shops, cached until a screen changes a shop (then call with force). */
export function getShops(force = false) {
  if (force || !shopsPromise) {
    shopsPromise = api('/shops').catch(err => { shopsPromise = null; throw err; });
  }
  return shopsPromise;
}

export function getAreas(force = false) {
  if (force || !areasPromise) {
    areasPromise = api('/areas').catch(err => { areasPromise = null; throw err; });
  }
  return areasPromise;
}

export function forgetShops() { shopsPromise = null; }
export function forgetAreas() { areasPromise = null; }

/** [{value, label}] for a shop <select>, sorted by name. */
export async function shopOptions(allLabel) {
  const shops = await getShops();
  const opts = [...shops].sort((a, b) => a.name.localeCompare(b.name)).map(s => ({ value: String(s.id), label: s.name }));
  return allLabel ? [{ value: '', label: allLabel }, ...opts] : opts;
}

// ── Ordering paused ──

const listeners = new Set();
export const platform = { paused: null };

export function setPaused(paused) {
  platform.paused = paused;
  for (const fn of listeners) fn(paused);
}

export function onPausedChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export async function loadPaused() {
  try {
    const data = await api('/platform/ordering');
    setPaused(!!data?.paused);
  } catch { /* the banner is a hint; Settings shows its own error */ }
}
