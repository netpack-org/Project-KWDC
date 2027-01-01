/**
 * KTM-WDC stock flow (website), 2026-12-12.
 * One "Send goods in" form (stock + gate pass together), one "Send goods out" form, item journey with insurance,
 * delete before the truck arrives, "Report a problem", in-charge Receive / Load (scan or type sticker codes,
 * count lots, finish loading), admin problems + stock health. Used by the client, in-charge and admin pages.
 */
(function () {
  if (window.KStock) return;

  const esc = (v) => String(v ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  const money = (n) => 'Rs. ' + Number(n || 0).toLocaleString('en-IN', { maximumFractionDigits: 0 });
  const int = (v) => { const n = parseInt(String(v || '').replace(/,/g, ''), 10); return Number.isFinite(n) ? n : 0; };
  const num = (v) => { const n = parseFloat(String(v || '').replace(/,/g, '')); return Number.isFinite(n) ? n : 0; };

  function headers() {
    const t = localStorage.getItem('kwdc_token') || sessionStorage.getItem('kwdc_token');
    const ok = t && t !== 'null' && t !== 'undefined';
    return { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest', ...(ok ? { Authorization: `Bearer ${t}` } : {}) };
  }
  async function api(method, url, body) {
    const res = await fetch(url, { method, headers: headers(), body: body === undefined ? undefined : JSON.stringify(body) });
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (!res.ok) {
      let msg = data && data.detail;
      if (Array.isArray(msg)) msg = msg.map((d) => d.msg || JSON.stringify(d)).join('; ');
      throw new Error(msg || `Request failed (${res.status})`);
    }
    return data;
  }
  function toast(msg, bad) {
    if (typeof window.showToast === 'function') return window.showToast(msg, !!bad);
    alert(msg);
  }

  /* ---------- one modal at a time ---------- */
  let modal = null;
  function open(title, html, wide) {
    close();
    modal = document.createElement('div');
    modal.className = 'fixed inset-0 z-[90] bg-slate-900/60 flex items-start justify-center overflow-y-auto p-4';
    modal.innerHTML = `
      <div class="bg-white rounded-2xl shadow-2xl w-full ${wide ? 'max-w-3xl' : 'max-w-xl'} my-8">
        <div class="flex items-center justify-between px-5 py-4 border-b border-slate-100">
          <h3 class="font-black text-slate-900 text-lg">${esc(title)}</h3>
          <button type="button" data-x class="w-8 h-8 rounded-full hover:bg-slate-100 text-slate-500 text-xl leading-none">&times;</button>
        </div>
        <div class="p-5 text-sm" data-body>${html}</div>
      </div>`;
    modal.addEventListener('click', (e) => { if (e.target === modal || e.target.hasAttribute('data-x')) close(); });
    document.body.appendChild(modal);
    return modal.querySelector('[data-body]');
  }
  function close() { if (modal) { modal.remove(); modal = null; } }

  /** One click = one action: the button is locked and shows "Please wait..." until the request ends. */
  async function busy(btn, fn) {
    if (!btn || btn.dataset.busy === '1') return;
    btn.dataset.busy = '1';
    const old = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = 'Please wait...';
    btn.classList.add('opacity-60');
    try { await fn(); } catch (e) { toast(e.message, true); } finally {
      if (document.body.contains(btn)) { btn.disabled = false; btn.innerHTML = old; btn.classList.remove('opacity-60'); delete btn.dataset.busy; }
    }
  }

  const inputCls = 'w-full px-3 py-2 rounded-lg border border-slate-300 focus:border-orange-500 focus:ring-2 focus:ring-orange-200 outline-none';
  const btnCls = 'px-4 py-2 rounded-xl font-bold text-sm transition';
  const label = (t) => `<label class="block text-xs font-bold text-slate-600 mb-1">${esc(t)}</label>`;
  const STEPS = [['EXPECTED', 'Registered'], ['ON_TRUCK', 'On truck'], ['IN_STORAGE', 'In storage'], ['ON_HOLD', 'On hold'], ['GONE_OUT', 'Gone out']];
  const INS = { INSURED: 'bg-emerald-100 text-emerald-800', PARTLY: 'bg-orange-100 text-orange-900', NOT_INSURED: 'bg-red-100 text-red-800',
    LAPSED: 'bg-red-100 text-red-800', AFTER_CHECKIN: 'bg-sky-100 text-sky-800', NO_VALUE: 'bg-orange-100 text-orange-900' };
  const TRUCKS = [['TWO_WHEELER', 'Bike'], ['THREE_WHEELER', 'Tempo'], ['MINI_TRUCK', 'Mini truck'], ['MEDIUM_PICKUP', 'Pickup'], ['SIX_WHEELER', '6-wheeler'], ['TEN_WHEELER', '10-wheeler']];

  function stageOf(it) {
    if (it.reserved_quantity) return 'ON_HOLD';
    if (it.available_quantity) return 'IN_STORAGE';
    if (it.expected_quantity && it.has_active_lock) return 'ON_TRUCK';
    if (it.expected_quantity) return 'EXPECTED';
    return it.dispatched_quantity ? 'GONE_OUT' : 'EXPECTED';
  }
  function journeyBar(at) {
    const idx = STEPS.findIndex(([k]) => k === at);
    return `<div class="flex gap-1 my-1.5 min-w-[220px]">${STEPS.map(([k, l], i) => `
      <div class="flex-1"><div class="h-1.5 rounded ${i < idx ? 'bg-emerald-500' : i === idx ? 'bg-orange-500' : 'bg-slate-200'}"></div>
      <div class="text-[9px] mt-0.5 ${i === idx ? 'font-black text-slate-900' : 'text-slate-400'}">${l}</div></div>`).join('')}</div>`;
  }
  function insBadge(ins) {
    if (!ins || !ins.label || ins.label === '-') return '';
    return `<span class="inline-block px-2 py-0.5 rounded-full text-[10px] font-black ${INS[ins.state] || 'bg-slate-100 text-slate-700'}">🛡 ${esc(ins.label)}</span>`;
  }

  /* ================= client: 1 Register stock > 2 Insurance > 3 Send goods in ================= */
  const bookingSelect = (bookings, whId) => `<select data-bk class="${inputCls}">${bookings.map((b, i) => `<option value="${b.booking_id}" data-wh="${b.warehouse_id}" ${whId && b.warehouse_id === whId && bookings.findIndex((x) => x.warehouse_id === whId) === i ? 'selected' : ''}>${esc(b.warehouse_title)}</option>`).join('')}</select>`;
  const PACKS = [['CARTOON', 'Box', 'boxes'], ['PALLET', 'Pallet', 'pallets'], ['CONTAINER', 'Container', 'containers']];
  const packOf = (l) => PACKS.find((p) => p[0] === l.unit_type);
  let goInsurance = null;   // the page says how to open its insurance form: (warehouseId) => void

  async function openRegister(onDone, whId) {
    const body = open('Register stock', '<p class="text-slate-500">Loading...</p>', true);
    let inv;
    try { inv = await api('GET', '/api/warehouses/my-inventory'); } catch (e) { body.innerHTML = `<p class="text-red-600">${esc(e.message)}</p>`; return; }
    const bookings = inv.active_bookings || [];
    if (!bookings.length) { body.innerHTML = '<p class="text-orange-700 font-bold">You need an active warehouse booking first.</p>'; return; }
    const lines = [{}];
    body.innerHTML = `
      <div class="grid gap-3">
        <p class="text-xs text-slate-500">Write what you want to store. No truck is needed yet, and the stickers are made at once. You can delete an entry until its truck arrives.</p>
        <div>${label('Into which warehouse?')}${bookingSelect(bookings, whId)}</div>
        <div data-lines class="grid gap-2"></div>
        <button type="button" data-add class="${btnCls} bg-slate-100 hover:bg-slate-200 text-slate-800">+ Add another item</button>
        <div data-total class="text-xs text-slate-500"></div>
        <button type="button" data-go class="${btnCls} bg-orange-400 hover:bg-orange-300 text-slate-900 text-base py-3">Register stock</button>
      </div>`;
    const linesEl = body.querySelector('[data-lines]');
    const drawLines = () => {
      linesEl.innerHTML = lines.map((l, i) => `
        <div class="p-3 rounded-xl border border-slate-200 bg-slate-50 grid gap-2" data-line="${i}">
          <div class="flex justify-between items-center"><span class="font-bold">Item ${i + 1}</span>${lines.length > 1 ? `<button type="button" data-rm="${i}" class="text-xs text-red-600 font-bold">Remove</button>` : ''}</div>
          <input data-f="item_name" class="${inputCls}" placeholder="Item name, e.g. Wai Wai noodles" value="${esc(l.item_name || '')}">
          <div>${label('How is it packed?')}<div class="grid grid-cols-3 gap-2">${PACKS.map(([v, one]) => `<button type="button" data-pack="${v}" aria-pressed="${l.unit_type === v}" class="px-2 py-2.5 rounded-xl border text-xs font-bold ${l.unit_type === v ? 'border-slate-900 bg-slate-900 text-white' : 'border-slate-300 bg-white text-slate-700'}">${one}</button>`).join('')}</div></div>
          ${l.unit_type ? `<div class="grid grid-cols-2 gap-2">
            <div>${label(`How many ${packOf(l)[2]}?`)}<input data-f="quantity" class="${inputCls}" type="number" min="1" value="${esc(l.quantity || '')}"></div>
            <div>${label(`Value of one ${packOf(l)[1].toLowerCase()} (Rs.)`)}<input data-f="unit_value_npr" class="${inputCls}" type="number" min="1" value="${esc(l.unit_value_npr || '')}"></div>
          </div>
          <div>
            <select data-f="qr_mode" class="${inputCls}"><option value="BOX" ${l.qr_mode !== 'LOT' ? 'selected' : ''}>Sticker on every ${packOf(l)[1].toLowerCase()}</option><option value="LOT" ${l.qr_mode === 'LOT' ? 'selected' : ''}>One QR for the lot (sacks, bags)</option></select>
          </div>` : ''}
        </div>`).join('');
      linesEl.querySelectorAll('[data-f]').forEach((el) => el.addEventListener('input', () => {
        const i = +el.closest('[data-line]').dataset.line; lines[i][el.dataset.f] = el.value; showTotal();
      }));
      linesEl.querySelectorAll('[data-pack]').forEach((b) => b.addEventListener('click', () => { lines[+b.closest('[data-line]').dataset.line].unit_type = b.dataset.pack; drawLines(); }));
      linesEl.querySelectorAll('[data-rm]').forEach((b) => b.addEventListener('click', () => { lines.splice(+b.dataset.rm, 1); drawLines(); showTotal(); }));
    };
    const showTotal = () => {
      const t = lines.reduce((a, l) => a + int(l.quantity) * num(l.unit_value_npr), 0);
      body.querySelector('[data-total]').textContent = t ? `Total value ${money(t)}` : '';
    };
    body.querySelector('[data-add]').addEventListener('click', () => { lines.push({}); drawLines(); });
    drawLines();
    const goBtn = body.querySelector('[data-go]');
    goBtn.addEventListener('click', () => busy(goBtn, async () => {
      const items = lines.filter((l) => (l.item_name || '').trim() || l.quantity);
      if (!items.length) throw new Error('Add at least one item.');
      if (items.some((l) => !l.unit_type)) throw new Error('Choose box, pallet or container for every item.');
      if (items.some((l) => !(l.item_name || '').trim() || !int(l.quantity) || !num(l.unit_value_npr))) throw new Error('Every item needs a name, a quantity and the value of one unit (for insurance).');
      const opt = body.querySelector('[data-bk]').selectedOptions[0];
      const r = await api('POST', '/api/warehouses/stock/register', {
        warehouse_id: +opt.dataset.wh, booking_id: +opt.value,
        items: items.map((l) => ({ item_name: l.item_name.trim(), quantity: int(l.quantity), unit_value_npr: num(l.unit_value_npr), unit_type: l.unit_type, qr_mode: l.qr_mode || 'BOX' })),
      });
      if (onDone) onDone();
      const insureFirst = r.next === 'INSURANCE' && goInsurance;
      doneScreen(r, onDone, 'Registered', [
        ...(insureFirst ? [['Next: insurance', () => { close(); goInsurance(r.warehouse_id); }]] : []),
        ...(r.insurance_required ? [] : [['Next: send goods in', () => openSendIn(onDone, r.warehouse_id)]]),
      ]);
    }));
  }

  /** The three connected buttons at the top of the client's stock pages. */
  async function renderSteps(el, onDone) {
    let list;
    try { list = (await api('GET', '/api/warehouses/stock/registered')).warehouses; } catch (e) { el.innerHTML = `<p class="text-xs text-red-600">${esc(e.message)}</p>`; return; }
    const count = list.reduce((a, w) => a + w.items.length, 0);
    const value = list.reduce((a, w) => a + w.registered_value_npr, 0);
    const short = list.find((w) => w.insurance.needs_first_insurance_request) || list.find((w) => w.suggested_cover.needed);
    const must = !!(short && short.insurance.needs_first_insurance_request);
    const step = (n, title, note, state) => `
      <button type="button" data-step="${n}" class="text-left p-3 rounded-xl border-2 flex items-center gap-2.5 transition hover:shadow ${state === 'todo' ? 'border-orange-400 bg-orange-50' : state === 'done' ? 'border-emerald-300 bg-emerald-50' : 'border-slate-200 bg-white'}">
        <span class="w-7 h-7 rounded-full ${state === 'done' ? 'bg-emerald-600' : 'bg-slate-900'} text-white font-bold grid place-items-center text-xs shrink-0">${state === 'done' ? '✓' : n}</span>
        <span><b class="block text-slate-900">${title}</b><span class="block text-[11px] text-slate-600">${esc(note)}</span></span>
      </button>`;
    el.innerHTML = step(1, 'Register stock', count ? `${count} registered · ${money(value)}` : 'Write what you want to store', count ? 'done' : 'todo')
      + step(2, 'Insurance', !count ? 'The amount is worked out from your registered stock' : must ? 'Needed before your first goods come in' : short ? 'Your cover is lower than your stock' : 'Your stock is covered', !count ? 'idle' : short ? 'todo' : 'done')
      + step(3, 'Send goods in', count ? 'Choose the registered goods and the truck' : 'Register stock first', count && !must ? 'todo' : 'idle');
    el.querySelector('[data-step="1"]').addEventListener('click', () => openRegister(onDone));
    el.querySelector('[data-step="2"]').addEventListener('click', () => goInsurance && goInsurance((short || list[0] || {}).warehouse_id));
    el.querySelector('[data-step="3"]').addEventListener('click', () => openSendIn(onDone, list[0] && list[0].warehouse_id));
  }

  async function openSendIn(onDone, whId) {
    const body = open('Send goods in', '<p class="text-slate-500">Loading...</p>', true);
    let inv;
    let waiting;
    try {
      [inv, waiting] = await Promise.all([api('GET', '/api/warehouses/my-inventory'), api('GET', '/api/warehouses/stock/registered')]);
    } catch (e) { body.innerHTML = `<p class="text-red-600">${esc(e.message)}</p>`; return; }
    const bookings = inv.active_bookings || [];
    if (!bookings.length) { body.innerHTML = '<p class="text-orange-700 font-bold">You need an active warehouse booking first.</p>'; return; }
    const off = {};   // everything registered goes, unless it is unticked
    const draw = () => {
      body.innerHTML = `
        <div class="grid gap-3">
          <div>${label('Into which warehouse?')}${bookingSelect(bookings, whId)}</div>
          <div data-cover class="text-xs"></div>
          <div class="font-black text-slate-800 mt-1">What is coming?</div>
          <div data-lines class="grid gap-2"></div>
          <button type="button" data-add class="${btnCls} bg-slate-100 hover:bg-slate-200 text-slate-800">+ Register more stock</button>
          <div data-total class="text-xs text-slate-500"></div>
          <div class="font-black text-slate-800 mt-1">Which truck?</div>
          <div class="flex flex-wrap gap-2" data-modes>
            ${[['OWN', 'My own truck'], ['KTM', 'KTM-WDC truck'], ['ASSIST', 'Ask the in-charge']].map(([v, l], i) => `
              <label class="flex items-center gap-2 px-3 py-2 rounded-xl border border-slate-300 cursor-pointer"><input type="radio" name="ksMode" value="${v}" ${i === 0 ? 'checked' : ''}> <span class="font-bold">${l}</span></label>`).join('')}
          </div>
          <div data-truck class="grid gap-2"></div>
          <div class="p-3 rounded-xl border border-slate-200"><div class="font-black text-slate-800">Invoice (bill) of the goods *</div>
            <p class="text-xs text-slate-500 mb-2">A photo or PDF. Goods cannot come in without it.</p><div data-bill></div></div>
          <div data-handling></div>
          <button type="button" data-go class="${btnCls} bg-orange-400 hover:bg-orange-300 text-slate-900 text-base py-3">Make gate pass + stickers</button>
        </div>`;
      const linesEl = body.querySelector('[data-lines]');
      const bkSel = body.querySelector('[data-bk]');
      const ready = () => {
        const wh = +bkSel.selectedOptions[0].dataset.wh;
        return (waiting.warehouses.find((w) => w.warehouse_id === wh) || { items: [] }).items;
      };
      const picked = () => ready().filter((x) => !off[x.stock_item_id]);
      const showTotal = () => {
        const t = picked().reduce((a, x) => a + x.value_npr, 0);
        body.querySelector('[data-total]').textContent = t ? `Total value ${money(t)}` : '';
        if (hand) hand.refresh();
        if (load) load.refresh();
      };
      const handEl = body.querySelector('[data-handling]');
      const bill = KFields.files(body.querySelector('[data-bill]'), { label: 'Add photo or PDF', category: 'INVOICE_PACKING_LIST' });
      let from = null;        // the pickup place on the map
      let load = null;        // weight and truck size, only for a KTM-WDC truck
      let hand = null;
      const drawHandling = () => { hand = KHandling.choice(handEl, +bkSel.selectedOptions[0].dataset.wh, 'in', picked); };
      const drawLines = () => {
        const list = ready();
        linesEl.innerHTML = list.length ? list.map((x) => `
          <label class="flex items-center gap-3 p-3 rounded-xl border border-slate-200 bg-slate-50 cursor-pointer">
            <input type="checkbox" data-pick="${x.stock_item_id}" ${off[x.stock_item_id] ? '' : 'checked'} class="w-4 h-4">
            <span class="flex-1"><b>${esc(x.item_name)}</b> <span class="block text-xs text-slate-500">${esc(x.sku_code)} · ${money(x.value_npr)}</span></span>
            <b>${x.quantity}</b>
          </label>`).join('') : '<p class="p-3 rounded-xl bg-orange-50 text-orange-900 font-bold">Nothing registered for this warehouse yet. Register stock first.</p>';
        linesEl.querySelectorAll('[data-pick]').forEach((el) => el.addEventListener('change', () => { off[+el.dataset.pick] = !el.checked; showTotal(); }));
        showTotal();
      };
      const truckEl = body.querySelector('[data-truck]');
      const goBtn = body.querySelector('[data-go]');
      const drawTruck = () => {
        const m = body.querySelector('input[name=ksMode]:checked').value;
        handEl.classList.toggle('hidden', m === 'ASSIST');   // the in-charge arranges it and settles who unloads
        goBtn.textContent = m === 'OWN' ? 'Make gate pass + stickers' : m === 'KTM' ? 'Next: estimated fare' : 'Send to the in-charge';
        load = null;
        truckEl.innerHTML = m === 'OWN' ? `
          <div class="grid grid-cols-2 gap-2"><input data-t="vehicle_plate" class="${inputCls}" placeholder="Truck number *"><input data-t="driver_phone" inputmode="tel" class="${inputCls}" placeholder="Driver mobile *"></div>
          <div class="grid grid-cols-2 gap-2"><input data-t="driver_name" class="${inputCls}" placeholder="Driver name (optional)"><input data-t="arriving" class="${inputCls}" placeholder="Arriving, e.g. Today 2-4 pm"></div>`
          : m === 'KTM' ? `
          <div class="flex gap-2"><input data-t="pickup_address" class="${inputCls}" placeholder="Pick up from (address) *"><button type="button" data-map class="${btnCls} bg-slate-100 hover:bg-slate-200 text-slate-800 whitespace-nowrap">${from ? '✓ On the map' : 'Show on map'}</button></div>
          <div class="grid grid-cols-3 gap-2"><input data-t="pickup_phone" class="${inputCls}" placeholder="Phone at pickup">
            <select data-t="truck" class="${inputCls}">${TRUCKS.map(([v, l]) => `<option value="${v}" ${v === 'MINI_TRUCK' ? 'selected' : ''}>${l}</option>`).join('')}</select>
            <input data-t="distance" type="number" class="${inputCls}" placeholder="Distance km"></div>
          <p class="text-xs text-slate-500">Next you see the estimated fare. Then owners and drivers with a matching vehicle can accept your job.</p>`
          : `
          <p class="text-xs text-slate-500">No time? The in-charge arranges it with your supplier and makes the gate pass. Stickers are ready now.</p>
          <div class="grid grid-cols-2 gap-2"><input data-t="supplier_name" class="${inputCls}" placeholder="Supplier name"><input data-t="supplier_phone" class="${inputCls}" placeholder="Supplier phone"></div>
          <div class="grid grid-cols-2 gap-2"><input data-t="supplier_address" class="${inputCls}" placeholder="Supplier address"><input data-t="expected_date" type="date" data-min="today" placeholder="Expected date" class="${inputCls}"></div>
          <textarea data-t="notes" class="${inputCls}" placeholder="Note for the in-charge"></textarea>`;
        const mapBtn = truckEl.querySelector('[data-map]');
        if (mapBtn) mapBtn.addEventListener('click', () => busy(mapBtn, async () => {
          const p = await KFields.pickMap({ point: from, near: truckEl.querySelector('[data-t=pickup_address]').value, title: 'Where should the truck pick up?' });
          if (p) from = p;
        }).then(() => { mapBtn.textContent = from ? '✓ On the map' : 'Show on map'; }));
        if (m === 'KTM') load = LoadPicker.attach({ select: truckEl.querySelector('[data-t=truck]'), guess: () => LoadVehicle.estimateItems(picked().map((x) => ({ name: x.item_name, quantity: x.quantity, unit_type: x.unit_type }))) });
      };
      const coverEl = body.querySelector('[data-cover]');
      const loadCover = async () => {
        const wh = bkSel.selectedOptions[0].dataset.wh;
        coverEl.innerHTML = '';
        try {
          const c = await api('GET', `/api/insurance/cover-status?warehouse_id=${wh}`);
          if (c.needs_first_insurance_request) {
            coverEl.innerHTML = '<div class="p-3 rounded-xl bg-red-50 text-red-800 font-bold">Stock insurance is needed before your first goods come into this warehouse. Send an insurance request first (you can pay later).' + (goInsurance ? '<br><button type="button" data-ins class="mt-2 px-3 py-1.5 rounded-lg bg-red-700 text-white">Request insurance</button>' : '') + '</div>';
            const insBtn = coverEl.querySelector('[data-ins]');
            if (insBtn) insBtn.addEventListener('click', () => { close(); goInsurance(+wh); });
            goBtn.disabled = true; goBtn.classList.add('opacity-50');
          } else {
            goBtn.disabled = false; goBtn.classList.remove('opacity-50');
            coverEl.innerHTML = c.has_insurance_request ? `<span class="text-slate-600">Insured: <b>${money(c.covered_value_npr)}</b> · in storage now ${money(c.stored_value_npr)}</span>` : '';
            if (c.warning) coverEl.innerHTML += `<div class="mt-1 p-2 rounded-lg bg-orange-50 text-orange-900">${esc(c.warning)}</div>`;
          }
        } catch (e) { /* cover check is advice only */ }
      };
      bkSel.addEventListener('change', () => { loadCover(); drawLines(); drawHandling(); });
      body.querySelector('[data-add]').addEventListener('click', () => openRegister(onDone, +bkSel.selectedOptions[0].dataset.wh));
      body.querySelectorAll('input[name=ksMode]').forEach((r) => r.addEventListener('change', drawTruck));
      drawHandling(); drawLines(); drawTruck(); loadCover();

      goBtn.addEventListener('click', () => busy(goBtn, async () => {
        const items = picked();
        if (!items.length) throw new Error('Tick at least one registered item.');
        const m = body.querySelector('input[name=ksMode]:checked').value;
        const tv = {};
        truckEl.querySelectorAll('[data-t]').forEach((el) => { tv[el.dataset.t] = el.value.trim(); });
        if (m === 'OWN' && (!tv.vehicle_plate || (tv.driver_phone || '').replace(/\D/g, '').length < 7)) throw new Error("Enter the truck number and the driver's mobile number.");
        if (m === 'KTM' && !tv.pickup_address) throw new Error('Where should the truck pick up the goods?');
        if (bill.busy()) throw new Error('The invoice is still uploading. Please wait a moment.');
        if (!bill.urls().length) throw new Error('Add a photo or PDF of the invoice. Goods cannot come in without it.');
        const opt = bkSel.selectedOptions[0];
        const r = await api('POST', '/api/warehouses/send-in', {
          warehouse_id: +opt.dataset.wh, booking_id: +opt.value,
          items: items.map((x) => ({ stock_item_id: x.stock_item_id, use_registered: true, quantity: x.quantity })),
          handling_by: m === 'ASSIST' ? undefined : hand.value(),
          truck: { mode: m, invoice_urls: bill.urls(), vehicle_plate: tv.vehicle_plate || undefined, driver_name: tv.driver_name || undefined, driver_phone: tv.driver_phone || undefined,
            arriving: tv.arriving || undefined, supplier_name: tv.supplier_name || undefined, supplier_phone: tv.supplier_phone || undefined,
            supplier_address: tv.supplier_address || undefined, expected_date: tv.expected_date || undefined, notes: tv.notes || undefined },
        });
        if (onDone) onDone();
        if (r.next && r.next.pick_vehicle) {
          const user = JSON.parse(localStorage.getItem('kwdc_user') || '{}');
          requestTruck({
            movement_type: 'DIRECT_HAUL', warehouse_id: +opt.dataset.wh, cargo_description: r.next.cargo_description, required_vehicle_category: tv.truck || 'MINI_TRUCK',
            pickup_address: tv.pickup_address, pickup_lat: from ? from.lat : undefined, pickup_lng: from ? from.lng : undefined, pickup_contact_name: user.full_name || 'Client', pickup_contact_phone: tv.pickup_phone || user.phone_number || '-',
            destination_address: r.next.destination_address, dest_lat: r.next.dest_lat || undefined, dest_lng: r.next.dest_lng || undefined,
            consignee_name: 'Warehouse in-charge', consignee_phone: user.phone_number || '-', estimated_distance_km: num(tv.distance) || undefined,
            cargo_weight_kg: (load && load.kg()) || r.next.cargo_weight_kg,
          }, r.next.gate_pass_id, r.message, onDone);
          return;
        }
        doneScreen(r, onDone);
      }));
    };
    draw();
  }

  function doneScreen(r, onDone, title, next) {
    const body = open(title || 'Done', '');
    body.innerHTML = `
      <div class="p-4 rounded-xl bg-emerald-50 text-emerald-900 font-bold mb-3">${esc(r.message)}</div>
      ${r.insurance_warning ? `<div class="p-3 rounded-xl bg-orange-50 text-orange-900 mb-3">${esc(r.insurance_warning)}</div>` : ''}
      <div class="grid gap-2">${(r.items || []).map((it) => `
        <div class="flex items-center justify-between p-3 rounded-xl border border-slate-200">
          <div><b>${esc(it.item_name)}</b> <span class="text-slate-500">· ${it.quantity} · ${it.qr_mode === 'LOT' ? 'one QR for the lot' : 'sticker on every box'}</span></div>
          <button type="button" data-stk="${it.stock_item_id}" class="${btnCls} bg-purple-50 text-purple-800 border border-purple-200">⬇ Stickers PDF</button>
        </div>`).join('')}</div>
      <div class="grid gap-2 mt-4">${(next || []).map(([t], i) => `<button type="button" data-next="${i}" class="${btnCls} ${i ? 'bg-slate-100 text-slate-900' : 'bg-orange-400 text-slate-900 py-3'}">${esc(t)}</button>`).join('')}
        <button type="button" data-x2 class="${btnCls} ${next && next.length ? 'text-slate-500' : 'bg-slate-900 text-white'}">${next && next.length ? 'Later' : 'Close'}</button></div>`;
    body.querySelectorAll('[data-next]').forEach((b) => b.addEventListener('click', () => next[+b.dataset.next][1]()));
    body.querySelectorAll('[data-stk]').forEach((b) => b.addEventListener('click', () => busy(b, () => stickers(+b.dataset.stk))));
    body.querySelector('[data-x2]').addEventListener('click', () => { close(); if (onDone) onDone(); });
  }

  async function stickers(itemId) {
    const r = await api('POST', `/api/labels/stock/${itemId}/link`, { which: 'all', size: 'a4' });
    const i = r.url.indexOf('/api/labels');
    window.open(i >= 0 ? r.url.slice(i) : r.url, '_blank');
  }

  /* KTM-WDC truck: the vehicle that accepts is put on the gate pass. */
  function requestTruck(order, gatePassId, intro, onDone) {
    return requestVehicle({ order, gatePassId, intro, onDone });
  }

  /**
   * The client says what they need and sees the estimated fare (same as the apps). Every matching owner and driver
   * sees the request; the first to accept gets the job. No picking, no bargaining.
   * { order, extras:{loading_help,night,full_day}, gatePassId?, title?, intro? }
   * onSent(result) runs after a request is sent and keeps the window open; onDone(result) runs after it closes.
   */
  async function requestVehicle(cfg) {
    const o = cfg.order;
    const ex = { loading_help: !!(cfg.extras || {}).loading_help, night: !!(cfg.extras || {}).night, full_day: !!(cfg.extras || {}).full_day };
    const body = open(cfg.title || 'Estimated fare', '');
    const load = async () => {
      body.innerHTML = '<p class="text-slate-500">Working out the fare...</p>';
      let q;
      try {
        q = await api('POST', '/api/freight/estimate', {
          required_vehicle_category: o.required_vehicle_category, cargo_weight_kg: o.cargo_weight_kg, distance_km: o.estimated_distance_km,
          pickup_address: o.pickup_address, destination_address: o.destination_address, pickup_lat: o.pickup_lat, pickup_lng: o.pickup_lng,
          dest_lat: o.dest_lat, dest_lng: o.dest_lng, ...ex,
        });
      } catch (e) {
        body.innerHTML = `<p class="text-red-600">${esc(e.message)}</p>${cfg.gatePassId ? '<p class="text-slate-500 mt-2">Your gate pass is kept.</p>' : ''}`;
        return;
      }
      const more = [ex.loading_help && 'Loading help', ex.night && 'Night trip', ex.full_day && 'Full-day hire'].filter(Boolean).join(', ');
      const row = (k, v) => `<div class="flex justify-between gap-4 py-1.5 border-b border-slate-100"><span class="text-slate-500">${k}</span><b class="text-right text-slate-900">${esc(v)}</b></div>`;
      body.innerHTML = `
        ${cfg.intro ? `<p class="text-slate-700 font-bold mb-2">${esc(cfg.intro)}</p>` : ''}
        <div class="p-4 rounded-2xl bg-slate-50 border border-slate-200 text-center">
          <div class="text-xs font-bold text-slate-500">Estimated fare</div>
          <div class="text-3xl font-black text-slate-900">${money(q.estimated_fare_npr)}</div>
          <div class="text-xs text-slate-500 mt-1">No VAT on freight. Waiting time is extra.</div>
        </div>
        <div class="mt-3 text-sm">
          ${row('Vehicle', q.vehicle_label)}${row('Weight', `${Number(q.cargo_weight_kg).toLocaleString('en-IN')} kg`)}${row('Distance', `${q.distance_km} km`)}
          ${row('From', o.pickup_address)}${row('To', o.destination_address)}${more ? row('Extras', more) : ''}
          ${row('Matching vehicles', `${q.free_now} free now, ${q.on_trip} on trip`)}
        </div>
        ${q.free_now ? '' : '<div class="mt-3 p-3 rounded-xl bg-orange-50 text-orange-900 text-xs">No matching vehicle is free this minute. Your request stays open until one is.</div>'}
        <div class="mt-3 p-3 rounded-xl bg-sky-50 text-sky-900 text-xs">Owners and drivers with a matching vehicle see your request. The first to accept gets the job at this fare.</div>
        <button type="button" data-send class="${btnCls} bg-orange-400 text-slate-900 w-full py-3 mt-3 text-base">Send request</button>`;
      const btn = body.querySelector('[data-send]');
      btn.addEventListener('click', () => busy(btn, async () => {
        let r;
        try {
          r = await api('POST', '/api/freight/request', { order: o, ...ex, shown_fare_npr: q.estimated_fare_npr, gate_pass_id: cfg.gatePassId || undefined });
        } catch (e) { toast(e.message, true); load(); return; }
        const go = () => { if (cfg.onSent) { cfg.onSent(r); return; } close(); toast(r.message); if (cfg.onDone) cfg.onDone(r); };
        if (r.delivery_code) KFields.deliveryCode(r.delivery_code, r.order_number || '', go); else go();      // goods in has no code
      }));
    };
    load();
  }

  /* ================= client: Send goods out ================= */
  async function openSendOut(preselectId, onDone) {
    const body = open('Send goods out', '<p class="text-slate-500">Loading...</p>', true);
    let inv;
    try { inv = await api('GET', '/api/warehouses/my-inventory'); } catch (e) { body.innerHTML = `<p class="text-red-600">${esc(e.message)}</p>`; return; }
    const all = (inv.items || []).filter((i) => Number(i.available_quantity) > 0);
    if (!all.length) { body.innerHTML = '<p class="text-orange-700 font-bold">Nothing is free to send out yet. Goods can go out only after the warehouse in-charge checks them in.</p>'; return; }
    const whs = [...new Map(all.map((i) => [i.warehouse_id, i.warehouse_title])).entries()];
    const pre = all.find((i) => i.id === preselectId);
    let wh = pre ? pre.warehouse_id : whs[0][0];
    const draw = () => {
      const items = all.filter((i) => i.warehouse_id === wh);
      body.innerHTML = `
        <div class="grid gap-3">
          ${whs.length > 1 ? `<div>${label('From which warehouse?')}<select data-wh class="${inputCls}">${whs.map(([id, t]) => `<option value="${id}" ${id === wh ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select></div>` : ''}
          <div class="font-black text-slate-800">How many of each?</div>
          <div class="grid gap-2">${items.map((i) => `
            <div class="flex items-center gap-3 p-3 rounded-xl border border-slate-200">
              <div class="flex-1"><b>${esc(i.item_name)}</b><div class="text-xs text-slate-500">${i.available_quantity} free${i.reserved_quantity ? ` · ${i.reserved_quantity} on hold` : ''}</div></div>
              <input data-q="${i.id}" data-max="${i.available_quantity}" type="number" min="0" max="${i.available_quantity}" class="${inputCls} !w-24" placeholder="0" value="${pre && pre.id === i.id ? i.available_quantity : ''}">
              <button type="button" data-all="${i.id}" class="text-xs font-bold text-sky-700">All</button>
            </div>`).join('')}</div>
          <div class="font-black text-slate-800 mt-1">Which truck?</div>
          <div class="flex flex-wrap gap-2">
            <label class="flex items-center gap-2 px-3 py-2 rounded-xl border border-slate-300 cursor-pointer"><input type="radio" name="ksOut" value="OWN" checked> <b>My own truck</b></label>
            <label class="flex items-center gap-2 px-3 py-2 rounded-xl border border-slate-300 cursor-pointer"><input type="radio" name="ksOut" value="KTM"> <b>KTM-WDC truck delivers</b></label>
          </div>
          <div data-truck class="grid gap-2"></div>
          <div data-handling></div>
          <div class="p-3 rounded-xl bg-sky-50 text-sky-900 text-xs">The goods go on hold now. They leave when the in-charge has loaded them and the guard lets the truck out.</div>
          <button type="button" data-go class="${btnCls} bg-slate-900 text-white text-base py-3">Make gate pass</button>
        </div>`;
      const whSel = body.querySelector('[data-wh]');
      if (whSel) whSel.addEventListener('change', () => { wh = +whSel.value; draw(); });
      body.querySelectorAll('[data-all]').forEach((b) => b.addEventListener('click', () => {
        const el = body.querySelector(`[data-q="${b.dataset.all}"]`); el.value = el.dataset.max; hand.refresh(); if (load) load.refresh();
      }));
      const hand = KHandling.choice(body.querySelector('[data-handling]'), wh, 'out',
        () => [...body.querySelectorAll('[data-q]')].map((el) => ({ quantity: int(el.value), unit_type: items.find((i) => i.id === +el.dataset.q).unit_type })));
      body.querySelectorAll('[data-q]').forEach((el) => el.addEventListener('input', () => { hand.refresh(); if (load) load.refresh(); }));
      let load = null;        // weight and truck size, only for a KTM-WDC truck
      const truckEl = body.querySelector('[data-truck]');
      const drawTruck = () => {
        const m = body.querySelector('input[name=ksOut]:checked').value;
        body.querySelector('[data-go]').textContent = m === 'OWN' ? 'Make gate pass' : 'Next: estimated fare';
        load = null;
        truckEl.innerHTML = m === 'OWN' ? `
          <div class="grid grid-cols-3 gap-2"><input data-t="vehicle_plate" class="${inputCls}" placeholder="Truck number *"><input data-t="driver_phone" inputmode="tel" class="${inputCls}" placeholder="Driver mobile *"><input data-t="driver_name" class="${inputCls}" placeholder="Driver name (optional)"></div>`
          : `
          <input data-t="destination_address" class="${inputCls}" placeholder="Deliver to (address) *">
          <div class="grid grid-cols-2 gap-2"><input data-t="consignee_name" class="${inputCls}" placeholder="Receiver name *"><input data-t="consignee_phone" class="${inputCls}" placeholder="Receiver phone *"></div>
          <div class="grid grid-cols-2 gap-2"><select data-t="truck" class="${inputCls}">${TRUCKS.map(([v, l]) => `<option value="${v}" ${v === 'MINI_TRUCK' ? 'selected' : ''}>${l}</option>`).join('')}</select><input data-t="distance" type="number" class="${inputCls}" placeholder="Distance km"></div>`;
        if (m === 'KTM') load = LoadPicker.attach({ select: truckEl.querySelector('[data-t=truck]'), guess: () => LoadVehicle.estimateItems(
          [...body.querySelectorAll('[data-q]')].map((el) => ({ it: items.find((i) => i.id === +el.dataset.q), quantity: int(el.value) })).filter((x) => x.quantity > 0)
            .map((x) => ({ name: x.it.item_name, quantity: x.quantity, unit_type: x.it.unit_type }))) });
      };
      body.querySelectorAll('input[name=ksOut]').forEach((r) => r.addEventListener('change', drawTruck));
      drawTruck();
      const goBtn = body.querySelector('[data-go]');
      goBtn.addEventListener('click', () => busy(goBtn, async () => {
        const chosen = [...body.querySelectorAll('[data-q]')].map((el) => ({ id: +el.dataset.q, q: int(el.value), max: +el.dataset.max })).filter((x) => x.q > 0);
        if (!chosen.length) throw new Error('Enter how many of each item should go out.');
        const over = chosen.find((x) => x.q > x.max);
        if (over) throw new Error(`Only ${over.max} are free to send out for one of the items.`);
        const m = body.querySelector('input[name=ksOut]:checked').value;
        const tv = {};
        truckEl.querySelectorAll('[data-t]').forEach((el) => { tv[el.dataset.t] = el.value.trim(); });
        if (m === 'OWN' && (!tv.vehicle_plate || (tv.driver_phone || '').replace(/\D/g, '').length < 7)) throw new Error("Enter the truck number and the driver's mobile number.");
        if (m === 'KTM' && (!tv.destination_address || !tv.consignee_name || !tv.consignee_phone)) throw new Error('Enter where to deliver and the receiver.');
        const r = await api('POST', '/api/warehouses/send-out', {
          warehouse_id: wh, items: chosen.map((x) => ({ stock_item_id: x.id, quantity: x.q })), handling_by: hand.value(),
          truck: { mode: m, vehicle_plate: tv.vehicle_plate || undefined, driver_name: tv.driver_name || undefined, driver_phone: tv.driver_phone || undefined },
          destination_address: tv.destination_address || undefined, consignee_name: tv.consignee_name || undefined, consignee_phone: tv.consignee_phone || undefined,
        });
        if (onDone) onDone();
        if (r.next && r.next.pick_vehicle) {
          const user = JSON.parse(localStorage.getItem('kwdc_user') || '{}');
          requestTruck({
            movement_type: 'WAREHOUSE_DISPATCH', warehouse_id: wh, cargo_description: r.next.cargo_description, required_vehicle_category: tv.truck || 'MINI_TRUCK',
            pickup_address: r.next.pickup_address, pickup_lat: r.next.pickup_lat || undefined, pickup_lng: r.next.pickup_lng || undefined,
            pickup_contact_name: 'Warehouse in-charge', pickup_contact_phone: user.phone_number || '-', destination_address: tv.destination_address,
            consignee_name: tv.consignee_name, consignee_phone: tv.consignee_phone, estimated_distance_km: num(tv.distance) || undefined, cargo_weight_kg: (load && load.kg()) || r.next.cargo_weight_kg,
          }, r.next.gate_pass_id, r.message, onDone);
          return;
        }
        close(); toast(r.message);
      }));
    };
    draw();
  }

  /* ================= one stock entry: journey, insurance, delete / report ================= */
  async function openJourney(itemId, onDone) {
    const body = open('Stock entry', '<p class="text-slate-500">Loading...</p>', true);
    let d;
    try { d = await api('GET', `/api/stock/${itemId}/journey`); } catch (e) { body.innerHTML = `<p class="text-red-600">${esc(e.message)}</p>`; return; }
    const ins = d.insurance || {};
    const insText = { INSURED: 'These goods are fully insured.', PARTLY: 'Only part of these goods is insured. Increase your cover.',
      NOT_INSURED: 'These goods are not insured. Your cover is used by older stock.', AFTER_CHECKIN: 'Insurance starts when these goods are checked in.',
      NO_VALUE: 'Add the value of one unit so the cover can be worked out.' }[ins.state];
    body.innerHTML = `
      <div class="flex items-start justify-between gap-2"><div><div class="text-xl font-black">${esc(d.item_name)}</div>
        <div class="text-xs text-slate-500">${esc(d.sku_code)} · ${esc(d.warehouse_title)} · ${d.qr_mode === 'LOT' ? 'one QR for the lot' : 'sticker on every box'}</div></div>${insBadge(ins)}</div>
      ${journeyBar(d.at)}
      <div class="grid grid-cols-2 sm:grid-cols-5 gap-2 my-3">${d.steps.map((s) => `
        <div class="p-2 rounded-xl ${s.key === d.at ? 'bg-orange-50 border border-orange-300' : 'bg-slate-50'}"><div class="text-[10px] text-slate-500 font-bold">${esc(s.label)}</div><div class="text-lg font-black">${s.quantity}</div></div>`).join('')}</div>
      ${d.missing || d.damaged ? `<p class="text-xs text-red-700 font-bold mb-2">${d.missing ? `${d.missing} missing` : ''}${d.missing && d.damaged ? ' · ' : ''}${d.damaged ? `${d.damaged} damaged` : ''}</p>` : ''}
      <div class="p-3 rounded-xl border border-slate-200 mb-3">
        <div class="font-black mb-1">Insurance</div>
        ${insText ? `<div class="text-sm ${ins.state === 'INSURED' ? 'text-emerald-700' : ins.state === 'AFTER_CHECKIN' ? 'text-sky-700' : 'text-red-700'} font-bold">${insText}</div>` : ''}
        <div class="text-xs text-slate-600 mt-1">${ins.value_npr ? `Value in storage ${money(ins.value_npr)} · covered ${money(ins.covered_npr)}` : ''}${ins.policy_numbers && ins.policy_numbers.length ? ` · policy ${esc(ins.policy_numbers.join(', '))}` : ''}${ins.ends_on ? ` · ends ${esc(ins.ends_on)}` : ''}</div>
      </div>
      <div class="flex flex-wrap gap-2 mb-3">
        <button type="button" data-stk class="${btnCls} bg-purple-50 text-purple-800 border border-purple-200">⬇ Stickers PDF</button>
        ${d.can_delete ? `<button type="button" data-del class="${btnCls} bg-red-50 text-red-700 border border-red-200">Delete this entry</button>`
          : `<button type="button" data-prob class="${btnCls} bg-orange-50 text-orange-900 border border-orange-300">⚠ Report a problem</button>`}
      </div>
      ${!d.can_delete ? `<p class="text-xs text-slate-500 mb-3">🔒 ${esc(d.delete_reason || 'These goods are checked in.')}</p>` : '<p class="text-xs text-slate-500 mb-3">You can delete a wrong entry until its truck arrives. It comes off its gate pass too.</p>'}
      ${(d.problems || []).length ? `<div class="font-black mb-1">Reported problems</div>${d.problems.map((p) => `<div class="text-xs p-2 rounded-lg bg-slate-50 mb-1"><b>${esc(p.kind)} · ${p.quantity}</b> · ${esc(p.status)} · ${esc(p.created)}${p.note ? ' · ' + esc(p.note) : ''}</div>`).join('')}` : ''}
      <div class="font-black mt-3 mb-1">History</div>
      <div class="grid gap-1 max-h-64 overflow-y-auto">${(d.events || []).map((e) => `
        <div class="flex gap-2 text-xs"><span class="w-2 h-2 rounded-full bg-orange-500 mt-1.5 shrink-0"></span><div><b>${esc(e.label)}${e.quantity ? ` (${e.quantity > 0 ? '+' : ''}${e.quantity})` : ''}</b>
          <span class="text-slate-500"> · ${esc(e.time)}${e.pass_token ? ' · ' + esc(e.pass_token) : ''}${e.by ? ' · ' + esc(e.by) : ''}</span>${e.text ? `<div class="text-slate-500">${esc(e.text)}</div>` : ''}</div></div>`).join('') || '<span class="text-slate-400 text-xs">Nothing yet.</span>'}</div>`;
    const stk = body.querySelector('[data-stk]');
    stk.addEventListener('click', () => busy(stk, () => stickers(itemId)));
    const del = body.querySelector('[data-del]');
    if (del) del.addEventListener('click', () => busy(del, async () => {
      if (!confirm('Delete this entry? It comes off its gate pass too. If nothing else is on that pass, the pass is cancelled.')) return;
      const r = await api('DELETE', `/api/warehouses/my-inventory/${itemId}`);
      close(); toast(r.message); if (onDone) onDone();
    }));
    const pr = body.querySelector('[data-prob]');
    if (pr) pr.addEventListener('click', () => openProblem({ stockItemId: itemId }, onDone));
  }

  /* ================= Report a problem ================= */
  function openProblem({ stockItemId, code }, onDone) {
    const body = open('Report a problem', '');
    body.innerHTML = `
      <div class="grid gap-3">
        <div class="flex gap-2">${['DAMAGED', 'MISSING', 'EXTRA'].map((k, i) => `
          <label class="flex-1 text-center px-3 py-2 rounded-xl border border-slate-300 cursor-pointer"><input type="radio" name="ksKind" value="${k}" ${i === 0 ? 'checked' : ''}> <b>${k[0] + k.slice(1).toLowerCase()}</b></label>`).join('')}</div>
        ${code ? `<p class="text-xs text-slate-500">For sticker ${esc(code)}</p>` : ''}
        <div>${label('How many?')}<input data-q type="number" min="1" value="1" class="${inputCls}"></div>
        <div>${label('Photo link (optional)')}<input data-photo class="${inputCls}" placeholder="Paste a photo link"></div>
        <div>${label('Note')}<textarea data-note class="${inputCls}" placeholder="e.g. Box wet from roof leak"></textarea></div>
        <div class="p-3 rounded-xl bg-sky-50 text-sky-900 text-xs">The client, in-charge and admin are told. Stock changes only after admin approves.</div>
        <button type="button" data-go class="${btnCls} bg-red-600 text-white py-3">Send report</button>
      </div>`;
    const go = body.querySelector('[data-go]');
    go.addEventListener('click', () => busy(go, async () => {
      const r = await api('POST', '/api/stock-problems', {
        stock_item_id: stockItemId || undefined, code: code || undefined, kind: body.querySelector('input[name=ksKind]:checked').value,
        quantity: int(body.querySelector('[data-q]').value) || 1, note: body.querySelector('[data-note]').value.trim() || undefined,
        photo_url: body.querySelector('[data-photo]').value.trim() || undefined,
      });
      close(); toast(r.message); if (onDone) onDone();
    }));
  }

  /* ================= in-charge: Receive (IN) / Load (OUT) a gate pass ================= */
  async function openPassGoods(passId, dir, onDone) {
    const inward = dir === 'IN';
    const body = open(inward ? 'Receive goods' : 'Load the truck', '<p class="text-slate-500">Loading...</p>', true);
    let prog;
    let last = null;
    let hand = null;
    const counts = {};
    const draw = () => {
      const items = prog.items || [];
      const done = items.reduce((a, i) => a + Math.min(i.scanned, i.quantity), 0);
      const need = items.reduce((a, i) => a + i.quantity, 0);
      body.innerHTML = `
        <div class="flex items-end justify-between"><div><div class="font-black">${esc(prog.pass_token)}</div><div class="text-xs text-slate-500">${inward ? 'Coming in' : 'Going out'}</div></div>
          <div class="text-right"><div class="text-4xl font-black ${done >= need ? 'text-emerald-600' : 'text-orange-500'}">${done} / ${need}</div><div class="text-xs text-slate-500">${inward ? 'received' : 'loaded'}</div></div></div>
        ${last ? (last.ok ? `<div class="mt-3 p-3 rounded-xl bg-emerald-50 text-emerald-800 font-bold">✓ ${esc(last.message || last.code || '')}</div>`
          : `<div class="mt-3 p-4 rounded-xl ${inward ? 'bg-red-50 text-red-800' : 'bg-red-600 text-white'} font-black text-center">${inward ? '✗' : '✋ Take this box off.'} ${esc(last.message)}</div>`) : ''}
        <div class="mt-3 flex gap-2">
          <input data-code class="${inputCls}" placeholder="Not needed: scan a sticker to check it">
          <button type="button" data-scan class="${btnCls} bg-orange-400 text-slate-900 shrink-0">Check</button>
        </div>
        <div class="mt-3 grid gap-2">${items.map((i) => `
          <div class="p-3 rounded-xl border border-slate-200">
            <div class="flex justify-between"><b>${esc(i.item_name)}${i.qr_mode === 'LOT' ? ' (lot)' : ''}</b><b class="${i.scanned >= i.quantity ? 'text-emerald-600' : ''}">${i.scanned} / ${i.quantity}</b></div>
            <div class="flex gap-2 mt-2"><input data-cnt="${i.stock_item_id}" type="number" min="0" class="${inputCls}" placeholder="${inward ? 'How many came in?' : 'How many on the truck?'}" value="${counts[i.stock_item_id] ?? ''}">
              <button type="button" data-save="${i.stock_item_id}" class="${btnCls} bg-slate-900 text-white shrink-0">Save count</button></div>
          </div>`).join('')}</div>
        ${!inward && need > done ? `<div class="mt-3">${label('Truck leaves with fewer? Write why')}<input data-reason class="${inputCls}" placeholder="e.g. client asked to send the rest tomorrow"></div>` : ''}
        ${KHandling.workers(hand, inward)}
        <button type="button" data-finish class="${btnCls} bg-emerald-600 text-white w-full mt-4 py-3">${inward ? 'Finish receiving' : 'Finish loading'}</button>`;
      body.querySelectorAll('input[name=khWorker]').forEach((r) => r.addEventListener('change', () => { hand.handling_by = r.value; }));  // kept while scanning
      const codeEl = body.querySelector('[data-code]');
      const scanBtn = body.querySelector('[data-scan]');
      const doScan = () => busy(scanBtn, async () => {
        const code = codeEl.value.trim();
        if (!code) return;
        last = await api('POST', `/api/incharge/gate-passes/${passId}/scan-box`, { code });
        if (last.progress) prog = last.progress;
        draw();
        const again = body.querySelector('[data-code]'); if (again) again.focus();
      });
      codeEl.addEventListener('keydown', (e) => { if (e.key === 'Enter') doScan(); });
      scanBtn.addEventListener('click', doScan);
      body.querySelectorAll('[data-cnt]').forEach((el) => el.addEventListener('input', () => { counts[el.dataset.cnt] = el.value; }));
      body.querySelectorAll('[data-save]').forEach((b) => b.addEventListener('click', () => busy(b, async () => {
        const n = int(body.querySelector(`[data-cnt="${b.dataset.save}"]`).value);
        const r = await api('POST', `/api/incharge/gate-passes/${passId}/lot-count`, { stock_item_id: +b.dataset.save, counted: n });
        prog = r.progress; last = { ok: true, message: `Counted ${n}` }; draw();
      })));
      const fin = body.querySelector('[data-finish]');
      fin.addEventListener('click', () => busy(fin, async () => {
        const handling_by = KHandling.workerOf(body, hand);
        const settle = (r) => { close(); toast(r.message); if (onDone) onDone(); if (r.handling_due_npr) KHandling.collect(passId, onDone); };
        if (inward) {
          const open = items.find((i) => !i.scanned && i.counted == null);
          if (open) { toast(`Type how many of ${open.item_name} came in, then tap Save count.`); return; }
          const left = need - done;
          if (!confirm(left > 0 ? `${done} of ${need} received. The other ${left} will be marked missing. Finish?` : `All ${need} received. Finish?`)) return;
          const r = await api('POST', `/api/incharge/gate-passes/${passId}/process`, { status: 'COMPLETED', remarks: 'Goods received (website)', handling_by });
          settle(r);
        } else {
          const reasonEl = body.querySelector('[data-reason]');
          const r = await api('POST', `/api/incharge/gate-passes/${passId}/finish-loading`, { short_reason: reasonEl ? reasonEl.value.trim() || undefined : undefined, handling_by });
          settle(r);
        }
      }));
    };
    try {
      if (inward) { try { await api('POST', `/api/incharge/gate-passes/${passId}/arrived`); } catch (e) { /* already let in */ } }
      [prog, hand] = await Promise.all([api('GET', `/api/incharge/gate-passes/${passId}/boxes`), KHandling.info(passId)]);
      draw();
    } catch (e) { body.innerHTML = `<p class="text-red-600">${esc(e.message)}</p>`; }
  }

  /* ================= stock statement: before, + in / - out, after (client, in-charge, admin) ================= */
  async function openStatement(filters, opts) {
    const f = { ...(filters || {}) };
    const admin = !!(opts && opts.admin);
    const body = open('Stock statement', '<p class="text-slate-500">Loading...</p>', true);
    let clients = null;
    let whs = null;
    const query = () => Object.entries(f).filter(([, v]) => v).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join('&');
    const pick = (key, list, all) => `<select data-k="${key}" class="${inputCls}"><option value="">${all}</option>${list.map(([id, n]) => `<option value="${id}" ${String(f[key] || '') === String(id) ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select>`;
    async function load() {
      let d;
      try { d = await api('GET', `/api/stock/statement?${query()}`); } catch (e) { body.innerHTML = `<p class="text-red-600">${esc(e.message)}</p>`; return; }
      if (!clients) {
        clients = [...new Map(d.items.map((i) => [i.client_id, i.client_name || `#${i.client_id}`])).entries()];
        whs = [...new Map(d.items.map((i) => [i.warehouse_id, i.warehouse_title])).entries()];
      }
      const t = d.totals;
      const box = (l, v, c) => `<div class="p-3 rounded-xl bg-slate-50 border border-slate-200"><div class="text-[11px] text-slate-500">${l}</div><b class="text-lg ${c || 'text-slate-900'}">${v}</b></div>`;
      body.innerHTML = `
        <div class="grid sm:grid-cols-2 gap-2 mb-3">
          <div>${label('From')}<input type="date" data-k="date_from" class="${inputCls}" value="${esc(f.date_from || '')}"></div>
          <div>${label('To')}<input type="date" data-k="date_to" class="${inputCls}" value="${esc(f.date_to || '')}"></div>
          ${whs.length > 1 ? pick('warehouse_id', whs, 'All warehouses') : ''}${clients.length > 1 ? pick('client_id', clients, 'All clients') : ''}
        </div>
        <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 mb-3">${box('Opening stock', t.opening)}${box('Came in', '+' + t.in, 'text-emerald-700')}${box('Went out', '−' + t.out, 'text-red-700')}${box('Closing stock', t.closing)}</div>
        <div class="flex items-center justify-between gap-2 mb-3"><span class="text-xs text-slate-500">Goods now worth ${money(t.value_now_npr)}</span>
          <button type="button" data-dl class="${btnCls} bg-slate-100 hover:bg-slate-200 text-slate-900">⬇ Download (Excel)</button></div>
        ${d.more ? '<p class="p-2 mb-3 rounded-lg bg-orange-50 text-orange-900 text-xs">Only the first 500 entries are shown and added up. Choose a warehouse or client to see the rest.</p>' : ''}
        ${d.items.length ? d.items.map((i) => `
          <div class="border border-slate-200 rounded-xl p-3 mb-3">
            <div class="flex justify-between gap-2"><b>${esc(i.item_name)}</b><b>Stock now: ${i.now_in_warehouse}</b></div>
            <div class="text-xs text-slate-500">${esc(i.sku_code)} · ${esc(i.warehouse_title)}${clients.length > 1 ? ` · ${esc(i.client_name)}` : ''}${i.on_hold ? ` · ${i.on_hold} on hold` : ''}${i.coming_in ? ` · ${i.coming_in} coming in` : ''}</div>
            ${admin && !i.starts_at_zero ? '<div class="text-xs text-orange-800 mt-1">Some older stock came in before movements were recorded.</div>' : ''}
            <div class="overflow-x-auto"><table class="w-full text-xs mt-2"><thead><tr class="text-left text-slate-500 border-b"><th class="p-1.5">Date</th><th class="p-1.5">What</th><th class="p-1.5 text-right">Before</th><th class="p-1.5 text-right">In</th><th class="p-1.5 text-right">Out</th><th class="p-1.5 text-right">After</th></tr></thead><tbody>
              <tr class="border-b border-slate-100 text-slate-500"><td class="p-1.5" colspan="5">Opening stock</td><td class="p-1.5 text-right font-bold">${i.opening}</td></tr>
              ${i.lines.map((l) => `<tr class="border-b border-slate-100"><td class="p-1.5 whitespace-nowrap">${esc(l.date)}</td><td class="p-1.5">${esc(l.kind)}${l.gate_pass ? ` <span class="font-mono text-slate-400">${esc(l.gate_pass)}</span>` : ''}</td>
                <td class="p-1.5 text-right">${l.before}</td><td class="p-1.5 text-right font-bold text-emerald-700">${l.in ? '+' + l.in : ''}</td><td class="p-1.5 text-right font-bold text-red-700">${l.out ? '−' + l.out : ''}</td><td class="p-1.5 text-right font-bold">${l.after}</td></tr>`).join('')}
              <tr><td class="p-1.5 font-bold" colspan="5">Closing stock</td><td class="p-1.5 text-right font-black">${i.closing}</td></tr>
            </tbody></table></div>
          </div>`).join('') : '<p class="text-slate-400">No stock movements yet.</p>'}`;
      body.querySelectorAll('[data-k]').forEach((el) => el.addEventListener('change', () => { f[el.dataset.k] = el.value; load(); }));
      const dl = body.querySelector('[data-dl]');
      dl.addEventListener('click', () => busy(dl, async () => {
        const send = {};
        Object.entries(f).forEach(([k, v]) => { if (v) send[k] = k.endsWith('_id') ? +v : v; });
        const r = await api('POST', '/api/labels/statement/link', send);
        window.location.href = r.url.slice(r.url.indexOf('/api/labels'));
      }));
    }
    load();
  }

  /* ================= admin: stock problems + stock health ================= */
  async function renderAdminStock(container) {
    container.innerHTML = '<p class="text-slate-500 text-sm">Loading...</p>';
    let probs = [];
    let health = null;
    try {
      [probs, health] = await Promise.all([api('GET', '/api/stock-problems?status=OPEN'), api('GET', '/api/admin/stock-health')]);
    } catch (e) { container.innerHTML = `<p class="text-red-600">${esc(e.message)}</p>`; return; }
    container.innerHTML = `
      <div class="grid gap-4">
        <div class="bg-white rounded-2xl border border-slate-200 p-5">
          <div class="flex items-center justify-between mb-3"><h3 class="font-black text-slate-900">Stock problems to approve (${probs.length})</h3></div>
          <p class="text-xs text-slate-500 mb-3">Damaged / missing / extra goods reported by clients or in-charges. Stock changes only when you approve.</p>
          ${probs.length ? `<div class="overflow-x-auto"><table class="w-full text-xs"><thead><tr class="text-left text-slate-500 border-b"><th class="p-2">#</th><th class="p-2">Problem</th><th class="p-2">Goods</th><th class="p-2">Client / warehouse</th><th class="p-2">Reported by</th><th class="p-2"></th></tr></thead><tbody>
            ${probs.map((p) => `<tr class="border-b border-slate-100 align-top">
              <td class="p-2 font-mono">${p.id}</td>
              <td class="p-2"><b class="text-red-700">${esc(p.kind)} · ${p.quantity}</b>${p.note ? `<div class="text-slate-500">${esc(p.note)}</div>` : ''}${p.photo_url ? `<a class="text-sky-700 underline" target="_blank" href="${esc(p.photo_url)}">Photo</a>` : ''}</td>
              <td class="p-2">${esc(p.item_name)}<div class="text-slate-400 font-mono">${esc(p.sku_code)}${p.box ? ' · ' + esc(p.box) : ''}</div></td>
              <td class="p-2">${esc(p.client_name)}<div class="text-slate-400">${esc(p.warehouse_title)}</div></td>
              <td class="p-2">${esc(p.reported_by || '')}<div class="text-slate-400">${esc(p.created_at)}</div></td>
              <td class="p-2 text-right whitespace-nowrap"><button type="button" data-ok="${p.id}" class="${btnCls} bg-emerald-600 text-white !py-1">Approve</button>
                <button type="button" data-no="${p.id}" class="${btnCls} bg-slate-100 text-slate-800 !py-1">Reject</button></td></tr>`).join('')}
          </tbody></table></div>` : '<p class="text-sm text-slate-400">Nothing waiting.</p>'}
        </div>
        <div class="bg-white rounded-2xl border border-slate-200 p-5">
          <div class="flex items-center justify-between gap-2 mb-1"><h3 class="font-black text-slate-900">Stock health</h3>
            <button type="button" data-stmt class="${btnCls} bg-slate-900 text-white">Stock statement</button></div>
          <p class="text-xs text-slate-500 mb-3">Checks that each entry's totals match its boxes / lots. ${health.checked} entries checked · ${health.on_new_rules} on the new rules · ${health.mismatched} do not match.</p>
          ${health.to_fix.length ? `
            <button type="button" data-fix class="${btnCls} bg-orange-400 text-slate-900 mb-3">Move all to the new rules (one-time clean-up)</button>
            <div class="overflow-x-auto max-h-80"><table class="w-full text-xs"><thead><tr class="text-left text-slate-500 border-b"><th class="p-2">Entry</th><th class="p-2">Client / warehouse</th><th class="p-2">Totals (expected / in storage / gone)</th><th class="p-2">Boxes say</th></tr></thead><tbody>
              ${health.to_fix.map((r) => `<tr class="border-b border-slate-100 ${r.ok ? '' : 'bg-red-50'}"><td class="p-2">${esc(r.item_name)}<div class="font-mono text-slate-400">${esc(r.sku_code)}</div></td>
                <td class="p-2">${esc(r.client_name || '')}<div class="text-slate-400">${esc(r.warehouse_title || '')}</div></td>
                <td class="p-2 font-mono">${r.totals.expected} / ${r.totals.in_storage} / ${r.totals.gone_out}</td>
                <td class="p-2 font-mono">${r.boxes.expected} / ${r.boxes.in_storage} / ${r.boxes.gone_out}</td></tr>`).join('')}
            </tbody></table></div>` : '<p class="text-sm text-emerald-700 font-bold">All stock entries match. ✓</p>'}
        </div>
      </div>`;
    container.querySelector('[data-stmt]').addEventListener('click', () => openStatement({}, { admin: true }));
    const decide = (id, approve, btn) => busy(btn, async () => {
      const note = approve ? '' : (prompt('Why not approved? (the client sees this)') || '');
      const r = await api('POST', `/api/admin/stock-problems/${id}/decide`, { approve, note: note || undefined });
      toast(r.message); renderAdminStock(container);
    });
    container.querySelectorAll('[data-ok]').forEach((b) => b.addEventListener('click', () => decide(+b.dataset.ok, true, b)));
    container.querySelectorAll('[data-no]').forEach((b) => b.addEventListener('click', () => decide(+b.dataset.no, false, b)));
    const fix = container.querySelector('[data-fix]');
    if (fix) fix.addEventListener('click', () => busy(fix, async () => {
      if (!confirm('Make every old stock entry match its numbers and switch it to the new rules? Boxes that the totals do not cover are marked missing.')) return;
      const r = await api('POST', '/api/admin/stock-health/fix', {});
      toast(r.message); renderAdminStock(container);
    }));
  }

  window.KStock = { isOpen: () => !!modal, openRegister, renderSteps, openStatement, onInsurance: (fn) => { goInsurance = fn; }, openSendIn, openSendOut, openJourney, openProblem, openPassGoods, renderAdminStock, journeyBar, insBadge, stageOf, close, requestVehicle };
})();
