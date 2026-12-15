// Social (/social): the organic posting calendar for the Lonvera Facebook Page and Instagram account. One row per slot (date, time, kind, product, asset, caption, status, result per platform).
// Everything comes from /api/social/*; edits are POSTs that reload the list. Class names and test ids start with `soc-`.
import { h, fmt } from '../util.js';
import { api } from '../api.js';
import { showControls } from '../controls.js';
import { pageHeader } from '../ui/pagehead.js';

const KIND = { feed: 'Feed post', reel: 'Reel', story: 'Story' };
const PRODUCT = { 'vita-bull': 'Vital Bull', 'beef-liver': 'Beef Liver', boneflex: 'Boneflex', none: 'No product' };
const STATUS = { planned: 'Planned', approved: 'Approved', skipped: 'Skipped', published: 'Published', failed: 'Failed' };
const pad = (n) => String(n).padStart(2, '0');
const iso = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const clock = (t) => { const [hh, mm] = t.split(':').map(Number); return `${hh % 12 || 12}:${pad(mm)} ${hh < 12 ? 'AM' : 'PM'}`; };
const dayLabel = (s) => new Date(s + 'T12:00:00').toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' });

function platformCell(label, status, id, err, attempts) {
  const txt = status === 'done' ? `${label}: posted` : status === 'failed' ? `${label}: failed (${attempts} tries)` : attempts ? `${label}: retrying (${attempts})` : `${label}: not yet`;
  return h('div', { class: 'soc-plat soc-plat-' + (status || 'idle'), title: err || id || '' }, txt, err ? h('div', { class: 'soc-err muted small' }, err) : null);
}

export async function socialPage(ctx) {
  const { signal } = ctx;
  showControls(false);
  document.title = 'Social · Lonvera';
  const today = new Date();
  const params = new URLSearchParams(location.search);
  const f = { from: params.get('from') || iso(new Date(today.getTime() + 864e5)), to: params.get('to') || iso(new Date(today.getTime() + 8 * 864e5)), kind: params.get('kind') || '', product: params.get('product') || '', status: params.get('status') || '' };
  const notice = h('div', { class: 'soc-notice', 'data-testid': 'soc-publishing' });
  const summary = h('div', { class: 'soc-summary', 'data-testid': 'soc-summary' });
  const filters = h('div', { class: 'soc-filters' });
  const list = h('div', { class: 'soc-list', 'data-testid': 'soc-list' });
  const msg = h('div', { class: 'muted small', role: 'status', 'data-testid': 'soc-msg' });

  const sel = (key, label, opts) => h('label', { class: 'soc-field' }, label,
    h('select', { 'data-testid': 'soc-f-' + key, onchange: (e) => { f[key] = e.target.value; load(); } }, [['', 'All'], ...opts].map(([v, t]) => h('option', { value: v, selected: f[key] === v }, t))));
  const dateIn = (key, label) => h('label', { class: 'soc-field' }, label, h('input', { type: 'date', value: f[key], 'data-testid': 'soc-f-' + key, onchange: (e) => { if (e.target.value) { f[key] = e.target.value; load(); } } }));
  async function act(path, body, okText) {
    msg.textContent = 'Saving...';
    try { const r = await api(path, null, { method: 'POST', body: body || {}, signal }); msg.textContent = okText ? okText(r) : 'Saved.'; await load(); } catch (e) { msg.textContent = 'Not saved: ' + e.message; }
  }
  filters.append(dateIn('from', 'From'), dateIn('to', 'To'), sel('kind', 'Kind', Object.entries(KIND)), sel('product', 'Product', Object.entries(PRODUCT).filter(([k]) => k !== 'none')), sel('status', 'Status', Object.entries(STATUS)),
    h('button', { class: 'btn', 'data-testid': 'soc-approve-range', onclick: () => { if (confirm(`Approve every planned slot with an asset from ${f.from} to ${f.to}?`)) act('/api/social/approve', { from: f.from, to: f.to, kind: f.kind || undefined, product: f.product || undefined }, (r) => `Approved ${r.approved} slots.`); } }, 'Approve all in range'));

  function row(s) {
    const locked = s.status === 'published' || s.fb_post_id || s.ig_post_id;
    const capBox = h('textarea', { class: 'soc-cap', rows: 4, maxlength: 20000, 'data-testid': 'soc-caption', disabled: s.kind === 'story' || locked, placeholder: s.kind === 'story' ? 'Stories carry no caption' : 'No caption' }, s.caption || '');
    const btn = (label, fn, tid, off) => h('button', { class: 'btn small', onclick: fn, disabled: off, 'data-testid': tid }, label);
    return h('article', { class: 'soc-row soc-' + s.status, 'data-testid': 'soc-row', 'data-slot': s.id, 'data-kind': s.kind, 'data-product': s.product || '' },
      h('div', { class: 'soc-when' }, h('div', { class: 'soc-time' }, clock(s.slot_time)), h('div', { class: 'muted small' }, KIND[s.kind]), h('div', { class: 'soc-pill soc-st-' + s.status, 'data-testid': 'soc-status' }, STATUS[s.status])),
      h('div', { class: 'soc-asset' }, s.thumb ? h('img', { src: s.thumb, alt: s.asset_name || 'asset', loading: 'lazy', width: 90, height: 90 }) : h('div', { class: 'soc-noasset muted small' }, 'No asset'),
        h('div', { class: 'muted small' }, s.is_video ? 'Video' : 'Image', s.asset_width ? ` ${s.asset_width}x${s.asset_height}` : '')),
      h('div', { class: 'soc-main' },
        h('div', { class: 'soc-meta' }, h('strong', null, PRODUCT[s.product || 'none']), ' ', h('span', { class: 'muted small' }, s.asset_name || ''),
          s.asset_nc_roas != null ? h('span', { class: 'muted small' }, ` · new-customer return ${fmt.roas(s.asset_nc_roas)}x on ${fmt.money(s.asset_nc_spend)}`) : h('span', { class: 'muted small' }, ' · not ranked'),
          h('span', { class: 'muted small' }, s.asset_source === 'launched' ? ' · launched ad' : ' · ticket asset')),
        s.kind === 'story' ? null : h('div', { class: 'muted small soc-capsrc', 'data-testid': 'soc-capsrc' }, s.caption_source === 'written' ? 'Caption: written' : s.caption_source === 'manual' ? 'Caption: edited by hand' : s.caption ? 'Caption: from the ad' : 'Caption: none'),
        capBox, s.ad_text ? h('details', { class: 'soc-adtext muted small', 'data-testid': 'soc-adtext' }, h('summary', null, 'Ad text (reference)'), h('div', null, s.ad_text)) : null, s.note ? h('div', { class: 'muted small soc-note' }, s.note) : null,
        h('div', { class: 'soc-results' }, platformCell('Facebook', s.fb_status, s.fb_post_id, s.fb_error, s.fb_attempts), platformCell('Instagram', s.ig_status, s.ig_post_id, s.ig_error, s.ig_attempts))),
      h('div', { class: 'soc-actions' },
        btn('Approve', () => act(`/api/social/slots/${s.id}/approve`), 'soc-approve', locked || !s.asset_file_id || s.status === 'approved'),
        btn('Swap asset', () => act(`/api/social/slots/${s.id}/swap`, {}, (r) => `Swapped to ${r.asset}.`), 'soc-swap', locked),
        btn('Save caption', () => act(`/api/social/slots/${s.id}/caption`, { caption: capBox.value }), 'soc-save-caption', locked || s.kind === 'story'),
        s.status === 'skipped' ? btn('Unskip', () => act(`/api/social/slots/${s.id}/unskip`), 'soc-unskip', false) : btn('Skip', () => act(`/api/social/slots/${s.id}/skip`), 'soc-skip', locked)));
  }

  async function load() {
    const [st, d] = await Promise.all([api('/api/social/status', null, { signal }), api('/api/social/slots', { from: f.from, to: f.to, kind: f.kind || null, product: f.product || null, status: f.status || null }, { signal })]);
    if (!ctx.alive()) return;
    const on = st.publishing_on && st.token_present;
    notice.className = 'soc-notice ' + (on ? 'soc-on' : 'soc-off');
    notice.replaceChildren(h('strong', { 'data-testid': 'soc-publishing-state' }, on ? 'Publishing is ON.' : 'Publishing is OFF.'), ` The posting service reports: publishing switch ${st.publishing_on ? 'on' : 'off'}, Page token ${st.token_present ? 'present' : 'missing'}`,
      st.checked_at ? `, checked ${new Date(st.checked_at).toLocaleString('en-US', { timeZone: 'America/Los_Angeles', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })} Pacific.` : ', it has not run yet.',
      on ? ' Approved slots post at their time.' : ' Nothing is posted until SOCIAL_PUBLISH_ENABLED is turned on and META_PAGE_TOKEN is set on the social service; slots only post once approved.');
    const T = st.totals, c = d.counts;
    summary.replaceChildren(h('div', { class: 'tablewrap' }, h('table', { class: 'dt soc-table' },
      h('thead', null, h('tr', null, ['Whole calendar', 'Slots', 'With asset', 'Approved', 'Published', 'Failed', 'First day', 'Last day'].map((t, i) => h('th', { class: i && i < 6 ? 'num' : '' }, t)))),
      h('tbody', null, h('tr', null, h('td', null, ''), [T.slots, T.with_asset, T.approved, T.published, T.failed].map((v) => h('td', { class: 'num' }, fmt.int(v))), h('td', null, T.first_day || '–'), h('td', null, T.last_day || '–'))))),
      h('div', { class: 'tablewrap' }, h('table', { class: 'dt soc-table' },
        h('thead', null, h('tr', null, ['In this range', 'Slots', 'Feed', 'Reels', 'Stories', 'Vital Bull', 'Beef Liver', 'Boneflex', 'With caption'].map((t, i) => h('th', { class: i ? 'num' : '' }, t)))),
        h('tbody', null, h('tr', null, h('td', null, `${d.from} to ${d.to}`), [d.total, c.kind.feed || 0, c.kind.reel || 0, c.kind.story || 0, c.product['vita-bull'] || 0, c.product['beef-liver'] || 0, c.product.boneflex || 0, c.with_caption].map((v) => h('td', { class: 'num' }, fmt.int(v))))))));
    const days = [];
    for (const s of d.slots) { if (!days.length || days[days.length - 1].day !== s.slot_date) days.push({ day: s.slot_date, rows: [] }); days[days.length - 1].rows.push(s); }
    list.replaceChildren(...(days.length ? days.map((g) => h('section', { class: 'soc-day', 'data-testid': 'soc-day' }, h('h2', null, dayLabel(g.day)), g.rows.map(row))) : [h('div', { class: 'muted' }, 'No slots in this range.')]));
    history.replaceState(null, '', '/social?' + new URLSearchParams(Object.entries(f).filter(([, v]) => v)).toString());
  }

  ctx.mount(h('div', { class: 'page soc-page', 'data-testid': 'soc-page' },
    pageHeader({ title: 'Social', description: 'Organic posts for the Lonvera Facebook Page and Instagram account. Each slot goes to both. Review, swap or skip, then approve.', testid: 'soc-head' }), notice, summary, filters, msg, list));
  await load();
}
