// Areas and their sub-areas: add, rename inline, move up/down (PUT .../order with every id once),
// hide/show. Names are unique case-insensitively; the server answers 409 for a clash.
import { post, patch, put } from './api.js';
import { h, icon, clear, plural, toast, toastError, errorState, emptyState } from '/dashboard/ui.js';
import { viewHead, dot, loadingRows } from './util.js';
import { getAreas, forgetAreas, forgetShops } from './store.js';

let areas = [];
let hostEl = null;
let listEl = null;
let working = false;   // one change at a time, so a double click can't reorder twice

export async function render(host) {
  hostEl = host;
  const addForm = nameForm('New area name', 'Add area', async name => {
    await post('/areas', { name });
    toast(`${name} added`);
  });
  listEl = h('div', { class: 'adm-stack' }, loadingRows(3));
  clear(host,
    viewHead('Areas'),
    h('p', { class: 'hint lead', text: 'Areas and sub-areas are what students pick in WhatsApp before they see shops. The order here is the order in the bot.' }),
    h('div', { class: 'panel' }, h('div', { class: 'panel-row' }, addForm)),
    listEl);
  await load();
}

async function load() {
  try {
    areas = await getAreas(true);
  } catch (err) {
    if (hostEl.isConnected) clear(listEl, errorState(err.message || "Couldn't load areas.", load));
    return;
  }
  if (hostEl.isConnected) draw();
}

/** Runs one change, then reloads the list. Shops show area names, so their cache goes too. */
async function change(run, button) {
  if (working) return;
  working = true;
  if (button) button.disabled = true;
  try {
    await run();
    forgetAreas();
    forgetShops();
    await load();
  } catch (err) {
    toastError(err);
    if (button) button.disabled = false;
  } finally {
    working = false;
  }
}

/** Label + input + submit. onSubmit(name) may throw; a 409 shows under the input. */
function nameForm(label, submitLabel, onSubmit, initial = '', onCancel) {
  const id = `a${Math.random().toString(36).slice(2, 8)}`;
  const input = h('input', { id, class: 'input', value: initial, maxlength: 60, autocomplete: 'off' });
  const error = h('p', { class: 'error-text', hidden: true, id: `${id}-err` });
  const submit = h('button', { type: 'submit', class: 'btn btn-primary btn-sm', text: submitLabel });
  const form = h('form', { class: 'name-form', novalidate: true },
    h('label', { class: 'label', for: id, text: label }),
    h('div', { class: 'row wrap' }, h('div', { class: 'grow' }, input), submit,
      onCancel ? h('button', { type: 'button', class: 'btn btn-ghost btn-sm', onclick: onCancel, text: 'Cancel' }) : null),
    error);
  form.addEventListener('submit', async e => {
    e.preventDefault();
    const name = input.value.trim();
    const fail = text => { error.textContent = text; error.hidden = !text; input.setAttribute('aria-invalid', text ? 'true' : 'false'); };
    if (!name) { fail('Enter a name.'); return; }
    if (name === initial) { onCancel?.(); return; }
    if (working || submit.disabled) return;
    working = true;
    submit.disabled = true;
    try {
      await onSubmit(name);
      fail('');
      input.value = '';
      forgetAreas();
      forgetShops();
      working = false;
      await load();
    } catch (err) {
      if (err.status === 409) fail(err.message || 'That name is already used.'); else toastError(err);
    } finally {
      working = false;
      submit.disabled = false;
    }
  });
  if (onCancel) form.addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); onCancel(); } });
  return form;
}

function moveIds(list, index, delta) {
  const ids = list.map(x => x.id);
  const [id] = ids.splice(index, 1);
  ids.splice(index + delta, 0, id);
  return ids;
}

/** One row: name, shop count, shown/hidden, and the actions. Used for areas and sub-areas. */
function row({ item, kind, index, siblings, onRename, onMove, onToggle }) {
  const wrap = h('div', { class: `area-row${kind === 'sub' ? ' area-sub' : ''}`, dataset: item.is_active === false ? { hidden: '' } : {} });
  const label = kind === 'sub' ? 'sub-area' : 'area';
  const show = () => clear(wrap,
    h('div', { class: 'area-name' },
      h('strong', { text: item.name }),
      h('span', { class: 'hint', text: plural(Number(item.shop_count ?? 0), 'shop') })),
    dot(item.is_active === false ? 'off' : 'ready', item.is_active === false ? 'Hidden' : 'Shown'),
    h('div', { class: 'area-actions' },
      h('button', { type: 'button', class: 'icon-btn', 'aria-label': `Move ${item.name} up`, disabled: index === 0,
        onclick: e => onMove(moveIds(siblings, index, -1), e.currentTarget) }, icon('up')),
      h('button', { type: 'button', class: 'icon-btn', 'aria-label': `Move ${item.name} down`, disabled: index === siblings.length - 1,
        onclick: e => onMove(moveIds(siblings, index, 1), e.currentTarget) }, icon('down')),
      h('button', { type: 'button', class: 'btn btn-ghost btn-sm', onclick: edit, 'aria-label': `Rename ${item.name}` }, icon('pencil', 'ico-sm'), h('span', { text: 'Rename' })),
      h('button', { type: 'button', class: 'btn btn-secondary btn-sm', onclick: e => onToggle(e.currentTarget),
        text: item.is_active === false ? 'Show' : 'Hide', 'aria-label': `${item.is_active === false ? 'Show' : 'Hide'} ${label} ${item.name}` })));
  function edit() {
    const form = nameForm(`Rename ${label}`, 'Save', onRename, item.name, () => { show(); wrap.querySelector('[aria-label^="Rename"]')?.focus(); });
    clear(wrap, form);
    form.querySelector('input').focus();
    form.querySelector('input').select();
  }
  show();
  return wrap;
}

function draw() {
  if (!areas.length) {
    clear(listEl, emptyState('No areas yet.', 'Add the first one above, then add its sub-areas.'));
    return;
  }
  clear(listEl, areas.map((area, i) => {
    const subs = area.sub_areas || [];
    const addSub = nameForm(`New sub-area in ${area.name}`, 'Add sub-area', async name => {
      await post(`/areas/${area.id}/sub-areas`, { name });
      toast(`${name} added to ${area.name}`);
    });
    return h('section', { class: 'panel area', 'aria-label': area.name },
      row({
        item: area, kind: 'area', index: i, siblings: areas,
        onRename: async name => { await patch(`/areas/${area.id}`, { name }); toast('Area renamed'); },
        onMove: (ids, btn) => change(() => put('/areas/order', { ids }), btn),
        onToggle: btn => change(async () => {
          await patch(`/areas/${area.id}`, { is_active: area.is_active === false });
          toast(area.is_active === false ? `${area.name} is shown again` : `${area.name} is hidden from the bot`);
        }, btn),
      }),
      h('div', { class: 'area-subs' },
        subs.length ? subs.map((sa, j) => row({
          item: sa, kind: 'sub', index: j, siblings: subs,
          onRename: async name => { await patch(`/sub-areas/${sa.id}`, { name }); toast('Sub-area renamed'); },
          onMove: (ids, btn) => change(() => put(`/areas/${area.id}/sub-areas/order`, { ids }), btn),
          onToggle: btn => change(async () => {
            await patch(`/sub-areas/${sa.id}`, { is_active: sa.is_active === false });
            toast(sa.is_active === false ? `${sa.name} is shown again` : `${sa.name} is hidden from the bot`);
          }, btn),
        })) : h('p', { class: 'hint area-none', text: 'No sub-areas yet. Shops need one.' }),
        h('div', { class: 'area-add' }, addSub)));
  }));
}
