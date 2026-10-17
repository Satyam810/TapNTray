// Earnings (docs/earning-plans.md): five tabs on one screen, the tab in the hash (#/earnings?tab=plans).
// - Report: income, costs and net per day / month / shop, CSV, and a suggested subscription price per shop.
// - Plans: each shop's plan, what follows its trial, its own prices and its monthly amount.
// - Subscriptions: billing periods; send a Razorpay link or mark paid with a note.
// - Pricing: the default student fee, commission and cut switches, and the platform's costs.
// - Calculator: what a student pays and who keeps what, from the same engine real orders use.
// Every change reaches new orders and new billing periods only. Money from the API is in paise.
import { api, put, post, download, qs } from './api.js';
import { h, icon, clear, money, plural, segmented, sheet, field, selectField, toggleSwitch, toast, toastError, busy, errorState, emptyState, skeleton } from '/dashboard/ui.js';
import { viewHead, dataTable, dot, filterSelect, dateInput, todayIST, addDays, daysBetween, ymdLabel, dateTime, int, arr, copyText } from './util.js';
import { shopOptions } from './store.js';

const TABS = [
  { value: 'report', label: 'Report' },
  { value: 'plans', label: 'Plans' },
  { value: 'subscriptions', label: 'Subscriptions' },
  { value: 'pricing', label: 'Pricing' },
  { value: 'calculator', label: 'Calculator' },
];
const PLAN = {
  trial: { label: 'Trial', help: 'No commission. The student fee still applies if it is on.' },
  commission: { label: 'Commission', help: 'Student fee, vendor commission and overall cut, each with its own switch.' },
  subscription: { label: 'Subscription', help: 'A fixed monthly amount. Student fee on or off, no commission.' },
};
const PERIOD_TONE = { due: 'preparing', overdue: 'late', paid: 'ready' };
const PERIOD_LABEL = { due: 'Due', overdue: 'Overdue', paid: 'Paid' };
const MAX_DAYS = 366;

const rs = paise => money(Number(paise || 0) / 100);
const pct = v => `${Number(v)}%`;
const state = { tab: 'report', shopId: '', from: addDays(todayIST(), -29), to: todayIST(), group: 'day', period: '' };
let hostEl = null;
let body = null;

export async function render(host, params = {}) {
  hostEl = host;
  state.tab = TABS.some(t => t.value === params.tab) ? params.tab : state.tab;
  state.focusShop = params.shop || '';
  body = h('div', { class: 'adm-stack earn' });
  const tabs = segmented(TABS, state.tab, value => {
    state.tab = value;
    state.focusShop = '';
    history.replaceState(null, '', `#/earnings?tab=${value}`);
    show();
  }, 'Earnings sections');
  clear(host, viewHead('Earnings'), h('div', { class: 'seg-scroll' }, tabs), body);
  show();
}

function show() {
  const draw = { report: drawReport, plans: drawPlans, subscriptions: drawSubscriptions, pricing: drawPricing, calculator: drawCalculator }[state.tab];
  clear(body, skeleton(1, 160));
  draw();
}

const alive = () => hostEl && hostEl.isConnected;

// ── Report ──

let reportSeq = 0;
function drawReport() {
  const from = dateInput('From', state.from, v => { state.from = v; loadReport(); });
  const to = dateInput('To', state.to, v => { state.to = v; loadReport(); });
  from.input.max = to.input.max = todayIST();
  const shopSlot = h('div', { class: 'tb-field' });
  const groupSeg = segmented([{ value: 'day', label: 'Per day' }, { value: 'month', label: 'Per month' }, { value: 'shop', label: 'Per shop' }],
    state.group, v => { state.group = v; if (state.last) drawRows(state.last); }, 'Group by');
  const csv = h('button', { type: 'button', class: 'btn btn-secondary' }, icon('download'), h('span', { text: 'Download CSV' }));
  csv.addEventListener('click', () => busy(csv, async () => {
    try {
      await download(`/exports/earnings.csv${qs({ from: state.from, to: state.to, shop_id: state.shopId, group: state.group })}`,
        `earnings-by-${state.group}-${state.from}-to-${state.to}.csv`);
    } catch (err) { toastError(err, "Couldn't download. Try again."); }
  }));
  const els = state.reportEls = {
    error: h('p', { class: 'error-text', role: 'alert', hidden: true }),
    figures: h('div'), split: h('div'), rows: h('section', { class: 'adm-stack', 'aria-labelledby': 'earn-rows' }),
    suggest: h('section', { class: 'adm-stack', 'aria-labelledby': 'earn-sug' }),
  };
  clear(body,
    h('div', { class: 'toolbar' }, from.el, to.el, shopSlot),
    els.error,
    els.figures, els.split,
    h('div', { class: 'row wrap earn-rowbar' }, groupSeg, csv),
    els.rows, els.suggest);
  shopOptions('All shops').then(opts => {
    if (!alive()) return;
    shopSlot.replaceWith(filterSelect('Shop', opts, state.shopId, v => { state.shopId = v; loadReport(); }).el);
  }).catch(() => shopSlot.remove());
  loadReport();
}

function rangeError() {
  if (!state.from || !state.to) return 'Pick both dates.';
  const n = daysBetween(state.from, state.to);
  if (n < 0) return 'The start date is after the end date.';
  if (n + 1 > MAX_DAYS) return `Pick ${MAX_DAYS} days or fewer.`;
  return '';
}

async function loadReport() {
  const els = state.reportEls;
  const err = rangeError();
  els.error.textContent = err;
  els.error.hidden = !err;
  if (err) return;
  const seq = ++reportSeq;
  clear(els.figures, skeleton(1, 96));
  clear(els.split);
  clear(els.rows, skeleton(1, 160));
  let data;
  try {
    data = await api(`/earnings${qs({ from: state.from, to: state.to, shop_id: state.shopId })}`);
  } catch (e) {
    if (seq === reportSeq && alive()) clear(els.figures, errorState(e.message || "Couldn't load earnings.", loadReport));
    return;
  }
  if (seq !== reportSeq || !alive()) return;
  state.last = data;
  const t = data.totals || {};
  const figure = (label, value, note, neg) => h('div', { class: 'figure' }, h('span', { text: label }),
    h('strong', { class: neg ? 'neg' : '', text: value }), note ? h('small', { text: note }) : null);
  clear(els.figures, h('div', { class: 'figures' },
    figure('Income', rs(t.income)),
    figure('Costs', rs(t.costs)),
    figure('Net', rs(t.net), Number(t.net) < 0 ? 'Loss in this range' : null, Number(t.net) < 0),
    figure('Paid orders', int(t.orders), t.refunded_orders ? `${int(t.refunded_orders)} refunded` : null)));

  const line = (label, paise, hint) => h('div', { class: 'earn-line' },
    h('dt', null, label, hint ? h('span', { class: 'muted', text: ` ${hint}` }) : null), h('dd', { text: rs(paise) }));
  clear(els.split, h('div', { class: 'earn-split' },
    h('section', { class: 'panel earn-panel', 'aria-labelledby': 'earn-in' }, h('h3', { id: 'earn-in', text: 'Platform income' }),
      h('dl', null, line('Student fees', t.student_fees), line('Vendor commission', t.commission),
        line('Overall cut', t.cut), line('Subscriptions', t.subscriptions), line('Total', t.income))),
    h('section', { class: 'panel earn-panel', 'aria-labelledby': 'earn-out' }, h('h3', { id: 'earn-out', text: 'Costs' }),
      h('dl', null, line('Razorpay fees', t.gateway, '(estimate)'), line('Route transfers', t.transfer, '(estimate)'),
        line('Refund losses', t.refund_losses), line('WhatsApp', t.whatsapp), line('Total', t.costs)))));
  drawRows(data);
  drawSuggestions(arr(data.suggestions));
}

function drawRows(data) {
  const els = state.reportEls;
  const by = state.group;
  const rows = by === 'day' ? arr(data.days) : by === 'month' ? arr(data.months) : arr(data.shops);
  const first = by === 'day'
    ? { key: 'date', label: 'Day', render: r => h('span', { class: 'num', text: ymdLabel(r.date) }) }
    : by === 'month' ? { key: 'month', label: 'Month' } : { key: 'shop_name', label: 'Shop' };
  const table = dataTable({
    caption: 'Earnings and costs',
    rowKey: r => r.date || r.month || r.shop_id || r.shop_name,
    columns: [
      first,
      { key: 'orders', label: 'Orders', num: true, render: r => int(r.orders) },
      { key: 'income', label: 'Income', num: true, render: r => rs(r.income) },
      { key: 'costs', label: 'Costs', num: true, render: r => rs(r.costs) },
      { key: 'net', label: 'Net', num: true, render: r => h('span', { class: Number(r.net) < 0 ? 'neg' : '', text: rs(r.net) }) },
    ],
    initialSort: by === 'shop' ? { key: 'net', dir: -1 } : { key: first.key, dir: -1 },
  });
  table.setRows(rows);
  clear(els.rows, h('div', { class: 'section-head' }, h('h3', { id: 'earn-rows', text: by === 'day' ? 'Per day' : by === 'month' ? 'Per month' : 'Per shop' })),
    rows.length ? table.el : emptyState('Nothing in this range.', 'Pick a wider range or another shop.'));
}

function drawSuggestions(rows) {
  const table = dataTable({
    caption: 'Suggested subscription price per shop',
    rowKey: r => r.shop_id,
    columns: [
      { key: 'shop_name', label: 'Shop' },
      { key: 'plan', label: 'Plan', render: r => PLAN[r.plan]?.label || r.plan },
      { key: 'avg_whatsapp_paise', label: 'WhatsApp a month', num: true, render: r => rs(r.avg_whatsapp_paise) },
      { key: 'suggested_paise', label: 'Suggested', num: true, render: r => rs(r.suggested_paise) },
      { key: 'current_paise', label: 'Current', num: true, render: r => (r.current_paise === null || r.current_paise === undefined ? '' : rs(r.current_paise)) },
    ],
    initialSort: { key: 'shop_name', dir: 1 },
  });
  table.setRows(rows);
  const first = rows[0];
  const how = first ? `(average WhatsApp cost of the last 3 months + ${rs(first.infra_share_paise)} infrastructure) × (1 + ${pct(first.margin_percent)} margin), rounded up to the rupee. A suggestion only.` : '';
  clear(state.reportEls.suggest,
    h('div', { class: 'section-head' }, h('h3', { id: 'earn-sug', text: 'Subscription price suggestion' })),
    h('p', { class: 'hint', text: how }),
    rows.length ? table.el : h('p', { class: 'empty', text: 'No visible shops.' }));
}

// ── Plans ──

async function drawPlans() {
  let rows, settings;
  try {
    [rows, settings] = await Promise.all([api('/billing/shops'), api('/billing/settings')]);
  } catch (err) {
    if (alive()) clear(body, errorState(err.message || "Couldn't load the plans.", drawPlans));
    return;
  }
  if (!alive()) return;
  rows = arr(rows);
  const table = dataTable({
    caption: 'Shop plans',
    onOpen: s => openPlan(s, settings),
    openLabel: s => `Edit the plan of ${s.name}`,
    columns: [
      { key: 'name', label: 'Shop', primary: true, render: s => h('span', { class: 'cell-main' }, h('strong', { text: s.name }),
        s.status === 'hidden' ? h('span', { class: 'muted', text: 'Hidden' }) : null) },
      { key: 'plan', label: 'Plan', render: s => PLAN[s.plan]?.label || s.plan },
      { key: 'next', label: 'After trial', value: s => s.trial_ends_on || '', render: s => planNext(s) },
      { key: 'own', label: 'Own prices', value: s => Object.keys(s.pricing_override || {}).length, render: s => {
        const n = Object.keys(s.pricing_override || {}).length;
        return n ? plural(n, 'own value') : h('span', { class: 'muted', text: 'Defaults' });
      } },
      { key: 'subscription_monthly_paise', label: 'Monthly', num: true, value: s => s.subscription_monthly_paise ?? -1,
        render: s => (s.subscription_monthly_paise === null ? '' : rs(s.subscription_monthly_paise)) },
      { key: 'billing', label: 'Billing', value: s => s.unpaid_periods, render: s => (s.latest_period
        ? dot(PERIOD_TONE[s.latest_period.status], s.unpaid_periods > 1 ? `${s.unpaid_periods} unpaid` : PERIOD_LABEL[s.latest_period.status])
        : '') },
    ],
    initialSort: { key: 'name', dir: 1 },
  });
  table.setRows(rows);
  clear(body,
    h('p', { class: 'lead', text: 'A plan change starts today and reaches new orders only. A trial moves to the plan chosen for "After trial" the day after it ends.' }),
    table.el);
  const focus = rows.find(s => s.id === state.focusShop);
  if (focus) { state.focusShop = ''; openPlan(focus, settings); }
}

function planNext(s) {
  if (s.plan !== 'trial') return '';
  const when = !s.trial_ends_on ? 'no end date'
    : `${s.trial_ends_on < todayIST() ? 'ended' : 'ends'} ${ymdLabel(s.trial_ends_on)}`;
  if (s.switch_blocked) return h('span', { class: 'cell-main' }, dot('late', when), h('span', { class: 'muted', text: s.switch_blocked }));
  return h('span', { class: 'cell-main' }, PLAN[s.next_plan]?.label || 'Not chosen', h('span', { class: 'muted', text: when }));
}

// Fields a shop may override: [key, label, kind, unit]
const FEE_FIELDS = [
  ['student_fee_enabled', 'Student fee', 'bool'],
  ['cover_gateway', 'Student covers Razorpay fee', 'bool'],
  ['extra_percent', 'Extra fee', 'pct'],
  ['flat_fee_paise', 'Flat fee per order', 'paise'],
  ['fee_cap_enabled', 'Fee cap', 'bool'],
  ['max_total_fee_percent', 'Fee cap, % of items', 'pct'],
  ['commission_enabled', 'Vendor commission', 'bool'],
  ['commission_percent', 'Commission, % of items', 'pct'],
  ['commission_flat_paise', 'Commission per order', 'paise'],
  ['cut_enabled', 'Overall cut', 'bool'],
  ['cut_percent', 'Cut, % of full amount', 'pct'],
];

const showValue = (kind, v) => (kind === 'bool' ? (v ? 'On' : 'Off') : kind === 'paise' ? rs(v) : pct(v));

function overrideInput(key, label, kind, defaults, own) {
  const def = showValue(kind, defaults[key]);
  if (kind === 'bool') {
    const f = selectField(label, [
      { value: '', label: `Default (${def})` }, { value: 'on', label: 'On' }, { value: 'off', label: 'Off' },
    ], own === undefined ? '' : own ? 'on' : 'off');
    return { el: f.el, input: f.select, read: () => (f.select.value === '' ? undefined : f.select.value === 'on') };
  }
  const value = own === undefined ? '' : kind === 'paise' ? (Number(own) / 100).toFixed(2) : String(Number(own));
  const f = field(`${label}${kind === 'pct' ? ' (%)' : ' (₹)'}`, { value, inputmode: 'decimal', placeholder: `Default ${def}` });
  return {
    el: f.el, input: f.input, setError: f.setError,
    read: () => {
      const t = f.input.value.trim().replace(/[%₹,\s]/g, '');
      if (!t) return undefined;
      if (!/^\d+(\.\d{1,2})?$/.test(t)) return NaN;
      return kind === 'paise' ? Math.round(Number(t) * 100) : t;
    },
  };
}

function openPlan(shop, settings) {
  const defaults = settings?.defaults || {};
  const own = shop.pricing_override || {};
  const name = `plan-${shop.id.slice(0, 8)}`;
  const planInputs = [];
  const planSet = h('fieldset', { class: 'radios' }, h('legend', { class: 'label', text: 'Plan' }),
    Object.entries(PLAN).map(([key, p]) => {
      const input = h('input', { type: 'radio', name, value: key, checked: key === shop.plan, class: 'check' });
      planInputs.push(input);
      return h('label', { class: 'radio' }, input, h('span', { class: 'grow' }, h('strong', { text: p.label }), h('span', { class: 'hint', text: p.help })));
    }));
  const plan = () => planInputs.find(i => i.checked)?.value || shop.plan;
  const trialEnds = field('Trial ends on', { value: shop.trial_ends_on || '', type: 'date', hint: 'Last day of the trial. Overview warns you 7 days before.' });
  const next = selectField('After the trial', [
    { value: '', label: 'Not chosen yet' }, { value: 'commission', label: 'Commission' }, { value: 'subscription', label: 'Subscription' },
  ], shop.next_plan || '');
  const trialBox = h('div', { class: 'sheet-stack' }, trialEnds.el, next.el);
  const monthly = field('Monthly subscription (₹)', {
    value: shop.subscription_monthly_paise === null ? '' : (shop.subscription_monthly_paise / 100).toFixed(2), inputmode: 'decimal',
    hint: 'A new amount reaches the next billing period, not one already created.',
  });
  const inputs = FEE_FIELDS.map(([key, label, kind]) => ({ key, kind, ...overrideInput(key, label, kind, defaults, own[key]) }));
  const preview = h('div', { class: 'earn-preview', 'aria-live': 'polite' });

  const syncPlan = () => { trialBox.hidden = plan() !== 'trial'; refreshPreview(); };
  planInputs.forEach(i => i.addEventListener('change', syncPlan));

  const draft = () => {
    const out = {};
    for (const i of inputs) {
      const v = i.read();
      if (v !== undefined) out[i.key] = v;
    }
    return out;
  };
  let previewSeq = 0;
  async function refreshPreview() {
    const d = draft();
    if (Object.values(d).some(v => Number.isNaN(v))) return;
    const seq = ++previewSeq;
    try {
      const q = await post('/billing/calculate', { plan: plan(), amount: '100', shop_id: shop.id, draft: d });
      if (seq !== previewSeq) return;
      clear(preview, h('p', { class: q.loss ? 'banner banner-error' : 'hint' },
        q.loss ? icon('alert') : null,
        h('span', { class: 'grow', text: `On a ₹100 order: student pays ${rs(q.total_paise)}, shop gets ${rs(q.shop_payout_paise)}, platform keeps ${rs(q.platform_net_paise)}.${q.loss ? ' The platform loses money on this order.' : ''}` })));
    } catch (err) {
      if (seq === previewSeq) clear(preview, h('p', { class: 'error-text', text: err.message }));
    }
  }
  inputs.forEach(i => i.input.addEventListener('change', refreshPreview));

  const save = h('button', { type: 'submit', class: 'btn btn-primary', text: 'Save plan' });
  const cancel = h('button', { type: 'button', class: 'btn btn-secondary', text: 'Cancel' });
  const form = h('form', { class: 'sheet-form', novalidate: true },
    planSet, trialBox, monthly.el,
    h('section', { class: 'sheet-section', 'aria-labelledby': `own-${shop.id}` },
      h('div', { class: 'section-head' }, h('h3', { id: `own-${shop.id}`, text: 'Own prices for this shop' })),
      h('p', { class: 'hint', text: 'Empty or "Default" follows the platform default on the Pricing tab. Commission and cut only apply on the Commission plan.' }),
      inputs.map(i => i.el)),
    preview);
  const s = sheet({ title: shop.name, body: form, footer: [cancel, save] });
  cancel.addEventListener('click', s.close);
  save.addEventListener('click', () => form.requestSubmit());
  syncPlan();

  form.addEventListener('submit', e => {
    e.preventDefault();
    if (save.disabled) return;
    let bad = false;
    for (const i of inputs) {
      const v = i.read();
      if (i.setError) i.setError(Number.isNaN(v) ? 'Use a number with at most 2 decimals, or leave it empty.' : '');
      bad = bad || Number.isNaN(v);
    }
    const m = monthly.input.value.trim().replace(/[₹,\s]/g, '');
    const monthlyOk = !m || /^\d+(\.\d{1,2})?$/.test(m);
    monthly.setError(monthlyOk ? '' : 'Use rupees, like 499 or 499.50.');
    if (bad || !monthlyOk) return;

    const changes = {};
    if (plan() !== shop.plan) changes.plan = plan();
    if (plan() === 'trial') {
      if ((trialEnds.input.value || null) !== (shop.trial_ends_on || null)) changes.trial_ends_on = trialEnds.input.value || null;
      if ((next.select.value || null) !== (shop.next_plan || null)) changes.next_plan = next.select.value || null;
    }
    const monthlyPaise = m ? Math.round(Number(m) * 100) : null;
    if (monthlyPaise !== shop.subscription_monthly_paise) changes.subscription_monthly_paise = monthlyPaise;
    const d = draft();
    if (JSON.stringify(normalize(d)) !== JSON.stringify(normalize(own))) changes.pricing_override = Object.keys(d).length ? d : null;
    if (!Object.keys(changes).length) { s.close(); return; }
    busy(save, async () => {
      try {
        await put(`/billing/shops/${shop.id}`, changes);
        s.close();
        toast(`${shop.name}: plan saved`);
        if (alive()) drawPlans();
      } catch (err) {
        toastError(err);
      }
    });
  });
}

/** Compare overrides by value: "7.50" and "7.5" are the same. */
function normalize(o) {
  return Object.fromEntries(Object.entries(o || {}).sort().map(([k, v]) => [k, typeof v === 'string' ? Number(v) : v]));
}

// ── Subscriptions ──

async function drawSubscriptions() {
  const shopSlot = h('div', { class: 'tb-field' });
  const status = filterSelect('Status', [
    { value: '', label: 'All' }, { value: 'overdue', label: 'Overdue' }, { value: 'due', label: 'Due' }, { value: 'paid', label: 'Paid' },
  ], state.period, v => { state.period = v; loadPeriods(); });
  const list = h('div');
  state.periodList = list;
  if (state.focusShop) state.shopId = state.focusShop;
  clear(body, h('div', { class: 'toolbar' }, shopSlot, status.el),
    h('p', { class: 'lead', text: 'A period is due on its first day and turns overdue after the grace days on the Pricing tab. Nothing is paused automatically.' }),
    list);
  shopOptions('All shops').then(opts => {
    if (!alive()) return;
    shopSlot.replaceWith(filterSelect('Shop', opts, state.shopId, v => { state.shopId = v; loadPeriods(); }).el);
  }).catch(() => shopSlot.remove());
  loadPeriods();
}

async function loadPeriods() {
  const list = state.periodList;
  clear(list, skeleton(1, 120));
  let rows;
  try {
    rows = arr(await api(`/billing/subscriptions${qs({ shop_id: state.shopId, status: state.period })}`));
  } catch (err) {
    if (alive()) clear(list, errorState(err.message || "Couldn't load billing periods.", loadPeriods));
    return;
  }
  if (!alive()) return;
  const table = dataTable({
    caption: 'Subscription billing periods',
    columns: [
      { key: 'shop_name', label: 'Shop', primary: true, render: p => h('strong', { text: p.shop_name }) },
      { key: 'period_start', label: 'Period', render: p => h('span', { class: 'num', text: `${ymdLabel(p.period_start)} to ${ymdLabel(p.period_end)}` }) },
      { key: 'amount_paise', label: 'Amount', num: true, render: p => rs(p.amount_paise) },
      { key: 'status', label: 'Status', render: p => h('span', { class: 'cell-main' }, dot(PERIOD_TONE[p.status], PERIOD_LABEL[p.status]),
        p.status === 'paid' ? h('span', { class: 'muted', text: `${p.paid_via === 'link' ? 'Razorpay link' : 'By hand'}, ${dateTime(p.paid_at)}` }) : null,
        p.note ? h('span', { class: 'muted', text: p.note }) : null) },
      { key: 'actions', label: 'Actions', sortable: false, cls: 'c-actions', render: p => periodActions(p) },
    ],
    initialSort: { key: 'period_start', dir: -1 },
    empty: () => emptyState('No billing periods.', 'Shops on the Subscription plan get one each month.'),
  });
  table.setRows(rows);
  clear(list, table.el);
}

function periodActions(p) {
  if (p.status === 'paid') return '';
  const link = h('button', { type: 'button', class: 'btn btn-secondary btn-sm', text: p.payment_link_url ? 'Show payment link' : 'Send payment link' });
  const paid = h('button', { type: 'button', class: 'btn btn-secondary btn-sm', text: 'Mark paid' });
  link.addEventListener('click', () => busy(link, async () => {
    try {
      const saved = await post(`/billing/subscriptions/${p.id}/payment-link`);
      showLink(saved);
      loadPeriods();
    } catch (err) { toastError(err, "Couldn't create the link."); }
  }));
  paid.addEventListener('click', () => openMarkPaid(p));
  return h('div', { class: 'row-actions' }, link, paid);
}

function showLink(p) {
  const url = p.payment_link_url;
  const copy = h('button', { type: 'button', class: 'btn btn-primary' }, icon('copy'), h('span', { text: 'Copy link' }));
  const done = h('button', { type: 'button', class: 'btn btn-secondary', text: 'Done' });
  const s = sheet({
    title: `Payment link for ${p.shop_name}`,
    body: h('div', { class: 'sheet-stack' },
      h('p', { text: `${rs(p.amount_paise)} for ${ymdLabel(p.period_start)} to ${ymdLabel(p.period_end)}. Send it to the shop owner on WhatsApp or by email. The period turns paid when Razorpay confirms the payment.` }),
      h('p', { class: 'mono earn-url', text: url })),
    footer: [done, copy],
  });
  done.addEventListener('click', s.close);
  copy.addEventListener('click', async () => toast(await copyText(url) ? 'Link copied' : "Couldn't copy. Select the link and copy it by hand."));
}

function openMarkPaid(p) {
  const note = field('Note', { max: 200, placeholder: 'UPI reference, cash, cheque number…', hint: 'Saved with the payment in the audit log.' });
  const save = h('button', { type: 'submit', class: 'btn btn-primary', text: 'Mark paid' });
  const cancel = h('button', { type: 'button', class: 'btn btn-secondary', text: 'Cancel' });
  const form = h('form', { class: 'sheet-form', novalidate: true },
    h('p', { text: `${p.shop_name} paid ${rs(p.amount_paise)} for ${ymdLabel(p.period_start)} to ${ymdLabel(p.period_end)}.` }), note.el);
  const s = sheet({ title: 'Mark paid', body: form, footer: [cancel, save], initialFocus: note.input });
  cancel.addEventListener('click', s.close);
  save.addEventListener('click', () => form.requestSubmit());
  form.addEventListener('submit', e => {
    e.preventDefault();
    const text = note.input.value.trim();
    note.setError(text ? '' : 'Add a note, like the UPI reference.');
    if (!text || save.disabled) return;
    busy(save, async () => {
      try {
        await post(`/billing/subscriptions/${p.id}/mark-paid`, { note: text });
        s.close();
        toast('Marked paid');
        if (alive()) loadPeriods();
      } catch (err) { toastError(err); }
    });
  });
}

// ── Pricing: defaults and costs ──

async function drawPricing() {
  let settings;
  try {
    settings = await api('/billing/settings');
  } catch (err) {
    if (alive()) clear(body, errorState(err.message || "Couldn't load the prices.", drawPricing));
    return;
  }
  if (!alive()) return;
  clear(body,
    h('div', { class: 'banner', role: 'note' }, icon('alert'),
      h('p', { class: 'grow', text: 'Changes reach new orders and new billing periods only. Orders already placed keep the prices they were placed with.' })),
    defaultsForm(settings.defaults || {}),
    costsForm(settings.costs || {}, settings));
}

function switchRow(title, text, checked, onChange) {
  return h('div', { class: 'panel-row panel-row-inline' },
    h('div', { class: 'txt' }, h('strong', { text: title }), h('span', { text })),
    toggleSwitch(checked, title, onChange, { hideLabel: true }));
}

function numField(label, value, kind, hint) {
  const shown = kind === 'paise' ? (Number(value || 0) / 100).toFixed(2) : String(Number(value || 0));
  const f = field(`${label} ${kind === 'paise' ? '(₹)' : kind === 'pct' ? '(%)' : ''}`.trim(), { value: shown, inputmode: kind === 'int' ? 'numeric' : 'decimal', hint });
  f.read = () => {
    const t = f.input.value.trim().replace(/[%₹,\s]/g, '');
    const ok = kind === 'int' ? /^\d{1,3}$/.test(t) : /^\d+(\.\d{1,2})?$/.test(t);
    f.setError(ok ? '' : kind === 'int' ? 'Use a whole number.' : 'Use a number with at most 2 decimals.');
    if (!ok) return NaN;
    return kind === 'paise' ? Math.round(Number(t) * 100) : kind === 'int' ? Number(t) : t;
  };
  return f;
}

function defaultsForm(d) {
  const v = { ...d };
  const nums = {
    extra_percent: numField('Extra fee', d.extra_percent, 'pct', 'Percent of the item total, added to the student fee.'),
    flat_fee_paise: numField('Flat fee per order', d.flat_fee_paise, 'paise'),
    max_total_fee_percent: numField('Fee cap', d.max_total_fee_percent, 'pct', 'The whole student fee never goes above this percent of the items.'),
    commission_percent: numField('Commission', d.commission_percent, 'pct', 'Percent of the item total, taken from the shop payout.'),
    commission_flat_paise: numField('Commission per order', d.commission_flat_paise, 'paise'),
    cut_percent: numField('Overall cut', d.cut_percent, 'pct', 'Percent of the full amount the student pays, taken from the shop payout.'),
  };
  const sw = (key, title, text) => switchRow(title, text, !!d[key], on => { v[key] = on; });
  const save = h('button', { type: 'submit', class: 'btn btn-primary', text: 'Save defaults' });
  const form = h('form', { class: 'adm-stack', novalidate: true, 'aria-labelledby': 'pr-def' },
    h('div', { class: 'section-head' }, h('h3', { id: 'pr-def', text: 'Default prices' }),
      h('span', { class: 'meta', text: 'Every shop without its own value' })),
    h('div', { class: 'panel' },
      h('div', { class: 'panel-row' }, h('h4', { class: 'earn-h4', text: 'Student fee' })),
      sw('student_fee_enabled', 'Charge a student fee', 'Off: the student pays the item total only and the platform pays Razorpay.'),
      sw('cover_gateway', 'Student covers the Razorpay fee', 'Grosses the amount up so the shop and platform never pay the gateway.'),
      h('div', { class: 'panel-row earn-grid' }, nums.extra_percent.el, nums.flat_fee_paise.el),
      sw('fee_cap_enabled', 'Cap the student fee', 'Keeps the fee fair on large orders.'),
      h('div', { class: 'panel-row earn-grid' }, nums.max_total_fee_percent.el)),
    h('div', { class: 'panel' },
      h('div', { class: 'panel-row' }, h('h4', { class: 'earn-h4', text: 'Commission plan only' })),
      sw('commission_enabled', 'Vendor commission', 'Taken from the shop payout.'),
      h('div', { class: 'panel-row earn-grid' }, nums.commission_percent.el, nums.commission_flat_paise.el),
      sw('cut_enabled', 'Overall cut', 'A percent of the full order amount, taken from the shop payout.'),
      h('div', { class: 'panel-row earn-grid' }, nums.cut_percent.el)),
    h('div', { class: 'row' }, save));
  form.addEventListener('submit', e => {
    e.preventDefault();
    if (save.disabled) return;
    const values = Object.fromEntries(Object.entries(nums).map(([k, f]) => [k, f.read()]));
    if (Object.values(values).some(x => Number.isNaN(x))) return;
    busy(save, async () => {
      try {
        await put('/billing/defaults', { ...v, ...values });
        toast('Default prices saved. New orders use them.');
      } catch (err) { toastError(err); }
    });
  });
  return form;
}

function costsForm(c, settings) {
  const nums = {
    gateway_fee_percent: numField('Razorpay fee', c.gateway_fee_percent, 'pct', 'Including GST, for example 2.36.'),
    route_transfer_fee_paise: numField('Route fee per transfer', c.route_transfer_fee_paise, 'paise',
      settings.route_enabled ? 'Route is on: added to the student fee of orders that transfer to a shop.' : 'Route is off: not charged until it is turned on.'),
    wa_rate_service_paise: numField('WhatsApp reply in 24h window', c.wa_rate_service_paise, 'paise', 'Service messages. Usually free.'),
    wa_rate_utility_paise: numField('WhatsApp utility template', c.wa_rate_utility_paise, 'paise', 'Per message outside the 24-hour window.'),
    infra_share_paise: numField('Hosting share per shop a month', c.infra_share_paise, 'paise'),
    margin_percent: numField('Margin on subscriptions', c.margin_percent, 'pct'),
    subscription_grace_days: numField('Grace days before overdue', c.subscription_grace_days, 'int'),
  };
  const save = h('button', { type: 'submit', class: 'btn btn-primary', text: 'Save costs' });
  const form = h('form', { class: 'adm-stack', novalidate: true, 'aria-labelledby': 'pr-cost' },
    h('div', { class: 'section-head' }, h('h3', { id: 'pr-cost', text: 'Platform costs' })),
    h('div', { class: 'panel' },
      h('div', { class: 'panel-row earn-grid' }, nums.gateway_fee_percent.el, nums.route_transfer_fee_paise.el),
      h('div', { class: 'panel-row earn-grid' }, nums.wa_rate_service_paise.el, nums.wa_rate_utility_paise.el),
      h('div', { class: 'panel-row earn-grid' }, nums.infra_share_paise.el, nums.margin_percent.el, nums.subscription_grace_days.el),
      h('div', { class: 'panel-row panel-row-inline' },
        h('div', { class: 'txt' }, h('strong', null, dot(settings.email_alerts ? 'ready' : 'off', settings.email_alerts ? 'Email alerts on' : 'Email alerts off')),
          h('span', { text: 'Set by SMTP_HOST and ADMIN_ALERT_EMAIL on the server. WhatsApp alerts are sent as well.' })))),
    h('div', { class: 'row' }, save));
  form.addEventListener('submit', e => {
    e.preventDefault();
    if (save.disabled) return;
    const values = Object.fromEntries(Object.entries(nums).map(([k, f]) => [k, f.read()]));
    if (Object.values(values).some(x => Number.isNaN(x))) return;
    busy(save, async () => {
      try {
        await put('/billing/costs', values);
        toast('Costs saved');
      } catch (err) { toastError(err); }
    });
  });
  return form;
}

// ── Calculator ──

function drawCalculator() {
  const calc = { plan: 'commission', amount: '100', shopId: '', route: '' };
  const planSeg = segmented(Object.entries(PLAN).map(([value, p]) => ({ value, label: p.label })), calc.plan,
    v => { calc.plan = v; run(); }, 'Plan');
  const amount = field('Item total (₹)', { value: calc.amount, inputmode: 'decimal' });
  amount.input.addEventListener('input', () => { calc.amount = amount.input.value; run(); });
  const shopSlot = h('div', { class: 'tb-field' });
  const route = filterSelect('Route transfer', [
    { value: '', label: 'As set now' }, { value: 'on', label: 'With transfer' }, { value: 'off', label: 'Without' },
  ], '', v => { calc.route = v; run(); });
  const out = h('div', { class: 'earn-calc-out', 'aria-live': 'polite' });
  clear(body,
    h('div', { class: 'panel' }, h('div', { class: 'panel-row' },
      h('div', { class: 'label', text: 'Plan' }), planSeg,
      h('div', { class: 'toolbar' }, h('div', { class: 'tb-field' }, amount.el), shopSlot, route.el))),
    out);
  shopOptions('Platform defaults').then(opts => {
    if (!alive()) return;
    shopSlot.replaceWith(filterSelect('Prices of', opts, calc.shopId, v => { calc.shopId = v; run(); }).el);
  }).catch(() => shopSlot.remove());

  let seq = 0;
  let timer = null;
  function run() {
    clearTimeout(timer);
    timer = setTimeout(go, 150);
  }
  async function go() {
    const t = String(calc.amount).trim().replace(/[₹,\s]/g, '');
    if (!/^\d+(\.\d{1,2})?$/.test(t)) { amount.setError('Use rupees, like 100 or 249.50.'); return; }
    amount.setError('');
    const mine = ++seq;
    try {
      const q = await post('/billing/calculate', { plan: calc.plan, amount: t, shop_id: calc.shopId || null,
        route: calc.route === '' ? null : calc.route === 'on' });
      if (mine !== seq || !alive()) return;
      const row = (label, paise, cls) => h('div', { class: `earn-line ${cls || ''}` }, h('dt', { text: label }), h('dd', { text: rs(paise) }));
      clear(out,
        q.loss ? h('div', { class: 'banner banner-error', role: 'alert' }, icon('alert'),
          h('p', { class: 'grow', text: `The platform loses ${rs(-q.platform_net_paise)} on this order. Turn on the student fee or raise a fee.` })) : null,
        h('div', { class: 'figures' },
          h('div', { class: 'figure' }, h('span', { text: 'Student pays' }), h('strong', { text: rs(q.total_paise) })),
          h('div', { class: 'figure' }, h('span', { text: 'Razorpay takes' }), h('strong', { text: rs(q.razorpay_takes_paise) })),
          h('div', { class: 'figure' }, h('span', { text: 'Shop gets' }), h('strong', { text: rs(q.shop_payout_paise) })),
          h('div', { class: 'figure' }, h('span', { text: 'Platform keeps' }), h('strong', { class: q.loss ? 'neg' : '', text: rs(q.platform_net_paise) }))),
        h('section', { class: 'panel earn-panel', 'aria-label': 'Breakdown' }, h('dl', null,
          row('Items', q.items_total_paise), row('Student fee', q.student_fee_paise),
          row('Razorpay fee (estimate)', q.gateway_fee_estimate_paise), row('Route transfer fee', q.transfer_fee_estimate_paise),
          row('Vendor commission', q.vendor_commission_paise), row('Overall cut', q.overall_cut_paise),
          row('Platform keeps', q.platform_net_paise, q.loss ? 'neg' : ''))));
    } catch (err) {
      if (mine === seq && alive()) clear(out, h('p', { class: 'error-text', role: 'alert', text: err.message }));
    }
  }
  go();
}
