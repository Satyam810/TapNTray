// Entry point: sign-in (password + authenticator code), the shell (sidebar on desktop, a top bar with
// a sections sheet on phones) and a hash router: #/shops, #/menus?shop=<id>, #/orders?id=<id> ...
import { auth, login, setUnauthorizedHandler } from './api.js';
import { h, icon, clear, sheet, closeSheet } from '/dashboard/ui.js';
import { loadPaused, onPausedChange, platform } from './store.js';

const SECTIONS = [
  { id: 'overview', label: 'Overview', icon: 'home' },
  { id: 'shops', label: 'Shops', icon: 'store' },
  { id: 'areas', label: 'Areas', icon: 'pin' },
  { id: 'vendors', label: 'Vendors', icon: 'users' },
  { id: 'leads', label: 'Leads', icon: 'inbox' },
  { id: 'menus', label: 'Menus', icon: 'menu' },
  { id: 'orders', label: 'Orders', icon: 'orders' },
  { id: 'analytics', label: 'Analytics', icon: 'reports' },
  { id: 'earnings', label: 'Earnings', icon: 'wallet' },
  { id: 'audit', label: 'Audit', icon: 'list' },
  { id: 'settings', label: 'Settings', icon: 'settings' },
];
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

function buildNav() {
  clear($('side-links'), SECTIONS.map(s => h('a', { class: 'side-link', href: `#/${s.id}`, dataset: { section: s.id } },
    icon(s.icon), h('span', { text: s.label }))));
}

function openSectionsSheet() {
  const list = h('nav', { class: 'options', 'aria-label': 'Sections' },
    SECTIONS.map(s => h('a', {
      class: 'option', href: `#/${s.id}`, 'aria-current': s.id === current ? 'page' : null,
      onclick: () => closeSheet(),
    }, icon(s.icon), h('span', { class: 'grow', text: s.label }))),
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
  document.querySelectorAll('.side-link').forEach(a => {
    if (a.dataset.section === name) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  });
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
