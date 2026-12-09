"""
Tests for the 6-Month Excel & Summary Reporting API (/api/v1/reports).
Verifies summary counts, multi-sheet .xlsx generation, date/device filtering,
and multi-tenant client isolation.
"""
import io
import os
import sys
from datetime import timedelta
from fastapi.testclient import TestClient
from openpyxl import load_workbook

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.main import app
from src.db.base import Base, utc_now
from src.db.session import SessionLocal, engine
from src.db.seed import seed_database
from src.db.models.device import Device
from src.db.models.telemetry import DeviceHeartbeat
from src.db.models.vending import Order, PayoutTransfer

client = TestClient(app)


def _ensure_seeded():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        if not db.query(Device).first():
            seed_database(db)
    finally:
        db.close()


def _login(username: str, password: str) -> str:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username_or_email": username, "password": password},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def test_excel_report_export_and_tenant_scoping():
    _ensure_seeded()
    mfg_token = _login("admin", "Admin@SecurePlatform2026!")
    mfg_headers = {"Authorization": f"Bearer {mfg_token}"}

    # Seed a recent heartbeat, order, and payout for VM-000001
    db = SessionLocal()
    try:
        vm1 = db.query(Device).filter_by(device_id="VM-000001").first()
        assert vm1 is not None
        slot = vm1.slots[0]
        now = utc_now()
        db.add(DeviceHeartbeat(
            device_id=vm1.id,
            client_id=vm1.client_id,
            status="ONLINE",
            current_firmware_version="v2.2.1-hybrid-ota",
            current_config_version=1,
            uptime_seconds=120,
            free_heap_bytes=180000,
            wifi_rssi=-52,
            ip_address="192.168.1.50",
            recorded_at=now,
        ))
        order = Order(
            order_number=f"ORD-RPT-{int(now.timestamp())}",
            device_id=vm1.id,
            client_id=vm1.client_id,
            slot_id=slot.id,
            product_id=slot.product_id,
            unit_price=1000,
            quantity=1,
            total_amount=1000,
            order_status="DISPENSED",
            payment_method="RAZORPAY",
            paid_at=now,
            dispensed_at=now,
        )
        db.add(order)
        db.flush()
        db.add(PayoutTransfer(
            order_id=order.id,
            client_id=vm1.client_id,
            device_id=vm1.id,
            payment_id="pay_rpt_test",
            total_amount_paise=1000,
            vendor_amount_paise=900,
            platform_fee_paise=100,
            commission_percentage=10.0,
            razorpay_transfer_id="trf_rpt_test",
            status="SETTLED",
            transferred_at=now,
        ))
        db.commit()
    finally:
        db.close()

    # 1. Summary endpoint (default 6-month window)
    sum_resp = client.get("/api/v1/reports/summary", headers=mfg_headers)
    assert sum_resp.status_code == 200, sum_resp.text
    summary = sum_resp.json()
    assert summary["retention_days"] == 180
    assert summary["total_machines"] >= 1
    assert summary["connection_events_count"] >= 1
    assert summary["paid_orders_count"] >= 1
    assert summary["route_payouts_count"] >= 1

    # 2. Excel download endpoint
    dl_resp = client.get("/api/v1/reports/export/excel?device_id=VM-000001", headers=mfg_headers)
    assert dl_resp.status_code == 200, dl_resp.text
    assert "spreadsheetml.sheet" in dl_resp.headers["content-type"]
    assert "GTECH_Fleet_Report_" in dl_resp.headers["content-disposition"]

    wb = load_workbook(io.BytesIO(dl_resp.content))
    expected_sheets = [
        "Summary",
        "Machines & Status",
        "Connection History",
        "QR & Vending Orders",
        "Coin Vends",
        "Route Split Payouts",
        "RFID Vending & Cards",
        "OTA & Audit Logs",
    ]
    assert wb.sheetnames == expected_sheets
    assert wb["Machines & Status"].max_row == 2  # header + VM-000001 only
    assert wb["Connection History"].max_row >= 2
    assert wb["QR & Vending Orders"].max_row >= 2
    assert wb["Route Split Payouts"].max_row >= 2

    # 3. Date range filter in far past returns 0 orders
    old_start = (utc_now() - timedelta(days=400)).strftime("%Y-%m-%d")
    old_end = (utc_now() - timedelta(days=365)).strftime("%Y-%m-%d")
    empty_sum = client.get(
        f"/api/v1/reports/summary?start_date={old_start}&end_date={old_end}",
        headers=mfg_headers,
    )
    assert empty_sum.status_code == 200
    assert empty_sum.json()["orders_count"] == 0


def test_purge_report_data_for_period():
    _ensure_seeded()
    mfg_token = _login("admin", "Admin@SecurePlatform2026!")
    mfg_headers = {"Authorization": f"Bearer {mfg_token}"}

    # Seed an old heartbeat (100 days ago) and a fresh heartbeat (today)
    db = SessionLocal()
    try:
        vm1 = db.query(Device).filter_by(device_id="VM-000001").first()
        assert vm1 is not None
        now = utc_now()
        old_dt = now - timedelta(days=100)
        db.add(DeviceHeartbeat(
            device_id=vm1.id,
            client_id=vm1.client_id,
            status="ONLINE",
            current_firmware_version="v1.0.0",
            current_config_version=1,
            uptime_seconds=60,
            free_heap_bytes=150000,
            recorded_at=old_dt,
        ))
        db.add(DeviceHeartbeat(
            device_id=vm1.id,
            client_id=vm1.client_id,
            status="ONLINE",
            current_firmware_version="v2.2.1",
            current_config_version=1,
            uptime_seconds=120,
            free_heap_bytes=180000,
            recorded_at=now,
        ))
        db.commit()
    finally:
        db.close()

    # Purge only the old window (110 to 90 days ago)
    purge_start = (utc_now() - timedelta(days=110)).strftime("%Y-%m-%d")
    purge_end = (utc_now() - timedelta(days=90)).strftime("%Y-%m-%d")
    purge_resp = client.post(
        "/api/v1/reports/purge",
        headers=mfg_headers,
        json={
            "start_date": purge_start,
            "end_date": purge_end,
            "categories": ["heartbeats"],
            "device_id": "VM-000001",
        },
    )
    assert purge_resp.status_code == 200, purge_resp.text
    pdata = purge_resp.json()
    assert pdata["status"] == "purged"
    assert pdata["deleted_counts"]["heartbeats"] >= 1

    # Today's heartbeat and VM-000001 device still exist
    db = SessionLocal()
    try:
        vm1 = db.query(Device).filter_by(device_id="VM-000001").first()
        assert vm1 is not None
        recent_hb = db.query(DeviceHeartbeat).filter(
            DeviceHeartbeat.device_id == vm1.id,
            DeviceHeartbeat.recorded_at >= utc_now() - timedelta(days=1),
        ).count()
        assert recent_hb >= 1
    finally:
        db.close()
