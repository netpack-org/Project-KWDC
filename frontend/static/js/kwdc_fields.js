// Shared form parts (2027-01-01): calendar for every date box, map pin, bill upload, delivery code screen, lease length, small forms.
(function () {
  'use strict';
  if (window.KFields) return;
  const esc = (v) => window.escapeHtml(v);
  const S = (css) => css.replace(/\s+/g, ' ');
  const style = document.createElement('style');
  style.textContent = S(`
    .kf-cal{position:fixed;z-index:2147483000;background:#fff;border:1px solid #cbd5e1;border-radius:14px;box-shadow:0 18px 40px rgba(15,23,42,.25);padding:12px;width:292px;max-width:calc(100vw - 16px);font:14px/1.2 Inter,system-ui,sans-serif;color:#0f172a}
    .kf-cal header{display:flex;align-items:center;justify-content:space-between;margin-bottom:8px;font-weight:700}
    .kf-cal button{border:0;background:none;cursor:pointer;color:inherit;font:inherit;border-radius:9px;height:38px;min-width:38px}
    .kf-cal .g{display:grid;grid-template-columns:repeat(7,1fr);text-align:center}.kf-cal .g span{color:#64748b;font-size:12px;padding:4px 0}
    .kf-cal .g button:hover:not(:disabled){background:#f1f5f9}.kf-cal .g button:disabled{color:#cbd5e1;cursor:default}
    .kf-cal .g .on{background:#0f172a!important;color:#fff}.kf-cal .g .now{outline:2px solid #ea580c;outline-offset:-2px}
    .kf-cal footer{display:flex;justify-content:space-between;border-top:1px solid #e2e8f0;margin-top:8px;padding-top:6px;font-weight:600;color:#c2410c}
    .kf-wrap{position:relative;display:block;width:100%}.kf-wrap>input{padding-right:40px!important}
    .kf-wrap>.kf-open{position:absolute;right:0;top:0;bottom:0;width:40px;border:0;background:none;cursor:pointer;color:#475569;display:flex;align-items:center;justify-content:center}
    dialog.kf{border:0;border-radius:18px;padding:0;width:min(560px,calc(100vw - 24px));max-height:calc(100vh - 32px);box-shadow:0 30px 80px rgba(15,23,42,.4);font:15px/1.5 Inter,system-ui,sans-serif;color:#0f172a}
    dialog.kf::backdrop{background:rgba(15,23,42,.6)}.kf-in{padding:22px}.kf-in h3{font-size:19px;font-weight:800;margin:0 0 6px}
    .kf-b{display:inline-block;border:0;border-radius:12px;padding:12px 18px;font-weight:700;cursor:pointer;background:#0f172a;color:#fff}.kf-b.l{background:#f1f5f9;color:#0f172a}
    .kf-b:disabled{opacity:.55}.kf-row{display:flex;gap:10px;flex-wrap:wrap;margin-top:16px}
    .kf-i{width:100%;padding:10px 12px;border:1px solid #cbd5e1;border-radius:10px;background:#fff;font:inherit}.kf-l{display:block;font-size:13px;font-weight:700;margin:12px 0 4px}
    .kf-chip{border:1px solid #cbd5e1;background:#fff;border-radius:10px;padding:9px 12px;font-size:13px;font-weight:700;color:#334155;cursor:pointer}.kf-chip[aria-pressed=true]{background:#0f172a;border-color:#0f172a;color:#fff}
    .kf-chips{display:grid;gap:8px;grid-template-columns:repeat(auto-fit,minmax(118px,1fr))}`);
  document.head.appendChild(style);

  /* ------------------------------------------------ dates */
  const iso = (y, m, d) => `${String(y).padStart(4, '0')}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
  const today = () => new Date(Date.now() + 345 * 6e4).toISOString().slice(0, 10);          // the day in Nepal
  const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  /** 20260912 or 2026/9/12 -> 2026-09-12. null = not a date. */
  function parse(text) {
    const t = String(text || '').trim();
    const m = t.match(/^(\d{4})(\d{2})(\d{2})$/) || t.match(/^(\d{4})[-/. ](\d{1,2})[-/. ](\d{1,2})$/);
    if (!m) return null;
    const d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]));
    return d.getUTCMonth() === +m[2] - 1 && d.getUTCDate() === +m[3] && +m[1] > 1900 ? iso(+m[1], +m[2], +m[3]) : null;
  }
  const limit = (v) => (v === 'today' ? today() : v || '');
  let cal = null;
  const shut = () => { if (cal) { cal.remove(); cal = null; } };

  function check(input) {
    const v = input.value.trim(), min = limit(input.dataset.min), max = limit(input.dataset.max);
    const good = parse(v);
    if (good && good !== v) input.value = good;
    input.setCustomValidity(!v ? '' : !good ? 'Write the date like 2026-09-12 or choose it from the calendar.'
      : min && good < min ? (input.dataset.min === 'today' ? 'The date cannot be before today.' : `The date cannot be before ${min}.`)
        : max && good > max ? (input.dataset.max === 'today' ? 'The date cannot be after today.' : `The date cannot be after ${max}.`) : '');
    return !input.validationMessage || !input.validity.customError;
  }
  function openCal(input) {
    shut();
    const min = limit(input.dataset.min), max = limit(input.dataset.max), picked = parse(input.value);
    const first = picked || (min && min > today() ? min : today());
    let y = +first.slice(0, 4), m = +first.slice(5, 7);
    cal = document.createElement('div');
    cal.className = 'kf-cal';
    cal.setAttribute('role', 'dialog');
    cal.setAttribute('aria-label', 'Choose a date');
    const own = cal;
    const draw = () => {
      const lead = new Date(Date.UTC(y, m - 1, 1)).getUTCDay(), days = new Date(Date.UTC(y, m, 0)).getUTCDate();
      own.innerHTML = `<header><button type="button" data-go="-1" aria-label="Month before">‹</button><span>${MONTHS[m - 1]} ${y}</span><button type="button" data-go="1" aria-label="Next month">›</button></header>
        <div class="g">${['Su', 'Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa'].map((d) => `<span>${d}</span>`).join('')}${'<i></i>'.repeat(lead)}${Array.from({ length: days }, (_, i) => {
          const v = iso(y, m, i + 1);
          return `<button type="button" data-d="${v}" ${(min && v < min) || (max && v > max) ? 'disabled' : ''} class="${v === picked ? 'on' : v === today() ? 'now' : ''}">${i + 1}</button>`;
        }).join('')}</div><footer><button type="button" data-clear>Clear</button>${(!min || today() >= min) && (!max || today() <= max) ? `<button type="button" data-d="${today()}">Today</button>` : ''}</footer>`;
    };
    draw();
    own.addEventListener('mousedown', (e) => e.preventDefault());
    own.addEventListener('click', (e) => {
      const b = e.target.closest('button');
      if (!b) return;
      if (b.dataset.go) { m += +b.dataset.go; if (m < 1) { m = 12; y -= 1; } if (m > 12) { m = 1; y += 1; } draw(); return; }
      input.value = b.dataset.d || '';
      check(input);
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.dispatchEvent(new Event('change', { bubbles: true }));
      shut();
    });
    (input.closest('dialog') || document.body).appendChild(own);
    const r = input.getBoundingClientRect(), h = own.offsetHeight, w = own.offsetWidth;
    own.style.left = `${Math.max(8, Math.min(r.left, innerWidth - w - 8))}px`;
    own.style.top = `${r.bottom + h + 8 > innerHeight && r.top > h + 8 ? r.top - h - 6 : Math.min(r.bottom + 6, Math.max(8, innerHeight - h - 8))}px`;
  }
  function addDate(input) {
    if (input.dataset.kf) return;
    input.dataset.kf = '1';
    if (input.min) input.dataset.min = input.min;
    if (input.max) input.dataset.max = input.max;
    const v = input.value;
    input.type = 'text';
    input.value = v;
    input.inputMode = 'numeric';
    input.maxLength = 10;
    input.autocomplete = 'off';
    if (!input.placeholder) input.placeholder = 'YYYY-MM-DD';
    const wrap = document.createElement('span');
    wrap.className = 'kf-wrap';
    if (!/\bw-full\b/.test(input.className)) { wrap.style.display = 'inline-block'; wrap.style.width = '160px'; input.style.width = '100%'; }
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'kf-open'; b.tabIndex = -1; b.setAttribute('aria-label', 'Open the calendar');
    b.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><rect x="3" y="5" width="18" height="16" rx="3"/><path d="M3 10h18M8 3v4M16 3v4"/></svg>';
    wrap.appendChild(b);
    const show = () => openCal(input);
    b.addEventListener('mousedown', (e) => { e.preventDefault(); if (cal) shut(); else { input.focus(); show(); } });
    input.addEventListener('click', show);
    input.addEventListener('focus', show);
    input.addEventListener('blur', () => { shut(); if (!check(input)) input.reportValidity(); });
    input.addEventListener('keydown', (e) => { if (e.key === 'Escape' && cal) { e.stopPropagation(); e.preventDefault(); shut(); } else if (e.key === 'Enter') { check(input); shut(); } });
    input.addEventListener('input', () => {
      const d = input.value.replace(/\D/g, '');
      if (/^\d{8}$/.test(input.value) || (d.length === 8 && /^[\d-]+$/.test(input.value))) input.value = `${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6)}`;
      check(input);
      if (parse(input.value) && cal) openCal(input);
    });
  }
  const Q = 'input[type="date"]';
  const scan = (root) => root.querySelectorAll(Q).forEach(addDate);
  function start() {
    scan(document);
    new MutationObserver((list) => list.forEach((x) => x.addedNodes.forEach((n) => { if (n.nodeType === 1) { if (n.matches(Q)) addDate(n); else scan(n); } })))
      .observe(document.body, { childList: true, subtree: true });
    addEventListener('scroll', (e) => { if (cal && !cal.contains(e.target)) shut(); }, true);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();

  /* ------------------------------------------------ windows */
  function win(html) {
    const d = document.createElement('dialog');
    d.className = 'kf';
    d.innerHTML = `<div class="kf-in">${html}</div>`;
    document.body.appendChild(d);
    d.addEventListener('close', () => d.remove());
    d.showModal();
    return d;
  }
  /** The code the receiver gives to the driver, large, right after the order is placed. */
  function deliveryCode(code, number, after) {
    const d = win(`<div style="text-align:center">
      <h3>Your delivery code</h3><p style="margin:0;color:#475569">${esc(number || '')}</p>
      <div style="font:800 58px/1.1 ui-monospace,Consolas,monospace;letter-spacing:.18em;padding:22px 0 22px .18em;margin:16px 0;background:#fff7ed;border:2px dashed #ea580c;border-radius:16px;color:#9a3412">${esc(code)}</div>
      <p style="text-align:left;margin:0">Send this code to the person who receives the goods. They tell it to the driver <b>only after they have the goods</b>. The driver cannot finish the delivery without it.</p>
      <p style="text-align:left;margin:8px 0 0;color:#475569">You always find it again in your order list.</p>
      <div class="kf-row" style="justify-content:center"><button type="button" class="kf-b l" data-copy>Copy the code</button><a class="kf-b l" style="text-decoration:none" target="_blank" rel="noopener"
        href="https://wa.me/?text=${encodeURIComponent(`KTM-WDC delivery ${number || ''}: give this code to the driver after you have the goods: ${code}`)}">Send on WhatsApp</a><button type="button" class="kf-b" data-ok>Done</button></div></div>`);
    d.querySelector('[data-copy]').onclick = async (e) => { try { await navigator.clipboard.writeText(code); e.target.textContent = 'Copied'; } catch (x) { e.target.textContent = code; } };
    d.querySelector('[data-ok]').onclick = () => d.close();
    if (after) d.addEventListener('close', after);
  }
  /** A small form. fields: {name,label,type,value,options,min,max,required,hint}. Gives the values, or null. save(values) may throw a message. */
  function ask({ title, text, fields, ok, save }) {
    return new Promise((done) => {
      const box = (f) => f.type === 'select' ? `<select class="kf-i" name="${f.name}">${f.options.map(([v, l]) => `<option value="${esc(v)}" ${String(v) === String(f.value ?? '') ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>`
        : f.type === 'textarea' ? `<textarea class="kf-i" rows="3" name="${f.name}" ${f.required === false ? '' : 'required'}>${esc(f.value || '')}</textarea>`
          : f.type === 'checkbox' ? `<label style="display:flex;gap:10px;align-items:center;margin-top:12px"><input type="checkbox" name="${f.name}" ${f.value ? 'checked' : ''}> ${esc(f.label)}</label>`
            : f.type === 'file' ? `<div data-file="${f.name}"></div>`
              : `<input class="kf-i w-full" type="${f.type || 'text'}" name="${f.name}" value="${esc(f.value ?? '')}" ${f.min !== undefined ? `min="${f.min}"` : ''} ${f.max !== undefined ? `max="${f.max}"` : ''} ${f.step ? `step="${f.step}"` : ''} ${f.required === false ? '' : 'required'}>`;
      const d = win(`<h3>${esc(title)}</h3>${text ? `<p style="margin:0;color:#475569">${esc(text)}</p>` : ''}<form>${fields.map((f) => (f.type === 'checkbox' ? box(f) : `<label class="kf-l">${esc(f.label)}${f.required === false ? ' (optional)' : ''}</label>${box(f)}`) + (f.hint ? `<small style="color:#64748b">${esc(f.hint)}</small>` : '')).join('')}
        <p data-err style="color:#b91c1c;font-weight:600;margin:12px 0 0"></p><div class="kf-row"><button class="kf-b">${esc(ok || 'Save')}</button><button type="button" class="kf-b l" data-no>Cancel</button></div></form>`);
      const up = {};
      fields.filter((f) => f.type === 'file').forEach((f) => { up[f.name] = files(d.querySelector(`[data-file="${f.name}"]`), f); });
      let out = null;
      d.querySelector('[data-no]').onclick = () => d.close();
      d.addEventListener('close', () => done(out));
      d.querySelector('form').onsubmit = async (e) => {
        e.preventDefault();
        const b = e.submitter || d.querySelector('.kf-b'), v = {};
        fields.forEach((f) => { const el = e.target.elements[f.name]; v[f.name] = f.type === 'file' ? up[f.name].urls() : f.type === 'checkbox' ? el.checked : el.value.trim(); });
        b.disabled = true;
        try { if (save) await save(v); out = v; d.close(); } catch (x) { d.querySelector('[data-err]').textContent = x.message; }
        b.disabled = false;
      };
    });
  }

  /* ------------------------------------------------ files */
  const auth = () => { const t = localStorage.getItem('kwdc_token') || sessionStorage.getItem('kwdc_token'); return t && t !== 'null' ? { Authorization: `Bearer ${t}` } : {}; };
  /** Photos or PDFs of a paper. Gives {urls(), busy()}. */
  function files(el, { label, category, max }) {
    const list = [];
    let going = 0, note = '';
    const draw = () => {
      el.innerHTML = `<label class="kf-chip" style="display:inline-block">${esc(going ? 'Uploading…' : label)}<input type="file" accept="image/*,application/pdf" multiple hidden ${going ? 'disabled' : ''}></label>
        ${note ? `<div style="color:#b91c1c;font-size:13px;margin-top:6px">${esc(note)}</div>` : ''}${list.map((f, i) => `<div style="display:flex;gap:10px;align-items:center;font-size:13px;margin-top:6px"><span style="color:#047857;font-weight:700">✓</span><span style="overflow-wrap:anywhere">${esc(f.name)}</span><button type="button" data-i="${i}" style="color:#b91c1c;font-weight:700;background:none;border:0;cursor:pointer">Remove</button></div>`).join('')}`;
      el.querySelector('input').onchange = async (e) => {
        note = '';
        for (const f of [...e.target.files].slice(0, (max || 5) - list.length)) {
          if (f.size > 4 * 1024 * 1024) { note = `${f.name} is larger than 4 MB. Please take a smaller photo.`; continue; }
          going += 1; draw();
          try {
            const fd = new FormData(); fd.append('file', f); fd.append('category', category || 'INVOICE_PACKING_LIST');
            const r = await fetch('/api/uploads/file', { method: 'POST', headers: auth(), body: fd });
            const d = await r.json().catch(() => ({}));
            if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : 'The file could not be uploaded.');
            list.push({ name: f.name, url: d.url });
          } catch (x) { note = x.message; }
          going -= 1;
        }
        draw();
      };
      el.querySelectorAll('[data-i]').forEach((b) => { b.onclick = () => { list.splice(+b.dataset.i, 1); draw(); }; });
    };
    draw();
    return { urls: () => list.map((f) => f.url), busy: () => going > 0 };
  }

  /* ------------------------------------------------ map */
  const load = (tag, a) => new Promise((ok, no) => { const e = document.createElement(tag); Object.assign(e, a); e.onload = ok; e.onerror = () => no(new Error('The map could not be loaded.')); document.head.appendChild(e); });
  async function needMap() {
    if (window.L) return;
    await load('link', { rel: 'stylesheet', href: 'https://unpkg.com/leaflet@1.9.4/dist/leaflet.css' });
    await load('script', { src: 'https://unpkg.com/leaflet@1.9.4/dist/leaflet.js' });
  }
  /** Move the map until the pin is on the place. Gives {lat,lng} or null. */
  async function pickMap({ point, near, title }) {
    await needMap();
    return new Promise((done) => {
      const d = win(`<h3>${esc(title || 'Show the place on the map')}</h3><div style="display:flex;gap:8px;margin:10px 0"><input class="kf-i" placeholder="Find a place, e.g. Kalimati" value="${esc(near || '')}"><button type="button" class="kf-b l" data-find>Find</button></div>
        <div style="position:relative;height:min(46vh,360px);border-radius:14px;overflow:hidden"><div data-m style="position:absolute;inset:0"></div><svg style="position:absolute;left:50%;top:50%;transform:translate(-50%,-100%);z-index:999;pointer-events:none" width="36" height="46" viewBox="0 0 40 52"><path d="M20 51C10 36 2 29 2 19a18 18 0 1 1 36 0c0 10-8 17-18 32z" fill="#ea580c" stroke="#fff" stroke-width="2"/><circle cx="20" cy="19" r="7" fill="#fff"/></svg></div>
        <p data-note style="margin:8px 0 0;color:#475569;font-size:13px">Move the map until the pin is on the exact place.</p>
        <div class="kf-row"><button type="button" class="kf-b" data-use>Use this place</button><button type="button" class="kf-b l" data-here>Where I am now</button><button type="button" class="kf-b l" data-no>Cancel</button></div>`);
      const note = d.querySelector('[data-note]'), box = d.querySelector('input');
      const m = window.L.map(d.querySelector('[data-m]'), { attributionControl: false }).setView(point ? [point.lat, point.lng] : [27.7172, 85.324], point ? 17 : 12);
      window.L.tileLayer('https://{s}.google.com/vt/lyrs=m&x={x}&y={y}&z={z}', { maxZoom: 20, subdomains: ['mt0', 'mt1', 'mt2', 'mt3'] }).addTo(m);
      let moved = !!point, out = null;
      m.on('dragend zoomend', () => { moved = true; });
      m.on('click', (e) => { moved = true; m.panTo(e.latlng); });
      const go = (a, b) => { moved = true; m.setView([a, b], 17); };
      const find = async () => {
        if (box.value.trim().length < 3) return;
        try {
          const r = await (await fetch(`/api/maps/geocode?address=${encodeURIComponent(`${box.value.trim()}, Nepal`)}`)).json();
          if (r.found) go(Number(r.lat), Number(r.lng)); else note.textContent = 'Not found. Try another name or move the map by hand.';
        } catch (x) { note.textContent = 'Could not search. Move the map by hand.'; }
      };
      d.querySelector('[data-find]').onclick = find;
      box.onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); find(); } };
      d.querySelector('[data-here]').onclick = () => (navigator.geolocation ? navigator.geolocation.getCurrentPosition((p) => go(p.coords.latitude, p.coords.longitude), () => { note.textContent = 'Your browser did not share the place. Move the map by hand.'; }) : 0);
      d.querySelector('[data-no]').onclick = () => d.close();
      d.querySelector('[data-use]').onclick = () => {
        if (!moved) { note.textContent = 'First move the map until the pin is on the place.'; note.style.color = '#b91c1c'; return; }
        const c = m.getCenter(); out = { lat: +c.lat.toFixed(6), lng: +c.lng.toFixed(6) }; d.close();
      };
      d.addEventListener('close', () => { m.remove(); done(out); });
      setTimeout(() => m.invalidateSize(), 60);
      if (near && !point) find();
    });
  }

  /* ------------------------------------------------ lease length */
  const money = (n) => 'Rs. ' + Number(n || 0).toLocaleString('en-IN', { maximumFractionDigits: 2 });
  const len = (type, label, one, list) => ({ type, label, choices: list.map((v) => ({ value: v, label: `${v} ${one}${v === 1 ? '' : 's'}` })) });
  const LENGTHS = [len('DAILY', 'Days', 'day', [3, 7]), len('WEEKLY', 'Weeks', 'week', [2, 3]), len('MONTHLY', 'Months', 'month', [1, 3, 6, 12]), len('YEARLY', 'Years', 'year', [1, 2])];
  /** The usual prices from a 1-month price, for the calculator. Each warehouse can have its own. */
  const usual = (rate) => LENGTHS.map((g) => ({ ...g, choices: g.choices.map((c) => {
    const m = g.type === 'YEARLY' ? 12 : g.type === 'MONTHLY' ? c.value : 0;
    const r = g.type === 'DAILY' ? rate / 30 * 1.25 : g.type === 'WEEKLY' ? rate / 4 * 1.1 : rate * (m >= 12 ? 1.08 : m >= 6 ? 1.05 : m >= 3 ? 1.03 : 1);
    return { ...c, rate: Math.round(r * 100) / 100, share: r / rate, per: { DAILY: 'day', WEEKLY: 'week' }[g.type] || 'month' };
  }) }));
  /** options = lease_options of a warehouse. Draws a dropdown (days, weeks, months, years, please specify) and the lengths as buttons. */
  function lease(el, optionsIn, value, onChange, noOther) {
    const optionsNow = () => (typeof optionsIn === 'function' ? optionsIn() : optionsIn && optionsIn.length ? optionsIn : LENGTHS);
    let options = optionsNow();
    let type = value && options.some((o) => o.type === value.type) ? value.type : 'MONTHLY', n = value && value.value, text = '';
    const group = () => options.find((o) => o.type === type);
    const fix = () => { const g = group(); if (g && !g.choices.some((c) => c.value === n)) n = (type === 'MONTHLY' && g.choices.some((c) => c.value === 3) ? 3 : g.choices[0].value); };
    const get = () => (type === 'OTHER' ? { type, text } : { type, value: n, ...group().choices.find((c) => c.value === n) });
    const draw = () => {
      options = optionsNow();
      fix();
      const g = group();
      el.innerHTML = `<select class="kf-i" aria-label="Days, weeks, months or years">${options.map((o) => `<option value="${o.type}" ${o.type === type ? 'selected' : ''}>${esc(o.label)}</option>`).join('')}${noOther ? '' : `<option value="OTHER" ${type === 'OTHER' ? 'selected' : ''}>Another length (please specify)</option>`}</select>
        ${g ? `<div class="kf-chips" style="margin-top:10px">${g.choices.map((c) => `<button type="button" class="kf-chip" data-n="${c.value}" aria-pressed="${c.value === n}">${esc(c.label)}${c.rate ? `<span style="display:block;font-weight:500;font-size:11px;opacity:.8">${money(c.rate)} / sq ft / ${esc(c.per)}</span>` : ''}</button>`).join('')}</div>
          ${type === 'DAILY' ? '<p style="font-size:12px;color:#64748b;margin:8px 0 0">1 to 3 days are charged as 3 days, 4 to 7 days as 7 days.</p>' : ''}`
          : `<textarea class="kf-i" rows="2" maxlength="400" style="margin-top:10px" placeholder="How long do you need it? e.g. 3 years from March">${esc(text)}</textarea><p style="font-size:13px;color:#9a3412;margin:6px 0 0">KTM-WDC will contact you about this.</p>`}`;
      el.querySelector('select').onchange = (e) => { type = e.target.value; draw(); onChange(get()); };
      el.querySelectorAll('[data-n]').forEach((b) => { b.onclick = () => { n = +b.dataset.n; draw(); onChange(get()); }; });
      const t = el.querySelector('textarea');
      if (t) t.oninput = () => { text = t.value.trim(); };
    };
    draw();
    return { get, draw, set: (v) => { type = v.type; n = v.value; draw(); } };
  }

  /* ------------------------------------------------ fresh data: after every change, on coming back, and every few seconds */
  function live(fn, seconds) {
    let busy = false, last = 0;
    const run = async () => { if (busy || document.hidden) return; busy = true; last = Date.now(); try { await fn(); } catch (e) { /* next time */ } busy = false; };
    setInterval(run, (seconds || 20) * 1000);
    document.addEventListener('visibilitychange', () => { if (!document.hidden && Date.now() - last > 2000) run(); });
    addEventListener('focus', () => { if (Date.now() - last > 2000) run(); });
    return run;
  }

  window.KFields = { parse, today, deliveryCode, ask, files, pickMap, lease, usual, live, win, money };
})();
