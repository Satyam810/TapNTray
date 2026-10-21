// Entry point: sign-in, tabs, shift (sound + wake lock), live updates, keyboard shortcuts.
import { api, auth, connectEvents, login, setUnauthorizedHandler } from './api.js';
import { flushPending, isTyping, sheetOpen } from './ui.js';
import * as orders from './orders.js';

// Orders loads with the page; the other tabs load the first time they are opened.
const LOADERS = {
  orders: async () => orders,
  menu: () => import('./menu.js'),
  settings: () => import('./settings.js'),
  reports: () => import('./reports.js'),
};
const VIEWS = {};
const TITLES = { orders: 'Orders', menu: 'Menu', settings: 'Settings', reports: 'Reports' };
const $ = id => document.getElementById(id);

let current = null;
let events = null;
const mounted = new Set();

// ── Sign-in ──

function showLogin() {
  events?.stop();
  events = null;
  $('app').hidden = true;
  $('login').hidden = false;
  $('login-user').focus();
}

setUnauthorizedHandler(() => {
  auth.clear();
  showLogin();
});

$('login-form').addEventListener('submit', async e => {
  e.preventDefault();
  const user = $('login-user').value.trim();
  const pass = $('login-pass').value;
  const error = $('login-error');
  if (!user || !pass) {
    error.textContent = 'Enter your username and password.';
    error.hidden = false;
    return;
  }
  const button = $('login-submit');
  button.disabled = true;
  button.textContent = 'Signing in…';
  try {
    await login(user, pass);
    error.hidden = true;
    $('login-pass').value = '';
    start();
  } catch (err) {
    error.textContent = err.status === 401 ? 'That username and password don\'t match.' : err.message;
    error.hidden = false;
  } finally {
    button.disabled = false;
    button.textContent = 'Sign in';
  }
});

export function signOut() {
  auth.clear();
  location.hash = '';
  location.reload();
}

// ── Shell ──

async function start() {
  $('login').hidden = true;
  $('app').hidden = false;
  loadShop();
  events = connectEvents(onEvent, setConnection);
  current = null;   // after signing in again, reload the screen that was open
  route();
}

async function loadShop() {
  try {
    const shop = await api('/shop/status');
    for (const id of ['top-shop', 'side-shop']) $(id).textContent = shop.name;
    document.title = `${shop.name} · Tap N Tray`;
    if (shopOpen === null) setShopOpen((await api('/shop/controls')).online_open);
  } catch { /* the name is cosmetic; the views show their own errors */ }
}

function route() {
  const name = location.hash.slice(1);
  show(LOADERS[name] ? name : 'orders');
}

async function show(name) {
  if (current === name) return;
  current = name;
  document.querySelectorAll('.tab').forEach(t => {
    if (t.dataset.tab === name) t.setAttribute('aria-current', 'page'); else t.removeAttribute('aria-current');
  });
  document.querySelectorAll('.view').forEach(v => { v.hidden = v.dataset.view !== name; });
  $('top-title').textContent = TITLES[name];
  $('top-scan').hidden = name !== 'orders';
  $('top-find').hidden = name !== 'orders';
  $('top-sub').hidden = name !== 'orders';
  const el = $(`view-${name}`);
  window.scrollTo(0, 0);
  if (!mounted.has(name)) {
    mounted.add(name);
    try {
      VIEWS[name] = await LOADERS[name]();
    } catch {
      mounted.delete(name);
      el.replaceChildren(Object.assign(document.createElement('p'), { className: 'banner banner-error', textContent: "Couldn't load this screen. Check the internet and reload." }));
      return;
    }
    VIEWS[name].mount(el);
  } else {
    VIEWS[name].show?.();
  }
}

document.querySelectorAll('.tab').forEach(t => t.addEventListener('click', () => {
  if (location.hash === `#${t.dataset.tab}`) route(); else location.hash = t.dataset.tab;
}));
window.addEventListener('hashchange', route);
$('top-scan').addEventListener('click', () => orders.openScan());
document.querySelectorAll('[data-signout]').forEach(b => b.addEventListener('click', signOut));
$('top-sub').textContent = `${new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Kolkata', weekday: 'short', day: 'numeric', month: 'short' }).format(new Date())} · sorted by ready-by time`;

// ── Keyboard shortcuts help: a small popover by the "?" button (or the ? key) ──

const help = { btn: $('help-btn'), pop: $('help-pop') };
function setHelp(open) {
  help.pop.hidden = !open;
  help.btn.setAttribute('aria-expanded', String(open));
}
help.btn.addEventListener('click', () => setHelp(help.pop.hidden));
document.addEventListener('click', e => {
  if (!help.pop.hidden && !help.pop.contains(e.target) && !help.btn.contains(e.target)) setHelp(false);
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && !help.pop.hidden) { setHelp(false); help.btn.focus(); }
});

// ── Live updates ──

let refreshTimer = null;
function onEvent() {
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(() => {
    for (const name of mounted) VIEWS[name]?.onLive?.();
  }, 250);
}

let lastState = 'live';
let shopOpen = null;   // the shop's "Online orders" switch, from the Orders controls

/** The line under the shop name: open or closed online while connected, else the connection state. */
function showLive() {
  const live = lastState === 'live';
  for (const id of ['top-live', 'side-live']) {
    $(id).dataset.state = live && shopOpen === false ? 'closed' : lastState;
    $(id).textContent = !live ? (lastState === 'offline' ? 'Offline' : 'Reconnecting…')
      : shopOpen === null ? 'Live' : shopOpen ? 'Open · taking orders' : 'Closed online';
  }
}
export function setShopOpen(open) {
  shopOpen = open;
  showLive();
}

function setConnection(state) {
  const caughtUp = state === 'live' && lastState !== 'live';
  lastState = state;
  showLive();
  $('conn-banner').hidden = state === 'live';
  $('conn-text').textContent = state === 'offline'
    ? 'No internet. New orders will show when you are back online.'
    : 'Reconnecting… New orders may be a few seconds late.';
  if (caughtUp) onEvent();   // catch up on anything missed
}

// ── Shift: sound and keep the screen on ──

const shift = { on: false, audio: null, wakeLock: null };

async function setShift(on) {
  shift.on = on;
  if (on) {
    try {
      shift.audio = shift.audio || new (window.AudioContext || window.webkitAudioContext)();
      await shift.audio.resume();
    } catch { shift.audio = null; }
    await keepAwake();
  } else {
    await shift.wakeLock?.release().catch(() => {});
    shift.wakeLock = null;
  }
  document.querySelectorAll('[data-shift]').forEach(b => {
    b.querySelector('span').textContent = on ? 'End shift' : 'Start shift';
    b.setAttribute('aria-pressed', String(on));
    b.setAttribute('aria-label', on ? 'End shift (sound is on)' : 'Start shift (turns on the new-order sound)');
  });
}

async function keepAwake() {
  if (!shift.on || !('wakeLock' in navigator) || document.visibilityState !== 'visible') return;
  try { shift.wakeLock = await navigator.wakeLock.request('screen'); } catch { shift.wakeLock = null; }
}

document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') keepAwake();
  else flushPending();
});
window.addEventListener('pagehide', flushPending);
document.querySelectorAll('[data-shift]').forEach(b => b.addEventListener('click', () => setShift(!shift.on)));

/** Two short tones. Only after "Start shift": browsers block sound before a tap. */
export function chime() {
  const ctx = shift.audio;
  if (!shift.on || !ctx) return;
  const t = ctx.currentTime;
  [[880, 0], [1175, 0.16]].forEach(([freq, at]) => {
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.frequency.value = freq;
    osc.type = 'sine';
    gain.gain.setValueAtTime(0.0001, t + at);
    gain.gain.exponentialRampToValueAtTime(0.25, t + at + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, t + at + 0.28);
    osc.connect(gain).connect(ctx.destination);
    osc.start(t + at);
    osc.stop(t + at + 0.3);
  });
}
export const shiftOn = () => shift.on;

// ── Keyboard ──

document.addEventListener('keydown', e => {
  if (e.ctrlKey || e.metaKey || e.altKey || isTyping(e) || sheetOpen() || $('app').hidden) return;
  if (e.key === '?') {
    e.preventDefault();
    setHelp(help.pop.hidden);
    return;
  }
  if (e.key === '/') {
    e.preventDefault();
    VIEWS[current]?.focusSearch?.();
    return;
  }
  if (current === 'orders') orders.onKey(e);
});

// ── Boot ──

if (auth.token) start(); else showLogin();
