/* Unpaid KTM-WDC commission. Rules: backend/services/commission_limit.py
 *   KCommission.show(box, state, {work, url, headers, body, done, depositUrl})   what a truck / machine owner sees
 *   KCommission.admin(box, headers)                                  Admin -> Finance: limits and who is stopped */
(function () {
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const rs = (v) => 'Rs. ' + Number(v || 0).toLocaleString('en-IN', { maximumFractionDigits: 0 });
  const LOOK = {
    BLOCKED: ['border-red-300 bg-red-50', 'text-red-800', 'bg-red-600'],
    NEAR: ['border-orange-300 bg-orange-50', 'text-orange-800', 'bg-orange-500'],
    OK: ['border-slate-200 bg-white', 'text-slate-800', 'bg-emerald-600'],
  };
  async function call(url, opt) {
    const r = await fetch(url, opt);
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : 'Could not save. Please try again.');
    return d;
  }

  /* Deposit paid in advance: commission is cut from it when a job is finished. Rules: partner_deposit.py */
  function depositPart(c, o) {
    const d = c.deposit || { balance_npr: 0, checking_npr: 0, history: [] };
    const inp = 'mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-normal';
    return `<div class="flex flex-wrap items-center justify-between gap-2">
        <p class="text-slate-800"><b>Commission deposit: ${rs(d.balance_npr)}</b>${d.checking_npr ? ` <span class="text-xs text-slate-600">+ ${rs(d.checking_npr)} being checked</span>` : ''}</p>
        <button type="button" data-open aria-expanded="false" class="rounded-lg border border-slate-300 bg-white hover:bg-slate-50 px-3 py-1.5 text-xs font-semibold text-slate-800">Add deposit</button></div>
      <p class="text-xs text-slate-600 mt-1">Pay in advance and the commission is cut by itself after each finished ${o.work === 'jobs' ? 'job' : 'trip'}.</p>
      <form data-deposit class="hidden flex-wrap gap-2 items-end mt-2">
        ${c.pay_to ? `<p class="w-full text-xs text-slate-700">Pay to: <b>${esc(c.pay_to)}</b></p>` : ''}
        <label class="w-32 text-xs font-semibold text-slate-700">Amount paid (Rs)<input name="amount" type="number" min="100" step="1" required class="${inp}"></label>
        <label class="flex-1 min-w-[190px] text-xs font-semibold text-slate-700">Payment reference<input name="ref" required minlength="4" maxlength="60" placeholder="Bank / eSewa / Khalti reference" class="${inp}"></label>
        <button class="rounded-lg bg-slate-900 hover:bg-slate-700 px-4 py-2 text-sm font-semibold text-white">Send</button>
        <p data-dsay class="hidden w-full text-xs font-semibold text-red-700"></p></form>
      ${d.history.length ? `<details class="mt-2"><summary class="cursor-pointer text-xs font-semibold text-sky-700">Deposit history</summary>
        <div class="mt-1 divide-y divide-slate-100">${d.history.map((h) => `<div class="flex justify-between gap-3 py-1.5 text-xs text-slate-700"><span>${esc(h.date)} · ${esc(h.what)}${h.job ? ' · ' + esc(h.job) : ''}${h.checking ? ' · being checked' : ''}</span><b class="whitespace-nowrap">${h.amount_npr < 0 ? '−' : '+'} ${rs(Math.abs(h.amount_npr))}</b></div>`).join('')}</div></details>` : ''}`;
  }
  function wireDeposit(box, o) {
    const f = box.querySelector('[data-deposit]'), b = box.querySelector('[data-open]');
    b.onclick = () => { const open = f.classList.toggle('hidden'); f.classList.toggle('flex', !open); b.setAttribute('aria-expanded', String(!open)); if (!open) f.elements.amount.focus(); };
    f.onsubmit = async (e) => {
      e.preventDefault();
      const btn = f.querySelector('button'), say = f.querySelector('[data-dsay]');
      btn.disabled = true;
      try {
        await call(o.depositUrl || '/api/finance/deposit', { method: 'POST', headers: { ...o.headers(), 'Content-Type': 'application/json' },
          body: JSON.stringify({ amount_npr: Number(f.elements.amount.value), payment_ref: f.elements.ref.value.trim() }) });
        o.done();
      } catch (err) { say.textContent = err.message; say.classList.remove('hidden'); btn.disabled = false; }
    };
  }

  function show(box, c, o) {
    if (!box) return;
    if (!c) { box.innerHTML = ''; return; }
    if (!(c.due_npr > 0)) { box.innerHTML = `<div class="rounded-2xl border border-slate-200 bg-white p-4 text-sm">${depositPart(c, o)}</div>`; wireDeposit(box, o); return; }
    const [frame, ink, bar] = LOOK[c.state] || LOOK.OK;
    const head = c.state === 'BLOCKED' ? `New ${o.work} are stopped until you pay the commission`
      : c.state === 'NEAR' ? 'Please pay your commission soon' : c.to_pay_npr > 0 ? 'Commission to pay to KTM-WDC' : 'KTM-WDC is checking your payment';
    const notes = c.own_limit ? [] : [`This limit comes from ${o.work === 'jobs' ? 'your approved machines' : 'the size and number of your approved vehicles'}.`];
    if (c.checking_npr > 0) notes.push(`${rs(c.checking_npr)} is being checked by KTM-WDC.`);
    if (c.state === 'BLOCKED') notes.push(c.to_pay_npr > 0 ? 'Work you already accepted can still be finished.' : `Your last payment was not found, so new ${o.work} open after this one is confirmed.`);
    else if (c.pay_by && c.to_pay_npr > 0) notes.push(`Pay by ${esc(c.pay_by)}, or before you owe more than ${rs(c.limit_npr)}.`);
    if (c.pass_until) notes.push(`KTM-WDC gave you extra time until ${esc(c.pass_until)}.`);
    box.innerHTML = `<div class="rounded-2xl border ${frame} p-4 space-y-2.5 text-sm">
      <div class="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <p class="font-bold ${ink}">${head}</p>
        <p class="font-bold text-slate-900">${rs(c.due_npr)} <span class="font-normal text-xs text-slate-600">of ${rs(c.limit_npr)} limit</span></p>
      </div>
      <div class="h-2 rounded-full bg-slate-200 overflow-hidden" role="img" aria-label="${c.used_percent}% of the limit used"><div class="h-full ${bar}" style="width:${c.used_percent}%"></div></div>
      ${notes.map((n) => `<p class="text-xs text-slate-700">${n}</p>`).join('')}
      ${c.to_pay_npr > 0 ? `${c.pay_to ? `<p class="text-xs text-slate-700">Pay to: <b>${esc(c.pay_to)}</b></p>` : ''}
      <form class="flex flex-wrap gap-2 items-end">
        <label class="flex-1 min-w-[190px] text-xs font-semibold text-slate-700">Payment reference after you pay ${rs(c.to_pay_npr)}
          <input required minlength="4" maxlength="60" placeholder="Bank / eSewa / Khalti reference" class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-normal"></label>
        <button class="rounded-lg bg-slate-900 hover:bg-slate-700 px-4 py-2 text-sm font-semibold text-white">I have paid</button>
      </form>` : ''}
      <p data-say class="hidden text-xs font-semibold"></p>
      <div class="border-t border-slate-200 pt-2.5">${depositPart(c, o)}</div></div>`;
    wireDeposit(box, o);
    const f = box.querySelector('form:not([data-deposit])');
    if (f) f.onsubmit = async (e) => {
      e.preventDefault();
      const ref = f.querySelector('input').value.trim(), btn = f.querySelector('button'), say = box.querySelector('[data-say]');
      btn.disabled = true;
      try {
        const opt = { method: 'POST', headers: o.headers() };
        let url = o.url;
        if (o.body) { opt.headers = { ...opt.headers, 'Content-Type': 'application/json' }; opt.body = JSON.stringify({ payment_ref: ref }); }
        else url += '?payment_ref=' + encodeURIComponent(ref);
        await call(url, opt);
        o.done();
      } catch (err) { say.textContent = err.message; say.className = 'text-xs font-semibold text-red-700'; btn.disabled = false; }
    };
  }

  async function admin(box, headers) {
    if (!box) return;
    let d;
    try { d = await call('/api/finance/commission-limits', { headers: headers() }); } catch (e) { box.innerHTML = `<p class="text-sm text-red-700">${esc(e.message)}</p>`; return; }
    const H = () => ({ ...headers(), 'Content-Type': 'application/json' });
    const inp = 'rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-sm w-28';
    const tag = { BLOCKED: ['Stopped', 'bg-red-100 text-red-800'], NEAR: ['Near the limit', 'bg-orange-100 text-orange-800'], OK: ['Can work', 'bg-emerald-100 text-emerald-800'] };
    box.innerHTML = `<div class="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
      <div class="p-5 border-b border-slate-200 space-y-3">
        <div><h3 class="font-bold text-slate-900 text-base">Unpaid commission</h3>
        <p class="text-xs text-slate-600 mt-0.5">Truck owners, drivers with their own truck, and machine owners cannot take new work when they owe more than their limit, or do not pay within the days below. Work already accepted can be finished.</p></div>
        <form data-rules class="space-y-3">
          <p class="text-xs font-semibold text-slate-700">Most they may owe for each approved vehicle (Rs). Someone with several vehicles gets all of them added together.</p>
          <div class="grid grid-cols-2 sm:grid-cols-4 gap-3">${d.limits.map((l) => `<label class="text-xs text-slate-700">${esc(l.label)}<br><input data-size="${esc(l.key)}" type="number" min="0" step="1" required value="${Number(l.npr)}" class="${inp} mt-1"></label>`).join('')}</div>
          <div class="flex flex-wrap items-end gap-3">
          <label class="text-xs font-semibold text-slate-700">Days to pay<br><input name="days" type="number" min="0" max="365" step="1" required value="${Number(d.grace_days)}" class="${inp} mt-1"></label>
          <button class="rounded-lg bg-slate-900 hover:bg-slate-700 px-4 py-2 text-xs font-semibold text-white">Save for everyone</button>
          <span class="text-xs text-slate-600">0 rupees = they must pay after every trip.</span></div>
        </form>
        <p data-say class="text-xs font-semibold"></p>
        <p class="text-sm text-slate-800"><b>${rs(d.total_due_npr)}</b> unpaid in total · <b>${d.blocked}</b> stopped now · <b>${rs(d.deposits_npr)}</b> deposits held</p>
      </div>
      <div class="divide-y divide-slate-100">${d.partners.length ? d.partners.map((p) => `
        <div class="p-4 flex flex-wrap items-center justify-between gap-3 text-sm">
          <div class="min-w-[180px]"><p class="font-semibold text-slate-900">${esc(p.name)} <span class="ml-1 px-2 py-0.5 rounded-full text-[11px] font-bold ${tag[p.state][1]}">${tag[p.state][0]}</span></p>
            <p class="text-xs text-slate-600">${esc(p.kind)} · <a class="text-sky-700 hover:underline" href="tel:${esc(p.phone)}">${esc(p.phone)}</a></p>
            <p class="text-xs text-slate-600">Owes <b>${rs(p.due_npr)}</b> of ${rs(p.limit_npr)}${p.checking_npr ? ` · ${rs(p.checking_npr)} to check above` : ''}${p.pay_by ? ` · pay by ${esc(p.pay_by)}` : ''}${p.pass_until ? ` · extra time until ${esc(p.pass_until)}` : ''}</p>
            ${p.deposit_npr > 0 ? `<details class="text-xs text-slate-600"><summary class="cursor-pointer">Deposit <b>${rs(p.deposit_npr)}</b> · <span class="text-sky-700">give money back</span></summary>
              <form data-back="${p.partner_id}" class="flex flex-wrap items-end gap-2 mt-1.5">
                <label class="text-[11px] font-semibold">Amount (Rs)<br><input name="amount" type="number" min="1" max="${Number(p.deposit_npr)}" step="0.01" required value="${Number(p.deposit_npr)}" class="${inp}"></label>
                <label class="text-[11px] font-semibold">Bank reference<br><input name="ref" required minlength="4" class="${inp}"></label>
                <button class="rounded-lg border border-slate-300 bg-white hover:bg-slate-50 px-3 py-1.5 text-xs font-semibold text-slate-800">I sent it back</button></form></details>` : ''}</div>
          <form data-id="${p.partner_id}" class="flex flex-wrap items-end gap-2">
            <label class="text-[11px] font-semibold text-slate-600">Own limit (Rs)<br><input name="limit" type="number" min="0" step="1" placeholder="${Number(p.normal_limit_npr)}" value="${p.own_limit ? Number(p.limit_npr) : ''}" class="${inp}"></label>
            <label class="text-[11px] font-semibold text-slate-600">Extra days from today<br><input name="days" type="number" min="0" max="90" step="1" placeholder="0" class="${inp}"></label>
            <button class="rounded-lg border border-slate-300 bg-white hover:bg-slate-50 px-3 py-1.5 text-xs font-semibold text-slate-800">Save</button>
          </form></div>`).join('') : '<p class="p-5 text-sm text-slate-600">Nobody owes commission now.</p>'}</div></div>`;
    const say = (t, bad) => { const s = box.querySelector('[data-say]'); s.textContent = t; s.className = 'text-xs font-semibold ' + (bad ? 'text-red-700' : 'text-emerald-700'); };
    const send = async (url, body, method = 'PUT') => {
      try { const r = await call(url, { method, headers: H(), body: JSON.stringify(body) }); await admin(box, headers); say(r.message); } catch (e) { say(e.message, true); }
    };
    box.querySelector('[data-rules]').onsubmit = (e) => { e.preventDefault(); const limits = {}; e.target.querySelectorAll('[data-size]').forEach((i) => { limits[i.dataset.size] = Number(i.value); }); send('/api/finance/commission-limits/rules', { limits, grace_days: Number(e.target.elements.days.value) }); };
    box.querySelectorAll('[data-back]').forEach((f) => { f.onsubmit = (e) => { e.preventDefault(); send(`/api/finance/deposits/${f.dataset.back}/refund`, { amount_npr: Number(f.elements.amount.value), payment_ref: f.elements.ref.value.trim() }, 'POST'); }; });
    box.querySelectorAll('[data-id]').forEach((f) => { f.onsubmit = (e) => { e.preventDefault(); const v = f.elements; send('/api/finance/commission-limits/partners/' + f.dataset.id, { limit_npr: v.limit.value === '' ? null : Number(v.limit.value), extra_days: Number(v.days.value || 0) }); }; });
  }

  window.KCommission = { show, admin };
})();
