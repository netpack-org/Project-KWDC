import { desc, eq } from 'drizzle-orm';
import { db } from './index.js';
import { ensureDatabaseSeeded } from './seed.js';
import {
  auctions,
  bookings,
  dispatchCounterOffers,
  dispatchOrders,
  dispatchRouteStops,
  drivers,
  equipmentListings,
  equipmentOperators,
  equipmentRentals,
  featureRequests,
  gatePasses,
  inchargeLogs,
  incidentReports,
  insuranceClaims,
  insurancePolicies,
  inventoryUnits,
  notifications,
  ownerPayouts,
  platformConfigs,
  savedAddresses,
  scheduleRequests,
  securityAgencies,
  securityGuards,
  securityPatrolLogs,
  smsOutbox,
  stockItems,
  stockMovements,
  taxInvoices,
  uploadedMedia,
  users,
  vehicles,
  warehouseChangeRequests,
  warehousePhotos,
  warehouses,
} from './schema.js';
import type { FreightConfigValues } from '../services.js';
import { sendSms } from '../services/smsService.js';

function dbError(op: string, error: unknown): never {
  console.error(`Database query failed (${op}):`, error);
  throw new Error('Database query failed. Please try again later.', { cause: error });
}

export async function getPlatformConfigDb(): Promise<FreightConfigValues> {
  try {
    await ensureDatabaseSeeded();
    const rows = await db.select().from(platformConfigs).limit(1);
    if (rows.length === 0) {
      const inserted = await db.insert(platformConfigs).values({}).returning();
      const c = inserted[0];
      return {
        platform_margin_percent: c.platformMarginPercent,
        flag_drop_van_pickup: c.flagDropVanPickup,
        flag_drop_mini_truck: c.flagDropMiniTruck,
        flag_drop_heavy_truck: c.flagDropHeavyTruck,
        flag_drop_container_trailer: c.flagDropContainerTrailer,
        rate_per_km_van_pickup: c.ratePerKmVanPickup,
        rate_per_km_mini_truck: c.ratePerKmMiniTruck,
        rate_per_km_heavy_truck: c.ratePerKmHeavyTruck,
        rate_per_km_container_trailer: c.ratePerKmContainerTrailer,
        weight_rate_per_tonne: c.weightRatePerTonne,
        vat_rate_percent: c.vatRatePercent,
        fuel_multiplier: c.fuelMultiplier,
      };
    }
    const c = rows[0];
    return {
      platform_margin_percent: c.platformMarginPercent,
      flag_drop_van_pickup: c.flagDropVanPickup,
      flag_drop_mini_truck: c.flagDropMiniTruck,
      flag_drop_heavy_truck: c.flagDropHeavyTruck,
      flag_drop_container_trailer: c.flagDropContainerTrailer,
      rate_per_km_van_pickup: c.ratePerKmVanPickup,
      rate_per_km_mini_truck: c.ratePerKmMiniTruck,
      rate_per_km_heavy_truck: c.ratePerKmHeavyTruck,
      rate_per_km_container_trailer: c.ratePerKmContainerTrailer,
      weight_rate_per_tonne: c.weightRatePerTonne,
      vat_rate_percent: c.vatRatePercent,
      fuel_multiplier: c.fuelMultiplier,
    };
  } catch (error) {
    dbError('getPlatformConfigDb', error);
  }
}

export async function updatePlatformConfigDb(patch: Partial<FreightConfigValues>): Promise<FreightConfigValues> {
  try {
    await ensureDatabaseSeeded();
    const rows = await db.select().from(platformConfigs).limit(1);
    const targetId = rows[0]?.id;
    const updatePayload: Partial<typeof platformConfigs.$inferInsert> = {};
    if (patch.platform_margin_percent !== undefined) updatePayload.platformMarginPercent = Number(patch.platform_margin_percent);
    if (patch.flag_drop_van_pickup !== undefined) updatePayload.flagDropVanPickup = Number(patch.flag_drop_van_pickup);
    if (patch.flag_drop_mini_truck !== undefined) updatePayload.flagDropMiniTruck = Number(patch.flag_drop_mini_truck);
    if (patch.flag_drop_heavy_truck !== undefined) updatePayload.flagDropHeavyTruck = Number(patch.flag_drop_heavy_truck);
    if (patch.flag_drop_container_trailer !== undefined) updatePayload.flagDropContainerTrailer = Number(patch.flag_drop_container_trailer);
    if (patch.rate_per_km_van_pickup !== undefined) updatePayload.ratePerKmVanPickup = Number(patch.rate_per_km_van_pickup);
    if (patch.rate_per_km_mini_truck !== undefined) updatePayload.ratePerKmMiniTruck = Number(patch.rate_per_km_mini_truck);
    if (patch.rate_per_km_heavy_truck !== undefined) updatePayload.ratePerKmHeavyTruck = Number(patch.rate_per_km_heavy_truck);
    if (patch.rate_per_km_container_trailer !== undefined) updatePayload.ratePerKmContainerTrailer = Number(patch.rate_per_km_container_trailer);
    if (patch.weight_rate_per_tonne !== undefined) updatePayload.weightRatePerTonne = Number(patch.weight_rate_per_tonne);
    if (patch.vat_rate_percent !== undefined) updatePayload.vatRatePercent = Number(patch.vat_rate_percent);
    if (patch.fuel_multiplier !== undefined) updatePayload.fuelMultiplier = Number(patch.fuel_multiplier);

    if (targetId && Object.keys(updatePayload).length > 0) {
      await db.update(platformConfigs).set(updatePayload).where(eq(platformConfigs.id, targetId));
    }
    return await getPlatformConfigDb();
  } catch (error) {
    dbError('updatePlatformConfigDb', error);
  }
}

export async function listAllUsersDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(users);
  } catch (error) {
    dbError('listAllUsersDb', error);
  }
}

export async function listAllWarehousesWithPhotosDb() {
  try {
    await ensureDatabaseSeeded();
    const whRows = await db.select().from(warehouses);
    const photoRows = await db.select().from(warehousePhotos);
    const photosByWh = new Map<number, (typeof photoRows)[number][]>();
    for (const p of photoRows) {
      const arr = photosByWh.get(p.warehouseId) || [];
      arr.push(p);
      photosByWh.set(p.warehouseId, arr);
    }
    return whRows.map((w) => ({
      ...w,
      photos: (photosByWh.get(w.id) || []).sort((a, b) => a.sortOrder - b.sortOrder),
    }));
  } catch (error) {
    dbError('listAllWarehousesWithPhotosDb', error);
  }
}

export async function getWarehouseByIdDb(id: number) {
  try {
    await ensureDatabaseSeeded();
    const rows = await db.select().from(warehouses).where(eq(warehouses.id, id)).limit(1);
    return rows[0];
  } catch (error) {
    dbError('getWarehouseByIdDb', error);
  }
}

export async function listAllBookingsDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(bookings);
  } catch (error) {
    dbError('listAllBookingsDb', error);
  }
}

export async function getBookingByIdDb(id: number) {
  try {
    await ensureDatabaseSeeded();
    const rows = await db.select().from(bookings).where(eq(bookings.id, id)).limit(1);
    return rows[0];
  } catch (error) {
    dbError('getBookingByIdDb', error);
  }
}

export async function listAllInvoicesDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(taxInvoices);
  } catch (error) {
    dbError('listAllInvoicesDb', error);
  }
}

export async function listAllStockItemsDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(stockItems);
  } catch (error) {
    dbError('listAllStockItemsDb', error);
  }
}

export async function findInventoryUnitByCodeDb(code: string) {
  try {
    await ensureDatabaseSeeded();
    const byHash = await db
      .select()
      .from(inventoryUnits)
      .where(eq(inventoryUnits.qrCodeHash, code))
      .limit(1);
    if (byHash[0]) return byHash[0];
    const bySerial = await db
      .select()
      .from(inventoryUnits)
      .where(eq(inventoryUnits.serialOrContainerNo, code))
      .limit(1);
    return bySerial[0];
  } catch (error) {
    dbError('findInventoryUnitByCodeDb', error);
  }
}

export async function getStockItemByIdDb(id: number) {
  try {
    await ensureDatabaseSeeded();
    const rows = await db.select().from(stockItems).where(eq(stockItems.id, id)).limit(1);
    return rows[0];
  } catch (error) {
    dbError('getStockItemByIdDb', error);
  }
}

export async function listUserNotificationsDb(userId: number, unreadOnly = false) {
  try {
    await ensureDatabaseSeeded();
    const rows = await db
      .select()
      .from(notifications)
      .where(eq(notifications.userId, userId))
      .orderBy(desc(notifications.id));
    return unreadOnly ? rows.filter((n) => !n.isRead) : rows;
  } catch (error) {
    dbError('listUserNotificationsDb', error);
  }
}

export async function createNotificationDb(params: {
  userId: number;
  eventType: string;
  title: string;
  message: string;
  relatedType?: string | null;
  relatedId?: number | null;
}) {
  try {
    await ensureDatabaseSeeded();
    const [row] = await db
      .insert(notifications)
      .values({
        userId: params.userId,
        eventType: params.eventType,
        title: params.title,
        message: params.message,
        relatedType: params.relatedType ?? null,
        relatedId: params.relatedId ?? null,
        isRead: false,
      })
      .returning();
    return row;
  } catch (error) {
    console.error('Failed to insert notification:', error);
    return null;
  }
}

export async function markNotificationReadDb(id: number, userId: number, isSuperAdmin = false) {
  try {
    await ensureDatabaseSeeded();
    const [existing] = await db
      .select()
      .from(notifications)
      .where(eq(notifications.id, id))
      .limit(1);
    if (!existing) return { found: false, updated: false };
    if (!isSuperAdmin && existing.userId !== userId) {
      return { found: true, updated: false, forbidden: true };
    }
    await db.update(notifications).set({ isRead: true }).where(eq(notifications.id, id));
    return { found: true, updated: true };
  } catch (error) {
    dbError('markNotificationReadDb', error);
  }
}

export async function markAllNotificationsReadDb(userId: number) {
  try {
    await ensureDatabaseSeeded();
    await db
      .update(notifications)
      .set({ isRead: true })
      .where(eq(notifications.userId, userId));
  } catch (error) {
    dbError('markAllNotificationsReadDb', error);
  }
}

let lastSlaSweepAt = 0;
export async function expireStaleSlaHoldsDb(force = false): Promise<number> {
  const now = Date.now();
  if (!force && now - lastSlaSweepAt < 15_000) return 0;
  lastSlaSweepAt = now;
  try {
    await ensureDatabaseSeeded();
    const allBookings = await db
      .select()
      .from(bookings)
      .where(eq(bookings.slaStatus, 'HOLD_ACTIVE'));

    let expiredCount = 0;
    for (const b of allBookings) {
      if (b.status !== 'PENDING_REVIEW' || b.advancePaymentStatus !== 'PAYMENT_DUE') continue;
      const expMs = new Date(b.slaExpiresAt).getTime();
      if (!Number.isNaN(expMs) && expMs <= now) {
        await db
          .update(bookings)
          .set({ status: 'EXPIRED', slaStatus: 'EXPIRED' })
          .where(eq(bookings.id, b.id));
        await createNotificationDb({
          userId: b.clientId,
          eventType: 'SLA_HOLD_EXPIRED',
          title: `2-Hour SLA Hold Expired (Booking #${b.id})`,
          message:
            'Your 2-hour reservation hold expired before advance payment proof was submitted. The storage space is now released back to the marketplace.',
          relatedType: 'booking',
          relatedId: b.id,
        });
        expiredCount++;
      }
    }
    return expiredCount;
  } catch (error) {
    console.error('SLA hold expiry sweep error:', error);
    return 0;
  }
}

export async function listSavedAddressesDb(userId: number) {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(savedAddresses).where(eq(savedAddresses.userId, userId));
  } catch (error) {
    dbError('listSavedAddressesDb', error);
  }
}

export async function listVehiclesDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(vehicles);
  } catch (error) {
    dbError('listVehiclesDb', error);
  }
}

export async function listDriversDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(drivers);
  } catch (error) {
    dbError('listDriversDb', error);
  }
}

export async function listDispatchOrdersDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(dispatchOrders).orderBy(desc(dispatchOrders.id));
  } catch (error) {
    dbError('listDispatchOrdersDb', error);
  }
}

export async function listAllInventoryUnitsDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(inventoryUnits);
  } catch (error) {
    dbError('listAllInventoryUnitsDb', error);
  }
}

export async function listGatePassesDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(gatePasses).orderBy(desc(gatePasses.id));
  } catch (error) {
    dbError('listGatePassesDb', error);
  }
}

export async function listStockMovementsDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(stockMovements).orderBy(desc(stockMovements.id));
  } catch (error) {
    dbError('listStockMovementsDb', error);
  }
}

export async function listInchargeLogsDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(inchargeLogs).orderBy(desc(inchargeLogs.id));
  } catch (error) {
    dbError('listInchargeLogsDb', error);
  }
}

export async function listIncidentReportsDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(incidentReports).orderBy(desc(incidentReports.id));
  } catch (error) {
    dbError('listIncidentReportsDb', error);
  }
}

export async function listCounterOffersDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(dispatchCounterOffers).orderBy(desc(dispatchCounterOffers.id));
  } catch (error) {
    dbError('listCounterOffersDb', error);
  }
}

export async function listRouteStopsDb(orderId?: number) {
  try {
    await ensureDatabaseSeeded();
    if (orderId !== undefined) {
      return await db
        .select()
        .from(dispatchRouteStops)
        .where(eq(dispatchRouteStops.orderId, orderId));
    }
    return await db.select().from(dispatchRouteStops);
  } catch (error) {
    dbError('listRouteStopsDb', error);
  }
}

export async function listChangeRequestsDb() {
  try {
    await ensureDatabaseSeeded();
    return await db
      .select()
      .from(warehouseChangeRequests)
      .orderBy(desc(warehouseChangeRequests.id));
  } catch (error) {
    dbError('listChangeRequestsDb', error);
  }
}

export async function listScheduleRequestsDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(scheduleRequests).orderBy(desc(scheduleRequests.id));
  } catch (error) {
    dbError('listScheduleRequestsDb', error);
  }
}

export async function listFeatureRequestsDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(featureRequests).orderBy(desc(featureRequests.id));
  } catch (error) {
    dbError('listFeatureRequestsDb', error);
  }
}

export async function listOwnerPayoutsDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(ownerPayouts).orderBy(desc(ownerPayouts.id));
  } catch (error) {
    dbError('listOwnerPayoutsDb', error);
  }
}

export async function listAuctionsDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(auctions).orderBy(desc(auctions.id));
  } catch (error) {
    dbError('listAuctionsDb', error);
  }
}

export async function listSmsOutboxDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(smsOutbox).orderBy(desc(smsOutbox.id));
  } catch (error) {
    dbError('listSmsOutboxDb', error);
  }
}

export async function logSmsOutboxDb(params: {
  recipientPhone: string;
  recipientRole?: string;
  message: string;
  purpose?: string;
  status?: string;
}) {
  try {
    await ensureDatabaseSeeded();
    // Actually deliver the SMS when a provider is configured; status records the outcome.
    const delivery = params.status ? null : await sendSms(params.recipientPhone, params.message);
    const [row] = await db
      .insert(smsOutbox)
      .values({
        recipientPhone: params.recipientPhone,
        recipientRole: params.recipientRole || 'DRIVER',
        message: params.message,
        purpose: params.purpose || 'PIN_RESET_OTP',
        status: params.status || delivery?.status || 'LOGGED',
      })
      .returning();
    return row;
  } catch (error) {
    console.error('Failed to log SMS outbox:', error);
    return null;
  }
}

export async function getUploadedMediaByIdDb(id: number) {
  try {
    const rows = await db
      .select()
      .from(uploadedMedia)
      .where(eq(uploadedMedia.id, id))
      .limit(1);
    return rows[0];
  } catch (error) {
    dbError('getUploadedMediaByIdDb', error);
  }
}

export async function getRateGuidanceRangesDb(): Promise<
  Record<string, { min: number; max: number; label: string }>
> {
  const defaults: Record<string, { min: number; max: number; label: string }> = {
    COVERED_GODOWN: { min: 32, max: 55, label: 'Covered Godown' },
    COMMERCIAL_SHUTTER: { min: 42, max: 80, label: 'Commercial Shutter' },
    RESIDENTIAL_BASEMENT: { min: 25, max: 48, label: 'Dry Basement' },
    OPEN_YARD: { min: 12, max: 28, label: 'Walled / Open Yard' },
    COLD_STORAGE: { min: 65, max: 120, label: 'Cold Storage / Chiller' },
  };
  try {
    await ensureDatabaseSeeded();
    const rows = await db.select().from(platformConfigs).limit(1);
    const saved = rows[0]?.rateGuidanceJson as Record<
      string,
      { min: number; max: number; label?: string }
    > | null;
    if (!saved) return defaults;
    const merged: Record<string, { min: number; max: number; label: string }> = { ...defaults };
    for (const [k, v] of Object.entries(saved)) {
      if (v && typeof v.min === 'number' && typeof v.max === 'number') {
        merged[k] = {
          min: v.min,
          max: v.max,
          label: v.label || defaults[k]?.label || k.replace(/_/g, ' '),
        };
      }
    }
    return merged;
  } catch {
    return defaults;
  }
}

export async function saveRateGuidanceRangesDb(
  ranges: Record<string, { min: number; max: number; label?: string }>
) {
  await ensureDatabaseSeeded();
  const rows = await db.select().from(platformConfigs).limit(1);
  if (rows[0]) {
    await db
      .update(platformConfigs)
      .set({ rateGuidanceJson: ranges })
      .where(eq(platformConfigs.id, rows[0].id));
  }
  return getRateGuidanceRangesDb();
}

export async function listEquipmentListingsDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(equipmentListings).orderBy(desc(equipmentListings.id));
  } catch (error) {
    dbError('listEquipmentListingsDb', error);
  }
}

export async function listEquipmentOperatorsDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(equipmentOperators).orderBy(desc(equipmentOperators.id));
  } catch (error) {
    dbError('listEquipmentOperatorsDb', error);
  }
}

export async function listEquipmentRentalsDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(equipmentRentals).orderBy(desc(equipmentRentals.id));
  } catch (error) {
    dbError('listEquipmentRentalsDb', error);
  }
}

export async function listInsurancePoliciesDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(insurancePolicies).orderBy(desc(insurancePolicies.id));
  } catch (error) {
    dbError('listInsurancePoliciesDb', error);
  }
}

export async function listInsuranceClaimsDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(insuranceClaims).orderBy(desc(insuranceClaims.id));
  } catch (error) {
    dbError('listInsuranceClaimsDb', error);
  }
}

export async function listSecurityAgenciesDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(securityAgencies).orderBy(desc(securityAgencies.id));
  } catch (error) {
    dbError('listSecurityAgenciesDb', error);
  }
}

export async function listSecurityGuardsDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(securityGuards).orderBy(desc(securityGuards.id));
  } catch (error) {
    dbError('listSecurityGuardsDb', error);
  }
}

export async function listSecurityPatrolLogsDb() {
  try {
    await ensureDatabaseSeeded();
    return await db.select().from(securityPatrolLogs).orderBy(desc(securityPatrolLogs.id));
  } catch (error) {
    dbError('listSecurityPatrolLogsDb', error);
  }
}

