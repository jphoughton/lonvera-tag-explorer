// Landing pages: five headline numbers, one collapsible table (product -> checkout -> page), a small checkout test card per product, and the ad link routing behind a toggle.
// Every figure is computed by the server (app/landing_view.py, landing_test.py); a blank has its reason on hover.
import { h, fmt, isNum, href, apiWindow, globalParams } from '../util.js';
import { api } from '../api.js';
import { setRangeInfo } from '../controls.js';
import { breadcrumbs } from '../components.js';
import { pageHeader } from '../ui/pagehead.js';

const blank = (f) => (v) => (isNum(v) ? f(v) : '');
const money = blank((v) => fmt.money(v));
const money2 = blank((v) => fmt.money2(v));
const times = blank((v) => fmt.roas(v));
const int = blank((v) => fmt.int(v));
const rate = blank((v) => fmt.rate(v));
const dayYear = (s) => (s ? `${fmt.day(s)}, ${String(s).slice(0, 4)}` : '');
const note = (text, attrs = {}) => h('div', { class: 'note-line', ...attrs }, text);
const failed = (e) => h('div', { class: 'ldg-error' }, `This section could not be loaded: ${e && e.message ? e.message : 'unknown error'}.`);

const HEAD = [['spend', 'Spend', money, 'Meta + Google'], ['new_customers', 'New customers', int], ['cpa', 'CPA', money2, 'Spend divided by new customers'],
  ['cost_per_visitor', 'Cost per visitor', money2, 'Spend divided by landing page visits'],
  ['revenue', 'Revenue', money, 'New customers’ orders'], ['roas', 'ROAS', times, 'Revenue divided by spend']];
const COLS = [['spend', 'Spend', money], ['visitors', 'Visits', int], ['cost_per_visitor', 'Cost per visitor', money2], ['atc', 'Add to cart', int], ['checkout_started', 'Checkout started', int], ['orders', 'Orders', int],
  ['cvr', 'Conversion', rate], ['aov', 'AOV', money2], ['cpa', 'CPA', money2], ['roas', 'ROAS', times]];

const headline = (d) => h('div', { class: 'ldg-head', 'data-testid': 'landing-headline' }, HEAD.map(([k, label, f, title]) => h('div', { class: 'card', title: title || null, 'data-k': k },
  note(label), h('div', { class: 'ldg-big' }, f(d.headline[k]) || '–'))));

function tree(d) {
  const open = new Set();
  const body = h('tbody');
  const line = (r, id, depth) => {
    const kids = r.rows && r.rows.length;
    const name = kids ? h('button', { type: 'button', class: 'ldg-toggle', 'aria-expanded': String(open.has(id)), onclick: () => { if (open.has(id)) open.delete(id); else open.add(id); draw(); } },
      `${open.has(id) ? '▾' : '▸'} ${r.label}`) : h('span', null, r.label);
    return h('tr', { 'data-level': r.level, class: `ldg-l${depth}` }, h('td', { class: 'labelcol' }, name),
      COLS.map(([k, , f]) => h('td', { class: 'num', 'data-k': k, title: (r.why && r.why[k]) || null }, f(r[k]))));
  };
  function draw() {
    const out = [];
    const walk = (r, id, depth) => { out.push(line(r, id, depth)); if (open.has(id)) (r.rows || []).forEach((c, i) => walk(c, `${id}/${i}`, depth + 1)); };
    d.products.forEach((p) => walk(p, p.slug, 0));
    d.unassigned.forEach((r) => out.push(line(r, r.key, 0)));
    out.push(line(d.total, 'total', 0));
    body.replaceChildren(...out);
  }
  draw();
  return h('div', { class: 'ldg-scroll' }, h('table', { class: 'compact', 'data-testid': 'landing-table' },
    h('thead', null, h('tr', null, h('th', { class: 'labelcol' }, 'Product, checkout, page'), COLS.map(([, label]) => h('th', { class: 'num' }, label)))), body));
}

const DAILY = [['visitors', 'Visits', int], ['atc', 'Add to cart', int], ['orders', 'New orders', int], ['atc_rate', 'Add-to-cart rate', rate], ['cvr', 'Conversion rate', rate],
  ['revenue', 'New revenue', money], ['spend', 'Spend', money], ['cost_per_visitor', 'Cost per visitor', money2], ['cpa', 'CPA', money2]];

const daily = (d) => h('section', { class: 'ldg-section' }, h('h2', null, 'By day'), h('div', { class: 'ldg-scroll' }, h('table', { class: 'compact', 'data-testid': 'landing-daily' },
  h('thead', null, h('tr', null, h('th', { class: 'labelcol' }, ''), d.daily.map((x) => h('th', { class: 'num' }, fmt.day(x.day))))),
  h('tbody', null, DAILY.map(([k, label, f]) => h('tr', { 'data-k': k }, h('td', { class: 'labelcol' }, label), d.daily.map((x) => h('td', { class: 'num' }, f(x[k])))))))));

function testCard(p) {
  const arms = p.variants.filter((v) => !v.sub);
  return h('div', { class: 'card', 'data-testid': `landing-test-${p.slug}` }, h('h3', null, p.name),
    h('div', { class: 'ldg-verdict', 'data-testid': `landing-verdict-${p.slug}` }, p.comparison.verdict),
    h('table', { class: 'compact' }, h('thead', null, h('tr', null, h('th'), ['Visitors', 'Orders', 'Conversion', 'CPA'].map((t) => h('th', { class: 'num' }, t)))),
      h('tbody', null, arms.map((v) => h('tr', null, h('td', null, v.checkout === 'CheckoutChamp' ? 'Checkout Champ' : 'Shopify'),
        [int(v.visitors), int(v.orders), rate(v.cvr), money2(v.cpa)].map((x) => h('td', { class: 'num' }, x)))))));
}

function testSection(d) {
  return h('section', { class: 'ldg-section', 'data-testid': 'landing-test' }, h('h2', null, 'Checkout Champ vs Shopify test'),
    d.message ? note(d.message) : null,
    d.routes_error ? h('div', { class: 'ldg-error' }, d.routes_error) : null,
    d.visitors_error ? h('div', { class: 'ldg-error', 'data-testid': 'landing-visitors-error' }, d.visitors_error) : null,
    h('div', { class: 'ldg-map' }, d.products.map(testCard)));
}

function routing(d) {
  const body = !d || d.status !== 'ok'
    ? h('div', { class: 'ldg-error', 'data-testid': 'landing-routing-error' }, (d && d.error) || 'The routing map cannot be shown.')
    : h('div', { class: 'ldg-map' }, d.entries.map((e) => h('div', { class: 'card' }, h('div', { class: 'ldg-entry' }, e.entry.replace(/^https?:\/\//, '')),
      e.destinations.map((x) => h('div', { class: 'ldg-dest-line' }, h('span', { class: 'ldg-share' }, `${x.share}%`),
        h('a', { href: x.url, target: '_blank', rel: 'noopener noreferrer' }, x.url.replace(/^https?:\/\//, ''))))))); 
  return h('details', { class: 'ldg-section', 'data-testid': 'landing-routing' }, h('summary', null, 'Where traffic goes'), body);
}

export async function landingPagesPage(ctx) {
  const { params: p, signal } = ctx;
  document.title = 'Landing pages · Lonvera';
  const settle = (q) => q.then((data) => ({ data }), (error) => ({ error }));
  const opt = { signal };
  const [summary, test, route] = await Promise.all([
    settle(api('/api/landing-pages/summary', apiWindow(p), opt)),
    settle(api('/api/landing-pages/test', {}, opt)),
    settle(api('/api/landing-pages/routing', {}, opt)),
  ]);
  if (!ctx.alive()) return;
  const d = summary.data;
  if (d) setRangeInfo(p, d.window || null, null, { unclassified: false });
  ctx.mount(h('div', { class: 'page', 'data-level': 'landing-pages' },
    pageHeader({ title: 'Landing pages', badge: 'New customers only' }),
    h('div', { class: 'crumbrow' }, breadcrumbs([{ label: 'Overview', href: href('/', globalParams(p)) }, { label: 'Landing pages' }])),
    d ? [note(`${dayYear(d.range.from)} to ${dayYear(d.range.to)}`, { 'data-testid': 'landing-range' }), headline(d),
      d.warning ? h('div', { class: 'ldg-error', 'data-testid': 'landing-warning' }, d.warning) : null,
      tree(d), d.notes.map((t) => note(t, { 'data-testid': 'landing-nopage' })), note(d.caption, { 'data-testid': 'landing-caption' }), daily(d)] : failed(summary.error),
    test.error ? failed(test.error) : testSection(test.data),
    routing(route.data)));
}
