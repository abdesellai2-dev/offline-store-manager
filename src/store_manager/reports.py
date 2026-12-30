"""Sales history, gross-profit calculations and inventory report exports.

This module contains reporting and file-export logic only. It deliberately
contains no GUI or email/Telegram integration. Dates shown to the owner use
the Africa/Algiers timezone; timestamps in SQLite remain UTC.

The inventory report is available to both Owner and Cashier. Sales history and
profit calculations are Owner-only. Inventory exports contain the product
name, available quantity and latest purchase price (formatted as DA/kg or
DA/piece), with no separate unit column.
"""

from __future__ import annotations

import csv
import os
import sqlite3
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Final
from zoneinfo import ZoneInfo

from . import auth, database as db


_LOCAL_TIMEZONE: Final = ZoneInfo("Africa/Algiers")
_SUPPORTED_PERIODS: Final = {
    "last_24_hours",
    "today",
    "yesterday",
    "last_7_days",
    "last_30_days",
}
_MAX_PAGE_SIZE: Final = 500
_MAX_RECEIPT_SEARCH_LENGTH: Final = 80


class ReportsError(Exception):
    """Base class for reporting and export errors."""


class SaleNotFoundError(ReportsError):
    """The requested sale does not exist."""


@dataclass(frozen=True)
class PeriodBounds:
    """UTC time range with an inclusive start and exclusive end."""

    start_at_utc: str
    end_at_utc: str
    label: str


@dataclass(frozen=True)
class SalesHistoryEntry:
    """One row in the Owner's Sales History table (no status column)."""

    sale_id: int
    receipt_number: str
    sold_at: str
    cashier_id: int
    cashier_name: str
    total_da: Decimal
    item_count: int


@dataclass(frozen=True)
class SalesHistoryPage:
    entries: tuple[SalesHistoryEntry, ...]
    total_count: int
    limit: int
    offset: int


@dataclass(frozen=True)
class SaleItemDetail:
    sale_item_id: int
    product_id: int
    product_name: str
    unit: str
    quantity: Decimal
    selling_price_da: Decimal
    purchase_cost_da: Decimal
    line_total_da: Decimal
    line_cost_da: Decimal


@dataclass(frozen=True)
class RefundItemDetail:
    sale_item_id: int
    product_name: str
    unit: str
    quantity: Decimal
    refund_amount_da: Decimal
    cost_reversed_da: Decimal


@dataclass(frozen=True)
class RefundDetail:
    refund_id: int
    refunded_at: str
    cashier_name: str
    total_refund_da: Decimal
    items: tuple[RefundItemDetail, ...]


@dataclass(frozen=True)
class SaleDetails:
    sale: SalesHistoryEntry
    amount_received_da: Decimal
    change_da: Decimal
    items: tuple[SaleItemDetail, ...]
    refunds: tuple[RefundDetail, ...]


@dataclass(frozen=True)
class ProfitSummary:
    start_at_utc: str
    end_at_utc: str
    sales_count: int
    refunds_count: int
    sales_revenue_da: Decimal
    refunds_da: Decimal
    net_sales_revenue_da: Decimal
    cost_of_goods_sold_da: Decimal
    cost_reversed_da: Decimal
    net_cost_of_goods_sold_da: Decimal
    gross_profit_da: Decimal


@dataclass(frozen=True)
class InventoryReportRow:
    product_name: str
    quantity: Decimal
    unit: str
    latest_purchase_price_da: Decimal

    @property
    def quantity_text(self) -> str:
        if self.unit == "KG":
            return _format_quantity(self.quantity)
        return str(int(self.quantity))

    @property
    def purchase_price_text(self) -> str:
        suffix = "DA/kg" if self.unit == "KG" else "DA/piece"
        return f"{_format_money(self.latest_purchase_price_da)} {suffix}"


@dataclass(frozen=True)
class InventoryReport:
    generated_at_utc: str
    rows: tuple[InventoryReportRow, ...]


# ---------------------------------------------------------------------------
# Period helpers
# ---------------------------------------------------------------------------


def get_period_bounds(
    preset: str,
    *,
    now: datetime | None = None,
) -> PeriodBounds:
    """Return a predefined period in UTC.

    Supported presets are ``last_24_hours``, ``today``, ``yesterday``,
    ``last_7_days`` and ``last_30_days``. Calendar periods use Africa/Algiers.
    The returned end timestamp is exclusive, avoiding end-of-day precision
    problems in SQL date filters.
    """
    if not isinstance(preset, str) or preset not in _SUPPORTED_PERIODS:
        raise ValueError(
            "preset must be one of: " + ", ".join(sorted(_SUPPORTED_PERIODS))
        )

    local_now = _as_local_datetime(now) if now is not None else datetime.now(_LOCAL_TIMEZONE)
    if preset == "last_24_hours":
        start_local = local_now - timedelta(hours=24)
        end_local = local_now
        label = "Last 24 hours"
    else:
        today = local_now.date()
        if preset == "today":
            start_day, end_day = today, today + timedelta(days=1)
            label = "Today"
        elif preset == "yesterday":
            start_day, end_day = today - timedelta(days=1), today
            label = "Yesterday"
        elif preset == "last_7_days":
            start_day, end_day = today - timedelta(days=6), today + timedelta(days=1)
            label = "Last 7 days"
        else:
            start_day, end_day = today - timedelta(days=29), today + timedelta(days=1)
            label = "Last 30 days"
        start_local = datetime.combine(start_day, time.min, tzinfo=_LOCAL_TIMEZONE)
        end_local = datetime.combine(end_day, time.min, tzinfo=_LOCAL_TIMEZONE)

    return PeriodBounds(
        start_at_utc=_utc_text(start_local),
        end_at_utc=_utc_text(end_local),
        label=label,
    )


def get_custom_period_bounds(start_date: date | str, end_date: date | str) -> PeriodBounds:
    """Return an inclusive calendar-date range converted from local time to UTC."""
    first = _parse_date(start_date, "start_date")
    last = _parse_date(end_date, "end_date")
    if first > last:
        raise ValueError("start_date must be on or before end_date")
    start_local = datetime.combine(first, time.min, tzinfo=_LOCAL_TIMEZONE)
    end_local = datetime.combine(last + timedelta(days=1), time.min, tzinfo=_LOCAL_TIMEZONE)
    return PeriodBounds(
        start_at_utc=_utc_text(start_local),
        end_at_utc=_utc_text(end_local),
        label=f"{first.isoformat()} to {last.isoformat()}",
    )


# ---------------------------------------------------------------------------
# Owner Sales History
# ---------------------------------------------------------------------------


def get_sales_history(
    conn: sqlite3.Connection,
    session_id: int,
    *,
    period: PeriodBounds | None = None,
    start_date: date | str | None = None,
    end_date: date | str | None = None,
    cashier_id: int | None = None,
    receipt_search: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> SalesHistoryPage:
    """Return paginated sales history. Owner-only; no live-activity view.

    Supply either ``period`` or both ``start_date`` and ``end_date``. Date
    filters are inclusive calendar dates in Africa/Algiers. Results are
    ordered newest first. The list has no status field/column.
    """
    _require_permission(conn, session_id, "SALES_HISTORY")
    start_at, end_at = _resolve_optional_bounds(period, start_date, end_date)
    _validate_pagination(limit, offset)

    clauses: list[str] = []
    parameters: list[object] = []
    if start_at is not None:
        clauses.append("s.sold_at >= ?")
        parameters.append(start_at)
    if end_at is not None:
        clauses.append("s.sold_at < ?")
        parameters.append(end_at)
    if cashier_id is not None:
        _positive_integer(cashier_id, "cashier_id")
        clauses.append("s.user_id = ?")
        parameters.append(cashier_id)
    if receipt_search is not None:
        receipt_search = _required_text(
            receipt_search, "receipt_search", _MAX_RECEIPT_SEARCH_LENGTH
        )
        clauses.append("s.receipt_number LIKE ?")
        parameters.append(f"%{receipt_search}%")

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    total_count = int(
        conn.execute(
            f"""SELECT COUNT(*) FROM sales s
                JOIN users u ON u.user_id = s.user_id {where}""",
            parameters,
        ).fetchone()[0]
    )
    rows = conn.execute(
        f"""SELECT s.sale_id, s.receipt_number, s.sold_at, s.user_id,
                   u.display_name, s.total_centi,
                   (SELECT COUNT(*) FROM sale_items si WHERE si.sale_id = s.sale_id)
            FROM sales s
            JOIN users u ON u.user_id = s.user_id
            {where}
            ORDER BY s.sold_at DESC, s.sale_id DESC
            LIMIT ? OFFSET ?""",
        (*parameters, limit, offset),
    ).fetchall()
    entries = tuple(
        SalesHistoryEntry(
            sale_id=int(row[0]),
            receipt_number=str(row[1]),
            sold_at=str(row[2]),
            cashier_id=int(row[3]),
            cashier_name=str(row[4]),
            total_da=_centi_to_da(int(row[5])),
            item_count=int(row[6]),
        )
        for row in rows
    )
    return SalesHistoryPage(entries, total_count, limit, offset)


def get_sale_details(
    conn: sqlite3.Connection,
    session_id: int,
    sale_id: int,
) -> SaleDetails:
    """Return one receipt, its product lines and all linked refunds. Owner-only."""
    _require_permission(conn, session_id, "SALES_HISTORY")
    _positive_integer(sale_id, "sale_id")

    row = conn.execute(
        """SELECT s.sale_id, s.receipt_number, s.sold_at, s.user_id,
                  u.display_name, s.total_centi, s.amount_received_centi,
                  s.change_centi,
                  (SELECT COUNT(*) FROM sale_items si WHERE si.sale_id = s.sale_id)
           FROM sales s JOIN users u ON u.user_id = s.user_id
           WHERE s.sale_id = ?""",
        (sale_id,),
    ).fetchone()
    if row is None:
        raise SaleNotFoundError(f"Sale {sale_id} was not found")

    sale_entry = SalesHistoryEntry(
        sale_id=int(row[0]),
        receipt_number=str(row[1]),
        sold_at=str(row[2]),
        cashier_id=int(row[3]),
        cashier_name=str(row[4]),
        total_da=_centi_to_da(int(row[5])),
        item_count=int(row[8]),
    )

    item_rows = conn.execute(
        """SELECT sale_item_id, product_id, product_name_snapshot, unit_snapshot,
                  quantity_base, selling_price_centi_per_unit,
                  purchase_cost_centi_per_unit, line_total_centi, line_cost_centi
           FROM sale_items WHERE sale_id = ? ORDER BY sale_item_id""",
        (sale_id,),
    ).fetchall()
    items = tuple(
        SaleItemDetail(
            sale_item_id=int(item[0]),
            product_id=int(item[1]),
            product_name=str(item[2]),
            unit=str(item[3]),
            quantity=_base_to_quantity(int(item[4]), str(item[3])),
            selling_price_da=_centi_to_da(int(item[5])),
            purchase_cost_da=_centi_to_da(int(item[6])),
            line_total_da=_centi_to_da(int(item[7])),
            line_cost_da=_centi_to_da(int(item[8])),
        )
        for item in item_rows
    )

    refund_rows = conn.execute(
        """SELECT r.refund_id, r.refunded_at, u.display_name, r.total_refund_centi
           FROM refunds r JOIN users u ON u.user_id = r.user_id
           WHERE r.original_sale_id = ?
           ORDER BY r.refunded_at, r.refund_id""",
        (sale_id,),
    ).fetchall()
    refunds: list[RefundDetail] = []
    for refund in refund_rows:
        refund_id = int(refund[0])
        refund_item_rows = conn.execute(
            """SELECT si.product_name_snapshot, si.unit_snapshot,
                      ri.quantity_base, ri.sale_item_id,
                      ri.refund_amount_centi, ri.cost_reversed_centi
               FROM refund_items ri
               JOIN sale_items si ON si.sale_item_id = ri.sale_item_id
               WHERE ri.refund_id = ? ORDER BY ri.refund_item_id""",
            (refund_id,),
        ).fetchall()
        refund_items = tuple(
            RefundItemDetail(
                sale_item_id=int(item[3]),
                product_name=str(item[0]),
                unit=str(item[1]),
                quantity=_base_to_quantity(int(item[2]), str(item[1])),
                refund_amount_da=_centi_to_da(int(item[4])),
                cost_reversed_da=_centi_to_da(int(item[5])),
            )
            for item in refund_item_rows
        )
        refunds.append(
            RefundDetail(
                refund_id=refund_id,
                refunded_at=str(refund[1]),
                cashier_name=str(refund[2]),
                total_refund_da=_centi_to_da(int(refund[3])),
                items=refund_items,
            )
        )

    return SaleDetails(
        sale=sale_entry,
        amount_received_da=_centi_to_da(int(row[6])),
        change_da=_centi_to_da(int(row[7])),
        items=items,
        refunds=tuple(refunds),
    )


# ---------------------------------------------------------------------------
# Gross profit
# ---------------------------------------------------------------------------


def calculate_profit(
    conn: sqlite3.Connection,
    session_id: int,
    *,
    period: PeriodBounds | None = None,
    start_date: date | str | None = None,
    end_date: date | str | None = None,
) -> ProfitSummary:
    """Calculate Owner-only gross profit from sales/refund history.

    Sales are counted by ``sales.sold_at`` and refunds by ``refunds.refunded_at``.
    The original purchase-cost snapshots are used; later product price changes
    cannot rewrite historical costs. Operating expenses are not included.
    """
    _require_permission(conn, session_id, "PROFIT")
    start_at, end_at = _resolve_required_bounds(period, start_date, end_date)

    sales_row = conn.execute(
        """SELECT COALESCE(SUM(total_centi), 0), COUNT(*)
           FROM sales WHERE sold_at >= ? AND sold_at < ?""",
        (start_at, end_at),
    ).fetchone()
    sales_cost = conn.execute(
        """SELECT COALESCE(SUM(si.line_cost_centi), 0)
           FROM sale_items si JOIN sales s ON s.sale_id = si.sale_id
           WHERE s.sold_at >= ? AND s.sold_at < ?""",
        (start_at, end_at),
    ).fetchone()[0]

    refunds_row = conn.execute(
        """SELECT COALESCE(SUM(total_refund_centi), 0), COUNT(*)
           FROM refunds WHERE refunded_at >= ? AND refunded_at < ?""",
        (start_at, end_at),
    ).fetchone()
    reversed_cost = conn.execute(
        """SELECT COALESCE(SUM(ri.cost_reversed_centi), 0)
           FROM refund_items ri JOIN refunds r ON r.refund_id = ri.refund_id
           WHERE r.refunded_at >= ? AND r.refunded_at < ?""",
        (start_at, end_at),
    ).fetchone()[0]

    sales_revenue_centi = int(sales_row[0])
    sales_count = int(sales_row[1])
    refunds_centi = int(refunds_row[0])
    refunds_count = int(refunds_row[1])
    cost_centi = int(sales_cost)
    reversed_centi = int(reversed_cost)
    net_revenue_centi = sales_revenue_centi - refunds_centi
    net_cost_centi = cost_centi - reversed_centi
    gross_profit_centi = net_revenue_centi - net_cost_centi

    return ProfitSummary(
        start_at_utc=start_at,
        end_at_utc=end_at,
        sales_count=sales_count,
        refunds_count=refunds_count,
        sales_revenue_da=_centi_to_da(sales_revenue_centi),
        refunds_da=_centi_to_da(refunds_centi),
        net_sales_revenue_da=_centi_to_da(net_revenue_centi),
        cost_of_goods_sold_da=_centi_to_da(cost_centi),
        cost_reversed_da=_centi_to_da(reversed_centi),
        net_cost_of_goods_sold_da=_centi_to_da(net_cost_centi),
        gross_profit_da=_centi_to_da(gross_profit_centi),
    )


# ---------------------------------------------------------------------------
# Inventory report (Owner and Cashier)
# ---------------------------------------------------------------------------


def get_inventory_report(
    conn: sqlite3.Connection,
    session_id: int,
) -> InventoryReport:
    """Build current inventory data for either role without opening Stock tab.

    The exported purchase price is the latest purchase price, not the weighted
    average cost. The report intentionally has no separate Unit column.
    """
    _require_permission(conn, session_id, "INVENTORY_EXPORT")
    generated_at = db.utc_now()
    rows = conn.execute(
        """SELECT name, unit, quantity_base, latest_purchase_price_centi
           FROM products WHERE is_active = 1
           ORDER BY name COLLATE NOCASE, product_id"""
    ).fetchall()
    report_rows = tuple(
        InventoryReportRow(
            product_name=str(row[0]),
            unit=str(row[1]),
            quantity=_base_to_quantity(int(row[2]), str(row[1])),
            latest_purchase_price_da=_centi_to_da(int(row[3])),
        )
        for row in rows
    )
    return InventoryReport(generated_at_utc=generated_at, rows=report_rows)


def export_inventory_report(
    conn: sqlite3.Connection,
    session_id: int,
    destination: str | Path,
    *,
    file_format: str = "csv",
    overwrite: bool = False,
) -> Path:
    """Save the inventory report locally as CSV or PDF for either role.

    Email/Telegram delivery is intentionally not implemented here; it remains
    a later integration decision. By default an existing file is not replaced.
    PDF export uses PySide6, which is already the desktop application's GUI
    dependency; it is imported only when a PDF is requested.
    """
    if not isinstance(file_format, str) or file_format.lower() not in {"csv", "pdf"}:
        raise ValueError("file_format must be 'csv' or 'pdf'")
    normalized_format = file_format.lower()
    if not isinstance(destination, (str, Path)) or not str(destination).strip():
        raise ValueError("destination cannot be empty")
    target = Path(destination).expanduser().with_suffix(f".{normalized_format}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and not overwrite:
        raise FileExistsError(target)

    report = get_inventory_report(conn, session_id)
    handle, temporary_name = tempfile.mkstemp(
        prefix=f".{target.stem}_", suffix=f".partial.{normalized_format}",
        dir=target.parent,
    )
    os.close(handle)
    temporary = Path(temporary_name)
    try:
        if normalized_format == "csv":
            _write_inventory_csv(report, temporary)
        else:
            _write_inventory_pdf(report, temporary)
        if target.exists() and not overwrite:
            raise FileExistsError(target)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def _write_inventory_csv(report: InventoryReport, path: Path) -> None:
    """Write an Excel-friendly UTF-8 CSV inventory report."""
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([
            "Export date/time (Africa/Algiers)",
            _display_local_timestamp(report.generated_at_utc),
        ])
        writer.writerow([])
        writer.writerow(["Product name", "Quantity", "Purchase price"])
        for row in report.rows:
            writer.writerow(
                [row.product_name, row.quantity_text, row.purchase_price_text]
            )


def _write_inventory_pdf(report: InventoryReport, path: Path) -> None:
    """Write a simple paginated PDF table using the application's PySide6 Qt."""
    try:
        from PySide6.QtCore import QMarginsF, Qt
        from PySide6.QtGui import QFont, QPageLayout, QPageSize, QPainter, QPdfWriter
    except ImportError as error:
        raise ReportsError("PDF export requires PySide6 to be installed") from error

    writer = QPdfWriter(str(path))
    writer.setResolution(96)
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(14, 14, 14, 14), QPageLayout.Unit.Millimeter)
    painter = QPainter()
    if not painter.begin(writer):
        raise ReportsError("Could not start PDF writer")

    try:
        page_width = writer.width()
        page_height = writer.height()
        left = 55
        right = page_width - 55
        top = 65
        bottom = page_height - 55
        row_height = 28
        name_x = left
        quantity_x = left + int((right - left) * 0.62)
        price_x = left + int((right - left) * 0.77)

        title_font = QFont("Arial", 16)
        header_font = QFont("Arial", 10)
        body_font = QFont("Arial", 9)

        def draw_page_header() -> int:
            painter.setFont(title_font)
            painter.drawText(left, top, "Offline Store Manager - Inventory Report")
            painter.setFont(body_font)
            painter.drawText(
                left, top + 25,
                f"Exported (Africa/Algiers): {_display_local_timestamp(report.generated_at_utc)}",
            )
            y = top + 65
            painter.setFont(header_font)
            painter.drawText(name_x, y, "Product name")
            painter.drawText(quantity_x, y, "Quantity")
            painter.drawText(price_x, y, "Purchase price")
            painter.drawLine(left, y + 8, right, y + 8)
            return y + 35

        y = draw_page_header()
        painter.setFont(body_font)
        for row in report.rows:
            if y + row_height > bottom:
                writer.newPage()
                y = draw_page_header()
                painter.setFont(body_font)
            painter.drawText(name_x, y, row.product_name)
            painter.drawText(quantity_x, y, row.quantity_text)
            painter.drawText(price_x, y, row.purchase_price_text)
            y += row_height
    finally:
        painter.end()


# ---------------------------------------------------------------------------
# Internal validation and conversion helpers
# ---------------------------------------------------------------------------


def _require_permission(
    conn: sqlite3.Connection,
    session_id: int,
    permission: str,
) -> auth.AuthenticatedSession:
    try:
        current = auth.get_current_session(conn, session_id)
    except auth.SessionNotActiveError as error:
        raise auth.AuthorizationError("An active login session is required") from error
    if not auth.has_permission(conn, session_id, permission):
        raise auth.AuthorizationError(f"Permission required: {permission}")
    return current


def _resolve_optional_bounds(
    period: PeriodBounds | None,
    start_date: date | str | None,
    end_date: date | str | None,
) -> tuple[str | None, str | None]:
    if period is not None and (start_date is not None or end_date is not None):
        raise ValueError("Supply either period or start_date/end_date, not both")
    if period is not None:
        return _validate_period(period)
    if start_date is None and end_date is None:
        return None, None
    if start_date is None or end_date is None:
        raise ValueError("start_date and end_date must be supplied together")
    bounds = get_custom_period_bounds(start_date, end_date)
    return bounds.start_at_utc, bounds.end_at_utc


def _resolve_required_bounds(
    period: PeriodBounds | None,
    start_date: date | str | None,
    end_date: date | str | None,
) -> tuple[str, str]:
    start, end = _resolve_optional_bounds(period, start_date, end_date)
    if start is None or end is None:
        raise ValueError("Provide a period or both start_date and end_date")
    return start, end


def _validate_period(period: PeriodBounds) -> tuple[str, str]:
    if not isinstance(period, PeriodBounds):
        raise ValueError("period must be a PeriodBounds value")
    start = _normalize_utc_timestamp(period.start_at_utc, "period start")
    end = _normalize_utc_timestamp(period.end_at_utc, "period end")
    if start >= end:
        raise ValueError("period start must be before period end")
    return start, end


def _parse_date(value: date | str, field: str) -> date:
    if isinstance(value, datetime):
        raise ValueError(f"{field} must be a calendar date, not a datetime")
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a date or YYYY-MM-DD string")
    try:
        return date.fromisoformat(value.strip())
    except ValueError as error:
        raise ValueError(f"{field} must use YYYY-MM-DD format") from error


def _as_local_datetime(value: datetime) -> datetime:
    if not isinstance(value, datetime):
        raise ValueError("now must be a datetime")
    if value.tzinfo is None:
        return value.replace(tzinfo=_LOCAL_TIMEZONE)
    return value.astimezone(_LOCAL_TIMEZONE)


def _utc_text(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _normalize_utc_timestamp(value: str, field: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a UTC timestamp string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{field} must be an ISO-8601 timestamp") from error
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must include a timezone")
    return _utc_text(parsed)


def _validate_pagination(limit: int, offset: int) -> None:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= _MAX_PAGE_SIZE:
        raise ValueError(f"limit must be an integer between 1 and {_MAX_PAGE_SIZE}")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("offset must be a non-negative integer")


def _positive_integer(value: int, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _required_text(value: str, field: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text")
    result = value.strip()
    if not result:
        raise ValueError(f"{field} cannot be empty")
    if len(result) > maximum:
        raise ValueError(f"{field} cannot exceed {maximum} characters")
    return result


def _base_to_quantity(value: int, unit: str) -> Decimal:
    return Decimal(value) / Decimal(1000) if unit == "KG" else Decimal(value)


def _centi_to_da(value: int) -> Decimal:
    return Decimal(value) / Decimal(100)


def _format_quantity(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _format_money(value: Decimal) -> str:
    return f"{value:.2f}"


def _display_local_timestamp(value: str) -> str:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.astimezone(_LOCAL_TIMEZONE).strftime("%Y-%m-%d %H:%M:%S")
