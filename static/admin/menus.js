// Menus: pick a shop, then edit its whole menu with the vendor editor through /admin/shops/{id}/menu,
// and import a CSV/XLSX: preview the diff, then apply it with the preview's hash.
import * as adminApi from './api.js';
import { upload, qs } from './api.js';
import * as editor from '/dashboard/menu.js';
import { h, icon, clear, money, plural, segmented, toast, toastError, busy, errorState, emptyState } from '/dashboard/ui.js';
import { viewHead, dataTable, dot, filterSelect, int } from './util.js';
import { shopOptions } from './store.js';

const MAX_BYTES = 2 * 1024 * 1024;
const KIND = {
  new: { label: 'New', tone: 'new' },
  changed: { label: 'Changed price', tone: 'preparing' },
  unchanged: { label: 'Unchanged', tone: 'off' },
  error: { label: 'Error', tone: 'late' },
};

const state = { shopId: '', file: null, preview: null, kind: 'all' };
let els = {};

export async function render(host, params = {}) {
  if (params.shop) state.shopId = params.shop;
  const pickerSlot = h('div', { class: 'tb-field' });
  els = {
    picker: pickerSlot,
    body: h('div', { class: 'adm-stack' }),
  };
  clear(host, viewHead('Menus'), h('div', { class: 'toolbar' }, pickerSlot), els.body);

  let options;
  try {
    options = await shopOptions();
  } catch (err) {
    if (host.isConnected) clear(els.body, errorState(err.message || "Couldn't load shops.", () => render(host, params)));
    return;
  }
  if (!host.isConnected) return;
  if (!options.some(o => o.value === state.shopId)) state.shopId = '';
  const picker = filterSelect('Shop', [{ value: '', label: 'Pick a shop' }, ...options], state.shopId, v => {
    state.shopId = v;
    state.preview = null;
    state.file = null;
    history.replaceState(null, '', v ? `#/menus?shop=${encodeURIComponent(v)}` : '#/menus');
    loadShop();
  });
  els.picker.replaceWith(picker.el);
  if (!options.length) { clear(els.body, emptyState('No shops yet.', 'Add a shop first.', h('a', { class: 'btn btn-primary', href: '#/shops', text: 'Go to shops' }))); return; }
  loadShop();
}

const base = () => `/shops/${encodeURIComponent(state.shopId)}/menu`;

// The vendor menu editor (static/dashboard/menu.js), pointed at this shop through the admin API:
// items, categories, stock (all four modes), inactive items, bulk price and stock, check, history.
async function loadShop() {
  if (!state.shopId) {
    clear(els.body, h('p', { class: 'empty', text: 'Pick a shop to see and edit its menu.' }));
    return;
  }
  const editorEl = h('div', { class: 'admin-menu-editor' });
  els.importBox = h('section', { class: 'panel', 'aria-labelledby': 'imp-head' });
  clear(els.body, editorEl, els.importBox);
  const options = await shopOptions().catch(() => []);
  const name = options.find(o => o.value === state.shopId)?.label || 'Menu';
  editor.mount(editorEl, { base: base(), http: adminApi, title: name });
  drawImport();
}

// ── Import ──

function drawImport() {
  const id = 'imp-file';
  const input = h('input', { id, type: 'file', class: 'file-input', accept: '.csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
  const errorEl = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const previewBtn = h('button', { type: 'button', class: 'btn btn-secondary', disabled: true }, icon('upload'), h('span', { text: 'Preview changes' }));
  const resultEl = h('div', { class: 'adm-stack' });
  const fail = text => { errorEl.textContent = text; errorEl.hidden = !text; };

  input.addEventListener('change', () => {
    const file = input.files?.[0] || null;
    state.file = null;
    state.preview = null;
    clear(resultEl);
    fail('');
    previewBtn.disabled = true;
    if (!file) return;
    if (!/\.(csv|xlsx)$/i.test(file.name)) { fail('Use a .csv or .xlsx file.'); return; }
    if (file.size > MAX_BYTES) { fail(`That file is ${(file.size / 1048576).toFixed(1)} MB. The limit is 2 MB.`); return; }
    state.file = file;
    previewBtn.disabled = false;
  });

  previewBtn.addEventListener('click', () => {
    if (!state.file || previewBtn.disabled) return;
    const shopId = state.shopId;
    busy(previewBtn, async () => {
      fail('');
      try {
        const preview = await upload(`${base()}/import/preview${qs({ filename: state.file.name })}`, state.file);
        if (shopId !== state.shopId) return;
        state.preview = preview;
        state.kind = 'all';
        drawPreview(resultEl);
      } catch (err) {
        fail(err.message || "Couldn't read the file. Check the columns and try again.");
      }
    });
  });

  clear(els.importBox,
    h('div', { class: 'panel-row' },
      h('div', { class: 'section-head' }, h('h3', { id: 'imp-head', text: 'Import a menu file' })),
      h('p', { class: 'hint', text: 'A .csv or .xlsx file up to 2 MB with a header row and the columns category, name, variant (optional) and price. New items are added and prices are updated. Nothing is deleted.' }),
      h('div', { class: 'row wrap' },
        h('div', { class: 'field grow' }, h('label', { class: 'label', for: id, text: 'Menu file' }), input),
        previewBtn),
      errorEl),
    h('div', { class: 'panel-row', hidden: true }, resultEl));
  // The result row only shows once there is something in it
  new MutationObserver(() => { resultEl.parentElement.hidden = !resultEl.childElementCount; }).observe(resultEl, { childList: true });
}

function drawPreview(resultEl) {
  const p = state.preview || {};
  const rows = p.rows || [];
  const sum = p.summary || {};
  const counts = Object.fromEntries(Object.keys(KIND).map(k => [k, Number(sum[k] ?? rows.filter(r => r.kind === k).length)]));

  const table = dataTable({
    caption: 'Import preview',
    rowKey: r => r.row,
    columns: [
      { key: 'row', label: 'Row', num: true, value: r => Number(r.row) },
      { key: 'kind', label: 'Change', render: r => dot(KIND[r.kind]?.tone || 'off', KIND[r.kind]?.label || r.kind) },
      { key: 'category', label: 'Category' },
      { key: 'name', label: 'Item', value: r => `${r.name || ''} ${r.variant || ''}`.trim(),
        render: r => h('span', { class: 'cell-main' }, h('span', { text: r.name || '' }), r.variant ? h('span', { class: 'hint', text: r.variant }) : null) },
      { key: 'price', label: 'Price', num: true, value: r => (r.price === null || r.price === undefined ? null : Number(r.price)),
        render: r => (r.kind === 'changed' && r.old_price !== null && r.old_price !== undefined
          ? `${money(r.old_price)} → ${money(r.price)}` : (r.price === null || r.price === undefined || r.price === '' ? '' : money(r.price))) },
      { key: 'message', label: 'Note', render: r => (r.message ? h('span', { class: r.kind === 'error' ? 'error-text' : 'hint', text: r.message }) : '') },
    ],
    initialSort: { key: 'row', dir: 1 },
    empty: () => emptyState('No rows of this kind.', ''),
  });
  const show = kind => { state.kind = kind; table.setRows(kind === 'all' ? rows : rows.filter(r => r.kind === kind)); };

  const seg = segmented([
    { value: 'all', label: 'All', count: rows.length },
    ...Object.entries(KIND).map(([k, v]) => ({ value: k, label: v.label, count: counts[k] })),
  ], 'all', show, 'Show rows');

  const errors = counts.error;
  const nothing = !counts.new && !counts.changed;
  const apply = h('button', { type: 'button', class: 'btn btn-primary', disabled: errors > 0 || nothing },
    h('span', { text: nothing ? 'Nothing to apply' : `Apply: ${plural(counts.new, 'new item')}, ${plural(counts.changed, 'price change')}` }));
  const note = errors > 0
    ? h('p', { class: 'error-text', text: `Fix the ${plural(errors, 'row')} with errors in the file and preview again. Nothing is applied while there are errors.` })
    : h('p', { class: 'hint', text: `${int(counts.unchanged)} unchanged. Applying adds the new items and updates prices in one step.` });

  apply.addEventListener('click', () => {
    if (apply.disabled || !state.file || !p.hash) return;
    const shopId = state.shopId;
    busy(apply, async () => {
      try {
        await upload(`${base()}/import/apply${qs({ filename: state.file.name, preview_hash: p.hash })}`, state.file);
        toast(`Menu updated: ${plural(counts.new, 'new item')}, ${plural(counts.changed, 'price')} changed`);
        state.preview = null;
        state.file = null;
        if (shopId === state.shopId) editor.show();
      } catch (err) {
        if (err.status === 409) toast('The menu changed since the preview. Preview the file again.', { kind: 'error', duration: 6000 });
        else toastError(err, "Couldn't apply the import. Nothing was changed.");
      }
    });
  });

  clear(resultEl,
    h('div', { class: 'section-head' }, h('h3', { text: `Preview of ${state.file?.name || 'the file'}` })),
    h('div', { class: 'seg-scroll' }, seg),
    table.el,
    note,
    h('div', { class: 'row wrap' }, apply,
      h('button', { type: 'button', class: 'btn btn-ghost', text: 'Discard preview', onclick: () => { state.preview = null; clear(resultEl); } })));
  show('all');
}
