// Orders (dashboards v6): one shop controls card (status chips on phones), the next 8 slots as a
// strip (all of today's slots one tap away), requests with a countdown, the New → Preparing → Ready
// board with countdown pills and a cooking bar, and the pickup scanner.
import { api, post, put } from './api.js';
import {
  busy, clear, clockParts, clockTime, emptyState, errorState, field, h, hhmm12, icon, isDesktop, istMinutesNow, money,
  plural, segmented, sheet, skeleton, toDate, toast, toastError, undoable,
} from './ui.js';
import { chime, setShopOpen } from './app.js';

const COLS = [
  { key: 'new', status: 'confirmed', label: 'New', action: 'Start', role: 'start', path: 'start-preparing', next: 'preparing', done: n => `Started #${n}` },
  { key: 'preparing', status: 'preparing', label: 'Preparing', action: 'Ready', role: 'ready', path: 'mark-ready', next: 'ready', done: n => `#${n} marked ready` },
  { key: 'ready', status: 'ready', label: 'Ready', action: 'Picked up', role: 'outline', path: 'mark-picked-up', next: null, done: n => `#${n} picked up` },
];
const COL_OF_STATUS = Object.fromEntries(COLS.map(c => [c.status, c]));
const SOON_MIN = 5;        // "in 4 min" turns amber at this many minutes or fewer
const NEXT_SLOTS = 8;

const state = {
  controls: null,
  hoursConfigured: true,
  requests: [],
  orders: { new: [], preparing: [], ready: [] },
  slots: [],
  loaded: false,
  error: null,
  tab: 'new',
  find: '',
  showPast: false,
  controlsOpen: false, // phones: the full controls card under the status chips
  seen: null,          // ids already announced, so the chime only plays for new ones
  arrived: new Set(),  // new orders and requests since the last load: they slide in with a short glow
  moves: new Map(),    // order id -> status it is moving to while Undo is open ('gone' = left the board)
  entering: null,
};

let root;
const parts = {};
let ticker = null;
let clocks = [];         // in-place updaters for the countdown pills and cooking bars

export function mount(el) {
  root = el;
  parts.hours = h('div');
  parts.chips = h('div', { class: 'status-chips', role: 'group', 'aria-label': 'Shop status' });
  parts.controls = h('div', { class: 'controls', id: 'shop-controls', role: 'group', 'aria-label': 'Shop controls' }, skeleton(4, 64));
  parts.slots = h('div', { class: 'slot-strip-wrap' });
  parts.requests = h('div');
  parts.board = h('div', { class: 'board' });
  parts.findInput = h('input', {
    class: 'input', type: 'search', placeholder: 'Find order #', inputmode: 'numeric', 'aria-label': 'Find order by number',
    oninput: () => { state.find = parts.findInput.value.trim().replace(/^#/, ''); renderBoard(); },
  });
  document.getElementById('top-find').append(parts.findInput);   // desktop page header, next to Scan pickup
  const actionbar = h('div', { class: 'actionbar' },
    h('button', { class: 'btn btn-raised', type: 'button', onclick: openScan }, icon('qr'), 'Scan pickup QR'),
    h('button', { class: 'btn btn-secondary', type: 'button', 'aria-label': 'Type order number', onclick: () => openScan({ manual: true }) }, icon('hash')));
  clear(root, parts.hours, parts.chips, parts.controls, parts.slots, parts.requests, parts.board, actionbar);
  renderBoard();
  load();
  ticker = setInterval(tick, 1000);
  // Countdowns, late and "now" move on. Updated in place, so focus and scroll stay where they are.
  setInterval(() => {
    if (!root.hidden && !document.getElementById('app').hidden) { clocks.forEach(update => update()); renderSlots(); }
  }, 30000);
}

export function show() { load(); }
export function onLive() { load(); }
export function focusSearch() {
  if (isDesktop()) { parts.findInput.focus(); parts.findInput.select(); }
  else openScan({ manual: true });
}

// ── Data ──

let loading = null;
async function load() {
  if (loading) return loading;
  loading = (async () => {
    try {
      const [controls, requests, confirmed, preparing, ready, slots, shopSettings] = await Promise.all([
        api('/shop/controls'), api('/shop/slots/requests'), api('/orders/confirmed'), api('/orders/preparing'),
        api('/orders/ready'), api('/shop/slots'), api('/shop/settings'),
      ]);
      const now = Date.now();
      state.controls = controls;
      const seen = new Map(state.requests.map(r => [r.id, r]));
      state.requests = requests.map(r => ({ ...r, deadline: now + r.expires_in_seconds * 1000, expiredSeen: seen.get(r.id)?.expiredSeen }));
      state.orders = applyMoves({ new: confirmed, preparing, ready });
      state.slots = slots;
      state.hoursConfigured = shopSettings.hours_configured;
      state.error = null;
      announce();
      state.loaded = true;
    } catch (err) {
      state.error = err;
    } finally {
      loading = null;
    }
    renderAll();
  })();
  return loading;
}

function applyMoves(lists) {
  if (!state.moves.size) return lists;
  const all = [...lists.new, ...lists.preparing, ...lists.ready];
  const out = { new: [], preparing: [], ready: [] };
  for (const order of all) {
    const to = state.moves.get(order.id);
    if (to === 'gone') continue;
    const status = to || order.status;
    out[COL_OF_STATUS[status].key].push({ ...order, status });
  }
  return out;
}

function announce() {
  const ids = [...state.requests.map(r => r.id), ...state.orders.new.map(o => o.id)];
  const fresh = state.seen ? ids.filter(id => !state.seen.has(id)) : [];
  if (fresh.length) chime();
  state.arrived = new Set(fresh);
  state.seen = new Set([...(state.seen || []), ...ids]);
}

function renderAll() {
  renderHours();
  renderControls();
  renderChips();
  renderRequests();
  renderBoard();
  renderSlots();
  const waiting = state.requests.length + state.orders.new.length;
  const badge = document.getElementById('orders-count');
  badge.hidden = !waiting;
  badge.textContent = waiting;
  state.arrived = new Set();   // the glow plays once
}

function renderHours() {
  clear(parts.hours, state.loaded && !state.hoursConfigured
    ? h('div', { class: 'banner banner-warn', role: 'status' }, icon('clock'),
      h('p', { class: 'grow', text: 'Your shop is closed online until you set opening hours.' }),
      h('button', { class: 'btn btn-secondary btn-sm', type: 'button', text: 'Set hours', onclick: () => { location.hash = 'settings'; } }))
    : null);
}

// ── Controls ──

function slotMinutes() {
  const s = state.slots[0];
  return s ? toMin(s.ends_at) - toMin(s.starts_at) : null;
}

function renderControls() {
  const c = state.controls;
  if (!c) {
    if (state.error) clear(parts.controls, ...skeleton(4, 64));
    return;
  }
  setShopOpen(c.online_open);
  parts.controls.toggleAttribute('data-open', state.controlsOpen);
  const cell = (title, hint, control, id) => h('div', { class: 'ctl' },
    h('span', { class: 'ctl-text' }, h('span', { class: 'ctl-label', id, text: title }), h('span', { class: 'ctl-hint num', text: hint })),
    control);
  const switchBtn = (on, label, onclick) => h('button', {
    class: 'switch-btn', type: 'button', role: 'switch', 'aria-checked': String(on), 'aria-label': label, onclick,
  }, h('span', { class: 'switch-track', 'aria-hidden': 'true' }));

  const online = cell('Online orders',
    c.online_open ? (c.next_asap ? `Open · earliest ${hhmm12(c.next_asap)}` : 'Open · no slots left today') : "Closed · students can't order",
    switchBtn(c.online_open, 'Online orders', () => control('/shop/controls/online', { open: !c.online_open }, { online_open: !c.online_open })));

  const auto = cell('Auto-accept', c.auto_accept ? 'Paid orders come straight in' : 'Paused · you answer each',
    switchBtn(c.auto_accept, 'Auto-accept', () => control('/shop/controls/auto-accept', { enabled: !c.auto_accept }, { auto_accept: !c.auto_accept })));

  const limit = c.max_orders_per_slot;
  const step = delta => control('/shop/controls/limit', { delta }, { max_orders_per_slot: Math.max(0, (limit ?? 0) + delta) });
  const minutes = slotMinutes();
  const limitCell = cell('Orders per slot', minutes ? `Every ${minutes} min` : 'Per pickup slot',
    h('div', { class: 'stepper', role: 'group', 'aria-labelledby': 'ctl-limit' },
      h('button', { class: 'chip', type: 'button', 'aria-label': 'One fewer order per slot', disabled: limit === 0, onclick: () => step(-1) }, icon('minus', 'ico-sm')),
      h('span', { class: 'ctl-value num', text: limit ?? 'No limit', 'aria-live': 'polite' }),
      h('button', { class: 'chip', type: 'button', 'aria-label': 'One more order per slot', onclick: () => step(1) }, icon('plus', 'ico-sm'))),
    'ctl-limit');

  const extra = c.busy_extra_minutes || 0;
  const busyCell = cell('Kitchen busy?', extra ? `+${extra} min on new orders` : 'Adds time to new orders',
    h('div', { class: 'ctl-row', role: 'group', 'aria-labelledby': 'ctl-busy' },
      [5, 10].map(n => h('button', {
        class: 'chip', type: 'button', 'aria-label': `Add ${n} minutes`, text: `+${n}`,
        onclick: () => control('/shop/controls/busy', { add: n }, { busy_extra_minutes: extra + n }),
      })),
      extra ? h('button', {
        class: 'chip chip-ghost', type: 'button', text: 'Clear', 'aria-label': 'Clear extra prep time',
        onclick: () => control('/shop/controls/busy', { reset: true }, { busy_extra_minutes: 0 }),
      }) : null),
    'ctl-busy');

  clear(parts.controls, online, auto, limitCell, busyCell);
}

/** Phones: one row of status chips; a tap opens or closes the full controls card under them. */
function renderChips() {
  const c = state.controls;
  if (!c) { clear(parts.chips); return; }
  const chip = (text, tone) => h('button', {
    class: 'status-chip', type: 'button', 'aria-expanded': String(state.controlsOpen), 'aria-controls': 'shop-controls',
    onclick: () => { state.controlsOpen = !state.controlsOpen; renderControls(); renderChips(); },
  }, tone ? h('span', { class: 'dot', dataset: { tone }, 'aria-hidden': 'true' }) : null, text);
  clear(parts.chips,
    chip(c.online_open ? 'Online ON' : 'Online OFF', c.online_open ? 'on' : 'off'),
    chip(c.auto_accept ? 'Auto-accept ON' : 'Auto-accept OFF', c.auto_accept ? 'on' : 'warn'),
    chip(`Limit ${c.max_orders_per_slot ?? '–'} / slot`),
    chip(`Busy +${c.busy_extra_minutes || 0} min`));
}

/** One tap: show the change now, send it, roll back if the server says no. */
async function control(path, body, optimistic) {
  const before = state.controls;
  state.controls = { ...before, ...optimistic };
  renderControls();
  renderChips();
  try {
    state.controls = await post(path, body);
  } catch (err) {
    state.controls = before;
    toastError(err);
  }
  renderControls();
  renderChips();
}

// ── Requests ──

const reqEls = new Map();

function renderRequests() {
  reqEls.clear();
  if (!state.requests.length) { clear(parts.requests); return; }
  const cards = state.requests.map(requestCard);
  clear(parts.requests,
    h('div', { class: 'section-head' },
      h('h3', { text: plural(state.requests.length, 'order request') }),
      h('span', { class: 'meta', text: 'Answer within 2 minutes' })),
    h('div', { class: 'reqs' }, cards));
}

function requestCard(r) {
  const left = h('span', { class: 'cd-pill num', dataset: { tone: 'warn' }, 'aria-label': 'Time left' });
  const bar = h('span');
  const accept = h('button', { class: 'btn btn-kitchen btn-start', type: 'button', onclick: () => acceptRequest(r) }, icon('check'), 'Accept');
  const reject = h('button', { class: 'btn btn-kitchen btn-outline', type: 'button', text: 'Reject', onclick: () => rejectRequest(r) });
  const fill = r.slot_limit !== null && r.slot_booked !== null ? `${r.slot_booked}/${r.slot_limit} booked` : null;
  const card = h('article', { class: 'req', 'aria-label': `Request ${r.order_number}`, dataset: state.arrived.has(r.id) ? { arrived: '' } : {} },
    h('div', { class: 'req-timer', 'aria-hidden': 'true' }, bar),
    h('div', { class: 'card-top' },
      h('span', { class: 'card-id req-no' }, `#${r.order_number}`, h('span', { class: 'pill pill-new', text: 'REQUEST' })),
      left),
    h('div', { class: 'card-time' }, h('span', { text: 'Pickup' }), h('strong', { class: 'num', text: r.slot_start ? hhmm12(r.slot_start) : 'ASAP' })),
    fill || r.over_limit_if_accepted ? h('div', { class: 'req-meta' },
      fill ? h('span', { class: 'num', text: fill }) : null,
      r.over_limit_if_accepted ? h('span', { class: 'pill pill-warn', text: `Goes ${r.over_limit_if_accepted} over the slot limit` }) : null) : null,
    itemList(r.items.map(i => ({ qty: i.qty, name: i.name, variant: i.variant }))),
    h('div', { class: 'ticket-foot' }, h('span', { class: 'ticket-total num', text: money(r.item_total) })),
    h('div', { class: 'req-actions' }, reject, accept));
  reqEls.set(r.id, { card, left, bar, accept, reject, r });
  updateTimer(reqEls.get(r.id));
  return card;
}

function tick() {
  if (document.getElementById('app').hidden) return;   // signed out
  for (const entry of reqEls.values()) updateTimer(entry);
}

function updateTimer({ card, left, bar, accept, reject, r }) {
  const secs = Math.max(0, Math.round((r.deadline - Date.now()) / 1000));
  left.textContent = secs ? `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, '0')} left` : 'Expired';
  left.dataset.tone = secs <= 30 ? 'late' : 'warn';
  bar.style.transform = `scaleX(${Math.min(1, secs / 120)})`;
  if (secs <= 30) card.dataset.urgent = ''; else delete card.dataset.urgent;
  if (!secs) {
    accept.disabled = true;
    reject.disabled = true;
    if (!r.expiredSeen) {   // once per request, however often the card is re-rendered
      r.expiredSeen = true;
      setTimeout(load, 2000);
    }
  }
}

async function acceptRequest(r) {
  state.requests = state.requests.filter(x => x.id !== r.id);
  renderRequests();
  try {
    await post(`/orders/${r.id}/accept`);
    toast(`Accepted #${r.order_number}. The student got a payment link.`);
  } catch (err) {
    toastError(err, `Couldn't accept #${r.order_number}. Try again.`);
  }
  load();
}

function rejectRequest(r) {
  state.requests = state.requests.filter(x => x.id !== r.id);
  renderRequests();
  const send = keepalive => api(`/orders/${r.id}/reject`, { method: 'POST', body: {}, keepalive });
  const after = () => load();
  if (r.deadline - Date.now() < 8000) {   // too close to the timeout to hold it back for Undo
    send(false).then(() => toast(`Rejected #${r.order_number}`), err => toastError(err)).finally(after);
    return;
  }
  undoable(`reject:${r.id}`, `Rejected #${r.order_number}`, async keepalive => { await send(keepalive); after(); }, {
    onUndo: () => { state.requests = [...state.requests, r].sort((a, b) => a.deadline - b.deadline); renderRequests(); },
    onError: err => { toastError(err); after(); },
  });
}

export function onKey(e) {
  const first = state.requests.find(r => r.deadline > Date.now());
  if (!first) return;
  const key = e.key.toLowerCase();
  if (key === 'a') { e.preventDefault(); acceptRequest(first); }
  if (key === 'r') { e.preventDefault(); rejectRequest(first); }
}

// ── Board ──

function pickupAt(o) {
  const t = o.ready_by || o.pickup_time;
  return t ? toDate(t) : null;
}

function sortOrders(list) {
  return [...list].sort((a, b) => (pickupAt(a) || toDate(a.created_at)) - (pickupAt(b) || toDate(b.created_at)));
}

function renderBoard() {
  if (!parts.board) return;
  clocks = [];
  const seg = segmented(COLS.map(c => ({ value: c.key, label: c.label, count: state.loaded ? state.orders[c.key].length : '' })),
    state.tab, v => { state.tab = v; renderBoard(); }, 'Order status');
  const tools = h('div', { class: 'board-tools' }, seg);

  let body;
  if (state.error && !state.loaded) {
    body = errorState(state.error.message, load);
  } else {
    body = h('div', { class: 'cols' }, COLS.map(col => {
      const list = sortOrders(state.orders[col.key]).filter(o => !state.find || String(o.order_number).startsWith(state.find));
      const content = !state.loaded ? skeleton(2, 220)
        : list.length ? list.map(o => ticket(o, col))
          : emptyState(emptyText(col.key), null);
      return h('div', { class: 'col', dataset: { key: col.key, ...(col.key === state.tab ? { active: '' } : {}) }, 'aria-label': col.label },
        h('div', { class: 'col-head' }, h('span', { class: 'status', dataset: { s: col.key }, text: col.label }),
          h('span', { class: 'count-chip num', text: state.loaded ? state.orders[col.key].length : '' })),
        content);
    }));
  }
  clear(parts.board, tools, body);
}

function emptyText(key) {
  if (state.find) return `No order #${state.find} here`;
  return { new: 'No new orders', preparing: 'Nothing cooking', ready: 'Nothing waiting for pickup' }[key];
}

function itemList(items) {
  return h('ul', { class: 'ticket-items' }, items.map(i => h('li', {},
    h('span', { class: 'q', text: `${i.qty}×` }),
    h('span', {}, i.name, i.variant ? h('span', { class: 'v', text: ` · ${i.variant}` }) : null))));
}

/** The countdown pill: "in 18 min", "in 4 min" (amber), "3 min late" (red); Ready: "waiting 6 min" (green). */
function countdown(o, col) {
  const now = Date.now();
  if (col.key === 'ready') {
    const since = o.status_since ? toDate(o.status_since) : null;
    return since ? { text: `waiting ${Math.max(0, Math.floor((now - since) / 60000))} min`, tone: 'ok' } : null;
  }
  const at = pickupAt(o);
  if (!at) return null;
  const left = Math.ceil((at - now) / 60000);
  if (left < 0) return { text: `${-left} min late`, tone: 'late' };
  if (left === 0) return { text: 'due now', tone: 'warn' };
  return { text: `in ${left} min`, tone: left <= SOON_MIN ? 'warn' : 'neutral' };
}

/** Preparing: time since Start against the time Start left until ready-by, as 0..100. */
function cooking(o) {
  const at = pickupAt(o);
  const since = o.status_since ? toDate(o.status_since) : null;
  if (!at || !since) return null;
  const whole = at - since;
  if (whole <= 0) return 100;
  return Math.max(0, Math.min(100, Math.round(((Date.now() - since) / whole) * 100)));
}

function ticket(o, col) {
  const at = pickupAt(o);
  const total = o.order_items.reduce((sum, i) => sum + Number(i.price_at_order_time) * i.qty, 0);
  const time = at ? clockParts(at) : null;
  const button = h('button', { class: `btn btn-kitchen btn-${col.role}`, type: 'button', text: col.action, onclick: () => advance(o, col) });
  const pill = h('span', { class: 'cd-pill num' });
  const lateWord = h('span', { class: 'sr-only' });
  let cook = null;
  let fill = null;
  let pctText = null;
  if (col.key === 'preparing') {
    fill = h('span', { class: 'cook-fill' });
    pctText = h('span', { class: 'num' });
    cook = h('div', { class: 'cook', role: 'progressbar', 'aria-label': 'Cooking', 'aria-valuemin': '0', 'aria-valuemax': '100' },
      h('span', { class: 'cook-head' }, h('span', { text: 'Cooking' }), pctText),
      h('span', { class: 'cook-track', 'aria-hidden': 'true' }, fill));
  }

  const el = h('article', {
    class: 'ticket', 'aria-label': `Order ${o.order_number}`,
    dataset: { id: o.id, ...(state.entering === o.id ? { entering: '' } : {}), ...(state.arrived.has(o.id) ? { arrived: '' } : {}) },
  },
  h('div', { class: 'card-top' },
    h('span', { class: 'card-id ticket-no' }, `#${o.order_number ?? '—'}`, h('span', { class: 'pill pill-paid', text: 'PAID' }), lateWord),
    pill),
  h('div', { class: 'card-time ticket-time' },
    h('span', { text: at ? 'Ready by' : `Ordered ${clockTime(o.created_at)}` }),
    time ? h('strong', {}, time.main, h('small', { text: ` ${time.ampm}` })) : h('strong', { text: 'ASAP' })),
  itemList(o.order_items.map(i => ({ qty: i.qty, name: i.menu_item.name, variant: i.variant_name }))),
  cook,
  h('div', { class: 'ticket-foot' }, h('span', { class: 'ticket-total num', text: money(total) }), button));

  const update = () => {
    const cd = countdown(o, col);
    pill.hidden = !cd;
    if (cd) { pill.textContent = cd.text; pill.dataset.tone = cd.tone; }
    const late = cd?.tone === 'late';
    el.toggleAttribute('data-late', late);
    lateWord.textContent = late ? ', late' : '';
    if (cook) {
      const pct = cooking(o);
      cook.hidden = pct === null;
      if (pct !== null) {
        fill.style.width = `${pct}%`;
        pctText.textContent = `${pct}%`;
        cook.setAttribute('aria-valuenow', String(pct));
      }
    }
  };
  update();
  clocks.push(update);
  return el;
}

function advance(o, col) {
  const card = parts.board.querySelector(`[data-id="${CSS.escape(o.id)}"]`);
  const to = col.next || 'gone';
  const move = () => {
    state.moves.set(o.id, to);
    state.orders = applyMoves(state.orders);
    state.entering = col.next ? o.id : null;
    renderAll();
    state.entering = null;
  };
  if (card) { card.dataset.leaving = ''; setTimeout(move, 160); } else move();

  const undo = () => {
    state.moves.delete(o.id);
    const lists = { new: [], preparing: [], ready: [] };
    for (const c of COLS) lists[c.key] = state.orders[c.key].filter(x => x.id !== o.id);
    lists[col.key].push(o);
    state.orders = lists;
    renderAll();
  };
  undoable(`order:${o.id}`, col.done(o.order_number), async keepalive => {
    try {
      await api(`/orders/${o.id}/${col.path}`, { method: 'POST', body: {}, keepalive });
    } finally {
      state.moves.delete(o.id);
      load();
    }
  }, { onUndo: undo, onError: err => toastError(err, `Couldn't update #${o.order_number}. It's back where it was.`) });
}

// ── Slots: the next few as a strip, all of today's in a sheet ──

function toMin(t) {
  const [hh, mm] = t.split(':').map(Number);
  return hh * 60 + mm;
}

/** Fill colour: green under 50%, orange from 50%, red from 90% (spec "Next slots strip"). */
function fillTone(s) {
  if (s.stopped) return 'off';
  const share = s.limit > 0 ? s.booked / s.limit : 1;
  return share >= 0.9 ? 'late' : share >= 0.5 ? 'warn' : 'ok';
}

function renderSlots() {
  if (!parts.slots) return;
  if (!state.loaded) { clear(parts.slots, skeleton(1, 64)); return; }
  if (!state.slots.length) {
    clear(parts.slots, h('div', { class: 'slot-strip slot-strip-empty' },
      h('span', { class: 'strip-label', text: 'Next slots' }),
      h('span', { class: 'hint', text: state.hoursConfigured ? 'No slots today: the shop has no opening hours today.' : 'Set opening hours to get pickup slots.' })));
    return;
  }
  const nowMin = istMinutesNow();
  const next = state.slots.filter(s => toMin(s.ends_at) > nowMin).slice(0, NEXT_SLOTS);
  const chips = next.map(s => {
    const isNow = toMin(s.starts_at) <= nowMin;
    const pct = s.stopped ? 0 : Math.min(100, Math.round((s.booked / Math.max(s.limit, 1)) * 100));
    return h('button', {
      class: 'slot-chip', type: 'button', onclick: () => openSlot(s),
      'aria-label': `${hhmm12(s.starts_at)} slot${isNow ? ', now' : ''}, ${s.stopped ? 'stopped' : `${s.booked} of ${s.limit} booked`}. Open its prep list`,
      dataset: { tone: fillTone(s), ...(isNow ? { now: '' } : {}) },
    },
    h('span', { class: 'slot-chip-top' },
      h('span', { class: 'num', text: hhmm12(s.starts_at).replace(/ [AP]M$/, '') }),
      h('span', { class: 'num slot-chip-n', text: s.stopped ? 'Stopped' : `${s.booked}/${s.limit}` })),
    h('span', { class: 'slot-chip-bar', 'aria-hidden': 'true' }, h('span', { style: `width:${pct}%` })));
  });
  clear(parts.slots, h('div', { class: 'slot-strip', role: 'group', 'aria-label': 'Next pickup slots' },
    h('span', { class: 'strip-label', 'aria-hidden': 'true', text: 'Next slots' }),
    h('div', { class: 'slot-chips' }, chips.length ? chips : h('span', { class: 'hint', text: 'No more slots today' })),
    h('button', { class: 'link-btn strip-all', type: 'button', text: 'View all slots', onclick: openAllSlots })));
}

/** Every slot of today, earlier ones behind a toggle; a row opens that slot's prep list. */
function openAllSlots() {
  const body = h('div', { class: 'slots-sheet' });
  const view = sheet({ title: "Today's slots", body });
  const draw = () => {
    const nowMin = istMinutesNow();
    const past = state.slots.filter(s => toMin(s.ends_at) <= nowMin);
    const shown = state.showPast ? state.slots : state.slots.filter(s => toMin(s.ends_at) > nowMin);
    const booked = state.slots.reduce((n, s) => n + s.booked, 0);
    const rows = shown.map(s => {
      const limit = Math.max(s.limit, 1);
      const paid = Math.min(100, (s.accepted_paid / limit) * 100);
      const unpaid = Math.min(100 - paid, ((s.booked - s.accepted_paid) / limit) * 100);
      const isPast = toMin(s.ends_at) <= nowMin;
      const isNow = !isPast && toMin(s.starts_at) <= nowMin;
      const count = s.stopped ? 'Stopped' : s.over_limit_by ? `${s.booked}/${s.limit} +${s.over_limit_by}` : `${s.booked}/${s.limit}`;
      return h('button', {
        class: 'slot', type: 'button', onclick: () => { view.close(); openSlot(s); },
        'aria-label': `${hhmm12(s.starts_at)} slot, ${s.stopped ? 'stopped' : `${s.booked} of ${s.limit} booked`}`,
        dataset: { fill: s.booked >= s.limit ? 'full' : 'open', tone: fillTone(s), ...(isPast ? { past: '' } : {}), ...(isNow ? { now: '' } : {}), ...(s.stopped ? { stopped: '' } : {}) },
      },
      h('span', { class: 'slot-time', text: hhmm12(s.starts_at) }),
      h('span', { class: 'slot-bar', 'aria-hidden': 'true' }, h('span', { style: `width:${paid}%` }), h('span', { style: `width:${Math.max(0, unpaid)}%` })),
      h('span', { class: 'slot-count', text: count }));
    });
    const more = past.length ? h('div', { class: 'slots-more' }, h('button', {
      class: 'link-btn', type: 'button', text: state.showPast ? 'Hide earlier slots' : `Show ${plural(past.length, 'earlier slot')}`,
      onclick: () => { state.showPast = !state.showPast; draw(); },
    })) : null;
    clear(body,
      h('p', { class: 'hint num', text: `${plural(booked, 'order')} booked today. Tap a slot for its prep list.` }),
      h('div', { class: 'slots' }, rows.length ? rows : h('p', { class: 'slot', text: 'No more slots today' }), more));
  };
  draw();
}

async function openSlot(s) {
  const body = h('div', { style: 'display:grid;gap:24px' }, skeleton(3, 40));
  const title = `${hhmm12(s.starts_at)} – ${hhmm12(s.ends_at)}`;
  const view = sheet({ title, body });
  let prep;
  try {
    prep = (await api('/shop/slots/prep-list')).find(p => p.starts_at === s.starts_at);
  } catch (err) {
    clear(body, errorState(err.message, () => { view.close(); openSlot(s); }));
    return;
  }
  const items = prep?.items || [];
  const ordersIn = prep?.orders || [];
  const statusWord = { confirmed: 'New', preparing: 'Preparing', ready: 'Ready' };
  const statusKey = { confirmed: 'new', preparing: 'preparing', ready: 'ready' };
  let limit = s.limit;
  const value = h('span', { class: 'ctl-value num', style: 'text-align:center', text: s.stopped ? 'Stopped' : limit, 'aria-live': 'polite' });
  const setLimit = async (maxOrders, button) => {
    await busy(button, async () => {
      try {
        const updated = await put(`/shop/slots/${s.starts_at.replace(':', '')}/limit`, { max_orders: maxOrders });
        Object.assign(s, updated);
        limit = updated.limit;
        value.textContent = updated.stopped ? 'Stopped' : updated.limit;
        toast(updated.stopped ? `Stopped online orders for ${hhmm12(s.starts_at)}` : `${hhmm12(s.starts_at)} takes ${plural(updated.limit, 'order')}`);
        load();
      } catch (err) { toastError(err); }
    });
  };
  const minus = h('button', { class: 'chip', type: 'button', 'aria-label': 'One fewer order', onclick: () => setLimit(Math.max(0, limit - 1), minus) }, icon('minus', 'ico-sm'));
  const plus = h('button', { class: 'chip', type: 'button', 'aria-label': 'One more order', onclick: () => setLimit(s.stopped ? 1 : limit + 1, plus) }, icon('plus', 'ico-sm'));
  const stop = h('button', { class: 'btn btn-danger btn-sm', type: 'button', text: 'Stop online orders', onclick: () => setLimit(0, stop) });
  const reset = h('button', { class: 'btn btn-ghost btn-sm', type: 'button', text: 'Use shop rules', onclick: () => setLimit(null, reset) });

  clear(body,
    h('section', {},
      h('div', { class: 'section-head' }, h('h3', { text: 'To cook' }), h('span', { class: 'meta num', text: plural(ordersIn.length, 'paid order') })),
      items.length
        ? h('ul', { class: 'prep-items' }, items.map(i => h('li', {}, h('span', {}, i.name, i.variant ? h('span', { class: 'hint', text: ` · ${i.variant}` }) : null), h('span', { class: 'q', text: `× ${i.qty}` }))))
        : emptyState('Nothing to cook yet', 'Paid orders for this slot show here.')),
    ordersIn.length ? h('section', {},
      h('div', { class: 'section-head' }, h('h3', { text: 'Orders' })),
      h('ul', { class: 'prep-orders' }, ordersIn.map(o => h('li', {}, h('span', { class: 'num', text: `#${o.order_number}` }),
        h('span', { class: 'status', dataset: { s: statusKey[o.status] }, text: statusWord[o.status] }))))) : null,
    h('section', { class: 'panel' },
      h('div', { class: 'panel-row panel-row-inline' },
        h('div', { class: 'txt' }, h('strong', { text: 'Orders allowed' }), h('span', { class: 'num', text: `${s.booked} booked now` })),
        h('div', { class: 'stepper' }, minus, value, plus)),
      h('div', { class: 'panel-row panel-row-inline' }, stop, s.limit_override !== null && s.limit_override !== undefined ? reset : null)));
}

// ── Pickup scanner ──

let stream = null;

export function openScan({ manual = false } = {}) {
  const canScan = 'BarcodeDetector' in window && !!navigator.mediaDevices?.getUserMedia;
  const result = h('div', { 'aria-live': 'polite' });
  const code = field('Order number', { inputmode: 'numeric', placeholder: 'e.g. 142', autocomplete: 'off' });
  const find = h('button', { class: 'btn btn-secondary', type: 'submit', text: 'Find' });
  const form = h('form', { class: 'row', style: 'align-items:end', onsubmit: e => { e.preventDefault(); byNumber(code.input.value, result); } },
    h('div', { class: 'grow' }, code.el), find);
  const camera = h('div');
  const body = h('div', { style: 'display:grid;gap:24px' }, camera, result,
    h('section', { style: 'display:grid;gap:8px' },
      h('h3', { style: 'font:var(--t-head)', text: canScan ? 'No QR code?' : 'Type the order number' }),
      !canScan ? h('p', { class: 'hint', text: "This browser can't read QR codes. Ask the student for their order number." }) : null,
      form));
  sheet({ title: 'Scan pickup', body, onClose: stopCamera, initialFocus: manual || !canScan ? code.input : undefined });
  if (canScan && !manual) startCamera(camera, result);
  else if (canScan) camera.append(h('button', { class: 'btn btn-secondary btn-block', type: 'button', onclick: () => startCamera(camera, result) }, icon('camera'), 'Use camera'));
}

async function startCamera(box, result) {
  clear(box, skeleton(1, 280));
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' }, audio: false });
  } catch {
    clear(box, h('div', { class: 'banner' }, icon('camera'), h('p', { class: 'grow', text: 'Camera is blocked. Allow it in the browser, or type the order number below.' })));
    return;
  }
  const video = h('video', { class: 'scan-video', playsinline: true, muted: true, autoplay: true });
  video.setAttribute('playsinline', '');
  video.srcObject = stream;
  clear(box, h('div', { class: 'scan-frame' }, video), h('p', { class: 'hint', style: 'margin-top:8px', text: "Point the camera at the student's QR code." }));
  await video.play().catch(() => {});
  const detector = new window.BarcodeDetector({ formats: ['qr_code'] });
  let handled = false;
  const loop = async () => {
    if (!stream || handled) return;
    try {
      const codes = await detector.detect(video);
      if (codes.length) { handled = true; await verifyQr(codes[0].rawValue, result, () => { handled = false; requestAnimationFrame(loop); }); return; }
    } catch { /* frame not ready */ }
    setTimeout(loop, 250);
  };
  loop();
}

function stopCamera() {
  stream?.getTracks().forEach(t => t.stop());
  stream = null;
}

function plainPickupError(err) {
  const m = err.message || '';
  if (/already been picked up/i.test(m)) return 'Already picked up.';
  if (/invalid pickup token/i.test(m)) return "This QR code doesn't match the order.";
  if (/currently/i.test(m)) return "This order isn't ready yet.";
  if (err.status === 403 || err.status === 404) return 'This QR code is not for an order of your shop.';
  return m;
}

async function verifyQr(raw, result, again) {
  let payload;
  try { payload = JSON.parse(raw); } catch { payload = null; }
  if (!payload?.order_id || !payload?.token) {
    showResult(result, false, 'Not a Tap N Tray pickup code.', again);
    return;
  }
  try {
    const res = await post('/orders/verify-pickup', { order_id: payload.order_id, token: payload.token });
    navigator.vibrate?.(60);
    showResult(result, true, `#${res.order.order_number} picked up`, again, plural(res.order.items_count, 'item'));
    load();
  } catch (err) {
    showResult(result, false, plainPickupError(err), again);
  }
}

function showResult(box, ok, title, again, sub) {
  clear(box, h('div', { class: `result${ok ? '' : ' result-error'}`, role: ok ? 'status' : 'alert' },
    h('strong', { text: title }), sub ? h('span', { text: sub }) : null,
    h('button', { class: 'btn btn-secondary', type: 'button', text: 'Scan next', onclick: () => { clear(box); again(); } })));
}

function byNumber(value, box) {
  const n = value.trim().replace(/^#/, '');
  if (!n) return;
  const match = list => list.find(o => String(o.order_number) === n);
  const ready = match(state.orders.ready);
  if (!ready) {
    const other = match(state.orders.new) || match(state.orders.preparing);
    clear(box, h('div', { class: 'result result-error', role: 'alert' },
      h('strong', { text: other ? `#${n} isn't ready yet` : `No ready order #${n}` }),
      h('span', { text: other ? 'Mark it Ready first.' : 'Check the number with the student.' })));
    return;
  }
  const total = ready.order_items.reduce((s, i) => s + Number(i.price_at_order_time) * i.qty, 0);
  const pick = h('button', { class: 'btn btn-kitchen btn-outline', type: 'button', text: 'Picked up' });
  pick.addEventListener('click', () => busy(pick, async () => {
    try {
      await post(`/orders/${ready.id}/mark-picked-up`);
      clear(box, h('div', { class: 'result', role: 'status' }, h('strong', { text: `#${n} picked up` })));
      load();
    } catch (err) { toastError(err); }
  }));
  clear(box, h('div', { class: 'ticket' },
    h('div', { class: 'card-top' }, h('span', { class: 'card-id ticket-no', text: `#${n}` }), h('span', { class: 'status', dataset: { s: 'ready' }, text: 'Ready' })),
    itemList(ready.order_items.map(i => ({ qty: i.qty, name: i.menu_item.name, variant: i.variant_name }))),
    h('div', { class: 'ticket-foot' }, h('span', { class: 'ticket-total num', text: money(total) }), pick)));
}
