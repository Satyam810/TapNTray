// Light / Dark / System theme for the vendor dashboard and the admin panel. Same storage key as
// their Settings screens ("tnt_theme"; no key means System). The inline script in each page's
// <head> applies the saved theme before first paint; this wires up the toggle buttons.
const KEY = 'tnt_theme';
const ORDER = ['system', 'light', 'dark'];
const LABEL = { system: 'Theme: System', light: 'Theme: Light', dark: 'Theme: Dark' };

function current() {
  try { const t = localStorage.getItem(KEY); return t === 'light' || t === 'dark' ? t : 'system'; } catch { return 'system'; }
}

function apply(mode) {
  try { if (mode === 'system') localStorage.removeItem(KEY); else localStorage.setItem(KEY, mode); } catch { /* this visit only */ }
  if (mode === 'system') delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = mode;
  show(mode);
}

function show(mode) {
  document.querySelectorAll('[data-theme-toggle]').forEach((btn) => {
    btn.dataset.mode = mode;
    btn.setAttribute('aria-label', `${LABEL[mode]}. Change theme`);
    const label = btn.querySelector('.theme-label');
    if (label) label.textContent = LABEL[mode];
  });
}

document.querySelectorAll('[data-theme-toggle]').forEach((btn) => {
  btn.addEventListener('click', () => apply(ORDER[(ORDER.indexOf(current()) + 1) % ORDER.length]));
});
// a change made in Settings (or another tab) shows up here too
window.addEventListener('storage', (e) => { if (e.key === KEY) apply(current()); });
document.addEventListener('change', () => requestAnimationFrame(() => show(current())), true);
show(current());
