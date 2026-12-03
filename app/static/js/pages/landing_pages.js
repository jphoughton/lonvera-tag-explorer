// Landing pages: headline number cards, one collapsible table (product -> checkout -> page), a small checkout test card per product, and the ad link routing behind a toggle.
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
const DASH = '–';
const dayYear = (s) => (s ? `${fmt.day(s)}, ${String(s).slice(0, 4)}` : '');
const note = (text, attrs = {}) => h('div', { class: 'note-line', ...attrs }, text);
const failed = (e) => h('div', { class: 'ldg-error' }, `This section could not be loaded: ${e && e.message ? e.message : 'unknown error'}.`);

const HEAD = [['spend', 'Spend', money, 'Meta + Google'], ['new_customers', 'New customers', int], ['cpa', 'CPA', money2, 'Spend divided by new customers'],
  ['cost_per_visitor', 'Cost per visitor', money2, 'Spend divided by landing page visits'],
  ['revenue', 'Revenue', money, 'New customers’ orders'], ['roas', 'ROAS', times, 'Revenue divided by spend']];
const COLS = [['spend', 'Spend', money], ['visitors', 'Visits', int], ['cost_per_visitor', 'Cost per visitor', money2], ['atc', 'Add to cart', int], ['checkout_started', 'Checkout started', int], ['orders', 'Orders', int],
  ['cvr', 'Conversion', rate], ['aov', 'AOV', money2], ['cpa', 'CPA', money2], ['roas', 'ROAS', times]];

const headline = (d) => h('div', { class: 'ldg-head', 'data-testid': 'landing-headline' }, HEAD.map(([k, label, f, title]) => h('div', { class: 'ldg-card ldg-kpi', title: title || null, 'data-k': k },
  h('div', { class: 'ldg-kpi-label' }, label), h('div', { class: 'ldg-big' }, f(d.headline[k]) || DASH))));

// One card: title row, optional table or chart, and a short caption underneath.
const card = (title, body, caption, attrs = {}) => h('section', { class: 'ldg-card', ...attrs },
  title ? h('h2', { class: 'ldg-title' }, title) : null, body, caption ? h('div', { class: 'ldg-caption' }, caption) : null);
const scroller = (table) => h('div', { class: 'ldg-scroll' }, table);

function tree(d) {
  const open = new Set();
  const body = h('tbody');
  const all = [];
  const collect = (r) => { all.push(r); (r.rows || []).forEach(collect); };
  [...d.products, ...d.unassigned, d.total].forEach(collect);
  const cols = COLS.filter(([k]) => all.some((r) => isNum(r[k])));        // a column with nothing in it for this range is left out
  const line = (r, id, depth) => {
    const shown = (r.rows || []).filter((c) => c.level !== 'page');        // page results are in their own card, on one source
    const kids = shown.length;
    const name = kids ? h('button', { type: 'button', class: 'ldg-toggle', 'aria-expanded': String(open.has(id)), onclick: () => { if (open.has(id)) open.delete(id); else open.add(id); draw(); } },
      h('span', { class: 'ldg-chev', 'aria-hidden': 'true' }), h('span', null, r.label)) : h('span', { class: 'ldg-leaf' }, r.label);
    return h('tr', { 'data-level': r.level, class: `ldg-l${depth}` }, h('th', { class: 'labelcol', scope: 'row' }, name),
      cols.map(([k, , f]) => h('td', { class: 'num', 'data-k': k, title: (r.why && r.why[k]) || null }, f(r[k]) || DASH)));
  };
  function draw() {
    const out = [];
    const walk = (r, id, depth) => { out.push(line(r, id, depth)); if (open.has(id)) (r.rows || []).filter((c) => c.level !== 'page').forEach((c, i) => walk(c, `${id}/${i}`, depth + 1)); };
    d.products.forEach((p) => walk(p, p.slug, 0));
    d.unassigned.forEach((r) => out.push(line(r, r.key, 0)));
    out.push(line(d.total, 'total', 0));
    body.replaceChildren(...out);
  }
  draw();
  return scroller(h('table', { class: 'ldg-table', 'data-testid': 'landing-table' },
    h('thead', null, h('tr', null, h('th', { class: 'labelcol', scope: 'col' }, 'Product, checkout'), cols.map(([, label]) => h('th', { class: 'num', scope: 'col' }, label)))), body));
}

const breakdown = (d) => card('Breakdown', tree(d), [h('span', null, `Actual orders. ${d.caption}`)], { 'data-testid': 'landing-breakdown' });

const PAGE_COLS = [['spend', 'Spend', money], ['visitors', 'Visitors', int], ['atc', 'Add to cart', int], ['checkout_started', 'Checkout started', int],
  ['purchases', 'New-customer purchases', int], ['cvr', 'Conversion', rate], ['cpa', 'CPA', money2]];

function pageTable(f) {
  const open = new Set(f.products.map((p) => p.slug));                      // products start open, checkouts closed
  const body = h('tbody');
  const line = (r, id, depth) => {
    const name = r.rows && r.rows.length ? h('button', { type: 'button', class: 'ldg-toggle', 'aria-expanded': String(open.has(id)), onclick: () => { if (open.has(id)) open.delete(id); else open.add(id); draw(); } },
      h('span', { class: 'ldg-chev', 'aria-hidden': 'true' }), h('span', null, r.label)) : h('span', { class: 'ldg-leaf' }, r.label);
    return h('tr', { 'data-level': r.level, class: `ldg-l${depth}` }, h('th', { class: 'labelcol', scope: 'row' }, name),
      PAGE_COLS.map(([k, , show]) => h('td', { class: 'num', 'data-k': k, title: (r.why && r.why[k]) || null }, show(r[k]) || DASH)));
  };
  function draw() {
    const out = [];
    const walk = (r, id, depth) => { out.push(line(r, id, depth)); if (open.has(id)) (r.rows || []).forEach((c, i) => walk(c, `${id}/${i}`, depth + 1)); };
    f.products.forEach((p) => walk(p, p.slug, 0));
    if (f.total) out.push(line(f.total, 'total', 0));
    body.replaceChildren(...out);
  }
  draw();
  return scroller(h('table', { class: 'ldg-table', 'data-testid': 'landing-pages-table' },
    h('thead', null, h('tr', null, h('th', { class: 'labelcol', scope: 'col' }, 'Product, checkout, page'), PAGE_COLS.map(([, t]) => h('th', { class: 'num', scope: 'col' }, t)))), body));
}

function pages(d) {
  const f = d.page_funnel;
  if (!f.products.length) {
    return card('Pages', h('div', { 'data-testid': 'landing-pages-empty' }, DASH), f.message || 'No page counts are loaded for this range yet.', { 'data-testid': 'landing-pages' });
  }
  const cover = f.coverage.map((c) => `${c.checkout} ${int(c.upstack)} of ${int(c.orders)} (${Math.round(c.share * 100)}%)`).join(', ');
  const over = f.overlap && f.overlap.page_rows > f.overlap.people ? ` A buyer who saw two pages counts on both: page rows add to ${int(f.overlap.page_rows)}, all pages together are ${int(f.overlap.people)} people.` : '';
  return card('Pages', pageTable(f), [h('span', { 'data-testid': 'landing-pages-caption' },
    `Upstack, ${fmt.day(f.from)} to ${fmt.day(f.to)}. People; purchases are new customers buying any product within 1 day of the visit.${over}${cover ? ` Share of actual new-customer orders Upstack ties to a page: ${cover}.` : ''} CPA = ad spend placed on the page / purchases. Upstack gives no revenue per page.`)],
  { 'data-testid': 'landing-pages' });
}

const DAILY = [['visitors', 'Visits', int], ['atc', 'Add to cart', int], ['checkout_started', 'Checkout started', int], ['orders', 'New orders', int], ['atc_rate', 'Add-to-cart rate', rate],
  ['start_rate', 'Checkout-start rate', rate], ['cvr', 'Conversion rate', rate], ['revenue', 'New revenue', money], ['spend', 'Spend', money], ['cost_per_visitor', 'Cost per visitor', money2],
  ['cost_per_atc', 'Cost per add to cart', money2], ['cost_per_start', 'Cost per checkout start', money2], ['cpa', 'CPA', money2], ['roas', 'ROAS', times]];
const GROUP_START = new Set(['atc_rate', 'revenue']);                       // a heavier rule above the rates and above the money

const GRAINS = [['day', 'Day', 'daily'], ['week', 'Week', 'weekly'], ['month', 'Month', 'monthly']];
const monthName = (iso) => `${fmt.day(iso).split(' ')[0]} ${iso.slice(0, 4)}`;

function daily(d) {
  let grain = 'day';
  const table = h('table', { class: 'ldg-table ldg-daily', 'data-testid': 'landing-daily' });
  const wrap = scroller(table);
  const newest = () => requestAnimationFrame(() => { wrap.scrollLeft = wrap.scrollWidth; });
  const buttons = GRAINS.map(([g, label]) => h('button', { type: 'button', class: 'seg', 'data-grain': g, onclick: () => { grain = g; draw(); } }, label));
  const caption = h('div', { class: 'ldg-caption' });
  function draw() {
    const [, label, key] = GRAINS.find((x) => x[0] === grain);
    const periods = d[key];
    const rows = DAILY.filter(([k]) => periods.some((x) => isNum(x[k])));
    const title = (x) => (grain === 'month' ? monthName(x.day) : grain === 'week' ? `Week of ${fmt.day(x.day)}` : fmt.day(x.day));
    buttons.forEach((el) => el.setAttribute('aria-pressed', String(el.dataset.grain === grain)));
    table.replaceChildren(h('thead', null, h('tr', null, h('th', { class: 'labelcol', scope: 'col' }, label), periods.map((x) => h('th', { class: 'num', scope: 'col' },
      title(x), x.partial ? h('span', { class: 'ldg-partial' }, `Partial: ${fmt.day(x.from)} to ${fmt.day(x.to)}`) : null)))),
    h('tbody', null, rows.map(([k, name, f]) => h('tr', { 'data-k': k, class: GROUP_START.has(k) ? 'ldg-group' : null }, h('th', { class: 'labelcol', scope: 'row' }, name),
      periods.map((x) => h('td', { class: 'num' }, f(x[k]) || DASH))))));
    caption.textContent = `Orders, revenue, CPA and ROAS are new customers only. Rates are per landing page visit. Checkout started is people on either checkout, new or returning. Add to cart is not tracked on every page.${grain === 'week' ? ' Weeks run Monday to Sunday.' : ''}`;
    newest();
  }
  draw();
  return h('section', { class: 'ldg-card' }, h('div', { class: 'ldg-titlerow' }, h('h2', { class: 'ldg-title' }, 'Over time'),
    h('span', { class: 'segs', role: 'group', 'aria-label': 'Group by', 'data-testid': 'landing-grain' }, buttons)), wrap, caption);
}

const ARMS = [['shopify', 'Shopify'], ['champ', 'Checkout Champ']];
const PROJ = [['visitors', 'Visitors', int], ['orders', 'Orders', int], ['cvr', 'Conversion', rate], ['aov', 'AOV', money2], ['cpa', 'Projected CPA', money2], ['roas', 'Projected ROAS', times]];

const span = (x) => (x.days ? `${fmt.day(x.from)}${x.to === x.from ? '' : ` to ${fmt.day(x.to)}`} (${x.days} ${x.days === 1 ? 'day' : 'days'})` : DASH);

function projection(d) {
  const p = d.checkout_projection;
  const asked = `${fmt.day(p.asked_from)} to ${fmt.day(p.asked_to)}`;
  if (!p.rows.length) {
    return card('If all traffic went to one checkout', h('div', { 'data-testid': 'landing-projection-empty' }, DASH), `No visits are loaded for ${asked}.`, { 'data-testid': 'landing-projection' });
  }
  const table = h('table', { class: 'ldg-table ldg-proj' },
    h('thead', null, h('tr', null, h('th', { class: 'labelcol', scope: 'col' }, 'Product and checkout'), h('th', { class: 'num', scope: 'col' }, 'Dates used'), PROJ.map(([, t]) => h('th', { class: 'num', scope: 'col' }, t)))),
    h('tbody', null, p.rows.map((r) => [
      h('tr', { class: 'ldg-prod' }, h('th', { class: 'labelcol', scope: 'row' }, r.name), h('td', { colspan: String(PROJ.length + 1), class: 'ldg-note' },
        `${money2(r.cost_per_visitor) || DASH} per visitor, ${span(r)}${r.why ? ` · ${r.why}` : ''}`)),
      ARMS.map(([k, label]) => h('tr', { class: 'ldg-l1', 'data-arm': k, 'data-slug': r.slug }, h('th', { class: 'labelcol', scope: 'row' }, label), h('td', { class: 'num', 'data-k': 'dates' }, span(r[k])),
        PROJ.map(([f, , show]) => h('td', { class: 'num', 'data-k': f }, show(r[k][f]) || DASH))))])));
  const short = p.from !== p.asked_from || p.to !== p.asked_to;
  return card('If all traffic went to one checkout', scroller(table),
    `Selected ${asked}${short ? `; visits are loaded for ${fmt.day(p.from)} to ${fmt.day(p.to)} only` : ''}. New customers only. A page’s checkout each day is the one its visitors reached; each row names the days it uses. A dash means under 100 visits or no orders. The two checkouts can cover different days and pages: not a randomized test.`,
    { 'data-testid': 'landing-projection' });
}

const ARM = (v) => (v.checkout === 'CheckoutChamp' ? 'Checkout Champ' : 'Shopify');

function bars(arms) {
  const max = Math.max(...arms.map((v) => (isNum(v.cvr) ? v.cvr : 0)));
  if (arms.length < 2 || !arms.every((v) => isNum(v.cvr)) || !(max > 0)) return null;          // no conversion data, no chart
  return h('div', { class: 'ldg-bars', 'data-testid': 'landing-bars' }, h('div', { class: 'ldg-bars-name' }, 'Conversion rate'), arms.map((v) => h('div', { class: 'ldg-barrow' },
    h('span', null, ARM(v)), h('span', { class: 'ldg-bar' }, h('span', { class: v.checkout === 'CheckoutChamp' ? 'ldg-champ' : 'ldg-shop', style: `width:${((v.cvr / max) * 100).toFixed(1)}%` })),
    h('span', { class: 'ldg-share' }, rate(v.cvr)))));
}

function testCard(p) {
  const arms = p.variants.filter((v) => !v.sub);
  return h('div', { class: 'ldg-card', 'data-testid': `landing-test-${p.slug}` }, h('h3', { class: 'ldg-title' }, p.name),
    h('div', { class: 'ldg-verdict', 'data-testid': `landing-verdict-${p.slug}` }, p.comparison.verdict),
    bars(arms),
    scroller(h('table', { class: 'ldg-table ldg-arms' }, h('thead', null, h('tr', null, h('th', { class: 'labelcol' }, 'Checkout'), ['Visitors', 'Orders', 'Conversion', 'CPA'].map((t) => h('th', { class: 'num' }, t)))),
      h('tbody', null, arms.map((v) => h('tr', null, h('th', { class: 'labelcol', scope: 'row' }, ARM(v)),
        [int(v.visitors), int(v.orders), rate(v.cvr), money2(v.cpa)].map((x) => h('td', { class: 'num' }, x || DASH))))))));
}

function testSection(d) {
  return h('section', { class: 'ldg-section', 'data-testid': 'landing-test' }, h('h2', null, 'Checkout Champ vs Shopify test'),
    d.message ? h('div', { class: 'ldg-caption' }, d.message) : null,
    d.routes_error ? h('div', { class: 'ldg-error' }, d.routes_error) : null,
    d.visitors_error ? h('div', { class: 'ldg-error', 'data-testid': 'landing-visitors-error' }, d.visitors_error) : null,
    h('div', { class: 'ldg-map' }, d.products.map(testCard)),
    d.products.length ? h('div', { class: 'ldg-caption' }, `New customers only, whole days from the test start on ${d.start}.`) : null);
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
      breakdown(d), pages(d), projection(d), daily(d)] : failed(summary.error),
    test.error ? failed(test.error) : testSection(test.data),
    routing(route.data)));
}
