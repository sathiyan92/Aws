"""
PhonePe Payment Gateway Service (PG v2 OAuth2 — UAT Sandbox & Production + Mock Fallback).
Completely isolated from RazorpayService so existing Razorpay & Static QR flows remain untouched.

Supports:
1. PhonePe PG v2 OAuth2 Token Generation (client_id + client_secret + client_version).
2. Payment / Dynamic QR Creation via /checkout/v2/pay.
3. Order Status Verification via /checkout/v2/order/{merchantOrderId}/status.
4. S2S Webhook / Callback handling (both v2 JSON events and v1 base64 payloads).
5. Automatic Order -> PAID transition & ESP32 dispense authorization.
"""
import base64
import hashlib
import json
import logging
import secrets
import time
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
PHONEPE_PROD_OAUTH = "https://api.phonepe.com/apis/identity-manager/v1/oauth/token"
PHONEPE_PROD_PAY_BASE = "https://api.phonepe.com/apis/pg"

_TOKEN_CACHE: Dict[str, Any] = {"access_token": None, "expires_at": 0}


def is_phonepe_prod() -> bool:
    return (settings.PHONEPE_ENV or "UAT").strip().upper() == "PROD"


def is_phonepe_configured() -> bool:
    cid = settings.PHONEPE_CLIENT_ID or settings.PHONEPE_MERCHANT_ID
    csec = settings.PHONEPE_CLIENT_SECRET or settings.PHONEPE_SALT_KEY
    return bool(cid and csec and not cid.startswith("placeholder"))


def get_phonepe_oauth_token() -> Optional[str]:
    """Fetch & cache PhonePe PG v2 O-Bearer access token."""
    now_ts = int(time.time())
    if _TOKEN_CACHE["access_token"] and _TOKEN_CACHE["expires_at"] > now_ts + 60:
        return _TOKEN_CACHE["access_token"]

    client_id = (settings.PHONEPE_CLIENT_ID or settings.PHONEPE_MERCHANT_ID or "").strip()
    client_secret = (settings.PHONEPE_CLIENT_SECRET or settings.PHONEPE_SALT_KEY or "").strip()
    if not client_id or not client_secret:
        return None

    url = PHONEPE_PROD_OAUTH if is_phonepe_prod() else f"{PHONEPE_UAT_BASE}/v1/oauth/token"
    try:
        resp = requests.post(
            url,
            data={
                "client_id": client_id,
                "client_version": (settings.PHONEPE_CLIENT_VERSION or "1").strip(),
                "client_secret": client_secret,
                "grant_type": "client_credentials",
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=12,
        )
        if resp.status_code == 200:
            data = resp.json()
            token = data.get("access_token")
            expires_at = int(data.get("expires_at") or (now_ts + 900))
            if token:
                _TOKEN_CACHE["access_token"] = token
                _TOKEN_CACHE["expires_at"] = expires_at
                return token
        logger.warning(f"[PhonePe OAuth] Status {resp.status_code}: {resp.text[:300]}")
    except requests.RequestException as exc:
        logger.warning(f"[PhonePe OAuth] Network error: {exc}")
    return None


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
            entity_type="ORDER",
            entity_id=order.id,
            new_state={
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
    Create a PhonePe PG v2 Checkout / QR Order for a vending machine.
    Returns redirectUrl / qrData as qr_payload and persists Order + Payment in DB.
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
    mode = "PHONEPE_TEST_MOCK"
    raw_resp: Dict[str, Any] = {}
    phonepe_order_id = None
    fallback_reason = None

    if is_phonepe_configured():
        token = get_phonepe_oauth_token()
        if not token:
            fallback_reason = "OAuth token request to PhonePe failed (check PHONEPE_CLIENT_ID / PHONEPE_CLIENT_SECRET in .env)"
        else:
            pay_base = PHONEPE_PROD_PAY_BASE if is_phonepe_prod() else PHONEPE_UAT_BASE
            url = f"{pay_base}/checkout/v2/pay"
            req_body = {
                "merchantOrderId": merchant_txn_id,
                "amount": amount_paise,
                "paymentFlow": {
                    "type": "PG_CHECKOUT",
                    "message": f"G-TECH Vending {device.device_id}",
                    "merchantUrls": {
                        "redirectUrl": "https://www.gtechinfo.in/portal/",
                    },
                    "paymentModeConfig": {
                        "enabledPaymentModes": [
                            {"type": "UPI_QR"},
                            {"type": "UPI_INTENT"},
                            {"type": "UPI_COLLECT"},
                        ]
                    },
                },
            }
            try:
                resp = requests.post(
                    url,
                    json=req_body,
                    headers={
                        "Authorization": f"O-Bearer {token}",
                        "Content-Type": "application/json",
                    },
                    timeout=12,
                )
                raw_resp = resp.json() if resp.content else {}
                if resp.status_code == 200 and raw_resp.get("redirectUrl"):
                    qr_payload_str = raw_resp["redirectUrl"]
                    phonepe_order_id = raw_resp.get("orderId")
                    mode = f"PHONEPE_{'PROD' if is_phonepe_prod() else 'UAT'}"
                else:
                    fallback_reason = f"PhonePe Pay API {resp.status_code}: {raw_resp}"
                    logger.warning(f"[PhonePe v2 Pay] Status {resp.status_code}: {raw_resp}")
                    if not settings.PHONEPE_TEST_MODE:
                        raise BadRequestException(raw_resp.get("message", "PhonePe order creation failed"))
            except requests.RequestException as exc:
                fallback_reason = f"PhonePe network error: {exc}"
                logger.warning(f"[PhonePe v2 Pay] Network error: {exc}")
                if not settings.PHONEPE_TEST_MODE:
                    raise BadRequestException(f"PhonePe API unreachable: {exc}")

    if not qr_payload_str:
        rupees = amount_paise / 100.0
        qr_payload_str = f"upi://pay?pa=phonepe.test@ybl&pn=GTECH%20Vending&am={rupees:.2f}&cu=INR&tr={merchant_txn_id}&tn={device.device_id}"
        mode = "PHONEPE_TEST_MOCK"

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
        gateway_transaction_id=phonepe_order_id,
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
        "fallback_reason": fallback_reason,
    }


def process_phonepe_webhook(
    db: Session,
    raw_body: bytes,
    x_verify: Optional[str],
    enforce_signature: bool = True,
) -> Dict[str, Any]:
    """
    Process PhonePe S2S callback (supports both PG v2 JSON events and v1 base64 payloads).
    """
    try:
        envelope = json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise BadRequestException("Invalid JSON in PhonePe webhook payload.")

    # Format A: PG v2 Webhook {"event": "pg.order.completed" | "checkout.order.completed", "payload": {...}}
    if "payload" in envelope and isinstance(envelope["payload"], dict):
        event_name = envelope.get("event", "PHONEPE_V2_EVENT")
        p = envelope["payload"]
        merchant_txn_id = p.get("merchantOrderId") or p.get("merchantTransactionId")
        state = (p.get("state") or "").upper()
        phonepe_txn_id = p.get("orderId") or p.get("transactionId")
        decoded_json = envelope
        is_success = state == "COMPLETED" or event_name in ("pg.order.completed", "checkout.order.completed")
    # Format B: PG v1 Base64 {"response": "<base64>"}
    elif "response" in envelope:
        b64_response = envelope.get("response", "")
        if enforce_signature and settings.PHONEPE_SALT_KEY:
            raw = f"{b64_response}{settings.PHONEPE_SALT_KEY}".encode("utf-8")
            expected_hash = hashlib.sha256(raw).hexdigest()
            received_hash = (x_verify or "").split("###")[0]
            if received_hash != expected_hash:
                raise BadRequestException("Invalid PhonePe X-VERIFY signature.")
        decoded_json = json.loads(base64.b64decode(b64_response).decode("utf-8"))
        event_name = decoded_json.get("code", "PHONEPE_V1_CALLBACK")
        data = decoded_json.get("data", {})
        merchant_txn_id = data.get("merchantTransactionId")
        phonepe_txn_id = data.get("transactionId")
        is_success = event_name == "PAYMENT_SUCCESS"
    else:
        raise BadRequestException("Unrecognized PhonePe webhook payload.")

    event_id = f"pp_{merchant_txn_id}_{event_name}"
    existing = db.query(WebhookEvent).filter(WebhookEvent.event_id == event_id).first()
    if existing:
        return {"status": "DUPLICATE_IGNORED", "event_id": event_id}

    wh = WebhookEvent(
        id=generate_uuid(),
        event_id=event_id,
        event_type=event_name,
        gateway="PHONEPE",
        status="RECEIVED",
        payload=decoded_json,
    )
    db.add(wh)

    order = db.query(Order).filter(Order.order_number == merchant_txn_id).first()
    if not order:
        wh.status = "FAILED"
        wh.error_message = f"Order not found for merchantOrderId={merchant_txn_id}"
        db.commit()
        return {"status": "ORDER_NOT_FOUND", "merchant_transaction_id": merchant_txn_id}

    if is_success:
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
    return {"status": "PAYMENT_NOT_SUCCESS", "event": event_name, "merchant_transaction_id": merchant_txn_id}


def check_phonepe_payment_status(db: Session, merchant_txn_id: str) -> Dict[str, Any]:
    """
    Poll PhonePe PG v2 Order Status API (/checkout/v2/order/{merchantOrderId}/status).
    If state == COMPLETED, transitions Order to PAID so ESP32 dispenses.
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
        token = get_phonepe_oauth_token()
        if token:
            pay_base = PHONEPE_PROD_PAY_BASE if is_phonepe_prod() else PHONEPE_UAT_BASE
            url = f"{pay_base}/checkout/v2/order/{merchant_txn_id}/status"
            try:
                resp = requests.get(
                    url,
                    headers={
                        "Authorization": f"O-Bearer {token}",
                        "Content-Type": "application/json",
                    },
                    timeout=10,
                )
                data = resp.json() if resp.content else {}
                state = (data.get("state") or "").upper()
                if state == "COMPLETED":
                    txn_id = data.get("orderId")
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
                    "status": state or order.order_status,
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


def complete_phonepe_test_order(db: Session, merchant_txn_id: str) -> Dict[str, Any]:
    """
    [UAT / Test Mode Only]
    Simulate a successful PhonePe payment callback when PHONEPE_TEST_MODE=True
    to verify end-to-end ESP32 dispense triggering without live bank rails.
    """
    if not settings.PHONEPE_TEST_MODE:
        raise BadRequestException("Test completion is disabled when PHONEPE_TEST_MODE is False.")

    order = db.query(Order).filter(Order.order_number == merchant_txn_id).first()
    if not order:
        raise NotFoundException("PhonePe Order", merchant_txn_id)

    sim_txn_id = f"PP_UAT_SIM_{secrets.token_hex(5).upper()}"
    _mark_phonepe_order_paid(
        db,
        order,
        order.payment,
        sim_txn_id,
        {"mode": "PHONEPE_UAT_SIMULATED", "state": "COMPLETED", "transactionId": sim_txn_id},
    )
    db.commit()
    return {
        "status": "PAID",
        "gateway": "PHONEPE",
        "mode": "PHONEPE_UAT_SIMULATED",
        "merchant_transaction_id": merchant_txn_id,
        "gateway_transaction_id": sim_txn_id,
        "dispense_queued": True,
    }
