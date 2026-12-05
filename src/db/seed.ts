import bcrypt from 'bcryptjs';
import { sql } from 'drizzle-orm';
import { db } from './index.js';
import { ensureMigrated } from './migrate.js';
import {
  bookings,
  dispatchOrders,
  drivers,
  equipmentListings,
  equipmentOperators,
  inventoryUnits,
  platformConfigs,
  securityAgencies,
  securityGuards,
  stockItems,
  taxInvoices,
  users,
  vehicles,
  warehousePhotos,
  warehouses,
} from './schema.js';

let seedPromise: Promise<void> | null = null;

export async function ensureDatabaseSeeded(): Promise<void> {
  if (!seedPromise) {
    seedPromise = runSeed().catch((err) => {
      seedPromise = null;
      console.error('Database seed failed:', err);
      throw new Error('Failed to initialize default platform catalog.', { cause: err });
    });
  }
  return seedPromise;
}

async function runSeed(): Promise<void> {
  await ensureMigrated();
  if ((process.env.SEED_DEMO_DATA || 'true').trim().toLowerCase() === 'false') {
    const cfgRows = await db.select({ id: platformConfigs.id }).from(platformConfigs).limit(1);
    if (cfgRows.length === 0) await db.insert(platformConfigs).values({});
    return;
  }
  const existingUsers = await db.select({ id: users.id }).from(users).limit(1);
  if (existingUsers.length > 0) {
    const cfg = await db.select({ id: platformConfigs.id }).from(platformConfigs).limit(1);
    if (cfg.length === 0) {
      await db.insert(platformConfigs).values({});
    }
    await ensurePhase3Seeded();
    return;
  }

  const hashSync = (pw: string) => bcrypt.hashSync(pw, 8);
  const adminPw = hashSync('Admin@123');
  const ownerPw = hashSync('Owner@123');
  const clientPw = hashSync('Client@123');
  const fleetPw = hashSync('Fleet@123');
  const inchargePw = hashSync('Incharge@123');
  const equipPw = hashSync('Equip@123');
  const secPw = hashSync('Security@123');

  await db
    .insert(users)
    .values([
      {
        id: 1,
        uid: 'seed-superadmin-1',
        email: 'admin@kwdc.com.np',
        phoneNumber: '+977-9801000001',
        fullName: 'KTM-WDC Master Admin',
        companyName: 'KTM-WDC Pvt. Ltd.',
        operatingLocation: 'Kathmandu Valley',
        hashedPassword: adminPw,
        role: 'superadmin',
        isActive: true,
        isVerified: true,
        kycStatus: 'VERIFIED',
        kycPanVat: '600987654',
      },
      {
        id: 2,
        uid: 'seed-owner-2',
        email: 'ram.shrestha@gmail.com',
        phoneNumber: '+977-9851023456',
        fullName: 'Ram Bahadur Shrestha',
        companyName: 'Shrestha Properties Nepal',
        operatingLocation: 'Kathmandu Valley',
        hashedPassword: ownerPw,
        role: 'property_owner',
        isActive: true,
        isVerified: true,
        kycStatus: 'VERIFIED',
        kycPanVat: '301122334',
        kycProfile: {
          citizenship_number: '27-01-70-01122',
          bank_name: 'Nabil Bank Ltd.',
          bank_account_number: '0110017500123',
          bank_account_name: 'Ram Bahadur Shrestha',
          bank_branch: 'Koteshwor',
        },
      },
      {
        id: 3,
        uid: 'seed-client-3',
        email: 'purchase@himalayanlogistics.com.np',
        phoneNumber: '+977-9841987654',
        fullName: 'Himalayan Organics & Traders',
        companyName: 'Himalayan Organics & Traders Pvt. Ltd.',
        operatingLocation: 'Kathmandu Valley',
        hashedPassword: clientPw,
        role: 'commercial_client',
        fleetOperatorType: 'COMMERCIAL_3PL',
        isActive: true,
        isVerified: true,
        kycStatus: 'VERIFIED',
        kycPanVat: '605544332',
        kycProfile: {
          company_name: 'Himalayan Organics & Traders Pvt. Ltd.',
          company_reg_number: 'OCR-2078-8841',
          company_pan_vat: '605544332',
          authorized_signatory_name: 'Prakash Adhikari',
        },
      },
      {
        id: 4,
        uid: 'seed-fleet-4',
        email: 'operations@kathmandufleet.com.np',
        phoneNumber: '+977-9812345678',
        fullName: 'Kathmandu Fast Express Fleet',
        companyName: 'Kathmandu Fast Express Fleet Pvt. Ltd.',
        operatingLocation: 'Kathmandu Valley',
        hashedPassword: fleetPw,
        role: 'fleet_partner',
        fleetOperatorType: 'COMMERCIAL_3PL',
        isActive: true,
        isVerified: true,
        kycStatus: 'VERIFIED',
        kycPanVat: '602233445',
      },
      {
        id: 5,
        uid: 'seed-incharge-5',
        email: 'incharge.koteshwor@kwdc.com.np',
        phoneNumber: '+977-9861234567',
        fullName: 'Suman Adhikari (Warehouse Incharge)',
        companyName: 'KTM-WDC Operations',
        operatingLocation: 'Kathmandu',
        hashedPassword: inchargePw,
        role: 'warehouse_incharge',
        isActive: true,
        isVerified: true,
        kycStatus: 'VERIFIED',
      },
      {
        id: 6,
        uid: 'seed-equip-6',
        email: 'rentals@nepalcranes.com.np',
        phoneNumber: '+977-9803344556',
        fullName: 'Bagmati Heavy Plant Hire',
        companyName: 'Bagmati Heavy Plant Hire',
        operatingLocation: 'Kathmandu',
        hashedPassword: equipPw,
        role: 'equipment_owner',
        equipmentOperatorType: 'COMMERCIAL_FLEET',
        isActive: true,
        isVerified: true,
        kycStatus: 'VERIFIED',
      },
      {
        id: 7,
        uid: 'seed-sec-7',
        email: 'contact@garudasecurity.com.np',
        phoneNumber: '+977-9807766554',
        fullName: 'Garuda Protection Services Pvt. Ltd.',
        companyName: 'Garuda Protection Services Pvt. Ltd.',
        operatingLocation: 'Kathmandu',
        hashedPassword: secPw,
        role: 'security_agency',
        isActive: true,
        isVerified: true,
        kycStatus: 'VERIFIED',
      },
    ])
    .onConflictDoNothing();

  await db
    .insert(platformConfigs)
    .values({ id: 1 })
    .onConflictDoNothing();

  await db
    .insert(warehouses)
    .values([
      {
        id: 1,
        ownerId: 2,
        title: 'Koteshwor Highway Dry Basement Storage',
        spaceType: 'RESIDENTIAL_BASEMENT',
        totalSqft: 10000,
        availableSqft: 7500,
        clearCeilingHeightFt: 11.5,
        originalInputUnit: 'SQFT',
        originalInputValue: 10000,
        monthlyRatePerSqft: 35,
        clientRatePerSqft: 35,
        minLeaseMonths: 3,
        province: 'Bagmati',
        district: 'Kathmandu',
        municipality: 'Kathmandu Metropolitan - 32',
        wardNo: 32,
        neighborhoodLandmark: 'Near Koteshwor Chowk overhead bridge, 150m inside Mahadevsthan road',
        latitude: 27.6754,
        longitude: 85.3458,
        roadAccessFt: 20,
        hasThreePhasePower: true,
        hasForkliftRamp: true,
        hasCctv: true,
        hasColdStorage: false,
        amenities: ['CCTV Surveillance', 'Loading Dock', 'Forklift', 'Electricity Backup', 'Parking Area'],
        physicalAuditStatus: 'VERIFIED_PASSED',
        physicalAuditNotes: 'Dry ventilated concrete floor, 20ft truck access, 24/7 CCTV verified.',
        assignedInchargeId: 5,
        isApproved: true,
        isAvailable: true,
        isOnMaintenanceHold: false,
        leaseContractUrl: '/api/warehouses/1/terms-pdf',
        videoUrls: [],
      },
      {
        id: 2,
        ownerId: 2,
        title: 'Patan Industrial Shutter (8 Aana Ground Floor)',
        spaceType: 'COMMERCIAL_SHUTTER',
        totalSqft: 2738,
        availableSqft: 2738,
        clearCeilingHeightFt: 12,
        originalInputUnit: 'AANA',
        originalInputValue: 8,
        monthlyRatePerSqft: 45,
        clientRatePerSqft: 45,
        minLeaseMonths: 1,
        province: 'Bagmati',
        district: 'Lalitpur',
        municipality: 'Lalitpur Metropolitan - 4',
        wardNo: 4,
        neighborhoodLandmark: 'Patan Dhoka main road, adjoining Krishna Galli',
        latitude: 27.6801,
        longitude: 85.3215,
        roadAccessFt: 24,
        hasThreePhasePower: true,
        hasForkliftRamp: false,
        hasCctv: true,
        hasColdStorage: false,
        amenities: ['CCTV Surveillance', 'Electricity Backup', 'Parking Area'],
        physicalAuditStatus: 'VERIFIED_PASSED',
        physicalAuditNotes: 'Wide commercial shutter with direct 24ft paved road frontage.',
        assignedInchargeId: 5,
        isApproved: true,
        isAvailable: true,
        isOnMaintenanceHold: false,
        leaseContractUrl: '/api/warehouses/2/terms-pdf',
        videoUrls: [],
      },
      {
        id: 3,
        ownerId: 2,
        title: 'Birgunj Dry Port High-Capacity Godown (1 Bigha Plot)',
        spaceType: 'COVERED_GODOWN',
        totalSqft: 72900,
        availableSqft: 72900,
        clearCeilingHeightFt: 22,
        originalInputUnit: 'BIGHA',
        originalInputValue: 1,
        monthlyRatePerSqft: 25,
        clientRatePerSqft: 25,
        minLeaseMonths: 6,
        province: 'Madhesh',
        district: 'Parsa',
        municipality: 'Birgunj Metropolitan - 14',
        wardNo: 14,
        neighborhoodLandmark: 'Directly on Dry Port Highway Bypass, ICP Gate 2',
        latitude: 27.0125,
        longitude: 84.8764,
        roadAccessFt: 40,
        hasThreePhasePower: true,
        hasForkliftRamp: true,
        hasCctv: true,
        hasColdStorage: true,
        tempMinC: 2,
        tempMaxC: 8,
        amenities: ['CCTV Surveillance', 'Loading Dock', 'Forklift', 'Climate Control', 'Parking Area'],
        physicalAuditStatus: 'VERIFIED_PASSED',
        physicalAuditNotes: '40ft container trailer access with cold chain zone.',
        assignedInchargeId: 5,
        isApproved: true,
        isAvailable: true,
        isOnMaintenanceHold: false,
        leaseContractUrl: '/api/warehouses/3/terms-pdf',
        videoUrls: [],
      },
      {
        id: 4,
        ownerId: 2,
        title: 'Balaju Ring Road Distribution Bay (Pending Audit)',
        spaceType: 'COVERED_GODOWN',
        totalSqft: 6000,
        availableSqft: 6000,
        clearCeilingHeightFt: 16,
        originalInputUnit: 'SQFT',
        originalInputValue: 6000,
        monthlyRatePerSqft: 38,
        clientRatePerSqft: 38,
        minLeaseMonths: 3,
        province: 'Bagmati',
        district: 'Kathmandu',
        municipality: 'Kathmandu Metropolitan - 16',
        wardNo: 16,
        neighborhoodLandmark: 'Balaju Industrial Gate, Ring Road',
        latitude: 27.7333,
        longitude: 85.3,
        roadAccessFt: 28,
        hasThreePhasePower: true,
        hasForkliftRamp: true,
        hasCctv: false,
        hasColdStorage: false,
        amenities: ['Loading Dock', 'Electricity Backup'],
        physicalAuditStatus: 'PENDING_INSPECTION',
        isApproved: false,
        isAvailable: false,
        isOnMaintenanceHold: false,
        videoUrls: [],
      },
    ])
    .onConflictDoNothing();

  await db
    .insert(warehousePhotos)
    .values([
      {
        id: 1,
        warehouseId: 1,
        photoUrl: '/static/images/logistics-campus.png',
        caption: 'Cover Photo',
        isCover: true,
        sortOrder: 0,
      },
    ])
    .onConflictDoNothing();

  const start = new Date(Date.now() - 10 * 86400_000).toISOString();
  const end = new Date(Date.now() + 80 * 86400_000).toISOString();

  await db
    .insert(bookings)
    .values([
      {
        id: 1,
        clientId: 3,
        warehouseId: 1,
        requestedSqft: 2500,
        allocatedBilledSqft: 2500,
        monthlyBaseRent: 77433.63,
        kwdcMarginAmount: 0,
        vat13Percent: 10066.37,
        totalMonthlyBill: 87500,
        status: 'ACTIVE_LEASED',
        bookingDurationType: 'MONTHLY',
        durationValue: 3,
        durationDays: 90,
        clientIntendedUse: 'Organic Tea & Spice Export Storage',
        securityDepositNpr: 87500,
        depositStatus: 'HELD',
        vatInclusiveRate: 35,
        termsAccepted: true,
        slaExpiresAt: new Date(Date.now() + 2 * 3600_000).toISOString(),
        slaStatus: 'CONFIRMED',
        adminConfirmed: true,
        advancePaymentStatus: 'PAID',
        paymentReference: 'CIPS-2083-0001',
        leaseStartDate: start,
        leaseEndDate: end,
        isGateFrozen: false,
        isForfeited: false,
      },
    ])
    .onConflictDoNothing();

  await db
    .insert(taxInvoices)
    .values([
      {
        id: 1,
        invoiceNumber: 'KWDC-2083-0001',
        storageBookingId: 1,
        freightOrderId: null,
        buyerName: 'Himalayan Organics & Traders',
        buyerPanVat: '605544332',
        sellerName: 'Kathmandu Warehousing & Distribution Center Pvt. Ltd.',
        sellerPanVat: '600987654',
        taxableBaseAmount: 77433.63,
        kwdcAdminMargin: 0,
        vat13Percent: 10066.37,
        grossTotalNpr: 87500,
        qrPayload: 'IRD_NEPAL:VAT52|INV:KWDC-2083-0001|SELLER:600987654|BUYER:605544332|TOTAL:87500.00',
        qrDataUri: '',
        paymentStatus: 'PAID',
      },
    ])
    .onConflictDoNothing();

  await db
    .insert(stockItems)
    .values([
      {
        id: 1,
        clientId: 3,
        warehouseId: 1,
        bookingId: 1,
        skuCode: 'SKU-NEP-TEA-001',
        itemName: 'Ilam Orthodox Organic Black Tea',
        category: 'Agro Commodities',
        unitType: 'CARTOON',
        totalQuantity: 200,
        reservedQuantity: 0,
        dispatchedQuantity: 0,
        verificationStatus: 'VERIFIED_IN_STORAGE',
        allocationScope: 'BAY_RACK',
        bayCode: 'B1',
        rackCode: 'R3',
        bayRackLocation: 'Bay-1 / Rack-A3',
      },
    ])
    .onConflictDoNothing();

  await db
    .insert(inventoryUnits)
    .values([
      {
        id: 1,
        stockItemId: 1,
        unitType: 'CARTOON',
        serialOrContainerNo: 'BOX-KTM-2083-0001',
        qrCodeHash: 'KWDC:CARTON:BOX-KTM-2083-0001:SKU-NEP-TEA-001:WT-20.5KG',
        grossWeightKg: 20.5,
        status: 'VERIFIED_IN_STORAGE',
        bayRackLocation: 'Bay-1 / Rack-A3',
      },
    ])
    .onConflictDoNothing();

  await db
    .insert(vehicles)
    .values([
      {
        id: 1,
        fleetPartnerId: 4,
        category: 'MINI_TRUCK',
        modelName: 'Tata Ace Gold (0.75 Ton Batta)',
        licensePlate: 'Ba 2 Kha 4491',
        bluebookNumber: 'BB-KTM-2081-9982',
        payloadCapacityKg: 750,
        volumeCapacityCft: 140,
        isVerified: true,
        isAvailable: true,
        currentLat: 27.6915,
        currentLng: 85.325,
      },
      {
        id: 2,
        fleetPartnerId: 4,
        category: 'SIX_WHEELER',
        modelName: 'Eicher Pro 3015 Heavy Truck (10 Ton)',
        licensePlate: 'Na 4 Kha 7819',
        bluebookNumber: 'BB-NAR-2079-8810',
        payloadCapacityKg: 10000,
        volumeCapacityCft: 1200,
        isVerified: true,
        isAvailable: true,
        currentLat: 27.7,
        currentLng: 85.31,
      },
    ])
    .onConflictDoNothing();

  await db
    .insert(drivers)
    .values([
      {
        id: 1,
        fleetPartnerId: 4,
        assignedVehicleId: 1,
        fullName: 'Bikram Bahadur Gurung',
        phoneNumber: '+977-9801122334',
        licenseNumber: '01-06-00445588',
        licenseCategory: 'Category B (Van / Pickup / Light 4-Wheeler)',
        idDocumentType: 'CITIZENSHIP',
        citizenshipNo: '27-01-72-01928',
        loginPin: '1234',
        kycStatus: 'VERIFIED',
        isStandby: false,
        isActive: true,
      },
    ])
    .onConflictDoNothing();

  await db
    .insert(dispatchOrders)
    .values([
      {
        id: 1,
        clientId: 3,
        fleetPartnerId: 4,
        vehicleId: 1,
        driverId: 1,
        cargoDescription: 'Organic Tea Cartons (200 Boxes)',
        requiredVehicleCategory: 'MINI_TRUCK',
        pickupAddress: 'Koteshwor Highway Dry Basement Storage',
        pickupLat: 27.6754,
        pickupLng: 85.3458,
        destinationAddress: 'Thamel Export Hub, Kathmandu',
        consigneeName: 'Sagarmatha Export House',
        consigneePhone: '+977-9841001122',
        destLat: 27.7154,
        destLng: 85.3123,
        totalDistanceKm: 8.5,
        cargoWeightKg: 700,
        baseFreightTariff: 2627.5,
        kwdcMarginAmount: 262.75,
        vat13Percent: 341.58,
        totalFareNpr: 2969.08,
        benchmarkFareNpr: 2627.5,
        clientOfferedFareNpr: 2650,
        status: 'IN_TRANSIT',
        liveLat: 27.693,
        liveLng: 85.329,
        commissionSettled: false,
      },
    ])
    .onConflictDoNothing();

  // Sync PostgreSQL serial sequences past explicit seed IDs
  const sequenceTables = [
    'users',
    'platform_configs',
    'warehouses',
    'warehouse_photos',
    'bookings',
    'tax_invoices',
    'stock_items',
    'inventory_units',
    'vehicles',
    'drivers',
    'dispatch_orders',
  ];
  for (const tbl of sequenceTables) {
    await db.execute(
      sql.raw(
        `SELECT setval(pg_get_serial_sequence('${tbl}', 'id'), COALESCE((SELECT MAX(id) FROM ${tbl}), 1), true)`
      )
    );
  }

  await ensurePhase3Seeded();
}

async function ensurePhase3Seeded(): Promise<void> {
  const existingEq = await db
    .select({ id: equipmentListings.id })
    .from(equipmentListings)
    .limit(1);
  if (existingEq.length === 0) {
    const [equipUser] = await db
      .select({ id: users.id })
      .from(users)
      .where(sql`role = 'equipment_owner'`)
      .limit(1);
    if (equipUser) {
      const [machine] = await db
        .insert(equipmentListings)
        .values({
          ownerId: equipUser.id,
          equipmentType: 'FORKLIFT',
          modelName: 'Toyota 8FD30 Diesel Forklift (3 Ton)',
          capacityTon: 3.0,
          registrationNo: 'EQ-KTM-8031',
          locationCity: 'Kathmandu',
          hourlyRateNpr: 1500,
          dailyRateNpr: 8500,
          monthlyRateNpr: 165000,
          operatorIncluded: true,
          photoUrl: '/static/images/logistics-campus.png',
          isApproved: true,
          isAvailable: true,
        })
        .returning();
      if (machine) {
        await db.insert(equipmentOperators).values({
          ownerId: equipUser.id,
          assignedEquipmentId: machine.id,
          fullName: 'Ramesh Tamang',
          phoneNumber: '+977-9804455667',
          certificationNo: 'HEAVY-FORK-2081',
          loginPin: '1234',
          isActive: true,
        });
      }
    }
  }

  const existingAgency = await db
    .select({ id: securityAgencies.id })
    .from(securityAgencies)
    .limit(1);
  if (existingAgency.length === 0) {
    const [secUser] = await db
      .select({ id: users.id, fullName: users.fullName, phoneNumber: users.phoneNumber })
      .from(users)
      .where(sql`role = 'security_agency'`)
      .limit(1);
    const [firstWh] = await db.select({ id: warehouses.id }).from(warehouses).limit(1);
    if (secUser) {
      const [agency] = await db
        .insert(securityAgencies)
        .values({
          ownerId: secUser.id,
          agencyName: secUser.fullName || 'Garuda Protection Services Pvt. Ltd.',
          homeMinistryLicenseNo: 'MOHA-SEC-2080-412',
          emergencyContactPhone: secUser.phoneNumber || '+977-9807766554',
          isVerified: true,
        })
        .onConflictDoNothing()
        .returning();
      if (agency) {
        await db.insert(securityGuards).values({
          agencyId: agency.id,
          guardName: 'Havildar Prem Bahadur Magar',
          phoneNumber: '+977-9808899001',
          assignedWarehouseId: firstWh?.id ?? null,
          shiftType: 'NIGHT_SHIFT',
          isActive: true,
        });
      }
    }
  }
}
