/* Weight box + "the vehicle that fits" for the website's booking forms. Rules are in load_vehicle.js.
   LoadPicker.attach({ select, weight?, goods?: () => text, guess?: () => ({kg}) }) -> { kg(), refresh() }
   Without `weight`, a weight box is added above the vehicle list. The size is chosen by itself until the client picks one. */
(function () {
  const L = window.LoadVehicle;
  let sizes = null;
  const waiting = new Set();
  fetch('/api/freight/vehicle-sizes').then((r) => (r.ok ? r.json() : null)).then((d) => {
    if (Array.isArray(d)) { sizes = d; waiting.forEach((f) => f()); }
  }).catch(() => {});
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  function attach({ select, weight, goods, guess }) {
    if (!select) return { kg: () => undefined, refresh() {} };
    if (select._loadPicker) { select._loadPicker.refresh(); return select._loadPicker; }
    let own = false;
    if (!weight) {
      const box = document.createElement('div');
      box.className = 'mb-2';
      box.innerHTML = '<label class="block text-xs font-bold text-slate-700 mb-1">Weight of goods (kg)</label><input type="text" inputmode="decimal" placeholder="e.g. 800" class="w-full px-3 py-2 rounded-xl border border-slate-300 bg-white text-slate-900">';
      select.before(box);
      weight = box.querySelector('input');
      weight.id = `${select.id || `load${Math.round(performance.now())}`}_kg`;
      box.querySelector('label').htmlFor = weight.id;
    }
    const usual = weight.placeholder;
    const note = document.createElement('div');
    note.className = 'mt-1 text-xs text-slate-600';
    note.setAttribute('aria-live', 'polite');
    select.after(note);
    const value = (size) => [...select.options].find((o) => o.value.toUpperCase() === size);
    const name = (size) => { const o = value(size); return o ? o.textContent.split(' (')[0].trim() : size; };
    const estimate = () => (guess && guess()) || (goods ? L.estimate(goods()) : null);
    const kg = () => L.kgOf(weight.value) || (estimate() || {}).kg || undefined;

    function refresh() {
      const typed = L.kgOf(weight.value);
      const est = typed ? null : estimate();
      const n = typed || (est ? est.kg : 0);
      weight.placeholder = est ? `About ${L.show(est.kg)} kg` : usual;
      const best = L.suggest(n, sizes);
      if (!best) { note.textContent = 'Type the weight and we choose the vehicle that fits.'; return; }
      const how = est ? `We count ${est.count ? `${L.show(est.count)} × ${est.each} kg = ` : ''}${L.show(est.kg)} kg. Type the weight if it is different.` : '';
      if (!own && value(best.size) && select.value !== value(best.size).value) {
        select.value = value(best.size).value;
        select.dispatchEvent(new Event('change', { bubbles: true }));
      }
      const same = select.value.toUpperCase() === best.size;
      const small = L.tooSmall(select.value.toUpperCase(), n, sizes);
      note.innerHTML = `${how ? `<div>${esc(how)}</div>` : ''}${best.more
        ? `<div class="font-bold text-orange-800">${L.show(n)} kg is more than one vehicle carries. Please make more than one booking.</div>`
        : same ? `<div class="font-bold text-emerald-700">✓ ${esc(name(best.size))} fits ${L.show(n)} kg.</div><div>For light but big goods, choose a bigger one.</div>`
          : `${small ? `<div class="font-bold text-orange-800">${esc(name(select.value.toUpperCase()))} is too small for ${L.show(n)} kg.</div>` : ''}
             <button type="button" class="mt-1 font-bold text-sky-700 underline">Use ${esc(name(best.size))} (fits ${L.show(n)} kg)</button>`}`;
      const b = note.querySelector('button');
      if (b) b.addEventListener('click', () => { own = false; refresh(); });
    }
    select.addEventListener('change', (e) => { if (e.isTrusted) { own = true; refresh(); } });
    weight.addEventListener('input', refresh);
    if (select.form) select.form.addEventListener('reset', () => { own = false; setTimeout(refresh, 0); });
    waiting.add(refresh);
    refresh();
    return (select._loadPicker = { kg, refresh });
  }
  window.LoadPicker = { attach };
}());
