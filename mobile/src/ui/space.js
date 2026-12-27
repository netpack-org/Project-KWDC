// How space is leased. Most warehouses: by the sq ft. A Racked Warehouse also by pallet place, by whole bay or as a
// whole building; the server sends the ways that are free now as `offers` (backend/services/lease_units.py).
export const UNIT_LABEL = { AREA: 'Floor area (sq ft)', PLACE: 'Pallet places', BAY: 'Whole bays', BUILDING: 'The whole building' };
export const UNIT_QUESTION = { AREA: 'Space needed (sq ft)', PLACE: 'How many pallet places?', BAY: 'How many bays?' };

export const n = (v) => Number(v || 0).toLocaleString('en-IN');

/** "5 pallet places", "1,200 sq ft" ... for a lease, booking or request. */
export function spaceText(x) {
  return x.space_text || `${n(x.allocated_billed_sqft || x.allocated_sqft || x.requested_sqft || x.required_sqft || x.sqft)} sq ft`;
}

export function freeText(o) {
  if (o.unit === 'BUILDING') return 'Whole building free';
  return `${n(o.free)} ${{ AREA: 'sq ft', PLACE: 'pallet places', BAY: 'whole bays' }[o.unit]} free`;
}
