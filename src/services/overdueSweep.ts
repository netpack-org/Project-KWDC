import { and, eq, inArray } from 'drizzle-orm';
import { db } from '../db/index.js';
import { auctions, bookings, taxInvoices, warehouses } from '../db/schema.js';
import {
  createNotificationDb,
  expireStaleSlaHoldsDb,
  getWarehouseByIdDb,
  listAllStockItemsDb,
} from '../db/queries.js';
import { ensureDatabaseSeeded } from '../db/seed.js';

type Booking = typeof bookings.$inferSelect;

/** Escalation order: a booking only ever moves forward through these stages. */
export const LIEN_STAGE_ORDER = [
  'PAYMENT_DUE',
  'OVERDUE_MONTH_1',
  'NOTICE_15_DAYS',
  'NOTICE_7_DAYS',
  'GATE_FROZEN_5_DAYS',
  'FINAL_NOTICE_48_HOURS',
  'FORFEITED_AUCTION',
] as const;

export const LIEN_STAGE_MESSAGES: Record<string, string> = {
  PAYMENT_DUE: 'Your KTM-WDC warehouse rent is due. Please settle payment to keep your lease in good standing.',
  OVERDUE_MONTH_1:
    "OVERDUE NOTICE (Month 1): Your warehouse rent is 30 days overdue. The statutory Warehouseman's Lien countdown has begun.",
  NOTICE_15_DAYS:
    "URGENT WARNING (15 Days Left): 15 days remain before KTM-WDC exercises its Warehouseman's Lien. Settle arrears promptly.",
  NOTICE_7_DAYS:
    'LEGAL DEMAND NOTICE (7 Days Left): Final week before cargo forfeiture. Outbound gate freeze follows in 48 hours.',
  GATE_FROZEN_5_DAYS:
    'SPACE & GATE FROZEN (5 Days Left): Outbound gate passes are locked until overdue rent is cleared in full.',
  FINAL_NOTICE_48_HOURS:
    'FINAL NOTICE (48 Hours): Your stored inventory will be forfeited and moved to the auction ledger unless paid in full.',
  FORFEITED_AUCTION:
    'LIEN EXECUTED & STOCK FORFEITED: The grace period expired without settlement. Stored cargo is catalogued for auction and the space released.',
};

/** Same thresholds as the legacy Python overdue_monitor.determine_lien_stage. */
export function determineLienStage(daysOverdue: number, durationType = 'MONTHLY'): string | null {
  const short = ['DAILY', 'WEEKLY'].includes(String(durationType).toUpperCase());
  const t = short ? [30, 28, 25, 23, 15, 1, 0] : [60, 58, 55, 53, 45, 30, 1];
  if (daysOverdue >= t[0]) return 'FORFEITED_AUCTION';
  if (daysOverdue >= t[1]) return 'FINAL_NOTICE_48_HOURS';
  if (daysOverdue >= t[2]) return 'GATE_FROZEN_5_DAYS';
  if (daysOverdue >= t[3]) return 'NOTICE_7_DAYS';
  if (daysOverdue >= t[4]) return 'NOTICE_15_DAYS';
  if (daysOverdue >= t[5]) return 'OVERDUE_MONTH_1';
  if (!short && daysOverdue >= t[6]) return 'PAYMENT_DUE';
  return null;
}

function stageRank(stage: string | null | undefined): number {
  return stage ? LIEN_STAGE_ORDER.indexOf(stage as (typeof LIEN_STAGE_ORDER)[number]) : -1;
}

/** Applies a lien stage to a booking: freeze gate, forfeit + auction, notify the client. */
export async function applyLienStage(b: Booking, rawStage: string): Promise<void> {
  const stage = rawStage.toUpperCase();
  const w = await getWarehouseByIdDb(b.warehouseId);
  const updates: Partial<typeof bookings.$inferInsert> = {
    lastReminderStage: stage,
    lastReminderAt: new Date(),
  };

  if (stage === 'GATE_FROZEN_5_DAYS' || stage === 'FINAL_NOTICE_48_HOURS') {
    updates.isGateFrozen = true;
  } else if (stage === 'FORFEITED_AUCTION' && !b.isForfeited) {
    updates.isGateFrozen = true;
    updates.isForfeited = true;
    updates.status = 'FORFEITED';

    const allStock = await listAllStockItemsDb();
    const heldStock = allStock.filter(
      (s) => s.clientId === b.clientId && s.warehouseId === b.warehouseId && s.totalQuantity > 0
    );
    const itemSummary =
      heldStock.length > 0
        ? heldStock.map((s) => `${s.itemName} (${s.totalQuantity} ${s.unitType})`).join(', ')
        : `Forfeited Commercial Cargo (${b.allocatedBilledSqft} sq ft lot)`;
    const arrears = b.totalMonthlyBill * 2;

    const existing = await db.select({ id: auctions.id }).from(auctions).where(eq(auctions.bookingId, b.id)).limit(1);
    if (existing.length === 0) {
      await db.insert(auctions).values({
        bookingId: b.id,
        warehouseId: b.warehouseId,
        clientId: b.clientId,
        overdueAmountNpr: arrears,
        reservePriceNpr: Math.round(arrears * 1.1),
        status: 'AUCTION_OPEN',
        notes: itemSummary,
      });
    }
    if (w) {
      await db
        .update(warehouses)
        .set({ availableSqft: Math.min(w.totalSqft, w.availableSqft + b.allocatedBilledSqft) })
        .where(eq(warehouses.id, w.id));
    }
  }

  await db.update(bookings).set(updates).where(eq(bookings.id, b.id));

  await createNotificationDb({
    userId: b.clientId,
    eventType: `LIEN_${stage}`,
    title: `Lien & Compliance Notice (${stage.replace(/_/g, ' ')})`,
    message: `${LIEN_STAGE_MESSAGES[stage] || 'Lease payment status updated.'} Lease #KW-${b.id} (${w?.title || 'Warehouse'}).`,
    relatedType: 'booking',
    relatedId: b.id,
  });
}

const DAY_MS = 86_400_000;

/**
 * Daily sweep (Vercel Cron → /api/cron/overdue-sweep):
 *  1. Expires 2-hour SLA holds that never got an advance payment.
 *  2. For active leases, measures days overdue from the later of lease end date or the
 *     oldest UNPAID storage invoice and escalates the lien stage (never backwards).
 */
export async function runOverdueSweep(): Promise<{
  sla_holds_expired: number;
  leases_checked: number;
  stages_advanced: { booking_id: number; from: string | null; to: string }[];
}> {
  await ensureDatabaseSeeded();
  const slaExpired = await expireStaleSlaHoldsDb(true);

  const active = await db
    .select()
    .from(bookings)
    .where(
      and(
        inArray(bookings.status, ['ACTIVE_LEASED', 'APPROVED_CONTRACT_DISPATCHED']),
        eq(bookings.isForfeited, false)
      )
    );

  const unpaid = await db.select().from(taxInvoices).where(eq(taxInvoices.paymentStatus, 'UNPAID'));
  const oldestUnpaidByBooking = new Map<number, number>();
  for (const inv of unpaid) {
    if (!inv.storageBookingId) continue;
    const t = new Date(inv.issuedAt).getTime();
    const prev = oldestUnpaidByBooking.get(inv.storageBookingId);
    if (prev === undefined || t < prev) oldestUnpaidByBooking.set(inv.storageBookingId, t);
  }

  const now = Date.now();
  const advanced: { booking_id: number; from: string | null; to: string }[] = [];
  for (const b of active) {
    const candidates: number[] = [];
    if (b.leaseEndDate) {
      const end = new Date(b.leaseEndDate).getTime();
      if (!Number.isNaN(end) && end < now) candidates.push(end);
    }
    const inv = oldestUnpaidByBooking.get(b.id);
    if (inv !== undefined) candidates.push(inv);
    if (candidates.length === 0) continue;

    const daysOverdue = Math.floor((now - Math.min(...candidates)) / DAY_MS);
    const stage = determineLienStage(daysOverdue, b.bookingDurationType);
    if (!stage || stageRank(stage) <= stageRank(b.lastReminderStage)) continue;

    await applyLienStage(b, stage);
    advanced.push({ booking_id: b.id, from: b.lastReminderStage ?? null, to: stage });
  }

  return { sla_holds_expired: slaExpired, leases_checked: active.length, stages_advanced: advanced };
}
