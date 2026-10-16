// Overview: today's figures, shops by status, and a "Needs attention" list (GET /admin/overview).
// The response is read defensively: a missing field shows a dash, never breaks the screen.
import { api } from './api.js';
import { h, icon, clear, money, plural, errorState, skeleton } from '/dashboard/ui.js';
import { viewHead, arr, numOf, int } from './util.js';
import { setPaused } from './store.js';

export async function render(host) {
  clear(host, viewHead('Overview'), h('div', { class: 'adm-stack' }, skeleton(1, 96), skeleton(3, 52)));
  let o;
  try {
    o = await api('/overview');
  } catch (err) {
    if (host.isConnected) clear(host, viewHead('Overview'), errorState(err.message || "Couldn't load the overview.", () => render(host)));
    return;
  }
  if (!host.isConnected) return;
  o = o || {};

  const paused = o.ordering_paused ?? o.paused ?? o.platform?.ordering_paused;
  if (typeof paused === 'boolean') setPaused(paused);

  const byStatus = o.shops_by_status || o.shops || {};
  const hoursNotSet = o.hours_not_set ?? o.shops_without_hours;
  const hoursCount = Array.isArray(hoursNotSet) ? hoursNotSet.length : numOf(hoursNotSet);

  const figure = (label, value, note) => h('div', { class: 'figure' },
    h('span', { text: label }), h('strong', { text: value ?? '–' }), note ? h('small', { text: note }) : null);
  const ordersToday = numOf(o.orders_today, o.today?.orders);
  const revenueToday = numOf(o.revenue_today, o.today?.revenue);
  const statusNote = ['onboarded', 'demo', 'hidden']
    .filter(k => numOf(byStatus[k]) !== null).map(k => `${int(byStatus[k])} ${k}`).join(' · ');

  const figures = h('div', { class: 'figures' },
    figure('Orders today', ordersToday === null ? null : int(ordersToday)),
    figure('Revenue today', revenueToday === null ? null : money(revenueToday)),
    figure('Shops onboarded', numOf(byStatus.onboarded) === null ? null : int(byStatus.onboarded), statusNote),
    figure('Hours not set', hoursCount === null ? null : int(hoursCount), hoursCount ? 'These shops take no orders' : null));

  clear(host,
    viewHead('Overview'),
    paused ? h('div', { class: 'banner banner-warn', role: 'status' }, icon('pause'),
      h('p', { class: 'grow', text: "Ordering is paused for the whole platform. Students can't place new orders." }),
      h('a', { class: 'btn btn-secondary btn-sm', href: '#/settings', text: 'Open settings' })) : null,
    figures,
    h('section', { class: 'adm-section', 'aria-labelledby': 'needs-head' },
      h('div', { class: 'section-head' }, h('h3', { id: 'needs-head', text: 'Needs attention' })),
      needsList(o, hoursNotSet, hoursCount)));
}

function needsList(o, hoursNotSet, hoursCount) {
  const rows = [];
  const link = (href, title, meta) => h('li', null, h('a', { class: 'need', href },
    h('span', { class: 'grow' }, h('strong', { text: title }), meta ? h('span', { class: 'need-meta', text: meta }) : null),
    icon('right')));

  // Refunds that failed or are stuck: a person has to look at them
  const refunds = arr(o.refunds_needing_attention, o.refunds_needing_person, o.failed_refunds, o.refunds);
  for (const r of refunds) {
    const no = r.order_number ?? r.daily_order_number;
    const amount = numOf(r.amount, r.amount_rupees);
    rows.push(link(r.order_id ? `#/orders?id=${encodeURIComponent(r.order_id)}` : '#/orders',
      `Refund${amount !== null ? ` of ${money(amount)}` : ''}${no ? ` for order #${no}` : ''} needs a person`,
      [r.shop_name, r.status ? `Status: ${r.status}` : null].filter(Boolean).join(' · ')));
  }
  if (!refunds.length && numOf(o.refunds_needing_attention_count, o.failed_refunds_count) > 0) {
    rows.push(link('#/orders', `${plural(numOf(o.refunds_needing_attention_count, o.failed_refunds_count), 'refund')} need a person`));
  }

  // Shops with no opening hours: students can't order from them
  if (Array.isArray(hoursNotSet)) {
    for (const s of hoursNotSet) {
      const id = s.id ?? s.shop_id;
      rows.push(link(id ? `#/shops?open=${encodeURIComponent(id)}` : '#/shops?filter=nohours',
        `${s.name ?? s.shop_name ?? 'A shop'} has no opening hours`, 'Students can\'t order until hours are set'));
    }
  } else if (hoursCount > 0) {
    rows.push(link('#/shops?filter=nohours', `${plural(hoursCount, 'shop')} without opening hours`, 'Students can\'t order from them'));
  }

  // Menu problems found by the menu check
  for (const f of arr(o.flagged_items, o.menu_problems)) {
    const id = f.shop_id ?? f.id;
    const count = Array.isArray(f.problems) ? f.problems.length : numOf(f.count, f.problems);
    rows.push(link(id ? `#/menus?shop=${encodeURIComponent(id)}` : '#/menus',
      `${f.shop_name ?? f.name ?? 'A shop'}: ${count !== null ? plural(count, 'menu problem') : 'menu problems'}`,
      Array.isArray(f.problems) ? f.problems.map(p => (typeof p === 'string' ? p : p.message)).filter(Boolean).slice(0, 2).join(' ') : f.message));
  }
  if (!rows.length && numOf(o.flagged_items) > 0) {
    rows.push(link('#/settings', `${plural(numOf(o.flagged_items), 'flagged item')} in menus`, 'See the data quality list'));
  }

  if (!rows.length) return h('p', { class: 'empty', text: 'Nothing needs you right now.' });
  return h('ul', { class: 'needs' }, rows);
}
