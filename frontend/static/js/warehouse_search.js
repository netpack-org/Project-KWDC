/* Warehouse search used by the Client app and the website. It runs on the list already loaded, so results change
   with every letter. Small spelling mistakes are forgiven (kalnki, koteswor, bhaktpur), and naming a place also
   brings the warehouses near it, nearest first.
   The website copy is frontend/static/js/warehouse_search.js: keep both files the same (a test checks it). */
(function () {
  const FILLER = new Set(['near', 'nearby', 'around', 'in', 'at', 'the', 'a', 'of', 'for', 'to', 'and', 'or', 'with', 'on', 'my', 'me', 'rent',
    'lease', 'warehouse', 'warehouses', 'storage', 'space', 'area', 'place']);
  const SAME = { godam: 'godown', gudam: 'godown', goodown: 'godown', ktm: 'kathmandu', bkt: 'bhaktapur', ltp: 'lalitpur', brt: 'biratnagar', fridge: 'cold', chiso: 'cold' };
  const NEAR_KM = 8;

  const split = (x) => String(x || '').toLowerCase().replace(/[^a-z0-9\u0900-\u097f]+/g, ' ').trim().split(' ').filter(Boolean);
  /** One spelling for sounds people write in different ways: Koteshwor / Koteswar, Baneshwor / Vaneshwor. */
  const sound = (w) => w.replace(/sh/g, 's').replace(/ph/g, 'f').replace(/ee/g, 'i').replace(/oo/g, 'u').replace(/[vw]/g, 'b')
    .replace(/z/g, 'j').replace(/(.)\1+/g, '$1');

  /** Letters to add, drop, change or swap to turn a into b. Stops counting above max. */
  function mistakes(a, b, max) {
    if (Math.abs(a.length - b.length) > max) return max + 1;
    let before = null;
    let prev = Array.from({ length: b.length + 1 }, (_, i) => i);
    for (let i = 1; i <= a.length; i += 1) {
      const row = [i];
      for (let j = 1; j <= b.length; j += 1) {
        const c = a[i - 1] === b[j - 1] ? 0 : 1;
        row[j] = Math.min(prev[j] + 1, row[j - 1] + 1, prev[j - 1] + c);
        if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) row[j] = Math.min(row[j], before[j - 2] + 1);
      }
      if (Math.min(...row) > max) return max + 1;
      before = prev;
      prev = row;
    }
    return prev[b.length];
  }

  /** How well a typed word fits a word of the warehouse: 1 = the same, 0 = not at all. */
  function fit(typed, word) {
    if (typed === word) return 1;
    if (word.startsWith(typed)) return 0.9;
    if (typed.length >= 3 && word.includes(typed)) return 0.7;
    if (typed.length < 4 || /\d/.test(typed)) return 0;
    const a = sound(typed);
    const b = sound(word);
    if (a === b) return 0.85;
    if (a.length >= 3 && b.startsWith(a)) return 0.8;
    const max = typed.length >= 7 ? 2 : 1;
    let n = b.length >= 4 ? mistakes(a, b, max) : max + 1;
    // still typing: "kalnk" is compared with the beginning of "kalanki" as well
    for (let len = a.length - 1; len <= a.length + 1 && n > 0; len += 1) {
      if (len >= 4 && len < b.length) n = Math.min(n, mistakes(a, b.slice(0, len), max) + 0.5);
    }
    if (n > max + 0.5 || (n > 1.5 && a[0] !== b[0])) return 0;
    return 0.65 - n * 0.1;
  }

  const best = (typed, words) => words.reduce((m, w) => Math.max(m, fit(typed, w)), 0);

  function km(aLat, aLng, bLat, bLng) {
    const r = Math.PI / 180;
    const h = Math.sin(((bLat - aLat) * r) / 2) ** 2 + Math.cos(aLat * r) * Math.cos(bLat * r) * Math.sin(((bLng - aLng) * r) / 2) ** 2;
    return 12742 * Math.asin(Math.sqrt(h));
  }

  /** The place named in the text: { name, lat, lng, used: words it took } or null. */
  function placeIn(words, places) {
    let top = null;
    Object.keys(places || {}).forEach((name) => {
      const parts = name.split(' ');
      for (let i = 0; i + parts.length <= words.length; i += 1) {
        const scores = parts.map((p, k) => (words[i + k].length >= 4 || words[i + k] === p ? fit(words[i + k], p) : 0));
        const low = Math.min(...scores);
        // a longer name wins when both fit the same: "new baneshwor" before "baneshwor"
        if (low >= 0.45 && low !== 0.7 && (!top || low + parts.length * 0.01 > top.score)) {
          top = { score: low + parts.length * 0.01, name, lat: places[name][0], lng: places[name][1], used: words.slice(i, i + parts.length) };
        }
      }
    });
    return top;
  }

  function wordsOf(w) {
    return {
      main: split([w.title, w.neighborhood_landmark, w.municipality, w.district].join(' ')),
      extra: split([w.space_type, ...(w.features || [])].join(' ')),
    };
  }

  /**
   * search(list, 'kalnki cold', places, { radius }) -> { items, place, far }
   * items: matching warehouses, best first; near_km is set when a place was named.
   * place: the name understood ("Kalanki"). far: true when nothing is close and the nearest ones are shown instead.
   */
  function search(list, text, places, { radius = 0 } = {}) {
    const words = split(text).map((x) => SAME[x] || x);
    const useful = words.filter((x) => !FILLER.has(x));
    if (!useful.length) return { items: list, place: null, far: false };
    const place = placeIn(useful, places);
    const score = (row, need) => {
      let sum = 0;
      for (const x of need) {
        const s = Math.max(best(x, row.main), best(x, row.extra) * 0.6);
        if (!s) return 0;
        sum += s;
      }
      return sum / (need.length || 1);
    };
    const rest = place ? useful.filter((x) => !place.used.includes(x)) : [];
    const named = [];
    const near = [];
    list.forEach((w) => {
      const row = wordsOf(w);
      const s = score(row, useful);
      const has = place && w.latitude != null && w.longitude != null;
      const d = has ? km(place.lat, place.lng, Number(w.latitude), Number(w.longitude)) : null;
      const item = d === null ? w : { ...w, near_km: Math.round(d * 10) / 10 };
      if (radius && d !== null && d > radius) return;
      if (s) named.push({ item, s, d });
      else if (d !== null && (!rest.length || score(row, rest))) near.push({ item, s: 0, d });
    });
    const byPlace = (a, b) => (a.d === null ? 1e9 : a.d) - (b.d === null ? 1e9 : b.d);
    named.sort((a, b) => b.s - a.s || byPlace(a, b));
    near.sort(byPlace);
    const close = near.filter((x) => x.d <= (radius || NEAR_KM));
    let items = [...named, ...close];
    const far = !items.length && !radius && near.length > 0;
    if (far) items = near.slice(0, 5);
    const nice = place ? place.name.replace(/\b[a-z]/g, (c) => c.toUpperCase()) : null;
    return { items: items.map((x) => x.item), place: nice, far };
  }

  if (typeof module !== 'undefined' && module.exports) module.exports = { search };
  else globalThis.WarehouseSearch = { search };
}());
