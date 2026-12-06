/** A warehouse's id from /api/incharge/assigned-warehouses. */
export const siteId = (w) => (w ? w.warehouse_id || w.id : null);
