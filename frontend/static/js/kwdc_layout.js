/**
 * Layout builder and map of a Racked Warehouse (website), 2026-12-28. Used by the in-charge and admin pages.
 * KLayout.open(warehouseId): utilization, zones and bays, add a zone, put goods in a place, print rack stickers.
 */
(function () {
  if (window.KLayout) return;

  const esc = (v) => String(v ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  const n = (v) => Number(v || 0).toLocaleString('en-IN');
  const inp = 'w-full px-3 py-2 rounded-lg border border-slate-300 focus:border-orange-500 outline-none text-sm';
  const btn = 'px-3 py-2 rounded-lg text-xs font-bold transition';
  const NOT_PLACED = 'Not placed yet';
  let wid = null, box = null, data = null;

  async function api(method, url, body) {
    const t = localStorage.getItem('kwdc_token') || sessionStorage.getItem('kwdc_token');
    const res = await fetch(url, { method, headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest', ...(t ? { Authorization: `Bearer ${t}` } : {}) },
      body: body === undefined ? undefined : JSON.stringify(body) });
    const d = await res.json().catch(() => null);
    if (!res.ok) {
      const m = d && d.detail;
      throw new Error(Array.isArray(m) ? m.map((x) => `${(x.loc || []).slice(-1)[0]}: ${x.msg}`).join('; ') : m || `Request failed (${res.status})`);
    }
    return d;
  }
  const base = () => `/api/incharge/warehouses/${wid}/layout`;
  const say = (m, bad) => (window.showToast ? window.showToast(m, !!bad) : alert(m));
  const body = () => box.querySelector('[data-body]');

  async function run(b, fn) {      // one click = one action
    if (b.disabled) return;
    b.disabled = true;
    try { await fn(); } catch (e) { say(e.message, true); } finally { b.disabled = false; }
  }
  const on = (sel, fn, ev = 'click') => body().querySelectorAll(sel).forEach((el) => el.addEventListener(ev, () => run(el, () => fn(el))));

  const toasts = (z) => { const t = document.getElementById('toastContainer'); if (t) t.style.zIndex = z; };   // messages stay on top
  function close() { if (box) { box.remove(); box = null; toasts(''); } }

  function open(warehouseId) {
    close();
    wid = warehouseId;
    box = document.createElement('div');
    box.className = 'fixed inset-0 z-[60] bg-slate-900/60 overflow-y-auto p-2 sm:p-6';
    box.innerHTML = `<div role="dialog" aria-label="Layout and map" class="bg-white rounded-2xl shadow-2xl w-full max-w-5xl mx-auto">
      <div class="flex items-center justify-between px-5 py-4 border-b border-slate-100">
        <h3 class="font-black text-slate-900 text-lg" data-title>Layout &amp; map</h3>
        <button type="button" data-x aria-label="Close" class="w-8 h-8 rounded-full hover:bg-slate-100 text-slate-500 text-xl leading-none">&times;</button>
      </div><div class="p-5 text-sm" data-body><p class="text-slate-500">Loading...</p></div></div>`;
    box.querySelector('[data-x]').addEventListener('click', close);
    document.body.appendChild(box);
    toasts('70');
    return load();
  }

  async function load() {
    try { data = await api('GET', base()); } catch (e) { if (box) body().innerHTML = `<p class="text-red-600">${esc(e.message)}</p>`; return; }
    if (!box) return;
    box.querySelector('[data-title]').textContent = `Layout & map: ${data.title}`;
    render();
  }

  /* ---------------- map ---------------- */
  function tile(b) {
    const usable = b.places - b.blocked;
    const look = !usable ? 'bg-slate-200 text-slate-600 border-slate-300'
      : b.filled >= usable ? 'bg-red-100 text-red-800 border-red-300'
        : b.filled / usable >= 0.85 ? 'bg-orange-100 text-orange-900 border-orange-300'
          : b.units ? 'bg-sky-100 text-sky-900 border-sky-300' : 'bg-emerald-50 text-emerald-800 border-emerald-300';
    const word = !usable ? 'blocked' : `${b.filled}/${usable} filled${b.leased ? ` · ${b.leased} leased` : ''}`;
    return `<button type="button" data-bay="${esc(b.code)}" class="px-2 py-1.5 rounded-lg border text-left ${look} hover:ring-2 hover:ring-orange-300">
      <span class="block font-mono font-bold text-xs">${esc(b.code)}</span><span class="block text-[11px]">${word}${b.loose_units ? ` · ${n(b.loose_units)} loose` : ''}</span></button>`;
  }

  function zoneHtml(z) {
    const rows = new Map();
    z.bays.forEach((b) => { const k = b.aisle || 0; if (!rows.has(k)) rows.set(k, []); rows.get(k).push(b); });
    return `<section class="border border-slate-200 rounded-xl p-4 mb-3">
      <div class="flex flex-wrap items-center justify-between gap-2 mb-3">
        <div><b class="text-slate-900">Zone ${esc(z.code)}${z.name ? ` – ${esc(z.name)}` : ''}</b>
          <span class="text-xs text-slate-500 ml-1">${z.kind === 'FLOOR' ? 'floor area' : 'racks'} · ${n(z.filled)} of ${n(z.places)} places filled${z.leased ? ` · ${n(z.leased)} leased` : ''}${z.blocked ? ` · ${n(z.blocked)} blocked` : ''}</span></div>
        <button type="button" data-delzone="${z.id}" data-code="${esc(z.code)}" class="${btn} text-red-700 hover:bg-red-50">Remove zone</button></div>
      ${[...rows].map(([a, bays]) => `${a ? `<p class="text-[11px] font-bold text-slate-500 mb-1">Aisle ${a}</p>` : ''}<div class="flex flex-wrap gap-1.5 mb-3">${bays.map(tile).join('')}</div>`).join('') || '<p class="text-xs text-slate-500">No places in this zone.</p>'}
    </section>`;
  }

  function render() {
    const u = data.utilization, f = u.floor_area;
    const card = (l, v, s) => `<div class="p-3 rounded-xl bg-slate-50 border border-slate-200"><div class="text-[11px] text-slate-500">${l}</div><b class="text-lg text-slate-900">${v}</b><div class="text-[11px] text-slate-500">${s}</div></div>`;
    body().innerHTML = `
      ${data.has_layout ? `
        <div class="grid grid-cols-2 sm:grid-cols-5 gap-2 mb-2">
          ${card('Places filled', `${u.percent}%`, `${n(u.filled)} of ${n(u.places - u.blocked)} places`)}${card('Free places', n(u.free), u.blocked ? `${n(u.blocked)} blocked` : 'ready to use')}
          ${card('Places leased', n(u.leased), `of ${n(u.places)}, by clients`)}${card('Floor area leased', `${f.percent}%`, `${n(f.leased_sqft)} of ${n(f.total_sqft)} sq ft`)}${card('Goods without a place', n(data.units_without_place), 'units')}</div>
        <div class="relative h-3 bg-slate-200 rounded-full overflow-hidden mb-1"><div class="h-full ${u.warn ? 'bg-red-600' : 'bg-emerald-600'}" style="width:${Math.min(100, u.percent)}%"></div>
          <span class="absolute top-0 h-full w-0.5 bg-slate-700" style="left:${u.warn_percent}%"></span></div>
        <p class="text-[11px] text-slate-500 mb-3">The line marks ${u.warn_percent}%. Above it, there is little room left to move goods around.</p>
        ${u.warn ? `<p class="p-3 mb-3 rounded-xl bg-red-50 text-red-800 font-bold">This warehouse is ${u.percent}% full. Send goods out or add places before taking more.</p>` : ''}
        ${data.too_heavy.length ? `<p class="p-3 mb-3 rounded-xl bg-red-50 text-red-800">Too heavy for the rack: <b>${data.too_heavy.map(esc).join(', ')}</b>. Move some goods.</p>` : ''}
        ${data.without_place.length ? `<div class="p-3 mb-3 rounded-xl bg-orange-50 border border-orange-200"><b class="text-orange-900">Goods without a place</b>
          ${data.without_place.map((g, i) => `<div class="flex flex-wrap items-center justify-between gap-2 py-1.5 border-t border-orange-100 mt-1"><span>${esc(g.item_name)} <span class="text-xs text-slate-500">${esc(g.sku_code)} · ${n(g.units)} units${g.where !== NOT_PLACED ? ` · was "${esc(g.where)}"` : ''}</span></span>
            <button type="button" data-put="${i}" class="${btn} bg-slate-900 text-white hover:bg-slate-700">Put in a place</button></div>`).join('')}</div>` : ''}
        <div class="flex flex-wrap items-end gap-2 mb-4 p-3 rounded-xl bg-slate-50 border border-slate-200">
          <div class="grow min-w-[9rem]"><label class="block text-xs font-bold text-slate-600 mb-1" for="klZone">Print rack stickers for</label><select id="klZone" class="${inp}">${data.zones.flatMap((z) => [`<option value="${esc(z.code)}|">Zone ${esc(z.code)} (${n(z.places)})</option>`,
            ...[...new Set(z.bays.map((b) => b.aisle).filter(Boolean))].map((a) => `<option value="${esc(z.code)}|${a}">Zone ${esc(z.code)}, aisle ${a}</option>`)]).join('')}</select></div>
          <div class="grow min-w-[9rem]"><label class="block text-xs font-bold text-slate-600 mb-1" for="klSize">Sticker size</label><select id="klSize" class="${inp}"><option value="a4">A4 sheet (24 stickers)</option><option value="r100">Label roll 100 x 50 mm</option><option value="r50">Label roll 50 x 25 mm</option></select></div>
          <button type="button" data-print class="${btn} bg-slate-900 text-white hover:bg-slate-700">Print stickers</button></div>
        <p class="text-[11px] text-slate-500 mb-2">Green = empty, blue = some goods, orange = nearly full, red = full, grey = blocked. Click a bay to see inside.</p>
        ${data.zones.map(zoneHtml).join('')}` : `
        <p class="p-3 mb-4 rounded-xl bg-sky-50 text-sky-900">This warehouse has no layout yet. Add your first zone below. Example: 3 aisles with 10 bays each, 4 levels high, 2 pallets side by side.</p>`}
      <form data-add class="border border-slate-200 rounded-xl p-4">
        <b class="text-slate-900">${data.has_layout ? 'Add a zone, or more places to a zone' : 'Add a zone'}</b>
        <div class="grid grid-cols-2 sm:grid-cols-4 gap-3 mt-3">
          ${field('code', 'Zone letter', data.has_layout ? '' : 'A', 'text')}${field('name', 'Name (optional)', '', 'text')}
          <div><label class="block text-xs font-bold text-slate-600 mb-1" for="kl_kind">Kind</label><select id="kl_kind" class="${inp}"><option value="RACK">Racks</option><option value="FLOOR">Floor area (no racks)</option></select></div>
          ${field('max_weight_kg', 'Max kg per place (optional)', '')}
          ${field('aisle_from', 'First aisle number', 1, 'number', 'rack')}${field('aisles', 'How many aisles', 3, 'number', 'rack')}${field('bays', 'Bays in each aisle', 10, 'number', 'rack')}
          ${field('levels', 'Levels high (ground = 1)', 4, 'number', 'rack')}${field('positions', 'Pallets side by side', 2, 'number', 'rack')}${field('spots', 'How many floor spots', 20, 'number', 'floor')}
        </div>
        <p data-preview class="text-xs text-slate-600 my-3"></p>
        <button type="submit" class="${btn} bg-orange-600 hover:bg-orange-700 text-white">Add places</button></form>`;
    wireForm();
    on('[data-bay]', (el) => showBay(el.dataset.bay));
    on('[data-put]', (el) => { const g = data.without_place[+el.dataset.put]; return put(g, g.where === NOT_PLACED ? NOT_PLACED : g.where, load); });
    on('[data-print]', () => { const [zone, aisle] = document.getElementById('klZone').value.split('|'); return print({ zone, aisle: aisle ? +aisle : null, size: document.getElementById('klSize').value }); });
    on('[data-delzone]', async (el) => {
      if (!confirm(`Remove zone ${el.dataset.code} and all its places? This works only when it is empty.`)) return;
      say((await api('DELETE', `${base()}/zones/${el.dataset.delzone}`)).message);
      await load();
    });
  }

  function field(id, label, val, type = 'number', only = '') {
    return `<div ${only ? `data-only="${only}"` : ''}><label class="block text-xs font-bold text-slate-600 mb-1" for="kl_${id}">${label}</label><input id="kl_${id}" type="${type}" ${type === 'number' ? 'min="1"' : `maxlength="${id === 'code' ? 3 : 80}"`} value="${esc(val)}" class="${inp}"></div>`;
  }

  function wireForm() {
    const form = body().querySelector('[data-add]');
    const val = (id) => form.querySelector(`#kl_${id}`).value.trim();
    const num = (id) => parseInt(val(id), 10) || 0;
    const two = (x) => String(x).padStart(2, '0');
    function preview() {
      const floor = val('kind') === 'FLOOR', z = val('code').toUpperCase() || '?';
      form.querySelectorAll('[data-only]').forEach((el) => el.classList.toggle('hidden', (el.dataset.only === 'floor') !== floor));
      const total = floor ? num('spots') : num('aisles') * num('bays') * num('levels') * num('positions');
      const first = floor ? `${z}-01` : `${z}-${two(num('aisle_from'))}-01-1-1`;
      const last = floor ? `${z}-${two(num('spots'))}` : `${z}-${two(num('aisle_from') + num('aisles') - 1)}-${two(num('bays'))}-${num('levels')}-${num('positions')}`;
      form.querySelector('[data-preview]').innerHTML = `This makes <b>${n(total)} places</b>, from <span class="font-mono">${esc(first)}</span> to <span class="font-mono">${esc(last)}</span>.${floor ? '' : ' The code is zone, aisle, bay, level, position.'}`;
    }
    form.addEventListener('input', preview);
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      run(form.querySelector('[type=submit]'), async () => {
        const floor = val('kind') === 'FLOOR';
        const p = { code: val('code'), name: val('name') || null, kind: val('kind'), max_weight_kg: parseFloat(val('max_weight_kg')) || null };
        (floor ? ['spots'] : ['aisle_from', 'aisles', 'bays', 'levels', 'positions']).forEach((k) => { p[k] = num(k); });
        say((await api('POST', `${base()}/zones`, p)).message);
        await load();
      });
    });
    preview();
  }

  /* ---------------- one bay ---------------- */
  async function showBay(code) {
    const d = await api('GET', `${base()}/bay?code=${encodeURIComponent(code)}`);
    const again = () => showBay(code);
    const levels = [...new Set(d.places.map((p) => p.level))];
    const all = [...d.loose.map((g) => ({ ...g, from: d.bay })), ...d.places.flatMap((p) => p.goods.map((g) => ({ ...g, from: p.code })))];
    const goods = (g, from) => { const i = all.findIndex((x) => x.item_id === g.item_id && x.from === from);
      return `<div class="mt-1.5 pt-1.5 border-t border-slate-200"><b>${esc(g.item_name)}</b> · ${n(g.units)} units<div class="text-[11px] text-slate-500">${esc(g.client_name)}${g.weight_kg ? ` · ${n(g.weight_kg)} kg` : ''}</div><button type="button" data-move="${i}" class="text-[11px] font-bold text-sky-700 underline">Move</button></div>`; };
    body().innerHTML = `
      <div class="flex flex-wrap items-center justify-between gap-2 mb-3"><button type="button" data-back class="${btn} bg-slate-100 hover:bg-slate-200 text-slate-900">&larr; Back to the map</button>
        <b class="font-mono text-lg">${esc(d.bay)}</b><button type="button" data-print class="${btn} bg-slate-900 text-white hover:bg-slate-700">Print stickers</button></div>
      ${d.loose.length ? `<div class="p-3 mb-3 rounded-xl bg-orange-50 border border-orange-200"><b class="text-orange-900">In this bay, exact place not known</b>${d.loose.map((g) => goods(g, d.bay)).join('')}</div>` : ''}
      ${levels.map((lv) => `<p class="text-[11px] font-bold text-slate-500 mb-1">Level ${lv}${lv === 1 ? ' (ground)' : ''}</p><div class="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-2 mb-3">
        ${d.places.filter((p) => p.level === lv).map((p) => `<div class="p-3 rounded-xl border ${p.too_heavy ? 'border-red-400 bg-red-50' : p.is_blocked ? 'border-slate-300 bg-slate-100' : p.goods.length ? 'border-sky-300 bg-sky-50' : 'border-emerald-300 bg-emerald-50'}">
          <label class="flex items-center gap-2 font-mono font-bold text-xs"><input type="checkbox" data-pick value="${esc(p.code)}"> ${esc(p.code)}</label>
          ${p.leased_to ? `<div class="text-[11px] font-bold text-indigo-700 mt-1">Leased to ${esc(p.leased_to)}</div>` : ''}
          <div class="text-[11px] text-slate-600 mt-1">${p.is_blocked ? `Blocked${p.note ? `: ${esc(p.note)}` : ''}` : p.goods.length ? `${p.weight_kg ? `${n(p.weight_kg)} kg` : 'Weight not recorded'}${p.max_weight_kg ? ` · max ${n(p.max_weight_kg)} kg` : ''}${p.too_heavy ? ' – <b class="text-red-700">too heavy</b>' : ''}` : `Empty${p.max_weight_kg ? ` · max ${n(p.max_weight_kg)} kg` : ''}`}</div>
          ${p.goods.map((g) => goods(g, p.code)).join('')}</div>`).join('')}</div>`).join('')}
      <div class="flex flex-wrap items-center gap-2 p-3 rounded-xl bg-slate-50 border border-slate-200"><span class="text-xs font-bold text-slate-600">Ticked places (none ticked = the whole bay):</span>
        ${[['WEIGHT', 'Set max weight'], ['BLOCK', 'Block'], ['UNBLOCK', 'Unblock'], ['REMOVE', 'Remove']].map(([a, t]) => `<button type="button" data-act="${a}" class="${btn} ${a === 'REMOVE' ? 'text-red-700 hover:bg-red-50' : 'bg-white border border-slate-300 hover:bg-slate-100 text-slate-900'}">${t}</button>`).join('')}</div>`;
    on('[data-back]', load);
    on('[data-print]', () => print({ bay: d.bay, size: 'a4' }));
    on('[data-move]', (el) => { const g = all[+el.dataset.move]; return put(g, g.from, again); });
    on('[data-act]', async (el) => {
      const codes = [...body().querySelectorAll('[data-pick]:checked')].map((c) => c.value);
      const p = { action: el.dataset.act, ...(codes.length ? { codes } : { bay: d.bay }) };
      if (p.action === 'WEIGHT') {
        const w = prompt('Most weight one place may hold, in kg (empty = no limit):', '1000');
        if (w === null) return;
        p.max_weight_kg = parseFloat(w) || null;
      } else if (p.action === 'BLOCK') {
        const why = prompt('Why is it blocked? (for example: broken beam)', '');
        if (why === null) return;
        p.note = why;
      } else if (p.action === 'REMOVE' && !confirm(`Remove ${codes.length || 'all'} place(s) of ${d.bay} from the layout?`)) return;
      say((await api('POST', `${base()}/places`, p)).message);
      if (p.action === 'REMOVE' && (!codes.length || codes.length === d.places.length)) await load(); else await again();
    });
    box.scrollTop = 0;
  }

  async function put(g, from, then) {
    const to = prompt(`Where do you put ${g.item_name}? Type the code on the rack, for example ${exampleCode()}`, '');
    if (!to) return;
    let quantity = null;
    if (g.units > 1) {
      const q = prompt(`How many of the ${g.units}?`, String(g.units));
      if (q === null) return;
      quantity = parseInt(q, 10);
      if (!(quantity > 0)) return say('Type a number.', true);
    }
    say((await api('POST', `${base()}/put`, { stock_item_id: g.item_id, to, from_place: from, quantity })).message);
    await then();
  }
  function exampleCode() {
    const z = data.zones.find((x) => x.bays.length);
    return z ? z.bays[0].code + (z.kind === 'RACK' ? '-1-1' : '') : 'A-01-01-1-1';
  }

  async function print(p) {
    const w = window.open('', '_blank');       // opened on the click itself, so the browser does not block it
    try {
      const r = await api('POST', `/api/labels/places/${wid}/link`, p);
      if (w) w.location = r.url; else window.location = r.url;
    } catch (e) { if (w) w.close(); throw e; }
  }

  window.KLayout = { open, close };
})();
