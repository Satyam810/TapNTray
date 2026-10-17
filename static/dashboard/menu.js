// Menu: items (search, filter, edit, stock, bulk), categories (rename, reorder, hide), menu check, history.
// The vendor dashboard mounts it for the staff member's own shop (/menu). The admin panel mounts the
// same editor for any shop: mount(el, {base: '/shops/{id}/menu', http: adminApi, title}) — one copy
// of the editor, and the server runs the same handlers for both (app/api/menu.py add_menu_routes).
import * as vendorApi from './api.js';
import {
  busy, clear, clockTime, dayLabel, emptyState, errorState, field, h, icon, isDesktop, money, parseMoney, plural, samePrice, segmented,
  selectField, sheet, skeleton, toDate, toast, toastError, toggleSwitch,
} from './ui.js';

const SHORT_MAX = 24;
const state = {
  items: [], categories: [], check: null, history: null,
  loaded: false, error: null,
  tab: 'items', q: '', filter: 'all', category: '',
  selected: new Set(), selecting: false, checkOpen: false,
};

let root;
const parts = {};
// Where requests go and with which token (see the top of this file)
let base = '/menu';
let http = vendorApi;
let title = 'Menu';
const api = (...a) => http.api(...a);
const post = (...a) => http.post(...a);
const put = (...a) => http.put(...a);
const patch = (...a) => http.patch(...a);
const del = (...a) => http.del(...a);

export function mount(el, options = {}) {
  const nextBase = options.base || '/menu';
  if (nextBase !== base) {   // another shop: start clean
    Object.assign(state, { items: [], categories: [], check: null, history: null, loaded: false, error: null,
      q: '', filter: 'all', category: '', selected: new Set(), selecting: false, checkOpen: false });
  }
  base = nextBase;
  http = options.http || vendorApi;
  title = options.title || 'Menu';
  root = el;
  parts.head = h('div', { class: 'mt-action' });
  parts.tabs = h('div', { class: 'mt-tabs' });
  parts.body = h('div', { style: 'display:grid;gap:16px;min-width:0' });
  clear(root, h('div', { class: 'menu-top' }, h('h2', { class: 'mt-title', text: title }), parts.head, parts.tabs), parts.body);
  renderHead();
  render();
  load();
}

export function show() { load(); }
export function onLive() { /* menu changes come from this screen; nothing to refresh live */ }
export function focusSearch() {
  if (state.tab !== 'items') { state.tab = 'items'; renderHead(); render(); }
  parts.search?.focus();
}

async function load() {
  try {
    const [items, categories, check] = await Promise.all([api(`${base}`), api(`${base}/categories`), api(`${base}/check`)]);
    Object.assign(state, { items, categories, check, error: null, loaded: true });
    const ids = new Set(items.map(i => i.id));
    state.selected = new Set([...state.selected].filter(id => ids.has(id)));
  } catch (err) {
    state.error = err;
  }
  render();
}

async function refreshCheck() {
  try { state.check = await api(`${base}/check`); } catch { /* keep the old one */ }
}

function renderHead() {
  clear(parts.head,
    state.tab === 'items' ? h('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => editItem(null) }, icon('plus', 'ico-sm'), 'Add item')
      : state.tab === 'categories' ? h('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: addCategory }, icon('plus', 'ico-sm'), 'Add category') : null);
  clear(parts.tabs, segmented([
    { value: 'items', label: 'Items' }, { value: 'categories', label: 'Categories' }, { value: 'history', label: 'History' },
  ], state.tab, v => { state.tab = v; renderHead(); render(); if (v === 'history') loadHistory(); }, 'Menu section'));
}

function render() {
  if (state.error && !state.loaded) { clear(parts.body, errorState(state.error.message, load)); return; }
  if (state.tab === 'items') renderItems();
  else if (state.tab === 'categories') renderCategories();
  else renderHistory();
}

// ── Items ──

const catName = id => state.categories.find(c => c.id === id)?.name || 'No category';
const shown = i => i.display_name || i.name;

function visibleItems() {
  const q = state.q.toLowerCase();
  return state.items.filter(i => {
    if (state.filter === 'out' && i.in_stock) return false;
    if (state.filter === 'inactive' && i.is_active) return false;
    if (state.category && (i.category_id || 'none') !== state.category) return false;
    if (q && !`${i.name} ${i.display_name || ''} ${i.variant || ''}`.toLowerCase().includes(q)) return false;
    return true;
  });
}

function renderItems() {
  if (!state.loaded) { clear(parts.body, skeleton(1, 44), h('div', { class: 'items' }, skeleton(6, 64))); return; }
  const out = state.items.filter(i => !i.in_stock).length;
  const inactive = state.items.filter(i => !i.is_active).length;

  if (!parts.search) {
    parts.search = h('input', {
      class: 'input', type: 'search', placeholder: 'Search items', 'aria-label': 'Search items', autocomplete: 'off',
      oninput: () => { state.q = parts.search.value; renderList(); },
    });
  }
  const cat = selectField('Category', [{ value: '', label: 'All categories' }, { value: 'none', label: 'No category' },
    ...state.categories.map(c => ({ value: c.id, label: c.name }))], state.category);
  cat.el.querySelector('label').className = 'sr-only';
  cat.select.addEventListener('change', () => { state.category = cat.select.value; renderList(); });

  const tools = h('div', { class: 'menu-tools' },
    h('div', { class: 'menu-filters' },
      h('label', { class: 'input-icon menu-search' }, icon('search'), parts.search),
      h('div', { class: 'menu-cat' }, cat.el),
      !isDesktop() ? h('button', {
        class: 'btn btn-secondary', type: 'button', 'aria-pressed': String(state.selecting),
        onclick: () => { state.selecting = !state.selecting; if (!state.selecting) state.selected.clear(); renderItems(); },
      }, icon('select'), state.selecting ? 'Done' : 'Select') : null),
    segmented([
      { value: 'all', label: 'All', count: state.items.length },
      { value: 'out', label: 'Out of stock', count: out },
      { value: 'inactive', label: 'Inactive', count: inactive },
    ], state.filter, v => { state.filter = v; renderList(); }, 'Filter items'));

  parts.list = h('div');
  parts.selbar = h('div');
  clear(parts.body, checkPanel(), tools, parts.list, parts.selbar);
  renderList();
}

function renderList() {
  const items = visibleItems();
  const selecting = state.selecting || isDesktop();
  if (!state.items.length) {
    clear(parts.list, emptyState('No items yet', 'Add what you sell. Students see it in WhatsApp right away.',
      h('button', { class: 'btn btn-primary', type: 'button', onclick: () => editItem(null) }, icon('plus'), 'Add item')));
    renderSelbar();
    return;
  }
  if (!items.length) {
    clear(parts.list, emptyState('No items match', state.q ? `Nothing called "${state.q}".` : 'Try another filter.'));
    renderSelbar();
    return;
  }
  const allSelected = items.every(i => state.selected.has(i.id));
  const head = h('div', { class: 'items-head', role: 'row' },
    h('label', { class: 'check-hit' }, h('input', {
      class: 'check', type: 'checkbox', checked: allSelected, 'aria-label': 'Select all shown items',
      onchange: e => { items.forEach(i => e.target.checked ? state.selected.add(i.id) : state.selected.delete(i.id)); renderList(); },
    })),
    h('span', { text: 'Item' }), h('span', { text: 'Category' }), h('span', { class: 'r', text: 'Price' }),
    h('span', { text: 'Stock' }), h('span', { class: 'r', text: 'Active' }));
  clear(parts.list, h('div', { class: 'items' }, head, items.map(i => itemRow(i, selecting))));
  renderSelbar();
}

function itemRow(i, selecting) {
  const sel = state.selected.has(i.id);
  const meta = [i.variant, i.display_name && i.display_name !== i.name ? `Shown as "${i.display_name}"` : null].filter(Boolean);
  const stockBadge = cls => i.in_stock
    ? h('span', { class: `badge badge-ok ${cls}` }, h('span', { class: 'dot', 'aria-hidden': 'true' }), 'In stock')
    : h('span', { class: `badge badge-warn ${cls}` }, icon('clock', 'ico-sm'), i.stock_label);
  const price = h('input', {
    class: 'input item-price-input', value: money(i.current_price), inputmode: 'decimal', 'aria-label': `Price of ${shown(i)}`,
    onkeydown: e => { if (e.key === 'Enter') e.target.blur(); if (e.key === 'Escape') { e.target.value = money(i.current_price); e.target.blur(); } },
    onfocus: e => e.target.select(),
    onchange: e => savePrice(i, e.target),
  });
  return h('div', { class: 'item', role: 'row', dataset: { ...(sel ? { selected: '' } : {}), ...(!i.is_active ? { inactive: '' } : {}) } },
    selecting ? h('label', { class: 'check-hit' }, h('input', {
      class: 'check', type: 'checkbox', checked: sel, 'aria-label': `Select ${shown(i)}`,
      onchange: e => {
        // Update in place so keyboard focus stays on this checkbox
        const row = e.target.closest('.item');
        if (e.target.checked) { state.selected.add(i.id); row.dataset.selected = ''; } else { state.selected.delete(i.id); delete row.dataset.selected; }
        const all = parts.list.querySelector('.items-head .check');
        if (all) all.checked = visibleItems().every(x => state.selected.has(x.id));
        renderSelbar();
      },
    })) : h('span', { style: 'width:12px' }),
    h('button', { class: 'item-name', type: 'button', onclick: () => editItem(i), 'aria-label': `Edit ${i.name}` },
      h('strong', { text: i.name }),
      h('span', {},
        h('span', { class: 'm-only', text: [...meta, catName(i.category_id)].join(' · ') }),
        meta.length ? h('span', { class: 'd-only', text: meta.join(' · ') }) : null,
        !i.is_active ? h('span', { class: 'badge', text: 'Inactive' }) : null,
        !i.in_stock ? stockBadge('m-only') : null)),
    h('span', { class: 'item-cat', text: catName(i.category_id) }),
    price,
    h('div', { class: 'item-side' },
      h('span', { class: 'item-price', text: money(i.current_price) }),
      h('button', {
        class: `btn ${i.in_stock ? 'btn-ghost' : 'btn-secondary'} btn-xs m-only`, type: 'button',
        'aria-label': i.in_stock ? `Mark ${shown(i)} out of stock` : `Mark ${shown(i)} in stock`,
        onclick: () => i.in_stock ? stockSheet([i]) : setStock([i], 'in_stock'),
      }, i.in_stock ? 'Mark out of stock' : 'Mark in stock')),
    h('div', { class: 'item-stockcell' }, h('button', {
      class: 'stock-btn', type: 'button', onclick: () => stockSheet([i]),
      'aria-label': i.in_stock ? `${shown(i)} is in stock. Change stock` : `${shown(i)}: ${i.stock_label}. Change stock`,
    }, stockBadge(''))),
    h('div', { class: 'item-active' }, toggleSwitch(i.is_active, `${shown(i)} active`, on => setActive(i, on), { hideLabel: true })));
}

function renderSelbar() {
  const n = state.selected.size;
  if (!n) { clear(parts.selbar); return; }
  const ids = [...state.selected];
  clear(parts.selbar, h('div', { class: 'selbar', role: 'region', 'aria-label': 'Selected items' },
    h('span', { class: 'grow', text: `${n} selected` }),
    h('button', { class: 'btn btn-sm', type: 'button', text: 'Price', onclick: () => bulkPriceSheet(ids) }),
    h('button', { class: 'btn btn-sm', type: 'button', text: 'Stock', onclick: () => stockSheet(state.items.filter(i => state.selected.has(i.id))) }),
    h('button', { class: 'btn btn-sm', type: 'button', 'aria-label': 'Clear selection', onclick: () => { state.selected.clear(); renderList(); } }, icon('x', 'ico-sm'))));
}

function replaceItems(updated) {
  const byId = new Map(updated.map(i => [i.id, i]));
  state.items = state.items.map(i => byId.get(i.id) || i);
}

async function savePrice(item, input) {
  const value = parseMoney(input.value);
  if (!(value > 0)) { input.value = money(item.current_price); toast('Price must be more than ₹0.', { kind: 'error' }); return; }
  input.value = money(value);
  if (samePrice(value, item.current_price)) return;
  try {
    const updated = await put(`${base}/${item.id}`, { current_price: value.toFixed(2) });
    replaceItems([updated]);
    toast(`${shown(item)} is now ${money(updated.current_price)}`);
    await refreshCheck();
  } catch (err) {
    input.value = money(item.current_price);
    toastError(err);
  }
}

async function setActive(item, on) {
  const before = item.is_active;
  replaceItems([{ ...item, is_active: on }]);
  try {
    replaceItems([await post(`${base}/${item.id}/active`, { active: on })]);
    toast(on ? `${shown(item)} is on the menu` : `${shown(item)} is hidden from students`);
    await refreshCheck();
  } catch (err) {
    replaceItems([{ ...item, is_active: before }]);
    toastError(err);
  }
  renderItems();
}

async function setStock(items, mode, until) {
  const body = { mode, ...(until ? { until } : {}) };
  try {
    const updated = items.length === 1
      ? [await put(`${base}/${items[0].id}/stock`, body)]
      : await post(`${base}/bulk/stock`, { ...body, item_ids: items.map(i => i.id) });
    replaceItems(updated);
    const label = items.length === 1 ? shown(items[0]) : plural(items.length, 'item');
    toast(mode === 'in_stock' ? `${label} back in stock` : `${label}: ${updated[0].stock_label}`);
    renderItems();
  } catch (err) { toastError(err); }
}

function stockSheet(items) {
  const title = items.length === 1 ? `${shown(items[0])} out of stock` : `${plural(items.length, 'item')} out of stock`;
  const now = new Date();
  const choose = (mode, until) => { view.close(); setStock(items, mode, until); };
  const timeInput = h('input', { class: 'input', type: 'time', 'aria-label': 'Back at', value: '' });
  const timeError = h('p', { class: 'error-text', hidden: true });
  const anyOut = items.some(i => !i.in_stock);
  const body = h('div', { style: 'display:grid;gap:16px' },
    h('p', { class: 'hint', text: 'Students can\'t order it until it comes back. It comes back by itself at the time you pick.' }),
    h('div', { class: 'options' },
      h('button', { class: 'option', type: 'button', onclick: () => choose('1h') }, icon('clock'), h('span', { class: 'grow', text: 'For 1 hour' }),
        h('span', { class: 'hint num', text: `Back at ${clockTime(new Date(now.getTime() + 3600e3))}` })),
      h('button', { class: 'option', type: 'button', onclick: () => choose('tomorrow') }, icon('clock'), h('span', { class: 'grow', text: 'Until tomorrow morning' }),
        h('span', { class: 'hint', text: 'Back when you open' })),
      h('button', { class: 'option', type: 'button', onclick: () => choose('manual') }, icon('power'), h('span', { class: 'grow', text: 'Until I turn it on' }))),
    h('div', { class: 'field' },
      h('span', { class: 'label', text: 'Or pick a time today' }),
      h('form', { class: 'row', onsubmit: e => {
        e.preventDefault();
        if (!timeInput.value) { timeError.hidden = false; timeError.textContent = 'Pick a time.'; return; }
        const today = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata' }).format(new Date());
        const until = `${today}T${timeInput.value}:00`;   // no zone = IST on the server
        choose('until', until);
      } }, h('div', { class: 'grow' }, timeInput), h('button', { class: 'btn btn-secondary', type: 'submit', text: 'Set time' })),
      timeError),
    anyOut ? h('button', { class: 'btn btn-secondary btn-block', type: 'button', text: 'Back in stock now', onclick: () => choose('in_stock') }) : null);
  const view = sheet({ title, body });
}

function bulkPriceSheet(ids) {
  const items = state.items.filter(i => ids.includes(i.id));
  let mode = 'amount';
  const amount = field('Change by (₹)', { inputmode: 'decimal', placeholder: 'e.g. 5 or -5', hint: 'Use a minus sign to lower prices.' });
  const preview = h('ul', { class: 'prep-items' });
  const calc = i => {
    const v = Number(amount.input.value);
    const p = Number(i.current_price);
    return mode === 'amount' ? p + v : Math.round(p * (1 + v / 100) * 100) / 100;
  };
  const update = () => {
    const v = Number(amount.input.value);
    clear(preview, items.slice(0, 5).map(i => h('li', {}, h('span', { text: shown(i) }),
      h('span', { class: 'num' }, money(i.current_price), v ? ` → ${money(calc(i))}` : ''))),
    items.length > 5 ? h('li', { class: 'hint', text: `and ${plural(items.length - 5, 'more item')}` }) : null);
    amount.setError(v && items.some(i => calc(i) <= 0) ? 'Some prices would be ₹0 or less.' : '');
  };
  amount.input.addEventListener('input', update);
  const seg = segmented([{ value: 'amount', label: 'Amount (₹)' }, { value: 'percent', label: 'Percent (%)' }], mode, v => {
    mode = v;
    amount.el.querySelector('label span').textContent = v === 'amount' ? 'Change by (₹)' : 'Change by (%)';
    update();
  }, 'Change type');
  const apply = h('button', { class: 'btn btn-primary', type: 'button', text: 'Apply' });
  apply.addEventListener('click', () => busy(apply, async () => {
    const v = Number(amount.input.value);
    if (!v) { amount.setError('Enter how much to change.'); return; }
    if (items.some(i => calc(i) <= 0)) return;
    try {
      const updated = await post(`${base}/bulk/price`, { item_ids: ids, [mode]: v.toFixed(2) });
      replaceItems(updated);
      view.close();
      toast(`Updated ${plural(updated.length, 'price')}`);
      await refreshCheck();
      renderItems();
    } catch (err) { amount.setError(err.message); }
  }));
  update();
  const view = sheet({
    title: `Change ${plural(items.length, 'price')}`,
    body: h('div', { style: 'display:grid;gap:16px' }, seg, amount.el, h('section', {}, h('h3', { class: 'label', style: 'margin-bottom:4px', text: 'Preview' }), preview)),
    footer: [h('button', { class: 'btn btn-secondary', type: 'button', text: 'Cancel', onclick: () => view.close() }), apply],
  });
}

function editItem(item, { focus } = {}) {
  const isNew = !item;
  const name = field('Name', { value: item?.name, autocomplete: 'off', required: true });
  const short = field('Short name for WhatsApp', { value: item?.display_name, max: SHORT_MAX, autocomplete: 'off',
    hint: 'WhatsApp lists show 24 characters. Leave empty to use the name.' });
  const variant = field('Variant', { value: item?.variant, placeholder: 'e.g. Half, Large', autocomplete: 'off' });
  const price = field('Price', { value: item ? money(item.current_price) : '', placeholder: '₹0', inputmode: 'decimal', required: true });
  const cat = selectField('Category', [{ value: '', label: 'No category' }, ...state.categories.map(c => ({ value: c.id, label: c.name }))], item?.category_id || '');
  const longHint = h('p', { class: 'hint' });
  const syncLong = () => {
    const over = !short.input.value && name.input.value.trim().length > SHORT_MAX;
    longHint.hidden = !over;
    longHint.textContent = over ? `The name is ${name.input.value.trim().length} characters and gets cut in WhatsApp. Add a short name.` : '';
  };
  name.input.addEventListener('input', syncLong);
  short.input.addEventListener('input', syncLong);
  syncLong();

  const save = h('button', { class: 'btn btn-primary', type: 'submit', form: 'item-form', text: isNew ? 'Add item' : 'Save changes' });
  const form = h('form', { id: 'item-form', style: 'display:grid;gap:16px', novalidate: true, onsubmit: e => { e.preventDefault(); submit(); } },
    name.el, short.el, longHint, h('div', { class: 'grid-2' }, variant.el, price.el), cat.el,
    !isNew ? h('div', { class: 'panel' },
      h('div', { class: 'panel-row panel-row-inline' }, h('div', { class: 'txt' }, h('strong', { text: 'Stock' }), h('span', { text: item.in_stock ? 'In stock' : item.stock_label })),
        h('button', { class: 'btn btn-secondary btn-sm', type: 'button', text: item.in_stock ? 'Mark out of stock' : 'Back in stock now',
          onclick: () => { view.close(); item.in_stock ? stockSheet([item]) : setStock([item], 'in_stock'); } })),
      h('div', { class: 'panel-row panel-row-inline' }, h('div', { class: 'txt' }, h('strong', { text: 'Delete item' }), h('span', { text: 'Items with past orders are made inactive instead.' })),
        h('button', { class: 'btn btn-danger btn-sm', type: 'button', onclick: () => removeItem(item) }, icon('trash', 'ico-sm'), 'Delete'))) : null);

  async function submit() {
    [name, price, short].forEach(f => f.setError(''));
    const p = parseMoney(price.input.value);
    let bad = false;
    if (!name.input.value.trim()) { name.setError('Enter a name.'); bad = true; }
    if (!(p > 0)) { price.setError('Enter a price more than ₹0.'); bad = true; }
    if (bad) return;
    const body = {
      name: name.input.value.trim(),
      display_name: short.input.value.trim() || null,
      variant: variant.input.value.trim() || null,
      current_price: p.toFixed(2),
      category_id: cat.select.value || null,
    };
    await busy(save, async () => {
      try {
        const saved = isNew ? await post(`${base}`, body) : await put(`${base}/${item.id}`, body);
        if (isNew) state.items = [...state.items, saved].sort((a, b) => a.name.localeCompare(b.name)); else replaceItems([saved]);
        view.close();
        toast(saved.warnings?.length ? saved.warnings[0].message : isNew ? `Added ${shown(saved)}` : 'Saved');
        await refreshCheck();
        renderItems();
      } catch (err) { (err.status === 422 ? price : name).setError(err.message); }
    });
  }

  const view = sheet({
    title: isNew ? 'Add item' : 'Edit item', body: form,
    footer: [h('button', { class: 'btn btn-secondary', type: 'button', text: 'Cancel', onclick: () => view.close() }), save],
    initialFocus: focus === 'short' ? short.input : name.input,
  });
}

async function removeItem(item) {
  try {
    const res = await del(`${base}/${item.id}`);
    closeAndReload(res.action === 'deleted' ? `Deleted ${shown(item)}` : `${shown(item)} has past orders, so it is now inactive`);
  } catch (err) { toastError(err); }
}

function closeAndReload(message) {
  document.querySelector('.sheet .sheet-head .icon-btn')?.click();
  toast(message);
  load();
}

// ── Menu check ──

function checkPanel() {
  const problems = state.check?.problems || [];
  if (!problems.length) return null;
  const list = h('ul', { hidden: !state.checkOpen }, problems.map(problemRow));
  const toggle = h('button', { type: 'button', 'aria-expanded': String(state.checkOpen), onclick: () => {
    state.checkOpen = !state.checkOpen;
    list.hidden = !state.checkOpen;
    toggle.setAttribute('aria-expanded', String(state.checkOpen));
  } }, icon('alert'), h('span', { class: 'grow', style: 'font-weight:600', text: `${plural(problems.length, 'thing')} to fix in the menu` }), icon(state.checkOpen ? 'up' : 'down'));
  return h('section', { class: 'check-panel' }, toggle, list);
}

function problemRow(p) {
  const items = p.item_ids.map(id => state.items.find(i => i.id === id)).filter(Boolean);
  let fix = null;
  if (p.code === 'zero_price' || p.code === 'long_name') {
    fix = h('button', { class: 'btn btn-secondary btn-sm', type: 'button', text: p.code === 'zero_price' ? 'Set price' : 'Add short name',
      onclick: () => items[0] && editItem(items[0], { focus: p.code === 'long_name' ? 'short' : 'price' }) });
  } else if (p.code === 'duplicate') {
    fix = h('button', { class: 'btn btn-secondary btn-sm', type: 'button', text: 'Hide copies' });
    fix.addEventListener('click', () => busy(fix, async () => {
      try {
        for (const i of items.slice(1)) await post(`${base}/${i.id}/active`, { active: false });
        toast(`Hid ${plural(items.length - 1, 'copy', 'copies')}`);
        load();
      } catch (err) { toastError(err); }
    }));
  } else if (p.code === 'price_mismatch') {
    const top = Math.max(...items.map(i => Number(i.current_price)));
    fix = h('button', { class: 'btn btn-secondary btn-sm', type: 'button', text: `Use ${money(top)} for all` });
    fix.addEventListener('click', () => busy(fix, async () => {
      try {
        for (const i of items) if (Number(i.current_price) !== top) await put(`${base}/${i.id}`, { current_price: top.toFixed(2) });
        toast(`All set to ${money(top)}`);
        load();
      } catch (err) { toastError(err); }
    }));
  }
  return h('li', { class: 'problem' }, h('p', { text: p.message }), fix);
}

// ── Categories ──

function renderCategories() {
  if (!state.loaded) { clear(parts.body, h('div', { class: 'cats' }, skeleton(4, 56))); return; }
  if (!state.categories.length) {
    clear(parts.body, emptyState('No categories yet', 'Group items like Breakfast, Meals, Drinks. Students see them in this order.',
      h('button', { class: 'btn btn-primary', type: 'button', onclick: addCategory }, icon('plus'), 'Add category')));
    return;
  }
  const list = h('ul', { class: 'cats', 'aria-label': 'Categories in display order' },
    state.categories.map((c, idx) => categoryRow(c, idx)));
  enableDrag(list);
  clear(parts.body, h('p', { class: 'hint', text: 'Students see categories in this order. Drag the handle or use the arrows.' }), list);
}

function categoryRow(c, idx) {
  const last = state.categories.length - 1;
  return h('li', { class: 'cat', dataset: { id: c.id, ...(c.is_active ? {} : { hidden: '' }) } },
    h('span', { class: 'icon-btn grip', 'aria-hidden': 'true', title: 'Drag to reorder' }, icon('grip')),
    h('button', { class: 'cat-name', type: 'button', onclick: () => renameCategory(c), 'aria-label': `Rename ${c.name}` },
      h('strong', { text: c.name }),
      h('span', { class: 'num', text: `${plural(c.item_count, 'item')}${c.is_active ? '' : ' · Hidden'}` })),
    h('button', { class: 'icon-btn', type: 'button', 'aria-label': `Move ${c.name} up`, disabled: idx === 0, onclick: () => moveCategory(idx, idx - 1) }, icon('up')),
    h('button', { class: 'icon-btn', type: 'button', 'aria-label': `Move ${c.name} down`, disabled: idx === last, onclick: () => moveCategory(idx, idx + 1) }, icon('down')),
    toggleSwitch(c.is_active, `Show ${c.name}`, on => hideCategory(c, on), { hideLabel: true }));
}

async function moveCategory(from, to) {
  if (to < 0 || to >= state.categories.length || from === to) return;
  const before = state.categories;
  const next = [...before];
  const [moved] = next.splice(from, 1);
  next.splice(to, 0, moved);
  state.categories = next;
  renderCategories();
  document.querySelector(`.cat[data-id="${CSS.escape(moved.id)}"] .cat-name`)?.focus();
  try {
    state.categories = await put(`${base}/categories/order`, { ids: next.map(c => c.id) });
  } catch (err) {
    state.categories = before;
    toastError(err, "Couldn't save the order. It's back as it was.");
    renderCategories();
  }
}

/** Pointer-based drag on the grip handle, so it works with touch and mouse alike. */
function enableDrag(list) {
  list.addEventListener('pointerdown', e => {
    const grip = e.target.closest('.grip');
    if (!grip) return;
    const row = grip.closest('.cat');
    const rows = [...list.children];
    const from = rows.indexOf(row);
    let to = from;
    e.preventDefault();
    grip.setPointerCapture(e.pointerId);
    row.dataset.dragging = '';
    const onMove = ev => {
      rows.forEach(r => delete r.dataset.over);
      const target = rows.find(r => { const b = r.getBoundingClientRect(); return ev.clientY >= b.top && ev.clientY < b.bottom; });
      if (!target || target === row) { to = from; return; }
      const idx = rows.indexOf(target);
      to = idx;
      target.dataset.over = idx < from ? 'before' : 'after';
    };
    const onUp = () => {
      grip.removeEventListener('pointermove', onMove);
      rows.forEach(r => { delete r.dataset.over; delete r.dataset.dragging; });
      moveCategory(from, to);
    };
    grip.addEventListener('pointermove', onMove);
    grip.addEventListener('pointerup', onUp, { once: true });
    grip.addEventListener('pointercancel', onUp, { once: true });
  });
}

async function hideCategory(c, on) {
  try {
    const updated = await patch(`${base}/categories/${c.id}`, { is_active: on });
    state.categories = state.categories.map(x => x.id === c.id ? updated : x);
    toast(on ? `${c.name} is shown` : `${c.name} is hidden from students`);
  } catch (err) { toastError(err); }
  renderCategories();
}

function categorySheet(title, initial, saveLabel, run) {
  const name = field('Name', { value: initial, autocomplete: 'off' });
  const save = h('button', { class: 'btn btn-primary', type: 'submit', form: 'cat-form', text: saveLabel });
  const form = h('form', { id: 'cat-form', novalidate: true, onsubmit: async e => {
    e.preventDefault();
    const value = name.input.value.trim();
    if (!value) { name.setError('Enter a name.'); return; }
    await busy(save, async () => {
      try { await run(value); view.close(); renderCategories(); }
      catch (err) { name.setError(err.status === 409 ? 'You already have a category with this name.' : err.message); }
    });
  } }, name.el);
  const view = sheet({ title, body: form, footer: [h('button', { class: 'btn btn-secondary', type: 'button', text: 'Cancel', onclick: () => view.close() }), save] });
}

function addCategory() {
  categorySheet('Add category', '', 'Add category', async value => {
    const created = await post(`${base}/categories`, { name: value });
    state.categories = [...state.categories, created];
    toast(`Added ${created.name}`);
  });
}

function renameCategory(c) {
  categorySheet('Rename category', c.name, 'Save changes', async value => {
    const updated = await patch(`${base}/categories/${c.id}`, { name: value });
    state.categories = state.categories.map(x => x.id === c.id ? updated : x);
    toast('Saved');
  });
}

// ── History ──

const FIELD_LABEL = {
  price: 'Price', name: 'Name', display_name: 'Short name', variant: 'Variant', category: 'Category', active: 'Active',
  stock: 'Stock', created: 'Added', deleted: 'Deleted', prep_time_minutes: 'Prep time', position: 'Position',
  slot_capacity: 'Slot limit', refund_after_prep: 'Refund after prep',
};

async function loadHistory() {
  try { state.history = await api(`${base}/history?limit=100`); } catch (err) { state.history = err; }
  if (state.tab === 'history') renderHistory();
}

function renderHistory() {
  const rows = state.history;
  if (rows === null) { clear(parts.body, h('div', { class: 'history' }, skeleton(5, 60))); return; }
  if (rows instanceof Error) { clear(parts.body, errorState(rows.message, loadHistory)); return; }
  if (!rows.length) { clear(parts.body, emptyState('No changes yet', 'Every price, name and stock change shows here with who made it.')); return; }
  const fmtValue = (f, v) => {
    if (v === null || v === undefined || v === '') return '—';
    if (f === 'price' || f === 'created') return Number.isFinite(Number(v)) ? money(v) : v;
    if (f === 'active') return /^true$/i.test(String(v)) ? 'On' : 'Off';
    if (f === 'category') return state.categories.find(c => c.id === v)?.name || v;
    if (f === 'position') return Number.isFinite(Number(v)) ? String(Number(v) + 1) : v;
    return v;
  };
  clear(parts.body, h('ol', { class: 'history' }, rows.map(r => {
    const at = toDate(r.at);
    const sameDay = at.toDateString() === new Date().toDateString();
    const label = FIELD_LABEL[r.field] || r.field;
    const change = r.field === 'created' ? `Added at ${fmtValue('price', r.new)}`
      : r.field === 'deleted' ? 'Deleted'
        : `${label}: ${fmtValue(r.field, r.old)} → ${fmtValue(r.field, r.new)}`;
    return h('li', { class: 'hist' },
      h('div', { class: 'hist-top' }, h('strong', { text: r.subject || 'Menu' }),
        h('time', { datetime: r.at, text: sameDay ? clockTime(at) : `${dayLabel(at)}, ${clockTime(at)}` })),
      h('p', { text: r.staff ? `${change} · ${r.staff}` : change }));
  })));
}
