// The Meta funnel table of the Story page (/daily): metrics as rows, periods as columns, a green-to-red scale along each row, and under it what moved NC-ROAS
// in each column. Data: /api/funnel (app/funnel.py).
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
  // drivers: ROAS points each step added or took away against the comparison named in the first row
  const biggestMove = Math.max(0.01, ...cols.flatMap((c) => Object.values(c.drivers.terms || {}).map(Math.abs)));
  const driverRow = (key, label, value, extra = '') => h('tr', { class: 'funnel-driver' + extra, 'data-driver': key }, h('th', { class: 'funnel-metric', scope: 'row' }, label),
    cols.map((c, i) => {
      const v = value(c);
      return h('td', { class: cls(c, i, c.drivers.biggest === key && Math.abs(v) >= 0.005 ? ' funnel-biggest' : ''), 'data-col': c.key, style: isNum(v) ? tint(v / biggestMove) : null }, points(v));
    }));
  const dbody = [
    h('tr', { class: 'funnel-group' }, h('th', { class: 'funnel-metric', scope: 'rowgroup' }, 'What moved NC-ROAS'), h('td', { colspan: cols.length }, 'ROAS points each step added or took away. Boxed: the biggest in that column.')),
    h('tr', { class: 'funnel-vs' }, h('th', { class: 'funnel-metric', scope: 'row' }, 'Compared with'),
      cols.map((c, i) => h('td', { class: cls(c, i), title: `NC-ROAS ${isNum(c.drivers.from_roas) ? F2.format(c.drivers.from_roas) : '–'} to ${isNum(c.drivers.to_roas) ? F2.format(c.drivers.to_roas) : '–'}` }, isNum(c.drivers.change) ? c.drivers.vs : '–'))),
    driverRow('change', 'NC-ROAS change', (c) => c.drivers.change, ' funnel-total'),
    ...d.driver_rows.map((r) => driverRow(r.key, r.label, (c) => (c.drivers.terms ? c.drivers.terms[r.key] : null))),
  ];
  return h('div', { class: 'funnel-scroll', tabindex: '0', role: 'region', 'aria-label': 'Meta funnel by period' },
    h('table', { class: 'funnel-table', 'data-testid': 'funnel-table' }, h('thead', null, head), h('tbody', null, body), h('tbody', null, dbody)));
}

const SOURCES = 'Meta: spend, impressions, link clicks, page views and adds to cart (ATC). Upstack ad platform feed: new-customer (NC) purchases and revenue, so CPA (cost per acquisition) and ATC / Purchase divide one source by the other.';
const TERMS = 'NC-ROAS: new-customer return on ad spend, Meta only. It differs from the total NC ROAS in the story above and from the any-click figure on other pages. CPM: cost per 1,000 impressions. CTR: link clicks / impressions. CP ATC: cost per add to cart. AOV: average order value.';
const SCALE = 'Colour: green is better and red is worse than the middle of that row’s whole periods. Spend is not coloured; counts are coloured only for whole periods.';
const MOVED = 'The six steps multiply to NC-ROAS exactly, so their points add up to the change (before rounding). They show which step moved, not why.';
const ACCOUNTS = [['all', 'All ad accounts'], ['main', 'Main account only']];

export function funnelSection(d, { account, selected, onAccount }) {
  const segs = h('span', { class: 'segs', role: 'group', 'aria-label': 'Meta ad accounts', 'data-testid': 'funnel-account' }, ACCOUNTS.map(([key, label]) => h('button', {
    type: 'button', class: 'seg', 'aria-pressed': String(key === account), 'data-account': key, onclick: () => onAccount(key),
  }, label)));
  const top = h('div', { class: 'funnel-head' }, h('h2', { class: 'dly-h2' }, 'Meta funnel'), segs, d.loaded ? h('span', { class: 'dly-small', 'data-testid': 'funnel-through' }, `Data through ${fmt.day(d.through)}`) : null);
  if (!d.loaded) return h('section', { class: 'dly-section' }, top, h('p', { class: 'note-line', 'data-testid': 'funnel-empty' }, d.message));
  const el = table(d, selected);
  const sec = h('section', { class: 'dly-section', 'data-testid': 'funnel-section' }, top, el,
    h('div', { class: 'dly-small funnel-key' }, SCALE),
    h('details', { class: 'dly-details', 'data-testid': 'funnel-sources' }, h('summary', null, 'Sources and definitions'), [SOURCES, MOVED, TERMS].map((t) => h('p', { class: 'note-line dly-note' }, t))));
  requestAnimationFrame(() => { el.scrollLeft = el.scrollWidth; });          // narrow screens open on the latest columns
  return sec;
}
