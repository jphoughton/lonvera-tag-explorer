// Landing pages: where ads send visitors, the checkout test, and per page the share of visits, orders, average order value, Meta spend, return on ad spend, cost per new customer and
// conversion rate. NEW CUSTOMERS ONLY. Every figure is computed by the server (app/landing_view.py, landing_conversion.py, landing_test.py); a figure with nothing behind it reads blank.
import { h, fmt, isNum, href, navigate, apiWindow, globalParams } from '../util.js';
import { api } from '../api.js';
import { createTable } from '../table.js';
import { trendChart, BAR_COLOR, LINE_COLOR } from '../charts.js';
import { setRangeInfo } from '../controls.js';
import { breadcrumbs } from '../components.js';
import { pageHeader } from '../ui/pagehead.js';
import { filterRow, seg, selectCtl } from '../ui/pagefilters.js';

const blank = (f) => (v) => (isNum(v) ? f(v) : '');
const money = blank((v) => fmt.money(v));
const money2 = blank((v) => fmt.money2(v));
const times = blank((v) => fmt.roas(v));
const share = blank((v) => fmt.share(v));
const rate = blank((v) => fmt.rate(v));
const int = blank((v) => fmt.int(v));
const dec1 = blank((v) => fmt.dec1(v));
const pval = (p) => (!isNum(p) ? 'not available' : p < 0.001 ? 'under 0.001' : p.toFixed(3));
const points = (v) => (isNum(v) ? `${v >= 0 ? '+' : ''}${(v * 100).toFixed(2)} points` : '');
const dayYear = (s) => (s ? `${fmt.day(s)}, ${String(s).slice(0, 4)}` : '');

const note = (text, attrs = {}) => h('div', { class: 'note-line', ...attrs }, text);
const badge = (checkout) => h('span', { class: `badge ${checkout === 'CheckoutChamp' ? 'ldg-champ' : 'ldg-shop'}` }, checkout === 'CheckoutChamp' ? 'Checkout Champ checkout' : 'Shopify checkout');
const section = (title, testid, ...body) => h('section', { class: 'ldg-section', 'data-testid': testid }, h('h2', null, title), body);
const failed = (e) => h('div', { class: 'ldg-error' }, `This section could not be loaded: ${e && e.message ? e.message : 'unknown error'}.`);
const shortUrl = (u) => String(u).replace(/^https?:\/\//, '');
const link = (u) => h('a', { href: u, target: '_blank', rel: 'noopener noreferrer' }, shortUrl(u));

function col(key, label, cell, title) {
  return { key, label, num: true, sort: (r) => r[key], cell: (r) => cell(r[key]), total: (t) => cell(t[key]), title };
}

// ---------------------------------------------------------------- routing map
function routingMap(d, product, names) {
  if (!d || d.status !== 'ok') return section('Where visitors go', 'landing-routing', h('div', { class: 'ldg-error', 'data-testid': 'landing-routing-error' }, (d && d.error) || 'The routing map cannot be shown.'));
  const wanted = product ? names[product] : null;
  const entries = d.entries.filter((e) => !wanted || e.product === wanted);
  const card = (e) => h('div', { class: 'card', 'data-entry': shortUrl(e.entry) },
    note(`${e.product}: ${e.kind === 'page_redirect' ? 'old page that now redirects' : 'ad link'}`),
    h('div', { class: 'ldg-entry' }, shortUrl(e.entry)),
    e.via ? note(`goes through ${shortUrl(e.via)}`) : null,
    e.destinations.map((x) => {
      const fill = h('span', { class: x.checkout === 'CheckoutChamp' ? 'ldg-champ' : 'ldg-shop' });
      fill.style.width = `${Math.max(0, Math.min(100, x.share))}%`;
      return h('div', { class: 'ldg-dest' },
        h('div', { class: 'ldg-dest-line' }, h('span', { class: 'ldg-share' }, `${x.share}%`), badge(x.checkout)),
        h('div', null, 'to ', link(x.url)),
        h('div', { class: 'ldg-bar' }, fill));
    }),
    (e.notes || []).map((n) => note(n)));
  return section('Where visitors go', 'landing-routing',
    note('Each ad link sends a new visitor to one of these places. The percentage is the part of new visitors that goes there.'),
    h('div', { class: 'ldg-map' }, entries.map(card)),
    (d.facts || []).map((t) => note(t)));
}

// ---------------------------------------------------------------- checkout test
function projectionTable(p) {
  const cols = [
    { key: 'page', label: 'Page', num: false, sticky: true, cls: 'labelcol', nosort: true, total: (t) => t.page, cell: (r) => h('div', null, h('div', null, r.page), badge(r.checkout)) },
    col('share', 'Split share', share, 'Part of the product’s new visitors this page gets, across every link that lands on it'),
    col('spend', 'Spend it gets', money, 'Spend multiplied by the split share'),
    col('visitors', 'Visitors it buys', int, 'That spend divided by the cost per visitor'),
    { key: 'cvr', label: 'Measured conversion', num: true, nosort: true, title: 'Orders divided by new visitors counted since the first whole day',
      cell: (r) => (isNum(r.cvr) ? h('span', { class: 'ldg-two' }, rate(r.cvr), h('span', { class: 'ldg-prev' }, `${int(r.measured_orders)} of ${int(r.measured_visitors)}`))
        : isNum(r.measured_visitors) ? h('span', { class: 'ldg-prev' }, `${isNum(r.measured_orders) ? int(r.measured_orders) : '?'} of ${int(r.measured_visitors)}`) : ''), total: () => '' },
    { ...col('orders', 'Projected orders', dec1), cell: (r) => (r.too_early ? h('span', { class: 'muted' }, 'too early') : dec1(r.orders)) },
    col('cpa', 'Projected CPA', money2, 'Cost per new customer: cost per visitor divided by conversion rate'),
    col('roas', 'Projected ROAS', times, 'Return on ad spend: revenue per visitor divided by cost per visitor'),
    col('all_orders', 'Orders if all spend went here', dec1),
    col('all_revenue', 'Revenue if all spend went here', money),
  ];
  const t = p.projection.blended;
  const total = { page: 'Blended: the current split', share: null, spend: t ? t.spend : null, visitors: t ? t.visitors : null, orders: t ? t.orders : null, cpa: t ? t.cpa : null, roas: t ? t.roas : null, all_orders: null, all_revenue: null };
  return createTable({ columns: cols, rows: p.projection.rows, total, rowKey: (r) => r.url, tableClass: 'compact', testid: `landing-projection-${p.slug}`, emptyText: 'No pages.' }).el;
}

function variantTable(p) {
  const cols = [
    { key: 'label', label: 'Variant', num: false, sticky: true, cls: 'labelcol', nosort: true, cell: (r) => h('span', { class: r.sub ? 'ldg-indent' : null }, r.label) },
    ...[col('visitors', 'New visitors', int), col('share', 'Share of visitors', share), col('spend', 'Spend allocated', money), col('cost_per_visitor', 'Cost per visitor', money2),
      col('orders', 'First orders', int), col('cvr', 'Conversion rate', rate), col('aov', 'AOV', money2), col('revenue', 'Revenue', money),
      col('cpa', 'Projected CPA', money2), col('roas', 'Projected ROAS', times)].map((c) => ({ ...c, nosort: true })),
  ];
  return createTable({ columns: cols, rows: p.variants, rowKey: (r) => r.label, tableClass: 'compact', testid: `landing-variants-${p.slug}`, emptyText: 'No variants.' }).el;
}

function comparisonText(c) {
  const out = [];
  const x = c.conversion;
  out.push(x ? `Conversion rate, ${c.a} minus ${c.b}: ${points(x.diff)} (95% confidence interval ${points(x.low)} to ${points(x.high)}); p-value ${pval(x.p)} (the chance of a gap this large if there were none).`
    : 'Conversion rate difference: not enough data yet.');
  const r = c.revenue_per_visitor;
  if (r) out.push(`Revenue per visitor, ${c.a} minus ${c.b}: ${money2(r.diff)} (95% confidence interval ${money2(r.low)} to ${money2(r.high)}); p-value ${pval(r.p)}.`);
  if (isNum(c.needed_per_side)) out.push(`To detect a 15% relative difference 8 times in 10, each side needs about ${int(c.needed_per_side)} visitors${isNum(c.still_needed) ? `; ${int(c.still_needed)} more are needed on the smaller side` : ''}.`);
  return out;
}

function testProduct(p, test, G, signal) {
  const box = h('div', { class: 'ldg-product card', 'data-testid': `landing-test-${p.slug}` });
  const draw = (x) => {
    const c = x.comparison;
    const s = x.sample_ratio;
    const m = x.matching;
    const k = x.contamination;
    const input = h('input', { type: 'number', min: '0', step: '100', value: isNum(x.spend_used) ? String(x.spend_used) : '', 'aria-label': `Spend to project for ${x.name}`, 'data-testid': `landing-spend-${x.slug}` });
    input.addEventListener('change', async () => {
      try {
        const next = await api('/api/landing-pages/test', input.value === '' ? {} : { product: x.slug, spend: input.value }, { signal });
        const found = (next.products || []).find((q) => q.slug === x.slug);
        if (found) draw(found);
      } catch (e) { if (!signal || !signal.aborted) box.append(failed(e)); }
    });
    box.replaceChildren(
      h('h3', null, x.name),
      note(`Links in the test: ${x.entries.join(', ')}. Actual spend ${isNum(x.spend) ? money(x.spend) : 'not loaded yet'}; new visitors ${isNum(x.visitors) ? int(x.visitors) : 'not available yet'}; cost per visitor ${isNum(x.cost_per_visitor) ? money2(x.cost_per_visitor) : 'not available yet'}.`),
      h('div', { class: 'ldg-spend' }, h('span', { class: 'ctl-name' }, 'Spend to project ($)'), input, note(x.spend_typed ? 'Your amount. Clear the box to go back to actual spend.' : 'Actual spend on these links in the measured days.')),
      h('div', { class: 'note-line' }, 'Projections: what each page would produce at its measured conversion rate so far.'),
      projectionTable(x),
      h('h3', null, 'Measured, by variant'),
      variantTable(x),
      h('div', { class: 'ldg-verdict', 'data-testid': `landing-verdict-${x.slug}` }, `Checkout Champ against Shopify: ${c.verdict}`),
      h('div', { class: 'ldg-stats' },
        comparisonText(c).map((t) => h('p', null, t)),
        s ? h('p', null, `Visitor split check: ${share(s.observed_share)} of new visitors went to Checkout Champ, ${share(s.expected_share)} expected. ${s.mismatch ? 'This is further off than chance explains: check the split before trusting the result.' : 'Within what chance explains.'}`) : null,
        isNum(x.shopify_visitors) && isNum(x.shopify_page_visitors) ? h('p', null, `Shopify side: ${int(x.shopify_visitors)} new visitors, of which ${int(x.shopify_page_visitors)} were counted on a page (a visitor who already had a page from before is not counted again).`) : null,
        m ? h('p', { 'data-testid': `landing-matching-${x.slug}` }, `Matching: ${int(m.online_orders)} online store first orders of this product; ${int(m.with_landing_address)} have a landing address, ${int(m.with_tag)} carry the redirect tag, ${int(m.counted_for_shopify)} are counted for the Shopify side. On the test’s Shopify pages: ${int(m.on_test_pages)} orders, ${int(m.on_test_pages_tagged)} with a tag.`) : null,
        k ? h('p', null, `Checkout Champ orders of this product: ${int(k.champ_orders)}; ${int(k.from_test_link)} from ads linking to the test links, ${int(k.from_other_pages)} from ads linking elsewhere (these inflate the Checkout Champ side), ${int(k.unknown)} with no known ad.`) : null,
        x.page_comparisons.length ? h('details', { class: 'ldg-more' }, h('summary', null, 'Secondary: Shopify page against Shopify page'),
          x.page_comparisons.map((pc) => h('div', null, h('p', null, h('strong', null, `${pc.a} against ${pc.b}: ${pc.verdict}`)), comparisonText(pc).map((t) => h('p', null, t))))) : null));
  };
  draw(p);
  return box;
}

function testSection(d, product, G, signal) {
  const parts = [note(`Test started ${d.start}. ${d.through ? `Measured: whole days ${dayYear(d.first_day)} to ${dayYear(d.through)} (${int(d.days)}).` : ''}`, { 'data-testid': 'landing-test-window' })];
  if (d.message) parts.push(note(d.message, { 'data-testid': 'landing-test-message' }));
  if (d.routes_error) parts.push(h('div', { class: 'ldg-error' }, d.routes_error));
  if (d.visitors_error) parts.push(h('div', { class: 'ldg-error', 'data-testid': 'landing-visitors-error' }, d.visitors_error));
  parts.push(note(d.caption), note(`Verdict rule: “Too early” until each side has at least ${int(d.min_orders)} orders and ${int(d.min_days)} whole days. A page is projected only after ${int(d.min_orders_projection)} orders. ${d.peeking}`));
  for (const p of d.products.filter((x) => !product || x.slug === product)) parts.push(testProduct(p, d, G, signal));
  return section('Checkout test: Checkout Champ against Shopify', 'landing-test', parts);
}

// ---------------------------------------------------------------- page table
const PAGE_COLUMNS = [
  { key: 'page', label: 'Page', num: false, sticky: true, cls: 'labelcol', sort: (r) => r.page, total: (t) => t.page,
    cell: (r) => h('div', { title: r.page }, h('span', { class: r.unmatched ? 'muted' : null }, r.page), r.note ? h('div', { class: 'ldg-why' }, r.note) : null) },
  { key: 'product', label: 'Product', num: false, sort: (r) => r.product || '', cell: (r) => r.product || '', total: () => '' },
  col('sessions', 'Visits', int, 'Upstack pixel sessions that viewed the page'),
  col('session_share', 'Share of visits', share, 'This page’s visits divided by the visits to all pages listed'),
  col('orders', 'Orders', int, 'New customers’ first orders placed on this page'),
  col('aov', 'AOV', money2, 'Average order value: order total (tax and shipping, before refunds) divided by orders'),
  col('spend', 'Meta spend', money, 'Spend of the Meta ads whose link goes to this page'),
  col('spend_share', 'Share of spend', share, 'This page’s Meta spend divided by all Meta spend shown'),
  col('nc_revenue', 'NC revenue', money, 'Upstack new-customer revenue credited to those same ads'),
  col('nc_roas', 'NC ROAS', times, 'Upstack new-customer revenue divided by Meta spend (return on ad spend)'),
  col('new_customers', 'New customers', dec1, 'Upstack new customers credited to those same ads'),
  col('cpa', 'CPA', money2, 'Cost per new customer: those ads’ Meta spend divided by their Upstack new customers'),
];

function coverageText(c) {
  const parts = [];
  if (isNum(c.spend_share)) parts.push(`${fmt.share(c.spend_share)} of Meta spend (${fmt.money(c.spend_on_page)} of ${fmt.money(c.spend_total)}) is on a page.`);
  if (!c.orders_loaded) parts.push('Orders are not loaded for this window, so orders and AOV are blank.');
  else if (isNum(c.orders_share)) {
    parts.push(`${fmt.share(c.orders_share)} of new customers’ orders are placed on a page (online store ${fmt.int(c.online_on_page)} of ${fmt.int(c.online_total)}, Checkout Champ ${fmt.int(c.champ_on_page)} of ${fmt.int(c.champ_total)}).`);
    parts.push(`Orders cover ${dayYear(c.orders_from)} to ${dayYear(c.orders_to)}.`);
  }
  if (isNum(c.unmatched_nc_revenue) && c.unmatched_nc_revenue > 0) parts.push(`Upstack also credits ${fmt.money(c.unmatched_nc_revenue)} of Meta new-customer revenue to no ad; it is in no row.`);
  return parts.join(' ');
}

function pageSection(d) {
  const table = createTable({ columns: PAGE_COLUMNS, rows: d.rows, total: d.total, rowKey: (r) => r.key, tableClass: 'compact', testid: 'landing-table', emptyText: 'Nothing recorded for landing pages in this window.' });
  const c = d.coverage || {};
  return section('By page', 'landing-pages-by-page',
    note(`Showing ${dayYear(d.range.from)} to ${dayYear(d.range.to)} (${fmt.int(d.range.days)} days, Pacific).`, { 'data-testid': 'landing-range' }),
    note(d.caption, { 'data-testid': 'landing-caption' }),
    note(coverageText(c), { 'data-testid': 'landing-coverage' }),
    c.session_days < d.range.days ? note(`Visits are loaded for ${fmt.int(c.session_days)} of ${fmt.int(d.range.days)} days.`, { 'data-testid': 'landing-visit-gap' }) : null,
    table.el);
}

// ---------------------------------------------------------------- conversion
function twoCell(key, f) {
  return (r) => h('span', { class: 'ldg-two' }, f(r.current[key]), isNum(r.previous[key]) ? h('span', { class: 'ldg-prev' }, `before ${f(r.previous[key])}`) : null);
}
const METRICS = [['visits', 'Visits', int], ['atc_rate', 'Add-to-cart rate', rate], ['orders', 'Orders', int], ['cvr', 'Conversion rate', rate], ['revenue', 'Revenue', money],
  ['aov', 'AOV', money2], ['spend', 'Meta spend', money], ['roas', 'ROAS', times], ['cpa', 'CPA', money2]];
const CHARTS = [['visits', 'Visits', 'int', 'bar'], ['cvr', 'Conversion rate', 'rate', 'line'], ['spend', 'Meta spend', 'money', 'bar'], ['cpa', 'CPA (cost per new customer)', 'money2', 'line'], ['roas', 'ROAS (return on ad spend)', 'roas', 'line']];
const GRAINS = [['day', 'Day'], ['week', 'Week'], ['month', 'Month']];

function conversionSection(d, nav) {
  const bySel = selectCtl({ name: 'Broken out by', testid: 'landing-by', options: Object.entries(d.dimensions), value: d.by, onChange: (v) => nav({ by: v, row: null }) });
  const grain = seg({ name: 'Period', options: GRAINS.map(([v, t]) => [v, t, null, `landing-grain-${v}`]), value: d.grain, onChange: (v) => nav({ grain: v }) });
  const sources = note(`Data starts: ${d.sources.map((s) => `${s.label} ${s.first ? dayYear(s.first) : 'not loaded'}`).join('; ')}. Earlier periods are blank.`, { 'data-testid': 'landing-sources' });
  if (!d.periods) return section('Conversion rate', 'landing-conversion', filterRow(bySel, grain), note('Not enough data is loaded yet for a whole period.'), sources, note(d.caption));
  const P = d.periods;
  const range = (x) => (x.from === x.to ? dayYear(x.from) : `${dayYear(x.from)} to ${dayYear(x.to)}`);
  const cols = [
    { key: 'label', label: d.dimensions[d.by], num: false, sticky: true, cls: 'labelcol', nosort: true,
      cell: (r) => h('div', null, h('span', { class: r.kind === 'row' ? null : 'muted' }, r.kind === 'row' ? r.label : h('strong', null, r.label)), r.why ? h('div', { class: 'ldg-why' }, r.why) : null) },
    ...METRICS.map(([key, label, f]) => ({ key, label, num: true, nosort: true, cell: twoCell(key, f) })),
  ];
  const table = createTable({ columns: cols, rows: d.rows, rowKey: (r) => r.key, tableClass: 'compact', testid: 'landing-conversion-table', emptyText: 'Nothing recorded.' }).el;
  const t = d.trend;
  const rowSel = selectCtl({ name: 'Trend for', testid: 'landing-trend-row', options: t.choices.map((c) => [c.key, c.label]), value: t.key, onChange: (v) => nav({ row: v }) });
  const canvases = [];
  const cards = CHARTS.map(([key, label, kind, type]) => {
    const any = t.points.some((x) => isNum(x[key]));
    const canvas = any ? h('canvas', { role: 'img', 'aria-label': `${label} by ${d.grain}` }) : null;
    if (canvas) canvases.push([canvas, key, label, kind, type]);
    return h('div', { class: 'card', 'data-testid': `landing-trend-${key}` }, h('h4', null, label), canvas ? h('div', { class: 'ldg-chart' }, canvas) : note(t.why || 'Not measured for this row.'));
  });
  const draw = () => {
    for (const [canvas, key, label, kind, type] of canvases) {
      trendChart(canvas, { labels: t.points.map((x) => x.from), grain: d.grain, left: { kind, title: '' }, right: null,
        datasets: [{ axis: 'left', type, label, kind, data: t.points.map((x) => (isNum(x[key]) ? x[key] : null)), color: type === 'bar' ? BAR_COLOR : LINE_COLOR }] });
    }
  };
  const el = section('Conversion rate', 'landing-conversion',
    filterRow(bySel, grain),
    note(`Latest whole ${d.grain}: ${range(P.current)}. Smaller figure: the ${d.grain} before, ${range(P.previous)}. This section uses its own periods, not the date range above.`, { 'data-testid': 'landing-periods' }),
    note(d.caption), sources, table,
    h('details', { class: 'ldg-more' }, h('summary', null, 'What can and cannot be computed'), d.computable.map((x) => h('p', null, x))),
    h('h3', null, `Trend: ${t.label}`), filterRow(rowSel), t.why ? note(t.why) : null,
    h('div', { class: 'ldg-charts' }, cards));
  return { el, draw };
}

export async function landingPagesPage(ctx) {
  const { params: p, signal } = ctx;
  const G = globalParams(p);
  const product = p.product || null;
  const by = p.by || 'product';
  const grain = p.grain || 'week';
  const row = p.row || null;
  document.title = 'Landing pages · Lonvera';
  const soft = (promise) => promise.then((v) => ({ v }), (e) => ({ e }));
  const only = product ? { product } : {};
  const [perf, routes, test, conv] = await Promise.all([
    api('/api/landing-pages/performance', { ...apiWindow(p), ...only }, { signal }),
    soft(api('/api/landing-pages/routing', {}, { signal })),
    soft(api('/api/landing-pages/test', {}, { signal })),
    soft(api('/api/landing-pages/conversion', { by, grain, ...(row ? { row } : {}), ...only }, { signal })),
  ]);
  if (!ctx.alive()) return;
  setRangeInfo(p, perf.window_info || null, null, { unclassified: false });

  const names = Object.fromEntries((perf.products || []).map((x) => [x.slug, x.name]));
  const state = { ...G, product, by: p.by || null, grain: p.grain || null, row };
  const nav = (change) => { navigate(href('/landing-pages', { ...state, ...change }), { scroll: false }); };
  const head = pageHeader({ title: 'Landing pages', description: 'Where ads send people, which checkout they get, and what each page returns.', badge: 'New customers only' });
  const crumbs = h('div', { class: 'crumbrow' }, breadcrumbs([{ label: 'Overview', href: href('/', G) }, { label: 'Landing pages' }]));
  const chip = (text, slug) => h('a', { class: 'seg', href: href('/landing-pages', { ...state, product: slug, row: null }), 'data-product': slug || 'all', 'aria-pressed': String(product === slug) }, text);
  const productCtl = h('div', { class: 'ctl', id: 'product-ctl' }, h('span', { class: 'ctl-name' }, 'Product'),
    h('span', { class: 'segs', role: 'group', 'aria-label': 'Product', 'data-testid': 'product-filter' }, chip('All', null), (perf.products || []).map((x) => chip(x.name, x.slug))));
  const conversion = conv.v ? conversionSection(conv.v, nav) : null;
  ctx.mount(h('div', { class: 'page', 'data-level': 'landing-pages' }, head, crumbs, filterRow(productCtl),
    note(perf.new_customers_only, { 'data-testid': 'landing-new-only' }),
    routes.v ? routingMap(routes.v, product, names) : section('Where visitors go', 'landing-routing', failed(routes.e)),
    test.v ? testSection(test.v, product, G, signal) : section('Checkout test', 'landing-test', failed(test.e)),
    pageSection(perf),
    conversion ? (conversion.el || conversion) : section('Conversion rate', 'landing-conversion', failed(conv.e))));
  if (conversion && conversion.draw) conversion.draw();
}
