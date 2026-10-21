// Shops (dashboards v6): filter chips with counts, search, a table with the shop's initials, area,
// status, open right now (the bot's own test), today's hours, its logins, plan and the last 30 days;
// a row menu; ticking rows shows a floating bar (Set hours, Change status, Export CSV, Clear).
// A row opens the edit sheet (fields + read-only opening hours).
import { api, post, patch } from './api.js';
import { h, icon, clear, money, plural, hhmm12, sheet, field, toggleSwitch, toast, toastError, busy, errorState, emptyState } from '/dashboard/ui.js';
import { viewHead, dataTable, searchBox, loadingRows, int, WEEKDAYS } from './util.js';
import { getShops, getAreas, forgetShops } from './store.js';

const PLAN_LABEL = { trial: 'Trial', commission: 'Commission', subscription: 'Subscription' };

const STATUS = {
  onboarded: { label: 'Onboarded', tone: 'ready', pill: 'pill-ok', help: 'Everyone sees it in WhatsApp and can order.' },
  demo: { label: 'Demo', tone: 'preparing', pill: 'pill-warn', help: 'Only the demo test phones see it. Use this while setting up.' },
  hidden: { label: 'Hidden', tone: 'off', pill: '', help: 'Nobody sees it. No new orders.' },
};
const ACCOUNT_RE = /^acc_[A-Za-z0-9]{14}$/;

const noLogin = s => Number(s.staff_count) === 0 && s.status !== 'hidden';
const FILTERS = [
  { value: 'all', label: 'All', test: () => true },
  { value: 'open', label: 'Open now', test: s => s.open_now === true },
  { value: 'nologin', label: 'No login', test: noLogin },
  { value: 'nohours', label: 'No hours', test: s => s.hours_configured === false },
  { value: 'onboarded', label: 'Onboarded', test: s => s.status === 'onboarded' },
  { value: 'demo', label: 'Demo', test: s => s.status === 'demo' },
  { value: 'hidden', label: 'Hidden', test: s => s.status === 'hidden' },
];

const state = { shops: [], query: '', filter: 'all', selected: new Set() };
let table = null;
let bulkBar = null;
let chipsEl = null;
let subEl = null;
let hostEl = null;

export async function render(host, params = {}) {
  hostEl = host;
  if (params.filter && FILTERS.some(f => f.value === params.filter)) state.filter = params.filter;
  state.selected.clear();
  const search = searchBox('Search shops', state.query, v => { state.query = v; applyFilter(); }, 'Search shop or area');
  const addBtn = h('button', { type: 'button', class: 'btn btn-primary', onclick: openCreate }, icon('plus'), h('span', { text: 'Add shop' }));
  // Ticked shops, or else every shop the current filter and search show (the sheet names them first)
  const hoursBtn = h('button', {
    type: 'button', class: 'btn btn-secondary',
    onclick: () => openHours(state.selected.size ? [...state.selected] : shown().map(s => s.id)),
  }, icon('clock', 'ico-sm'), h('span', { text: 'Set hours in bulk' }));
  const count = h('p', { class: 'tb-count', 'aria-live': 'polite' });
  chipsEl = h('div', { class: 'filter-chips', role: 'group', 'aria-label': 'Show' });
  subEl = h('span', { class: 'adm-sub' });

  table = dataTable({
    caption: 'Shops',
    columns: [
      { key: 'name', label: 'Shop', primary: true, render: s => h('span', { class: 'shop-cell' },
        h('span', { class: 'tile', dataset: { hue: hue(s.name) }, 'aria-hidden': 'true', text: initials(s.name) }),
        h('strong', { text: s.name, title: s.name })) },
      { key: 'area', label: 'Area', value: s => [s.area_name, s.sub_area_name].filter(Boolean).join(' · '),
        render: s => h('span', { class: 'cell-main' }, h('span', { class: 'strong', text: s.area_name || 'Unassigned' }),
          s.sub_area_name ? h('span', { class: 'muted', text: s.sub_area_name }) : null) },
      { key: 'status', label: 'Status', value: s => s.status, render: s => h('span', { class: 'cell-main' },
        h('span', { class: `pill ${STATUS[s.status]?.pill ?? ''}`, text: (STATUS[s.status]?.label || s.status || 'Unknown').toUpperCase() }),
        s.is_accepting_orders === false ? h('span', { class: 'muted', text: 'Not taking orders' }) : null) },
      { key: 'open_now', label: 'Now', value: s => (s.open_now ? 1 : 0), render: s => (s.open_now === undefined ? null
        : h('span', { class: 'now', dataset: { open: String(!!s.open_now) } }, s.open_now ? 'Open' : 'Closed')) },
      { key: 'hours_today', label: 'Hours', value: s => s.hours_today || '', render: s => (s.hours_configured === false
        ? h('span', { class: 'bad', text: 'Not set' }) : h('span', { class: 'strong', text: s.hours_today || '–' })) },
      { key: 'logins', label: 'Login', value: s => (s.logins || [])[0] || '', render: s => (noLogin(s)
        ? h('span', { class: 'bad', text: 'No login' })
        : loginText(s) && h('span', { class: 'strong', text: loginText(s) })) },
      { key: 'plan', label: 'Plan', value: s => s.plan, render: s => PLAN_LABEL[s.plan] || s.plan || '' },
      { key: 'orders_30d', label: '30-day orders', num: true, value: s => Number(s.orders_30d ?? 0), render: s => int(s.orders_30d) },
      { key: 'revenue_30d', label: 'Revenue', num: true, value: s => Number(s.revenue_30d ?? 0), render: s => money(s.revenue_30d) },
      { key: 'menu', label: 'Actions', sortable: false, hideLabel: true, cls: 'c-actions', render: s => h('button', {
        type: 'button', class: 'icon-btn', 'aria-label': `More for ${s.name}`, onclick: () => rowMenu(s),
      }, icon('more')) },
    ],
    initialSort: { key: 'name', dir: 1 },
    onOpen: openEdit,
    openLabel: s => `Edit ${s.name}`,
    selection: { set: state.selected, onChange: syncBulk, label: s => s.name },
    empty: () => (state.shops.length
      ? emptyState('No shops match.', 'Clear the search or pick another filter.')
      : emptyState('No shops yet.', 'Add the first shop to start taking orders.', h('button', { type: 'button', class: 'btn btn-primary', onclick: openCreate, text: 'Add shop' }))),
  });

  bulkBar = h('div', { class: 'bulkbar', hidden: true, role: 'region', 'aria-label': 'Selected shops' });
  const body = h('div', { class: 'adm-stack' }, loadingRows());
  const head = viewHead('Shops', hoursBtn, addBtn);
  const titleBox = h('div', { class: 'adm-title' });
  head.querySelector('h2').replaceWith(titleBox);
  titleBox.append(h('h2', { id: 'view-title', text: 'Shops' }), subEl);
  clear(host,
    head,
    h('div', { class: 'toolbar toolbar-chips' }, chipsEl, search.el, count),
    body, bulkBar);
  state.countEl = count;

  try {
    state.shops = await getShops(true);
  } catch (err) {
    if (host.isConnected) clear(body, errorState(err.message || "Couldn't load shops.", () => render(host, params)));
    return;
  }
  if (!host.isConnected) return;
  clear(body, table.el);
  applyFilter();
  if (params.open) {
    const shop = state.shops.find(s => String(s.id) === params.open);
    if (shop) openEdit(shop);
  }
}

function initials(name) {
  const words = String(name || '').replace(/[^\p{L}\p{N} ]/gu, ' ').split(/\s+/).filter(Boolean);
  return ((words[0]?.[0] || '') + (words[1]?.[0] || words[0]?.[1] || '')).toUpperCase() || '?';
}

/** One of four warm tile tints, the same for a name every time. */
function hue(name) {
  let n = 0;
  for (const ch of String(name || '')) n = (n * 31 + ch.codePointAt(0)) % 997;
  return String(n % 4);
}

function loginText(s) {
  const list = s.logins || [];
  if (!list.length) return Number(s.staff_count) ? int(s.staff_count) : null;
  return list.length > 1 ? `${list[0]} +${list.length - 1}` : list[0];
}

function shown() {
  const q = state.query.trim().toLowerCase();
  const test = FILTERS.find(f => f.value === state.filter)?.test || (() => true);
  return state.shops.filter(s => test(s) && (!q || [s.name, s.area_name, s.sub_area_name].some(v => String(v || '').toLowerCase().includes(q))));
}

function renderChips() {
  clear(chipsEl, FILTERS.map(f => h('button', {
    type: 'button', class: 'fchip', 'aria-pressed': String(state.filter === f.value),
    onclick: () => { state.filter = f.value; applyFilter(); },
  }, f.label, h('span', { class: 'fchip-n num', text: int(state.shops.filter(f.test).length) }))));
}

function applyFilter() {
  if (!table) return;
  const rows = shown();
  table.setRows(rows);
  renderChips();
  const open = state.shops.filter(s => s.open_now).length;
  subEl.textContent = `${plural(state.shops.length, 'shop')} · ${int(open)} open right now`;
  if (state.countEl) state.countEl.textContent = rows.length === state.shops.length ? '' : `${rows.length} of ${state.shops.length} shops`;
}

function selectedShops() {
  return state.shops.filter(s => state.selected.has(s.id));
}

function syncBulk() {
  const n = state.selected.size;
  bulkBar.hidden = n === 0;
  hostEl?.classList.toggle('has-bulk', n > 0);
  if (!n) return;
  clear(bulkBar,
    h('span', { class: 'bulk-n num', text: `${n} selected` }),
    h('span', { class: 'bulk-sep', 'aria-hidden': 'true' }),
    h('button', { type: 'button', class: 'btn btn-sm bulk-btn', onclick: () => openHours([...state.selected]) },
      icon('clock', 'ico-sm'), h('span', { text: 'Set hours' })),
    h('button', { type: 'button', class: 'btn btn-sm bulk-btn', onclick: openStatusBulk, text: 'Change status' }),
    h('button', { type: 'button', class: 'btn btn-sm bulk-btn', onclick: exportCsv },
      icon('download', 'ico-sm'), h('span', { text: 'Export CSV' })),
    h('button', { type: 'button', class: 'btn btn-sm bulk-btn bulk-clear', onclick: () => { state.selected.clear(); table.refresh(); syncBulk(); }, text: 'Clear' }));
}

/** After a save, reload the list (counts and hours flags come from the server). */
async function reload() {
  forgetShops();
  try {
    state.shops = await getShops(true);
    const ids = new Set(state.shops.map(s => s.id));
    for (const id of [...state.selected]) if (!ids.has(id)) state.selected.delete(id);
    if (hostEl?.isConnected) { applyFilter(); syncBulk(); }
  } catch { /* the list keeps its old values; the next visit reloads */ }
}

// ── Row menu ──

function rowMenu(s) {
  const go = href => { view.close(); location.hash = href; };
  const opt = (ico, text, onclick) => h('button', { type: 'button', class: 'option', onclick }, icon(ico), h('span', { class: 'grow', text }));
  const view = sheet({
    title: s.name,
    body: h('div', { class: 'options' },
      opt('pencil', 'Edit shop', () => { view.close(); openEdit(s); }),
      opt('clock', 'Set opening hours', () => { view.close(); openHours([s.id]); }),
      opt('users', noLogin(s) ? 'Add a vendor login' : 'Vendor logins', () => go(noLogin(s) ? `#/vendors?missing=1&shop=${encodeURIComponent(s.id)}` : '#/vendors')),
      opt('menu', 'Menu', () => go(`#/menus?shop=${encodeURIComponent(s.id)}`)),
      opt('wallet', 'Plan and prices', () => go(`#/earnings?tab=plans&shop=${encodeURIComponent(s.id)}`))),
  });
}

// ── Bulk: status and CSV ──

function names(list) {
  const all = list.map(s => s.name);
  return all.length <= 3 ? all.join(', ') : `${all.slice(0, 3).join(', ')} and ${all.length - 3} more`;
}

function openStatusBulk() {
  const list = selectedShops();
  const status = statusRadios(null);
  const errorEl = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const apply = h('button', { type: 'button', class: 'btn btn-primary', text: `Change ${plural(list.length, 'shop')}` });
  const cancel = h('button', { type: 'button', class: 'btn btn-secondary', text: 'Cancel' });
  const s = sheet({
    title: 'Change status',
    body: h('div', { class: 'sheet-form' }, h('p', { class: 'hint', text: names(list) }), status.el, errorEl),
    footer: [cancel, apply],
  });
  cancel.addEventListener('click', s.close);
  apply.addEventListener('click', () => {
    const to = status.value;
    if (!to) { errorEl.textContent = 'Pick a status.'; errorEl.hidden = false; return; }
    busy(apply, async () => {
      // One PATCH per shop, as the edit sheet sends, so each change gets its own audit row
      const failed = [];
      for (const shop of list.filter(x => x.status !== to)) {
        try { await patch(`/shops/${shop.id}`, { status: to }); } catch { failed.push(shop); }
      }
      s.close();
      if (failed.length) toast(`Couldn't change ${names(failed)}. The others are ${STATUS[to].label.toLowerCase()}.`, { kind: 'error' });
      else toast(`${plural(list.length, 'shop')} now ${STATUS[to].label.toLowerCase()}`);
      await reload();
    });
  });
}

/** The ticked rows as the table shows them. A cell starting with = + - @ gets a leading ' (no formulas). */
function exportCsv() {
  const cell = v => {
    let text = v === null || v === undefined ? '' : String(v);
    if (/^[=+\-@\t\r]/.test(text)) text = `'${text}`;
    return /[",\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  };
  const header = ['Shop', 'Area', 'Sub-area', 'Status', 'Open now', 'Hours today', 'Logins', 'Plan', '30-day orders', '30-day revenue'];
  const rows = selectedShops().map(s => [s.name, s.area_name, s.sub_area_name, STATUS[s.status]?.label || s.status,
    s.open_now ? 'Open' : 'Closed', s.hours_configured === false ? 'Not set' : s.hours_today, (s.logins || []).join(' '),
    PLAN_LABEL[s.plan] || s.plan, s.orders_30d, s.revenue_30d]);
  const csv = [header, ...rows].map(r => r.map(cell).join(',')).join('\r\n');
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
  const a = h('a', { href: url, download: `shops-${new Date().toISOString().slice(0, 10)}.csv` });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
  toast(`Exported ${plural(rows.length, 'shop')}`);
}

// ── Sub-area picker (grouped by area) ──

function subAreaSelect(areas, value) {
  const id = `sa-${Math.random().toString(36).slice(2, 8)}`;
  const select = h('select', { id, class: 'select', required: true },
    value ? null : h('option', { value: '', text: 'Pick a sub-area' }),
    areas.map(a => h('optgroup', { label: a.is_active === false ? `${a.name} (hidden)` : a.name },
      (a.sub_areas || []).map(sa => h('option', {
        value: String(sa.id), selected: String(sa.id) === String(value),
        text: sa.is_active === false ? `${sa.name} (hidden)` : sa.name,
      })))));
  return { el: h('div', { class: 'field' }, h('label', { class: 'label', for: id, text: 'Area and sub-area' }), select), select };
}

function statusRadios(value) {
  const name = `st-${Math.random().toString(36).slice(2, 8)}`;
  const inputs = [];
  const el = h('fieldset', { class: 'radios' }, h('legend', { class: 'label', text: 'Status' }),
    Object.entries(STATUS).map(([key, s]) => {
      const input = h('input', { type: 'radio', name, value: key, checked: key === value, class: 'check' });
      inputs.push(input);
      return h('label', { class: 'radio' }, input,
        h('span', { class: 'grow' }, h('strong', { text: s.label }), h('span', { class: 'hint', text: s.help })));
    }));
  return { el, get value() { return inputs.find(i => i.checked)?.value; } };
}

// ── Create ──

async function openCreate() {
  let areas;
  try { areas = await getAreas(); } catch (err) { toastError(err, "Couldn't load areas. Try again."); return; }
  if (!areas.some(a => (a.sub_areas || []).length)) {
    toast('Add an area and a sub-area first.', { kind: 'error' });
    location.hash = '#/areas';
    return;
  }
  const name = field('Shop name', { max: 80, required: true });
  const sub = subAreaSelect(areas, null);
  const status = statusRadios('demo');
  const save = h('button', { type: 'submit', class: 'btn btn-primary', text: 'Add shop' });
  const cancel = h('button', { type: 'button', class: 'btn btn-secondary', text: 'Cancel' });
  const form = h('form', { class: 'sheet-form', novalidate: true }, name.el, sub.el, status.el,
    h('p', { class: 'hint', text: 'New shops start as demo so you can check the menu and hours before students see them.' }));
  const s = sheet({ title: 'Add a shop', body: form, footer: [cancel, save] });
  cancel.addEventListener('click', s.close);
  save.addEventListener('click', () => form.requestSubmit());
  form.addEventListener('submit', e => {
    e.preventDefault();
    if (save.disabled) return;
    const n = name.input.value.trim();
    name.setError(n ? '' : 'Enter a name.');
    if (!n || !sub.select.value) { if (!sub.select.value) toast('Pick a sub-area.', { kind: 'error' }); return; }
    busy(save, async () => {
      try {
        await post('/shops', { name: n, sub_area_id: sub.select.value, status: status.value || 'demo' });
        s.close();
        toast(`${n} added as ${STATUS[status.value || 'demo'].label.toLowerCase()}`);
        await reload();
      } catch (err) {
        if (err.status === 409) name.setError(err.message); else toastError(err);
      }
    });
  });
}

// ── Edit ──

async function openEdit(shop) {
  let areas = [];
  try { areas = await getAreas(); } catch { /* the select falls back to the current sub-area */ }
  if (!areas.length && shop.sub_area_id) {
    areas = [{ name: shop.area_name || 'Area', sub_areas: [{ id: shop.sub_area_id, name: shop.sub_area_name || 'Current sub-area' }] }];
  }
  const name = field('Shop name', { value: shop.name, max: 80, required: true });
  const sub = subAreaSelect(areas, shop.sub_area_id);
  const status = statusRadios(shop.status);
  const account = field('Razorpay linked account id', {
    value: shop.razorpay_account_id || '', placeholder: 'acc_XXXXXXXXXXXXXX', autocomplete: 'off',
    hint: 'Payouts to this account stay off until Razorpay Route is enabled for the platform. Saving the id moves no money.',
  });
  account.input.spellcheck = false;
  const trial = field('Trial ends on', {
    value: shop.trial_ends_on || '', type: 'date',
    hint: 'Last day of the free trial. Overview reminds you a week before. The plan after the trial is set under Earnings.',
  });
  const planLink = h('p', { class: 'hint' }, `Plan: ${PLAN_LABEL[shop.plan] || shop.plan}. `,
    h('a', { href: `#/earnings?tab=plans&shop=${encodeURIComponent(shop.id)}`, text: 'Change plan and prices' }));
  let accepting = !!shop.is_accepting_orders;
  const acceptRow = h('div', { class: 'panel-row-inline' },
    h('div', { class: 'txt' }, h('strong', { text: 'Accepting orders' }), h('span', { text: 'Off stops new orders from this shop until it is turned on again.' })),
    toggleSwitch(accepting, 'Accepting orders', on => { accepting = on; }, { hideLabel: true }));
  const hoursBox = h('div', { class: 'hours-view', 'aria-busy': 'true' }, h('div', { class: 'skel', style: 'height:120px' }));

  const save = h('button', { type: 'submit', class: 'btn btn-primary', text: 'Save changes' });
  const cancel = h('button', { type: 'button', class: 'btn btn-secondary', text: 'Cancel' });
  const form = h('form', { class: 'sheet-form', novalidate: true },
    name.el, sub.el, status.el, trial.el, planLink, account.el, acceptRow,
    h('section', { class: 'sheet-section', 'aria-labelledby': `hrs-${shop.id}` },
      h('div', { class: 'section-head' }, h('h3', { id: `hrs-${shop.id}`, text: 'Opening hours' }),
        h('button', { type: 'button', class: 'link-btn', onclick: () => openHours([shop.id]), text: 'Set hours for this shop' })),
      hoursBox));
  const s = sheet({ title: shop.name, body: form, footer: [cancel, save] });
  cancel.addEventListener('click', s.close);
  save.addEventListener('click', () => form.requestSubmit());
  loadHours(shop, hoursBox);

  form.addEventListener('submit', e => {
    e.preventDefault();
    if (save.disabled) return;
    const n = name.input.value.trim();
    const acc = account.input.value.trim();
    name.setError(n ? '' : 'Enter a name.');
    account.setError(acc && !ACCOUNT_RE.test(acc) ? 'Use acc_ followed by 14 letters or digits, or leave it empty.' : '');
    if (!n || (acc && !ACCOUNT_RE.test(acc))) return;

    // Only send what changed, so the audit log shows exactly what this save did
    const changes = {};
    if (n !== shop.name) changes.name = n;
    if (sub.select.value && sub.select.value !== String(shop.sub_area_id)) changes.sub_area_id = sub.select.value;
    if (status.value && status.value !== shop.status) changes.status = status.value;
    if ((acc || null) !== (shop.razorpay_account_id || null)) changes.razorpay_account_id = acc || null;
    if ((trial.input.value || null) !== (shop.trial_ends_on || null)) changes.trial_ends_on = trial.input.value || null;
    if (accepting !== !!shop.is_accepting_orders) changes.is_accepting_orders = accepting;
    if (!Object.keys(changes).length) { s.close(); return; }

    busy(save, async () => {
      try {
        await patch(`/shops/${shop.id}`, changes);
        s.close();
        toast(`${n} saved`);
        await reload();
      } catch (err) {
        if (err.status === 409) name.setError(err.message); else toastError(err);
      }
    });
  });
}

async function loadHours(shop, box) {
  let data;
  try {
    data = await api(`/shops/${shop.id}/hours`);
  } catch (err) {
    clear(box, h('p', { class: 'error-text', text: err.message || "Couldn't load the hours." }));
    box.removeAttribute('aria-busy');
    return;
  }
  box.removeAttribute('aria-busy');
  const hours = data?.opening_hours || [];
  if (!data?.hours_configured || !hours.length) {
    clear(box, h('div', { class: 'banner banner-warn' }, icon('clock'),
      h('p', { class: 'grow', text: "Hours not set. Students can't order from this shop until hours are set." })));
    return;
  }
  clear(box, h('dl', { class: 'hours-list' }, WEEKDAYS.map((day, i) => {
    const ranges = hours.filter(r => r.weekday === i);
    return h('div', { class: 'hours-row' },
      h('dt', { text: day }),
      h('dd', { class: ranges.length ? 'num' : 'muted', text: ranges.length ? ranges.map(r => `${hhmm12(r.opens_at)} – ${hhmm12(r.closes_at)}`).join(', ') : 'Closed' }));
  })),
  data.slot_length_minutes ? h('p', { class: 'hint', text: `Pickup slots every ${data.slot_length_minutes} minutes.` }) : null);
}

// ── Apply hours in bulk ──

function timeRow(kind, a = '', b = '', onRemove) {
  const label = kind === 'range' ? ['Opens', 'Closes'] : ['Break starts', 'Break ends'];
  const id = Math.random().toString(36).slice(2, 8);
  const start = h('input', { id: `${id}a`, class: 'input num', type: 'time', value: a, step: 300 });
  const end = h('input', { id: `${id}b`, class: 'input num', type: 'time', value: b, step: 300 });
  const row = h('div', { class: 'range' },
    h('label', { class: 'sr-only', for: `${id}a`, text: label[0] }), start,
    h('span', { class: 'to', text: 'to' }),
    h('label', { class: 'sr-only', for: `${id}b`, text: label[1] }), end,
    h('button', { type: 'button', class: 'icon-btn', 'aria-label': kind === 'range' ? 'Remove this range' : 'Remove this break', onclick: () => onRemove(row) }, icon('x')));
  row.read = () => [start.value, end.value];
  return row;
}

function openHours(shopIds) {
  const ids = [...new Set(shopIds)];
  const names = ids.map(id => state.shops.find(s => s.id === id)?.name).filter(Boolean);
  const days = new Set([0, 1, 2, 3, 4, 5]);
  const dayBoxes = WEEKDAYS.map((d, i) => {
    const box = h('input', { type: 'checkbox', class: 'check', checked: days.has(i), value: String(i) });
    box.addEventListener('change', () => { if (box.checked) days.add(i); else days.delete(i); summary(); });
    return { box, el: h('label', { class: 'daychk' }, box, h('span', { text: d })) };
  });
  const setDays = list => { days.clear(); list.forEach(i => days.add(i)); dayBoxes.forEach((d, i) => { d.box.checked = days.has(i); }); summary(); };

  const ranges = h('div', { class: 'ranges' });
  const breaks = h('div', { class: 'ranges' });
  const removeRow = row => { row.remove(); summary(); };
  ranges.append(timeRow('range', '08:00', '20:00', removeRow));

  const summaryEl = h('p', { class: 'hint', 'aria-live': 'polite' });
  const errorEl = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const apply = h('button', { type: 'submit', class: 'btn btn-primary' });
  const cancel = h('button', { type: 'button', class: 'btn btn-secondary', text: 'Cancel' });

  function summary() {
    const dayText = WEEKDAYS.filter((_, i) => days.has(i)).join(', ') || 'no days';
    const closing = !ranges.children.length;
    summaryEl.textContent = closing
      ? `Closes ${dayText} for ${plural(ids.length, 'shop')}. Other days stay as they are.`
      : `Replaces the ${dayText} hours of ${plural(ids.length, 'shop')}. Other days stay as they are.`;
    apply.textContent = closing ? `Close these days for ${plural(ids.length, 'shop')}` : `Apply hours to ${plural(ids.length, 'shop')}`;
  }
  summary();

  const form = h('form', { class: 'sheet-form', novalidate: true },
    h('p', { class: 'hint', text: names.length <= 3 ? names.join(', ') : `${names.slice(0, 3).join(', ')} and ${names.length - 3} more` }),
    h('fieldset', { class: 'fs' }, h('legend', { class: 'label', text: 'Days' }),
      h('div', { class: 'daychks' }, dayBoxes.map(d => d.el)),
      h('div', { class: 'row wrap' },
        h('button', { type: 'button', class: 'link-btn', onclick: () => setDays([0, 1, 2, 3, 4]), text: 'Mon to Fri' }),
        h('button', { type: 'button', class: 'link-btn', onclick: () => setDays([0, 1, 2, 3, 4, 5]), text: 'Mon to Sat' }),
        h('button', { type: 'button', class: 'link-btn', onclick: () => setDays([0, 1, 2, 3, 4, 5, 6]), text: 'Every day' }))),
    h('fieldset', { class: 'fs' }, h('legend', { class: 'label', text: 'Open' }), ranges,
      h('button', { type: 'button', class: 'link-btn', onclick: () => { ranges.append(timeRow('range', '', '', removeRow)); summary(); } }, '+ Add another range'),
      h('p', { class: 'hint', text: 'Remove every range to close the shops on these days.' })),
    h('fieldset', { class: 'fs' }, h('legend', { class: 'label', text: 'Breaks (optional)' }), breaks,
      h('button', { type: 'button', class: 'link-btn', onclick: () => breaks.append(timeRow('break', '', '', removeRow)) }, '+ Add a break'),
      h('p', { class: 'hint', text: 'Breaks are cut out of the open ranges, for example lunch from 2:00 to 3:00 PM.' })),
    summaryEl, errorEl);

  const s = sheet({ title: 'Apply opening hours', body: form, footer: [cancel, apply] });
  cancel.addEventListener('click', s.close);
  apply.addEventListener('click', () => form.requestSubmit());

  form.addEventListener('submit', e => {
    e.preventDefault();
    if (apply.disabled) return;
    const err = text => { errorEl.textContent = text; errorEl.hidden = !text; return !!text; };
    if (!days.size && err('Pick at least one day.')) return;
    const rangeVals = [...ranges.children].map(r => r.read());
    const breakVals = [...breaks.children].map(r => r.read()).filter(([a, b]) => a || b);
    if (rangeVals.some(([a, b]) => !a || !b) && err('Fill in both times of every range, or remove it.')) return;
    if (rangeVals.some(([a, b]) => a >= b) && err('Each range has to close after it opens.')) return;
    if (breakVals.some(([a, b]) => !a || !b || a >= b) && err('Each break needs a start before its end.')) return;
    err('');
    busy(apply, async () => {
      try {
        await post('/hours/apply', {
          shop_ids: ids,
          days: [...days].sort(),
          ranges: rangeVals.map(([opens_at, closes_at]) => ({ opens_at, closes_at })),
          breaks: breakVals.map(([starts_at, ends_at]) => ({ starts_at, ends_at })),
        });
        s.close();
        toast(rangeVals.length ? `Hours applied to ${plural(ids.length, 'shop')}` : `Closed on those days for ${plural(ids.length, 'shop')}`);
        state.selected.clear();
        await reload();
      } catch (e2) {
        err(e2.message || "Couldn't apply the hours. Nothing was changed.");
      }
    });
  });
}

export { STATUS };
