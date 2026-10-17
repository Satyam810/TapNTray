// Reports: today and this week (orders, revenue, refunds, net) and this week's best sellers.
import { api } from './api.js';
import { clear, dayLabel, emptyState, errorState, h, money, plural, segmented, skeleton } from './ui.js';

let root;
let data = null;
let range = 'today';
const parts = {};

export function mount(el) {
  root = el;
  parts.body = h('div', { class: 'reports-wrap' });
  clear(root, h('div', { class: 'view-head' }, h('h2', { text: 'Reports' })), parts.body);
  load();
}

export function show() { load(); }
export function onLive() { if (!root.hidden) load(); }

async function load() {
  if (!data) clear(parts.body, skeleton(1, 44), skeleton(1, 108), skeleton(1, 280));
  try {
    data = await api('/shop/reports');
    render();
  } catch (err) {
    if (!data) clear(parts.body, errorState(err.message, load));
  }
}

function figure(label, value, sub) {
  return h('div', { class: 'figure' }, h('span', { text: label }), h('strong', { text: value }), sub ? h('small', { text: sub }) : h('small', { text: ' ' }));
}

function render() {
  const s = data[range];
  const since = range === 'today' ? 'Since midnight' : `Since ${dayLabel(s.from)}`;
  const refunded = Number(s.refunded);
  const figures = h('div', { class: 'figures' },
    figure('Orders', String(s.orders), since),
    figure('Revenue', money(s.revenue), 'Before refunds'),
    figure('Refunded', money(s.refunded), refunded ? plural(s.refunded_orders, 'order') : 'None'),
    figure('Net', money(s.net), 'Revenue minus refunds'));

  const best = data.best_sellers;
  const table = best.length
    ? h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
      h('thead', {}, h('tr', {}, h('th', { class: 'rank', scope: 'col' }, h('span', { class: 'sr-only', text: 'Rank' })),
        h('th', { scope: 'col', text: 'Item' }), h('th', { class: 'r', scope: 'col', text: 'Sold' }), h('th', { class: 'r', scope: 'col', text: 'Revenue' }))),
      h('tbody', {}, best.map((b, i) => h('tr', {},
        h('td', { class: 'rank', text: i + 1 }),
        h('td', {}, b.name, b.variant ? h('span', { class: 'v', text: b.variant }) : null),
        h('td', { class: 'r', text: b.qty }),
        h('td', { class: 'r', text: money(b.revenue) }))))))
    : emptyState('No sales this week yet', 'Your top items show here once students order.');

  clear(parts.body,
    segmented([{ value: 'today', label: 'Today' }, { value: 'week', label: 'This week' }], range, v => { range = v; render(); }, 'Period'),
    figures,
    h('section', {},
      h('div', { class: 'section-head' }, h('h3', { text: 'Best sellers this week' }), h('span', { class: 'meta', text: 'By quantity, refunds left out' })),
      table));
}
