export interface GatePassLinkedStock {
  stock_item_id: number;
  quantity: number;
}

export interface GatePassMeta {
  remarks: string;
  unit_type: string;
  batch_group_id: string | null;
  linked: GatePassLinkedStock[];
}

export function serializeGatePassMeta(meta: GatePassMeta): string {
  return JSON.stringify({
    __gp: true,
    remarks: meta.remarks || '',
    unit_type: meta.unit_type || 'pallet',
    batch_group_id: meta.batch_group_id || null,
    linked: Array.isArray(meta.linked) ? meta.linked : [],
  });
}

export function parseGatePassMeta(
  raw: string | null | undefined,
  fallbackStockItemId?: number | null,
  fallbackQty?: number
): GatePassMeta {
  const defaultLinked: GatePassLinkedStock[] = fallbackStockItemId
    ? [{ stock_item_id: fallbackStockItemId, quantity: Math.max(1, Number(fallbackQty || 1)) }]
    : [];
  if (!raw) {
    return { remarks: '', unit_type: 'pallet', batch_group_id: null, linked: defaultLinked };
  }
  const trimmed = raw.trim();
  if (trimmed.startsWith('{"__gp":true')) {
    try {
      const parsed = JSON.parse(trimmed) as {
        remarks?: string;
        unit_type?: string;
        batch_group_id?: string | null;
        linked?: GatePassLinkedStock[];
      };
      const linked =
        Array.isArray(parsed.linked) && parsed.linked.length > 0
          ? parsed.linked.map((x) => ({
              stock_item_id: Number(x.stock_item_id),
              quantity: Math.max(1, Number(x.quantity || 1)),
            }))
          : defaultLinked;
      return {
        remarks: String(parsed.remarks || ''),
        unit_type: String(parsed.unit_type || 'pallet'),
        batch_group_id: parsed.batch_group_id ? String(parsed.batch_group_id) : null,
        linked,
      };
    } catch {
      // fall back to plain string
    }
  }
  return { remarks: trimmed, unit_type: 'pallet', batch_group_id: null, linked: defaultLinked };
}

export interface InchargeLogNoteMeta {
  summary: string;
  detailed_notes: string;
}

export function serializeInchargeLogNotes(summary: string, detailedNotes: string): string {
  return JSON.stringify({
    __log: true,
    summary: summary.trim(),
    detailed_notes: detailedNotes.trim(),
  });
}

export function parseInchargeLogNotes(raw: string | null | undefined): InchargeLogNoteMeta {
  if (!raw) return { summary: '', detailed_notes: '' };
  const trimmed = raw.trim();
  if (trimmed.startsWith('{"__log":true')) {
    try {
      const parsed = JSON.parse(trimmed) as { summary?: string; detailed_notes?: string };
      return {
        summary: String(parsed.summary || ''),
        detailed_notes: String(parsed.detailed_notes || ''),
      };
    } catch {
      // fallback
    }
  }
  const lines = trimmed.split('\n');
  return {
    summary: lines[0] || trimmed,
    detailed_notes: lines.slice(1).join('\n').trim() || trimmed,
  };
}
