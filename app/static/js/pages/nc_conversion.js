// New-customer conversion (/nc-conversion): one funnel table (steps down, days / weeks / months across) with each source's row, and each source's share of actual orders.
// Everything comes from /api/nc-conversion. A missing count is a dash. Class names and test ids start with `ncv-`.
import { h, fmt, isNum, href } from '../util.js';
import { api } from '../api.js';
import { showControls } from '../controls.js';
import { pageHeader } from '../ui/pagehead.js';
import { filterRow, seg } from '../ui/pagefilters.js';

const money = (v) => '$' + (v >= 1000 ? fmt.int(Math.round(v)) : v.toFixed(2));
const pct = (v) => (v * 100).toFixed(v < 0.1 ? 1 : 0) + '%';
const MONEY_ROWS = new Set(['spend', 'spend_meta', 'cpa']);

function colHead(c, grain) {
  const label = grain === 'month' ? fmt.day(c.from).split(' ')[0] : fmt.day(c.from);
  return h('th', { class: 'num' }, grain === 'week' ? 'Week of ' + label : label, c.partial ? h('span', { class: 'ncv-sub' }, 'to ' + fmt.day(c.to)) : null);
}

function cell(row, c) {
  const x = c.cells[row.key];
  if (!row.source || !isNum(x.v)) return h('td', { class: 'num', 'data-testid': `ncv-${row.key}-${c.from}` }, '–');
  const sub = [isNum(x.pct) ? pct(x.pct) : null, isNum(x.cost) ? money(x.cost) + ' each' : null].filter(Boolean);
  return h('td', { class: 'num', 'data-testid': `ncv-${row.key}-${c.from}` },
    h('span', { class: 'ncv-v' }, MONEY_ROWS.has(row.key) ? money(x.v) : fmt.int(x.v)),
    sub.map((s) => h('span', { class: 'ncv-sub' }, s)),
    x.to !== c.to ? h('span', { class: 'ncv-sub' }, 'to ' + fmt.day(x.to)) : null);
}

function funnelTable(d) {
  const body = [];
  let stage = null;
  for (const row of d.rows) {
    if (row.stage !== stage) {
      stage = row.stage;
      body.push(h('tr', { class: 'ncv-stage' }, h('th', { class: 'ncv-first', scope: 'rowgroup' }, stage), h('th', { colspan: d.columns.length })));
    }
    body.push(h('tr', { 'data-row': row.key }, h('th', { class: 'ncv-first', scope: 'row' }, row.label,
      h('span', { class: 'ncv-src' }, [row.source ? (row.source === 'Orders' ? 'Source: Shopify orders' : 'Source: ' + row.source) : null, row.pct_of ? '% ' + row.pct_of : null].filter(Boolean).join(' · '))),
    d.columns.map((c) => cell(row, c))));
  }
  return h('div', { class: 'tablebox' }, h('div', { class: 'tablewrap' }, h('table', { class: 'dt ncv-table', 'data-testid': 'ncv-funnel' },
    h('thead', null, h('tr', null, h('th', { class: 'ncv-first' }, 'Step'), d.columns.map((c) => colHead(c, d.grain)))), h('tbody', null, body))));
}

function coverageTable(d) {
  const body = d.coverage.map((r) => h('tr', null, h('th', { class: 'ncv-first', scope: 'row' }, r.label),
    r.cells.map((x) => h('td', { class: 'num' + (x.flag ? ' ncv-flag' : ''), 'data-flag': String(x.flag) },
      isNum(x.share) ? [h('span', { class: 'ncv-v' }, pct(x.share) + (x.flag ? ' low' : '')), h('span', { class: 'ncv-sub' }, `${fmt.int(x.source)} vs ${fmt.int(x.actual)}`),
        h('span', { class: 'ncv-sub' }, 'gap ' + (x.gap > 0 ? '+' : '') + fmt.int(x.gap))] : '–'))));
  return h('div', { class: 'tablebox' }, h('div', { class: 'tablewrap' }, h('table', { class: 'dt ncv-table', 'data-testid': 'ncv-coverage' },
    h('thead', null, h('tr', null, h('th', { class: 'ncv-first' }, 'Source count as a share of actual orders'), d.columns.map((c) => colHead(c, d.grain)))), h('tbody', null, body))));
}

export async function ncConversionPage(ctx) {
  const { params: p, signal } = ctx;
  showControls(false);
  document.title = 'NC conversion · Lonvera';
  const d = await api('/api/nc-conversion', { grain: p.grain, product: p.product, checkout: p.checkout }, { signal });
  if (!ctx.alive()) return;
  const link = (change) => href('/nc-conversion', { ...p, ...change });
  const through = (k) => (d.loaded[k] ? fmt.day(d.loaded[k].through) : 'not loaded');
  ctx.mount(h('div', { class: 'page ncv-page', 'data-testid': 'ncv-page' },
    pageHeader({ title: 'NC conversion', description: 'New-customer funnel: spend to purchase, step by step, with each source named. NC means new customer; CPA is cost per new customer.', titleTestid: 'ncv-title' }),
    filterRow(
      seg({ name: 'By', testid: 'ncv-grain', value: d.grain, options: [['day', 'Day'], ['week', 'Week'], ['month', 'Month']].map(([k, t]) => [k, t, null, 'ncv-grain-' + k]), href: (k) => link({ grain: k === 'week' ? null : k }) }),
      seg({ name: 'Product', testid: 'ncv-product', value: d.product, options: d.products.map(([k, t]) => [k, t, null, 'ncv-product-' + k]), href: (k) => link({ product: k === 'all' ? null : k }) }),
      seg({ name: 'Checkout', testid: 'ncv-checkout', value: d.checkout, options: d.checkouts.map(([k, t]) => [k, t, null, 'ncv-checkout-' + k]), href: (k) => link({ checkout: k === 'all' ? null : k }) })),
    h('div', { class: 'note-line ncv-note' }, 'Each cell: count, then % of the step named on the left, then Upstack Meta spend divided by the count. * the two counts in that % come from different sources. '
      + 'Cost and CPA use all Meta spend of the product: spend cannot be split by checkout, so a one-checkout cost is overstated when the other checkout takes a share. A dash means not recorded or not loaded. Beef Liver and Vital Bull have no Upstack Checkout Champ counts for periods starting before Sep 22: both used the same checkout address.'),
    h('h2', { class: 'ncv-h2' }, 'Funnel'), funnelTable(d),
    h('h2', { class: 'ncv-h2' }, 'Is tracking holding up?'),
    h('div', { class: 'note-line ncv-note' }, `Marked low when a source’s share is more than 10 points under the middle of the earlier columns (20 orders or more).`),
    coverageTable(d),
    h('div', { class: 'note-line ncv-note' },
      `Loaded through: Upstack ${through('upstack')} (nightly). Checkout Champ ${through('champ')} and Shopify sessions ${through('shopify')} are loaded by hand: the app has no login for either. `
      + 'Checkout Champ days are Eastern time; everything else is Pacific. People counts do not add across days. Shopify checkout addresses do not name the product, so Shopify steps show for all products only.')));
}
