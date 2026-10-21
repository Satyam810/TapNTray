// Leads: shops that asked to join from the website's form. Change the status (new -> contacted ->
// onboarded) right in the row; add a note in a sheet. Each change is audited on the server.
import { api, patch } from './api.js';
import { h, icon, clear, plural, sheet, toast, toastError, busy, errorState, emptyState } from '/dashboard/ui.js';
import { viewHead, dataTable, searchBox, filterSelect, loadingRows, dateTime } from './util.js';
import { setLeadCount } from './app.js';

const STATUSES = [
  { value: 'new', label: 'New' },
  { value: 'contacted', label: 'Contacted' },
  { value: 'onboarded', label: 'Onboarded' },
];
const state = { leads: [], counts: {}, query: '', filter: 'all' };
let table = null;
let countEl = null;

/** "919876543210" -> "+91 98765 43210" */
function phoneText(digits) {
  const d = String(digits || '');
  return d.length === 12 ? `+${d.slice(0, 2)} ${d.slice(2, 7)} ${d.slice(7)}` : d;
}

export async function render(host) {
  const search = searchBox('Search leads', state.query, v => { state.query = v; applyFilter(); }, 'Search by name, shop or area');
  const filter = filterSelect('Show', [{ value: 'all', label: 'All leads' }, ...STATUSES], state.filter,
    v => { state.filter = v; applyFilter(); });
  countEl = h('p', { class: 'tb-count', 'aria-live': 'polite' });

  table = dataTable({
    caption: 'Vendor leads',
    columns: [
      { key: 'shop_name', label: 'Shop', primary: true, render: l => h('span', { class: 'cell-main' },
        h('strong', { text: l.shop_name }), h('span', { class: 'muted', text: l.name })) },
      { key: 'phone', label: 'Phone', render: l => h('a', { href: `tel:+${l.phone}`, class: 'num', text: phoneText(l.phone) }) },
      { key: 'area', label: 'Where' },
      { key: 'message', label: 'Message', sortable: false, cls: 'c-change',
        render: l => (l.message ? h('span', { class: 'lead-msg', text: l.message }) : h('span', { class: 'muted', text: '–' })) },
      { key: 'created_at', label: 'Received', render: l => h('span', { class: 'num', text: dateTime(l.created_at) }) },
      { key: 'status', label: 'Status', render: statusSelect },
      { key: 'actions', label: 'Note', sortable: false, cls: 'c-actions', render: l => h('button', {
        type: 'button', class: 'btn btn-secondary btn-sm', onclick: () => openNote(l), 'aria-label': `Note for ${l.shop_name}`,
      }, icon('pencil', 'ico-sm'), h('span', { text: l.admin_note ? 'Edit note' : 'Add note' })) },
    ],
    initialSort: { key: 'created_at', dir: -1 },
    empty: () => (state.leads.length
      ? emptyState('No leads match.', 'Clear the search or pick another filter.')
      : emptyState('No leads yet.', 'Shops that fill in the form on the website show up here.')),
  });

  const body = h('div', { class: 'adm-stack' }, loadingRows());
  clear(host, viewHead('Leads'), h('div', { class: 'toolbar' }, search.el, filter.el, countEl), body);
  try {
    const data = await api('/leads');
    Object.assign(state, { leads: data.leads || [], counts: data.counts || {} });
  } catch (err) {
    if (host.isConnected) clear(body, errorState(err.message || "Couldn't load leads.", () => render(host)));
    return;
  }
  if (!host.isConnected) return;
  clear(body, table.el);
  applyFilter();
}

function applyFilter() {
  if (!table) return;
  const q = state.query.trim().toLowerCase();
  const rows = state.leads.filter(l => (state.filter === 'all' || l.status === state.filter)
    && (!q || [l.name, l.shop_name, l.area, l.message].some(v => String(v || '').toLowerCase().includes(q))));
  table.setRows(rows);
  const n = state.counts.new || 0;
  countEl.textContent = `${rows.length === state.leads.length ? plural(rows.length, 'lead') : `${rows.length} of ${state.leads.length} leads`}${n ? ` · ${n} new` : ''}`;
}

function replace(updated) {
  const i = state.leads.findIndex(l => l.id === updated.id);
  if (i >= 0) {
    const was = state.leads[i].status;
    if (was !== updated.status) {
      state.counts[was] = Math.max(0, (state.counts[was] || 0) - 1);
      state.counts[updated.status] = (state.counts[updated.status] || 0) + 1;
    }
    state.leads[i] = updated;
  }
  setLeadCount(state.leads.filter(l => l.status === 'new').length);   // the sidebar badge
}

function statusSelect(lead) {
  const id = `lead-status-${lead.id}`;
  const select = h('select', { id, class: 'select select-sm', 'aria-label': `Status of ${lead.shop_name}` },
    STATUSES.map(s => h('option', { value: s.value, selected: s.value === lead.status, text: s.label })));
  select.addEventListener('change', async () => {
    const before = lead.status;
    select.disabled = true;
    try {
      replace(await patch(`/leads/${encodeURIComponent(lead.id)}`, { status: select.value }));
      toast(`${lead.shop_name}: ${STATUSES.find(s => s.value === select.value).label.toLowerCase()}`);
      applyFilter();
    } catch (err) {
      select.value = before;
      toastError(err);
    } finally {
      select.disabled = false;
    }
  });
  return select;
}

function openNote(lead) {
  const id = 'lead-note';
  const note = h('textarea', { id, class: 'input', rows: 4, maxlength: 500 });
  note.value = lead.admin_note || '';
  const save = h('button', { type: 'button', class: 'btn btn-primary', text: 'Save note' });
  const cancel = h('button', { type: 'button', class: 'btn btn-secondary', text: 'Cancel' });
  const s = sheet({
    title: lead.shop_name,
    body: h('div', { class: 'sheet-stack' },
      h('p', { text: `${lead.name} · ${phoneText(lead.phone)} · ${lead.area}` }),
      lead.message ? h('p', { class: 'hint', text: lead.message }) : null,
      h('div', { class: 'field' }, h('label', { class: 'label', for: id, text: 'Note (only admins see it)' }), note)),
    footer: [cancel, save],
  });
  cancel.addEventListener('click', s.close);
  save.addEventListener('click', () => busy(save, async () => {
    try {
      replace(await patch(`/leads/${encodeURIComponent(lead.id)}`, { admin_note: note.value.trim() }));
      s.close();
      toast('Note saved');
      applyFilter();
    } catch (err) { toastError(err); }
  }));
}
