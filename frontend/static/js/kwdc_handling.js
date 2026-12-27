/**
 * Loading and unloading charges (website), 2026-12-27.
 * KHandling.prices(el)            owner / admin: price list per warehouse + payments received
 * KHandling.edit(id, title, done) one warehouse's prices
 * KHandling.choice(el, ...)       client forms: warehouse workers or my own workers, with the price
 * KHandling.workers(info)         in-charge: who really did the work (inside the receive / load window)
 * KHandling.collect(passId, done) in-charge: take the payment before the truck leaves
 * KHandling.mine(el, client)      list of charges (client = true: my own charges)
 * KHandling.badge(gatePass)       small mark in gate pass tables
 */
(function () {
  if (window.KHandling) return;

  const esc = (v) => String(v ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  const rs = (v) => 'Rs. ' + Number(v || 0).toLocaleString('en-IN', { maximumFractionDigits: 2 });
  const inp = 'w-full px-3 py-2 rounded-lg border border-slate-300 focus:border-orange-500 outline-none text-sm bg-white';
  const btn = 'px-3 py-2 rounded-lg text-xs font-bold transition disabled:opacity-60';
  const KINDS = [['box', 'One box'], ['pallet', 'One full pallet'], ['container', 'One container']];
  const TYPE = { CARTOON: 'box', PALLET: 'pallet', CONTAINER: 'container' };
  const METHODS = { CASH: 'Cash', ESEWA: 'eSewa', KHALTI: 'Khalti', BANK: 'Bank / QR' };

  async function api(method, url, body) {
    const t = localStorage.getItem('kwdc_token') || sessionStorage.getItem('kwdc_token') || localStorage.getItem('kwdc_admin_token');
    const res = await fetch(url, { method, headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest', ...(t && t !== 'null' ? { Authorization: `Bearer ${t}` } : {}) },
      body: body === undefined ? undefined : JSON.stringify(body) });
    const d = await res.json().catch(() => null);
    if (!res.ok) throw new Error(Array.isArray(d && d.detail) ? 'Please check the numbers: a price is 0 to 1,00,000.' : (d && d.detail) || `Request failed (${res.status})`);
    return d;
  }
  const say = (m, bad) => (window.showToast ? window.showToast(esc(m), !!bad) : alert(m));
  async function run(b, fn) {
    if (b.disabled) return;
    b.disabled = true;
    const err = b.closest('dialog') && b.closest('dialog').querySelector('[data-err]');   // a toast would hide behind the window
    if (err) err.classList.add('hidden');
    try { await fn(); } catch (e) { if (err && err.isConnected) { err.textContent = e.message; err.classList.remove('hidden'); } else say(e.message, true); } finally { b.disabled = false; }
  }

  function dialog(title, html) {
    const box = document.createElement('dialog');
    box.className = 'rounded-2xl shadow-2xl p-0 w-full max-w-md text-sm text-slate-800';
    box.innerHTML = `<div class="flex items-center justify-between px-5 py-4 border-b border-slate-100"><h3 class="font-black text-slate-900 text-lg">${esc(title)}</h3>
      <button type="button" data-x aria-label="Close" class="w-8 h-8 rounded-full hover:bg-slate-100 text-slate-500 text-xl leading-none">&times;</button></div><div class="p-5" data-body>${html}<p data-err role="alert" class="hidden mt-3 p-2 rounded-lg bg-red-50 text-red-800 text-xs font-bold"></p></div>`;
    box.addEventListener('close', () => box.remove());
    box.querySelector('[data-x]').addEventListener('click', () => box.close());
    document.body.appendChild(box);
    box.showModal();
    return box;
  }

  const listed = (rates, side) => KINDS.filter(([k]) => rates[`${side}_${k}`]).map(([k, l]) => `${l.replace('One ', '')} ${rs(rates[`${side}_${k}`])}`).join(' · ');

  /* ================= owner / admin: prices ================= */
  function edit(w, onDone) {
    const r = w.rates || {};
    const cell = (s, k, l) => `<input data-p="${s}_${k}" aria-label="${s === 'in' ? 'Unloading' : 'Loading'}: ${l}" type="number" min="0" max="100000" step="0.5" class="${inp}" placeholder="Free" value="${r[`${s}_${k}`] ?? ''}">`;
    const box = dialog(`Loading prices: ${w.title}`, `
      <p class="text-xs text-slate-600 mb-3">Write your prices in rupees. Leave a box empty if it is free. Clients see these prices before they book a truck.</p>
      <div class="grid grid-cols-3 gap-2 items-center">
        <span></span><b class="text-xs">Unloading (in)</b><b class="text-xs">Loading (out)</b>
        ${KINDS.map(([k, l]) => `<span class="text-xs font-bold">${l}</span>${cell('in', k, l)}${cell('out', k, l)}`).join('')}
      </div>
      <p class="text-xs text-slate-500 mt-3">A full pallet never costs more than its boxes one by one. Trucks already booked keep the old price.</p>
      <button type="button" data-save class="${btn} w-full mt-4 py-3 bg-orange-400 hover:bg-orange-300 text-slate-900">Save prices</button>`);
    const save = box.querySelector('[data-save]');
    save.addEventListener('click', () => run(save, async () => {
      const body = {};
      box.querySelectorAll('[data-p]').forEach((el) => {
        if (el.validity.badInput) throw new Error('Prices must be numbers.');
        body[el.dataset.p] = el.value === '' ? null : Number(el.value);
      });
      const d = await api('PUT', `/api/handling/warehouses/${w.id}/rates`, body);
      box.close(); say(d.message); if (onDone) onDone();
    }));
  }
  async function editById(id, title) {
    try { const d = await api('GET', `/api/handling/warehouses/${id}/rates`); edit({ id, title, rates: d.rates }); } catch (e) { say(e.message, true); }
  }

  const LOOK = { DUE: ['Not paid', 'bg-orange-100 text-orange-900'], PAID: ['Paid', 'bg-emerald-100 text-emerald-800'],
    RETURN_DUE: ['Give money back', 'bg-red-100 text-red-800'], RETURNED: ['Money given back', 'bg-slate-200 text-slate-700'] };
  const mark = (s) => `<span class="px-2 py-0.5 rounded text-[10px] font-bold ${(LOOK[s] || LOOK.RETURNED)[1]}">${(LOOK[s] || [s])[0]}</span>`;
  const listRows = (rows) => rows.map((c) => `
    <div class="py-2.5 flex items-start justify-between gap-3 border-b border-slate-100 text-xs">
      <div><b class="text-slate-900">${c.direction === 'IN' ? 'Unloading' : 'Loading'} · ${esc(c.pass_token)}</b>${c.client_name ? ` · ${esc(c.client_name)}` : ''}
        <div class="text-slate-500">${esc(c.warehouse_title)} · ${esc(c.text)}</div>
        <div class="text-slate-500">${c.paid_at ? `${esc(METHODS[c.method] || '')}${c.reference ? ` (${esc(c.reference)})` : ''} · taken by ${esc(c.collected_by || '-')} · ${esc(c.paid_at)} · receipt ${esc(c.receipt)}` : esc(c.created_at || '')}</div></div>
      <div class="text-right shrink-0"><b class="block text-sm">${rs(c.amount_npr)}</b>${mark(c.status)}</div>
    </div>`).join('');

  async function prices(el) {
    el.innerHTML = '<p class="py-8 text-center text-slate-400 text-sm">Loading...</p>';
    let ws, ch;
    try { [ws, ch] = await Promise.all([api('GET', '/api/handling/warehouses'), api('GET', '/api/handling/charges')]); } catch (e) { el.innerHTML = `<p class="text-red-600 text-sm">${esc(e.message)}</p>`; return; }
    el.innerHTML = `
      <div><h3 class="text-base font-bold text-slate-900">Loading and unloading charges</h3>
        <p class="text-xs text-slate-500 mt-0.5">Set what your workers charge. The client pays your in-charge before the truck leaves. KTM-WDC takes no share of this money.</p></div>
      <div class="grid sm:grid-cols-2 gap-3">${ws.map((w) => `
        <div class="p-4 rounded-xl bg-white border border-slate-200 text-sm">
          <b>${esc(w.title)}</b>
          <div class="text-xs text-slate-600 mt-1">Unloading: ${listed(w.rates, 'in') || 'free'}</div>
          <div class="text-xs text-slate-600">Loading: ${listed(w.rates, 'out') || 'free'}</div>
          <button type="button" data-edit="${w.id}" class="${btn} mt-3 bg-slate-900 text-white hover:bg-slate-700">${w.has_prices ? 'Change prices' : 'Set prices'}</button>
        </div>`).join('') || '<p class="text-sm text-slate-500">You have no warehouse yet.</p>'}</div>
      ${payments(ch)}`;
    el.querySelectorAll('[data-edit]').forEach((b) => b.addEventListener('click', () => edit(ws.find((w) => w.id === +b.dataset.edit), () => prices(el))));
  }
  const payments = (ch, client) => `
      <div class="p-4 rounded-xl bg-white border border-slate-200">
        <div class="flex flex-wrap justify-between gap-2"><b class="text-sm">Loading payments</b><span class="text-xs text-slate-600">${client ? 'You paid' : 'Received'} <b>${rs(ch.paid_npr)}</b> · not paid yet <b>${rs(ch.due_npr)}</b></span></div>
        <div class="mt-1 max-h-[28rem] overflow-y-auto">${listRows(ch.rows) || '<p class="py-6 text-center text-xs text-slate-400">No charges yet.</p>'}</div>
      </div>`;
  async function mine(el, client) {
    try { const ch = await api('GET', '/api/handling/charges'); el.innerHTML = ch.rows.length ? payments(client ? { ...ch, rows: ch.rows.map((r) => ({ ...r, client_name: null })) } : ch, client) : ''; } catch (e) { el.innerHTML = ''; }
  }

  /* ================= client: who loads? ================= */
  /** Draws the choice into `el` when this warehouse has prices. Returns { value(), refresh() }.
   *  goods() gives [{ unit_type, quantity }] so the client sees about how much it will be. */
  function choice(el, warehouseId, side, goods) {
    let d = null, picked = 'WAREHOUSE';
    const word = side === 'in' ? 'unload' : 'load';
    const refresh = () => {
      const t = el.querySelector('[data-about]');
      if (!t) return;
      const sum = goods().reduce((a, g) => a + (d.rates[`${side}_${TYPE[g.unit_type] || 'box'}`] || 0) * (Number(g.quantity) || 0), 0);
      t.textContent = picked === 'OWN' ? 'No charge. Bring enough workers with the truck.'
        : sum ? `About ${rs(sum)}${d.rates[`${side}_pallet`] ? ' or less, if boxes come on full pallets' : ''}. Pay the in-charge before the truck leaves.` : 'You pay the in-charge before the truck leaves. The amount shows here when you enter how many.';
    };
    el.innerHTML = '';
    api('GET', `/api/handling/warehouses/${warehouseId}/rates`).then((r) => {
      if (!(side === 'in' ? r.charges_in : r.charges_out)) return;
      d = r;
      const name = `kh${side}${Math.random().toString(36).slice(2, 7)}`;
      el.innerHTML = `<div class="font-black text-slate-800 mt-1">Who will ${word} the truck?</div>
        <div class="flex flex-wrap gap-2 mt-2">${[['WAREHOUSE', 'Warehouse workers'], ['OWN', 'My own workers']].map(([v, l]) => `
          <label class="flex items-center gap-2 px-3 py-2 rounded-xl border border-slate-300 cursor-pointer"><input type="radio" name="${name}" value="${v}" ${v === picked ? 'checked' : ''}> <span class="font-bold">${l}</span></label>`).join('')}</div>
        <div class="text-xs text-slate-500 mt-1">Price: ${listed(d.rates, side)}</div>
        <div data-about class="mt-2 p-2 rounded-lg bg-sky-50 text-sky-900 text-xs font-bold"></div>`;
      el.querySelectorAll('input[type=radio]').forEach((i) => i.addEventListener('change', () => { picked = i.value; refresh(); }));
      refresh();
    }).catch(() => {});
    return { value: () => (d ? picked : undefined), refresh };
  }

  /* ================= in-charge ================= */
  const info = (passId) => api('GET', `/api/handling/passes/${passId}`);
  /** Radio buttons for the receive / load window; empty when this warehouse asks nothing. */
  function workers(h, inward) {
    if (!h || !h.charges || (h.charge && h.charge.status !== 'DUE')) return '';
    return `<div class="mt-4 p-3 rounded-xl border border-slate-200"><b>Who ${inward ? 'unloaded' : 'loaded'} the truck?</b>
      <div class="flex flex-wrap gap-3 mt-2">${[['WAREHOUSE', 'Our workers (charged)'], ['OWN', "Client's own workers (free)"]].map(([v, l]) => `
        <label class="flex items-center gap-2 cursor-pointer"><input type="radio" name="khWorker" value="${v}" ${h.handling_by === v ? 'checked' : ''}> ${l}</label>`).join('')}</div>
      <div class="text-xs text-slate-500 mt-1">${h.handling_by ? `The client chose ${h.handling_by === 'WAREHOUSE' ? 'our workers' : 'their own workers'}. Change it only if something else happened.` : 'The client did not choose. Pick who really did it.'}</div></div>`;
  }
  /** What to send with "Finish"; stops when nobody said who did the work. */
  function workerOf(box, h) {
    if (!workers(h)) return undefined;
    const r = box.querySelector('input[name=khWorker]:checked');
    if (!r) throw new Error('First choose who did the work.');
    return r.value;
  }

  async function collect(passId, onDone) {
    let d;
    try { d = await info(passId); } catch (e) { say(e.message, true); return; }
    const c = d.charge;
    if (!c || c.status === 'PAID' || c.status === 'RETURNED') { say(c ? 'Already settled.' : 'Nothing to pay for this truck.'); if (onDone) onDone(); return; }
    if (c.status === 'RETURN_DUE') {
      if (!confirm(`This truck was refused after ${rs(c.amount_npr)} was paid. Did you give the money back to the client?`)) return;
      try { say((await api('POST', `/api/handling/passes/${passId}/give-back`)).message); if (onDone) onDone(); } catch (e) { say(e.message, true); }
      return;
    }
    const box = dialog(`Take payment: ${d.pass_token}`, `
      <div class="text-center"><div class="text-4xl font-black text-slate-900">${rs(c.amount_npr)}</div>
        <div class="text-xs text-slate-500 mt-1">${c.direction === 'IN' ? 'Unloading' : 'Loading'}: ${esc(c.text)}</div>
        <div class="text-xs text-slate-500">${esc(c.client_name || '')} · truck ${esc(c.vehicle_plate || '-')}</div></div>
      <div class="grid grid-cols-2 gap-2 mt-4">${Object.entries(METHODS).map(([v, l], i) => `
        <label class="flex items-center gap-2 px-3 py-2 rounded-xl border border-slate-300 cursor-pointer"><input type="radio" name="khPay" value="${v}" ${i ? '' : 'checked'}> <b>${l}</b></label>`).join('')}</div>
      <input data-ref class="${inp} mt-3 hidden" placeholder="Payment reference from the client's phone *">
      <button type="button" data-paid class="${btn} w-full mt-4 py-3 bg-emerald-600 hover:bg-emerald-700 text-white">I received ${rs(c.amount_npr)}</button>
      <button type="button" data-own class="${btn} w-full mt-2 bg-white border border-slate-300 text-slate-800">The client's own workers did it: no charge</button>`);
    const ref = box.querySelector('[data-ref]');
    const how = () => box.querySelector('input[name=khPay]:checked').value;
    box.querySelectorAll('input[name=khPay]').forEach((i) => i.addEventListener('change', () => ref.classList.toggle('hidden', how() === 'CASH')));
    const paid = box.querySelector('[data-paid]'), own = box.querySelector('[data-own]');
    paid.addEventListener('click', () => run(paid, async () => {
      const r = await api('POST', `/api/handling/passes/${passId}/pay`, { method: how(), reference: how() === 'CASH' ? undefined : ref.value.trim() });
      box.close(); say(r.message); if (onDone) onDone();
    }));
    own.addEventListener('click', () => run(own, async () => {
      if (!confirm('Remove the charge? The client is told that their own workers did the work.')) return;
      const r = await api('POST', `/api/handling/passes/${passId}/worker`, { handling_by: 'OWN' });
      box.close(); say(r.message); if (onDone) onDone();
    }));
  }

  const badge = (g) => (g.handling ? `<div class="mt-1 text-[10px]"><b>${rs(g.handling.amount_npr)}</b> ${mark(g.handling.status)}</div>` : '');

  window.KHandling = { prices, edit: editById, choice, info, workers, workerOf, collect, mine, badge };
})();
