// DOM helpers, formatting, sheets and toasts. No innerHTML anywhere: every value from the
// server goes in as a text node or an attribute, so shop, item and category names can't inject markup.

const SVG = 'http://www.w3.org/2000/svg';

/** h('button', {class: 'btn', onclick: fn}, 'Accept') */
export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  if (attrs) {
    for (const [key, value] of Object.entries(attrs)) {
      if (value === null || value === undefined || value === false) continue;
      if (key === 'class') el.className = value;
      else if (key === 'text') el.textContent = value;
      else if (key === 'dataset') Object.assign(el.dataset, value);
      else if (key.startsWith('on') && typeof value === 'function') el.addEventListener(key.slice(2), value);
      else if (key in el && typeof value !== 'string' && key !== 'list') el[key] = value;
      else el.setAttribute(key, value === true ? '' : String(value));
    }
  }
  append(el, children);
  return el;
}

function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

export function icon(name, cls = '') {
  const svg = document.createElementNS(SVG, 'svg');
  svg.setAttribute('class', `ico ${cls}`.trim());
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS(SVG, 'use');
  use.setAttribute('href', `#i-${name}`);
  svg.append(use);
  return svg;
}

export function clear(el, ...children) {
  el.replaceChildren();
  append(el, children);
  return el;
}

// ── Formatting (IST, the shop's time zone) ──

const TZ = 'Asia/Kolkata';
const inr = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 });
const inrPaise = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', minimumFractionDigits: 2, maximumFractionDigits: 2 });
const clock = new Intl.DateTimeFormat('en-US', { timeZone: TZ, hour: 'numeric', minute: '2-digit' });
const dayFmt = new Intl.DateTimeFormat('en-GB', { timeZone: TZ, weekday: 'short', day: 'numeric', month: 'short' });

/** Server times are UTC. Postgres sends an offset; SQLite (local runs) doesn't, so add the Z. */
export function toDate(value) {
  if (value instanceof Date) return value;
  const s = String(value);
  return new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(s) ? s : `${s}Z`);
}

export function money(value) {
  const n = Math.round(Number(value || 0) * 100) / 100;
  return Number.isInteger(n) ? inr.format(n) : inrPaise.format(n);   // ₹80, ₹27.50
}

/** The number in a price someone typed: "₹1,250", "25", "27.5" -> 1250, 25, 27.5 (NaN if none). */
export function parseMoney(text) {
  const clean = String(text ?? '').replace(/[^\d.-]/g, '');
  return clean ? Number(clean) : NaN;
}

export const samePrice = (a, b) => Math.round(Number(a) * 100) === Math.round(Number(b) * 100);

/** "3:05 PM" */
export function clockTime(date) {
  return clock.format(toDate(date));
}

/** {main: "3:05", ampm: "PM"} for the big ticket figures */
export function clockParts(date) {
  const parts = clock.formatToParts(toDate(date));
  const main = parts.filter(p => p.type === 'hour' || p.type === 'minute' || p.type === 'literal' && p.value === ':')
    .map(p => p.value).join('');
  const ampm = parts.find(p => p.type === 'dayPeriod')?.value || '';
  return { main, ampm };
}

/** "14:30" -> "2:30 PM" */
export function hhmm12(value) {
  const [h, m] = value.split(':').map(Number);
  const ampm = h >= 12 ? 'PM' : 'AM';
  return `${(h % 12) || 12}:${String(m).padStart(2, '0')} ${ampm}`;
}

export function dayLabel(date) {
  return dayFmt.format(toDate(date));
}

/** Minutes since midnight IST, now. */
export function istMinutesNow() {
  const parts = new Intl.DateTimeFormat('en-GB', { timeZone: TZ, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
    .formatToParts(new Date());
  const get = type => Number(parts.find(p => p.type === type).value);
  return get('hour') * 60 + get('minute');
}

export function plural(n, one, many = `${one}s`) {
  return `${n} ${n === 1 ? one : many}`;
}

// ── Building blocks ──

export function skeleton(count, height = 120) {
  return Array.from({ length: count }, () => h('div', { class: 'skel', style: `height:${height}px`, 'aria-hidden': 'true' }));
}

export function emptyState(title, text, action) {
  return h('div', { class: 'empty' }, h('strong', { text: title }), text ? h('p', { text }) : null, action || null);
}

export function errorState(text, retry) {
  return h('div', { class: 'banner banner-error', role: 'alert' },
    icon('alert'), h('p', { class: 'grow', text }),
    retry ? h('button', { class: 'btn btn-secondary btn-sm', onclick: retry, text: 'Try again' }) : null);
}

/** Segmented control. options: [{value, label, count?}] */
export function segmented(options, value, onChange, label) {
  const wrap = h('div', { class: 'seg', role: 'group', 'aria-label': label });
  const buttons = options.map(o => h('button', {
    type: 'button', 'aria-pressed': String(o.value === value), dataset: { value: o.value },
    onclick: () => {
      buttons.forEach(b => b.setAttribute('aria-pressed', String(b.dataset.value === o.value)));
      onChange(o.value);
    },
  }, o.label, o.count !== undefined ? h('span', { class: 'n', text: o.count }) : null));
  wrap.append(...buttons);
  return wrap;
}

export function toggleSwitch(checked, label, onChange, { hideLabel = false } = {}) {
  const input = h('input', { type: 'checkbox', checked, role: 'switch', onchange: () => onChange(input.checked, input) });
  return h('label', { class: 'switch' }, input, h('span', { class: 'switch-track' }),
    h('span', { class: hideLabel ? 'sr-only' : '', text: label }));
}

let fieldSeq = 0;
/** Labelled input. Returns {el, input}. max shows a live "12/24" counter. */
export function field(label, { value = '', type = 'text', max, hint, inputmode, placeholder, autocomplete, required, step, min } = {}) {
  const id = `f${++fieldSeq}`;
  const input = h('input', {
    id, class: 'input', type, value: value ?? '', inputmode, placeholder, autocomplete, required, step, min,
    maxlength: max, 'aria-describedby': hint ? `${id}-hint` : null,
  });
  const counter = max ? h('span', { class: 'counter', 'aria-live': 'polite' }) : null;
  const update = () => {
    if (!counter) return;
    counter.textContent = `${input.value.length}/${max}`;
    if (input.value.length >= max) counter.dataset.over = ''; else delete counter.dataset.over;
  };
  input.addEventListener('input', update);
  update();
  const error = h('p', { class: 'error-text', id: `${id}-err`, hidden: true });
  const el = h('div', { class: 'field' },
    h('label', { class: 'label', for: id }, h('span', { text: label }), counter),
    input,
    hint ? h('p', { class: 'hint', id: `${id}-hint`, text: hint }) : null,
    error);
  const setError = text => {
    error.hidden = !text;
    error.textContent = text || '';
    input.setAttribute('aria-invalid', text ? 'true' : 'false');
    if (text) input.setAttribute('aria-errormessage', `${id}-err`);
  };
  return { el, input, setError };
}

export function selectField(label, options, value) {
  const id = `f${++fieldSeq}`;
  const select = h('select', { id, class: 'select' },
    options.map(o => h('option', { value: o.value, selected: o.value === value, text: o.label })));
  return { el: h('div', { class: 'field' }, h('label', { class: 'label', for: id, text: label }), select), select };
}

// ── Toasts ──

const toastRoot = () => document.getElementById('toasts');

export function toast(message, { kind = 'info', action, actionLabel, duration = 4000 } = {}) {
  const el = h('div', { class: `toast${kind === 'error' ? ' toast-error' : ''}`, role: kind === 'error' ? 'alert' : 'status' },
    h('span', { class: 'grow', text: message }));
  let timer;
  const close = () => { clearTimeout(timer); el.remove(); };
  if (action) {
    el.append(h('button', { type: 'button', text: actionLabel || 'Undo', onclick: () => { close(); action(); } }));
  }
  toastRoot().append(el);
  timer = setTimeout(close, duration);
  return close;
}

export function toastError(err, fallback = "Couldn't save. Try again.") {
  toast(err?.message || fallback, { kind: 'error', duration: 6000 });
}

// Actions that can be undone are held back for UNDO_MS and only then sent, so Undo never needs a
// server rollback. Anything still pending when the page is hidden is sent straight away.
const UNDO_MS = 5000;
const pending = new Map();

export function undoable(key, message, run, { onUndo, onError } = {}) {
  if (pending.has(key)) pending.get(key).cancel();
  let done = false;
  const fire = async (keepalive = false) => {
    if (done) return;
    done = true;
    pending.delete(key);
    try { await run(keepalive); } catch (err) { onError?.(err); }
  };
  const timer = setTimeout(() => { closeToast(); fire(); }, UNDO_MS);
  const cancel = () => { if (done) return; done = true; clearTimeout(timer); pending.delete(key); };
  const closeToast = toast(message, {
    duration: UNDO_MS, actionLabel: 'Undo',
    action: () => { cancel(); onUndo?.(); },
  });
  pending.set(key, { cancel, fire });
}

export function isPending(key) { return pending.has(key); }

export function flushPending() {
  for (const p of [...pending.values()]) p.fire(true);
}

// ── Sheet (bottom sheet on phones, side sheet from 768px) ──

let openSheetClose = null;

export function sheet({ title, body, footer, onClose, initialFocus }) {
  openSheetClose?.();
  const lastFocus = document.activeElement;
  const titleId = `sheet-${++fieldSeq}`;
  const scrim = h('div', { class: 'scrim' });
  const closeBtn = h('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Close' }, icon('x'));
  const bodyEl = h('div', { class: 'sheet-body' }, body);
  const footEl = footer ? h('div', { class: 'sheet-foot' }, footer) : null;
  const panel = h('div', { class: 'sheet', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleId },
    h('div', { class: 'sheet-grip', 'aria-hidden': 'true' }),
    h('div', { class: 'sheet-head' }, h('h2', { id: titleId, text: title }), closeBtn),
    bodyEl, footEl);

  const onKey = e => {
    if (e.key === 'Escape') { e.stopPropagation(); close(); }
    if (e.key === 'Tab') trapFocus(e, panel);
  };
  let closed = false;
  function close() {
    if (closed) return;
    closed = true;
    openSheetClose = null;
    document.removeEventListener('keydown', onKey, true);
    delete panel.dataset.open;
    delete scrim.dataset.open;
    document.body.style.overflow = '';
    const done = () => { panel.remove(); scrim.remove(); };
    if (getComputedStyle(panel).transitionDuration === '0s') done();
    else { panel.addEventListener('transitionend', done, { once: true }); setTimeout(done, 400); }
    onClose?.();
    if (lastFocus && document.contains(lastFocus)) lastFocus.focus();
  }
  closeBtn.addEventListener('click', close);
  scrim.addEventListener('click', close);
  document.addEventListener('keydown', onKey, true);
  document.body.append(scrim, panel);
  document.body.style.overflow = 'hidden';
  requestAnimationFrame(() => {
    panel.dataset.open = '';
    scrim.dataset.open = '';
    const target = initialFocus || panel.querySelector('input, select, textarea, .sheet-body button') || closeBtn;
    target.focus({ preventScroll: true });
  });
  openSheetClose = close;
  return { close, body: bodyEl, panel, setFooter: (...nodes) => footEl && clear(footEl, ...nodes) };
}

export function closeSheet() { openSheetClose?.(); }
export function sheetOpen() { return openSheetClose !== null; }

function trapFocus(e, root) {
  const focusable = [...root.querySelectorAll('button, input, select, textarea, a[href], [tabindex]:not([tabindex="-1"])')]
    .filter(el => !el.disabled && el.offsetParent !== null);
  if (!focusable.length) return;
  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
}

/** Disable a button while an async action runs. */
export async function busy(button, run) {
  const label = button.textContent;
  button.disabled = true;
  button.setAttribute('aria-busy', 'true');
  try { return await run(); }
  finally { button.disabled = false; button.removeAttribute('aria-busy'); if (!button.textContent) button.textContent = label; }
}

export function isTyping(e) {
  const t = e.target;
  return t instanceof HTMLElement && (t.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(t.tagName));
}

export const isDesktop = () => matchMedia('(min-width: 1024px)').matches;
