// Menus: pick a shop, then edit its items (price, active) through /admin/shops/{id}/menu, see the
// menu check, and import a CSV/XLSX: preview the diff, then apply it with the preview's hash.
import { api, post, put, upload, qs } from './api.js';
import { h, icon, clear, money, parseMoney, samePrice, plural, toggleSwitch, segmented, toast, toastError, busy, errorState, emptyState } from '/dashboard/ui.js';
import { viewHead, dataTable, dot, searchBox, filterSelect, loadingRows, int } from './util.js';
import { shopOptions } from './store.js';

const MAX_BYTES = 2 * 1024 * 1024;
const KIND = {
  new: { label: 'New', tone: 'new' },
  changed: { label: 'Changed price', tone: 'preparing' },
  unchanged: { label: 'Unchanged', tone: 'off' },
  error: { label: 'Error', tone: 'late' },
};

const state = { shopId: '', items: [], categories: [], query: '', filter: 'all', file: null, preview: null, kind: 'all' };
let els = {};
let itemTable = null;
let hostEl = null;

export async function render(host, params = {}) {
  hostEl = host;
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

async function loadShop() {
  if (!state.shopId) {
    clear(els.body, h('p', { class: 'empty', text: 'Pick a shop to see and edit its menu.' }));
    return;
  }
  const shopId = state.shopId;
  clear(els.body, loadingRows(5));
  let items, categories, check;
  try {
    [items, categories, check] = await Promise.all([
      api(base()), api(`${base()}/categories`).catch(() => []), api(`${base()}/check`).catch(() => null),
    ]);
  } catch (err) {
    if (hostEl.isConnected && shopId === state.shopId) clear(els.body, errorState(err.message || "Couldn't load the menu.", loadShop));
    return;
  }
  if (!hostEl.isConnected || shopId !== state.shopId) return;
  state.items = items || [];
  state.categories = categories || [];
  drawShop(check);
}

function categoryName(id) {
  return state.categories.find(c => c.id === id)?.name || '';
}

function drawShop(check) {
  const search = searchBox('Search items', state.query, v => { state.query = v; applyFilter(); }, 'Search items');
  const filter = filterSelect('Show', [
    { value: 'all', label: 'All items' }, { value: 'active', label: 'Active' }, { value: 'inactive', label: 'Inactive' },
  ], state.filter, v => { state.filter = v; applyFilter(); });
  els.count = h('p', { class: 'tb-count', 'aria-live': 'polite' });
  els.check = h('div');
  els.importBox = h('section', { class: 'panel', 'aria-labelledby': 'imp-head' });

  itemTable = dataTable({
    caption: 'Menu items',
    columns: [
      { key: 'name', label: 'Item', value: i => `${i.name} ${i.variant || ''}`, render: i => h('span', { class: 'cell-main' },
        h('strong', { text: i.name }), i.variant ? h('span', { class: 'hint', text: i.variant }) : null) },
      { key: 'category', label: 'Category', value: i => categoryName(i.category_id) },
      { key: 'current_price', label: 'Price', num: true, value: i => Number(i.current_price), render: priceInput },
      { key: 'stock', label: 'Stock', value: i => (i.in_stock ? 1 : 0),
        render: i => dot(i.in_stock ? 'ready' : 'preparing', i.in_stock ? 'In stock' : (i.stock_label || 'Out of stock')) },
      { key: 'is_active', label: 'Active', value: i => (i.is_active ? 1 : 0), cls: 'c-toggle',
        render: i => toggleSwitch(!!i.is_active, `${i.name}${i.variant ? ` ${i.variant}` : ''} active`, (on, input) => setActive(i, on, input), { hideLabel: true }) },
    ],
    initialSort: { key: 'category', dir: 1 },
    empty: () => (state.items.length
      ? emptyState('No items match.', 'Clear the search or pick another filter.')
      : emptyState('This shop has no menu items yet.', 'Import a menu file below to add them.')),
  });

  clear(els.body,
    els.check,
    h('section', { class: 'adm-stack', 'aria-labelledby': 'items-head' },
      h('div', { class: 'section-head' }, h('h3', { id: 'items-head', text: 'Items' })),
      h('div', { class: 'toolbar' }, search.el, filter.el, els.count),
      itemTable.el),
    els.importBox);
  drawCheck(check);
  applyFilter();
  drawImport();
}

function applyFilter() {
  const q = state.query.trim().toLowerCase();
  const rows = state.items.filter(i => {
    if (state.filter === 'active' && !i.is_active) return false;
    if (state.filter === 'inactive' && i.is_active) return false;
    return !q || [i.name, i.variant, i.display_name, categoryName(i.category_id)].some(v => String(v || '').toLowerCase().includes(q));
  });
  itemTable.setRows(rows);
  els.count.textContent = rows.length === state.items.length ? plural(rows.length, 'item') : `${rows.length} of ${state.items.length} items`;
}

function replaceItem(updated) {
  const i = state.items.findIndex(x => x.id === updated.id);
  if (i >= 0) state.items[i] = updated;
}

async function refreshCheck() {
  try { drawCheck(await api(`${base()}/check`)); } catch { /* keep the old one */ }
}

// ── Item edits ──

function priceInput(item) {
  const label = `Price of ${item.name}${item.variant ? ` ${item.variant}` : ''}`;
  const input = h('input', { class: 'input price-input num', inputmode: 'decimal', value: Number(item.current_price).toFixed(2), 'aria-label': label });
  let saving = false;
  const save = async () => {
    const value = parseMoney(input.value);
    if (saving) return;
    if (!Number.isFinite(value) || value <= 0 || value > 100000) {
      toast('Enter a price above ₹0.', { kind: 'error' });
      input.value = Number(item.current_price).toFixed(2);
      return;
    }
    if (samePrice(value, item.current_price)) { input.value = Number(item.current_price).toFixed(2); return; }
    saving = true;
    input.disabled = true;
    try {
      const updated = await put(`${base()}/${item.id}`, { current_price: value.toFixed(2) });
      replaceItem(updated);
      Object.assign(item, updated);
      input.value = Number(updated.current_price).toFixed(2);
      toast(`${item.name}: ${money(updated.current_price)}`);
      refreshCheck();
    } catch (err) {
      input.value = Number(item.current_price).toFixed(2);
      toastError(err);
    } finally {
      saving = false;
      input.disabled = false;
    }
  };
  input.addEventListener('change', save);
  input.addEventListener('keydown', e => {
    if (e.key === 'Enter') { e.preventDefault(); input.blur(); }
    if (e.key === 'Escape') { input.value = Number(item.current_price).toFixed(2); input.blur(); }
  });
  return input;
}

async function setActive(item, on, input) {
  input.disabled = true;
  try {
    const updated = await post(`${base()}/${item.id}/active`, { active: on });
    replaceItem(updated);
    Object.assign(item, updated);
    toast(on ? `${item.name} is on the menu` : `${item.name} is off the menu`);
    refreshCheck();
  } catch (err) {
    input.checked = !on;
    toastError(err);
  } finally {
    input.disabled = false;
  }
}

function drawCheck(check) {
  if (!check) { clear(els.check); return; }
  const problems = check.problems || [];
  if (!problems.length) {
    clear(els.check, h('p', { class: 'banner' }, icon('check'), h('span', { class: 'grow', text: 'Menu check found no problems.' })));
    return;
  }
  clear(els.check, h('section', { class: 'check-panel', 'aria-labelledby': 'check-head' },
    h('div', { class: 'check-title' }, icon('alert'), h('h3', { id: 'check-head', text: `Menu check: ${plural(problems.length, 'problem')}` })),
    h('ul', null, problems.map(p => h('li', { class: 'problem' }, h('p', { text: p.message || String(p) }))))));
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
        if (shopId === state.shopId) loadShop();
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
