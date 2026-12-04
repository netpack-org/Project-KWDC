import QRCode from 'qrcode';

export interface FreightConfigValues {
  platform_margin_percent: number;
  flag_drop_van_pickup: number;
  flag_drop_mini_truck: number;
  flag_drop_heavy_truck: number;
  flag_drop_container_trailer: number;
  rate_per_km_van_pickup: number;
  rate_per_km_mini_truck: number;
  rate_per_km_heavy_truck: number;
  rate_per_km_container_trailer: number;
  weight_rate_per_tonne: number;
  vat_rate_percent: number;
  fuel_multiplier: number;
}

export const DEFAULT_FREIGHT_CONFIG: FreightConfigValues = {
  platform_margin_percent: 10.0,
  flag_drop_van_pickup: 1200.0,
  flag_drop_mini_truck: 1800.0,
  flag_drop_heavy_truck: 3200.0,
  flag_drop_container_trailer: 5000.0,
  rate_per_km_van_pickup: 65.0,
  rate_per_km_mini_truck: 85.0,
  rate_per_km_heavy_truck: 125.0,
  rate_per_km_container_trailer: 175.0,
  weight_rate_per_tonne: 150.0,
  vat_rate_percent: 13.0,
  fuel_multiplier: 1.0,
};

const SQFT_CONVERSIONS: Record<string, number> = {
  sqft: 1.0,
  sqm: 10.7639104,
  aana: 342.25,
  ropani: 5476.0,
  kattha: 3645.0,
  bigha: 72900.0,
  dhur: 182.25,
};

export function toSqft(value: number, unit = 'sqft', ceilingHeightFt = 10.0): number {
  const u = (unit || 'sqft').toLowerCase().trim();
  if (u === 'cuft') {
    const h = Math.max(Number(ceilingHeightFt || 1.0), 1.0);
    return Math.round((Number(value || 0) / h) * 100) / 100;
  }
  const factor = SQFT_CONVERSIONS[u] ?? 1.0;
  return Math.round(Number(value || 0) * factor * 100) / 100;
}

export function fromSqftToAll(sqft: number, ceilingHeightFt = 10.0) {
  const v = Number(sqft || 0);
  const h = Number(ceilingHeightFt || 0);
  return {
    sqft: Math.round(v * 100) / 100,
    sqm: Math.round((v / SQFT_CONVERSIONS.sqm) * 100) / 100,
    cuft: h > 0 ? Math.round(v * h * 100) / 100 : 0,
    aana: Math.round((v / 342.25) * 100) / 100,
    ropani: Math.round((v / 5476.0) * 1000) / 1000,
    bigha: Math.round((v / 72900.0) * 1000) / 1000,
    kattha: Math.round((v / 3645.0) * 100) / 100,
    dhur: Math.round((v / 182.25) * 10) / 10,
    ceiling_height_ft: h,
    traditional_hill_str: `${Math.floor(v / 5476)} Ropani, ${Math.round(((v % 5476) / 342.25) * 10) / 10} Aana`,
    traditional_terai_str: `${Math.floor(v / 72900)} Bigha, ${Math.round(((v % 72900) / 3645) * 10) / 10} Kattha`,
  };
}

export function calculateFlexibleStorageCost(
  allocatedSqft: number,
  monthlyRatePerSqft: number,
  bookingDurationType = 'MONTHLY',
  durationValue = 3
) {
  let dtype = (bookingDurationType || 'MONTHLY').toUpperCase();
  const val = Math.max(1, parseInt(String(durationValue || 1), 10) || 1);
  const rate = Number(monthlyRatePerSqft || 45.0);
  const sqft = Number(allocatedSqft || 100.0);

  let unitRate = rate;
  let grossRent = 0;
  let durationDays = val * 30;
  let billingLabel = '';
  let securityDeposit = 0;

  if (dtype === 'DAILY') {
    unitRate = Math.round((rate / 30.0) * 1.25 * 100) / 100;
    grossRent = Math.round(sqft * unitRate * val * 100) / 100;
    durationDays = val;
    billingLabel = `${val} Day(s) Micro-Staging (100% Upfront Prior Payment, VAT Inc.)`;
  } else if (dtype === 'WEEKLY') {
    unitRate = Math.round((rate / 4.0) * 1.10 * 100) / 100;
    grossRent = Math.round(sqft * unitRate * val * 100) / 100;
    durationDays = val * 7;
    billingLabel = `${val} Week(s) Short-Term Hold (100% Upfront Prior Payment, VAT Inc.)`;
  } else {
    dtype = 'MONTHLY';
    unitRate = rate;
    grossRent = Math.round(sqft * rate * 100) / 100;
    durationDays = val * 30;
    billingLabel = `${val} Month(s) Enterprise Lease (1st Mo Advance + 1 Mo Refundable Deposit)`;
    securityDeposit = grossRent;
  }

  const totalBill = Math.round(grossRent * 100) / 100;
  const taxable = Math.round((totalBill / 1.13) * 100) / 100;
  const vat13 = Math.round((totalBill - taxable) * 100) / 100;
  const initialPayable = Math.round((totalBill + securityDeposit) * 100) / 100;
  const totalContractValue = dtype === 'MONTHLY' ? Math.round(totalBill * val * 100) / 100 : totalBill;

  return {
    booking_duration_type: dtype,
    duration_value: val,
    duration_days: durationDays,
    unit_rate_per_sqft: unitRate,
    base_rent: taxable,
    taxable_amount: taxable,
    kwdc_margin_amount: 0,
    vat_13_percent: vat13,
    total_bill: totalBill,
    security_deposit_npr: securityDeposit,
    initial_payable_npr: initialPayable,
    total_contract_value: totalContractValue,
    billing_label: billingLabel,
    advance_required_npr: initialPayable,
    vat_inclusive: true,
  };
}

export async function generateIrdTaxInvoice(opts: {
  invoiceNumber: string;
  buyerName: string;
  buyerPan?: string | null;
  serviceType: string;
  baseTariff: number;
  marginPercent?: number;
  vatInclusive?: boolean;
}) {
  const issuedDate = new Date();
  let kwdcAdminMargin = 0;
  let grossTotalNpr = 0;
  let taxableAmount = 0;
  let vat13Percent = 0;

  if (opts.vatInclusive) {
    grossTotalNpr = Math.round(Number(opts.baseTariff || 0) * 100) / 100;
    taxableAmount = Math.round((grossTotalNpr / 1.13) * 100) / 100;
    vat13Percent = Math.round((grossTotalNpr - taxableAmount) * 100) / 100;
  } else {
    const mp = opts.marginPercent ?? 0;
    kwdcAdminMargin = Math.round(opts.baseTariff * mp * 100) / 100;
    taxableAmount = Math.round((opts.baseTariff + kwdcAdminMargin) * 100) / 100;
    vat13Percent = Math.round(taxableAmount * 0.13 * 100) / 100;
    grossTotalNpr = Math.round((taxableAmount + vat13Percent) * 100) / 100;
  }

  const sellerName = 'Kathmandu Warehousing & Distribution Center Pvt. Ltd.';
  const sellerPan = '600987654';
  const ts = issuedDate.toISOString().replace(/[-:TZ.]/g, '').slice(0, 14);
  const qrPayload =
    `IRD_NEPAL:VAT52|INV:${opts.invoiceNumber}|SELLER:${sellerPan}|` +
    `BUYER:${opts.buyerPan || 'UNREGISTERED'}|TAXABLE:${taxableAmount.toFixed(2)}|` +
    `VAT13:${vat13Percent.toFixed(2)}|TOTAL:${grossTotalNpr.toFixed(2)}|TS:${ts}`;

  let qrDataUri = '';
  try {
    qrDataUri = await QRCode.toDataURL(qrPayload, { margin: 1, width: 180 });
  } catch {
    qrDataUri = '';
  }

  return {
    invoice_number: opts.invoiceNumber,
    issued_date: issuedDate.toISOString(),
    seller_name: sellerName,
    seller_pan: sellerPan,
    buyer_name: opts.buyerName,
    buyer_pan: opts.buyerPan || 'N/A',
    service_type: opts.serviceType,
    base_tariff: opts.baseTariff,
    kwdc_admin_margin: kwdcAdminMargin,
    taxable_amount: taxableAmount,
    vat_13_percent: vat13Percent,
    gross_total_npr: grossTotalNpr,
    qr_payload: qrPayload,
    qr_data_uri: qrDataUri,
  };
}

export function normalizeVehicleCategoryKey(cat?: string | null): string {
  if (!cat) return 'PICKUP_VAN';
  const c = String(cat).toUpperCase().replace(/[\s-]+/g, '_');
  if (c.includes('CONTAINER') || c.includes('TRAILER')) return 'CONTAINER_TRAILER';
  if (c.includes('HEAVY') || c.includes('TIPPER') || c.includes('SIX') || c.includes('TEN') || c.includes('10T')) {
    return 'HEAVY_TRUCK';
  }
  if (c.includes('MINI') || c.includes('3.5') || c.includes('CANTER')) return 'MINI_TRUCK';
  return 'PICKUP_VAN';
}

export function calculateFreightBenchmark(
  vehicleCategory = 'PICKUP_VAN',
  distanceKm = 15,
  cargoWeightKg = 1000,
  cfg: FreightConfigValues = DEFAULT_FREIGHT_CONFIG
) {
  const catKey = normalizeVehicleCategoryKey(vehicleCategory);
  const distance = Math.max(1, Number(distanceKm || 1));
  const weightKg = Math.max(0, Number(cargoWeightKg || 1000));
  const weightTonnes = weightKg / 1000;

  let flagDrop = cfg.flag_drop_van_pickup;
  let ratePerKm = cfg.rate_per_km_van_pickup;
  let catDisplay = 'Pickup / Tata Ace / Bolero (< 1.5 Tonnes)';

  if (catKey === 'CONTAINER_TRAILER') {
    flagDrop = cfg.flag_drop_container_trailer;
    ratePerKm = cfg.rate_per_km_container_trailer;
    catDisplay = 'Container / Trailer (> 10 Tonnes)';
  } else if (catKey === 'HEAVY_TRUCK') {
    flagDrop = cfg.flag_drop_heavy_truck;
    ratePerKm = cfg.rate_per_km_heavy_truck;
    catDisplay = 'Heavy Commercial Truck (3.5T - 10 Tonnes)';
  } else if (catKey === 'MINI_TRUCK') {
    flagDrop = cfg.flag_drop_mini_truck;
    ratePerKm = cfg.rate_per_km_mini_truck;
    catDisplay = 'Mini Truck / Canter (1.5T - 3.5 Tonnes)';
  }

  const distanceCost = distance * ratePerKm * cfg.fuel_multiplier;
  const weightCost = weightTonnes * cfg.weight_rate_per_tonne;
  const benchmarkFare = Math.round((flagDrop + distanceCost + weightCost) * 100) / 100;
  const platformRevenue = Math.round(benchmarkFare * (cfg.platform_margin_percent / 100) * 100) / 100;
  const driverPayout = Math.round((benchmarkFare - platformRevenue) * 100) / 100;

  return {
    vehicle_category: catKey,
    vehicle_category_display: catDisplay,
    distance_km: Math.round(distance * 10) / 10,
    cargo_weight_kg: Math.round(weightKg * 10) / 10,
    cargo_weight_tonnes: Math.round(weightTonnes * 100) / 100,
    flag_drop_npr: flagDrop,
    rate_per_km_npr: ratePerKm,
    fuel_multiplier: cfg.fuel_multiplier,
    distance_cost_npr: Math.round(distanceCost * 100) / 100,
    weight_cost_npr: Math.round(weightCost * 100) / 100,
    benchmark_fare_npr: benchmarkFare,
    platform_margin_percent: cfg.platform_margin_percent,
    platform_revenue_npr: platformRevenue,
    driver_payout_npr: driverPayout,
    formula_description: `Flag Drop (Rs. ${flagDrop}) + Distance (${distance.toFixed(1)} KM × Rs. ${ratePerKm} × ${cfg.fuel_multiplier}) + Weight (${weightTonnes.toFixed(2)}T × Rs. ${cfg.weight_rate_per_tonne})`,
  };
}

export function haversineKm(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const R = 6371.0;
  const toRad = (d: number) => (d * Math.PI) / 180;
  const dPhi = toRad(lat2 - lat1);
  const dLambda = toRad(lon2 - lon1);
  const a =
    Math.sin(dPhi / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLambda / 2) ** 2;
  const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
  return Math.round(R * c * 100) / 100;
}
