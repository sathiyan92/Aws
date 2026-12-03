"""
PhonePe Payment Gateway Service (UAT Sandbox & Production + Mock Fallback).
Completely isolated from RazorpayService so existing Razorpay & Static QR flows remain untouched.

Handles:
1. X-VERIFY SHA-256 signature generation & S2S callback verification.
2. Dynamic UPI QR / Pay Page creation via PhonePe PG v1 (/pg/v1/pay).
3. Idempotent webhook/callback processing with WebhookEvent duplicate protection.
4. Order PAID transition & ESP32 dispense authorization.
5. Transaction status polling (/pg/v1/status/{merchantId}/{merchantTransactionId}).
"""
import base64
import hashlib
import json
import logging
import secrets
from datetime import timedelta
from typing import Any, Dict, Optional

import requests
from sqlalchemy.orm import Session

from src.core.config.settings import settings
from src.core.exceptions.errors import BadRequestException, NotFoundException
from src.db.base import generate_uuid, utc_now
from src.db.models.audit import AuditLog
from src.db.models.device import Device
from src.db.models.vending import MachineSlot, Order, Payment, WebhookEvent

logger = logging.getLogger(__name__)

PHONEPE_UAT_BASE = "https://api-preprod.phonepe.com/apis/pg-sandbox"
PHONEPE_PROD_BASE = "https://api.phonepe.com/apis/hermes"


def get_phonepe_base_url() -> str:
    env = (settings.PHONEPE_ENV or "UAT").strip().upper()
    return PHONEPE_PROD_BASE if env == "PROD" else PHONEPE_UAT_BASE


def is_phonepe_configured() -> bool:
    return bool(
        settings.PHONEPE_MERCHANT_ID
        and settings.PHONEPE_SALT_KEY
        and not settings.PHONEPE_MERCHANT_ID.startswith("placeholder")
    )


def compute_x_verify(payload_b64_or_path: str, endpoint_path: str, salt_key: str, salt_index: int) -> str:
    """
    PhonePe X-VERIFY format:
      SHA256(base64_payload + endpoint_path + salt_key) + "###" + salt_index
    For GET status calls, payload_b64_or_path is empty string "".
    """
    raw = f"{payload_b64_or_path}{endpoint_path}{salt_key}".encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    return f"{digest}###{salt_index}"


def verify_phonepe_callback_signature(
    base64_response: str,
    x_verify: Optional[str],
    salt_key: Optional[str] = None,
) -> bool:
    """
    Verify PhonePe S2S callback X-VERIFY header:
      SHA256(base64_response + salt_key) + "###" + salt_index
    """
    key = salt_key or settings.PHONEPE_SALT_KEY
    if not key or not x_verify or not base64_response:
        return False

    parts = x_verify.strip().split("###")
    received_hash = parts[0]
    received_index = parts[1] if len(parts) > 1 else str(settings.PHONEPE_SALT_INDEX)

    raw = f"{base64_response}{key}".encode("utf-8")
    expected_hash = hashlib.sha256(raw).hexdigest()
    return (
        hashlib.sha256(received_hash.encode()).hexdigest() == hashlib.sha256(expected_hash.encode()).hexdigest()
        and str(received_index) == str(settings.PHONEPE_SALT_INDEX)
    )


def _mark_phonepe_order_paid(
    db: Session,
    order: Order,
    payment: Optional[Payment],
    gateway_txn_id: Optional[str],
    raw_payload: Dict[str, Any],
) -> None:
    """Transition a PhonePe order to PAID and generate a one-time ESP32 dispense token."""
    now = utc_now()
    if order.order_status not in ("PAID", "DISPENSE_AUTHORIZED", "DISPENSED"):
        order.order_status = "PAID"
        order.paid_at = now
        order.dispense_token = secrets.token_hex(16)
        order.dispense_token_expires_at = now + timedelta(seconds=settings.ORDER_DISPENSE_TIMEOUT_SECONDS)

    if payment:
        payment.payment_status = "SUCCESS"
        payment.gateway_transaction_id = gateway_txn_id or payment.gateway_transaction_id
        payment.raw_gateway_response = raw_payload
        payment.paid_at = now

    db.add(
        AuditLog(
            client_id=order.client_id,
            action="PHONEPE_PAYMENT_CAPTURED",
            resource_type="order",
            resource_id=order.id,
            details={
                "order_number": order.order_number,
                "gateway": "PHONEPE",
                "gateway_transaction_id": gateway_txn_id,
                "amount_paise": order.total_amount,
            },
        )
    )


def create_phonepe_qr(
    db: Session,
    device_id: str,
    amount_rupees: Optional[float] = None,
    slot_number: int = 1,
) -> Dict[str, Any]:
    """
    Create a PhonePe Dynamic UPI QR / Pay Intent for a vending machine.
    If PhonePe credentials are not yet configured and PHONEPE_TEST_MODE=True,
    returns a deterministic test/mock UPI QR payload so the flow can be verified safely.
    """
    device = db.query(Device).filter(
        (Device.id == device_id) | (Device.device_id == device_id)
    ).first()
    if not device:
        raise NotFoundException("Device", device_id)

    slot = db.query(MachineSlot).filter_by(device_id=device.id, slot_number=slot_number).first()
    if not slot and device.slots:
        slot = sorted(device.slots, key=lambda s: s.slot_number)[0]
    if not slot:
        raise BadRequestException(f"No active slot found on machine {device.device_id}")

    if amount_rupees is not None and amount_rupees > 0:
        amount_paise = int(round(amount_rupees * 100))
    else:
        amount_paise = slot.override_price if slot.override_price is not None else (slot.product.price if slot.product else 1000)

    if amount_paise < 100:
        raise BadRequestException("Minimum PhonePe transaction amount is ₹1.00 (100 paise).")

    merchant_txn_id = f"PP{secrets.token_hex(8).upper()}"
    now = utc_now()
    expires_at = now + timedelta(minutes=5)

    qr_payload_str = ""
    mode = "MOCK_TEST"
    raw_resp: Dict[str, Any] = {}

    if is_phonepe_configured():
        endpoint_path = "/pg/v1/pay"
        url = f"{get_phonepe_base_url()}{endpoint_path}"
        req_payload = {
            "merchantId": settings.PHONEPE_MERCHANT_ID,
            "merchantTransactionId": merchant_txn_id,
            "merchantUserId": f"MUID_{device.device_id}",
            "amount": amount_paise,
            "callbackUrl": settings.PHONEPE_CALLBACK_URL,
            "paymentInstrument": {"type": "UPI_QR"},
        }
        b64_payload = base64.b64encode(json.dumps(req_payload).encode("utf-8")).decode("utf-8")
        x_verify = compute_x_verify(
            b64_payload,
            endpoint_path,
            settings.PHONEPE_SALT_KEY,
            settings.PHONEPE_SALT_INDEX,
        )
        try:
            resp = requests.post(
                url,
                json={"request": b64_payload},
                headers={
                    "Content-Type": "application/json",
                    "X-VERIFY": x_verify,
                    "accept": "application/json",
                },
                timeout=12,
            )
            raw_resp = resp.json() if resp.content else {}
            if resp.status_code == 200 and raw_resp.get("success"):
                inst_resp = raw_resp.get("data", {}).get("instrumentResponse", {})
                qr_payload_str = (
                    inst_resp.get("qrData")
                    or inst_resp.get("intentUrl")
                    or inst_resp.get("redirectInfo", {}).get("url")
                    or ""
                )
                mode = f"PHONEPE_{settings.PHONEPE_ENV.upper()}"
            else:
                logger.warning(f"[PhonePe] API returned {resp.status_code}: {raw_resp}")
                if not settings.PHONEPE_TEST_MODE:
                    raise BadRequestException(raw_resp.get("message", "PhonePe QR creation failed"))
        except requests.RequestException as exc:
            logger.warning(f"[PhonePe] Network error: {exc}")
            if not settings.PHONEPE_TEST_MODE:
                raise BadRequestException(f"PhonePe API unreachable: {exc}")

    if not qr_payload_str:
        # Safe UAT / Mock UPI QR payload fallback when credentials are not yet entered
        rupees = amount_paise / 100.0
        qr_payload_str = f"upi://pay?pa=phonepe.test@ybl&pn=GTECH%20Vending&am={rupees:.2f}&cu=INR&tr={merchant_txn_id}&tn={device.device_id}"
        mode = "PHONEPE_TEST_MOCK"

    # Persist Order & Payment so webhook or status poll triggers ESP32 dispense automatically
    order = Order(
        order_number=merchant_txn_id,
        client_id=device.client_id,
        device_id=device.id,
        slot_id=slot.id,
        product_id=slot.product_id,
        payment_method="QR_PAYMENT",
        unit_price=amount_paise,
        quantity=1,
        total_amount=amount_paise,
        order_status="PAYMENT_PENDING",
        expires_at=expires_at,
        qr_payload=qr_payload_str,
    )
    db.add(order)
    db.flush()

    payment = Payment(
        order_id=order.id,
        client_id=device.client_id,
        gateway_provider="PHONEPE",
        gateway_payment_intent_id=merchant_txn_id,
        amount=amount_paise,
        currency="INR",
        payment_status="INITIATED",
        raw_gateway_response=raw_resp or {"mode": mode},
    )
    db.add(payment)
    db.commit()

    return {
        "status": "CREATED",
        "gateway": "PHONEPE",
        "mode": mode,
        "device_id": device.device_id,
        "order_id": order.id,
        "merchant_transaction_id": merchant_txn_id,
        "amount_paise": amount_paise,
        "amount_rupees": round(amount_paise / 100.0, 2),
        "qr_payload": qr_payload_str,
        "expires_at": expires_at.isoformat(),
    }


def process_phonepe_webhook(
    db: Session,
    raw_body: bytes,
    x_verify: Optional[str],
    enforce_signature: bool = True,
) -> Dict[str, Any]:
    """
    Process PhonePe S2S callback POST payload: {"response": "<base64_json>"}.
    Verifies X-VERIFY, enforces WebhookEvent idempotency, and marks order PAID for ESP32 dispense.
    """
    try:
        envelope = json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise BadRequestException("Invalid JSON in PhonePe webhook payload.")

    b64_response = envelope.get("response", "")
    if not b64_response:
        raise BadRequestException("Missing 'response' field in PhonePe webhook.")

    if enforce_signature and is_phonepe_configured():
        if not verify_phonepe_callback_signature(b64_response, x_verify):
            raise BadRequestException("Invalid PhonePe X-VERIFY signature.")

    try:
        decoded_json = json.loads(base64.b64decode(b64_response).decode("utf-8"))
    except Exception:
        raise BadRequestException("Invalid base64 response in PhonePe webhook.")

    code = decoded_json.get("code", "")
    data = decoded_json.get("data", {})
    merchant_txn_id = data.get("merchantTransactionId")
    phonepe_txn_id = data.get("transactionId")
    event_id = f"pp_{merchant_txn_id}_{code}"

    existing = db.query(WebhookEvent).filter(WebhookEvent.event_id == event_id).first()
    if existing:
        return {"status": "DUPLICATE_IGNORED", "event_id": event_id}

    wh = WebhookEvent(
        id=generate_uuid(),
        event_id=event_id,
        event_type=code or "PHONEPE_CALLBACK",
        gateway="PHONEPE",
        status="RECEIVED",
        payload=decoded_json,
    )
    db.add(wh)

    order = db.query(Order).filter(Order.order_number == merchant_txn_id).first()
    if not order:
        wh.status = "FAILED"
        wh.error_message = f"Order not found for merchantTransactionId={merchant_txn_id}"
        db.commit()
        return {"status": "ORDER_NOT_FOUND", "merchant_transaction_id": merchant_txn_id}

    if code == "PAYMENT_SUCCESS":
        _mark_phonepe_order_paid(db, order, order.payment, phonepe_txn_id, decoded_json)
        wh.status = "PROCESSED"
        wh.processed_at = utc_now()
        db.commit()
        return {
            "status": "PROCESSED",
            "gateway": "PHONEPE",
            "order_id": order.id,
            "merchant_transaction_id": merchant_txn_id,
            "dispense_queued": True,
        }

    if order.payment:
        order.payment.payment_status = "FAILED"
        order.payment.raw_gateway_response = decoded_json
    order.order_status = "FAILED"
    wh.status = "PROCESSED"
    wh.processed_at = utc_now()
    db.commit()
    return {"status": "PAYMENT_NOT_SUCCESS", "code": code, "merchant_transaction_id": merchant_txn_id}


def check_phonepe_payment_status(db: Session, merchant_txn_id: str) -> Dict[str, Any]:
    """
    Poll PhonePe Transaction Status API (/pg/v1/status/{merchantId}/{merchantTransactionId}).
    If PAYMENT_SUCCESS is returned, transitions Order to PAID so ESP32 dispenses.
    """
    order = db.query(Order).filter(Order.order_number == merchant_txn_id).first()
    if not order:
        raise NotFoundException("PhonePe Order", merchant_txn_id)

    if order.order_status in ("PAID", "DISPENSE_AUTHORIZED", "DISPENSED"):
        return {
            "status": order.order_status,
            "gateway": "PHONEPE",
            "merchant_transaction_id": merchant_txn_id,
            "paid": True,
        }

    if is_phonepe_configured():
        endpoint_path = f"/pg/v1/status/{settings.PHONEPE_MERCHANT_ID}/{merchant_txn_id}"
        url = f"{get_phonepe_base_url()}{endpoint_path}"
        x_verify = compute_x_verify("", endpoint_path, settings.PHONEPE_SALT_KEY, settings.PHONEPE_SALT_INDEX)
        try:
            resp = requests.get(
                url,
                headers={
                    "Content-Type": "application/json",
                    "X-MERCHANT-ID": settings.PHONEPE_MERCHANT_ID,
                    "X-VERIFY": x_verify,
                    "accept": "application/json",
                },
                timeout=10,
            )
            data = resp.json() if resp.content else {}
            if data.get("code") == "PAYMENT_SUCCESS":
                txn_id = data.get("data", {}).get("transactionId")
                _mark_phonepe_order_paid(db, order, order.payment, txn_id, data)
                db.commit()
                return {
                    "status": "PAID",
                    "gateway": "PHONEPE",
                    "merchant_transaction_id": merchant_txn_id,
                    "gateway_transaction_id": txn_id,
                    "paid": True,
                }
            return {
                "status": data.get("code", order.order_status),
                "gateway": "PHONEPE",
                "merchant_transaction_id": merchant_txn_id,
                "paid": False,
            }
        except requests.RequestException as exc:
            raise BadRequestException(f"PhonePe status check failed: {exc}")

    return {
        "status": order.order_status,
        "gateway": "PHONEPE",
        "mode": "PHONEPE_TEST_MOCK",
        "merchant_transaction_id": merchant_txn_id,
        "paid": False,
    }
