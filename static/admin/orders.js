// Orders: search by order number (+ date, IST) or phone, then a detail sheet with items, timeline,
// refunds, and Cancel / Refund behind a confirm step. Buttons stay disabled while a request runs.
import { api, post, qs } from './api.js';
import { h, icon, clear, money, sheet, toast, toastError, errorState, emptyState } from '/dashboard/ui.js';
import { viewHead, dataTable, dot, filterSelect, dateInput, loadingRows, todayIST, dateTime, arr, numOf, changeLines } from './util.js';
import { shopOptions } from './store.js';

const LABELS = {
  pending_vendor: ['Waiting for shop', 'new'],
  awaiting_payment: ['Waiting for payment', 'new'],
  scheduled_awaiting_payment: ['Waiting for payment', 'new'],
  scheduled: ['Scheduled', 'preparing'],
  confirmed: ['Confirmed', 'preparing'],
  preparing: ['Preparing', 'preparing'],
  ready: ['Ready', 'ready'],
  picked_up: ['Picked up', 'ready'],
  rejected: ['Rejected', 'off'],
  vendor_expired: ['Shop didn\'t answer', 'off'],
  payment_expired: ['Payment not made', 'off'],
  abandoned: ['Not picked up', 'late'],
  cancelled: ['Cancelled', 'late'],
};
const FINAL = new Set(['picked_up', 'rejected', 'vendor_expired', 'payment_expired', 'abandoned', 'cancelled']);
const PAID = new Set(['scheduled', 'confirmed', 'preparing', 'ready']);

const state = { q: '', date: todayIST(), shopId: '', results: null };
let table = null;
let listEl = null;

export const statusDot = status => dot((LABELS[status] || [])[1] || 'off', (LABELS[status] || [])[0] || String(status || 'Unknown'));

export async function render(host, params = {}) {
  const qId = 'ord-q';
  const qInput = h('input', { id: qId, class: 'input num', value: state.q, inputmode: 'numeric', autocomplete: 'off', placeholder: 'e.g. 142 or 98765 43210', 'aria-describedby': 'ord-q-hint' });
  const date = dateInput('Date (for order numbers)', state.date, v => { state.date = v; });
  date.input.max = todayIST();
  const shopSlot = h('div', { class: 'tb-field' });
  const errorEl = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const submit = h('button', { type: 'submit', class: 'btn btn-primary' }, icon('search'), h('span', { text: 'Find orders' }));
  const form = h('form', { class: 'toolbar order-search', novalidate: true, role: 'search' },
    h('div', { class: 'tb-field tb-grow' },
      h('label', { class: 'label', for: qId, text: 'Order number or phone' }), qInput),
    date.el, shopSlot, submit);
  listEl = h('div', { class: 'adm-stack' });

  table = dataTable({
    caption: 'Orders found',
    columns: [
      { key: 'order_number', label: 'Order', primary: true, value: o => numOf(o.order_number, o.daily_order_number),
        render: o => h('strong', { class: 'num', text: `#${o.order_number ?? o.daily_order_number ?? '?'}` }) },
      { key: 'shop_name', label: 'Shop' },
      { key: 'status', label: 'Status', render: o => statusDot(o.status) },
      { key: 'created_at', label: 'Placed', render: o => h('span', { class: 'num', text: dateTime(o.created_at) }) },
      { key: 'pickup', label: 'Pickup', value: o => o.pickup_time ?? o.pickup_at ?? o.slot_start, render: o => h('span', { class: 'num', text: dateTime(o.pickup_time ?? o.pickup_at ?? o.slot_start) }) },
      { key: 'phone', label: 'Phone', value: o => o.phone_masked ?? o.student_phone_masked, render: o => h('span', { class: 'num', text: o.phone_masked ?? o.student_phone_masked ?? '' }) },
      { key: 'total', label: 'Total', num: true, value: o => numOf(o.total_amount, o.total), render: o => money(numOf(o.total_amount, o.total)) },
    ],
    initialSort: { key: 'created_at', dir: -1 },
    onOpen: o => openDetail(o.id),
    openLabel: o => `Open order #${o.order_number ?? o.daily_order_number ?? ''}`,
    empty: () => emptyState('No orders found.', 'Check the number and the date, or search by phone.'),
  });

  clear(host, viewHead('Orders'), form,
    h('p', { class: 'hint', id: 'ord-q-hint', text: 'Up to 4 digits finds an order number on the chosen date. 6 or more digits finds a phone number (last 10 digits).' }),
    errorEl, listEl);
  if (!state.results) clear(listEl, h('p', { class: 'empty', text: 'Search for an order by its number or the student\'s phone.' }));
  else { clear(listEl, table.el); table.setRows(state.results); }

  form.addEventListener('submit', async e => {
    e.preventDefault();
    if (submit.disabled) return;
    const q = qInput.value.replace(/\D/g, '');
    const fail = text => { errorEl.textContent = text; errorEl.hidden = !text; };
    if (!q || q.length === 5) { fail('Enter an order number (up to 4 digits) or at least 6 digits of a phone number.'); qInput.focus(); return; }
    fail('');
    state.q = qInput.value.trim();
    submit.disabled = true;
    clear(listEl, loadingRows(3));
    try {
      const data = await api(`/orders${qs({ q, date: q.length <= 4 ? state.date : '', shop_id: state.shopId })}`);
      state.results = arr(data, data?.orders, data?.items);
      if (!host.isConnected) return;
      clear(listEl, table.el);
      table.setRows(state.results);
      if (state.results.length === 1) openDetail(state.results[0].id);
    } catch (err) {
      if (host.isConnected) clear(listEl, errorState(err.message || "Couldn't search orders."));
    } finally {
      submit.disabled = false;
    }
  });

  shopOptions('All shops').then(opts => {
    if (!host.isConnected) return;
    const f = filterSelect('Shop', opts, state.shopId, v => { state.shopId = v; });
    shopSlot.replaceWith(f.el);
  }).catch(() => shopSlot.remove());

  if (params.id) openDetail(params.id);
  else if (!state.results) qInput.focus();
}

// ── Detail ──

async function openDetail(id) {
  const body = h('div', { class: 'sheet-stack' }, h('div', { class: 'skel', style: 'height:220px' }));
  const s = sheet({ title: 'Order', body, footer: [] });
  let busyNow = false;

  async function load() {
    let d;
    try {
      d = await api(`/orders/${encodeURIComponent(id)}`);
    } catch (err) {
      clear(body, errorState(err.message || "Couldn't load the order.", load));
      return;
    }
    draw(d || {});
  }

  function draw(d) {
    const o = d.order || d;
    const no = o.order_number ?? o.daily_order_number;
    syncRow(id, o.status);
    s.panel.querySelector('h2').textContent = no ? `Order #${no}` : 'Order';
    const items = arr(d.items, o.items);
    const timeline = arr(d.timeline, o.timeline);
    const refunds = arr(d.refunds, o.refunds);
    const total = numOf(o.total_amount, o.total, d.total_amount);
    const phone = d.phone_masked ?? o.phone_masked ?? o.student_phone_masked;
    const pickup = o.pickup_time ?? o.pickup_at ?? o.slot_start;
    const liveRefund = refunds.find(r => !['failed', 'rejected'].includes(String(r.status || '').toLowerCase()));
    const paid = typeof o.is_paid === 'boolean' ? o.is_paid : typeof o.paid === 'boolean' ? o.paid
      : o.payment_status ? o.payment_status === 'paid' || o.payment_status === 'captured' : PAID.has(o.status);

    const facts = h('dl', { class: 'facts' },
      fact('Status', statusDot(o.status)),
      fact('Shop', o.shop_name ?? d.shop_name ?? ''),
      fact('Phone', h('span', { class: 'num', text: phone || '' })),
      fact('Placed', h('span', { class: 'num', text: dateTime(o.created_at) })),
      pickup ? fact('Pickup', h('span', { class: 'num', text: dateTime(pickup) })) : null,
      fact('Total', h('strong', { class: 'num', text: total === null ? '' : money(total) })),
      o.payment_status ? fact('Payment', o.payment_status) : null);

    const itemList = items.length ? h('ul', { class: 'prep-items' }, items.map(it => {
      const qty = numOf(it.qty, it.quantity) ?? 1;
      const price = numOf(it.price, it.price_at_order_time, it.unit_price);
      const name = it.name ?? it.menu_item?.name ?? it.menu_item_name ?? 'Item';
      const variant = it.variant ?? it.variant_name;
      return h('li', null, h('span', { class: 'q', text: `${qty} ×` }),
        h('span', { class: 'grow' }, name, variant ? h('span', { class: 'hint', text: ` ${variant}` }) : null),
        h('span', { class: 'num', text: price === null ? '' : money(price * qty) }));
    })) : h('p', { class: 'hint', text: 'No items recorded.' });

    const refundList = refunds.length ? h('ul', { class: 'tl' }, refunds.map(r => h('li', null,
      h('div', { class: 'tl-top' }, h('strong', { text: `${money(numOf(r.amount, r.amount_rupees) ?? 0)} · ${r.status || 'unknown'}` }),
        h('time', { class: 'num', text: dateTime(r.created_at) })),
      r.reason ? h('p', { class: 'hint', text: `Reason: ${r.reason}` }) : null,
      r.razorpay_refund_id ? h('p', { class: 'hint mono', text: r.razorpay_refund_id }) : null)))
      : h('p', { class: 'hint', text: 'No refunds.' });

    const timelineList = timeline.length ? h('ul', { class: 'tl' }, timeline.map(t => h('li', null,
      h('div', { class: 'tl-top' }, h('strong', { text: t.action || t.event || 'Change' }),
        h('time', { class: 'num', text: dateTime(t.created_at ?? t.at) })),
      t.admin_username || t.staff_username || t.who ? h('p', { class: 'hint', text: `By ${t.admin_username || t.staff_username || t.who}` }) : null,
      changeLines(t.old_value, t.new_value).map(line => h('p', { class: 'hint num', text: line })))))
      : h('p', { class: 'hint', text: 'Nothing recorded yet.' });

    clear(body, facts,
      h('section', { class: 'sheet-section' }, h('h3', { text: 'Items' }), itemList),
      h('section', { class: 'sheet-section' }, h('h3', { text: 'Refunds' }), refundList),
      h('section', { class: 'sheet-section' }, h('h3', { text: 'Timeline' }), timelineList));

    // Footer actions, each behind a confirm step
    const canCancel = !FINAL.has(o.status);
    const canRefund = ['cancelled', 'abandoned'].includes(o.status) && !liveRefund;
    const actions = () => {
      const btns = [];
      if (canCancel) btns.push(h('button', { type: 'button', class: 'btn btn-danger', text: 'Cancel order', onclick: () => confirm('cancel') }));
      if (canRefund) btns.push(h('button', { type: 'button', class: 'btn btn-primary', text: 'Refund', onclick: () => confirm('refund') }));
      if (!btns.length) btns.push(h('button', { type: 'button', class: 'btn btn-secondary', text: 'Close', onclick: s.close }));
      s.setFooter(...btns);
    };
    const confirm = kind => {
      const amount = total === null ? 'the full amount' : money(total);
      const question = kind === 'cancel'
        ? (paid ? `Cancel order #${no}? The student gets a full refund of ${amount} and a WhatsApp message.`
          : `Cancel order #${no}? It isn't paid, so no refund is needed.`)
        : `Refund ${amount} for order #${no} to the student's original payment?`;
      const yes = h('button', { type: 'button', class: kind === 'cancel' ? 'btn btn-danger' : 'btn btn-primary',
        text: kind === 'cancel' ? (paid ? 'Yes, cancel and refund' : 'Yes, cancel') : 'Yes, refund' });
      const back = h('button', { type: 'button', class: 'btn btn-secondary', text: 'Back', onclick: actions });
      yes.addEventListener('click', async () => {
        if (busyNow) return;   // double-click safe: one request per confirm
        busyNow = true;
        yes.disabled = true;
        back.disabled = true;
        yes.textContent = kind === 'cancel' ? 'Cancelling…' : 'Starting refund…';
        try {
          await post(`/orders/${encodeURIComponent(id)}/${kind}`);
          toast(kind === 'cancel' ? (paid ? `Order #${no} cancelled. Refund started.` : `Order #${no} cancelled.`) : `Refund started for order #${no}.`);
          busyNow = false;
          await load();
        } catch (err) {
          busyNow = false;
          toastError(err, kind === 'cancel' ? "Couldn't cancel. Try again." : "Couldn't start the refund. Try again.");
          actions();
        }
      });
      s.setFooter(h('p', { class: 'confirm-q', role: 'alert', text: question }), back, yes);
      back.focus();
    };
    actions();
  }

  load();
}

function fact(label, value) {
  return h('div', { class: 'fact' }, h('dt', { text: label }), h('dd', null, value || h('span', { class: 'muted', text: '–' })));
}

/** Keeps the result list's status in step with the order just loaded (after Cancel or Refund). */
function syncRow(id, status) {
  const row = state.results?.find(r => r.id === id);
  if (row && status && row.status !== status) { row.status = status; table?.refresh(); }
}
