"""
Kathmandu Warehousing & Distribution Center (KTM-WDC)
ISO/IEC 18004 Cryptographic QR Code Generator for Inventory

Supports:
- Individual Cartons / Boxes (BOX-KTM-...)
- Industrial Pallets (PLT-KTM-...)
- Sealed 20ft/40ft Shipping Containers (MSKU-...)
"""
import io
import base64
import hashlib
import random
from datetime import datetime
import qrcode
from typing import Dict, Any


def make_qr_data_uri(payload_text: str, box_size: int = 5) -> str:
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=box_size,
        border=2,
    )
    qr.add_data(payload_text)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0f172a", back_color="white")
    buffered = io.BytesIO()
    img.save(buffered, format="PNG")
    qr_base64 = base64.b64encode(buffered.getvalue()).decode("utf-8")
    return f"data:image/png;base64,{qr_base64}"


def build_stock_qr_hash(serial_number: str, client_id: int, unit_index: int = 1) -> str:
    seed = f"{serial_number}:{client_id}:{unit_index}:{datetime.utcnow().isoformat()}:{random.randint(10000, 99999)}"
    digest = hashlib.sha256(seed.encode()).hexdigest()[:16].upper()
    return f"ISO18004-{digest}"


def generate_unit_qr_code(
    unit_type: str,
    serial_number: str,
    sku_code: str,
    item_name: str,
    gross_weight_kg: float,
    bay_location: str
) -> Dict[str, Any]:
    qr_payload = (
        f"KWDC:{unit_type.upper()}|SN:{serial_number}|SKU:{sku_code}|"
        f"NAME:{item_name}|WT:{gross_weight_kg}KG|BAY:{bay_location}"
    )
    return {
        "unit_type": unit_type,
        "serial_number": serial_number,
        "sku_code": sku_code,
        "item_name": item_name,
        "gross_weight_kg": gross_weight_kg,
        "bay_location": bay_location,
        "qr_payload": qr_payload,
        "qr_data_uri": make_qr_data_uri(qr_payload, box_size=5),
    }


def generate_unit_sticker_data(
    unit_type: str,
    serial_number: str,
    qr_hash: str,
    sku_code: str,
    item_name: str,
    gross_weight_kg: float,
    bay_location: str,
    warehouse_title: str,
    client_name: str,
    unit_index: int = 1,
    unit_total: int = 1,
    is_master_batch: bool = False,
    scan_base_url: str = "",
) -> Dict[str, Any]:
    ut_upper = str(unit_type or "CARTOON").upper()
    label_badge = (
        f"MASTER BATCH ({unit_total} {ut_upper})"
        if is_master_batch
        else f"{ut_upper} {unit_index:02d} / {unit_total:02d}"
    )
    scan_url = f"{scan_base_url.rstrip('/')}/scan/stock/{qr_hash}" if scan_base_url else f"/scan/stock/{qr_hash}"
    compact_payload = (
        f"KWDC:{ut_upper}|HASH:{qr_hash}|UNIT:{unit_index}/{unit_total}|"
        f"SN:{serial_number}|SKU:{sku_code}|NAME:{item_name[:40]}|"
        f"WT:{gross_weight_kg}KG|WH:{warehouse_title[:35]}|LOC:{bay_location[:30]}|CLIENT:{client_name[:30]}"
    )
    # Encode scan URL when full origin URL is present so mobile cameras open live verification page;
    # include structured summary metadata alongside it in API response & printable label text.
    qr_target = scan_url if scan_base_url.startswith("http") else compact_payload
    return {
        "unit_type": ut_upper,
        "serial": serial_number,
        "qr_hash": qr_hash,
        "unit_index": unit_index,
        "unit_total": unit_total,
        "is_master_batch": is_master_batch,
        "label_badge": label_badge,
        "sku_code": sku_code,
        "item_name": item_name,
        "weight_kg": gross_weight_kg,
        "bay_location": bay_location,
        "warehouse_title": warehouse_title,
        "client_name": client_name,
        "scan_url": scan_url,
        "qr_payload": compact_payload,
        "qr_data_uri": make_qr_data_uri(qr_target, box_size=5),
    }
