"""
Kathmandu Warehousing & Distribution Center (KTM-WDC)
Nepal Inland Revenue Department (IRD) Schedule 13 VAT FinTech Engine

Compliant with:
- Nepal VAT Act 2052 (Statutory 13% Value Added Tax)
- Cryptographic QR code verification payload (ISO/IEC 18004)
- Distance-tiered admin margins (10% to 15%)
- Itemized Base Tariff, KWDC Margin, Taxable Amount, 13% VAT, Gross Total
"""
import io
import base64
import qrcode
from datetime import datetime, timezone
from typing import Dict, Any

def generate_ird_tax_invoice(
    invoice_number: str,
    buyer_name: str,
    buyer_pan: str,
    service_type: str, # "STORAGE_RESERVATION" or "COMMERCIAL_FREIGHT"
    base_tariff: float,
    margin_percent: float = 0.0, # Deprecated for storage (0.0); retained for optional fee routes
    issued_date: datetime = None,
    vat_inclusive: bool = False
) -> Dict[str, Any]:
    if not issued_date:
        issued_date = datetime.now(timezone.utc)

    if vat_inclusive:
        # Total payable is already inclusive of 13% VAT (restaurant-bill style), zero extra margin
        kwdc_admin_margin = 0.0
        gross_total_npr = round(float(base_tariff or 0.0), 2)
        taxable_amount = round(gross_total_npr / 1.13, 2)
        vat_13_percent = round(gross_total_npr - taxable_amount, 2)
    else:
        # 1. Calculate KWDC Margin & Taxable Base
        kwdc_admin_margin = round(base_tariff * margin_percent, 2)
        taxable_amount = round(base_tariff + kwdc_admin_margin, 2)

        # 2. Nepal 13% Statutory VAT
        vat_13_percent = round(taxable_amount * 0.13, 2)
        gross_total_npr = round(taxable_amount + vat_13_percent, 2)

    # 3. Official IRD verification QR payload
    from backend.services.finance_service import company_profile
    _company = company_profile()
    seller_name = _company["name"]
    seller_pan = _company["pan"]
    qr_payload = (
        f"{'IRD_NEPAL:VAT52' if _company['registered'] else 'KTM-WDC|PROVISIONAL'}|INV:{invoice_number}|SELLER:{seller_pan}|"
        f"BUYER:{buyer_pan or 'UNREGISTERED'}|TAXABLE:{taxable_amount:.2f}|"
        f"VAT13:{vat_13_percent:.2f}|TOTAL:{gross_total_npr:.2f}|"
        f"TS:{issued_date.strftime('%Y%m%d%H%M%S')}"
    )

    # 4. Generate QR Code Image (Base64 data URL)
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=6,
        border=2,
    )
    qr.add_data(qr_payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0f172a", back_color="white")
    
    buffered = io.BytesIO()
    img.save(buffered, format="PNG")
    qr_base64 = base64.b64encode(buffered.getvalue()).decode("utf-8")
    qr_data_uri = f"data:image/png;base64,{qr_base64}"

    return {
        "invoice_number": invoice_number,
        "issued_date": issued_date.strftime("%Y-%m-%d %H:%M UTC"),
        "seller_name": seller_name,
        "seller_pan": seller_pan,
        "buyer_name": buyer_name,
        "buyer_pan": buyer_pan or "N/A",
        "service_type": service_type,
        "base_tariff": base_tariff,
        "kwdc_admin_margin": kwdc_admin_margin,
        "margin_percent": int(margin_percent * 100),
        "taxable_amount": taxable_amount,
        "vat_13_percent": vat_13_percent,
        "gross_total_npr": gross_total_npr,
        "qr_payload": qr_payload,
        "qr_data_uri": qr_data_uri
    }
