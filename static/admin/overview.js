// Overview: today's figures, shops by status, and "Needs attention" (GET /admin/overview):
// failed refunds (one group, open to act on each), then one row per kind of problem (needs.js):
// shops without hours or a login, without a Razorpay linked account while Route is on, trials
// ending within 7 days, overdue subscriptions, menu problems. Five rows show; the rest behind "Show all".
import { api, post } from './api.js';
import { h, icon, clear, money, plural, errorState, skeleton, sheet, busy, toast, toastError } from '/dashboard/ui.js';
import { viewHead, arr, numOf, int } from './util.js';
import { setPaused } from './store.js';
import { needs, VISIBLE } from './needs.js';

let hostEl = null;
let refundsOpen = false;

export async function render(host) {
  hostEl = host;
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
  if (typeof o.ordering_paused === 'boolean') setPaused(o.ordering_paused);

  const byStatus = o.shops_by_status || {};
  const hoursNotSet = arr(o.hours_not_set);
  const figure = (label, value, note) => h('div', { class: 'figure' },
    h('span', { text: label }), h('strong', { text: value ?? '–' }), note ? h('small', { text: note }) : null);
  // The big number is onboarded shops, so the note only names the others
  const others = ['demo', 'hidden'].filter(k => numOf(byStatus[k])).map(k => `${int(byStatus[k])} ${k}`).join(' · ');

  clear(host,
    viewHead('Overview'),
    o.ordering_paused ? h('div', { class: 'banner banner-warn', role: 'status' }, icon('pause'),
      h('p', { class: 'grow', text: "Ordering is paused for the whole platform. Students can't place new orders." }),
      h('a', { class: 'btn btn-secondary btn-sm', href: '#/settings', text: 'Open settings' })) : null,
    h('div', { class: 'figures' },
      figure('Orders today', numOf(o.orders_today) === null ? null : int(o.orders_today)),
      figure('Revenue today', numOf(o.revenue_today) === null ? null : money(o.revenue_today)),
      figure('Shops onboarded', numOf(byStatus.onboarded) === null ? null : int(byStatus.onboarded), others || null),
      figure('Hours not set', int(hoursNotSet.length), hoursNotSet.length ? 'These shops take no orders' : null)),
    h('section', { class: 'adm-section', 'aria-labelledby': 'needs-head' },
      h('div', { class: 'section-head' }, h('h3', { id: 'needs-head', text: 'Needs attention' })),
      needsList(o)));
}

const link = (href, title, meta) => h('li', null, h('a', { class: 'need', href },
  h('span', { class: 'grow' }, h('strong', { text: title }), meta ? h('span', { class: 'need-meta', text: meta }) : null),
  icon('right')));

function needsList(o) {
  const rows = [];
  const refunds = arr(o.refunds_needing_attention);
  if (refunds.length) rows.push(refundGroup(refunds));
  for (const n of needs(o, undefined, money)) rows.push(link(n.href, n.title, n.meta));
  if (!rows.length) return h('p', { class: 'empty', text: 'Nothing needs you right now.' });

  // the first few, the rest one tap away
  const list = h('ul', { class: 'needs' }, rows);
  if (rows.length <= VISIBLE) return list;
  rows.slice(VISIBLE).forEach(r => { r.hidden = true; });
  const more = h('button', { type: 'button', class: 'btn btn-ghost btn-sm needs-more', text: `Show all ${rows.length}` });
  more.addEventListener('click', () => { rows.forEach(r => { r.hidden = false; }); more.remove(); });
  return h('div', { class: 'adm-stack' }, list, more);
}

// ── Failed refunds: one line, opened to retry or record a refund paid by hand ──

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
  const toggle = h('button', { type: 'button', class: 'need need-toggle', 'aria-expanded': String(refundsOpen), 'aria-controls': listId },
    h('span', { class: 'grow' }, h('strong', { text: title }),
      h('span', { class: 'need-meta', text: 'Money the student hasn\'t got back yet' })),
    icon(refundsOpen ? 'up' : 'down'));
  const list = h('ul', { id: listId, class: 'refund-rows', hidden: !refundsOpen }, refunds.map(refundRow));
  toggle.addEventListener('click', () => {
    refundsOpen = !refundsOpen;
    list.hidden = !refundsOpen;
    toggle.setAttribute('aria-expanded', String(refundsOpen));
    toggle.querySelector('svg use')?.setAttribute('href', `#i-${refundsOpen ? 'up' : 'down'}`);
  });
  return h('li', null, toggle, list);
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
