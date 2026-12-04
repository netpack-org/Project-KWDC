import { Router } from 'express';
import { eq } from 'drizzle-orm';
import { db } from '../db/index.js';
import { insuranceClaims, insurancePolicies } from '../db/schema.js';
import { ensureDatabaseSeeded } from '../db/seed.js';
import {
  createNotificationDb,
  getWarehouseByIdDb,
  listAllBookingsDb,
  listAllUsersDb,
  listAllWarehousesWithPhotosDb,
  listInsuranceClaimsDb,
  listInsurancePoliciesDb,
} from '../db/queries.js';
import { requireUser, type AuthRequest } from '../middleware/auth.js';

const router = Router();

// =========================================================================
// 1. CLIENT STOCK INSURANCE POLICIES & CLAIMS
// =========================================================================
router.post('/request', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    const p = req.body || {};
    const whId = Number(p.warehouse_id || 0);
    const commodity = String(p.commodity_type || '').trim();
    const valuation = Number(p.declared_valuation_npr || 0);
    const manifest = String(p.stock_manifest_summary || p.manifest_summary || '').trim();

    if (!whId || !commodity || !(valuation > 0)) {
      return res.status(400).json({
        detail: 'warehouse_id, commodity_type, and positive declared_valuation_npr are required.',
      });
    }
    const wh = await getWarehouseByIdDb(whId);
    if (!wh) return res.status(404).json({ detail: 'Warehouse not found.' });

    if (u.role !== 'superadmin') {
      const allBookings = await listAllBookingsDb();
      const hasBooking = allBookings.some(
        (b) =>
          b.clientId === u.id &&
          b.warehouseId === whId &&
          !['CANCELLED', 'EXPIRED'].includes(b.status)
      );
      if (!hasBooking) {
        return res.status(403).json({
          detail: 'You need an active or pending booking at this warehouse before insuring stock.',
        });
      }
    }

    const estRate = 0.25;
    const estBase = Math.round(valuation * (estRate / 100));
    const estTotal = estBase + Math.round(estBase * 0.13);
    const tempNo = `REQ-INS-${Date.now().toString().slice(-6)}-${Math.floor(10 + Math.random() * 89)}`;

    const [created] = await db
      .insert(insurancePolicies)
      .values({
        policyNumber: tempNo,
        clientId: u.id,
        warehouseId: whId,
        commodityType: commodity,
        declaredValuationNpr: valuation,
        manifestSummary: manifest,
        invoiceDocumentRef: p.invoice_document_ref ? String(p.invoice_document_ref).trim() : null,
        underwriterName: 'Pending Underwriter Assignment',
        coverageScope: 'Fire, Flood, Earthquake, Burglary',
        premiumRatePercent: estRate,
        totalPayableNpr: estTotal,
        durationMonths: 12,
        status: 'UNDER_REVIEW',
        paymentStatus: 'PENDING',
      })
      .returning();

    const finalPolicyNo = `REQ-INS-${String(created.id).padStart(4, '0')}`;
    await db
      .update(insurancePolicies)
      .set({ policyNumber: finalPolicyNo })
      .where(eq(insurancePolicies.id, created.id));

    const allUsers = await listAllUsersDb();
    for (const adm of allUsers.filter((x) => x.role === 'superadmin')) {
      await createNotificationDb({
        userId: adm.id,
        eventType: 'INSURANCE_REQUEST_SUBMITTED',
        title: `Stock Insurance Request ${finalPolicyNo}`,
        message: `${u.fullName} requested coverage for Rs. ${valuation.toLocaleString()} (${commodity}) at ${wh.title}.`,
        relatedType: 'insurance_policy',
        relatedId: created.id,
      });
    }

    return res.json({
      message: `Insurance underwriting request ${finalPolicyNo} submitted.`,
      id: created.id,
      policy_number: finalPolicyNo,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to submit insurance request.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/my-policies', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const [policies, allWarehouses] = await Promise.all([
      listInsurancePoliciesDb(),
      listAllWarehousesWithPhotosDb(),
    ]);
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const filtered = policies.filter((pol) => u.role === 'superadmin' || pol.clientId === u.id);

    return res.json(
      filtered.map((pol) => ({
        id: pol.id,
        policy_number: pol.policyNumber,
        warehouse_id: pol.warehouseId,
        warehouse_title: whMap.get(pol.warehouseId)?.title || 'Warehouse',
        commodity_type: pol.commodityType,
        declared_valuation_npr: pol.declaredValuationNpr,
        manifest_summary: pol.manifestSummary,
        invoice_document_ref: pol.invoiceDocumentRef,
        underwriter_name: pol.underwriterName,
        coverage_scope: pol.coverageScope,
        premium_rate_percent: pol.premiumRatePercent,
        total_payable_npr: pol.totalPayableNpr,
        duration_months: pol.durationMonths,
        status: pol.status,
        payment_status: pol.paymentStatus,
        payment_ref: pol.paymentRef,
        admin_notes: pol.adminNotes,
        created_at: pol.createdAt.toISOString(),
      }))
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load insurance policies.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/:id/pay-premium', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const polId = Number(req.params.id);
    const paymentMethod = String(req.body?.payment_method || 'BANK_TRANSFER').trim();
    const paymentRef = String(req.body?.payment_ref || '').trim();
    if (!paymentRef) {
      return res.status(400).json({ detail: 'Payment reference number is required.' });
    }
    const [pol] = await db
      .select()
      .from(insurancePolicies)
      .where(eq(insurancePolicies.id, polId))
      .limit(1);
    if (!pol) return res.status(404).json({ detail: 'Insurance policy not found.' });
    if (u.role !== 'superadmin' && pol.clientId !== u.id) {
      return res.status(403).json({ detail: 'Not authorized to pay premium for this policy.' });
    }
    if (!['ACTIVE_INSURED', 'APPROVED_ACTIVE'].includes(pol.status.toUpperCase())) {
      return res.status(400).json({ detail: 'Policy must be underwritten before paying premium.' });
    }

    await db
      .update(insurancePolicies)
      .set({
        paymentStatus: 'PAID',
        paymentMethod,
        paymentRef,
      })
      .where(eq(insurancePolicies.id, pol.id));

    return res.json({
      message: `Premium payment (${paymentRef}) recorded for ${pol.policyNumber}.`,
      payment_status: 'PAID',
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to record premium payment.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/:id/claim', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    const polId = Number(req.params.id);
    const [pol] = await db
      .select()
      .from(insurancePolicies)
      .where(eq(insurancePolicies.id, polId))
      .limit(1);
    if (!pol) return res.status(404).json({ detail: 'Insurance policy not found.' });
    if (u.role !== 'superadmin' && pol.clientId !== u.id) {
      return res.status(403).json({ detail: 'Not authorized to file claim on this policy.' });
    }
    if (!['ACTIVE_INSURED', 'APPROVED_ACTIVE'].includes(pol.status.toUpperCase())) {
      return res.status(400).json({ detail: 'Claims require an active underwritten policy.' });
    }

    const p = req.body || {};
    const incidentType = String(p.incident_type || 'OTHER').trim().toUpperCase();
    const incidentDate = String(p.incident_date || new Date().toISOString().slice(0, 10)).trim();
    const claimAmt = Number(p.claim_amount_npr || 0);
    const description = String(p.description || '').trim();
    if (!(claimAmt > 0) || description.length < 5) {
      return res.status(400).json({
        detail: 'Positive claim_amount_npr and description (min 5 characters) are required.',
      });
    }

    const tempClaim = `CLM-2083-${Date.now().toString().slice(-6)}`;
    const [created] = await db
      .insert(insuranceClaims)
      .values({
        claimNumber: tempClaim,
        policyId: pol.id,
        clientId: pol.clientId,
        warehouseId: pol.warehouseId,
        incidentType,
        incidentDate,
        claimAmountNpr: claimAmt,
        approvedPayoutNpr: 0,
        description,
        status: 'SUBMITTED',
      })
      .returning();

    const finalClaimNo = `CLM-2083-${String(created.id).padStart(4, '0')}`;
    await db
      .update(insuranceClaims)
      .set({ claimNumber: finalClaimNo })
      .where(eq(insuranceClaims.id, created.id));

    const allUsers = await listAllUsersDb();
    for (const adm of allUsers.filter((x) => x.role === 'superadmin')) {
      await createNotificationDb({
        userId: adm.id,
        eventType: 'INSURANCE_CLAIM_FILED',
        title: `New Insurance Claim ${finalClaimNo}`,
        message: `${u.fullName} filed a ${incidentType} claim for Rs. ${claimAmt.toLocaleString()} under ${pol.policyNumber}.`,
        relatedType: 'insurance_claim',
        relatedId: created.id,
      });
    }

    return res.json({
      message: `Damage claim ${finalClaimNo} filed for underwriter survey.`,
      id: created.id,
      claim_number: finalClaimNo,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to file insurance claim.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/my-claims', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const [claims, policies, allWarehouses] = await Promise.all([
      listInsuranceClaimsDb(),
      listInsurancePoliciesDb(),
      listAllWarehousesWithPhotosDb(),
    ]);
    const polMap = new Map(policies.map((p) => [p.id, p]));
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const filtered = claims.filter((c) => u.role === 'superadmin' || c.clientId === u.id);

    return res.json(
      filtered.map((c) => ({
        id: c.id,
        claim_number: c.claimNumber,
        policy_id: c.policyId,
        policy_number: polMap.get(c.policyId)?.policyNumber || `POL-${c.policyId}`,
        warehouse_title: whMap.get(c.warehouseId)?.title || 'Warehouse',
        incident_type: c.incidentType,
        incident_date: c.incidentDate,
        claim_amount_npr: c.claimAmountNpr,
        approved_payout_npr: c.approvedPayoutNpr,
        description: c.description,
        status: c.status,
        admin_notes: c.adminNotes,
        created_at: c.createdAt.toISOString(),
      }))
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load claims.';
    return res.status(500).json({ detail: message });
  }
});

// =========================================================================
// 2. SUPERADMIN INSURANCE UNDERWRITING & CLAIMS GOVERNANCE
// =========================================================================
router.get('/admin/requests', requireUser, async (req: AuthRequest, res) => {
  try {
    if (req.user!.role !== 'superadmin') {
      return res.status(403).json({ detail: 'SuperAdmin clearance required.' });
    }
    const [policies, allUsers, allWarehouses] = await Promise.all([
      listInsurancePoliciesDb(),
      listAllUsersDb(),
      listAllWarehousesWithPhotosDb(),
    ]);
    const userMap = new Map(allUsers.map((x) => [x.id, x]));
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));

    return res.json(
      policies.map((p) => {
        const cli = userMap.get(p.clientId);
        return {
          id: p.id,
          policy_number: p.policyNumber,
          client_id: p.clientId,
          client_name: cli?.fullName || 'Commercial Client',
          client_email: cli?.email || '-',
          client_phone: cli?.phoneNumber || '-',
          warehouse_id: p.warehouseId,
          warehouse_title: whMap.get(p.warehouseId)?.title || 'Warehouse',
          commodity_type: p.commodityType,
          declared_valuation_npr: p.declaredValuationNpr,
          manifest_summary: p.manifestSummary,
          invoice_document_ref: p.invoiceDocumentRef,
          underwriter_name: p.underwriterName,
          premium_rate_percent: p.premiumRatePercent,
          total_payable_npr: p.totalPayableNpr,
          duration_months: p.durationMonths,
          status: p.status,
          payment_status: p.paymentStatus,
          created_at: p.createdAt.toISOString(),
        };
      })
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load insurance requests.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/admin/:id/process', requireUser, async (req: AuthRequest, res) => {
  try {
    if (req.user!.role !== 'superadmin') {
      return res.status(403).json({ detail: 'SuperAdmin clearance required.' });
    }
    const polId = Number(req.params.id);
    const [pol] = await db
      .select()
      .from(insurancePolicies)
      .where(eq(insurancePolicies.id, polId))
      .limit(1);
    if (!pol) return res.status(404).json({ detail: 'Insurance request not found.' });

    const p = req.body || {};
    const underwriterName = String(p.underwriter_name || 'Shikhar Insurance').trim();
    const policyNumber =
      String(p.policy_number || '').trim() ||
      `KWDC-INS-${new Date().getFullYear()}-${String(pol.id).padStart(4, '0')}`;
    const ratePct = Math.max(0.01, Number(p.premium_rate_percent || 0.25));
    const durationMonths = Math.max(1, Number(p.duration_months || 12));
    const status = String(p.status || 'ACTIVE_INSURED').toUpperCase();
    if (!['ACTIVE_INSURED', 'REJECTED', 'UNDER_REVIEW'].includes(status)) {
      return res.status(400).json({ detail: 'Invalid insurance policy status.' });
    }

    const basePrem = Math.round(pol.declaredValuationNpr * (ratePct / 100));
    const vat = Math.round(basePrem * 0.13);
    const totalPayable = basePrem + vat;

    await db
      .update(insurancePolicies)
      .set({
        underwriterName,
        policyNumber,
        premiumRatePercent: ratePct,
        durationMonths,
        totalPayableNpr: totalPayable,
        status,
        adminNotes: p.admin_notes ? String(p.admin_notes).trim() : null,
      })
      .where(eq(insurancePolicies.id, pol.id));

    await createNotificationDb({
      userId: pol.clientId,
      eventType: status === 'ACTIVE_INSURED' ? 'INSURANCE_POLICY_ISSUED' : 'INSURANCE_STATUS_UPDATE',
      title:
        status === 'ACTIVE_INSURED'
          ? `Cover Note Issued: ${policyNumber}`
          : `Insurance Update: ${policyNumber}`,
      message:
        status === 'ACTIVE_INSURED'
          ? `Underwritten by ${underwriterName}. Total Payable (incl. 13% VAT): Rs. ${totalPayable.toLocaleString()}.`
          : `Policy request marked ${status}. ${p.admin_notes || ''}`,
      relatedType: 'insurance_policy',
      relatedId: pol.id,
    });

    return res.json({
      message: `Cover note ${policyNumber} processed (${status}, Payable: Rs. ${totalPayable.toLocaleString()}).`,
      policy_number: policyNumber,
      total_payable_npr: totalPayable,
      status,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to process insurance.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/admin/claims', requireUser, async (req: AuthRequest, res) => {
  try {
    if (req.user!.role !== 'superadmin') {
      return res.status(403).json({ detail: 'SuperAdmin clearance required.' });
    }
    const [claims, policies, allUsers, allWarehouses] = await Promise.all([
      listInsuranceClaimsDb(),
      listInsurancePoliciesDb(),
      listAllUsersDb(),
      listAllWarehousesWithPhotosDb(),
    ]);
    const polMap = new Map(policies.map((p) => [p.id, p]));
    const userMap = new Map(allUsers.map((x) => [x.id, x]));
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));

    return res.json(
      claims.map((c) => ({
        id: c.id,
        claim_number: c.claimNumber,
        policy_id: c.policyId,
        policy_number: polMap.get(c.policyId)?.policyNumber || `POL-${c.policyId}`,
        client_id: c.clientId,
        client_name: userMap.get(c.clientId)?.fullName || 'Commercial Client',
        warehouse_title: whMap.get(c.warehouseId)?.title || 'Warehouse',
        incident_type: c.incidentType,
        incident_date: c.incidentDate,
        claim_amount_npr: c.claimAmountNpr,
        approved_payout_npr: c.approvedPayoutNpr,
        description: c.description,
        status: c.status,
        admin_notes: c.adminNotes,
        created_at: c.createdAt.toISOString(),
      }))
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load claims.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/admin/claims/:id/process', requireUser, async (req: AuthRequest, res) => {
  try {
    if (req.user!.role !== 'superadmin') {
      return res.status(403).json({ detail: 'SuperAdmin clearance required.' });
    }
    const claimId = Number(req.params.id);
    const [claim] = await db
      .select()
      .from(insuranceClaims)
      .where(eq(insuranceClaims.id, claimId))
      .limit(1);
    if (!claim) return res.status(404).json({ detail: 'Insurance claim not found.' });

    const p = req.body || {};
    const status = String(p.status || 'APPROVED').toUpperCase();
    if (!['APPROVED', 'REJECTED', 'SETTLED', 'UNDER_REVIEW'].includes(status)) {
      return res.status(400).json({ detail: 'Invalid claim decision.' });
    }
    const payout = Math.max(0, Number(p.approved_payout_npr || 0));
    const notes = p.admin_notes ? String(p.admin_notes).trim() : null;

    await db
      .update(insuranceClaims)
      .set({ status, approvedPayoutNpr: payout, adminNotes: notes })
      .where(eq(insuranceClaims.id, claim.id));

    await createNotificationDb({
      userId: claim.clientId,
      eventType: 'INSURANCE_CLAIM_DECISION',
      title: `Claim ${claim.claimNumber} ${status}`,
      message:
        status === 'APPROVED' || status === 'SETTLED'
          ? `Approved claim payout: Rs. ${payout.toLocaleString()}. ${notes || ''}`
          : `Claim status updated to ${status}. ${notes || ''}`,
      relatedType: 'insurance_claim',
      relatedId: claim.id,
    });

    return res.json({
      message: `Claim ${claim.claimNumber} marked ${status} (Payout: Rs. ${payout.toLocaleString()}).`,
      status,
      approved_payout_npr: payout,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to process claim.';
    return res.status(500).json({ detail: message });
  }
});

export default router;
