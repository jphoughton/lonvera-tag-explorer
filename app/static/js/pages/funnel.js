// Lonvera, Performance, Funnel: spend to new-customer return, one column per month of the year, then month to date, last 7 and last 3 days. See app/funnel.py.
import { h, fmt, qs, navigate, isNum } from '../util.js';
import { api } from '../api.js';
import { pageHeader } from '../ui/pagehead.js';

const num = (digits) => new Intl.NumberFormat('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
const F0 = num(0), F2 = num(2);
const cell = (fn) => (v) => (isNum(v) ? fn(v) : '–');
const money = cell((v) => '$' + F2.format(v));
const dollars = cell((v) => '$' + F0.format(v));
const count = cell((v) => F0.format(v));
const pct = cell((v) => F2.format(v * 100) + '%');
const pct0 = cell((v) => F0.format(v * 100) + '%');
// [key, label, format, shaded]
export const ROWS = [
  ['spend', 'Spend', dollars, true], ['cpm', 'CPM', money, true], ['impressions', 'Impressions', count], ['ctr', 'CTRs', pct], ['link_clicks', 'Clicks', count, true],
  ['click_to_page_view', 'Clicks To Page View', pct], ['landing_page_views', 'Page Views', count, true], ['cost_per_page_view', 'Cost Per Page View', money],
  ['atc_rate', 'ATC Rate', pct], ['add_to_carts', 'ATC Total', count, true], ['cost_per_atc', 'CP ATC', money], ['atc_to_purchase', 'ATC / Purchase', pct0],
  ['nc_purchases', 'Purchases', count, true], ['cpa', 'CPA', money], ['aov', 'AOV', money], ['nc_roas', 'NC-ROAS', cell((v) => F2.format(v))],
];
const SOURCES = 'Meta: spend, impressions, link clicks, page views and adds to cart (ATC). Upstack ad platform feed: new-customer (NC) purchases and revenue. '
  + 'CPA (cost per acquisition) and ATC / Purchase divide one source by the other. NC-ROAS (new-customer return on ad spend) on this page differs from the any-click figure on other pages.';
const TERMS = 'CPM: cost per 1,000 impressions. CTR: link clicks / impressions. CP ATC: cost per add to cart. AOV: average order value.';
const ACCOUNTS = [['all', 'All ad accounts'], ['main', 'Main account only']];

function table(d) {
  const firstRecent = d.columns.findIndex((c) => c.kind === 'recent');
  const cls = (i, extra = '') => `num${i === firstRecent ? ' funnel-split' : ''}${extra}`;
  const head = h('tr', null, h('th', { class: 'funnel-metric', scope: 'col', 'aria-label': 'Metric' }),
    d.columns.map((c, i) => h('th', { class: cls(i), scope: 'col', 'data-col': c.key }, h('span', { class: 'funnel-period' }, c.label), h('span', { class: 'funnel-range' }, c.range))));
  const body = ROWS.map(([key, label, f, shaded]) => h('tr', { class: shaded ? 'funnel-shaded' : null, 'data-key': key },
    h('th', { class: 'funnel-metric', scope: 'row' }, label),
    d.columns.map((c, i) => h('td', { class: cls(i), 'data-col': c.key }, f(c.m[key])))));
  return h('div', { class: 'funnel-scroll', tabindex: '0', role: 'region', 'aria-label': 'Funnel by period' },
    h('table', { class: 'funnel-table', 'data-testid': 'funnel-table' }, h('thead', null, head), h('tbody', null, body)));
}

export async function funnelPage(ctx) {
  const { params: p, signal } = ctx;
  const account = p.account === 'main' ? 'main' : 'all';
  document.title = 'Funnel · Lonvera';
  const d = await api('/api/funnel', { account }, { signal });
  if (!ctx.alive()) return;
  const segs = h('span', { class: 'segs', role: 'group', 'aria-label': 'Meta ad accounts', 'data-testid': 'funnel-account' }, ACCOUNTS.map(([key, label]) => h('button', {
    type: 'button', class: 'seg' + (key === account ? ' on' : ''), 'aria-pressed': String(key === account), 'data-account': key,
    onclick: () => navigate('/funnel' + qs(key === 'all' ? {} : { account: key })),
  }, label)));
  const head = pageHeader({ title: 'Funnel', badge: 'Meta only', actions: segs, description: 'Meta spend through to new-customer return, by month and for the latest days.', testid: 'funnel-head' });
  if (!d.loaded) {
    ctx.mount(h('div', { class: 'page', 'data-level': 'funnel' }, head, h('div', { class: 'empty-range', role: 'status', 'data-testid': 'funnel-empty' }, d.message)));
    return;
  }
  const el = table(d);
  ctx.mount(h('div', { class: 'page', 'data-level': 'funnel' }, head,
    h('div', { class: 'note-line', 'data-testid': 'funnel-through' }, `Data through ${fmt.day(d.through)}, ${d.through.slice(0, 4)}. Updates daily.`),
    el,
    h('div', { class: 'note-line muted small', 'data-testid': 'funnel-sources' }, SOURCES),
    h('div', { class: 'note-line muted small' }, TERMS)));
  el.scrollLeft = el.scrollWidth;                    // narrow screens open on the latest columns
}
