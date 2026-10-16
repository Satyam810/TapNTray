// Audit: every admin write, newest first (GET /admin/audit). Filters by entity type, shop, date range
// and text; "Load more" pages with limit/offset. Old/new JSON is shown as "field: old → new" text lines.
import { api, qs } from './api.js';
import { h, clear, errorState, emptyState } from '/dashboard/ui.js';
import { viewHead, dataTable, searchBox, filterSelect, dateInput, loadingRows, dateTime, todayIST, addDays, arr, changeLines } from './util.js';
import { shopOptions } from './store.js';

const PAGE = 50;
const ENTITY_TYPES = [
  // entity_type values written by app/admin/audit.py (hours and menu imports are recorded on the shop)
  ['', 'Everything'], ['shop', 'Shops, hours, imports'], ['area', 'Areas'], ['sub_area', 'Sub-areas'],
  ['staff', 'Vendor logins'], ['menu_item', 'Menu items'], ['category', 'Menu categories'],
  ['order', 'Orders'], ['refund', 'Refunds'], ['platform', 'Platform'],
];
const state = { entity: '', shopId: '', from: addDays(todayIST(), -29), to: todayIST(), q: '', rows: [], done: false };
let table = null;
let els = {};
let hostEl = null;
let timer = null;
let seq = 0;

export async function render(host) {
  hostEl = host;
  const entity = filterSelect('Type', ENTITY_TYPES.map(([value, label]) => ({ value, label })), state.entity, v => { state.entity = v; reload(); });
  const shopSlot = h('div', { class: 'tb-field' });
  const from = dateInput('From', state.from, v => { state.from = v; reload(); });
  const to = dateInput('To', state.to, v => { state.to = v; reload(); });
  const search = searchBox('Search the audit log', state.q, v => {
    state.q = v;
    clearTimeout(timer);
    timer = setTimeout(reload, 350);
  }, 'Search actions and names');

  table = dataTable({
    caption: 'Audit log',
    rowKey: r => r.id ?? `${r.created_at}-${r.action}-${r.entity_id}`,
    columns: [
      { key: 'created_at', label: 'When', render: r => h('span', { class: 'num nowrap', text: dateTime(r.created_at) }) },
      { key: 'who', label: 'Who', value: r => r.admin_username ?? r.admin ?? r.staff_username ?? r.who ?? 'System' },
      { key: 'action', label: 'Action', render: r => h('span', { class: 'mono', text: r.action || '' }) },
      { key: 'entity', label: 'Entity', value: r => [r.entity_type, r.shop_name || r.entity_name || shortId(r.entity_id)].filter(Boolean).join(' · ') },
      { key: 'change', label: 'Change', sortable: false, cls: 'c-change', render: r => {
        const lines = changeLines(r.old_value, r.new_value);
        return lines.length ? h('div', { class: 'change-lines' }, lines.map(line => h('span', { text: line }))) : '';
      } },
    ],
    empty: () => emptyState('No audit entries match.', 'Widen the dates or clear the filters.'),
  });

  els = {
    error: h('p', { class: 'error-text', role: 'alert', hidden: true }),
    body: h('div', { class: 'adm-stack' }),
    more: h('button', { type: 'button', class: 'btn btn-secondary', hidden: true, text: 'Load more', onclick: () => loadPage(false) }),
  };
  clear(host, viewHead('Audit'),
    h('div', { class: 'toolbar' }, search.el, entity.el, shopSlot, from.el, to.el),
    els.error, els.body, els.more);

  shopOptions('All shops').then(opts => {
    if (!host.isConnected) return;
    shopSlot.replaceWith(filterSelect('Shop', opts, state.shopId, v => { state.shopId = v; reload(); }).el);
  }).catch(() => shopSlot.remove());

  reload();
}

const shortId = id => (id ? String(id).slice(0, 8) : '');

function reload() {
  state.rows = [];
  state.done = false;
  loadPage(true);
}

async function loadPage(first) {
  if (state.from && state.to && state.from > state.to) {
    els.error.textContent = 'The start date is after the end date.';
    els.error.hidden = false;
    return;
  }
  els.error.hidden = true;
  const mine = ++seq;
  if (first) clear(els.body, loadingRows(5));
  els.more.disabled = true;
  let page;
  try {
    page = arr(await api(`/audit${qs({
      entity_type: state.entity, shop_id: state.shopId, from: state.from, to: state.to, q: state.q.trim(),
      limit: PAGE, offset: state.rows.length,
    })}`));
  } catch (err) {
    if (mine === seq && hostEl.isConnected) {
      if (first) clear(els.body, errorState(err.message || "Couldn't load the audit log.", reload));
      else { els.error.textContent = err.message || "Couldn't load more."; els.error.hidden = false; }
    }
    els.more.disabled = false;
    return;
  }
  if (mine !== seq || !hostEl.isConnected) return;
  state.rows = state.rows.concat(page);
  state.done = page.length < PAGE;
  if (first) clear(els.body, table.el);
  table.setRows(state.rows);
  els.more.hidden = state.done;
  els.more.disabled = false;
}
