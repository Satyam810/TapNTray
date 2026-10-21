// Overview (dashboards v6): greeting, a global search over orders, shops and phones (⌘K / Ctrl+K),
// the campus status with Pause / Resume, four KPI cards with a 7-day sparkline and a comparison with
// the same time last week, the last 7 days of paid orders, "Needs attention" grouped by kind (failed
// refunds first, then needs.js), and the live orders of today.
// Data: GET /admin/overview (needs, pause) and GET /admin/overview/stats (figures). Every figure is
// real; one the server can't give (null) is left out, never guessed.
import { api, post, put } from './api.js';
import { h, icon, clear, money, plural, errorState, skeleton, sheet, busy, toast, toastError, toDate } from '/dashboard/ui.js';
import { arr, int, todayIST, ymdLabel, dateTime } from './util.js';
import { platform, setPaused, getShops } from './store.js';
import { needs, VISIBLE } from './needs.js';
import { admin } from './app.js';

let hostEl = null;
let refundsOpen = false;
let searchKeys = null;

const TZ = 'Asia/Kolkata';
const hourIST = () => Number(new Intl.DateTimeFormat('en-GB', { timeZone: TZ, hour: '2-digit', hourCycle: 'h23' }).format(new Date()));
const weekday = ymd => new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', weekday: 'short' }).format(new Date(`${ymd}T00:00:00Z`));
const clockOf = iso => (iso ? new Intl.DateTimeFormat('en-GB', { timeZone: TZ, hour: 'numeric', minute: '2-digit', hour12: true }).format(toDate(iso)).toUpperCase() : null);

export async function render(host) {
  hostEl = host;
  const head = header();
  clear(host, head.el, h('div', { class: 'kpis' }, skeleton(4, 132)), h('div', { class: 'ov-grid' }, skeleton(2, 300)));
  let o;
  let stats;
  try {
    [o, stats] = await Promise.all([api('/overview'), api('/overview/stats').catch(() => null)]);
  } catch (err) {
    if (host.isConnected) clear(host, head.el, errorState(err.message || "Couldn't load the overview.", () => render(host)));
    return;
  }
  if (!host.isConnected) return;
  o = o || {};
  if (typeof o.ordering_paused === 'boolean') setPaused(o.ordering_paused);
  head.campus();

  clear(host,
    head.el,
    o.ordering_paused ? h('div', { class: 'banner banner-warn', role: 'status' }, icon('pause'),
      h('p', { class: 'grow', text: "Ordering is paused for the whole campus. Students can't place new orders." })) : null,
    stats ? kpis(stats) : kpisFallback(o),
    h('div', { class: 'ov-grid' },
      stats ? weekChart(stats) : null,
      h('section', { class: 'card ov-card', 'aria-labelledby': 'needs-head' },
        h('div', { class: 'card-head' }, h('h3', { id: 'needs-head', text: 'Needs attention' }), h('span', { class: 'card-meta', id: 'needs-count' })),
        needsList(o))),
    stats ? liveOrders(stats) : null);
}

// ── Header: greeting, search, campus status ──

function header() {
  const hour = hourIST();
  const part = hour < 12 ? 'morning' : hour < 17 ? 'afternoon' : 'evening';
  const name = () => admin.name && admin.name.charAt(0).toUpperCase() + admin.name.slice(1);
  const greet = () => (admin.name ? `Good ${part}, ${name()}` : `Good ${part}`);
  const title = h('h2', { id: 'view-title', text: greet() });
  admin.ready?.then(() => { title.textContent = greet(); });
  const date = h('span', { class: 'adm-sub', text: ymdLabel(todayIST()) });
  const pill = h('span', { class: 'campus-pill', role: 'status' });
  const pauseBtn = h('button', { type: 'button', class: 'btn btn-secondary', onclick: confirmPause });
  const el = h('div', { class: 'adm-head ov-head' },
    h('div', { class: 'adm-title' }, title, date),
    h('div', { class: 'adm-head-actions' }, globalSearch(), pill, pauseBtn));
  const campus = () => {
    const paused = !!platform.paused;
    pill.dataset.state = paused ? 'paused' : 'open';
    pill.textContent = paused ? 'Ordering paused' : 'Campus open';
    pauseBtn.replaceChildren(icon(paused ? 'play' : 'pause', 'ico-sm'), h('span', { text: paused ? 'Resume campus' : 'Pause campus' }));
    pauseBtn.className = paused ? 'btn btn-primary' : 'btn btn-secondary';
  };
  campus();
  return { el, campus };
}

/** The same pause / resume as Settings (PUT /admin/platform/ordering), asked once more in a sheet. */
function confirmPause() {
  const paused = !!platform.paused;
  const yes = h('button', { type: 'button', class: paused ? 'btn btn-primary' : 'btn btn-danger', text: paused ? 'Yes, resume ordering' : 'Yes, pause ordering' });
  const back = h('button', { type: 'button', class: 'btn btn-secondary', text: 'Back' });
  const s = sheet({
    title: paused ? 'Resume ordering?' : 'Pause ordering?',
    body: h('p', { text: paused
      ? 'Students can place orders again straight away.'
      : 'The bot and the booking page refuse new orders for every shop until you resume. Orders already placed carry on.' }),
    footer: [back, yes],
    initialFocus: back,
  });
  back.addEventListener('click', s.close);
  yes.addEventListener('click', () => busy(yes, async () => {
    try {
      const data = await put('/platform/ordering', { paused: !paused });
      setPaused(typeof data?.paused === 'boolean' ? data.paused : !paused);
      toast(platform.paused ? 'Ordering paused' : 'Ordering resumed');
      s.close();
      if (hostEl?.isConnected) render(hostEl);
    } catch (err) { toastError(err); }
  }));
}

// ── Global search: order number (today), phone (6+ digits), shop or area name ──

function globalSearch() {
  const id = 'gsearch';
  const input = h('input', {
    id, class: 'input', type: 'search', placeholder: 'Search orders, shops, phone', autocomplete: 'off', spellcheck: 'false',
    role: 'combobox', 'aria-expanded': 'false', 'aria-controls': 'gsearch-results', 'aria-autocomplete': 'list',
  });
  const results = h('div', { class: 'gs-results', id: 'gsearch-results', role: 'listbox', 'aria-label': 'Search results', hidden: true });
  const key = h('kbd', { class: 'find-key', 'aria-hidden': 'true', text: navigator.platform?.startsWith('Mac') ? '⌘K' : 'Ctrl K' });
  let timer = null;
  let seq = 0;
  const show = list => {
    results.hidden = !list;
    input.setAttribute('aria-expanded', String(!!list));
    if (list) clear(results, list);
  };
  const run = async q => {
    const mine = ++seq;
    const digits = q.replace(/\D/g, '');
    const words = q.trim().toLowerCase();
    const found = [];
    try {
      const shops = words.length >= 2 && !/^\d+$/.test(words) ? await getShops() : [];
      for (const s of shops.filter(s => [s.name, s.area_name, s.sub_area_name].some(v => String(v || '').toLowerCase().includes(words))).slice(0, 5)) {
        found.push(h('a', { class: 'gs-row', role: 'option', href: `#/shops?open=${encodeURIComponent(s.id)}` },
          icon('store', 'ico-sm'), h('span', { class: 'grow' }, h('strong', { text: s.name }),
            h('span', { class: 'muted', text: [s.sub_area_name, s.area_name].filter(Boolean).join(' · ') || 'Shop' }))));
      }
      if (digits && (digits.length <= 5 || digits.length >= 6)) {
        const orders = arr(await api(`/orders?q=${encodeURIComponent(digits)}`)).slice(0, 6);
        for (const o of orders) {
          found.push(h('a', { class: 'gs-row', role: 'option', href: `#/orders?id=${encodeURIComponent(o.id)}` },
            icon('orders', 'ico-sm'), h('span', { class: 'grow' }, h('strong', { text: `Order #${o.order_number ?? '—'} · ${o.shop_name || ''}` }),
              h('span', { class: 'muted', text: [dateTime(o.created_at), o.phone_masked, money(o.total_amount)].filter(Boolean).join(' · ') }))));
        }
      }
    } catch (err) {
      if (mine === seq) show([h('p', { class: 'gs-empty', text: err.message || "Couldn't search. Try again." })]);
      return;
    }
    if (mine !== seq) return;
    show(found.length ? found : [h('p', { class: 'gs-empty', text: digits.length && digits.length < 6 ? `No order #${digits} today` : 'Nothing matches' })]);
  };
  input.addEventListener('input', () => {
    clearTimeout(timer);
    const q = input.value.trim();
    if (!q) { seq++; show(null); return; }
    timer = setTimeout(() => run(q), 250);
  });
  input.addEventListener('keydown', e => {
    if (e.key === 'Escape') { input.value = ''; seq++; show(null); }
    if (e.key === 'ArrowDown') { e.preventDefault(); results.querySelector('a')?.focus(); }
  });
  results.addEventListener('keydown', e => {
    const links = [...results.querySelectorAll('a')];
    const at = links.indexOf(document.activeElement);
    if (e.key === 'ArrowDown') { e.preventDefault(); links[Math.min(at + 1, links.length - 1)]?.focus(); }
    if (e.key === 'ArrowUp') { e.preventDefault(); (at <= 0 ? input : links[at - 1]).focus(); }
    if (e.key === 'Escape') { show(null); input.focus(); }
  });
  const wrap = h('div', { class: 'gsearch' },
    h('label', { class: 'input-icon' }, h('span', { class: 'sr-only', text: 'Search orders, shops or a phone number' }), icon('search'), input, key),
    results);
  wrap.addEventListener('focusout', () => setTimeout(() => { if (!wrap.contains(document.activeElement)) show(null); }, 0));
  // ⌘K / Ctrl+K focuses it while the Overview is open
  if (searchKeys) document.removeEventListener('keydown', searchKeys);
  searchKeys = e => {
    if (!input.isConnected) { document.removeEventListener('keydown', searchKeys); searchKeys = null; return; }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); input.focus(); input.select(); }
  };
  document.addEventListener('keydown', searchKeys);
  return wrap;
}

// ── KPI cards ──

function sparkline(values) {
  const pts = values.map((v, i) => [i, v]).filter(([, v]) => v !== null && v !== undefined);
  if (pts.length < 2) return null;
  const max = Math.max(...pts.map(([, v]) => v));
  const min = Math.min(...pts.map(([, v]) => v));
  const span = max - min || 1;
  const x = i => (i / (values.length - 1)) * 98 + 1;
  const y = v => 28 - ((v - min) / span) * 24;
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 100 32');
  svg.setAttribute('class', 'spark');
  svg.setAttribute('aria-hidden', 'true');
  const line = document.createElementNS(ns, 'polyline');
  line.setAttribute('points', pts.map(([i, v]) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' '));
  svg.append(line);
  return svg;
}

function change(pct, unit, ago) {
  if (pct === null || pct === undefined) return null;
  const up = pct > 0;
  const same = pct === 0;
  return h('span', { class: 'kpi-note', dataset: { tone: same ? 'flat' : up ? 'up' : 'down' } },
    h('span', { 'aria-hidden': 'true', text: same ? '' : up ? '↑ ' : '↓ ' }),
    h('span', { class: 'sr-only', text: same ? '' : up ? 'Up ' : 'Down ' }),
    `${Math.abs(pct)}${unit} vs ${ago}`);
}

function kpi(label, value, spark, note) {
  return h('div', { class: 'card kpi' },
    h('span', { class: 'kpi-label', text: label }),
    h('div', { class: 'kpi-row' }, h('strong', { class: 'kpi-value num', text: value }), spark),
    note || h('span', { class: 'kpi-note', dataset: { tone: 'flat' }, text: '' }));
}

function kpis(st) {
  const days = arr(st.days);
  const ago = `same time last ${weekday(todayIST())}`;
  const lateNote = st.late_now
    ? h('span', { class: 'kpi-note', dataset: { tone: 'warn' }, text: `${plural(st.late_now, 'order')} late right now` })
    : change(st.ready_on_time_vs_last_week, ' pts', `last ${weekday(todayIST())}`);
  return h('div', { class: 'kpis' },
    kpi('Orders today', int(st.orders_today), sparkline(days.map(d => d.orders)), change(st.orders_vs_last_week_pct, '%', ago)),
    kpi('Paid today', money(st.revenue_today), sparkline(days.map(d => Number(d.revenue))), change(st.revenue_vs_last_week_pct, '%', ago)),
    kpi('Shops open now', `${int(st.shops_open_now)} / ${int(st.shops_onboarded)}`, null,
      h('span', { class: 'kpi-note', dataset: { tone: 'flat' }, text: 'Onboarded shops taking orders' })),
    // Fewer than 5 orders marked ready today: the server sends no percentage (one late order isn't a trend)
    kpi('Ready on time', st.ready_on_time_pct === null ? '—' : `${st.ready_on_time_pct}%`,
      sparkline(days.map(d => d.ready_on_time_pct)),
      st.ready_on_time_pct === null
        ? h('span', { class: 'kpi-note', dataset: { tone: 'flat' }, text: 'Not enough orders yet' }) : lateNote));
}

/** /overview/stats failed: the two figures /overview already has, nothing invented. */
function kpisFallback(o) {
  return h('div', { class: 'kpis' },
    kpi('Orders today', int(o.orders_today), null, null),
    kpi('Paid today', money(o.revenue_today), null, null));
}

// ── Orders, last 7 days ──

function weekChart(st) {
  const days = arr(st.days);
  const max = Math.max(1, ...days.map(d => d.orders));
  const today = todayIST();
  return h('section', { class: 'card ov-card', 'aria-labelledby': 'week-head' },
    h('div', { class: 'card-head' }, h('h3', { id: 'week-head', text: 'Orders, last 7 days' }), h('span', { class: 'card-meta', text: 'Paid orders' })),
    h('ol', { class: 'week' }, days.map((d, i) => {
      const isToday = d.date === today;
      return h('li', { class: 'week-day', dataset: isToday ? { today: '' } : {} },
        h('span', { class: 'week-n num', text: int(d.orders) }),
        h('span', { class: 'week-bar', style: `height:${Math.max(3, Math.round((d.orders / max) * 100))}%; animation-delay:${i * 60}ms`, 'aria-hidden': 'true' }),
        h('span', { class: 'week-label', text: isToday ? 'Today' : weekday(d.date) }),
        h('span', { class: 'sr-only', text: ` ${ymdLabel(d.date)}: ${plural(d.orders, 'paid order')}` }));
    })));
}

// ── Needs attention ──

function needRow({ count, tone, title, meta, href, action }) {
  return h('li', { class: 'need' },
    h('span', { class: 'need-count num', dataset: { tone }, 'aria-hidden': 'true', text: count > 99 ? '99+' : count }),
    h('span', { class: 'grow' }, h('strong', { text: title }), meta ? h('span', { class: 'need-meta', text: meta }) : null),
    h('a', { class: 'btn btn-secondary btn-sm', href, text: action }));
}

function needsList(o) {
  const rows = [];
  const refunds = arr(o.refunds_needing_attention);
  if (refunds.length) rows.push(refundGroup(refunds));
  for (const n of needs(o, undefined, money)) rows.push(needRow(n));
  queueMicrotask(() => {
    const el = document.getElementById('needs-count');
    if (el) el.textContent = rows.length ? plural(rows.length, 'item') : '';
  });
  if (!rows.length) return h('p', { class: 'empty no-art', text: 'Nothing needs you right now.' });

  // the first few, the rest one tap away
  const list = h('ul', { class: 'needs' }, rows);
  if (rows.length <= VISIBLE) return list;
  rows.slice(VISIBLE).forEach(r => { r.hidden = true; });
  const more = h('button', { type: 'button', class: 'btn btn-ghost btn-sm needs-more', text: `Show all ${rows.length}` });
  more.addEventListener('click', () => { rows.forEach(r => { r.hidden = false; }); more.remove(); });
  return h('div', { class: 'adm-stack' }, list, more);
}

// ── Failed refunds: one group, opened to retry or record a refund paid by hand ──

function refundLine(r) {
  return ['Refund failed', money(r.amount), r.order_number ? `Order #${r.order_number}` : null, r.shop_name]
    .filter(Boolean).join(' · ');
}

function refundGroup(refunds) {
  const failed = refunds.filter(r => r.status === 'failed');
  const stuck = refunds.length - failed.length;
  const title = failed.length
    ? `${plural(failed.length, 'refund')} failed${stuck ? ` · ${stuck} still pending` : ''}`
    : `${plural(stuck, 'refund')} still pending`;
  const listId = 'refunds-list';
  const toggle = h('button', { type: 'button', class: 'btn btn-secondary btn-sm', 'aria-expanded': String(refundsOpen), 'aria-controls': listId },
    h('span', { text: refundsOpen ? 'Hide' : 'Review' }), icon(refundsOpen ? 'up' : 'down', 'ico-sm'));
  const list = h('ul', { id: listId, class: 'refund-rows', hidden: !refundsOpen }, refunds.map(refundRow));
  toggle.addEventListener('click', () => {
    refundsOpen = !refundsOpen;
    list.hidden = !refundsOpen;
    toggle.setAttribute('aria-expanded', String(refundsOpen));
    toggle.replaceChildren(h('span', { text: refundsOpen ? 'Hide' : 'Review' }), icon(refundsOpen ? 'up' : 'down', 'ico-sm'));
  });
  return h('li', { class: 'need-group' },
    h('div', { class: 'need' },
      h('span', { class: 'need-count num', dataset: { tone: failed.length ? 'late' : 'warn' }, 'aria-hidden': 'true', text: refunds.length }),
      h('span', { class: 'grow' }, h('strong', { text: title }), h('span', { class: 'need-meta', text: 'Money the student hasn\'t got back yet' })),
      toggle),
    list);
}

function refundRow(r) {
  const canAct = r.status === 'failed' && r.id;
  const retry = h('button', { type: 'button', class: 'btn btn-secondary btn-sm', text: 'Retry' });
  const manual = h('button', { type: 'button', class: 'btn btn-secondary btn-sm', text: 'Mark paid manually' });
  retry.addEventListener('click', () => busy(retry, async () => {
    try {
      const res = await post(`/refunds/${encodeURIComponent(r.id)}/retry`);
      toast(res.status === 'processed' ? 'Refund sent to Razorpay. The student has been told.'
        : res.status === 'pending' ? "Razorpay didn't take it yet. It will be tried again in a few minutes."
          : `Refund is now ${res.status}.`);
      render(hostEl);
    } catch (err) { toastError(err, "Couldn't retry. Try again."); }
  }));
  manual.addEventListener('click', () => markManual(r));
  return h('li', { class: 'refund-row' },
    h('div', { class: 'grow' },
      h('strong', { text: refundLine(r) }),
      h('span', { class: 'need-meta', text: r.status === 'failed' ? (r.last_error ? `Razorpay said: ${r.last_error}` : 'Razorpay refused it 5 times')
        : 'Waiting for Razorpay for over 10 minutes' })),
    canAct ? h('div', { class: 'row-actions' }, retry, manual)
      : h('a', { class: 'btn btn-secondary btn-sm', href: `#/orders?id=${encodeURIComponent(r.order_id)}`, text: 'Open order' }));
}

function markManual(r) {
  const id = 'manual-note';
  const note = h('textarea', { id, class: 'input', rows: 3, maxlength: 300, required: true, 'aria-describedby': `${id}-hint` });
  const error = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const save = h('button', { type: 'button', class: 'btn btn-primary', text: 'Mark as paid' });
  const cancel = h('button', { type: 'button', class: 'btn btn-secondary', text: 'Cancel' });
  const s = sheet({
    title: 'Mark refund as paid manually',
    body: h('div', { class: 'sheet-stack' },
      h('p', { text: refundLine(r) }),
      h('p', { class: 'hint', text: 'Use this only after you paid the student back yourself. Razorpay won\'t try this refund again.' }),
      h('div', { class: 'field' }, h('label', { class: 'label', for: id, text: 'How was it paid?' }), note,
        h('p', { class: 'hint', id: `${id}-hint`, text: 'For example: UPI to the student, reference 4411. Saved in the audit log.' })),
      error),
    footer: [cancel, save],
  });
  cancel.addEventListener('click', s.close);
  save.addEventListener('click', () => {
    if (note.value.trim().length < 3) { error.textContent = 'Write how the money was paid back.'; error.hidden = false; note.focus(); return; }
    busy(save, async () => {
      try {
        await post(`/refunds/${encodeURIComponent(r.id)}/manual`, { note: note.value.trim() });
        s.close();
        toast('Refund marked as paid manually');
        render(hostEl);
      } catch (err) { error.textContent = err.message || "Couldn't save. Try again."; error.hidden = false; }
    });
  });
}

// ── Live orders today ──

const LIVE = {
  confirmed: ['NEW', 'pill-new'],
  preparing: ['COOKING', 'pill-warn'],
  ready: ['READY', 'pill-ok'],
  picked_up: ['PICKED UP', ''],
};

function liveOrders(st) {
  const rows = arr(st.live_orders);
  return h('section', { class: 'card ov-card', 'aria-labelledby': 'live-head' },
    h('div', { class: 'card-head' }, h('h3', { id: 'live-head', text: 'Live orders' }), h('span', { class: 'card-meta', text: 'Today, latest first' })),
    rows.length ? h('div', { class: 'tbl-wrap tbl-flat' }, h('table', { class: 'tbl tbl-stack' },
      h('caption', { class: 'sr-only', text: 'Live orders today' }),
      h('thead', null, h('tr', null, ['Order', 'Shop', 'Status', 'Ready by', 'Paid'].map((t, i) => h('th', { scope: 'col', class: i === 4 ? 'r' : '', text: t })))),
      h('tbody', null, rows.map(o => {
        const [word, cls] = LIVE[o.status] || [o.status.toUpperCase(), ''];
        return h('tr', null,
          h('td', { class: 'c-primary', 'data-label': 'Order' }, h('a', { class: 'cell-link', href: `#/orders?id=${encodeURIComponent(o.id)}` },
            h('strong', { text: `#${o.order_number ?? '—'}` }))),
          h('td', { 'data-label': 'Shop', text: o.shop_name || '' }),
          h('td', { 'data-label': 'Status' }, h('span', { class: `pill ${cls}`, text: word })),
          h('td', { 'data-label': 'Ready by', class: 'num', text: clockOf(o.pickup_time) || '–' }),
          h('td', { 'data-label': 'Paid', class: 'r', text: money(o.total_amount) }));
      }))))
      : h('p', { class: 'empty no-art', text: 'No orders yet today.' }));
}

