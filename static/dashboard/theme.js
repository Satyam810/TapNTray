// Light / Dark theme switch for the vendor dashboard and the admin panel (dashboards v6). Same storage
// key as their Settings screens ("tnt_theme"; no key means the system's choice, the default). The inline
// script in each page's <head> applies the saved theme before first paint.
//  - [data-theme-switch]: the sidebar's Light | Dark segmented control. With no saved choice the
//    system's current theme shows as selected; a tap saves that choice for this browser.
//  - [data-theme-toggle]: a compact icon button on phone top bars that flips between the two.
const KEY = 'tnt_theme';
const dark = matchMedia('(prefers-color-scheme: dark)');

function saved() {
  try { const t = localStorage.getItem(KEY); return t === 'light' || t === 'dark' ? t : null; } catch { return null; }
}

const effective = () => saved() || document.documentElement.dataset.theme || (dark.matches ? 'dark' : 'light');

function apply(mode) {
  try { localStorage.setItem(KEY, mode); } catch { /* this visit only */ }
  document.documentElement.dataset.theme = mode;
}

const ICON = { light: 'i-sun', dark: 'i-moon' };

function svg(id) {
  const ns = 'http://www.w3.org/2000/svg';
  const el = document.createElementNS(ns, 'svg');
  el.setAttribute('class', 'ico ico-sm');
  el.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS(ns, 'use');
  use.setAttribute('href', `#${id}`);
  el.append(use);
  return el;
}

function build(host) {
  host.classList.add('theme-seg');
  host.setAttribute('role', 'group');
  host.setAttribute('aria-label', 'Theme');
  for (const mode of ['light', 'dark']) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.dataset.mode = mode;
    btn.append(svg(ICON[mode]), Object.assign(document.createElement('span'), { textContent: mode === 'light' ? 'Light' : 'Dark' }));
    btn.addEventListener('click', () => apply(mode));
    host.append(btn);
  }
}

function show() {
  const mode = effective();
  document.querySelectorAll('[data-theme-switch] button').forEach(btn => {
    btn.setAttribute('aria-pressed', String(btn.dataset.mode === mode));
  });
  document.querySelectorAll('[data-theme-toggle]').forEach(btn => {
    const next = mode === 'dark' ? 'light' : 'dark';
    btn.dataset.mode = mode;
    btn.setAttribute('aria-label', `Theme: ${mode === 'dark' ? 'Dark' : 'Light'}. Switch to ${next}`);
  });
}

document.querySelectorAll('[data-theme-switch]').forEach(build);
document.querySelectorAll('[data-theme-toggle]').forEach(btn => {
  btn.addEventListener('click', () => apply(effective() === 'dark' ? 'light' : 'dark'));
});
// Settings ("Same as phone"), another tab, or the system itself changing: keep the switch in step
new MutationObserver(show).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
window.addEventListener('storage', e => {
  if (e.key !== KEY) return;
  const t = saved();
  if (t) document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme;
  show();
});
dark.addEventListener('change', show);
show();
