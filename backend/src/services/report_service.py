"""
Excel & Summary Reporting Service (6-Month Retention Ready).
Generates multi-sheet .xlsx workbooks covering device connectivity,
vending orders, coin transactions, Route split payouts, RFID vending,
and OTA/audit logs with multi-tenant isolation.
"""
import io
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy.orm import Session

from src.core.security.dependencies import TenantContext
from src.db.base import utc_now
from src.db.models.audit import AuditLog
from src.db.models.client import Client
from src.db.models.device import Device
from src.db.models.firmware import OTADeployment
from src.db.models.rfid_vending import RFIDVendingCard, RFIDVendingLog
from src.db.models.telemetry import DeviceHeartbeat
from src.db.models.vending import Order, Payment, PayoutTransfer, Transaction

DEFAULT_RETENTION_DAYS = 180  # 6 months
MAX_ROWS_PER_SHEET = 50000

_HEADER_FILL = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
_HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
_TITLE_FONT = Font(name="Calibri", size=14, bold=True, color="0F172A")
_BOLD_FONT = Font(name="Calibri", size=11, bold=True)


def _fmt_dt(dt: Optional[datetime]) -> str:
    """Format a datetime (naive or aware) as ISO-like UTC string."""
    if not dt:
        return ""
    if dt.tzinfo is None:
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _paise_to_rupees(paise: Optional[int]) -> float:
    return round(float(paise or 0) / 100.0, 2)


def _parse_date_range(
    start_date: Optional[str],
    end_date: Optional[str],
    all_time: bool = False,
) -> Tuple[Optional[datetime], datetime]:
    """Resolve date range, defaulting to the last 6 months (180 days)."""
    now = utc_now()
    if all_time and not start_date and not end_date:
        return None, now

    start_dt: Optional[datetime] = None
    end_dt: datetime = now

    if start_date:
        parsed = datetime.fromisoformat(start_date.strip().replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=timezone.utc)
        start_dt = parsed
    elif not all_time:
        start_dt = now - timedelta(days=DEFAULT_RETENTION_DAYS)

    if end_date:
        parsed_end = datetime.fromisoformat(end_date.strip().replace("Z", "+00:00"))
        if parsed_end.tzinfo is None:
            parsed_end = parsed_end.replace(hour=23, minute=59, second=59, microsecond=999999, tzinfo=timezone.utc)
        end_dt = parsed_end

    return start_dt, end_dt


def _style_sheet(ws, headers: List[str], rows: Iterable[List[Any]]) -> int:
    """Write header + rows to a worksheet, freeze top row, and auto-fit column widths."""
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="left", vertical="center")

    count = 0
    for row in rows:
        ws.append(row)
        count += 1

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(1, count + 1)}"

    for col_idx in range(1, len(headers) + 1):
        max_len = len(str(headers[col_idx - 1]))
        for row_idx in range(2, min(count + 2, 250)):
            val = ws.cell(row=row_idx, column=col_idx).value
            if val is not None:
                max_len = max(max_len, len(str(val)))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 4, 48)

    return count


def _resolve_scope(
    db: Session,
    context: TenantContext,
    client_id: Optional[str],
    device_id: Optional[str],
) -> Tuple[Optional[str], Optional[Device], List[Device], Dict[str, str], Dict[str, str]]:
    """Resolve effective client_id, target device, accessible devices, and lookup maps."""
    effective_client_id = client_id if context.is_manufacturer else context.client_id

    target_device: Optional[Device] = None
    if device_id and device_id.strip():
        clean_dev = device_id.strip()
        target_device = db.query(Device).filter(
            (Device.device_id == clean_dev) | (Device.id == clean_dev)
        ).first()
        if target_device:
            context.assert_device_access(target_device)

    dev_query = db.query(Device)
    if effective_client_id:
        dev_query = dev_query.filter(Device.client_id == effective_client_id)
    if target_device:
        dev_query = dev_query.filter(Device.id == target_device.id)
    devices = dev_query.order_by(Device.device_id.asc()).all()

    clients = db.query(Client).all()
    client_name_by_id = {c.id: c.name for c in clients}
    device_code_by_id = {d.id: d.device_id for d in db.query(Device).all()}

    return effective_client_id, target_device, devices, client_name_by_id, device_code_by_id


def _apply_date_and_scope(query, model_cls, dt_col, start_dt, end_dt, effective_client_id, target_device):
    if effective_client_id and hasattr(model_cls, "client_id"):
        query = query.filter(model_cls.client_id == effective_client_id)
    if target_device and hasattr(model_cls, "device_id"):
        query = query.filter(model_cls.device_id == target_device.id)
    if start_dt is not None:
        query = query.filter(dt_col >= start_dt)
    if end_dt is not None:
        query = query.filter(dt_col <= end_dt)
    return query


def get_report_summary(
    db: Session,
    context: TenantContext,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    device_id: Optional[str] = None,
    client_id: Optional[str] = None,
    all_time: bool = False,
) -> Dict[str, Any]:
    """Return a JSON preview summary of report metrics for the selected window."""
    start_dt, end_dt = _parse_date_range(start_date, end_date, all_time=all_time)
    effective_client_id, target_device, devices, _, _ = _resolve_scope(
        db, context, client_id, device_id
    )

    orders = _apply_date_and_scope(
        db.query(Order), Order, Order.created_at, start_dt, end_dt, effective_client_id, target_device
    ).all()
    payouts = _apply_date_and_scope(
        db.query(PayoutTransfer), PayoutTransfer, PayoutTransfer.transferred_at, start_dt, end_dt, effective_client_id, target_device
    ).all()
    coin_txs = _apply_date_and_scope(
        db.query(Transaction), Transaction, Transaction.transacted_at, start_dt, end_dt, effective_client_id, target_device
    ).all()
    heartbeats_count = _apply_date_and_scope(
        db.query(DeviceHeartbeat), DeviceHeartbeat, DeviceHeartbeat.recorded_at, start_dt, end_dt, effective_client_id, target_device
    ).count()
    rfid_logs_count = _apply_date_and_scope(
        db.query(RFIDVendingLog), RFIDVendingLog, RFIDVendingLog.timestamp, start_dt, end_dt, effective_client_id, target_device
    ).count()
    ota_count = _apply_date_and_scope(
        db.query(OTADeployment), OTADeployment, OTADeployment.created_at, start_dt, end_dt, effective_client_id, target_device
    ).count()

    paid_orders = [o for o in orders if o.order_status in ("PAID", "DISPENSED", "DISPENSE_AUTHORIZED")]
    online_count = sum(1 for d in devices if d.is_online)

    return {
        "retention_days": DEFAULT_RETENTION_DAYS,
        "start_date": _fmt_dt(start_dt) if start_dt else "ALL_TIME",
        "end_date": _fmt_dt(end_dt),
        "total_machines": len(devices),
        "online_machines": online_count,
        "offline_machines": len(devices) - online_count,
        "connection_events_count": heartbeats_count,
        "orders_count": len(orders),
        "paid_orders_count": len(paid_orders),
        "orders_revenue_rupees": _paise_to_rupees(sum(o.total_amount for o in paid_orders)),
        "coin_vends_count": len(coin_txs),
        "coin_revenue_rupees": _paise_to_rupees(sum(t.amount for t in coin_txs)),
        "route_payouts_count": len(payouts),
        "route_gmv_rupees": _paise_to_rupees(sum(p.total_amount_paise for p in payouts)),
        "vendor_payouts_rupees": _paise_to_rupees(sum(p.vendor_amount_paise for p in payouts)),
        "platform_commission_rupees": _paise_to_rupees(sum(p.platform_fee_paise for p in payouts)),
        "rfid_vends_count": rfid_logs_count,
        "ota_deployments_count": ota_count,
    }


def generate_fleet_excel_report(
    db: Session,
    context: TenantContext,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    device_id: Optional[str] = None,
    client_id: Optional[str] = None,
    all_time: bool = False,
) -> Tuple[bytes, str]:
    """Build a multi-sheet .xlsx report workbook and return (bytes, filename)."""
    start_dt, end_dt = _parse_date_range(start_date, end_date, all_time=all_time)
    effective_client_id, target_device, devices, client_names, device_codes = _resolve_scope(
        db, context, client_id, device_id
    )
    summary = get_report_summary(
        db=db,
        context=context,
        start_date=start_date,
        end_date=end_date,
        device_id=device_id,
        client_id=client_id,
        all_time=all_time,
    )

    wb = Workbook()

    # ------------------------------------------------------------------
    # Sheet 1: Summary
    # ------------------------------------------------------------------
    ws_sum = wb.active
    ws_sum.title = "Summary"
    ws_sum["A1"] = "G-TECH IoT Fleet & Vending Report (6-Month Retention)"
    ws_sum["A1"].font = _TITLE_FONT
    summary_rows = [
        ("Generated At (UTC)", _fmt_dt(utc_now())),
        ("Report Window Start", summary["start_date"]),
        ("Report Window End", summary["end_date"]),
        ("Filter: Vendor", client_names.get(effective_client_id, "All Vendors") if effective_client_id else "All Vendors"),
        ("Filter: Machine", target_device.device_id if target_device else "All Machines"),
        ("Total Machines", summary["total_machines"]),
        ("Online Machines", summary["online_machines"]),
        ("Offline Machines", summary["offline_machines"]),
        ("Connection / Heartbeat Logs", summary["connection_events_count"]),
        ("Vending Orders (Total)", summary["orders_count"]),
        ("Vending Orders (Paid / Dispensed)", summary["paid_orders_count"]),
        ("QR / Order Revenue (INR)", summary["orders_revenue_rupees"]),
        ("Coin / Cash Vends", summary["coin_vends_count"]),
        ("Coin / Cash Revenue (INR)", summary["coin_revenue_rupees"]),
        ("Route Split Payouts", summary["route_payouts_count"]),
        ("Route Total GMV (INR)", summary["route_gmv_rupees"]),
        ("Vendor Payouts (INR)", summary["vendor_payouts_rupees"]),
        ("G-TECH Commission (INR)", summary["platform_commission_rupees"]),
        ("RFID Vending Events", summary["rfid_vends_count"]),
        ("OTA Deployments", summary["ota_deployments_count"]),
    ]
    for idx, (label, val) in enumerate(summary_rows, start=3):
        ws_sum.cell(row=idx, column=1, value=label).font = _BOLD_FONT
        ws_sum.cell(row=idx, column=2, value=val)
    ws_sum.column_dimensions["A"].width = 36
    ws_sum.column_dimensions["B"].width = 32

    # ------------------------------------------------------------------
    # Sheet 2: Machines & Status
    # ------------------------------------------------------------------
    ws_dev = wb.create_sheet("Machines & Status")
    dev_rows = []
    for d in devices:
        latest_hb = (
            db.query(DeviceHeartbeat)
            .filter(DeviceHeartbeat.device_id == d.id)
            .order_by(DeviceHeartbeat.recorded_at.desc())
            .first()
        )
        dev_rows.append([
            d.device_id,
            d.mac_address,
            d.chip_id,
            d.device_type.code if d.device_type else "",
            client_names.get(d.client_id, "Unassigned"),
            "ONLINE" if d.is_online else "OFFLINE",
            d.status,
            _fmt_dt(d.last_heartbeat_at),
            d.current_firmware_version or "",
            d.current_config_version,
            latest_hb.ip_address if latest_hb else "",
            latest_hb.wifi_rssi if latest_hb else "",
            _fmt_dt(d.created_at),
        ])
    _style_sheet(
        ws_dev,
        [
            "Device ID", "MAC Address", "Chip ID", "Type", "Vendor",
            "Connectivity", "Lifecycle Status", "Last Connected / Heartbeat",
            "Firmware Version", "Config Version", "Last IP", "Wi-Fi RSSI (dBm)", "Registered At",
        ],
        dev_rows,
    )

    # ------------------------------------------------------------------
    # Sheet 3: Connection History (Heartbeats + Auth Handshakes)
    # ------------------------------------------------------------------
    ws_conn = wb.create_sheet("Connection History")
    heartbeats = (
        _apply_date_and_scope(
            db.query(DeviceHeartbeat),
            DeviceHeartbeat,
            DeviceHeartbeat.recorded_at,
            start_dt,
            end_dt,
            effective_client_id,
            target_device,
        )
        .order_by(DeviceHeartbeat.recorded_at.desc())
        .limit(MAX_ROWS_PER_SHEET)
        .all()
    )
    conn_rows: List[List[Any]] = [
        [
            _fmt_dt(hb.recorded_at),
            "HEARTBEAT",
            device_codes.get(hb.device_id, hb.device_id),
            client_names.get(hb.client_id, ""),
            hb.status,
            hb.ip_address or "",
            hb.wifi_rssi if hb.wifi_rssi is not None else "",
            hb.uptime_seconds,
            hb.free_heap_bytes,
            hb.current_firmware_version,
            hb.current_config_version,
        ]
        for hb in heartbeats
    ]

    auth_query = db.query(AuditLog).filter(AuditLog.action == "DEVICE_AUTHENTICATED")
    if effective_client_id:
        auth_query = auth_query.filter(AuditLog.client_id == effective_client_id)
    if target_device:
        auth_query = auth_query.filter(AuditLog.entity_id == target_device.id)
    if start_dt is not None:
        auth_query = auth_query.filter(AuditLog.created_at >= start_dt)
    if end_dt is not None:
        auth_query = auth_query.filter(AuditLog.created_at <= end_dt)
    auth_logs = auth_query.order_by(AuditLog.created_at.desc()).limit(MAX_ROWS_PER_SHEET).all()
    for al in auth_logs:
        ns = al.new_state or {}
        conn_rows.append([
            _fmt_dt(al.created_at),
            "DEVICE_CONNECTED",
            ns.get("device_id") or device_codes.get(al.entity_id, al.entity_id or ""),
            client_names.get(al.client_id, ""),
            "ONLINE",
            al.ip_address or "",
            "",
            "",
            "",
            ns.get("firmware_version", ""),
            "",
        ])
    conn_rows.sort(key=lambda r: r[0], reverse=True)
    _style_sheet(
        ws_conn,
        [
            "Timestamp (UTC)", "Event Type", "Device ID", "Vendor", "Status",
            "IP Address", "Wi-Fi RSSI (dBm)", "Uptime (s)", "Free Heap (B)",
            "Firmware Version", "Config Version",
        ],
        conn_rows[:MAX_ROWS_PER_SHEET],
    )

    # ------------------------------------------------------------------
    # Sheet 4: QR & Vending Orders
    # ------------------------------------------------------------------
    ws_ord = wb.create_sheet("QR & Vending Orders")
    orders = (
        _apply_date_and_scope(
            db.query(Order), Order, Order.created_at, start_dt, end_dt, effective_client_id, target_device
        )
        .order_by(Order.created_at.desc())
        .limit(MAX_ROWS_PER_SHEET)
        .all()
    )
    order_ids = [o.id for o in orders]
    payments_by_order: Dict[str, Payment] = {}
    if order_ids:
        for p in db.query(Payment).filter(Payment.order_id.in_(order_ids)).all():
            payments_by_order[p.order_id] = p

    ord_rows = []
    for o in orders:
        pay = payments_by_order.get(o.id)
        ord_rows.append([
            _fmt_dt(o.created_at),
            o.order_number,
            device_codes.get(o.device_id, o.device_id),
            client_names.get(o.client_id, ""),
            o.slot.slot_number if o.slot else 1,
            o.product.name if o.product else "",
            o.quantity,
            _paise_to_rupees(o.total_amount),
            o.payment_method or "",
            o.order_status,
            pay.razorpay_payment_id if pay else "",
            o.razorpay_qr_id or "",
            _fmt_dt(o.paid_at),
            _fmt_dt(o.dispensed_at),
        ])
    _style_sheet(
        ws_ord,
        [
            "Created At", "Order Number", "Device ID", "Vendor", "Slot #",
            "Product", "Qty", "Amount (INR)", "Payment Method", "Order Status",
            "Razorpay Payment ID", "Razorpay QR ID", "Paid At", "Dispensed At",
        ],
        ord_rows,
    )

    # ------------------------------------------------------------------
    # Sheet 5: Coin Vends
    # ------------------------------------------------------------------
    ws_coin = wb.create_sheet("Coin Vends")
    coin_txs = (
        _apply_date_and_scope(
            db.query(Transaction),
            Transaction,
            Transaction.transacted_at,
            start_dt,
            end_dt,
            effective_client_id,
            target_device,
        )
        .order_by(Transaction.transacted_at.desc())
        .limit(MAX_ROWS_PER_SHEET)
        .all()
    )
    coin_rows = [
        [
            _fmt_dt(t.transacted_at),
            t.transaction_number,
            device_codes.get(t.device_id, t.device_id),
            client_names.get(t.client_id, ""),
            t.transaction_type,
            _paise_to_rupees(t.amount),
            _paise_to_rupees(t.change_dispensed),
            t.dispense_status,
            "YES" if t.is_offline_sync else "NO",
        ]
        for t in coin_txs
    ]
    _style_sheet(
        ws_coin,
        [
            "Transacted At", "Transaction #", "Device ID", "Vendor", "Type",
            "Amount (INR)", "Change Dispensed (INR)", "Dispense Status", "Offline Sync",
        ],
        coin_rows,
    )

    # ------------------------------------------------------------------
    # Sheet 6: Route Split Payouts
    # ------------------------------------------------------------------
    ws_route = wb.create_sheet("Route Split Payouts")
    payouts = (
        _apply_date_and_scope(
            db.query(PayoutTransfer),
            PayoutTransfer,
            PayoutTransfer.transferred_at,
            start_dt,
            end_dt,
            effective_client_id,
            target_device,
        )
        .order_by(PayoutTransfer.transferred_at.desc())
        .limit(MAX_ROWS_PER_SHEET)
        .all()
    )
    route_rows = [
        [
            _fmt_dt(p.transferred_at),
            p.order.order_number if p.order else p.order_id,
            device_codes.get(p.device_id, p.device_id),
            client_names.get(p.client_id, ""),
            _paise_to_rupees(p.total_amount_paise),
            _paise_to_rupees(p.vendor_amount_paise),
            _paise_to_rupees(p.platform_fee_paise),
            p.commission_percentage,
            p.razorpay_transfer_id or "",
            p.razorpay_account_id or "",
            p.payment_id or "",
            p.status,
            p.error_message or "",
        ]
        for p in payouts
    ]
    _style_sheet(
        ws_route,
        [
            "Transferred At", "Order #", "Device ID", "Vendor", "Total Paid (INR)",
            "Vendor Share (INR)", "G-TECH Fee (INR)", "Commission %",
            "Transfer ID", "Route Account ID", "Payment ID", "Status", "Notes / Error",
        ],
        route_rows,
    )

    # ------------------------------------------------------------------
    # Sheet 7: RFID Vending & Cards
    # ------------------------------------------------------------------
    ws_rfid = wb.create_sheet("RFID Vending & Cards")
    rfid_logs = (
        _apply_date_and_scope(
            db.query(RFIDVendingLog),
            RFIDVendingLog,
            RFIDVendingLog.timestamp,
            start_dt,
            end_dt,
            effective_client_id,
            target_device,
        )
        .order_by(RFIDVendingLog.timestamp.desc())
        .limit(MAX_ROWS_PER_SHEET)
        .all()
    )
    rfid_rows = [
        [
            _fmt_dt(l.timestamp),
            "VEND_EVENT",
            device_codes.get(l.device_id, l.device_id),
            client_names.get(l.client_id, ""),
            l.card_uid,
            l.username,
            l.department or "",
            l.status,
            l.pulse_duration_ms,
            l.notes or "",
        ]
        for l in rfid_logs
    ]
    card_q = db.query(RFIDVendingCard)
    if effective_client_id:
        card_q = card_q.filter(RFIDVendingCard.client_id == effective_client_id)
    if target_device:
        card_q = card_q.filter(RFIDVendingCard.device_id == target_device.id)
    for c in card_q.all():
        rfid_rows.append([
            _fmt_dt(c.last_vended_at or c.created_at),
            "REGISTERED_CARD",
            device_codes.get(c.device_id, "") if c.device_id else "All Vendor Machines",
            client_names.get(c.client_id, ""),
            c.card_uid,
            c.username,
            c.department or "",
            "ACTIVE" if c.is_active else "DISABLED",
            f"Limit {c.daily_limit}/day (Used: {c.used_today})",
            c.notes or "",
        ])
    _style_sheet(
        ws_rfid,
        [
            "Timestamp", "Record Type", "Device ID", "Vendor", "Card UID",
            "Holder Name", "Department", "Status", "Pulse ms / Daily Limit", "Notes",
        ],
        rfid_rows,
    )

    # ------------------------------------------------------------------
    # Sheet 8: OTA & Audit Logs
    # ------------------------------------------------------------------
    ws_audit = wb.create_sheet("OTA & Audit Logs")
    otas = (
        _apply_date_and_scope(
            db.query(OTADeployment),
            OTADeployment,
            OTADeployment.created_at,
            start_dt,
            end_dt,
            effective_client_id,
            target_device,
        )
        .order_by(OTADeployment.created_at.desc())
        .limit(MAX_ROWS_PER_SHEET)
        .all()
    )
    audit_rows: List[List[Any]] = [
        [
            _fmt_dt(o.created_at),
            "OTA_DEPLOYMENT",
            device_codes.get(o.device_id, o.device_id),
            client_names.get(o.client_id, ""),
            o.firmware_version.version_string if o.firmware_version else "",
            o.deployment_status,
            o.error_message or "",
        ]
        for o in otas
    ]
    audit_q = db.query(AuditLog)
    if effective_client_id:
        audit_q = audit_q.filter(AuditLog.client_id == effective_client_id)
    if target_device:
        audit_q = audit_q.filter(
            (AuditLog.entity_id == target_device.id) | (AuditLog.entity_id == target_device.device_id)
        )
    if start_dt is not None:
        audit_q = audit_q.filter(AuditLog.created_at >= start_dt)
    if end_dt is not None:
        audit_q = audit_q.filter(AuditLog.created_at <= end_dt)
    for a in audit_q.order_by(AuditLog.created_at.desc()).limit(5000).all():
        audit_rows.append([
            _fmt_dt(a.created_at),
            a.action,
            device_codes.get(a.entity_id, a.entity_id or ""),
            client_names.get(a.client_id, ""),
            a.entity_type,
            a.ip_address or "",
            str(a.new_state or "")[:200],
        ])
    audit_rows.sort(key=lambda r: r[0], reverse=True)
    _style_sheet(
        ws_audit,
        ["Timestamp (UTC)", "Action / Type", "Entity / Device", "Vendor", "Target / Version", "Status / IP", "Details"],
        audit_rows[:MAX_ROWS_PER_SHEET],
    )

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"GTECH_Fleet_Report_{utc_now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return buf.getvalue(), filename


def purge_report_data_for_period(
    db: Session,
    context: TenantContext,
    start_date: str,
    end_date: str,
    categories: List[str],
    device_id: Optional[str] = None,
    client_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    [Manufacturer Admin Only] Delete historical telemetry/transaction records
    strictly within [start_date, end_date] for the selected categories.
    Never deletes Devices, Clients, Products, Slots, FirmwareVersions, or RFID Cards.
    """
    from src.core.exceptions.errors import BadRequestException

    if not start_date or not end_date:
        raise BadRequestException("Both start_date and end_date are required to delete period data.")

    start_dt, end_dt = _parse_date_range(start_date, end_date, all_time=False)
    if start_dt is None or start_dt > end_dt:
        raise BadRequestException("Invalid date range: start_date must be before or equal to end_date.")

    valid_cats = {"heartbeats", "orders", "coin_vends", "rfid_logs", "ota_audit"}
    selected = {c.strip().lower() for c in (categories or []) if c and c.strip()} & valid_cats
    if not selected:
        raise BadRequestException("Select at least one data category to delete.")

    effective_client_id, target_device, _, _, _ = _resolve_scope(
        db, context, client_id, device_id
    )

    deleted_counts: Dict[str, int] = {}

    if "heartbeats" in selected:
        hb_q = _apply_date_and_scope(
            db.query(DeviceHeartbeat),
            DeviceHeartbeat,
            DeviceHeartbeat.recorded_at,
            start_dt,
            end_dt,
            effective_client_id,
            target_device,
        )
        deleted_counts["heartbeats"] = hb_q.delete(synchronize_session=False)

    if "coin_vends" in selected:
        tx_q = _apply_date_and_scope(
            db.query(Transaction),
            Transaction,
            Transaction.transacted_at,
            start_dt,
            end_dt,
            effective_client_id,
            target_device,
        )
        deleted_counts["coin_vends"] = tx_q.delete(synchronize_session=False)

    if "orders" in selected:
        ord_q = _apply_date_and_scope(
            db.query(Order),
            Order,
            Order.created_at,
            start_dt,
            end_dt,
            effective_client_id,
            target_device,
        )
        order_ids = [o.id for o in ord_q.with_entities(Order.id).all()]
        if order_ids:
            deleted_counts["payout_transfers"] = (
                db.query(PayoutTransfer)
                .filter(PayoutTransfer.order_id.in_(order_ids))
                .delete(synchronize_session=False)
            )
            deleted_counts["payments"] = (
                db.query(Payment)
                .filter(Payment.order_id.in_(order_ids))
                .delete(synchronize_session=False)
            )
            db.query(Transaction).filter(Transaction.order_id.in_(order_ids)).update(
                {Transaction.order_id: None}, synchronize_session=False
            )
            deleted_counts["orders"] = (
                db.query(Order)
                .filter(Order.id.in_(order_ids))
                .delete(synchronize_session=False)
            )
        else:
            deleted_counts["orders"] = 0
            deleted_counts["payments"] = 0
            deleted_counts["payout_transfers"] = 0

    if "rfid_logs" in selected:
        rfid_q = _apply_date_and_scope(
            db.query(RFIDVendingLog),
            RFIDVendingLog,
            RFIDVendingLog.timestamp,
            start_dt,
            end_dt,
            effective_client_id,
            target_device,
        )
        deleted_counts["rfid_logs"] = rfid_q.delete(synchronize_session=False)

    if "ota_audit" in selected:
        ota_q = _apply_date_and_scope(
            db.query(OTADeployment),
            OTADeployment,
            OTADeployment.created_at,
            start_dt,
            end_dt,
            effective_client_id,
            target_device,
        )
        deleted_counts["ota_deployments"] = ota_q.delete(synchronize_session=False)

        audit_q = db.query(AuditLog).filter(
            AuditLog.created_at >= start_dt,
            AuditLog.created_at <= end_dt,
        )
        if effective_client_id:
            audit_q = audit_q.filter(AuditLog.client_id == effective_client_id)
        if target_device:
            audit_q = audit_q.filter(
                (AuditLog.entity_id == target_device.id) | (AuditLog.entity_id == target_device.device_id)
            )
        deleted_counts["audit_logs"] = audit_q.delete(synchronize_session=False)

    db.add(AuditLog(
        client_id=effective_client_id,
        user_id=context.user.id,
        action="REPORT_DATA_PURGED",
        entity_type="SYSTEM",
        entity_id=target_device.device_id if target_device else "FLEET",
        new_state={
            "start_date": start_date,
            "end_date": end_date,
            "categories": sorted(selected),
            "deleted_counts": deleted_counts,
        },
    ))
    db.commit()

    return {
        "status": "purged",
        "start_date": start_date,
        "end_date": end_date,
        "deleted_counts": deleted_counts,
        "total_deleted": sum(deleted_counts.values()),
    }
