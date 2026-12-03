// Live (/live): today so far in Pacific time. Everything comes from /api/live, which answers from a shared server cache; this page asks again every 45 seconds
// while it is open and visible. Every tile says when its numbers were pulled; a value that has aged past its refresh is marked, never shown as current.
// Class names and test ids start with `lvw-`.
import { h, fmt, isNum } from '../util.js';
import { api, AuthError } from '../api.js';
import { showControls } from '../controls.js';
import { pageHeader } from '../ui/pagehead.js';

const POLL_MS = 45000;
const SVG = 'http://www.w3.org/2000/svg';

const clock = (iso) => (iso ? new Date(iso).toLocaleTimeString('en-US', { timeZone: 'America/Los_Angeles', hour: 'numeric', minute: '2-digit' }) : '–');
const ago = (iso, now) => {
  const m = Math.max(0, Math.round((new Date(now) - new Date(iso)) / 60000));
  return m < 1 ? 'under a minute ago' : m === 1 ? '1 minute ago' : m < 120 ? `${m} minutes ago` : `${Math.round(m / 60)} hours ago`;
};

function asOf(sec, now, note) {
  if (!sec) return h('div', { class: 'lvw-asof' }, 'Not pulled yet');
  return h('div', { class: 'lvw-asof' + (sec.old ? ' lvw-old' : '') }, `${sec.old ? 'Not current. ' : ''}As of ${clock(sec.as_of)} Pacific, ${ago(sec.as_of, now)}`, note ? `. ${note}` : '');
}

function change(a, b) {
  if (!isNum(a) || !isNum(b) || b === 0) return h('span', { class: 'lvw-chg muted' }, 'no comparison');
  const v = (a - b) / b;
  return h('span', { class: 'lvw-chg ' + (v > 0.0005 ? 'lvw-up' : v < -0.0005 ? 'lvw-down' : '') }, `${fmt.pctChange(v)} vs yesterday at this time`);
}

// Meta spend arrives late, so today is compared with yesterday only up to an hour that is complete on both days (two hours before the pull).
function spendChange(series) {
  if (!series) return null;
  const local = new Date(series.as_of).toLocaleString('en-US', { timeZone: 'America/Los_Angeles', hour: 'numeric', hourCycle: 'h23' });
  const end = Number(local) - 1;                                  // hours 0 .. end-1
  if (!(end > 0)) return null;
  const days = [...new Set(series.hours.map((x) => x.at.slice(0, 10)))].sort();
  if (days.length < 2) return null;
  const sum = (day) => series.hours.filter((x) => x.at.startsWith(day) && Number(x.at.slice(11, 13)) < end).reduce((a, x) => a + x['meta.spend'], 0);
  const a = sum(days[days.length - 1]), b = sum(days[days.length - 2]);
  if (!b) return null;
  const v = (a - b) / b;
  return h('span', { class: 'lvw-chg ' + (v > 0.0005 ? 'lvw-up' : v < -0.0005 ? 'lvw-down' : '') },
    `${fmt.pctChange(v)} vs yesterday, both up to ${end % 12 || 12} ${end < 12 ? 'AM' : 'PM'}`);
}

function spark(values, label) {
  if (!values || values.length < 2) return null;
  const max = Math.max(...values, 1);
  const pts = values.map((v, i) => `${(i / (values.length - 1) * 100).toFixed(1)},${(28 - v / max * 26).toFixed(1)}`).join(' ');
  const svg = document.createElementNS(SVG, 'svg');
  for (const [k, v] of [['viewBox', '0 0 100 30'], ['preserveAspectRatio', 'none'], ['class', 'lvw-spark'], ['role', 'img'], ['aria-label', label]]) svg.setAttribute(k, v);
  const line = document.createElementNS(SVG, 'polyline');
  line.setAttribute('points', pts);
  svg.append(line);
  return svg;
}

const tile = (id, title, value, ...rest) => h('section', { class: 'lvw-tile', 'data-testid': 'lvw-' + id }, h('h2', null, title), h('div', { class: 'lvw-big', 'data-testid': `lvw-${id}-value` }, value), ...rest);
const card = (id, title, ...rest) => h('section', { class: 'lvw-tile lvw-card', 'data-testid': 'lvw-' + id }, h('h2', null, title), ...rest);
const table = (head, rows) => h('div', { class: 'tablewrap' }, h('table', { class: 'dt lvw-table' },
  h('thead', null, h('tr', null, head.map((t, i) => h('th', { class: i ? 'num' : '' }, t)))),
  h('tbody', null, rows.map((r) => h('tr', null, r.map((c, i) => h('td', { class: i ? 'num' : '' }, c)))))));

function body(d) {
  const s = d.sections, now = d.now, T = s.totals, N = s.now;
  const t = T && T.today, y = T && T.yesterday;
  const hours = ((s.series && s.series.hours) || []).filter((x) => x.at.startsWith(d.day));
  const line = (key, label) => spark(hours.map((x) => x[key]), label + ' by hour today');
  const v = (obj, key, f = fmt.int) => (obj ? f(obj[key]) : '–');
  const out = [];

  if (!d.configured) out.push(h('div', { class: 'errorbox', role: 'status', 'data-testid': 'lvw-unconfigured' }, h('strong', null, 'Upstack is not set up on this server. '),
    'Visitor, order and spend tiles stay empty until UPSTACK_API_KEY and UPSTACK_PIXEL_ID are added to the web service.'));
  if (d.upstack_error) out.push(h('div', { class: 'errorbox', role: 'status', 'data-testid': 'lvw-error' }, h('strong', null, 'The last refresh failed. '), `${d.upstack_error}. Older values are shown with their own times.`));

  out.push(h('div', { class: 'lvw-grid' },
    tile('visitors-now', 'Visitors right now', N ? fmt.int(N.values['tracked.visitors']) : '–', h('div', { class: 'muted small' }, 'Seen in the last 10 minutes'), asOf(N, now)),
    tile('sales', 'Total sales today', v(t, 'orders.total_revenue', fmt.money), T ? change(t['orders.total_revenue'], y['orders.total_revenue']) : null, line('orders.total_revenue', 'Sales'),
      h('div', { class: 'muted small' }, T ? `Before refunds. Refunds recorded today: ${fmt.money(t['orders.refund_amount'])}` : 'Before refunds'), asOf(T, now)),
    tile('orders', 'Orders today', v(t, 'orders.count'), T ? change(t['orders.count'], y['orders.count']) : null, line('orders.count', 'Orders'), h('div', { class: 'muted small' }, 'Includes subscription renewals'), asOf(T, now)),
    tile('sessions', 'Sessions today', v(t, 'tracked.sessions'), T ? change(t['tracked.sessions'], y['tracked.sessions']) : null, line('tracked.sessions', 'Sessions'),
      h('div', { class: 'muted small' }, T ? `${fmt.int(t['tracked.visitors'])} visitors today` : ''), asOf(T, now))));

  const spend = t ? t['meta.spend'] + t['google.spend'] : null;
  const roas = (o) => (o && o['meta.spend'] + o['google.spend'] > 0 ? o['orders.new_customer_total_revenue'] / (o['meta.spend'] + o['google.spend']) : null);
  const snap = !T && d.hourly_snapshot;
  out.push(h('div', { class: 'lvw-grid' },
    tile('meta-spend', 'Meta spend today', t ? fmt.money(t['meta.spend']) : snap ? fmt.money(snap.meta_spend) : '–', spendChange(s.series), line('meta.spend', 'Meta spend'),
      snap ? h('div', { class: 'lvw-asof lvw-old' }, `From the hourly job. As of ${clock(snap.as_of)} Pacific`) : asOf(T, now, 'Spend arrives about an hour late')),
    tile('roas', 'New customer return on ad spend (ROAS)', t && isNum(roas(t)) ? fmt.roas(roas(t)) + 'x' : '–', t && isNum(roas(y)) ? h('span', { class: 'lvw-chg muted' }, `Yesterday at this time: ${fmt.roas(roas(y))}x, with all its spend in`) : null,
      h('div', { class: 'muted small' }, t ? `New customer revenue ${fmt.money(t['orders.new_customer_total_revenue'])} / Meta and Google spend ${fmt.money(spend)}` : ''), asOf(T, now, 'Reads high while spend is still arriving')),
    tile('new-customers', 'New customers today', v(t, 'orders.new_customers'), T ? change(t['orders.new_customers'], y['orders.new_customers']) : null,
      h('div', { class: 'muted small' }, t ? `${fmt.int(t['orders.returning_customers'])} returning customers` : ''), asOf(T, now))));

  const funnelRows = [['Added to cart', 'tracked.add_to_carts'], ['Started checkout', 'tracked.initiate_checkouts'], ['Purchased', 'tracked.purchases']]
    .map(([label, key]) => [label, N ? fmt.int(N.values[key]) : '–', v(t, key), v(y, key)]);
  const mix = t ? [['New', t['orders.new_customers'], t['orders.new_customer_total_revenue']], ['Returning', t['orders.returning_customers'], t['orders.returning_customer_total_revenue']]] : [];
  const TYPES = { one_time_order: 'One time', subscription_first_order: 'First subscription order', subscription_recurring_order: 'Subscription renewal' };

  const cc = s.checkout_cc, web = s.checkout_web;
  const checkoutRows = [['CheckoutChamp', cc], ['Shopify online store', web]].map(([label, x]) => [label,
    x ? fmt.int(x.today['orders.count']) : '–', x ? fmt.money(x.today['orders.total_revenue']) : '–', x ? fmt.int(x.today['orders.new_customers']) : '–', x ? fmt.int(x.yesterday['orders.count']) : '–']);
  if (t && cc && web) checkoutRows.push(['Everything else (subscription apps, Shop)', fmt.int(Math.max(0, t['orders.count'] - cc.today['orders.count'] - web.today['orders.count'])), '–', '–', '–']);

  const P = d.products;
  const productCard = P.available
    ? card('products', 'Sales by product', h('div', { class: 'lvw-asof lvw-old' }, `Not live. Shopify orders are loaded once a day: newest order ${fmt.day(P.days[0].day)} ${clock(P.newest_order)} Pacific, loaded ${ago(P.loaded_at, now)}`),
      P.days.map((day) => h('div', null, h('h3', null, `${fmt.day(day.day)}${day.complete ? '' : ' (part of the day)'}`),
        table(['Product', 'Orders', 'Units', 'Sales'], day.rows.map((r) => [r.product, isNum(r.orders) ? fmt.int(r.orders) : '–', fmt.int(r.units), fmt.money(r.sales)])))),
      h('div', { class: 'muted small' }, 'Sales are line totals before tax and shipping.'))
    : card('products', 'Sales by product', h('div', { class: 'muted' }, 'No Shopify orders are loaded.'));

  const V = d.visitors;
  out.push(h('div', { class: 'lvw-cards' },
    card('behaviour', 'Customer behaviour', table(['Step', 'Last 10 minutes', 'Today', 'Yesterday at this time'], funnelRows), h('div', { class: 'muted small' }, 'Counts of events. Purchases include subscription renewals.'), asOf(T, now)),
    card('cities', 'Sessions by location', s.cities ? table(['City', 'Sessions today'], s.cities.top.map((c) => [c.city, fmt.int(c.sessions)])) : h('div', { class: 'muted' }, '–'),
      s.cities ? h('div', { class: 'muted small' }, `${fmt.int(s.cities.unknown)} of ${fmt.int(s.cities.total)} have no city`) : null, asOf(s.cities, now)),
    card('mix', 'New and returning customers', T ? table(['Customers', 'Count', 'Sales'], mix.map((r) => [r[0], fmt.int(r[1]), fmt.money(r[2])])) : h('div', { class: 'muted' }, '–'),
      s.order_types ? table(['Order type', 'Orders', 'Sales'], s.order_types.rows.map((r) => [TYPES[r.type] || r.type, fmt.int(r.orders), fmt.money(r.revenue)])) : null, asOf(T, now)),
    card('checkout', 'Orders by checkout', table(['Checkout', 'Orders', 'Sales', 'New customers', 'Yesterday orders'], checkoutRows),
      h('div', { class: 'muted small' }, 'CheckoutChamp orders include its renewals; compare new customers.'), asOf(cc, now)),
    productCard,
    card('split', 'New visitors sent to each checkout today',
      V && V.pages.length ? table(['Page link', 'CheckoutChamp', 'Shopify'], V.pages.map((p) => [p.path, fmt.int(p.checkoutchamp), fmt.int(p.shopify)])) : h('div', { class: 'muted' }, 'No split visitors counted today.'),
      V && V.android ? h('div', { class: 'muted small' }, `Android visitors sent to CheckoutChamp outside the split: ${fmt.int(V.android)}`) : null,
      d.visitors_error ? h('div', { class: 'lvw-asof lvw-old' }, d.visitors_error) : null, asOf(V, now))));

  const calls = Object.entries(d.calls);
  out.push(h('p', { class: 'muted small', 'data-testid': 'lvw-calls' },
    `Upstack is asked at most every ${d.limits.upstack_every_s / 60} minutes, ${d.limits.upstack_max_calls} questions at a time, and only while this page is open. `,
    calls.length ? 'Calls this hour (last hour): ' + calls.map(([k, c]) => `${k === 'upstack' ? 'Upstack' : 'checkout visitor counts'} ${c.this_hour} (${c.last_hour})`).join(', ') + '.' : 'No calls counted yet.'));
  return out;
}

export async function livePage(ctx) {
  const { signal } = ctx;
  showControls(false);
  document.title = 'Live · Lonvera';
  let data = await api('/api/live', null, { signal });
  if (!ctx.alive()) return;
  const stamp = h('span', { class: 'muted small', 'data-testid': 'lvw-checked' });
  const warn = h('div', { class: 'errorbox', role: 'status', hidden: true, 'data-testid': 'lvw-offline' }, 'Could not reach the server. The values below are from the last successful check.');
  const box = h('div', null);
  const draw = () => {
    stamp.textContent = `Today, ${fmt.day(data.day)}, Pacific time. Checked ${clock(data.now)}.`;
    box.replaceChildren(...body(data));
  };
  draw();
  ctx.mount(h('div', { class: 'page lvw-page', 'data-testid': 'lvw-page' }, pageHeader({ title: 'Live', testid: 'lvw-head' }), stamp, warn, box));

  let timer = null, last = Date.now(), busy = false;
  const poll = async () => {
    clearTimeout(timer);
    if (!ctx.alive()) { document.removeEventListener('visibilitychange', wake); return; }
    if (!document.hidden && !busy) {
      busy = true;
      try {
        const next = await api('/api/live', null, { signal });
        if (ctx.alive()) { data = next; warn.hidden = true; last = Date.now(); draw(); }
      } catch (e) {
        if (e instanceof AuthError || e.name === 'AbortError') return;
        warn.hidden = false;
      } finally { busy = false; }
    }
    if (ctx.alive()) timer = setTimeout(poll, POLL_MS);
  };
  function wake() { if (!document.hidden && Date.now() - last > POLL_MS) poll(); }
  document.addEventListener('visibilitychange', wake);
  signal.addEventListener('abort', () => { clearTimeout(timer); document.removeEventListener('visibilitychange', wake); });
  // the first visit usually arrives while the server is still filling its cache: look again soon, once
  timer = setTimeout(poll, Object.keys(data.sections).length || !data.configured ? POLL_MS : 8000);
}
