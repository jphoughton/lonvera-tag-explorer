// Story (/daily): one short explanation of why a day's, week's or month's performance was what it was, the Meta funnel for the same grain, and the detail behind it, closed
// until asked for. Data: /api/daily-story (computed nightly; see docs/DAILY_STORY.md) and /api/funnel. Headline = new-customer return on ad spend (NC ROAS) = actual new-customer revenue /
// (Meta + Google spend); the ad-attributed ROAS in the cut tables is only a way to compare ads, products and structures. Class names and test ids start with `dly-`.
import { h, fmt, isNum, setParams } from '../util.js';
import { api } from '../api.js';
import { showControls } from '../controls.js';
import { pageHeader } from '../ui/pagehead.js';
import { funnelSection } from './funnel.js';

const dash = '–';
const money = (v) => (isNum(v) ? (Math.abs(v) < 100 ? fmt.money2(v) : fmt.money(v)) : dash);
const num2 = (v) => (isNum(v) ? v.toFixed(2) : dash);
const num3 = (v) => (isNum(v) ? v.toFixed(3) : dash);
const sgn = (v, d = 2) => (isNum(v) ? (v > 0 ? '+' : '') + v.toFixed(d) : dash);
const pctSigned = (v) => (isNum(v) ? (v > 0 ? '+' : '') + (v * 100).toFixed(0) + '%' : dash);
const fmtUnit = (unit, v) => (!isNum(v) ? dash : unit === 'usd' ? money(v) : unit === 'pct' ? (v * 100).toFixed(1) + '%' : unit === 'x' ? num2(v) : fmt.int(v));
const pc1 = (v) => (isNum(v) ? (v * 100).toFixed(1) + '%' : dash);
const pc2 = (v) => (isNum(v) ? (v * 100).toFixed(2) + '%' : dash);
const weekday = (s) => ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][new Date(s + 'T12:00:00Z').getUTCDay()];
const dayLabel = (s) => `${weekday(s)} ${fmt.day(s)}, ${String(s).slice(0, 4)}`;

const table = (testid, head, body, cls = '') => h('div', { class: 'tablebox' }, h('div', { class: 'tablewrap dly-wrap' }, h('table', { class: 'dt dly-table ' + cls, 'data-testid': testid }, h('thead', null, head), h('tbody', null, body))));
const th = (t, cls = 'num', title = null) => h('th', { class: cls, title }, t);
const td = (t, cls = 'num', extra = {}) => h('td', { class: cls, ...extra }, t);
const section = (title, ...kids) => h('section', { class: 'dly-section' }, h('h2', { class: 'dly-h2' }, title), ...kids);
const group = (title, ...kids) => h('details', { class: 'dly-group' }, h('summary', null, title), ...kids);
const MODEL_NAMES = { 'claude-fable-5-2': 'Claude Fable 5.2', 'claude-sonnet-5-5': 'Claude Sonnet 5.5' };
const note = (t, testid) => h('p', { class: 'note-line dly-note', 'data-testid': testid || null }, t);

// ---------- outside the account: the calendar, and the published reports the writer was given, each with its link
function outsideContext(c) {
  if (!c) return null;
  const names = (es) => es.map((e) => `${e.name} (${fmt.day(e.date)})`).join(', ');
  const reports = c.outside_reports || [];
  const lines = [c.calendar && c.calendar.length ? h('p', { class: 'dly-small' }, h('strong', 'Calendar: '), names(c.calendar)) : null,
    c.calendar_in_comparison_days && c.calendar_in_comparison_days.length ? h('p', { class: 'dly-small' }, h('strong', 'In the days compared against: '), names(c.calendar_in_comparison_days)) : null,
    reports.length ? h('div', { class: 'dly-small' }, h('strong', 'Outside reports (web search, not checked against our data):'), h('ul', { class: 'dly-list' }, reports.map((r) => h('li', null, r.summary + ' ',
      h('a', { href: r.url, target: '_blank', rel: 'noopener noreferrer' }, `${r.source}, ${fmt.day(r.published)}`))))) : null].filter(Boolean);
  return lines.length ? h('div', { class: 'dly-context', 'data-testid': 'dly-context' }, lines) : null;
}

// ---------- story card
function storyCard(d) {
  const s = d.story;
  if (!s) return h('div', { class: 'dly-card' }, h('p', null, 'No story was written for this period.'));
  const lines = s.story.split('\n').filter(Boolean);
  const tldr = lines[0] || '';
  const cant = lines.find((l) => l.startsWith('Cannot see:'));
  const rest = lines.slice(1).filter((l) => l !== cant);
  const conf = Object.entries(s.confidence || {}).map(([k, v]) => h('li', null, h('strong', null, k.replace(/_/g, ' ') + ': '), String(v)));
  return h('div', { class: 'dly-card', 'data-testid': 'dly-story' },
    h('p', { class: 'dly-tldr', 'data-testid': 'dly-tldr' }, tldr),
    rest.length ? h('ul', { class: 'dly-lines' }, rest.map((l) => h('li', null, l))) : null,
    cant ? h('p', { class: 'dly-cant' }, cant) : null,
    outsideContext(d.facts && d.facts.context),
    h('div', { class: 'dly-meta' },
      h('span', { class: 'dly-small', 'data-testid': 'dly-source' }, s.source === 'llm' ? `Written by ${MODEL_NAMES[s.model] || s.model} from the facts` : 'Template from the facts'),
      d.coverage && d.coverage !== 'full' ? h('span', { class: 'badge muted-badge', 'data-testid': 'dly-coverage' }, d.coverage === 'not_ready' ? 'Data not ready' : 'Some sources missing') : null,
      conf.length ? h('details', { class: 'dly-details' }, h('summary', null, 'How sure'), h('ul', null, conf)) : null));
}

// ---------- headline numbers and the bar chart of what moved
// [metric key, label, better: 1 higher, -1 lower, 0 neither]
const TILES = [['nc_roas', 'Total NC ROAS', 1], ['spend_total', 'Ad spend', 0], ['nc', 'New customers', 1], ['cpnc', 'Cost per new customer', -1], ['aov', 'Average order value', 1], ['cpm', 'CPM', -1]];
function tiles(f, view) {
  const out = TILES.filter(([k]) => f.metrics[k] && isNum(f.metrics[k].value)).map(([k, label, better]) => {
    const m = f.metrics[k];
    const base = view === 'day' ? m.baseline_median : m.baseline;
    const change = isNum(base) && base ? m.value / base - 1 : null;
    const tone = !better || change === null || Math.abs(change) < 0.005 ? '' : change * better > 0 ? 'dly-up' : 'dly-down';
    const perDay = view !== 'day' && (k === 'spend_total' || k === 'nc') ? ' per day' : '';
    const text = (v) => (k === 'nc_roas' ? num2(v) : k === 'nc' ? fmt.int(v) : money(v));
    return h('div', { class: 'dly-tile', 'data-tile': k }, h('div', { class: 'dly-tlabel' }, label + perDay), h('div', { class: 'dly-tvalue' }, text(m.value)),
      h('div', { class: 'dly-tchange' }, change === null ? 'no comparison' : [h('span', { class: tone }, pctSigned(change)), ` vs ${text(base)}`]));
  });
  return h('div', { class: 'dly-tiles', 'data-testid': 'dly-tiles' }, out);
}

const TERM = { aov: 'Average order value', spend_mix: 'Meta share of ad spend', cpm: 'CPM', ctr: 'Click-through rate', c2lpv: 'Click to page view', lpv2atc: 'Page view to add to cart',
  atc2ic: 'Add to cart to checkout', ic2nc: 'Checkout to new customer', atc2nc: 'Add to cart to new customer' };
function movedChart(d, fromName, thisName) {
  if (!d) return note('Not available: the target month or a funnel step is missing.', 'dly-decomp-none');
  const pts = d.terms.map((t) => ({ ...t, points: t.pct_points * d.base })).sort((a, b) => Math.abs(b.points) - Math.abs(a.points));
  const max = Math.max(...pts.map((t) => Math.abs(t.points)), 0.001);
  const val = (t, v) => (t.name === 'aov' || t.name === 'cpm' ? money(v) : pc1(v));
  const signed = (v) => (Math.abs(v) < 0.005 ? '0.00' : (v > 0 ? '+' : '−') + Math.abs(v).toFixed(2));
  return h('div', null,
    h('div', { class: 'dly-bars', 'data-testid': 'dly-decomp' }, pts.map((t) => h('div', { class: 'dly-bar', 'data-term': t.name },
      h('span', { class: 'dly-blabel' }, TERM[t.name] || t.label), h('span', { class: 'dly-bmove' }, `${val(t, t.base)} to ${val(t, t.day)}`),
      h('span', { class: 'dly-track', 'aria-hidden': 'true' }, h('span', { class: 'dly-fill ' + (t.points >= 0 ? 'dly-pos' : 'dly-neg'), style: `width: ${(Math.abs(t.points) / max * 50).toFixed(1)}%` })),
      h('span', { class: 'dly-bvalue ' + (Math.abs(t.points) < 0.005 ? '' : t.points > 0 ? 'dly-up' : 'dly-down') }, signed(t.points))))),
    note(`Total NC ROAS: ${fromName} ${num2(d.base)}, ${thisName} ${num2(d.day)} (${signed(d.day - d.base)}). Green is where ${thisName} beats ${fromName}, red where it falls short. This is exact arithmetic: which step the gap is in, not why.`, 'dly-decomp-note'));
}

// ---------- all numbers
const MAIN = ['nc_roas', 'aov', 'cpnc', 'spend_total', 'spend_meta', 'spend_google', 'nc', 'nc_rev', 'cpm', 'ctr', 'cplc', 'conv', 'c2lpv', 'lpv2atc', 'atc2ic', 'atc2nc', 'meta_roas', 'ad_roas', 'capped_share', 'troas_scaling_share', 'd7_scaling_share', 'testing_share', 'families_live', 'families_launched', 'new_adsets', 'new_ad_share', 'new_visitors'];
function metricsTable(f, view) {
  const M = f.metrics || {};
  const day = view === 'day';
  const head = h('tr', null, th('Metric', 'dly-first'), th(day ? 'This day' : `This ${view}`), th(day ? 'Same weekday, previous 4 weeks' : 'Comparison'), th('Change'), day ? th('Previous 7 days') : null);
  const keys = day ? MAIN : Object.keys(M);
  const rows = keys.filter((k) => M[k] && isNum(M[k].value)).map((k) => {
    const m = M[k];
    const base = day ? m.baseline_median : m.baseline;
    const pct = day ? m.pct_vs_baseline : m.pct_vs_baseline;
    return h('tr', { 'data-metric': k, class: k === 'nc_roas' ? 'dly-headline' : null },
      h('th', { class: 'dly-first', scope: 'row' }, m.label), td(fmtUnit(m.unit, m.value), 'num', { 'data-testid': `dly-m-${k}` }),
      td(fmtUnit(m.unit, base)), td(m.unit === 'pct' && isNum(m.value) && isNum(base) ? fmt.pp((m.value - base) * 100) : pctSigned(pct), 'num' + (m.flag ? ` dly-flag-${m.flag}` : '')),
      day ? td(fmtUnit(m.unit, m.trailing_7d)) : null);
  });
  return h('div', null, table('dly-metrics', head, rows), day ? note('A bold change is outside the normal day-to-day noise of that metric.') : null);
}

// ---------- segment cuts
function cutTable(t, open, baseName) {
  const head = h('tr', null, th(t.label, 'dly-first'), th('Spend'), th('Spend share'), th(`${baseName} share`), th('Attributed ROAS'), th(`${baseName} ROAS`), th('CPM'), th('CTR'), th('Conv rate'), th('AOV'), th('Effect on ROAS'));
  const rows = t.rows.map((r) => {
    const m = r.day;
    const eff = r.effect ? r.effect.total : null;
    return h('tr', { 'data-key': r.key }, h('th', { class: 'dly-first dly-key', scope: 'row', title: r.key }, r.key), td(m ? money(m.spend) : dash), td(pc1(r.share)), td(pc1(r.base_share)),
      td(m ? num2(m.attr_roas) : dash), td(num2(r.base.attr_roas)), td(m ? money(m.cpm) : dash), td(m ? pc2(m.ctr) : dash), td(m ? pc2(m.conv) : dash), td(m ? money(m.aov) : dash),
      td(sgn(eff, 3), 'num' + (isNum(eff) && Math.abs(eff) >= 0.005 ? (eff > 0 ? ' dly-up' : ' dly-down') : '')));
  });
  if (t.other_rows) rows.push(h('tr', { class: 'dly-sumrow' }, h('th', { class: 'dly-first' }, `${t.other_rows} smaller segments`), td(''), td(pc1(t.other_share)), ...Array(8).fill(td(''))));
  const mr = t.mix_rate;
  const cap = mr ? `Ad-attributed ROAS ${num2(mr.day)} vs ${num2(mr.base)} (${sgn(mr.change)}): spend moving between segments ${sgn(mr.mix, 3)}, change in return inside them ${sgn(mr.rate, 3)}.` : 'No split for this period.';
  return h('details', { class: 'dly-details dly-cut', open: open ? '' : null, 'data-testid': 'dly-cut-' + t.cut }, h('summary', null, t.label, h('span', { class: 'dly-small' }, ` (${t.n_segments} segments)`)), note(cap), table('dly-cuttable-' + t.cut, head, rows));
}

function movers(f) {
  const out = [];
  const fam = (f.movers || {}).families;
  if (fam && fam.rows.length) {
    const head = h('tr', null, th('Ad (family)', 'dly-first'), th('Cluster', 'dly-first'), th('Format', 'dly-first'), th('Age, days'), th('Spend'), th('Share vs same-weekday share'), th('Attributed ROAS vs baseline'), th('Effect on ROAS'), th('Hook', 'dly-first'));
    const rows = fam.rows.map((r) => h('tr', null, h('th', { class: 'dly-first dly-key', scope: 'row', title: r.name }, r.name), td(r.cluster, 'dly-first'), td(r.format, 'dly-first'), td(isNum(r.age_days) ? fmt.int(r.age_days) : dash), td(money(r.spend)),
      td(`${pc1(r.share)} vs ${pc1(r.base_share)}`), td(`${num2(r.attr_roas)} vs ${num2(r.base_attr_roas)}`), td(sgn(r.total, 3), 'num', { 'data-testid': 'dly-mover-effect' }), h('td', { class: 'dly-first dly-hook', title: r.hook || '' }, r.hook || dash)));
    out.push(h('div', null, table('dly-movers', head, rows), note(`Ad-attributed ROAS moved ${sgn(fam.change)} (${num2(fam.day)} vs ${num2(fam.base)}); each ad's effect is mix plus rate, summing to that move.`)));
  }
  return out;
}

function ledger(f, when = 'in the 7 days up to this day') {
  const c = f.changes || [];
  if (!c.length) return note(`No changes detected ${when}.`, 'dly-ledger-none');
  const head = h('tr', null, th('First day', 'dly-first'), th('Change', 'dly-first'), th('Size', 'dly-first'), th('Detail', 'dly-first'), th('Share of the day\'s Meta spend touched'), th('Source', 'dly-first'));
  const rows = c.slice().reverse().map((x) => h('tr', { 'data-type': x.type }, td(fmt.day(x.first_day), 'dly-first'), td(x.label, 'dly-first'), td(x.bucket, 'dly-first'), h('td', { class: 'dly-first dly-wrapcell' }, x.detail || dash), td(isNum(x.share_of_D_meta_spend) ? pc1(x.share_of_D_meta_spend) : dash), td(x.source, 'dly-first')));
  return h('div', null, table('dly-ledger', head, rows), note(`Changes are listed, not blamed: each is a change that showed in the data ${when}. "Consistent with" is the strongest claim; the test that would settle one is a like-for-like control (same weekday, same structure, change held out).`));
}

function anomalies(f) {
  const a = f.anomalies || [];
  if (!a.length) return note('No metric is outside its normal noise range (|z| under 2).', 'dly-anom-none');
  return table('dly-anomalies', h('tr', null, th('Metric', 'dly-first'), th('Day'), th('Same-weekday median'), th('z-score')),
    a.map((x) => { const u = (f.metrics[x.key] || {}).unit; return h('tr', null, h('th', { class: 'dly-first', scope: 'row' }, x.label), td(fmtUnit(u, x.value)), td(fmtUnit(u, x.baseline_median)), td(sgn(x.z, 1), 'num dly-flag-' + x.flag)); }));
}

// ---------- sources
function klaviyo(f) {
  const k = (f.sections || {}).klaviyo;
  if (!k || !k.available) return note((k && k.note) || 'No Klaviyo data in the database for this day.');
  const head = h('tr', null, th('Kind', 'dly-first'), th('Channel', 'dly-first'), th('Sends'), th('Median sends, same weekday'), th('Delivered'), th('Opens'), th('Clicks'), th('Unsubscribes'), th('Klaviyo-attributed orders'), th('Klaviyo-attributed revenue'));
  const rows = k.cells.map((c) => h('tr', null, td(c.source, 'dly-first'), td(c.channel, 'dly-first'), td(fmt.int(c.day.sends)), td(fmt.int(c.base.sends)), td(fmt.int(c.day.delivered)), td(fmt.int(c.day.opens)), td(fmt.int(c.day.clicks)), td(fmt.int(c.day.unsubs)), td(fmt.int(c.day.orders)), td(money(c.day.revenue))));
  rows.push(h('tr', { class: 'dly-sumrow' }, td('All', 'dly-first'), td('', 'dly-first'), td(fmt.int(k.total.sends)), td(fmt.int(k.total_base.sends)), td(fmt.int(k.total.delivered)), td(fmt.int(k.total.opens)), td(fmt.int(k.total.clicks)), td(fmt.int(k.total.unsubs)), td(fmt.int(k.total.orders)), td(money(k.total.revenue))));
  const big = (k.biggest_sends || []).slice(0, 4).map((s) => `${s.name || '(unnamed)'} (${s.source} ${s.channel}, ${fmt.int(s.sends)} sends)`).join('; ');
  return h('div', null, table('dly-klaviyo', head, rows), note(`Basis: ${k.basis}. Loaded through ${fmt.day(k.loaded_through)}. ${big ? 'Biggest sends: ' + big + '.' : ''}`));
}
function google(f) {
  const g = (f.sections || {}).google;
  if (!g || !g.available) return note((g && g.note) || 'No Google data for this day.');
  const head = h('tr', null, th('Campaign type', 'dly-first'), th('Spend'), th('Median spend, same weekday'), th('Clicks'), th('Cost per click'), th('Google-reported purchases'), th('Google-reported revenue'), th('Upstack new customers'), th('Upstack new-customer revenue'), th('Upstack NC ROAS'));
  const rows = g.by_type.map((t) => h('tr', null, td(t.type, 'dly-first'), td(money(t.spend)), td(money(t.base_spend)), td(fmt.int(t.clicks)), td(money(t.cpc)), td(num2(t.google_purchases)), td(money(t.google_revenue)), td(fmt.int(t.nc)), td(money(t.nc_rev)), td(num2(t.nc_roas))));
  rows.push(h('tr', { class: 'dly-sumrow' }, td('All Google', 'dly-first'), td(money(g.spend)), td(money(g.base_spend)), td(fmt.int(g.clicks)), td(money(g.cpc)), td(num2(g.google_purchases)), td(money(g.google_revenue)), td(fmt.int(g.upstack_nc)), td(money(g.upstack_nc_rev)), td(num2(g.upstack_nc_roas))));
  return h('div', null, table('dly-google', head, rows), note(g.basis));
}
function amazon(f) {
  const a = (f.sections || {}).amazon;
  if (!a || !a.available) return note((a && a.note) || 'Amazon data is not in the database for this day.', 'dly-amazon-none');
  const head = h('tr', null, th('Amazon', 'dly-first'), th('Day'), th('Same-weekday median'));
  const row = (l, v, b) => h('tr', null, h('th', { class: 'dly-first', scope: 'row' }, l), td(v), td(b));
  return h('div', null, table('dly-amazon', head, [row('Revenue', money(a.revenue), money(a.base_revenue)), row('Ad spend', money(a.ad_spend), money(a.base_ad_spend)), row('Units', fmt.int(a.units), dash), row('New-customer revenue', money(a.nc_revenue), dash),
    row('Ad-attributed sales', money(a.attributed_sales), dash), row('ACOS (ad spend / ad-attributed sales)', pc1(a.acos), dash), row('TACoS (ad spend / total revenue)', pc1(a.tacos), dash)]),
    note(`Loaded through ${fmt.day(a.loaded_through)}${a.lag_days ? ` (${a.lag_days} days behind this day)` : ''}. ${a.basis}. ${a.note}`));
}
function placement(f) {
  const p = (f.sections || {}).placement;
  if (!p || !p.available) return note((p && p.note) || 'No placement breakdown for this day.');
  const head = h('tr', null, th('Placement', 'dly-first'), th('Spend share'), th('Same-weekday share'), th('CPM'), th('Baseline CPM'), th('CTR'), th('Baseline CTR'), th('Cost per link click'), th('Baseline cost per link click'), th('Meta-reported ROAS'));
  return h('div', null, table('dly-placement', head, p.rows.map((r) => h('tr', null, td(r.placement, 'dly-first'), td(pc1(r.share)), td(pc1(r.base_share)), td(money(r.cpm)), td(money(r.base_cpm)), td(pc2(r.ctr)), td(pc2(r.base_ctr)), td(money(r.cplc)), td(money(r.base_cplc)), td(num2(r.meta_roas))))), note(p.basis));
}
function ordersMix(f) {
  const M = f.metrics || {};
  const keys = [['pack_1', 'New-customer orders with 1 bottle'], ['pack_2', '2 bottles'], ['pack_3', '3 bottles'], ['pack_4p', '4 or more bottles'], ['discount_share', 'Using a discount code'], ['refund_share', 'Refunded share of new-customer revenue']];
  const rows = keys.filter(([k]) => M[k] && isNum(M[k].value)).map(([k, l]) => h('tr', null, h('th', { class: 'dly-first', scope: 'row' }, l), td(pc1(M[k].value)), td(pc1(M[k].baseline_median)), td(pc1(M[k].trailing_7d))));
  if (!rows.length) return note('Order mix (pack size, discount codes) starts 2026-07-16 and is not available for this day.');
  return h('div', null, table('dly-orders', h('tr', null, th('Shopify new-customer orders', 'dly-first'), th('Day'), th('Same-weekday median'), th('Previous 7 days')), rows), note('Rebills, Trybe gift orders, cancelled and test orders are excluded.'));
}

// ---------- scoreboard
function scoreboard(d) {
  const s = d.scoreboard || [];
  if (!s.length) return note('The scoreboard fills as days accumulate: a pattern appears once it has at least 6 days.', 'dly-score-none');
  const NAMES = { nc_roas: 'NC ROAS', cpm: 'CPM', ctr: 'CTR', conv: 'Conversion rate', aov: 'AOV' };
  const head = h('tr', null, th('Change type', 'dly-first'), th('Outcome (next 1 to 3 days vs same weekday)', 'dly-first'), th('Days (n)'), th('Rose more than 5%'), th('Fell more than 5%'), th('Rise rate'), th('Rise rate on all days'), th('Fall rate'), th('Fall rate on all days'), th('Median change'));
  return h('div', null, table('dly-scoreboard', head, s.map((r) => h('tr', null, h('th', { class: 'dly-first', scope: 'row' }, r.change_type.replace(/_/g, ' ')), td(NAMES[r.metric] || r.metric, 'dly-first'), td(fmt.int(r.n)), td(fmt.int(r.rises)), td(fmt.int(r.falls)), td(pc1(r.rise_rate)), td(pc1(r.base_rise_rate)), td(pc1(r.fall_rate)), td(pc1(r.base_fall_rate)), td(pctSigned(r.median_delta))))),
    note('Correlation, not cause: changes often land together and the 1 to 3 day outcome windows of neighbouring days overlap. Only patterns with at least 6 days are listed; compare each rate with the rate on all days.', 'dly-score-note'));
}

const CREATIVE_CUTS = ['cluster', 'icp', 'pain_point', 'emotional_trigger', 'line', 'media', 'format', 'vendor', 'age'];
const VIEWS = [['day', 'Daily'], ['week', 'Weekly'], ['month', 'Monthly']];
const MONTH_NAMES = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
const monthName = (s) => `${MONTH_NAMES[+s.slice(5, 7) - 1]} ${s.slice(0, 4)}`;
const periodName = (view, x) => (view === 'month' ? monthName(x.start) : `Week of ${fmt.day(x.start)}, ${x.start.slice(0, 4)}`);
const link = (view, account, key) => {
  const q = new URLSearchParams();
  if (view !== 'day') q.set('view', view);
  if (key) q.set('day', key);
  if (account === 'main') q.set('account', 'main');
  return '/daily' + (q.toString() ? '?' + q : '');
};

// the top chart: this period's total NC ROAS against the funnel's target month (the best finished month unless another is picked)
function topChart(d, view) {
  const vt = d.vs_target;
  const title = vt ? `What moved total NC ROAS, against ${vt.target.label}` : 'What moved total NC ROAS';
  if (vt && view === 'month' && d.start === vt.target.from) return section(title, note(`${vt.target.label} is the target month. Pick another period, or another target in the funnel below, to see the gap.`, 'dly-decomp-target'));
  const against = view === 'day' ? 'the same weekday over the previous 4 weeks' : d.facts.baseline_label;
  return section(title, movedChart(vt && vt.move, vt ? vt.target.label : '', `this ${view}`), note(`The written story and the numbers above compare with ${against}.`, 'dly-decomp-basis'));
}

// the Daily | Weekly | Monthly switch and the period picker with previous / next
function toolbar(d, view, account) {
  const seg = h('span', { class: 'segs', role: 'group', 'aria-label': 'Story by', 'data-testid': 'dly-view' }, VIEWS.map(([k, label]) => h('a', { class: 'seg', href: link(k, account), 'data-view': k, 'aria-pressed': String(k === view) }, label)));
  if (!d || !d.available) return h('div', { class: 'dly-toolbar' }, seg);
  const keys = view === 'day' ? d.days.map((x) => x.day) : d.periods.map((x) => x.start);
  const current = view === 'day' ? d.day : d.start;
  const idx = keys.indexOf(current);
  const to = (key) => link(view, account, key === keys[0] ? null : key);
  let picker;
  if (view === 'day') {
    picker = h('input', { type: 'date', value: d.day, min: d.first_day, max: d.last_day, 'aria-label': 'Day', 'data-testid': 'dly-date' });
    picker.addEventListener('change', () => { if (picker.value) setParams({ day: picker.value === d.last_day ? null : picker.value }); });
  } else {
    picker = h('select', { 'aria-label': view === 'week' ? 'Week' : 'Month', 'data-testid': 'dly-period' }, d.periods.map((x) => h('option', { value: x.start }, periodName(view, x))));
    picker.value = d.start;
    picker.addEventListener('change', () => setParams({ day: picker.value === keys[0] ? null : picker.value }));
  }
  const older = idx >= 0 ? keys[idx + 1] : null;
  const newer = idx > 0 ? keys[idx - 1] : null;
  return h('div', { class: 'dly-toolbar' }, seg, picker,
    older ? h('a', { class: 'seg', href: to(older), 'data-testid': 'dly-prev' }, '‹ Previous') : null,
    newer ? h('a', { class: 'seg', href: to(newer), 'data-testid': 'dly-next' }, 'Next ›') : null);
}

function dayDetails(d) {
  const f = d.facts;
  const cuts = f.cuts || {};
  const cl = f.creative_live;
  return [
    group('All numbers', metricsTable(f, 'day'), h('h2', { class: 'dly-h2' }, 'Outside normal noise'), anomalies(f)),
    group('Product, stage and campaign structure', ...['product', 'stage', 'structure'].filter((k) => cuts[k]).map((k) => cutTable(cuts[k], true, 'Same weekday')), h('h2', { class: 'dly-h2' }, 'Placement'), placement(f)),
    group('Creative', cl ? note(`${fmt.int(cl.families_live)} ad families with spend (${fmt.int(cl.ads_live)} ads; median ${fmt.int(cl.baseline_families_median)} on the same weekday), ${pc1(cl.tagged_spend_share)} of spend on tagged families. ${cl.note}.`, 'dly-live-note') : null,
      h('h2', { class: 'dly-h2' }, 'Top movers'), ...movers(f), ...CREATIVE_CUTS.filter((k) => cuts[k]).map((k) => cutTable(cuts[k], false, 'Same weekday'))),
    group('Changes in the last 7 days', ledger(f)),
    group('Email, Google, Amazon and orders', h('h2', { class: 'dly-h2' }, 'Email and text (Klaviyo)'), klaviyo(f), h('h2', { class: 'dly-h2' }, 'Google'), google(f), h('h2', { class: 'dly-h2' }, 'Amazon'), amazon(f), h('h2', { class: 'dly-h2' }, 'Orders'), ordersMix(f)),
    group('Pattern scoreboard', scoreboard(d)),
  ];
}

function periodDetails(d, view) {
  const f = d.facts;
  const cuts = f.cuts || {};
  return [
    group('All numbers', note(`Compared with ${f.baseline_label}. Spend, new customers and revenue are per day.`), metricsTable(f, view)),
    group('Product, stage and campaign structure', ...['product', 'stage', 'structure'].filter((k) => cuts[k]).map((k) => cutTable(cuts[k], true, 'Comparison'))),
    group('Creative', h('h2', { class: 'dly-h2' }, 'Top movers'), ...movers(f), ...['cluster', 'icp', 'media', 'format', 'vendor'].filter((k) => cuts[k]).map((k) => cutTable(cuts[k], false, 'Comparison'))),
    group(`Changes during the ${view}`, ledger(f, `during the ${view}`)),
  ];
}

export async function dailyPage(ctx) {
  const { params: p, signal } = ctx;
  showControls(false);
  const view = p.view === 'week' || p.view === 'month' ? p.view : 'day';
  const account = p.account === 'main' ? 'main' : 'all';
  document.title = 'Story · Lonvera';
  const story = api('/api/daily-story', { view: view === 'day' ? undefined : view, day: p.day, target: p.target }, { signal });
  // the funnel ends on the selected day or week (the monthly table always shows the year)
  const product = ['vita-bull', 'beef-liver', 'boneflex', 'mixed'].includes(p.product) ? p.product : '';
  const platform = p.platform === 'google' || p.platform === 'both' ? p.platform : 'meta';
  const funnel = story.then((s) => api('/api/funnel', { account, grain: view, target: p.target, product: product || undefined, platform: platform === 'meta' ? undefined : platform, end: !s.available || view === 'month' ? undefined : view === 'day' ? s.day : s.end }, { signal }));
  const [d, fd] = await Promise.all([story, funnel]);
  if (!ctx.alive()) return;
  const header = pageHeader({ title: 'Story', testid: 'dly-head', description: 'Why a day, week or month went the way it did.' });
  const selected = !d.available ? null : view === 'day' ? `d${d.day}` : view === 'week' ? `w${d.start}` : fd.through ? (d.start.slice(0, 4) === fd.through.slice(0, 4) ? `m${d.start.slice(5, 7)}` : `m${d.start.slice(0, 4)}${d.start.slice(5, 7)}`) : null;
  const meta = funnelSection(fd, { account, product, platform, selected, onPlatform: (k) => setParams({ platform: k === 'meta' ? null : k }), onProduct: (k) => setParams({ product: k || null }), onAccount: (a) => setParams({ account: a === 'main' ? 'main' : null }), onTarget: (t) => setParams({ target: t }) });
  if (!d.available) {
    ctx.mount(h('div', { class: 'page dly-page', 'data-testid': 'dly-page' }, header, toolbar(d, view, account), h('p', { class: 'tl-prose', 'data-testid': 'dly-empty' }, d.reason), meta));
    return;
  }
  const f = d.facts;
  const title = view === 'day' ? dayLabel(d.day) : view === 'month' ? monthName(d.start) + (f.closed ? '' : ` (${f.label} so far)`) : `${f.label}, ${d.start.slice(0, 4)}` + (f.closed ? '' : ' (week so far)');
  const kids = [header, toolbar(d, view, account), h('h2', { class: 'dly-day', 'data-testid': 'dly-day' }, title), storyCard(d)];
  const ready = f.readiness.ready;
  if (ready) {
    kids.push(tiles(f, view), topChart(d, view));
  } else if (view === 'day') {
    kids.push(h('p', { class: 'tl-prose', 'data-testid': 'dly-notready' }, `Data not ready for this day: ${f.readiness.missing_core.join(', ')}.`));
  }
  kids.push(meta);
  const cs = (d.story && d.story.cannot_see) || f.cannot_see || [];
  const details = ready ? (view === 'day' ? dayDetails(d) : periodDetails(d, view)) : view === 'day' ? [group('Pattern scoreboard', scoreboard(d))] : [];
  if (cs.length) details.push(group('What the database cannot show', h('ul', { class: 'dly-list', 'data-testid': 'dly-cannot' }, cs.map((x) => h('li', null, x)))));
  kids.push(section('Details', ...details));
  ctx.mount(h('div', { class: 'page dly-page', 'data-testid': 'dly-page' }, kids));
}
