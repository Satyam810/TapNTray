// Orders: shop controls, requests with a countdown, the New → Preparing → Ready board, today's
// slots and the pickup scanner.
import { api, post, put } from './api.js';
import {
  busy, clear, clockParts, clockTime, emptyState, errorState, field, h, hhmm12, icon, isDesktop, istMinutesNow, money,
  plural, segmented, sheet, skeleton, toDate, toast, toastError, undoable,
} from './ui.js';
import { chime } from './app.js';

const COLS = [
  { key: 'new', status: 'confirmed', label: 'New', action: 'Start', path: 'start-preparing', next: 'preparing', done: n => `Started #${n}` },
  { key: 'preparing', status: 'preparing', label: 'Preparing', action: 'Ready', path: 'mark-ready', next: 'ready', done: n => `#${n} marked ready` },
  { key: 'ready', status: 'ready', label: 'Ready', action: 'Picked up', path: 'mark-picked-up', next: null, done: n => `#${n} picked up` },
];
const COL_OF_STATUS = Object.fromEntries(COLS.map(c => [c.status, c]));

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
  seen: null,          // ids already announced, so the chime only plays for new ones
  moves: new Map(),    // order id -> status it is moving to while Undo is open ('gone' = left the board)
  entering: null,
};

let root;
const parts = {};
let ticker = null;

export function mount(el) {
  root = el;
  parts.hours = h('div');
  parts.controls = h('div', { class: 'controls', role: 'group', 'aria-label': 'Shop controls' }, skeleton(4, 64));
  parts.controls.classList.add('controls');
  parts.requests = h('div');
  parts.board = h('div', { class: 'board' });
  parts.slots = h('div');
  parts.findInput = h('input', {
    class: 'input', type: 'search', placeholder: 'Find order #', inputmode: 'numeric', 'aria-label': 'Find order by number',
    oninput: () => { state.find = parts.findInput.value.trim().replace(/^#/, ''); renderBoard(); },
  });
  document.getElementById('top-find').append(parts.findInput);   // desktop page header, next to Scan pickup
  const actionbar = h('div', { class: 'actionbar' },
    h('button', { class: 'btn btn-primary', type: 'button', onclick: openScan }, icon('scan'), 'Scan pickup'),
    h('button', { class: 'btn btn-secondary', type: 'button', 'aria-label': 'Type order number', onclick: () => openScan({ manual: true }) }, icon('hash')));
  clear(root, parts.hours, parts.controls, parts.requests, parts.board, parts.slots, actionbar);
  renderBoard();
  load();
  ticker = setInterval(tick, 1000);
  setInterval(() => { if (!root.hidden && !document.getElementById('app').hidden) { renderBoard(); renderSlots(); } }, 30000);   // Late and "now" move on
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
  if (state.seen && ids.some(id => !state.seen.has(id))) chime();
  state.seen = new Set([...(state.seen || []), ...ids]);
}

function renderAll() {
  renderHours();
  renderControls();
  renderRequests();
  renderBoard();
  renderSlots();
  const waiting = state.requests.length + state.orders.new.length;
  const badge = document.getElementById('orders-count');
  badge.hidden = !waiting;
  badge.textContent = waiting;
}

function renderHours() {
  clear(parts.hours, state.loaded && !state.hoursConfigured
    ? h('div', { class: 'banner banner-warn', role: 'status' }, icon('clock'),
      h('p', { class: 'grow', text: 'Your shop is closed online until you set opening hours.' }),
      h('button', { class: 'btn btn-secondary btn-sm', type: 'button', text: 'Set hours', onclick: () => { location.hash = 'settings'; } }))
    : null);
}

// ── Controls ──

function renderControls() {
  const c = state.controls;
  if (!c) {
    if (state.error) clear(parts.controls, ...skeleton(4, 64));
    return;
  }
  const online = h('button', {
    class: 'ctl ctl-toggle', type: 'button', 'aria-pressed': String(c.online_open), dataset: { tone: c.online_open ? 'on' : 'off' },
    onclick: () => control('/shop/controls/online', { open: !c.online_open }, { online_open: !c.online_open }),
  },
  h('span', { class: 'ctl-label', text: 'Online orders' }),
  h('span', { class: 'ctl-value', text: c.online_open ? 'Open' : 'Closed' }),
  h('span', { class: 'hint num', text: c.online_open ? (c.next_asap ? `Earliest ${hhmm12(c.next_asap)}` : 'No slots left today') : 'Students can\'t order' }));

  const auto = h('button', {
    class: 'ctl ctl-toggle', type: 'button', 'aria-pressed': String(c.auto_accept), dataset: { tone: c.auto_accept ? 'on' : 'warn' },
    onclick: () => control('/shop/controls/auto-accept', { enabled: !c.auto_accept }, { auto_accept: !c.auto_accept }),
  },
  h('span', { class: 'ctl-label', text: 'Auto-accept' }),
  h('span', { class: 'ctl-value', text: c.auto_accept ? 'On' : 'Paused' }),
  h('span', { class: 'hint', text: c.auto_accept ? 'Accepted for you' : 'You answer each' }));

  const extra = c.busy_extra_minutes || 0;
  const busyCell = h('div', { class: 'ctl' },
    h('div', { class: 'ctl-label-row' },
      h('span', { class: 'ctl-label', id: 'ctl-busy', text: 'Extra prep (min)' }),
      extra ? h('button', {
        class: 'link-btn ctl-link', type: 'button', text: 'Clear', 'aria-label': 'Clear extra prep time',
        onclick: () => control('/shop/controls/busy', { reset: true }, { busy_extra_minutes: 0 }),
      }) : null),
    h('div', { class: 'ctl-row', role: 'group', 'aria-labelledby': 'ctl-busy' },
      h('span', { class: 'ctl-value', 'aria-label': `${extra} extra minutes` }, `+${extra}`),
      [5, 10].map(n => h('button', {
        class: 'chip', type: 'button', 'aria-label': `Add ${n} minutes`, text: `+${n}`,
        onclick: () => control('/shop/controls/busy', { add: n }, { busy_extra_minutes: extra + n }),
      }))));

  const limit = c.max_orders_per_slot;
  const step = delta => control('/shop/controls/limit', { delta }, { max_orders_per_slot: Math.max(0, (limit ?? 0) + delta) });
  const limitCell = h('div', { class: 'ctl' },
    h('span', { class: 'ctl-label', id: 'ctl-limit', text: 'Orders per slot' }),
    h('div', { class: 'ctl-row stepper', role: 'group', 'aria-labelledby': 'ctl-limit' },
      h('button', { class: 'chip', type: 'button', 'aria-label': 'One fewer order per slot', disabled: limit === 0, onclick: () => step(-1) }, icon('minus', 'ico-sm')),
      h('span', { class: 'ctl-value', style: 'text-align:center', text: limit ?? 'No limit', 'aria-live': 'polite' }),
      h('button', { class: 'chip', type: 'button', 'aria-label': 'One more order per slot', onclick: () => step(1) }, icon('plus', 'ico-sm'))));

  clear(parts.controls, online, auto, busyCell, limitCell);
}

/** One tap: show the change now, send it, roll back if the server says no. */
async function control(path, body, optimistic) {
  const before = state.controls;
  state.controls = { ...before, ...optimistic };
  renderControls();
  try {
    state.controls = await post(path, body);
  } catch (err) {
    state.controls = before;
    toastError(err);
  }
  renderControls();
}

// ── Requests ──

const reqEls = new Map();

function renderRequests() {
  reqEls.clear();
  if (!state.requests.length) { clear(parts.requests); return; }
  const cards = state.requests.map(requestCard);
  clear(parts.requests,
    h('div', { class: 'section-head' },
      h('h3', { text: plural(state.requests.length, 'request') }),
      h('span', { class: 'meta', text: 'Answer within 2 minutes' })),
    h('div', { class: 'reqs' }, cards));
}

function requestCard(r) {
  const left = h('span', { class: 'req-left num', 'aria-label': 'Time left' });
  const bar = h('span');
  const accept = h('button', { class: 'btn btn-primary', type: 'button', onclick: () => acceptRequest(r) }, icon('check'), 'Accept');
  const reject = h('button', { class: 'btn btn-secondary', type: 'button', text: 'Reject', onclick: () => rejectRequest(r) });
  const slot = r.slot_start ? `Pickup ${hhmm12(r.slot_start)}` : 'Pickup ASAP';
  const fill = r.slot_limit !== null && r.slot_booked !== null ? `${r.slot_booked}/${r.slot_limit} booked` : null;
  const card = h('article', { class: 'req', 'aria-label': `Request ${r.order_number}` },
    h('div', { class: 'req-timer', 'aria-hidden': 'true' }, bar),
    h('div', { class: 'req-head' }, h('span', { class: 'req-no', text: `#${r.order_number}` }), left),
    h('div', { class: 'req-meta' }, h('span', { class: 'num', text: slot }), fill ? h('span', { class: 'num', text: fill }) : null,
      h('span', { class: 'num', text: money(r.item_total) })),
    r.over_limit_if_accepted ? h('p', { class: 'badge badge-warn', text: `Goes ${r.over_limit_if_accepted} over the slot limit` }) : null,
    itemList(r.items.map(i => ({ qty: i.qty, name: i.name, variant: i.variant }))),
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
  left.textContent = secs ? `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, '0')}` : 'Expired';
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

function isLate(o) {
  const at = pickupAt(o);
  return !!at && o.status !== 'ready' && at.getTime() < Date.now();
}

function renderBoard() {
  if (!parts.board) return;
  const seg = segmented(COLS.map(c => ({ value: c.key, label: c.label, count: state.loaded ? state.orders[c.key].length : '' })),
    state.tab, v => { state.tab = v; renderBoard(); }, 'Order status');
  const tools = h('div', { class: 'board-tools' }, h('h3', { class: 'board-title', text: 'Paid orders' }), seg);

  let body;
  if (state.error && !state.loaded) {
    body = errorState(state.error.message, load);
  } else {
    body = h('div', { class: 'cols' }, COLS.map(col => {
      const list = sortOrders(state.orders[col.key]).filter(o => !state.find || String(o.order_number).startsWith(state.find));
      const content = !state.loaded ? skeleton(2, 168)
        : list.length ? list.map(o => ticket(o, col))
          : emptyState(emptyText(col.key), null);
      return h('div', { class: 'col', dataset: col.key === state.tab ? { active: '' } : {}, 'aria-label': col.label },
        h('div', { class: 'col-head' }, h('span', { class: `status`, dataset: { s: col.key }, text: col.label }),
          h('span', { class: 'n', text: state.loaded ? state.orders[col.key].length : '' })),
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
    h('span', { class: 'q', text: `${i.qty} ×` }),
    h('span', {}, i.name, i.variant ? h('span', { class: 'v', text: ` · ${i.variant}` }) : null))));
}

function ticket(o, col) {
  const at = pickupAt(o);
  const late = isLate(o);
  const total = o.order_items.reduce((sum, i) => sum + Number(i.price_at_order_time) * i.qty, 0);
  const time = at ? clockParts(at) : null;
  const button = h('button', { class: 'btn btn-primary', type: 'button', text: col.action, onclick: () => advance(o, col) });
  const el = h('article', {
    class: 'ticket', 'aria-label': `Order ${o.order_number}`,
    dataset: { id: o.id, ...(late ? { late: '' } : {}), ...(state.entering === o.id ? { entering: '' } : {}) },
  },
  h('div', { class: 'ticket-top' },
    h('div', { class: 'ticket-id' },
      h('span', { class: 'ticket-no', text: `#${o.order_number ?? '—'}` }),
      h('span', { class: 'status', dataset: { s: col.key }, text: col.label }),
      late ? h('span', { class: 'status', dataset: { s: 'late' }, text: 'Late' }) : null),
    h('div', { class: 'ticket-time' },
      time ? h('strong', {}, h('span', { class: 'sr-only', text: 'Pickup ' }), time.main, h('small', { text: time.ampm })) : h('strong', { text: 'ASAP' }),
      at ? null : h('span', { text: `Ordered ${clockTime(o.created_at)}` }))),
  itemList(o.order_items.map(i => ({ qty: i.qty, name: i.menu_item.name, variant: i.variant_name }))),
  h('div', { class: 'ticket-foot' }, h('span', { class: 'ticket-total', text: money(total) }), button));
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

// ── Slots ──

function renderSlots() {
  if (!parts.slots) return;
  if (!state.loaded) { clear(parts.slots, skeleton(1, 160)); return; }
  if (!state.slots.length) {
    clear(parts.slots, h('div', { class: 'section-head' }, h('h3', { text: "Today's slots" })),
      emptyState('No slots today', state.hoursConfigured ? 'The shop has no opening hours today.' : 'Set opening hours to get pickup slots.'));
    return;
  }
  const nowMin = istMinutesNow();
  const mins = t => { const [hh, mm] = t.split(':').map(Number); return hh * 60 + mm; };
  const past = state.slots.filter(s => mins(s.ends_at) <= nowMin);
  const shown = state.showPast ? state.slots : state.slots.filter(s => mins(s.ends_at) > nowMin);
  const booked = state.slots.reduce((n, s) => n + s.booked, 0);

  const rows = shown.map(s => {
    const limit = Math.max(s.limit, 1);
    const paid = Math.min(100, (s.accepted_paid / limit) * 100);
    const unpaid = Math.min(100 - paid, ((s.booked - s.accepted_paid) / limit) * 100);
    const isPast = mins(s.ends_at) <= nowMin;
    const isNow = !isPast && mins(s.starts_at) <= nowMin;
    const count = s.stopped ? 'Stopped' : s.over_limit_by ? `${s.booked}/${s.limit} +${s.over_limit_by}` : `${s.booked}/${s.limit}`;
    return h('button', {
      class: 'slot', type: 'button', onclick: () => openSlot(s),
      'aria-label': `${hhmm12(s.starts_at)} slot, ${s.stopped ? 'stopped' : `${s.booked} of ${s.limit} booked`}`,
      dataset: { fill: s.booked >= s.limit ? 'full' : 'open', ...(isPast ? { past: '' } : {}), ...(isNow ? { now: '' } : {}), ...(s.stopped ? { stopped: '' } : {}) },
    },
    h('span', { class: 'slot-time', text: hhmm12(s.starts_at).replace(' ', ' ') }),
    h('span', { class: 'slot-bar', 'aria-hidden': 'true' }, h('span', { style: `width:${paid}%` }), h('span', { style: `width:${Math.max(0, unpaid)}%` })),
    h('span', { class: 'slot-count', text: count }));
  });
  const more = past.length ? h('div', { class: 'slots-more' }, h('button', {
    class: 'link-btn', type: 'button', text: state.showPast ? 'Hide earlier slots' : `Show ${plural(past.length, 'earlier slot')}`,
    onclick: () => { state.showPast = !state.showPast; renderSlots(); },
  })) : null;
  clear(parts.slots,
    h('div', { class: 'section-head' }, h('h3', { text: "Today's slots" }), h('span', { class: 'meta num', text: `${plural(booked, 'order')} booked. Tap a slot for its prep list.` })),
    h('div', { class: 'slots' }, rows.length ? rows : h('p', { class: 'slot', text: 'No more slots today' }), more));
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
  const pick = h('button', { class: 'btn btn-primary', type: 'button', text: 'Picked up' });
  pick.addEventListener('click', () => busy(pick, async () => {
    try {
      await post(`/orders/${ready.id}/mark-picked-up`);
      clear(box, h('div', { class: 'result', role: 'status' }, h('strong', { text: `#${n} picked up` })));
      load();
    } catch (err) { toastError(err); }
  }));
  clear(box, h('div', { class: 'ticket' },
    h('div', { class: 'ticket-top' }, h('span', { class: 'ticket-no', text: `#${n}` }), h('span', { class: 'status', dataset: { s: 'ready' }, text: 'Ready' })),
    itemList(ready.order_items.map(i => ({ qty: i.qty, name: i.menu_item.name, variant: i.variant_name }))),
    h('div', { class: 'ticket-foot' }, h('span', { class: 'ticket-total', text: money(total) }), pick)));
}
