// Entry point: sign-in (password + authenticator code), the shell (sidebar on desktop, a top bar with
// a sections sheet on phones) and a hash router: #/shops, #/menus?shop=<id>, #/orders?id=<id> ...
import { api, auth, login, setUnauthorizedHandler } from './api.js';
import { h, icon, clear, sheet, closeSheet } from '/dashboard/ui.js';
import { loadPaused, onPausedChange, platform } from './store.js';

// Sidebar groups (dashboards v6): the same sections, in the order people use them
const GROUPS = [
  { label: 'Operations', sections: [
    { id: 'overview', label: 'Overview', icon: 'home' },
    { id: 'orders', label: 'Orders', icon: 'orders' },
    { id: 'shops', label: 'Shops', icon: 'store' },
    { id: 'menus', label: 'Menus', icon: 'menu' },
  ] },
  { label: 'Partners', sections: [
    { id: 'vendors', label: 'Vendors', icon: 'users' },
    { id: 'leads', label: 'Leads', icon: 'inbox' },
    { id: 'areas', label: 'Areas', icon: 'pin' },
  ] },
  { label: 'Money', sections: [
    { id: 'earnings', label: 'Earnings', icon: 'wallet' },
    { id: 'analytics', label: 'Analytics', icon: 'reports' },
  ] },
  { label: 'System', sections: [
    { id: 'audit', label: 'Audit log', icon: 'list' },
    { id: 'settings', label: 'Settings', icon: 'settings' },
  ] },
];
const SECTIONS = GROUPS.flatMap(g => g.sections);
const $ = id => document.getElementById(id);
const modules = {};
let current = null;

// ── Sign-in ──

function showLogin() {
  closeSheet();
  $('app').hidden = true;
  $('login').hidden = false;
  document.title = 'Sign in · Tap N Tray admin';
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
  const code = $('login-code').value.replace(/\s+/g, '');
  const error = $('login-error');
  if (!user || !pass || !code) {
    error.textContent = 'Enter your username, password and authenticator code.';
    error.hidden = false;
    return;
  }
  const button = $('login-submit');
  if (button.disabled) return;
  button.disabled = true;
  button.textContent = 'Signing in…';
  try {
    await login(user, pass, code);
    error.hidden = true;
    $('login-pass').value = '';
    $('login-code').value = '';
    start();
  } catch (err) {
    // The server never says which part was wrong, and neither do we
    error.textContent = err.status === 401 ? "That didn't match. Check the password and use a fresh code."
      : err.status === 429 ? 'Too many tries. Wait a few minutes and try again.' : err.message;
    error.hidden = false;
    $('login-code').value = '';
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
document.querySelectorAll('[data-signout]').forEach(b => b.addEventListener('click', signOut));

// ── Shell ──

let newLeads = 0;
const leadBadge = () => (newLeads ? h('span', { class: 'side-badge num', text: newLeads, 'aria-label': `${newLeads} new` }) : null);

function buildNav() {
  clear($('side-links'), GROUPS.map(g => h('div', { class: 'side-group', role: 'group', 'aria-label': g.label },
    h('span', { class: 'side-group-label', 'aria-hidden': 'true', text: g.label }),
    g.sections.map(s => h('a', { class: 'side-link', href: `#/${s.id}`, dataset: { section: s.id } },
      icon(s.icon), h('span', { text: s.label }), s.id === 'leads' ? leadBadge() : null)))));
  markCurrent();
}

function markCurrent() {
  document.querySelectorAll('.side-link').forEach(a => {
    if (a.dataset.section === current) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  });
}

/** New leads on the Leads link, and who is signed in. Both are hints: a failure leaves them out. */
export const admin = { name: null, ready: null };

async function loadMe() {
  try {
    const me = await api('/me');
    if (me?.username) {
      admin.name = me.username;
      $('side-user').textContent = me.username;
      $('side-avatar').textContent = me.username.slice(0, 1).toUpperCase();
    }
  } catch { /* keeps "Admin" */ }
}

async function loadLeadCount() {
  try {
    const leads = await api('/leads?status=new');
    setLeadCount((Array.isArray(leads) ? leads : []).length);
  } catch { /* no badge */ }
}

export function setLeadCount(n) {
  newLeads = n;
  buildNav();
}

function openSectionsSheet() {
  const list = h('nav', { class: 'options', 'aria-label': 'Sections' },
    SECTIONS.map(s => h('a', {
      class: 'option', href: `#/${s.id}`, 'aria-current': s.id === current ? 'page' : null,
      onclick: () => closeSheet(),
    }, icon(s.icon), h('span', { class: 'grow', text: s.label }), s.id === 'leads' ? leadBadge() : null)),
    h('button', { type: 'button', class: 'option', onclick: signOut }, icon('logout'), h('span', { class: 'grow', text: 'Sign out' })));
  sheet({ title: 'Sections', body: list, initialFocus: list.querySelector('[aria-current]') || list.firstChild });
}
$('mbar-menu').addEventListener('click', openSectionsSheet);

// Overview and Settings show their own pause banner, so the global one stays out of their way
const ownBanner = name => name === 'overview' || name === 'settings';
onPausedChange(paused => { $('paused-banner').hidden = !paused || ownBanner(current); });

function start() {
  $('login').hidden = true;
  $('app').hidden = false;
  buildNav();
  loadPaused();
  admin.ready = loadMe();
  loadLeadCount();
  current = null;
  route();
}

function parseHash() {
  const raw = location.hash.replace(/^#\/?/, '');
  const [name, query = ''] = raw.split('?');
  return { name, params: Object.fromEntries(new URLSearchParams(query)) };
}

async function route() {
  if ($('app').hidden) return;
  let { name, params } = parseHash();
  if (!SECTIONS.some(s => s.id === name)) {
    name = 'overview';
    params = {};
    history.replaceState(null, '', '#/overview');
  }
  const section = SECTIONS.find(s => s.id === name);
  const changed = current !== name;
  current = name;
  closeSheet();
  markCurrent();
  $('mbar-section').textContent = section.label;
  document.title = `${section.label} · Tap N Tray admin`;
  $('paused-banner').hidden = !platform.paused || ownBanner(name);
  // Each visit renders into a fresh host; a slow load for a screen you already left finds its host
  // detached and stops writing.
  const host = h('div', { class: 'adm-host' });
  clear($('view'), host);
  if (changed) {
    window.scrollTo(0, 0);
    $('view').focus({ preventScroll: true });
  }
  try {
    modules[name] = modules[name] || await import(`./${name}.js`);
  } catch {
    clear(host, h('p', { class: 'banner banner-error', role: 'alert', text: "Couldn't load this screen. Check the internet and reload." }));
    return;
  }
  if (host.isConnected) modules[name].render(host, params);
}

window.addEventListener('hashchange', route);

// ── Boot ──

if (auth.token) start(); else showLogin();
