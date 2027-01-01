"""
Kathmandu Warehousing & Distribution Center (KTM-WDC)
Comprehensive Relational Database Models (SQLAlchemy ORM)

Includes:
- 7-Role RBAC:
  1. Property Owner
  2. Commercial Client
  3. Fleet Partner (Multi-Vehicle & Multi-Driver, from 2-Wheelers to Heavy Trailers)
  4. Warehouse Incharge (Assigned to one/multiple facilities, reporting directly to Admin)
  5. Equipment Owner
  6. Security Agency
  7. SuperAdmin
- Multi-Unit Real Estate Engine (sqft, sqm, aana, ropani, bigha, kattha, cuft)
- 10% Floor Space Partitioning constraints & Hold Notes
- Multi-Unit Inventory (Carton, Pallet, Container) with ISO/IEC 18004 QR
- Commercial Freight with 2-Wheelers to Heavy Haulers & Live Telemetry
- IRD Schedule 13 13% VAT FinTech Invoices
- Granular Incident Reporting (Minor Rat/Pest damage to Major structural breaches)
"""
import enum
import json
import time
from datetime import datetime
from sqlalchemy import (
    Column, Integer, String, Float, Boolean, DateTime, ForeignKey, Text, Enum, UniqueConstraint
)
from sqlalchemy.orm import relationship, validates
from backend.database import Base

class UserRole(str, enum.Enum):
    PROPERTY_OWNER = "property_owner"
    COMMERCIAL_CLIENT = "commercial_client"
    FLEET_PARTNER = "fleet_partner"
    WAREHOUSE_INCHARGE = "warehouse_incharge"
    EQUIPMENT_OWNER = "equipment_owner"
    SECURITY_AGENCY = "security_agency"
    SUPERADMIN = "superadmin"

class SpaceType(str, enum.Enum):
    RESIDENTIAL_BASEMENT = "RESIDENTIAL_BASEMENT"
    COMMERCIAL_SHUTTER = "COMMERCIAL_SHUTTER"
    COVERED_GODOWN = "COVERED_GODOWN"
    WALLED_LAND_PLOT = "WALLED_LAND_PLOT"
    RACKED_WAREHOUSE = "RACKED_WAREHOUSE"   # the only type with bays, racks and a floor plan (services/space_types.py)
    COLD_STORAGE = "COLD_STORAGE"
    BONDED_WAREHOUSE = "BONDED_WAREHOUSE"

class AreaUnit(str, enum.Enum):
    SQFT = "SQFT"       # Square Feet (Standard Base)
    SQM = "SQM"         # Square Meters
    AANA = "AANA"       # Nepali Hill Unit (342.25 sq ft)
    ROPANI = "ROPANI"   # Nepali Hill Unit (5476 sq ft)
    BIGHA = "BIGHA"     # Nepali Terai Unit (72900 sq ft)
    KATTHA = "KATTHA"   # Nepali Terai Unit (3645 sq ft)
    CUFT = "CUFT"       # Cubic Feet (Volume for High-Ceiling Godowns)

class InventoryUnitType(str, enum.Enum):
    CARTOON = "CARTOON"         # Individual Carton / Box
    PALLET = "PALLET"           # Wooden / Plastic Pallet
    CONTAINER = "CONTAINER"     # 20ft / 40ft Shipping Container

class VehicleCategory(str, enum.Enum):
    TWO_WHEELER = "TWO_WHEELER"         # Motorcycle / Delivery Scooter / Cargo Bike (< 50kg)
    THREE_WHEELER = "THREE_WHEELER"     # Cargo Auto-Tempo (300-500kg)
    MINI_TRUCK = "MINI_TRUCK"           # Tata Ace / Batta / Dost (750-1200kg)
    MEDIUM_PICKUP = "MEDIUM_PICKUP"     # Mahindra Bolero / 3-Ton Pickup (1.5-3 Ton)
    SIX_WHEELER = "SIX_WHEELER"         # Eicher / Tata 1109 Commercial (5-9 Ton)
    TEN_WHEELER = "TEN_WHEELER"         # Multi-Axle Heavy Hauler (16-25 Ton)
    CONTAINER_TRAILER = "CONTAINER_TRAILER" # 20ft / 40ft Container Bed (30+ Ton)

class BookingStatus(str, enum.Enum):
    PENDING_REVIEW = "PENDING_REVIEW"
    APPROVED_CONTRACT_DISPATCHED = "APPROVED_CONTRACT_DISPATCHED"
    ACTIVE_LEASED = "ACTIVE_LEASED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"

class FreightStatus(str, enum.Enum):
    REQUESTED = "REQUESTED"
    ASSIGNED = "ASSIGNED"
    PICKUP_IN_PROGRESS = "PICKUP_IN_PROGRESS"
    IN_TRANSIT = "IN_TRANSIT"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"

class PaymentStatus(str, enum.Enum):
    UNPAID = "UNPAID"
    PAID = "PAID"
    REFUNDED = "REFUNDED"

class IncidentSeverity(str, enum.Enum):
    MINOR = "MINOR"         # e.g., Minor rat nibbling on outer packaging
    MODERATE = "MODERATE"   # e.g., Moisture ingress, broken stack
    MAJOR = "MAJOR"         # e.g., Water leakage during monsoon, broken lock/seal
    CRITICAL = "CRITICAL"   # e.g., Fire hazard, structural collapse, burglary

class KycStatus(str, enum.Enum):
    PENDING_SUBMISSION = "PENDING_SUBMISSION"
    UNDER_REVIEW = "UNDER_REVIEW"
    RESUBMISSION_REQUESTED = "RESUBMISSION_REQUESTED"
    VERIFIED = "VERIFIED"
    REJECTED = "REJECTED"

class PhysicalAuditStatus(str, enum.Enum):
    PENDING_INSPECTION = "PENDING_INSPECTION"
    AUDIT_SCHEDULED = "AUDIT_SCHEDULED"
    VERIFIED_PASSED = "VERIFIED_PASSED"
    REPAIRS_REQUIRED = "REPAIRS_REQUIRED"


# ---------------------------------------------------------------------------
# Module 1: Identity & RBAC
# ---------------------------------------------------------------------------
class _PinHolder:
    """A new password or PIN ends every older sign-in (sign_in_valid_from, in seconds).
    login_pin (drivers, machine operators) is hashed the moment it is set, so it can never be read back."""

    @validates("hashed_password", "login_pin_hash", "login_pin", include_backrefs=False)
    def _new_secret(self, key, value):
        self.sign_in_valid_from = int(time.time())
        if key == "login_pin" and value and not str(value).startswith("$2"):
            import bcrypt
            return bcrypt.hashpw(str(value).strip().encode(), bcrypt.gensalt()).decode()
        return value


class User(_PinHolder, Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    phone_number = Column(String(50), unique=True, index=True, nullable=False)
    full_name = Column(String(255), nullable=False)
    company_name = Column(String(255), nullable=True)
    operating_location = Column(String(100), default="Kathmandu Valley")
    hashed_password = Column(String(255), nullable=False)
    sign_in_valid_from = Column(Integer, nullable=True)
    role = Column(Enum(UserRole), default=UserRole.COMMERCIAL_CLIENT, nullable=False)
    fleet_operator_type = Column(String(50), nullable=True, default=None) # "INDEPENDENT_OWNER", "COMMERCIAL_3PL", or None (unconfigured)
    equipment_operator_type = Column(String(50), nullable=True, default=None) # "INDEPENDENT_OPERATOR", "COMMERCIAL_FLEET", or None
    
    # Verification & Security
    is_active = Column(Boolean, default=True)
    is_verified = Column(Boolean, default=False)
    otp_code = Column(String(6), nullable=True)
    otp_expires_at = Column(DateTime, nullable=True)

    # KYC Verification
    kyc_status = Column(Enum(KycStatus), default=KycStatus.PENDING_SUBMISSION, nullable=False)
    kyc_pan_vat = Column(String(50), nullable=True)
    kyc_document_url = Column(String(500), nullable=True)
    kyc_verified_at = Column(DateTime, nullable=True)
    # Optional face photo (KYC / app avatar) and optional phone+PIN sign-in (warehouse in-charge app)
    profile_photo_url = Column(String(500), nullable=True)
    login_pin_hash = Column(String(255), nullable=True)
    # Admin officials: a SUPERADMIN with a job (LEASING / OPERATIONS / FINANCE) may change only that job's things.
    # None = the full Super Admin. See backend/services/official_scope.py.
    admin_scope = Column(String(20), nullable=True)
    # A partner's own warehouse staff: the property owner they work for (services/partner.py). None = KTM-WDC's staff.
    employer_id = Column(Integer, nullable=True, index=True)
    # Commission limit exceptions for one truck / machine owner (services/commission_limit.py). None = the normal limit.
    commission_limit_npr = Column(Float, nullable=True)
    commission_pass_until = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    kyc_profile = relationship("UserKycProfile", back_populates="user", uselist=False, cascade="all, delete-orphan")
    warehouses = relationship("Warehouse", foreign_keys="Warehouse.owner_id", back_populates="owner", cascade="all, delete-orphan")
    incharge_assignments = relationship("WarehouseInchargeAssignment", back_populates="incharge")
    incharge_reports = relationship("WarehouseActivityLog", back_populates="incharge")
    client_bookings = relationship("WarehouseRequest", foreign_keys="WarehouseRequest.client_id", back_populates="client")
    fleet_vehicles = relationship("Vehicle", back_populates="fleet_partner")
    fleet_drivers = relationship("Driver", back_populates="fleet_partner")
    dispatch_orders_as_client = relationship("DispatchOrder", foreign_keys="DispatchOrder.client_id", back_populates="client")
    equipment_items = relationship("HeavyEquipment", back_populates="owner")
    security_agency_profile = relationship("SecurityAgency", back_populates="user", uselist=False)


class UserKycProfile(Base):
    """
    Dedicated KYC verification dossier:
    - Property Owner: Strictly Nepalese Citizenship & Bank Account Proof (for 90% direct payouts).
    - Commercial Client: Company Registration, PAN/VAT certificate, Authorized Signatory.
    - Fleet Partner: Transport operator registration & PAN/VAT certificate.
    """
    __tablename__ = "user_kyc_profiles"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), unique=True, nullable=False)
    role = Column(String(50), nullable=False)
    kyc_status = Column(Enum(KycStatus), default=KycStatus.PENDING_SUBMISSION, nullable=False)
    contact_phone = Column(String(20), nullable=True)   # mobile given on the KYC form; the sign-in number stays on the user

    # 1. PROPERTY OWNER (Strictly Citizenship and Bank Account Proof per user directive)
    citizenship_number = Column(String(100), nullable=True)
    citizenship_front_url = Column(String(500), nullable=True)
    citizenship_back_url = Column(String(500), nullable=True)
    bank_name = Column(String(150), nullable=True)
    bank_account_number = Column(String(100), nullable=True)
    bank_account_name = Column(String(255), nullable=True)
    bank_branch = Column(String(150), nullable=True)
    bank_proof_doc_url = Column(String(500), nullable=True) # Cheque leaf or bank statement proof
    owner_pan_number = Column(String(50), nullable=True)
    owner_pan_doc_url = Column(String(500), nullable=True)

    # 2. COMMERCIAL CLIENT
    company_name = Column(String(255), nullable=True)
    company_reg_number = Column(String(100), nullable=True)
    company_pan_vat = Column(String(50), nullable=True)
    company_reg_doc_url = Column(String(500), nullable=True)
    company_pan_doc_url = Column(String(500), nullable=True)
    authorized_signatory_name = Column(String(255), nullable=True)
    authorized_signatory_doc_url = Column(String(500), nullable=True)

    # 3. FLEET PARTNER
    fleet_operator_pan_vat = Column(String(50), nullable=True)
    fleet_operator_reg_no = Column(String(100), nullable=True)
    fleet_operator_doc_url = Column(String(500), nullable=True)

    # Compliance & Review
    admin_review_notes = Column(Text, nullable=True)
    resubmission_fields_json = Column(Text, nullable=True)
    kyc_history_json = Column(Text, nullable=True)
    verified_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = relationship("User", back_populates="kyc_profile")


# ---------------------------------------------------------------------------
# Module 2: Real Estate & 10% Floor Space Partitioning
# ---------------------------------------------------------------------------
class Warehouse(Base):
    __tablename__ = "warehouses"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    
    title = Column(String(255), nullable=False)
    space_type = Column(Enum(SpaceType), default=SpaceType.RESIDENTIAL_BASEMENT, nullable=False)
    
    # Space & Units (Normalized internally to sqft, while retaining original entry unit)
    total_sqft = Column(Float, nullable=False)
    available_sqft = Column(Float, nullable=False)
    clear_ceiling_height_ft = Column(Float, default=10.0) # For volume calculation
    original_input_unit = Column(Enum(AreaUnit), default=AreaUnit.SQFT)
    original_input_value = Column(Float, nullable=True)

    monthly_rate_per_sqft = Column(Float, nullable=False)
    client_rate_per_sqft = Column(Float, nullable=True)  # Admin-set client base tariff (falls back to monthly_rate_per_sqft if None)
    min_lease_months = Column(Integer, default=1)
    # Racked warehouse only: client prices per month with VAT (empty = not offered), and the floor under the racks
    owner_rates_json = Column(Text, nullable=True)     # the owner's prices for 3, 6 and 12+ months (services/price_plan.py)
    client_rates_json = Column(Text, nullable=True)    # what clients pay: per day, per week, 3, 6 and 12+ months
    price_per_place = Column(Float, nullable=True)
    price_per_bay = Column(Float, nullable=True)
    price_whole_building = Column(Float, nullable=True)
    rack_area_sqft = Column(Float, nullable=True)
    run_by_partner = Column(Boolean, default=False)   # the owner's own staff run the building (services/partner.py)
    is_shared = Column(Boolean, nullable=True)        # several clients share it. Not set: see `shared`
    
    # Location
    province = Column(String(100), default="Bagmati")
    district = Column(String(100), default="Kathmandu")
    municipality = Column(String(100), nullable=False)
    ward_no = Column(Integer, default=1)
    neighborhood_landmark = Column(String(255), nullable=False)
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    
    # Physical Specs & Amenities
    road_access_ft = Column(Float, default=16.0)
    has_three_phase_power = Column(Boolean, default=False)
    has_forklift_ramp = Column(Boolean, default=False)
    has_cctv = Column(Boolean, default=False)
    has_cold_storage = Column(Boolean, default=False)
    temp_min_c = Column(Float, nullable=True)
    temp_max_c = Column(Float, nullable=True)
    amenities_json = Column(Text, nullable=True)

    # Physical Audit & Verification (On-Site inspection after registration)
    physical_audit_status = Column(Enum(PhysicalAuditStatus), default=PhysicalAuditStatus.PENDING_INSPECTION, nullable=False)
    physical_audit_notes = Column(Text, nullable=True)
    audited_by_incharge_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    audited_at = Column(DateTime, nullable=True)

    # Lifecycle & Audit
    is_approved = Column(Boolean, default=False)
    is_available = Column(Boolean, default=False)
    is_on_maintenance_hold = Column(Boolean, default=False)
    hold_reason_note = Column(Text, nullable=True)
    lease_contract_url = Column(String(500), nullable=True)
    property_doc_url = Column(String(500), nullable=True) # Optional per-warehouse ownership/tax document
    video_urls = Column(Text, nullable=True) # Comma-separated warehouse walkthrough video cloud URLs
    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    owner = relationship("User", foreign_keys=[owner_id], back_populates="warehouses")
    incharge_auditor = relationship("User", foreign_keys=[audited_by_incharge_id])
    photos = relationship("WarehousePhoto", back_populates="warehouse", cascade="all, delete-orphan")
    requests = relationship("WarehouseRequest", back_populates="warehouse")
    stock_items = relationship("StockItem", back_populates="warehouse")
    incharge_assignments = relationship("WarehouseInchargeAssignment", back_populates="warehouse")
    activity_logs = relationship("WarehouseActivityLog", back_populates="warehouse")
    change_requests = relationship("WarehouseChangeRequest", back_populates="warehouse", cascade="all, delete-orphan")

    @property
    def uses_bays(self) -> bool:
        from backend.services.space_types import uses_bays
        return uses_bays(self.space_type)

    @property
    def shared(self) -> bool:
        """Shared: clients choose how much space. Not shared: one client leases all of it.
        Until the owner or the admin says which, only a racked warehouse is shared."""
        return self.uses_bays if self.is_shared is None else bool(self.is_shared)


class WarehousePhoto(Base):
    __tablename__ = "warehouse_photos"

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False)
    photo_url = Column(String(500), nullable=False)
    caption = Column(String(255), nullable=True)
    is_cover = Column(Boolean, default=False)
    sort_order = Column(Integer, default=0)

    warehouse = relationship("Warehouse", back_populates="photos")


class WarehouseInchargeAssignment(Base):
    """
    Maps a Warehouse Incharge to one or multiple warehouses.
    """
    __tablename__ = "warehouse_incharge_assignments"

    id = Column(Integer, primary_key=True, index=True)
    incharge_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False)
    assigned_date = Column(DateTime, default=datetime.utcnow)
    is_active = Column(Boolean, default=True)

    incharge = relationship("User", back_populates="incharge_assignments")
    warehouse = relationship("Warehouse", back_populates="incharge_assignments")


class WarehouseActivityLog(Base):
    """
    Direct reports from the Warehouse Incharge to Admin regarding all activities:
    inspections, daily shift summaries, stock discrepancies, and maintenance notes.
    """
    __tablename__ = "warehouse_activity_logs"

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False)
    incharge_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    
    log_type = Column(String(100), nullable=False) # "DAILY_SUMMARY", "STOCK_INSPECTION", "MAINTENANCE_ALERT", "CLIENT_VISIT"
    summary = Column(String(255), nullable=False)
    detailed_notes = Column(Text, nullable=False)
    photos_url = Column(String(500), nullable=True)
    admin_reviewed = Column(Boolean, default=False)
    admin_feedback = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    warehouse = relationship("Warehouse", back_populates="activity_logs")
    incharge = relationship("User", back_populates="incharge_reports")


class WarehouseRequest(Base):
    """
    Client Lease Booking enforcing:
    - 10% Floor Block Rule: Ceil(req / (tot * 0.10)) * (tot * 0.10)
    - Zero Holding Liability for KWDC when idle
    - Privacy Shield (Owner and Client never see each other's details)
    """
    __tablename__ = "warehouse_requests"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False)
    
    requested_sqft = Column(Float, nullable=False)
    allocated_billed_sqft = Column(Float, nullable=False)   # 0 for a lease by pallet place or bay
    lease_unit = Column(String(10), default="AREA")         # AREA, PLACE, BAY, BUILDING (services/lease_units.py)
    unit_count = Column(Integer, nullable=True)             # how many places or bays
    
    monthly_base_rent = Column(Float, nullable=False)
    kwdc_margin_amount = Column(Float, nullable=False)
    vat_13_percent = Column(Float, nullable=False)
    total_monthly_bill = Column(Float, nullable=False)
    
    status = Column(Enum(BookingStatus), default=BookingStatus.PENDING_REVIEW, nullable=False)
    lease_start_date = Column(DateTime, nullable=True)
    lease_end_date = Column(DateTime, nullable=True)

    # Flexible 3-Tier Storage Duration (DAILY, WEEKLY, MONTHLY)
    booking_duration_type = Column(String(20), default="MONTHLY")  # DAILY, WEEKLY, MONTHLY
    duration_value = Column(Integer, default=3)                    # e.g. 3 days, 2 weeks, 6 months
    duration_days = Column(Integer, default=90)                    # Total days normalized
    client_intended_use = Column(String(255), default="Commercial Freight")

    # 1-Month Refundable Deposit, Inclusive VAT & 2-Hour SLA Hold Governance
    security_deposit_npr = Column(Float, default=0.0)
    deposit_status = Column(String(30), default="NONE") # NONE, DUE, HELD, REFUNDED, FORFEITED
    vat_inclusive_rate = Column(Float, nullable=True)
    terms_accepted = Column(Boolean, default=False)
    terms_accepted_at = Column(DateTime, nullable=True)
    sla_expires_at = Column(DateTime, nullable=True)
    sla_status = Column(String(30), default="HOLD_ACTIVE") # HOLD_ACTIVE, CONFIRMED, EXPIRED, CANCELLED
    sla_warning_sent = Column(Boolean, default=False)
    admin_confirmed = Column(Boolean, default=False)
    admin_confirmed_at = Column(DateTime, nullable=True)

    # 60-Day Advance Payment, Verification Workflow, Escalating Lien Alerts & Auction Forfeiture
    advance_payment_status = Column(String(50), default="PAYMENT_DUE") # PAYMENT_DUE, SUBMITTED, VERIFIED, PAID, OVERDUE_MONTH_1, ...
    payment_submitted_at = Column(DateTime, nullable=True)
    payment_reference = Column(String(120), nullable=True)
    payment_verified_at = Column(DateTime, nullable=True)
    payment_verified_by_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    assigned_at = Column(DateTime, nullable=True)
    overdue_since = Column(DateTime, nullable=True)
    default_countdown_deadline = Column(DateTime, nullable=True)
    is_gate_frozen = Column(Boolean, default=False)
    is_forfeited = Column(Boolean, default=False)
    last_reminder_sent_at = Column(DateTime, nullable=True)
    last_reminder_stage = Column(String(50), nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)

    client = relationship("User", foreign_keys=[client_id], back_populates="client_bookings")
    warehouse = relationship("Warehouse", back_populates="requests")
    invoice = relationship("TaxInvoice", back_populates="storage_booking", uselist=False)
    lien_notifications = relationship("LienNotificationLog", back_populates="booking", cascade="all, delete-orphan")
    auction_items = relationship("StockAuctionItem", back_populates="booking", cascade="all, delete-orphan")

    @property
    def space_text(self) -> str:
        from backend.services.space_types import space_text
        return space_text(self.lease_unit, self.unit_count, self.allocated_billed_sqft)

    @property
    def length_text(self) -> str:
        from backend.services.price_plan import length_text
        return length_text(self.booking_duration_type, self.duration_value)

    @property
    def price_text(self) -> str:
        """The agreed monthly price of one unit, e.g. 'Rs. 900 / pallet place / month'."""
        from backend.services.lease_units import price
        from backend.services.space_types import AREA, unit_price_text
        unit = self.lease_unit or AREA
        return unit_price_text(unit, self.vat_inclusive_rate or (price(self.warehouse, unit) if self.warehouse else 0))


# ---------------------------------------------------------------------------
# Module 3: Logistics & Freight Telemetry (Fleet Partner 2-Wheeler to Hauler)
# ---------------------------------------------------------------------------
class Vehicle(Base):
    """
    Fleet Partner Vehicle. Supports 2-Wheelers up to Heavy Container Trailers.
    """
    __tablename__ = "vehicles"

    id = Column(Integer, primary_key=True, index=True)
    fleet_partner_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    
    category = Column(Enum(VehicleCategory), default=VehicleCategory.MINI_TRUCK, nullable=False)
    model_name = Column(String(100), nullable=False) # e.g. "Honda Dio 110", "Tata Ace HT", "Bolero Camper", "Eicher Pro 3015"
    license_plate = Column(String(50), unique=True, index=True, nullable=False)
    bluebook_number = Column(String(100), nullable=False)
    bluebook_photo_url = Column(String(500), nullable=True)   # the first page
    bluebook_pages_json = Column(Text, nullable=True)          # every page: details page, tax page, ...
    insurance_pages_json = Column(Text, nullable=True)         # vehicle insurance papers (optional)
    removed_at = Column(DateTime, nullable=True)               # taken out of the fleet; old trips still show it

    payload_capacity_kg = Column(Float, nullable=False) # e.g. 30kg for bike, 10000kg for hauler
    volume_capacity_cft = Column(Float, default=0.0)
    fuel_type = Column(String(20), default="DIESEL")   # PETROL, DIESEL, EV, CNG
    ev_range_km = Column(Float, nullable=True)         # EV only: km on one full charge (longer jobs are not offered)
    is_verified = Column(Boolean, default=False)
    is_available = Column(Boolean, default=True)

    # Telemetry Cache
    current_lat = Column(Float, nullable=True)
    current_lng = Column(Float, nullable=True)
    last_telemetry_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    fleet_partner = relationship("User", back_populates="fleet_vehicles")
    drivers = relationship("Driver", foreign_keys="[Driver.assigned_vehicle_id]", back_populates="assigned_vehicle")

    @property
    def bluebook_pages(self) -> list:
        return json.loads(self.bluebook_pages_json) if self.bluebook_pages_json else [u for u in [self.bluebook_photo_url] if u]

    @bluebook_pages.setter
    def bluebook_pages(self, urls):
        self.bluebook_pages_json = json.dumps(list(urls)) if urls else None
        self.bluebook_photo_url = urls[0] if urls else None

    @property
    def insurance_pages(self) -> list:
        return json.loads(self.insurance_pages_json) if self.insurance_pages_json else []

    @insurance_pages.setter
    def insurance_pages(self, urls):
        self.insurance_pages_json = json.dumps(list(urls)) if urls else None

    dispatches = relationship("DispatchOrder", foreign_keys="[DispatchOrder.vehicle_id]", back_populates="vehicle")


class Driver(_PinHolder, Base):
    """
    Individual driver employed or rostered by a Fleet Partner.
    """
    __tablename__ = "drivers"

    id = Column(Integer, primary_key=True, index=True)
    fleet_partner_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    assigned_vehicle_id = Column(Integer, ForeignKey("vehicles.id"), nullable=True)   # the one they drive now
    more_vehicle_ids_json = Column(Text, nullable=True)                               # other vehicles they may also drive
    
    full_name = Column(String(255), nullable=False)
    phone_number = Column(String(50), unique=True, nullable=False)
    license_number = Column(String(100), unique=True, nullable=False)
    license_category = Column(String(255), default="Category B (Van / Pickup / Light 4-Wheeler)")
    id_document_type = Column(String(50), default="CITIZENSHIP") # CITIZENSHIP or NID
    citizenship_no = Column(String(100), nullable=False)
    license_photo_url = Column(String(500), nullable=True)
    license_photo_front_url = Column(String(500), nullable=True)
    license_photo_back_url = Column(String(500), nullable=True)
    citizenship_photo_url = Column(String(500), nullable=True)
    profile_photo_url = Column(String(500), nullable=True)
    id_doc_front_url = Column(String(500), nullable=True)
    id_doc_back_url = Column(String(500), nullable=True)
    blood_group = Column(String(10), nullable=True)
    emergency_contact_name = Column(String(255), nullable=True)
    emergency_contact_phone = Column(String(50), nullable=True)
    has_clean_traffic_record = Column(Boolean, default=True)
    is_standby = Column(Boolean, default=False)
    login_pin = Column(String(255), nullable=True)   # stored hashed, see _PinHolder
    sign_in_valid_from = Column(Integer, nullable=True)
    pin_reset_otp = Column(String(10), nullable=True)
    pin_reset_expires_at = Column(DateTime, nullable=True)
    kyc_status = Column(Enum(KycStatus), default=KycStatus.PENDING_SUBMISSION, nullable=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    fleet_partner = relationship("User", back_populates="fleet_drivers")
    assigned_vehicle = relationship("Vehicle", foreign_keys=[assigned_vehicle_id], back_populates="drivers")
    dispatches = relationship("DispatchOrder", foreign_keys="[DispatchOrder.driver_id]", back_populates="driver")

    @property
    def more_vehicle_ids(self) -> list:
        return json.loads(self.more_vehicle_ids_json) if self.more_vehicle_ids_json else []

    @more_vehicle_ids.setter
    def more_vehicle_ids(self, ids):
        self.more_vehicle_ids_json = json.dumps(list(ids)) if ids else None


class DispatchOrder(Base):
    """
    Commercial freight order with origin and up to 5 multi-drop delivery stops,
    distance-tiered margins, live GPS telemetry broadcast, and digital signature POD.
    """
    __tablename__ = "dispatch_orders"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    fleet_partner_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    vehicle_id = Column(Integer, ForeignKey("vehicles.id"), nullable=True)
    driver_id = Column(Integer, ForeignKey("drivers.id"), nullable=True)

    cargo_description = Column(String(255), default="Commercial Freight")
    required_vehicle_category = Column(Enum(VehicleCategory), default=VehicleCategory.MINI_TRUCK)
    pickup_address = Column(String(255), nullable=False)
    pickup_lat = Column(Float, nullable=False)
    pickup_lng = Column(Float, nullable=False)

    total_distance_km = Column(Float, default=0.0)
    base_freight_tariff = Column(Float, nullable=False)
    kwdc_margin_amount = Column(Float, nullable=False)
    vat_13_percent = Column(Float, nullable=False)
    total_fare_npr = Column(Float, nullable=False)

    status = Column(Enum(FreightStatus), default=FreightStatus.REQUESTED, nullable=False)
    live_lat = Column(Float, nullable=True)
    live_lng = Column(Float, nullable=True)
    telemetry_heading = Column(Float, nullable=True)
    last_telemetry_at = Column(DateTime, nullable=True)

    consignee_signature_url = Column(String(500), nullable=True)
    delivery_proof_photo_url = Column(String(500), nullable=True)
    delivery_otp = Column(String(6), nullable=True)
    delivered_at = Column(DateTime, nullable=True)

    # Option A: InDrive-style Pricing & Counter-Offer Negotiations
    benchmark_fare_npr = Column(Float, nullable=True)
    client_offered_fare_npr = Column(Float, nullable=True)
    cargo_weight_kg = Column(Float, default=1000.0)

    # Emergency Breakdown Mid-Trip Reassignment Tracking
    reassigned_from_vehicle_id = Column(Integer, ForeignKey("vehicles.id"), nullable=True)
    reassigned_from_driver_id = Column(Integer, ForeignKey("drivers.id"), nullable=True)
    reassignment_reason = Column(String(500), nullable=True)
    commission_settled = Column(Boolean, default=False)
    commission_settled_at = Column(DateTime, nullable=True)
    # Phase 2: client may prepay the fare to KTM-WDC (online or bank) instead of cash to the driver
    client_payment_status = Column(String(20), default="UNPAID")   # UNPAID, SUBMITTED, PAID
    client_payment_method = Column(String(30), nullable=True)
    client_payment_ref = Column(String(120), nullable=True)
    client_paid_at = Column(DateTime, nullable=True)
    # The client's star rating of the delivery (1-5), shown to the driver as their score
    client_rating = Column(Integer, nullable=True)
    client_rating_note = Column(String(300), nullable=True)
    rated_at = Column(DateTime, nullable=True)
    # Owner-set fares (2026-12): the client picks a priced vehicle; its owner / driver accepts or declines (10 min)
    pricing_mode = Column(String(20), nullable=True)        # RATE_CARD, or NULL for old open-offer orders
    offered_vehicle_id = Column(Integer, nullable=True)     # the vehicle the booking is waiting on now
    offer_expires_at = Column(DateTime, nullable=True)
    offer_state = Column(String(20), nullable=True)         # WAITING, ACCEPTED, NONE_ACCEPTED
    offer_queue_json = Column(Text, nullable=True)          # next vehicles to ask (same price or cheaper)
    rate_options_json = Column(Text, nullable=True)         # loading help / night, as chosen by the client
    created_at = Column(DateTime, default=datetime.utcnow)

    client = relationship("User", foreign_keys=[client_id], back_populates="dispatch_orders_as_client")
    vehicle = relationship("Vehicle", foreign_keys=[vehicle_id], back_populates="dispatches")
    driver = relationship("Driver", foreign_keys=[driver_id], back_populates="dispatches")
    reassigned_from_vehicle = relationship("Vehicle", foreign_keys=[reassigned_from_vehicle_id])
    reassigned_from_driver = relationship("Driver", foreign_keys=[reassigned_from_driver_id])
    stops = relationship("DeliveryStop", back_populates="dispatch_order", cascade="all, delete-orphan")
    counter_offers = relationship("FreightCounterOffer", back_populates="order", cascade="all, delete-orphan")
    invoice = relationship("TaxInvoice", back_populates="freight_order", uselist=False)


class DeliveryStop(Base):
    __tablename__ = "delivery_stops"

    id = Column(Integer, primary_key=True, index=True)
    dispatch_order_id = Column(Integer, ForeignKey("dispatch_orders.id"), nullable=False)
    stop_sequence = Column(Integer, nullable=False)
    consignee_name = Column(String(255), nullable=False)
    consignee_phone = Column(String(50), nullable=False)
    destination_address = Column(String(255), nullable=False)
    dest_lat = Column(Float, nullable=False)
    dest_lng = Column(Float, nullable=False)
    is_completed = Column(Boolean, default=False)
    completed_at = Column(DateTime, nullable=True)

    dispatch_order = relationship("DispatchOrder", back_populates="stops")


class FreightCounterOffer(Base):
    """
    InDrive-style negotiation counter-offer submitted by Drivers / Fleet Partners.
    """
    __tablename__ = "freight_counter_offers"

    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, ForeignKey("dispatch_orders.id"), nullable=False)
    fleet_partner_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    driver_id = Column(Integer, ForeignKey("drivers.id"), nullable=True)
    vehicle_id = Column(Integer, ForeignKey("vehicles.id"), nullable=True)

    offered_fare_npr = Column(Float, nullable=False)
    counter_note = Column(String(255), nullable=True) # e.g. "Includes helper for loading", "Ready in 10 mins"
    status = Column(String(50), default="PENDING") # PENDING, ACCEPTED, REJECTED, WITHDRAWN
    created_at = Column(DateTime, default=datetime.utcnow)

    order = relationship("DispatchOrder", back_populates="counter_offers")
    fleet_partner = relationship("User", foreign_keys=[fleet_partner_id])
    driver = relationship("Driver", foreign_keys=[driver_id])
    vehicle = relationship("Vehicle", foreign_keys=[vehicle_id])


class DriverDismissedOrder(Base):
    """Tracks open dispatch orders explicitly declined by an Independent Owner-Driver."""
    __tablename__ = "driver_dismissed_orders"

    id = Column(Integer, primary_key=True, index=True)
    driver_id = Column(Integer, ForeignKey("drivers.id"), nullable=False, index=True)
    order_id = Column(Integer, ForeignKey("dispatch_orders.id"), nullable=False, index=True)
    dismissed_at = Column(DateTime, default=datetime.utcnow)


# ---------------------------------------------------------------------------
# Module 4: Inventory & ISO/IEC 18004 QR (Carton, Pallet, Container)
# ---------------------------------------------------------------------------
class StockItem(Base):
    __tablename__ = "stock_items"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False)
    booking_id = Column(Integer, ForeignKey("warehouse_requests.id"), nullable=True)
    
    sku_code = Column(String(100), unique=True, index=True, nullable=False)
    item_name = Column(String(255), nullable=False)
    category = Column(String(100), default="General Merchandise")
    unit_type = Column(Enum(InventoryUnitType), default=InventoryUnitType.CARTOON, nullable=False)
    total_quantity = Column(Integer, default=0)        # Checked-in units on hand and free to send out (never includes unchecked goods)
    expected_quantity = Column(Integer, default=0)     # Declared by the client but not yet checked in at the dock (cannot go out)
    reserved_quantity = Column(Integer, default=0)     # Units reserved on pending outward passes/dispatches
    dispatched_quantity = Column(Integer, default=0)   # Cumulative dispatched units cleared outward
    unit_value_npr = Column(Float, nullable=True)      # Client's declared value of one unit (for insurance cover checks)
    verification_status = Column(String(40), default="PENDING_DOCK_VERIFICATION")
    allocation_scope = Column(String(30), default="BAY_RACK") # WHOLE_SPACE or BAY_RACK
    bay_code = Column(String(50), nullable=True)
    rack_code = Column(String(50), nullable=True)
    bay_rack_location = Column(String(100), default="Not placed yet")  # shown only through `place`
    packing_list_doc_url = Column(String(500), nullable=True)
    qr_mode = Column(String(10), default="BOX")           # BOX = a QR sticker on every box; LOT = one QR for the lot + a count
    units_version = Column(Integer, default=0)            # 1 = the totals are worked out from the boxes/lots (one record of the truth)
    inward_date = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    warehouse = relationship("Warehouse", back_populates="stock_items")
    units = relationship("InventoryUnit", back_populates="stock_item", cascade="all, delete-orphan")

    @property
    def in_bays(self) -> bool:
        """Goods have a bay / rack only in a racked warehouse (and not when the client takes a whole space there)."""
        return bool(self.warehouse and self.warehouse.uses_bays) and (self.allocation_scope or "") != "WHOLE_SPACE"

    @property
    def place(self) -> str:
        from backend.services.space_types import NOT_PLACED, WHOLE_SPACE_TEXT
        if not self.in_bays:
            return WHOLE_SPACE_TEXT
        return NOT_PLACED if self.bay_rack_location in (None, "", "WHOLE_SPACE") else self.bay_rack_location

    def put_in_bay(self, bay, unit=None) -> bool:
        """The in-charge typed a bay for this stock (or one box of it). Ignored where there are no bays."""
        from backend.services.space_types import NOT_PLACED, WHOLE_SPACE_TEXT
        bay = (bay or "").strip()
        if not bay or bay in (NOT_PLACED, WHOLE_SPACE_TEXT) or not (self.warehouse and self.warehouse.uses_bays):
            return False
        self.allocation_scope = "BAY_RACK"
        self.bay_rack_location = bay
        self.bay_code = None    # the typed place replaces an older bay code
        for u in ([unit] if unit is not None else self.units):
            u.bay_rack_location = bay
        return True


class StockMovementLog(Base):
    """Double-entry stock ledger auditing every partial inward, reservation, outward clearance, and verification."""
    __tablename__ = "stock_movement_logs"

    id = Column(Integer, primary_key=True, index=True)
    stock_item_id = Column(Integer, ForeignKey("stock_items.id"), nullable=False, index=True)
    booking_id = Column(Integer, ForeignKey("warehouse_requests.id"), nullable=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    actor_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)

    movement_type = Column(String(40), nullable=False) # INWARD_LOGGED, INWARD_VERIFIED, OUTWARD_RESERVED, OUTWARD_DISPATCHED, FULL_CLEARANCE
    quantity_delta = Column(Integer, nullable=False)
    balance_after = Column(Integer, nullable=False)
    gate_pass_id = Column(Integer, ForeignKey("gate_passes.id"), nullable=True)
    dispatch_order_id = Column(Integer, ForeignKey("dispatch_orders.id"), nullable=True)
    remarks = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class InventoryUnit(Base):
    """
    Physical unit tracking: Individual Carton, Pallet, or Shipping Container.
    Each holds its unique cryptographic QR and tracking status.
    """
    __tablename__ = "inventory_units"

    id = Column(Integer, primary_key=True, index=True)
    stock_item_id = Column(Integer, ForeignKey("stock_items.id"), nullable=False)
    unit_type = Column(Enum(InventoryUnitType), default=InventoryUnitType.CARTOON, nullable=False)
    serial_or_container_no = Column(String(100), unique=True, index=True, nullable=False) # e.g. "MSKU-9988112" or "BOX-KTM-001"
    qr_code_hash = Column(String(255), unique=True, nullable=False)
    gross_weight_kg = Column(Float, default=1.0)
    # EXPECTED (sticker made, not checked in) -> IN_STORAGE -> LOADED (on an outbound truck) -> DISPATCHED;
    # also MISSING, DAMAGED, VOID (old QR after a reprint / replaced master sticker). VERIFIED_IN_STORAGE = legacy in-storage.
    status = Column(String(50), default="IN_STORAGE")
    bay_rack_location = Column(String(100), default="Bay-1 / Rack-A")
    box_index = Column(Integer, nullable=True)             # "Box 17 of 300"
    quantity = Column(Integer, default=1)                  # 1 for a box; a lot QR stands for this many units
    is_group = Column(Boolean, default=False)              # a pallet QR that stands for several boxes
    parent_unit_id = Column(Integer, ForeignKey("inventory_units.id"), nullable=True)  # the pallet this box sits on
    inbound_gate_pass_id = Column(Integer, nullable=True)  # pass it was checked in on (box scan)
    outbound_gate_pass_id = Column(Integer, nullable=True) # pass it was loaded on (box scan)
    checked_in_at = Column(DateTime, nullable=True)
    printed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    stock_item = relationship("StockItem", back_populates="units")

    @property
    def place(self) -> str:
        s = self.stock_item
        own = self.bay_rack_location not in (None, "", "WHOLE_SPACE")
        return self.bay_rack_location if (s and s.in_bays and own) else (s.place if s else "")


class GatePass(Base):
    __tablename__ = "gate_passes"

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    incharge_id = Column(Integer, ForeignKey("users.id"), nullable=True) # Inspected/Authorized by Incharge
    stock_item_id = Column(Integer, ForeignKey("stock_items.id"), nullable=True)
    booking_id = Column(Integer, ForeignKey("warehouse_requests.id"), nullable=True)
    dispatch_order_id = Column(Integer, ForeignKey("dispatch_orders.id"), nullable=True)  # KTM-WDC truck carrying these goods
    pass_type = Column(String(20), nullable=False) # INWARD, OUTWARD
    vehicle_plate = Column(String(50), nullable=False)
    driver_name = Column(String(255), nullable=False)
    driver_phone = Column(String(50), nullable=True)
    invoice_urls_json = Column(Text, nullable=True)        # the bill of the goods, needed for every goods in
    unit_type = Column(Enum(InventoryUnitType), default=InventoryUnitType.CARTOON)
    scanned_units_count = Column(Integer, default=0)
    status = Column(String(30), default="PENDING") # PENDING, COMPLETED, REJECTED, CANCELLED, EXPIRED
    batch_group_id = Column(String(64), nullable=True, index=True)
    expires_at = Column(DateTime, nullable=True)
    verified_at = Column(DateTime, nullable=True)
    arrived_at = Column(DateTime, nullable=True)  # inbound truck let in at the gate; goods still to be checked in
    loaded_at = Column(DateTime, nullable=True)   # outbound: the in-charge finished loading, so the guard may let it out
    handling_by = Column(String(12), nullable=True)        # who loads / unloads: WAREHOUSE (charged), OWN (free), empty = not chosen
    handling_rates_json = Column(Text, nullable=True)      # the prices the client saw when choosing
    remarks = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    warehouse = relationship("Warehouse")
    client = relationship("User", foreign_keys=[client_id])
    incharge = relationship("User", foreign_keys=[incharge_id])
    stock_links = relationship("GatePassStockLink", back_populates="gate_pass", cascade="all, delete-orphan")


# ---------------------------------------------------------------------------
# Module 5: FinTech & Nepal IRD Schedule 13 13% VAT
# ---------------------------------------------------------------------------
class TaxInvoice(Base):
    __tablename__ = "tax_invoices"

    id = Column(Integer, primary_key=True, index=True)
    invoice_number = Column(String(100), unique=True, index=True, nullable=False)
    
    storage_booking_id = Column(Integer, ForeignKey("warehouse_requests.id"), nullable=True)
    freight_order_id = Column(Integer, ForeignKey("dispatch_orders.id"), nullable=True)
    equipment_job_id = Column(Integer, nullable=True, index=True)
    
    buyer_name = Column(String(255), nullable=False)
    buyer_pan_vat = Column(String(50), nullable=True)
    seller_name = Column(String(255), default="Kathmandu Warehousing & Distribution Center Pvt. Ltd.")
    seller_pan_vat = Column(String(50), default="600987654")
    
    taxable_base_amount = Column(Float, nullable=False)
    kwdc_admin_margin = Column(Float, nullable=False)
    vat_13_percent = Column(Float, nullable=False)
    gross_total_npr = Column(Float, nullable=False)
    
    qr_payload = Column(Text, nullable=False)
    payment_status = Column(Enum(PaymentStatus), default=PaymentStatus.UNPAID, nullable=False)
    issued_at = Column(DateTime, default=datetime.utcnow)
    # Phase 2: monthly bill invoices (storage_booking_id stays NULL for these so booking.invoice
    # keeps pointing at the first/advance invoice), fiscal year and provisional flag.
    lease_bill_id = Column(Integer, ForeignKey("lease_bills.id"), nullable=True, index=True)
    fiscal_year = Column(String(10), nullable=True)
    is_provisional = Column(Boolean, default=True)

    storage_booking = relationship("WarehouseRequest", back_populates="invoice")
    freight_order = relationship("DispatchOrder", back_populates="invoice")


# ---------------------------------------------------------------------------
# Module 5.1: Stock & Cargo Underwriting Insurance
# ---------------------------------------------------------------------------
class InsuranceAgency(Base):
    """An insurance company that clients can choose. The admin keeps this list."""
    __tablename__ = "insurance_agencies"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    contact_person = Column(String(255), nullable=True)
    email = Column(String(255), nullable=False)        # requests are sent here
    phone = Column(String(50), nullable=True)
    about = Column(String(500), nullable=True)
    rating = Column(Float, default=4.0)                # 1 to 5, given by the admin
    is_default = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class StockInsurancePolicy(Base):
    __tablename__ = "stock_insurance_policies"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False)
    booking_id = Column(Integer, ForeignKey("warehouse_requests.id"), nullable=True)

    policy_number = Column(String(100), unique=True, index=True, nullable=True)
    commodity_type = Column(String(150), nullable=False)
    declared_valuation_npr = Column(Float, nullable=False)
    covered_quantity = Column(Integer, nullable=True)  # Units insured (optional; value cover always applies)
    coverage_scope = Column(String(255), default="Fire, Lightning, Earthquake, Monsoon Flood, Burglary")
    stock_manifest_summary = Column(Text, nullable=False)
    invoice_document_ref = Column(String(255), nullable=True)
    packing_list_doc_url = Column(String(500), nullable=True)

    underwriter_name = Column(String(255), default="Shikhar Insurance Co. Ltd.")
    premium_rate_percent = Column(Float, default=0.25)
    premium_amount_npr = Column(Float, default=0.0)
    vat_13_percent = Column(Float, default=0.0)
    total_payable_npr = Column(Float, default=0.0)

    status = Column(String(50), default="REQUESTED", nullable=False)
    payment_status = Column(String(50), default="UNPAID") # UNPAID, PAYMENT_SUBMITTED, PAID
    payment_ref = Column(String(120), nullable=True)
    coverage_start_date = Column(DateTime, nullable=True)
    coverage_end_date = Column(DateTime, nullable=True)
    expiry_reminded_at = Column(DateTime, nullable=True)
    admin_notes = Column(Text, nullable=True)
    certificate_qr_payload = Column(Text, nullable=True)
    # The insurance agency the client chose. It works on its own page, opened with a secret link (services/insurance_agency.py)
    agency_id = Column(Integer, ForeignKey("insurance_agencies.id"), nullable=True)
    agency_key = Column(String(40), nullable=True)
    agency_sent_at = Column(DateTime, nullable=True)
    quoted_at = Column(DateTime, nullable=True)
    agency_note = Column(Text, nullable=True)
    document_urls_json = Column(Text, nullable=True)        # the policy papers from the agency
    documents_sent_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    agency = relationship("InsuranceAgency", foreign_keys=[agency_id])
    client = relationship("User", foreign_keys=[client_id])
    warehouse = relationship("Warehouse", foreign_keys=[warehouse_id])
    booking = relationship("WarehouseRequest", foreign_keys=[booking_id])


# ---------------------------------------------------------------------------
# Module 6: Heavy Machinery Fleet
# ---------------------------------------------------------------------------
class HeavyEquipment(Base):
    __tablename__ = "heavy_equipments"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    equipment_type = Column(String(100), nullable=False)
    model_name = Column(String(255), nullable=False)
    registration_no = Column(String(100), nullable=True)
    capacity_ton = Column(Float, nullable=False)
    hourly_rate_npr = Column(Float, default=1500.0)
    daily_rate_npr = Column(Float, nullable=False)
    monthly_rate_npr = Column(Float, nullable=False)
    operator_included = Column(Boolean, default=True)
    location_city = Column(String(100), default="Kathmandu")
    photo_url = Column(String(500), nullable=True)
    is_approved = Column(Boolean, default=False)
    is_available = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    owner = relationship("User", back_populates="equipment_items")
    jobs = relationship("EquipmentJob", back_populates="equipment")


class EquipmentOperator(_PinHolder, Base):
    """Operator/driver for Forklifts, Cranes, Reach-Stackers & Excavators (Independent vs Commercial Rental Fleet)."""
    __tablename__ = "equipment_operators"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    assigned_equipment_id = Column(Integer, ForeignKey("heavy_equipments.id"), nullable=True)
    full_name = Column(String(255), nullable=False)
    phone_number = Column(String(50), unique=True, nullable=False)
    certification_no = Column(String(100), nullable=True)
    profile_photo_url = Column(String(500), nullable=True)
    login_pin = Column(String(255), nullable=True)   # stored hashed, see _PinHolder
    sign_in_valid_from = Column(Integer, nullable=True)
    pin_reset_otp = Column(String(10), nullable=True)
    pin_reset_expires_at = Column(DateTime, nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    owner = relationship("User", foreign_keys=[owner_id])
    assigned_equipment = relationship("HeavyEquipment", foreign_keys=[assigned_equipment_id])


class EquipmentJob(Base):
    __tablename__ = "equipment_jobs"

    id = Column(Integer, primary_key=True, index=True)
    equipment_id = Column(Integer, ForeignKey("heavy_equipments.id"), nullable=False)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    operator_id = Column(Integer, ForeignKey("equipment_operators.id"), nullable=True)
    duration_type = Column(String(50), default="DAILY")
    duration_units = Column(Integer, default=1)
    site_address = Column(String(255), default="Kathmandu Valley Facility")
    notes = Column(String(500), nullable=True)
    base_cost_npr = Column(Float, default=0.0)
    platform_fee_npr = Column(Float, default=0.0)
    vat_13_percent = Column(Float, default=0.0)
    total_cost_npr = Column(Float, nullable=False)
    commission_settled = Column(Boolean, default=False)
    client_payment_status = Column(String(20), default="UNPAID")   # UNPAID, SUBMITTED, PAID
    client_payment_method = Column(String(30), nullable=True)
    client_payment_ref = Column(String(120), nullable=True)
    client_paid_at = Column(DateTime, nullable=True)
    status = Column(String(50), default="CONFIRMED")
    site_photos_json = Column(Text, nullable=True)   # operator's site photos: [{"url","note","at"}]
    completed_at = Column(DateTime, nullable=True)
    start_date = Column(DateTime, default=datetime.utcnow)

    equipment = relationship("HeavyEquipment", back_populates="jobs")
    operator = relationship("EquipmentOperator", foreign_keys=[operator_id])


# ---------------------------------------------------------------------------
# Module 8: Persistent Media Uploads (Works across Vercel & Mobile Apps)
# ---------------------------------------------------------------------------
class MediaAsset(Base):
    __tablename__ = "media_assets"

    id = Column(Integer, primary_key=True, index=True)
    uploader_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    category = Column(String(60), default="GENERAL") # WAREHOUSE_PHOTO, WAREHOUSE_VIDEO, KYC_DOCUMENT, INVOICE_PACKING_LIST, EPOD_PROOF
    filename = Column(String(255), nullable=False)
    content_type = Column(String(100), default="image/jpeg")
    file_size_bytes = Column(Integer, default=0)
    storage_provider = Column(String(40), default="POSTGRES_FALLBACK") # SUPABASE_STORAGE, POSTGRES_FALLBACK
    cloud_url = Column(String(500), nullable=True)
    storage_path = Column(String(500), nullable=True)
    data_base64 = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


# ---------------------------------------------------------------------------
# Module 7: Security Agency & Granular Incident Escalation
# ---------------------------------------------------------------------------
class SecurityAgency(Base):
    __tablename__ = "security_agencies"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    agency_name = Column(String(255), nullable=False)
    home_ministry_license_no = Column(String(100), unique=True, nullable=False)
    emergency_contact_phone = Column(String(50), nullable=False)
    is_verified = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="security_agency_profile")
    guards = relationship("GuardPersonnel", back_populates="agency")


class GuardPersonnel(_PinHolder, Base):
    __tablename__ = "guard_personnel"

    id = Column(Integer, primary_key=True, index=True)
    # Empty for in-house guards added by the warehouse in-charge or KTM-WDC admin
    agency_id = Column(Integer, ForeignKey("security_agencies.id"), nullable=True)
    guard_name = Column(String(255), nullable=False)
    phone_number = Column(String(50), nullable=False)
    assigned_warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=True)
    shift_type = Column(String(50), default="DAY")
    is_active = Column(Boolean, default=True)
    # KTM-WDC Ops app sign-in (mobile number + PIN, stored hashed)
    login_pin_hash = Column(String(255), nullable=True)
    sign_in_valid_from = Column(Integer, nullable=True)
    profile_photo_url = Column(String(500), nullable=True)
    added_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    last_login_at = Column(DateTime, nullable=True)

    agency = relationship("SecurityAgency", back_populates="guards")
    incidents = relationship("IncidentReport", back_populates="guard")


class IncidentReport(Base):
    """
    Granular incident reporting:
    - Minor rat/rodent damage on packaging
    - Monsoon water seepage
    - Seal tampering
    - Structural cracks
    - Fire hazard or burglary
    With 1-click Admin and Nepal Police notification.
    """
    __tablename__ = "incident_reports"

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False)
    guard_id = Column(Integer, ForeignKey("guard_personnel.id"), nullable=True)
    incharge_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    
    incident_category = Column(String(100), nullable=False) # e.g. "RODENT_PEST_DAMAGE", "WATER_SEEPAGE", "SEAL_TAMPERING", "FIRE_ALERT"
    severity = Column(Enum(IncidentSeverity), default=IncidentSeverity.MINOR, nullable=False)
    description = Column(Text, nullable=False)
    evidence_photo_url = Column(String(500), nullable=True)
    
    action_taken = Column(Text, nullable=True) # e.g., "Pest trap set", "Goods moved to dry rack", "Police alerted"
    police_alert_dispatched = Column(Boolean, default=False)
    admin_notified = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    guard = relationship("GuardPersonnel", back_populates="incidents")


# ---------------------------------------------------------------------------
# Module 8: SuperAdmin Platform Configuration & Fare Tariff Engine
# ---------------------------------------------------------------------------
class PlatformConfig(Base):
    """
    Central Admin control for platform margins, vehicle base flag drops,
    per-KM tariffs, and weight tiers.
    """
    __tablename__ = "platform_configs"

    id = Column(Integer, primary_key=True, index=True)
    config_key = Column(String(100), unique=True, default="DEFAULT_CONFIG", nullable=False)

    # 1. Platform Commission / Margin (Admin configurable, e.g. 10.0 for 10%)
    platform_margin_percent = Column(Float, default=10.0)
    lease_discount_json = Column(Text, nullable=True)       # suggested % off the 1-month rent for 3, 6 and 12+ months

    # 2. Base Flag Drop by Vehicle Category (NPR)
    flag_drop_van_pickup = Column(Float, default=1200.0)        # Pickup / Tata Ace / Bolero (< 1.5T)
    flag_drop_mini_truck = Column(Float, default=1800.0)        # Mini Truck (1.5T - 3.5T)
    flag_drop_heavy_truck = Column(Float, default=3200.0)       # Heavy Truck (3.5T - 10T)
    flag_drop_container_trailer = Column(Float, default=5000.0) # Container / Trailer (> 10T)

    # 3. Distance Rate (NPR per KM)
    rate_per_km_van_pickup = Column(Float, default=65.0)
    rate_per_km_mini_truck = Column(Float, default=85.0)
    rate_per_km_heavy_truck = Column(Float, default=125.0)
    rate_per_km_container_trailer = Column(Float, default=175.0)

    # 4. Cargo Weight Surcharge (NPR per Metric Tonne)
    weight_rate_per_tonne = Column(Float, default=150.0)

    # 5. Tax & Adjustments
    vat_rate_percent = Column(Float, default=13.0)
    fuel_multiplier = Column(Float, default=1.0)
    rate_guidance_json = Column(Text, nullable=True)

    # 6. Unpaid commission: new trips and machine jobs stop above an amount for each vehicle size, or after this many days
    commission_limits_json = Column(Text, nullable=True)     # {size: rupees}; empty = commission_limit.DEFAULT_LIMITS
    commission_grace_days = Column(Integer, default=15)
    commission_rule_from = Column(DateTime, default=datetime.utcnow)   # older debts get the full days from here

    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


# ---------------------------------------------------------------------------
# Module 9: Warehouseman's Lien, Escalating Notifications & Stock Auction
# ---------------------------------------------------------------------------
class LienNotificationLog(Base):
    """
    Audit log of escalating overdue payment reminders dispatched to clients:
    - MONTH_1 (Day 30): Grace period notice
    - NOTICE_15_DAYS (Day 45): 15 days left before forfeiture
    - NOTICE_7_DAYS (Day 53): 1 week urgent legal notice
    - GATE_FROZEN_5_DAYS (Day 55): 5 days left, outbound gate passes blocked
    - FINAL_NOTICE_48_HOURS (Day 58): 2 days (48 hrs) final warning
    - FORFEITED (Day 60): Stock ownership transferred to KTM-WDC for auction
    """
    __tablename__ = "lien_notification_logs"

    id = Column(Integer, primary_key=True, index=True)
    booking_id = Column(Integer, ForeignKey("warehouse_requests.id"), nullable=False)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    stage = Column(String(50), nullable=False)
    message = Column(Text, nullable=False)
    email_dispatched = Column(Boolean, default=False)
    sent_at = Column(DateTime, default=datetime.utcnow)

    booking = relationship("WarehouseRequest", back_populates="lien_notifications")
    client = relationship("User")


class StockAuctionItem(Base):
    """
    Inventory forfeited to KTM-WDC after 60 days of lease non-payment
    (or short-term overstay forfeiture), catalogued for liquidation auction.
    """
    __tablename__ = "stock_auction_items"

    id = Column(Integer, primary_key=True, index=True)
    booking_id = Column(Integer, ForeignKey("warehouse_requests.id"), nullable=False)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    lot_number = Column(String(100), unique=True, nullable=False)
    item_summary = Column(Text, nullable=False)
    estimated_valuation_npr = Column(Float, default=0.0)
    arrears_owed_npr = Column(Float, default=0.0)
    reserve_price_npr = Column(Float, default=0.0)
    winning_bid_npr = Column(Float, nullable=True)

    auction_status = Column(String(50), default="CATALOGUED") # CATALOGUED, AUCTION_ACTIVE, SOLD, REDEEMED
    buyer_name = Column(String(255), nullable=True)
    buyer_phone = Column(String(50), nullable=True)
    admin_notes = Column(Text, nullable=True)

    forfeited_at = Column(DateTime, default=datetime.utcnow)
    auction_scheduled_at = Column(DateTime, nullable=True)
    sold_at = Column(DateTime, nullable=True)

    booking = relationship("WarehouseRequest", back_populates="auction_items")
    warehouse = relationship("Warehouse")
    client = relationship("User")


class ClientSavedAddress(Base):
    """
    Saved pickup / consignee delivery hubs for rapid 1-click dispatch scheduling.
    """
    __tablename__ = "client_saved_addresses"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    label = Column(String(100), nullable=False)        # e.g. "Kalanki Wholesale Depot"
    address = Column(String(255), nullable=False)
    contact_name = Column(String(150), nullable=False)
    contact_phone = Column(String(50), nullable=False)
    lat = Column(Float, default=27.7172)
    lng = Column(Float, default=85.3240)
    created_at = Column(DateTime, default=datetime.utcnow)

    client = relationship("User")


class WarehouseChangeRequest(Base):
    """
    Sanctioned change workflow for Property Owners after Admin lockout:
    - 15-Day Notice Unleased Delisting Request
    - Annual Tariff / Rate Revision Request
    """
    __tablename__ = "warehouse_change_requests"

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    request_type = Column(String(50), nullable=False) # DELISTING_15_DAYS, RATE_REVISION
    requested_rate_per_sqft = Column(Float, nullable=True)
    requested_rates_json = Column(Text, nullable=True)      # new prices for 3, 6 and 12+ months
    reason_note = Column(Text, nullable=False)
    status = Column(String(50), default="PENDING_REVIEW") # PENDING_REVIEW, APPROVED, REJECTED
    admin_notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    processed_at = Column(DateTime, nullable=True)

    warehouse = relationship("Warehouse", back_populates="change_requests")
    owner = relationship("User")


class SmsOutboxLog(Base):
    """
    Transactional SMS & Dev/QA Sandbox Outbox Log.
    Records Sparrow SMS, Twilio, and zero-cost Sandbox OTP/alert dispatches.
    """
    __tablename__ = "sms_outbox_logs"

    id = Column(Integer, primary_key=True, index=True)
    phone_number = Column(String(50), nullable=False, index=True)
    message = Column(Text, nullable=False)
    purpose = Column(String(50), default="OTP") # OTP, PASSWORD_RESET, DISPATCH_ALERT, LIEN_NOTICE
    provider = Column(String(50), default="SANDBOX_OUTBOX")
    status = Column(String(50), default="QUEUED_SANDBOX")
    external_ref = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class InsuranceClaim(Base):
    """
    Damage / Loss Insurance Claim filed against an insured StockInsurancePolicy.
    """
    __tablename__ = "insurance_claims"

    id = Column(Integer, primary_key=True, index=True)
    policy_id = Column(Integer, ForeignKey("stock_insurance_policies.id"), nullable=False)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False)

    claim_number = Column(String(100), unique=True, nullable=False)
    incident_type = Column(String(100), nullable=False) # FIRE, MONSOON_FLOOD, THEFT, WATER_DAMAGE, OTHER
    incident_date = Column(String(50), nullable=False)
    claim_amount_npr = Column(Float, nullable=False)
    description = Column(Text, nullable=False)
    evidence_photo_url = Column(String(500), nullable=True)

    status = Column(String(50), default="SUBMITTED") # SUBMITTED, SURVEYING, APPROVED, REJECTED, SETTLED
    approved_payout_npr = Column(Float, default=0.0)
    admin_notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    processed_at = Column(DateTime, nullable=True)

    policy = relationship("StockInsurancePolicy", foreign_keys=[policy_id])
    client = relationship("User", foreign_keys=[client_id])
    warehouse = relationship("Warehouse", foreign_keys=[warehouse_id])


class SecurityPatrolLog(Base):
    """
    Facility security shift patrol & seal integrity log submitted by Security Agency / Guard.
    """
    __tablename__ = "security_patrol_logs"

    id = Column(Integer, primary_key=True, index=True)
    agency_id = Column(Integer, ForeignKey("security_agencies.id"), nullable=False)
    guard_id = Column(Integer, ForeignKey("guard_personnel.id"), nullable=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False)
    shift_type = Column(String(50), default="NIGHT")
    perimeter_status = Column(String(80), default="ALL_CLEAR") # ALL_CLEAR, SEAL_INTACT, SUSPICIOUS_ACTIVITY, HAZARD_DETECTED
    notes = Column(Text, nullable=False)
    photo_url = Column(String(500), nullable=True)
    logged_at = Column(DateTime, default=datetime.utcnow)

    agency = relationship("SecurityAgency", foreign_keys=[agency_id])
    guard = relationship("GuardPersonnel", foreign_keys=[guard_id])
    warehouse = relationship("Warehouse", foreign_keys=[warehouse_id])


# ---------------------------------------------------------------------------
# Module 10: Client Portal Workflows (Gate Pass Stock Locks, Notifications, Scheduled Requests, Feature Requests)
# ---------------------------------------------------------------------------
class GatePassStockLink(Base):
    """
    Links a GatePass (inward/outward, including multi-vehicle passes) to specific StockItem batches.
    Enforces:
    - One active lock per StockItem while a gate pass is PENDING/IN_PROGRESS
    - Unlock on REJECTED / CANCELLED / EXPIRED
    - Completed gate-pass entries stay locked read-only
    """
    __tablename__ = "gate_pass_stock_links"

    id = Column(Integer, primary_key=True, index=True)
    gate_pass_id = Column(Integer, ForeignKey("gate_passes.id"), nullable=False, index=True)
    stock_item_id = Column(Integer, ForeignKey("stock_items.id"), nullable=False, index=True)
    direction = Column(String(20), default="INWARD") # INWARD or OUTWARD
    linked_quantity = Column(Integer, default=0)
    actual_verified_quantity = Column(Integer, nullable=True)
    lock_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    gate_pass = relationship("GatePass", back_populates="stock_links")
    stock_item = relationship("StockItem")


class ClientNotification(Base):
    """
    Client-facing operational & SLA notification stream surfaced in header bell & notifications view.
    """
    __tablename__ = "client_notifications"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    event_type = Column(String(60), nullable=False) # REQUEST_APPROVED, REQUEST_REJECTED, CONTRACT_READY, LEASE_ACTIVATED, SLA_EXPIRING, SLA_EXPIRED, FEATURE_UPDATE, GATE_PASS_UPDATE
    title = Column(String(255), nullable=False)
    message = Column(Text, nullable=False)
    related_type = Column(String(60), nullable=True) # BOOKING, SCHEDULE_REQUEST, FEATURE_REQUEST, GATE_PASS, INSURANCE
    related_id = Column(Integer, nullable=True)
    is_read = Column(Boolean, default=False)
    read_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User")


class ScheduledSpaceRequest(Base):
    """
    Client submits custom space requirements to Admin queue when scheduling a warehouse search/allocation.
    """
    __tablename__ = "scheduled_space_requests"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    required_sqft = Column(Float, nullable=False)   # 0 when asked by pallet place or bay
    lease_unit = Column(String(10), default="AREA")
    unit_count = Column(Integer, nullable=True)
    location_preference = Column(String(255), nullable=False)
    duration_type = Column(String(20), default="MONTHLY") # DAILY, WEEKLY, MONTHLY
    duration_value = Column(Integer, default=3)
    preferred_start_date = Column(String(50), nullable=True)
    goods_type = Column(String(255), nullable=False)
    special_needs_json = Column(Text, nullable=True) # JSON list of selected facility chips
    notes = Column(Text, nullable=True)

    status = Column(String(40), default="PENDING_REVIEW") # PENDING_REVIEW, MATCHED, APPROVED, REJECTED
    matched_warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=True)
    admin_notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    processed_at = Column(DateTime, nullable=True)

    client = relationship("User")
    matched_warehouse = relationship("Warehouse")

    @property
    def space_text(self) -> str:
        from backend.services.space_types import space_text
        return space_text(self.lease_unit, self.unit_count, self.required_sqft)


class ClientFeatureRequest(Base):
    """
    Additional facility/feature requests submitted by a client for an assigned/active warehouse lease.
    Extra add-on charges are handled separately by Admin/Accounts.
    """
    __tablename__ = "client_feature_requests"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False)
    booking_id = Column(Integer, ForeignKey("warehouse_requests.id"), nullable=False)
    requested_features_json = Column(Text, nullable=False) # JSON list of selected feature tags
    notes = Column(Text, nullable=True)

    status = Column(String(40), default="PENDING_REVIEW") # PENDING_REVIEW, APPROVED, BILLED_SEPARATELY, REJECTED
    estimated_addon_charge_npr = Column(Float, default=0.0)
    admin_notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    processed_at = Column(DateTime, nullable=True)

    client = relationship("User")
    warehouse = relationship("Warehouse")
    booking = relationship("WarehouseRequest")


class AuthRateLimitEvent(Base):
    """
    Failed sign-in / OTP / PIN attempts and code-send requests, per client IP.
    Used by the brute-force guard in backend/services/rate_limit.py (shared across serverless instances).
    """
    __tablename__ = "auth_rate_limit_events"

    id = Column(Integer, primary_key=True, index=True)
    bucket = Column(String(30), nullable=False, index=True)  # LOGIN, CODE_CHECK, CODE_SEND
    client_ip = Column(String(64), nullable=False, index=True)
    path = Column(String(120), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class PaymentTransaction(Base):
    """
    Online payment attempt through a Nepal payment gateway (eSewa / Khalti / ConnectIPS).
    Created when the client starts checkout; marked COMPLETE only after server-side verification
    with the gateway. Gateways are optional: with no merchant keys configured, clients keep using
    the manual bank-transfer / payment-proof flow.
    """
    __tablename__ = "payment_transactions"

    id = Column(Integer, primary_key=True, index=True)
    gateway = Column(String(20), nullable=False, index=True)          # ESEWA, KHALTI, CONNECT_IPS
    purpose = Column(String(30), nullable=False, default="BOOKING_ADVANCE")
    booking_id = Column(Integer, ForeignKey("warehouse_requests.id"), nullable=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    amount_npr = Column(Float, nullable=False)
    transaction_uuid = Column(String(80), nullable=False, unique=True, index=True)  # our reference
    gateway_reference = Column(String(120), nullable=True)            # eSewa transaction_code / Khalti pidx
    status = Column(String(20), nullable=False, default="INITIATED")  # INITIATED, COMPLETE, FAILED, CANCELLED
    gateway_mode = Column(String(10), nullable=False, default="sandbox")  # sandbox | live
    reference_id = Column(Integer, nullable=True)  # lease_bills.id / stock_insurance_policies.id for those purposes
    raw_response = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    completed_at = Column(DateTime, nullable=True)


class EmailEventLog(Base):
    """
    One row per 'send once' email (rent reminders, lease-ending notices, known sign-in devices).
    The unique key stops the daily cron or concurrent requests from sending the same email twice.
    """
    __tablename__ = "email_event_log"

    id = Column(Integer, primary_key=True, index=True)
    event_key = Column(String(160), unique=True, index=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)



# ---------------------------------------------------------------------------
# Phase 2: Finance (monthly bills, ledger, payouts, refunds, commission payments)
# ---------------------------------------------------------------------------

class InvoiceSequence(Base):
    """Running invoice counter per series + Nepali fiscal year (no gaps, no reuse)."""
    __tablename__ = "invoice_sequences"

    id = Column(Integer, primary_key=True)
    series = Column(String(20), nullable=False)          # PRV (provisional) or INV (registered)
    fiscal_year = Column(String(10), nullable=False)     # e.g. 2083-84
    last_number = Column(Integer, nullable=False, default=0)
    __table_args__ = (UniqueConstraint("series", "fiscal_year", name="uq_invoice_series_fy"),)


class LeaseBill(Base):
    """Monthly rent bill for a MONTHLY lease (month 1 is paid in advance at booking)."""
    __tablename__ = "lease_bills"

    id = Column(Integer, primary_key=True, index=True)
    bill_number = Column(String(40), unique=True, index=True, nullable=False)
    booking_id = Column(Integer, ForeignKey("warehouse_requests.id"), nullable=False, index=True)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    cycle_no = Column(Integer, nullable=False)           # 1 = second month, 2 = third month ...
    period_start = Column(DateTime, nullable=False)
    period_end = Column(DateTime, nullable=False)
    due_date = Column(DateTime, nullable=False)
    amount_npr = Column(Float, nullable=False)           # VAT-inclusive
    status = Column(String(20), nullable=False, default="DUE")  # DUE, SUBMITTED, PAID, CANCELLED
    payment_method = Column(String(40), nullable=True)
    payment_reference = Column(String(120), nullable=True)
    submitted_at = Column(DateTime, nullable=True)
    paid_at = Column(DateTime, nullable=True)
    verified_by_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    __table_args__ = (UniqueConstraint("booking_id", "cycle_no", name="uq_lease_bill_cycle"),)

    booking = relationship("WarehouseRequest", foreign_keys=[booking_id])


class FinanceEntry(Base):
    """Money ledger: every confirmed receipt (IN) and every payment made (OUT)."""
    __tablename__ = "finance_ledger"

    id = Column(Integer, primary_key=True, index=True)
    direction = Column(String(3), nullable=False)        # IN / OUT
    category = Column(String(30), nullable=False, index=True)
    # IN: BOOKING_ADVANCE, LEASE_BILL, INSURANCE_PREMIUM, FLEET_COMMISSION, EQUIPMENT_COMMISSION, PARTNER_DEPOSIT
    # OUT: OWNER_PAYOUT, DEPOSIT_REFUND, BOOKING_REFUND, PARTNER_DEPOSIT_REFUND
    amount_npr = Column(Float, nullable=False)
    method = Column(String(40), nullable=True)
    reference = Column(String(120), nullable=True)
    party_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    booking_id = Column(Integer, ForeignKey("warehouse_requests.id"), nullable=True)
    related_type = Column(String(30), nullable=True)
    related_id = Column(Integer, nullable=True)
    invoice_number = Column(String(100), nullable=True)
    note = Column(String(255), nullable=True)
    recorded_by_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class OwnerPayout(Base):
    """90% owner share owed for each rent amount KTM-WDC has collected."""
    __tablename__ = "owner_payouts"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    booking_id = Column(Integer, ForeignKey("warehouse_requests.id"), nullable=False, index=True)
    lease_bill_id = Column(Integer, ForeignKey("lease_bills.id"), nullable=True)
    source_key = Column(String(60), unique=True, nullable=False)   # booking:<id>:advance / bill:<id>
    period_label = Column(String(80), nullable=True)
    gross_base_rent = Column(Float, nullable=False)                # VAT-exclusive rent collected
    platform_fee = Column(Float, nullable=False)                   # 10%
    amount_npr = Column(Float, nullable=False)                     # 90% to owner
    status = Column(String(20), nullable=False, default="DUE")     # DUE, PAID
    method = Column(String(40), nullable=True)
    reference = Column(String(120), nullable=True)
    paid_at = Column(DateTime, nullable=True)
    paid_by_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class PartnerPayout(Base):
    """
    Money KTM-WDC owes a fleet partner / machinery owner because the client prepaid the job to KTM-WDC.
    Becomes payable when the trip is DELIVERED / the rental is COMPLETED.
    """
    __tablename__ = "partner_payouts"

    id = Column(Integer, primary_key=True, index=True)
    partner_type = Column(String(20), nullable=False)               # FLEET, EQUIPMENT
    partner_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    related_id = Column(Integer, nullable=False, index=True)        # dispatch_orders.id / equipment_jobs.id
    source_key = Column(String(60), unique=True, nullable=False)    # freight:<id> / equipment:<id>
    gross_amount = Column(Float, nullable=False)                    # VAT-exclusive job value
    platform_fee = Column(Float, nullable=False)                    # KTM-WDC commission kept
    amount_npr = Column(Float, nullable=False)                      # paid to partner
    status = Column(String(20), nullable=False, default="DUE")      # DUE, PAID
    method = Column(String(40), nullable=True)
    reference = Column(String(120), nullable=True)
    paid_at = Column(DateTime, nullable=True)
    paid_by_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class Refund(Base):
    """Money KTM-WDC owes back: security deposit at lease end, or a paid booking that was rejected."""
    __tablename__ = "refunds"

    id = Column(Integer, primary_key=True, index=True)
    kind = Column(String(20), nullable=False)                      # DEPOSIT, BOOKING
    booking_id = Column(Integer, ForeignKey("warehouse_requests.id"), nullable=False, index=True)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    amount_due_npr = Column(Float, nullable=False)                 # before deductions
    deduction_npr = Column(Float, nullable=False, default=0.0)
    deduction_reason = Column(String(255), nullable=True)
    amount_paid_npr = Column(Float, nullable=True)
    status = Column(String(20), nullable=False, default="DUE")     # DUE, PAID
    method = Column(String(40), nullable=True)
    reference = Column(String(120), nullable=True)
    paid_at = Column(DateTime, nullable=True)
    paid_by_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class CommissionPayment(Base):
    """Fleet / equipment partner paying KTM-WDC its commission; admin verifies before it counts."""
    __tablename__ = "commission_payments"

    id = Column(Integer, primary_key=True, index=True)
    partner_type = Column(String(20), nullable=False)              # FLEET, EQUIPMENT
    partner_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    item_ids_json = Column(Text, nullable=False)                   # dispatch order / equipment job ids
    amount_npr = Column(Float, nullable=False)
    method = Column(String(40), nullable=True)
    reference = Column(String(120), nullable=False)
    status = Column(String(20), nullable=False, default="SUBMITTED")  # SUBMITTED, VERIFIED, REJECTED
    admin_note = Column(String(255), nullable=True)
    verified_at = Column(DateTime, nullable=True)
    verified_by_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class PartnerDepositEntry(Base):
    """Deposit a truck / machine owner pays in advance, and the commission cut from it (services/partner_deposit.py)."""
    __tablename__ = "partner_deposit_entries"

    id = Column(Integer, primary_key=True, index=True)
    partner_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    kind = Column(String(20), nullable=False)                      # TOPUP, COMMISSION, COMMISSION_BACK, REFUND
    amount_npr = Column(Float, nullable=False)                     # + into the deposit, - out of it
    status = Column(String(20), nullable=False, default="DONE")    # DONE; a TOPUP starts SUBMITTED, may be REJECTED
    source_key = Column(String(60), nullable=True, unique=True)    # e.g. FLEET:12, so a trip is charged once
    label = Column(String(60), nullable=True)                      # trip / job number shown to the partner
    method = Column(String(40), nullable=True)
    reference = Column(String(120), nullable=True)
    note = Column(String(255), nullable=True)
    verified_by_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    verified_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


# ---------------------------------------------------------------------------
# Warehouse in-charge tools (Ops app round 3)
# ---------------------------------------------------------------------------
class ArrivalDiscrepancy(Base):
    """Goods short, extra or damaged when a truck arrives; client is told before the goods are accepted."""
    __tablename__ = "arrival_discrepancies"

    id = Column(Integer, primary_key=True, index=True)
    gate_pass_id = Column(Integer, ForeignKey("gate_passes.id"), nullable=False, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, index=True)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    incharge_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    kind = Column(String(20), nullable=False)               # SHORT, EXCESS, DAMAGED, SHORT_AND_DAMAGED
    expected_qty = Column(Integer, default=0)
    received_qty = Column(Integer, default=0)
    damaged_qty = Column(Integer, default=0)
    notes = Column(Text, nullable=True)
    photos_json = Column(Text, nullable=True)
    status = Column(String(20), default="OPEN")              # OPEN, ACKNOWLEDGED
    client_note = Column(Text, nullable=True)
    acknowledged_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    gate_pass = relationship("GatePass")
    warehouse = relationship("Warehouse")


class WarehouseBay(Base):
    """A bay / rack the in-charge defines, with how many units it holds (for the bay map)."""
    __tablename__ = "warehouse_bays"
    __table_args__ = (UniqueConstraint("warehouse_id", "code", name="uq_warehouse_bay_code"),)

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, index=True)
    code = Column(String(60), nullable=False)
    label = Column(String(120), nullable=True)
    capacity_units = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class WarehouseZone(Base):
    """A part of a Racked Warehouse: racks (RACK) or an open floor area (FLOOR). See services/layout.py."""
    __tablename__ = "warehouse_zones"
    __table_args__ = (UniqueConstraint("warehouse_id", "code", name="uq_warehouse_zone_code"),)

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, index=True)
    code = Column(String(3), nullable=False)
    name = Column(String(80), nullable=True)
    kind = Column(String(10), nullable=False, default="RACK")
    is_private = Column(Boolean, nullable=False, default=False)   # a partner's zone that is not shared with KTM-WDC
    created_at = Column(DateTime, default=datetime.utcnow)


class WarehousePlace(Base):
    """One place for one pallet, e.g. A-03-12-2-1 (zone, aisle, bay, level, position) or F-07 (floor spot)."""
    __tablename__ = "warehouse_places"
    __table_args__ = (UniqueConstraint("warehouse_id", "code", name="uq_warehouse_place_code"),)

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, index=True)
    zone_id = Column(Integer, ForeignKey("warehouse_zones.id"), nullable=False, index=True)
    code = Column(String(30), nullable=False)
    bay_code = Column(String(20), nullable=False)
    aisle = Column(Integer, nullable=True)
    bay = Column(Integer, nullable=True)
    level = Column(Integer, nullable=False, default=1)
    position = Column(Integer, nullable=False, default=1)
    max_weight_kg = Column(Float, nullable=True)
    is_blocked = Column(Boolean, nullable=False, default=False)
    note = Column(String(200), nullable=True)
    booking_id = Column(Integer, nullable=True, index=True)   # the lease it was given to; counts only while that lease is alive
    created_at = Column(DateTime, default=datetime.utcnow)


class StockCountSession(Base):
    """One bay counted by scanning stickers: what was missing, extra or unknown."""
    __tablename__ = "stock_count_sessions"

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, index=True)
    incharge_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    bay = Column(String(100), nullable=False)
    expected_count = Column(Integer, default=0)
    found_count = Column(Integer, default=0)
    missing_json = Column(Text, nullable=True)
    extra_json = Column(Text, nullable=True)
    unknown_json = Column(Text, nullable=True)
    moves_applied = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class TemperatureLog(Base):
    __tablename__ = "temperature_logs"

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, index=True)
    incharge_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    temp_c = Column(Float, nullable=False)
    humidity_pct = Column(Float, nullable=True)
    out_of_range = Column(Boolean, default=False)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class WarehouseVisitor(Base):
    """People who come to the warehouse without goods (owner, surveyor, inspector...)."""
    __tablename__ = "warehouse_visitors"

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, index=True)
    incharge_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    name = Column(String(255), nullable=False)
    phone = Column(String(50), nullable=True)
    company = Column(String(255), nullable=True)
    purpose = Column(String(255), nullable=False)
    photo_url = Column(String(500), nullable=True)
    time_in = Column(DateTime, default=datetime.utcnow)
    time_out = Column(DateTime, nullable=True)


class DailyChecklist(Base):
    __tablename__ = "daily_checklists"

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, index=True)
    incharge_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    check_date = Column(String(10), nullable=False, index=True)   # YYYY-MM-DD (Nepal time)
    items_json = Column(Text, nullable=False)
    failed_count = Column(Integer, default=0)
    notes = Column(Text, nullable=True)
    photo_url = Column(String(500), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class InchargeShift(Base):
    """In-charge arrives / leaves: selfie + GPS so admin and the owner can see someone was on site."""
    __tablename__ = "incharge_shifts"

    id = Column(Integer, primary_key=True, index=True)
    incharge_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, index=True)
    check_in_at = Column(DateTime, default=datetime.utcnow)
    in_lat = Column(Float, nullable=True)
    in_lng = Column(Float, nullable=True)
    in_distance_m = Column(Float, nullable=True)
    in_selfie_url = Column(String(500), nullable=True)
    check_out_at = Column(DateTime, nullable=True)
    out_lat = Column(Float, nullable=True)
    out_lng = Column(Float, nullable=True)
    out_distance_m = Column(Float, nullable=True)
    out_selfie_url = Column(String(500), nullable=True)

    incharge = relationship("User", foreign_keys=[incharge_id])
    warehouse = relationship("Warehouse")


class ShiftHandover(Base):
    __tablename__ = "shift_handovers"

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, index=True)
    from_incharge_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    shift_id = Column(Integer, ForeignKey("incharge_shifts.id"), nullable=True)
    notes = Column(Text, nullable=False)
    open_items = Column(Text, nullable=True)
    read_by_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    read_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    from_incharge = relationship("User", foreign_keys=[from_incharge_id])
    read_by = relationship("User", foreign_keys=[read_by_id])


class RepairRequest(Base):
    """In-charge asks the owner to fix something; tracked until the in-charge confirms it is fixed."""
    __tablename__ = "repair_requests"

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, index=True)
    raised_by_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    title = Column(String(255), nullable=False)
    details = Column(Text, nullable=True)
    photo_url = Column(String(500), nullable=True)
    urgency = Column(String(20), default="NORMAL")       # LOW, NORMAL, URGENT
    status = Column(String(20), default="OPEN")          # OPEN, ACKNOWLEDGED, IN_PROGRESS, FIXED, CLOSED
    owner_note = Column(Text, nullable=True)
    fixed_photo_url = Column(String(500), nullable=True)
    fixed_at = Column(DateTime, nullable=True)
    closed_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_at = Column(DateTime, default=datetime.utcnow)

    warehouse = relationship("Warehouse")
    raised_by = relationship("User", foreign_keys=[raised_by_id])


class InchargeOfflineAction(Base):
    """Gate actions done without internet and sent later; the ref makes re-sending safe."""
    __tablename__ = "incharge_offline_actions"

    id = Column(Integer, primary_key=True, index=True)
    incharge_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    client_ref = Column(String(80), unique=True, nullable=False, index=True)
    action = Column(String(40), nullable=False)
    done_at_phone = Column(String(40), nullable=True)
    result_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class InboundAssistRequest(Base):
    """Client asks the warehouse in-charge to arrange an inbound (gate pass) for them, with documents.
    The in-charge accepts it, fills in the truck/driver when known, and issues the INWARD gate pass."""
    __tablename__ = "inbound_assist_requests"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, index=True)
    booking_id = Column(Integer, ForeignKey("warehouse_requests.id"), nullable=True)
    goods_description = Column(Text, nullable=False)
    quantity = Column(Integer, default=1)
    unit_type = Column(String(20), default="CARTOON")
    declared_value_npr = Column(Float, nullable=True)
    expected_date = Column(String(20), nullable=True)          # YYYY-MM-DD the goods should arrive
    supplier_name = Column(String(255), nullable=True)
    supplier_phone = Column(String(50), nullable=True)
    supplier_address = Column(String(500), nullable=True)
    vehicle_plate = Column(String(50), nullable=True)         # if the client already knows the truck
    driver_name = Column(String(255), nullable=True)
    driver_phone = Column(String(50), nullable=True)
    documents_json = Column(Text, nullable=True)              # [{"name":..., "url":...}] invoice, challan, packing list
    notes = Column(Text, nullable=True)
    status = Column(String(20), default="REQUESTED")          # REQUESTED, ACCEPTED, PASS_ISSUED, REJECTED, CANCELLED
    incharge_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    incharge_note = Column(Text, nullable=True)
    gate_pass_id = Column(Integer, ForeignKey("gate_passes.id"), nullable=True)
    stock_item_ids_json = Column(Text, nullable=True)          # stock entries made by "Send goods in"; linked when the pass is issued
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)

    warehouse = relationship("Warehouse")
    client = relationship("User", foreign_keys=[client_id])


class PushToken(Base):
    """A phone that receives push notifications (Expo push token). It belongs to one person: a user account,
    a driver, a security guard or a machine operator."""
    __tablename__ = "push_tokens"

    id = Column(Integer, primary_key=True, index=True)
    token = Column(String(255), unique=True, nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    driver_id = Column(Integer, ForeignKey("drivers.id"), nullable=True, index=True)
    guard_id = Column(Integer, ForeignKey("guard_personnel.id"), nullable=True, index=True)
    operator_id = Column(Integer, ForeignKey("equipment_operators.id"), nullable=True, index=True)
    app = Column(String(20), nullable=True)          # client / ops
    platform = Column(String(20), nullable=True)     # android / ios
    updated_at = Column(DateTime, default=datetime.utcnow)


class PushLog(Base):
    """What happened to each phone notification (kept 14 days). No links to people, so nothing here blocks a clean-up."""
    __tablename__ = "push_logs"

    id = Column(Integer, primary_key=True, index=True)
    push_token_id = Column(Integer, nullable=True)
    who = Column(String(40), nullable=True)          # "user 12", "guard 4"
    title = Column(String(120), nullable=True)
    channel = Column(String(20), nullable=True)
    ticket_id = Column(String(80), nullable=True, index=True)
    status = Column(String(12), nullable=False, default="SENT", index=True)   # SENT, DELIVERED (to Google), FAILED
    error = Column(String(300), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class GuardGateLog(Base):
    """What a security guard did at the gate in the Ops app (let in, let out, refused, sticker checked, SOS)."""
    __tablename__ = "guard_gate_logs"

    id = Column(Integer, primary_key=True, index=True)
    guard_id = Column(Integer, ForeignKey("guard_personnel.id"), nullable=False, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, index=True)
    action = Column(String(30), nullable=False)      # LET_IN, LET_OUT, REFUSED, STICKER_OK, STICKER_WRONG_SITE, NO_PASS, SOS
    gate_pass_id = Column(Integer, ForeignKey("gate_passes.id"), nullable=True)
    code = Column(String(255), nullable=True)
    vehicle_plate = Column(String(50), nullable=True)
    note = Column(String(500), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class HandlingRate(Base):
    """What a warehouse asks for unloading (in) and loading (out). Empty = free. Set by the owner."""
    __tablename__ = "handling_rates"

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, unique=True, index=True)
    in_box = Column(Float, nullable=True)
    in_pallet = Column(Float, nullable=True)
    in_container = Column(Float, nullable=True)
    out_box = Column(Float, nullable=True)
    out_pallet = Column(Float, nullable=True)
    out_container = Column(Float, nullable=True)
    updated_by_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow)


class HandlingCharge(Base):
    """Loading / unloading of one truck, paid at the warehouse before it leaves (services/handling.py)."""
    __tablename__ = "handling_charges"

    id = Column(Integer, primary_key=True, index=True)
    gate_pass_id = Column(Integer, ForeignKey("gate_passes.id"), nullable=False, unique=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, index=True)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    direction = Column(String(3), nullable=False)               # IN = unloading, OUT = loading
    lines_json = Column(Text, nullable=True)
    amount_npr = Column(Float, nullable=False)
    status = Column(String(12), nullable=False, default="DUE")  # DUE, PAID, CANCELLED, RETURN_DUE, RETURNED
    method = Column(String(12), nullable=True)                  # CASH, ESEWA, KHALTI, BANK
    reference = Column(String(120), nullable=True)
    collected_by_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    paid_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    gate_pass = relationship("GatePass")
    warehouse = relationship("Warehouse")
    client = relationship("User", foreign_keys=[client_id])
    collected_by = relationship("User", foreign_keys=[collected_by_id])


class FreightRateCard(Base):
    """An owner's own freight prices for one vehicle size (shared by their vehicles of that size),
    or for one vehicle (vehicle_id set = override). KTM-WDC sets no fares; it only watches them."""
    __tablename__ = "freight_rate_cards"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    vehicle_category = Column(String(40), nullable=False)
    vehicle_id = Column(Integer, ForeignKey("vehicles.id"), nullable=True)
    min_fare_npr = Column(Float, nullable=False)        # minimum fare, covers the first min_km
    min_km = Column(Float, default=5.0)
    per_km_npr = Column(Float, nullable=False)          # after the first min_km
    waiting_per_hour_npr = Column(Float, default=0.0)
    full_day_npr = Column(Float, nullable=True)         # optional full-day hire
    loading_help_npr = Column(Float, nullable=True)     # optional loading / unloading help
    night_extra_pct = Column(Float, nullable=True)      # optional night extra (%)
    locked_until = Column(DateTime, nullable=True)      # 24 h after a save (once the vehicle is approved)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)


class FreightRateChange(Base):
    """History of every rate card save (for the owner and the admin Rate watch)."""
    __tablename__ = "freight_rate_changes"

    id = Column(Integer, primary_key=True, index=True)
    card_id = Column(Integer, ForeignKey("freight_rate_cards.id"), nullable=False, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    vehicle_category = Column(String(40), nullable=False)
    vehicle_id = Column(Integer, nullable=True)
    old_json = Column(Text, nullable=True)
    new_json = Column(Text, nullable=False)
    changed_at = Column(DateTime, default=datetime.utcnow)




class StockProblem(Base):
    """"Report a problem" on stock: damaged, missing or extra goods. Stock changes only when admin approves."""
    __tablename__ = "stock_problems"

    id = Column(Integer, primary_key=True, index=True)
    stock_item_id = Column(Integer, ForeignKey("stock_items.id"), nullable=False, index=True)
    unit_id = Column(Integer, ForeignKey("inventory_units.id"), nullable=True)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, index=True)
    kind = Column(String(20), nullable=False)            # DAMAGED, MISSING, EXTRA
    quantity = Column(Integer, default=1)
    note = Column(Text, nullable=True)
    photo_url = Column(String(500), nullable=True)
    reported_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    reported_by_name = Column(String(255), nullable=True)
    reported_by_role = Column(String(40), nullable=True)
    status = Column(String(20), default="OPEN")          # OPEN, APPROVED, REJECTED
    decided_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    decision_note = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    decided_at = Column(DateTime, nullable=True)

    stock_item = relationship("StockItem")


class SavedWarehouse(Base):
    """A client's favourite warehouse. plan_json: what they had chosen when they put the booking off for later."""
    __tablename__ = "saved_warehouses"
    __table_args__ = (UniqueConstraint("client_id", "warehouse_id", name="uq_saved_warehouse"),)

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False)
    plan_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class StockDeletionLog(Base):
    """A client deleted a stock entry before any goods arrived. Kept so the history is never lost."""
    __tablename__ = "stock_deletion_logs"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False)
    sku_code = Column(String(100), nullable=False)
    item_name = Column(String(255), nullable=False)
    snapshot_json = Column(Text, nullable=True)
    deleted_at = Column(DateTime, default=datetime.utcnow)
