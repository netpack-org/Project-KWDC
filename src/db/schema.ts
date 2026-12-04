import { relations } from 'drizzle-orm';
import {
  boolean,
  doublePrecision,
  integer,
  jsonb,
  pgTable,
  serial,
  text,
  timestamp,
} from 'drizzle-orm/pg-core';

export const users = pgTable('users', {
  id: serial('id').primaryKey(),
  uid: text('uid').notNull().unique(),
  email: text('email').notNull().unique(),
  phoneNumber: text('phone_number').notNull().default(''),
  fullName: text('full_name').notNull().default(''),
  companyName: text('company_name').notNull().default(''),
  operatingLocation: text('operating_location').notNull().default('Kathmandu Valley'),
  hashedPassword: text('hashed_password').notNull().default(''),
  role: text('role').notNull().default('commercial_client'),
  fleetOperatorType: text('fleet_operator_type'),
  equipmentOperatorType: text('equipment_operator_type'),
  isActive: boolean('is_active').notNull().default(true),
  isVerified: boolean('is_verified').notNull().default(false),
  otpCode: text('otp_code'),
  otpExpiresAt: doublePrecision('otp_expires_at'),
  kycStatus: text('kyc_status').notNull().default('PENDING_SUBMISSION'),
  kycPanVat: text('kyc_pan_vat'),
  kycProfile: jsonb('kyc_profile').$type<Record<string, unknown> | null>(),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const warehouses = pgTable('warehouses', {
  id: serial('id').primaryKey(),
  ownerId: integer('owner_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  title: text('title').notNull(),
  spaceType: text('space_type').notNull().default('COVERED_GODOWN'),
  totalSqft: doublePrecision('total_sqft').notNull(),
  availableSqft: doublePrecision('available_sqft').notNull(),
  clearCeilingHeightFt: doublePrecision('clear_ceiling_height_ft').notNull().default(12),
  originalInputUnit: text('original_input_unit').notNull().default('SQFT'),
  originalInputValue: doublePrecision('original_input_value').notNull(),
  monthlyRatePerSqft: doublePrecision('monthly_rate_per_sqft').notNull(),
  clientRatePerSqft: doublePrecision('client_rate_per_sqft'),
  minLeaseMonths: integer('min_lease_months').notNull().default(1),
  province: text('province').notNull().default('Bagmati'),
  district: text('district').notNull().default('Kathmandu'),
  municipality: text('municipality').notNull().default('Kathmandu'),
  wardNo: integer('ward_no').notNull().default(1),
  neighborhoodLandmark: text('neighborhood_landmark').notNull().default(''),
  latitude: doublePrecision('latitude').notNull().default(27.7172),
  longitude: doublePrecision('longitude').notNull().default(85.324),
  roadAccessFt: doublePrecision('road_access_ft').notNull().default(20),
  hasThreePhasePower: boolean('has_three_phase_power').notNull().default(false),
  hasForkliftRamp: boolean('has_forklift_ramp').notNull().default(false),
  hasCctv: boolean('has_cctv').notNull().default(false),
  hasColdStorage: boolean('has_cold_storage').notNull().default(false),
  hasSecurityGuard: boolean('has_security_guard').notNull().default(false),
  hasRaisedDock: boolean('has_raised_dock').notNull().default(false),
  hasFireSafety: boolean('has_fire_safety').notNull().default(false),
  tempMinC: doublePrecision('temp_min_c'),
  tempMaxC: doublePrecision('temp_max_c'),
  amenities: jsonb('amenities').$type<string[]>().notNull().default([]),
  physicalAuditStatus: text('physical_audit_status').notNull().default('PENDING_INSPECTION'),
  physicalAuditNotes: text('physical_audit_notes'),
  assignedInchargeId: integer('assigned_incharge_id').references(() => users.id, {
    onDelete: 'set null',
  }),
  isApproved: boolean('is_approved').notNull().default(false),
  isAvailable: boolean('is_available').notNull().default(false),
  isOnMaintenanceHold: boolean('is_on_maintenance_hold').notNull().default(false),
  holdReasonNote: text('hold_reason_note'),
  leaseContractUrl: text('lease_contract_url'),
  propertyDocUrl: text('property_doc_url'),
  videoUrls: jsonb('video_urls').$type<string[]>().notNull().default([]),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const warehousePhotos = pgTable('warehouse_photos', {
  id: serial('id').primaryKey(),
  warehouseId: integer('warehouse_id')
    .references(() => warehouses.id, { onDelete: 'cascade' })
    .notNull(),
  photoUrl: text('photo_url').notNull(),
  caption: text('caption').notNull().default(''),
  isCover: boolean('is_cover').notNull().default(false),
  sortOrder: integer('sort_order').notNull().default(0),
});

export const bookings = pgTable('bookings', {
  id: serial('id').primaryKey(),
  clientId: integer('client_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  warehouseId: integer('warehouse_id')
    .references(() => warehouses.id, { onDelete: 'cascade' })
    .notNull(),
  requestedSqft: doublePrecision('requested_sqft').notNull(),
  allocatedBilledSqft: doublePrecision('allocated_billed_sqft').notNull(),
  monthlyBaseRent: doublePrecision('monthly_base_rent').notNull(),
  kwdcMarginAmount: doublePrecision('kwdc_margin_amount').notNull().default(0),
  vat13Percent: doublePrecision('vat_13_percent').notNull(),
  totalMonthlyBill: doublePrecision('total_monthly_bill').notNull(),
  status: text('status').notNull().default('PENDING_REVIEW'),
  bookingDurationType: text('booking_duration_type').notNull().default('MONTHLY'),
  durationValue: integer('duration_value').notNull().default(3),
  durationDays: integer('duration_days').notNull().default(90),
  clientIntendedUse: text('client_intended_use').notNull().default('Commercial Freight'),
  securityDepositNpr: doublePrecision('security_deposit_npr').notNull().default(0),
  depositStatus: text('deposit_status').notNull().default('NONE'),
  vatInclusiveRate: doublePrecision('vat_inclusive_rate').notNull().default(35),
  termsAccepted: boolean('terms_accepted').notNull().default(true),
  slaExpiresAt: text('sla_expires_at').notNull(),
  slaStatus: text('sla_status').notNull().default('HOLD_ACTIVE'),
  adminConfirmed: boolean('admin_confirmed').notNull().default(false),
  advancePaymentStatus: text('advance_payment_status').notNull().default('PAYMENT_DUE'),
  paymentReference: text('payment_reference'),
  leaseStartDate: text('lease_start_date'),
  leaseEndDate: text('lease_end_date'),
  isGateFrozen: boolean('is_gate_frozen').notNull().default(false),
  isForfeited: boolean('is_forfeited').notNull().default(false),
  lastReminderStage: text('last_reminder_stage'),
  lastReminderAt: timestamp('last_reminder_at'),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const taxInvoices = pgTable('tax_invoices', {
  id: serial('id').primaryKey(),
  invoiceNumber: text('invoice_number').notNull().unique(),
  storageBookingId: integer('storage_booking_id').references(() => bookings.id, {
    onDelete: 'set null',
  }),
  freightOrderId: integer('freight_order_id'),
  buyerName: text('buyer_name').notNull(),
  buyerPanVat: text('buyer_pan_vat'),
  sellerName: text('seller_name').notNull(),
  sellerPanVat: text('seller_pan_vat').notNull(),
  taxableBaseAmount: doublePrecision('taxable_base_amount').notNull(),
  kwdcAdminMargin: doublePrecision('kwdc_admin_margin').notNull().default(0),
  vat13Percent: doublePrecision('vat_13_percent').notNull(),
  grossTotalNpr: doublePrecision('gross_total_npr').notNull(),
  qrPayload: text('qr_payload').notNull(),
  qrDataUri: text('qr_data_uri').notNull().default(''),
  paymentStatus: text('payment_status').notNull().default('UNPAID'),
  issuedAt: timestamp('issued_at').defaultNow().notNull(),
});

export const stockItems = pgTable('stock_items', {
  id: serial('id').primaryKey(),
  clientId: integer('client_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  warehouseId: integer('warehouse_id')
    .references(() => warehouses.id, { onDelete: 'cascade' })
    .notNull(),
  bookingId: integer('booking_id').references(() => bookings.id, { onDelete: 'set null' }),
  skuCode: text('sku_code').notNull(),
  itemName: text('item_name').notNull(),
  category: text('category').notNull().default('General Merchandise'),
  unitType: text('unit_type').notNull().default('CARTOON'),
  totalQuantity: integer('total_quantity').notNull().default(1),
  reservedQuantity: integer('reserved_quantity').notNull().default(0),
  dispatchedQuantity: integer('dispatched_quantity').notNull().default(0),
  verificationStatus: text('verification_status').notNull().default('PENDING_DOCK_VERIFICATION'),
  allocationScope: text('allocation_scope').notNull().default('BAY_RACK'),
  bayCode: text('bay_code'),
  rackCode: text('rack_code'),
  bayRackLocation: text('bay_rack_location').notNull().default('Zone A / Bay-1'),
  packingListDocUrl: text('packing_list_doc_url'),
  inwardDate: timestamp('inward_date').defaultNow().notNull(),
});

export const inventoryUnits = pgTable('inventory_units', {
  id: serial('id').primaryKey(),
  stockItemId: integer('stock_item_id')
    .references(() => stockItems.id, { onDelete: 'cascade' })
    .notNull(),
  unitType: text('unit_type').notNull().default('CARTOON'),
  serialOrContainerNo: text('serial_or_container_no').notNull(),
  qrCodeHash: text('qr_code_hash').notNull().unique(),
  grossWeightKg: doublePrecision('gross_weight_kg').notNull().default(25),
  status: text('status').notNull().default('PENDING_DOCK_VERIFICATION'),
  bayRackLocation: text('bay_rack_location').notNull().default('Zone A / Bay-1'),
});

export const vehicles = pgTable('vehicles', {
  id: serial('id').primaryKey(),
  fleetPartnerId: integer('fleet_partner_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  category: text('category').notNull(),
  modelName: text('model_name').notNull(),
  licensePlate: text('license_plate').notNull(),
  bluebookNumber: text('bluebook_number').notNull(),
  bluebookPhotoUrl: text('bluebook_photo_url'),
  payloadCapacityKg: doublePrecision('payload_capacity_kg').notNull(),
  volumeCapacityCft: doublePrecision('volume_capacity_cft').notNull(),
  isVerified: boolean('is_verified').notNull().default(true),
  isAvailable: boolean('is_available').notNull().default(true),
  currentLat: doublePrecision('current_lat'),
  currentLng: doublePrecision('current_lng'),
});

export const drivers = pgTable('drivers', {
  id: serial('id').primaryKey(),
  fleetPartnerId: integer('fleet_partner_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  assignedVehicleId: integer('assigned_vehicle_id').references(() => vehicles.id, {
    onDelete: 'set null',
  }),
  fullName: text('full_name').notNull(),
  phoneNumber: text('phone_number').notNull(),
  licenseNumber: text('license_number').notNull(),
  licenseCategory: text('license_category').notNull(),
  licenseCategories: jsonb('license_categories').$type<string[]>().notNull().default([]),
  idDocumentType: text('id_document_type').notNull().default('CITIZENSHIP'),
  citizenshipNo: text('citizenship_no').notNull(),
  idDocFrontUrl: text('id_doc_front_url'),
  idDocBackUrl: text('id_doc_back_url'),
  licensePhotoFrontUrl: text('license_photo_front_url'),
  licensePhotoBackUrl: text('license_photo_back_url'),
  bloodGroup: text('blood_group'),
  emergencyContactName: text('emergency_contact_name'),
  emergencyContactPhone: text('emergency_contact_phone'),
  hasCleanTrafficRecord: boolean('has_clean_traffic_record').notNull().default(true),
  isSelfDriver: boolean('is_self_driver').notNull().default(false),
  loginPin: text('login_pin').notNull().default('1234'),
  pinOtpCode: text('pin_otp_code'),
  pinOtpExpiresAt: doublePrecision('pin_otp_expires_at'),
  kycStatus: text('kyc_status').notNull().default('VERIFIED'),
  isStandby: boolean('is_standby').notNull().default(false),
  isActive: boolean('is_active').notNull().default(true),
});

export const dispatchOrders = pgTable('dispatch_orders', {
  id: serial('id').primaryKey(),
  clientId: integer('client_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  fleetPartnerId: integer('fleet_partner_id').references(() => users.id, {
    onDelete: 'set null',
  }),
  vehicleId: integer('vehicle_id').references(() => vehicles.id, { onDelete: 'set null' }),
  driverId: integer('driver_id').references(() => drivers.id, { onDelete: 'set null' }),
  cargoDescription: text('cargo_description').notNull(),
  requiredVehicleCategory: text('required_vehicle_category').notNull().default('MINI_TRUCK'),
  pickupAddress: text('pickup_address').notNull(),
  pickupPhone: text('pickup_phone'),
  pickupLat: doublePrecision('pickup_lat').notNull().default(27.7172),
  pickupLng: doublePrecision('pickup_lng').notNull().default(85.324),
  destinationAddress: text('destination_address').notNull(),
  consigneeName: text('consignee_name').notNull(),
  consigneePhone: text('consignee_phone').notNull(),
  destLat: doublePrecision('dest_lat').notNull().default(27.68),
  destLng: doublePrecision('dest_lng').notNull().default(85.32),
  totalDistanceKm: doublePrecision('total_distance_km').notNull().default(8.5),
  cargoWeightKg: doublePrecision('cargo_weight_kg').notNull().default(1000),
  baseFreightTariff: doublePrecision('base_freight_tariff').notNull(),
  kwdcMarginAmount: doublePrecision('kwdc_margin_amount').notNull().default(0),
  vat13Percent: doublePrecision('vat_13_percent').notNull().default(0),
  totalFareNpr: doublePrecision('total_fare_npr').notNull(),
  benchmarkFareNpr: doublePrecision('benchmark_fare_npr').notNull(),
  clientOfferedFareNpr: doublePrecision('client_offered_fare_npr').notNull(),
  status: text('status').notNull().default('REQUESTED'),
  deliveryOtp: text('delivery_otp'),
  reassignmentReason: text('reassignment_reason'),
  podRemarks: text('pod_remarks'),
  podPhotoUrl: text('pod_photo_url'),
  completedAt: timestamp('completed_at'),
  liveLat: doublePrecision('live_lat'),
  liveLng: doublePrecision('live_lng'),
  commissionSettled: boolean('commission_settled').notNull().default(false),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const notifications = pgTable('notifications', {
  id: serial('id').primaryKey(),
  userId: integer('user_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  eventType: text('event_type').notNull(),
  title: text('title').notNull(),
  message: text('message').notNull(),
  relatedType: text('related_type'),
  relatedId: integer('related_id'),
  isRead: boolean('is_read').notNull().default(false),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const savedAddresses = pgTable('saved_addresses', {
  id: serial('id').primaryKey(),
  userId: integer('user_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  label: text('label').notNull().default('Saved Location'),
  address: text('address').notNull().default(''),
  contactName: text('contact_name').notNull().default(''),
  contactPhone: text('contact_phone').notNull().default(''),
  lat: doublePrecision('lat').notNull().default(27.7172),
  lng: doublePrecision('lng').notNull().default(85.324),
});

export const platformConfigs = pgTable('platform_configs', {
  id: serial('id').primaryKey(),
  platformMarginPercent: doublePrecision('platform_margin_percent').notNull().default(10.0),
  flagDropVanPickup: doublePrecision('flag_drop_van_pickup').notNull().default(1200.0),
  flagDropMiniTruck: doublePrecision('flag_drop_mini_truck').notNull().default(1800.0),
  flagDropHeavyTruck: doublePrecision('flag_drop_heavy_truck').notNull().default(3200.0),
  flagDropContainerTrailer: doublePrecision('flag_drop_container_trailer').notNull().default(5000.0),
  ratePerKmVanPickup: doublePrecision('rate_per_km_van_pickup').notNull().default(65.0),
  ratePerKmMiniTruck: doublePrecision('rate_per_km_mini_truck').notNull().default(85.0),
  ratePerKmHeavyTruck: doublePrecision('rate_per_km_heavy_truck').notNull().default(125.0),
  ratePerKmContainerTrailer: doublePrecision('rate_per_km_container_trailer').notNull().default(175.0),
  weightRatePerTonne: doublePrecision('weight_rate_per_tonne').notNull().default(150.0),
  vatRatePercent: doublePrecision('vat_rate_percent').notNull().default(13.0),
  fuelMultiplier: doublePrecision('fuel_multiplier').notNull().default(1.0),
  rateGuidanceJson: jsonb('rate_guidance_json').$type<Record<string, { min: number; max: number }> | null>(),
});

export const uploadedMedia = pgTable('uploaded_media', {
  id: serial('id').primaryKey(),
  uploaderId: integer('uploader_id').references(() => users.id, { onDelete: 'set null' }),
  category: text('category').notNull().default('general'),
  originalFilename: text('original_filename').notNull(),
  mimeType: text('mime_type').notNull(),
  sizeBytes: integer('size_bytes').notNull(),
  dataBase64: text('data_base64').notNull(),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const gatePasses = pgTable('gate_passes', {
  id: serial('id').primaryKey(),
  passToken: text('pass_token').notNull().unique(),
  clientId: integer('client_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  warehouseId: integer('warehouse_id')
    .references(() => warehouses.id, { onDelete: 'cascade' })
    .notNull(),
  bookingId: integer('booking_id').references(() => bookings.id, { onDelete: 'set null' }),
  stockItemId: integer('stock_item_id').references(() => stockItems.id, { onDelete: 'set null' }),
  passType: text('pass_type').notNull().default('INWARD'),
  quantity: integer('quantity').notNull().default(1),
  vehiclePlate: text('vehicle_plate').notNull().default(''),
  driverName: text('driver_name').notNull().default(''),
  driverPhone: text('driver_phone').notNull().default(''),
  scheduledTime: text('scheduled_time'),
  status: text('status').notNull().default('PENDING'),
  inchargeNotes: text('incharge_notes'),
  processedById: integer('processed_by_id').references(() => users.id, { onDelete: 'set null' }),
  processedAt: timestamp('processed_at'),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const stockMovements = pgTable('stock_movements', {
  id: serial('id').primaryKey(),
  stockItemId: integer('stock_item_id')
    .references(() => stockItems.id, { onDelete: 'cascade' })
    .notNull(),
  warehouseId: integer('warehouse_id')
    .references(() => warehouses.id, { onDelete: 'cascade' })
    .notNull(),
  clientId: integer('client_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  movementType: text('movement_type').notNull().default('INWARD'),
  quantity: integer('quantity').notNull().default(0),
  referenceToken: text('reference_token'),
  remarks: text('remarks'),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const inchargeLogs = pgTable('incharge_logs', {
  id: serial('id').primaryKey(),
  inchargeId: integer('incharge_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  warehouseId: integer('warehouse_id')
    .references(() => warehouses.id, { onDelete: 'cascade' })
    .notNull(),
  logType: text('log_type').notNull().default('DAILY_INSPECTION'),
  severity: text('severity').notNull().default('NORMAL'),
  notes: text('notes').notNull(),
  temperatureC: doublePrecision('temperature_c'),
  humidityPercent: doublePrecision('humidity_percent'),
  photoUrls: jsonb('photo_urls').$type<string[]>().notNull().default([]),
  adminFeedback: text('admin_feedback'),
  feedbackById: integer('feedback_by_id').references(() => users.id, { onDelete: 'set null' }),
  feedbackAt: timestamp('feedback_at'),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const incidentReports = pgTable('incident_reports', {
  id: serial('id').primaryKey(),
  reporterId: integer('reporter_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  warehouseId: integer('warehouse_id')
    .references(() => warehouses.id, { onDelete: 'cascade' })
    .notNull(),
  incidentType: text('incident_type').notNull().default('SAFETY_HAZARD'),
  severity: text('severity').notNull().default('MEDIUM'),
  title: text('title').notNull(),
  description: text('description').notNull(),
  photoUrls: jsonb('photo_urls').$type<string[]>().notNull().default([]),
  status: text('status').notNull().default('OPEN'),
  resolutionNotes: text('resolution_notes'),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const dispatchCounterOffers = pgTable('dispatch_counter_offers', {
  id: serial('id').primaryKey(),
  orderId: integer('order_id')
    .references(() => dispatchOrders.id, { onDelete: 'cascade' })
    .notNull(),
  fleetPartnerId: integer('fleet_partner_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  driverId: integer('driver_id').references(() => drivers.id, { onDelete: 'set null' }),
  proposedFareNpr: doublePrecision('proposed_fare_npr').notNull(),
  notes: text('notes'),
  status: text('status').notNull().default('PENDING'),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const dispatchRouteStops = pgTable('dispatch_route_stops', {
  id: serial('id').primaryKey(),
  orderId: integer('order_id')
    .references(() => dispatchOrders.id, { onDelete: 'cascade' })
    .notNull(),
  stopOrder: integer('stop_order').notNull().default(1),
  stopType: text('stop_type').notNull().default('PICKUP'),
  address: text('address').notNull(),
  contactName: text('contact_name'),
  contactPhone: text('contact_phone'),
  status: text('status').notNull().default('PENDING'),
  completedAt: timestamp('completed_at'),
});

export const warehouseChangeRequests = pgTable('warehouse_change_requests', {
  id: serial('id').primaryKey(),
  warehouseId: integer('warehouse_id')
    .references(() => warehouses.id, { onDelete: 'cascade' })
    .notNull(),
  ownerId: integer('owner_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  requestType: text('request_type').notNull().default('UPDATE_SPECS'),
  proposedPayload: jsonb('proposed_payload')
    .$type<Record<string, unknown>>()
    .notNull()
    .default({}),
  reason: text('reason').notNull().default(''),
  status: text('status').notNull().default('PENDING'),
  adminNotes: text('admin_notes'),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const scheduleRequests = pgTable('schedule_requests', {
  id: serial('id').primaryKey(),
  clientId: integer('client_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  preferredArea: text('preferred_area').notNull().default('Kathmandu Valley'),
  spaceType: text('space_type').notNull().default('COVERED_GODOWN'),
  requiredSqft: doublePrecision('required_sqft').notNull().default(1000),
  expectedStartDate: text('expected_start_date').notNull().default(''),
  durationMonths: integer('duration_months').notNull().default(3),
  maxBudgetRate: doublePrecision('max_budget_rate'),
  cargoType: text('cargo_type').notNull().default('General Commercial Cargo'),
  notes: text('notes'),
  status: text('status').notNull().default('OPEN'),
  matchedWarehouseId: integer('matched_warehouse_id').references(() => warehouses.id, {
    onDelete: 'set null',
  }),
  adminNotes: text('admin_notes'),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const featureRequests = pgTable('feature_requests', {
  id: serial('id').primaryKey(),
  clientId: integer('client_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  warehouseId: integer('warehouse_id')
    .references(() => warehouses.id, { onDelete: 'cascade' })
    .notNull(),
  bookingId: integer('booking_id').references(() => bookings.id, { onDelete: 'set null' }),
  requestedFeature: text('requested_feature').notNull(),
  justification: text('justification').notNull().default(''),
  status: text('status').notNull().default('PENDING'),
  adminNotes: text('admin_notes'),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const ownerPayouts = pgTable('owner_payouts', {
  id: serial('id').primaryKey(),
  bookingId: integer('booking_id')
    .references(() => bookings.id, { onDelete: 'cascade' })
    .notNull(),
  ownerId: integer('owner_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  warehouseId: integer('warehouse_id')
    .references(() => warehouses.id, { onDelete: 'cascade' })
    .notNull(),
  periodLabel: text('period_label').notNull().default('Current Cycle'),
  grossRentNpr: doublePrecision('gross_rent_npr').notNull(),
  platformFee10Pct: doublePrecision('platform_fee_10_pct').notNull(),
  tds10Pct: doublePrecision('tds_10_pct').notNull(),
  netDepositNpr: doublePrecision('net_deposit_npr').notNull(),
  tdsCertificateNo: text('tds_certificate_no'),
  paymentReference: text('payment_reference'),
  status: text('status').notNull().default('READY_FOR_DISBURSEMENT'),
  disbursedAt: timestamp('disbursed_at'),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const auctions = pgTable('auctions', {
  id: serial('id').primaryKey(),
  bookingId: integer('booking_id')
    .references(() => bookings.id, { onDelete: 'cascade' })
    .notNull(),
  warehouseId: integer('warehouse_id')
    .references(() => warehouses.id, { onDelete: 'cascade' })
    .notNull(),
  clientId: integer('client_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  overdueAmountNpr: doublePrecision('overdue_amount_npr').notNull().default(0),
  reservePriceNpr: doublePrecision('reserve_price_npr').notNull().default(0),
  highestBidNpr: doublePrecision('highest_bid_npr').notNull().default(0),
  winnerName: text('winner_name'),
  status: text('status').notNull().default('NOTICE_ISSUED'),
  notes: text('notes'),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const smsOutbox = pgTable('sms_outbox', {
  id: serial('id').primaryKey(),
  recipientPhone: text('recipient_phone').notNull(),
  recipientRole: text('recipient_role').notNull().default('DRIVER'),
  message: text('message').notNull(),
  purpose: text('purpose').notNull().default('PIN_RESET_OTP'),
  status: text('status').notNull().default('LOGGED'),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const equipmentListings = pgTable('equipment_listings', {
  id: serial('id').primaryKey(),
  ownerId: integer('owner_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  equipmentType: text('equipment_type').notNull().default('FORKLIFT'),
  modelName: text('model_name').notNull(),
  capacityTon: doublePrecision('capacity_ton').notNull().default(3.0),
  registrationNo: text('registration_no').notNull().default(''),
  locationCity: text('location_city').notNull().default('Kathmandu'),
  hourlyRateNpr: doublePrecision('hourly_rate_npr').notNull().default(1500),
  dailyRateNpr: doublePrecision('daily_rate_npr').notNull().default(8500),
  monthlyRateNpr: doublePrecision('monthly_rate_npr').notNull().default(165000),
  operatorIncluded: boolean('operator_included').notNull().default(true),
  photoUrl: text('photo_url'),
  isApproved: boolean('is_approved').notNull().default(false),
  isAvailable: boolean('is_available').notNull().default(true),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const equipmentOperators = pgTable('equipment_operators', {
  id: serial('id').primaryKey(),
  ownerId: integer('owner_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  assignedEquipmentId: integer('assigned_equipment_id').references(
    () => equipmentListings.id,
    { onDelete: 'set null' }
  ),
  fullName: text('full_name').notNull(),
  phoneNumber: text('phone_number').notNull(),
  certificationNo: text('certification_no').notNull().default('HEAVY-OP-VERIFIED'),
  loginPin: text('login_pin').notNull().default('1234'),
  pinOtpCode: text('pin_otp_code'),
  pinOtpExpiresAt: doublePrecision('pin_otp_expires_at'),
  isActive: boolean('is_active').notNull().default(true),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const equipmentRentals = pgTable('equipment_rentals', {
  id: serial('id').primaryKey(),
  jobRef: text('job_ref').notNull().unique(),
  equipmentId: integer('equipment_id')
    .references(() => equipmentListings.id, { onDelete: 'cascade' })
    .notNull(),
  clientId: integer('client_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  operatorId: integer('operator_id').references(() => equipmentOperators.id, {
    onDelete: 'set null',
  }),
  siteAddress: text('site_address').notNull(),
  durationType: text('duration_type').notNull().default('DAILY'),
  durationUnits: integer('duration_units').notNull().default(1),
  baseCostNpr: doublePrecision('base_cost_npr').notNull(),
  kwdcMarginNpr: doublePrecision('kwdc_margin_npr').notNull().default(0),
  totalCostNpr: doublePrecision('total_cost_npr').notNull(),
  commissionSettled: boolean('commission_settled').notNull().default(false),
  status: text('status').notNull().default('CONFIRMED'),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const insurancePolicies = pgTable('insurance_policies', {
  id: serial('id').primaryKey(),
  policyNumber: text('policy_number').notNull().unique(),
  clientId: integer('client_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  warehouseId: integer('warehouse_id')
    .references(() => warehouses.id, { onDelete: 'cascade' })
    .notNull(),
  commodityType: text('commodity_type').notNull(),
  declaredValuationNpr: doublePrecision('declared_valuation_npr').notNull(),
  manifestSummary: text('manifest_summary').notNull().default(''),
  invoiceDocumentRef: text('invoice_document_ref'),
  underwriterName: text('underwriter_name'),
  coverageScope: text('coverage_scope')
    .notNull()
    .default('Fire, Flood, Earthquake, Burglary'),
  premiumRatePercent: doublePrecision('premium_rate_percent').notNull().default(0.25),
  totalPayableNpr: doublePrecision('total_payable_npr').notNull().default(0),
  durationMonths: integer('duration_months').notNull().default(12),
  status: text('status').notNull().default('UNDER_REVIEW'),
  paymentStatus: text('payment_status').notNull().default('PENDING'),
  paymentMethod: text('payment_method'),
  paymentRef: text('payment_ref'),
  adminNotes: text('admin_notes'),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const insuranceClaims = pgTable('insurance_claims', {
  id: serial('id').primaryKey(),
  claimNumber: text('claim_number').notNull().unique(),
  policyId: integer('policy_id')
    .references(() => insurancePolicies.id, { onDelete: 'cascade' })
    .notNull(),
  clientId: integer('client_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull(),
  warehouseId: integer('warehouse_id')
    .references(() => warehouses.id, { onDelete: 'cascade' })
    .notNull(),
  incidentType: text('incident_type').notNull().default('OTHER'),
  incidentDate: text('incident_date').notNull(),
  claimAmountNpr: doublePrecision('claim_amount_npr').notNull(),
  approvedPayoutNpr: doublePrecision('approved_payout_npr').notNull().default(0),
  description: text('description').notNull(),
  status: text('status').notNull().default('SUBMITTED'),
  adminNotes: text('admin_notes'),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const securityAgencies = pgTable('security_agencies', {
  id: serial('id').primaryKey(),
  ownerId: integer('owner_id')
    .references(() => users.id, { onDelete: 'cascade' })
    .notNull()
    .unique(),
  agencyName: text('agency_name').notNull(),
  homeMinistryLicenseNo: text('home_ministry_license_no').notNull(),
  emergencyContactPhone: text('emergency_contact_phone').notNull(),
  isVerified: boolean('is_verified').notNull().default(false),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const securityGuards = pgTable('security_guards', {
  id: serial('id').primaryKey(),
  agencyId: integer('agency_id')
    .references(() => securityAgencies.id, { onDelete: 'cascade' })
    .notNull(),
  guardName: text('guard_name').notNull(),
  phoneNumber: text('phone_number').notNull(),
  assignedWarehouseId: integer('assigned_warehouse_id').references(() => warehouses.id, {
    onDelete: 'set null',
  }),
  shiftType: text('shift_type').notNull().default('NIGHT_SHIFT'),
  isActive: boolean('is_active').notNull().default(true),
  createdAt: timestamp('created_at').defaultNow().notNull(),
});

export const securityPatrolLogs = pgTable('security_patrol_logs', {
  id: serial('id').primaryKey(),
  agencyId: integer('agency_id')
    .references(() => securityAgencies.id, { onDelete: 'cascade' })
    .notNull(),
  warehouseId: integer('warehouse_id')
    .references(() => warehouses.id, { onDelete: 'cascade' })
    .notNull(),
  guardId: integer('guard_id').references(() => securityGuards.id, {
    onDelete: 'set null',
  }),
  perimeterStatus: text('perimeter_status').notNull().default('ALL_CLEAR_SEAL_INTACT'),
  shiftType: text('shift_type').notNull().default('NIGHT_SHIFT'),
  notes: text('notes').notNull().default(''),
  loggedAt: timestamp('logged_at').defaultNow().notNull(),
});

export const usersRelations = relations(users, ({ many }) => ({
  warehouses: many(warehouses),
  bookings: many(bookings),
  vehicles: many(vehicles),
  drivers: many(drivers),
  dispatchOrders: many(dispatchOrders),
  notifications: many(notifications),
  savedAddresses: many(savedAddresses),
}));

export const warehousesRelations = relations(warehouses, ({ one, many }) => ({
  owner: one(users, { fields: [warehouses.ownerId], references: [users.id] }),
  photos: many(warehousePhotos),
  bookings: many(bookings),
  stockItems: many(stockItems),
}));

export const warehousePhotosRelations = relations(warehousePhotos, ({ one }) => ({
  warehouse: one(warehouses, { fields: [warehousePhotos.warehouseId], references: [warehouses.id] }),
}));

export const bookingsRelations = relations(bookings, ({ one }) => ({
  client: one(users, { fields: [bookings.clientId], references: [users.id] }),
  warehouse: one(warehouses, { fields: [bookings.warehouseId], references: [warehouses.id] }),
}));

export const stockItemsRelations = relations(stockItems, ({ one, many }) => ({
  client: one(users, { fields: [stockItems.clientId], references: [users.id] }),
  warehouse: one(warehouses, { fields: [stockItems.warehouseId], references: [warehouses.id] }),
  units: many(inventoryUnits),
}));

export const inventoryUnitsRelations = relations(inventoryUnits, ({ one }) => ({
  stockItem: one(stockItems, { fields: [inventoryUnits.stockItemId], references: [stockItems.id] }),
}));
