"""Checkout, receipt lookup and refunds for Offline Store Manager.

This module contains sales business logic only. It has no GUI or printer
integration. Quantities are supplied in KG or PIECE; prices and monetary
amounts are supplied in DA. The database stores quantities in grams/pieces
and money in integer centimes.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Iterable

from . import auth, database as db


_MAX_RECEIPT_LENGTH = 80
_MAX_SEARCH_LENGTH = 150
_MAX_QUANTITY_BASE = 9_000_000_000_000_000
_MAX_MONEY_CENTI = 9_000_000_000_000_000


class SalesError(Exception):
    """Base class for checkout and refund errors."""


class ProductUnavailableError(SalesError):
    """A product does not exist, is archived or cannot be sold."""


class InsufficientStockError(SalesError):
    """Requested sale quantity exceeds available stock."""


class InvalidPaymentError(SalesError):
    """Cash received is less than the sale total or otherwise invalid."""


class SaleNotFoundError(SalesError):
    """The requested receipt does not exist."""


class SaleItemNotFoundError(SalesError):
    """A requested original sale item does not belong to the receipt."""


class RefundLimitError(SalesError):
    """The requested refund exceeds the remaining refundable quantity."""


@dataclass(frozen=True)
class SaleItemRequest:
    """One product and quantity requested at checkout."""

    product_id: int
    quantity: int | float | str | Decimal


@dataclass(frozen=True)
class RefundItemRequest:
    """A quantity to return from one original sale line."""

    sale_item_id: int
    quantity: int | float | str | Decimal


@dataclass(frozen=True)
class SellableProduct:
    """Product data safe for the Cashier's product search in Caisse.

    Deliberately excludes available stock quantity. The Cashier sees quantities
    only through the low-stock Warnings result provided by inventory.py.
    """

    product_id: int
    name: str
    barcode: str | None
    unit: str
    selling_price_da: Decimal


@dataclass(frozen=True)
class SalePreviewLine:
    """A cashier-safe line preview returned before committing checkout."""

    product_id: int
    product_name: str
    unit: str
    quantity: Decimal
    selling_price_da: Decimal
    line_total_da: Decimal


@dataclass(frozen=True)
class SalePreview:
    """Non-persistent checkout quote; stock is never included."""

    items: tuple[SalePreviewLine, ...]
    total_da: Decimal


@dataclass(frozen=True)
class SaleLine:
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
class SaleReceipt:
    sale_id: int
    receipt_number: str
    cashier_id: int
    sold_at: str
    total_da: Decimal
    amount_received_da: Decimal
    change_da: Decimal
    items: tuple[SaleLine, ...]


@dataclass(frozen=True)
class RefundableSaleLine:
    sale_item_id: int
    product_id: int
    product_name: str
    unit: str
    sold_quantity: Decimal
    refunded_quantity: Decimal
    remaining_quantity: Decimal
    selling_price_da: Decimal
    original_line_total_da: Decimal
    remaining_refundable_amount_da: Decimal


@dataclass(frozen=True)
class RefundableSale:
    sale_id: int
    receipt_number: str
    sold_at: str
    total_da: Decimal
    items: tuple[RefundableSaleLine, ...]


@dataclass(frozen=True)
class RefundLine:
    refund_item_id: int
    sale_item_id: int
    product_id: int
    product_name: str
    unit: str
    quantity: Decimal
    refund_amount_da: Decimal
    cost_reversed_da: Decimal


@dataclass(frozen=True)
class RefundReceipt:
    refund_id: int
    original_sale_id: int
    receipt_number: str
    refunded_at: str
    total_refunded_da: Decimal
    items: tuple[RefundLine, ...]


def search_sellable_products(
    conn: sqlite3.Connection,
    session_id: int,
    search: str,
    *,
    limit: int = 50,
) -> list[SellableProduct]:
    """Search active products for Caisse without exposing stock quantities.

    Search matches product names (partial, case-insensitive) or exact barcodes.
    The returned object intentionally contains no quantity or purchase price.
    """
    _require_permission(conn, session_id, "CAISSE")
    term = _required_text(search, "search", _MAX_SEARCH_LENGTH)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise ValueError("limit must be an integer between 1 and 100")

    rows = conn.execute(
        """SELECT product_id, name, barcode, unit, selling_price_centi
           FROM products
           WHERE is_active = 1
             AND (name LIKE ? COLLATE NOCASE OR barcode = ?)
           ORDER BY name COLLATE NOCASE, product_id
           LIMIT ?""",
        (f"%{term}%", term, limit),
    ).fetchall()
    return [
        SellableProduct(
            product_id=int(row[0]),
            name=str(row[1]),
            barcode=row[2],
            unit=str(row[3]),
            selling_price_da=_centi_to_da(int(row[4])),
        )
        for row in rows
    ]


def preview_sale(
    conn: sqlite3.Connection,
    session_id: int,
    items: Iterable[SaleItemRequest],
) -> SalePreview:
    """Validate a pending bill and return authoritative rounded line totals.

    This operation does not write to the database. The UI uses it to display
    totals before checkout. ``complete_sale`` repeats all checks inside its
    write transaction, so a stale preview can never authorize a sale.
    Available stock is deliberately never returned or included in errors.
    """
    requests = _normalize_sale_requests(items)
    _require_permission(conn, session_id, "CAISSE")

    preview_lines: list[SalePreviewLine] = []
    total_centi = 0
    for product_id, requested_quantity in requests:
        row = conn.execute(
            """SELECT name, unit, quantity_base, selling_price_centi, is_active
               FROM products WHERE product_id = ?""",
            (product_id,),
        ).fetchone()
        if row is None or row[4] != 1:
            raise ProductUnavailableError("One or more products are unavailable")

        name, unit, available_base, selling_price, _ = row
        unit = str(unit)
        quantity_base = _quantity_to_base(
            requested_quantity, unit, "sale quantity"
        )
        if quantity_base <= 0:
            raise ValueError("sale quantity must be greater than zero")
        if quantity_base > int(available_base):
            raise InsufficientStockError("Requested quantity is unavailable")

        line_total_centi = _line_amount_centi(
            quantity_base, int(selling_price), unit
        )
        total_centi += line_total_centi
        if total_centi > _MAX_MONEY_CENTI:
            raise ValueError("sale total is too large")

        preview_lines.append(
            SalePreviewLine(
                product_id=product_id,
                product_name=str(name),
                unit=unit,
                quantity=_base_to_quantity(quantity_base, unit),
                selling_price_da=_centi_to_da(int(selling_price)),
                line_total_da=_centi_to_da(line_total_centi),
            )
        )

    return SalePreview(
        items=tuple(preview_lines),
        total_da=_centi_to_da(total_centi),
    )


def complete_sale(
    conn: sqlite3.Connection,
    session_id: int,
    items: Iterable[SaleItemRequest],
    amount_received_da: int | float | str | Decimal,
) -> SaleReceipt:
    """Commit a cash sale and decrease stock atomically.

    ``items`` may contain the same product more than once; duplicate product
    requests are combined. The sale is committed before this function returns.
    Receipt printing must be attempted by the caller only after it returns.
    A printer failure must never roll back a committed sale.
    """
    requests = _normalize_sale_requests(items)
    amount_received_centi = _money_to_centi(amount_received_da, "amount received")
    now = db.utc_now()

    with db.transaction(conn):
        current = _require_permission(conn, session_id, "CAISSE")
        prepared: list[dict[str, object]] = []
        total_centi = 0

        for product_id, requested_quantity in requests:
            row = conn.execute(
                """SELECT name, unit, quantity_base, selling_price_centi,
                          average_purchase_cost_centi, is_active
                   FROM products WHERE product_id = ?""",
                (product_id,),
            ).fetchone()
            if row is None or row[5] != 1:
                raise ProductUnavailableError(f"Product {product_id} is unavailable")

            name, unit, available_base, selling_price, purchase_cost, _ = row
            quantity_base = _quantity_to_base(requested_quantity, str(unit), "sale quantity")
            if quantity_base <= 0:
                raise ValueError("sale quantity must be greater than zero")
            if quantity_base > int(available_base):
                raise InsufficientStockError(
                    f"Insufficient stock for {name}: requested "
                    f"{_base_to_quantity(quantity_base, str(unit))} {unit}, available "
                    f"{_base_to_quantity(int(available_base), str(unit))} {unit}"
                )

            line_total = _line_amount_centi(quantity_base, int(selling_price), str(unit))
            line_cost = _line_amount_centi(quantity_base, int(purchase_cost), str(unit))
            total_centi += line_total
            if total_centi > _MAX_MONEY_CENTI:
                raise ValueError("sale total is too large")

            prepared.append(
                {
                    "product_id": product_id,
                    "name": str(name),
                    "unit": str(unit),
                    "quantity_base": quantity_base,
                    "available_base": int(available_base),
                    "selling_price": int(selling_price),
                    "purchase_cost": int(purchase_cost),
                    "line_total": line_total,
                    "line_cost": line_cost,
                }
            )

        if amount_received_centi < total_centi:
            raise InvalidPaymentError(
                f"Amount received ({_centi_to_da(amount_received_centi)} DA) "
                f"is less than the sale total ({_centi_to_da(total_centi)} DA)"
            )
        change_centi = amount_received_centi - total_centi
        if change_centi > _MAX_MONEY_CENTI:
            raise ValueError("change amount is too large")

        # Insert a temporary unique value to obtain the database ID, then set
        # a readable receipt number derived from the UTC date and sale ID.
        temporary_receipt = f"TEMP-{uuid.uuid4().hex}"
        sale_cursor = conn.execute(
            """INSERT INTO sales
               (receipt_number, user_id, session_id, sold_at, total_centi,
                amount_received_centi, change_centi)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                temporary_receipt,
                current.user_id,
                current.session_id,
                now,
                total_centi,
                amount_received_centi,
                change_centi,
            ),
        )
        sale_id = int(sale_cursor.lastrowid)
        receipt_number = f"{now[:10].replace('-', '')}-{sale_id:08d}"
        conn.execute(
            "UPDATE sales SET receipt_number = ? WHERE sale_id = ?",
            (receipt_number, sale_id),
        )

        sale_lines: list[SaleLine] = []
        for line in prepared:
            product_id = int(line["product_id"])
            unit = str(line["unit"])
            quantity_base = int(line["quantity_base"])
            old_quantity = int(line["available_base"])
            new_quantity = old_quantity - quantity_base

            item_cursor = conn.execute(
                """INSERT INTO sale_items
                   (sale_id, product_id, product_name_snapshot, unit_snapshot,
                    quantity_base, selling_price_centi_per_unit,
                    purchase_cost_centi_per_unit, line_total_centi, line_cost_centi)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    sale_id,
                    product_id,
                    str(line["name"]),
                    unit,
                    quantity_base,
                    int(line["selling_price"]),
                    int(line["purchase_cost"]),
                    int(line["line_total"]),
                    int(line["line_cost"]),
                ),
            )
            sale_item_id = int(item_cursor.lastrowid)

            update = conn.execute(
                """UPDATE products SET quantity_base = ?, updated_at = ?
                   WHERE product_id = ? AND quantity_base = ? AND is_active = 1""",
                (new_quantity, now, product_id, old_quantity),
            )
            if update.rowcount != 1:
                raise InsufficientStockError("Stock changed while completing the sale")

            conn.execute(
                """INSERT INTO stock_movements
                   (product_id, movement_type, quantity_before_base,
                    quantity_change_base, quantity_after_base, user_id,
                    sale_item_id, created_at)
                   VALUES (?, 'SALE', ?, ?, ?, ?, ?, ?)""",
                (
                    product_id,
                    old_quantity,
                    -quantity_base,
                    new_quantity,
                    current.user_id,
                    sale_item_id,
                    now,
                ),
            )

            sale_lines.append(
                SaleLine(
                    sale_item_id=sale_item_id,
                    product_id=product_id,
                    product_name=str(line["name"]),
                    unit=unit,
                    quantity=_base_to_quantity(quantity_base, unit),
                    selling_price_da=_centi_to_da(int(line["selling_price"])),
                    purchase_cost_da=_centi_to_da(int(line["purchase_cost"])),
                    line_total_da=_centi_to_da(int(line["line_total"])),
                    line_cost_da=_centi_to_da(int(line["line_cost"])),
                )
            )

        _write_audit(
            conn,
            current.user_id,
            "SALE_COMPLETED",
            "SALE",
            sale_id,
            {
                "receipt_number": receipt_number,
                "item_count": len(sale_lines),
                "total_centi": total_centi,
            },
            now,
        )

    return SaleReceipt(
        sale_id=sale_id,
        receipt_number=receipt_number,
        cashier_id=current.user_id,
        sold_at=now,
        total_da=_centi_to_da(total_centi),
        amount_received_da=_centi_to_da(amount_received_centi),
        change_da=_centi_to_da(change_centi),
        items=tuple(sale_lines),
    )


def get_sale_for_refund(
    conn: sqlite3.Connection,
    session_id: int,
    receipt_number: str,
) -> RefundableSale:
    """Find an original receipt and show each line's remaining refundable qty.

    This operation is available to Owner and Cashier through PROCESS_REFUND.
    It is a focused receipt lookup, not general Sales History access.
    """
    _require_permission(conn, session_id, "PROCESS_REFUND")
    receipt = _required_text(receipt_number, "receipt number", _MAX_RECEIPT_LENGTH)
    sale = conn.execute(
        """SELECT sale_id, receipt_number, sold_at, total_centi
           FROM sales WHERE receipt_number = ?""",
        (receipt,),
    ).fetchone()
    if sale is None:
        raise SaleNotFoundError("Receipt not found")

    rows = conn.execute(
        """SELECT si.sale_item_id, si.product_id, si.product_name_snapshot,
                  si.unit_snapshot, si.quantity_base,
                  si.selling_price_centi_per_unit, si.line_total_centi,
                  COALESCE(SUM(ri.quantity_base), 0),
                  COALESCE(SUM(ri.refund_amount_centi), 0)
           FROM sale_items si
           LEFT JOIN refund_items ri ON ri.sale_item_id = si.sale_item_id
           WHERE si.sale_id = ?
           GROUP BY si.sale_item_id
           ORDER BY si.sale_item_id""",
        (int(sale[0]),),
    ).fetchall()

    sale_lines = []
    for row in rows:
        unit = str(row[3])
        sold_base = int(row[4])
        refunded_base = int(row[7])
        remaining_base = sold_base - refunded_base
        sale_lines.append(
            RefundableSaleLine(
                sale_item_id=int(row[0]),
                product_id=int(row[1]),
                product_name=str(row[2]),
                unit=unit,
                sold_quantity=_base_to_quantity(sold_base, unit),
                refunded_quantity=_base_to_quantity(refunded_base, unit),
                remaining_quantity=_base_to_quantity(remaining_base, unit),
                selling_price_da=_centi_to_da(int(row[5])),
                original_line_total_da=_centi_to_da(int(row[6])),
                remaining_refundable_amount_da=_centi_to_da(
                    max(0, int(row[6]) - int(row[8]))
                ),
            )
        )
    return RefundableSale(
        sale_id=int(sale[0]),
        receipt_number=str(sale[1]),
        sold_at=str(sale[2]),
        total_da=_centi_to_da(int(sale[3])),
        items=tuple(sale_lines),
    )


def preview_refund_total(
    sale: RefundableSale,
    items: Iterable[RefundItemRequest],
) -> Decimal:
    """Return the exact refund total for selected lines without writing data.

    ``sale`` must be obtained through ``get_sale_for_refund``. The operation
    uses the original selling-price snapshots and remaining refundable amount.
    ``process_refund`` validates everything again inside its transaction.
    """
    requests = _normalize_refund_requests(items)
    lines_by_id = {line.sale_item_id: line for line in sale.items}
    total_centi = 0

    for sale_item_id, requested_quantity in requests:
        line = lines_by_id.get(sale_item_id)
        if line is None:
            raise SaleItemNotFoundError(
                f"Sale item {sale_item_id} does not belong to this receipt"
            )

        requested_base = _quantity_to_base(
            requested_quantity, line.unit, "refund quantity"
        )
        remaining_base = _quantity_to_base(
            line.remaining_quantity, line.unit, "remaining refundable quantity"
        )
        if requested_base <= 0:
            raise ValueError("refund quantity must be greater than zero")
        if requested_base > remaining_base:
            raise RefundLimitError("Requested quantity exceeds the refundable quantity")

        remaining_amount_centi = _money_to_centi(
            line.remaining_refundable_amount_da, "remaining refundable amount"
        )
        selling_price_centi = _money_to_centi(
            line.selling_price_da, "original selling price"
        )
        if requested_base == remaining_base:
            line_refund_centi = remaining_amount_centi
        else:
            line_refund_centi = min(
                remaining_amount_centi,
                _line_amount_centi(requested_base, selling_price_centi, line.unit),
            )
        total_centi += line_refund_centi

    return _centi_to_da(total_centi)


def process_refund(
    conn: sqlite3.Connection,
    session_id: int,
    receipt_number: str,
    items: Iterable[RefundItemRequest],
) -> RefundReceipt:
    """Process a full or partial refund against an original receipt.

    The original selling-price and purchase-cost snapshots are used. Returned
    quantities are restored to stock, and weighted-average cost is adjusted
    using the original sale-line cost basis. All changes are atomic.
    """
    receipt = _required_text(receipt_number, "receipt number", _MAX_RECEIPT_LENGTH)
    requests = _normalize_refund_requests(items)
    now = db.utc_now()

    with db.transaction(conn):
        current = _require_permission(conn, session_id, "PROCESS_REFUND")
        sale = conn.execute(
            """SELECT sale_id FROM sales WHERE receipt_number = ?""",
            (receipt,),
        ).fetchone()
        if sale is None:
            raise SaleNotFoundError("Receipt not found")
        sale_id = int(sale[0])

        prepared: list[dict[str, object]] = []
        total_refund_centi = 0
        for sale_item_id, requested_quantity in requests:
            row = conn.execute(
                """SELECT si.product_id, si.product_name_snapshot, si.unit_snapshot,
                          si.quantity_base, si.selling_price_centi_per_unit,
                          si.purchase_cost_centi_per_unit, si.line_total_centi,
                          si.line_cost_centi, p.quantity_base,
                          p.average_purchase_cost_centi
                   FROM sale_items si
                   JOIN products p ON p.product_id = si.product_id
                   WHERE si.sale_item_id = ? AND si.sale_id = ?""",
                (sale_item_id, sale_id),
            ).fetchone()
            if row is None:
                raise SaleItemNotFoundError(
                    f"Sale item {sale_item_id} does not belong to receipt {receipt}"
                )

            (
                product_id,
                product_name,
                unit,
                sold_base,
                original_selling_price,
                original_purchase_cost,
                original_line_total,
                original_line_cost,
                current_quantity,
                current_average_cost,
            ) = row
            unit = str(unit)
            requested_base = _quantity_to_base(requested_quantity, unit, "refund quantity")
            if requested_base <= 0:
                raise ValueError("refund quantity must be greater than zero")

            refunded = conn.execute(
                """SELECT COALESCE(SUM(quantity_base), 0),
                          COALESCE(SUM(refund_amount_centi), 0),
                          COALESCE(SUM(cost_reversed_centi), 0)
                   FROM refund_items WHERE sale_item_id = ?""",
                (sale_item_id,),
            ).fetchone()
            already_refunded_base, already_refunded_amount, already_reversed_cost = map(int, refunded)
            remaining_base = int(sold_base) - already_refunded_base
            if requested_base > remaining_base:
                raise RefundLimitError(
                    f"Cannot refund {_base_to_quantity(requested_base, unit)} {unit}; "
                    f"only {_base_to_quantity(remaining_base, unit)} {unit} remains refundable"
                )

            remaining_amount = int(original_line_total) - already_refunded_amount
            remaining_cost = int(original_line_cost) - already_reversed_cost
            if requested_base == remaining_base:
                refund_amount = remaining_amount
                cost_reversed = remaining_cost
            else:
                refund_amount = min(
                    remaining_amount,
                    _line_amount_centi(requested_base, int(original_selling_price), unit),
                )
                cost_reversed = min(
                    remaining_cost,
                    _line_amount_centi(requested_base, int(original_purchase_cost), unit),
                )

            total_refund_centi += refund_amount
            if total_refund_centi > _MAX_MONEY_CENTI:
                raise ValueError("refund total is too large")
            new_quantity = int(current_quantity) + requested_base
            if new_quantity > _MAX_QUANTITY_BASE:
                raise ValueError("resulting stock quantity is too large")

            new_average = _weighted_average(
                int(current_quantity),
                int(current_average_cost),
                requested_base,
                int(original_purchase_cost),
            )
            prepared.append(
                {
                    "sale_item_id": sale_item_id,
                    "product_id": int(product_id),
                    "product_name": str(product_name),
                    "unit": unit,
                    "quantity_base": requested_base,
                    "refund_amount": refund_amount,
                    "cost_reversed": cost_reversed,
                    "old_quantity": int(current_quantity),
                    "new_quantity": new_quantity,
                    "new_average": new_average,
                }
            )

        header_cursor = conn.execute(
            """INSERT INTO refunds
               (original_sale_id, user_id, session_id, refunded_at, total_refund_centi)
               VALUES (?, ?, ?, ?, ?)""",
            (sale_id, current.user_id, current.session_id, now, total_refund_centi),
        )
        refund_id = int(header_cursor.lastrowid)
        refund_lines: list[RefundLine] = []

        for line in prepared:
            item_cursor = conn.execute(
                """INSERT INTO refund_items
                   (refund_id, sale_item_id, quantity_base,
                    refund_amount_centi, cost_reversed_centi)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    refund_id,
                    int(line["sale_item_id"]),
                    int(line["quantity_base"]),
                    int(line["refund_amount"]),
                    int(line["cost_reversed"]),
                ),
            )
            refund_item_id = int(item_cursor.lastrowid)

            update = conn.execute(
                """UPDATE products SET quantity_base = ?, average_purchase_cost_centi = ?,
                   updated_at = ? WHERE product_id = ? AND quantity_base = ?""",
                (
                    int(line["new_quantity"]),
                    int(line["new_average"]),
                    now,
                    int(line["product_id"]),
                    int(line["old_quantity"]),
                ),
            )
            if update.rowcount != 1:
                raise SalesError("Product stock changed while processing the refund")

            conn.execute(
                """INSERT INTO stock_movements
                   (product_id, movement_type, quantity_before_base,
                    quantity_change_base, quantity_after_base, user_id,
                    refund_item_id, created_at)
                   VALUES (?, 'REFUND', ?, ?, ?, ?, ?, ?)""",
                (
                    int(line["product_id"]),
                    int(line["old_quantity"]),
                    int(line["quantity_base"]),
                    int(line["new_quantity"]),
                    current.user_id,
                    refund_item_id,
                    now,
                ),
            )

            refund_lines.append(
                RefundLine(
                    refund_item_id=refund_item_id,
                    sale_item_id=int(line["sale_item_id"]),
                    product_id=int(line["product_id"]),
                    product_name=str(line["product_name"]),
                    unit=str(line["unit"]),
                    quantity=_base_to_quantity(int(line["quantity_base"]), str(line["unit"])),
                    refund_amount_da=_centi_to_da(int(line["refund_amount"])),
                    cost_reversed_da=_centi_to_da(int(line["cost_reversed"])),
                )
            )

        _write_audit(
            conn,
            current.user_id,
            "REFUND_PROCESSED",
            "REFUND",
            refund_id,
            {
                "original_sale_id": sale_id,
                "receipt_number": receipt,
                "item_count": len(refund_lines),
                "total_refund_centi": total_refund_centi,
            },
            now,
        )

    return RefundReceipt(
        refund_id=refund_id,
        original_sale_id=sale_id,
        receipt_number=receipt,
        refunded_at=now,
        total_refunded_da=_centi_to_da(total_refund_centi),
        items=tuple(refund_lines),
    )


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


def _normalize_sale_requests(
    items: Iterable[SaleItemRequest],
) -> list[tuple[int, Decimal]]:
    if isinstance(items, (str, bytes)):
        raise ValueError("items must be a non-empty iterable of SaleItemRequest")
    try:
        supplied = list(items)
    except TypeError as error:
        raise ValueError("items must be an iterable of SaleItemRequest") from error
    if not supplied:
        raise ValueError("a sale must contain at least one product")

    quantities: dict[int, Decimal] = {}
    for item in supplied:
        if not isinstance(item, SaleItemRequest):
            raise ValueError("each sale item must be a SaleItemRequest")
        product_id = _positive_id(item.product_id, "product_id")
        quantity = _to_decimal(item.quantity, "sale quantity")
        if quantity <= 0:
            raise ValueError("sale quantity must be greater than zero")
        quantities[product_id] = quantities.get(product_id, Decimal(0)) + quantity
    return list(quantities.items())


def _normalize_refund_requests(
    items: Iterable[RefundItemRequest],
) -> list[tuple[int, Decimal]]:
    if isinstance(items, (str, bytes)):
        raise ValueError("items must be a non-empty iterable of RefundItemRequest")
    try:
        supplied = list(items)
    except TypeError as error:
        raise ValueError("items must be an iterable of RefundItemRequest") from error
    if not supplied:
        raise ValueError("a refund must contain at least one item")

    quantities: dict[int, Decimal] = {}
    for item in supplied:
        if not isinstance(item, RefundItemRequest):
            raise ValueError("each refund item must be a RefundItemRequest")
        sale_item_id = _positive_id(item.sale_item_id, "sale_item_id")
        quantity = _to_decimal(item.quantity, "refund quantity")
        if quantity <= 0:
            raise ValueError("refund quantity must be greater than zero")
        quantities[sale_item_id] = quantities.get(sale_item_id, Decimal(0)) + quantity
    return list(quantities.items())


def _positive_id(value: int, field: str) -> int:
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


def _to_decimal(value: int | float | str | Decimal, field: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a number")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as error:
        raise ValueError(f"{field} must be a valid number") from error
    if not result.is_finite():
        raise ValueError(f"{field} must be finite")
    if result < 0:
        raise ValueError(f"{field} cannot be negative")
    return result


def _quantity_to_base(value: int | float | str | Decimal, unit: str, field: str) -> int:
    amount = _to_decimal(value, field)
    if unit == "PIECE":
        if amount != amount.to_integral_value():
            raise ValueError(f"{field} for PIECE products must be a whole number")
        base = int(amount)
    elif unit == "KG":
        scaled = amount * Decimal(1000)
        if scaled != scaled.to_integral_value():
            raise ValueError(f"{field} for KG products supports at most 3 decimal places")
        base = int(scaled)
    else:
        raise ValueError(f"unsupported product unit: {unit}")
    if base > _MAX_QUANTITY_BASE:
        raise ValueError(f"{field} is too large")
    return base


def _money_to_centi(value: int | float | str | Decimal, field: str) -> int:
    amount = _to_decimal(value, field)
    scaled = amount * Decimal(100)
    if scaled != scaled.to_integral_value():
        raise ValueError(f"{field} supports at most 2 decimal places")
    result = int(scaled)
    if result > _MAX_MONEY_CENTI:
        raise ValueError(f"{field} is too large")
    return result


def _line_amount_centi(quantity_base: int, unit_price_centi: int, unit: str) -> int:
    denominator = 1000 if unit == "KG" else 1
    return _round_ratio(quantity_base * unit_price_centi, denominator)


def _round_ratio(numerator: int, denominator: int) -> int:
    """Round a non-negative integer ratio to nearest integer, ties upward."""
    quotient, remainder = divmod(numerator, denominator)
    return quotient + (1 if remainder * 2 >= denominator else 0)


def _weighted_average(
    old_quantity: int,
    old_average_cost: int,
    added_quantity: int,
    added_cost: int,
) -> int:
    new_quantity = old_quantity + added_quantity
    if new_quantity <= 0:
        return old_average_cost
    return _round_ratio(
        old_quantity * old_average_cost + added_quantity * added_cost,
        new_quantity,
    )


def _base_to_quantity(value: int, unit: str) -> Decimal:
    return Decimal(value) / Decimal(1000) if unit == "KG" else Decimal(value)


def _centi_to_da(value: int) -> Decimal:
    return Decimal(value) / Decimal(100)


def _write_audit(
    conn: sqlite3.Connection,
    user_id: int,
    action: str,
    entity_type: str,
    entity_id: int,
    details: dict[str, object],
    timestamp: str,
) -> None:
    conn.execute(
        """INSERT INTO audit_logs
           (user_id, action, entity_type, entity_id, details_json, created_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (
            user_id,
            action,
            entity_type,
            entity_id,
            json.dumps(details, ensure_ascii=False, sort_keys=True),
            timestamp,
        ),
    )
