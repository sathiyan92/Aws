"""
Excel & Fleet Reporting API Endpoints.
Provides 6-month (and All-Time / custom date range) summary previews and
multi-sheet .xlsx downloads with strict multi-tenant access control.
"""
from typing import List, Optional
from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from src.core.security.dependencies import TenantContext, get_tenant_context, require_roles
from src.db.session import get_db
from src.services.report_service import (
    generate_fleet_excel_report,
    get_report_summary,
    purge_report_data_for_period,
)

router = APIRouter(prefix="/reports", tags=["Excel & Fleet Reports"])


@router.get("/summary")
def report_summary(
    start_date: Optional[str] = Query(None, description="Start date YYYY-MM-DD (defaults to last 6 months)"),
    end_date: Optional[str] = Query(None, description="End date YYYY-MM-DD"),
    device_id: Optional[str] = Query(None, description="Filter by Machine ID (e.g. VM-000001)"),
    client_id: Optional[str] = Query(None, description="Filter by Vendor Client ID (Manufacturer only)"),
    all_time: bool = Query(False, description="Include all historical records beyond 6 months"),
    context: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    """Return summary counts and totals for the selected report window."""
    return get_report_summary(
        db=db,
        context=context,
        start_date=start_date,
        end_date=end_date,
        device_id=device_id,
        client_id=client_id,
        all_time=all_time,
    )


@router.get("/export/excel")
def export_excel_report(
    start_date: Optional[str] = Query(None, description="Start date YYYY-MM-DD (defaults to last 6 months)"),
    end_date: Optional[str] = Query(None, description="End date YYYY-MM-DD"),
    device_id: Optional[str] = Query(None, description="Filter by Machine ID (e.g. VM-000001)"),
    client_id: Optional[str] = Query(None, description="Filter by Vendor Client ID (Manufacturer only)"),
    all_time: bool = Query(False, description="Include all historical records beyond 6 months"),
    context: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    """Download a multi-sheet .xlsx workbook of connections, vending orders, payouts, RFID, and OTA logs."""
    xlsx_bytes, filename = generate_fleet_excel_report(
        db=db,
        context=context,
        start_date=start_date,
        end_date=end_date,
        device_id=device_id,
        client_id=client_id,
        all_time=all_time,
    )
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


class ReportPurgeRequest(BaseModel):
    start_date: str = Field(..., description="Start date YYYY-MM-DD (inclusive)")
    end_date: str = Field(..., description="End date YYYY-MM-DD (inclusive)")
    categories: List[str] = Field(
        ...,
        description="Categories to delete: heartbeats, orders, coin_vends, rfid_logs, ota_audit",
    )
    device_id: Optional[str] = Field(None, description="Optional Machine ID filter")
    client_id: Optional[str] = Field(None, description="Optional Vendor Client ID filter")


@router.post("/purge")
def purge_period_report_data(
    payload: ReportPurgeRequest,
    context: TenantContext = Depends(require_roles("MANUFACTURER_ADMIN")),
    db: Session = Depends(get_db),
):
    """
    [Manufacturer Admin Only] Delete historical logs/transactions for a specific date period.
    Never deletes machines, vendors, products, firmware binaries, or RFID cards.
    """
    return purge_report_data_for_period(
        db=db,
        context=context,
        start_date=payload.start_date,
        end_date=payload.end_date,
        categories=payload.categories,
        device_id=payload.device_id,
        client_id=payload.client_id,
    )
