// The search box: typing, spelling mistakes, places.   node tests/test_warehouse_search.js
const assert = require('assert');
const { search } = require('../mobile/src/search.js');

const P = { kalanki: [27.6935, 85.281], kalimati: [27.699, 85.299], balaju: [27.734, 85.302], teku: [27.696, 85.306], koteshwor: [27.678, 85.349],
  baneshwor: [27.6915, 85.342], 'new baneshwor': [27.6915, 85.342], bhaktapur: [27.671, 85.4298], pokhara: [28.2096, 83.9856], thimi: [27.68, 85.388], kathmandu: [27.709, 85.315] };
const W = [
  { id: 1, title: 'Balaju Cold Store', neighborhood_landmark: 'Balaju', municipality: 'Kathmandu', district: 'Kathmandu', space_type: 'COLD_STORAGE', features: ['CCTV Surveillance'], latitude: 27.734, longitude: 85.302 },
  { id: 2, title: 'Ring Road Godown', neighborhood_landmark: 'Kalanki Chowk', municipality: 'Kathmandu', district: 'Kathmandu', space_type: 'COVERED_GODOWN', features: ['Loading Dock'], latitude: 27.694, longitude: 85.282 },
  { id: 3, title: 'Duwakot Racked Warehouse', neighborhood_landmark: 'Duwakot', municipality: 'Changunarayan', district: 'Bhaktapur', space_type: 'RACKED_WAREHOUSE', features: [], latitude: 27.7, longitude: 85.41 },
  { id: 4, title: 'Airport Shutter', neighborhood_landmark: 'Koteshwor', municipality: 'Kathmandu', district: 'Kathmandu', space_type: 'COMMERCIAL_SHUTTER', features: [], latitude: 27.678, longitude: 85.349 },
];
const ids = (t, o) => search(W, t, P, o).items.map((w) => w.id);

assert.deepStrictEqual(ids(''), [1, 2, 3, 4]);
assert.deepStrictEqual(ids('warehouse '), [1, 2, 3, 4]);                     // filler words alone do not hide anything
for (const t of ['b', 'ba', 'bal', 'bala', 'balaju', 'BALAJU', 'balju', 'balaaju', 'blaaju', 'valaju']) assert.strictEqual(ids(t)[0], 1, t);
for (const t of ['kalanki', 'kalnki', 'kalank', 'kalnk', 'klanki', 'near kalanki', 'kalanky']) assert.strictEqual(ids(t)[0], 2, t);
for (const t of ['koteshwor', 'koteswor', 'koteshwar', 'kotesor', 'kotshwor', 'koteshw']) assert.strictEqual(ids(t)[0], 4, t);
for (const t of ['bhaktapur', 'bhaktpur', 'baktapur', 'duwakot', 'dhuwakot', 'racked']) assert.strictEqual(ids(t)[0], 3, t);
assert.strictEqual(ids('cold')[0], 1);
assert.strictEqual(ids('godam')[0], 2);
assert.deepStrictEqual(ids('cold kathmandu'), [1]);                          // every word must fit
assert.deepStrictEqual(ids('cctv'), [1]);
assert.deepStrictEqual(ids('zzzzqq'), []);
assert.deepStrictEqual(ids('बालाजु'), []);

const near = search(W, 'kalimati', P);                                      // no warehouse is called Kalimati: the nearest come
assert.strictEqual(near.place, 'Kalimati');
assert.strictEqual(near.items[0].id, 2);
assert.ok(near.items[0].near_km < 3 && !near.far);
assert.strictEqual(search(W, 'new baneshwor', P).place, 'New Baneshwor');
const far = search(W, 'pokhara', P);
assert.ok(far.far && far.items.length === 4);
assert.deepStrictEqual(ids('kalimati', { radius: 3 }), [2]);
assert.strictEqual(W[1].near_km, undefined);                                // the loaded list itself is not changed

const big = Array.from({ length: 1000 }, (_, i) => ({ ...W[i % 4], id: i }));
const t0 = Date.now();
search(big, 'koteshwar loading', P);
assert.ok(Date.now() - t0 < 300, `slow: ${Date.now() - t0} ms`);
console.log('search ok');
