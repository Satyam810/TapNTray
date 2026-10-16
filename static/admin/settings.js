// Settings: pause/resume ordering for the whole platform, the data quality list (GET /admin/menu-check),
// theme, and sign out.
import { api, put } from './api.js';
import { h, icon, clear, plural, segmented, toast, toastError, errorState } from '/dashboard/ui.js';
import { viewHead, arr } from './util.js';
import { platform, setPaused } from './store.js';
import { signOut } from './app.js';

const THEME_KEY = 'tnt_theme';
let hostEl = null;
let els = {};

export async function render(host) {
  hostEl = host;
  els = {
    banner: h('div'),
    ordering: h('div', { class: 'panel-row' }),
    quality: h('div', { class: 'adm-stack' }),
  };
  clear(host,
    viewHead('Settings'),
    els.banner,
    h('section', { class: 'adm-stack', 'aria-labelledby': 'set-ord' },
      h('div', { class: 'section-head' }, h('h3', { id: 'set-ord', text: 'Ordering' })),
      h('div', { class: 'panel' }, els.ordering)),
    h('section', { class: 'adm-stack', 'aria-labelledby': 'set-dq' },
      h('div', { class: 'section-head' }, h('h3', { id: 'set-dq', text: 'Data quality' }),
        h('span', { class: 'meta', text: 'Menu problems across all shops' })),
      els.quality),
    h('section', { class: 'adm-stack', 'aria-labelledby': 'set-look' },
      h('div', { class: 'section-head' }, h('h3', { id: 'set-look', text: 'This device' })),
      h('div', { class: 'panel' },
        h('div', { class: 'panel-row panel-row-inline' },
          h('div', { class: 'txt' }, h('strong', { text: 'Theme' }), h('span', { text: 'System follows your phone or computer.' })),
          themeControl()),
        h('div', { class: 'panel-row panel-row-inline' },
          h('div', { class: 'txt' }, h('strong', { text: 'Sign out' }), h('span', { text: 'Signs this browser out of the admin panel.' })),
          h('button', { type: 'button', class: 'btn btn-secondary', onclick: signOut }, icon('logout'), h('span', { text: 'Sign out' }))))));

  loadOrdering();
  loadQuality();
}

// ── Ordering ──

async function loadOrdering() {
  clear(els.ordering, h('div', { class: 'skel', style: 'height:56px' }));
  try {
    const data = await api('/platform/ordering');
    setPaused(!!data?.paused);
  } catch (err) {
    if (hostEl.isConnected) clear(els.ordering, errorState(err.message || "Couldn't load the ordering switch.", loadOrdering));
    return;
  }
  if (hostEl.isConnected) drawOrdering();
}

function drawOrdering(confirming = false) {
  const paused = !!platform.paused;
  clear(els.banner, paused
    ? h('div', { class: 'banner banner-warn', role: 'status' }, icon('pause'),
      h('p', { class: 'grow', text: "Ordering is paused. Students can't place new orders. Orders already placed carry on." }))
    : null);

  if (confirming) {
    const yes = h('button', { type: 'button', class: paused ? 'btn btn-primary' : 'btn btn-danger', text: paused ? 'Yes, resume ordering' : 'Yes, pause ordering' });
    const back = h('button', { type: 'button', class: 'btn btn-secondary', text: 'Back', onclick: () => drawOrdering() });
    yes.addEventListener('click', async () => {
      if (yes.disabled) return;
      yes.disabled = true;
      back.disabled = true;
      try {
        const data = await put('/platform/ordering', { paused: !paused });
        setPaused(typeof data?.paused === 'boolean' ? data.paused : !paused);
        toast(platform.paused ? 'Ordering paused' : 'Ordering resumed');
      } catch (err) {
        toastError(err);
      }
      if (hostEl.isConnected) drawOrdering();
    });
    clear(els.ordering,
      h('p', { role: 'alert', text: paused
        ? 'Resume ordering? Students can place orders again straight away.'
        : 'Pause ordering for every shop? The bot and the booking page refuse new orders until you resume. Orders already placed carry on.' }),
      h('div', { class: 'row wrap' }, back, yes));
    back.focus();
    return;
  }

  clear(els.ordering, h('div', { class: 'panel-row-inline' },
    h('div', { class: 'txt' },
      h('strong', null, h('span', { class: 'status', dataset: { s: paused ? 'late' : 'ready' }, text: paused ? 'Paused' : 'Taking orders' })),
      h('span', { text: paused ? 'No shop accepts new orders right now.' : 'Each shop still follows its own hours and switches.' })),
    h('button', { type: 'button', class: paused ? 'btn btn-primary' : 'btn btn-secondary', onclick: () => drawOrdering(true) },
      icon(paused ? 'play' : 'pause'), h('span', { text: paused ? 'Resume ordering' : 'Pause ordering' }))));
}

// ── Data quality ──

async function loadQuality() {
  clear(els.quality, h('div', { class: 'skel', style: 'height:120px' }));
  let rows;
  try {
    rows = arr(await api('/menu-check'));
  } catch (err) {
    if (hostEl.isConnected) clear(els.quality, errorState(err.message || "Couldn't run the menu check.", loadQuality));
    return;
  }
  if (!hostEl.isConnected) return;
  const withProblems = rows.filter(r => arr(r.problems).length);
  if (!withProblems.length) {
    clear(els.quality, h('p', { class: 'empty', text: 'No menu problems in any shop.' }));
    return;
  }
  clear(els.quality, h('ul', { class: 'needs' }, withProblems.map(r => {
    const problems = arr(r.problems);
    return h('li', null, h('a', { class: 'need', href: `#/menus?shop=${encodeURIComponent(r.shop_id)}` },
      h('span', { class: 'grow' },
        h('strong', { text: `${r.shop_name || 'A shop'}: ${plural(problems.length, 'problem')}` }),
        problems.slice(0, 3).map(p => h('span', { class: 'need-meta', text: typeof p === 'string' ? p : (p.message || p.code || '') }))),
      icon('right')));
  })));
}

// ── Theme ──

function themeControl() {
  let current = 'system';
  try { current = localStorage.getItem(THEME_KEY) || 'system'; } catch { /* private mode */ }
  return segmented([
    { value: 'system', label: 'System' }, { value: 'light', label: 'Light' }, { value: 'dark', label: 'Dark' },
  ], current, value => {
    try {
      if (value === 'system') localStorage.removeItem(THEME_KEY); else localStorage.setItem(THEME_KEY, value);
    } catch { /* the choice lasts for this visit */ }
    if (value === 'system') delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = value;
  }, 'Theme');
}
