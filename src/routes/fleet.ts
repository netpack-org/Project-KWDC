import { Router, type NextFunction, type Request, type Response } from 'express';
import { eq } from 'drizzle-orm';
import jwt from 'jsonwebtoken';
import { config } from '../config.js';
import { db } from '../db/index.js';
import {
  dispatchCounterOffers,
  dispatchOrders,
  dispatchRouteStops,
  drivers,
  users,
  vehicles,
} from '../db/schema.js';
import { ensureDatabaseSeeded } from '../db/seed.js';
import {
  createNotificationDb,
  getPlatformConfigDb,
  listAllUsersDb,
  listCounterOffersDb,
  listDispatchOrdersDb,
  listDriversDb,
  listRouteStopsDb,
  listVehiclesDb,
  logSmsOutboxDb,
} from '../db/queries.js';
import { findUserByIdDb } from '../db/users.js';
import { requireUser, type AuthRequest } from '../middleware/auth.js';
import { calculateFreightBenchmark } from '../services.js';

const router = Router();

type DriverRow = typeof drivers.$inferSelect;
type VehicleRow = typeof vehicles.$inferSelect;
type DispatchOrderRow = typeof dispatchOrders.$inferSelect;

interface DriverAuthRequest extends Request {
  driver?: DriverRow;
}

function normalizePhoneTail(phone: string): string {
  const digits = String(phone || '').replace(/\D/g, '');
  return digits.length >= 10 ? digits.slice(-10) : digits;
}

function phonesMatch(a: string, b: string): boolean {
  const na = normalizePhoneTail(a);
  const nb = normalizePhoneTail(b);
  return Boolean(na && nb && na === nb);
}

function createDriverAccessToken(d: DriverRow): string {
  return jwt.sign(
    {
      token_scope: 'DRIVER',
      driver_id: d.id,
      fleet_partner_id: d.fleetPartnerId,
      phone_number: d.phoneNumber,
    },
    config.SECRET_KEY,
    { expiresIn: '24h' }
  );
}

async function requireDriver(req: DriverAuthRequest, res: Response, next: NextFunction) {
  const authHeader = req.headers.authorization;
  let token: string | null = null;
  if (authHeader && authHeader.toLowerCase().startsWith('bearer ')) {
    const candidate = authHeader.slice(7).trim();
    if (candidate && candidate !== 'null' && candidate !== 'undefined') token = candidate;
  }
  if (!token) {
    return res.status(401).json({ detail: 'Driver terminal authentication required.' });
  }
  try {
    const payload = jwt.verify(token, config.SECRET_KEY) as {
      token_scope?: string;
      driver_id?: number;
    };
    if (payload?.token_scope !== 'DRIVER' || !Number.isInteger(Number(payload.driver_id))) {
      return res.status(401).json({ detail: 'Invalid driver token scope.' });
    }
    await ensureDatabaseSeeded();
    const [drv] = await db
      .select()
      .from(drivers)
      .where(eq(drivers.id, Number(payload.driver_id)))
      .limit(1);
    if (!drv || !drv.isActive) {
      return res.status(401).json({ detail: 'Driver account inactive or not found.' });
    }
    req.driver = drv;
    next();
  } catch {
    return res.status(401).json({ detail: 'Driver session expired or invalid token.' });
  }
}

function formatVehicle(v: VehicleRow) {
  return {
    id: v.id,
    fleet_partner_id: v.fleetPartnerId,
    category: v.category,
    model_name: v.modelName,
    license_plate: v.licensePlate,
    bluebook_number: v.bluebookNumber,
    bluebook_photo_url: v.bluebookPhotoUrl,
    payload_capacity_kg: v.payloadCapacityKg,
    volume_capacity_cft: v.volumeCapacityCft,
    is_verified: v.isVerified,
    is_available: v.isAvailable,
    current_lat: v.currentLat,
    current_lng: v.currentLng,
  };
}

function formatDriver(d: DriverRow, assignedVehiclePlate?: string | null) {
  return {
    id: d.id,
    fleet_partner_id: d.fleetPartnerId,
    assigned_vehicle_id: d.assignedVehicleId,
    assigned_vehicle_plate: assignedVehiclePlate ?? null,
    full_name: d.fullName,
    phone_number: d.phoneNumber,
    license_number: d.licenseNumber,
    license_category: d.licenseCategory,
    license_categories: d.licenseCategories?.length
      ? d.licenseCategories
      : [d.licenseCategory],
    id_document_type: d.idDocumentType,
    citizenship_no: d.citizenshipNo,
    id_doc_front_url: d.idDocFrontUrl,
    id_doc_back_url: d.idDocBackUrl,
    license_photo_front_url: d.licensePhotoFrontUrl,
    license_photo_back_url: d.licensePhotoBackUrl,
    blood_group: d.bloodGroup || 'O+',
    emergency_contact_name: d.emergencyContactName,
    emergency_contact_phone: d.emergencyContactPhone,
    has_clean_traffic_record: d.hasCleanTrafficRecord,
    is_self_driver: d.isSelfDriver,
    login_pin: d.loginPin,
    kyc_status: d.kycStatus,
    is_standby: d.isStandby,
    is_active: d.isActive,
  };
}

function formatOrder(o: DispatchOrderRow) {
  const gross = Number(o.baseFreightTariff || 0);
  const margin = Number(o.kwdcMarginAmount || Math.round(gross * 0.1 * 100) / 100);
  const netRetained = Math.round((gross - margin) * 100) / 100;
  return {
    id: o.id,
    order_id: o.id,
    order_number: `FRT-${String(o.id).padStart(4, '0')}`,
    client_id: o.clientId,
    fleet_partner_id: o.fleetPartnerId,
    vehicle_id: o.vehicleId,
    driver_id: o.driverId,
    cargo_description: o.cargoDescription,
    required_vehicle_category: o.requiredVehicleCategory,
    origin_warehouse: o.pickupAddress,
    pickup_address: o.pickupAddress,
    pickup_phone: o.pickupPhone || '+977-9801000001',
    pickup_lat: o.pickupLat,
    pickup_lng: o.pickupLng,
    destination_address: o.destinationAddress,
    delivery_address: o.destinationAddress,
    consignee_name: o.consigneeName,
    consignee_phone: o.consigneePhone,
    dest_lat: o.destLat,
    dest_lng: o.destLng,
    total_distance_km: o.totalDistanceKm,
    cargo_weight_kg: o.cargoWeightKg,
    net_cargo_kg: o.cargoWeightKg,
    base_freight_tariff: gross,
    agreed_fare_npr: gross,
    gross_fare_npr: gross,
    kwdc_margin_amount: margin,
    kwdc_margin_npr: margin,
    net_retained_npr: netRetained,
    net_fleet_earnings_npr: netRetained,
    vat_13_percent: o.vat13Percent,
    total_fare_npr: o.totalFareNpr,
    benchmark_fare_npr: o.benchmarkFareNpr,
    client_offered_fare_npr: o.clientOfferedFareNpr,
    status: o.status,
    delivery_otp: o.deliveryOtp,
    reassignment_reason: o.reassignmentReason,
    reassignment_notice: o.reassignmentReason,
    pod_remarks: o.podRemarks,
    pod_photo_url: o.podPhotoUrl,
    gate_pass_qr: `GP-FRT-ORD${o.id}`,
    live_lat: o.liveLat,
    live_lng: o.liveLng,
    commission_settled: o.commissionSettled,
    completed_at: o.completedAt ? o.completedAt.toISOString() : null,
    created_at: o.createdAt.toISOString(),
  };
}

// =========================================================================
// 1. FARE CALCULATOR
// =========================================================================
router.get('/calculate-fare', async (req, res) => {
  try {
    const vehicleCategory = String(req.query.vehicle_category || 'MINI_TRUCK');
    const distanceKm = Number(req.query.distance_km || 10);
    const cargoWeightKg = Number(req.query.cargo_weight_kg || 1000);
    const cfg = await getPlatformConfigDb();
    return res.json(calculateFreightBenchmark(vehicleCategory, distanceKm, cargoWeightKg, cfg));
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to calculate fare.';
    return res.status(500).json({ error: message });
  }
});

// =========================================================================
// 2. DRIVER CAB TERMINAL ENDPOINTS (/api/fleet/driver/*)
// =========================================================================
router.post('/driver/login', async (req, res) => {
  try {
    await ensureDatabaseSeeded();
    const { phone_number, pin } = req.body || {};
    const rawPhone = String(phone_number || '').trim();
    const rawPin = String(pin || '').trim();
    if (!rawPhone || !rawPin) {
      return res.status(400).json({ detail: 'Phone number and 4-6 digit PIN are required.' });
    }
    const allDrivers = await listDriversDb();
    const matched = allDrivers.find((d) => phonesMatch(d.phoneNumber, rawPhone));
    if (!matched || !matched.isActive || matched.loginPin !== rawPin) {
      return res.status(401).json({ detail: 'Invalid driver mobile number or security PIN.' });
    }
    let plate: string | null = null;
    if (matched.assignedVehicleId) {
      const [veh] = await db
        .select()
        .from(vehicles)
        .where(eq(vehicles.id, matched.assignedVehicleId))
        .limit(1);
      plate = veh?.licensePlate ?? null;
    }
    const accessToken = createDriverAccessToken(matched);
    return res.json({
      access_token: accessToken,
      token_type: 'bearer',
      driver: formatDriver(matched, plate),
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Driver login failed.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/driver/forgot-pin', async (req, res) => {
  try {
    await ensureDatabaseSeeded();
    const rawPhone = String(req.body?.phone_number || '').trim();
    if (!rawPhone) {
      return res.status(400).json({ detail: 'Registered mobile number is required.' });
    }
    const allDrivers = await listDriversDb();
    const matched = allDrivers.find((d) => phonesMatch(d.phoneNumber, rawPhone) && d.isActive);
    if (!matched) {
      return res.status(404).json({ detail: 'No active driver found with this mobile number.' });
    }
    const otpCode = String(Math.floor(100000 + Math.random() * 900000));
    await db
      .update(drivers)
      .set({
        pinOtpCode: otpCode,
        pinOtpExpiresAt: Date.now() + 15 * 60_000,
      })
      .where(eq(drivers.id, matched.id));

    await logSmsOutboxDb({
      recipientPhone: matched.phoneNumber,
      recipientRole: 'DRIVER',
      purpose: 'DRIVER_PIN_RESET_OTP',
      message: `KTM-WDC Driver Terminal OTP: ${otpCode}. Valid for 15 minutes.`,
      status: 'DISPATCHED',
    });

    return res.json({
      message: `6-digit PIN reset OTP sent to ${matched.phoneNumber}.`,
      phone_number: matched.phoneNumber,
      ...(config.ALLOW_DEMO_SHORTCUTS ? { debug_otp: otpCode } : {}),
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to send PIN reset OTP.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/driver/reset-pin-otp', async (req, res) => {
  try {
    await ensureDatabaseSeeded();
    const { phone_number, otp_code, new_pin, confirm_pin } = req.body || {};
    const rawPhone = String(phone_number || '').trim();
    const otp = String(otp_code || '').trim();
    const newPin = String(new_pin || '').trim();
    const confPin = String(confirm_pin || newPin).trim();

    if (!/^[0-9]{4,6}$/.test(newPin)) {
      return res.status(400).json({ detail: 'New PIN must be 4 to 6 numeric digits.' });
    }
    if (newPin !== confPin) {
      return res.status(400).json({ detail: 'PIN and confirmation PIN do not match.' });
    }
    const allDrivers = await listDriversDb();
    const matched = allDrivers.find((d) => phonesMatch(d.phoneNumber, rawPhone) && d.isActive);
    if (!matched) {
      return res.status(404).json({ detail: 'Driver record not found.' });
    }
    if (!matched.pinOtpCode || matched.pinOtpCode !== otp) {
      return res.status(400).json({ detail: 'Invalid OTP code.' });
    }
    if (!matched.pinOtpExpiresAt || matched.pinOtpExpiresAt < Date.now()) {
      return res.status(400).json({ detail: 'OTP code expired. Please request a new code.' });
    }

    await db
      .update(drivers)
      .set({
        loginPin: newPin,
        pinOtpCode: null,
        pinOtpExpiresAt: null,
      })
      .where(eq(drivers.id, matched.id));

    return res.json({ message: 'Cab Terminal security PIN updated successfully.' });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to reset driver PIN.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/driver/active-trip', requireDriver, async (req: DriverAuthRequest, res) => {
  try {
    const d = req.driver!;
    const [partner, allVehicles, allOrders] = await Promise.all([
      findUserByIdDb(d.fleetPartnerId),
      listVehiclesDb(),
      listDispatchOrdersDb(),
    ]);
    const vehicle = d.assignedVehicleId
      ? allVehicles.find((v) => v.id === d.assignedVehicleId)
      : allVehicles.find((v) => v.fleetPartnerId === d.fleetPartnerId);

    const activeOrder = allOrders.find(
      (o) =>
        o.driverId === d.id &&
        !['DELIVERED', 'COMPLETED', 'CANCELLED'].includes(o.status.toUpperCase())
    );

    let trip: Record<string, unknown> | null = null;
    if (activeOrder) {
      const orderVeh = activeOrder.vehicleId
        ? allVehicles.find((v) => v.id === activeOrder.vehicleId)
        : vehicle;
      const stops = await listRouteStopsDb(activeOrder.id);
      trip = {
        ...formatOrder(activeOrder),
        vehicle: orderVeh
          ? { id: orderVeh.id, plate: orderVeh.licensePlate, model: orderVeh.modelName }
          : { plate: 'Active Cab' },
        stops: stops
          .sort((a, b) => a.stopOrder - b.stopOrder)
          .map((s) => ({
            id: s.id,
            stop_sequence: s.stopOrder,
            stop_type: s.stopType,
            destination_address: s.address,
            consignee_name: s.contactName || activeOrder.consigneeName,
            consignee_phone: s.contactPhone || activeOrder.consigneePhone,
            is_completed: s.status === 'COMPLETED',
          })),
      };
    }

    const mode =
      partner?.fleetOperatorType || (d.isSelfDriver ? 'INDEPENDENT_OWNER' : 'COMMERCIAL_3PL');

    return res.json({
      driver: formatDriver(d, vehicle?.licensePlate),
      driver_mode: mode,
      vehicle_category: vehicle?.category || null,
      trip,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load active trip.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/driver/available-jobs', requireDriver, async (req: DriverAuthRequest, res) => {
  try {
    const d = req.driver!;
    const [partner, allOrders, allVehicles] = await Promise.all([
      findUserByIdDb(d.fleetPartnerId),
      listDispatchOrdersDb(),
      listVehiclesDb(),
    ]);
    const mode =
      partner?.fleetOperatorType || (d.isSelfDriver ? 'INDEPENDENT_OWNER' : 'COMMERCIAL_3PL');
    if (mode !== 'INDEPENDENT_OWNER') {
      return res.json({ can_bid: false, jobs: [] });
    }
    if (d.kycStatus !== 'VERIFIED') {
      return res.json({
        can_bid: false,
        kyc_required: true,
        message: 'Driver KYC Verification Required before viewing or bidding on open loads.',
        jobs: [],
      });
    }
    const veh = d.assignedVehicleId
      ? allVehicles.find((v) => v.id === d.assignedVehicleId)
      : undefined;
    const openOrders = allOrders.filter((o) => {
      if (o.status !== 'REQUESTED') return false;
      if (veh && o.requiredVehicleCategory && o.requiredVehicleCategory !== veh.category) {
        return true; // keep visible unless strict filter needed
      }
      return true;
    });
    return res.json({
      can_bid: true,
      jobs: openOrders.map(formatOrder),
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load available jobs.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/driver/jobs/:id/accept', requireDriver, async (req: DriverAuthRequest, res) => {
  try {
    const d = req.driver!;
    const orderId = Number(req.params.id);
    const [order] = await db
      .select()
      .from(dispatchOrders)
      .where(eq(dispatchOrders.id, orderId))
      .limit(1);
    if (!order) return res.status(404).json({ detail: 'Dispatch order not found.' });
    if (order.status !== 'REQUESTED') {
      return res.status(409).json({ detail: 'Dispatch job is no longer open.' });
    }
    const otp = order.deliveryOtp || String(Math.floor(1000 + Math.random() * 9000));
    await db
      .update(dispatchOrders)
      .set({
        fleetPartnerId: d.fleetPartnerId,
        driverId: d.id,
        vehicleId: d.assignedVehicleId,
        status: 'ACCEPTED',
        deliveryOtp: otp,
      })
      .where(eq(dispatchOrders.id, order.id));

    await createNotificationDb({
      userId: order.clientId,
      eventType: 'FREIGHT_DRIVER_ACCEPTED',
      title: `Driver Accepted Freight Order #FRT-${order.id}`,
      message: `${d.fullName} (${d.phoneNumber}) accepted your freight run. Delivery OTP: ${otp}.`,
      relatedType: 'dispatch_order',
      relatedId: order.id,
    });

    return res.json({ message: `Trip #FRT-${order.id} locked to your cab!`, order_id: order.id });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to accept trip.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/driver/jobs/:id/counter-offer', requireDriver, async (req: DriverAuthRequest, res) => {
  try {
    const d = req.driver!;
    const orderId = Number(req.params.id);
    const proposed = Number(req.body?.offered_fare_npr || 0);
    if (!(proposed > 0)) {
      return res.status(400).json({ detail: 'Proposed fare must be greater than zero.' });
    }
    const [order] = await db
      .select()
      .from(dispatchOrders)
      .where(eq(dispatchOrders.id, orderId))
      .limit(1);
    if (!order || order.status !== 'REQUESTED') {
      return res.status(404).json({ detail: 'Open dispatch order not found.' });
    }
    const [offer] = await db
      .insert(dispatchCounterOffers)
      .values({
        orderId: order.id,
        fleetPartnerId: d.fleetPartnerId,
        driverId: d.id,
        proposedFareNpr: proposed,
        notes: String(req.body?.counter_note || 'Driver direct counter-offer'),
        status: 'PENDING',
      })
      .returning();

    await createNotificationDb({
      userId: order.clientId,
      eventType: 'FREIGHT_COUNTER_OFFER',
      title: `New Fare Counter-Offer on #FRT-${order.id}`,
      message: `Independent Driver ${d.fullName} proposed NPR ${proposed.toLocaleString()} for your shipment.`,
      relatedType: 'dispatch_order',
      relatedId: order.id,
    });

    return res.json({
      message: `Counter-offer of Rs. ${proposed.toLocaleString()} sent to client.`,
      offer_id: offer.id,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Counter-offer failed.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/driver/jobs/:id/decline', requireDriver, async (_req: DriverAuthRequest, res) => {
  return res.json({ message: 'Job declined from your active board.' });
});

router.post('/driver/trips/:id/start', requireDriver, async (req: DriverAuthRequest, res) => {
  try {
    const d = req.driver!;
    const orderId = Number(req.params.id);
    const [order] = await db
      .select()
      .from(dispatchOrders)
      .where(eq(dispatchOrders.id, orderId))
      .limit(1);
    if (!order || order.driverId !== d.id) {
      return res.status(404).json({ detail: 'Assigned trip not found.' });
    }
    const otp = order.deliveryOtp || String(Math.floor(1000 + Math.random() * 9000));
    await db
      .update(dispatchOrders)
      .set({ status: 'IN_TRANSIT', deliveryOtp: otp })
      .where(eq(dispatchOrders.id, order.id));
    if (order.vehicleId) {
      await db
        .update(vehicles)
        .set({ isAvailable: false })
        .where(eq(vehicles.id, order.vehicleId));
    }
    await createNotificationDb({
      userId: order.clientId,
      eventType: 'FREIGHT_IN_TRANSIT',
      title: `Shipment #FRT-${order.id} In Transit`,
      message: `${d.fullName} started the trip. Consignee Delivery OTP: ${otp}.`,
      relatedType: 'dispatch_order',
      relatedId: order.id,
    });
    return res.json({ message: 'Transit started! Live GPS telemetry active.', status: 'IN_TRANSIT' });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to start trip.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/driver/trips/:id/location', requireDriver, async (req: DriverAuthRequest, res) => {
  try {
    const d = req.driver!;
    const orderId = Number(req.params.id);
    const lat = Number(req.body?.latitude ?? req.body?.lat);
    const lng = Number(req.body?.longitude ?? req.body?.lng);
    if (Number.isNaN(lat) || Number.isNaN(lng) || lat < -90 || lat > 90 || lng < -180 || lng > 180) {
      return res.status(400).json({ detail: 'Valid latitude and longitude coordinates are required.' });
    }
    const [order] = await db
      .select()
      .from(dispatchOrders)
      .where(eq(dispatchOrders.id, orderId))
      .limit(1);
    if (!order || order.driverId !== d.id) {
      return res.status(404).json({ detail: 'Assigned trip not found.' });
    }
    await db
      .update(dispatchOrders)
      .set({ liveLat: lat, liveLng: lng })
      .where(eq(dispatchOrders.id, order.id));
    const targetVehId = order.vehicleId || d.assignedVehicleId;
    if (targetVehId) {
      await db
        .update(vehicles)
        .set({ currentLat: lat, currentLng: lng })
        .where(eq(vehicles.id, targetVehId));
    }
    return res.json({ status: 'OK', lat, lng });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to update location.';
    return res.status(500).json({ detail: message });
  }
});

router.post(
  '/driver/trips/:id/stops/:stopId/complete',
  requireDriver,
  async (req: DriverAuthRequest, res) => {
    try {
      const d = req.driver!;
      const orderId = Number(req.params.id);
      const stopId = Number(req.params.stopId);
      const [order] = await db
        .select()
        .from(dispatchOrders)
        .where(eq(dispatchOrders.id, orderId))
        .limit(1);
      if (!order || order.driverId !== d.id) {
        return res.status(404).json({ detail: 'Assigned trip not found.' });
      }
      const [stop] = await db
        .select()
        .from(dispatchRouteStops)
        .where(eq(dispatchRouteStops.id, stopId))
        .limit(1);
      if (!stop || stop.orderId !== order.id) {
        return res.status(404).json({ detail: 'Route stop not found.' });
      }
      await db
        .update(dispatchRouteStops)
        .set({ status: 'COMPLETED', completedAt: new Date() })
        .where(eq(dispatchRouteStops.id, stop.id));
      return res.json({ message: `Drop stop #${stop.stopOrder} completed.` });
    } catch (error: unknown) {
      const message = error instanceof Error ? error.message : 'Failed to complete stop.';
      return res.status(500).json({ detail: message });
    }
  }
);

router.post('/driver/trips/:id/complete', requireDriver, async (req: DriverAuthRequest, res) => {
  try {
    const d = req.driver!;
    const orderId = Number(req.params.id);
    const { delivery_otp, consignee_remarks, proof_photo_url } = req.body || {};
    const otpStr = String(delivery_otp || '').trim();
    if (!/^[0-9]{4,6}$/.test(otpStr)) {
      return res.status(400).json({ detail: 'A valid 4-digit consignee Delivery OTP is required.' });
    }
    const [order] = await db
      .select()
      .from(dispatchOrders)
      .where(eq(dispatchOrders.id, orderId))
      .limit(1);
    if (!order || order.driverId !== d.id) {
      return res.status(404).json({ detail: 'Assigned trip not found.' });
    }
    if (order.deliveryOtp && order.deliveryOtp !== otpStr && !config.ALLOW_DEMO_SHORTCUTS) {
      return res.status(400).json({ detail: 'Delivery OTP does not match consignee OTP.' });
    }
    await db
      .update(dispatchOrders)
      .set({
        status: 'DELIVERED',
        podRemarks: String(consignee_remarks || 'Received in good condition'),
        podPhotoUrl: proof_photo_url ? String(proof_photo_url) : null,
        completedAt: new Date(),
      })
      .where(eq(dispatchOrders.id, order.id));

    if (order.vehicleId) {
      await db
        .update(vehicles)
        .set({ isAvailable: true })
        .where(eq(vehicles.id, order.vehicleId));
    }

    await createNotificationDb({
      userId: order.clientId,
      eventType: 'FREIGHT_DELIVERED',
      title: `Delivery Completed (#FRT-${order.id})`,
      message: `e-POD confirmed by ${d.fullName}. Remarks: ${consignee_remarks || 'Good condition'}.`,
      relatedType: 'dispatch_order',
      relatedId: order.id,
    });

    return res.json({ message: `Trip #FRT-${order.id} marked DELIVERED and e-POD archived!` });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to complete delivery.';
    return res.status(500).json({ detail: message });
  }
});

// =========================================================================
// 3. CLIENT & FLEET PARTNER ORDERS + BIDDING
// =========================================================================
router.get('/client-orders', requireUser, async (req: AuthRequest, res) => {
  try {
    const [orders, allDrivers, allVehicles, allOffers, allUsers] = await Promise.all([
      listDispatchOrdersDb(),
      listDriversDb(),
      listVehiclesDb(),
      listCounterOffersDb(),
      listAllUsersDb(),
    ]);
    const driverMap = new Map(allDrivers.map((d) => [d.id, d]));
    const vehicleMap = new Map(allVehicles.map((v) => [v.id, v]));
    const userMap = new Map(allUsers.map((u) => [u.id, u]));

    const offersByOrder = new Map<number, typeof allOffers>();
    for (const ofr of allOffers) {
      const arr = offersByOrder.get(ofr.orderId) || [];
      arr.push(ofr);
      offersByOrder.set(ofr.orderId, arr);
    }

    const out = [];
    for (const o of orders) {
      if (req.user!.role !== 'superadmin' && o.clientId !== req.user!.id) continue;
      const driver = o.driverId ? driverMap.get(o.driverId) : undefined;
      const vehicle = o.vehicleId ? vehicleMap.get(o.vehicleId) : undefined;
      const offers = (offersByOrder.get(o.id) || []).map((c) => {
        const partner = userMap.get(c.fleetPartnerId);
        return {
          id: c.id,
          order_id: c.orderId,
          fleet_partner_id: c.fleetPartnerId,
          partner_name: partner?.companyName || partner?.fullName || 'Fleet Partner',
          partner_phone: partner?.phoneNumber || '-',
          proposed_fare_npr: c.proposedFareNpr,
          offered_fare_npr: c.proposedFareNpr,
          notes: c.notes,
          counter_note: c.notes,
          status: c.status,
          created_at: c.createdAt.toISOString(),
        };
      });
      out.push({
        ...formatOrder(o),
        driver_name: driver?.fullName ?? null,
        driver_phone: driver?.phoneNumber ?? null,
        vehicle_plate: vehicle?.licensePlate ?? null,
        vehicle_model: vehicle?.modelName ?? null,
        counter_offers: offers,
      });
    }
    return res.json(out);
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load orders.';
    return res.status(500).json({ error: message });
  }
});

router.post('/client-orders', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const p = req.body || {};
    const dist = Number(p.estimated_distance_km || 8.5);
    const wt = Number(p.cargo_weight_kg || 1000);
    const cfg = await getPlatformConfigDb();
    const bench = calculateFreightBenchmark(
      p.required_vehicle_category || 'MINI_TRUCK',
      dist,
      wt,
      cfg
    );
    const offered = Number(p.client_offered_fare_npr || bench.benchmark_fare_npr);
    const margin = Math.round(offered * (cfg.platform_margin_percent / 100) * 100) / 100;
    const vat = Math.round(offered * 0.13 * 100) / 100;
    const otp = String(Math.floor(1000 + Math.random() * 9000));

    const inserted = await db
      .insert(dispatchOrders)
      .values({
        clientId: req.user!.id,
        fleetPartnerId: null,
        vehicleId: null,
        driverId: null,
        cargoDescription: String(p.cargo_description || 'Commercial Freight'),
        requiredVehicleCategory: String(p.required_vehicle_category || 'MINI_TRUCK').toUpperCase(),
        pickupAddress: String(p.pickup_address || 'Kathmandu Hub'),
        pickupPhone: p.pickup_phone ? String(p.pickup_phone) : req.user!.phoneNumber,
        pickupLat: Number(p.pickup_lat || 27.7172),
        pickupLng: Number(p.pickup_lng || 85.324),
        destinationAddress: String(p.destination_address || 'Lalitpur'),
        consigneeName: String(p.consignee_name || 'Consignee'),
        consigneePhone: String(p.consignee_phone || '+977-9800000000'),
        destLat: Number(p.dest_lat || 27.68),
        destLng: Number(p.dest_lng || 85.32),
        totalDistanceKm: dist,
        cargoWeightKg: wt,
        baseFreightTariff: offered,
        kwdcMarginAmount: margin,
        vat13Percent: vat,
        totalFareNpr: Math.round((offered + vat) * 100) / 100,
        benchmarkFareNpr: bench.benchmark_fare_npr,
        clientOfferedFareNpr: offered,
        status: 'REQUESTED',
        deliveryOtp: otp,
        commissionSettled: false,
      })
      .returning();

    const row = inserted[0];
    if (Array.isArray(p.stops) && p.stops.length > 0) {
      await db.insert(dispatchRouteStops).values(
        p.stops.map((st: Record<string, unknown>, idx: number) => ({
          orderId: row.id,
          stopOrder: idx + 1,
          stopType: String(st.stop_type || 'DROP'),
          address: String(st.destination_address || st.address || row.destinationAddress),
          contactName: st.consignee_name ? String(st.consignee_name) : row.consigneeName,
          contactPhone: st.consignee_phone ? String(st.consignee_phone) : row.consigneePhone,
          status: 'PENDING',
        }))
      );
    }

    const order = formatOrder(row);
    return res.json({
      message: 'Freight dispatch order broadcast to KTM-WDC Fleet Partners.',
      order_id: order.id,
      order,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to create dispatch order.';
    return res.status(500).json({ error: message });
  }
});

router.post('/counter-offers/:id/accept', requireUser, async (req: AuthRequest, res) => {
  try {
    const offerId = Number(req.params.id);
    const [offer] = await db
      .select()
      .from(dispatchCounterOffers)
      .where(eq(dispatchCounterOffers.id, offerId))
      .limit(1);
    if (!offer) return res.status(404).json({ detail: 'Counter-offer not found.' });

    const [order] = await db
      .select()
      .from(dispatchOrders)
      .where(eq(dispatchOrders.id, offer.orderId))
      .limit(1);
    if (!order) return res.status(404).json({ detail: 'Dispatch order not found.' });
    if (req.user!.role !== 'superadmin' && order.clientId !== req.user!.id) {
      return res.status(403).json({ detail: 'Only the client who placed this order can accept a counter-offer.' });
    }

    const cfg = await getPlatformConfigDb();
    const fare = Number(offer.proposedFareNpr);
    const margin = Math.round(fare * (cfg.platform_margin_percent / 100) * 100) / 100;
    const vat = Math.round(fare * 0.13 * 100) / 100;

    const partnerVehicles = (await listVehiclesDb()).filter(
      (v) => v.fleetPartnerId === offer.fleetPartnerId && v.isAvailable
    );
    const partnerDrivers = (await listDriversDb()).filter(
      (d) => d.fleetPartnerId === offer.fleetPartnerId && d.isActive
    );
    const assignedDriver = offer.driverId
      ? partnerDrivers.find((d) => d.id === offer.driverId)
      : partnerDrivers[0];
    const assignedVehicle =
      (assignedDriver?.assignedVehicleId
        ? partnerVehicles.find((v) => v.id === assignedDriver.assignedVehicleId)
        : undefined) || partnerVehicles[0];

    await db
      .update(dispatchCounterOffers)
      .set({ status: 'ACCEPTED' })
      .where(eq(dispatchCounterOffers.id, offer.id));

    const allOffers = await listCounterOffersDb();
    for (const other of allOffers) {
      if (other.orderId === order.id && other.id !== offer.id && other.status === 'PENDING') {
        await db
          .update(dispatchCounterOffers)
          .set({ status: 'DECLINED' })
          .where(eq(dispatchCounterOffers.id, other.id));
      }
    }

    await db
      .update(dispatchOrders)
      .set({
        fleetPartnerId: offer.fleetPartnerId,
        driverId: assignedDriver?.id ?? null,
        vehicleId: assignedVehicle?.id ?? null,
        baseFreightTariff: fare,
        kwdcMarginAmount: margin,
        vat13Percent: vat,
        totalFareNpr: Math.round((fare + vat) * 100) / 100,
        status: 'ACCEPTED',
      })
      .where(eq(dispatchOrders.id, order.id));

    await createNotificationDb({
      userId: offer.fleetPartnerId,
      eventType: 'COUNTER_OFFER_ACCEPTED',
      title: `Counter-Offer Accepted (#FRT-${order.id})`,
      message: `Client accepted your counter-offer of NPR ${fare.toLocaleString()}. Order locked for dispatch.`,
      relatedType: 'dispatch_order',
      relatedId: order.id,
    });

    return res.json({
      message: `Counter-offer of Rs. ${fare.toLocaleString()} accepted! Fleet crew assigned.`,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to accept counter-offer.';
    return res.status(500).json({ detail: message });
  }
});

// =========================================================================
// 4. FLEET PARTNER PROFILE, VEHICLES, DRIVERS, DISPATCH MANAGEMENT
// =========================================================================
router.get('/operator-profile', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const [allVehicles, allDrivers] = await Promise.all([listVehiclesDb(), listDriversDb()]);
    const vehiclesCount = allVehicles.filter((v) => v.fleetPartnerId === u.id).length;
    const driversCount = allDrivers.filter((d) => d.fleetPartnerId === u.id).length;
    const opType = u.fleetOperatorType || 'COMMERCIAL_3PL';
    return res.json({
      user_id: u.id,
      full_name: u.fullName,
      company_name: u.companyName,
      email: u.email,
      phone_number: u.phoneNumber,
      role: u.role,
      operator_type: opType,
      needs_onboarding: !u.fleetOperatorType,
      needs_driver_kyc: opType === 'INDEPENDENT_OWNER' && driversCount === 0,
      vehicles_count: vehiclesCount,
      drivers_count: driversCount,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load operator profile.';
    return res.status(500).json({ error: message });
  }
});

router.post('/operator-type', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    if (u.role !== 'fleet_partner' && u.role !== 'superadmin') {
      return res.status(403).json({ detail: 'Only Fleet Partners can update operator classification.' });
    }
    const rawType = String(req.body?.operator_type || 'COMMERCIAL_3PL').toUpperCase();
    if (!['COMMERCIAL_3PL', 'INDEPENDENT_OWNER'].includes(rawType)) {
      return res.status(400).json({ detail: 'Invalid operator_type.' });
    }
    await db
      .update(users)
      .set({ fleetOperatorType: rawType })
      .where(eq(users.id, u.id));
    const driversCount = (await listDriversDb()).filter((d) => d.fleetPartnerId === u.id).length;
    return res.json({
      message: `Operating classification updated to ${rawType === 'INDEPENDENT_OWNER' ? 'Independent Owner-Driver' : 'Commercial 3PL Fleet'}.`,
      operator_type: rawType,
      needs_driver_kyc: rawType === 'INDEPENDENT_OWNER' && driversCount === 0,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to update operator type.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/my-fleet', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const [allVehicles, allDrivers] = await Promise.all([listVehiclesDb(), listDriversDb()]);
    const filteredVehicles = allVehicles.filter(
      (v) => u.role === 'superadmin' || v.fleetPartnerId === u.id
    );
    const vehMap = new Map(filteredVehicles.map((v) => [v.id, v]));
    const filteredDrivers = allDrivers.filter(
      (d) => u.role === 'superadmin' || d.fleetPartnerId === u.id
    );
    return res.json({
      operator_type: u.fleetOperatorType || 'COMMERCIAL_3PL',
      vehicles: filteredVehicles.map(formatVehicle),
      drivers: filteredDrivers.map((d) =>
        formatDriver(d, d.assignedVehicleId ? vehMap.get(d.assignedVehicleId)?.licensePlate : null)
      ),
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load fleet.';
    return res.status(500).json({ error: message });
  }
});

router.post('/vehicles', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    if (u.role !== 'fleet_partner' && u.role !== 'superadmin') {
      return res.status(403).json({ detail: 'Only Fleet Partners can register vehicles.' });
    }
    const p = req.body || {};
    const plate = String(p.license_plate || '').trim();
    const model = String(p.model_name || '').trim();
    const bluebook = String(p.bluebook_number || '').trim();
    const payloadKg = Number(p.payload_capacity_kg || 0);
    if (!plate || !model || !bluebook || !(payloadKg > 0)) {
      return res.status(400).json({
        detail: 'License plate, model name, bluebook number, and positive payload capacity are required.',
      });
    }
    const [inserted] = await db
      .insert(vehicles)
      .values({
        fleetPartnerId: u.id,
        category: String(p.category || 'MINI_TRUCK').toUpperCase(),
        modelName: model,
        licensePlate: plate.toUpperCase(),
        bluebookNumber: bluebook,
        bluebookPhotoUrl: p.bluebook_photo_url ? String(p.bluebook_photo_url) : null,
        payloadCapacityKg: payloadKg,
        volumeCapacityCft: Number(p.volume_capacity_cft || Math.round(payloadKg * 0.15)),
        isVerified: true,
        isAvailable: true,
        currentLat: 27.7172,
        currentLng: 85.324,
      })
      .returning();

    return res.json({
      message: 'Commercial vehicle registered with Bluebook profile.',
      vehicle: formatVehicle(inserted),
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to register vehicle.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/drivers', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    if (u.role !== 'fleet_partner' && u.role !== 'superadmin') {
      return res.status(403).json({ detail: 'Only Fleet Partners can register drivers.' });
    }
    const p = req.body || {};
    const fullName = String(p.full_name || '').trim();
    const phone = String(p.phone_number || '').trim();
    const licenseNo = String(p.license_number || '').trim();
    const citizenshipNo = String(p.citizenship_no || p.id_document_number || '').trim();
    const pin = String(p.login_pin || '1234').trim();

    if (!fullName || !phone || !licenseNo || !citizenshipNo) {
      return res.status(400).json({
        detail: 'Driver full name, phone, license number, and ID document number are required.',
      });
    }
    if (!/^[0-9]{4,6}$/.test(pin)) {
      return res.status(400).json({ detail: 'Driver PIN must be 4 to 6 numeric digits.' });
    }

    let assignedVehicleId: number | null = p.assigned_vehicle_id
      ? Number(p.assigned_vehicle_id)
      : null;

    if (assignedVehicleId) {
      const [veh] = await db
        .select()
        .from(vehicles)
        .where(eq(vehicles.id, assignedVehicleId))
        .limit(1);
      if (!veh || (u.role !== 'superadmin' && veh.fleetPartnerId !== u.id)) {
        return res.status(403).json({ detail: 'Invalid assigned vehicle for this fleet.' });
      }
    } else if (p.is_self_driver && p.vehicle_license_plate) {
      const [newVeh] = await db
        .insert(vehicles)
        .values({
          fleetPartnerId: u.id,
          category: String(p.vehicle_category || 'MINI_TRUCK').toUpperCase(),
          modelName: String(p.vehicle_model_name || 'Owner-Operator Commercial Cab'),
          licensePlate: String(p.vehicle_license_plate).toUpperCase(),
          bluebookNumber: String(p.bluebook_number || `BB-${Date.now()}`),
          bluebookPhotoUrl: p.bluebook_photo_url ? String(p.bluebook_photo_url) : null,
          payloadCapacityKg: Number(p.payload_capacity_kg || 1500),
          volumeCapacityCft: 220,
          isVerified: true,
          isAvailable: true,
          currentLat: 27.7172,
          currentLng: 85.324,
        })
        .returning();
      assignedVehicleId = newVeh.id;
    }

    const cats = Array.isArray(p.license_categories)
      ? p.license_categories.map(String)
      : [String(p.license_category || 'Category B')];

    const [inserted] = await db
      .insert(drivers)
      .values({
        fleetPartnerId: u.id,
        assignedVehicleId,
        fullName,
        phoneNumber: phone,
        licenseNumber: licenseNo,
        licenseCategory: String(p.license_category || cats.join(', ')),
        licenseCategories: cats,
        idDocumentType: String(p.id_document_type || 'CITIZENSHIP').toUpperCase(),
        citizenshipNo,
        idDocFrontUrl: p.id_doc_front_url || p.citizenship_photo_url || null,
        idDocBackUrl: p.id_doc_back_url || null,
        licensePhotoFrontUrl: p.license_photo_front_url || p.license_photo_url || null,
        licensePhotoBackUrl: p.license_photo_back_url || null,
        bloodGroup: p.blood_group ? String(p.blood_group) : 'O+',
        emergencyContactName: p.emergency_contact_name ? String(p.emergency_contact_name) : null,
        emergencyContactPhone: p.emergency_contact_phone ? String(p.emergency_contact_phone) : null,
        hasCleanTrafficRecord: p.has_clean_traffic_record !== false,
        isSelfDriver: Boolean(p.is_self_driver),
        loginPin: pin,
        kycStatus: 'VERIFIED',
        isStandby: Boolean(p.is_standby),
        isActive: true,
      })
      .returning();

    return res.json({
      message: `Driver KYC verified and PIN ${pin} generated!`,
      ...formatDriver(inserted),
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to register driver.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/drivers/:id/reset-pin', requireUser, async (req: AuthRequest, res) => {
  try {
    const driverId = Number(req.params.id);
    const newPin = String(req.body?.new_pin || '').trim();
    if (!/^[0-9]{4,6}$/.test(newPin)) {
      return res.status(400).json({ detail: 'PIN must be 4 to 6 numeric digits.' });
    }
    const [drv] = await db.select().from(drivers).where(eq(drivers.id, driverId)).limit(1);
    if (!drv) return res.status(404).json({ detail: 'Driver not found.' });
    if (req.user!.role !== 'superadmin' && drv.fleetPartnerId !== req.user!.id) {
      return res.status(403).json({ detail: 'Not authorized to reset this driver PIN.' });
    }
    await db.update(drivers).set({ loginPin: newPin }).where(eq(drivers.id, drv.id));
    await logSmsOutboxDb({
      recipientPhone: drv.phoneNumber,
      recipientRole: 'DRIVER',
      purpose: 'PARTNER_PIN_RESET',
      message: `Your KTM-WDC Cab Terminal PIN was updated by Fleet Ops.`,
      status: 'DISPATCHED',
    });
    return res.json({ message: `Driver PIN updated successfully for ${drv.fullName}.` });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to reset driver PIN.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/dispatch-orders', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const [orders, allDrivers, allVehicles, allOffers] = await Promise.all([
      listDispatchOrdersDb(),
      listDriversDb(),
      listVehiclesDb(),
      listCounterOffersDb(),
    ]);
    const driverMap = new Map(allDrivers.map((d) => [d.id, d]));
    const vehicleMap = new Map(allVehicles.map((v) => [v.id, v]));

    const filtered = orders.filter((o) => {
      if (u.role === 'superadmin') return true;
      if (u.role === 'commercial_client') return o.clientId === u.id;
      if (u.role === 'fleet_partner') return o.fleetPartnerId === u.id || o.status === 'REQUESTED';
      return false;
    });

    return res.json(
      filtered.map((o) => {
        const drv = o.driverId ? driverMap.get(o.driverId) : undefined;
        const veh = o.vehicleId ? vehicleMap.get(o.vehicleId) : undefined;
        const myOffer = allOffers.find(
          (c) => c.orderId === o.id && c.fleetPartnerId === u.id
        );
        return {
          ...formatOrder(o),
          driver_name: drv?.fullName ?? null,
          driver_phone: drv?.phoneNumber ?? null,
          vehicle_plate: veh?.licensePlate ?? null,
          my_counter_offer: myOffer
            ? {
                id: myOffer.id,
                proposed_fare_npr: myOffer.proposedFareNpr,
                status: myOffer.status,
              }
            : null,
        };
      })
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load dispatch orders.';
    return res.status(500).json({ error: message });
  }
});

router.post('/dispatch-orders/:id/accept', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    if (u.role !== 'fleet_partner' && u.role !== 'superadmin') {
      return res.status(403).json({ detail: 'Only Fleet Partners can accept dispatch orders.' });
    }
    const orderId = Number(req.params.id);
    const [order] = await db
      .select()
      .from(dispatchOrders)
      .where(eq(dispatchOrders.id, orderId))
      .limit(1);
    if (!order) return res.status(404).json({ detail: 'Dispatch order not found.' });
    if (order.status !== 'REQUESTED') {
      return res.status(409).json({ detail: 'Dispatch order has already been claimed.' });
    }

    const reqVehId = Number(req.query.vehicle_id ?? req.body?.vehicle_id ?? 0);
    const reqDrvId = Number(req.query.driver_id ?? req.body?.driver_id ?? 0);

    const [allVehicles, allDrivers] = await Promise.all([listVehiclesDb(), listDriversDb()]);
    const partnerVehicles = allVehicles.filter(
      (v) => u.role === 'superadmin' || v.fleetPartnerId === u.id
    );
    const partnerDrivers = allDrivers.filter(
      (d) => (u.role === 'superadmin' || d.fleetPartnerId === u.id) && d.isActive
    );

    const chosenVehicle = reqVehId
      ? partnerVehicles.find((v) => v.id === reqVehId)
      : partnerVehicles.find((v) => v.isAvailable) || partnerVehicles[0];
    if (reqVehId && !chosenVehicle) {
      return res.status(403).json({ detail: 'Selected vehicle does not belong to your fleet.' });
    }

    const chosenDriver = reqDrvId
      ? partnerDrivers.find((d) => d.id === reqDrvId)
      : partnerDrivers.find((d) => d.assignedVehicleId === chosenVehicle?.id) || partnerDrivers[0];
    if (reqDrvId && !chosenDriver) {
      return res.status(403).json({ detail: 'Selected driver does not belong to your fleet.' });
    }

    const otp = order.deliveryOtp || String(Math.floor(1000 + Math.random() * 9000));
    await db
      .update(dispatchOrders)
      .set({
        fleetPartnerId: chosenVehicle?.fleetPartnerId || u.id,
        vehicleId: chosenVehicle?.id ?? null,
        driverId: chosenDriver?.id ?? null,
        status: 'ACCEPTED',
        deliveryOtp: otp,
      })
      .where(eq(dispatchOrders.id, order.id));

    await createNotificationDb({
      userId: order.clientId,
      eventType: 'FREIGHT_ORDER_ACCEPTED',
      title: `Fleet Assigned to #FRT-${order.id}`,
      message: `${u.companyName || u.fullName} claimed your shipment. Vehicle: ${chosenVehicle?.licensePlate || 'Assigned'}. Delivery OTP: ${otp}.`,
      relatedType: 'dispatch_order',
      relatedId: order.id,
    });

    return res.json({
      message: `Dispatch order #FRT-${order.id} accepted and locked for transit.`,
      order_id: order.id,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to accept order.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/dispatch-orders/:id/counter-offer', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    if (u.role !== 'fleet_partner' && u.role !== 'superadmin') {
      return res.status(403).json({ detail: 'Only Fleet Partners can submit counter-offers.' });
    }
    const orderId = Number(req.params.id);
    const offeredFare = Number(req.body?.offered_fare_npr || req.body?.proposed_fare_npr || 0);
    if (!(offeredFare > 0)) {
      return res.status(400).json({ detail: 'Offered fare must be greater than zero.' });
    }
    const [order] = await db
      .select()
      .from(dispatchOrders)
      .where(eq(dispatchOrders.id, orderId))
      .limit(1);
    if (!order || order.status !== 'REQUESTED') {
      return res.status(404).json({ detail: 'Open dispatch order not found.' });
    }

    const [offer] = await db
      .insert(dispatchCounterOffers)
      .values({
        orderId: order.id,
        fleetPartnerId: u.id,
        driverId: null,
        proposedFareNpr: offeredFare,
        notes: req.body?.counter_note ? String(req.body.counter_note) : null,
        status: 'PENDING',
      })
      .returning();

    await createNotificationDb({
      userId: order.clientId,
      eventType: 'FREIGHT_COUNTER_OFFER',
      title: `Counter-Offer Received on #FRT-${order.id}`,
      message: `${u.companyName || u.fullName} proposed Rs. ${offeredFare.toLocaleString()} for your cargo haul.`,
      relatedType: 'dispatch_order',
      relatedId: order.id,
    });

    return res.json({
      message: `Counter-offer of Rs. ${offeredFare.toLocaleString()} submitted to client!`,
      counter_offer: offer,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to submit counter-offer.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/dispatch-orders/:id/status', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const orderId = Number(req.params.id);
    const nextStatus = String(
      req.query.status_str ?? req.body?.status ?? ''
    )
      .trim()
      .toUpperCase();
    if (!['ACCEPTED', 'IN_TRANSIT', 'DELIVERED', 'COMPLETED', 'CANCELLED'].includes(nextStatus)) {
      return res.status(400).json({ detail: 'Invalid dispatch status transition.' });
    }
    const [order] = await db
      .select()
      .from(dispatchOrders)
      .where(eq(dispatchOrders.id, orderId))
      .limit(1);
    if (!order) return res.status(404).json({ detail: 'Dispatch order not found.' });
    if (u.role !== 'superadmin' && order.fleetPartnerId !== u.id) {
      return res.status(403).json({ detail: 'Not authorized to update this dispatch order.' });
    }

    const finalStatus = nextStatus === 'COMPLETED' ? 'DELIVERED' : nextStatus;
    await db
      .update(dispatchOrders)
      .set({
        status: finalStatus,
        ...(finalStatus === 'DELIVERED' ? { completedAt: new Date() } : {}),
      })
      .where(eq(dispatchOrders.id, order.id));

    if (order.vehicleId) {
      const avail = finalStatus === 'DELIVERED' || finalStatus === 'CANCELLED';
      await db
        .update(vehicles)
        .set({ isAvailable: avail })
        .where(eq(vehicles.id, order.vehicleId));
    }

    const partnerVehicles = (await listVehiclesDb())
      .filter((v) => u.role === 'superadmin' || v.fleetPartnerId === u.id)
      .map(formatVehicle);

    return res.json({
      message: `Dispatch order #FRT-${order.id} updated to ${finalStatus}.`,
      vehicles: partnerVehicles,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to update status.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/orders/:id/reassign', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const orderId = Number(req.params.id);
    const { new_vehicle_id, new_driver_id, breakdown_reason } = req.body || {};
    const newVehId = Number(new_vehicle_id || 0);
    const newDrvId = Number(new_driver_id || 0);
    const reason = String(breakdown_reason || '').trim();

    if (!newVehId || !newDrvId || reason.length < 5) {
      return res.status(400).json({
        detail: 'Rescue vehicle, rescue driver, and breakdown reason (min 5 chars) are required.',
      });
    }

    const [order] = await db
      .select()
      .from(dispatchOrders)
      .where(eq(dispatchOrders.id, orderId))
      .limit(1);
    if (!order) return res.status(404).json({ detail: 'Dispatch order not found.' });
    if (u.role !== 'superadmin' && order.fleetPartnerId !== u.id) {
      return res.status(403).json({ detail: 'Not authorized to reassign this order.' });
    }

    const [newVeh] = await db.select().from(vehicles).where(eq(vehicles.id, newVehId)).limit(1);
    const [newDrv] = await db.select().from(drivers).where(eq(drivers.id, newDrvId)).limit(1);
    if (!newVeh || (u.role !== 'superadmin' && newVeh.fleetPartnerId !== u.id)) {
      return res.status(403).json({ detail: 'Invalid rescue vehicle.' });
    }
    if (!newDrv || (u.role !== 'superadmin' && newDrv.fleetPartnerId !== u.id)) {
      return res.status(403).json({ detail: 'Invalid rescue driver.' });
    }

    if (order.vehicleId && order.vehicleId !== newVeh.id) {
      await db
        .update(vehicles)
        .set({ isAvailable: false })
        .where(eq(vehicles.id, order.vehicleId));
    }
    await db
      .update(vehicles)
      .set({ isAvailable: false })
      .where(eq(vehicles.id, newVeh.id));

    await db
      .update(dispatchOrders)
      .set({
        vehicleId: newVeh.id,
        driverId: newDrv.id,
        reassignmentReason: reason,
        status: order.status === 'REQUESTED' ? 'ACCEPTED' : order.status,
      })
      .where(eq(dispatchOrders.id, order.id));

    await createNotificationDb({
      userId: order.clientId,
      eventType: 'FREIGHT_RESCUE_REASSIGNED',
      title: `Emergency Rescue Crew Assigned (#FRT-${order.id})`,
      message: `Rescue cab ${newVeh.licensePlate} (${newDrv.fullName}) dispatched due to: ${reason}.`,
      relatedType: 'dispatch_order',
      relatedId: order.id,
    });

    return res.json({
      message: `Rescue crew (${newVeh.licensePlate} • ${newDrv.fullName}) dispatched!`,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Rescue reassignment failed.';
    return res.status(500).json({ detail: message });
  }
});

// =========================================================================
// 5. EARNINGS, COMMISSION SETTLEMENT & TELEMETRY
// =========================================================================
router.get('/earnings', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const allOrders = await listDispatchOrdersDb();
    const orders = allOrders.filter(
      (o) =>
        (u.role === 'superadmin' || o.fleetPartnerId === u.id) &&
        o.status !== 'CANCELLED' &&
        o.status !== 'REQUESTED'
    );

    let totalGross = 0;
    let totalCommission = 0;
    let commissionSettled = 0;
    let commissionDue = 0;

    const settlements = orders.map((o) => {
      const f = formatOrder(o);
      totalGross += f.base_freight_tariff;
      totalCommission += f.kwdc_margin_amount;
      if (o.commissionSettled) commissionSettled += f.kwdc_margin_amount;
      else commissionDue += f.kwdc_margin_amount;
      return {
        order_id: o.id,
        period: `${o.createdAt.toISOString().slice(0, 10)} (#FRT-${o.id})`,
        trips: 1,
        gross_fare: f.base_freight_tariff,
        platform_fee: f.kwdc_margin_amount,
        net_payout: f.net_retained_npr,
        payout_method: 'ConnectIPS / Bank Transfer',
        status: o.commissionSettled ? 'SETTLED' : 'PROCESSING',
      };
    });

    const round2 = (n: number) => Math.round(n * 100) / 100;
    return res.json({
      total_trips: orders.length,
      total_gross_npr: round2(totalGross),
      gross_earnings_npr: round2(totalGross),
      commission_due_to_kwdc_npr: round2(commissionDue),
      kwdc_platform_fee_npr: round2(totalCommission),
      commission_settled_npr: round2(commissionSettled),
      net_fleet_earnings_npr: round2(totalGross - totalCommission),
      settlements,
      orders: orders.map(formatOrder),
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load earnings.';
    return res.status(500).json({ error: message });
  }
});

router.post('/commission/settle', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const allOrders = await listDispatchOrdersDb();
    const unpaid = allOrders.filter(
      (o) =>
        (u.role === 'superadmin' || o.fleetPartnerId === u.id) &&
        !o.commissionSettled &&
        o.status !== 'CANCELLED' &&
        o.status !== 'REQUESTED'
    );
    for (const o of unpaid) {
      await db
        .update(dispatchOrders)
        .set({ commissionSettled: true })
        .where(eq(dispatchOrders.id, o.id));
    }
    return res.json({
      message:
        unpaid.length > 0
          ? `Settled KTM-WDC platform commission across ${unpaid.length} freight trip(s).`
          : 'All freight commission balances are already settled.',
      settled_count: unpaid.length,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to settle commission.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/telemetry/ping', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const vehicleId = Number(req.query.vehicle_id ?? req.body?.vehicle_id ?? 0);
    const orderId = Number(req.query.order_id ?? req.body?.order_id ?? 0);
    const lat = Number(req.query.latitude ?? req.body?.latitude ?? req.body?.lat);
    const lng = Number(req.query.longitude ?? req.body?.longitude ?? req.body?.lng);
    if (Number.isNaN(lat) || Number.isNaN(lng) || lat < -90 || lat > 90 || lng < -180 || lng > 180) {
      return res.status(400).json({ detail: 'Valid latitude and longitude coordinates are required.' });
    }
    if (vehicleId > 0) {
      const [veh] = await db.select().from(vehicles).where(eq(vehicles.id, vehicleId)).limit(1);
      if (veh && (u.role === 'superadmin' || veh.fleetPartnerId === u.id)) {
        await db
          .update(vehicles)
          .set({ currentLat: lat, currentLng: lng })
          .where(eq(vehicles.id, veh.id));
      }
    }
    if (orderId > 0) {
      const [ord] = await db
        .select()
        .from(dispatchOrders)
        .where(eq(dispatchOrders.id, orderId))
        .limit(1);
      if (ord && (u.role === 'superadmin' || ord.fleetPartnerId === u.id)) {
        await db
          .update(dispatchOrders)
          .set({ liveLat: lat, liveLng: lng })
          .where(eq(dispatchOrders.id, ord.id));
      }
    }
    return res.json({ status: 'OK', vehicle_id: vehicleId || null, lat, lng });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Telemetry ping failed.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/telemetry/live', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const [allVehicles, allOrders] = await Promise.all([listVehiclesDb(), listDispatchOrdersDb()]);
    const visibleVehicles = allVehicles.filter(
      (v) => u.role === 'superadmin' || v.fleetPartnerId === u.id
    );
    const visibleOrders = allOrders.filter(
      (o) =>
        u.role === 'superadmin' ||
        o.fleetPartnerId === u.id ||
        o.clientId === u.id
    );
    return res.json({
      vehicles: visibleVehicles.map(formatVehicle),
      active_orders: visibleOrders
        .filter((o) => o.status === 'IN_TRANSIT' || o.status === 'ACCEPTED')
        .map(formatOrder),
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load live telemetry.';
    return res.status(500).json({ detail: message });
  }
});

export default router;
