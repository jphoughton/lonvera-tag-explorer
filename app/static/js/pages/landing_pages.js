// Landing pages: an all-traffic same-day table, then the funnel for all products and per product, each also split by checkout (metrics as rows, days as columns, window total last).
// Every figure is computed by the server (app/lp_funnel_view.py) from Upstack counts loaded ahead of time.
import { h, fmt, isNum, href, apiWindow, globalParams } from '../util.js';
import { api } from '../api.js';
import { setRangeInfo } from '../controls.js';
import { breadcrumbs } from '../components.js';
import { pageHeader } from '../ui/pagehead.js';

const DASH = '–';
const FORMAT = { money: fmt.money, money2: fmt.money2, int: fmt.int, rate: fmt.rate, roas: fmt.roas };
const GROUP_START = new Set(['atc', 'checkouts', 'purchases', 'cpa']);          // a heavier rule above each funnel step
const STORE_START = new Set(['new_customers', 'nc_per_session']);
const failed = (e) => h('div', { class: 'ldg-error' }, `This section could not be loaded: ${e && e.message ? e.message : 'unknown error'}.`);

function metricTable(d, metrics, values, testid, groups) {
  const title = (c) => (c.key === 'total' ? 'Total' : fmt.day(c.key));
  const table = h('table', { class: 'ldg-table ldg-daily', 'data-testid': testid },
    h('thead', null, h('tr', null, h('th', { class: 'labelcol', scope: 'col' }, 'Metric'), d.columns.map((c) => h('th', { class: `num${c.key === 'total' ? ' ldg-total' : ''}`, scope: 'col' },
      title(c), c.partial ? h('span', { class: 'ldg-partial' }, 'So far, not in total') : null)))),
    h('tbody', null, metrics.map((m) => h('tr', { 'data-k': m.key, class: groups.has(m.key) ? 'ldg-group' : null }, h('th', { class: 'labelcol', scope: 'row' }, m.label),
      values[m.key].map((v, i) => h('td', { class: `num${d.columns[i].key === 'total' ? ' ldg-total' : ''}`, 'data-col': d.columns[i].key }, isNum(v) ? FORMAT[m.format](v) : DASH))))));
  const wrap = h('div', { class: 'ldg-scroll' }, table);
  requestAnimationFrame(() => { wrap.scrollLeft = wrap.scrollWidth; });         // newest days and the total in view
  return wrap;
}

const card = (title, ...body) => h('section', { class: 'ldg-card' }, h('h2', { class: 'ldg-title' }, title), body);

function productCard(d, t) {
  return card(t.name, metricTable(d, d.metrics, t.values, `landing-funnel-${t.product}`, GROUP_START),
    t.checkouts.map((c) => [h('h3', { class: 'ldg-sub' }, `${t.name}: ${c.name}`), metricTable(d, d.metrics, c.values, `landing-funnel-${t.product}-${c.checkout}`, GROUP_START)]));
}

function funnels(d) {
  if (!d.columns.length) return h('section', { class: 'ldg-card', 'data-testid': 'landing-empty' }, 'No days are loaded for this range yet.');
  const short = d.days_held < d.days_in_range ? ` Total covers the ${d.days_held} of ${d.days_in_range} days loaded.` : '';
  return [card('All traffic, same day', metricTable(d, d.store.metrics, d.store.values, 'landing-store', STORE_START), h('div', { class: 'ldg-caption' }, d.store.caption)),
    d.tables.map((t) => productCard(d, t)), h('div', { class: 'ldg-caption', 'data-testid': 'landing-caption' }, `${d.caption} ${d.split_caption}${short}`)];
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
    settle(api('/api/landing-pages/summary', apiWindow(p), opt)),
    settle(api('/api/landing-pages/routing', {}, opt)),
  ]);
  if (!ctx.alive()) return;
  const d = summary.data;
  if (d) setRangeInfo(p, d.window || null, null, { unclassified: false });
  ctx.mount(h('div', { class: 'page', 'data-level': 'landing-pages' },
    pageHeader({ title: 'Landing pages', badge: 'New customers only' }),
    h('div', { class: 'crumbrow' }, breadcrumbs([{ label: 'Overview', href: href('/', globalParams(p)) }, { label: 'Landing pages' }])),
    d ? funnels(d) : failed(summary.error),
    routing(route.data)));
}
