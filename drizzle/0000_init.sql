CREATE TABLE "auctions" (
	"id" serial PRIMARY KEY NOT NULL,
	"booking_id" integer NOT NULL,
	"warehouse_id" integer NOT NULL,
	"client_id" integer NOT NULL,
	"overdue_amount_npr" double precision DEFAULT 0 NOT NULL,
	"reserve_price_npr" double precision DEFAULT 0 NOT NULL,
	"highest_bid_npr" double precision DEFAULT 0 NOT NULL,
	"winner_name" text,
	"status" text DEFAULT 'NOTICE_ISSUED' NOT NULL,
	"notes" text,
	"created_at" timestamp DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "bookings" (
	"id" serial PRIMARY KEY NOT NULL,
	"client_id" integer NOT NULL,
	"warehouse_id" integer NOT NULL,
	"requested_sqft" double precision NOT NULL,
	"allocated_billed_sqft" double precision NOT NULL,
	"monthly_base_rent" double precision NOT NULL,
	"kwdc_margin_amount" double precision DEFAULT 0 NOT NULL,
	"vat_13_percent" double precision NOT NULL,
	"total_monthly_bill" double precision NOT NULL,
	"status" text DEFAULT 'PENDING_REVIEW' NOT NULL,
	"booking_duration_type" text DEFAULT 'MONTHLY' NOT NULL,
	"duration_value" integer DEFAULT 3 NOT NULL,
	"duration_days" integer DEFAULT 90 NOT NULL,
	"client_intended_use" text DEFAULT 'Commercial Freight' NOT NULL,
	"security_deposit_npr" double precision DEFAULT 0 NOT NULL,
	"deposit_status" text DEFAULT 'NONE' NOT NULL,
	"vat_inclusive_rate" double precision DEFAULT 35 NOT NULL,
	"terms_accepted" boolean DEFAULT true NOT NULL,
	"sla_expires_at" text NOT NULL,
	"sla_status" text DEFAULT 'HOLD_ACTIVE' NOT NULL,
	"admin_confirmed" boolean DEFAULT false NOT NULL,
	"advance_payment_status" text DEFAULT 'PAYMENT_DUE' NOT NULL,
	"payment_reference" text,
	"lease_start_date" text,
	"lease_end_date" text,
	"is_gate_frozen" boolean DEFAULT false NOT NULL,
	"is_forfeited" boolean DEFAULT false NOT NULL,
	"last_reminder_stage" text,
	"last_reminder_at" timestamp,
	"created_at" timestamp DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "dispatch_counter_offers" (
	"id" serial PRIMARY KEY NOT NULL,
	"order_id" integer NOT NULL,
	"fleet_partner_id" integer NOT NULL,
	"driver_id" integer,
	"proposed_fare_npr" double precision NOT NULL,
	"notes" text,
	"status" text DEFAULT 'PENDING' NOT NULL,
	"created_at" timestamp DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "dispatch_orders" (
	"id" serial PRIMARY KEY NOT NULL,
	"client_id" integer NOT NULL,
	"fleet_partner_id" integer,
	"vehicle_id" integer,
	"driver_id" integer,
	"cargo_description" text NOT NULL,
	"required_vehicle_category" text DEFAULT 'MINI_TRUCK' NOT NULL,
	"pickup_address" text NOT NULL,
	"pickup_phone" text,
	"pickup_lat" double precision DEFAULT 27.7172 NOT NULL,
	"pickup_lng" double precision DEFAULT 85.324 NOT NULL,
	"destination_address" text NOT NULL,
	"consignee_name" text NOT NULL,
	"consignee_phone" text NOT NULL,
	"dest_lat" double precision DEFAULT 27.68 NOT NULL,
	"dest_lng" double precision DEFAULT 85.32 NOT NULL,
	"total_distance_km" double precision DEFAULT 8.5 NOT NULL,
	"cargo_weight_kg" double precision DEFAULT 1000 NOT NULL,
	"base_freight_tariff" double precision NOT NULL,
	"kwdc_margin_amount" double precision DEFAULT 0 NOT NULL,
	"vat_13_percent" double precision DEFAULT 0 NOT NULL,
	"total_fare_npr" double precision NOT NULL,
	"benchmark_fare_npr" double precision NOT NULL,
	"client_offered_fare_npr" double precision NOT NULL,
	"status" text DEFAULT 'REQUESTED' NOT NULL,
	"delivery_otp" text,
	"reassignment_reason" text,
	"pod_remarks" text,
	"pod_photo_url" text,
	"completed_at" timestamp,
	"live_lat" double precision,
	"live_lng" double precision,
	"commission_settled" boolean DEFAULT false NOT NULL,
	"created_at" timestamp DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "dispatch_route_stops" (
	"id" serial PRIMARY KEY NOT NULL,
	"order_id" integer NOT NULL,
	"stop_order" integer DEFAULT 1 NOT NULL,
	"stop_type" text DEFAULT 'PICKUP' NOT NULL,
	"address" text NOT NULL,
	"contact_name" text,
	"contact_phone" text,
	"status" text DEFAULT 'PENDING' NOT NULL,
	"completed_at" timestamp
);
--> statement-breakpoint
CREATE TABLE "drivers" (
	"id" serial PRIMARY KEY NOT NULL,
	"fleet_partner_id" integer NOT NULL,
	"assigned_vehicle_id" integer,
	"full_name" text NOT NULL,
	"phone_number" text NOT NULL,
	"license_number" text NOT NULL,
	"license_category" text NOT NULL,
	"license_categories" jsonb DEFAULT '[]'::jsonb NOT NULL,
	"id_document_type" text DEFAULT 'CITIZENSHIP' NOT NULL,
	"citizenship_no" text NOT NULL,
	"id_doc_front_url" text,
	"id_doc_back_url" text,
	"license_photo_front_url" text,
	"license_photo_back_url" text,
	"blood_group" text,
	"emergency_contact_name" text,
	"emergency_contact_phone" text,
	"has_clean_traffic_record" boolean DEFAULT true NOT NULL,
	"is_self_driver" boolean DEFAULT false NOT NULL,
	"login_pin" text DEFAULT '1234' NOT NULL,
	"pin_otp_code" text,
	"pin_otp_expires_at" double precision,
	"kyc_status" text DEFAULT 'VERIFIED' NOT NULL,
	"is_standby" boolean DEFAULT false NOT NULL,
	"is_active" boolean DEFAULT true NOT NULL
);
--> statement-breakpoint
CREATE TABLE "equipment_listings" (
	"id" serial PRIMARY KEY NOT NULL,
	"owner_id" integer NOT NULL,
	"equipment_type" text DEFAULT 'FORKLIFT' NOT NULL,
	"model_name" text NOT NULL,
	"capacity_ton" double precision DEFAULT 3 NOT NULL,
	"registration_no" text DEFAULT '' NOT NULL,
	"location_city" text DEFAULT 'Kathmandu' NOT NULL,
	"hourly_rate_npr" double precision DEFAULT 1500 NOT NULL,
	"daily_rate_npr" double precision DEFAULT 8500 NOT NULL,
	"monthly_rate_npr" double precision DEFAULT 165000 NOT NULL,
	"operator_included" boolean DEFAULT true NOT NULL,
	"photo_url" text,
	"is_approved" boolean DEFAULT false NOT NULL,
	"is_available" boolean DEFAULT true NOT NULL,
	"created_at" timestamp DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "equipment_operators" (
	"id" serial PRIMARY KEY NOT NULL,
	"owner_id" integer NOT NULL,
	"assigned_equipment_id" integer,
	"full_name" text NOT NULL,
	"phone_number" text NOT NULL,
	"certification_no" text DEFAULT 'HEAVY-OP-VERIFIED' NOT NULL,
	"login_pin" text DEFAULT '1234' NOT NULL,
	"pin_otp_code" text,
	"pin_otp_expires_at" double precision,
	"is_active" boolean DEFAULT true NOT NULL,
	"created_at" timestamp DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "equipment_rentals" (
	"id" serial PRIMARY KEY NOT NULL,
	"job_ref" text NOT NULL,
	"equipment_id" integer NOT NULL,
	"client_id" integer NOT NULL,
	"operator_id" integer,
	"site_address" text NOT NULL,
	"duration_type" text DEFAULT 'DAILY' NOT NULL,
	"duration_units" integer DEFAULT 1 NOT NULL,
	"base_cost_npr" double precision NOT NULL,
	"kwdc_margin_npr" double precision DEFAULT 0 NOT NULL,
	"total_cost_npr" double precision NOT NULL,
	"commission_settled" boolean DEFAULT false NOT NULL,
	"status" text DEFAULT 'CONFIRMED' NOT NULL,
	"created_at" timestamp DEFAULT now() NOT NULL,
	CONSTRAINT "equipment_rentals_job_ref_unique" UNIQUE("job_ref")
);
--> statement-breakpoint
CREATE TABLE "feature_requests" (
	"id" serial PRIMARY KEY NOT NULL,
	"client_id" integer NOT NULL,
	"warehouse_id" integer NOT NULL,
	"booking_id" integer,
	"requested_feature" text NOT NULL,
	"justification" text DEFAULT '' NOT NULL,
	"status" text DEFAULT 'PENDING' NOT NULL,
	"admin_notes" text,
	"created_at" timestamp DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "gate_passes" (
	"id" serial PRIMARY KEY NOT NULL,
	"pass_token" text NOT NULL,
	"client_id" integer NOT NULL,
	"warehouse_id" integer NOT NULL,
	"booking_id" integer,
	"stock_item_id" integer,
	"pass_type" text DEFAULT 'INWARD' NOT NULL,
	"quantity" integer DEFAULT 1 NOT NULL,
	"vehicle_plate" text DEFAULT '' NOT NULL,
	"driver_name" text DEFAULT '' NOT NULL,
	"driver_phone" text DEFAULT '' NOT NULL,
	"scheduled_time" text,
	"status" text DEFAULT 'PENDING' NOT NULL,
	"incharge_notes" text,
	"processed_by_id" integer,
	"processed_at" timestamp,
	"created_at" timestamp DEFAULT now() NOT NULL,
	CONSTRAINT "gate_passes_pass_token_unique" UNIQUE("pass_token")
);
--> statement-breakpoint
CREATE TABLE "incharge_logs" (
	"id" serial PRIMARY KEY NOT NULL,
	"incharge_id" integer NOT NULL,
	"warehouse_id" integer NOT NULL,
	"log_type" text DEFAULT 'DAILY_INSPECTION' NOT NULL,
	"severity" text DEFAULT 'NORMAL' NOT NULL,
	"notes" text NOT NULL,
	"temperature_c" double precision,
	"humidity_percent" double precision,
	"photo_urls" jsonb DEFAULT '[]'::jsonb NOT NULL,
	"admin_feedback" text,
	"feedback_by_id" integer,
	"feedback_at" timestamp,
	"created_at" timestamp DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "incident_reports" (
	"id" serial PRIMARY KEY NOT NULL,
	"reporter_id" integer NOT NULL,
	"warehouse_id" integer NOT NULL,
	"incident_type" text DEFAULT 'SAFETY_HAZARD' NOT NULL,
	"severity" text DEFAULT 'MEDIUM' NOT NULL,
	"title" text NOT NULL,
	"description" text NOT NULL,
	"photo_urls" jsonb DEFAULT '[]'::jsonb NOT NULL,
	"status" text DEFAULT 'OPEN' NOT NULL,
	"resolution_notes" text,
	"created_at" timestamp DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "insurance_claims" (
	"id" serial PRIMARY KEY NOT NULL,
	"claim_number" text NOT NULL,
	"policy_id" integer NOT NULL,
	"client_id" integer NOT NULL,
	"warehouse_id" integer NOT NULL,
	"incident_type" text DEFAULT 'OTHER' NOT NULL,
	"incident_date" text NOT NULL,
	"claim_amount_npr" double precision NOT NULL,
	"approved_payout_npr" double precision DEFAULT 0 NOT NULL,
	"description" text NOT NULL,
	"status" text DEFAULT 'SUBMITTED' NOT NULL,
	"admin_notes" text,
	"created_at" timestamp DEFAULT now() NOT NULL,
	CONSTRAINT "insurance_claims_claim_number_unique" UNIQUE("claim_number")
);
--> statement-breakpoint
CREATE TABLE "insurance_policies" (
	"id" serial PRIMARY KEY NOT NULL,
	"policy_number" text NOT NULL,
	"client_id" integer NOT NULL,
	"warehouse_id" integer NOT NULL,
	"commodity_type" text NOT NULL,
	"declared_valuation_npr" double precision NOT NULL,
	"manifest_summary" text DEFAULT '' NOT NULL,
	"invoice_document_ref" text,
	"underwriter_name" text,
	"coverage_scope" text DEFAULT 'Fire, Flood, Earthquake, Burglary' NOT NULL,
	"premium_rate_percent" double precision DEFAULT 0.25 NOT NULL,
	"total_payable_npr" double precision DEFAULT 0 NOT NULL,
	"duration_months" integer DEFAULT 12 NOT NULL,
	"status" text DEFAULT 'UNDER_REVIEW' NOT NULL,
	"payment_status" text DEFAULT 'PENDING' NOT NULL,
	"payment_method" text,
	"payment_ref" text,
	"admin_notes" text,
	"created_at" timestamp DEFAULT now() NOT NULL,
	CONSTRAINT "insurance_policies_policy_number_unique" UNIQUE("policy_number")
);
--> statement-breakpoint
CREATE TABLE "inventory_units" (
	"id" serial PRIMARY KEY NOT NULL,
	"stock_item_id" integer NOT NULL,
	"unit_type" text DEFAULT 'CARTOON' NOT NULL,
	"serial_or_container_no" text NOT NULL,
	"qr_code_hash" text NOT NULL,
	"gross_weight_kg" double precision DEFAULT 25 NOT NULL,
	"status" text DEFAULT 'PENDING_DOCK_VERIFICATION' NOT NULL,
	"bay_rack_location" text DEFAULT 'Zone A / Bay-1' NOT NULL,
	CONSTRAINT "inventory_units_qr_code_hash_unique" UNIQUE("qr_code_hash")
);
--> statement-breakpoint
CREATE TABLE "notifications" (
	"id" serial PRIMARY KEY NOT NULL,
	"user_id" integer NOT NULL,
	"event_type" text NOT NULL,
	"title" text NOT NULL,
	"message" text NOT NULL,
	"related_type" text,
	"related_id" integer,
	"is_read" boolean DEFAULT false NOT NULL,
	"created_at" timestamp DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "owner_payouts" (
	"id" serial PRIMARY KEY NOT NULL,
	"booking_id" integer NOT NULL,
	"owner_id" integer NOT NULL,
	"warehouse_id" integer NOT NULL,
	"period_label" text DEFAULT 'Current Cycle' NOT NULL,
	"gross_rent_npr" double precision NOT NULL,
	"platform_fee_10_pct" double precision NOT NULL,
	"tds_10_pct" double precision NOT NULL,
	"net_deposit_npr" double precision NOT NULL,
	"tds_certificate_no" text,
	"payment_reference" text,
	"status" text DEFAULT 'READY_FOR_DISBURSEMENT' NOT NULL,
	"disbursed_at" timestamp,
	"created_at" timestamp DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "platform_configs" (
	"id" serial PRIMARY KEY NOT NULL,
	"platform_margin_percent" double precision DEFAULT 10 NOT NULL,
	"flag_drop_van_pickup" double precision DEFAULT 1200 NOT NULL,
	"flag_drop_mini_truck" double precision DEFAULT 1800 NOT NULL,
	"flag_drop_heavy_truck" double precision DEFAULT 3200 NOT NULL,
	"flag_drop_container_trailer" double precision DEFAULT 5000 NOT NULL,
	"rate_per_km_van_pickup" double precision DEFAULT 65 NOT NULL,
	"rate_per_km_mini_truck" double precision DEFAULT 85 NOT NULL,
	"rate_per_km_heavy_truck" double precision DEFAULT 125 NOT NULL,
	"rate_per_km_container_trailer" double precision DEFAULT 175 NOT NULL,
	"weight_rate_per_tonne" double precision DEFAULT 150 NOT NULL,
	"vat_rate_percent" double precision DEFAULT 13 NOT NULL,
	"fuel_multiplier" double precision DEFAULT 1 NOT NULL,
	"rate_guidance_json" jsonb
);
--> statement-breakpoint
CREATE TABLE "saved_addresses" (
	"id" serial PRIMARY KEY NOT NULL,
	"user_id" integer NOT NULL,
	"label" text DEFAULT 'Saved Location' NOT NULL,
	"address" text DEFAULT '' NOT NULL,
	"contact_name" text DEFAULT '' NOT NULL,
	"contact_phone" text DEFAULT '' NOT NULL,
	"lat" double precision DEFAULT 27.7172 NOT NULL,
	"lng" double precision DEFAULT 85.324 NOT NULL
);
--> statement-breakpoint
CREATE TABLE "schedule_requests" (
	"id" serial PRIMARY KEY NOT NULL,
	"client_id" integer NOT NULL,
	"preferred_area" text DEFAULT 'Kathmandu Valley' NOT NULL,
	"space_type" text DEFAULT 'COVERED_GODOWN' NOT NULL,
	"required_sqft" double precision DEFAULT 1000 NOT NULL,
	"expected_start_date" text DEFAULT '' NOT NULL,
	"duration_months" integer DEFAULT 3 NOT NULL,
	"max_budget_rate" double precision,
	"cargo_type" text DEFAULT 'General Commercial Cargo' NOT NULL,
	"notes" text,
	"status" text DEFAULT 'OPEN' NOT NULL,
	"matched_warehouse_id" integer,
	"admin_notes" text,
	"created_at" timestamp DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "security_agencies" (
	"id" serial PRIMARY KEY NOT NULL,
	"owner_id" integer NOT NULL,
	"agency_name" text NOT NULL,
	"home_ministry_license_no" text NOT NULL,
	"emergency_contact_phone" text NOT NULL,
	"is_verified" boolean DEFAULT false NOT NULL,
	"created_at" timestamp DEFAULT now() NOT NULL,
	CONSTRAINT "security_agencies_owner_id_unique" UNIQUE("owner_id")
);
--> statement-breakpoint
CREATE TABLE "security_guards" (
	"id" serial PRIMARY KEY NOT NULL,
	"agency_id" integer NOT NULL,
	"guard_name" text NOT NULL,
	"phone_number" text NOT NULL,
	"assigned_warehouse_id" integer,
	"shift_type" text DEFAULT 'NIGHT_SHIFT' NOT NULL,
	"is_active" boolean DEFAULT true NOT NULL,
	"created_at" timestamp DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "security_patrol_logs" (
	"id" serial PRIMARY KEY NOT NULL,
	"agency_id" integer NOT NULL,
	"warehouse_id" integer NOT NULL,
	"guard_id" integer,
	"perimeter_status" text DEFAULT 'ALL_CLEAR_SEAL_INTACT' NOT NULL,
	"shift_type" text DEFAULT 'NIGHT_SHIFT' NOT NULL,
	"notes" text DEFAULT '' NOT NULL,
	"logged_at" timestamp DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "sms_outbox" (
	"id" serial PRIMARY KEY NOT NULL,
	"recipient_phone" text NOT NULL,
	"recipient_role" text DEFAULT 'DRIVER' NOT NULL,
	"message" text NOT NULL,
	"purpose" text DEFAULT 'PIN_RESET_OTP' NOT NULL,
	"status" text DEFAULT 'LOGGED' NOT NULL,
	"created_at" timestamp DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "stock_items" (
	"id" serial PRIMARY KEY NOT NULL,
	"client_id" integer NOT NULL,
	"warehouse_id" integer NOT NULL,
	"booking_id" integer,
	"sku_code" text NOT NULL,
	"item_name" text NOT NULL,
	"category" text DEFAULT 'General Merchandise' NOT NULL,
	"unit_type" text DEFAULT 'CARTOON' NOT NULL,
	"total_quantity" integer DEFAULT 1 NOT NULL,
	"reserved_quantity" integer DEFAULT 0 NOT NULL,
	"dispatched_quantity" integer DEFAULT 0 NOT NULL,
	"verification_status" text DEFAULT 'PENDING_DOCK_VERIFICATION' NOT NULL,
	"allocation_scope" text DEFAULT 'BAY_RACK' NOT NULL,
	"bay_code" text,
	"rack_code" text,
	"bay_rack_location" text DEFAULT 'Zone A / Bay-1' NOT NULL,
	"packing_list_doc_url" text,
	"inward_date" timestamp DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "stock_movements" (
	"id" serial PRIMARY KEY NOT NULL,
	"stock_item_id" integer NOT NULL,
	"warehouse_id" integer NOT NULL,
	"client_id" integer NOT NULL,
	"movement_type" text DEFAULT 'INWARD' NOT NULL,
	"quantity" integer DEFAULT 0 NOT NULL,
	"reference_token" text,
	"remarks" text,
	"created_at" timestamp DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "tax_invoices" (
	"id" serial PRIMARY KEY NOT NULL,
	"invoice_number" text NOT NULL,
	"storage_booking_id" integer,
	"freight_order_id" integer,
	"buyer_name" text NOT NULL,
	"buyer_pan_vat" text,
	"seller_name" text NOT NULL,
	"seller_pan_vat" text NOT NULL,
	"taxable_base_amount" double precision NOT NULL,
	"kwdc_admin_margin" double precision DEFAULT 0 NOT NULL,
	"vat_13_percent" double precision NOT NULL,
	"gross_total_npr" double precision NOT NULL,
	"qr_payload" text NOT NULL,
	"qr_data_uri" text DEFAULT '' NOT NULL,
	"payment_status" text DEFAULT 'UNPAID' NOT NULL,
	"issued_at" timestamp DEFAULT now() NOT NULL,
	CONSTRAINT "tax_invoices_invoice_number_unique" UNIQUE("invoice_number")
);
--> statement-breakpoint
CREATE TABLE "uploaded_media" (
	"id" serial PRIMARY KEY NOT NULL,
	"uploader_id" integer,
	"category" text DEFAULT 'general' NOT NULL,
	"original_filename" text NOT NULL,
	"mime_type" text NOT NULL,
	"size_bytes" integer NOT NULL,
	"data_base64" text NOT NULL,
	"created_at" timestamp DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "users" (
	"id" serial PRIMARY KEY NOT NULL,
	"uid" text NOT NULL,
	"email" text NOT NULL,
	"phone_number" text DEFAULT '' NOT NULL,
	"full_name" text DEFAULT '' NOT NULL,
	"company_name" text DEFAULT '' NOT NULL,
	"operating_location" text DEFAULT 'Kathmandu Valley' NOT NULL,
	"hashed_password" text DEFAULT '' NOT NULL,
	"role" text DEFAULT 'commercial_client' NOT NULL,
	"fleet_operator_type" text,
	"equipment_operator_type" text,
	"is_active" boolean DEFAULT true NOT NULL,
	"is_verified" boolean DEFAULT false NOT NULL,
	"otp_code" text,
	"otp_expires_at" double precision,
	"kyc_status" text DEFAULT 'PENDING_SUBMISSION' NOT NULL,
	"kyc_pan_vat" text,
	"kyc_profile" jsonb,
	"created_at" timestamp DEFAULT now() NOT NULL,
	CONSTRAINT "users_uid_unique" UNIQUE("uid"),
	CONSTRAINT "users_email_unique" UNIQUE("email")
);
--> statement-breakpoint
CREATE TABLE "vehicles" (
	"id" serial PRIMARY KEY NOT NULL,
	"fleet_partner_id" integer NOT NULL,
	"category" text NOT NULL,
	"model_name" text NOT NULL,
	"license_plate" text NOT NULL,
	"bluebook_number" text NOT NULL,
	"bluebook_photo_url" text,
	"payload_capacity_kg" double precision NOT NULL,
	"volume_capacity_cft" double precision NOT NULL,
	"is_verified" boolean DEFAULT true NOT NULL,
	"is_available" boolean DEFAULT true NOT NULL,
	"current_lat" double precision,
	"current_lng" double precision
);
--> statement-breakpoint
CREATE TABLE "warehouse_change_requests" (
	"id" serial PRIMARY KEY NOT NULL,
	"warehouse_id" integer NOT NULL,
	"owner_id" integer NOT NULL,
	"request_type" text DEFAULT 'UPDATE_SPECS' NOT NULL,
	"proposed_payload" jsonb DEFAULT '{}'::jsonb NOT NULL,
	"reason" text DEFAULT '' NOT NULL,
	"status" text DEFAULT 'PENDING' NOT NULL,
	"admin_notes" text,
	"created_at" timestamp DEFAULT now() NOT NULL
);
--> statement-breakpoint
CREATE TABLE "warehouse_photos" (
	"id" serial PRIMARY KEY NOT NULL,
	"warehouse_id" integer NOT NULL,
	"photo_url" text NOT NULL,
	"caption" text DEFAULT '' NOT NULL,
	"is_cover" boolean DEFAULT false NOT NULL,
	"sort_order" integer DEFAULT 0 NOT NULL
);
--> statement-breakpoint
CREATE TABLE "warehouses" (
	"id" serial PRIMARY KEY NOT NULL,
	"owner_id" integer NOT NULL,
	"title" text NOT NULL,
	"space_type" text DEFAULT 'COVERED_GODOWN' NOT NULL,
	"total_sqft" double precision NOT NULL,
	"available_sqft" double precision NOT NULL,
	"clear_ceiling_height_ft" double precision DEFAULT 12 NOT NULL,
	"original_input_unit" text DEFAULT 'SQFT' NOT NULL,
	"original_input_value" double precision NOT NULL,
	"monthly_rate_per_sqft" double precision NOT NULL,
	"client_rate_per_sqft" double precision,
	"min_lease_months" integer DEFAULT 1 NOT NULL,
	"province" text DEFAULT 'Bagmati' NOT NULL,
	"district" text DEFAULT 'Kathmandu' NOT NULL,
	"municipality" text DEFAULT 'Kathmandu' NOT NULL,
	"ward_no" integer DEFAULT 1 NOT NULL,
	"neighborhood_landmark" text DEFAULT '' NOT NULL,
	"latitude" double precision DEFAULT 27.7172 NOT NULL,
	"longitude" double precision DEFAULT 85.324 NOT NULL,
	"road_access_ft" double precision DEFAULT 20 NOT NULL,
	"has_three_phase_power" boolean DEFAULT false NOT NULL,
	"has_forklift_ramp" boolean DEFAULT false NOT NULL,
	"has_cctv" boolean DEFAULT false NOT NULL,
	"has_cold_storage" boolean DEFAULT false NOT NULL,
	"has_security_guard" boolean DEFAULT false NOT NULL,
	"has_raised_dock" boolean DEFAULT false NOT NULL,
	"has_fire_safety" boolean DEFAULT false NOT NULL,
	"temp_min_c" double precision,
	"temp_max_c" double precision,
	"amenities" jsonb DEFAULT '[]'::jsonb NOT NULL,
	"physical_audit_status" text DEFAULT 'PENDING_INSPECTION' NOT NULL,
	"physical_audit_notes" text,
	"assigned_incharge_id" integer,
	"is_approved" boolean DEFAULT false NOT NULL,
	"is_available" boolean DEFAULT false NOT NULL,
	"is_on_maintenance_hold" boolean DEFAULT false NOT NULL,
	"hold_reason_note" text,
	"lease_contract_url" text,
	"property_doc_url" text,
	"video_urls" jsonb DEFAULT '[]'::jsonb NOT NULL,
	"created_at" timestamp DEFAULT now() NOT NULL
);
--> statement-breakpoint
ALTER TABLE "auctions" ADD CONSTRAINT "auctions_booking_id_bookings_id_fk" FOREIGN KEY ("booking_id") REFERENCES "public"."bookings"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "auctions" ADD CONSTRAINT "auctions_warehouse_id_warehouses_id_fk" FOREIGN KEY ("warehouse_id") REFERENCES "public"."warehouses"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "auctions" ADD CONSTRAINT "auctions_client_id_users_id_fk" FOREIGN KEY ("client_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "bookings" ADD CONSTRAINT "bookings_client_id_users_id_fk" FOREIGN KEY ("client_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "bookings" ADD CONSTRAINT "bookings_warehouse_id_warehouses_id_fk" FOREIGN KEY ("warehouse_id") REFERENCES "public"."warehouses"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "dispatch_counter_offers" ADD CONSTRAINT "dispatch_counter_offers_order_id_dispatch_orders_id_fk" FOREIGN KEY ("order_id") REFERENCES "public"."dispatch_orders"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "dispatch_counter_offers" ADD CONSTRAINT "dispatch_counter_offers_fleet_partner_id_users_id_fk" FOREIGN KEY ("fleet_partner_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "dispatch_counter_offers" ADD CONSTRAINT "dispatch_counter_offers_driver_id_drivers_id_fk" FOREIGN KEY ("driver_id") REFERENCES "public"."drivers"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "dispatch_orders" ADD CONSTRAINT "dispatch_orders_client_id_users_id_fk" FOREIGN KEY ("client_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "dispatch_orders" ADD CONSTRAINT "dispatch_orders_fleet_partner_id_users_id_fk" FOREIGN KEY ("fleet_partner_id") REFERENCES "public"."users"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "dispatch_orders" ADD CONSTRAINT "dispatch_orders_vehicle_id_vehicles_id_fk" FOREIGN KEY ("vehicle_id") REFERENCES "public"."vehicles"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "dispatch_orders" ADD CONSTRAINT "dispatch_orders_driver_id_drivers_id_fk" FOREIGN KEY ("driver_id") REFERENCES "public"."drivers"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "dispatch_route_stops" ADD CONSTRAINT "dispatch_route_stops_order_id_dispatch_orders_id_fk" FOREIGN KEY ("order_id") REFERENCES "public"."dispatch_orders"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "drivers" ADD CONSTRAINT "drivers_fleet_partner_id_users_id_fk" FOREIGN KEY ("fleet_partner_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "drivers" ADD CONSTRAINT "drivers_assigned_vehicle_id_vehicles_id_fk" FOREIGN KEY ("assigned_vehicle_id") REFERENCES "public"."vehicles"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "equipment_listings" ADD CONSTRAINT "equipment_listings_owner_id_users_id_fk" FOREIGN KEY ("owner_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "equipment_operators" ADD CONSTRAINT "equipment_operators_owner_id_users_id_fk" FOREIGN KEY ("owner_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "equipment_operators" ADD CONSTRAINT "equipment_operators_assigned_equipment_id_equipment_listings_id_fk" FOREIGN KEY ("assigned_equipment_id") REFERENCES "public"."equipment_listings"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "equipment_rentals" ADD CONSTRAINT "equipment_rentals_equipment_id_equipment_listings_id_fk" FOREIGN KEY ("equipment_id") REFERENCES "public"."equipment_listings"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "equipment_rentals" ADD CONSTRAINT "equipment_rentals_client_id_users_id_fk" FOREIGN KEY ("client_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "equipment_rentals" ADD CONSTRAINT "equipment_rentals_operator_id_equipment_operators_id_fk" FOREIGN KEY ("operator_id") REFERENCES "public"."equipment_operators"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "feature_requests" ADD CONSTRAINT "feature_requests_client_id_users_id_fk" FOREIGN KEY ("client_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "feature_requests" ADD CONSTRAINT "feature_requests_warehouse_id_warehouses_id_fk" FOREIGN KEY ("warehouse_id") REFERENCES "public"."warehouses"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "feature_requests" ADD CONSTRAINT "feature_requests_booking_id_bookings_id_fk" FOREIGN KEY ("booking_id") REFERENCES "public"."bookings"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "gate_passes" ADD CONSTRAINT "gate_passes_client_id_users_id_fk" FOREIGN KEY ("client_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "gate_passes" ADD CONSTRAINT "gate_passes_warehouse_id_warehouses_id_fk" FOREIGN KEY ("warehouse_id") REFERENCES "public"."warehouses"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "gate_passes" ADD CONSTRAINT "gate_passes_booking_id_bookings_id_fk" FOREIGN KEY ("booking_id") REFERENCES "public"."bookings"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "gate_passes" ADD CONSTRAINT "gate_passes_stock_item_id_stock_items_id_fk" FOREIGN KEY ("stock_item_id") REFERENCES "public"."stock_items"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "gate_passes" ADD CONSTRAINT "gate_passes_processed_by_id_users_id_fk" FOREIGN KEY ("processed_by_id") REFERENCES "public"."users"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "incharge_logs" ADD CONSTRAINT "incharge_logs_incharge_id_users_id_fk" FOREIGN KEY ("incharge_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "incharge_logs" ADD CONSTRAINT "incharge_logs_warehouse_id_warehouses_id_fk" FOREIGN KEY ("warehouse_id") REFERENCES "public"."warehouses"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "incharge_logs" ADD CONSTRAINT "incharge_logs_feedback_by_id_users_id_fk" FOREIGN KEY ("feedback_by_id") REFERENCES "public"."users"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "incident_reports" ADD CONSTRAINT "incident_reports_reporter_id_users_id_fk" FOREIGN KEY ("reporter_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "incident_reports" ADD CONSTRAINT "incident_reports_warehouse_id_warehouses_id_fk" FOREIGN KEY ("warehouse_id") REFERENCES "public"."warehouses"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "insurance_claims" ADD CONSTRAINT "insurance_claims_policy_id_insurance_policies_id_fk" FOREIGN KEY ("policy_id") REFERENCES "public"."insurance_policies"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "insurance_claims" ADD CONSTRAINT "insurance_claims_client_id_users_id_fk" FOREIGN KEY ("client_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "insurance_claims" ADD CONSTRAINT "insurance_claims_warehouse_id_warehouses_id_fk" FOREIGN KEY ("warehouse_id") REFERENCES "public"."warehouses"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "insurance_policies" ADD CONSTRAINT "insurance_policies_client_id_users_id_fk" FOREIGN KEY ("client_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "insurance_policies" ADD CONSTRAINT "insurance_policies_warehouse_id_warehouses_id_fk" FOREIGN KEY ("warehouse_id") REFERENCES "public"."warehouses"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "inventory_units" ADD CONSTRAINT "inventory_units_stock_item_id_stock_items_id_fk" FOREIGN KEY ("stock_item_id") REFERENCES "public"."stock_items"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "notifications" ADD CONSTRAINT "notifications_user_id_users_id_fk" FOREIGN KEY ("user_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "owner_payouts" ADD CONSTRAINT "owner_payouts_booking_id_bookings_id_fk" FOREIGN KEY ("booking_id") REFERENCES "public"."bookings"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "owner_payouts" ADD CONSTRAINT "owner_payouts_owner_id_users_id_fk" FOREIGN KEY ("owner_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "owner_payouts" ADD CONSTRAINT "owner_payouts_warehouse_id_warehouses_id_fk" FOREIGN KEY ("warehouse_id") REFERENCES "public"."warehouses"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "saved_addresses" ADD CONSTRAINT "saved_addresses_user_id_users_id_fk" FOREIGN KEY ("user_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "schedule_requests" ADD CONSTRAINT "schedule_requests_client_id_users_id_fk" FOREIGN KEY ("client_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "schedule_requests" ADD CONSTRAINT "schedule_requests_matched_warehouse_id_warehouses_id_fk" FOREIGN KEY ("matched_warehouse_id") REFERENCES "public"."warehouses"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "security_agencies" ADD CONSTRAINT "security_agencies_owner_id_users_id_fk" FOREIGN KEY ("owner_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "security_guards" ADD CONSTRAINT "security_guards_agency_id_security_agencies_id_fk" FOREIGN KEY ("agency_id") REFERENCES "public"."security_agencies"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "security_guards" ADD CONSTRAINT "security_guards_assigned_warehouse_id_warehouses_id_fk" FOREIGN KEY ("assigned_warehouse_id") REFERENCES "public"."warehouses"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "security_patrol_logs" ADD CONSTRAINT "security_patrol_logs_agency_id_security_agencies_id_fk" FOREIGN KEY ("agency_id") REFERENCES "public"."security_agencies"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "security_patrol_logs" ADD CONSTRAINT "security_patrol_logs_warehouse_id_warehouses_id_fk" FOREIGN KEY ("warehouse_id") REFERENCES "public"."warehouses"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "security_patrol_logs" ADD CONSTRAINT "security_patrol_logs_guard_id_security_guards_id_fk" FOREIGN KEY ("guard_id") REFERENCES "public"."security_guards"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "stock_items" ADD CONSTRAINT "stock_items_client_id_users_id_fk" FOREIGN KEY ("client_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "stock_items" ADD CONSTRAINT "stock_items_warehouse_id_warehouses_id_fk" FOREIGN KEY ("warehouse_id") REFERENCES "public"."warehouses"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "stock_items" ADD CONSTRAINT "stock_items_booking_id_bookings_id_fk" FOREIGN KEY ("booking_id") REFERENCES "public"."bookings"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "stock_movements" ADD CONSTRAINT "stock_movements_stock_item_id_stock_items_id_fk" FOREIGN KEY ("stock_item_id") REFERENCES "public"."stock_items"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "stock_movements" ADD CONSTRAINT "stock_movements_warehouse_id_warehouses_id_fk" FOREIGN KEY ("warehouse_id") REFERENCES "public"."warehouses"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "stock_movements" ADD CONSTRAINT "stock_movements_client_id_users_id_fk" FOREIGN KEY ("client_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "tax_invoices" ADD CONSTRAINT "tax_invoices_storage_booking_id_bookings_id_fk" FOREIGN KEY ("storage_booking_id") REFERENCES "public"."bookings"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "uploaded_media" ADD CONSTRAINT "uploaded_media_uploader_id_users_id_fk" FOREIGN KEY ("uploader_id") REFERENCES "public"."users"("id") ON DELETE set null ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "vehicles" ADD CONSTRAINT "vehicles_fleet_partner_id_users_id_fk" FOREIGN KEY ("fleet_partner_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "warehouse_change_requests" ADD CONSTRAINT "warehouse_change_requests_warehouse_id_warehouses_id_fk" FOREIGN KEY ("warehouse_id") REFERENCES "public"."warehouses"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "warehouse_change_requests" ADD CONSTRAINT "warehouse_change_requests_owner_id_users_id_fk" FOREIGN KEY ("owner_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "warehouse_photos" ADD CONSTRAINT "warehouse_photos_warehouse_id_warehouses_id_fk" FOREIGN KEY ("warehouse_id") REFERENCES "public"."warehouses"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "warehouses" ADD CONSTRAINT "warehouses_owner_id_users_id_fk" FOREIGN KEY ("owner_id") REFERENCES "public"."users"("id") ON DELETE cascade ON UPDATE no action;--> statement-breakpoint
ALTER TABLE "warehouses" ADD CONSTRAINT "warehouses_assigned_incharge_id_users_id_fk" FOREIGN KEY ("assigned_incharge_id") REFERENCES "public"."users"("id") ON DELETE set null ON UPDATE no action;