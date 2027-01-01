"""
Pydantic Request & Response Validation Schemas for KTM-WDC
"""
from typing import Optional, List, Any, Union, Literal
from datetime import datetime
from pydantic import BaseModel, EmailStr, Field, model_validator
from backend.models import (
    UserRole, SpaceType, AreaUnit, InventoryUnitType,
    VehicleCategory, BookingStatus, FreightStatus, IncidentSeverity,
    KycStatus, PhysicalAuditStatus
)

class UserRegister(BaseModel):
    role: UserRole = UserRole.COMMERCIAL_CLIENT
    full_name: str = Field(..., min_length=2, description="Individual or Company Name")
    company_name: Optional[str] = None
    email: EmailStr
    phone_number: str = Field(..., min_length=7, description="Contact phone")
    operating_location: Optional[str] = Field(default="Kathmandu Valley", description="Primary operating city/district")
    password: str = Field(..., min_length=6)
    confirm_password: Optional[str] = None

    @model_validator(mode="after")
    def check_passwords_match(self):
        if self.confirm_password and self.password != self.confirm_password:
            raise ValueError("Password and Confirm Password do not match.")
        return self

class VerifyOtpRequest(BaseModel):
    email: EmailStr
    otp_code: str = Field(..., min_length=6, max_length=6)

class UserLogin(BaseModel):
    email: EmailStr
    password: str

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_role: str
    full_name: str
    user_id: int
    is_verified: bool
    kyc_status: str
    email: Optional[str] = None
    fleet_operator_type: Optional[str] = None
    admin_scope: Optional[str] = None   # admin officials: LEASING / OPERATIONS / FINANCE (None = Super Admin)

class SubmitKycRequest(BaseModel):
    # Backward compatibility
    pan_vat_number: Optional[str] = None
    document_url: Optional[str] = None

    # Property Owner KYC (STRICTLY Citizenship & Bank Account Proof per user directive)
    citizenship_number: Optional[str] = None
    citizenship_front_url: Optional[str] = None
    citizenship_back_url: Optional[str] = None
    bank_name: Optional[str] = None
    bank_account_number: Optional[str] = None
    bank_account_name: Optional[str] = None
    bank_branch: Optional[str] = None
    bank_proof_doc_url: Optional[str] = None
    owner_pan_number: Optional[str] = None
    owner_pan_doc_url: Optional[str] = None

    # Commercial Client KYC
    company_name: Optional[str] = None
    company_reg_number: Optional[str] = None
    company_pan_vat: Optional[str] = None
    company_reg_doc_url: Optional[str] = None
    company_pan_doc_url: Optional[str] = None
    authorized_signatory_name: Optional[str] = None
    authorized_signatory_doc_url: Optional[str] = None

    # Fleet Partner KYC
    fleet_operator_pan_vat: Optional[str] = None
    fleet_operator_reg_no: Optional[str] = None
    fleet_operator_doc_url: Optional[str] = None

    # Any role: mobile number (asked on every form; optional here because older phone apps do not send it)
    contact_phone: Optional[str] = None

    # Any role: optional face photo ("" removes it)
    profile_photo_url: Optional[str] = None

class PhysicalAuditSubmit(BaseModel):
    warehouse_id: int
    status: PhysicalAuditStatus
    audit_notes: str

class WarehouseCreate(BaseModel):
    title: str
    space_type: Any = SpaceType.COVERED_GODOWN
    input_unit: Any = AreaUnit.SQFT
    input_value: Optional[float] = None
    total_sqft: Optional[float] = None
    ceiling_height_ft: float = 12.0
    monthly_rate_per_sqft: Optional[float] = None
    base_rate_per_sqft: Optional[float] = None
    min_lease_months: int = 1
    owner_rates: Optional[dict] = None          # {"M3", "M6", "Y1"}: rent per sq ft per month for longer leases
    
    # Location
    province: str = "Bagmati"
    district: str = "Kathmandu"
    municipality: Optional[str] = "Kathmandu"
    ward_no: int = 1
    neighborhood_landmark: Optional[str] = "Kathmandu Valley Hub"
    latitude: Optional[float] = 27.7172
    longitude: Optional[float] = 85.3240
    
    # Specs
    road_access_ft: Optional[float] = 20.0
    road_access_width_ft: Optional[float] = None
    has_three_phase_power: bool = False
    has_forklift_ramp: bool = False
    has_cctv: bool = False
    has_cold_storage: bool = False
    has_security_guard: bool = False
    has_raised_dock: bool = False
    has_forklift_access: bool = False
    has_fire_safety: bool = False
    amenities: Optional[List[str]] = None
    temp_min_c: Optional[float] = None
    temp_max_c: Optional[float] = None
    photo_urls: Optional[List[str]] = None
    cover_photo_url: Optional[str] = None
    video_urls: Optional[List[str]] = None
    property_doc_url: Optional[str] = None
    is_shared: Optional[bool] = None      # several clients share it; False = one client leases all of it

class WarehouseMediaDetailsUpdate(BaseModel):
    photo_urls: Optional[List[str]] = None
    cover_photo_url: Optional[str] = None
    video_urls: Optional[List[str]] = None
    property_doc_url: Optional[str] = None
    replace_media: bool = False
    caption: Optional[str] = None
    audit_notes: Optional[str] = None
    clear_ceiling_height_ft: Optional[float] = None
    road_access_ft: Optional[float] = None
    has_three_phase_power: Optional[bool] = None
    has_forklift_ramp: Optional[bool] = None
    has_cctv: Optional[bool] = None
    has_cold_storage: Optional[bool] = None
    physical_audit_status: Optional[PhysicalAuditStatus] = None


class OwnerChangeRequestCreate(BaseModel):
    request_type: str # DELISTING_15_DAYS, RATE_REVISION
    requested_rate_per_sqft: Optional[float] = None
    requested_rates: Optional[dict] = None      # {"M3", "M6", "Y1"}
    reason_note: str = Field(..., min_length=10)

class ClientDispatchOrderCreate(BaseModel):
    movement_type: str = "DIRECT_HAUL" # WAREHOUSE_DISPATCH or DIRECT_HAUL
    warehouse_id: Optional[int] = None
    cargo_description: str
    cargo_description_other: Optional[str] = None
    required_vehicle_category: str = "mini_truck"
    vehicle_category_other: Optional[str] = None
    pickup_address: str
    pickup_contact_name: str
    pickup_contact_phone: str
    pickup_lat: Optional[float] = 27.7172
    pickup_lng: Optional[float] = 85.3240
    destination_address: str
    consignee_name: str
    consignee_phone: str
    dest_lat: Optional[float] = 27.7000
    dest_lng: Optional[float] = 85.3000
    estimated_distance_km: Optional[float] = 8.5
    cargo_weight_kg: Optional[float] = 1000.0
    benchmark_fare_npr: Optional[float] = None
    client_offered_fare_npr: Optional[float] = None
    is_fragile: bool = False
    is_perishable: bool = False

class CounterOfferCreate(BaseModel):
    offered_fare_npr: float = Field(..., gt=0)
    counter_note: Optional[str] = None
    vehicle_id: Optional[int] = None
    driver_id: Optional[int] = None

class CounterOfferAcceptRequest(BaseModel):
    counter_offer_id: int

class MaintenanceHoldRequest(BaseModel):
    warehouse_id: Optional[int] = None
    is_on_hold: Optional[bool] = None
    is_on_maintenance_hold: Optional[bool] = None
    hold_reason_note: str

class BookingRequestCreate(BaseModel):
    warehouse_id: int
    requested_sqft: float = Field(0, ge=0)          # for a lease by floor area
    lease_unit: Optional[str] = "AREA"              # AREA, PLACE, BAY, BUILDING (racked warehouse)
    unit_count: Optional[int] = Field(None, ge=1, le=20000)
    booking_duration_type: Optional[str] = "MONTHLY" # DAILY, WEEKLY, MONTHLY
    duration_value: Optional[int] = None
    duration_months: Optional[int] = Field(default=3, ge=1)
    client_intended_use: Optional[str] = "Commercial Freight"
    client_pan_vat: Optional[str] = None
    buyer_pan: Optional[str] = None
    accepted_terms: Optional[bool] = None
    terms_accepted: Optional[bool] = None

class BookingModifyRequest(BaseModel):
    action: str # EXPAND, DOWNSIZE, RENEW
    delta_sqft: Optional[float] = 0.0
    delta_units: Optional[int] = Field(None, ge=1, le=20000)   # for a lease by pallet place or bay
    extra_duration_value: Optional[int] = 1
    duration_type: Optional[str] = "MONTHLY"

class StockItemCreate(BaseModel):
    warehouse_id: int
    booking_id: Optional[int] = None
    sku_code: Optional[str] = None
    item_name: str
    category: Optional[str] = "General Merchandise"
    unit_type: InventoryUnitType = InventoryUnitType.CARTOON
    quantity: int = Field(..., gt=0)
    gross_weight_kg: Optional[float] = 25.0
    allocation_scope: str = "BAY_RACK" # WHOLE_SPACE or BAY_RACK
    bay_code: Optional[str] = None
    rack_code: Optional[str] = None
    bay_rack_location: Optional[str] = None
    packing_list_doc_url: Optional[str] = None
    unit_value_npr: Optional[float] = Field(default=None, ge=0)
    qr_mode: Optional[str] = "BOX"   # BOX = a sticker on every box; LOT = one QR for the lot + a count

class StockItemUpdate(BaseModel):
    sku_code: Optional[str] = None
    item_name: Optional[str] = None
    category: Optional[str] = None
    unit_type: Optional[InventoryUnitType] = None
    quantity: Optional[int] = Field(default=None, gt=0)
    gross_weight_kg: Optional[float] = None
    allocation_scope: Optional[str] = None # WHOLE_SPACE or BAY_RACK
    bay_code: Optional[str] = None
    rack_code: Optional[str] = None
    bay_rack_location: Optional[str] = None
    packing_list_doc_url: Optional[str] = None

class StockDispatchRequest(BaseModel):
    stock_item_id: Optional[int] = None
    booking_id: Optional[int] = None
    warehouse_id: Optional[int] = None
    dispatch_all: bool = False
    quantity: Optional[int] = None
    dispatch_mode: str = "SELF_PICKUP" # SELF_PICKUP or KTM_FREIGHT
    vehicle_plate: Optional[str] = "SELF-PICKUP"
    driver_name: Optional[str] = "Authorized Carrier"
    destination_address: Optional[str] = None
    consignee_name: Optional[str] = None
    consignee_phone: Optional[str] = None
    required_vehicle_category: Optional[str] = "mini_truck"
    estimated_distance_km: Optional[float] = 10.0
    client_offered_fare_npr: Optional[float] = None
    remarks: Optional[str] = None

class InchargeStockVerifyRequest(BaseModel):
    bay_rack_location: Optional[str] = None
    verified_quantity: Optional[int] = None
    notes: Optional[str] = None

class SavedAddressCreate(BaseModel):
    label: str
    address: str
    contact_name: str
    contact_phone: str
    lat: Optional[float] = 27.7172
    lng: Optional[float] = 85.3240

class InchargeReportCreate(BaseModel):
    warehouse_id: int
    log_type: str = "security_check"
    summary: str
    detailed_notes: str

class IncidentReportCreate(BaseModel):
    warehouse_id: int
    severity: Optional[str] = "low"
    title: Optional[str] = None
    observation_notes: Optional[str] = None
    incident_category: Optional[str] = "general"
    description: Optional[str] = None
    action_taken: Optional[str] = None
    police_alert_dispatched: bool = False

class GatePassStockLinkInput(BaseModel):
    stock_item_id: int
    quantity: Optional[int] = None

class GatePassCreate(BaseModel):
    warehouse_id: int
    client_id: Optional[int] = None
    stock_item_id: Optional[int] = None
    booking_id: Optional[int] = None
    movement_type: Optional[str] = None  # either field; inbound when both empty
    pass_type: Optional[str] = None
    vehicle_plate: str
    driver_name: str
    driver_phone: Optional[str] = None
    cargo_manifest: Optional[str] = None
    pallet_count: Optional[int] = 1
    unit_type: InventoryUnitType = InventoryUnitType.CARTOON
    scanned_units_count: Optional[int] = 1
    remarks: Optional[str] = None
    linked_stock_entries: Optional[List[GatePassStockLinkInput]] = None
    expires_hours: Optional[int] = 24

class GatePassVehicleItem(BaseModel):
    vehicle_plate: str
    driver_name: str
    cargo_manifest: Optional[str] = None
    pallet_count: Optional[int] = 1
    unit_type: InventoryUnitType = InventoryUnitType.CARTOON
    linked_stock_entries: Optional[List[GatePassStockLinkInput]] = None

class MultiVehicleGatePassCreate(BaseModel):
    warehouse_id: int
    booking_id: Optional[int] = None
    movement_type: Optional[str] = "INWARD"
    vehicles: List[GatePassVehicleItem] = Field(..., min_length=1)
    expires_hours: Optional[int] = 24
    invoice_urls: Optional[List[str]] = None     # the bill of the goods: needed for every goods in
    declared_value_npr: Optional[float] = None   # value of goods not yet logged as stock (insurance check)


class InboundKtmTruckRequest(BaseModel):
    """Client books a KTM-WDC truck to bring goods INTO a warehouse."""
    warehouse_id: int
    booking_id: Optional[int] = None
    pickup_address: str
    pickup_contact_name: Optional[str] = None
    pickup_contact_phone: Optional[str] = None
    cargo_description: str
    pallet_count: int = Field(default=1, ge=1)
    unit_type: InventoryUnitType = InventoryUnitType.CARTOON
    linked_stock_entries: Optional[List[GatePassStockLinkInput]] = None
    declared_value_npr: Optional[float] = None
    invoice_urls: Optional[List[str]] = None     # the bill of the goods: needed
    required_vehicle_category: Optional[str] = "mini_truck"
    estimated_distance_km: Optional[float] = 10.0
    client_offered_fare_npr: Optional[float] = None
    cargo_weight_kg: Optional[float] = None

class GatePassProcessRequest(BaseModel):
    status: str # COMPLETED, REJECTED, CANCELLED
    remarks: Optional[str] = None
    verified_links: Optional[List[GatePassStockLinkInput]] = None
    handling_by: Optional[str] = None  # inbound: who really unloaded, WAREHOUSE or OWN

class ScheduledSpaceRequestCreate(BaseModel):
    required_sqft: float = Field(0, ge=0)
    lease_unit: Literal["AREA", "PLACE", "BAY"] = "AREA"
    unit_count: Optional[int] = Field(None, ge=1, le=20000)
    location_preference: str = Field(..., min_length=2)
    duration_type: str = "MONTHLY" # DAILY, WEEKLY, MONTHLY
    duration_value: int = Field(default=3, ge=1)
    preferred_start_date: Optional[str] = None
    goods_type: str = Field(..., min_length=2)
    special_needs: Optional[List[str]] = None
    notes: Optional[str] = None

class ScheduledSpaceRequestProcess(BaseModel):
    status: str # APPROVED, MATCHED, REJECTED
    matched_warehouse_id: Optional[int] = None
    admin_notes: Optional[str] = None

class ClientFeatureRequestCreate(BaseModel):
    warehouse_id: int
    booking_id: int
    requested_features: List[str] = Field(..., min_length=1)
    notes: Optional[str] = None

class ClientFeatureRequestProcess(BaseModel):
    status: str # APPROVED, BILLED_SEPARATELY, REJECTED
    estimated_addon_charge_npr: Optional[float] = 0.0
    admin_notes: Optional[str] = None

class VehicleCreate(BaseModel):
    category: Any = VehicleCategory.SIX_WHEELER
    model_name: str
    license_plate: str
    bluebook_number: str
    bluebook_photo_url: Optional[str] = None
    bluebook_photo_urls: Optional[List[str]] = None    # all pages; the first one is the details page
    insurance_photo_urls: Optional[List[str]] = None   # optional
    payload_capacity_kg: float
    volume_capacity_cft: float = 0.0

class VehicleUpdate(BaseModel):
    """Only the fields that are sent are changed."""
    category: Optional[str] = None
    model_name: Optional[str] = None
    license_plate: Optional[str] = None
    bluebook_number: Optional[str] = None
    bluebook_photo_urls: Optional[List[str]] = None
    insurance_photo_urls: Optional[List[str]] = None
    payload_capacity_kg: Optional[float] = None

class DriverUpdate(BaseModel):
    """Only the fields that are sent are changed. assigned_vehicle_id null = no vehicle."""
    full_name: Optional[str] = None
    phone_number: Optional[str] = None
    license_number: Optional[str] = None
    citizenship_no: Optional[str] = None
    assigned_vehicle_id: Optional[int] = None
    more_vehicle_ids: Optional[List[int]] = None        # other vehicles the driver may also drive
    license_categories: Optional[List[str]] = None
    license_photo_front_url: Optional[str] = None
    license_photo_back_url: Optional[str] = None
    id_doc_front_url: Optional[str] = None
    id_doc_back_url: Optional[str] = None
    profile_photo_url: Optional[str] = None

class DriverCreate(BaseModel):
    full_name: str
    phone_number: str
    license_number: str = Field(..., min_length=3, description="Mandatory Commercial Driving License Number")
    license_category: Optional[str] = "Category B (Van / Pickup / Light 4-Wheeler)"
    license_categories: Optional[List[str]] = None
    id_document_type: Optional[str] = "CITIZENSHIP"  # CITIZENSHIP or NID
    citizenship_no: Optional[str] = None
    id_document_number: Optional[str] = None
    blood_group: Optional[str] = "O+"
    emergency_contact_name: Optional[str] = None
    emergency_contact_phone: Optional[str] = None
    license_photo_url: Optional[str] = None
    license_photo_front_url: Optional[str] = None
    license_photo_back_url: Optional[str] = None
    citizenship_photo_url: Optional[str] = None
    id_doc_front_url: Optional[str] = None
    id_doc_back_url: Optional[str] = None
    profile_photo_url: Optional[str] = None
    has_clean_traffic_record: Optional[bool] = True
    is_standby: Optional[bool] = False
    is_self_driver: Optional[bool] = False
    assigned_vehicle_id: Optional[int] = None
    more_vehicle_ids: Optional[List[int]] = None    # other vehicles the driver may also drive
    login_pin: Optional[str] = None
    # Optional inline vehicle + Bluebook details for Individual Driver KYC
    vehicle_category: Optional[str] = None
    vehicle_model_name: Optional[str] = None
    vehicle_license_plate: Optional[str] = None
    bluebook_number: Optional[str] = None
    bluebook_photo_url: Optional[str] = None
    bluebook_photo_urls: Optional[List[str]] = None
    insurance_photo_urls: Optional[List[str]] = None
    payload_capacity_kg: Optional[float] = None

    @model_validator(mode="after")
    def normalize_driver_fields(self):
        if self.license_categories and len(self.license_categories) > 0:
            cleaned = [c.strip() for c in self.license_categories if c and c.strip()]
            if cleaned:
                self.license_category = ", ".join(cleaned)
        if not self.citizenship_no and self.id_document_number:
            self.citizenship_no = self.id_document_number.strip()
        if not self.id_doc_front_url and self.citizenship_photo_url:
            self.id_doc_front_url = self.citizenship_photo_url
        return self

class DriverLoginRequest(BaseModel):
    phone_number: str
    pin: str

class DriverResetPinRequest(BaseModel):
    new_pin: str = Field(..., min_length=4, max_length=6)

class EmergencyReassignRequest(BaseModel):
    new_vehicle_id: int
    new_driver_id: int
    breakdown_reason: str = Field(..., min_length=5)

class OperatorTypeUpdateRequest(BaseModel):
    operator_type: str = Field(..., description="'INDEPENDENT_OWNER' or 'COMMERCIAL_3PL'")

class DeliveryCompleteRequest(BaseModel):
    delivery_otp: Optional[str] = None
    proof_photo_url: Optional[str] = None
    consignee_remarks: Optional[str] = None
    signature_url: Optional[str] = None   # picture of the receiver's signature (from the driver app)

class InsuranceRequestCreate(BaseModel):
    warehouse_id: int
    booking_id: Optional[int] = None
    commodity_type: str
    declared_valuation_npr: float = Field(..., gt=0)
    covered_quantity: Optional[int] = Field(default=None, ge=1)
    coverage_scope: Optional[str] = "Fire, Lightning, Earthquake, Monsoon Flood, Burglary"
    stock_manifest_summary: Optional[str] = None
    manifest_summary: Optional[str] = None
    invoice_document_ref: Optional[str] = Field(None, max_length=255)
    packing_list_doc_url: Optional[str] = Field(None, max_length=500)
    agency_id: Optional[int] = None      # the insurance agency the client chose

    @model_validator(mode="after")
    def resolve_manifest_summary(self):
        if not self.stock_manifest_summary and not self.manifest_summary:
            raise ValueError("Stock manifest summary is required.")
        if not self.stock_manifest_summary:
            self.stock_manifest_summary = self.manifest_summary
        return self

class InsuranceProcessRequest(BaseModel):
    underwriter_name: str = "Shikhar Insurance Co. Ltd."
    policy_number: Optional[str] = None
    premium_rate_percent: float = Field(default=0.25, ge=0.01)
    status: str = "ACTIVE_INSURED"
    admin_notes: Optional[str] = None
    duration_months: int = 12


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    email: EmailStr
    otp_code: str = Field(..., min_length=6, max_length=6)
    new_password: str = Field(..., min_length=6)
    confirm_password: Optional[str] = None


class ForgotPinRequest(BaseModel):
    phone_number: str = Field(..., min_length=7)


class ResetPinOtpRequest(BaseModel):
    phone_number: str = Field(..., min_length=7)
    otp_code: str = Field(..., min_length=6, max_length=6)
    new_pin: str = Field(..., min_length=4, max_length=6, pattern=r"^\d{4,6}$")
    confirm_pin: Optional[str] = None


class InsurancePayPremiumRequest(BaseModel):
    payment_method: str = "BANK_TRANSFER" # ESEWA, KHALTI, BANK_TRANSFER, IPS_CONNECT
    payment_ref: str = Field(..., min_length=3)


class InsuranceClaimCreate(BaseModel):
    incident_type: str = "WATER_DAMAGE"
    incident_date: str
    claim_amount_npr: float = Field(..., gt=0)
    description: str = Field(..., min_length=5)
    evidence_photo_url: Optional[str] = None


class InsuranceClaimProcessRequest(BaseModel):
    status: str = "APPROVED" # SURVEYING, APPROVED, REJECTED, SETTLED
    approved_payout_npr: float = Field(default=0.0, ge=0.0)
    admin_notes: Optional[str] = None


class SecurityAgencyProfileCreate(BaseModel):
    agency_name: str = Field(..., min_length=2)
    home_ministry_license_no: str = Field(..., min_length=3)
    emergency_contact_phone: str = Field(..., min_length=7)


class SecurityGuardCreate(BaseModel):
    guard_name: str = Field(..., min_length=2)
    phone_number: str = Field(..., min_length=7)
    assigned_warehouse_id: Optional[int] = None
    shift_type: str = "DAY"
    pin: Optional[str] = None   # optional Ops-app PIN (4-6 digits)


class SecurityPatrolLogCreate(BaseModel):
    warehouse_id: int
    guard_id: Optional[int] = None
    shift_type: str = "NIGHT"
    perimeter_status: str = "ALL_CLEAR"
    notes: str = Field(..., min_length=3)
    photo_url: Optional[str] = None
