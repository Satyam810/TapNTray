// Admin building blocks on top of the dashboard's ui.js: IST dates, the sortable data table,
// filters, status dots, and the "shown once" password sheet. Nothing is parsed as HTML: text nodes only.
import { h, icon, clear, sheet, toast, toDate, emptyState } from '/dashboard/ui.js';

// ── Dates (IST) ──

const TZ = 'Asia/Kolkata';
const ymdFmt = new Intl.DateTimeFormat('en-CA', { timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit' });
const dateTimeFmt = new Intl.DateTimeFormat('en-GB', { timeZone: TZ, day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit', hour12: true });
const dayFmt = new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', weekday: 'short', day: 'numeric', month: 'short' });
const intFmt = new Intl.NumberFormat('en-IN');

/** Today's date in IST as YYYY-MM-DD. */
export const todayIST = () => ymdFmt.format(new Date());

/** "2026-10-16" + n days, as YYYY-MM-DD (calendar maths, no time zone involved). */
export function addDays(ymd, n) {
  const d = new Date(`${ymd}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

export function daysBetween(from, to) {
  return Math.round((new Date(`${to}T12:00:00Z`) - new Date(`${from}T12:00:00Z`)) / 86400000);
}

/** "16 Oct, 3:05 pm" in IST, or "" when empty. */
export const dateTime = value => (value ? dateTimeFmt.format(toDate(value)) : '');

/** "2026-10-16" -> "Fri, 16 Oct" */
export const ymdLabel = ymd => (ymd ? dayFmt.format(new Date(`${String(ymd).slice(0, 10)}T00:00:00Z`)) : '');

export const int = n => intFmt.format(Number(n || 0));

export const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];   // 0 = Monday, as in opening hours

/** Reads a list from the first key that holds an array. */
export function arr(...values) {
  for (const v of values) if (Array.isArray(v)) return v;
  return [];
}

/** First value that is a finite number (or numeric string). */
export function numOf(...values) {
  for (const v of values) if (v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v))) return Number(v);
  return null;
}

// ── Page pieces ──

/** Screen heading. The h2 carries the id the <main> is labelled by. */
export function viewHead(title, ...actions) {
  return h('div', { class: 'adm-head' },
    h('h2', { id: 'view-title', text: title }),
    actions.length ? h('div', { class: 'adm-head-actions' }, actions) : null);
}

/** Status: a dot plus a word, never colour alone. tone: new | preparing | ready | late | off */
export function dot(tone, text) {
  return h('span', { class: 'status', dataset: { s: tone }, text });
}

let seq = 0;
/** Search box with a real (visually hidden) label. */
export function searchBox(label, value, onInput, placeholder = 'Search') {
  const id = `s${++seq}`;
  const input = h('input', { id, class: 'input', type: 'search', value, placeholder, autocomplete: 'off', spellcheck: 'false' });
  input.addEventListener('input', () => onInput(input.value));
  return { el: h('div', { class: 'input-icon tb-search' }, h('label', { class: 'sr-only', for: id, text: label }), icon('search'), input), input };
}

/** Compact labelled select for toolbars. options: [{value, label}] */
export function filterSelect(label, options, value, onChange) {
  const id = `s${++seq}`;
  const select = h('select', { id, class: 'select' },
    options.map(o => h('option', { value: o.value, selected: o.value === value, text: o.label })));
  select.addEventListener('change', () => onChange(select.value));
  return { el: h('div', { class: 'tb-field' }, h('label', { class: 'label', for: id, text: label }), select), select };
}

/** Labelled date input for toolbars. */
export function dateInput(label, value, onChange) {
  const id = `s${++seq}`;
  const input = h('input', { id, class: 'input num', type: 'date', value });
  input.addEventListener('change', () => onChange(input.value));
  return { el: h('div', { class: 'tb-field' }, h('label', { class: 'label', for: id, text: label }), input), input };
}

export const loadingRows = (n = 4) => h('div', { class: 'tbl-wrap' },
  Array.from({ length: n }, () => h('div', { class: 'skel skel-row', 'aria-hidden': 'true' })));

// ── Data table ──
//
// columns: [{key, label, value?: row => sortable value, render?: row => node|text, num?, primary?, sortable?,
//            cls?: extra cell class, hideLabel?: column name for screen readers only}]
// The table owns sorting; the screen owns searching and filtering and calls setRows().
// Below 768px rows stack: each cell shows its column label before the value.

export function dataTable({ columns, caption, rowKey = r => r.id, onOpen, openLabel, selection, empty, initialSort }) {
  let rows = [];
  let sort = initialSort || { key: null, dir: 1 };
  const tbody = h('tbody');
  const headRow = h('tr');
  const table = h('table', { class: 'tbl tbl-stack' }, caption ? h('caption', { class: 'sr-only', text: caption }) : null,
    h('thead', null, headRow), tbody);
  const wrap = h('div', { class: 'tbl-wrap' }, table);
  const emptyEl = h('div', { hidden: true });
  const el = h('div', { class: 'tbl-block' }, wrap, emptyEl);
  let allBox = null;

  const valueOf = (col, row) => (col.value ? col.value(row) : row[col.key]);

  function renderHead() {
    const cells = [];
    if (selection) {
      allBox = h('input', { type: 'checkbox', class: 'check', 'aria-label': 'Select all shown rows' });
      allBox.addEventListener('change', () => {
        for (const r of rows) { if (allBox.checked) selection.set.add(rowKey(r)); else selection.set.delete(rowKey(r)); }
        renderBody();
        selection.onChange();
      });
      cells.push(h('th', { class: 'c-check', scope: 'col' }, h('label', { class: 'check-hit' }, allBox)));
    }
    for (const col of columns) {
      const sortable = col.sortable !== false;
      const state = sort.key === col.key ? (sort.dir === 1 ? 'ascending' : 'descending') : 'none';
      const th = h('th', { scope: 'col', class: [col.num ? 'r' : '', col.cls || ''].join(' ').trim(), 'aria-sort': sortable ? state : null });
      if (sortable) {
        th.append(h('button', {
          type: 'button', class: 'th-sort',
          onclick: () => {
            sort = sort.key === col.key ? { key: col.key, dir: -sort.dir } : { key: col.key, dir: col.num ? -1 : 1 };
            renderHead();
            renderBody();
          },
        }, col.label, icon(state === 'descending' ? 'down' : 'up', `ico-sm sort-ico${state === 'none' ? ' sort-idle' : ''}`)));
      } else if (col.hideLabel) {
        th.append(h('span', { class: 'sr-only', text: col.label }));
      } else {
        th.textContent = col.label;
      }
      cells.push(th);
    }
    clear(headRow, cells);
  }

  function sorted() {
    if (!sort.key) return rows;
    const col = columns.find(c => c.key === sort.key);
    if (!col) return rows;
    return [...rows].sort((a, b) => {
      const va = valueOf(col, a);
      const vb = valueOf(col, b);
      const ea = va === null || va === undefined || va === '';
      const eb = vb === null || vb === undefined || vb === '';
      if (ea || eb) return ea === eb ? 0 : ea ? 1 : -1;   // empty values always last
      if (typeof va === 'number' && typeof vb === 'number') return (va - vb) * sort.dir;
      return String(va).localeCompare(String(vb), 'en', { numeric: true, sensitivity: 'base' }) * sort.dir;
    });
  }

  function cell(col, row) {
    const content = col.render ? col.render(row) : valueOf(col, row);
    const td = h('td', { class: [col.num ? 'r' : '', col.primary ? 'c-primary' : '', col.cls || ''].join(' ').trim(), 'data-label': col.label });
    if (col.primary && onOpen) {
      td.append(h('button', { type: 'button', class: 'cell-link', 'aria-label': openLabel ? openLabel(row) : null, onclick: () => onOpen(row) },
        content ?? ''));
    } else {
      td.append(content === null || content === undefined || content === '' ? h('span', { class: 'muted', text: '–' }) : content);
    }
    return td;
  }

  function renderBody() {
    const list = sorted();
    wrap.hidden = !list.length;
    emptyEl.hidden = !!list.length;
    clear(emptyEl, list.length ? null : (typeof empty === 'function' ? empty() : empty || emptyState('Nothing to show.', '')));
    clear(tbody, list.map(row => {
      const key = rowKey(row);
      const tr = h('tr', { dataset: onOpen ? { open: '' } : {} });
      if (selection) {
        const box = h('input', { type: 'checkbox', class: 'check', checked: selection.set.has(key), 'aria-label': `Select ${selection.label(row)}` });
        box.addEventListener('change', () => {
          if (box.checked) selection.set.add(key); else selection.set.delete(key);
          if (box.checked) tr.dataset.selected = ''; else delete tr.dataset.selected;
          syncAll();
          selection.onChange();
        });
        if (selection.set.has(key)) tr.dataset.selected = '';
        tr.append(h('td', { class: 'c-check', 'data-label': 'Select' }, h('label', { class: 'check-hit' }, box)));
      }
      for (const col of columns) tr.append(cell(col, row));
      if (onOpen) {
        // The whole row opens the item; controls inside it keep their own clicks
        tr.addEventListener('click', e => {
          if (e.target.closest('button, input, select, a, label, textarea')) return;
          onOpen(row);
        });
      }
      return tr;
    }));
    syncAll();
  }

  function syncAll() {
    if (!allBox) return;
    const keys = rows.map(rowKey);
    const n = keys.filter(k => selection.set.has(k)).length;
    allBox.checked = n > 0 && n === keys.length;
    allBox.indeterminate = n > 0 && n < keys.length;
  }

  renderHead();
  return {
    el,
    setRows(next) { rows = next; renderBody(); },
    refresh: renderBody,
  };
}

// ── Copy and "shown once" secrets ──

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

/** The body of a sheet that shows a generated password once, with a Copy button. */
export function secretBlock(label, value, note) {
  const id = `s${++seq}`;
  const input = h('input', { id, class: 'input secret num', readonly: true, value, spellcheck: 'false', autocomplete: 'off' });
  input.addEventListener('focus', () => input.select());
  const copyBtn = h('button', { type: 'button', class: 'btn btn-secondary' }, icon('copy'), h('span', { text: 'Copy' }));
  copyBtn.addEventListener('click', async () => {
    if (await copyText(value)) {
      copyBtn.lastChild.textContent = 'Copied';
      toast('Password copied');
    } else {
      input.focus();
      toast("Couldn't copy. The password is selected: copy it by hand.", { kind: 'error' });
    }
  });
  return h('div', { class: 'secret-block' },
    h('div', { class: 'field' }, h('label', { class: 'label', for: id, text: label }), h('div', { class: 'row' }, h('div', { class: 'grow' }, input), copyBtn)),
    h('div', { class: 'banner banner-warn', role: 'note' }, icon('alert'),
      h('p', { class: 'grow', text: "This password won't be shown again. Copy it now and send it to the shop owner." })),
    note ? h('p', { class: 'hint', text: note }) : null);
}

/** Opens a sheet that shows a generated password once. */
export function showSecretSheet(title, label, value, note) {
  const done = h('button', { type: 'button', class: 'btn btn-primary', text: 'Done' });
  const s = sheet({ title, body: secretBlock(label, value, note), footer: [done] });
  done.addEventListener('click', s.close);
  return s;
}

/** Turns an audit old/new pair into "field: old → new" lines (text only). */
export function changeLines(oldValue, newValue) {
  const parse = v => {
    if (v === null || v === undefined || v === '') return null;
    if (typeof v === 'string') { try { return JSON.parse(v); } catch { return v; } }
    return v;
  };
  const a = parse(oldValue);
  const b = parse(newValue);
  const show = v => {
    if (v === null || v === undefined || v === '') return 'empty';
    if (typeof v === 'object') { const s = JSON.stringify(v); return s.length > 120 ? `${s.slice(0, 117)}…` : s; }
    return String(v);
  };
  const isObj = v => v && typeof v === 'object' && !Array.isArray(v);
  if (isObj(a) || isObj(b)) {
    const keys = [...new Set([...Object.keys(a || {}), ...Object.keys(b || {})])];
    return keys.map(k => {
      if (!a || !(k in a)) return `${k}: ${show(b[k])}`;
      if (!b || !(k in b)) return `${k}: ${show(a[k])} → removed`;
      return `${k}: ${show(a[k])} → ${show(b[k])}`;
    });
  }
  if (a === null && b === null) return [];
  if (a === null) return [show(b)];
  if (b === null) return [`${show(a)} → removed`];
  return [`${show(a)} → ${show(b)}`];
}
