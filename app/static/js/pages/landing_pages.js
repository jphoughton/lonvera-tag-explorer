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

// today: 'include' (completed days, today beside them), 'hide' (completed days only), 'only' (today alone). Today is never in the total.
function pickColumns(d, mode) {
  const keep = d.columns.map((c, i) => i).filter((i) => (mode === 'hide' ? !d.columns[i].partial : mode === 'only' ? d.columns[i].partial : true));
  const cut = (values) => Object.fromEntries(Object.entries(values).map(([k, v]) => [k, keep.map((i) => v[i])]));
  return { ...d, columns: keep.map((i) => d.columns[i]), store: { ...d.store, values: cut(d.store.values) },
    tables: d.tables.map((t) => ({ ...t, values: cut(t.values), checkouts: t.checkouts.map((c) => ({ ...c, values: cut(c.values) })) })) };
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

function todayControl(p, mode, loaded, group, asOf) {
  const link = (key, label) => h('a', { class: 'seg', href: href('/landing-pages', { ...p, today: key === 'include' ? null : key }), 'data-today': key, 'aria-pressed': String(mode === key) }, label);
  return h('div', { class: 'ldg-controls', 'data-testid': 'landing-today' },
    groupControl(p, group),
    h('span', { class: 'segs', role: 'group', 'aria-label': 'Today' }, link('include', 'With today'), link('only', 'Today only'), link('hide', 'Completed days')),
    h('span', { class: 'ldg-note' }, loaded ? `Today is so far${asOf ? `, as of ${clock(asOf)} PT` : ''}, updated hourly, not in the total.` : 'No figures for today in this range yet.'),
    pullButton());
}

const card = (title, d, metrics, values, testid, groups, note) => h('section', { class: 'ldg-card' }, h('h3', { class: 'ldg-title' }, title),
  metricTable(d, metrics, values, testid, groups), note ? h('div', { class: 'ldg-caption' }, note) : null);

function section(name, d, cards, min = 300) {
  // a card is as wide as its columns need, so as many sit side by side as the screen holds
  return h('div', { class: 'ldg-block' }, h('h2', { class: 'ldg-head' }, name), h('div', { class: 'ldg-grid', style: `--ldg-col: ${Math.max(min, 175 + d.columns.length * (d.group === 'day' ? 64 : 94))}px` }, cards));
}

function funnels(all, p) {
  if (!all.columns.length) return h('section', { class: 'ldg-card', 'data-testid': 'landing-empty' }, 'No days are loaded for this range yet.');
  const loaded = all.columns.some((c) => c.partial);
  const mode = p.today === 'hide' || p.today === 'only' ? p.today : 'include';
  const d = pickColumns(all, mode);
  const short = d.days_held < d.days_in_range && mode !== 'only' ? ` Total covers the ${d.days_held} of ${d.days_in_range} days loaded.` : '';
  if (!d.columns.length) return [todayControl(p, mode, loaded, all.group, all.today_as_of), h('section', { class: 'ldg-card', 'data-testid': 'landing-empty' }, 'No figures for today yet.')];
  return [todayControl(p, mode, loaded, all.group, all.today_as_of),
    section('All traffic, same day', d, card('Store', d, d.store.metrics, d.store.values, 'landing-store', STORE_START, d.store.caption), 420),
    d.tables.map((t) => section(t.name, d, [t.checkouts.map((c) => card(c.name, d, d.metrics, c.values, `landing-funnel-${t.product}-${c.checkout}`, GROUP_START)),
      card('Both checkouts', d, d.metrics, t.values, `landing-funnel-${t.product}`, GROUP_START)])),
    h('div', { class: 'ldg-caption', 'data-testid': 'landing-caption' }, `${d.caption} ${d.split_caption}${short}`)];
}

// the checkout split set for new visitors, one line per product, from the routing map (the setting, not a count of visitors)
function sentTo(t, key, columns) {
  const i = columns.findIndex(key);
  if (!t || i < 0) return null;
  const n = Object.fromEntries(t.checkouts.map((c) => [c.checkout, c.values.sessions[i] || 0]));
  const all = (n.champ || 0) + (n.shopify || 0) + (n.none || 0);
  if (!all) return null;
  const pct = (x) => `${Math.round(((x || 0) / all) * 100)}%`;
  return `${pct(n.champ)} Checkout Champ, ${pct(n.shopify)} Shopify${n.none ? `, ${pct(n.none)} unidentified` : ''}`;
}

const SLUG = { 'Beef Liver': 'beef-liver', 'Vita Bull': 'vita-bull', 'Vital Bull': 'vita-bull', Boneflex: 'boneflex' };     // the redirect and the tables spell names differently

function splitSummary(d, summary) {
  if (!d || d.status !== 'ok' || !d.entries.length) return null;
  const pct = (n) => `${Math.round(n * 10) / 10}%`;
  const products = new Map();
  for (const e of d.entries) {
    const champ = e.destinations.filter((x) => x.checkout === 'CheckoutChamp').reduce((a, x) => a + x.share, 0);
    const shopify = e.destinations.filter((x) => x.checkout === 'Shopify').reduce((a, x) => a + x.share, 0);
    const key = `${pct(champ)} Checkout Champ, ${pct(shopify)} Shopify`;
    const mine = products.get(e.product) || new Map();
    mine.set(key, [...(mine.get(key) || []), e.entry.replace(/^https?:\/\/(shop\.)?lonvera\.com/, '')]);
    products.set(e.product, mine);
  }
  const went = (product) => {
    if (!summary || !summary.columns.length) return [];
    const t = summary.tables.find((x) => x.product === SLUG[product]);
    return [['Today’s sessions', sentTo(t, (c) => c.partial, summary.columns)], ['Sessions, whole range', sentTo(t, (c) => c.key === 'total', summary.columns)]]
      .filter(([, v]) => v).map(([label, v]) => h('div', null, h('span', { class: 'ldg-note' }, `${label}: `), v));
  };
  return h('section', { class: 'ldg-card ldg-split', 'data-testid': 'landing-split' }, h('h2', { class: 'ldg-title' }, 'Where each product’s visitors go'),
    h('div', { class: 'ldg-splits' }, [...products].map(([product, splits]) => h('div', null, h('div', { class: 'ldg-entry' }, product),
      // links of one product that differ are named
      [...splits].map(([split, links]) => h('div', null, h('span', { class: 'ldg-note' }, 'Set now: '), split, splits.size > 1 ? h('span', { class: 'ldg-note' }, ` (${links.join(', ')})`) : null)),
      went(product)))),
    h('div', { class: 'ldg-note' }, 'Set now: share of new visitors on each ad link in the redirect today. Sessions: where each product’s landing page sessions actually were, from Upstack.'));
}

function routing(d) {
  const body = !d || d.status !== 'ok'
    ? h('div', { class: 'ldg-error', 'data-testid': 'landing-routing-error' }, (d && d.error) || 'The routing map cannot be shown.')
    : h('div', { class: 'ldg-map' }, d.entries.map((e) => h('div', { class: 'ldg-card' }, h('div', { class: 'ldg-entry' }, e.entry.replace(/^https?:\/\//, '')),
      e.destinations.map((x) => h('div', { class: 'ldg-dest-line' }, h('span', { class: 'ldg-share' }, `${x.share}%`),
        h('a', { href: x.url, target: '_blank', rel: 'noopener noreferrer' }, x.url.replace(/^https?:\/\//, '')))))));
  return h('details', { class: 'ldg-section ldg-card', 'data-testid': 'landing-routing' }, h('summary', null, 'Where traffic goes'), body);
}

export async function landingPagesPage(ctx) {
  const { params: p, signal } = ctx;
  document.title = 'Landing pages · Lonvera';
  const settle = (q) => q.then((data) => ({ data }), (error) => ({ error }));
  const opt = { signal };
  const [summary, route] = await Promise.all([
    settle(api('/api/landing-pages/summary', { ...apiWindow(p), group: p.group }, opt)),
    settle(api('/api/landing-pages/routing', {}, opt)),
  ]);
  if (!ctx.alive()) return;
  const d = summary.data;
  if (d) setRangeInfo(p, d.window || null, null, { unclassified: false });
  ctx.mount(h('div', { class: 'page', 'data-level': 'landing-pages' },
    pageHeader({ title: 'Landing pages', badge: 'New customers only' }),
    h('div', { class: 'crumbrow' }, breadcrumbs([{ label: 'Overview', href: href('/', globalParams(p)) }, { label: 'Landing pages' }])),
    splitSummary(route.data, d),
    d ? funnels(d, p) : failed(summary.error),
    routing(route.data)));
}
