import { Router } from 'express';
import { eq } from 'drizzle-orm';
import QRCode from 'qrcode';
import { db } from '../db/index.js';
import {
  bookings,
  dispatchOrders,
  featureRequests,
  gatePasses,
  inventoryUnits,
  savedAddresses,
  scheduleRequests,
  stockItems,
  stockMovements,
  taxInvoices,
  warehouseChangeRequests,
  warehousePhotos,
  warehouses,
} from '../db/schema.js';
import { ensureDatabaseSeeded } from '../db/seed.js';
import {
  createNotificationDb,
  expireStaleSlaHoldsDb,
  findInventoryUnitByCodeDb,
  getBookingByIdDb,
  getPlatformConfigDb,
  getRateGuidanceRangesDb,
  getStockItemByIdDb,
  getWarehouseByIdDb,
  listAllBookingsDb,
  listAllInventoryUnitsDb,
  listAllInvoicesDb,
  listAllStockItemsDb,
  listAllUsersDb,
  listAllWarehousesWithPhotosDb,
  listChangeRequestsDb,
  listDispatchOrdersDb,
  listFeatureRequestsDb,
  listGatePassesDb,
  listInchargeLogsDb,
  listIncidentReportsDb,
  listInsurancePoliciesDb,
  listOwnerPayoutsDb,
  listSavedAddressesDb,
  listScheduleRequestsDb,
  listStockMovementsDb,
  listUserNotificationsDb,
  markAllNotificationsReadDb,
  markNotificationReadDb,
} from '../db/queries.js';
import { optionalAuth, requireUser, type AuthRequest } from '../middleware/auth.js';
import {
  calculateFlexibleStorageCost,
  calculateFreightBenchmark,
  fromSqftToAll,
  generateIrdTaxInvoice,
  haversineKm,
  toSqft,
} from '../services.js';
import { generateSimplePdfBuffer } from '../services/pdfService.js';
import {
  parseGatePassMeta,
  parseInchargeLogNotes,
  serializeGatePassMeta,
} from '../utils/metaFormatters.js';

const router = Router();

const NEPAL_AREA_COORDINATES: Record<string, [number, number]> = {
  balaju: [27.7333, 85.3],
  kalanki: [27.6937, 85.2816],
  koteshwor: [27.6766, 85.3475],
  chobhar: [27.6603, 85.2872],
  satungal: [27.6894, 85.2442],
  teku: [27.701, 85.305],
  bhaktapur: [27.671, 85.4298],
  lalitpur: [27.6683, 85.3206],
  patan: [27.6683, 85.3206],
  birgunj: [27.0137, 84.877],
  bhairahawa: [27.505, 83.45],
  butwal: [27.7006, 83.4484],
  pokhara: [28.2096, 83.9856],
  biratnagar: [26.4525, 87.2718],
  hetauda: [27.4287, 85.0322],
  chitwan: [27.5291, 84.3542],
};

function getClientRate(w: { clientRatePerSqft: number | null; monthlyRatePerSqft: number }): number {
  return w.clientRatePerSqft && w.clientRatePerSqft > 0
    ? w.clientRatePerSqft
    : w.monthlyRatePerSqft;
}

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

router.get('/catalog', optionalAuth, async (req: AuthRequest, res) => {
  try {
    await expireStaleSlaHoldsDb();
    const {
      space_type,
      min_sqft,
      max_sqft,
      max_price,
      features,
      cold_storage_only,
      area,
      lat,
      lng,
      radius_km,
    } = req.query as Record<string, string | undefined>;

    let refLat = lat ? Number(lat) : null;
    let refLng = lng ? Number(lng) : null;
    const cleanArea = (area || '').trim().toLowerCase();
    if ((refLat === null || refLng === null) && cleanArea) {
      for (const [hub, coords] of Object.entries(NEPAL_AREA_COORDINATES)) {
        if (cleanArea.includes(hub) || hub.includes(cleanArea)) {
          refLat = coords[0];
          refLng = coords[1];
          break;
        }
      }
    }

    const reqFeatures = (features || '')
      .split(',')
      .map((f) => f.trim().toLowerCase())
      .filter(Boolean);

    const [allWarehouses, allUsers, allBookings] = await Promise.all([
      listAllWarehousesWithPhotosDb(),
      listAllUsersDb(),
      listAllBookingsDb(),
    ]);
    const userMap = new Map(allUsers.map((u) => [u.id, u]));

    const results: Record<string, unknown>[] = [];
    for (const w of allWarehouses) {
      if (!w.isApproved || !w.isAvailable || w.isOnMaintenanceHold || w.availableSqft <= 0) continue;
      if (space_type && space_type.toUpperCase() !== 'ALL' && w.spaceType !== space_type.toUpperCase()) continue;
      if (min_sqft && w.availableSqft < Number(min_sqft)) continue;
      if (max_sqft && w.availableSqft > Number(max_sqft)) continue;
      if (cold_storage_only === 'true' && !w.hasColdStorage) continue;

      let distanceKm: number | null = null;
      if (refLat !== null && refLng !== null && !Number.isNaN(refLat) && !Number.isNaN(refLng)) {
        distanceKm = haversineKm(refLat, refLng, w.latitude, w.longitude);
        if (radius_km && Number(radius_km) > 0 && distanceKm > Number(radius_km)) continue;
      } else if (cleanArea) {
        const locStr = `${w.title} ${w.municipality} ${w.district} ${w.neighborhoodLandmark}`.toLowerCase();
        if (!locStr.includes(cleanArea)) continue;
      }

      const clientRate = getClientRate(w);
      if (max_price && Number(max_price) > 0 && clientRate > Number(max_price)) continue;

      if (reqFeatures.length > 0) {
        const searchable = [...w.amenities, w.physicalAuditNotes || '', w.title].join(' ').toLowerCase();
        if (!reqFeatures.every((rf) => searchable.includes(rf))) continue;
      }

      const incharge = w.assignedInchargeId ? userMap.get(w.assignedInchargeId) : undefined;
      const activeHold = allBookings.find(
        (b) => b.warehouseId === w.id && b.status === 'PENDING_REVIEW' && b.slaStatus === 'HOLD_ACTIVE'
      );
      const slaHoldByMe = Boolean(activeHold && req.user && activeHold.clientId === req.user.id);

      const sortedPhotos = w.photos
        .slice()
        .sort((a, b) => Number(b.isCover) - Number(a.isCover) || a.sortOrder - b.sortOrder);

      results.push({
        id: w.id,
        title: w.title,
        space_type: w.spaceType,
        total_sqft: w.totalSqft,
        available_sqft: w.availableSqft,
        monthly_rate_per_sqft: clientRate,
        base_rate_per_sqft: clientRate,
        vat_inclusive: true,
        ceiling_height_ft: w.clearCeilingHeightFt,
        district: w.district,
        municipality: w.municipality,
        neighborhood_landmark: w.neighborhoodLandmark,
        latitude: w.latitude,
        longitude: w.longitude,
        distance_km: distanceKm,
        road_access_ft: w.roadAccessFt,
        road_access_width_ft: w.roadAccessFt,
        has_three_phase_power: w.hasThreePhasePower,
        has_forklift_ramp: w.hasForkliftRamp,
        has_cctv: w.hasCctv,
        has_cold_storage: w.hasColdStorage,
        has_security_guard: w.hasSecurityGuard,
        has_raised_dock: w.hasRaisedDock,
        has_fire_safety: w.hasFireSafety,
        features: w.amenities,
        audit_notes: w.physicalAuditNotes,
        assigned_incharge_id: incharge?.id ?? null,
        assigned_incharge_name: incharge?.fullName ?? null,
        assigned_incharge_phone: incharge?.phoneNumber ?? null,
        units: fromSqftToAll(w.totalSqft, w.clearCeilingHeightFt),
        photos: sortedPhotos.map((p) => p.photoUrl),
        cover_photo_url: sortedPhotos[0]?.photoUrl ?? null,
        video_urls: w.videoUrls,
        sla_hold_active: Boolean(activeHold),
        sla_hold_by_me: slaHoldByMe,
        sla_hold_expires_at: activeHold?.slaExpiresAt ?? null,
        sla_hold_status_label: slaHoldByMe
          ? 'Booked by You (SLA Hold)'
          : activeHold
          ? 'Booking in Progress'
          : 'Available',
        privacy_shield_note:
          'Direct owner contact is protected. KTM-WDC acts as your verified corporate counterparty.',
      });
    }

    if (refLat !== null && refLng !== null) {
      results.sort((a, b) => Number(a.distance_km ?? 999999) - Number(b.distance_km ?? 999999));
    }

    return res.json(results);
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load catalog.';
    return res.status(500).json({ error: message });
  }
});

router.get('/estimate-storage', (req, res) => {
  const sqft = Number(req.query.sqft || 2000);
  const rate = Number(req.query.monthly_rate_per_sqft || 45);
  const dtype = String(req.query.booking_duration_type || 'MONTHLY');
  const dval = Number(req.query.duration_value || 3);
  return res.json(calculateFlexibleStorageCost(sqft, rate, dtype, dval));
});

router.get('/rate-guidance', async (req, res) => {
  try {
    const spaceTypeRaw = String(req.query.space_type || 'COVERED_GODOWN').toUpperCase();
    const district = String(req.query.district || 'Kathmandu');
    const totalSqft = Number(req.query.total_sqft || 5000);
    const ranges = await getRateGuidanceRangesDb();

    let key = 'COVERED_GODOWN';
    if (spaceTypeRaw.includes('SHUTTER') || spaceTypeRaw.includes('COMMERCIAL')) {
      key = 'COMMERCIAL_SHUTTER';
    } else if (spaceTypeRaw.includes('WALLED') || spaceTypeRaw.includes('OPEN')) {
      key = 'OPEN_YARD';
    } else if (spaceTypeRaw.includes('BASEMENT')) {
      key = 'RESIDENTIAL_BASEMENT';
    } else if (spaceTypeRaw.includes('COLD')) {
      key = 'COLD_STORAGE';
    } else if (ranges[spaceTypeRaw]) {
      key = spaceTypeRaw;
    }

    const r = ranges[key] || ranges.COVERED_GODOWN;
    let minRate = r.min;
    let maxRate = r.max;
    if (totalSqft >= 15000) {
      minRate = Math.round(minRate * 0.95 * 10) / 10;
      maxRate = Math.round(maxRate * 0.95 * 10) / 10;
    }
    return res.json({
      space_type: spaceTypeRaw,
      district,
      min_rate: minRate,
      max_rate: maxRate,
      suggested_rate: Math.round(((minRate + maxRate) / 2) * 10) / 10,
      source: 'MARKET_DATA',
      hint: 'Enter a reasonable rate for quicker approval by KTM-WDC.',
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load rate guidance.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/list-space', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    if (u.role !== 'property_owner' && u.role !== 'superadmin') {
      return res.status(403).json({ detail: 'Only Property Owners can list physical spaces.' });
    }
    const p = req.body || {};
    const rawVal = Number(p.input_value ?? p.total_sqft ?? 1000);
    const normalizedSqft = toSqft(rawVal, p.input_unit || 'sqft', p.ceiling_height_ft || 12);
    const rate = Number(p.monthly_rate_per_sqft ?? p.base_rate_per_sqft ?? 45);

    const inserted = await db
      .insert(warehouses)
      .values({
        ownerId: u.id,
        title: String(p.title || 'Commercial Storage Facility'),
        spaceType: String(p.space_type || 'COVERED_GODOWN').toUpperCase(),
        totalSqft: normalizedSqft,
        availableSqft: normalizedSqft,
        clearCeilingHeightFt: Number(p.ceiling_height_ft ?? 12),
        originalInputUnit: String(p.input_unit || 'SQFT').toUpperCase(),
        originalInputValue: rawVal,
        monthlyRatePerSqft: rate,
        clientRatePerSqft: rate,
        minLeaseMonths: Number(p.min_lease_months || 1),
        province: p.province || 'Bagmati',
        district: p.district || 'Kathmandu',
        municipality: p.municipality || 'Kathmandu',
        wardNo: Number(p.ward_no || 1),
        neighborhoodLandmark: p.neighborhood_landmark || 'Kathmandu Valley Hub',
        latitude: Number(p.latitude || 27.7172),
        longitude: Number(p.longitude || 85.324),
        roadAccessFt: Number(p.road_access_width_ft ?? p.road_access_ft ?? 20),
        hasThreePhasePower: Boolean(p.has_three_phase_power),
        hasForkliftRamp: Boolean(p.has_forklift_ramp ?? p.has_forklift_access),
        hasCctv: Boolean(p.has_cctv),
        hasColdStorage: Boolean(p.has_cold_storage),
        hasSecurityGuard: Boolean(p.has_security_guard),
        hasRaisedDock: Boolean(p.has_raised_dock),
        hasFireSafety: Boolean(p.has_fire_safety),
        tempMinC: p.temp_min_c ?? null,
        tempMaxC: p.temp_max_c ?? null,
        amenities: Array.isArray(p.amenities) ? p.amenities : [],
        physicalAuditStatus: 'PENDING_INSPECTION',
        isApproved: false,
        isAvailable: false,
        isOnMaintenanceHold: false,
        propertyDocUrl: p.property_doc_url || null,
        videoUrls: Array.isArray(p.video_urls) ? p.video_urls : [],
      })
      .returning();

    const wh = inserted[0];
    if (Array.isArray(p.photo_urls) && p.photo_urls.length > 0) {
      const coverUrl = p.cover_photo_url ? String(p.cover_photo_url) : null;
      const orderedUrls = coverUrl
        ? [coverUrl, ...p.photo_urls.filter((u2: string) => u2 !== coverUrl)]
        : p.photo_urls;
      await db.insert(warehousePhotos).values(
        orderedUrls.map((url: string, idx: number) => ({
          warehouseId: wh.id,
          photoUrl: url,
          caption: idx === 0 ? 'Cover Photo' : `Facility View #${idx + 1}`,
          isCover: idx === 0,
          sortOrder: idx,
        }))
      );
    }

    const allUsers = await listAllUsersDb();
    for (const adm of allUsers.filter((x) => x.role === 'superadmin')) {
      await createNotificationDb({
        userId: adm.id,
        eventType: 'ADMIN_STORAGE_SUBMITTED',
        title: `New Property Audit Request: ${wh.title}`,
        message: `${u.fullName} submitted ${normalizedSqft} sq ft (${wh.district}) for physical audit.`,
        relatedType: 'warehouse',
        relatedId: wh.id,
      });
    }

    return res.json({
      message:
        'Property submitted for verification! Our team will audit the specs and dispatch your Master Commercial Agreement.',
      warehouse_id: wh.id,
      total_sqft: wh.totalSqft,
      status: 'PENDING_ADMIN_REVIEW',
      holding_liability: 'NPR 0.00 (Zero Holding Liability until rented)',
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to list space.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/my-listings', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const [allWarehouses, allUsers, allChangeReqs] = await Promise.all([
      listAllWarehousesWithPhotosDb(),
      listAllUsersDb(),
      listChangeRequestsDb(),
    ]);
    const userMap = new Map(allUsers.map((x) => [x.id, x]));
    const crByWh = new Map<number, typeof allChangeReqs>();
    for (const cr of allChangeReqs) {
      const arr = crByWh.get(cr.warehouseId) || [];
      arr.push(cr);
      crByWh.set(cr.warehouseId, arr);
    }

    const list = [];
    for (const w of allWarehouses) {
      if (w.ownerId !== u.id && u.role !== 'superadmin') continue;
      const occupied = Math.max(0, w.totalSqft - w.availableSqft);
      const inc = w.assignedInchargeId ? userMap.get(w.assignedInchargeId) : undefined;
      const sortedPhotos = w.photos
        .slice()
        .sort((a, b) => Number(b.isCover) - Number(a.isCover) || a.sortOrder - b.sortOrder);
      const crs = (crByWh.get(w.id) || []).map((cr) => ({
        id: cr.id,
        request_type: cr.requestType,
        requested_rate_per_sqft:
          (cr.proposedPayload as { requested_rate_per_sqft?: number })?.requested_rate_per_sqft ?? null,
        reason_note: cr.reason,
        status: cr.status,
        admin_notes: cr.adminNotes,
        created_at: cr.createdAt.toISOString(),
      }));

      list.push({
        id: w.id,
        title: w.title,
        space_type: w.spaceType,
        total_sqft: w.totalSqft,
        available_sqft: w.availableSqft,
        occupied_sqft: occupied,
        occupancy_percent: w.totalSqft > 0 ? Math.round((occupied / w.totalSqft) * 1000) / 10 : 0,
        potential_monthly_yield_npr:
          Math.round(w.totalSqft * w.monthlyRatePerSqft * 0.9 * 100) / 100,
        realized_monthly_yield_npr:
          Math.round(occupied * w.monthlyRatePerSqft * 0.9 * 100) / 100,
        monthly_rate_per_sqft: w.monthlyRatePerSqft,
        base_rate_per_sqft: w.monthlyRatePerSqft,
        clear_ceiling_height_ft: w.clearCeilingHeightFt,
        road_access_width_ft: w.roadAccessFt,
        municipality: w.municipality,
        district: w.district,
        is_approved: w.isApproved,
        is_available: w.isAvailable,
        is_on_maintenance_hold: w.isOnMaintenanceHold,
        hold_reason_note: w.holdReasonNote,
        neighborhood_landmark: w.neighborhoodLandmark,
        latitude: w.latitude,
        longitude: w.longitude,
        assigned_incharge_id: inc?.id ?? null,
        assigned_incharge_name: inc?.fullName ?? null,
        assigned_incharge_phone: inc?.phoneNumber ?? null,
        units: fromSqftToAll(w.totalSqft, w.clearCeilingHeightFt),
        photos: sortedPhotos.map((p) => ({
          id: p.id,
          url: p.photoUrl,
          caption: p.caption,
          is_cover: p.isCover,
          sort_order: p.sortOrder,
        })),
        cover_photo_url: sortedPhotos[0]?.photoUrl ?? null,
        video_urls: w.videoUrls,
        property_doc_url: w.propertyDocUrl,
        change_requests: crs,
        contract_executed: Boolean(w.leaseContractUrl || w.isApproved),
      });
    }
    return res.json(list);
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to fetch listings.';
    return res.status(500).json({ error: message });
  }
});

router.post('/book', requireUser, async (req: AuthRequest, res) => {
  try {
    await expireStaleSlaHoldsDb(true);
    const u = req.user!;
    const p = req.body || {};
    const accepted = Boolean(p.accepted_terms ?? p.terms_accepted);
    if (!accepted) {
      return res.status(400).json({
        detail: 'You must agree to the KTM-WDC Storage Terms & 2-Hour SLA Policy before submitting.',
      });
    }
    const warehouse = await getWarehouseByIdDb(Number(p.warehouse_id));
    if (!warehouse || !warehouse.isApproved || !warehouse.isAvailable || warehouse.isOnMaintenanceHold) {
      return res.status(404).json({ detail: 'Warehouse not found or currently unavailable.' });
    }
    const existingBookings = await listAllBookingsDb();
    const conflictingHold = existingBookings.find(
      (b) =>
        b.warehouseId === warehouse.id &&
        b.status === 'PENDING_REVIEW' &&
        b.slaStatus === 'HOLD_ACTIVE' &&
        b.clientId !== u.id &&
        new Date(b.slaExpiresAt).getTime() > Date.now()
    );
    if (conflictingHold) {
      return res.status(409).json({
        detail:
          'This facility currently has an active 2-hour SLA reservation hold by another client. Please try again after the hold expires.',
      });
    }
    const reqSqft = Number(p.requested_sqft || 0);
    if (reqSqft <= 0 || reqSqft > warehouse.availableSqft) {
      return res.status(400).json({
        detail: `Requested space exceeds available capacity of ${warehouse.availableSqft} sq ft.`,
      });
    }

    const clientRate = getClientRate(warehouse);
    const dtype = String(p.booking_duration_type || 'MONTHLY').toUpperCase();
    const dval = Number(p.duration_value ?? p.duration_months ?? 3);
    const calc = calculateFlexibleStorageCost(reqSqft, clientRate, dtype, dval);
    const slaExpires = new Date(Date.now() + 2 * 3600_000).toISOString();

    const insertedBooking = await db
      .insert(bookings)
      .values({
        clientId: u.id,
        warehouseId: warehouse.id,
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
        clientIntendedUse: p.client_intended_use || 'Commercial Freight',
        securityDepositNpr: calc.security_deposit_npr,
        depositStatus: calc.security_deposit_npr > 0 ? 'DUE' : 'NONE',
        vatInclusiveRate: clientRate,
        termsAccepted: true,
        slaExpiresAt: slaExpires,
        slaStatus: 'HOLD_ACTIVE',
        adminConfirmed: false,
        advancePaymentStatus: 'PAYMENT_DUE',
      })
      .returning();

    const booking = insertedBooking[0];
    const invNumber = `KWDC-2083-${String(booking.id).padStart(4, '0')}`;
    const panVal = p.buyer_pan || p.client_pan_vat || u.kycPanVat;
    const invData = await generateIrdTaxInvoice({
      invoiceNumber: invNumber,
      buyerName: u.fullName,
      buyerPan: panVal,
      serviceType: `STORAGE_${calc.booking_duration_type}`,
      baseTariff: calc.total_bill,
      vatInclusive: true,
    });

    await db.insert(taxInvoices).values({
      invoiceNumber: invNumber,
      storageBookingId: booking.id,
      freightOrderId: null,
      buyerName: u.fullName,
      buyerPanVat: panVal ?? null,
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

    const contractNumber = `KWDC-LEASE-${String(booking.id).padStart(4, '0')}`;
    await createNotificationDb({
      userId: warehouse.ownerId,
      eventType: 'NEW_BOOKING_HOLD',
      title: `New 2-Hr SLA Hold at ${warehouse.title}`,
      message: `Client requested ${reqSqft} sq ft (Booking #${booking.id}). Pending SuperAdmin payment verification.`,
      relatedType: 'booking',
      relatedId: booking.id,
    });
    const allUsersList = await listAllUsersDb();
    for (const adm of allUsersList.filter((x) => x.role === 'superadmin')) {
      await createNotificationDb({
        userId: adm.id,
        eventType: 'CLIENT_SLA_BOOKING',
        title: `New Storage Booking #${booking.id}`,
        message: `${u.fullName} placed a 2-Hr SLA hold on ${warehouse.title} (${reqSqft} sq ft).`,
        relatedType: 'booking',
        relatedId: booking.id,
      });
    }
    return res.json({
      message: `Storage booking (${calc.billing_label}) placed on 2-Hour SLA hold! Total initial payable: Rs. ${calc.initial_payable_npr.toLocaleString()}.`,
      booking_id: booking.id,
      requested_sqft: reqSqft,
      allocated_billed_sqft: reqSqft,
      booking_duration_type: calc.booking_duration_type,
      duration_value: calc.duration_value,
      duration_days: calc.duration_days,
      billing_label: calc.billing_label,
      monthly_base_rent_npr: calc.base_rent,
      kwdc_margin_npr: 0,
      vat_13_percent_npr: calc.vat_13_percent,
      gross_monthly_total_npr: calc.total_bill,
      security_deposit_npr: calc.security_deposit_npr,
      initial_payable_npr: calc.initial_payable_npr,
      sla_expires_at: slaExpires,
      sla_status: 'HOLD_ACTIVE',
      invoice_number: invNumber,
      qr_data_uri: invData.qr_data_uri,
      contract_number: contractNumber,
      contract_text: `KTM-WDC COMMERCIAL STORAGE AGREEMENT (${contractNumber})\nClient: ${u.fullName}\nFacility: ${warehouse.title}\nAllocated Area: ${reqSqft} sq ft\nMonthly VAT-Inclusive Bill: NPR ${calc.total_bill}`,
      status: 'PENDING_REVIEW',
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Booking submission failed.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/my-bookings', requireUser, async (req: AuthRequest, res) => {
  try {
    await expireStaleSlaHoldsDb();
    const u = req.user!;
    const [allBookings, allWarehouses, allUsers, allInvoices] = await Promise.all([
      listAllBookingsDb(),
      listAllWarehousesWithPhotosDb(),
      listAllUsersDb(),
      listAllInvoicesDb(),
    ]);
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const userMap = new Map(allUsers.map((x) => [x.id, x]));
    const invByBooking = new Map(
      allInvoices.filter((i) => i.storageBookingId !== null).map((i) => [i.storageBookingId!, i.invoiceNumber])
    );

    const results = [];
    for (const b of allBookings) {
      if (b.clientId !== u.id && u.role !== 'superadmin') continue;
      const w = whMap.get(b.warehouseId);
      const inc = w?.assignedInchargeId ? userMap.get(w.assignedInchargeId) : undefined;
      const slaRemaining =
        b.slaStatus === 'HOLD_ACTIVE' && b.status === 'PENDING_REVIEW'
          ? Math.max(0, Math.floor((new Date(b.slaExpiresAt).getTime() - Date.now()) / 1000))
          : null;

      results.push({
        id: b.id,
        warehouse_id: b.warehouseId,
        warehouse_title: w?.title ?? 'KTM Commercial Storage',
        neighborhood_landmark: w?.neighborhoodLandmark ?? 'Kathmandu',
        municipality: w?.municipality ?? 'Kathmandu',
        district: w?.district ?? 'Kathmandu',
        space_type: w?.spaceType ?? 'COVERED_GODOWN',
        warehouse_total_sqft: w?.totalSqft ?? 0,
        warehouse_available_sqft: w?.availableSqft ?? 0,
        ceiling_height_ft: w?.clearCeilingHeightFt ?? 14,
        road_access_ft: w?.roadAccessFt ?? 20,
        has_cctv: w?.hasCctv ?? false,
        has_cold_storage: w?.hasColdStorage ?? false,
        has_forklift_ramp: w?.hasForkliftRamp ?? false,
        has_three_phase_power: w?.hasThreePhasePower ?? false,
        features: w?.amenities ?? [],
        assigned_incharge_name: inc?.fullName ?? null,
        assigned_incharge_phone: inc?.phoneNumber ?? null,
        requested_sqft: b.requestedSqft,
        allocated_billed_sqft: b.allocatedBilledSqft,
        monthly_base_rent: b.monthlyBaseRent,
        vat_13_percent: b.vat13Percent,
        total_monthly_bill: b.totalMonthlyBill,
        security_deposit_npr: b.securityDepositNpr,
        deposit_status: b.depositStatus,
        initial_payable_npr: Math.round((b.totalMonthlyBill + b.securityDepositNpr) * 100) / 100,
        booking_duration_type: b.bookingDurationType,
        duration_value: b.durationValue,
        duration_days: b.durationDays,
        client_intended_use: b.clientIntendedUse,
        status: b.status,
        sla_status: b.slaStatus,
        sla_expires_at: b.slaExpiresAt,
        sla_seconds_remaining: slaRemaining,
        admin_confirmed: b.adminConfirmed,
        advance_payment_status: b.advancePaymentStatus,
        payment_reference: b.paymentReference,
        is_gate_frozen: b.isGateFrozen,
        is_forfeited: b.isForfeited,
        invoice_number: invByBooking.get(b.id) ?? null,
        lease_start_date: b.leaseStartDate,
        lease_end_date: b.leaseEndDate,
        notifications: [],
      });
    }
    return res.json(results.reverse());
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load bookings.';
    return res.status(500).json({ error: message });
  }
});

router.post('/bookings/:bookingId/pay-advance', requireUser, async (req: AuthRequest, res) => {
  try {
    const b = await getBookingByIdDb(Number(req.params.bookingId));
    if (!b || (b.clientId !== req.user!.id && req.user!.role !== 'superadmin')) {
      return res.status(404).json({ detail: 'Booking not found.' });
    }
    const ref = String(req.query.payment_ref || req.body?.payment_reference || `CIPS-${Date.now()}`);
    await db
      .update(bookings)
      .set({ advancePaymentStatus: 'SUBMITTED', paymentReference: ref })
      .where(eq(bookings.id, b.id));

    const allUsers = await listAllUsersDb();
    for (const adm of allUsers.filter((x) => x.role === 'superadmin')) {
      await createNotificationDb({
        userId: adm.id,
        eventType: 'ADMIN_PAYMENT_SUBMITTED',
        title: `Advance Payment Submitted (Booking #${b.id})`,
        message: `${req.user!.fullName} submitted ConnectIPS reference ${ref}.`,
        relatedType: 'booking',
        relatedId: b.id,
      });
    }

    return res.json({
      message: 'Payment proof submitted! Awaiting SuperAdmin verification to activate your lease.',
      advance_payment_status: 'SUBMITTED',
      payment_reference: ref,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to submit payment proof.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/bookings/:id/modify', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    const bId = Number(req.params.id);
    const b = await getBookingByIdDb(bId);
    if (!b || (b.clientId !== u.id && u.role !== 'superadmin')) {
      return res.status(404).json({ detail: 'Booking not found.' });
    }
    const w = await getWarehouseByIdDb(b.warehouseId);
    if (!w) return res.status(404).json({ detail: 'Warehouse not found.' });

    const p = req.body || {};
    const action = String(p.action || '').toUpperCase();
    if (!['EXPAND', 'DOWNSIZE', 'RENEW'].includes(action)) {
      return res.status(400).json({ detail: 'Invalid modification action.' });
    }

    const rate = getClientRate(w);
    if (action === 'EXPAND') {
      const delta = Number(p.delta_sqft || 0);
      if (delta <= 0) return res.status(400).json({ detail: 'Additional sq ft must be positive.' });
      if (w.availableSqft < delta) {
        return res.status(400).json({
          detail: `Only ${w.availableSqft} sq ft available at ${w.title} for expansion.`,
        });
      }
      const newSqft = b.allocatedBilledSqft + delta;
      const calc = calculateFlexibleStorageCost(newSqft, rate, b.bookingDurationType, b.durationValue);
      await db
        .update(warehouses)
        .set({ availableSqft: Math.max(0, w.availableSqft - delta) })
        .where(eq(warehouses.id, w.id));
      await db
        .update(bookings)
        .set({
          allocatedBilledSqft: newSqft,
          requestedSqft: newSqft,
          monthlyBaseRent: calc.base_rent,
          vat13Percent: calc.vat_13_percent,
          totalMonthlyBill: calc.total_bill,
        })
        .where(eq(bookings.id, b.id));
      return res.json({
        message: `Lease #${b.id} expanded by ${delta} sq ft (new total: ${newSqft} sq ft).`,
        allocated_billed_sqft: newSqft,
      });
    }

    if (action === 'DOWNSIZE') {
      const delta = Number(p.delta_sqft || 0);
      if (delta <= 0) return res.status(400).json({ detail: 'Release sq ft must be positive.' });
      if (b.allocatedBilledSqft - delta < 50) {
        return res.status(400).json({
          detail: 'Cannot downsize below minimum 50 sq ft continuous block.',
        });
      }
      const newSqft = b.allocatedBilledSqft - delta;
      const calc = calculateFlexibleStorageCost(newSqft, rate, b.bookingDurationType, b.durationValue);
      await db
        .update(warehouses)
        .set({ availableSqft: Math.min(w.totalSqft, w.availableSqft + delta) })
        .where(eq(warehouses.id, w.id));
      await db
        .update(bookings)
        .set({
          allocatedBilledSqft: newSqft,
          monthlyBaseRent: calc.base_rent,
          vat13Percent: calc.vat_13_percent,
          totalMonthlyBill: calc.total_bill,
        })
        .where(eq(bookings.id, b.id));
      return res.json({
        message: `Lease #${b.id} downsized by ${delta} sq ft (remaining: ${newSqft} sq ft).`,
        allocated_billed_sqft: newSqft,
      });
    }

    // RENEW
    const dType = String(p.duration_type || b.bookingDurationType || 'MONTHLY').toUpperCase();
    const extraVal = Math.max(1, Number(p.extra_duration_value || 1));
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

    return res.json({
      message: `Lease #${b.id} renewed by ${extraVal} ${dType.toLowerCase()} unit(s).`,
      lease_end_date: newEnd,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to modify lease.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/bookings/:bookingId/contract', requireUser, async (req: AuthRequest, res) => {
  try {
    const b = await getBookingByIdDb(Number(req.params.bookingId));
    if (!b || (b.clientId !== req.user!.id && req.user!.role !== 'superadmin')) {
      return res.status(404).json({ detail: 'Booking not found.' });
    }
    const [w, allUsers] = await Promise.all([getWarehouseByIdDb(b.warehouseId), listAllUsersDb()]);
    const client = allUsers.find((u) => u.id === b.clientId);
    return res.json({
      contract_number: `KWDC-LEASE-${String(b.id).padStart(4, '0')}`,
      contract_text: `KTM-WDC COMMERCIAL STORAGE LEASE AGREEMENT\nLease ID: KWDC-LEASE-${String(b.id).padStart(4, '0')}\nClient: ${client?.fullName || 'Client'}\nFacility: ${w?.title || 'Warehouse'}\nAllocated Area: ${b.allocatedBilledSqft} sq ft\nTotal Monthly Bill (13% IRD VAT Inc.): NPR ${b.totalMonthlyBill}`,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load contract.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/my-invoices', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const [allInvoices, allBookings, allOrders, allWarehouses] = await Promise.all([
      listAllInvoicesDb(),
      listAllBookingsDb(),
      listDispatchOrdersDb(),
      listAllWarehousesWithPhotosDb(),
    ]);
    const bookingMap = new Map(allBookings.map((b) => [b.id, b]));
    const orderMap = new Map(allOrders.map((o) => [o.id, o]));
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));

    const out = [];
    for (const inv of allInvoices) {
      const b = inv.storageBookingId ? bookingMap.get(inv.storageBookingId) : undefined;
      const fo = inv.freightOrderId ? orderMap.get(inv.freightOrderId) : undefined;
      const isOwner =
        u.role === 'superadmin' ||
        (b && b.clientId === u.id) ||
        (fo && fo.clientId === u.id);
      if (!isOwner) continue;

      const w = b ? whMap.get(b.warehouseId) : undefined;
      const serviceTitle = b
        ? `Storage Lease #KW-${b.id} (${w?.title || 'Warehouse'})`
        : fo
        ? `Freight Dispatch #ORD-${fo.id}`
        : 'KTM-WDC Commercial Service';

      out.push({
        id: inv.id,
        invoice_number: inv.invoiceNumber,
        storage_booking_id: inv.storageBookingId,
        freight_order_id: inv.freightOrderId,
        service_title: serviceTitle,
        allocated_sqft: b?.allocatedBilledSqft ?? null,
        security_deposit_npr: b?.securityDepositNpr ?? 0,
        buyer_name: inv.buyerName,
        buyer_pan_vat: inv.buyerPanVat || 'UNREGISTERED',
        seller_name: inv.sellerName,
        seller_pan_vat: inv.sellerPanVat,
        taxable_base_amount: inv.taxableBaseAmount,
        kwdc_admin_margin: inv.kwdcAdminMargin,
        vat_13_percent: inv.vat13Percent,
        gross_total_npr: inv.grossTotalNpr,
        qr_payload: inv.qrPayload,
        qr_data_uri: inv.qrDataUri,
        payment_status: inv.paymentStatus.toLowerCase(),
        issued_at: inv.issuedAt.toISOString(),
      });
    }
    return res.json(out.reverse());
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load invoices.';
    return res.status(500).json({ error: message });
  }
});

router.get('/my-inventory', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const [allStock, allWarehouses, allBookings, allUnits, allPasses, allMovements, allPolicies] =
      await Promise.all([
        listAllStockItemsDb(),
        listAllWarehousesWithPhotosDb(),
        listAllBookingsDb(),
        listAllInventoryUnitsDb(),
        listGatePassesDb(),
        listStockMovementsDb(),
        listInsurancePoliciesDb(),
      ]);
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const insuredWhIds = Array.from(
      new Set(
        allPolicies
          .filter((p) => (u.role === 'superadmin' || p.clientId === u.id) && p.status !== 'REJECTED')
          .map((p) => p.warehouseId)
      )
    );

    const unitByStock = new Map<number, (typeof allUnits)[number][]>();
    for (const unit of allUnits) {
      const arr = unitByStock.get(unit.stockItemId) || [];
      arr.push(unit);
      unitByStock.set(unit.stockItemId, arr);
    }

    // Build active gate pass locks per stock item
    const lockMap = new Map<number, { token: string; status: string }>();
    for (const gp of allPasses) {
      if (!['PENDING', 'VERIFIED'].includes(gp.status)) continue;
      const meta = parseGatePassMeta(gp.inchargeNotes, gp.stockItemId, gp.quantity);
      for (const lk of meta.linked) {
        if (!lockMap.has(lk.stock_item_id)) {
          lockMap.set(lk.stock_item_id, { token: gp.passToken, status: gp.status });
        }
      }
    }

    const myStock = allStock.filter((s) => u.role === 'superadmin' || s.clientId === u.id);
    const stockMap = new Map(myStock.map((s) => [s.id, s]));

    let totalStoredUnits = 0;
    const items = myStock.map((s) => {
      const w = whMap.get(s.warehouseId);
      const avail = Math.max(0, s.totalQuantity - s.reservedQuantity);
      totalStoredUnits += s.totalQuantity;
      const units = unitByStock.get(s.id) || [];
      const lock = lockMap.get(s.id);
      return {
        id: s.id,
        warehouse_id: s.warehouseId,
        warehouse_title: w?.title ?? 'Warehouse',
        booking_id: s.bookingId,
        sku_code: s.skuCode,
        item_name: s.itemName,
        category: s.category,
        unit_type: s.unitType,
        total_quantity: s.totalQuantity,
        available_quantity: avail,
        reserved_quantity: s.reservedQuantity,
        dispatched_quantity: s.dispatchedQuantity,
        verification_status: s.verificationStatus,
        allocation_scope: s.allocationScope,
        bay_code: s.bayCode,
        rack_code: s.rackCode,
        bay_rack_location: s.bayRackLocation,
        packing_list_doc_url: s.packingListDocUrl,
        is_locked: Boolean(lock),
        has_active_lock: Boolean(lock),
        locked_by_pass_token: lock?.token ?? null,
        locked_by_pass_status: lock?.status ?? null,
        sticker_mode: s.totalQuantity > 200 ? 'MASTER_BATCH' : 'INDIVIDUAL',
        units_count: units.length || s.totalQuantity,
        sample_units: units.slice(0, 3).map((un) => ({
          qr_hash: un.qrCodeHash,
          serial: un.serialOrContainerNo,
          status: un.status,
        })),
        inward_date: s.inwardDate.toISOString(),
      };
    });

    const activeBookingsRaw = allBookings.filter(
      (b) =>
        (u.role === 'superadmin' || b.clientId === u.id) &&
        ['ACTIVE_LEASED', 'APPROVED_CONTRACT_DISPATCHED'].includes(b.status)
    );
    const totalLeasedSqft = activeBookingsRaw.reduce((sum, b) => sum + b.allocatedBilledSqft, 0);
    const estimatedOccupiedSqft = Math.min(totalLeasedSqft, Math.round(totalStoredUnits * 8));
    const utilizationPct =
      totalLeasedSqft > 0
        ? Math.min(100, Math.round((estimatedOccupiedSqft / totalLeasedSqft) * 1000) / 10)
        : 0;

    const activeBookings = activeBookingsRaw.map((b) => {
      const w = whMap.get(b.warehouseId);
      let daysRem: number | null = null;
      let isExp = false;
      if (b.leaseEndDate) {
        const diff = new Date(b.leaseEndDate).getTime() - Date.now();
        daysRem = Math.ceil(diff / 86400_000);
        isExp = diff < 0;
      }
      return {
        booking_id: b.id,
        warehouse_id: b.warehouseId,
        warehouse_title: w?.title || 'Warehouse',
        lease_end_date: b.leaseEndDate,
        days_remaining: daysRem,
        is_gate_frozen: b.isGateFrozen,
        is_expired: isExp,
      };
    });

    const runningBalanceMap = new Map<number, number>();
    for (const s of myStock) {
      runningBalanceMap.set(s.id, s.totalQuantity);
    }
    const movements = allMovements
      .filter((m) => u.role === 'superadmin' || m.clientId === u.id)
      .slice(0, 40)
      .map((m) => {
        const stk = stockMap.get(m.stockItemId);
        const isOut = m.movementType.toUpperCase() === 'OUTWARD';
        const delta = isOut ? -Math.abs(m.quantity) : Math.abs(m.quantity);
        return {
          id: m.id,
          created_at: m.createdAt.toISOString(),
          sku_code: stk?.skuCode || `SKU-${m.stockItemId}`,
          movement_type: m.movementType,
          quantity_delta: delta,
          balance_after: stk?.totalQuantity ?? 0,
          remarks: m.remarks || '',
        };
      });

    return res.json({
      items,
      summary: {
        total_leased_sqft: totalLeasedSqft,
        estimated_occupied_sqft: estimatedOccupiedSqft,
        total_skus: items.length,
        total_stored_units: totalStoredUnits,
        utilization_percent: utilizationPct,
      },
      active_bookings: activeBookings,
      movements,
      insured_warehouse_ids: insuredWhIds,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load inventory.';
    return res.status(500).json({ error: message });
  }
});

router.post('/my-inventory', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    const p = req.body || {};
    const targetWarehouseId = Number(p.warehouse_id || 0);
    if (!targetWarehouseId) {
      return res.status(400).json({ detail: 'Please select a booked warehouse facility.' });
    }
    const targetWh = await getWarehouseByIdDb(targetWarehouseId);
    if (!targetWh) {
      return res.status(404).json({ detail: 'Selected warehouse was not found.' });
    }
    const allBookings = await listAllBookingsDb();
    let matchedBookingId = p.booking_id ? Number(p.booking_id) : null;
    if (u.role !== 'superadmin') {
      const booking = allBookings.find(
        (b) =>
          b.clientId === u.id &&
          b.warehouseId === targetWarehouseId &&
          !['CANCELLED', 'EXPIRED'].includes(b.status)
      );
      if (!booking) {
        return res.status(403).json({
          detail: 'You need an active or pending storage booking at this warehouse before logging inventory.',
        });
      }
      if (!matchedBookingId) matchedBookingId = booking.id;
    }

    const qty = Math.max(1, Number(p.quantity || 1));
    const tempSku = p.sku_code || `SKU-KTM-${Date.now()}`;
    const inserted = await db
      .insert(stockItems)
      .values({
        clientId: u.id,
        warehouseId: targetWarehouseId,
        bookingId: matchedBookingId,
        skuCode: tempSku,
        itemName: String(p.item_name || 'Commercial Stock'),
        category: String(p.category || 'General Merchandise'),
        unitType: String(p.unit_type || 'CARTOON').toUpperCase(),
        totalQuantity: qty,
        reservedQuantity: 0,
        dispatchedQuantity: 0,
        verificationStatus: 'PENDING_DOCK_VERIFICATION',
        allocationScope: String(p.allocation_scope || 'BAY_RACK'),
        bayCode: p.bay_code || null,
        rackCode: p.rack_code || null,
        bayRackLocation: p.bay_rack_location || 'Zone A / Bay-1',
        packingListDocUrl: p.packing_list_doc_url || null,
      })
      .returning();

    const item = inserted[0];
    const sku = p.sku_code ? String(p.sku_code) : `SKU-KTM-${String(item.id).padStart(4, '0')}`;
    if (!p.sku_code) {
      await db.update(stockItems).set({ skuCode: sku }).where(eq(stockItems.id, item.id));
    }

    const weightKg = Number(p.gross_weight_kg || 25);
    const unitsToCreate = qty > 200 ? 1 : Math.min(qty, 24);
    const unitValues = [];
    let firstQrHash = '';
    for (let i = 1; i <= unitsToCreate; i++) {
      const serial =
        qty > 200
          ? `MASTER-KTM-2083-${String(item.id).padStart(4, '0')}`
          : `BOX-KTM-2083-${String(item.id).padStart(4, '0')}-U${String(i).padStart(3, '0')}`;
      const qrHash = `KWDC:${item.unitType}:${serial}:${sku}:WT-${weightKg}KG`;
      if (i === 1) firstQrHash = qrHash;
      unitValues.push({
        stockItemId: item.id,
        unitType: item.unitType,
        serialOrContainerNo: serial,
        qrCodeHash: qrHash,
        grossWeightKg: weightKg,
        status: 'PENDING_DOCK_VERIFICATION',
        bayRackLocation: item.bayRackLocation,
      });
    }
    await db.insert(inventoryUnits).values(unitValues);

    await db.insert(stockMovements).values({
      stockItemId: item.id,
      warehouseId: targetWarehouseId,
      clientId: u.id,
      movementType: 'INWARD',
      quantity: qty,
      referenceToken: sku,
      remarks: `Logged ${qty}x ${item.unitType} of ${item.itemName}`,
    });

    if (targetWh.assignedInchargeId) {
      await createNotificationDb({
        userId: targetWh.assignedInchargeId,
        eventType: 'INWARD_STOCK_LOGGED',
        title: `Inward Stock Batch Queued (${sku})`,
        message: `${u.fullName} logged ${qty} ${item.unitType} at ${targetWh.title} for dock verification.`,
        relatedType: 'stock',
        relatedId: item.id,
      });
    }

    return res.json({
      message: 'Inventory batch logged.',
      id: item.id,
      stock_item_id: item.id,
      sku_code: sku,
      qr_hash: firstQrHash,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to log inventory batch.';
    return res.status(500).json({ detail: message });
  }
});

router.put('/my-inventory/:id', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    const itemId = Number(req.params.id);
    const existing = await getStockItemByIdDb(itemId);
    if (!existing || (existing.clientId !== u.id && u.role !== 'superadmin')) {
      return res.status(404).json({ detail: 'Stock item not found.' });
    }
    const allPasses = await listGatePassesDb();
    const lockingPass = allPasses.find((gp) => {
      if (!['PENDING', 'VERIFIED'].includes(gp.status)) return false;
      const meta = parseGatePassMeta(gp.inchargeNotes, gp.stockItemId, gp.quantity);
      return meta.linked.some((lk) => lk.stock_item_id === itemId);
    });
    if (lockingPass) {
      return res.status(409).json({
        detail: `Stock entry is locked by active Gate Pass ${lockingPass.passToken} (${lockingPass.status}). Cancel the pending pass first.`,
      });
    }

    const p = req.body || {};
    const newQty = p.quantity !== undefined ? Math.max(1, Number(p.quantity)) : existing.totalQuantity;
    const delta = newQty - existing.totalQuantity;

    await db
      .update(stockItems)
      .set({
        skuCode: p.sku_code ? String(p.sku_code) : existing.skuCode,
        itemName: p.item_name ? String(p.item_name) : existing.itemName,
        unitType: p.unit_type ? String(p.unit_type).toUpperCase() : existing.unitType,
        totalQuantity: newQty,
        allocationScope: p.allocation_scope ? String(p.allocation_scope) : existing.allocationScope,
        bayCode: p.bay_code !== undefined ? p.bay_code : existing.bayCode,
        rackCode: p.rack_code !== undefined ? p.rack_code : existing.rackCode,
        bayRackLocation: p.bay_rack_location ? String(p.bay_rack_location) : existing.bayRackLocation,
        packingListDocUrl:
          p.packing_list_doc_url !== undefined ? p.packing_list_doc_url : existing.packingListDocUrl,
      })
      .where(eq(stockItems.id, itemId));

    if (delta !== 0) {
      await db.insert(stockMovements).values({
        stockItemId: itemId,
        warehouseId: existing.warehouseId,
        clientId: existing.clientId,
        movementType: delta > 0 ? 'INWARD_ADJUST' : 'OUTWARD_ADJUST',
        quantity: Math.abs(delta),
        referenceToken: existing.skuCode,
        remarks: `Quantity updated from ${existing.totalQuantity} to ${newQty}`,
      });
    }

    return res.json({ message: `Stock batch ${existing.skuCode} updated.`, id: itemId });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to update stock item.';
    return res.status(500).json({ detail: message });
  }
});

router.delete('/my-inventory/:id', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    const itemId = Number(req.params.id);
    const existing = await getStockItemByIdDb(itemId);
    if (!existing || (existing.clientId !== u.id && u.role !== 'superadmin')) {
      return res.status(404).json({ detail: 'Stock item not found.' });
    }
    const allPasses = await listGatePassesDb();
    const lockingPass = allPasses.find((gp) => {
      if (!['PENDING', 'VERIFIED'].includes(gp.status)) return false;
      const meta = parseGatePassMeta(gp.inchargeNotes, gp.stockItemId, gp.quantity);
      return meta.linked.some((lk) => lk.stock_item_id === itemId);
    });
    if (lockingPass) {
      return res.status(409).json({
        detail: `Cannot delete: locked by Gate Pass ${lockingPass.passToken}. Cancel the pending gate pass first.`,
      });
    }
    await db.delete(stockItems).where(eq(stockItems.id, itemId));
    return res.json({ message: `Stock batch ${existing.skuCode} deleted.` });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to delete stock item.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/my-inventory/:id/qr-labels', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const itemId = Number(req.params.id);
    const stock = await getStockItemByIdDb(itemId);
    if (!stock) {
      return res.status(404).json({ detail: 'Stock batch not found.' });
    }
    const wh = await getWarehouseByIdDb(stock.warehouseId);
    const isAllowed =
      u.role === 'superadmin' ||
      stock.clientId === u.id ||
      (u.role === 'warehouse_incharge' && wh?.assignedInchargeId === u.id);
    if (!isAllowed) {
      return res.status(403).json({ detail: 'Not authorized to access QR labels for this batch.' });
    }

    const [allUsers, allUnits, allPolicies] = await Promise.all([
      listAllUsersDb(),
      listAllInventoryUnitsDb(),
      listInsurancePoliciesDb(),
    ]);
    const client = allUsers.find((x) => x.id === stock.clientId);
    const existingUnits = allUnits.filter((un) => un.stockItemId === stock.id);
    const matchedPol = allPolicies.find(
      (p) =>
        p.clientId === stock.clientId &&
        p.warehouseId === stock.warehouseId &&
        p.status !== 'REJECTED'
    );

    const stickerMode = stock.totalQuantity > 200 ? 'MASTER_BATCH' : 'INDIVIDUAL';
    const totalStickers = stickerMode === 'MASTER_BATCH' ? 1 : Math.max(1, existingUnits.length || stock.totalQuantity);
    const perPage = Math.min(48, Math.max(1, Number(req.query.per_page || 24)));
    const totalPages = Math.max(1, Math.ceil(totalStickers / perPage));
    const page = Math.min(totalPages, Math.max(1, Number(req.query.page || 1)));
    const startIdx = (page - 1) * perPage;
    const endIdx = Math.min(totalStickers, startIdx + perPage);

    const stickers = [];
    for (let idx = startIdx; idx < endIdx; idx++) {
      const unit = existingUnits[idx];
      const serial =
        unit?.serialOrContainerNo ||
        (stickerMode === 'MASTER_BATCH'
          ? `MASTER-KTM-2083-${String(stock.id).padStart(4, '0')}`
          : `BOX-KTM-2083-${String(stock.id).padStart(4, '0')}-U${String(idx + 1).padStart(3, '0')}`);
      const qrHash =
        unit?.qrCodeHash || `KWDC:${stock.unitType}:${serial}:${stock.skuCode}:WT-25KG`;
      const qrDataUri = await QRCode.toDataURL(qrHash, { margin: 1, width: 160 });
      stickers.push({
        label_badge:
          stickerMode === 'MASTER_BATCH'
            ? `MASTER x${stock.totalQuantity}`
            : `${stock.unitType} #${idx + 1}/${totalStickers}`,
        qr_data_uri: qrDataUri,
        qr_hash: qrHash,
        item_name: stock.itemName,
        sku_code: stock.skuCode,
        warehouse_title: wh?.title || 'KTM-WDC Warehouse',
        bay_location: unit?.bayRackLocation || stock.bayRackLocation,
        weight_kg: unit?.grossWeightKg ?? 25,
        status: unit?.status || stock.verificationStatus,
      });
    }

    return res.json({
      batch: {
        sku_code: stock.skuCode,
        item_name: stock.itemName,
        warehouse_title: wh?.title || 'KTM-WDC Warehouse',
        bay_rack_location: stock.bayRackLocation,
        client_name: client?.fullName || 'Commercial Client',
        total_quantity: stock.totalQuantity,
        unit_type: stock.unitType,
        insurance_status: matchedPol ? matchedPol.status : 'UNINSURED',
        sticker_mode: stickerMode,
      },
      stickers,
      pagination: {
        page,
        per_page: perPage,
        total_stickers: totalStickers,
        total_pages: totalPages,
      },
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to generate QR labels.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/my-inventory/dispatch', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    const p = req.body || {};
    const dispatchAll = Boolean(p.dispatch_all);
    const mode = String(p.dispatch_mode || 'SELF_PICKUP').toUpperCase();
    const vehiclePlate = String(p.vehicle_plate || 'SELF-PICKUP').trim().toUpperCase();
    const driverName = String(p.driver_name || 'Authorized Carrier').trim();

    const allStock = await listAllStockItemsDb();
    let targets: { item: (typeof allStock)[number]; qty: number }[] = [];

    if (dispatchAll) {
      const bookingId = Number(p.booking_id || 0);
      const b = await getBookingByIdDb(bookingId);
      if (!b || (b.clientId !== u.id && u.role !== 'superadmin')) {
        return res.status(404).json({ detail: 'Booking not found.' });
      }
      if (b.isGateFrozen) {
        return res.status(403).json({ detail: 'Gate frozen on this lease.' });
      }
      const eligible = allStock.filter(
        (s) =>
          s.clientId === b.clientId &&
          s.warehouseId === b.warehouseId &&
          s.totalQuantity - s.reservedQuantity > 0
      );
      targets = eligible.map((item) => ({
        item,
        qty: item.totalQuantity - item.reservedQuantity,
      }));
      if (targets.length === 0) {
        return res.status(400).json({ detail: 'No remaining available stock units on this lease.' });
      }
    } else {
      const stockId = Number(p.stock_item_id || 0);
      const item = await getStockItemByIdDb(stockId);
      if (!item || (item.clientId !== u.id && u.role !== 'superadmin')) {
        return res.status(404).json({ detail: 'Stock item not found.' });
      }
      const avail = Math.max(0, item.totalQuantity - item.reservedQuantity);
      const qty = Math.min(avail, Math.max(1, Number(p.quantity || avail)));
      if (avail <= 0 || qty <= 0) {
        return res.status(400).json({ detail: 'No available units left to dispatch.' });
      }
      targets = [{ item, qty }];
    }

    const whId = targets[0].item.warehouseId;
    const wh = await getWarehouseByIdDb(whId);
    const totalUnits = targets.reduce((s, t) => s + t.qty, 0);

    for (const t of targets) {
      await db
        .update(stockItems)
        .set({ reservedQuantity: t.item.reservedQuantity + t.qty })
        .where(eq(stockItems.id, t.item.id));
    }

    const passToken = `GP-OUT-${Math.floor(100000 + Math.random() * 900000)}`;
    const linked = targets.map((t) => ({ stock_item_id: t.item.id, quantity: t.qty }));
    await db.insert(gatePasses).values({
      passToken,
      clientId: u.id,
      warehouseId: whId,
      stockItemId: targets[0].item.id,
      passType: 'OUTWARD',
      quantity: totalUnits,
      vehiclePlate,
      driverName,
      driverPhone: u.phoneNumber || '',
      status: 'PENDING',
      inchargeNotes: serializeGatePassMeta({
        remarks: `Outward Dispatch (${mode}): ${targets.map((t) => `${t.item.skuCode} x${t.qty}`).join(', ')}`,
        unit_type: targets[0].item.unitType.toLowerCase(),
        batch_group_id: null,
        linked,
      }),
    });

    let createdOrderId: number | null = null;
    if (mode === 'KTM_FREIGHT') {
      const cfg = await getPlatformConfigDb();
      const distKm = Math.max(1, Number(p.estimated_distance_km || 10));
      const cat = String(p.required_vehicle_category || 'MINI_TRUCK');
      const estKg = Math.max(250, totalUnits * 25);
      const bench = calculateFreightBenchmark(cat, distKm, estKg, cfg);
      const [ord] = await db
        .insert(dispatchOrders)
        .values({
          clientId: u.id,
          cargoDescription: `Warehouse Dispatch (${targets.map((t) => `${t.item.itemName} x${t.qty}`).join(', ')})`,
          requiredVehicleCategory: bench.vehicle_category,
          pickupAddress: `${wh?.title || 'Warehouse'}, ${wh?.municipality || 'Kathmandu'}`,
          pickupPhone: u.phoneNumber || '',
          pickupLat: wh?.latitude ?? 27.7172,
          pickupLng: wh?.longitude ?? 85.324,
          destinationAddress: String(p.destination_address || 'Kathmandu Destination Hub'),
          consigneeName: u.fullName,
          consigneePhone: u.phoneNumber || '9800000000',
          totalDistanceKm: distKm,
          cargoWeightKg: estKg,
          baseFreightTariff: bench.benchmark_fare_npr,
          kwdcMarginAmount: bench.platform_revenue_npr,
          vat13Percent: 0,
          totalFareNpr: bench.benchmark_fare_npr,
          benchmarkFareNpr: bench.benchmark_fare_npr,
          clientOfferedFareNpr: bench.benchmark_fare_npr,
          status: 'REQUESTED',
        })
        .returning();
      createdOrderId = ord.id;
    }

    return res.json({
      message:
        mode === 'KTM_FREIGHT'
          ? `Outward Gate Pass ${passToken} & KTM Freight Order #ORD-${createdOrderId} created!`
          : `Outward Gate Pass ${passToken} issued (${totalUnits} units reserved for dock clearance).`,
      pass_token: passToken,
      dispatch_order_id: createdOrderId,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Dispatch creation failed.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/gate-passes/multi-vehicle', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    const p = req.body || {};
    const whId = Number(p.warehouse_id || 0);
    const wh = await getWarehouseByIdDb(whId);
    if (!wh) return res.status(404).json({ detail: 'Warehouse not found.' });

    if (u.role !== 'superadmin' && u.role !== 'warehouse_incharge') {
      const allBookings = await listAllBookingsDb();
      const hasBooking = allBookings.some(
        (b) =>
          b.clientId === u.id &&
          b.warehouseId === whId &&
          !['CANCELLED', 'EXPIRED'].includes(b.status)
      );
      if (!hasBooking) {
        return res.status(403).json({
          detail: 'You need an active or pending booking at this warehouse.',
        });
      }
    }

    const mType = String(p.movement_type || 'INWARD').toUpperCase();
    const vehiclesList = Array.isArray(p.vehicles) ? p.vehicles : [];
    if (vehiclesList.length === 0) {
      return res.status(400).json({ detail: 'At least one vehicle is required.' });
    }

    const batchGroupId = `CONVOY-${Date.now().toString().slice(-6)}`;
    const createdPasses = [];

    for (let i = 0; i < vehiclesList.length; i++) {
      const v = vehiclesList[i] || {};
      const plate = String(v.vehicle_plate || '').trim().toUpperCase();
      const drv = String(v.driver_name || '').trim();
      if (!plate || !drv) {
        return res.status(400).json({ detail: `Vehicle #${i + 1} requires plate and driver name.` });
      }
      const rawLinked = Array.isArray(v.linked_stock_entries) ? v.linked_stock_entries : [];
      const linked = [];
      for (const entry of rawLinked) {
        const sid = Number(entry?.stock_item_id || 0);
        const qty = Math.max(1, Number(entry?.quantity || 1));
        if (!sid) continue;
        const stk = await getStockItemByIdDb(sid);
        if (!stk || (u.role !== 'superadmin' && stk.clientId !== u.id)) {
          return res.status(403).json({ detail: 'Invalid linked stock entry ownership.' });
        }
        if (mType.startsWith('OUT')) {
          const avail = Math.max(0, stk.totalQuantity - stk.reservedQuantity);
          if (qty > avail) {
            return res.status(400).json({
              detail: `Insufficient available units for ${stk.skuCode}.`,
            });
          }
          await db
            .update(stockItems)
            .set({ reservedQuantity: stk.reservedQuantity + qty })
            .where(eq(stockItems.id, stk.id));
        }
        linked.push({ stock_item_id: sid, quantity: qty });
      }

      const passToken = `GP-${batchGroupId.slice(-4)}-${i + 1}-${Math.floor(100 + Math.random() * 900)}`;
      const count = Math.max(1, Number(v.pallet_count || 1));
      const [gp] = await db
        .insert(gatePasses)
        .values({
          passToken,
          clientId: u.id,
          warehouseId: whId,
          stockItemId: linked[0]?.stock_item_id ?? null,
          passType: mType,
          quantity: count,
          vehiclePlate: plate,
          driverName: drv,
          status: 'PENDING',
          inchargeNotes: serializeGatePassMeta({
            remarks: String(v.cargo_manifest || `${mType} Convoy #${i + 1}`),
            unit_type: 'pallet',
            batch_group_id: batchGroupId,
            linked,
          }),
        })
        .returning();
      createdPasses.push({ id: gp.id, pass_token: gp.passToken, vehicle_plate: gp.vehiclePlate });
    }

    if (wh.assignedInchargeId) {
      await createNotificationDb({
        userId: wh.assignedInchargeId,
        eventType: 'CONVOY_GATE_PASS',
        title: `Convoy Gate Pass (${createdPasses.length} Vehicles)`,
        message: `${u.fullName} queued ${createdPasses.length} ${mType} vehicles at ${wh.title}.`,
        relatedType: 'warehouse',
        relatedId: wh.id,
      });
    }

    return res.json({
      message: `${createdPasses.length} convoy gate pass(es) issued under ${batchGroupId}.`,
      batch_group_id: batchGroupId,
      passes: createdPasses,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to issue convoy gate passes.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/schedule-requests', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const [allReqs, allWarehouses] = await Promise.all([
      listScheduleRequestsDb(),
      listAllWarehousesWithPhotosDb(),
    ]);
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const rows = allReqs
      .filter((r) => u.role === 'superadmin' || r.clientId === u.id)
      .map((r) => {
        const meta = parseScheduleNotes(r.notes);
        return {
          id: r.id,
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
      });
    return res.json(rows);
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load schedule requests.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/schedule-requests', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    const p = req.body || {};
    const reqSqft = Number(p.required_sqft || 0);
    const loc = String(p.location_preference || '').trim();
    const goods = String(p.goods_type || '').trim();
    if (reqSqft <= 0 || !loc || !goods) {
      return res.status(400).json({
        detail: 'required_sqft, location_preference, and goods_type are required.',
      });
    }
    const durType = String(p.duration_type || 'MONTHLY').toUpperCase();
    const durVal = Math.max(1, Number(p.duration_value || 3));
    const specialNeeds = Array.isArray(p.special_needs) ? p.special_needs.map(String) : [];
    const rawNotes = JSON.stringify({
      __sr: true,
      duration_type: durType,
      special_needs: specialNeeds,
      notes: String(p.notes || '').trim(),
    });

    const [created] = await db
      .insert(scheduleRequests)
      .values({
        clientId: u.id,
        preferredArea: loc,
        spaceType: String(p.space_type || 'COVERED_GODOWN').toUpperCase(),
        requiredSqft: reqSqft,
        expectedStartDate: String(p.preferred_start_date || ''),
        durationMonths: durVal,
        cargoType: goods,
        notes: rawNotes,
        status: 'NEW',
      })
      .returning();

    const allUsers = await listAllUsersDb();
    for (const adm of allUsers.filter((x) => x.role === 'superadmin')) {
      await createNotificationDb({
        userId: adm.id,
        eventType: 'ADMIN_SCHEDULE_REQUEST',
        title: `New Space Schedule Request #SR-${created.id}`,
        message: `${u.fullName} needs ${reqSqft} sq ft in ${loc} (${goods}).`,
        relatedType: 'schedule_request',
        relatedId: created.id,
      });
    }

    return res.json({
      message: `Space schedule request #SR-${created.id} submitted! SuperAdmin will match a facility shortly.`,
      id: created.id,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to submit schedule request.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/feature-requests', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const [allReqs, allWarehouses] = await Promise.all([
      listFeatureRequestsDb(),
      listAllWarehousesWithPhotosDb(),
    ]);
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const rows = allReqs
      .filter((r) => u.role === 'superadmin' || r.clientId === u.id)
      .map((r) => {
        const meta = parseFeatureAdminMeta(r.adminNotes);
        return {
          id: r.id,
          booking_id: r.bookingId,
          warehouse_id: r.warehouseId,
          warehouse_title: whMap.get(r.warehouseId)?.title || 'Warehouse',
          requested_features: parseFeatureRequestedList(r.requestedFeature),
          notes: r.justification,
          status: r.status,
          estimated_addon_charge_npr: meta.estimated_addon_charge_npr,
          admin_notes: meta.admin_notes,
          created_at: r.createdAt.toISOString(),
        };
      });
    return res.json(rows);
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load feature requests.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/feature-requests', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    const p = req.body || {};
    const bookingId = Number(p.booking_id || 0);
    const whId = Number(p.warehouse_id || 0);
    const reqFeatures = Array.isArray(p.requested_features)
      ? p.requested_features.map(String).filter(Boolean)
      : [];
    if (!whId || reqFeatures.length === 0) {
      return res.status(400).json({ detail: 'warehouse_id and requested_features are required.' });
    }
    if (bookingId > 0) {
      const b = await getBookingByIdDb(bookingId);
      if (!b || (b.clientId !== u.id && u.role !== 'superadmin')) {
        return res.status(403).json({ detail: 'Not authorized for this booking.' });
      }
    }
    const wh = await getWarehouseByIdDb(whId);
    if (!wh) return res.status(404).json({ detail: 'Warehouse not found.' });

    const [created] = await db
      .insert(featureRequests)
      .values({
        clientId: u.id,
        warehouseId: whId,
        bookingId: bookingId || null,
        requestedFeature: JSON.stringify(reqFeatures),
        justification: String(p.notes || '').trim(),
        status: 'PENDING_REVIEW',
      })
      .returning();

    const allUsers = await listAllUsersDb();
    for (const adm of allUsers.filter((x) => x.role === 'superadmin')) {
      await createNotificationDb({
        userId: adm.id,
        eventType: 'ADMIN_FEATURE_REQUEST',
        title: `Add-On Feature Request #FR-${created.id}`,
        message: `${u.fullName} requested [${reqFeatures.join(', ')}] at ${wh.title}.`,
        relatedType: 'feature_request',
        relatedId: created.id,
      });
    }

    return res.json({
      message: `Feature add-on request #FR-${created.id} submitted for review.`,
      id: created.id,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to submit feature request.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/qr/inspect', optionalAuth, async (req: AuthRequest, res) => {
  try {
    const code = String(req.query.code || '').trim();
    const unit = await findInventoryUnitByCodeDb(code);
    if (!unit) {
      return res.status(404).json({ detail: 'QR Sticker not found in KTM-WDC ledger.' });
    }
    const stock = await getStockItemByIdDb(unit.stockItemId);
    const [wh, allUsers, allPasses, allPolicies] = await Promise.all([
      stock ? getWarehouseByIdDb(stock.warehouseId) : Promise.resolve(undefined),
      listAllUsersDb(),
      listGatePassesDb(),
      listInsurancePoliciesDb(),
    ]);
    const client = stock ? allUsers.find((x) => x.id === stock.clientId) : undefined;
    const matchedPol = stock
      ? allPolicies.find(
          (p) =>
            p.clientId === stock.clientId &&
            p.warehouseId === stock.warehouseId &&
            p.status !== 'REJECTED'
        )
      : undefined;
    const lockingPass = stock
      ? allPasses.find((gp) => {
          if (!['PENDING', 'VERIFIED'].includes(gp.status)) return false;
          const meta = parseGatePassMeta(gp.inchargeNotes, gp.stockItemId, gp.quantity);
          return meta.linked.some((lk) => lk.stock_item_id === stock.id);
        })
      : undefined;

    const qrDataUri = await QRCode.toDataURL(unit.qrCodeHash, { margin: 1, width: 180 });
    return res.json({
      qr_hash: unit.qrCodeHash,
      qr_data_uri: qrDataUri,
      label_badge: unit.unitType,
      unit_status: unit.status,
      item_name: stock?.itemName || 'Cargo Unit',
      sku_code: stock?.skuCode || '-',
      serial: unit.serialOrContainerNo,
      warehouse_title: wh?.title || 'KTM-WDC Warehouse',
      warehouse_location: wh ? `${wh.municipality}, ${wh.district}` : 'Kathmandu',
      bay_location: unit.bayRackLocation,
      allocation_scope: stock?.allocationScope || 'BAY_RACK',
      client_name: client?.fullName || 'Commercial Client',
      weight_kg: unit.grossWeightKg,
      batch_available_qty: stock?.totalQuantity || 0,
      insurance_status: matchedPol ? matchedPol.status : 'UNINSURED',
      insurance_policy_no: matchedPol?.policyNumber ?? null,
      locked_by_pass_token: lockingPass?.passToken ?? null,
      locked_by_pass_status: lockingPass?.status ?? null,
      can_incharge_verify:
        req.user?.role === 'warehouse_incharge' || req.user?.role === 'superadmin',
      inward_date: stock?.inwardDate.toISOString() || null,
      packing_list_doc_url: stock?.packingListDocUrl || null,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to inspect QR sticker.';
    return res.status(500).json({ error: message });
  }
});

router.get('/notifications', requireUser, async (req: AuthRequest, res) => {
  try {
    const unreadOnly = String(req.query.unread_only || '').toLowerCase() === 'true';
    const allForUser = await listUserNotificationsDb(req.user!.id, false);
    const list = unreadOnly ? allForUser.filter((x) => !x.isRead) : allForUser;
    return res.json({
      unread_count: allForUser.filter((x) => !x.isRead).length,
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

router.post('/notifications/:id/read', requireUser, async (req: AuthRequest, res) => {
  try {
    const result = await markNotificationReadDb(
      Number(req.params.id),
      req.user!.id,
      req.user!.role === 'superadmin'
    );
    if (!result.found) return res.status(404).json({ detail: 'Notification not found.' });
    if (result.forbidden) return res.status(403).json({ detail: 'Access denied.' });
    return res.json({ message: 'Notification marked as read.' });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to update notification.';
    return res.status(500).json({ error: message });
  }
});

router.post('/notifications/read-all', requireUser, async (req: AuthRequest, res) => {
  try {
    await markAllNotificationsReadDb(req.user!.id);
    return res.json({ message: 'All notifications marked as read.' });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to update notifications.';
    return res.status(500).json({ error: message });
  }
});

router.get('/owner-leases', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const [allBookings, allWarehouses, allUsers] = await Promise.all([
      listAllBookingsDb(),
      listAllWarehousesWithPhotosDb(),
      listAllUsersDb(),
    ]);
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const userMap = new Map(allUsers.map((x) => [x.id, x]));
    const out = [];
    for (const b of allBookings) {
      const w = whMap.get(b.warehouseId);
      if (!w || (w.ownerId !== u.id && u.role !== 'superadmin')) continue;
      const inc = w.assignedInchargeId ? userMap.get(w.assignedInchargeId) : undefined;
      const monthlyShare =
        Math.round(b.allocatedBilledSqft * w.monthlyRatePerSqft * 0.9 * 100) / 100;
      out.push({
        booking_id: b.id,
        warehouse_id: w.id,
        warehouse_title: w.title,
        allocated_sqft: b.allocatedBilledSqft,
        rate_per_sqft: w.monthlyRatePerSqft,
        booking_duration_type: b.bookingDurationType,
        duration_value: b.durationValue,
        status: b.status,
        assigned_incharge_name: inc?.fullName ?? null,
        assigned_incharge_phone: inc?.phoneNumber ?? null,
        owner_monthly_share_npr: monthlyShare,
        monthly_rent_disbursement: monthlyShare,
        lease_start_date: b.leaseStartDate,
        lease_end_date: b.leaseEndDate,
      });
    }
    return res.json(out.reverse());
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load owner leases.';
    return res.status(500).json({ error: message });
  }
});

router.get('/my-payouts', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const [allBookings, allWarehouses, existingPayouts] = await Promise.all([
      listAllBookingsDb(),
      listAllWarehousesWithPhotosDb(),
      listOwnerPayoutsDb(),
    ]);
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const payoutByBooking = new Map(existingPayouts.map((p) => [p.bookingId, p]));
    const rows = [];
    for (const b of allBookings) {
      const w = whMap.get(b.warehouseId);
      if (!w || (w.ownerId !== u.id && u.role !== 'superadmin')) continue;
      if (!['ACTIVE_LEASED', 'APPROVED_CONTRACT_DISPATCHED'].includes(b.status)) continue;

      const rec = payoutByBooking.get(b.id);
      const grossRent =
        rec?.grossRentNpr ??
        Math.round(b.allocatedBilledSqft * w.monthlyRatePerSqft * 100) / 100;
      const platformFee10 =
        rec?.platformFee10Pct ?? Math.round(grossRent * 0.1 * 100) / 100;
      const netBeforeTds = Math.round((grossRent - platformFee10) * 100) / 100;
      const tds10 = rec?.tds10Pct ?? Math.round(netBeforeTds * 0.1 * 100) / 100;
      const netBankDeposit =
        rec?.netDepositNpr ?? Math.round((netBeforeTds - tds10) * 100) / 100;

      rows.push({
        booking_id: b.id,
        lease_number: `KWDC-LEASE-${String(b.id).padStart(4, '0')}`,
        warehouse_title: w.title,
        booking_duration_type: b.bookingDurationType,
        allocated_sqft: b.allocatedBilledSqft,
        monthly_gross_rent: grossRent,
        platform_fee_10pct: platformFee10,
        tds_10pct: tds10,
        net_payout_90pct: netBeforeTds,
        net_bank_deposit_npr: netBankDeposit,
        payout_status: rec?.status || 'SCHEDULED',
        tds_certificate_number:
          rec?.tdsCertificateNo || `TDS-2083-${String(b.id).padStart(4, '0')}`,
      });
    }
    return res.json(rows.reverse());
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load payouts.';
    return res.status(500).json({ error: message });
  }
});

router.get('/owner-facility-health', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const [allWarehouses, allLogs, allIncidents] = await Promise.all([
      listAllWarehousesWithPhotosDb(),
      listInchargeLogsDb(),
      listIncidentReportsDb(),
    ]);
    const myWhIds = new Set(
      allWarehouses
        .filter((w) => u.role === 'superadmin' || w.ownerId === u.id)
        .map((w) => w.id)
    );
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));

    const activity_logs = allLogs
      .filter((l) => myWhIds.has(l.warehouseId))
      .map((l) => {
        const parsed = parseInchargeLogNotes(l.notes);
        return {
          id: l.id,
          warehouse_id: l.warehouseId,
          warehouse_title: whMap.get(l.warehouseId)?.title || 'Warehouse',
          log_type: l.logType,
          summary: parsed.summary,
          detailed_notes: parsed.detailed_notes,
          created_at: l.createdAt.toISOString(),
        };
      });

    const incidents = allIncidents
      .filter((inc) => myWhIds.has(inc.warehouseId))
      .map((inc) => ({
        id: inc.id,
        warehouse_id: inc.warehouseId,
        warehouse_title: whMap.get(inc.warehouseId)?.title || 'Warehouse',
        severity: inc.severity,
        category: inc.incidentType,
        description: `${inc.title}: ${inc.description}`,
        action_taken: inc.resolutionNotes || inc.status,
        created_at: inc.createdAt.toISOString(),
      }));

    return res.json({ activity_logs, incidents });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load facility health.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/saved-addresses', requireUser, async (req: AuthRequest, res) => {
  try {
    const rows = await listSavedAddressesDb(req.user!.id);
    return res.json(
      rows.map((a) => ({
        id: a.id,
        user_id: a.userId,
        label: a.label,
        address: a.address,
        contact_name: a.contactName,
        contact_phone: a.contactPhone,
        lat: a.lat,
        lng: a.lng,
      }))
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load saved addresses.';
    return res.status(500).json({ error: message });
  }
});

router.post('/saved-addresses', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const p = req.body || {};
    const inserted = await db
      .insert(savedAddresses)
      .values({
        userId: req.user!.id,
        label: String(p.label || 'Saved Location'),
        address: String(p.address || ''),
        contactName: String(p.contact_name || req.user!.fullName),
        contactPhone: String(p.contact_phone || req.user!.phoneNumber),
        lat: Number(p.lat || 27.7172),
        lng: Number(p.lng || 85.324),
      })
      .returning();

    const addr = inserted[0];
    return res.json({
      id: addr.id,
      user_id: addr.userId,
      label: addr.label,
      address: addr.address,
      contact_name: addr.contactName,
      contact_phone: addr.contactPhone,
      lat: addr.lat,
      lng: addr.lng,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to save address.';
    return res.status(500).json({ error: message });
  }
});

function buildWarehouseTermsDetails(
  w: NonNullable<Awaited<ReturnType<typeof getWarehouseByIdDb>>>,
  ownerName: string
) {
  const contractNumber = `KWDC-MASTER-${String(w.id).padStart(4, '0')}`;
  const termsTitle = `Master Commercial Storage Agreement — ${w.title}`;
  const paragraphs = [
    `Agreement Reference: ${contractNumber}`,
    `Facility: ${w.title} (${w.spaceType})`,
    `Location: ${w.municipality}, Ward ${w.wardNo}, ${w.district} (${w.neighborhoodLandmark})`,
    `Property Owner: ${ownerName}`,
    `Total Capacity: ${w.totalSqft} sq ft | Clear Height: ${w.clearCeilingHeightFt} ft | Road Access: ${w.roadAccessFt} ft`,
    `Approved Owner Rate: NPR ${w.monthlyRatePerSqft} / sq ft / month (90% Owner Yield / 10% KTM-WDC Platform Service Fee)`,
    `1. Zero Idle Holding Liability: KTM-WDC enforces NPR 0.00 holding liability on unleased space. Payouts accrue strictly against active verified leases.`,
    `2. IRD Nepal Schedule 13 Tax Compliance: All commercial storage invoices include statutory 13% VAT calculation and verifiable IRD QR payloads.`,
    `3. 2-Hour SLA Hold Policy: Client reservations hold capacity for 2 hours pending advance payment submission and SuperAdmin verification.`,
    `4. Continuous Area Allocation & Gate Control: Cargo inward/outward is governed by dock verification and KTM-WDC QR tracking.`,
  ];
  return {
    contractNumber,
    termsTitle,
    contractText: paragraphs.join('\n\n'),
    paragraphs,
  };
}

router.get('/:id/terms-conditions', requireUser, async (req: AuthRequest, res) => {
  try {
    const whId = Number(req.params.id);
    const w = await getWarehouseByIdDb(whId);
    if (!w) return res.status(404).json({ detail: 'Warehouse not found.' });
    const u = req.user!;
    if (u.role !== 'superadmin' && w.ownerId !== u.id) {
      const allBookings = await listAllBookingsDb();
      const hasBooking = allBookings.some((b) => b.warehouseId === whId && b.clientId === u.id);
      if (!hasBooking) {
        return res.status(403).json({ detail: 'Not authorized to view terms for this warehouse.' });
      }
    }
    const allUsers = await listAllUsersDb();
    const owner = allUsers.find((x) => x.id === w.ownerId);
    const terms = buildWarehouseTermsDetails(w, owner?.fullName || 'Property Owner');
    return res.json({
      warehouse_id: w.id,
      terms_title: terms.termsTitle,
      contract_number: terms.contractNumber,
      contract_text: terms.contractText,
      has_pdf: true,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load terms and conditions.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/:id/terms-pdf', requireUser, async (req: AuthRequest, res) => {
  try {
    const whId = Number(req.params.id);
    const w = await getWarehouseByIdDb(whId);
    if (!w) return res.status(404).json({ detail: 'Warehouse not found.' });
    const u = req.user!;
    if (u.role !== 'superadmin' && w.ownerId !== u.id) {
      const allBookings = await listAllBookingsDb();
      const hasBooking = allBookings.some((b) => b.warehouseId === whId && b.clientId === u.id);
      if (!hasBooking) {
        return res
          .status(403)
          .json({ detail: 'Not authorized to download terms PDF for this warehouse.' });
      }
    }
    const allUsers = await listAllUsersDb();
    const owner = allUsers.find((x) => x.id === w.ownerId);
    const terms = buildWarehouseTermsDetails(w, owner?.fullName || 'Property Owner');
    const pdfBuf = generateSimplePdfBuffer(terms.termsTitle, terms.paragraphs);
    res.setHeader('Content-Type', 'application/pdf');
    res.setHeader('Content-Disposition', `attachment; filename="KTM-WDC-Terms-${w.id}.pdf"`);
    res.setHeader('Content-Length', String(pdfBuf.length));
    return res.send(pdfBuf);
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to generate Terms PDF.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/:id/change-request', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    const whId = Number(req.params.id);
    const w = await getWarehouseByIdDb(whId);
    if (!w) return res.status(404).json({ detail: 'Warehouse not found.' });
    if (u.role !== 'superadmin' && w.ownerId !== u.id) {
      return res.status(403).json({ detail: 'You do not own this warehouse.' });
    }
    const p = req.body || {};
    const requestType = String(p.request_type || 'RATE_REVISION').toUpperCase();
    const reason = String(p.reason_note || '').trim();
    if (!reason) {
      return res.status(400).json({ detail: 'reason_note is required.' });
    }

    const effectiveAfter = new Date(Date.now() + 15 * 86400_000).toISOString();
    const [created] = await db
      .insert(warehouseChangeRequests)
      .values({
        warehouseId: w.id,
        ownerId: w.ownerId,
        requestType,
        proposedPayload: {
          requested_rate_per_sqft:
            p.requested_rate_per_sqft !== undefined ? Number(p.requested_rate_per_sqft) : null,
          effective_after: effectiveAfter,
        },
        reason,
        status: 'PENDING',
      })
      .returning();

    const allUsers = await listAllUsersDb();
    for (const adm of allUsers.filter((x) => x.role === 'superadmin')) {
      await createNotificationDb({
        userId: adm.id,
        eventType: 'OWNER_CHANGE_REQUEST',
        title: `Owner Request (${requestType.replace(/_/g, ' ')})`,
        message: `${u.fullName} requested ${requestType} for ${w.title}: ${reason}`,
        relatedType: 'warehouse',
        relatedId: w.id,
      });
    }

    return res.json({
      message: `${requestType.replace(/_/g, ' ')} request submitted for Admin approval.`,
      id: created.id,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to submit change request.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/:id/media', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    const whId = Number(req.params.id);
    const w = await getWarehouseByIdDb(whId);
    if (!w) return res.status(404).json({ detail: 'Warehouse not found.' });
    if (u.role !== 'superadmin' && w.ownerId !== u.id) {
      return res.status(403).json({ detail: 'You do not own this warehouse.' });
    }

    const p = req.body || {};
    const replace = Boolean(p.replace_media);
    const photoUrls = Array.isArray(p.photo_urls)
      ? p.photo_urls.map((x: unknown) => String(x).trim()).filter(Boolean)
      : [];
    const coverUrl = p.cover_photo_url ? String(p.cover_photo_url).trim() : null;
    const videoUrls = Array.isArray(p.video_urls)
      ? p.video_urls.map((x: unknown) => String(x).trim()).filter(Boolean)
      : [];

    if (replace) {
      await db.delete(warehousePhotos).where(eq(warehousePhotos.warehouseId, whId));
    }

    if (photoUrls.length > 0) {
      const ordered = coverUrl
        ? [coverUrl, ...photoUrls.filter((x: string) => x !== coverUrl)]
        : photoUrls;
      const existing = replace
        ? []
        : await db.select().from(warehousePhotos).where(eq(warehousePhotos.warehouseId, whId));
      const baseOrder = existing.length;
      await db.insert(warehousePhotos).values(
        ordered.map((url: string, idx: number) => ({
          warehouseId: whId,
          photoUrl: url,
          caption: String(p.caption || (idx === 0 ? 'Cover Photo' : `Facility View #${idx + 1}`)),
          isCover: replace ? idx === 0 : existing.length === 0 && idx === 0,
          sortOrder: baseOrder + idx,
        }))
      );
    }

    const nextVideos = replace
      ? videoUrls
      : Array.from(new Set([...(w.videoUrls || []), ...videoUrls]));
    await db
      .update(warehouses)
      .set({
        videoUrls: nextVideos,
        propertyDocUrl: p.property_doc_url !== undefined ? p.property_doc_url : w.propertyDocUrl,
      })
      .where(eq(warehouses.id, whId));

    return res.json({ message: 'Warehouse media & documents updated!' });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to update warehouse media.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/:id/request-maintenance-hold', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    const whId = Number(req.params.id);
    const w = await getWarehouseByIdDb(whId);
    if (!w) return res.status(404).json({ detail: 'Warehouse not found.' });
    if (u.role !== 'superadmin' && w.ownerId !== u.id) {
      return res.status(403).json({ detail: 'You do not own this warehouse.' });
    }

    const p = req.body || {};
    const setHold = Boolean(p.is_on_maintenance_hold);
    const reason = String(p.hold_reason_note || '').trim();
    if (setHold && reason.length < 5) {
      return res.status(400).json({ detail: 'Maintenance reason note is required.' });
    }

    await db
      .update(warehouses)
      .set({
        isOnMaintenanceHold: setHold,
        holdReasonNote: setHold ? reason : null,
        isAvailable: setHold ? false : w.isApproved,
      })
      .where(eq(warehouses.id, whId));

    return res.json({
      message: setHold
        ? `Maintenance hold activated on '${w.title}'.`
        : `Maintenance hold released on '${w.title}'.`,
      is_on_maintenance_hold: setHold,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to update maintenance hold.';
    return res.status(500).json({ detail: message });
  }
});

export default router;
