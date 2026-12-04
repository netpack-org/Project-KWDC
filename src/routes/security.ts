import { Router } from 'express';
import { eq } from 'drizzle-orm';
import { db } from '../db/index.js';
import {
  securityAgencies,
  securityGuards,
  securityPatrolLogs,
} from '../db/schema.js';
import { ensureDatabaseSeeded } from '../db/seed.js';
import {
  createNotificationDb,
  getWarehouseByIdDb,
  listAllUsersDb,
  listAllWarehousesWithPhotosDb,
  listSecurityAgenciesDb,
  listSecurityGuardsDb,
  listSecurityPatrolLogsDb,
} from '../db/queries.js';
import { requireUser, type AuthRequest } from '../middleware/auth.js';

const router = Router();

function isSecurityOrAdmin(role: string): boolean {
  return role === 'security_agency' || role === 'superadmin';
}

router.get('/dashboard', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    if (!isSecurityOrAdmin(u.role)) {
      return res.status(403).json({ detail: 'Security Agency or SuperAdmin role required.' });
    }
    const [agencies, guards, patrols, allWarehouses] = await Promise.all([
      listSecurityAgenciesDb(),
      listSecurityGuardsDb(),
      listSecurityPatrolLogsDb(),
      listAllWarehousesWithPhotosDb(),
    ]);

    const myAgency =
      agencies.find((a) => a.ownerId === u.id) ||
      (u.role === 'superadmin' ? agencies[0] : undefined) ||
      null;

    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const approvedWarehouses = allWarehouses
      .filter((w) => w.isApproved)
      .map((w) => ({
        id: w.id,
        title: w.title,
        city: w.municipality || w.district,
      }));

    const agencyGuards = myAgency
      ? guards.filter((g) => g.agencyId === myAgency.id && g.isActive)
      : [];
    const guardMap = new Map(guards.map((g) => [g.id, g]));

    const agencyPatrols = myAgency ? patrols.filter((p) => p.agencyId === myAgency.id) : [];

    return res.json({
      user: {
        id: u.id,
        full_name: u.fullName,
        email: u.email,
        phone_number: u.phoneNumber,
      },
      agency: myAgency
        ? {
            id: myAgency.id,
            agency_name: myAgency.agencyName,
            home_ministry_license_no: myAgency.homeMinistryLicenseNo,
            emergency_contact_phone: myAgency.emergencyContactPhone,
            is_verified: myAgency.isVerified,
          }
        : null,
      warehouses: approvedWarehouses,
      guards: agencyGuards.map((g) => ({
        id: g.id,
        guard_name: g.guardName,
        phone_number: g.phoneNumber,
        assigned_warehouse_id: g.assignedWarehouseId,
        assigned_warehouse_title: g.assignedWarehouseId
          ? whMap.get(g.assignedWarehouseId)?.title || 'Assigned Site'
          : 'Unassigned (Standby)',
        shift_type: g.shiftType,
      })),
      patrol_logs: agencyPatrols.map((p) => ({
        id: p.id,
        logged_at: p.loggedAt.toISOString().replace('T', ' ').slice(0, 16),
        warehouse_id: p.warehouseId,
        warehouse_title: whMap.get(p.warehouseId)?.title || 'Warehouse',
        guard_id: p.guardId,
        guard_name: p.guardId
          ? guardMap.get(p.guardId)?.guardName || 'Security Guard'
          : 'Agency Supervisor',
        shift_type: p.shiftType,
        perimeter_status: p.perimeterStatus,
        notes: p.notes,
      })),
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load security dashboard.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/agency-profile', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    if (!isSecurityOrAdmin(u.role)) {
      return res.status(403).json({ detail: 'Security Agency or SuperAdmin role required.' });
    }
    const p = req.body || {};
    const agencyName = String(p.agency_name || '').trim();
    const licenseNo = String(p.home_ministry_license_no || '').trim();
    const emergencyPhone = String(p.emergency_contact_phone || '').trim();
    if (!agencyName || !licenseNo || !emergencyPhone) {
      return res.status(400).json({
        detail: 'agency_name, home_ministry_license_no, and emergency_contact_phone are required.',
      });
    }

    const [existing] = await db
      .select()
      .from(securityAgencies)
      .where(eq(securityAgencies.ownerId, u.id))
      .limit(1);

    let agencyId: number;
    let isVerified = false;
    if (existing) {
      const licenseChanged = existing.homeMinistryLicenseNo !== licenseNo;
      isVerified = licenseChanged ? false : existing.isVerified;
      await db
        .update(securityAgencies)
        .set({
          agencyName,
          homeMinistryLicenseNo: licenseNo,
          emergencyContactPhone: emergencyPhone,
          isVerified,
        })
        .where(eq(securityAgencies.id, existing.id));
      agencyId = existing.id;
    } else {
      const [created] = await db
        .insert(securityAgencies)
        .values({
          ownerId: u.id,
          agencyName,
          homeMinistryLicenseNo: licenseNo,
          emergencyContactPhone: emergencyPhone,
          isVerified: false,
        })
        .returning();
      agencyId = created.id;
    }

    const allUsers = await listAllUsersDb();
    for (const adm of allUsers.filter((x) => x.role === 'superadmin')) {
      await createNotificationDb({
        userId: adm.id,
        eventType: 'SECURITY_AGENCY_PROFILE',
        title: `Security Agency Verification: ${agencyName}`,
        message: `MOHA License #${licenseNo} (${emergencyPhone}) submitted for audit.`,
        relatedType: 'security_agency',
        relatedId: agencyId,
      });
    }

    return res.json({
      message: isVerified
        ? 'Security agency profile updated.'
        : 'Agency profile & MOHA license submitted for SuperAdmin verification.',
      agency_id: agencyId,
      is_verified: isVerified,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to save agency profile.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/guards', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    if (!isSecurityOrAdmin(u.role)) {
      return res.status(403).json({ detail: 'Security Agency or SuperAdmin role required.' });
    }
    const [agency] = await db
      .select()
      .from(securityAgencies)
      .where(eq(securityAgencies.ownerId, u.id))
      .limit(1);
    if (!agency) {
      return res.status(400).json({
        detail: 'Please save your Security Agency profile & Home Ministry license first.',
      });
    }
    const p = req.body || {};
    const guardName = String(p.guard_name || '').trim();
    const phone = String(p.phone_number || '').trim();
    const shiftType = String(p.shift_type || 'NIGHT_SHIFT').toUpperCase();
    const assignedWhId = p.assigned_warehouse_id ? Number(p.assigned_warehouse_id) : null;
    if (!guardName || !phone) {
      return res.status(400).json({ detail: 'guard_name and phone_number are required.' });
    }
    if (assignedWhId) {
      const wh = await getWarehouseByIdDb(assignedWhId);
      if (!wh) return res.status(404).json({ detail: 'Assigned warehouse not found.' });
    }

    const [created] = await db
      .insert(securityGuards)
      .values({
        agencyId: agency.id,
        guardName,
        phoneNumber: phone,
        assignedWarehouseId: assignedWhId,
        shiftType,
        isActive: true,
      })
      .returning();

    return res.json({
      message: `Security guard ${guardName} deployed to roster.`,
      id: created.id,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to add guard.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/guards/:id/assign-warehouse', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    if (!isSecurityOrAdmin(u.role)) {
      return res.status(403).json({ detail: 'Security Agency or SuperAdmin role required.' });
    }
    const guardId = Number(req.params.id);
    const whId = Number(req.body?.warehouse_id || 0);
    const wh = whId ? await getWarehouseByIdDb(whId) : null;
    if (!wh) return res.status(404).json({ detail: 'Warehouse not found.' });

    const [guard] = await db
      .select()
      .from(securityGuards)
      .where(eq(securityGuards.id, guardId))
      .limit(1);
    if (!guard) return res.status(404).json({ detail: 'Guard record not found.' });

    const [agency] = await db
      .select()
      .from(securityAgencies)
      .where(eq(securityAgencies.id, guard.agencyId))
      .limit(1);
    if (!agency || (u.role !== 'superadmin' && agency.ownerId !== u.id)) {
      return res.status(403).json({ detail: 'Not authorized to reassign this guard.' });
    }

    await db
      .update(securityGuards)
      .set({ assignedWarehouseId: wh.id })
      .where(eq(securityGuards.id, guard.id));

    return res.json({ message: `${guard.guardName} assigned to ${wh.title}.` });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to assign guard.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/patrol-log', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    if (!isSecurityOrAdmin(u.role)) {
      return res.status(403).json({ detail: 'Security Agency or SuperAdmin role required.' });
    }
    const [agency] = await db
      .select()
      .from(securityAgencies)
      .where(eq(securityAgencies.ownerId, u.id))
      .limit(1);
    if (!agency) {
      return res.status(400).json({
        detail: 'Please save your Security Agency profile before logging patrols.',
      });
    }

    const p = req.body || {};
    const whId = Number(p.warehouse_id || 0);
    const wh = whId ? await getWarehouseByIdDb(whId) : null;
    if (!wh) return res.status(404).json({ detail: 'Warehouse not found.' });

    const guardId = p.guard_id ? Number(p.guard_id) : null;
    if (guardId) {
      const [guard] = await db
        .select()
        .from(securityGuards)
        .where(eq(securityGuards.id, guardId))
        .limit(1);
      if (!guard || guard.agencyId !== agency.id) {
        return res.status(403).json({ detail: 'Selected guard does not belong to your agency.' });
      }
    }

    const perimeterStatus = String(p.perimeter_status || 'ALL_CLEAR_SEAL_INTACT').toUpperCase();
    const shiftType = String(p.shift_type || 'NIGHT_SHIFT').toUpperCase();
    const notes = String(p.notes || '').trim();

    const [created] = await db
      .insert(securityPatrolLogs)
      .values({
        agencyId: agency.id,
        warehouseId: wh.id,
        guardId,
        perimeterStatus,
        shiftType,
        notes,
      })
      .returning();

    if (!perimeterStatus.includes('CLEAR') && !perimeterStatus.includes('INTACT')) {
      const allUsers = await listAllUsersDb();
      for (const adm of allUsers.filter((x) => x.role === 'superadmin')) {
        await createNotificationDb({
          userId: adm.id,
          eventType: 'SECURITY_PERIMETER_ALERT',
          title: `Perimeter Flag at ${wh.title} (${perimeterStatus})`,
          message: `${agency.agencyName}: ${notes || perimeterStatus}`,
          relatedType: 'security_patrol',
          relatedId: created.id,
        });
      }
    }

    return res.json({
      message: `Patrol check-in logged for ${wh.title} (${perimeterStatus}).`,
      id: created.id,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to log patrol check-in.';
    return res.status(500).json({ detail: message });
  }
});

export default router;
