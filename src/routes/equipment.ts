import { Router, type NextFunction, type Request, type Response } from 'express';
import { eq } from 'drizzle-orm';
import jwt from 'jsonwebtoken';
import { config } from '../config.js';
import { db } from '../db/index.js';
import {
  equipmentListings,
  equipmentOperators,
  equipmentRentals,
  users,
} from '../db/schema.js';
import { ensureDatabaseSeeded } from '../db/seed.js';
import {
  createNotificationDb,
  getPlatformConfigDb,
  listAllUsersDb,
  listEquipmentListingsDb,
  listEquipmentOperatorsDb,
  listEquipmentRentalsDb,
  logSmsOutboxDb,
} from '../db/queries.js';
import { findUserByIdDb } from '../db/users.js';
import { requireUser, type AuthRequest } from '../middleware/auth.js';

const router = Router();

type EquipmentRow = typeof equipmentListings.$inferSelect;
type OperatorRow = typeof equipmentOperators.$inferSelect;

interface OperatorAuthRequest extends Request {
  operator?: OperatorRow;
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

function createOperatorAccessToken(op: OperatorRow): string {
  return jwt.sign(
    {
      token_scope: 'EQUIPMENT_OPERATOR',
      operator_id: op.id,
      owner_id: op.ownerId,
      phone_number: op.phoneNumber,
    },
    config.SECRET_KEY,
    { expiresIn: '24h' }
  );
}

async function requireEquipmentOperator(
  req: OperatorAuthRequest,
  res: Response,
  next: NextFunction
) {
  const authHeader = req.headers.authorization;
  let token: string | null = null;
  if (authHeader && authHeader.toLowerCase().startsWith('bearer ')) {
    const candidate = authHeader.slice(7).trim();
    if (candidate && candidate !== 'null' && candidate !== 'undefined') token = candidate;
  }
  if (!token) {
    return res.status(401).json({ detail: 'Equipment operator terminal authentication required.' });
  }
  try {
    const payload = jwt.verify(token, config.SECRET_KEY) as {
      token_scope?: string;
      operator_id?: number;
    };
    if (
      payload?.token_scope !== 'EQUIPMENT_OPERATOR' ||
      !Number.isInteger(Number(payload.operator_id))
    ) {
      return res.status(401).json({ detail: 'Invalid equipment operator token scope.' });
    }
    await ensureDatabaseSeeded();
    const [op] = await db
      .select()
      .from(equipmentOperators)
      .where(eq(equipmentOperators.id, Number(payload.operator_id)))
      .limit(1);
    if (!op || !op.isActive) {
      return res.status(401).json({ detail: 'Equipment operator inactive or not found.' });
    }
    req.operator = op;
    next();
  } catch {
    return res.status(401).json({ detail: 'Operator session expired or invalid token.' });
  }
}

function isEquipmentOwnerOrAdmin(role: string): boolean {
  return role === 'equipment_owner' || role === 'superadmin';
}

function formatEquipment(e: EquipmentRow) {
  return {
    id: e.id,
    owner_id: e.ownerId,
    equipment_type: e.equipmentType,
    model_name: e.modelName,
    capacity_ton: e.capacityTon,
    registration_no: e.registrationNo,
    location_city: e.locationCity,
    hourly_rate_npr: e.hourlyRateNpr,
    daily_rate_npr: e.dailyRateNpr,
    monthly_rate_npr: e.monthlyRateNpr,
    operator_included: e.operatorIncluded,
    photo_url: e.photoUrl,
    is_approved: e.isApproved,
    is_available: e.isAvailable,
    created_at: e.createdAt.toISOString(),
  };
}

// =========================================================================
// 1. PUBLIC CATALOG
// =========================================================================
router.get('/catalog', async (_req, res) => {
  try {
    const all = await listEquipmentListingsDb();
    const approved = all.filter((e) => e.isApproved && e.isAvailable);
    return res.json(approved.map(formatEquipment));
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load equipment catalog.';
    return res.status(500).json({ detail: message });
  }
});

// =========================================================================
// 2. EQUIPMENT OWNER FLEET & MANAGEMENT
// =========================================================================
router.get('/my-fleet', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    if (!isEquipmentOwnerOrAdmin(u.role)) {
      return res.status(403).json({ detail: 'Equipment Owner or SuperAdmin role required.' });
    }
    const [allEq, allOps, allJobs] = await Promise.all([
      listEquipmentListingsDb(),
      listEquipmentOperatorsDb(),
      listEquipmentRentalsDb(),
    ]);

    const myEq = allEq.filter((e) => u.role === 'superadmin' || e.ownerId === u.id);
    const eqMap = new Map(allEq.map((e) => [e.id, e]));
    const myEqIds = new Set(myEq.map((e) => e.id));

    const myOps = allOps.filter((o) => u.role === 'superadmin' || o.ownerId === u.id);
    const opMap = new Map(allOps.map((o) => [o.id, o]));

    const myJobs = allJobs.filter((j) => u.role === 'superadmin' || myEqIds.has(j.equipmentId));

    const activeJobsCount = myJobs.filter((j) =>
      ['CONFIRMED', 'IN_PROGRESS'].includes(j.status.toUpperCase())
    ).length;
    const grossRev = myJobs
      .filter((j) => j.status.toUpperCase() !== 'CANCELLED')
      .reduce((sum, j) => sum + Number(j.totalCostNpr || 0), 0);
    const unpaidCommission = myJobs
      .filter((j) => j.status.toUpperCase() !== 'CANCELLED' && !j.commissionSettled)
      .reduce((sum, j) => sum + Number(j.kwdcMarginNpr || 0), 0);
    const totalCommission = myJobs
      .filter((j) => j.status.toUpperCase() !== 'CANCELLED')
      .reduce((sum, j) => sum + Number(j.kwdcMarginNpr || 0), 0);
    const netPayout = Math.round((grossRev - totalCommission) * 100) / 100;

    return res.json({
      operator_type: u.equipmentOperatorType || 'COMMERCIAL_FLEET',
      summary: {
        total_units: myEq.length,
        active_jobs: activeJobsCount,
        commission_due_to_kwdc_npr: Math.round(unpaidCommission * 100) / 100,
        platform_fee_npr: Math.round(totalCommission * 100) / 100,
        gross_revenue_npr: Math.round(grossRev * 100) / 100,
        net_payout_npr: netPayout,
      },
      equipment: myEq.map(formatEquipment),
      operators: myOps.map((o) => ({
        id: o.id,
        full_name: o.fullName,
        phone_number: o.phoneNumber,
        certification_no: o.certificationNo,
        login_pin: o.loginPin,
        assigned_equipment_id: o.assignedEquipmentId,
        assigned_equipment_name: o.assignedEquipmentId
          ? eqMap.get(o.assignedEquipmentId)?.modelName || 'Assigned Unit'
          : 'Standby',
      })),
      jobs: myJobs.map((j) => {
        const eqItem = eqMap.get(j.equipmentId);
        const op = j.operatorId ? opMap.get(j.operatorId) : undefined;
        return {
          id: j.id,
          job_ref: j.jobRef,
          equipment_id: j.equipmentId,
          equipment_model: eqItem?.modelName || 'Machinery',
          equipment_type: eqItem?.equipmentType || 'EQUIPMENT',
          site_address: j.siteAddress,
          operator_id: j.operatorId,
          operator_name: op?.fullName || null,
          duration_units: j.durationUnits,
          duration_type: j.durationType,
          base_cost_npr: j.baseCostNpr,
          total_cost_npr: j.totalCostNpr,
          kwdc_margin_npr: j.kwdcMarginNpr,
          commission_settled: j.commissionSettled,
          status: j.status,
          created_at: j.createdAt.toISOString(),
        };
      }),
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load equipment fleet.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/register', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    if (!isEquipmentOwnerOrAdmin(u.role)) {
      return res.status(403).json({ detail: 'Equipment Owner or SuperAdmin role required.' });
    }
    const p = req.body || {};
    const eqType = String(p.equipment_type || 'FORKLIFT').trim().toUpperCase();
    const modelName = String(p.model_name || '').trim();
    const capacityTon = Number(p.capacity_ton || 3.0);
    const hourlyRate = Number(p.hourly_rate_npr || 1500);
    const dailyRate = Number(p.daily_rate_npr || 8500);
    const monthlyRate = Number(p.monthly_rate_npr || 165000);
    if (!modelName || !(capacityTon > 0) || !(dailyRate > 0)) {
      return res.status(400).json({
        detail: 'Model name, positive tonnage capacity, and daily rental rate are required.',
      });
    }
    const regNo =
      String(p.registration_no || '').trim() || `EQ-KTM-${Math.floor(1000 + Math.random() * 9000)}`;

    const [created] = await db
      .insert(equipmentListings)
      .values({
        ownerId: u.id,
        equipmentType: eqType,
        modelName,
        capacityTon,
        registrationNo: regNo.toUpperCase(),
        locationCity: String(p.location_city || 'Kathmandu').trim(),
        hourlyRateNpr: hourlyRate > 0 ? hourlyRate : Math.round(dailyRate / 6),
        dailyRateNpr: dailyRate,
        monthlyRateNpr: monthlyRate > 0 ? monthlyRate : dailyRate * 22,
        operatorIncluded: p.operator_included !== false,
        photoUrl: p.photo_url ? String(p.photo_url).trim() : null,
        isApproved: false,
        isAvailable: true,
      })
      .returning();

    const allUsers = await listAllUsersDb();
    for (const adm of allUsers.filter((x) => x.role === 'superadmin')) {
      await createNotificationDb({
        userId: adm.id,
        eventType: 'EQUIPMENT_APPROVAL_PENDING',
        title: `Heavy Machinery Audit Required: ${modelName}`,
        message: `${u.fullName} registered ${eqType} (${capacityTon}T) in ${created.locationCity}.`,
        relatedType: 'equipment',
        relatedId: created.id,
      });
    }

    return res.json({
      message: `${modelName} submitted for KTM-WDC safety audit and marketplace listing.`,
      equipment: formatEquipment(created),
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to register equipment.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/operator-type', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    if (!isEquipmentOwnerOrAdmin(u.role)) {
      return res.status(403).json({ detail: 'Equipment Owner or SuperAdmin role required.' });
    }
    const rawType = String(req.body?.operator_type || 'COMMERCIAL_FLEET').toUpperCase();
    if (!['COMMERCIAL_FLEET', 'INDEPENDENT_OPERATOR'].includes(rawType)) {
      return res.status(400).json({ detail: 'Invalid equipment operator_type.' });
    }
    await db
      .update(users)
      .set({ equipmentOperatorType: rawType })
      .where(eq(users.id, u.id));
    return res.json({
      message: `Equipment mode set to ${rawType === 'INDEPENDENT_OPERATOR' ? 'Independent Owner-Operator' : 'Commercial Rental Fleet'}.`,
      operator_type: rawType,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to update operator mode.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/commission/settle', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    if (!isEquipmentOwnerOrAdmin(u.role)) {
      return res.status(403).json({ detail: 'Equipment Owner or SuperAdmin role required.' });
    }
    const [allEq, allJobs] = await Promise.all([
      listEquipmentListingsDb(),
      listEquipmentRentalsDb(),
    ]);
    const myEqIds = new Set(
      allEq.filter((e) => u.role === 'superadmin' || e.ownerId === u.id).map((e) => e.id)
    );
    let settledCount = 0;
    let settledAmount = 0;
    for (const j of allJobs) {
      if (myEqIds.has(j.equipmentId) && !j.commissionSettled && j.status !== 'CANCELLED') {
        await db
          .update(equipmentRentals)
          .set({ commissionSettled: true })
          .where(eq(equipmentRentals.id, j.id));
        settledCount++;
        settledAmount += Number(j.kwdcMarginNpr || 0);
      }
    }
    return res.json({
      message:
        settledCount > 0
          ? `Settled Rs. ${Math.round(settledAmount).toLocaleString()} KTM-WDC commission across ${settledCount} job(s).`
          : 'All machinery commission dues are already settled.',
      settled_count: settledCount,
      settled_amount_npr: Math.round(settledAmount * 100) / 100,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to settle commission.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/operators', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    if (!isEquipmentOwnerOrAdmin(u.role)) {
      return res.status(403).json({ detail: 'Equipment Owner or SuperAdmin role required.' });
    }
    const p = req.body || {};
    const fullName = String(p.full_name || '').trim();
    const phone = String(p.phone_number || '').trim();
    const pin = String(p.login_pin || '1234').trim();
    if (!fullName || !phone) {
      return res.status(400).json({ detail: 'Operator full_name and phone_number are required.' });
    }
    if (!/^[0-9]{4,6}$/.test(pin)) {
      return res.status(400).json({ detail: 'Operator PIN must be 4 to 6 numeric digits.' });
    }

    let assignedId: number | null = p.assigned_equipment_id ? Number(p.assigned_equipment_id) : null;
    if (assignedId) {
      const [eqRow] = await db
        .select()
        .from(equipmentListings)
        .where(eq(equipmentListings.id, assignedId))
        .limit(1);
      if (!eqRow || (u.role !== 'superadmin' && eqRow.ownerId !== u.id)) {
        return res.status(403).json({ detail: 'Invalid assigned equipment ownership.' });
      }
    }

    const [created] = await db
      .insert(equipmentOperators)
      .values({
        ownerId: u.id,
        assignedEquipmentId: assignedId,
        fullName,
        phoneNumber: phone,
        certificationNo: String(p.certification_no || 'HEAVY-OP-VERIFIED').trim(),
        loginPin: pin,
        isActive: true,
      })
      .returning();

    return res.json({
      message: `Equipment operator ${fullName} activated with PIN ${pin}.`,
      operator: {
        id: created.id,
        full_name: created.fullName,
        phone_number: created.phoneNumber,
        certification_no: created.certificationNo,
        login_pin: created.loginPin,
        assigned_equipment_id: created.assignedEquipmentId,
      },
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to register operator.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/operators/:id/reset-pin', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const opId = Number(req.params.id);
    const newPin = String(req.body?.new_pin || '').trim();
    if (!/^[0-9]{4,6}$/.test(newPin)) {
      return res.status(400).json({ detail: 'PIN must be 4 to 6 numeric digits.' });
    }
    const [op] = await db
      .select()
      .from(equipmentOperators)
      .where(eq(equipmentOperators.id, opId))
      .limit(1);
    if (!op) return res.status(404).json({ detail: 'Equipment operator not found.' });
    if (u.role !== 'superadmin' && op.ownerId !== u.id) {
      return res.status(403).json({ detail: 'Not authorized to reset this operator PIN.' });
    }
    await db
      .update(equipmentOperators)
      .set({ loginPin: newPin })
      .where(eq(equipmentOperators.id, op.id));
    await logSmsOutboxDb({
      recipientPhone: op.phoneNumber,
      recipientRole: 'EQUIPMENT_OPERATOR',
      purpose: 'EQUIPMENT_OPERATOR_PIN_RESET',
      message: `Your KTM-WDC Equipment Operator Terminal PIN was updated by Fleet Ops.`,
      status: 'DISPATCHED',
    });
    return res.json({ message: `Operator PIN updated for ${op.fullName}.` });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to reset operator PIN.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/jobs/:id/assign-operator', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const jobId = Number(req.params.id);
    const opId = Number(req.body?.operator_id || 0);
    const [job] = await db
      .select()
      .from(equipmentRentals)
      .where(eq(equipmentRentals.id, jobId))
      .limit(1);
    if (!job) return res.status(404).json({ detail: 'Rental job not found.' });
    const [eqRow] = await db
      .select()
      .from(equipmentListings)
      .where(eq(equipmentListings.id, job.equipmentId))
      .limit(1);
    if (!eqRow || (u.role !== 'superadmin' && eqRow.ownerId !== u.id)) {
      return res.status(403).json({ detail: 'Not authorized to manage this equipment job.' });
    }
    const [op] = await db
      .select()
      .from(equipmentOperators)
      .where(eq(equipmentOperators.id, opId))
      .limit(1);
    if (!op || (u.role !== 'superadmin' && op.ownerId !== u.id)) {
      return res.status(403).json({ detail: 'Invalid operator for this equipment fleet.' });
    }
    await db
      .update(equipmentRentals)
      .set({ operatorId: op.id })
      .where(eq(equipmentRentals.id, job.id));
    return res.json({ message: `Assigned operator ${op.fullName} to ${job.jobRef}.` });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to assign operator.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/jobs/:id/status', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const jobId = Number(req.params.id);
    const nextStatus = String(
      req.query.status_str || req.body?.status || 'IN_PROGRESS'
    ).toUpperCase();
    if (!['CONFIRMED', 'IN_PROGRESS', 'COMPLETED', 'CANCELLED'].includes(nextStatus)) {
      return res.status(400).json({ detail: 'Invalid equipment job status.' });
    }
    const [job] = await db
      .select()
      .from(equipmentRentals)
      .where(eq(equipmentRentals.id, jobId))
      .limit(1);
    if (!job) return res.status(404).json({ detail: 'Rental job not found.' });
    const [eqRow] = await db
      .select()
      .from(equipmentListings)
      .where(eq(equipmentListings.id, job.equipmentId))
      .limit(1);
    if (!eqRow || (u.role !== 'superadmin' && eqRow.ownerId !== u.id)) {
      return res.status(403).json({ detail: 'Not authorized to update this rental job.' });
    }

    await db
      .update(equipmentRentals)
      .set({ status: nextStatus })
      .where(eq(equipmentRentals.id, job.id));

    await db
      .update(equipmentListings)
      .set({ isAvailable: nextStatus === 'COMPLETED' || nextStatus === 'CANCELLED' })
      .where(eq(equipmentListings.id, eqRow.id));

    await createNotificationDb({
      userId: job.clientId,
      eventType: 'EQUIPMENT_JOB_STATUS',
      title: `Machinery Rental ${job.jobRef}: ${nextStatus}`,
      message: `${eqRow.modelName} at ${job.siteAddress} updated to ${nextStatus}.`,
      relatedType: 'equipment_rental',
      relatedId: job.id,
    });

    return res.json({ message: `Job ${job.jobRef} marked ${nextStatus}.`, status: nextStatus });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to update job status.';
    return res.status(500).json({ detail: message });
  }
});

// =========================================================================
// 3. EQUIPMENT OPERATOR PIN TERMINAL (/api/equipment/operator/*)
// =========================================================================
router.post('/operator/login', async (req, res) => {
  try {
    await ensureDatabaseSeeded();
    const rawPhone = String(req.body?.phone_number || '').trim();
    const rawPin = String(req.body?.pin || '').trim();
    if (!rawPhone || !rawPin) {
      return res.status(400).json({ detail: 'Phone number and 4-6 digit PIN are required.' });
    }
    const allOps = await listEquipmentOperatorsDb();
    const matched = allOps.find((o) => phonesMatch(o.phoneNumber, rawPhone));
    if (!matched || !matched.isActive || matched.loginPin !== rawPin) {
      return res.status(401).json({ detail: 'Invalid operator mobile number or PIN.' });
    }
    const accessToken = createOperatorAccessToken(matched);
    return res.json({
      access_token: accessToken,
      token_type: 'bearer',
      operator: {
        id: matched.id,
        full_name: matched.fullName,
        phone_number: matched.phoneNumber,
        certification_no: matched.certificationNo,
        assigned_equipment_id: matched.assignedEquipmentId,
      },
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Operator login failed.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/operator/forgot-pin', async (req, res) => {
  try {
    await ensureDatabaseSeeded();
    const rawPhone = String(req.body?.phone_number || '').trim();
    if (!rawPhone) {
      return res.status(400).json({ detail: 'Registered mobile number is required.' });
    }
    const allOps = await listEquipmentOperatorsDb();
    const matched = allOps.find((o) => phonesMatch(o.phoneNumber, rawPhone) && o.isActive);
    if (!matched) {
      return res.status(404).json({ detail: 'No active operator found with this mobile number.' });
    }
    const otpCode = String(Math.floor(100000 + Math.random() * 900000));
    await db
      .update(equipmentOperators)
      .set({
        pinOtpCode: otpCode,
        pinOtpExpiresAt: Date.now() + 15 * 60_000,
      })
      .where(eq(equipmentOperators.id, matched.id));

    await logSmsOutboxDb({
      recipientPhone: matched.phoneNumber,
      recipientRole: 'EQUIPMENT_OPERATOR',
      purpose: 'OPERATOR_PIN_RESET_OTP',
      message: `KTM-WDC Equipment Operator OTP: ${otpCode}. Valid for 15 minutes.`,
      status: 'DISPATCHED',
    });

    return res.json({
      message: `6-digit PIN reset OTP sent to ${matched.phoneNumber}.`,
      phone_number: matched.phoneNumber,
      ...(config.ALLOW_DEMO_SHORTCUTS ? { debug_otp: otpCode } : {}),
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to send operator OTP.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/operator/reset-pin-otp', async (req, res) => {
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
    const allOps = await listEquipmentOperatorsDb();
    const matched = allOps.find((o) => phonesMatch(o.phoneNumber, rawPhone) && o.isActive);
    if (!matched) return res.status(404).json({ detail: 'Operator record not found.' });
    if (!matched.pinOtpCode || matched.pinOtpCode !== otp) {
      return res.status(400).json({ detail: 'Invalid OTP code.' });
    }
    if (!matched.pinOtpExpiresAt || matched.pinOtpExpiresAt < Date.now()) {
      return res.status(400).json({ detail: 'OTP code expired. Request a new code.' });
    }

    await db
      .update(equipmentOperators)
      .set({ loginPin: newPin, pinOtpCode: null, pinOtpExpiresAt: null })
      .where(eq(equipmentOperators.id, matched.id));

    return res.json({ message: 'Equipment Operator Terminal PIN updated successfully.' });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to reset operator PIN.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/operator/active-job', requireEquipmentOperator, async (req: OperatorAuthRequest, res) => {
  try {
    const op = req.operator!;
    const [owner, allEq, allJobs] = await Promise.all([
      findUserByIdDb(op.ownerId),
      listEquipmentListingsDb(),
      listEquipmentRentalsDb(),
    ]);
    const eqMap = new Map(allEq.map((e) => [e.id, e]));
    const mode = owner?.equipmentOperatorType || 'COMMERCIAL_FLEET';

    const formatOpJob = (j: typeof allJobs[number]) => ({
      id: j.id,
      job_ref: j.jobRef,
      status: j.status,
      base_cost_npr: j.baseCostNpr,
      equipment_model: eqMap.get(j.equipmentId)?.modelName || 'Heavy Machinery',
      site_address: j.siteAddress,
      duration_units: j.durationUnits,
      duration_type: j.durationType,
    });

    const assigned = allJobs
      .filter(
        (j) =>
          (j.operatorId === op.id ||
            (op.assignedEquipmentId &&
              j.equipmentId === op.assignedEquipmentId &&
              !j.operatorId)) &&
          !['COMPLETED', 'CANCELLED'].includes(j.status.toUpperCase())
      )
      .map(formatOpJob);

    const openJobs =
      mode === 'INDEPENDENT_OPERATOR'
        ? allJobs
            .filter(
              (j) =>
                !j.operatorId &&
                eqMap.get(j.equipmentId)?.ownerId === op.ownerId &&
                j.status.toUpperCase() === 'CONFIRMED'
            )
            .map(formatOpJob)
        : [];

    return res.json({
      operator_mode: mode,
      assigned_jobs: assigned,
      open_jobs: openJobs,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load operator jobs.';
    return res.status(500).json({ detail: message });
  }
});

router.post(
  '/operator/jobs/:id/status',
  requireEquipmentOperator,
  async (req: OperatorAuthRequest, res) => {
    try {
      const op = req.operator!;
      const jobId = Number(req.params.id);
      const nextStatus = String(
        req.query.status_str || req.body?.status || 'IN_PROGRESS'
      ).toUpperCase();
      if (!['IN_PROGRESS', 'COMPLETED'].includes(nextStatus)) {
        return res.status(400).json({ detail: 'Invalid operator status transition.' });
      }
      const [job] = await db
        .select()
        .from(equipmentRentals)
        .where(eq(equipmentRentals.id, jobId))
        .limit(1);
      if (!job) return res.status(404).json({ detail: 'Job not found.' });
      const [eqRow] = await db
        .select()
        .from(equipmentListings)
        .where(eq(equipmentListings.id, job.equipmentId))
        .limit(1);
      if (!eqRow || eqRow.ownerId !== op.ownerId) {
        return res.status(403).json({ detail: 'Not authorized for this job.' });
      }
      if (job.operatorId && job.operatorId !== op.id) {
        return res.status(403).json({ detail: 'Job is assigned to a different operator.' });
      }

      await db
        .update(equipmentRentals)
        .set({ status: nextStatus, operatorId: op.id })
        .where(eq(equipmentRentals.id, job.id));

      await db
        .update(equipmentListings)
        .set({ isAvailable: nextStatus === 'COMPLETED' })
        .where(eq(equipmentListings.id, eqRow.id));

      return res.json({
        message: `Site job ${job.jobRef} updated to ${nextStatus} by ${op.fullName}.`,
        status: nextStatus,
      });
    } catch (error: unknown) {
      const message = error instanceof Error ? error.message : 'Failed to update job.';
      return res.status(500).json({ detail: message });
    }
  }
);

// =========================================================================
// 4. CLIENT RENTAL BOOKING & HISTORY
// =========================================================================
router.get('/my-rentals', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const [allEq, allJobs] = await Promise.all([
      listEquipmentListingsDb(),
      listEquipmentRentalsDb(),
    ]);
    const eqMap = new Map(allEq.map((e) => [e.id, e]));
    const filtered = allJobs.filter((j) => u.role === 'superadmin' || j.clientId === u.id);
    return res.json(
      filtered.map((j) => {
        const eqRow = eqMap.get(j.equipmentId);
        return {
          id: j.id,
          job_ref: j.jobRef,
          equipment_id: j.equipmentId,
          equipment_model: eqRow?.modelName || 'Heavy Machinery',
          equipment_type: eqRow?.equipmentType || 'EQUIPMENT',
          site_address: j.siteAddress,
          duration_units: j.durationUnits,
          duration_type: j.durationType,
          base_cost_npr: j.baseCostNpr,
          total_cost_npr: j.totalCostNpr,
          status: j.status,
          created_at: j.createdAt.toISOString(),
        };
      })
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load rentals.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/book', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    const p = req.body || {};
    const eqId = Number(p.equipment_id || 0);
    const durationType = String(p.duration_type || 'DAILY').toUpperCase();
    const durationUnits = Math.max(1, Math.floor(Number(p.duration_units || 1)));
    const siteAddress = String(p.site_address || '').trim();
    if (!eqId || !siteAddress) {
      return res.status(400).json({ detail: 'equipment_id and site_address are required.' });
    }
    if (!['HOURLY', 'DAILY', 'MONTHLY'].includes(durationType)) {
      return res.status(400).json({ detail: 'duration_type must be HOURLY, DAILY, or MONTHLY.' });
    }
    const [eqRow] = await db
      .select()
      .from(equipmentListings)
      .where(eq(equipmentListings.id, eqId))
      .limit(1);
    if (!eqRow || !eqRow.isApproved) {
      return res.status(404).json({ detail: 'Approved machinery listing not found.' });
    }

    const unitRate =
      durationType === 'HOURLY'
        ? eqRow.hourlyRateNpr
        : durationType === 'MONTHLY'
        ? eqRow.monthlyRateNpr
        : eqRow.dailyRateNpr;
    const baseCost = Math.round(unitRate * durationUnits * 100) / 100;
    const cfg = await getPlatformConfigDb();
    const marginPct = Number(cfg.platform_margin_percent || 10) / 100;
    const kwdcMargin = Math.round(baseCost * marginPct * 100) / 100;
    const tempRef = `EQ-JOB-${Date.now().toString().slice(-6)}-${Math.floor(100 + Math.random() * 900)}`;

    const ops = await listEquipmentOperatorsDb();
    const defaultOp = ops.find((o) => o.assignedEquipmentId === eqRow.id && o.isActive);

    const [created] = await db
      .insert(equipmentRentals)
      .values({
        jobRef: tempRef,
        equipmentId: eqRow.id,
        clientId: u.id,
        operatorId: defaultOp?.id ?? null,
        siteAddress,
        durationType,
        durationUnits,
        baseCostNpr: Math.round((baseCost - kwdcMargin) * 100) / 100,
        kwdcMarginNpr: kwdcMargin,
        totalCostNpr: baseCost,
        commissionSettled: false,
        status: 'CONFIRMED',
      })
      .returning();

    const finalRef = `EQ-JOB-${String(created.id).padStart(4, '0')}`;
    await db
      .update(equipmentRentals)
      .set({ jobRef: finalRef })
      .where(eq(equipmentRentals.id, created.id));

    await createNotificationDb({
      userId: eqRow.ownerId,
      eventType: 'NEW_EQUIPMENT_BOOKING',
      title: `New Rental Booking ${finalRef}`,
      message: `${u.fullName} booked ${eqRow.modelName} for ${durationUnits} ${durationType} at ${siteAddress}.`,
      relatedType: 'equipment_rental',
      relatedId: created.id,
    });

    return res.json({
      message: `Machinery booked! Ref ${finalRef} (Rs. ${baseCost.toLocaleString()}) confirmed.`,
      id: created.id,
      job_ref: finalRef,
      total_cost_npr: baseCost,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to book machinery.';
    return res.status(500).json({ detail: message });
  }
});

// =========================================================================
// 5. SUPERADMIN EQUIPMENT GOVERNANCE
// =========================================================================
router.get('/admin/all', requireUser, async (req: AuthRequest, res) => {
  try {
    if (req.user!.role !== 'superadmin') {
      return res.status(403).json({ detail: 'SuperAdmin clearance required.' });
    }
    const [allEq, allUsers] = await Promise.all([listEquipmentListingsDb(), listAllUsersDb()]);
    const userMap = new Map(allUsers.map((x) => [x.id, x]));
    return res.json(
      allEq.map((e) => {
        const owner = userMap.get(e.ownerId);
        return {
          ...formatEquipment(e),
          owner_name: owner?.fullName || 'Equipment Partner',
          owner_phone: owner?.phoneNumber || '-',
          operator_type: owner?.equipmentOperatorType || 'COMMERCIAL_FLEET',
        };
      })
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load equipment registry.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/admin/:id/approve', requireUser, async (req: AuthRequest, res) => {
  try {
    if (req.user!.role !== 'superadmin') {
      return res.status(403).json({ detail: 'SuperAdmin clearance required.' });
    }
    const eqId = Number(req.params.id);
    const approved = String(req.query.approved ?? req.body?.approved ?? 'true').toLowerCase() === 'true';
    const [existing] = await db
      .select()
      .from(equipmentListings)
      .where(eq(equipmentListings.id, eqId))
      .limit(1);
    if (!existing) return res.status(404).json({ detail: 'Equipment listing not found.' });

    await db
      .update(equipmentListings)
      .set({ isApproved: approved })
      .where(eq(equipmentListings.id, eqId));

    await createNotificationDb({
      userId: existing.ownerId,
      eventType: approved ? 'EQUIPMENT_APPROVED' : 'EQUIPMENT_SUSPENDED',
      title: approved
        ? `Equipment Approved: ${existing.modelName}`
        : `Equipment Suspended: ${existing.modelName}`,
      message: approved
        ? 'Your machinery passed safety verification and is now live in the Client Marketplace.'
        : 'Your machinery listing has been temporarily suspended by SuperAdmin.',
      relatedType: 'equipment',
      relatedId: existing.id,
    });

    return res.json({
      message: approved
        ? `${existing.modelName} approved and published to marketplace.`
        : `${existing.modelName} suspended from marketplace.`,
      is_approved: approved,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to update equipment status.';
    return res.status(500).json({ detail: message });
  }
});

export default router;
