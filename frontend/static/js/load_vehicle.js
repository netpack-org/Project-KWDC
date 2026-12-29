/* Which vehicle fits a load? Reads weights as people type them ("2000KGS", "2 ton", "40 bags cement").
   The same file is used by the app (mobile/src/load.js) and the website (frontend/static/js/load_vehicle.js): keep both identical. */
(function () {
  // What each size normally carries. The server may send higher numbers when a real vehicle carries more.
  const SIZES = [['TWO_WHEELER', 25], ['THREE_WHEELER', 500], ['MINI_TRUCK', 1500], ['MEDIUM_PICKUP', 3500],
    ['SIX_WHEELER', 10000], ['TEN_WHEELER', 20000], ['CONTAINER_TRAILER', 30000]].map(([size, carries_kg]) => ({ size, carries_kg }));

  const NUM = '(\\d+(?:\\.\\d+)?)';
  const UNIT = '(kgs?|kilos?|kilograms?|के\\.?\\s?जी\\.?|किलो|quintals?|qtl|kwintal|क्विन्टल|tonnes?|tons?|mt|t|टन)(?![a-z])';
  const PACK = '(bags?|sacks?|boras?|boris?|jholas?|boxes|box|cartons?|ctns?|cases?|crates?|drums?|pcs|pieces?|units?|rolls?|bundles?|बोरा|बोरी|झोला|थान|कार्टुन|बाकस)';
  // Usual weight of one bag / piece, in kg
  const KNOWN = [
    [/cement|ciment|simenti?|सिमेन्ट/, 50, true], [/fertili[sz]er|urea|\bdap\b|मल\b|युरिया/, 50, true], [/sugar|chini|चिनी/, 50, true],
    [/potato|onion|aalu|pyaj|आलु|प्याज/, 50, true], [/flour|maida|\batta\b|मैदा|आटा/, 50, true], [/\brice\b|chamal|चामल/, 30, true],
    [/\bbricks?\b|\bitta\b|इँटा|ईंटा/, 2.5, false], [/(gas|lpg) ?cylinders?|सिलिन्डर/, 30, false],
  ];

  function clean(text) {
    return String(text == null ? '' : text).toLowerCase()
      .replace(/[०-९]/g, (d) => String('०१२३४५६७८९'.indexOf(d)))
      .replace(/(\d),(?=\d)/g, '$1');
  }
  function toKg(n, unit) {
    const u = unit || 'kg';
    if (/^(t|mt|ton|टन)/.test(u)) return n * 1000;
    if (/^(q|kw|क्वि)/.test(u)) return n * 100;
    return n;
  }
  const tidy = (n) => Math.round(n * 10) / 10;

  /** The weight box: "2000", "2,000 kgs", "2 ton", "1.5t", "5 quintal". 0 when it is not a weight. */
  function kgOf(text) {
    const m = clean(text).match(new RegExp(NUM + '\\s*' + UNIT)) || clean(text).match(new RegExp(NUM));
    return m ? tidy(toKg(parseFloat(m[1]), m[2])) : 0;
  }
  /** Usual weight of one bag or piece of these goods, or 0. */
  function eachKg(name) {
    const k = KNOWN.find(([re]) => re.test(clean(name)));
    return k ? k[1] : 0;
  }
  /** Weight from the goods text. {kg, count, each} (count and each only when it was multiplied), or null. */
  function estimate(goods) {
    let t = clean(goods);
    const w = t.match(new RegExp(NUM + '\\s*' + UNIT));
    const weight = w ? toKg(parseFloat(w[1]), w[2]) : 0;
    if (w) t = t.replace(w[0], ' ');
    const packed = t.match(new RegExp(NUM + '\\s*(?:[a-z]+\\s+)?' + PACK));
    const known = KNOWN.find(([re]) => re.test(t));
    const plain = t.match(new RegExp('(?:^|\\s)' + NUM + '(?=\\s|$)'));
    const count = packed ? parseFloat(packed[1]) : plain && (weight || (known && !known[2])) ? parseFloat(plain[1]) : 0;
    if (weight) {        // "40 bags of 25 kg" is 25 kg each; "40 bags, 2000 kg" is the whole load
      return count > 1 && weight <= 100 ? { kg: tidy(count * weight), count, each: weight } : { kg: tidy(weight) };
    }
    if (!known || !count) return null;
    return { kg: tidy(count * known[1]), count, each: known[1] };
  }
  /** Several goods, [{name, quantity, unit_type}]: only when the weight of every one is known. */
  function estimateItems(items) {
    let kg = 0;
    for (const i of items || []) {
      const each = /pallet|container/i.test(i.unit_type || '') ? 0 : eachKg(i.name);
      if (!each) return null;
      kg += each * i.quantity;
    }
    return kg ? { kg: tidy(kg) } : null;
  }
  const carries = (size, sizes) => ((sizes && sizes.length ? sizes : SIZES).find((s) => s.size === size) || {}).carries_kg || 0;
  /** The smallest size that carries it. more: true = heavier than the biggest vehicle. */
  function suggest(kg, sizes) {
    if (!(kg > 0)) return null;
    const list = sizes && sizes.length ? sizes : SIZES;
    const hit = list.find((s) => s.carries_kg >= kg);
    return hit ? { size: hit.size, more: false } : { size: list[list.length - 1].size, more: true };
  }
  const tooSmall = (size, kg, sizes) => { const c = carries(size, sizes); return kg > 0 && c > 0 && kg > c; };
  const show = (kg) => String(kg).replace(/\B(?=(\d{3})+(?!\d))/g, ',');

  const out = { SIZES, kgOf, eachKg, estimate, estimateItems, suggest, tooSmall, show };
  if (typeof module !== 'undefined' && module.exports) module.exports = out;
  else globalThis.LoadVehicle = out;
}());
