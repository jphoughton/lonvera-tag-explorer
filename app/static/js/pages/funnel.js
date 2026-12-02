// The Meta funnel of the Story page (/daily): a waterfall of what each metric added to or took from NC-ROAS in the picked period, then the table (metrics as rows, periods
// as columns, a green-to-red scale along each row, the same impact under it). Data: /api/funnel (app/funnel.py).
import { h, isNum, fmt } from '../util.js';

const num = (digits) => new Intl.NumberFormat('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
const F0 = num(0), F2 = num(2);
const cell = (fn) => (v) => (isNum(v) ? fn(v) : '–');
const money = cell((v) => '$' + F2.format(v));
const dollars = cell((v) => '$' + F0.format(v));
const count = cell((v) => F0.format(v));
const pct = cell((v) => F2.format(v * 100) + '%');
const pct0 = cell((v) => F0.format(v * 100) + '%');
const points = cell((v) => (Math.abs(v) < 0.005 ? '0.00' : (v > 0 ? '+' : '−') + F2.format(Math.abs(v))));

// [key, label, format, better: 1 higher / -1 lower / 0 not judged, isCount]. A count only compares between whole periods; spend is neither good nor bad.
export const ROWS = [
  ['spend', 'Spend', dollars, 0, true], ['cpm', 'CPM', money, -1], ['impressions', 'Impressions', count, 1, true], ['ctr', 'CTRs', pct, 1], ['link_clicks', 'Clicks', count, 1, true],
  ['click_to_page_view', 'Clicks To Page View', pct, 1], ['landing_page_views', 'Page Views', count, 1, true], ['cost_per_page_view', 'Cost Per Page View', money, -1],
  ['atc_rate', 'ATC Rate', pct, 1], ['add_to_carts', 'ATC Total', count, 1, true], ['cost_per_atc', 'CP ATC', money, -1], ['atc_to_purchase', 'ATC / Purchase', pct0, 1],
  ['new_visitors', 'NC Sessions', count, 1, true], ['nc_purchases', 'Purchases', count, 1, true], ['conv_rate', 'Clicks To Purchase', pct, 1], ['nc_conv_rate', 'NC Conv Rate', pct, 1], ['meta_conv_rate', 'Meta Conv Rate', pct, 1], ['cpa', 'CPA', money, -1], ['aov', 'AOV', money, 1], ['nc_roas', 'NC-ROAS', cell((v) => F2.format(v)), 1],
];

// what a row means, shown when the row label is hovered
const NC_SESSIONS_TIP = 'First-time visitors (Upstack), the closest measure of new-customer sessions';
const META_CONV_TIP = 'Meta-reported purchases per link click (Meta attribution, includes returning customers)';
const ROW_TIPS = { new_visitors: NC_SESSIONS_TIP, nc_conv_rate: 'New-customer purchases (the Purchases row) / NC Sessions (first-time visitors, Upstack)', meta_conv_rate: META_CONV_TIP };

// the formats a platform view names for its rows (the API sends names, the page owns the formats)
const FORMATS = { dollars, money, count, pct, pct0, roas: cell((v) => F2.format(v)) };
const rowsOf = (d) => (d.rows ? d.rows.map(([key, label, f, better, isCount]) => [key, label, FORMATS[f], better, isCount]) : ROWS.filter((r) => !(d.hide_rows || []).includes(r[0])));

// the background of a value: strength 0..1, sign says green (good) or red (bad)
const tint = (s) => (Math.abs(s) < 0.04 ? null : `background: color-mix(in srgb, var(${s > 0 ? '--good' : '--bad'}) ${Math.round(Math.min(1, Math.abs(s)) * 34)}%, var(--panel))`);

// The scale of one row: the whole history columns only, centred on their median, so the colour reads "good or bad against this metric's own periods".
export function rowScale(columns, key, better, isCount) {
  if (!better) return () => null;
  const vals = columns.filter((c) => c.kind === 'history' && c.closed && isNum(c.m[key])).map((c) => c.m[key]).sort((a, b) => a - b);
  if (vals.length < 3) return () => null;
  const mid = vals.length % 2 ? vals[(vals.length - 1) / 2] : (vals[vals.length / 2 - 1] + vals[vals.length / 2]) / 2;
  const lo = vals[0], hi = vals[vals.length - 1];
  return (c) => {
    const v = c.m[key];
    if (!isNum(v) || (isCount && !(c.kind === 'history' && c.closed))) return null;
    const span = v >= mid ? hi - mid : mid - lo;
    return span ? Math.max(-1, Math.min(1, (v - mid) / span)) * better : null;
  };
}

function table(d, selected) {
  const cols = d.columns;
  const firstRecent = cols.findIndex((c) => c.kind === 'recent');
  const cls = (c, i, extra = '') => `num${i === firstRecent ? ' funnel-split' : ''}${c.key === selected ? ' funnel-picked' : ''}${extra}`;
  const head = h('tr', null, h('th', { class: 'funnel-metric', scope: 'col', 'aria-label': 'Metric' }),
    cols.map((c, i) => h('th', { class: cls(c, i), scope: 'col', 'data-col': c.key }, h('span', { class: 'funnel-period' }, c.label), h('span', { class: 'funnel-range' }, c.range))));
  const body = rowsOf(d).map(([key, label, f, better, isCount]) => {
    const scale = rowScale(cols, key, better, isCount);
    return h('tr', { class: key === 'nc_roas' ? 'funnel-total' : null, 'data-key': key }, h('th', { class: 'funnel-metric', scope: 'row', title: ROW_TIPS[key] || null }, label),
      cols.map((c, i) => { const s = scale(c); return h('td', { class: cls(c, i), 'data-col': c.key, style: s === null ? null : tint(s) }, f(c.m[key])); }));
  });
  // impact: how many ROAS points each metric added to or took from NC-ROAS in that column, with a bar from the cell's centre
  const biggestMove = Math.max(0.01, ...cols.flatMap((c) => Object.values(c.drivers.terms || {}).map(Math.abs)));
  const bar = (v) => (isNum(v) && Math.abs(v) >= 0.005 ? h('span', { class: 'funnel-bar ' + (v > 0 ? 'funnel-up' : 'funnel-down'), 'aria-hidden': 'true', style: `width: ${(Math.min(1, Math.abs(v) / biggestMove) * 46).toFixed(1)}%` }) : null);
  const targetLabel = d.target ? `${d.target.label} (${isNum(d.target.nc_roas) ? F2.format(d.target.nc_roas) : 'no spend'})` : '';
  const driverRow = (key, label, value, extra = '') => h('tr', { class: 'funnel-driver' + extra, 'data-driver': key }, h('th', { class: 'funnel-metric', scope: 'row' }, label),
    cols.map((c, i) => {
      const v = value(c);
      if (c.is_target) return h('td', { class: cls(c, i, ' funnel-is-target'), 'data-col': c.key }, key === 'change' ? 'Target' : '');
      return h('td', { class: cls(c, i, c.drivers.biggest === key && Math.abs(v) >= 0.005 ? ' funnel-biggest' : ''), 'data-col': c.key },
        h('span', { class: 'funnel-num ' + (isNum(v) && Math.abs(v) >= 0.005 ? (v > 0 ? 'funnel-up' : 'funnel-down') : '') }, points(v)),
        h('span', { class: 'funnel-track' }, bar(v)));
    }));
  const dbody = [
    h('tr', { class: 'funnel-group' }, h('th', { class: 'funnel-metric', scope: 'rowgroup' }, `Impact on ${d.return_name || 'NC-ROAS'}`), h('td', { colspan: cols.length }, d.target ? `Against ${targetLabel}: how far each metric put the period above or below it. Click any period to chart it above.` : 'No finished month to compare with yet.')),
    ...d.driver_rows.map((r) => driverRow(r.key, r.label, (c) => (c.drivers.terms ? c.drivers.terms[r.key] : null))),
    driverRow('change', 'Gap to target', (c) => c.drivers.change, ' funnel-total'),
  ];
  return h('div', { class: 'funnel-scroll', tabindex: '0', role: 'region', 'aria-label': `${d.title || 'Meta funnel'} by period` },
    h('table', { class: 'funnel-table', 'data-testid': 'funnel-table' }, h('thead', null, head), h('tbody', null, body), h('tbody', null, dbody)));
}

// ---------- the waterfall: the target period's NC-ROAS, what each metric added or took away, the picked period's NC-ROAS
const span = (c) => (c.label.startsWith('Week of') || c.kind === 'recent' || /\d{4}$/.test(c.label) ? `${c.label} (${c.range})` : `${c.label} ${c.range}`);
const short = (c) => (/^(Mon|Tue|Wed|Thu|Fri|Sat|Sun)$/.test(c.label) ? `${c.label} ${c.range}` : c.label);

// the bars themselves: a total, the steps floating from one running value to the next, a total. The axis starts at zero, so the totals are drawn to scale.
function bars(from, steps, to, { testid, summary }) {
  let running = from.v;
  const placed = steps.map((x) => { const lo = Math.min(running, running + x.v), hi = Math.max(running, running + x.v); running += x.v; return { ...x, lo, hi }; });
  const top = Math.max(from.v, to.v, ...placed.map((x) => x.hi)) * 1.12 || 1;
  const y = (v) => (v / top) * 100;
  const column = (key, label, lo, hi, tone, text) => h('div', { class: 'wf-col', 'data-step': key },
    h('div', { class: 'wf-plot' },
      h('div', { class: 'wf-bar ' + tone, style: `bottom: ${y(lo).toFixed(2)}%; height: ${Math.max(0.6, y(hi) - y(lo)).toFixed(2)}%` }),
      h('div', { class: 'wf-value ' + tone, style: `bottom: calc(${y(hi).toFixed(2)}% + 2px)` }, text)),
    h('div', { class: 'wf-label' }, label));
  const tone = (v) => (Math.abs(v) < 0.005 ? 'wf-flat' : v > 0 ? 'wf-up' : 'wf-down');
  return h('div', { class: 'wf', 'data-testid': testid, role: 'img', 'aria-label': summary },
    column('from', from.label, 0, from.v, 'wf-total', F2.format(from.v)),
    placed.map((x) => column(x.key, x.label, x.lo, x.hi, tone(x.v), points(x.v))),
    column('to', to.label, 0, to.v, 'wf-total', F2.format(to.v)));
}

export function waterfall(col, driverRows, target) {
  const dr = col.drivers;
  if (col.is_target) return h('p', { class: 'note-line', 'data-testid': 'funnel-waterfall-none' }, `${span(col)} is the target period. Pick another period to see how it differs.`);
  if (!dr.terms || !target) return h('p', { class: 'note-line', 'data-testid': 'funnel-waterfall-none' }, `No impact for ${span(col)}: a figure it needs is missing or zero here or in the target month, or there is no finished month to compare with.`);
  const steps = driverRows.map((r) => ({ key: r.key, label: r.label, v: dr.terms[r.key] }));
  return bars({ label: `Target: ${target.label}`, v: dr.from_roas }, steps, { label: short(col), v: dr.to_roas },
    { testid: 'funnel-waterfall', summary: `NC-ROAS ${F2.format(dr.from_roas)} to ${F2.format(dr.to_roas)}: ` + steps.map((x) => `${x.label} ${points(x.v)}`).join(', ') });
}

// ---------- by product (only with All products): where the gap from the target sits, then each product's own numbers in the target month and the picked period
// [metric key, label, format, better: 1 higher / -1 lower / 0 not judged]
const PRODUCT_METRICS = [
  ['spend', 'Spend', dollars, 0], ['share', 'Share of spend', pct, 0], ['nc_roas', 'NC-ROAS', cell((v) => F2.format(v)), 1], ['cpa', 'NC CPA', money, -1], ['cpm', 'CPM', money, -1], ['ctr', 'CTR', pct, 1],
  ['cplc', 'CPLC', money, -1], ['conv_rate', 'Conv rate', pct, 1], ['aov', 'AOV', money, 1], ['link_to_atc', 'Link click to ATC', pct, 1], ['atc_rate', 'Page view to ATC', pct, 1], ['atc_to_purchase', 'ATC to purchase', pct, 1],
];

function bridgeChart(col, d) {
  const b = col.bridge;
  if (!b) return h('p', { class: 'note-line', 'data-testid': 'funnel-bridge-none' }, `No product split for ${span(col)}: a figure it needs is missing.`);
  const name = Object.fromEntries(d.product_rows.map((r) => [r.key, r.label]));
  const steps = [{ key: 'mix', label: 'Spend between products', v: b.mix }, ...b.within.map((w) => ({ key: w.product, label: name[w.product], v: w.points })), { key: 'mixed', label: 'Mixed campaigns', v: b.mixed }];
  return bars({ label: `Target: ${d.target.label}`, v: b.from }, steps, { label: short(col), v: b.to },
    { testid: 'funnel-bridge', summary: `NC-ROAS ${F2.format(b.from)} to ${F2.format(b.to)}: ` + steps.map((x) => `${x.label} ${points(x.v)}`).join(', ') });
}

// inside each product: its points in the bridge split over the six funnel metrics, so rows and columns both add up
function insideTable(col, d) {
  const b = col.bridge;
  const name = Object.fromEntries(d.product_rows.map((r) => [r.key, r.label]));
  const biggest = Math.max(0.01, ...b.within.flatMap((w) => Object.values(w.metrics || {}).map(Math.abs)));
  const total = (key) => (b.within.every((w) => w.metrics) ? b.within.reduce((t, w) => t + w.metrics[key], 0) : null);
  const td = (v, scale = biggest, attrs = {}) => h('td', { style: isNum(v) ? tint(v / scale) : null, ...attrs }, points(v));
  const sum = b.within.reduce((t, w) => t + w.points, 0);
  return h('div', { class: 'funnel-scroll' }, h('table', { class: 'funnel-table funnel-mini', 'data-testid': 'funnel-inside' },
    h('thead', null, h('tr', null, h('th', { class: 'funnel-metric' }, 'Inside each product'), b.within.map((w) => h('th', null, name[w.product])), h('th', null, 'Three together'))),
    h('tbody', null, d.driver_rows.map((r) => h('tr', { 'data-driver': r.key }, h('th', { class: 'funnel-metric', scope: 'row' }, r.label),
      b.within.map((w) => td(w.metrics ? w.metrics[r.key] : null, biggest, { 'data-col': w.product })), td(total(r.key), biggest, { 'data-col': 'all' }))),
    h('tr', { class: 'funnel-total', 'data-driver': 'total' }, h('th', { class: 'funnel-metric', scope: 'row' }, 'Total'), b.within.map((w) => td(w.points, biggest, { 'data-col': w.product })), td(sum, biggest, { 'data-col': 'all' })))));
}

function productTable(col, d) {
  const share = (all, key) => {
    const total = d.product_rows.reduce((t, r) => t + (all[r.key].spend || 0), 0);
    return total && isNum(all[key].spend) ? all[key].spend / total : null;
  };
  const val = (all, key, metric) => (metric === 'share' ? share(all, key) : all[key][metric]);
  const head = [h('tr', null, h('th', { class: 'funnel-metric', rowspan: 2 }, 'By product'), d.product_rows.map((r) => h('th', { colspan: 2, class: 'funnel-split' }, r.label))),
    h('tr', null, d.product_rows.map(() => [h('th', { class: 'funnel-split' }, d.target.label), h('th', null, short(col))]))];
  const body = PRODUCT_METRICS.map(([key, label, f, better]) => h('tr', { 'data-key': key }, h('th', { class: 'funnel-metric', scope: 'row' }, label),
    d.product_rows.map((r) => {
      const was = val(d.target_products, r.key, key), now = val(col.products, r.key, key);
      const moved = better && isNum(was) && was && isNum(now) ? Math.max(-1, Math.min(1, ((now - was) / was) * 2.5)) * better : null;
      return [h('td', { class: 'funnel-split', 'data-col': `${r.key}-target` }, f(was)), h('td', { 'data-col': `${r.key}-now`, style: moved === null ? null : tint(moved) }, f(now))];
    })));
  return h('div', { class: 'funnel-scroll' }, h('table', { class: 'funnel-table funnel-mini', 'data-testid': 'funnel-products' }, h('thead', null, head), h('tbody', null, body)));
}

const BRIDGE_NOTE = 'Spend between products: the period’s split of spend across the three products, each at its target-month return. Each product: how far its own return moved, weighted by its share of spend. Mixed campaigns: campaigns whose name holds no single product, which the feed cannot divide. The five bars add up to the gap. They show where the gap sits, not why.';
const COLUMNS_NOTE = 'NC CPA: cost per new customer. CPLC: cost per link click. Conv rate: new-customer purchases / link clicks. In the product table, green and red compare the period with the same product’s target month.';

function productPanel(d) {
  const body = h('div');
  const show = (col) => {
    if (col.is_target) body.replaceChildren(h('p', { class: 'note-line' }, `${span(col)} is the target period. Pick another period to see the product split.`));
    else if (!d.target_products) body.replaceChildren(h('p', { class: 'note-line' }, 'No finished month to compare with yet.'));
    else body.replaceChildren(bridgeChart(col, d), col.bridge ? h('p', { class: 'dly-small funnel-key' }, BRIDGE_NOTE) : '', col.bridge ? insideTable(col, d) : '', productTable(col, d), h('p', { class: 'dly-small funnel-key' }, COLUMNS_NOTE));
    title.textContent = `By product: ${span(col)} against ${d.target ? d.target.label : 'the target'}`;
  };
  const title = h('h3', { class: 'funnel-h3' });
  return { el: h('div', { class: 'funnel-impact funnel-byproduct', 'data-testid': 'funnel-byproduct' }, title, body), show };
}

function impactPanel(d, start, onTarget, onShow) {
  const byKey = new Map(d.columns.map((c) => [c.key, c]));
  const chartable = (key) => byKey.get(key) && byKey.get(key).drivers.terms && !byKey.get(key).is_target;
  const usable = d.columns.filter((c) => chartable(c.key));
  const first = chartable(start) ? start : chartable('mtd') ? 'mtd' : usable.length ? usable[usable.length - 1].key : d.columns[d.columns.length - 1].key;
  const pick = h('select', { 'aria-label': 'Period to chart', 'data-testid': 'funnel-impact-period' }, d.columns.map((c) => h('option', { value: c.key }, span(c))));
  const goal = h('select', { 'aria-label': 'Target period', 'data-testid': 'funnel-target' }, (d.targets || []).map((t) => h('option', { value: t.key }, `${t.label}: ${isNum(t.nc_roas) ? F2.format(t.nc_roas) : 'no spend'}${t.key === d.best ? (d.product ? ' (best month, all products)' : ' (best month)') : ''}`)));
  if (d.target) goal.value = d.target.key;
  goal.addEventListener('change', () => onTarget(goal.value === d.best ? null : goal.value));
  const body = h('div');
  const show = (key) => {
    const c = byKey.get(key);
    pick.value = key;
    if (onShow) onShow(c);
    body.replaceChildren(waterfall(c, d.driver_rows, d.target), c.drivers.terms && !c.is_target ? h('p', { class: 'dly-small funnel-key' }, `Starts at the target, ${d.target.label} (${d.target.range}). Green is where this period beats it, red where it falls short, and the bars add up to the gap. This shows which metric the gap is in, not why.`) : '');
  };
  pick.addEventListener('change', () => show(pick.value));
  show(first);
  const controls = h('div', { class: 'funnel-head' }, h('h3', { class: 'funnel-h3' }, `Impact on ${d.return_name || 'NC-ROAS'}`), h('label', { class: 'funnel-pick' }, 'Period ', pick), d.target ? h('label', { class: 'funnel-pick' }, 'Target ', goal) : null);
  return { el: h('div', { class: 'funnel-impact' }, controls, body), show };
}

const SOURCES = 'A product is read from the campaign name; Mixed and other holds the campaigns that name no single product. Meta: spend, impressions, link clicks, page views and adds to cart (ATC). Upstack ad platform feed: new-customer (NC) purchases and revenue, so CPA (cost per acquisition) and ATC / Purchase divide one source by the other.';
const TERMS = 'NC-ROAS: new-customer return on ad spend, Meta only. It differs from the total NC ROAS in the story above and from the any-click figure on other pages. CPM: cost per 1,000 impressions. CTR: link clicks / impressions. CP ATC: cost per add to cart. Clicks To Purchase: new-customer purchases per click (purchases / clicks). NC Sessions: first-time visitors (Upstack), the closest measure of new-customer sessions, for sessions whose source is Meta Ads; shown on the all-accounts, all-products view only. NC Conv Rate: new-customer purchases / NC Sessions. Meta Conv Rate: Meta-reported purchases per link click (Meta attribution, includes returning customers). AOV: average order value.';
const SCALE = 'Colour: green is better and red is worse than the middle of that row’s whole periods. Spend is not coloured; counts are coloured only for whole periods.';
const MOVED = 'Impact: every period is measured against one target period, the finished month with the highest NC-ROAS unless you pick another. The six metrics multiply to NC-ROAS exactly, so their points add up to the gap from the target (before rounding).';
const MOVED_PAID = 'Impact: every period is measured against one target period, the finished month with the highest return unless you pick another. The five metrics multiply to the return exactly, so their points add up to the gap from the target (before rounding).';
const TERMS_PAID = 'NC-ROAS: new-customer return on ad spend on the basis above; it differs from the Meta view. CPM: cost per 1,000 impressions. Impressions To Sessions: Upstack pixel sessions / impressions (the pixel sees the visit, so this stands in for CTR and clicks to page view). ATC: add to cart. CP ATC: cost per add to cart. NC CPA: cost per new customer. NC Sessions: first-time visitors (Upstack), the closest measure of new-customer sessions, for sessions whose source is the platform (both: the sum of Meta Ads and Google Ads). AOV: average order value.';
const PLATFORM_CHOICES = [['meta', 'Meta'], ['google', 'Google'], ['both', 'Meta + Google']];
const ACCOUNTS = [['all', 'All ad accounts'], ['main', 'Main account only']];

const PRODUCT_CHOICES = [['', 'All products'], ['vita-bull', 'Vita Bull'], ['beef-liver', 'Beef Liver'], ['boneflex', 'Boneflex'], ['mixed', 'Mixed and other']];

export function funnelSection(d, { account, product, platform = 'meta', selected, onAccount, onTarget, onProduct, onPlatform }) {
  const paid = platform !== 'meta';
  const plats = h('span', { class: 'segs', role: 'group', 'aria-label': 'Platform', 'data-testid': 'funnel-platform' }, PLATFORM_CHOICES.map(([key, label]) => h('button', {
    type: 'button', class: 'seg', 'aria-pressed': String(key === platform), 'data-platform': key, onclick: () => onPlatform && onPlatform(key),
  }, label)));
  const prods = paid ? null : h('span', { class: 'segs', role: 'group', 'aria-label': 'Product', 'data-testid': 'funnel-product' }, PRODUCT_CHOICES.map(([key, label]) => h('button', {
    type: 'button', class: 'seg', 'aria-pressed': String(key === product), 'data-product': key || 'all', onclick: () => onProduct(key),
  }, label)));
  const segs = paid ? null : h('span', { class: 'segs', role: 'group', 'aria-label': 'Meta ad accounts', 'data-testid': 'funnel-account' }, ACCOUNTS.map(([key, label]) => h('button', {
    type: 'button', class: 'seg', 'aria-pressed': String(key === account), 'data-account': key, onclick: () => onAccount(key),
  }, label)));
  const heading = paid ? d.title || 'Funnel' : product ? `Meta funnel: ${PRODUCT_CHOICES.find((c) => c[0] === product)[1]}` : 'Meta funnel';
  const top = h('div', { class: 'funnel-head' }, h('h2', { class: 'dly-h2' }, heading), plats, prods, segs, d.loaded ? h('span', { class: 'dly-small', 'data-testid': 'funnel-through' }, `Data through ${fmt.day(d.through)}`) : null);
  const basis = paid && d.basis ? h('p', { class: 'dly-small funnel-key', 'data-testid': 'funnel-basis' }, d.basis) : null;
  if (!d.loaded) return h('section', { class: 'dly-section' }, top, h('p', { class: 'note-line', 'data-testid': 'funnel-empty' }, d.message));
  const el = table(d, selected);
  const byProduct = product || paid ? null : productPanel(d);
  const impact = impactPanel(d, selected, onTarget, byProduct && byProduct.show);
  el.addEventListener('click', (e) => { const t = e.target.closest('[data-col]'); if (t) impact.show(t.dataset.col); });
  const sec = h('section', { class: 'dly-section', 'data-testid': 'funnel-section' }, top, basis, impact.el, el,
    h('div', { class: 'dly-small funnel-key' }, SCALE),
    byProduct ? byProduct.el : null,
    h('details', { class: 'dly-details', 'data-testid': 'funnel-sources' }, h('summary', null, 'Sources and definitions'), (paid ? [d.basis, MOVED_PAID, TERMS_PAID] : [SOURCES, MOVED, TERMS]).map((t) => h('p', { class: 'note-line dly-note' }, t))));
  requestAnimationFrame(() => { el.scrollLeft = el.scrollWidth; });          // narrow screens open on the latest columns
  return sec;
}
