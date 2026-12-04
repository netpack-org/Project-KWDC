import crypto from 'node:crypto';
import bcrypt from 'bcryptjs';
import { Router } from 'express';
import { eq } from 'drizzle-orm';
import { db } from '../db/index.js';
import {
  auctions,
  bookings,
  featureRequests,
  inchargeLogs,
  ownerPayouts,
  scheduleRequests,
  securityAgencies,
  stockItems,
  taxInvoices,
  users,
  vehicles,
  warehouseChangeRequests,
  warehouses,
} from '../db/schema.js';
import { ensureDatabaseSeeded } from '../db/seed.js';
import {
  createNotificationDb,
  expireStaleSlaHoldsDb,
  getBookingByIdDb,
  getPlatformConfigDb,
  getRateGuidanceRangesDb,
  getWarehouseByIdDb,
  listAllBookingsDb,
  listAllInvoicesDb,
  listAllStockItemsDb,
  listAllUsersDb,
  listAllWarehousesWithPhotosDb,
  listAuctionsDb,
  listChangeRequestsDb,
  listDispatchOrdersDb,
  listDriversDb,
  listEquipmentListingsDb,
  listFeatureRequestsDb,
  listInchargeLogsDb,
  listIncidentReportsDb,
  listInsurancePoliciesDb,
  listOwnerPayoutsDb,
  listScheduleRequestsDb,
  listSecurityAgenciesDb,
  listSecurityGuardsDb,
  listSmsOutboxDb,
  listUserNotificationsDb,
  listVehiclesDb,
  markAllNotificationsReadDb,
  markNotificationReadDb,
  saveRateGuidanceRangesDb,
  updatePlatformConfigDb,
} from '../db/queries.js';
import { findUserByEmailDb, findUserByIdDb, findUserByPhoneDb } from '../db/users.js';
import { requireRoles, type AuthRequest } from '../middleware/auth.js';
import {
  calculateFlexibleStorageCost,
  calculateFreightBenchmark,
  generateIrdTaxInvoice,
} from '../services.js';
import { sendOtpEmail } from '../services/emailService.js';
import { parseInchargeLogNotes } from '../utils/metaFormatters.js';

const router = Router();

router.use(requireRoles(['superadmin']));

function parseScheduleNotes(raw: string | null): {
  duration_type: string;
  special_needs: string[];
  notes: string;
} {
  if (!raw) return { duration_type: 'MONTHLY', special_needs: [], notes: '' };
  if (raw.trim().startsWith('{"__sr":true')) {
    try {
      const p = JSON.parse(raw) as {
        duration_type?: string;
        special_needs?: string[];
        notes?: string;
      };
      return {
        duration_type: String(p.duration_type || 'MONTHLY'),
        special_needs: Array.isArray(p.special_needs) ? p.special_needs : [],
        notes: String(p.notes || ''),
      };
    } catch {
      // fallback
    }
  }
  return { duration_type: 'MONTHLY', special_needs: [], notes: raw };
}

function parseFeatureAdminMeta(raw: string | null): {
  estimated_addon_charge_npr: number;
  admin_notes: string;
} {
  if (!raw) return { estimated_addon_charge_npr: 0, admin_notes: '' };
  if (raw.trim().startsWith('{"__fr":true')) {
    try {
      const p = JSON.parse(raw) as {
        estimated_addon_charge_npr?: number;
        admin_notes?: string;
      };
      return {
        estimated_addon_charge_npr: Number(p.estimated_addon_charge_npr || 0),
        admin_notes: String(p.admin_notes || ''),
      };
    } catch {
      // fallback
    }
  }
  return { estimated_addon_charge_npr: 0, admin_notes: raw };
}

function parseFeatureRequestedList(raw: string): string[] {
  const t = String(raw || '').trim();
  if (t.startsWith('[')) {
    try {
      const arr = JSON.parse(t);
      if (Array.isArray(arr)) return arr.map(String);
    } catch {
      // fallback
    }
  }
  return t
    .split(',')
    .map((x) => x.trim())
    .filter(Boolean);
}

router.get('/overview-summary', async (req: AuthRequest, res) => {
  try {
    await expireStaleSlaHoldsDb();
    const [
      allWarehouses,
      allBookings,
      allUsers,
      allVehicles,
      myNotifications,
      allScheduleReqs,
      allFeatureReqs,
      allAuctions,
      allEquipment,
      allPolicies,
      allInvoices,
      allPayouts,
    ] = await Promise.all([
      listAllWarehousesWithPhotosDb(),
      listAllBookingsDb(),
      listAllUsersDb(),
      listVehiclesDb(),
      listUserNotificationsDb(req.user!.id),
      listScheduleRequestsDb(),
      listFeatureRequestsDb(),
      listAuctionsDb(),
      listEquipmentListingsDb(),
      listInsurancePoliciesDb(),
      listAllInvoicesDb(),
      listOwnerPayoutsDb(),
    ]);
    const activeStatuses = new Set(['ACTIVE_LEASED', 'APPROVED_CONTRACT_DISPATCHED']);
    const activeLeases = allBookings.filter((b) => activeStatuses.has(b.status));
    const contractedSqft = activeLeases.reduce((s, b) => s + b.allocatedBilledSqft, 0);
    const totalCapacitySqft = allWarehouses.reduce((s, w) => s + Math.max(0, w.totalSqft), 0);
    const occupiedSqft = allWarehouses.reduce(
      (s, w) => s + Math.max(0, w.totalSqft - w.availableSqft),
      0
    );
    const capacityUtilizationPct =
      totalCapacitySqft > 0 ? Math.min(100, Math.round((occupiedSqft / totalCapacitySqft) * 100)) : 0;

    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const grossMonthlyLeaseNpr = activeLeases.reduce((sum, b) => {
      const w = whMap.get(b.warehouseId);
      return sum + (w ? b.allocatedBilledSqft * w.monthlyRatePerSqft : 0);
    }, 0);
    const grossInvoiceTotalNpr = allInvoices.reduce((sum, inv) => sum + Number(inv.grossTotalNpr || 0), 0);
    const grossMonthlyVolumeNpr = Math.round(Math.max(grossMonthlyLeaseNpr, grossInvoiceTotalNpr));

    const settledPayoutsNpr = Math.round(
      allPayouts
        .filter((p) => ['DISBURSED', 'PAID'].includes(String(p.status || '').toUpperCase()))
        .reduce((sum, p) => sum + Number(p.netDepositNpr || 0), 0)
    );
    const totalPayoutsExpectedNpr = Math.round(grossMonthlyLeaseNpr * 0.9);

    const activePolicyPairs = new Set(
      allPolicies
        .filter((p) => ['ACTIVE', 'APPROVED'].includes(String(p.status || '').toUpperCase()))
        .map((p) => `${p.warehouseId}:${p.clientId}`)
    );
    const insuredLeasesCount = activeLeases.filter((b) =>
      activePolicyPairs.has(`${b.warehouseId}:${b.clientId}`)
    ).length;
    const activeInsurancePct =
      activeLeases.length > 0
        ? Math.min(100, Math.round((insuredLeasesCount / activeLeases.length) * 100))
        : activePolicyPairs.size > 0
          ? 100
          : 0;

    const nowMs = Date.now();
    const thirtyDaysMs = 30 * 86400_000;
    const expiringLeasesCount = activeLeases.filter((b) => {
      if (!b.leaseEndDate) return false;
      const endMs = new Date(b.leaseEndDate).getTime();
      return !Number.isNaN(endMs) && endMs >= nowMs && endMs - nowMs <= thirtyDaysMs;
    }).length;

    const pendingSchedCount = allScheduleReqs.filter((r) =>
      ['NEW', 'OPEN', 'IN_REVIEW'].includes(r.status.toUpperCase())
    ).length;
    const pendingFeatCount = allFeatureReqs.filter((r) =>
      ['PENDING_REVIEW', 'PENDING'].includes(r.status.toUpperCase())
    ).length;

    const pendingWarehouses = allWarehouses.filter((w) => !w.isApproved);
    const pendingVehicles = allVehicles.filter((v) => !v.isVerified);
    const pendingMachineries = allEquipment.filter((e) => !e.isApproved);
    const heldWarehouses = allWarehouses.filter((w) => w.isOnMaintenanceHold);

    const pendingQueue = [
      ...pendingWarehouses.map((w) => ({
        id: `wh-${w.id}`,
        title: w.title,
        subtitle: `WH-${String(w.id).padStart(4, '0')} • ${w.municipality}, ${w.district}`,
        type: 'Property Audit',
        submitted_at: w.createdAt ? w.createdAt.toISOString() : '',
        status: 'Pending',
        tab: 'pending',
      })),
      ...pendingVehicles.map((v) => ({
        id: `veh-${v.id}`,
        title: `${v.licensePlate} ${v.modelName || v.category}`,
        subtitle: `FLT-${String(v.id).padStart(4, '0')} • ${v.payloadCapacityKg} kg Payload`,
        type: 'Fleet Bluebook',
        submitted_at: '',
        status: 'Pending',
        tab: 'vehicles',
      })),
      ...pendingMachineries.map((m) => ({
        id: `eq-${m.id}`,
        title: `${m.modelName} (${m.equipmentType})`,
        subtitle: `EQP-${String(m.id).padStart(4, '0')} • ${m.locationCity || 'Kathmandu'}`,
        type: 'Machinery Audit',
        submitted_at: m.createdAt ? m.createdAt.toISOString() : '',
        status: 'Pending',
        tab: 'pending',
      })),
      ...heldWarehouses.map((w) => ({
        id: `hold-${w.id}`,
        title: w.title,
        subtitle: `HLD-${String(w.id).padStart(4, '0')} • ${w.district}`,
        type: 'Maintenance Hold',
        submitted_at: w.createdAt ? w.createdAt.toISOString() : '',
        status: 'Hold',
        tab: 'maintenance-holds',
      })),
    ].slice(0, 8);

    return res.json({
      pending_audits: pendingWarehouses.length,
      pending_vehicles: pendingVehicles.length,
      pending_machineries: pendingMachineries.length,
      total_warehouses: allWarehouses.length,
      verified_warehouses: allWarehouses.filter((w) => w.isApproved).length,
      bookings_count: allBookings.length,
      active_leases: activeLeases.length,
      total_contracted_sqft: contractedSqft,
      total_capacity_sqft: totalCapacitySqft,
      occupied_sqft: occupiedSqft,
      capacity_utilization_pct: capacityUtilizationPct,
      gross_monthly_volume_npr: grossMonthlyVolumeNpr,
      owner_payouts_settled_npr: settledPayoutsNpr,
      owner_payouts_expected_npr: totalPayoutsExpectedNpr,
      active_insurance_pct: activeInsurancePct,
      invoices_count: allInvoices.length,
      owners_count: allUsers.filter((u) => u.role === 'property_owner').length,
      clients_count: allUsers.filter((u) => u.role === 'commercial_client').length,
      expiring_leases_count: expiringLeasesCount,
      pending_schedule_requests: pendingSchedCount,
      pending_feature_requests: pendingFeatCount,
      client_requests_count: pendingSchedCount + pendingFeatCount,
      unread_notifications_count: myNotifications.filter((n) => !n.isRead).length,
      incharges_count: allUsers.filter((u) => u.role === 'warehouse_incharge').length,
      vehicles_count: allVehicles.length,
      machineries_count: allEquipment.length,
      holds_count: heldWarehouses.length,
      auctions_count: allAuctions.length,
      active_auctions_count: allAuctions.filter((a) => String(a.status || '').toUpperCase() !== 'SOLD').length,
      insurance_count: allPolicies.length,
      users_count: allUsers.length,
      pending_queue: pendingQueue,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load overview summary.';
    return res.status(500).json({ error: message });
  }
});

function formatAdminWarehouse(
  w: Awaited<ReturnType<typeof listAllWarehousesWithPhotosDb>>[number],
  userMap: Map<number, Awaited<ReturnType<typeof listAllUsersDb>>[number]>
) {
  const owner = userMap.get(w.ownerId);
  const inc = w.assignedInchargeId ? userMap.get(w.assignedInchargeId) : undefined;
  const occupied = Math.max(0, w.totalSqft - w.availableSqft);
  const statusTags: string[] = [];
  if (w.isApproved) statusTags.push('verified');
  else statusTags.push('pending_audit');
  if (occupied > 0) statusTags.push('on_lease');
  else statusTags.push('empty');
  if (w.isOnMaintenanceHold) statusTags.push('on_hold');

  return {
    id: w.id,
    owner_name: owner?.fullName ?? 'Property Owner',
    owner_email: owner?.email ?? '-',
    owner_phone: owner?.phoneNumber ?? '-',
    title: w.title,
    space_type: w.spaceType,
    total_sqft: w.totalSqft,
    available_sqft: w.availableSqft,
    occupied_sqft: occupied,
    occupancy_percent: w.totalSqft > 0 ? Math.round((occupied / w.totalSqft) * 1000) / 10 : 0,
    monthly_rate_per_sqft: w.monthlyRatePerSqft,
    owner_rate_per_sqft: w.monthlyRatePerSqft,
    client_rate_per_sqft: w.clientRatePerSqft ?? w.monthlyRatePerSqft,
    neighborhood_landmark: w.neighborhoodLandmark,
    district: w.district,
    latitude: w.latitude,
    longitude: w.longitude,
    road_access_ft: w.roadAccessFt,
    physical_audit_status: w.physicalAuditStatus,
    assigned_incharge_id: inc?.id ?? null,
    assigned_incharge_name: inc?.fullName ?? null,
    assigned_incharge_phone: inc?.phoneNumber ?? null,
    is_approved: w.isApproved,
    is_available: w.isAvailable,
    is_on_maintenance_hold: w.isOnMaintenanceHold,
    status_tags: statusTags,
    photos: w.photos.map((p) => p.photoUrl),
    video_urls: w.videoUrls,
    created_at: w.createdAt.toISOString(),
  };
}

router.get('/pending-warehouses', async (_req, res) => {
  try {
    const [allWarehouses, allUsers] = await Promise.all([
      listAllWarehousesWithPhotosDb(),
      listAllUsersDb(),
    ]);
    const userMap = new Map(allUsers.map((u) => [u.id, u]));
    return res.json(
      allWarehouses.filter((w) => !w.isApproved).map((w) => formatAdminWarehouse(w, userMap))
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load pending warehouses.';
    return res.status(500).json({ error: message });
  }
});

router.get('/pending', async (_req, res) => {
  try {
    const [allWarehouses, allUsers] = await Promise.all([
      listAllWarehousesWithPhotosDb(),
      listAllUsersDb(),
    ]);
    const userMap = new Map(allUsers.map((u) => [u.id, u]));
    return res.json(
      allWarehouses.filter((w) => !w.isApproved).map((w) => formatAdminWarehouse(w, userMap))
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load pending warehouses.';
    return res.status(500).json({ error: message });
  }
});

router.get('/warehouses', async (_req, res) => {
  try {
    const [allWarehouses, allUsers] = await Promise.all([
      listAllWarehousesWithPhotosDb(),
      listAllUsersDb(),
    ]);
    const userMap = new Map(allUsers.map((u) => [u.id, u]));
    return res.json(allWarehouses.map((w) => formatAdminWarehouse(w, userMap)));
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load warehouses.';
    return res.status(500).json({ error: message });
  }
});

router.post('/warehouses/:id/approve', async (req, res) => {
  try {
    const w = await getWarehouseByIdDb(Number(req.params.id));
    if (!w) return res.status(404).json({ detail: 'Warehouse not found.' });
    await db
      .update(warehouses)
      .set({ isApproved: true, isAvailable: true, physicalAuditStatus: 'VERIFIED_PASSED' })
      .where(eq(warehouses.id, w.id));
    await createNotificationDb({
      userId: w.ownerId,
      eventType: 'WAREHOUSE_APPROVED',
      title: `Facility Verified & Live: ${w.title}`,
      message: 'SuperAdmin approved your warehouse and published it to the live commercial catalog.',
      relatedType: 'warehouse',
      relatedId: w.id,
    });
    return res.json({ message: `Facility '${w.title}' approved and published to live catalog.` });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to approve warehouse.';
    return res.status(500).json({ error: message });
  }
});

router.post('/warehouses/:id/audit', async (req, res) => {
  try {
    const w = await getWarehouseByIdDb(Number(req.params.id));
    if (!w) return res.status(404).json({ detail: 'Warehouse not found.' });
    await db
      .update(warehouses)
      .set({ isApproved: true, isAvailable: true, physicalAuditStatus: 'VERIFIED_PASSED' })
      .where(eq(warehouses.id, w.id));
    return res.json({ message: `Facility '${w.title}' approved and published to live catalog.` });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to audit warehouse.';
    return res.status(500).json({ error: message });
  }
});

router.post('/warehouses/:id/assign-incharge', async (req, res) => {
  try {
    await ensureDatabaseSeeded();
    const whId = Number(req.params.id);
    const w = await getWarehouseByIdDb(whId);
    if (!w) return res.status(404).json({ detail: 'Warehouse not found.' });

    const p = req.body || {};
    const inchargeId = Number(p.incharge_id || 0);
    const inc = await findUserByIdDb(inchargeId);
    if (!inc || inc.role !== 'warehouse_incharge') {
      return res.status(400).json({ detail: 'Selected user is not a valid Warehouse Incharge.' });
    }
    const notes = p.notes ? String(p.notes).trim() : w.physicalAuditNotes;
    await db
      .update(warehouses)
      .set({ assignedInchargeId: inc.id, physicalAuditNotes: notes })
      .where(eq(warehouses.id, w.id));

    await createNotificationDb({
      userId: inc.id,
      eventType: 'INCHARGE_ASSIGNED',
      title: `Assigned Facility: ${w.title}`,
      message: `SuperAdmin assigned you to oversee ${w.title}.${p.notes ? ` Note: ${p.notes}` : ''}`,
      relatedType: 'warehouse',
      relatedId: w.id,
    });
    await createNotificationDb({
      userId: w.ownerId,
      eventType: 'INCHARGE_ASSIGNED',
      title: `Incharge Assigned to ${w.title}`,
      message: `${inc.fullName} (${inc.phoneNumber}) has been assigned as facility incharge.`,
      relatedType: 'warehouse',
      relatedId: w.id,
    });

    return res.json({
      message: `${inc.fullName} assigned to '${w.title}'.`,
      assigned_incharge_id: inc.id,
      assigned_incharge_name: inc.fullName,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to assign incharge.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/warehouses/:id/set-tariff', async (req, res) => {
  try {
    await ensureDatabaseSeeded();
    const whId = Number(req.params.id);
    const w = await getWarehouseByIdDb(whId);
    if (!w) return res.status(404).json({ detail: 'Warehouse not found.' });

    const p = req.body || {};
    const clientRate = Number(p.client_rate_per_sqft || 0);
    const ownerRate =
      p.owner_rate_per_sqft !== null && p.owner_rate_per_sqft !== undefined
        ? Number(p.owner_rate_per_sqft)
        : w.monthlyRatePerSqft;
    if (clientRate <= 0 || ownerRate <= 0) {
      return res.status(400).json({ detail: 'Tariff rates must be positive numbers.' });
    }

    await db
      .update(warehouses)
      .set({ clientRatePerSqft: clientRate, monthlyRatePerSqft: ownerRate })
      .where(eq(warehouses.id, w.id));

    return res.json({
      message: `Tariff updated for '${w.title}' (Owner: Rs. ${ownerRate}/sqft, Client: Rs. ${clientRate}/sqft).`,
      owner_rate_per_sqft: ownerRate,
      client_rate_per_sqft: clientRate,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to update tariff.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/rate-guidance', async (_req, res) => {
  try {
    const ranges = await getRateGuidanceRangesDb();
    return res.json({ ranges });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load rate guidance.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/rate-guidance', async (req, res) => {
  try {
    const ranges = (req.body?.ranges || {}) as Record<
      string,
      { min: number; max: number; label?: string }
    >;
    const saved = await saveRateGuidanceRangesDb(ranges);
    return res.json({ message: 'Rate guidance benchmark ranges saved!', ranges: saved });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to save rate guidance.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/bookings', async (_req, res) => {
  try {
    await expireStaleSlaHoldsDb();
    const [allBookings, allWarehouses, allUsers] = await Promise.all([
      listAllBookingsDb(),
      listAllWarehousesWithPhotosDb(),
      listAllUsersDb(),
    ]);
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const userMap = new Map(allUsers.map((u) => [u.id, u]));

    const out = allBookings.map((b) => {
      const w = whMap.get(b.warehouseId);
      const c = userMap.get(b.clientId);
      return {
        id: b.id,
        client_id: b.clientId,
        warehouse_id: b.warehouseId,
        requested_sqft: b.requestedSqft,
        allocated_billed_sqft: b.allocatedBilledSqft,
        monthly_base_rent: b.monthlyBaseRent,
        kwdc_margin_amount: b.kwdcMarginAmount,
        vat_13_percent: b.vat13Percent,
        total_monthly_bill: b.totalMonthlyBill,
        status: b.status,
        booking_stage: b.status === 'ACTIVE_LEASED' ? 'ACTIVE_LEASED' : 'BOOKED',
        booking_duration_type: b.bookingDurationType,
        duration_value: b.durationValue,
        duration_days: b.durationDays,
        client_intended_use: b.clientIntendedUse,
        security_deposit_npr: b.securityDepositNpr,
        deposit_status: b.depositStatus,
        vat_inclusive_rate: b.vatInclusiveRate,
        terms_accepted: b.termsAccepted,
        sla_expires_at: b.slaExpiresAt,
        sla_status: b.slaStatus,
        admin_confirmed: b.adminConfirmed,
        advance_payment_status: b.advancePaymentStatus,
        payment_reference: b.paymentReference,
        lease_start_date: b.leaseStartDate,
        lease_end_date: b.leaseEndDate,
        is_gate_frozen: b.isGateFrozen,
        is_forfeited: b.isForfeited,
        created_at: b.createdAt.toISOString(),
        warehouse_title: w?.title ?? 'Warehouse',
        client_name: c?.fullName ?? 'Client',
        client_email: c?.email ?? '-',
        client_phone: c?.phoneNumber ?? '-',
      };
    });
    return res.json(out.reverse());
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load bookings.';
    return res.status(500).json({ error: message });
  }
});

router.post('/bookings/:id/verify-payment', async (req, res) => {
  try {
    const b = await getBookingByIdDb(Number(req.params.id));
    if (!b) return res.status(404).json({ detail: 'Booking not found.' });
    const payRef = req.body?.payment_reference
      ? String(req.body.payment_reference).trim()
      : b.paymentReference;
    await db
      .update(bookings)
      .set({
        advancePaymentStatus: 'PAID',
        adminConfirmed: true,
        slaStatus: 'CONFIRMED',
        paymentReference: payRef || b.paymentReference,
      })
      .where(eq(bookings.id, b.id));
    await db
      .update(taxInvoices)
      .set({ paymentStatus: 'PAID' })
      .where(eq(taxInvoices.storageBookingId, b.id));
    await createNotificationDb({
      userId: b.clientId,
      eventType: 'PAYMENT_VERIFIED',
      title: `Payment Verified for Booking #${b.id}`,
      message: 'Your advance payment proof has been verified by SuperAdmin. Space activation is ready.',
      relatedType: 'booking',
      relatedId: b.id,
    });
    return res.json({ message: `Payment verified for Booking #${b.id}.` });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to verify payment.';
    return res.status(500).json({ error: message });
  }
});

router.post('/bookings/:id/assign-warehouse', async (req, res) => {
  try {
    const b = await getBookingByIdDb(Number(req.params.id));
    if (!b) return res.status(404).json({ detail: 'Booking not found.' });
    const w = await getWarehouseByIdDb(b.warehouseId);
    if (w) {
      await db
        .update(warehouses)
        .set({ availableSqft: Math.max(0, w.availableSqft - b.allocatedBilledSqft) })
        .where(eq(warehouses.id, w.id));
    }
    await db
      .update(bookings)
      .set({
        status: 'ACTIVE_LEASED',
        adminConfirmed: true,
        slaStatus: 'CONFIRMED',
        leaseStartDate: new Date().toISOString(),
        leaseEndDate: new Date(Date.now() + b.durationDays * 86400_000).toISOString(),
      })
      .where(eq(bookings.id, b.id));

    await createNotificationDb({
      userId: b.clientId,
      eventType: 'LEASE_ACTIVATED',
      title: `Lease Activated: ${w?.title || 'Warehouse'}`,
      message: `Booking #${b.id} (${b.allocatedBilledSqft} sq ft) is now active and ready for cargo inward.`,
      relatedType: 'booking',
      relatedId: b.id,
    });
    if (w) {
      await createNotificationDb({
        userId: w.ownerId,
        eventType: 'OWNER_LEASE_ACTIVATED',
        title: `New Active Lease at ${w.title}`,
        message: `${b.allocatedBilledSqft} sq ft has been leased (Booking #${b.id}).`,
        relatedType: 'warehouse',
        relatedId: w.id,
      });
    }

    return res.json({ message: `Booking #${b.id} activated and space assigned.` });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to assign warehouse.';
    return res.status(500).json({ error: message });
  }
});

router.post('/bookings/:id/reject', async (req, res) => {
  try {
    const b = await getBookingByIdDb(Number(req.params.id));
    if (!b) return res.status(404).json({ detail: 'Booking not found.' });
    const reason = String(req.query.reason || req.body?.reason || 'Declined by Admin');
    await db
      .update(bookings)
      .set({ status: 'CANCELLED', slaStatus: 'CANCELLED' })
      .where(eq(bookings.id, b.id));
    await createNotificationDb({
      userId: b.clientId,
      eventType: 'BOOKING_REJECTED',
      title: `Booking #${b.id} Cancelled`,
      message: `Your storage booking request was rejected (${reason}).`,
      relatedType: 'booking',
      relatedId: b.id,
    });
    return res.json({ message: `Booking #${b.id} rejected.` });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to reject booking.';
    return res.status(500).json({ error: message });
  }
});

router.get('/expiring-leases', async (req, res) => {
  try {
    const [allBookings, allWarehouses, allUsers] = await Promise.all([
      listAllBookingsDb(),
      listAllWarehousesWithPhotosDb(),
      listAllUsersDb(),
    ]);
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const userMap = new Map(allUsers.map((u) => [u.id, u]));

    const daysParam = Number(req.query.days || 30);
    const customFrom = req.query.custom_from ? new Date(String(req.query.custom_from)).getTime() : null;
    const customTo = req.query.custom_to ? new Date(String(req.query.custom_to)).getTime() : null;
    const locFilter = String(req.query.location || '').trim().toLowerCase();
    const minSq = req.query.min_sqft ? Number(req.query.min_sqft) : null;
    const maxSq = req.query.max_sqft ? Number(req.query.max_sqft) : null;

    const nowMs = Date.now();
    const rows = [];
    for (const b of allBookings) {
      if (!['ACTIVE_LEASED', 'APPROVED_CONTRACT_DISPATCHED'].includes(b.status) || !b.leaseEndDate) {
        continue;
      }
      const endMs = new Date(b.leaseEndDate).getTime();
      if (Number.isNaN(endMs)) continue;

      const daysRemaining = Math.ceil((endMs - nowMs) / 86400_000);
      if (customFrom !== null && customTo !== null) {
        if (endMs < customFrom || endMs > customTo + 86400_000) continue;
      } else if (daysRemaining > daysParam) {
        continue;
      }

      const w = whMap.get(b.warehouseId);
      const c = userMap.get(b.clientId);
      const loc = w ? `${w.municipality}, ${w.district}` : 'Kathmandu';
      if (locFilter && !`${w?.title || ''} ${loc}`.toLowerCase().includes(locFilter)) continue;
      if (minSq !== null && b.allocatedBilledSqft < minSq) continue;
      if (maxSq !== null && b.allocatedBilledSqft > maxSq) continue;

      const urgency = daysRemaining <= 7 ? 'CRITICAL' : daysRemaining <= 15 ? 'HIGH' : 'NORMAL';
      rows.push({
        booking_id: b.id,
        warehouse_id: b.warehouseId,
        warehouse_title: w?.title || 'Warehouse',
        client_name: c?.fullName || 'Client',
        client_phone: c?.phoneNumber || '-',
        location: loc,
        allocated_sqft: b.allocatedBilledSqft,
        lease_end_date: b.leaseEndDate.slice(0, 10),
        days_remaining: daysRemaining,
        urgency,
      });
    }

    rows.sort((a, b) => a.days_remaining - b.days_remaining);
    return res.json(rows);
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load expiring leases.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/bookings/:id/contact-client', async (req, res) => {
  try {
    const b = await getBookingByIdDb(Number(req.params.id));
    if (!b) return res.status(404).json({ detail: 'Booking not found.' });
    const msg = String(
      req.body?.message || 'Your warehouse lease is expiring soon. Please confirm renewal.'
    ).trim();
    await createNotificationDb({
      userId: b.clientId,
      eventType: 'ADMIN_LEASE_EXPIRING',
      title: `Lease Renewal Notice (#KW-${b.id})`,
      message: msg,
      relatedType: 'booking',
      relatedId: b.id,
    });
    return res.json({ message: `Renewal notice dispatched to client for Lease #KW-${b.id}.` });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to contact client.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/bookings/:id/start-renewal', async (req, res) => {
  try {
    const b = await getBookingByIdDb(Number(req.params.id));
    if (!b) return res.status(404).json({ detail: 'Booking not found.' });
    const dType = String(req.body?.duration_type || 'MONTHLY').toUpperCase();
    const extraVal = Math.max(1, Number(req.body?.extra_duration_value || 3));
    const extraDays =
      dType === 'DAILY' ? extraVal : dType === 'WEEKLY' ? extraVal * 7 : extraVal * 30;
    const baseEnd =
      b.leaseEndDate && new Date(b.leaseEndDate).getTime() > Date.now()
        ? new Date(b.leaseEndDate).getTime()
        : Date.now();
    const newEnd = new Date(baseEnd + extraDays * 86400_000).toISOString();

    await db
      .update(bookings)
      .set({
        durationDays: b.durationDays + extraDays,
        durationValue: b.durationValue + extraVal,
        leaseEndDate: newEnd,
      })
      .where(eq(bookings.id, b.id));

    await createNotificationDb({
      userId: b.clientId,
      eventType: 'LEASE_RENEWED',
      title: `Lease Extended (#KW-${b.id})`,
      message: `Your lease has been extended by ${extraVal} ${dType.toLowerCase()} unit(s) until ${newEnd.slice(0, 10)}.`,
      relatedType: 'booking',
      relatedId: b.id,
    });

    return res.json({
      message: `Lease #KW-${b.id} extended until ${newEnd.slice(0, 10)}.`,
      lease_end_date: newEnd,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to start renewal.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/directory/:roleKey', async (req, res) => {
  try {
    const roleKey = String(req.params.roleKey || '').toLowerCase();
    const targetRole = roleKey === 'owners' ? 'property_owner' : 'commercial_client';
    const [allUsers, allWarehouses, allBookings] = await Promise.all([
      listAllUsersDb(),
      listAllWarehousesWithPhotosDb(),
      listAllBookingsDb(),
    ]);

    const q = String(req.query.q || '').trim().toLowerCase();
    const statusFilter = String(req.query.status || '').toLowerCase();
    const kycFilter = String(req.query.kyc_status || '').toUpperCase();
    const locFilter = String(req.query.location || '').trim().toLowerCase();
    const df = req.query.date_from ? new Date(String(req.query.date_from)).getTime() : null;
    const dt = req.query.date_to ? new Date(String(req.query.date_to)).getTime() : null;

    let filtered = allUsers.filter((u) => u.role === targetRole);
    if (q) {
      filtered = filtered.filter((u) =>
        `${u.fullName} ${u.companyName} ${u.email} ${u.phoneNumber}`.toLowerCase().includes(q)
      );
    }
    if (statusFilter === 'active') filtered = filtered.filter((u) => u.isActive);
    else if (statusFilter === 'inactive' || statusFilter === 'suspended')
      filtered = filtered.filter((u) => !u.isActive);
    if (kycFilter) filtered = filtered.filter((u) => u.kycStatus.toUpperCase() === kycFilter);
    if (locFilter)
      filtered = filtered.filter((u) => u.operatingLocation.toLowerCase().includes(locFilter));
    if (df !== null) filtered = filtered.filter((u) => u.createdAt.getTime() >= df);
    if (dt !== null) filtered = filtered.filter((u) => u.createdAt.getTime() <= dt + 86400_000);

    const perPage = Math.max(1, Math.min(50, Number(req.query.per_page || 12)));
    const total = filtered.length;
    const totalPages = Math.max(1, Math.ceil(total / perPage));
    const page = Math.min(totalPages, Math.max(1, Number(req.query.page || 1)));
    const slice = filtered.slice((page - 1) * perPage, page * perPage);

    const items = slice.map((u) => ({
      id: u.id,
      full_name: u.fullName,
      company_name: u.companyName,
      email: u.email,
      phone_number: u.phoneNumber,
      operating_location: u.operatingLocation,
      kyc_status: u.kycStatus,
      is_active: u.isActive,
      spaces_count: allWarehouses.filter((w) => w.ownerId === u.id).length,
      active_leases_count: allBookings.filter(
        (b) => b.clientId === u.id && b.status === 'ACTIVE_LEASED'
      ).length,
      created_at: u.createdAt.toISOString().slice(0, 10),
    }));

    return res.json({ items, page, total_pages: totalPages, total });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load directory.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/users', async (_req, res) => {
  try {
    const allUsers = await listAllUsersDb();
    return res.json(
      allUsers.map((u) => ({
        id: u.id,
        uid: u.uid,
        email: u.email,
        phone_number: u.phoneNumber,
        full_name: u.fullName,
        company_name: u.companyName,
        operating_location: u.operatingLocation,
        role: u.role,
        is_active: u.isActive,
        is_verified: u.isVerified,
        kyc_status: u.kycStatus,
        created_at: u.createdAt.toISOString(),
      }))
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load users.';
    return res.status(500).json({ error: message });
  }
});

router.post('/users/:id/verify-email', async (req, res) => {
  try {
    const userId = Number(req.params.id);
    const user = await findUserByIdDb(userId);
    if (!user) return res.status(404).json({ detail: 'User not found.' });

    await db
      .update(users)
      .set({ isVerified: true, isActive: true, otpCode: null, otpExpiresAt: null })
      .where(eq(users.id, userId));

    return res.json({ message: `Account verified and activated for ${user.email}.` });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to verify user email.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/users/:id/resend-otp', async (req, res) => {
  try {
    const userId = Number(req.params.id);
    const user = await findUserByIdDb(userId);
    if (!user) return res.status(404).json({ detail: 'User not found.' });

    const otpCode = String(Math.floor(100000 + Math.random() * 900000));
    await db
      .update(users)
      .set({ otpCode, otpExpiresAt: Date.now() + 15 * 60_000 })
      .where(eq(users.id, userId));

    const emailResult = await sendOtpEmail({
      toEmail: user.email,
      toName: user.fullName,
      otpCode,
      purpose: 'VERIFY_ACCOUNT',
    });

    return res.json({
      message: emailResult.dispatched
        ? `OTP dispatched to ${user.email} via Brevo.`
        : `Generated OTP ${otpCode}, but Brevo delivery failed: ${emailResult.error}`,
      otp_code: otpCode,
      email_dispatched: emailResult.dispatched,
      email_provider: emailResult.provider,
      sender_email: emailResult.senderEmail || null,
      email_error: emailResult.error || null,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to resend OTP.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/users/:id/detail', async (req, res) => {
  try {
    const userId = Number(req.params.id);
    const user = await findUserByIdDb(userId);
    if (!user) return res.status(404).json({ detail: 'User not found.' });

    const [allWarehouses, allBookings] = await Promise.all([
      listAllWarehousesWithPhotosDb(),
      listAllBookingsDb(),
    ]);
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));

    const spaces = allWarehouses
      .filter((w) => w.ownerId === userId)
      .map((w) => ({
        id: w.id,
        title: w.title,
        district: w.district,
        total_sqft: w.totalSqft,
        is_approved: w.isApproved,
      }));

    const leases = allBookings
      .filter((b) => b.clientId === userId)
      .map((b) => ({
        id: b.id,
        warehouse_title: whMap.get(b.warehouseId)?.title ?? 'Warehouse',
        allocated_billed_sqft: b.allocatedBilledSqft,
        status: b.status,
        advance_payment_status: b.advancePaymentStatus,
      }));

    return res.json({
      user_id: user.id,
      full_name: user.fullName,
      email: user.email,
      phone_number: user.phoneNumber,
      role: user.role,
      operating_location: user.operatingLocation,
      kyc_status: user.kycStatus,
      is_active: user.isActive,
      is_verified: user.isVerified,
      spaces,
      leases,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load user details.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/users/:id/kyc', async (req, res) => {
  try {
    const userId = Number(req.params.id);
    const user = await findUserByIdDb(userId);
    if (!user) return res.status(404).json({ detail: 'User not found.' });

    return res.json({
      user_id: user.id,
      full_name: user.fullName,
      role: user.role,
      kyc_status: user.kycStatus,
      profile: user.kycProfile,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load user KYC.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/users/:id/kyc-verify', async (req, res) => {
  try {
    const userId = Number(req.params.id);
    const user = await findUserByIdDb(userId);
    if (!user) return res.status(404).json({ detail: 'User not found.' });

    const { kyc_status, admin_notes, flagged_fields } = req.body || {};
    const status = String(kyc_status || 'VERIFIED').toUpperCase();
    const updatedProfile = {
      ...(user.kycProfile || {}),
      admin_review_notes: admin_notes || null,
      flagged_fields: Array.isArray(flagged_fields) ? flagged_fields : [],
    };

    await db
      .update(users)
      .set({ kycStatus: status, kycProfile: updatedProfile })
      .where(eq(users.id, userId));

    return res.json({ message: `User KYC marked as ${status}.`, kyc_status: status });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to update KYC status.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/incharges', async (_req, res) => {
  try {
    const [allUsers, allWarehouses, allLogs] = await Promise.all([
      listAllUsersDb(),
      listAllWarehousesWithPhotosDb(),
      listInchargeLogsDb(),
    ]);
    const logsCountMap = new Map<number, number>();
    for (const l of allLogs) {
      logsCountMap.set(l.inchargeId, (logsCountMap.get(l.inchargeId) || 0) + 1);
    }

    const incharges = allUsers
      .filter((u) => u.role === 'warehouse_incharge')
      .map((u) => {
        const assigned = allWarehouses.filter((w) => w.assignedInchargeId === u.id);
        return {
          id: u.id,
          full_name: u.fullName,
          email: u.email,
          phone_number: u.phoneNumber,
          is_active: u.isActive,
          assigned_warehouse_title:
            assigned.length > 0 ? assigned.map((w) => w.title).join(', ') : 'Unassigned',
          assigned_warehouses: assigned.map((w) => ({ id: w.id, title: w.title })),
          logs_count: logsCountMap.get(u.id) || 0,
        };
      });
    return res.json(incharges);
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load incharges.';
    return res.status(500).json({ error: message });
  }
});

router.post('/incharges', async (req, res) => {
  try {
    await ensureDatabaseSeeded();
    const p = req.body || {};
    const fullName = String(p.full_name || '').trim();
    const email = String(p.email || '').trim().toLowerCase();
    const phone = String(p.phone_number || '').trim();
    if (!fullName || !email || !phone) {
      return res.status(400).json({ detail: 'full_name, email, and phone_number are required.' });
    }
    if (await findUserByEmailDb(email)) {
      return res.status(400).json({ detail: 'An account with this email already exists.' });
    }
    if (await findUserByPhoneDb(phone)) {
      return res.status(400).json({ detail: 'An account with this phone number already exists.' });
    }

    const tempPassword =
      p.password && String(p.password).trim().length >= 6
        ? String(p.password).trim()
        : `KWDC@${Math.floor(1000 + Math.random() * 9000)}`;

    const [created] = await db
      .insert(users)
      .values({
        uid: `local-${crypto.randomUUID()}`,
        email,
        phoneNumber: phone,
        fullName,
        companyName: 'KTM-WDC Internal Operations',
        operatingLocation: 'Kathmandu Valley',
        hashedPassword: bcrypt.hashSync(tempPassword, 8),
        role: 'warehouse_incharge',
        isActive: true,
        isVerified: true,
        kycStatus: 'VERIFIED',
      })
      .returning();

    let facilityName = 'Unassigned';
    if (p.warehouse_id) {
      const wh = await getWarehouseByIdDb(Number(p.warehouse_id));
      if (wh) {
        await db
          .update(warehouses)
          .set({ assignedInchargeId: created.id })
          .where(eq(warehouses.id, wh.id));
        facilityName = wh.title;
      }
    }

    return res.json({
      message: `Warehouse Incharge '${fullName}' provisioned!`,
      id: created.id,
      full_name: created.fullName,
      email: created.email,
      temporary_password: tempPassword,
      assigned_facility_name: facilityName,
      login_portal_url: '/login',
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to provision incharge staff.';
    return res.status(500).json({ detail: message });
  }
});

router.put('/incharges/:id/status', async (req, res) => {
  try {
    const id = Number(req.params.id);
    const inc = await findUserByIdDb(id);
    if (!inc || inc.role !== 'warehouse_incharge') {
      return res.status(404).json({ detail: 'Warehouse Incharge not found.' });
    }
    const nextActive = !inc.isActive;
    await db.update(users).set({ isActive: nextActive }).where(eq(users.id, id));
    return res.json({
      message: `${inc.fullName} marked as ${nextActive ? 'ACTIVE' : 'SUSPENDED'}.`,
      is_active: nextActive,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to update status.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/vehicles', async (_req, res) => {
  try {
    const [allVehicles, allUsers, allDrivers] = await Promise.all([
      listVehiclesDb(),
      listAllUsersDb(),
      listDriversDb(),
    ]);
    const userMap = new Map(allUsers.map((u) => [u.id, u]));
    return res.json(
      allVehicles.map((v) => {
        const partner = userMap.get(v.fleetPartnerId);
        const drvList = allDrivers
          .filter((d) => d.assignedVehicleId === v.id)
          .map((d) => `${d.fullName} (${d.phoneNumber})`);
        return {
          id: v.id,
          fleet_partner_id: v.fleetPartnerId,
          partner_name: partner?.fullName || 'Fleet Partner',
          operator_type: partner?.fleetOperatorType || 'COMMERCIAL_FLEET',
          assigned_drivers: drvList.length ? drvList.join(', ') : 'Unassigned',
          category: v.category,
          model_name: v.modelName,
          license_plate: v.licensePlate,
          bluebook_number: v.bluebookNumber,
          bluebook_photo_url: v.bluebookPhotoUrl,
          payload_capacity_kg: v.payloadCapacityKg,
          payload_capacity_tons: Math.round((v.payloadCapacityKg / 1000) * 10) / 10,
          volume_capacity_cft: v.volumeCapacityCft,
          is_verified: v.isVerified,
          is_available: v.isAvailable,
          current_lat: v.currentLat,
          current_lng: v.currentLng,
        };
      })
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load vehicles.';
    return res.status(500).json({ error: message });
  }
});

router.post('/vehicles/:id/verify', async (req, res) => {
  try {
    const vId = Number(req.params.id);
    const verified = String(req.query.verified ?? req.body?.verified ?? 'true') !== 'false';
    const [existing] = await db.select().from(vehicles).where(eq(vehicles.id, vId)).limit(1);
    if (!existing) return res.status(404).json({ detail: 'Vehicle not found.' });

    await db.update(vehicles).set({ isVerified: verified }).where(eq(vehicles.id, vId));
    return res.json({
      message: `Vehicle ${existing.licensePlate} bluebook marked as ${verified ? 'VERIFIED' : 'UNVERIFIED'}.`,
      is_verified: verified,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to verify vehicle.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/fleet-radar', async (_req, res) => {
  try {
    const [allVehicles, allDrivers, allOrders] = await Promise.all([
      listVehiclesDb(),
      listDriversDb(),
      listDispatchOrdersDb(),
    ]);
    const radar = allVehicles.map((v, idx) => {
      const drv = allDrivers.find((d) => d.assignedVehicleId === v.id);
      const activeOrder = allOrders.find(
        (o) => o.vehicleId === v.id && ['ASSIGNED', 'EN_ROUTE'].includes(o.status)
      );
      const lat = activeOrder?.liveLat ?? v.currentLat ?? 27.69 + idx * 0.012;
      const lng = activeOrder?.liveLng ?? v.currentLng ?? 85.3 + idx * 0.014;
      return {
        vehicle_id: v.id,
        license_plate: v.licensePlate,
        vehicle_category: v.category,
        payload_capacity_tons: Math.round((v.payloadCapacityKg / 1000) * 10) / 10,
        driver_name: drv?.fullName || 'Unassigned',
        driver_phone: drv?.phoneNumber || '-',
        current_node: activeOrder
          ? `${activeOrder.pickupAddress} → ${activeOrder.destinationAddress}`
          : v.isAvailable
          ? 'Standby Depot (Kathmandu)'
          : 'On Active Haul',
        speed_kmh: activeOrder?.status === 'EN_ROUTE' ? 38 : 0,
        is_active: Boolean(activeOrder),
        telemetry_status: activeOrder ? activeOrder.status : v.isAvailable ? 'IDLE_READY' : 'BUSY',
        latitude: lat,
        longitude: lng,
      };
    });
    return res.json(radar);
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load fleet radar.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/payouts', async (_req, res) => {
  try {
    const [allBookings, allWarehouses, allUsers, existingPayouts] = await Promise.all([
      listAllBookingsDb(),
      listAllWarehousesWithPhotosDb(),
      listAllUsersDb(),
      listOwnerPayoutsDb(),
    ]);
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const userMap = new Map(allUsers.map((u) => [u.id, u]));
    const payoutMap = new Map(existingPayouts.map((p) => [p.bookingId, p]));

    const rows = [];
    for (const b of allBookings) {
      if (!['ACTIVE_LEASED', 'APPROVED_CONTRACT_DISPATCHED'].includes(b.status)) continue;
      const w = whMap.get(b.warehouseId);
      if (!w) continue;
      const owner = userMap.get(w.ownerId);
      const rec = payoutMap.get(b.id);
      const grossRent =
        rec?.grossRentNpr ??
        Math.round(b.allocatedBilledSqft * w.monthlyRatePerSqft * 100) / 100;
      const fee10 = rec?.platformFee10Pct ?? Math.round(grossRent * 0.1 * 100) / 100;
      const net90 = Math.round((grossRent - fee10) * 100) / 100;

      rows.push({
        booking_id: b.id,
        lease_number: `KWDC-LEASE-${String(b.id).padStart(4, '0')}`,
        warehouse_title: w.title,
        warehouse_location: `${w.municipality}, ${w.district}`,
        owner_name: owner?.fullName || 'Property Owner',
        owner_phone: owner?.phoneNumber || '-',
        allocated_sqft: b.allocatedBilledSqft,
        monthly_gross_rent: grossRent,
        kwdc_platform_fee_10pct: fee10,
        net_owner_payout_90pct: net90,
        payout_status: rec?.status || 'READY_FOR_DISBURSEMENT',
      });
    }
    return res.json(rows.reverse());
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load payouts.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/payouts/:bookingId/disburse', async (req, res) => {
  try {
    await ensureDatabaseSeeded();
    const bookingId = Number(req.params.bookingId);
    const b = await getBookingByIdDb(bookingId);
    if (!b) return res.status(404).json({ detail: 'Booking not found.' });
    const w = await getWarehouseByIdDb(b.warehouseId);
    if (!w) return res.status(404).json({ detail: 'Warehouse not found.' });

    const txRef = String(req.body?.transaction_ref || `NCHL-${Date.now()}`).trim();
    const grossRent = Math.round(b.allocatedBilledSqft * w.monthlyRatePerSqft * 100) / 100;
    const fee10 = Math.round(grossRent * 0.1 * 100) / 100;
    const netBeforeTds = Math.round((grossRent - fee10) * 100) / 100;
    const tds10 = Math.round(netBeforeTds * 0.1 * 100) / 100;
    const netDeposit = Math.round((netBeforeTds - tds10) * 100) / 100;

    const existing = await db
      .select()
      .from(ownerPayouts)
      .where(eq(ownerPayouts.bookingId, bookingId))
      .limit(1);

    if (existing[0]) {
      await db
        .update(ownerPayouts)
        .set({ status: 'DISBURSED', paymentReference: txRef, disbursedAt: new Date() })
        .where(eq(ownerPayouts.id, existing[0].id));
    } else {
      await db.insert(ownerPayouts).values({
        bookingId: b.id,
        ownerId: w.ownerId,
        warehouseId: w.id,
        periodLabel: new Date().toISOString().slice(0, 7),
        grossRentNpr: grossRent,
        platformFee10Pct: fee10,
        tds10Pct: tds10,
        netDepositNpr: netDeposit,
        tdsCertificateNo: `TDS-2083-${String(b.id).padStart(4, '0')}`,
        paymentReference: txRef,
        status: 'DISBURSED',
        disbursedAt: new Date(),
      });
    }

    await createNotificationDb({
      userId: w.ownerId,
      eventType: 'OWNER_PAYOUT_DISBURSED',
      title: `Payout Disbursed: Rs. ${netDeposit.toLocaleString()}`,
      message: `Disbursed for ${w.title} (Lease #KW-${b.id}) via ref ${txRef}.`,
      relatedType: 'booking',
      relatedId: b.id,
    });

    return res.json({
      message: `Owner payout disbursed for Lease #KW-${b.id} (Ref: ${txRef}).`,
      status: 'DISBURSED',
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to disburse payout.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/maintenance-holds', async (_req, res) => {
  try {
    const [allWarehouses, allUsers] = await Promise.all([
      listAllWarehousesWithPhotosDb(),
      listAllUsersDb(),
    ]);
    const userMap = new Map(allUsers.map((u) => [u.id, u]));
    const holds = allWarehouses
      .filter((w) => w.isOnMaintenanceHold || Boolean(w.holdReasonNote))
      .map((w) => {
        const owner = userMap.get(w.ownerId);
        return {
          warehouse_id: w.id,
          warehouse_title: w.title,
          owner_name: owner?.fullName || 'Property Owner',
          owner_phone: owner?.phoneNumber || '-',
          total_sqft: w.totalSqft,
          hold_reason_note: w.holdReasonNote || 'Maintenance scheduled',
          is_on_maintenance_hold: w.isOnMaintenanceHold,
        };
      });
    return res.json(holds);
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load maintenance holds.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/maintenance-holds/:warehouseId/action', async (req, res) => {
  try {
    const whId = Number(req.params.warehouseId);
    const w = await getWarehouseByIdDb(whId);
    if (!w) return res.status(404).json({ detail: 'Warehouse not found.' });
    const action = String(req.body?.action || 'RELEASE').toUpperCase();
    const setHold = action !== 'RELEASE';
    const note = req.body?.admin_notes ? String(req.body.admin_notes).trim() : w.holdReasonNote;

    await db
      .update(warehouses)
      .set({
        isOnMaintenanceHold: setHold,
        holdReasonNote: setHold ? note || 'Admin Maintenance Freeze' : null,
        isAvailable: setHold ? false : w.isApproved,
      })
      .where(eq(warehouses.id, whId));

    await createNotificationDb({
      userId: w.ownerId,
      eventType: setHold ? 'MAINTENANCE_HOLD_ACTIVE' : 'MAINTENANCE_HOLD_RELEASED',
      title: setHold ? `Maintenance Hold Active: ${w.title}` : `Hold Released: ${w.title}`,
      message: setHold
        ? `Facility placed on maintenance hold${note ? `: ${note}` : '.'}`
        : 'Facility released back to live marketplace catalog.',
      relatedType: 'warehouse',
      relatedId: w.id,
    });

    return res.json({
      message: setHold
        ? `Facility '${w.title}' placed on Maintenance Hold.`
        : `Maintenance Hold released for '${w.title}'.`,
      is_on_maintenance_hold: setHold,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to update maintenance hold.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/change-requests', async (_req, res) => {
  try {
    const [allReqs, allWarehouses, allUsers] = await Promise.all([
      listChangeRequestsDb(),
      listAllWarehousesWithPhotosDb(),
      listAllUsersDb(),
    ]);
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const userMap = new Map(allUsers.map((u) => [u.id, u]));

    return res.json(
      allReqs.map((r) => {
        const w = whMap.get(r.warehouseId);
        const o = userMap.get(r.ownerId);
        const payload = (r.proposedPayload || {}) as {
          requested_rate_per_sqft?: number | null;
          effective_after?: string | null;
        };
        return {
          id: r.id,
          warehouse_id: r.warehouseId,
          warehouse_title: w?.title || 'Warehouse',
          owner_name: o?.fullName || 'Owner',
          request_type: r.requestType,
          requested_rate_per_sqft: payload.requested_rate_per_sqft ?? null,
          effective_after: payload.effective_after ?? null,
          reason_note: r.reason,
          status: r.status,
          admin_notes: r.adminNotes,
          created_at: r.createdAt.toISOString(),
        };
      })
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load change requests.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/change-requests/:id/process', async (req, res) => {
  try {
    const reqId = Number(req.params.id);
    const allReqs = await listChangeRequestsDb();
    const cr = allReqs.find((x) => x.id === reqId);
    if (!cr) return res.status(404).json({ detail: 'Change request not found.' });

    const status = String(req.body?.status || 'APPROVED').toUpperCase();
    const adminNotes = String(req.body?.admin_notes || '').trim();
    await db
      .update(warehouseChangeRequests)
      .set({ status, adminNotes: adminNotes || null })
      .where(eq(warehouseChangeRequests.id, reqId));

    const w = await getWarehouseByIdDb(cr.warehouseId);
    if (status === 'APPROVED' && w) {
      const payload = (cr.proposedPayload || {}) as { requested_rate_per_sqft?: number | null };
      if (cr.requestType === 'RATE_REVISION' && payload.requested_rate_per_sqft) {
        await db
          .update(warehouses)
          .set({
            monthlyRatePerSqft: Number(payload.requested_rate_per_sqft),
            clientRatePerSqft: Number(payload.requested_rate_per_sqft),
          })
          .where(eq(warehouses.id, w.id));
      } else if (cr.requestType.includes('DELIST')) {
        await db
          .update(warehouses)
          .set({ isAvailable: false, isOnMaintenanceHold: true, holdReasonNote: cr.reason })
          .where(eq(warehouses.id, w.id));
      }
    }

    await createNotificationDb({
      userId: cr.ownerId,
      eventType: 'CHANGE_REQUEST_PROCESSED',
      title: `Change Request ${status} (${w?.title || 'Facility'})`,
      message: `${cr.requestType.replace(/_/g, ' ')} marked ${status}${adminNotes ? `: ${adminNotes}` : '.'}`,
      relatedType: 'warehouse',
      relatedId: cr.warehouseId,
    });

    return res.json({ message: `Owner change request #${reqId} marked ${status}.` });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to process change request.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/feature-requests', async (_req, res) => {
  try {
    const [allReqs, allWarehouses, allUsers] = await Promise.all([
      listFeatureRequestsDb(),
      listAllWarehousesWithPhotosDb(),
      listAllUsersDb(),
    ]);
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const userMap = new Map(allUsers.map((u) => [u.id, u]));

    return res.json(
      allReqs.map((r) => {
        const meta = parseFeatureAdminMeta(r.adminNotes);
        return {
          id: r.id,
          client_id: r.clientId,
          client_name: userMap.get(r.clientId)?.fullName || 'Client',
          warehouse_id: r.warehouseId,
          warehouse_title: whMap.get(r.warehouseId)?.title || 'Warehouse',
          booking_id: r.bookingId || 0,
          requested_features: parseFeatureRequestedList(r.requestedFeature),
          notes: r.justification,
          estimated_addon_charge_npr: meta.estimated_addon_charge_npr,
          admin_notes: meta.admin_notes,
          status: r.status,
          created_at: r.createdAt.toISOString(),
        };
      })
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load feature requests.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/feature-requests/:id/process', async (req, res) => {
  try {
    const reqId = Number(req.params.id);
    const allReqs = await listFeatureRequestsDb();
    const fr = allReqs.find((x) => x.id === reqId);
    if (!fr) return res.status(404).json({ detail: 'Feature request not found.' });

    const status = String(req.body?.status || 'BILLED_SEPARATELY').toUpperCase();
    const charge = Number(req.body?.estimated_addon_charge_npr || 0);
    const adminNotes = String(req.body?.admin_notes || '').trim();

    await db
      .update(featureRequests)
      .set({
        status,
        adminNotes: JSON.stringify({
          __fr: true,
          estimated_addon_charge_npr: charge,
          admin_notes: adminNotes,
        }),
      })
      .where(eq(featureRequests.id, reqId));

    await createNotificationDb({
      userId: fr.clientId,
      eventType: 'FEATURE_REQUEST_PROCESSED',
      title: `Feature Request #FR-${fr.id} Updated (${status})`,
      message: `${adminNotes || `Status: ${status}`}${charge > 0 ? ` (Add-on Charge: Rs. ${charge})` : ''}`,
      relatedType: 'feature_request',
      relatedId: fr.id,
    });

    return res.json({ message: `Feature Request #FR-${fr.id} marked ${status}.` });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to process feature request.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/schedule-requests', async (req, res) => {
  try {
    const [allReqs, allWarehouses, allUsers] = await Promise.all([
      listScheduleRequestsDb(),
      listAllWarehousesWithPhotosDb(),
      listAllUsersDb(),
    ]);
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const userMap = new Map(allUsers.map((u) => [u.id, u]));

    const statusFilter = String(req.query.status || '').toUpperCase();
    const locFilter = String(req.query.location || '').trim().toLowerCase();
    const df = req.query.date_from ? new Date(String(req.query.date_from)).getTime() : null;
    const dt = req.query.date_to ? new Date(String(req.query.date_to)).getTime() : null;

    const filtered = allReqs.filter((r) => {
      if (statusFilter && r.status.toUpperCase() !== statusFilter) return false;
      if (locFilter && !r.preferredArea.toLowerCase().includes(locFilter)) return false;
      if (df !== null && r.createdAt.getTime() < df) return false;
      if (dt !== null && r.createdAt.getTime() > dt + 86400_000) return false;
      return true;
    });

    return res.json(
      filtered.map((r) => {
        const client = userMap.get(r.clientId);
        const meta = parseScheduleNotes(r.notes);
        return {
          id: r.id,
          client_id: r.clientId,
          client_name: client?.fullName || 'Client',
          client_phone: client?.phoneNumber || '-',
          required_sqft: r.requiredSqft,
          location_preference: r.preferredArea,
          preferred_start_date: r.expectedStartDate || 'Flexible',
          duration_type: meta.duration_type,
          duration_value: r.durationMonths,
          goods_type: r.cargoType,
          special_needs: meta.special_needs,
          notes: meta.notes,
          status: r.status,
          admin_notes: r.adminNotes,
          matched_warehouse_id: r.matchedWarehouseId,
          matched_warehouse_title: r.matchedWarehouseId
            ? whMap.get(r.matchedWarehouseId)?.title || null
            : null,
          created_at: r.createdAt.toISOString(),
        };
      })
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load schedule requests.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/schedule-requests/:id/process', async (req, res) => {
  try {
    const reqId = Number(req.params.id);
    const allReqs = await listScheduleRequestsDb();
    const sr = allReqs.find((x) => x.id === reqId);
    if (!sr) return res.status(404).json({ detail: 'Schedule request not found.' });

    const status = String(req.body?.status || 'IN_REVIEW').toUpperCase();
    const adminNotes = String(req.body?.admin_notes || '').trim();
    await db
      .update(scheduleRequests)
      .set({ status, adminNotes: adminNotes || sr.adminNotes })
      .where(eq(scheduleRequests.id, reqId));

    await createNotificationDb({
      userId: sr.clientId,
      eventType: 'SCHEDULE_REQUEST_UPDATED',
      title: `Warehouse Schedule Request #SR-${sr.id}: ${status}`,
      message: adminNotes || `Your scheduled storage request status is now ${status}.`,
      relatedType: 'schedule_request',
      relatedId: sr.id,
    });

    return res.json({ message: `Schedule request #SR-${reqId} updated to ${status}.` });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to update schedule request.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/schedule-requests/:id/match-book', async (req, res) => {
  try {
    await ensureDatabaseSeeded();
    const reqId = Number(req.params.id);
    const allReqs = await listScheduleRequestsDb();
    const sr = allReqs.find((x) => x.id === reqId);
    if (!sr) return res.status(404).json({ detail: 'Schedule request not found.' });

    const p = req.body || {};
    const whId = Number(p.warehouse_id || 0);
    const w = await getWarehouseByIdDb(whId);
    if (!w || !w.isApproved) {
      return res.status(404).json({ detail: 'Approved warehouse not found.' });
    }
    const reqSqft = Number(p.requested_sqft || sr.requiredSqft || 500);
    if (reqSqft <= 0 || reqSqft > w.availableSqft) {
      return res.status(400).json({
        detail: `Requested ${reqSqft} sq ft exceeds available ${w.availableSqft} sq ft.`,
      });
    }

    const client = await findUserByIdDb(sr.clientId);
    const clientRate = w.clientRatePerSqft && w.clientRatePerSqft > 0 ? w.clientRatePerSqft : w.monthlyRatePerSqft;
    const dtype = String(p.booking_duration_type || 'MONTHLY').toUpperCase();
    const dval = Math.max(1, Number(p.duration_value || sr.durationMonths || 3));
    const calc = calculateFlexibleStorageCost(reqSqft, clientRate, dtype, dval);

    const [booking] = await db
      .insert(bookings)
      .values({
        clientId: sr.clientId,
        warehouseId: w.id,
        requestedSqft: reqSqft,
        allocatedBilledSqft: reqSqft,
        monthlyBaseRent: calc.base_rent,
        kwdcMarginAmount: 0,
        vat13Percent: calc.vat_13_percent,
        totalMonthlyBill: calc.total_bill,
        status: 'PENDING_REVIEW',
        bookingDurationType: calc.booking_duration_type,
        durationValue: calc.duration_value,
        durationDays: calc.duration_days,
        clientIntendedUse: sr.cargoType,
        securityDepositNpr: calc.security_deposit_npr,
        depositStatus: calc.security_deposit_npr > 0 ? 'DUE' : 'NONE',
        vatInclusiveRate: clientRate,
        termsAccepted: true,
        slaExpiresAt: new Date(Date.now() + 2 * 3600_000).toISOString(),
        slaStatus: 'HOLD_ACTIVE',
        adminConfirmed: false,
        advancePaymentStatus: 'PAYMENT_DUE',
      })
      .returning();

    const invNumber = `KWDC-2083-${String(booking.id).padStart(4, '0')}`;
    const invData = await generateIrdTaxInvoice({
      invoiceNumber: invNumber,
      buyerName: client?.fullName || 'Commercial Client',
      buyerPan: client?.kycPanVat,
      serviceType: `STORAGE_${calc.booking_duration_type}`,
      baseTariff: calc.total_bill,
      vatInclusive: true,
    });
    await db.insert(taxInvoices).values({
      invoiceNumber: invNumber,
      storageBookingId: booking.id,
      freightOrderId: null,
      buyerName: client?.fullName || 'Commercial Client',
      buyerPanVat: client?.kycPanVat ?? null,
      sellerName: invData.seller_name,
      sellerPanVat: invData.seller_pan,
      taxableBaseAmount: invData.taxable_amount,
      kwdcAdminMargin: 0,
      vat13Percent: invData.vat_13_percent,
      grossTotalNpr: invData.gross_total_npr,
      qrPayload: invData.qr_payload,
      qrDataUri: invData.qr_data_uri,
      paymentStatus: 'UNPAID',
    });

    const adminNotes = String(p.admin_notes || `Matched & booked at ${w.title}`).trim();
    await db
      .update(scheduleRequests)
      .set({ status: 'BOOKED', matchedWarehouseId: w.id, adminNotes })
      .where(eq(scheduleRequests.id, sr.id));

    await createNotificationDb({
      userId: sr.clientId,
      eventType: 'SCHEDULE_MATCHED_BOOKED',
      title: `Facility Matched & Booked (#KW-${booking.id})`,
      message: `Your request #SR-${sr.id} has been matched to ${w.title} (${reqSqft} sq ft). Invoice ${invNumber} is ready for payment.`,
      relatedType: 'booking',
      relatedId: booking.id,
    });

    return res.json({
      message: `Matched #SR-${sr.id} to '${w.title}' and created Booking #KW-${booking.id}.`,
      booking_id: booking.id,
      invoice_number: invNumber,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to match and book.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/incharge-logs', async (req, res) => {
  try {
    const whFilter = req.query.warehouse_id ? Number(req.query.warehouse_id) : null;
    const [allLogs, allWarehouses, allUsers] = await Promise.all([
      listInchargeLogsDb(),
      listAllWarehousesWithPhotosDb(),
      listAllUsersDb(),
    ]);
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const userMap = new Map(allUsers.map((u) => [u.id, u]));

    const filtered = whFilter ? allLogs.filter((l) => l.warehouseId === whFilter) : allLogs;
    return res.json(
      filtered.map((l) => {
        const parsed = parseInchargeLogNotes(l.notes);
        const inc = userMap.get(l.inchargeId);
        return {
          id: l.id,
          warehouse_id: l.warehouseId,
          warehouse_title: whMap.get(l.warehouseId)?.title || 'Warehouse',
          incharge_name: inc?.fullName || 'Facility Incharge',
          incharge_phone: inc?.phoneNumber || '-',
          log_type: l.logType,
          severity: l.severity,
          summary: parsed.summary,
          detailed_notes: parsed.detailed_notes,
          admin_reviewed: Boolean(l.adminFeedback),
          admin_feedback: l.adminFeedback,
          timestamp: l.createdAt.toISOString(),
        };
      })
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load incharge logs.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/incharge-logs/:id/feedback', async (req: AuthRequest, res) => {
  try {
    const logId = Number(req.params.id);
    const fb = String(req.query.feedback || req.body?.feedback || '').trim();
    if (!fb) return res.status(400).json({ detail: 'Feedback text is required.' });
    const [existing] = await db
      .select()
      .from(inchargeLogs)
      .where(eq(inchargeLogs.id, logId))
      .limit(1);
    if (!existing) return res.status(404).json({ detail: 'Incharge log not found.' });

    await db
      .update(inchargeLogs)
      .set({ adminFeedback: fb, feedbackById: req.user!.id, feedbackAt: new Date() })
      .where(eq(inchargeLogs.id, logId));

    await createNotificationDb({
      userId: existing.inchargeId,
      eventType: 'ADMIN_LOG_FEEDBACK',
      title: `SuperAdmin Reviewed Shift Report #${logId}`,
      message: fb,
      relatedType: 'incharge_log',
      relatedId: logId,
    });

    return res.json({ message: 'Admin review feedback saved.' });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to save feedback.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/incident-reports', async (req, res) => {
  try {
    const whFilter = req.query.warehouse_id ? Number(req.query.warehouse_id) : null;
    const [allIncidents, allWarehouses, allUsers] = await Promise.all([
      listIncidentReportsDb(),
      listAllWarehousesWithPhotosDb(),
      listAllUsersDb(),
    ]);
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const userMap = new Map(allUsers.map((u) => [u.id, u]));

    const filtered = whFilter
      ? allIncidents.filter((r) => r.warehouseId === whFilter)
      : allIncidents;
    return res.json(
      filtered.map((r) => {
        const rep = userMap.get(r.reporterId);
        return {
          id: r.id,
          timestamp: r.createdAt.toISOString(),
          warehouse_id: r.warehouseId,
          warehouse_title: whMap.get(r.warehouseId)?.title || 'Warehouse',
          reporter_name: rep?.fullName || 'Staff',
          reporter_phone: rep?.phoneNumber || '-',
          incident_category: r.incidentType,
          severity: r.severity,
          description: `${r.title}: ${r.description}`,
          police_alert_dispatched:
            r.incidentType === 'POLICE_ALERT' || r.severity === 'CRITICAL',
          status: r.status,
        };
      })
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load incident reports.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/holdover-leases', async (_req, res) => {
  try {
    const [allBookings, allWarehouses, allUsers, allStock] = await Promise.all([
      listAllBookingsDb(),
      listAllWarehousesWithPhotosDb(),
      listAllUsersDb(),
      listAllStockItemsDb(),
    ]);
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const userMap = new Map(allUsers.map((u) => [u.id, u]));
    const nowMs = Date.now();

    const rows = [];
    for (const b of allBookings) {
      if (!b.leaseEndDate || !['ACTIVE_LEASED', 'APPROVED_CONTRACT_DISPATCHED'].includes(b.status)) {
        continue;
      }
      const endMs = new Date(b.leaseEndDate).getTime();
      if (Number.isNaN(endMs) || endMs >= nowMs) continue;
      const remUnits = allStock
        .filter((s) => s.clientId === b.clientId && s.warehouseId === b.warehouseId)
        .reduce((sum, s) => sum + s.totalQuantity, 0);
      if (remUnits <= 0) continue;
      rows.push({
        booking_id: b.id,
        warehouse_title: whMap.get(b.warehouseId)?.title || 'Warehouse',
        client_name: userMap.get(b.clientId)?.fullName || 'Client',
        client_phone: userMap.get(b.clientId)?.phoneNumber || '-',
        lease_end_date: b.leaseEndDate.slice(0, 10),
        remaining_units: remUnits,
      });
    }
    return res.json(rows);
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load holdover leases.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/lien-overdue-leases', async (_req, res) => {
  try {
    const [allBookings, allWarehouses, allUsers] = await Promise.all([
      listAllBookingsDb(),
      listAllWarehousesWithPhotosDb(),
      listAllUsersDb(),
    ]);
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const userMap = new Map(allUsers.map((u) => [u.id, u]));

    const rows = allBookings
      .filter((b) => !['CANCELLED', 'EXPIRED'].includes(b.status))
      .map((b) => ({
        id: b.id,
        lease_ref: `KWDC-LEASE-${String(b.id).padStart(4, '0')}`,
        client_name: userMap.get(b.clientId)?.fullName || 'Client',
        warehouse_title: whMap.get(b.warehouseId)?.title || 'Warehouse',
        booking_duration_type: b.bookingDurationType,
        allocated_billed_sqft: b.allocatedBilledSqft,
        advance_payment_status: b.advancePaymentStatus,
        is_gate_frozen: b.isGateFrozen,
        is_forfeited: b.isForfeited,
        last_reminder_stage: b.lastReminderStage,
        notifications_count: b.lastReminderStage ? 1 : 0,
      }));
    return res.json(rows.reverse());
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load lien leases.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/bookings/:id/push-lien-reminder', async (req, res) => {
  try {
    await ensureDatabaseSeeded();
    const bId = Number(req.params.id);
    const b = await getBookingByIdDb(bId);
    if (!b) return res.status(404).json({ detail: 'Booking not found.' });

    const stage = String(req.body?.stage || 'NOTICE_15_DAYS').toUpperCase();
    const w = await getWarehouseByIdDb(b.warehouseId);
    const updates: Partial<typeof bookings.$inferInsert> = {
      lastReminderStage: stage,
      lastReminderAt: new Date(),
    };

    if (stage === 'GATE_FROZEN_5_DAYS') {
      updates.isGateFrozen = true;
    } else if (stage === 'FORFEITED_AUCTION') {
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

      await db.insert(auctions).values({
        bookingId: b.id,
        warehouseId: b.warehouseId,
        clientId: b.clientId,
        overdueAmountNpr: arrears,
        reservePriceNpr: Math.round(arrears * 1.1),
        status: 'AUCTION_OPEN',
        notes: itemSummary,
      });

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
      message: `Formal notice issued on Lease #KW-${b.id} (${w?.title || 'Warehouse'}).`,
      relatedType: 'booking',
      relatedId: b.id,
    });

    return res.json({
      message: `Lien stage '${stage}' pushed for Lease #KW-${b.id}.`,
      stage,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to push lien stage.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/lien-sweep', async (_req, res) => {
  try {
    const allBookings = await listAllBookingsDb();
    const nowMs = Date.now();
    let flagged = 0;
    for (const b of allBookings) {
      if (b.status !== 'ACTIVE_LEASED' || !b.leaseEndDate) continue;
      const daysLeft = Math.ceil((new Date(b.leaseEndDate).getTime() - nowMs) / 86400_000);
      if (daysLeft <= 5 && !b.isGateFrozen) {
        await db
          .update(bookings)
          .set({
            isGateFrozen: true,
            lastReminderStage: 'GATE_FROZEN_5_DAYS',
            lastReminderAt: new Date(),
          })
          .where(eq(bookings.id, b.id));
        flagged++;
      }
    }
    return res.json({
      message: `Automated Lien Sweep completed: ${flagged} overdue lease(s) flagged.`,
      flagged_count: flagged,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Lien sweep failed.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/auctions', async (_req, res) => {
  try {
    const [allAuctions, allWarehouses, allUsers] = await Promise.all([
      listAuctionsDb(),
      listAllWarehousesWithPhotosDb(),
      listAllUsersDb(),
    ]);
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const userMap = new Map(allUsers.map((u) => [u.id, u]));

    return res.json(
      allAuctions.map((a) => ({
        id: a.id,
        lot_number: `LOT-KWDC-${String(a.id).padStart(4, '0')}`,
        item_summary: a.notes || `Forfeited Lease #KW-${a.bookingId} Cargo`,
        warehouse_title: whMap.get(a.warehouseId)?.title || 'Warehouse',
        former_client_name: userMap.get(a.clientId)?.fullName || 'Former Tenant',
        arrears_owed_npr: a.overdueAmountNpr,
        reserve_price_npr: a.reservePriceNpr,
        winning_bid_npr: a.highestBidNpr,
        buyer_name: a.winnerName,
        auction_status: a.status,
      }))
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load auctions.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/auctions/:id/update', async (req, res) => {
  try {
    const aId = Number(req.params.id);
    const [existing] = await db.select().from(auctions).where(eq(auctions.id, aId)).limit(1);
    if (!existing) return res.status(404).json({ detail: 'Auction lot not found.' });

    const status = String(req.body?.auction_status || 'SOLD').toUpperCase();
    const bid = Number(req.body?.winning_bid_npr || existing.reservePriceNpr);
    const buyer = String(req.body?.buyer_name || 'Liquidator').trim();

    await db
      .update(auctions)
      .set({ status, highestBidNpr: bid, winnerName: buyer })
      .where(eq(auctions.id, aId));

    return res.json({
      message: `Auction lot #${aId} marked as ${status} (Rs. ${bid.toLocaleString()}).`,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to update auction.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/sms-outbox', async (_req, res) => {
  try {
    const logs = await listSmsOutboxDb();
    return res.json({
      provider_mode: 'Cloud SQL Audit Outbox (Nepal SMS Ready)',
      logs: logs.map((l) => ({
        id: l.id,
        created_at: l.createdAt.toISOString(),
        phone_number: l.recipientPhone,
        purpose: l.purpose,
        provider: l.recipientRole,
        status: l.status,
        message: l.message,
      })),
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load SMS outbox.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/invoices', async (_req, res) => {
  try {
    const allInvoices = await listAllInvoicesDb();
    return res.json(
      allInvoices
        .map((inv) => ({
          id: inv.id,
          invoice_number: inv.invoiceNumber,
          storage_booking_id: inv.storageBookingId,
          freight_order_id: inv.freightOrderId,
          buyer_name: inv.buyerName,
          buyer_pan_vat: inv.buyerPanVat,
          seller_name: inv.sellerName,
          seller_pan_vat: inv.sellerPanVat,
          taxable_base_amount: inv.taxableBaseAmount,
          kwdc_admin_margin: inv.kwdcAdminMargin,
          vat_13_percent: inv.vat13Percent,
          gross_total_npr: inv.grossTotalNpr,
          qr_payload: inv.qrPayload,
          qr_data_uri: inv.qrDataUri,
          payment_status: inv.paymentStatus,
          issued_at: inv.issuedAt.toISOString(),
        }))
        .reverse()
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load invoices.';
    return res.status(500).json({ error: message });
  }
});

router.get('/fare-config', async (_req, res) => {
  try {
    const cfg = await getPlatformConfigDb();
    const sims = [
      { key: 'PICKUP_VAN', label: 'Van / Pickup', wt: 1000 },
      { key: 'MINI_TRUCK', label: 'Mini Truck / Canter', wt: 3000 },
      { key: 'HEAVY_TRUCK', label: 'Heavy Truck', wt: 8000 },
      { key: 'CONTAINER_TRAILER', label: 'Container Trailer', wt: 18000 },
    ].map((c) => {
      const b = calculateFreightBenchmark(c.key, 15, c.wt, cfg);
      return {
        category_label: c.label,
        weight_kg: c.wt,
        formula_breakdown: b.formula_description,
        benchmark_fare_npr: b.benchmark_fare_npr,
        platform_revenue_npr: b.platform_revenue_npr,
        driver_payout_npr: b.driver_payout_npr,
      };
    });

    return res.json({
      ...cfg,
      flag_drops: {
        van_pickup: cfg.flag_drop_van_pickup,
        mini_truck: cfg.flag_drop_mini_truck,
        heavy_truck: cfg.flag_drop_heavy_truck,
        container_trailer: cfg.flag_drop_container_trailer,
      },
      rates_per_km: {
        van_pickup: cfg.rate_per_km_van_pickup,
        mini_truck: cfg.rate_per_km_mini_truck,
        heavy_truck: cfg.rate_per_km_heavy_truck,
        container_trailer: cfg.rate_per_km_container_trailer,
      },
      simulations_15km: sims,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load fare config.';
    return res.status(500).json({ error: message });
  }
});

router.post('/fare-config', async (req, res) => {
  try {
    const updated = await updatePlatformConfigDb(req.body || {});
    return res.json({ message: 'Fare configuration updated.', config: updated });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to update fare config.';
    return res.status(500).json({ error: message });
  }
});

router.get('/notifications', async (req: AuthRequest, res) => {
  try {
    const [list, schedReqs, featReqs] = await Promise.all([
      listUserNotificationsDb(req.user!.id),
      listScheduleRequestsDb(),
      listFeatureRequestsDb(),
    ]);
    const pendingSched = schedReqs.filter((r) =>
      ['NEW', 'OPEN', 'IN_REVIEW'].includes(r.status.toUpperCase())
    ).length;
    const pendingFeat = featReqs.filter((r) =>
      ['PENDING_REVIEW', 'PENDING'].includes(r.status.toUpperCase())
    ).length;

    return res.json({
      unread_count: list.filter((n) => !n.isRead).length,
      pending_schedule_count: pendingSched,
      pending_feature_count: pendingFeat,
      notifications: list.map((n) => ({
        id: n.id,
        user_id: n.userId,
        event_type: n.eventType,
        title: n.title,
        message: n.message,
        related_type: n.relatedType,
        related_id: n.relatedId,
        is_read: n.isRead,
        created_at: n.createdAt.toISOString(),
      })),
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load notifications.';
    return res.status(500).json({ error: message });
  }
});

router.post('/notifications/:id/read', async (req: AuthRequest, res) => {
  try {
    const result = await markNotificationReadDb(Number(req.params.id), req.user!.id, true);
    if (!result.found) return res.status(404).json({ detail: 'Notification not found.' });
    return res.json({ message: 'Notification marked as read.' });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to update notification.';
    return res.status(500).json({ error: message });
  }
});

router.post('/notifications/read-all', async (req: AuthRequest, res) => {
  try {
    await markAllNotificationsReadDb(req.user!.id);
    return res.json({ message: 'All admin notifications marked as read.' });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to update notifications.';
    return res.status(500).json({ error: message });
  }
});

router.get('/security-agencies', async (_req, res) => {
  try {
    const [agencies, guards, allUsers] = await Promise.all([
      listSecurityAgenciesDb(),
      listSecurityGuardsDb(),
      listAllUsersDb(),
    ]);
    const userMap = new Map(allUsers.map((x) => [x.id, x]));
    return res.json(
      agencies.map((a) => {
        const guardCount = guards.filter((g) => g.agencyId === a.id && g.isActive).length;
        const owner = userMap.get(a.ownerId);
        return {
          id: a.id,
          agency_name: a.agencyName,
          owner_name: owner?.fullName || 'Security Partner',
          home_ministry_license_no: a.homeMinistryLicenseNo,
          emergency_contact_phone: a.emergencyContactPhone,
          guard_count: guardCount,
          is_verified: a.isVerified,
          created_at: a.createdAt.toISOString(),
        };
      })
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load security agencies.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/security-agencies/:id/verify', async (req, res) => {
  try {
    const agencyId = Number(req.params.id);
    const approve = req.body?.approve !== false;
    const [agency] = await db
      .select()
      .from(securityAgencies)
      .where(eq(securityAgencies.id, agencyId))
      .limit(1);
    if (!agency) return res.status(404).json({ detail: 'Security agency not found.' });

    await db
      .update(securityAgencies)
      .set({ isVerified: approve })
      .where(eq(securityAgencies.id, agency.id));

    await db
      .update(users)
      .set({
        isVerified: approve,
        kycStatus: approve ? 'VERIFIED' : 'REJECTED',
      })
      .where(eq(users.id, agency.ownerId));

    await createNotificationDb({
      userId: agency.ownerId,
      eventType: approve ? 'SECURITY_AGENCY_VERIFIED' : 'SECURITY_AGENCY_REVOKED',
      title: approve
        ? `MOHA License Verified: ${agency.agencyName}`
        : `License Verification Revoked: ${agency.agencyName}`,
      message: approve
        ? 'Your Home Ministry license is verified. You can now assign guards across all approved facilities.'
        : 'Your security agency verification was suspended by SuperAdmin.',
      relatedType: 'security_agency',
      relatedId: agency.id,
    });

    return res.json({
      message: approve
        ? `${agency.agencyName} license verified.`
        : `${agency.agencyName} license verification revoked.`,
      is_verified: approve,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to verify security agency.';
    return res.status(500).json({ detail: message });
  }
});

export default router;
