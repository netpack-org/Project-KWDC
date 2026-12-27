/**
 * Partner warehouses (website), 2026-12-27.
 * KPartner.show(element): the partner's page (owner portal): buildings, shared zones, own staff.
 * KPartner.report(warehouseId, title): the monthly report, for the partner and the admin.
 */
(function () {
  if (window.KPartner) return;

  const esc = (v) => String(v ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  const n = (v) => Number(v || 0).toLocaleString('en-IN');
  const inp = 'w-full px-3 py-2 rounded-lg border border-slate-300 focus:border-orange-500 outline-none text-sm bg-white';
  const btn = 'px-3 py-2 rounded-lg text-xs font-bold transition';
  const light = `${btn} bg-white border border-slate-300 hover:bg-slate-100 text-slate-900`;
  const dark = `${btn} bg-slate-900 text-white hover:bg-slate-700`;
  let root = null, data = null;

  async function api(method, url, body) {
    const t = localStorage.getItem('kwdc_token') || sessionStorage.getItem('kwdc_token') || localStorage.getItem('kwdc_admin_token');
    const res = await fetch(url, { method, headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest', ...(t ? { Authorization: `Bearer ${t}` } : {}) },
      body: body === undefined ? undefined : JSON.stringify(body) });
    const d = await res.json().catch(() => null);
    if (!res.ok) {
      const m = d && d.detail;
      const field = { full_name: 'Name', email: 'Email', phone_number: 'Mobile number', warehouse_ids: 'Buildings' };
      throw new Error(Array.isArray(m) ? m.map((x) => { const k = (x.loc || []).slice(-1)[0]; return `${field[k] || k}: please check it`; }).join('; ') : m || `Request failed (${res.status})`);
    }
    return d;
  }
  const say = (m, bad) => window.showToast(esc(m), !!bad);
  async function run(b, fn) {
    if (b.disabled) return;
    b.disabled = true;
    try { await fn(); } catch (e) { say(e.message, true); } finally { b.disabled = false; }
  }
  const on = (box, sel, fn) => box.querySelectorAll(sel).forEach((el) => el.addEventListener('click', () => run(el, () => fn(el))));

  function dialog(title, html) {
    const box = document.createElement('dialog');
    box.className = 'rounded-2xl shadow-2xl p-0 w-full max-w-xl text-sm text-slate-800';
    box.innerHTML = `<div class="flex items-center justify-between px-5 py-4 border-b border-slate-100"><h3 class="font-black text-slate-900 text-lg">${esc(title)}</h3>
      <button type="button" data-x aria-label="Close" class="w-8 h-8 rounded-full hover:bg-slate-100 text-slate-500 text-xl leading-none">&times;</button></div><div class="p-5" data-body>${html}</div>`;
    box.addEventListener('close', () => box.remove());
    box.querySelector('[data-x]').addEventListener('click', () => box.close());
    document.body.appendChild(box);
    box.showModal();
    return box;
  }

  function showPassword(d, name) {
    const box = dialog(`Sign-in for ${name}`, `<p class="mb-3">Give this to ${esc(name)} now. It is shown only once.</p>
      <div class="p-4 rounded-xl bg-slate-50 border border-slate-200 font-mono text-sm break-all"><div>Email: <b>${esc(d.email)}</b></div><div>Password: <b>${esc(d.temporary_password)}</b></div></div>
      <p class="text-xs text-slate-500 my-3">They sign in on this website. For the Ops app they use their mobile number and a PIN: press "Set app PIN" next to their name.</p>
      <button type="button" data-copy class="${dark}">Copy</button>`);
    on(box, '[data-copy]', async (el) => { await navigator.clipboard.writeText(`KTM-WDC sign-in\nEmail: ${d.email}\nPassword: ${d.temporary_password}`); el.textContent = 'Copied'; });
  }

  /* ---------------- the partner's page ---------------- */
  async function show(el) {
    root = el;
    if (!data) root.innerHTML = '<p class="text-slate-500 text-sm">Loading...</p>';
    try { data = await api('GET', '/api/partner/overview'); } catch (e) { root.innerHTML = `<p class="text-red-600 text-sm">${esc(e.message)}</p>`; return; }
    render();
  }

  const zoneRow = (w, z) => `<div class="flex flex-wrap items-center justify-between gap-2 py-2 border-t border-slate-100">
    <span><b>Zone ${esc(z.code)}</b>${z.name ? ` – ${esc(z.name)}` : ''}<span class="block text-[11px] text-slate-500">${z.kind === 'FLOOR' ? 'floor area' : 'racks'} · ${n(z.places)} places</span></span>
    <span class="flex items-center gap-2"><span class="px-2 py-0.5 rounded text-[11px] font-bold border ${z.shared ? 'bg-emerald-50 text-emerald-800 border-emerald-200' : 'bg-slate-100 text-slate-700 border-slate-300'}">${z.shared ? 'Shared' : 'Private'}</span>
    <button type="button" data-share="${w.id}|${z.id}|${z.shared ? '' : 1}" class="${light}">${z.shared ? 'Make private' : 'Share with KTM-WDC'}</button></span></div>`;

  const ticks = (name, chosen) => data.warehouses.map((w) => `<label class="flex items-center gap-2 py-1"><input type="checkbox" name="${name}" value="${w.id}" ${chosen.includes(w.id) ? 'checked' : ''}> ${esc(w.title)}</label>`).join('');
  const ticked = (box, name) => [...box.querySelectorAll(`[name="${name}"]:checked`)].map((c) => +c.value);

  function render() {
    const title = (id) => data.warehouses.find((w) => w.id === id)?.title || '';
    root.innerHTML = `
      <section class="bg-white border border-slate-200 rounded-2xl p-5 text-sm"><h3 class="text-base font-bold text-slate-900">My buildings</h3>
        <p class="text-xs text-slate-500 mt-0.5">Your staff run these buildings. KTM-WDC finds the clients, sends the bills and pays you. KTM-WDC leases only the zones you share. Private zones are seen only by you and your staff.</p>
        ${data.warehouses.map((w) => `<div class="mt-4 p-4 rounded-xl border border-slate-200"><div class="flex flex-wrap items-center justify-between gap-2 mb-2"><b class="text-slate-900">${esc(w.title)}</b>
          <span class="flex flex-wrap gap-2">${w.uses_bays ? `<button type="button" data-map="${w.id}" class="${dark}">Layout &amp; map</button>` : ''}<button type="button" data-report="${w.id}" class="${light}">Monthly report</button></span></div>
          ${!w.uses_bays ? '<p class="text-xs text-slate-500">This building has no racks in the system, so there are no zones. It is leased by floor area.</p>'
            : w.zones.map((z) => zoneRow(w, z)).join('') || '<p class="text-xs text-slate-500">No zones yet. Open "Layout &amp; map" and add your first zone. A new zone is private until you share it.</p>'}</div>`).join('')}
      </section>
      <section class="bg-white border border-slate-200 rounded-2xl p-5 text-sm"><h3 class="text-base font-bold text-slate-900">My staff</h3>
        <p class="text-xs text-slate-500 mt-0.5">They check goods in and out, put pallets away and count stock, only in the buildings you tick.</p>
        ${data.staff.map((s) => `<div class="flex flex-wrap items-center justify-between gap-2 py-3 border-t border-slate-100 mt-2"><span class="min-w-0"><b>${esc(s.full_name)}</b>${s.is_active ? '' : ' <span class="px-2 py-0.5 rounded text-[11px] font-bold bg-red-50 text-red-700 border border-red-200">switched off</span>'}
            <span class="block text-[11px] text-slate-500 break-words">${esc(s.phone_number)} · ${esc(s.email)}</span><span class="block text-[11px] text-slate-500">${s.warehouse_ids.map((i) => esc(title(i))).join(', ') || 'No building yet'}</span></span>
          <span class="flex flex-wrap gap-1.5"><button type="button" data-sites="${s.id}" class="${light}">Buildings</button><button type="button" data-pin="${s.id}" class="${light}">${s.has_pin ? 'New app PIN' : 'Set app PIN'}</button>
            <button type="button" data-pass="${s.id}" class="${light}">New password</button><button type="button" data-active="${s.id}" class="${btn} ${s.is_active ? 'text-red-700 hover:bg-red-50' : 'text-emerald-700 hover:bg-emerald-50'}">${s.is_active ? 'Switch off' : 'Switch on'}</button></span></div>`).join('') || '<p class="py-3 text-slate-500">No staff yet.</p>'}
        <form data-new class="mt-4 p-4 rounded-xl border border-slate-200"><b class="text-slate-900">Add a staff member</b><div class="grid sm:grid-cols-3 gap-3 mt-3">
          ${[['full_name', 'Full name', 'text'], ['email', 'Email', 'email'], ['phone_number', 'Mobile number', 'tel']].map(([k, l, t]) => `<div><label class="block text-xs font-bold text-slate-600 mb-1" for="kp_${k}">${l}</label><input id="kp_${k}" name="${k}" type="${t}" required class="${inp}"></div>`).join('')}</div>
          <p class="text-xs font-bold text-slate-600 mt-3">Buildings</p>${ticks('new_sites', data.warehouses.length === 1 ? [data.warehouses[0].id] : [])}
          <button type="submit" class="${btn} bg-orange-600 hover:bg-orange-700 text-white mt-2">Add</button></form></section>`;
    const again = () => show(root);
    const who = (id) => data.staff.find((s) => s.id === +id);
    on(root, '[data-map]', (el) => window.KLayout.open(+el.dataset.map, again));
    on(root, '[data-report]', (el) => report(+el.dataset.report, title(+el.dataset.report)));
    on(root, '[data-share]', async (el) => {
      const [w, z, yes] = el.dataset.share.split('|');
      if (yes && !confirm('Share this zone? KTM-WDC can then lease its places to clients. You cannot take it back while a client leases a place in it.')) return;
      say((await api('POST', `/api/partner/warehouses/${w}/zones/${z}/share`, { shared: !!yes })).message);
      await again();
    });
    on(root, '[data-pin]', async (el) => {
      const s = who(el.dataset.pin), pin = prompt(`New PIN for ${s.full_name} (4 to 6 digits):`, '');
      if (pin) { say((await api('POST', `/api/partner/staff/${s.id}/pin`, { pin })).message); await again(); }
    });
    on(root, '[data-pass]', async (el) => {
      const s = who(el.dataset.pass);
      if (confirm(`Make a new password for ${s.full_name}? The old one stops working.`)) showPassword(await api('POST', `/api/partner/staff/${s.id}/reset-password`), s.full_name);
    });
    on(root, '[data-active]', async (el) => {
      const s = who(el.dataset.active);
      if (s.is_active && !confirm(`Switch off ${s.full_name}? They can no longer sign in.`)) return;
      say((await api('PUT', `/api/partner/staff/${s.id}`, { is_active: !s.is_active })).message);
      await again();
    });
    on(root, '[data-sites]', (el) => {
      const s = who(el.dataset.sites);
      const box = dialog(`Buildings of ${s.full_name}`, `${ticks('sites', s.warehouse_ids)}<button type="button" data-save class="${dark} mt-3">Save</button>`);
      on(box, '[data-save]', async () => { say((await api('PUT', `/api/partner/staff/${s.id}`, { warehouse_ids: ticked(box, 'sites') })).message); box.close(); await again(); });
    });
    const form = root.querySelector('[data-new]');
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      run(form.querySelector('[type=submit]'), async () => {
        const sites = ticked(form, 'new_sites');
        if (!sites.length) throw new Error('Tick at least one building.');
        const p = Object.fromEntries(['full_name', 'email', 'phone_number'].map((k) => [k, form.elements[k].value.trim()]));
        const d = await api('POST', '/api/partner/staff', { ...p, warehouse_ids: sites });
        await again();
        showPassword(d, p.full_name);
      });
    });
  }

  /* ---------------- monthly report ---------------- */
  function report(id, title) {
    const now = new Date(Date.now() + 345 * 60000).toISOString().slice(0, 7);       // the month in Nepal
    const box = dialog(`Monthly report: ${title}`, `<div class="flex flex-wrap items-end gap-2 mb-4"><div><label class="block text-xs font-bold text-slate-600 mb-1" for="kpMonth">Month</label><input id="kpMonth" type="month" max="${now}" value="${now}" class="${inp}"></div>
      <button type="button" data-csv class="${light}">Download (Excel)</button></div><div data-out class="text-slate-500">Loading...</div>`);
    const out = box.querySelector('[data-out]'), month = box.querySelector('#kpMonth');
    let rows = [];
    async function load() {
      const d = await api('GET', `/api/partner/warehouses/${id}/report?month=${encodeURIComponent(month.value)}`);
      const s = d.space_now, m = d.money;
      rows = [['Month', d.month], ['Trucks in', d.goods_in.trucks], ['Units in', d.goods_in.units], ['Trucks out', d.goods_out.trucks], ['Units out', d.goods_out.units],
        ['Stock counts done', d.counts.done], ['Counts that were not equal', d.counts.not_equal], ['Problems reported', d.problems.reported], ['Problems still open', d.problems.open],
        ['Rent collected (Rs, without VAT)', m.rent], ['KTM-WDC commission (Rs)', m.commission], ['Your share (Rs)', m.yours], ['Paid to you (Rs)', m.paid], ['Still to come (Rs)', m.to_come],
        ...(s ? [['Places filled now', `${n(s.filled)} of ${n(s.places)} (${s.percent}%)`], ['Places leased now', n(s.leased)]] : [])];
      out.className = 'text-slate-800';
      out.innerHTML = `<table class="w-full">${rows.slice(1).map(([a, b]) => `<tr class="border-t border-slate-100"><td class="py-1.5">${esc(a)}</td><td class="py-1.5 text-right font-bold">${typeof b === 'number' ? n(b) : esc(b)}</td></tr>`).join('')}</table>
        <b class="block mt-4 text-slate-900">Leases now (${d.leases_now.length})</b>${d.leases_now.map((l) => `<div class="flex justify-between gap-2 py-1.5 border-t border-slate-100"><span>${esc(l.lease)} · ${esc(l.space)}</span><span class="text-slate-600">Rs ${n(l.monthly_rent)}${l.until ? ` · until ${esc(l.until)}` : ''}</span></div>`).join('') || '<p class="text-slate-500">None.</p>'}
        <p class="text-[11px] text-slate-500 mt-3">Client names are not shown.</p>`;
      rows.push([], ['Lease', 'Space', 'Monthly rent (Rs)', 'Until'], ...d.leases_now.map((l) => [l.lease, l.space, l.monthly_rent, l.until || '']));
    }
    const cell = (v) => { let t = String(v ?? ''); if (typeof v === 'string' && /^[=+\-@\t\r]/.test(t)) t = `'${t}`; return `"${t.replace(/"/g, '""')}"`; };
    on(box, '[data-csv]', () => {
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([`\ufeff${[['Warehouse', title], ...rows].map((r) => r.map(cell).join(',')).join('\r\n')}`], { type: 'text/csv' }));
      a.download = `warehouse-${id}-${month.value}.csv`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    });
    month.addEventListener('change', () => month.value && load().catch((e) => say(e.message, true)));
    return load().catch((e) => { out.textContent = e.message; });
  }

  window.KPartner = { show, report };
})();
