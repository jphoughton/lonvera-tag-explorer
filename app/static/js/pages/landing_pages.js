// Landing pages: an all-traffic same-day table, then the funnel for all products and per product, each also split by checkout (metrics as rows, days as columns, window total last), each its own card in a grid.
// Every figure is computed by the server (app/lp_funnel_view.py) from Upstack counts loaded ahead of time.
import { h, fmt, isNum, href, apiWindow, globalParams, rerender } from '../util.js';
import { api } from '../api.js';
import { setRangeInfo } from '../controls.js';
import { breadcrumbs } from '../components.js';
import { pageHeader } from '../ui/pagehead.js';

const DASH = '–';
const FORMAT = { money: fmt.money, money2: fmt.money2, int: fmt.int, rate: fmt.rate, roas: fmt.roas };
const GROUP_START = new Set(['atc', 'checkouts', 'purchases', 'cpa']);          // a heavier rule above each funnel step
const FUNNEL_START = new Set(['starts', 'purchases']);
const STORE_START = new Set(['sessions_landing', 'new_customers', 'nc_per_session']);
const failed = (e) => h('div', { class: 'ldg-error' }, `This section could not be loaded: ${e && e.message ? e.message : 'unknown error'}.`);

function metricTable(d, metrics, values, testid, groups) {
  const title = (c) => (c.key === 'total' ? 'Total' : c.partial ? 'Today' : c.label || fmt.day(c.key));
  const cls = (c) => `num${c.key === 'total' ? ' ldg-total' : ''}${c.partial ? ' ldg-today' : ''}`;
  const table = h('table', { class: 'ldg-table', 'data-testid': testid },
    h('thead', null, h('tr', null, h('th', { class: 'labelcol', scope: 'col' }, 'Metric'), d.columns.map((c) => h('th', { class: cls(c), scope: 'col' }, title(c))))),
    h('tbody', null, metrics.map((m) => h('tr', { 'data-k': m.key, class: groups.has(m.key) ? 'ldg-group' : null }, h('th', { class: 'labelcol', scope: 'row' }, m.label),
      values[m.key].map((v, i) => h('td', { class: cls(d.columns[i]), 'data-col': d.columns[i].key }, isNum(v) ? FORMAT[m.format](v) : DASH))))));
  const wrap = h('div', { class: 'ldg-scroll' }, table);
  requestAnimationFrame(() => { wrap.scrollLeft = wrap.scrollWidth; });         // newest days and the total in view
  return wrap;
}

// today: 'include' (completed days, today beside them), 'hide' (completed days only), 'only' (today alone). Today is in the total only when the range ends today.
function pickColumns(d, mode) {
  const keep = d.columns.map((c, i) => i).filter((i) => (mode === 'hide' ? !d.columns[i].partial : mode === 'only' ? d.columns[i].partial : true));
  const cut = (values) => Object.fromEntries(Object.entries(values).map(([k, v]) => [k, keep.map((i) => v[i])]));
  return { ...d, columns: keep.map((i) => d.columns[i]), store: { ...d.store, values: cut(d.store.values) },
    tables: d.tables.map((t) => ({ ...t, values: cut(t.values), checkouts: t.checkouts.map((c) => ({ ...c, values: cut(c.values) })) })),
    funnels: { ...d.funnels, checkouts: d.funnels.checkouts.map((c) => ({ ...c, rows: c.rows.map((r) => ({ ...r, values: cut(r.values) })) })) } };
}

function groupControl(p, group) {
  const link = (key, label) => h('a', { class: 'seg', href: href('/landing-pages', { ...p, group: key === 'day' ? null : key }), 'data-group': key, 'aria-pressed': String(group === key) }, label);
  return h('span', { class: 'segs', role: 'group', 'aria-label': 'Columns' }, link('day', 'Days'), link('week', 'Weeks'), link('month', 'Months'));
}

const clock = (iso) => new Date(iso).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', timeZone: 'America/Los_Angeles' });

function pullButton() {
  const note = h('span', { class: 'ldg-note' });
  const button = h('button', { class: 'seg', type: 'button', 'data-testid': 'landing-pull' }, 'Pull latest now');
  const done = (message) => { button.disabled = false; button.textContent = 'Pull latest now'; note.textContent = message || ''; };
  button.addEventListener('click', async () => {
    button.disabled = true;
    button.textContent = 'Pulling, about 2 minutes';
    try {
      let s = await api('/api/landing-pages/refresh', {}, { method: 'POST', body: {} });
      while (s.running && button.isConnected) {
        await new Promise((r) => setTimeout(r, 5000));
        s = await api('/api/landing-pages/refresh', {});
      }
      if (!button.isConnected) return;
      if (s.error) done(s.error); else rerender();
    } catch (e) { done(`Could not pull: ${e && e.message ? e.message : 'unknown error'}.`); }
  });
  return [h('span', { class: 'segs' }, button), note];
}

function todayControl(p, mode, loaded, group, asOf, inTotal) {
  const link = (key, label) => h('a', { class: 'seg', href: href('/landing-pages', { ...p, today: key === 'include' ? null : key }), 'data-today': key, 'aria-pressed': String(mode === key) }, label);
  return h('div', { class: 'ldg-controls', 'data-testid': 'landing-today' },
    groupControl(p, group),
    h('span', { class: 'segs', role: 'group', 'aria-label': 'Today' }, link('include', 'With today'), link('only', 'Today only'), link('hide', 'Completed days')),
    h('span', { class: 'ldg-note' }, loaded ? `Today is so far${asOf ? `, as of ${clock(asOf)} PT` : ''}, updated hourly${inTotal ? ', and in the total because the range ends today' : ', not in the total'}.` : 'No figures for today in this range yet.'),
    pullButton());
}

const card = (title, d, metrics, values, testid, groups, note) => h('section', { class: 'ldg-card' }, h('h3', { class: 'ldg-title' }, title),
  metricTable(d, metrics, values, testid, groups), note ? h('div', { class: 'ldg-caption' }, note) : null);

function section(name, d, cards, min = 300) {
  // a card is as wide as its columns need, so as many sit side by side as the screen holds
  return h('div', { class: 'ldg-block' }, h('h2', { class: 'ldg-head' }, name), h('div', { class: 'ldg-grid', style: `--ldg-col: ${Math.max(min, 175 + d.columns.length * (d.group === 'day' ? 64 : 94))}px` }, cards));
}


// Shopify against Checkout Champ on session to new customer, for the window total shown: two-proportion z test, recomputed in the browser for any range.
function normCdf(z) {
  const x = Math.abs(z) / Math.SQRT2, k = 1 / (1 + 0.3275911 * x);
  const erf = 1 - (((((1.061405429 * k - 1.453152027) * k) + 1.421413741) * k - 0.284496736) * k + 0.254829592) * k * Math.exp(-x * x);
  return z >= 0 ? 0.5 * (1 + erf) : 0.5 * (1 - erf);
}
function compare(n1, c1, n2, c2) {            // 1 = Shopify, 2 = Checkout Champ; difference = Checkout Champ minus Shopify
  if (!n1 || !n2) return null;
  const p1 = c1 / n1, p2 = c2 / n2, pool = (c1 + c2) / (n1 + n2), se0 = Math.sqrt(pool * (1 - pool) * (1 / n1 + 1 / n2));
  const se = Math.sqrt((p1 * (1 - p1)) / n1 + (p2 * (1 - p2)) / n2), diff = p2 - p1;
  const z = se0 ? diff / se0 : 0, p = se0 ? 2 * (1 - normCdf(Math.abs(z))) : 1;
  return { p1, p2, diff, lo: diff - 1.96 * se, hi: diff + 1.96 * se, pValue: p, z };
}
const pct = (x) => `${(x * 100).toFixed(2)}%`;
const signed = (x) => `${x >= 0 ? '+' : '\u2212'}${(Math.abs(x) * 100).toFixed(2)} pts`;
function verdict(r) {
  if (!r) return 'No sessions';
  if (r.pValue < 0.05) return `Significant: ${r.diff > 0 ? 'Checkout Champ' : 'Shopify'} higher`;
  return r.pValue < 0.2 ? 'Not significant (leaning ' + (r.diff > 0 ? 'Checkout Champ' : 'Shopify') + ')' : 'Not significant';
}
function statCard(d) {
  const i = d.columns.findIndex((c) => c.key === 'total');
  if (i < 0 || !d.funnels) return null;
  const side = (key) => d.funnels.checkouts.find((c) => c.checkout === key);
  const rows = ['all', 'beef-liver', 'vita-bull', 'boneflex'].map((slug) => {
    const get = (key) => { const r = side(key).rows.find((x) => x.product === slug); return [r.values.sessions[i] || 0, r.values.purchases[i] || 0]; };
    const [n1, c1] = get('shopify'), [n2, c2] = get('champ');
    const name = side('shopify').rows.find((x) => x.product === slug).name;
    return { slug, name, n1, c1, n2, c2, r: compare(n1, c1, n2, c2) };
  });
  const cell = (v, cls) => h('td', { class: `num ${cls || ''}` }, v);
  const table = h('table', { class: 'ldg-table', 'data-testid': 'landing-statsig' },
    h('thead', null, h('tr', null, ['Product', 'Shopify sessions', 'Shopify new customers', 'Shopify rate', 'Champ sessions', 'Champ new customers', 'Champ rate', 'Champ minus Shopify', '95% range', 'p-value', 'Result']
      .map((x, k) => h('th', { class: k ? 'num' : 'labelcol', scope: 'col' }, x)))),
    h('tbody', null, rows.map((x) => h('tr', { 'data-k': x.slug },
      h('th', { class: 'labelcol', scope: 'row' }, x.name), cell(fmt.int(x.n1)), cell(fmt.int(x.c1)), cell(x.n1 ? pct(x.r.p1) : DASH), cell(fmt.int(x.n2)), cell(fmt.int(x.c2)), cell(x.n2 ? pct(x.r.p2) : DASH),
      cell(x.r ? signed(x.r.diff) : DASH), cell(x.r ? `${signed(x.r.lo)} to ${signed(x.r.hi)}` : DASH), cell(x.r ? x.r.pValue.toFixed(3) : DASH),
      h('td', { class: 'num', 'data-result': x.slug }, verdict(x.r))))));
  return h('section', { class: 'ldg-card', 'data-testid': 'landing-statsig-card' }, h('h3', { class: 'ldg-title' }, 'Shopify vs Checkout Champ: session to new customer'), h('div', { class: 'ldg-scroll' }, table),
    h('div', { class: 'ldg-caption' }, 'Two-proportion z test (two-sided, 95%) on the window total above (today counts only when the range ends today); it updates with the range. Sessions are those that landed on each checkout\u2019s own landing pages and new customers come from those sessions, so this compares pages as well as checkouts: only the 50/50 split links randomize the checkout. A small window or few customers will not reach significance.'));
}

function funnels(all, p) {
  if (!all.columns.length) return h('section', { class: 'ldg-card', 'data-testid': 'landing-empty' }, 'No days are loaded for this range yet.');
  const loaded = all.columns.some((c) => c.partial);
  const mode = p.today === 'hide' || p.today === 'only' ? p.today : 'include';
  const d = pickColumns(all, mode);
  const short = d.days_held < d.days_in_range && mode !== 'only' ? ` Total covers the ${d.days_held} of ${d.days_in_range} days loaded.` : '';
  if (!d.columns.length) return [todayControl(p, mode, loaded, all.group, all.today_as_of, all.total_includes_today), h('section', { class: 'ldg-card', 'data-testid': 'landing-empty' }, 'No figures for today yet.')];
  return [todayControl(p, mode, loaded, all.group, all.today_as_of, all.total_includes_today),
    section('Total, all traffic, same day', d, card('Store total', d, d.store.metrics, d.store.values, 'landing-store', STORE_START, d.store.caption), 420),
    section('Is one checkout converting better?', d, statCard(d), 900),
    d.funnels.checkouts.map((c) => section(c.name, d, c.rows.map((r) => card(r.name, d, d.funnels.metrics, r.values, `landing-checkout-${c.checkout}-${r.product}`, FUNNEL_START)))),
    h('div', { class: 'ldg-caption', 'data-testid': 'landing-funnels-caption' }, d.funnels.caption),
    h('div', { class: 'ldg-caption', 'data-testid': 'landing-caption' }, short.trim())];
}

// share of counted sessions by checkout: all products first (a session counts once per checkout), then each product
// a product's sessions of one column, as one line per checkout; unidentified only when it rounds above 0%
function sentTo(t, key, columns) {
  const i = columns.findIndex(key);
  if (!t || i < 0) return null;
  const n = Object.fromEntries(t.checkouts.map((c) => [c.checkout, c.values.sessions[i] || 0]));
  const all = (n.champ || 0) + (n.shopify || 0) + (n.none || 0);
  if (!all) return null;
  return [['Shopify', n.shopify], ['Checkout Champ', n.champ], ['Unidentified', n.none]]
    .map(([label, x]) => [label, Math.round(((x || 0) / all) * 100)])
    .filter(([label, pct]) => label !== 'Unidentified' || pct > 0);
}

function traffic(summary) {
  if (!summary || !summary.columns.length) return null;
  const products = summary.tables.map((t) => {
    const parts = [['Today so far', sentTo(t, (c) => c.partial, summary.columns)], ['Selected range, without today', sentTo(t, (c) => c.key === 'total', summary.columns)]]
      .filter(([, lines]) => lines);
    return parts.length ? h('div', { 'data-testid': 'landing-product' }, h('div', { class: 'ldg-entry' }, t.name),
      parts.map(([label, lines]) => h('div', { class: 'ldg-link' }, h('div', { class: 'ldg-note' }, label),
        lines.map(([checkout, pct]) => h('div', { class: 'ldg-dest-line' }, h('span', { class: 'ldg-share' }, `${pct}%`), checkout))))) : null;
  }).filter(Boolean);
  if (!products.length) return null;
  return h('section', { class: 'ldg-card ldg-split', 'data-testid': 'landing-split' }, h('h2', { class: 'ldg-title' }, 'Where traffic goes'),
    h('div', { class: 'ldg-splits' }, products));
}

export async function landingPagesPage(ctx) {
  const { params: p, signal } = ctx;
  document.title = 'Landing pages · Lonvera';
  const settle = (q) => q.then((data) => ({ data }), (error) => ({ error }));
  const summary = await settle(api('/api/landing-pages/summary', { ...apiWindow(p), group: p.group }, { signal }));
  if (!ctx.alive()) return;
  const d = summary.data;
  if (d) setRangeInfo(p, d.window || null, null, { unclassified: false });
  const pacific = new Date().toLocaleDateString('en-CA', { timeZone: 'America/Los_Angeles' });
  for (const id of ['range-from', 'range-to']) { const el = document.getElementById(id); if (el) el.max = pacific; }   // arriving from another page, the controls are already built
  ctx.mount(h('div', { class: 'page', 'data-level': 'landing-pages' },
    pageHeader({ title: 'Landing pages', badge: 'New customers only' }),
    h('div', { class: 'crumbrow' }, breadcrumbs([{ label: 'Overview', href: href('/', globalParams(p)) }, { label: 'Landing pages' }])),
    traffic(d),
    d ? funnels(d, p) : failed(summary.error)));
}
