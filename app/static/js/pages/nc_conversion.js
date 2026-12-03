// NC conversion (/nc-conversion): conversion rate by checkout, then the funnel steps. Everything comes from /api/nc-conversion, which reads Upstack counts only.
// A missing count is a dash. Class names and test ids start with `ncv-`.
import { h, fmt, isNum, href } from '../util.js';
import { api } from '../api.js';
import { showControls } from '../controls.js';
import { pageHeader } from '../ui/pagehead.js';
import { filterRow, seg } from '../ui/pagefilters.js';

const money = (v) => '$' + (v >= 1000 ? fmt.int(Math.round(v)) : v.toFixed(2));
const SHOW = { money, rate: (v) => (v * 100).toFixed(1) + '%', count: (v) => fmt.int(v) };

function colHead(c, grain) {
  const label = grain === 'month' ? fmt.day(c.from).split(' ')[0] : fmt.day(c.from);
  return h('th', { class: 'num' }, grain === 'week' ? 'Week of ' + label : label,
    c.today ? h('span', { class: 'ncv-sub' }, 'today, partial') : c.partial ? h('span', { class: 'ncv-sub' }, 'to ' + fmt.day(c.to)) : null);
}

function funnelTable(d) {
  const body = [];
  let stage = null;
  for (const row of d.rows) {
    if (row.stage !== stage) {
      stage = row.stage;
      body.push(h('tr', { class: 'ncv-stage' }, h('th', { class: 'ncv-first', scope: 'rowgroup' }, stage), h('th', { colspan: d.columns.length })));
    }
    body.push(h('tr', { 'data-row': row.key }, h('th', { class: 'ncv-first', scope: 'row' }, row.label, row.note ? h('span', { class: 'ncv-src' }, row.note) : null),
      d.columns.map((c) => h('td', { class: 'num', 'data-testid': `ncv-${row.key}-${c.from}` },
        isNum(c.cells[row.key]) ? h('span', { class: 'ncv-v' }, SHOW[row.kind](c.cells[row.key])) : '–'))));
  }
  return h('div', { class: 'tablebox' }, h('div', { class: 'tablewrap' }, h('table', { class: 'dt ncv-table', 'data-testid': 'ncv-funnel' },
    h('thead', null, h('tr', null, h('th', { class: 'ncv-first' }, 'Step'), d.columns.map((c) => colHead(c, d.grain)))), h('tbody', null, body))));
}

export async function ncConversionPage(ctx) {
  const { params: p, signal } = ctx;
  showControls(false);
  document.title = 'NC conversion · Lonvera';
  const d = await api('/api/nc-conversion', { grain: p.grain, product: p.product, checkout: p.checkout }, { signal });
  if (!ctx.alive()) return;
  const link = (change) => href('/nc-conversion', { ...p, ...change });
  const note = (text) => h('div', { class: 'note-line ncv-note' }, text);
  ctx.mount(h('div', { class: 'page ncv-page', 'data-testid': 'ncv-page' },
    pageHeader({ title: 'NC conversion', description: 'New-customer conversion rate and CPA by checkout. NC means new customer. Source of every number: Upstack.', titleTestid: 'ncv-title' }),
    filterRow(
      seg({ name: 'By', testid: 'ncv-grain', value: d.grain, options: [['day', 'Day'], ['week', 'Week'], ['month', 'Month']].map(([k, t]) => [k, t, null, 'ncv-grain-' + k]), href: (k) => link({ grain: k === 'week' ? null : k }) }),
      seg({ name: 'Product', testid: 'ncv-product', value: d.product, options: d.products.map(([k, t]) => [k, t, null, 'ncv-product-' + k]), href: (k) => link({ product: k === 'all' ? null : k }) }),
      seg({ name: 'Checkout', testid: 'ncv-checkout', value: d.checkout, options: d.checkouts.map(([k, t]) => [k, t, null, 'ncv-checkout-' + k]), href: (k) => link({ checkout: k === 'all' ? null : k }) })),
    d.product === 'all' ? null : note('One product: Checkout Champ only, because Shopify checkout addresses do not name the product and Upstack cannot split orders by product. New customers here are people who reached that checkout and bought within 1 day. No CPA by product.'),
    funnelTable(d),
    note('Not measured by Upstack: contact entered, address, card typed, Pay click. Checkout Champ payment info fires when the page loads, so it is not shown. Shipping and payment events on Shopify undercount.'),
    note('Spend and clicks are Meta figures as Upstack delivers them; spend cannot be split by checkout. People counts do not add across days. Days are Pacific. '
      + (d.loaded_at ? `Updated ${d.loaded_at}.` : 'Not loaded yet.'))));
}
