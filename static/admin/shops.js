// Shops: table with search, status filter and sort; a checkbox column for "Apply hours" in bulk;
// a row opens the edit sheet (fields + read-only opening hours).
import { api, post, patch } from './api.js';
import { h, icon, clear, money, plural, hhmm12, sheet, field, toggleSwitch, toast, toastError, busy, errorState, emptyState } from '/dashboard/ui.js';
import { viewHead, dataTable, dot, searchBox, filterSelect, loadingRows, int, WEEKDAYS } from './util.js';
import { getShops, getAreas, forgetShops } from './store.js';

/** "7.50" -> "7.5%", "5.00" -> "5%" */
const pct = v => `${Number(v)}%`;

const STATUS = {
  onboarded: { label: 'Onboarded', tone: 'ready', help: 'Everyone sees it in WhatsApp and can order.' },
  demo: { label: 'Demo', tone: 'preparing', help: 'Only the demo test phones see it. Use this while setting up.' },
  hidden: { label: 'Hidden', tone: 'off', help: 'Nobody sees it. No new orders.' },
};
const ACCOUNT_RE = /^acc_[A-Za-z0-9]{14}$/;

const state = { shops: [], query: '', filter: 'all', selected: new Set() };
let table = null;
let bulkBar = null;
let hostEl = null;

export async function render(host, params = {}) {
  hostEl = host;
  if (params.filter && ['all', 'onboarded', 'demo', 'hidden', 'nohours', 'nologin'].includes(params.filter)) state.filter = params.filter;
  state.selected.clear();
  const search = searchBox('Search shops', state.query, v => { state.query = v; applyFilter(); }, 'Search by shop or area');
  const filter = filterSelect('Show', [
    { value: 'all', label: 'All shops' },
    { value: 'onboarded', label: 'Onboarded' },
    { value: 'demo', label: 'Demo' },
    { value: 'hidden', label: 'Hidden' },
    { value: 'nohours', label: 'Hours not set' },
    { value: 'nologin', label: 'No login' },
  ], state.filter, v => { state.filter = v; applyFilter(); });
  const addBtn = h('button', { type: 'button', class: 'btn btn-primary', onclick: openCreate }, icon('plus'), h('span', { text: 'Add shop' }));
  const count = h('p', { class: 'tb-count', 'aria-live': 'polite' });

  table = dataTable({
    caption: 'Shops',
    columns: [
      { key: 'name', label: 'Shop', primary: true, render: s => h('span', { class: 'cell-main' },
        h('strong', { text: s.name }),
        s.hours_configured === false ? dot('preparing', 'Hours not set') : null,
        Number(s.staff_count) === 0 && s.status !== 'hidden' ? dot('preparing', 'No login') : null) },
      // Sub-area first, the area under it: two short lines keep the table inside a 1280px screen
      { key: 'area', label: 'Area', value: s => [s.area_name, s.sub_area_name].filter(Boolean).join(' · '),
        render: s => h('span', { class: 'cell-main' }, s.sub_area_name || 'Unassigned',
          s.area_name ? h('span', { class: 'muted', text: s.area_name }) : null) },
      // Status, plus a second line only when the shop's own online switch is off
      { key: 'status', label: 'Status', value: s => s.status, render: s => h('span', { class: 'cell-main' },
        dot(STATUS[s.status]?.tone || 'off', STATUS[s.status]?.label || s.status || 'Unknown'),
        s.is_accepting_orders === false ? dot('off', 'Not taking orders') : null) },
      // What the shop really pays; "(default)" when it follows the platform setting
      { key: 'commission_effective', label: 'Commission', num: true, value: s => Number(s.commission_effective ?? s.commission_percent ?? 0),
        render: s => (s.commission_is_default
          ? h('span', { class: 'muted', text: `${pct(s.commission_effective)} (default)` })
          : pct(s.commission_percent)) },
      { key: 'staff_count', label: 'Logins', num: true, value: s => Number(s.staff_count ?? 0), render: s => int(s.staff_count) },
      { key: 'orders_30d', label: '30-day orders', num: true, value: s => Number(s.orders_30d ?? 0), render: s => int(s.orders_30d) },
      { key: 'revenue_30d', label: '30-day revenue', num: true, value: s => Number(s.revenue_30d ?? 0), render: s => money(s.revenue_30d) },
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
  clear(host,
    viewHead('Shops', addBtn),
    h('div', { class: 'toolbar' }, search.el, filter.el, count),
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

function applyFilter() {
  if (!table) return;
  const q = state.query.trim().toLowerCase();
  const rows = state.shops.filter(s => {
    if (state.filter === 'nohours') { if (s.hours_configured !== false) return false; }
    else if (state.filter === 'nologin') { if (Number(s.staff_count) !== 0 || s.status === 'hidden') return false; }
    else if (state.filter !== 'all' && s.status !== state.filter) return false;
    if (!q) return true;
    return [s.name, s.area_name, s.sub_area_name].some(v => String(v || '').toLowerCase().includes(q));
  });
  table.setRows(rows);
  if (state.countEl) state.countEl.textContent = rows.length === state.shops.length ? plural(rows.length, 'shop') : `${rows.length} of ${state.shops.length} shops`;
}

function syncBulk() {
  const n = state.selected.size;
  bulkBar.hidden = n === 0;
  hostEl?.classList.toggle('has-bulk', n > 0);
  if (!n) return;
  clear(bulkBar,
    h('span', { class: 'grow', text: `${plural(n, 'shop')} selected` }),
    h('button', { type: 'button', class: 'btn btn-sm btn-ghost', onclick: () => { state.selected.clear(); table.refresh(); syncBulk(); }, text: 'Clear' }),
    h('button', { type: 'button', class: 'btn btn-sm btn-primary', onclick: () => openHours([...state.selected]) },
      icon('clock', 'ico-sm'), h('span', { text: `Apply hours to ${plural(n, 'shop')}` })));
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

/** "12.5" -> 12.5; "" -> null; invalid -> NaN */
function parseCommission(text) {
  const t = String(text).trim().replace(/%$/, '').trim();
  if (!t) return null;
  if (!/^\d{1,2}(\.\d{1,2})?$/.test(t)) return NaN;
  const n = Number(t);
  return n >= 0 && n <= 30 ? n : NaN;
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
  const hasCommission = shop.commission_percent !== null && shop.commission_percent !== undefined;
  const commission = field('Commission (%)', {
    value: hasCommission ? Number(shop.commission_percent).toFixed(2) : '', inputmode: 'decimal',
    hint: 'Between 0 and 30, up to 2 decimals. Leave empty to use the platform default.',
  });
  const account = field('Razorpay linked account id', {
    value: shop.razorpay_account_id || '', placeholder: 'acc_XXXXXXXXXXXXXX', autocomplete: 'off',
    hint: 'Payouts to this account stay off until Razorpay Route is enabled for the platform. Saving the id moves no money.',
  });
  account.input.spellcheck = false;
  const trial = field('Trial ends on', {
    value: shop.trial_ends_on || '', type: 'date',
    hint: 'Last day of the free trial. Overview reminds you a week before. Leave empty for no trial.',
  });
  let accepting = !!shop.is_accepting_orders;
  const acceptRow = h('div', { class: 'panel-row-inline' },
    h('div', { class: 'txt' }, h('strong', { text: 'Accepting orders' }), h('span', { text: 'Off stops new orders from this shop until it is turned on again.' })),
    toggleSwitch(accepting, 'Accepting orders', on => { accepting = on; }, { hideLabel: true }));
  const hoursBox = h('div', { class: 'hours-view', 'aria-busy': 'true' }, h('div', { class: 'skel', style: 'height:120px' }));

  const save = h('button', { type: 'submit', class: 'btn btn-primary', text: 'Save changes' });
  const cancel = h('button', { type: 'button', class: 'btn btn-secondary', text: 'Cancel' });
  const form = h('form', { class: 'sheet-form', novalidate: true },
    name.el, sub.el, status.el, commission.el, trial.el, account.el, acceptRow,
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
    const c = parseCommission(commission.input.value);
    const acc = account.input.value.trim();
    name.setError(n ? '' : 'Enter a name.');
    commission.setError(Number.isNaN(c) ? 'Use a number from 0 to 30 with at most 2 decimals, like 7.5.' : '');
    account.setError(acc && !ACCOUNT_RE.test(acc) ? 'Use acc_ followed by 14 letters or digits, or leave it empty.' : '');
    if (!n || Number.isNaN(c) || (acc && !ACCOUNT_RE.test(acc))) return;

    // Only send what changed, so the audit log shows exactly what this save did
    const changes = {};
    if (n !== shop.name) changes.name = n;
    if (sub.select.value && sub.select.value !== String(shop.sub_area_id)) changes.sub_area_id = sub.select.value;
    if (status.value && status.value !== shop.status) changes.status = status.value;
    const oldC = hasCommission ? Number(shop.commission_percent) : null;
    if (c !== oldC) changes.commission_percent = c === null ? null : c.toFixed(2);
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
