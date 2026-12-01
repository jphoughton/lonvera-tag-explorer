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
  ['nc_purchases', 'Purchases', count, 1, true], ['cpa', 'CPA', money, -1], ['aov', 'AOV', money, 1], ['nc_roas', 'NC-ROAS', cell((v) => F2.format(v)), 1],
];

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
  const body = ROWS.map(([key, label, f, better, isCount]) => {
    const scale = rowScale(cols, key, better, isCount);
    return h('tr', { class: key === 'nc_roas' ? 'funnel-total' : null, 'data-key': key }, h('th', { class: 'funnel-metric', scope: 'row' }, label),
      cols.map((c, i) => { const s = scale(c); return h('td', { class: cls(c, i), 'data-col': c.key, style: s === null ? null : tint(s) }, f(c.m[key])); }));
  });
  // impact: how many ROAS points each metric added to or took from NC-ROAS in that column, with a bar from the cell's centre
  const biggestMove = Math.max(0.01, ...cols.flatMap((c) => Object.values(c.drivers.terms || {}).map(Math.abs)));
  const bar = (v) => (isNum(v) && Math.abs(v) >= 0.005 ? h('span', { class: 'funnel-bar ' + (v > 0 ? 'funnel-up' : 'funnel-down'), 'aria-hidden': 'true', style: `width: ${(Math.min(1, Math.abs(v) / biggestMove) * 46).toFixed(1)}%` }) : null);
  const targetLabel = d.target ? `${d.target.label} (${F2.format(d.target.nc_roas)})` : '';
  const driverRow = (key, label, value, extra = '') => h('tr', { class: 'funnel-driver' + extra, 'data-driver': key }, h('th', { class: 'funnel-metric', scope: 'row' }, label),
    cols.map((c, i) => {
      const v = value(c);
      if (c.is_target) return h('td', { class: cls(c, i, ' funnel-is-target'), 'data-col': c.key }, key === 'change' ? 'Target' : '');
      return h('td', { class: cls(c, i, c.drivers.biggest === key && Math.abs(v) >= 0.005 ? ' funnel-biggest' : ''), 'data-col': c.key },
        h('span', { class: 'funnel-num ' + (isNum(v) && Math.abs(v) >= 0.005 ? (v > 0 ? 'funnel-up' : 'funnel-down') : '') }, points(v)),
        h('span', { class: 'funnel-track' }, bar(v)));
    }));
  const dbody = [
    h('tr', { class: 'funnel-group' }, h('th', { class: 'funnel-metric', scope: 'rowgroup' }, 'Impact on NC-ROAS'), h('td', { colspan: cols.length }, d.target ? `Against ${targetLabel}: how far each metric put the period above or below it. Click any period to chart it above.` : 'No finished month to compare with yet.')),
    ...d.driver_rows.map((r) => driverRow(r.key, r.label, (c) => (c.drivers.terms ? c.drivers.terms[r.key] : null))),
    driverRow('change', 'Gap to target', (c) => c.drivers.change, ' funnel-total'),
  ];
  return h('div', { class: 'funnel-scroll', tabindex: '0', role: 'region', 'aria-label': 'Meta funnel by period' },
    h('table', { class: 'funnel-table', 'data-testid': 'funnel-table' }, h('thead', null, head), h('tbody', null, body), h('tbody', null, dbody)));
}

// ---------- the waterfall: the target period's NC-ROAS, what each metric added or took away, the picked period's NC-ROAS
const span = (c) => (c.label.startsWith('Week of') || c.kind === 'recent' || /\d{4}$/.test(c.label) ? `${c.label} (${c.range})` : `${c.label} ${c.range}`);
const short = (c) => (/^(Mon|Tue|Wed|Thu|Fri|Sat|Sun)$/.test(c.label) ? `${c.label} ${c.range}` : c.label);

export function waterfall(col, driverRows, target) {
  const dr = col.drivers;
  if (col.is_target) return h('p', { class: 'note-line', 'data-testid': 'funnel-waterfall-none' }, `${span(col)} is the target period. Pick another period to see how it differs.`);
  if (!dr.terms || !target) return h('p', { class: 'note-line', 'data-testid': 'funnel-waterfall-none' }, `No impact for ${span(col)}: a figure it needs is missing, or there is no finished month to compare with.`);
  let running = dr.from_roas;
  const steps = driverRows.map((r) => { const v = dr.terms[r.key]; const lo = Math.min(running, running + v), hi = Math.max(running, running + v); running += v; return { key: r.key, label: r.label, v, lo, hi, end: running }; });
  const top = Math.max(dr.from_roas, dr.to_roas, ...steps.map((x) => x.hi)) * 1.12 || 1;          // the axis starts at zero, so the two totals are drawn to scale
  const y = (v) => (v / top) * 100;
  const column = (key, label, lo, hi, tone, text) => h('div', { class: 'wf-col', 'data-step': key },
    h('div', { class: 'wf-plot' },
      h('div', { class: 'wf-bar ' + tone, style: `bottom: ${y(lo).toFixed(2)}%; height: ${Math.max(0.6, y(hi) - y(lo)).toFixed(2)}%` }),
      h('div', { class: 'wf-value ' + tone, style: `bottom: calc(${y(hi).toFixed(2)}% + 2px)` }, text)),
    h('div', { class: 'wf-label' }, label));
  const tone = (v) => (Math.abs(v) < 0.005 ? 'wf-flat' : v > 0 ? 'wf-up' : 'wf-down');
  return h('div', { class: 'wf', 'data-testid': 'funnel-waterfall', role: 'img',
    'aria-label': `NC-ROAS ${F2.format(dr.from_roas)} to ${F2.format(dr.to_roas)}: ` + steps.map((x) => `${x.label} ${points(x.v)}`).join(', ') },
    column('from', `Target: ${target.label}`, 0, dr.from_roas, 'wf-total', F2.format(dr.from_roas)),
    steps.map((x) => column(x.key, x.label, x.lo, x.hi, tone(x.v), points(x.v))),
    column('to', short(col), 0, dr.to_roas, 'wf-total', F2.format(dr.to_roas)));
}

function impactPanel(d, start, onTarget) {
  const byKey = new Map(d.columns.map((c) => [c.key, c]));
  const chartable = (key) => byKey.get(key) && byKey.get(key).drivers.terms && !byKey.get(key).is_target;
  const usable = d.columns.filter((c) => chartable(c.key));
  const first = chartable(start) ? start : chartable('mtd') ? 'mtd' : usable.length ? usable[usable.length - 1].key : d.columns[d.columns.length - 1].key;
  const pick = h('select', { 'aria-label': 'Period to chart', 'data-testid': 'funnel-impact-period' }, d.columns.map((c) => h('option', { value: c.key }, span(c))));
  const goal = h('select', { 'aria-label': 'Target period', 'data-testid': 'funnel-target' }, (d.targets || []).map((t) => h('option', { value: t.key }, `${t.label}: ${F2.format(t.nc_roas)}${t.key === d.best ? ' (best month)' : ''}`)));
  if (d.target) goal.value = d.target.key;
  goal.addEventListener('change', () => onTarget(goal.value === d.best ? null : goal.value));
  const body = h('div');
  const show = (key) => {
    const c = byKey.get(key);
    pick.value = key;
    body.replaceChildren(waterfall(c, d.driver_rows, d.target), c.drivers.terms && !c.is_target ? h('p', { class: 'dly-small funnel-key' }, `Starts at the target, ${d.target.label} (${d.target.range}). Green is where this period beats it, red where it falls short, and the bars add up to the gap. This shows which metric the gap is in, not why.`) : '');
  };
  pick.addEventListener('change', () => show(pick.value));
  show(first);
  const controls = h('div', { class: 'funnel-head' }, h('h3', { class: 'funnel-h3' }, 'Impact on NC-ROAS'), h('label', { class: 'funnel-pick' }, 'Period ', pick), d.target ? h('label', { class: 'funnel-pick' }, 'Target ', goal) : null);
  return { el: h('div', { class: 'funnel-impact' }, controls, body), show };
}

const SOURCES = 'Meta: spend, impressions, link clicks, page views and adds to cart (ATC). Upstack ad platform feed: new-customer (NC) purchases and revenue, so CPA (cost per acquisition) and ATC / Purchase divide one source by the other.';
const TERMS = 'NC-ROAS: new-customer return on ad spend, Meta only. It differs from the total NC ROAS in the story above and from the any-click figure on other pages. CPM: cost per 1,000 impressions. CTR: link clicks / impressions. CP ATC: cost per add to cart. AOV: average order value.';
const SCALE = 'Colour: green is better and red is worse than the middle of that row’s whole periods. Spend is not coloured; counts are coloured only for whole periods.';
const MOVED = 'Impact: every period is measured against one target period, the finished month with the highest NC-ROAS unless you pick another. The six metrics multiply to NC-ROAS exactly, so their points add up to the gap from the target (before rounding).';
const ACCOUNTS = [['all', 'All ad accounts'], ['main', 'Main account only']];

export function funnelSection(d, { account, selected, onAccount, onTarget }) {
  const segs = h('span', { class: 'segs', role: 'group', 'aria-label': 'Meta ad accounts', 'data-testid': 'funnel-account' }, ACCOUNTS.map(([key, label]) => h('button', {
    type: 'button', class: 'seg', 'aria-pressed': String(key === account), 'data-account': key, onclick: () => onAccount(key),
  }, label)));
  const top = h('div', { class: 'funnel-head' }, h('h2', { class: 'dly-h2' }, 'Meta funnel'), segs, d.loaded ? h('span', { class: 'dly-small', 'data-testid': 'funnel-through' }, `Data through ${fmt.day(d.through)}`) : null);
  if (!d.loaded) return h('section', { class: 'dly-section' }, top, h('p', { class: 'note-line', 'data-testid': 'funnel-empty' }, d.message));
  const el = table(d, selected);
  const impact = impactPanel(d, selected, onTarget);
  el.addEventListener('click', (e) => { const t = e.target.closest('[data-col]'); if (t) impact.show(t.dataset.col); });
  const sec = h('section', { class: 'dly-section', 'data-testid': 'funnel-section' }, top, impact.el, el,
    h('div', { class: 'dly-small funnel-key' }, SCALE),
    h('details', { class: 'dly-details', 'data-testid': 'funnel-sources' }, h('summary', null, 'Sources and definitions'), [SOURCES, MOVED, TERMS].map((t) => h('p', { class: 'note-line dly-note' }, t))));
  requestAnimationFrame(() => { el.scrollLeft = el.scrollWidth; });          // narrow screens open on the latest columns
  return sec;
}
