import { Router } from 'express';
import { eq } from 'drizzle-orm';
import { db } from '../db/index.js';
import {
  gatePasses,
  inchargeLogs,
  incidentReports,
  inventoryUnits,
  stockItems,
  stockMovements,
  warehousePhotos,
  warehouses,
} from '../db/schema.js';
import { ensureDatabaseSeeded } from '../db/seed.js';
import {
  createNotificationDb,
  findInventoryUnitByCodeDb,
  getStockItemByIdDb,
  getWarehouseByIdDb,
  listAllBookingsDb,
  listAllInventoryUnitsDb,
  listAllStockItemsDb,
  listAllUsersDb,
  listAllWarehousesWithPhotosDb,
  listGatePassesDb,
  listInchargeLogsDb,
} from '../db/queries.js';
import { requireUser, type AuthRequest } from '../middleware/auth.js';
import {
  parseGatePassMeta,
  parseInchargeLogNotes,
  serializeGatePassMeta,
  serializeInchargeLogNotes,
  type GatePassLinkedStock,
} from '../utils/metaFormatters.js';

const router = Router();

function isInchargeOrAdmin(role: string): boolean {
  return role === 'warehouse_incharge' || role === 'superadmin';
}

function formatGatePassResponse(
  gp: Awaited<ReturnType<typeof listGatePassesDb>>[number],
  stockMap: Map<number, Awaited<ReturnType<typeof listAllStockItemsDb>>[number]>
) {
  const meta = parseGatePassMeta(gp.inchargeNotes, gp.stockItemId, gp.quantity);
  const linkedEntries = meta.linked.map((lk) => {
    const stk = stockMap.get(lk.stock_item_id);
    return {
      stock_item_id: lk.stock_item_id,
      sku_code: stk?.skuCode || `SKU-${lk.stock_item_id}`,
      item_name: stk?.itemName || 'Stock Item',
      linked_quantity: lk.quantity,
    };
  });
  return {
    id: gp.id,
    pass_token: gp.passToken,
    warehouse_id: gp.warehouseId,
    client_id: gp.clientId,
    vehicle_plate: gp.vehiclePlate,
    driver_name: gp.driverName,
    driver_phone: gp.driverPhone,
    pass_type: gp.passType,
    status: gp.status,
    remarks: meta.remarks,
    batch_group_id: meta.batch_group_id,
    unit_type: meta.unit_type,
    scanned_units_count: gp.quantity,
    linked_stock_entries: linkedEntries,
    issued_at: gp.createdAt.toISOString(),
    created_at: gp.createdAt.toISOString(),
    processed_at: gp.processedAt ? gp.processedAt.toISOString() : null,
  };
}

router.get('/assigned-warehouses', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    if (!isInchargeOrAdmin(u.role)) {
      return res.status(403).json({ detail: 'Warehouse Incharge or SuperAdmin role required.' });
    }
    const allWarehouses = await listAllWarehousesWithPhotosDb();
    const assigned = allWarehouses.filter(
      (w) => u.role === 'superadmin' || w.assignedInchargeId === u.id
    );
    return res.json(
      assigned.map((w) => ({
        id: w.id,
        warehouse_id: w.id,
        title: w.title,
        municipality: w.municipality,
        district: w.district,
        total_sqft: w.totalSqft,
        available_sqft: w.availableSqft,
        physical_audit_status: w.physicalAuditStatus,
        physical_audit_notes: w.physicalAuditNotes,
        clear_ceiling_height_ft: w.clearCeilingHeightFt,
        road_access_ft: w.roadAccessFt,
        has_three_phase_power: w.hasThreePhasePower,
        has_forklift_ramp: w.hasForkliftRamp,
        has_cctv: w.hasCctv,
        has_cold_storage: w.hasColdStorage,
        photos: w.photos.map((p) => p.photoUrl),
        video_urls: w.videoUrls,
      }))
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load assigned facilities.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/warehouses/:id/media-details', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    if (!isInchargeOrAdmin(u.role)) {
      return res.status(403).json({ detail: 'Warehouse Incharge or SuperAdmin role required.' });
    }
    const whId = Number(req.params.id);
    const w = await getWarehouseByIdDb(whId);
    if (!w) {
      return res.status(404).json({ detail: 'Warehouse not found.' });
    }
    if (u.role !== 'superadmin' && w.assignedInchargeId !== u.id) {
      return res.status(403).json({ detail: 'You are not assigned to this warehouse.' });
    }

    const p = req.body || {};
    const existingVideos = Array.isArray(w.videoUrls) ? w.videoUrls : [];
    const incomingVideos = Array.isArray(p.video_urls)
      ? p.video_urls.map((v: unknown) => String(v).trim()).filter(Boolean)
      : [];
    const mergedVideos = Array.from(new Set([...existingVideos, ...incomingVideos]));

    const updateFields: Partial<typeof warehouses.$inferInsert> = {
      videoUrls: mergedVideos,
    };
    if (p.clear_ceiling_height_ft !== undefined) {
      updateFields.clearCeilingHeightFt = Number(p.clear_ceiling_height_ft);
    }
    if (p.road_access_ft !== undefined) {
      updateFields.roadAccessFt = Number(p.road_access_ft);
    }
    if (p.physical_audit_status !== undefined) {
      updateFields.physicalAuditStatus = String(p.physical_audit_status).toUpperCase();
    }
    if (p.has_three_phase_power !== undefined) {
      updateFields.hasThreePhasePower = Boolean(p.has_three_phase_power);
    }
    if (p.has_forklift_ramp !== undefined) {
      updateFields.hasForkliftRamp = Boolean(p.has_forklift_ramp);
    }
    if (p.has_cctv !== undefined) {
      updateFields.hasCctv = Boolean(p.has_cctv);
    }
    if (p.has_cold_storage !== undefined) {
      updateFields.hasColdStorage = Boolean(p.has_cold_storage);
    }
    if (p.audit_notes !== undefined || p.physical_audit_notes !== undefined) {
      updateFields.physicalAuditNotes = String(p.audit_notes ?? p.physical_audit_notes ?? '');
    }

    await db.update(warehouses).set(updateFields).where(eq(warehouses.id, whId));

    const incomingPhotos = Array.isArray(p.photo_urls)
      ? p.photo_urls.map((v: unknown) => String(v).trim()).filter(Boolean)
      : [];
    if (incomingPhotos.length > 0) {
      const existingPhotos = await db
        .select()
        .from(warehousePhotos)
        .where(eq(warehousePhotos.warehouseId, whId));
      const baseOrder = existingPhotos.length;
      await db.insert(warehousePhotos).values(
        incomingPhotos.map((url: string, idx: number) => ({
          warehouseId: whId,
          photoUrl: url,
          caption: 'Incharge Inspection Photo',
          isCover: existingPhotos.length === 0 && idx === 0,
          sortOrder: baseOrder + idx,
        }))
      );
    }

    return res.json({ message: 'Inspection media & details saved!', warehouse_id: whId });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to save inspection details.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/stock-queue', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    if (!isInchargeOrAdmin(u.role)) {
      return res.status(403).json({ detail: 'Warehouse Incharge or SuperAdmin role required.' });
    }
    const [allWarehouses, allStock, allUnits] = await Promise.all([
      listAllWarehousesWithPhotosDb(),
      listAllStockItemsDb(),
      listAllInventoryUnitsDb(),
    ]);
    const allowedWhIds = new Set(
      allWarehouses
        .filter((w) => u.role === 'superadmin' || w.assignedInchargeId === u.id)
        .map((w) => w.id)
    );
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const unitCountMap = new Map<number, number>();
    for (const unit of allUnits) {
      unitCountMap.set(unit.stockItemId, (unitCountMap.get(unit.stockItemId) || 0) + 1);
    }

    const queue = allStock
      .filter((s) => allowedWhIds.has(s.warehouseId))
      .map((s) => ({
        id: s.id,
        sku_code: s.skuCode,
        item_name: s.itemName,
        warehouse_id: s.warehouseId,
        warehouse_title: whMap.get(s.warehouseId)?.title || 'Warehouse',
        total_quantity: s.totalQuantity,
        reserved_quantity: s.reservedQuantity,
        dispatched_quantity: s.dispatchedQuantity,
        bay_rack_location: s.bayRackLocation,
        verification_status: s.verificationStatus,
        units_count: unitCountMap.get(s.id) || s.totalQuantity,
      }));
    return res.json(queue.reverse());
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load stock queue.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/stock/:id/verify', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    if (!isInchargeOrAdmin(u.role)) {
      return res.status(403).json({ detail: 'Warehouse Incharge or SuperAdmin role required.' });
    }
    const stockId = Number(req.params.id);
    const stock = await getStockItemByIdDb(stockId);
    if (!stock) {
      return res.status(404).json({ detail: 'Stock item not found.' });
    }
    const wh = await getWarehouseByIdDb(stock.warehouseId);
    if (u.role !== 'superadmin' && wh?.assignedInchargeId !== u.id) {
      return res.status(403).json({ detail: 'Not assigned to this facility.' });
    }

    const p = req.body || {};
    const bayLoc = String(p.bay_rack_location || stock.bayRackLocation || 'Zone A / Bay-1').trim();

    if (stock.reservedQuantity > 0) {
      const cleared = stock.reservedQuantity;
      const newTotal = Math.max(0, stock.totalQuantity - cleared);
      await db
        .update(stockItems)
        .set({
          totalQuantity: newTotal,
          reservedQuantity: 0,
          dispatchedQuantity: stock.dispatchedQuantity + cleared,
          verificationStatus: 'VERIFIED_IN_STORAGE',
          bayRackLocation: bayLoc,
        })
        .where(eq(stockItems.id, stock.id));
      await db.insert(stockMovements).values({
        stockItemId: stock.id,
        warehouseId: stock.warehouseId,
        clientId: stock.clientId,
        movementType: 'OUTWARD',
        quantity: cleared,
        referenceToken: `DOCK-CLR-${stock.id}`,
        remarks: `Outward reservation cleared at dock (${bayLoc})`,
      });
      return res.json({
        message: `Cleared ${cleared} reserved outward units for ${stock.skuCode}.`,
      });
    }

    await db
      .update(stockItems)
      .set({
        verificationStatus: 'VERIFIED_IN_STORAGE',
        bayRackLocation: bayLoc,
      })
      .where(eq(stockItems.id, stock.id));
    await db
      .update(inventoryUnits)
      .set({
        status: 'VERIFIED_IN_STORAGE',
        bayRackLocation: bayLoc,
      })
      .where(eq(inventoryUnits.stockItemId, stock.id));

    await createNotificationDb({
      userId: stock.clientId,
      eventType: 'STOCK_VERIFIED',
      title: `Stock Verified at Dock (${stock.skuCode})`,
      message: `${stock.itemName} verified at ${wh?.title || 'Warehouse'} (${bayLoc}).`,
      relatedType: 'stock',
      relatedId: stock.id,
    });

    return res.json({
      message: `Stock batch ${stock.skuCode} verified in storage at ${bayLoc}.`,
      verification_status: 'VERIFIED_IN_STORAGE',
      bay_rack_location: bayLoc,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Stock verification failed.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/units/:qrHash/verify', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    if (!isInchargeOrAdmin(u.role)) {
      return res.status(403).json({ detail: 'Warehouse Incharge or SuperAdmin role required.' });
    }
    const rawCode = decodeURIComponent(String(req.params.qrHash || '')).trim();
    const unit = await findInventoryUnitByCodeDb(rawCode);
    if (!unit) {
      return res.status(404).json({ detail: 'QR unit not found.' });
    }
    const stock = await getStockItemByIdDb(unit.stockItemId);
    if (!stock) {
      return res.status(404).json({ detail: 'Parent stock item not found.' });
    }
    const wh = await getWarehouseByIdDb(stock.warehouseId);
    if (u.role !== 'superadmin' && wh?.assignedInchargeId !== u.id) {
      return res.status(403).json({ detail: 'Not assigned to this facility.' });
    }

    const p = req.body || {};
    const statusVal = String(p.status || 'VERIFIED_IN_STORAGE').toUpperCase();
    const allowed = ['VERIFIED_IN_STORAGE', 'DISPATCHED', 'DAMAGED', 'PENDING_DOCK_VERIFICATION'];
    if (!allowed.includes(statusVal)) {
      return res.status(400).json({ detail: 'Invalid unit verification status.' });
    }
    const bayLoc = p.bay_rack_location ? String(p.bay_rack_location).trim() : unit.bayRackLocation;

    await db
      .update(inventoryUnits)
      .set({ status: statusVal, bayRackLocation: bayLoc })
      .where(eq(inventoryUnits.id, unit.id));

    if (statusVal === 'VERIFIED_IN_STORAGE' && stock.verificationStatus !== 'VERIFIED_IN_STORAGE') {
      await db
        .update(stockItems)
        .set({ verificationStatus: 'VERIFIED_IN_STORAGE', bayRackLocation: bayLoc })
        .where(eq(stockItems.id, stock.id));
    }

    return res.json({
      message: `Unit ${unit.serialOrContainerNo} marked as ${statusVal}.`,
      unit_status: statusVal,
      bay_rack_location: bayLoc,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to verify unit.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/gate-pass', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    const p = req.body || {};
    const whId = Number(p.warehouse_id || 0);
    if (!whId) {
      return res.status(400).json({ detail: 'warehouse_id is required.' });
    }
    const wh = await getWarehouseByIdDb(whId);
    if (!wh) {
      return res.status(404).json({ detail: 'Warehouse not found.' });
    }

    let clientId = u.id;
    if (u.role === 'warehouse_incharge') {
      if (wh.assignedInchargeId !== u.id) {
        return res.status(403).json({ detail: 'You are not assigned to this warehouse.' });
      }
      clientId = Number(p.client_id || u.id);
    } else if (u.role === 'superadmin') {
      clientId = Number(p.client_id || u.id);
    } else {
      // Client / non-incharge caller must have a non-cancelled booking at this facility
      const allBookings = await listAllBookingsDb();
      const activeClientBooking = allBookings.find(
        (b) =>
          b.clientId === u.id &&
          b.warehouseId === whId &&
          !['CANCELLED', 'EXPIRED'].includes(b.status)
      );
      if (!activeClientBooking) {
        return res.status(403).json({
          detail: 'You need an active or pending booking at this warehouse to request a gate pass.',
        });
      }
      if (activeClientBooking.isGateFrozen) {
        return res.status(403).json({
          detail: 'Gate operations are frozen on this lease due to overdue arrears.',
        });
      }
      clientId = u.id;
    }

    const passType = String(p.movement_type || p.pass_type || 'INWARD').toUpperCase();
    const vehiclePlate = String(p.vehicle_plate || '').trim();
    const driverName = String(p.driver_name || '').trim();
    if (!vehiclePlate || !driverName) {
      return res.status(400).json({ detail: 'vehicle_plate and driver_name are required.' });
    }

    const rawLinked = Array.isArray(p.linked_stock_entries) ? p.linked_stock_entries : [];
    const linked: GatePassLinkedStock[] = [];
    for (const entry of rawLinked) {
      const sid = Number(entry?.stock_item_id || 0);
      const qty = Math.max(1, Number(entry?.quantity || 1));
      if (!sid) continue;
      const stock = await getStockItemByIdDb(sid);
      if (!stock) {
        return res.status(404).json({ detail: `Linked stock item #${sid} not found.` });
      }
      if (u.role !== 'superadmin' && u.role !== 'warehouse_incharge' && stock.clientId !== u.id) {
        return res.status(403).json({ detail: 'You do not own the linked stock item.' });
      }
      if (stock.warehouseId !== whId) {
        return res.status(400).json({ detail: 'Linked stock item belongs to a different warehouse.' });
      }
      if (passType.startsWith('OUT')) {
        const avail = Math.max(0, stock.totalQuantity - stock.reservedQuantity);
        if (qty > avail) {
          return res.status(400).json({
            detail: `Insufficient available units for ${stock.skuCode} (${avail} available).`,
          });
        }
      }
      linked.push({ stock_item_id: sid, quantity: qty });
    }

    if (passType.startsWith('OUT')) {
      for (const lk of linked) {
        const stk = await getStockItemByIdDb(lk.stock_item_id);
        if (stk) {
          await db
            .update(stockItems)
            .set({ reservedQuantity: stk.reservedQuantity + lk.quantity })
            .where(eq(stockItems.id, stk.id));
        }
      }
    }

    const remarks = String(p.remarks || p.cargo_manifest || 'Commercial Cargo').trim();
    const unitType = String(p.unit_type || 'pallet').trim();
    const scannedCount = Math.max(
      1,
      Number(p.scanned_units_count ?? p.pallet_count ?? linked.reduce((s, x) => s + x.quantity, 0) ?? 1)
    );
    const passToken = `GP-2083-${Math.floor(100000 + Math.random() * 900000)}`;
    const primaryLink = linked[0] || null;

    const [created] = await db
      .insert(gatePasses)
      .values({
        passToken,
        clientId,
        warehouseId: whId,
        stockItemId: primaryLink ? primaryLink.stock_item_id : null,
        passType,
        quantity: scannedCount,
        vehiclePlate: vehiclePlate.toUpperCase(),
        driverName,
        driverPhone: String(p.driver_phone || ''),
        status: 'PENDING',
        inchargeNotes: serializeGatePassMeta({
          remarks,
          unit_type: unitType,
          batch_group_id: p.batch_group_id ? String(p.batch_group_id) : null,
          linked,
        }),
      })
      .returning();

    if (wh.assignedInchargeId && wh.assignedInchargeId !== u.id) {
      await createNotificationDb({
        userId: wh.assignedInchargeId,
        eventType: 'GATE_PASS_ISSUED',
        title: `New ${passType} Gate Pass (${passToken})`,
        message: `Vehicle ${vehiclePlate.toUpperCase()} (${driverName}) queued at ${wh.title}.`,
        relatedType: 'gate_pass',
        relatedId: created.id,
      });
    }

    const allStock = await listAllStockItemsDb();
    const stockMap = new Map(allStock.map((s) => [s.id, s]));

    return res.json({
      message: `Digital Gate Pass ${passToken} issued!`,
      ...formatGatePassResponse(created, stockMap),
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to issue gate pass.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/my-gate-passes', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    const [allPasses, allStock] = await Promise.all([listGatePassesDb(), listAllStockItemsDb()]);
    const stockMap = new Map(allStock.map((s) => [s.id, s]));
    const filtered = allPasses.filter((gp) => u.role === 'superadmin' || gp.clientId === u.id);
    return res.json(filtered.map((gp) => formatGatePassResponse(gp, stockMap)));
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load gate passes.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/gate-passes', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    if (!isInchargeOrAdmin(u.role)) {
      return res.status(403).json({ detail: 'Warehouse Incharge or SuperAdmin role required.' });
    }
    const [allPasses, allWarehouses, allStock] = await Promise.all([
      listGatePassesDb(),
      listAllWarehousesWithPhotosDb(),
      listAllStockItemsDb(),
    ]);
    const allowedWhIds = new Set(
      allWarehouses
        .filter((w) => u.role === 'superadmin' || w.assignedInchargeId === u.id)
        .map((w) => w.id)
    );
    const stockMap = new Map(allStock.map((s) => [s.id, s]));
    return res.json(
      allPasses
        .filter((gp) => allowedWhIds.has(gp.warehouseId))
        .map((gp) => formatGatePassResponse(gp, stockMap))
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load gate passes.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/gate-passes/:id/process', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    const passId = Number(req.params.id);
    const allPasses = await listGatePassesDb();
    const gp = allPasses.find((x) => x.id === passId);
    if (!gp) {
      return res.status(404).json({ detail: 'Gate pass not found.' });
    }

    const wh = await getWarehouseByIdDb(gp.warehouseId);
    const p = req.body || {};
    const targetStatus = String(p.status || '').toUpperCase();
    const allowedStatuses = ['VERIFIED', 'COMPLETED', 'REJECTED', 'CANCELLED'];
    if (!allowedStatuses.includes(targetStatus)) {
      return res.status(400).json({ detail: 'Invalid gate pass decision status.' });
    }

    // Strict RBAC check: clients may ONLY cancel their own PENDING gate pass
    if (u.role === 'commercial_client' || !isInchargeOrAdmin(u.role)) {
      if (gp.clientId !== u.id) {
        return res.status(403).json({ detail: 'You do not own this gate pass.' });
      }
      if (targetStatus !== 'CANCELLED') {
        return res.status(403).json({
          detail: 'Only assigned Warehouse Incharge or SuperAdmin can verify, complete, or reject gate passes.',
        });
      }
      if (gp.status !== 'PENDING') {
        return res.status(400).json({ detail: 'Only PENDING gate passes can be cancelled.' });
      }
    } else if (u.role === 'warehouse_incharge' && wh?.assignedInchargeId !== u.id) {
      return res.status(403).json({ detail: 'You are not assigned to this facility.' });
    }

    if (['COMPLETED', 'REJECTED', 'CANCELLED'].includes(gp.status)) {
      return res.status(400).json({ detail: `Gate pass is already ${gp.status}.` });
    }

    const meta = parseGatePassMeta(gp.inchargeNotes, gp.stockItemId, gp.quantity);
    const extraNote = String(p.remarks || '').trim();
    const updatedNotes = serializeGatePassMeta({
      ...meta,
      remarks: extraNote ? `${meta.remarks ? `${meta.remarks} | ` : ''}${extraNote}` : meta.remarks,
    });

    const isOutward = gp.passType.toUpperCase().startsWith('OUT');
    if (targetStatus === 'COMPLETED') {
      for (const lk of meta.linked) {
        const stk = await getStockItemByIdDb(lk.stock_item_id);
        if (!stk) continue;
        if (isOutward) {
          const deduct = Math.min(stk.totalQuantity, lk.quantity);
          await db
            .update(stockItems)
            .set({
              totalQuantity: Math.max(0, stk.totalQuantity - deduct),
              reservedQuantity: Math.max(0, stk.reservedQuantity - lk.quantity),
              dispatchedQuantity: stk.dispatchedQuantity + deduct,
            })
            .where(eq(stockItems.id, stk.id));
          await db.insert(stockMovements).values({
            stockItemId: stk.id,
            warehouseId: gp.warehouseId,
            clientId: stk.clientId,
            movementType: 'OUTWARD',
            quantity: deduct,
            referenceToken: gp.passToken,
            remarks: `Cleared via Gate Pass ${gp.passToken} (${gp.vehiclePlate})`,
          });
        } else {
          await db
            .update(stockItems)
            .set({ verificationStatus: 'VERIFIED_IN_STORAGE' })
            .where(eq(stockItems.id, stk.id));
          await db.insert(stockMovements).values({
            stockItemId: stk.id,
            warehouseId: gp.warehouseId,
            clientId: stk.clientId,
            movementType: 'INWARD',
            quantity: lk.quantity,
            referenceToken: gp.passToken,
            remarks: `Inward verified via Gate Pass ${gp.passToken} (${gp.vehiclePlate})`,
          });
        }
      }
    } else if (targetStatus === 'REJECTED' || targetStatus === 'CANCELLED') {
      if (isOutward) {
        for (const lk of meta.linked) {
          const stk = await getStockItemByIdDb(lk.stock_item_id);
          if (!stk) continue;
          await db
            .update(stockItems)
            .set({ reservedQuantity: Math.max(0, stk.reservedQuantity - lk.quantity) })
            .where(eq(stockItems.id, stk.id));
        }
      }
    }

    await db
      .update(gatePasses)
      .set({
        status: targetStatus,
        inchargeNotes: updatedNotes,
        processedById: u.id,
        processedAt: new Date(),
      })
      .where(eq(gatePasses.id, gp.id));

    await createNotificationDb({
      userId: gp.clientId,
      eventType: `GATE_PASS_${targetStatus}`,
      title: `Gate Pass ${gp.passToken} ${targetStatus}`,
      message: `${gp.passType} pass for ${gp.vehiclePlate} was marked ${targetStatus}.${extraNote ? ` Note: ${extraNote}` : ''}`,
      relatedType: 'gate_pass',
      relatedId: gp.id,
    });

    return res.json({
      message: `Gate pass ${gp.passToken} updated to ${targetStatus}.`,
      status: targetStatus,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to process gate pass.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/activity-log', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    if (!isInchargeOrAdmin(u.role)) {
      return res.status(403).json({ detail: 'Warehouse Incharge or SuperAdmin role required.' });
    }
    const p = req.body || {};
    const whId = Number(p.warehouse_id || 0);
    if (!whId) {
      return res.status(400).json({ detail: 'warehouse_id is required.' });
    }
    const wh = await getWarehouseByIdDb(whId);
    if (!wh) {
      return res.status(404).json({ detail: 'Warehouse not found.' });
    }
    if (u.role !== 'superadmin' && wh.assignedInchargeId !== u.id) {
      return res.status(403).json({ detail: 'You are not assigned to this warehouse.' });
    }

    const summary = String(p.summary || 'Shift Inspection').trim();
    const detailed = String(p.detailed_notes || '').trim();
    const logType = String(p.log_type || 'DAILY_INSPECTION').toUpperCase();

    const [created] = await db
      .insert(inchargeLogs)
      .values({
        inchargeId: u.id,
        warehouseId: whId,
        logType,
        severity: String(p.severity || 'NORMAL').toUpperCase(),
        notes: serializeInchargeLogNotes(summary, detailed),
        temperatureC: p.temperature_c !== undefined ? Number(p.temperature_c) : null,
        humidityPercent: p.humidity_percent !== undefined ? Number(p.humidity_percent) : null,
      })
      .returning();

    const allUsers = await listAllUsersDb();
    for (const adm of allUsers.filter((x) => x.role === 'superadmin')) {
      await createNotificationDb({
        userId: adm.id,
        eventType: 'INCHARGE_ACTIVITY_LOG',
        title: `Shift Log: ${wh.title}`,
        message: `${u.fullName} filed ${logType}: ${summary}`,
        relatedType: 'incharge_log',
        relatedId: created.id,
      });
    }

    return res.json({
      message: 'Shift activity report transmitted to SuperAdmin!',
      id: created.id,
      log_type: created.logType,
      summary,
      detailed_notes: detailed,
      created_at: created.createdAt.toISOString(),
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to save activity log.';
    return res.status(500).json({ detail: message });
  }
});

router.get('/my-logs', requireUser, async (req: AuthRequest, res) => {
  try {
    const u = req.user!;
    if (!isInchargeOrAdmin(u.role)) {
      return res.status(403).json({ detail: 'Warehouse Incharge or SuperAdmin role required.' });
    }
    const [logs, allWarehouses] = await Promise.all([
      listInchargeLogsDb(),
      listAllWarehousesWithPhotosDb(),
    ]);
    const whMap = new Map(allWarehouses.map((w) => [w.id, w]));
    const filtered = logs.filter((l) => u.role === 'superadmin' || l.inchargeId === u.id);
    return res.json(
      filtered.map((l) => {
        const parsed = parseInchargeLogNotes(l.notes);
        const wh = whMap.get(l.warehouseId);
        return {
          id: l.id,
          warehouse_id: l.warehouseId,
          warehouse_title: wh?.title || 'Warehouse',
          log_type: l.logType,
          severity: l.severity,
          summary: parsed.summary,
          detailed_notes: parsed.detailed_notes,
          admin_reviewed: Boolean(l.adminFeedback),
          admin_feedback: l.adminFeedback,
          timestamp: l.createdAt.toISOString(),
          created_at: l.createdAt.toISOString(),
        };
      })
    );
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to load logs.';
    return res.status(500).json({ detail: message });
  }
});

router.post('/incident-report', requireUser, async (req: AuthRequest, res) => {
  try {
    await ensureDatabaseSeeded();
    const u = req.user!;
    const isSecurityAgency = u.role === 'security_agency';
    if (!isInchargeOrAdmin(u.role) && !isSecurityAgency) {
      return res
        .status(403)
        .json({ detail: 'Warehouse Incharge, Security Agency, or SuperAdmin role required.' });
    }
    const p = req.body || {};
    const whId = Number(p.warehouse_id || 0);
    if (!whId) {
      return res.status(400).json({ detail: 'warehouse_id is required.' });
    }
    const wh = await getWarehouseByIdDb(whId);
    if (!wh) {
      return res.status(404).json({ detail: 'Warehouse not found.' });
    }
    if (u.role === 'warehouse_incharge' && wh.assignedInchargeId !== u.id) {
      return res.status(403).json({ detail: 'You are not assigned to this warehouse.' });
    }

    const severity = String(p.severity || 'MEDIUM').toUpperCase();
    const policeAlert = Boolean(p.police_alert_dispatched) || severity === 'CRITICAL';
    const category = String(p.incident_type || p.incident_category || 'SAFETY_HAZARD').toUpperCase();
    const title = String(p.title || `${category.replace(/_/g, ' ')} Alert`).trim();
    const description = String(p.observation_notes || p.description || '').trim();
    if (!description) {
      return res.status(400).json({ detail: 'observation_notes or description is required.' });
    }

    const [created] = await db
      .insert(incidentReports)
      .values({
        reporterId: u.id,
        warehouseId: whId,
        incidentType: policeAlert ? 'POLICE_ALERT' : category,
        severity,
        title,
        description,
        status: 'OPEN',
        resolutionNotes: policeAlert ? 'Nepal Police 100 escalation dispatched' : null,
      })
      .returning();

    const allUsers = await listAllUsersDb();
    for (const adm of allUsers.filter((x) => x.role === 'superadmin')) {
      await createNotificationDb({
        userId: adm.id,
        eventType: policeAlert ? 'EMERGENCY_POLICE_ALERT' : 'FACILITY_INCIDENT_REPORT',
        title: `${severity} Incident at ${wh.title}: ${title}`,
        message: description,
        relatedType: 'incident',
        relatedId: created.id,
      });
    }
    await createNotificationDb({
      userId: wh.ownerId,
      eventType: 'FACILITY_INCIDENT_REPORT',
      title: `Facility Incident Reported (${wh.title})`,
      message: `${severity}: ${title} — ${description}`,
      relatedType: 'incident',
      relatedId: created.id,
    });

    return res.json({
      message: policeAlert
        ? 'CRITICAL incident logged and emergency escalation triggered!'
        : 'Incident logged and flagged for Admin review.',
      id: created.id,
      police_alert_dispatched: policeAlert,
    });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to log incident.';
    return res.status(500).json({ detail: message });
  }
});

export default router;
