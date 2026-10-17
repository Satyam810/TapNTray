// Analytics: a date range (up to 92 days) and an optional shop. Figures, a bar strip and per-day /
// per-shop tables from GET /admin/analytics; a pickup heatmap (hour x weekday, up to 31 days);
// no-shows for the last 30 days; and the two CSV downloads.
import { api, download, qs } from './api.js';
import { h, icon, clear, money, plural, toastError, busy, errorState, emptyState, skeleton } from '/dashboard/ui.js';
import { viewHead, dataTable, filterSelect, dateInput, todayIST, addDays, daysBetween, ymdLabel, dateTime, int, arr, numOf, WEEKDAYS } from './util.js';
import { shopOptions } from './store.js';

const MAX_DAYS = 92;
const HEAT_DAYS = 31;
const state = { from: addDays(todayIST(), -6), to: todayIST(), shopId: '' };
let hostEl = null;
let els = {};

export async function render(host) {
  hostEl = host;
  const from = dateInput('From', state.from, v => { state.from = v; load(); });
  const to = dateInput('To', state.to, v => { state.to = v; load(); });
  from.input.max = todayIST();
  to.input.max = todayIST();
  const shopSlot = h('div', { class: 'tb-field' });
  const ordersCsv = h('button', { type: 'button', class: 'btn btn-secondary' }, icon('download'), h('span', { text: 'Download orders CSV' }));
  const revenueCsv = h('button', { type: 'button', class: 'btn btn-secondary' }, icon('download'), h('span', { text: 'Download revenue CSV' }));
  ordersCsv.addEventListener('click', () => csv(ordersCsv, `/exports/orders.csv${qs({ from: state.from, to: state.to, shop_id: state.shopId })}`, `orders-${state.from}-to-${state.to}.csv`));
  revenueCsv.addEventListener('click', () => csv(revenueCsv, `/exports/revenue.csv${qs({ from: state.from, to: state.to })}`, `revenue-${state.from}-to-${state.to}.csv`));

  els = {
    error: h('p', { class: 'error-text', role: 'alert', hidden: true }),
    figures: h('div'),
    days: h('section', { class: 'adm-stack', 'aria-labelledby': 'an-days' }),
    shops: h('section', { class: 'adm-stack', 'aria-labelledby': 'an-shops' }),
    heat: h('section', { class: 'adm-stack', 'aria-labelledby': 'an-heat' }),
    noshow: h('section', { class: 'adm-stack', 'aria-labelledby': 'an-ns' }),
  };
  clear(host,
    viewHead('Analytics'),
    h('div', { class: 'toolbar' }, from.el, to.el, shopSlot),
    els.error,
    h('div', { class: 'row wrap' }, ordersCsv, revenueCsv,
      h('p', { class: 'hint', text: 'The revenue CSV covers every shop.' })),
    els.figures, els.days, els.shops, els.heat, els.noshow);

  shopOptions('All shops').then(opts => {
    if (!host.isConnected) return;
    shopSlot.replaceWith(filterSelect('Shop', opts, state.shopId, v => { state.shopId = v; load(); }).el);
  }).catch(() => shopSlot.remove());

  load();
  loadNoShows();
}

function rangeError() {
  if (!state.from || !state.to) return 'Pick both dates.';
  const n = daysBetween(state.from, state.to);
  if (n < 0) return 'The start date is after the end date.';
  if (n + 1 > MAX_DAYS) return `Pick ${MAX_DAYS} days or fewer.`;
  return '';
}

async function csv(button, path, name) {
  const err = rangeError();
  if (err) { toastError({ message: err }); return; }
  await busy(button, async () => {
    try { await download(path, name); } catch (e) { toastError(e, "Couldn't download. Try again."); }
  });
}

let loadSeq = 0;
async function load() {
  const err = rangeError();
  els.error.textContent = err;
  els.error.hidden = !err;
  if (err) return;
  const seq = ++loadSeq;
  // The heatmap allows 31 days: use the last 31 days of a longer range
  const heatFrom = daysBetween(state.from, state.to) + 1 > HEAT_DAYS ? addDays(state.to, -(HEAT_DAYS - 1)) : state.from;
  clear(els.figures, skeleton(1, 96));
  clear(els.days, skeleton(1, 160));
  clear(els.shops);
  clear(els.heat, skeleton(1, 200));
  const [an, heat] = await Promise.allSettled([
    api(`/analytics${qs({ from: state.from, to: state.to, shop_id: state.shopId })}`),
    api(`/slots/heatmap${qs({ from: heatFrom, to: state.to, shop_id: state.shopId })}`),
  ]);
  if (seq !== loadSeq || !hostEl.isConnected) return;
  if (an.status === 'fulfilled') drawAnalytics(an.value || {});
  else { clear(els.figures, errorState(an.reason?.message || "Couldn't load analytics.", load)); clear(els.days); }
  if (heat.status === 'fulfilled') drawHeat(heat.value || {}, heatFrom);
  else clear(els.heat, errorState(heat.reason?.message || "Couldn't load the heatmap.", load));
}

function drawAnalytics(data) {
  const rows = arr(data.days, data);
  // One entry per date across the range, so empty days show as zero
  const byDay = new Map();
  for (let d = state.from; d <= state.to; d = addDays(d, 1)) byDay.set(d, { date: d, orders: 0, revenue: 0 });
  const byShop = new Map();
  for (const r of rows) {
    const date = String(r.date).slice(0, 10);
    const day = byDay.get(date) || { date, orders: 0, revenue: 0 };
    day.orders += Number(r.orders || 0);
    day.revenue += Number(r.revenue || 0);
    byDay.set(date, day);
    const key = r.shop_id ?? r.shop_name ?? 'all';
    const shop = byShop.get(key) || { id: key, name: r.shop_name || 'All shops', orders: 0, revenue: 0 };
    shop.orders += Number(r.orders || 0);
    shop.revenue += Number(r.revenue || 0);
    byShop.set(key, shop);
  }
  const days = [...byDay.values()].sort((a, b) => a.date.localeCompare(b.date));
  const totals = data.totals || {};
  const orders = numOf(totals.orders) ?? days.reduce((s, d) => s + d.orders, 0);
  const revenue = numOf(totals.revenue) ?? days.reduce((s, d) => s + d.revenue, 0);

  const figure = (label, value) => h('div', { class: 'figure' }, h('span', { text: label }), h('strong', { text: value }));
  clear(els.figures, h('div', { class: 'figures' },
    figure('Orders', int(orders)),
    figure('Revenue', money(revenue)),
    figure('Average order', orders ? money(revenue / orders) : '–'),
    figure('Days', int(days.length))));

  // Bar strip: one bar per day, height by revenue. The table below carries the same numbers.
  const max = Math.max(1, ...days.map(d => d.revenue));
  const best = days.reduce((a, d) => (d.revenue > (a?.revenue ?? -1) ? d : a), null);
  const strip = h('div', { class: 'bars', role: 'img', 'aria-label': best && best.revenue ? `Revenue per day. Highest: ${ymdLabel(best.date)}, ${money(best.revenue)}.` : 'Revenue per day. No revenue in this range.' },
    days.map(d => h('div', { class: 'bar', title: `${ymdLabel(d.date)}: ${money(d.revenue)}, ${plural(d.orders, 'order')}` },
      h('span', { class: 'bar-fill', style: `height:${Math.round((d.revenue / max) * 100)}%` }))));
  const stripAxis = h('div', { class: 'bars-axis', 'aria-hidden': 'true' },
    h('span', { text: ymdLabel(days[0]?.date) }), h('span', { text: ymdLabel(days[days.length - 1]?.date) }));

  const dayTable = dataTable({
    caption: 'Orders and revenue per day',
    rowKey: d => d.date,
    columns: [
      { key: 'date', label: 'Day', render: d => h('span', { class: 'num', text: ymdLabel(d.date) }) },
      { key: 'orders', label: 'Orders', num: true, render: d => int(d.orders) },
      { key: 'revenue', label: 'Revenue', num: true, render: d => money(d.revenue) },
    ],
    initialSort: { key: 'date', dir: -1 },
  });
  dayTable.setRows(days);
  clear(els.days, h('div', { class: 'section-head' }, h('h3', { id: 'an-days', text: 'Per day' })),
    orders ? h('div', { class: 'bars-wrap' }, strip, stripAxis) : null,
    orders ? dayTable.el : emptyState('No paid orders in this range.', 'Pick a wider range or another shop.'));

  if (!state.shopId && byShop.size > 1) {
    const shopTable = dataTable({
      caption: 'Orders and revenue per shop',
      columns: [
        { key: 'name', label: 'Shop' },
        { key: 'orders', label: 'Orders', num: true, render: s => int(s.orders) },
        { key: 'revenue', label: 'Revenue', num: true, render: s => money(s.revenue) },
        { key: 'avg', label: 'Average order', num: true, value: s => (s.orders ? s.revenue / s.orders : 0), render: s => (s.orders ? money(s.revenue / s.orders) : '–') },
      ],
      initialSort: { key: 'revenue', dir: -1 },
    });
    shopTable.setRows([...byShop.values()]);
    clear(els.shops, h('div', { class: 'section-head' }, h('h3', { id: 'an-shops', text: 'Per shop' })), shopTable.el);
  } else {
    clear(els.shops);
  }
}

function drawHeat(data, heatFrom) {
  const cells = arr(data.cells, data);
  const grid = new Map(cells.map(c => [`${c.weekday}-${c.hour}`, Number(c.orders || 0)]));
  const hours = cells.map(c => Number(c.hour));
  const lo = Math.min(8, ...hours);
  const hi = Math.max(21, ...hours);
  const max = Math.max(1, ...grid.values());
  const hourLabel = hr => `${(hr % 12) || 12}${hr < 12 ? 'a' : 'p'}`;
  const note = heatFrom !== state.from ? ` Showing the last ${HEAT_DAYS} days of the range.` : '';

  const hourList = [];
  for (let hr = lo; hr <= hi; hr++) hourList.push(hr);
  const table = h('table', { class: 'heat' },
    h('caption', { class: 'sr-only', text: 'Paid orders by pickup hour and weekday' }),
    h('thead', null, h('tr', null, h('td'), hourList.map(hr => h('th', { scope: 'col', text: hourLabel(hr), 'aria-label': `${hourLabel(hr)}m` })))),
    h('tbody', null, WEEKDAYS.map((day, wd) => h('tr', null,
      h('th', { scope: 'row', text: day }),
      hourList.map(hr => {
        const n = grid.get(`${wd}-${hr}`) || 0;
        const level = n ? Math.max(0.12, n / max) : 0;
        return h('td', {
          class: level > 0.55 ? 'heat-strong' : '',
          style: `--heat:${Math.round(level * 100)}%`,
          title: `${day} ${hourLabel(hr)}m: ${plural(n, 'order')}`,
        }, n ? String(n) : '');
      })))));

  clear(els.heat,
    h('div', { class: 'section-head' }, h('h3', { id: 'an-heat', text: 'Pickups by hour' }),
      h('span', { class: 'meta', text: `Paid orders, ${ymdLabel(heatFrom)} to ${ymdLabel(state.to)}.${note}` })),
    cells.length ? h('div', { class: 'heat-wrap', tabindex: '0', role: 'region', 'aria-label': 'Pickup heatmap, scrolls sideways' }, table)
      : emptyState('No pickups in this range.', ''));
}

async function loadNoShows() {
  clear(els.noshow, skeleton(1, 100));
  let rows;
  try {
    rows = arr(await api(`/no-shows${qs({ days: 30, min: 1 })}`));
  } catch (err) {
    if (hostEl.isConnected) clear(els.noshow, errorState(err.message || "Couldn't load no-shows.", loadNoShows));
    return;
  }
  if (!hostEl.isConnected) return;
  const table = dataTable({
    caption: 'Students who did not pick up, last 30 days',
    rowKey: r => `${r.phone_masked}-${r.last_no_show_at}`,
    columns: [
      { key: 'phone_masked', label: 'Phone', render: r => h('span', { class: 'num', text: r.phone_masked }) },
      { key: 'no_shows', label: 'No-shows', num: true, value: r => Number(r.no_shows || 0), render: r => int(r.no_shows) },
      { key: 'last_no_show_at', label: 'Last one', render: r => h('span', { class: 'num', text: dateTime(r.last_no_show_at) }) },
    ],
    initialSort: { key: 'no_shows', dir: -1 },
  });
  table.setRows(rows);
  clear(els.noshow,
    h('div', { class: 'section-head' }, h('h3', { id: 'an-ns', text: 'No-shows' }), h('span', { class: 'meta', text: 'Last 30 days, all shops' })),
    rows.length ? table.el : h('p', { class: 'empty', text: 'No missed pickups in the last 30 days.' }));
}
