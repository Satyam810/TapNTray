// Vendor logins: one row per staff login. Create and reset both return a generated password that is
// shown once. Reset needs the master PIN and an authenticator code. Disable blocks the login at once.
// #/vendors?missing=1 (from the Overview) also lists the shops that have no login yet, each with
// "Add login"; &shop=<id> narrows that list to one shop.
import { api, post } from './api.js';
import { h, icon, clear, plural, sheet, field, selectField, toggleSwitch, toast, toastError, busy, errorState, emptyState } from '/dashboard/ui.js';
import { viewHead, dataTable, dot, searchBox, filterSelect, loadingRows, dateTime, secretBlock, showSecretSheet } from './util.js';
import { shopOptions, getShops } from './store.js';

const state = { staff: [], query: '', filter: 'all' };
let table = null;
let countEl = null;
let missingHost = null;

export async function render(host, params = {}) {
  const search = searchBox('Search logins', state.query, v => { state.query = v; applyFilter(); }, 'Search by username or shop');
  const filter = filterSelect('Show', [
    { value: 'all', label: 'All logins' },
    { value: 'active', label: 'Active' },
    { value: 'disabled', label: 'Disabled' },
  ], state.filter, v => { state.filter = v; applyFilter(); });
  const addBtn = h('button', { type: 'button', class: 'btn btn-primary', onclick: openCreate }, icon('plus'), h('span', { text: 'Add login' }));
  countEl = h('p', { class: 'tb-count', 'aria-live': 'polite' });

  table = dataTable({
    caption: 'Vendor logins',
    columns: [
      { key: 'username', label: 'Username', render: s => h('strong', { class: 'mono', text: s.username }) },
      { key: 'shop_name', label: 'Shop' },
      { key: 'is_active', label: 'Status', value: s => (s.is_active ? 1 : 0), render: s => dot(s.is_active ? 'ready' : 'off', s.is_active ? 'Active' : 'Disabled') },
      { key: 'created_at', label: 'Created', render: s => h('span', { class: 'num', text: dateTime(s.created_at) }) },
      { key: 'actions', label: 'Actions', sortable: false, cls: 'c-actions', render: s => h('div', { class: 'row-actions' },
        h('button', { type: 'button', class: 'btn btn-secondary btn-sm', onclick: () => openReset(s), 'aria-label': `Reset password for ${s.username}` },
          icon('key', 'ico-sm'), h('span', { text: 'Reset password' })),
        toggleSwitch(!!s.is_active, `Login ${s.username} enabled`, (on, input) => setActive(s, on, input), { hideLabel: true })) },
    ],
    initialSort: { key: 'shop_name', dir: 1 },
    empty: () => (state.staff.length
      ? emptyState('No logins match.', 'Clear the search or pick another filter.')
      : emptyState('No vendor logins yet.', 'Add one so a shop can sign in to its dashboard.', h('button', { type: 'button', class: 'btn btn-primary', onclick: openCreate, text: 'Add login' }))),
  });

  const body = h('div', { class: 'adm-stack' }, loadingRows());
  const missing = params.missing ? h('div') : null;
  clear(host, viewHead('Vendors', addBtn), missing, h('div', { class: 'toolbar' }, search.el, filter.el, countEl), body);
  if (missing) showMissing(missing, params.shop || '');
  try {
    state.staff = await api('/staff');
  } catch (err) {
    if (host.isConnected) clear(body, errorState(err.message || "Couldn't load vendor logins.", () => render(host)));
    return;
  }
  if (!host.isConnected) return;
  clear(body, table.el);
  applyFilter();
}

function applyFilter() {
  if (!table) return;
  const q = state.query.trim().toLowerCase();
  const rows = state.staff.filter(s => {
    if (state.filter === 'active' && !s.is_active) return false;
    if (state.filter === 'disabled' && s.is_active) return false;
    return !q || [s.username, s.shop_name].some(v => String(v || '').toLowerCase().includes(q));
  });
  table.setRows(rows);
  countEl.textContent = rows.length === state.staff.length ? plural(rows.length, 'login') : `${rows.length} of ${state.staff.length} logins`;
}

async function reload() {
  try { state.staff = await api('/staff'); applyFilter(); } catch { /* keep the old list */ }
}

async function setActive(staff, on, input) {
  input.disabled = true;
  try {
    await post(`/staff/${staff.id}/active`, { active: on });
    staff.is_active = on;
    toast(on ? `${staff.username} can sign in again` : `${staff.username} is disabled and signed out on their next action`);
    applyFilter();
  } catch (err) {
    input.checked = !on;   // roll back
    toastError(err);
  } finally {
    input.disabled = false;
  }
}

async function openCreate(presetShop = '') {
  let options;
  try { options = await shopOptions(); } catch (err) { toastError(err, "Couldn't load shops. Try again."); return; }
  if (!options.length) { toast('Add a shop first.', { kind: 'error' }); return; }
  const username = field('Username', { max: 40, autocomplete: 'off', hint: 'Lowercase letters, digits, dots or dashes. The shop owner signs in with it.' });
  username.input.autocapitalize = 'none';
  username.input.spellcheck = false;
  const shop = selectField('Shop', [{ value: '', label: 'Pick a shop' }, ...options], typeof presetShop === 'string' ? presetShop : '');
  const save = h('button', { type: 'submit', class: 'btn btn-primary', text: 'Create login' });
  const cancel = h('button', { type: 'button', class: 'btn btn-secondary', text: 'Cancel' });
  const form = h('form', { class: 'sheet-form', novalidate: true }, username.el, shop.el,
    h('p', { class: 'hint', text: 'A password is generated for you and shown once on the next step.' }));
  const s = sheet({ title: 'Add a vendor login', body: form, footer: [cancel, save] });
  cancel.addEventListener('click', s.close);
  save.addEventListener('click', () => form.requestSubmit());
  form.addEventListener('submit', e => {
    e.preventDefault();
    if (save.disabled) return;
    const name = username.input.value.trim();
    username.setError(name ? '' : 'Enter a username.');
    if (!name) return;
    if (!shop.select.value) { toast('Pick a shop.', { kind: 'error' }); shop.select.focus(); return; }
    busy(save, async () => {
      try {
        const created = await post('/staff', { username: name, shop_id: shop.select.value });
        if (!created?.password) throw new Error('The login was created but no password came back. Reset it to get one.');
        showSecretSheet('Login created', `Password for ${created.username || name}`, created.password,
          `Shop: ${shop.select.selectedOptions[0]?.textContent || ''}`);
        reload();
        if (missingHost) showMissing(missingHost, '', true);
      } catch (err) {
        if (err.status === 409) username.setError(err.message || 'That username is taken.'); else toastError(err);
      }
    });
  });
}

function openReset(staff) {
  const pin = field('Master PIN', { type: 'password', autocomplete: 'off' });
  const code = field('Authenticator code', { inputmode: 'numeric', autocomplete: 'one-time-code', hint: '6 digits from the app, or a recovery code.' });
  code.input.maxLength = 20;
  const go = h('button', { type: 'submit', class: 'btn btn-primary', text: 'Reset password' });
  const cancel = h('button', { type: 'button', class: 'btn btn-secondary', text: 'Cancel' });
  const errorEl = h('p', { class: 'error-text', role: 'alert', hidden: true });
  const form = h('form', { class: 'sheet-form', novalidate: true },
    h('p', { text: `This makes a new password for ${staff.username} (${staff.shop_name || 'no shop'}). The old one stops working straight away.` }),
    pin.el, code.el, errorEl);
  const s = sheet({ title: 'Reset password', body: form, footer: [cancel, go] });
  cancel.addEventListener('click', s.close);
  go.addEventListener('click', () => form.requestSubmit());
  form.addEventListener('submit', e => {
    e.preventDefault();
    if (go.disabled) return;
    const p = pin.input.value;
    const c = code.input.value.replace(/\s+/g, '');
    if (!p || !c) { errorEl.textContent = 'Enter the master PIN and the code.'; errorEl.hidden = false; return; }
    busy(go, async () => {
      try {
        const res = await post(`/staff/${staff.id}/reset-password`, { master_pin: p, totp_code: c });
        if (!res?.password) throw new Error("The password was reset but didn't come back. Reset it again.");
        // Swap the sheet's content for the one-time password; the PIN never stays in the DOM
        clear(s.body, secretBlock(`New password for ${staff.username}`, res.password));
        const done = h('button', { type: 'button', class: 'btn btn-primary', text: 'Done', onclick: s.close });
        s.setFooter(done);
        done.focus();
      } catch (err) {
        code.input.value = '';
        errorEl.textContent = err.status === 403 ? "The PIN or code didn't match. Use a fresh code." : (err.message || "Couldn't reset. Try again.");
        errorEl.hidden = false;
      }
    });
  });
}

// ── Shops without a login (from the Overview's "Needs attention") ──

/** Same rule as Shops → "No login": no staff login and not hidden. */
async function showMissing(host, onlyShop, fresh = false) {
  missingHost = host;
  let shops;
  try { shops = await getShops(fresh); } catch (err) { clear(host, errorState(err.message || "Couldn't load shops.", () => showMissing(host, onlyShop))); return; }
  if (!host.isConnected) return;
  const list = shops
    .filter(s => Number(s.staff_count) === 0 && s.status !== 'hidden')
    .filter(s => !onlyShop || String(s.id) === onlyShop)
    .sort((a, b) => a.name.localeCompare(b.name));
  if (!list.length) {
    clear(host, h('p', { class: 'banner', role: 'status', text: 'Every shop has a vendor login now.' }));
    return;
  }
  clear(host, h('section', { class: 'adm-section', 'aria-labelledby': 'missing-head' },
    h('div', { class: 'section-head' },
      h('h3', { id: 'missing-head', text: `${plural(list.length, 'shop')} without a login` }),
      h('a', { class: 'link-btn', href: '#/vendors', text: 'Hide' })),
    h('ul', { class: 'needs' }, list.map(s => h('li', { class: 'need need-row' },
      h('span', { class: 'grow' }, h('strong', { text: s.name }), h('span', { class: 'need-meta', text: [s.sub_area_name, s.area_name].filter(Boolean).join(' · ') || 'Nobody can accept its orders yet.' })),
      h('button', { type: 'button', class: 'btn btn-secondary btn-sm', onclick: () => openCreate(String(s.id)), 'aria-label': `Add a login for ${s.name}` },
        icon('plus', 'ico-sm'), h('span', { text: 'Add login' })))))));
}
