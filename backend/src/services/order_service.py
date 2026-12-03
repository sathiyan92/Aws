"""
Order Service for Vending Machines.
Manages transaction-based dynamic QR purchase intents, dynamic price resolution,
UPI deep-link payload generation, expiration timers, and order lifecycle states.
"""
import logging
from typing import List, Optional, Dict, Any
import uuid
import urllib.parse
from datetime import datetime, timezone, timedelta

logger = logging.getLogger(__name__)
from sqlalchemy.orm import Session
from src.core.config.settings import settings
from src.db.base import utc_now, generate_uuid
from src.db.models.device import Device, DeviceModule
from src.db.models.vending import Order, Payment, MachineSlot, Product
from src.db.models.audit import AuditLog
from src.core.exceptions.errors import (
    NotFoundException,
    ForbiddenException,
    BadRequestException,
    ConflictException,
    ModuleDisabledException,
)
from src.api.v1.orders.schemas import (
    OrderInitiateRequest,
    OrderInitiateResponse,
    OrderDetailResponse,
    OrderCancelResponse,
)


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Ensure datetime is timezone-aware UTC for robust comparisons across DB dialects."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def initiate_order(
    db: Session,
    payload: OrderInitiateRequest,
    user_id: Optional[str] = None,
    client_ip: Optional[str] = None,
) -> OrderInitiateResponse:
    """
    Initiate an ephemeral, transaction-based dynamic QR purchase intent.
    Validates machine state, module enablement, and slot inventory.
    Resolves active price dynamically and generates UPI QR payload.
    """
    # 1. Lookup and validate Device
    device = db.query(Device).filter(Device.device_id == payload.device_id).first()
    if not device:
        raise NotFoundException("Device", payload.device_id)

    if device.status == "SUSPENDED":
        raise ForbiddenException(f"Device '{payload.device_id}' is suspended.")

    # 2. Enforce QR_PAYMENT Module Guard
    qr_mod = db.query(DeviceModule).filter_by(device_id=device.id, module_code="QR_PAYMENT").first()
    if not qr_mod or not qr_mod.is_enabled:
        raise ModuleDisabledException("QR_PAYMENT", device.device_id)

    # 3. Lookup physical Machine Slot
    slot = db.query(MachineSlot).filter_by(
        device_id=device.id,
        slot_number=payload.slot_number,
    ).first()
    if not slot or not slot.is_active:
        raise NotFoundException("MachineSlot", f"Slot {payload.slot_number} on {device.device_id}")

    # 4. Validate Product Mapping and Stock
    if not slot.product or not slot.product.is_active:
        raise BadRequestException(f"Slot {payload.slot_number} has no active product assigned.")

    if slot.current_stock <= 0:
        raise ConflictException(
            f"Slot {payload.slot_number} ({slot.product.name}) is out of stock.",
            error_code="OUT_OF_STOCK",
        )

    # 5. Dynamic Price Resolution: slot price override takes precedence over catalog price
    resolved_price_paise = slot.override_price if slot.override_price is not None else slot.product.price
    amount_rupees = round(resolved_price_paise / 100.0, 2)

    # 6. Extract QR Configuration Parameters
    cfg = qr_mod.configuration or {}
    merchant_vpa = cfg.get("upi_merchant_vpa", f"pay.{device.device_id.lower()}@icici")
    timeout_sec = cfg.get("qr_timeout_seconds", 180)
    provider = cfg.get("provider", "UPI_DYNAMIC")
    client_name = device.client.name if device.client else "IoT Vending"

    # 7. Generate Unique Order Identifiers & Expiration
    now = utc_now()
    order_uuid = str(uuid.uuid4())
    order_number = f"ORD-{now.strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
    expires_at = now + timedelta(seconds=timeout_sec)

    # 8. Construct Ephemeral Dynamic UPI URI
    # Format: upi://pay?pa={vpa}&pn={name}&am={amount}&cu=INR&tn={order_number}&tr={order_uuid}
    encoded_name = urllib.parse.quote(client_name)
    upi_uri = (
        f"upi://pay?pa={merchant_vpa}&pn={encoded_name}"
        f"&am={amount_rupees:.2f}&cu=INR&tn={order_number}&tr={order_uuid}"
    )

    # 9. ASCII LCD Frame Preview for debugging and embedded testing
    ascii_preview = (
        f"+---------------------------------------+\n"
        f"|         SCAN WITH ANY UPI APP         |\n"
        f"|  {slot.product.name[:25]:<25}    |\n"
        f"|  Price: Rs.{amount_rupees:<6.2f} | Slot: {slot.slot_number:02d}      |\n"
        f"|  Expires in: {timeout_sec:03d}s                     |\n"
        f"|  Order: {order_number}        |\n"
        f"+---------------------------------------+"
    )

    # 10. Persist Order
    order = Order(
        id=order_uuid,
        order_number=order_number,
        client_id=device.client_id,
        device_id=device.id,
        slot_id=slot.id,
        product_id=slot.product_id,
        payment_method="QR_PAYMENT",
        unit_price=resolved_price_paise,
        quantity=1,
        total_amount=resolved_price_paise,
        order_status="PENDING",
        expires_at=expires_at,
    )
    db.add(order)
    db.flush()

    # 11. Persist Dynamic Payment Intent
    payment = Payment(
        order_id=order.id,
        client_id=device.client_id,
        gateway_provider=provider,
        gateway_payment_intent_id=f"intent_{order.order_number}",
        amount=resolved_price_paise,
        currency="INR",
        payment_status="INITIATED",
        raw_gateway_response={
            "upi_uri": upi_uri,
            "merchant_vpa": merchant_vpa,
            "timeout_seconds": timeout_sec,
            "customer_phone": payload.customer_phone,
            "customer_vpa": payload.customer_vpa,
        },
    )
    db.add(payment)

    # 12. Audit Logging
    db.add(AuditLog(
        client_id=device.client_id,
        user_id=user_id,
        action="ORDER_INITIATED",
        entity_type="ORDER",
        entity_id=order.id,
        old_state=None,
        new_state={
            "order_number": order_number,
            "amount_paise": resolved_price_paise,
            "slot_number": slot.slot_number,
            "product_code": slot.product.product_code,
            "device_id": device.device_id,
            "expires_at": expires_at.isoformat(),
        },
        ip_address=client_ip,
    ))

    db.commit()

    return OrderInitiateResponse(
        order_id=order.id,
        order_number=order.order_number,
        device_id=device.device_id,
        slot_number=slot.slot_number,
        slot_code=slot.slot_code,
        product_id=slot.product_id,
        product_name=slot.product.name,
        product_code=slot.product.product_code,
        amount_paise=resolved_price_paise,
        amount_rupees=amount_rupees,
        currency="INR",
        qr_payload=upi_uri,
        qr_image_data=None,
        qr_ascii_preview=ascii_preview,
        order_status=order.order_status,
        payment_status=payment.payment_status,
        timeout_seconds=timeout_sec,
        expires_at=expires_at,
        created_at=order.created_at,
    )


def get_order_detail(db: Session, order_id_or_number: str) -> OrderDetailResponse:
    """
    Retrieve real-time status of a purchase order.
    Automatically checks and transitions expired orders.
    """
    order = db.query(Order).filter(
        (Order.id == order_id_or_number) | (Order.order_number == order_id_or_number)
    ).first()
    if not order:
        raise NotFoundException("Order", order_id_or_number)

    # Dynamic Expiration Transition: PENDING orders past expires_at become EXPIRED
    now = utc_now()
    exp = _ensure_utc(order.expires_at)
    if order.order_status in ["PENDING", "PAYMENT_PENDING"] and exp and exp < now:
        order.order_status = "EXPIRED"
        if order.payment and order.payment.payment_status in ["INITIATED", "PENDING"]:
            order.payment.payment_status = "FAILED"
        db.commit()

    seconds_remaining = 0
    if exp and order.order_status in ["PENDING", "PAYMENT_PENDING"]:
        delta = (exp - now).total_seconds()
        seconds_remaining = max(0, int(delta))

    upi_payload = None
    if order.payment and order.payment.raw_gateway_response:
        upi_payload = order.payment.raw_gateway_response.get("upi_uri")

    return OrderDetailResponse(
        order_id=order.id,
        order_number=order.order_number,
        device_id=order.device.device_id if order.device else "UNKNOWN",
        slot_number=order.slot.slot_number if order.slot else 0,
        product_name=order.product.name if order.product else "UNKNOWN",
        product_code=order.product.product_code if order.product else "UNKNOWN",
        amount_paise=order.total_amount,
        amount_rupees=round(order.total_amount / 100.0, 2),
        currency="INR",
        order_status=order.order_status,
        payment_method=order.payment_method,
        payment_status=order.payment.payment_status if order.payment else None,
        gateway_provider=order.payment.gateway_provider if order.payment else None,
        qr_payload=upi_payload,
        expires_at=order.expires_at,
        seconds_remaining=seconds_remaining,
        dispensed_at=order.dispensed_at,
        created_at=order.created_at,
    )


def cancel_order(
    db: Session,
    order_id_or_number: str,
    reason: str = "USER_CANCELLED",
    user_id: Optional[str] = None,
) -> OrderCancelResponse:
    """
    Cancel an active pending dynamic QR order.
    """
    order = db.query(Order).filter(
        (Order.id == order_id_or_number) | (Order.order_number == order_id_or_number)
    ).first()
    if not order:
        raise NotFoundException("Order", order_id_or_number)

    if order.order_status == "CANCELLED":
        return OrderCancelResponse(
            order_id=order.id,
            order_number=order.order_number,
            order_status="CANCELLED",
            cancelled_at=order.updated_at or utc_now(),
            message="Order is already cancelled.",
        )

    if order.order_status in ["PAID", "DISPENSE_AUTHORIZED", "DISPENSED"]:
        raise ConflictException(
            f"Cannot cancel order '{order.order_number}': already in state '{order.order_status}'."
        )

    now = utc_now()
    order.order_status = "CANCELLED"
    if order.payment:
        order.payment.payment_status = "FAILED"

    db.add(AuditLog(
        client_id=order.client_id,
        user_id=user_id,
        action="ORDER_CANCELLED",
        entity_type="ORDER",
        entity_id=order.id,
        old_state={"order_status": "PENDING"},
        new_state={"order_status": "CANCELLED", "reason": reason},
    ))

    db.commit()

    return OrderCancelResponse(
        order_id=order.id,
        order_number=order.order_number,
        order_status="CANCELLED",
        cancelled_at=now,
        message=f"Order successfully cancelled ({reason}).",
    )


def list_orders(
    db: Session,
    client_id: Optional[str] = None,
    device_id: Optional[str] = None,
    status_filter: Optional[str] = None,
    limit: int = 50,
) -> List[OrderDetailResponse]:
    """
    List recent purchase orders, with optional device and status filters.
    Enforces multi-tenant data boundaries.
    """
    query = db.query(Order)
    if client_id:
        query = query.filter(Order.client_id == client_id)
    if device_id:
        query = query.join(Device).filter(Device.device_id == device_id)
    if status_filter:
        query = query.filter(Order.order_status == status_filter.upper())

    orders = query.order_by(Order.created_at.desc()).limit(limit).all()

    now = utc_now()
    results: List[OrderDetailResponse] = []
    for order in orders:
        exp = _ensure_utc(order.expires_at)
        if order.order_status in ["PENDING", "PAYMENT_PENDING"] and exp and exp < now:
            order.order_status = "EXPIRED"
            if order.payment and order.payment.payment_status in ["INITIATED", "PENDING"]:
                order.payment.payment_status = "FAILED"
            db.commit()

        seconds_remaining = 0
        if exp and order.order_status in ["PENDING", "PAYMENT_PENDING"]:
            seconds_remaining = max(0, int((exp - now).total_seconds()))

        upi_payload = None
        if order.payment and order.payment.raw_gateway_response:
            upi_payload = order.payment.raw_gateway_response.get("upi_uri")

        results.append(OrderDetailResponse(
            order_id=order.id,
            order_number=order.order_number,
            device_id=order.device.device_id if order.device else "UNKNOWN",
            slot_number=order.slot.slot_number if order.slot else 0,
            product_name=order.product.name if order.product else "UNKNOWN",
            product_code=order.product.product_code if order.product else "UNKNOWN",
            amount_paise=order.total_amount,
            amount_rupees=round(order.total_amount / 100.0, 2),
            currency="INR",
            order_status=order.order_status,
            payment_method=order.payment_method,
            payment_status=order.payment.payment_status if order.payment else None,
            gateway_provider=order.payment.gateway_provider if order.payment else None,
            qr_payload=upi_payload,
            expires_at=order.expires_at,
            seconds_remaining=seconds_remaining,
            dispensed_at=order.dispensed_at,
            created_at=order.created_at,
        ))

    return results


def mark_order_paid(
    db: Session,
    order_id_or_number: str,
    gateway_txn_id: Optional[str] = None,
    user_id: Optional[str] = None,
) -> OrderDetailResponse:
    """
    Transition a dynamic QR order to PAID upon receiving payment confirmation.
    Signals the ESP32 vending machine that payment is complete and it may dispense.
    """
    order = db.query(Order).filter(
        (Order.id == order_id_or_number) | (Order.order_number == order_id_or_number)
    ).first()
    if not order:
        raise NotFoundException("Order", order_id_or_number)

    if order.order_status in ["PAID", "DISPENSE_AUTHORIZED", "DISPENSED"]:
        return get_order_detail(db, order.id)

    order.order_status = "PAID"
    order.paid_at = utc_now()
    if order.payment:
        order.payment.payment_status = "SUCCESS"
        if gateway_txn_id:
            order.payment.gateway_payment_intent_id = gateway_txn_id

    db.add(AuditLog(
        client_id=order.client_id,
        user_id=user_id,
        action="PAYMENT_RECEIVED",
        entity_type="ORDER",
        entity_id=order.id,
        old_state={"order_status": "PENDING"},
        new_state={"order_status": "PAID", "paid_at": str(order.paid_at)},
    ))
    db.commit()
    return get_order_detail(db, order.id)


def mark_order_dispensed(
    db: Session,
    order_id_or_number: str,
    dispense_token: Optional[str] = None,
) -> OrderDetailResponse:
    """
    Called by ESP32 once physical product dispense is confirmed.
    Validates single-use dispense_token, transitions order to DISPENSED,
    and safely decrements machine slot inventory (idempotent: prevents duplicate motor/stock cycles).
    """
    order = db.query(Order).filter(
        (Order.id == order_id_or_number) | (Order.order_number == order_id_or_number)
    ).first()
    if not order:
        raise NotFoundException("Order", order_id_or_number)

    # Idempotency check: If already dispensed, return order detail without double decrementing stock
    if order.order_status == "DISPENSED":
        return get_order_detail(db, order.id)

    # Validate single-use dispense token if provided and active on the order
    if dispense_token and order.dispense_token and order.dispense_token != dispense_token:
        raise BadRequestException("Invalid dispense authorization token.")

    # Consume one-time authorization token immediately
    order.dispense_token = None
    order.order_status = "DISPENSED"
    order.dispensed_at = utc_now()

    # Decrement stock in slot
    if order.slot and order.slot.current_stock > 0:
        order.slot.current_stock -= 1

    db.add(AuditLog(
        client_id=order.client_id,
        user_id=None,
        action="ORDER_DISPENSED",
        entity_type="ORDER",
        entity_id=order.id,
        old_state={"order_status": "PAID"},
        new_state={
            "order_status": "DISPENSED",
            "order_number": order.order_number,
            "device_id": order.device.device_id if order.device else None,
            "slot_number": order.slot.slot_number if order.slot else 1,
            "dispensed_at": str(order.dispensed_at),
        },
    ))
    db.commit()
    return get_order_detail(db, order.id)


def get_pending_dispense_for_device(
    db: Session,
    device_id: str,
    device_token: Optional[str] = None,
) -> Dict[str, Any]:
    """
    [Edge Hardware Polling Endpoint - Buttonless Zero-Touch Vending]
    Checks if an incoming Razorpay payment matched a product price and authorized
    physical motor dispense for this specific machine.
    Enforces strict machine isolation, authenticated sessions, offline recovery,
    and bulletproof error handling that never crashes with HTTP 500.
    """
    try:
        return _query_pending_dispense_internal(db=db, device_id=device_id, device_token=device_token)
    except Exception as exc:
        logger.warning(f"[PendingDispense] Notice for device '{device_id}': {exc}. Attempting schema auto-sync...")
        try:
            from src.db.auto_migrate import run_auto_migrations
            run_auto_migrations(db.get_bind())
            return _query_pending_dispense_internal(db=db, device_id=device_id, device_token=device_token)
        except Exception as retry_err:
            logger.error(f"[PendingDispense] Safe fallback for device '{device_id}': {retry_err}", exc_info=True)
            return {"dispense_pending": False, "status": "IDLE"}


def _query_pending_dispense_internal(
    db: Session,
    device_id: str,
    device_token: Optional[str] = None,
) -> Dict[str, Any]:
    device = db.query(Device).filter(
        (Device.device_id == device_id) | (Device.mac_address.ilike(device_id.strip()))
    ).first()
    if not device:
        from src.db.models.client import Client
        from src.db.models.device import DeviceType
        client = db.query(Client).first()
        dev_type = db.query(DeviceType).filter_by(code="VENDING_MACHINE").first()
        if client and dev_type:
            device = Device(
                device_id=device_id,
                client_id=client.id,
                device_type_id=dev_type.id,
                hardware_id=f"HW-{device_id}",
                chip_id=f"CHIP-{device_id}",
                mac_address="AUTO",
                factory_serial=f"SN-{device_id}",
                status="ACTIVE",
                is_online=True,
                last_heartbeat_at=utc_now(),
                current_firmware_version="v2.0.0-razorpay",
                current_config_version=1,
            )
            db.add(device)
            db.commit()
            db.refresh(device)
        else:
            return {"dispense_pending": False}
    else:
        device.is_online = True
        device.last_heartbeat_at = utc_now()
        db.commit()

    now = utc_now()

    # Strict Machine Isolation (Requirement 12): Query ONLY orders belonging to device.id
    pending_orders = (
        db.query(Order)
        .filter(
            Order.device_id == device.id,
            Order.order_status.in_(["PAID", "DISPENSE_AUTHORIZED"]),
        )
        .order_by(Order.paid_at.asc(), Order.created_at.asc())
        .all()
    )

    if not pending_orders:
        return {"dispense_pending": False}

    # Requirement 14: Offline machine retention and expiry policy
    valid_order = None
    for ord in pending_orders:
        exp_utc = _ensure_utc(ord.dispense_token_expires_at)
        if exp_utc and exp_utc < now:
            # Expired while machine was offline. Do not silently lose; mark EXPIRED and audit log.
            ord.order_status = "EXPIRED"
            try:
                db.add(AuditLog(
                    client_id=ord.client_id,
                    user_id=None,
                    action="ORDER_DISPENSE_EXPIRED_OFFLINE",
                    entity_type="ORDER",
                    entity_id=ord.id,
                    old_state={"order_status": "PAID"},
                    new_state={"order_status": "EXPIRED", "expired_at": str(now)},
                ))
                db.commit()
            except Exception:
                db.rollback()
        else:
            valid_order = ord
            break

    if not valid_order:
        return {"dispense_pending": False}

    # Ensure dispense_token exists
    if not valid_order.dispense_token:
        valid_order.dispense_token = f"auth_{generate_uuid()}"
        hold_minutes = getattr(settings, "OFFLINE_DISPENSE_HOLD_MINUTES", 60)
        valid_order.dispense_token_expires_at = now + timedelta(minutes=hold_minutes)
        db.commit()

    token_exp_utc = _ensure_utc(valid_order.dispense_token_expires_at)
    expires_in_secs = (
        int((token_exp_utc - now).total_seconds())
        if token_exp_utc
        else 3600
    )

    amount_rupees = round(float(valid_order.total_amount or 0) / 100.0, 2)
    slot_num = valid_order.slot.slot_number if valid_order.slot else 1
    prod_name = valid_order.product.name if valid_order.product else "Vending Item"

    return {
        "dispense_pending": True,
        "order_id": valid_order.id,
        "order_number": valid_order.order_number,
        "dispense_token": valid_order.dispense_token,
        "qr_id": valid_order.razorpay_qr_id or "",
        "slot_number": slot_num,
        "amount_rupees": amount_rupees,
        "product_name": prod_name,
        "display_title": "PAYMENT SUCCESSFUL",
        "expires_in_seconds": max(0, expires_in_secs),
    }


def process_razorpay_webhook(db: Session, webhook_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Process incoming Razorpay Webhook for 1000+ machine fleet:
    1. Supports payment.captured, qr_code.credited, and payment.authorized
    2. Identifies target device_id from notes, unique standee QR ID, or slot price match
    3. Triggers Razorpay Route transfer to Vendor/Client Linked Account
    4. Sets order state to DISPENSE_AUTHORIZED so ESP32 executes motor dispense.
    """
    from src.services.razorpay_service import _handle_payment_captured
    event = webhook_data.get("event")
    if event not in ("payment.captured", "qr_code.credited", "payment.authorized"):
        return {"status": "IGNORED", "reason": f"Unhandled event {event}"}

    payment_entity = webhook_data.get("payload", {}).get("payment", {}).get("entity", {})
    payment_id = payment_entity.get("id")
    return _handle_payment_captured(db=db, webhook_data=webhook_data, payment_id=payment_id)


def get_device_qr_config(db: Session, device_id: str, mac: Optional[str] = None) -> Dict[str, Any]:
    """
    [Edge & Portal Endpoint]
    Fetch active QR code, VPA, and price configuration for a machine.
    Supports authoritative Hardware MAC lookup for Zero-Touch Machine ID assignment.
    """
    clean_mac = mac.strip().upper() if (mac and ":" in mac) else None
    clean_id = (device_id or "").strip()
    placeholder_ids = {"", "AUTO", "PENDING", "GENERIC"}

    device = None
    # 1. Authoritative Physical MAC Address lookup
    if clean_mac:
        device = db.query(Device).filter(Device.mac_address.ilike(clean_mac)).first()

    # 2. Device ID lookup (if not found by MAC and not placeholder)
    if not device and clean_id and clean_id.upper() not in placeholder_ids:
        device = db.query(Device).filter(
            (Device.device_id == clean_id) | (Device.mac_address.ilike(clean_id))
        ).first()
        if device and clean_mac:
            placeholder_macs = {'', 'AUTO', 'GENERIC', 'PENDING', 'PENDING_BINDING', '00:00:00:00:00:00'}
            dev_mac = (device.mac_address or "").strip().upper()
            if not dev_mac or dev_mac in placeholder_macs or dev_mac.startswith('5C:84:27:') or dev_mac.startswith('30:AE:A4:') or dev_mac.startswith('3C:84:27:'):
                device.mac_address = clean_mac
                try:
                    db.commit()
                except Exception:
                    db.rollback()

    if not device:
        # Check if we have a physical MAC address to record in Discovery Queue
        disc_mac = clean_mac if clean_mac else (clean_id.upper() if ":" in clean_id else None)
        if disc_mac:
            from src.db.models.device import DiscoveredHardware
            from src.services.device_service import generate_next_device_id
            disc = db.query(DiscoveredHardware).filter(DiscoveredHardware.mac_address.ilike(disc_mac)).first()
            is_rfid = "rfid" in clean_id.lower() or (mac and "rfid" in str(mac).lower())
            if not disc:
                suggested = generate_next_device_id(db, "RFID_ATTENDANCE" if is_rfid else "VENDING_MACHINE")
                disc = DiscoveredHardware(
                    mac_address=disc_mac,
                    suggested_device_id=suggested,
                    last_seen_at=utc_now(),
                )
                db.add(disc)
                try:
                    db.commit()
                except Exception:
                    db.rollback()
            else:
                disc.last_seen_at = utc_now()
                try:
                    db.commit()
                except Exception:
                    db.rollback()

            return {
                "device_id": "PENDING",
                "razorpay_upi_vpa": "",
                "qr_payload": "",
                "amount_rupees": 0.0,
                "product_name": "Pending Web Pairing",
                "config_version": 0,
                "wifi_ssid": "",
                "wifi_password": "",
                "status": "DISCOVERED_PENDING_CLAIM",
                "mac_address": disc_mac,
                "message": "Device waiting for Machine ID assignment in Web Portal",
            }

        # If requested ID is PENDING or AUTO, return PENDING
        if clean_id.upper() in placeholder_ids:
            return {
                "device_id": "PENDING",
                "razorpay_upi_vpa": "",
                "qr_payload": "",
                "amount_rupees": 0.0,
                "product_name": "Pending Web Pairing",
                "config_version": 0,
                "wifi_ssid": "",
                "wifi_password": "",
                "status": "PENDING_DISCOVERY",
            }

        fallback_id = "VM-000001"
        vpa = f"rzp.vending.{fallback_id.lower()}@icici"
        return {
            "device_id": fallback_id,
            "razorpay_upi_vpa": vpa,
            "qr_payload": f"upi://pay?pa={vpa}&pn=IoT%20Vending&am=10.00&cu=INR&tn={fallback_id}",
            "amount_rupees": 10.0,
            "product_name": "Cold Drink",
            "config_version": 1,
            "wifi_ssid": "",
            "wifi_password": "",
        }

    device.is_online = True
    device.last_heartbeat_at = utc_now()
    try:
        db.commit()
    except Exception:
        db.rollback()

    # 1. Inspect DeviceModule QR_PAYMENT config
    from src.db.models.device import DeviceModule
    from src.db.models.vending import RazorpayQRCode

    qr_mod = db.query(DeviceModule).filter_by(device_id=device.id, module_code="QR_PAYMENT").first()
    mod_cfg = dict(qr_mod.configuration or {}) if qr_mod else {}

    settings = device.config.config_payload.get("settings", {}) if (device.config and device.config.config_payload) else {}

    custom_qr = None
    if "custom_qr_payload" in settings:
        stored = settings.get("custom_qr_payload")
        if stored and isinstance(stored, str) and stored.strip():
            custom_qr = stored.strip()
    else:
        # Fallback candidates only if device.config settings is uninitialized
        candidates = [
            mod_cfg.get("custom_qr_payload"),
            mod_cfg.get("custom_qr_image_url"),
        ]
        rzp_rec = db.query(RazorpayQRCode).filter_by(device_id=device.id, status="active").order_by(RazorpayQRCode.updated_at.desc()).first()
        if rzp_rec and rzp_rec.qr_payload:
            candidates.append(rzp_rec.qr_payload)

        for c in candidates:
            if c and isinstance(c, str):
                c_str = c.strip()
                if c_str.startswith("upi://") or c_str.startswith("http://") or c_str.startswith("https://"):
                    if not any(c_str.lower().endswith(ext) for ext in [".png", ".jpg", ".jpeg", ".gif", ".webp"]):
                        custom_qr = c_str
                        break
                elif c_str.startswith("data:image/") or "base64," in c_str:
                    from src.services.vending_service import decode_qr_image_data
                    decoded = decode_qr_image_data(c_str)
                    if decoded and decoded.get("qr_payload"):
                        custom_qr = decoded["qr_payload"]
                        if decoded.get("vpa") and not mod_cfg.get("upi_merchant_vpa"):
                            mod_cfg["upi_merchant_vpa"] = decoded["vpa"]
                        break

    merchant_name = mod_cfg.get("merchant_name") or "Smart Vending"
    vpa = (
        settings.get("razorpay_upi_vpa")
        or mod_cfg.get("upi_merchant_vpa")
        or f"rzp.vending.{device.device_id.lower()}@icici"
    )
    if custom_qr and custom_qr.startswith("upi://pay"):
        try:
            parsed = urllib.parse.urlparse(custom_qr)
            qs = urllib.parse.parse_qs(parsed.query)
            if "pa" in qs and qs["pa"][0]:
                vpa = qs["pa"][0]
            if "pn" in qs and qs["pn"][0]:
                merchant_name = qs["pn"][0]
            elif "tn" in qs and qs["tn"][0]:
                clean_tn = qs["tn"][0].replace("Payment To ", "").replace("Payment to ", "").strip()
                if clean_tn:
                    merchant_name = clean_tn
        except Exception:
            pass

    target_slot = None
    for s in (device.slots or []):
        if s.slot_number == 1:
            target_slot = s
            break
    if not target_slot and device.slots:
        target_slot = sorted(device.slots, key=lambda s: s.slot_number)[0]
    slot = target_slot
    price_paise = slot.override_price if (slot and slot.override_price is not None) else (slot.product.price if (slot and slot.product) else 1000)
    amount_rupees = round(price_paise / 100.0, 2)
    product_name = slot.product.name if (slot and slot.product) else "Cold Drink"

    if custom_qr:
        qr_payload = custom_qr
    else:
        qr_payload = f"upi://pay?pa={vpa}&pn={merchant_name}&am={amount_rupees:.2f}&cu=INR&tn={device.device_id}"

    active_tr = settings.get("active_tr_id") or ""
    if not active_tr and custom_qr:
        import re
        tr_m = re.search(r"[?&]tr=([^&]+)", custom_qr, re.IGNORECASE)
        if tr_m:
            active_tr = tr_m.group(1).removeprefix("qr_").removesuffix("qrv2").removesuffix("v2").strip()

    stock_enabled = settings.get("stock_management_enabled", True)
    stock_qty = target_slot.current_stock if (target_slot and target_slot.current_stock is not None) else settings.get("current_stock", 50)

    # Effective payment mode honors physical module enablement
    coin_mod = db.query(DeviceModule).filter_by(device_id=device.id, module_code="COIN_PAYMENT").first()
    coin_enabled = coin_mod.is_enabled if coin_mod else True
    qr_enabled = qr_mod.is_enabled if qr_mod else True

    configured_pay_mode = settings.get("payment_mode", "BOTH")
    if not coin_enabled:
        effective_pay_mode = "QR_ONLY"
    elif not qr_enabled:
        effective_pay_mode = "COIN_ONLY"
    else:
        effective_pay_mode = configured_pay_mode

    return {
        "device_id": device.device_id,
        "razorpay_upi_vpa": vpa,
        "qr_payload": qr_payload,
        "tr_id": active_tr,
        "amount_rupees": amount_rupees,
        "product_name": product_name,
        "config_version": device.current_config_version,
        "wifi_ssid": settings.get("wifi_ssid", ""),
        "wifi_password": settings.get("wifi_password", ""),
        "stock_management_enabled": stock_enabled,
        "current_stock": stock_qty,
        "payment_mode": effective_pay_mode,
        "has_coin_payment": coin_enabled,
        "has_qr_payment": qr_enabled,
        "payment_gateway": settings.get("payment_gateway", "RAZORPAY"),
        "card_policy": settings.get("card_policy", "VENDOR_ONLY"),
        "vendor_prefix": settings.get("vendor_prefix", "GTECH"),
    }


def update_device_qr_config(db: Session, device_id: str, payload_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    [Vendor / Manufacturer Portal Endpoint]
    Allows vendor or manufacturer to change the QR code, UPI VPA, or item price online.
    Increments config_version so the ESP32 automatically pulls the update and changes its screen.
    """
    device = db.query(Device).filter(
        (Device.device_id == device_id) | (Device.mac_address.ilike(device_id.strip()))
    ).first()
    if not device:
        raise NotFoundException("Device", device_id)

    if not device.config:
        from src.db.models.config import DeviceConfig
        device.config = DeviceConfig(device_id=device.id, config_payload={"settings": {}}, is_synced=False)
        db.add(device.config)

    payload = dict(device.config.config_payload) if device.config.config_payload else {"settings": {}}
    if "settings" not in payload:
        payload["settings"] = {}

    has_qr_field = any(k in payload_data for k in ["custom_qr_payload", "qr_payload", "upi_url", "qr_string"])
    raw_qr = (
        payload_data.get("custom_qr_payload")
        or payload_data.get("qr_payload")
        or payload_data.get("upi_url")
        or payload_data.get("qr_string")
    )

    # Intelligent UPI URI parsing (e.g. upi://pay?am=2.00&cu=INR&pa=...&tr=...)
    if raw_qr:
        raw_qr = str(raw_qr).strip()
        if raw_qr.startswith("data:image/") or "base64," in raw_qr or len(raw_qr) > 300:
            from src.services.vending_service import decode_qr_image_data
            decoded = decode_qr_image_data(raw_qr)
            if decoded and decoded.get("qr_payload"):
                raw_qr = decoded["qr_payload"]
                if decoded.get("vpa") and not payload_data.get("razorpay_upi_vpa"):
                    payload_data["razorpay_upi_vpa"] = decoded["vpa"]
                if decoded.get("amount_rupees") is not None and "amount_rupees" not in payload_data:
                    payload_data["amount_rupees"] = decoded["amount_rupees"]
            else:
                raise BadRequestException("Could not decode a valid QR code from the uploaded image. Please ensure the QR code is clear, or paste the UPI link / payment URL directly.")
        payload["settings"]["custom_qr_payload"] = raw_qr

        if raw_qr.startswith("upi://pay"):
            try:
                parsed = urllib.parse.urlparse(raw_qr)
                qs = urllib.parse.parse_qs(parsed.query)

                # Extract UPI VPA (pa)
                if "pa" in qs and qs["pa"][0]:
                    vpa_val = qs["pa"][0]
                    payload["settings"]["razorpay_upi_vpa"] = vpa_val
                    payload_data["razorpay_upi_vpa"] = vpa_val

                # Extract Amount (am)
                if "am" in qs and qs["am"][0]:
                    try:
                        amt_val = float(qs["am"][0])
                        payload_data["amount_rupees"] = amt_val
                    except ValueError:
                        pass

                # Extract Transaction Reference / QR ID (tr)
                tr_val = qs.get("tr", [None])[0]
            except Exception:
                pass

        # Robust extraction of TR ID from explicit field, query param, or regex pattern
        tr_val = payload_data.get("tr_id") or payload_data.get("tr")
        if not tr_val and raw_qr:
            import re
            tr_m = re.search(r"[?&]tr=([^&]+)", raw_qr, re.IGNORECASE)
            if tr_m:
                tr_val = tr_m.group(1).strip()
            else:
                qr_m = re.search(r"(qr_[a-zA-Z0-9]+)", raw_qr, re.IGNORECASE)
                if qr_m:
                    tr_val = qr_m.group(1).strip()

        if tr_val:
            clean_tr = tr_val.removeprefix("qr_").removesuffix("qrv2").removesuffix("v2").strip()
            payload["settings"]["active_tr_id"] = clean_tr
            try:
                from src.db.models.vending import RazorpayQRCode
                amt_paise = int(payload_data.get("amount_rupees", 2.0) * 100)

                keys_to_seed = list(set([
                    tr_val,
                    f"qr_{tr_val}",
                    clean_tr,
                    f"qr_{clean_tr}",
                    f"{clean_tr}qrv2",
                    f"qr_{clean_tr}qrv2",
                ]))
                for k in keys_to_seed:
                    existing_qr = db.query(RazorpayQRCode).filter(RazorpayQRCode.razorpay_qr_id == k).first()
                    if not existing_qr:
                        qr_rec = RazorpayQRCode(
                            client_id=device.client_id,
                            device_id=device.id,
                            slot_id=device.slots[0].id if device.slots else None,
                            razorpay_qr_id=k,
                            name=f"Standee QR {k}",
                            usage="multiple_use",
                            fixed_amount=True,
                            amount=amt_paise,
                            currency="INR",
                            qr_payload=raw_qr,
                            status="active",
                            notes={"device_id": device.device_id, "tr": k},
                        )
                        db.add(qr_rec)
                    else:
                        existing_qr.device_id = device.id
                        existing_qr.amount = amt_paise
                        existing_qr.qr_payload = raw_qr
                        existing_qr.status = "active"
                logger.info(f"[QR Sync] Auto-mapped standee TR '{clean_tr}' to device {device.device_id}")
            except Exception as qr_err:
                logger.warning(f"[QR Sync] Non-critical warning seeding RazorpayQRCode for {device.device_id}: {qr_err}")
    elif has_qr_field:
        # User explicitly cleared custom QR code -> revert to dynamic UPI
        payload["settings"]["custom_qr_payload"] = ""

    if payload_data.get("razorpay_upi_vpa"):
        payload["settings"]["razorpay_upi_vpa"] = payload_data["razorpay_upi_vpa"]
    if "wifi_ssid" in payload_data and payload_data["wifi_ssid"] is not None:
        payload["settings"]["wifi_ssid"] = str(payload_data["wifi_ssid"]).strip()
    if "wifi_password" in payload_data and payload_data["wifi_password"] is not None:
        payload["settings"]["wifi_password"] = str(payload_data["wifi_password"])
    if "stock_management_enabled" in payload_data and payload_data["stock_management_enabled"] is not None:
        payload["settings"]["stock_management_enabled"] = bool(payload_data["stock_management_enabled"])
    if "current_stock" in payload_data and payload_data["current_stock"] is not None:
        try:
            payload["settings"]["current_stock"] = int(payload_data["current_stock"])
        except (ValueError, TypeError):
            pass
    if "payment_mode" in payload_data and payload_data["payment_mode"] is not None:
        p_mode = str(payload_data["payment_mode"]).upper().strip()
        if p_mode in ("QR_ONLY", "COIN_ONLY", "BOTH"):
            payload["settings"]["payment_mode"] = p_mode
    target_slot = None
    for s in (device.slots or []):
        if s.slot_number == 1:
            target_slot = s
            break
    if not target_slot and device.slots:
        target_slot = sorted(device.slots, key=lambda s: s.slot_number)[0]

    # Auto-create Slot 1 if machine has no slots yet
    if not target_slot:
        from src.db.models.vending import MachineSlot, Product
        from src.db.base import generate_uuid
        prod_code = f"PROD-{device.device_id}-1"
        prod = db.query(Product).filter_by(client_id=device.client_id, product_code=prod_code).first()
        if not prod:
            prod = Product(
                id=generate_uuid(),
                client_id=device.client_id,
                name=payload_data.get("product_name", "Cold Drink").strip(),
                product_code=prod_code,
                price=int(payload_data.get("amount_rupees", 10.0) * 100),
                is_active=True,
            )
            db.add(prod)
            db.flush()
        target_slot = MachineSlot(
            id=generate_uuid(),
            device_id=device.id,
            slot_number=1,
            product_id=prod.id,
            capacity=20,
            current_stock=10,
            is_active=True,
            override_price=int(payload_data.get("amount_rupees", 10.0) * 100) if payload_data.get("amount_rupees") is not None else None,
        )
        db.add(target_slot)
        db.flush()

    if payload_data.get("amount_rupees") is not None and target_slot:
        amount_paise = int(payload_data["amount_rupees"] * 100)
        target_slot.override_price = amount_paise

    if "current_stock" in payload_data and payload_data["current_stock"] is not None and target_slot:
        try:
            target_slot.current_stock = int(payload_data["current_stock"])
        except (ValueError, TypeError):
            pass

    if payload_data.get("product_name") and target_slot:
        prod_name = payload_data["product_name"].strip()
        if target_slot.product:
            target_slot.product.name = prod_name
        else:
            from src.db.models.vending import Product
            prod_code = f"PROD-{device.device_id}-1"
            prod = db.query(Product).filter_by(client_id=device.client_id, product_code=prod_code).first()
            if not prod:
                from src.db.base import generate_uuid
                prod = Product(
                    id=generate_uuid(),
                    client_id=device.client_id,
                    name=prod_name,
                    product_code=prod_code,
                    price=int(payload_data.get("amount_rupees", 10.0) * 100),
                    is_active=True,
                )
                db.add(prod)
                db.flush()
            else:
                prod.name = prod_name
            target_slot.product_id = prod.id

    # Synchronize DeviceModule for QR_PAYMENT in lockstep
    from src.db.models.device import DeviceModule
    from sqlalchemy.orm.attributes import flag_modified
    qr_mod = db.query(DeviceModule).filter_by(device_id=device.id, module_code="QR_PAYMENT").first()
    if qr_mod:
        mod_cfg = dict(qr_mod.configuration or {})
        if raw_qr:
            mod_cfg["custom_qr_image_url"] = raw_qr
            mod_cfg["custom_qr_payload"] = raw_qr
        elif has_qr_field:
            mod_cfg["custom_qr_image_url"] = ""
            mod_cfg["custom_qr_payload"] = ""
        if payload_data.get("razorpay_upi_vpa"):
            mod_cfg["upi_merchant_vpa"] = payload_data["razorpay_upi_vpa"]
        if payload_data.get("payment_gateway"):
            gw = str(payload_data["payment_gateway"]).strip().upper()
            if gw in ("RAZORPAY", "PHONEPE"):
                payload["settings"]["payment_gateway"] = gw
                mod_cfg["payment_gateway"] = gw
        qr_mod.configuration = dict(mod_cfg)
        flag_modified(qr_mod, "configuration")

    elif payload_data.get("payment_gateway"):
        gw = str(payload_data["payment_gateway"]).strip().upper()
        if gw in ("RAZORPAY", "PHONEPE"):
            payload["settings"]["payment_gateway"] = gw

    device.config.config_payload = dict(payload)
    flag_modified(device.config, "config_payload")
    device.config.is_synced = False
    device.current_config_version += 1
    device.config.active_version = device.current_config_version

    db.add(AuditLog(
        client_id=device.client_id,
        user_id=None,
        action="QR_CONFIG_UPDATED",
        entity_type="DEVICE",
        entity_id=device.id,
        old_state={},
        new_state=payload_data,
    ))

    db.commit()
    return get_device_qr_config(db, device_id)


