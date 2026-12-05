"""
Optional Nepal payment gateways: eSewa ePay v2, Khalti ePayment v2 and ConnectIPS.

Every gateway is OFF by default. A gateway only appears to clients when its *_MODE env var is
"sandbox" or "live" and the keys it needs are present. With nothing configured, clients keep using
the manual bank-transfer / payment-proof flow that SuperAdmin verifies by hand.

Security rule: a payment is never trusted from the browser redirect alone. Each success callback
is confirmed server-to-server with the gateway (eSewa status API, Khalti lookup API, ConnectIPS
validatetxn API) and the confirmed amount must match the amount we asked for.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
from datetime import datetime
from typing import Any, Optional

import requests

from backend.config import settings

log = logging.getLogger("kwdc.payments")

HTTP_TIMEOUT = 20

# Public UAT merchant published by eSewa for testing (developer.esewa.com.np → Epay).
ESEWA_UAT_PRODUCT_CODE = "EPAYTEST"
ESEWA_UAT_SECRET = "8gBm/:&EnhH.1/q"

ESEWA_URLS = {
    "sandbox": {
        "form": "https://rc-epay.esewa.com.np/api/epay/main/v2/form",
        "status": "https://rc.esewa.com.np/api/epay/transaction/status/",
    },
    "live": {
        "form": "https://epay.esewa.com.np/api/epay/main/v2/form",
        "status": "https://esewa.com.np/api/epay/transaction/status/",
    },
}

KHALTI_URLS = {
    "sandbox": "https://dev.khalti.com/api/v2/",
    "live": "https://khalti.com/api/v2/",
}

# ConnectIPS (NCHL). Confirm these against the merchant kit NCHL sends at onboarding.
CONNECTIPS_URLS = {
    "sandbox": {
        "form": "https://uat.connectips.com/connectipswebgw/loginpage",
        "validate": "https://uat.connectips.com/connectipswebws/api/creditor/validatetxn",
    },
    "live": {
        "form": "https://login.connectips.com/connectipswebgw/loginpage",
        "validate": "https://login.connectips.com/connectipswebws/api/creditor/validatetxn",
    },
}

GATEWAY_LABELS = {
    "ESEWA": "eSewa",
    "KHALTI": "Khalti",
    "CONNECT_IPS": "ConnectIPS",
}


class GatewayError(Exception):
    """Raised when a gateway is not configured or the gateway rejects/does not confirm a payment."""


def _mode(value: str) -> str:
    value = (value or "off").strip().lower()
    return value if value in ("sandbox", "live") else "off"


# ---------------------------------------------------------------------------
# Configuration status
# ---------------------------------------------------------------------------

def esewa_config() -> dict[str, Any]:
    mode = _mode(settings.ESEWA_MODE)
    product_code = settings.ESEWA_PRODUCT_CODE
    secret = settings.ESEWA_SECRET_KEY
    if mode == "sandbox":
        product_code = product_code or ESEWA_UAT_PRODUCT_CODE
        secret = secret or ESEWA_UAT_SECRET
    missing = []
    if mode == "live":
        if not product_code:
            missing.append("ESEWA_PRODUCT_CODE")
        if not secret:
            missing.append("ESEWA_SECRET_KEY")
    return {
        "gateway": "ESEWA",
        "mode": mode,
        "enabled": mode != "off" and not missing,
        "missing": missing,
        "product_code": product_code,
        "secret": secret,
    }


def khalti_config() -> dict[str, Any]:
    mode = _mode(settings.KHALTI_MODE)
    missing = [] if settings.KHALTI_SECRET_KEY else ["KHALTI_SECRET_KEY"]
    return {
        "gateway": "KHALTI",
        "mode": mode,
        "enabled": mode != "off" and not missing,
        "missing": missing if mode != "off" else [],
        "secret": settings.KHALTI_SECRET_KEY,
    }


def connectips_config() -> dict[str, Any]:
    mode = _mode(settings.CONNECTIPS_MODE)
    needed = {
        "CONNECTIPS_MERCHANT_ID": settings.CONNECTIPS_MERCHANT_ID,
        "CONNECTIPS_APP_ID": settings.CONNECTIPS_APP_ID,
        "CONNECTIPS_APP_NAME": settings.CONNECTIPS_APP_NAME,
        "CONNECTIPS_PASSWORD": settings.CONNECTIPS_PASSWORD,
        "CONNECTIPS_CREDITOR_PFX_BASE64": settings.CONNECTIPS_CREDITOR_PFX_BASE64,
    }
    missing = [k for k, v in needed.items() if not v]
    return {
        "gateway": "CONNECT_IPS",
        "mode": mode,
        "enabled": mode != "off" and not missing,
        "missing": missing if mode != "off" else [],
    }


def gateway_status() -> list[dict[str, Any]]:
    """Safe-to-show status (no secrets) for every gateway."""
    out = []
    for cfg in (esewa_config(), khalti_config(), connectips_config()):
        out.append({
            "gateway": cfg["gateway"],
            "label": GATEWAY_LABELS[cfg["gateway"]],
            "mode": cfg["mode"],
            "enabled": cfg["enabled"],
            "missing": cfg["missing"],
        })
    return out


def get_enabled_config(gateway: str) -> dict[str, Any]:
    gateway = (gateway or "").strip().upper().replace("CONNECTIPS", "CONNECT_IPS")
    cfg = {"ESEWA": esewa_config, "KHALTI": khalti_config, "CONNECT_IPS": connectips_config}.get(gateway)
    if not cfg:
        raise GatewayError("Unknown payment method.")
    data = cfg()
    if not data["enabled"]:
        label = GATEWAY_LABELS.get(gateway, gateway)
        raise GatewayError(
            f"{label} online payment is not activated yet. Please pay by bank transfer and submit your payment reference."
        )
    return data


def amount_str(amount: float) -> str:
    """Stable amount text used in eSewa signatures (no thousands separators)."""
    text = f"{round(float(amount), 2):.2f}"
    return text[:-3] if text.endswith(".00") else text


def parse_amount(value: Any) -> float:
    try:
        return round(float(str(value).replace(",", "").strip()), 2)
    except (TypeError, ValueError):
        return -1.0


# ---------------------------------------------------------------------------
# eSewa ePay v2
# ---------------------------------------------------------------------------

def esewa_sign(message: str, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def esewa_build_form(cfg: dict, amount: float, transaction_uuid: str, success_url: str, failure_url: str) -> dict:
    total = amount_str(amount)
    signed_names = "total_amount,transaction_uuid,product_code"
    message = f"total_amount={total},transaction_uuid={transaction_uuid},product_code={cfg['product_code']}"
    fields = {
        "amount": total,
        "tax_amount": "0",
        "total_amount": total,
        "transaction_uuid": transaction_uuid,
        "product_code": cfg["product_code"],
        "product_service_charge": "0",
        "product_delivery_charge": "0",
        "success_url": success_url,
        "failure_url": failure_url,
        "signed_field_names": signed_names,
        "signature": esewa_sign(message, cfg["secret"]),
    }
    return {"type": "form", "method": "POST", "action": ESEWA_URLS[cfg["mode"]]["form"], "fields": fields}


def esewa_decode_and_verify(data_b64: str, cfg: dict) -> dict:
    """Decode eSewa's ?data= payload and check its HMAC signature."""
    try:
        padded = data_b64 + "=" * (-len(data_b64) % 4)
        payload = json.loads(base64.b64decode(padded).decode("utf-8"))
    except Exception as exc:
        raise GatewayError("eSewa response could not be read.") from exc
    names = [n.strip() for n in str(payload.get("signed_field_names", "")).split(",") if n.strip()]
    if not names:
        raise GatewayError("eSewa response is not signed.")
    message = ",".join(f"{n}={payload.get(n, '')}" for n in names)
    expected = esewa_sign(message, cfg["secret"])
    if not hmac.compare_digest(expected, str(payload.get("signature", ""))):
        raise GatewayError("eSewa response signature mismatch.")
    return payload


def esewa_status(cfg: dict, transaction_uuid: str, amount: float) -> dict:
    resp = requests.get(
        ESEWA_URLS[cfg["mode"]]["status"],
        params={
            "product_code": cfg["product_code"],
            "total_amount": amount_str(amount),
            "transaction_uuid": transaction_uuid,
        },
        timeout=HTTP_TIMEOUT,
    )
    try:
        return resp.json()
    except ValueError as exc:
        raise GatewayError("eSewa status service did not answer properly.") from exc


# ---------------------------------------------------------------------------
# Khalti ePayment v2
# ---------------------------------------------------------------------------

def _khalti_headers(cfg: dict) -> dict:
    return {"Authorization": f"Key {cfg['secret']}", "Content-Type": "application/json"}


def khalti_initiate(cfg: dict, amount: float, transaction_uuid: str, order_name: str,
                    return_url: str, website_url: str, customer: Optional[dict] = None) -> dict:
    paisa = int(round(float(amount) * 100))
    if paisa < 1000:
        raise GatewayError("Khalti needs a minimum payment of Rs. 10.")
    body = {
        "return_url": return_url,
        "website_url": website_url,
        "amount": paisa,
        "purchase_order_id": transaction_uuid,
        "purchase_order_name": order_name[:100],
    }
    if customer:
        body["customer_info"] = {k: v for k, v in customer.items() if v}
    resp = requests.post(KHALTI_URLS[cfg["mode"]] + "epayment/initiate/", json=body,
                         headers=_khalti_headers(cfg), timeout=HTTP_TIMEOUT)
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code != 200 or not data.get("payment_url"):
        log.warning("Khalti initiate failed (%s): %s", resp.status_code, data)
        raise GatewayError("Khalti could not start the payment. Please try again or use bank transfer.")
    return data


def khalti_lookup(cfg: dict, pidx: str) -> dict:
    resp = requests.post(KHALTI_URLS[cfg["mode"]] + "epayment/lookup/", json={"pidx": pidx},
                         headers=_khalti_headers(cfg), timeout=HTTP_TIMEOUT)
    try:
        return resp.json()
    except ValueError as exc:
        raise GatewayError("Khalti lookup service did not answer properly.") from exc


# ---------------------------------------------------------------------------
# ConnectIPS (NCHL) — RSA-SHA256 token signed with the creditor .pfx certificate
# ---------------------------------------------------------------------------

def _connectips_sign(message: str) -> str:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.serialization import pkcs12

    pfx = base64.b64decode(settings.CONNECTIPS_CREDITOR_PFX_BASE64)
    password = settings.CONNECTIPS_PASSWORD.encode("utf-8") if settings.CONNECTIPS_PASSWORD else None
    try:
        key, _cert, _extra = pkcs12.load_key_and_certificates(pfx, password)
    except Exception:
        # Some NCHL kits protect the .pfx with a different password than the API password.
        key, _cert, _extra = pkcs12.load_key_and_certificates(pfx, None)
    signature = key.sign(message.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
    return base64.b64encode(signature).decode("ascii")


def connectips_build_form(cfg: dict, amount: float, txn_id: str, remarks: str, particulars: str) -> dict:
    paisa = int(round(float(amount) * 100))
    txn_date = datetime.now().strftime("%d-%m-%Y")
    fields = {
        "MERCHANTID": settings.CONNECTIPS_MERCHANT_ID,
        "APPID": settings.CONNECTIPS_APP_ID,
        "APPNAME": settings.CONNECTIPS_APP_NAME,
        "TXNID": txn_id,
        "TXNDATE": txn_date,
        "TXNCRNCY": "NPR",
        "TXNAMT": str(paisa),
        "REFERENCEID": txn_id,
        "REMARKS": remarks[:50],
        "PARTICULARS": particulars[:100],
    }
    message = ",".join(f"{k}={v}" for k, v in fields.items()) + ",TOKEN=TOKEN"
    try:
        fields["TOKEN"] = _connectips_sign(message)
    except Exception as exc:
        log.error("ConnectIPS signing failed: %s", exc)
        raise GatewayError("ConnectIPS is not set up correctly yet. Please use bank transfer.") from exc
    return {"type": "form", "method": "POST", "action": CONNECTIPS_URLS[cfg["mode"]]["form"], "fields": fields}


def connectips_validate(cfg: dict, txn_id: str, amount: float) -> dict:
    paisa = int(round(float(amount) * 100))
    message = (
        f"MERCHANTID={settings.CONNECTIPS_MERCHANT_ID},APPID={settings.CONNECTIPS_APP_ID},"
        f"REFERENCEID={txn_id},TXNAMT={paisa}"
    )
    body = {
        "merchantId": settings.CONNECTIPS_MERCHANT_ID,
        "appId": settings.CONNECTIPS_APP_ID,
        "referenceId": txn_id,
        "txnAmt": str(paisa),
        "token": _connectips_sign(message),
    }
    resp = requests.post(
        CONNECTIPS_URLS[cfg["mode"]]["validate"],
        json=body,
        auth=(settings.CONNECTIPS_APP_ID, settings.CONNECTIPS_PASSWORD),
        timeout=HTTP_TIMEOUT,
    )
    try:
        return resp.json()
    except ValueError as exc:
        raise GatewayError("ConnectIPS validation service did not answer properly.") from exc
