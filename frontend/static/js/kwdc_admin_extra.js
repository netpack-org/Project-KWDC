// Admin page, parts added 2027-01-01: everything that happens (live), owners' rent change requests, insurance agencies, freight ledger.
(function () {
  'use strict';
  const esc = (v) => window.escapeHtml(v);
  const $ = (id) => document.getElementById(id);
  const rs = (n) => 'Rs. ' + Number(n || 0).toLocaleString('en-IN', { maximumFractionDigits: 2 });
  async function call(url, body) {
    const r = await fetch(url, body === undefined ? { headers: getAuthHeaders() } : { method: 'POST', headers: getAuthHeaders(), body: JSON.stringify(body) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(formatToastMessage(d.detail) || 'That did not work. Please try again.');
    return d;
  }
  const btn = 'px-3 py-2 rounded-xl text-xs font-bold';
  const head = (title, text, extra) => `<div class="p-5 border-b border-slate-200 flex flex-wrap items-center justify-between gap-3"><div><h3 class="font-bold text-navy text-base">${title}</h3><p class="text-xs text-slate-500 mt-0.5">${text}</p></div>${extra || ''}</div>`;
  const card = (html) => `<div class="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">${html}</div>`;

  /* ------------------------------------------------ everything that happens */
  const AREA = { WAREHOUSE: ['Warehouses', 'bg-emerald-700'], STOCK: ['Stock & gate', 'bg-teal-700'], FREIGHT: ['Freight', 'bg-blue-700'], MONEY: ['Money', 'bg-amber-700'],
    INSURANCE: ['Insurance', 'bg-violet-700'], SAFETY: ['SOS & safety', 'bg-red-700'], PEOPLE: ['People', 'bg-slate-600'], MACHINES: ['Machines', 'bg-orange-800'], OTHER: ['Other', 'bg-slate-500'] };
  const ROLE = { COMMERCIAL_CLIENT: 'client', PROPERTY_OWNER: 'warehouse owner', WAREHOUSE_INCHARGE: 'in-charge', FLEET_PARTNER: 'fleet', DRIVER: 'driver', SECURITY_AGENCY: 'security agency',
    SECURITY_GUARD: 'guard', EQUIPMENT_OWNER: 'machine owner', EQUIPMENT_PARTNER: 'machine owner', SUPERADMIN: 'admin' };
  const act = { area: '', q: '', rows: [], seen: new Set(), older: null, longer: false };
  const row = (x, fresh) => {
    const [name, color] = AREA[x.area] || AREA.OTHER;
    return `<div class="px-5 py-3 flex gap-4 ${fresh ? 'bg-orange-50' : ''}">
      <span class="w-32 shrink-0 text-xs font-mono text-slate-500">${esc(x.at)}</span>
      <div class="min-w-0 flex-1"><span class="px-2 py-0.5 rounded text-[10px] font-bold text-white ${color}">${name}</span> <b class="text-navy text-sm">${esc(x.title)}</b>
        ${x.text ? `<p class="text-xs text-slate-600 mt-0.5 break-words">${esc(x.text)}</p>` : ''}
        ${x.to.length ? `<p class="text-[11px] text-slate-500 mt-0.5">Told: ${x.to.slice(0, 4).map((p) => `${esc(p.name)} (${esc(ROLE[p.role] || p.role.toLowerCase().replace(/_/g, ' '))}${p.seen ? ', seen' : ''})`).join(', ')}${x.to.length > 4 ? ` and ${x.to.length - 4} more` : ''}</p>` : ''}</div></div>`;
  };
  function drawActivity(fresh) {
    $('actRows').innerHTML = act.rows.map((x) => row(x, fresh && fresh.has(x.id))).join('') || '<p class="p-8 text-center text-slate-500 text-sm">Nothing here yet.</p>';
    $('actMore').classList.toggle('hidden', !act.older);
  }
  async function readActivity(more) {
    const [area, q] = [act.area, act.q];
    const d = await call(`/api/admin/activity?area=${area}&q=${encodeURIComponent(q)}${more ? `&before=${act.older}` : ''}`);
    if (area !== act.area || q !== act.q) return;          // the filter was changed meanwhile
    if (!more && act.longer) {                              // older rows are open: only put the new ones on top
      const have = new Set(act.rows.map((x) => x.id)), add = d.rows.filter((x) => !have.has(x.id) && (!act.rows[0] || x.at >= act.rows[0].at));
      act.rows = [...add, ...act.rows];
    } else { act.rows = more ? [...act.rows, ...d.rows] : d.rows; act.older = d.older_from; act.longer = !!more; }
    const fresh = act.seen.size ? new Set(act.rows.filter((x) => !act.seen.has(x.id)).map((x) => x.id)) : null;
    if (more) act.rows.forEach((x) => act.seen.add(x.id));
    drawActivity(more ? null : fresh);
    act.rows.forEach((x) => act.seen.add(x.id));
    $('actLive').textContent = `Live. Read again at ${new Date().toLocaleTimeString('en-GB')}`;
  }
  function loadActivity() {
    const el = $('view-activity');
    if (!el.dataset.ready) {
      el.dataset.ready = '1';
      el.innerHTML = card(`${head('Everything that happens', 'Every message the system sends, every site report and every incident, newest first.', '<span id="actLive" class="text-xs font-bold text-emerald-700"></span>')}
        <div class="p-4 flex flex-wrap gap-2 border-b border-slate-200"><input id="actQ" placeholder="Search a person, warehouse or words" class="px-3 py-2 rounded-xl border border-slate-300 text-xs w-64">
          ${[['', 'All'], ...Object.entries(AREA).filter(([k]) => k !== 'OTHER').map(([k, v]) => [k, v[0]])].map(([k, l]) => `<button type="button" data-area="${k}" class="${btn}">${l}</button>`).join('')}</div>
        <div id="actRows" class="divide-y divide-slate-100"><p class="p-8 text-center text-slate-500 text-sm">Loading...</p></div>
        <div class="p-4 text-center"><button type="button" id="actMore" class="${btn} bg-slate-100 hover:bg-slate-200 text-navy hidden">Show older</button></div>`);
      const paint = () => el.querySelectorAll('[data-area]').forEach((b) => { b.className = `${btn} ${b.dataset.area === act.area ? 'bg-navy text-white' : 'bg-slate-100 text-slate-700'}`; });
      const restart = () => { act.longer = false; act.seen = new Set(); readActivity().catch((e) => showToast(e.message, true)); };
      el.querySelectorAll('[data-area]').forEach((b) => { b.onclick = () => { act.area = b.dataset.area; paint(); restart(); }; });
      let t; $('actQ').oninput = (e) => { clearTimeout(t); t = setTimeout(() => { act.q = e.target.value.trim(); restart(); }, 300); };
      $('actMore').onclick = () => readActivity(true).catch((e) => showToast(e.message, true));
      paint();
    }
    return readActivity().catch((e) => { $('actLive').textContent = ''; showToast(e.message, true); });
  }

  /* ------------------------------------------------ owners ask: change the rent, or take a warehouse off the list */
  const KEYS = [['M1', '1 month'], ['M3', '3 months'], ['M6', '6 months'], ['Y1', '1 year or more']];
  let requests = [];
  async function countRequests() {
    requests = await call('/api/admin/change-requests');
    const n = requests.filter((r) => r.status === 'PENDING_REVIEW').length, b = $('badgeOwnerRequests');
    b.textContent = n || '';
    b.className = n ? 'text-[11px] font-bold px-2 py-0.5 rounded-full bg-[#ea580c] text-white' : 'hidden';
    return n;
  }
  async function loadOwnerRequests() {
    const el = $('view-owner-requests');
    try { await countRequests(); } catch (e) { el.innerHTML = `<p class="p-6 text-red-700">${esc(e.message)}</p>`; return; }
    const ask = (r) => {
      if (r.request_type === 'DELISTING_15_DAYS') return '<p class="text-sm text-slate-700">Wants to take this warehouse off the list (15 days).</p>';
      const want = { ...(r.requested_rates || {}), M1: r.requested_rate_per_sqft }, now = r.rates_now || {};
      return `<table class="text-sm"><tr class="text-slate-500 text-xs text-left"><th class="pr-6 font-medium">Rs. per sq ft a month</th><th class="pr-6 font-medium">Now</th><th class="font-medium">Wants</th></tr>
        ${KEYS.filter(([k]) => want[k]).map(([k, l]) => { const up = now[k] ? Math.round((want[k] - now[k]) / now[k] * 1000) / 10 : 0;
          return `<tr><td class="pr-6 py-0.5 text-slate-700">${l}</td><td class="pr-6 font-mono">${esc(now[k] ?? '-')}</td><td class="font-mono font-bold text-navy">${esc(want[k])} ${up && r.status === 'PENDING_REVIEW' ? `<span class="${up > 0 ? 'text-orange-800' : 'text-emerald-700'} text-xs">${up > 0 ? '+' : ''}${up}%</span>` : ''}</td></tr>`; }).join('')}</table>
        <p class="text-xs text-slate-500 mt-1">Clients pay Rs. ${esc(r.client_rate_now ?? '-')} now for 1 month. Yes changes what the owner gets; then check the client prices.</p>`;
    };
    const box = (r) => `<div class="p-5 flex flex-col lg:flex-row gap-5 justify-between">
      <div class="min-w-0"><b class="text-navy">${esc(r.warehouse_title)}</b><p class="text-xs text-slate-500 mb-2">${esc(r.owner_name)}, ${esc(r.created_at)}</p>${ask(r)}<p class="text-sm text-slate-700 mt-2">Why: ${esc(r.reason_note)}</p></div>
      <div class="shrink-0 flex lg:flex-col gap-2 items-start">${r.status === 'PENDING_REVIEW'
        ? `<button type="button" data-yes="${r.id}" class="${btn} bg-emerald-700 hover:bg-emerald-800 text-white">Yes, approve</button><button type="button" data-no="${r.id}" class="${btn} bg-slate-100 hover:bg-slate-200 text-red-700">No, reject</button>`
        : `<span class="px-2.5 py-1 rounded-lg text-xs font-bold ${r.status === 'APPROVED' ? 'bg-emerald-100 text-emerald-900' : 'bg-red-100 text-red-900'}">${r.status === 'APPROVED' ? 'Approved' : 'Rejected'}</span><span class="text-xs text-slate-500 max-w-[200px]">${esc(r.admin_notes || '')}</span>`}</div></div>`;
    const open = requests.filter((r) => r.status === 'PENDING_REVIEW'), done = requests.filter((r) => r.status !== 'PENDING_REVIEW').slice(0, 50);
    el.innerHTML = card(`${head('Waiting for your answer', 'Owners cannot change their own rent. Nothing changes until you say yes.')}<div class="divide-y divide-slate-100">${open.map(box).join('') || '<p class="p-8 text-center text-slate-500 text-sm">No open requests.</p>'}</div>`)
      + (done.length ? card(`${head('Answered', 'The last 50.')}<div class="divide-y divide-slate-100">${done.map(box).join('')}</div>`) : '');
    const answer = (id, yes) => KFields.ask({ title: yes ? 'Approve this request?' : 'Reject this request?', ok: yes ? 'Approve' : 'Reject',
      fields: [{ name: 'admin_notes', label: 'Message to the owner', type: 'textarea', required: !yes }],
      save: async (v) => { const d = await call(`/api/admin/change-requests/${id}/process`, { status: yes ? 'APPROVED' : 'REJECTED', admin_notes: v.admin_notes || 'Approved.' }); showToast(d.message); loadOwnerRequests(); } });
    el.querySelectorAll('[data-yes]').forEach((b) => { b.onclick = () => answer(b.dataset.yes, true); });
    el.querySelectorAll('[data-no]').forEach((b) => { b.onclick = () => answer(b.dataset.no, false); });
  }

  /* ------------------------------------------------ insurance agencies */
  async function loadAgencies() {
    const el = $('insAgenciesBox');
    let list;
    try { list = (await call('/api/insurance/admin/agencies')).agencies; } catch (e) { el.innerHTML = `<p class="p-5 text-red-700">${esc(e.message)}</p>`; return; }
    el.innerHTML = card(`${head('Insurance agencies', 'Clients choose one. Their request goes straight to the agency by email; the agency sets the price and adds the papers on its own page, without signing in.', `<button type="button" data-new class="${btn} bg-navy text-white">+ Add an agency</button>`)}
      <div class="divide-y divide-slate-100">${list.map((a, i) => `<div class="px-5 py-3 flex flex-wrap items-center justify-between gap-3 ${a.is_active ? '' : 'opacity-60'}"><div><b class="text-navy">${esc(a.name)}</b> <span class="text-amber-700 font-bold text-sm">★ ${Number(a.rating).toFixed(1)}</span>
        ${a.is_default ? '<span class="px-2 py-0.5 rounded bg-slate-200 text-slate-800 text-[11px] font-bold">Suggested first</span>' : ''}${a.is_active ? '' : '<span class="text-xs font-bold text-red-700">Hidden from clients</span>'}
        <p class="text-xs text-slate-500">${esc([a.contact_person, a.phone, a.email].filter(Boolean).join(', '))}. ${a.requests} request${a.requests === 1 ? '' : 's'}</p></div><button type="button" data-edit="${i}" class="${btn} bg-slate-100 hover:bg-slate-200 text-navy">Change</button></div>`).join('')
        || '<p class="p-6 text-sm text-slate-600">No agency yet. Until you add one, insurance requests come to you, as before.</p>'}</div>`);
    const form = (a) => KFields.ask({ title: a ? 'Change the agency' : 'New insurance agency', fields: [
      { name: 'name', label: 'Name', value: a?.name }, { name: 'email', label: 'Email (requests are sent here)', type: 'email', value: a?.email },
      { name: 'contact_person', label: 'Contact person', value: a?.contact_person, required: false }, { name: 'phone', label: 'Phone', value: a?.phone, required: false },
      { name: 'rating', label: 'Stars, 1 to 5', type: 'number', min: 1, max: 5, step: 0.1, value: a?.rating ?? 4 }, { name: 'about', label: 'Short text for clients', type: 'textarea', value: a?.about, required: false },
      { name: 'is_default', label: 'Suggest this agency first', type: 'checkbox', value: a ? a.is_default : !list.length }, { name: 'is_active', label: 'Clients can choose it', type: 'checkbox', value: a ? a.is_active : true }],
    save: async (v) => { const d = await call(`/api/insurance/admin/agencies${a ? `/${a.id}` : ''}`, { ...v, rating: parseFloat(v.rating) }); showToast(d.message); loadAgencies(); } });
    el.querySelector('[data-new]').onclick = () => form(null);
    el.querySelectorAll('[data-edit]').forEach((b) => { b.onclick = () => form(list[+b.dataset.edit]); });
  }
  /** Buttons for one insurance request that an agency handles. */
  const agencyActions = (p) => `${p.agency_link ? `<button type="button" onclick="KAdminExtra.copyAgency('${window.jsArg(p.agency_link)}')" class="px-2.5 py-1 rounded-lg bg-slate-100 text-navy font-bold text-[11px]">Copy the agency's link</button>
    <button type="button" onclick="KAdminExtra.resendAgency(${p.id})" class="px-2.5 py-1 rounded-lg bg-slate-100 text-navy font-bold text-[11px]">Email it again</button>` : ''}
    ${p.whatsapp ? `<a href="${esc(p.whatsapp)}" target="_blank" rel="noopener" class="px-2.5 py-1 rounded-lg bg-emerald-700 text-white font-bold text-[11px]">Send papers on WhatsApp</a>` : ''}
    ${(p.documents || []).map((d) => `<a href="${esc(d.url)}" target="_blank" rel="noopener" class="text-sky-800 underline text-[11px]">${esc(d.name)}</a>`).join(' ')}`;
  async function copyAgency(link) { try { await navigator.clipboard.writeText(link); showToast('Copied. Send it only to this agency: whoever has the link can answer.'); } catch (e) { prompt('Copy this link:', link); } }
  async function resendAgency(id) { try { showToast((await call(`/api/insurance/admin/${id}/resend`, {})).message); } catch (e) { showToast(e.message, true); } }

  /* ------------------------------------------------ freight money */
  const HOW = { CASH: ['Cash to driver', 'bg-amber-100 text-amber-900'], DIGITAL: ['Paid to KTM-WDC', 'bg-emerald-100 text-emerald-900'], CHECKING: ['To be checked', 'bg-sky-100 text-sky-900'], UNPAID: ['Not paid', 'bg-slate-200 text-slate-800'] };
  const COM = { RECEIVED: 'received', DUE: 'due', LATER: 'after the trip' }, PART = { PAID: 'paid out', TO_PAY: 'to pay out', HAS_CASH: 'has the cash', '': '' };
  const led = { start: '', end: '', how: '', q: '' };
  const ledUrl = (x) => `/api/admin/freight-ledger?${new URLSearchParams({ ...led, ...x })}`;
  async function readLedger() {
    const d = await call(ledUrl({})), t = d.total;
    const tile = (l, v, s) => `<div class="bg-white rounded-2xl border border-slate-200 p-4"><p class="text-xs text-slate-500">${l}</p><p class="text-xl font-black text-navy">${v}</p>${s ? `<p class="text-xs text-slate-600">${s}</p>` : ''}</div>`;
    $('ledTiles').innerHTML = tile('Fares', rs(t.fare), `${t.trips} trips`) + tile('Commission due', rs(t.commission_due), `${rs(t.commission_received)} received`) + tile('To pay out to partners', rs(t.payout_to_send), 'Clients paid KTM-WDC')
      + tile('Cash kept by drivers', rs(t.cash), 'The commission is still theirs to pay') + tile('Paid to KTM-WDC', rs(t.digital)) + tile('Not paid yet', rs(t.unpaid));
    $('ledRows').innerHTML = d.trips.map((x) => `<tr><td class="px-4 py-3"><b class="text-navy font-mono">${esc(x.number)}</b><p class="text-slate-500">${esc(x.date)}</p></td>
      <td class="px-4 py-3">${esc(x.client)}<p class="text-slate-500 max-w-[220px] truncate" title="${esc(x.route)}">${esc(x.route)}</p></td><td class="px-4 py-3">${esc(x.partner || x.driver)}<p class="text-slate-500">${esc(x.vehicle)}</p></td>
      <td class="px-4 py-3 text-right font-mono font-bold">${rs(x.fare)}</td><td class="px-4 py-3"><span class="px-2 py-0.5 rounded font-bold whitespace-nowrap ${HOW[x.how][1]}">${HOW[x.how][0]}</span></td>
      <td class="px-4 py-3 text-right font-mono">${rs(x.commission)}<p class="font-sans ${x.commission_state === 'DUE' ? 'text-red-700 font-bold' : 'text-slate-500'}">${COM[x.commission_state]}</p></td>
      <td class="px-4 py-3 text-right font-mono">${rs(x.partner_share)}<p class="font-sans ${x.partner_state === 'TO_PAY' ? 'text-red-700 font-bold' : 'text-slate-500'}">${PART[x.partner_state]}</p></td></tr>`).join('') || '<tr><td colspan="7" class="p-8 text-center text-slate-500">No trips for this choice.</td></tr>';
    $('ledNote').textContent = d.shown < t.trips ? `The list shows the newest ${d.shown} of ${t.trips} trips. The totals and the Excel file have all of them.` : '';
  }
  function loadLedger() {
    const el = $('view-freight-ledger');
    const go = () => readLedger().catch((e) => showToast(e.message, true));
    if (!el.dataset.ready) {
      el.dataset.ready = '1';
      const th = (t, r) => `<th class="px-4 py-3 ${r ? 'text-right' : ''}">${t}</th>`;
      el.innerHTML = `<div class="flex flex-wrap gap-2 items-center"><input type="date" data-l="start" placeholder="From" class="px-3 py-2 rounded-xl border border-slate-300 text-xs bg-white"><input type="date" data-l="end" placeholder="To" class="px-3 py-2 rounded-xl border border-slate-300 text-xs bg-white">
          <select data-l="how" aria-label="How it was paid" class="px-3 py-2 rounded-xl border border-slate-300 text-xs bg-white"><option value="">All payments</option>${Object.entries(HOW).map(([k, v]) => `<option value="${k}">${v[0]}</option>`).join('')}</select>
          <input data-l="q" placeholder="Search trip, client, owner, driver, plate" class="px-3 py-2 rounded-xl border border-slate-300 text-xs w-64"><button type="button" id="ledCsv" class="${btn} bg-navy text-white">Download for Excel</button></div>
        <div id="ledTiles" class="grid grid-cols-2 lg:grid-cols-3 gap-3"></div>
        ${card(`<div class="overflow-x-auto"><table class="w-full text-left text-xs"><thead class="bg-slate-50 text-slate-600 border-b border-slate-200"><tr>${th('Trip')}${th('Client')}${th('Owner or driver')}${th('Fare', 1)}${th('How paid')}${th('Our commission', 1)}${th('Partner gets', 1)}</tr></thead><tbody id="ledRows" class="divide-y divide-slate-100"></tbody></table></div><p id="ledNote" class="p-3 text-xs text-slate-500"></p>`)}`;
      let t; el.querySelectorAll('[data-l]').forEach((i) => i.addEventListener('input', () => { clearTimeout(t); t = setTimeout(() => {
        if (i.dataset.kf && i.value && !KFields.parse(i.value)) return;
        led[i.dataset.l] = i.value.trim(); go(); }, 300); }));
      $('ledCsv').onclick = async () => {
        try {
          const r = await fetch(ledUrl({ export: 'true' }), { headers: getAuthHeaders() });
          if (!r.ok) throw new Error('The file could not be made.');
          const a = document.createElement('a'); a.href = URL.createObjectURL(await r.blob()); a.download = 'freight-ledger.csv'; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
        } catch (e) { showToast(e.message, true); }
      };
    }
    return go();
  }

  /* ------------------------------------------------ the % off suggested for longer leases */
  async function loadDiscount() {
    const el = $('leaseDiscountBox'); let d;
    try { d = await call('/api/admin/lease-discount'); } catch (e) { return; }
    el.innerHTML = `<h4 class="font-bold text-navy text-sm">Suggested rent for longer leases</h4><p class="text-xs text-slate-500 mt-0.5">Owners type the 1-month rent. The system suggests the others this much cheaper.</p>
      <form class="mt-3 flex flex-wrap items-end gap-3">${KEYS.slice(1).map(([k, l]) => `<label class="text-xs font-bold text-slate-700">${l}<span class="flex items-center gap-1 mt-1"><input name="${k}" type="number" step="0.5" min="0" max="50" required value="${d[k]}" class="w-20 px-2 py-2 rounded-lg border border-slate-300 font-mono">% off</span></label>`).join('')}<button class="${btn} bg-navy text-white">Save</button></form>`;
    el.querySelector('form').onsubmit = async (e) => {
      e.preventDefault();
      try { showToast((await call('/api/admin/rate-guidance/lease-discount', Object.fromEntries(KEYS.slice(1).map(([k]) => [k, parseFloat(e.target.elements[k].value)])))).message); } catch (x) { showToast(x.message, true); }
    };
  }

  document.addEventListener('DOMContentLoaded', () => {
    KFields.live(async () => {
      if (document.querySelector('dialog[open]')) return;
      if (currentAdminTab === 'activity') await readActivity();
      else if (currentAdminTab === 'freight-ledger') await readLedger();
    }, 10);
    const count = () => { if (adminTabAllowed('owner-requests')) countRequests().catch(() => {}); };
    setTimeout(count, 1500);
    KFields.live(count, 45);
  });
  window.KAdminExtra = { loadActivity, loadOwnerRequests, loadAgencies, agencyActions, copyAgency, resendAgency, loadLedger, loadDiscount, call };
})();
