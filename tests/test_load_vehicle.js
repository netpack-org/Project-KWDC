// node tests/test_load_vehicle.js
const fs = require('fs'); const assert = require('assert'); const path = require('path');
const a = fs.readFileSync(path.join(__dirname, '../mobile/src/load.js'), 'utf8');
assert.strictEqual(a.replace(/\r/g, ''), fs.readFileSync(path.join(__dirname, '../frontend/static/js/load_vehicle.js'), 'utf8').replace(/\r/g, ''), 'both copies must be the same');
const m = { exports: {} }; new Function('module', a)(m); const L = m.exports;
for (const [t, kg] of [['2000KGS', 2000], ['2,000', 2000], ['1,20,000', 120000], ['2 ton', 2000], ['1.5t', 1500], ['5 quintal', 500], ['२००० केजी', 2000], ['', 0], ['abc', 0], [null, 0]]) assert.strictEqual(L.kgOf(t), kg, String(t));
for (const [t, kg] of [['40 BAGS CEMENT', 2000], ['40 bags of cement', 2000], ['40 cement bags', 2000], ['४० बोरा सिमेन्ट', 2000], ['100 bags rice 25 kg', 2500], ['40 x 25 kg rice', 1000],
  ['40 bags cement 2000 kg', 2000], ['2 ton cement', 2000], ['1000 bricks', 2500], ['10 boxes 20kg', 200], ['3 kg cake', 3], ['20 boxes toys', 0], ['cement', 0], ['sofa set 2', 0], ['', 0]]) assert.strictEqual((L.estimate(t) || { kg: 0 }).kg, kg, t);
const pick = (kg, s) => (L.suggest(kg, s) || {}).size;
assert.deepStrictEqual([5, 25, 26, 500, 1500, 2000, 9000, 15000, 30000].map((k) => pick(k)),
  ['TWO_WHEELER', 'TWO_WHEELER', 'THREE_WHEELER', 'THREE_WHEELER', 'MINI_TRUCK', 'MEDIUM_PICKUP', 'SIX_WHEELER', 'TEN_WHEELER', 'CONTAINER_TRAILER']);
assert.strictEqual(L.suggest(0), null);
assert.strictEqual(L.suggest(40000).more, true);
const real = L.SIZES.map((s) => (s.size === 'MINI_TRUCK' ? { ...s, carries_kg: 2000 } : s));
assert.strictEqual(pick(2000, real), 'MINI_TRUCK');
assert.strictEqual(L.tooSmall('TWO_WHEELER', 2000), true); assert.strictEqual(L.tooSmall('MINI_TRUCK', 2000, real), false); assert.strictEqual(L.tooSmall('TWO_WHEELER', 0), false);
assert.strictEqual(L.estimateItems([{ name: 'OPC Cement', quantity: 10, unit_type: 'BOX' }]).kg, 500);
assert.strictEqual(L.estimateItems([{ name: 'OPC Cement', quantity: 10, unit_type: 'PALLET' }]), null);
assert.strictEqual(L.estimateItems([{ name: 'cement', quantity: 10 }, { name: 'toys', quantity: 1 }]), null);
assert.strictEqual(L.show(2000), '2,000');
console.log('load ok');
