// Settings: opening hours with breaks, prep time, slot length, pickup instructions, theme, sign out.
import { api, put } from './api.js';
import { busy, clear, errorState, field, h, icon, segmented, skeleton, toast } from './ui.js';
import { signOut } from './app.js';

const DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
const SHORT = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const INSTRUCTIONS_MAX = 60;

let root;
let saved = null;     // last state from the server
let form = null;      // what is on screen
let errors = {};
const parts = {};

export function mount(el) {
  root = el;
  parts.body = h('div', { class: 'settings-wrap' });
  parts.savebar = h('div');
  clear(root, h('div', { class: 'view-head' }, h('h2', { text: 'Settings' })), parts.body, parts.savebar);
  load();
}

export function show() { if (!isDirty()) load(); }

async function load() {
  if (!saved) clear(parts.body, skeleton(1, 80), skeleton(1, 420), skeleton(1, 200));
  try {
    const data = await api('/shop/settings');
    saved = toForm(data);
    form = structuredClone(saved);
    errors = {};
    render();
  } catch (err) {
    clear(parts.body, errorState(err.message, load));
  }
}

const DEFAULT_RANGE = { opens: '09:00', closes: '18:00' };
const sameRanges = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const openDaysOf = hours => hours.map((r, d) => (r.length ? d : null)).filter(d => d !== null);

function toForm(data) {
  const hours = DAYS.map(() => []);
  for (const r of data.opening_hours) hours[r.weekday].push({ opens: r.opens_at, closes: r.closes_at });
  const open = openDaysOf(hours);
  const template = open.length ? hours[open[0]] : [DEFAULT_RANGE];
  return {
    // "same": one set of ranges for every open day; "per-day": a set per weekday. Both save the same payload.
    mode: open.every(d => sameRanges(hours[d], template)) ? 'same' : 'per-day',
    template: structuredClone(template),
    openDays: open,
    hours,
    slot: data.slot_length_minutes,
    prep: data.prep_lead_minutes,
    instructions: data.pickup_instructions || '',
    rules: data.capacity_rules.map(({ id: _id, ...rule }) => rule),   // kept as they are; edited elsewhere
    configured: data.hours_configured,
  };
}

/** The hours that get saved, per weekday, whichever editor is showing. */
function effectiveHours(f) {
  if (f.mode === 'per-day') return f.hours;
  return DAYS.map((_, d) => (f.openDays.includes(d) ? f.template.map(r => ({ ...r })) : []));
}

function payload(f) {
  return {
    slot_length_minutes: f.slot,
    prep_lead_minutes: f.prep,
    pickup_instructions: f.instructions.trim() || null,
    opening_hours: effectiveHours(f).flatMap((ranges, weekday) =>
      [...ranges].sort((a, b) => a.opens.localeCompare(b.opens)).map(r => ({ weekday, opens_at: r.opens, closes_at: r.closes }))),
    capacity_rules: f.rules,
  };
}

const isDirty = () => !!form && JSON.stringify(payload(form)) !== JSON.stringify(payload(saved));

function rangeProblem(ranges) {
  for (const r of ranges) {
    if (!r.opens || !r.closes) return 'Fill in both times.';
    if (r.closes <= r.opens) return 'Closing time must be after opening time.';
  }
  const sorted = [...ranges].sort((a, b) => a.opens.localeCompare(b.opens));
  for (let i = 1; i < sorted.length; i++) if (sorted[i].opens < sorted[i - 1].closes) return 'These times overlap.';
  return null;
}

function validate() {
  errors = {};
  if (form.mode === 'same') {
    if (form.openDays.length && !form.template.length) errors.same = 'Add the hours you are open.';
    else if (form.openDays.length && rangeProblem(form.template)) errors.same = rangeProblem(form.template);
  } else {
    form.hours.forEach((ranges, day) => { const problem = rangeProblem(ranges); if (problem) errors[day] = problem; });
  }
  return !Object.keys(errors).length;
}

function changed() {
  validate();
  renderSavebar();
}

function render() {
  clear(parts.body,
    !saved.configured ? h('div', { class: 'banner banner-warn', role: 'status' }, icon('clock'),
      h('p', { class: 'grow', text: 'Your shop is closed online until you set opening hours.' })) : null,
    hoursSection(),
    ordersSection(),
    displaySection());
  renderSavebar();
}

function setMode(perDay) {
  if (perDay) {
    form.hours = effectiveHours(form);
    form.mode = 'per-day';
  } else {
    const open = openDaysOf(form.hours);
    const differ = open.some(d => !sameRanges(form.hours[d], form.hours[open[0]]));
    if (open.length) form.template = structuredClone(form.hours[open[0]]);
    form.openDays = open;
    form.mode = 'same';
    if (differ) toast(`Every open day now has ${DAYS[open[0]]}'s hours. Save to keep it.`);
  }
  changed();
  render();
}

function hoursSection() {
  const perDay = form.mode === 'per-day';
  const input = h('input', { type: 'checkbox', checked: perDay, role: 'switch', 'aria-label': 'Different hours per day',
    onchange: () => setMode(input.checked) });
  const toggle = h('div', { class: 'panel-row panel-row-inline' },
    h('div', { class: 'txt' }, h('strong', { text: 'Different hours per day' }),
      h('span', { text: perDay ? 'Each day has its own hours.' : 'Off: every open day has the same hours.' })),
    h('label', { class: 'switch' }, input, h('span', { class: 'switch-track' })));
  const body = perDay
    ? form.hours.map((ranges, day) => h('div', { class: 'day', dataset: { day } },
      h('span', { class: 'day-name' }, h('span', { 'aria-hidden': 'true', text: SHORT[day] }), h('span', { class: 'sr-only', text: DAYS[day] })),
      rangesEditor(ranges, String(day), DAYS[day], true)))
    : [
      h('div', { class: 'panel-row' },
        h('span', { class: 'label', id: 'open-days', text: 'Open on' }),
        h('div', { class: 'daypicks', role: 'group', 'aria-labelledby': 'open-days' }, DAYS.map((name, d) => h('button', {
          class: 'daypick', type: 'button', 'aria-pressed': String(form.openDays.includes(d)), 'aria-label': name, text: SHORT[d],
          onclick: e => {
            form.openDays = form.openDays.includes(d) ? form.openDays.filter(x => x !== d) : [...form.openDays, d].sort();
            e.currentTarget.setAttribute('aria-pressed', String(form.openDays.includes(d)));
            changed();
            refreshError('same');
          },
        })))),
      h('div', { class: 'panel-row', dataset: { day: 'same' } },
        h('span', { class: 'label', text: 'Hours' }),
        rangesEditor(form.template, 'same', 'Every open day', false)),
    ];
  return h('section', {},
    h('div', { class: 'section-head' }, h('h3', { text: 'Opening hours' }),
      h('span', { class: 'meta', text: 'Add a break to close for lunch' })),
    h('div', { class: 'panel' }, toggle, body));
}

function rangesEditor(ranges, key, label, perDay) {
  const rangeEls = ranges.map((r, idx) => {
    const opens = h('input', { class: 'input', type: 'time', value: r.opens, 'aria-label': `${label} opens`, step: 300,
      onchange: e => { r.opens = e.target.value; changed(); refreshError(key); } });
    const closes = h('input', { class: 'input', type: 'time', value: r.closes, 'aria-label': `${label} closes`, step: 300,
      onchange: e => { r.closes = e.target.value; changed(); refreshError(key); } });
    return h('div', { class: 'range' }, opens, h('span', { class: 'to', text: 'to' }), closes,
      h('button', { class: 'icon-btn', type: 'button', 'aria-label': `Remove ${label} ${r.opens}–${r.closes}`,
        onclick: () => { ranges.splice(idx, 1); changed(); render(); } }, icon('x')));
  });
  const add = h('button', { class: 'link-btn', type: 'button', onclick: () => {
    const last = ranges[ranges.length - 1];
    ranges.push(last ? { opens: bump(last.closes, 60), closes: bump(last.closes, 240) } : { ...DEFAULT_RANGE });
    changed();
    render();
    root.querySelector(`[data-day="${key}"] .range:last-child input`)?.focus();
  } }, ranges.length ? 'Add break' : perDay ? 'Set hours' : 'Add hours');
  const copy = perDay && ranges.length ? h('button', { class: 'link-btn', type: 'button', onclick: () => {
    form.hours = form.hours.map(() => ranges.map(r => ({ ...r })));
    changed();
    render();
    toast(`Copied ${label} to every day. Save to keep it.`);
  } }, 'Copy to all days') : null;
  const error = h('p', { class: 'error-text', role: 'alert', text: errors[key] || '', hidden: !errors[key] });
  return h('div', { class: 'ranges' },
    ranges.length ? rangeEls : h('span', { class: 'day-closed', text: 'Closed' }),
    error,
    h('div', { class: 'day-actions' }, add, copy));
}

function refreshError(key) {
  const el = root.querySelector(`[data-day="${key}"] .error-text`);
  if (!el) return;
  el.textContent = errors[key] || '';
  el.hidden = !errors[key];
}

/** "HH:MM" plus minutes, capped at 23:55 */
function bump(hhmm, minutes) {
  const [hh, mm] = hhmm.split(':').map(Number);
  const total = Math.min(23 * 60 + 55, hh * 60 + mm + minutes);
  return `${String(Math.floor(total / 60)).padStart(2, '0')}:${String(total % 60).padStart(2, '0')}`;
}

function ordersSection() {
  const prepValue = h('span', { class: 'ctl-value num', style: 'text-align:center;min-width:72px', text: `${form.prep} min`, 'aria-live': 'polite' });
  const step = d => { form.prep = Math.max(0, Math.min(120, form.prep + d)); prepValue.textContent = `${form.prep} min`; changed(); };
  const instructions = field('Pickup instructions', {
    value: form.instructions, max: INSTRUCTIONS_MAX, placeholder: 'e.g. Counter 2, next to the juice stall', autocomplete: 'off',
    hint: 'One line under the payment message in WhatsApp.',
  });
  instructions.input.addEventListener('input', () => { form.instructions = instructions.input.value; changed(); });
  return h('section', {},
    h('div', { class: 'section-head' }, h('h3', { text: 'Orders' })),
    h('div', { class: 'panel' },
      h('div', { class: 'panel-row panel-row-inline' },
        h('div', { class: 'txt' }, h('strong', { id: 'prep-label', text: 'Prep time' }), h('span', { text: 'Earliest pickup is this long after an order.' })),
        h('div', { class: 'stepper', role: 'group', 'aria-labelledby': 'prep-label' },
          h('button', { class: 'chip', type: 'button', 'aria-label': '5 minutes less', onclick: () => step(-5) }, icon('minus', 'ico-sm')),
          prepValue,
          h('button', { class: 'chip', type: 'button', 'aria-label': '5 minutes more', onclick: () => step(5) }, icon('plus', 'ico-sm')))),
      h('div', { class: 'panel-row' },
        h('div', { class: 'panel-row-inline' }, h('div', { class: 'txt' }, h('strong', { text: 'Slot length' }), h('span', { text: 'Students pick a pickup time in steps of this size.' }))),
        segmented([10, 15, 20, 30].map(n => ({ value: n, label: `${n} min` })), form.slot, v => { form.slot = v; changed(); }, 'Slot length')),
      h('div', { class: 'panel-row' }, instructions.el)));
}

function displaySection() {
  let theme = 'system';
  try { theme = localStorage.getItem('tnt_theme') || 'system'; } catch { /* default */ }
  const setTheme = v => {
    try { if (v === 'system') localStorage.removeItem('tnt_theme'); else localStorage.setItem('tnt_theme', v); } catch { /* this visit only */ }
    if (v === 'system') delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = v;
  };
  return h('section', {},
    h('div', { class: 'section-head' }, h('h3', { text: 'This device' })),
    h('div', { class: 'panel' },
      h('div', { class: 'panel-row' },
        h('div', { class: 'txt' }, h('strong', { text: 'Theme' })),
        segmented([{ value: 'system', label: 'Same as phone' }, { value: 'light', label: 'Light' }, { value: 'dark', label: 'Dark' }], theme, setTheme, 'Theme')),
      h('div', { class: 'panel-row panel-row-inline' },
        h('div', { class: 'txt' }, h('strong', { text: 'Sign out' }), h('span', { text: 'You need the password to sign in again.' })),
        h('button', { class: 'btn btn-secondary btn-sm', type: 'button', onclick: signOut }, icon('logout', 'ico-sm'), 'Sign out'))));
}

function renderSavebar() {
  if (!isDirty()) { clear(parts.savebar); return; }
  const save = h('button', { class: 'btn btn-primary btn-sm', type: 'button', text: 'Save changes', disabled: !validate() });
  save.addEventListener('click', () => busy(save, saveAll));
  clear(parts.savebar, h('div', { class: 'savebar', role: 'region', 'aria-label': 'Unsaved changes' },
    h('span', { class: 'grow', text: Object.keys(errors).length ? 'Fix the hours to save' : 'Unsaved changes' }),
    h('button', { class: 'btn btn-ghost btn-sm', type: 'button', text: 'Discard', onclick: () => { form = structuredClone(saved); errors = {}; render(); } }),
    save));
}

async function saveAll() {
  if (!validate()) { render(); return; }
  const body = payload(form);
  try {
    saved = toForm(await put('/shop/settings', body));
    form = structuredClone(saved);
    render();
    toast(saved.configured ? 'Saved' : 'Saved. The shop stays closed online until you set hours.');
  } catch (err) {
    toast(err.message, { kind: 'error', duration: 6000 });
  }
}
