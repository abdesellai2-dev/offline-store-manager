"""Product, stock, restocking and low-stock operations.

This module contains inventory business logic only. It uses the SQLite schema
managed by :mod:`store_manager.database` and permissions managed by
:mod:`store_manager.auth`. It deliberately contains no GUI code.

Public quantities are expressed in KG or PIECE according to the product unit.
The database stores KG as integer grams and pieces as whole integers. Prices
are supplied and returned in DA, while the database stores integer centimes.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Final

from . import auth, database as db


class InventoryError(Exception):
    """Base class for inventory operation errors."""


class ProductNotFoundError(InventoryError):
    """The requested product does not exist or is not available."""


class ProductConflictError(InventoryError):
    """A product conflicts with an existing product, usually by barcode."""


@dataclass(frozen=True)
class Product:
    """Product information for the Owner's stock-management view."""

    product_id: int
    name: str
    barcode: str | None
    unit: str
    quantity: Decimal
    minimum_quantity: Decimal
    latest_purchase_price_da: Decimal
    average_purchase_cost_da: Decimal
    selling_price_da: Decimal
    last_restock_at: str | None
    is_active: bool
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class LowStockWarning:
    """Limited product information visible in the Warnings tab to both roles."""

    product_id: int
    name: str
    quantity: Decimal
    unit: str
    minimum_quantity: Decimal


_UNSET: Final = object()
_SORT_COLUMNS: Final = {
    "name": "name COLLATE NOCASE",
    "quantity": "quantity_base",
    "recently_added": "created_at",
    "restock_date": "last_restock_at",
}
_MAX_NAME_LENGTH: Final = 150
_MAX_BARCODE_LENGTH: Final = 128
_MAX_REASON_LENGTH: Final = 500
_MAX_NOTE_LENGTH: Final = 500


def create_product(
    conn: sqlite3.Connection,
    session_id: int,
    name: str,
    unit: str,
    quantity: int | float | str | Decimal,
    minimum_quantity: int | float | str | Decimal,
    purchase_price_da: int | float | str | Decimal,
    selling_price_da: int | float | str | Decimal,
    *,
    barcode: str | None = None,
) -> int:
    """Create a product and record its initial stock and prices.

    Only an active Owner session may create products. ``quantity`` and
    ``minimum_quantity`` use KG or PIECE according to ``unit``. For KG, up to
    three decimal places are accepted. Prices are DA per KG or per piece.
    """
    product_name = _required_text(name, "product name", _MAX_NAME_LENGTH)
    normalized_unit = _normalize_unit(unit)
    normalized_barcode = _normalize_barcode(barcode)
    quantity_base = _quantity_to_base(quantity, normalized_unit, "quantity")
    minimum_base = _quantity_to_base(
        minimum_quantity, normalized_unit, "minimum quantity"
    )
    purchase_centi = _money_to_centi(purchase_price_da, "purchase price")
    selling_centi = _money_to_centi(selling_price_da, "selling price")
    now = db.utc_now()

    try:
        with db.transaction(conn):
            owner = _require_permission(conn, session_id, "STOCK_MANAGEMENT")
            cursor = conn.execute(
                """INSERT INTO products
                   (name, barcode, unit, quantity_base, minimum_quantity_base,
                    latest_purchase_price_centi, average_purchase_cost_centi,
                    selling_price_centi, last_restock_at, is_active, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, 1, ?, ?)""",
                (
                    product_name,
                    normalized_barcode,
                    normalized_unit,
                    quantity_base,
                    minimum_base,
                    purchase_centi,
                    purchase_centi,
                    selling_centi,
                    now,
                    now,
                ),
            )
            product_id = int(cursor.lastrowid)

            _write_price_history(
                conn, product_id, "PURCHASE", None, purchase_centi,
                "PRODUCT_CREATION", owner.user_id, now,
            )
            _write_price_history(
                conn, product_id, "SELLING", None, selling_centi,
                "PRODUCT_CREATION", owner.user_id, now,
            )

            if quantity_base > 0:
                conn.execute(
                    """INSERT INTO stock_movements
                       (product_id, movement_type, quantity_before_base,
                        quantity_change_base, quantity_after_base, user_id,
                        reason, created_at)
                       VALUES (?, 'INITIAL_STOCK', 0, ?, ?, ?, 'Initial stock', ?)""",
                    (product_id, quantity_base, quantity_base, owner.user_id, now),
                )

            _write_audit(
                conn,
                owner.user_id,
                "PRODUCT_CREATED",
                "PRODUCT",
                product_id,
                {
                    "name": product_name,
                    "unit": normalized_unit,
                    "initial_quantity_base": quantity_base,
                },
                now,
            )
            return product_id
    except sqlite3.IntegrityError as error:
        if normalized_barcode is not None and _barcode_exists(conn, normalized_barcode):
            raise ProductConflictError("Barcode is already assigned to another product") from error
        raise


def list_products(
    conn: sqlite3.Connection,
    session_id: int,
    *,
    search: str | None = None,
    sort_by: str = "name",
    descending: bool | None = None,
    include_archived: bool = False,
) -> list[Product]:
    """List products for the Owner's Stock Management tab.

    Supported sort fields are ``name``, ``quantity``, ``recently_added`` and
    ``restock_date``. Defaults are ascending for name/quantity and descending
    for recently-added/restock-date ordering.
    """
    _require_permission(conn, session_id, "STOCK_MANAGEMENT")
    if sort_by not in _SORT_COLUMNS:
        raise ValueError(f"Unsupported sort_by value: {sort_by}")
    if descending is None:
        descending = sort_by in {"recently_added", "restock_date"}
    direction = "DESC" if descending else "ASC"
    order_column = _SORT_COLUMNS[sort_by]

    clauses: list[str] = []
    params: list[object] = []
    if not include_archived:
        clauses.append("is_active = 1")
    if search is not None:
        term = _required_text(search, "search", 150)
        clauses.append("(name LIKE ? COLLATE NOCASE OR barcode = ?)")
        params.extend((f"%{term}%", term))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    # NULL last-restock dates always sort after products that have been restocked.
    if sort_by == "restock_date":
        order_sql = f"last_restock_at IS NULL ASC, {order_column} {direction}, product_id DESC"
    elif sort_by == "recently_added":
        order_sql = f"{order_column} {direction}, product_id DESC"
    else:
        order_sql = f"{order_column} {direction}, product_id ASC"
    rows = conn.execute(
        f"""SELECT product_id, name, barcode, unit, quantity_base,
                   minimum_quantity_base, latest_purchase_price_centi,
                   average_purchase_cost_centi, selling_price_centi,
                   last_restock_at, is_active, created_at, updated_at
            FROM products {where} ORDER BY {order_sql}""",
        params,
    ).fetchall()
    return [_product_from_row(row) for row in rows]


def get_product(
    conn: sqlite3.Connection,
    session_id: int,
    product_id: int,
    *,
    include_archived: bool = False,
) -> Product:
    """Return one product to an Owner; archived products require opt-in."""
    _require_permission(conn, session_id, "STOCK_MANAGEMENT")
    row = conn.execute(
        """SELECT product_id, name, barcode, unit, quantity_base,
                  minimum_quantity_base, latest_purchase_price_centi,
                  average_purchase_cost_centi, selling_price_centi,
                  last_restock_at, is_active, created_at, updated_at
           FROM products WHERE product_id = ?""",
        (product_id,),
    ).fetchone()
    if row is None or (not include_archived and row[10] != 1):
        raise ProductNotFoundError("Product not found")
    return _product_from_row(row)


def update_product(
    conn: sqlite3.Connection,
    session_id: int,
    product_id: int,
    *,
    name: str | None = None,
    barcode: str | None | object = _UNSET,
    minimum_quantity: int | float | str | Decimal | None = None,
    purchase_price_da: int | float | str | Decimal | None = None,
    selling_price_da: int | float | str | Decimal | None = None,
) -> None:
    """Edit product details/prices without changing stock or unit.

    A manual purchase-price edit updates the latest purchase price only. The
    weighted-average cost of existing stock changes only through restocking,
    because an owner price edit does not represent goods physically received.
    Pass ``barcode=None`` to remove a barcode; omit it to leave it unchanged.
    """
    if (
        name is None
        and barcode is _UNSET
        and minimum_quantity is None
        and purchase_price_da is None
        and selling_price_da is None
    ):
        raise ValueError("Provide at least one product field to update")

    new_name_input = (
        _required_text(name, "product name", _MAX_NAME_LENGTH) if name is not None else None
    )
    new_barcode_input = _normalize_barcode(barcode) if barcode is not _UNSET else _UNSET
    new_purchase_input = (
        _money_to_centi(purchase_price_da, "purchase price")
        if purchase_price_da is not None else None
    )
    new_selling_input = (
        _money_to_centi(selling_price_da, "selling price")
        if selling_price_da is not None else None
    )
    now = db.utc_now()

    try:
        with db.transaction(conn):
            owner = _require_permission(conn, session_id, "STOCK_MANAGEMENT")
            current = conn.execute(
                """SELECT name, barcode, unit, minimum_quantity_base,
                          latest_purchase_price_centi, selling_price_centi, is_active
                   FROM products WHERE product_id = ?""",
                (product_id,),
            ).fetchone()
            if current is None or current[6] != 1:
                raise ProductNotFoundError("Product not found")

            new_name = new_name_input if new_name_input is not None else current[0]
            new_barcode = (
                new_barcode_input if new_barcode_input is not _UNSET else current[1]
            )
            new_minimum = (
                _quantity_to_base(minimum_quantity, current[2], "minimum quantity")
                if minimum_quantity is not None else current[3]
            )
            new_purchase = (
                new_purchase_input if new_purchase_input is not None else current[4]
            )
            new_selling = (
                new_selling_input if new_selling_input is not None else current[5]
            )

            conn.execute(
                """UPDATE products SET name = ?, barcode = ?, minimum_quantity_base = ?,
                   latest_purchase_price_centi = ?, selling_price_centi = ?, updated_at = ?
                   WHERE product_id = ?""",
                (new_name, new_barcode, new_minimum, new_purchase, new_selling, now, product_id),
            )
            if new_purchase != current[4]:
                _write_price_history(
                    conn, product_id, "PURCHASE", current[4], new_purchase,
                    "OWNER_EDIT", owner.user_id, now,
                )
            if new_selling != current[5]:
                _write_price_history(
                    conn, product_id, "SELLING", current[5], new_selling,
                    "OWNER_EDIT", owner.user_id, now,
                )
            _write_audit(
                conn,
                owner.user_id,
                "PRODUCT_UPDATED",
                "PRODUCT",
                product_id,
                {
                    "name_changed": new_name != current[0],
                    "barcode_changed": new_barcode != current[1],
                    "minimum_quantity_changed": new_minimum != current[3],
                    "purchase_price_changed": new_purchase != current[4],
                    "selling_price_changed": new_selling != current[5],
                },
                now,
            )
    except sqlite3.IntegrityError as error:
        if new_barcode_input is not _UNSET and new_barcode_input is not None:
            if _barcode_exists(conn, new_barcode_input, exclude_product_id=product_id):
                raise ProductConflictError(
                    "Barcode is already assigned to another product"
                ) from error
        raise

def archive_product(
    conn: sqlite3.Connection,
    session_id: int,
    product_id: int,
) -> None:
    """Archive a product without deleting its sales or stock history."""
    now = db.utc_now()
    with db.transaction(conn):
        owner = _require_permission(conn, session_id, "STOCK_MANAGEMENT")
        row = conn.execute(
            "SELECT is_active FROM products WHERE product_id = ?",
            (product_id,),
        ).fetchone()
        if row is None or row[0] != 1:
            raise ProductNotFoundError("Active product not found")
        conn.execute(
            "UPDATE products SET is_active = 0, updated_at = ? WHERE product_id = ?",
            (now, product_id),
        )
        _write_audit(
            conn, owner.user_id, "PRODUCT_ARCHIVED", "PRODUCT", product_id, None, now
        )


def restock_product(
    conn: sqlite3.Connection,
    session_id: int,
    product_id: int,
    quantity_received: int | float | str | Decimal,
    purchase_price_da: int | float | str | Decimal,
    *,
    selling_price_da: int | float | str | Decimal | None = None,
    note: str | None = None,
) -> int:
    """Record a restock, add quantity and update weighted average purchase cost.

    The latest purchase price is always set to the new restock price. The
    optional selling price replaces the current selling price when supplied.
    Returns the new restock ID.
    """
    purchase_centi = _money_to_centi(purchase_price_da, "purchase price")
    supplied_selling_centi = (
        _money_to_centi(selling_price_da, "selling price")
        if selling_price_da is not None else None
    )
    note_text = _optional_text(note, "restock note", _MAX_NOTE_LENGTH)
    now = db.utc_now()

    with db.transaction(conn):
        owner = _require_permission(conn, session_id, "STOCK_MANAGEMENT")
        row = conn.execute(
            """SELECT unit, quantity_base, latest_purchase_price_centi,
                      average_purchase_cost_centi, selling_price_centi, is_active
               FROM products WHERE product_id = ?""",
            (product_id,),
        ).fetchone()
        if row is None or row[5] != 1:
            raise ProductNotFoundError("Active product not found")

        unit, old_quantity, old_latest, old_average, old_selling, _ = row
        received_base = _quantity_to_base(quantity_received, unit, "quantity received")
        if received_base <= 0:
            raise ValueError("quantity received must be greater than zero")
        new_selling = (
            supplied_selling_centi if supplied_selling_centi is not None else old_selling
        )
        new_quantity = old_quantity + received_base
        if new_quantity > 9_000_000_000_000_000:
            raise ValueError("resulting stock quantity is too large")

        weighted_numerator = old_quantity * old_average + received_base * purchase_centi
        new_average = int(
            (Decimal(weighted_numerator) / Decimal(new_quantity)).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP
            )
        )

        cursor = conn.execute(
            """INSERT INTO restocks
               (product_id, user_id, quantity_received_base,
                purchase_price_centi_per_unit, selling_price_after_centi_per_unit,
                restocked_at, note)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (product_id, owner.user_id, received_base, purchase_centi, new_selling, now, note_text),
        )
        restock_id = int(cursor.lastrowid)
        conn.execute(
            """UPDATE products SET quantity_base = ?, latest_purchase_price_centi = ?,
               average_purchase_cost_centi = ?, selling_price_centi = ?,
               last_restock_at = ?, updated_at = ? WHERE product_id = ?""",
            (new_quantity, purchase_centi, new_average, new_selling, now, now, product_id),
        )
        conn.execute(
            """INSERT INTO stock_movements
               (product_id, movement_type, quantity_before_base, quantity_change_base,
                quantity_after_base, user_id, restock_id, created_at)
               VALUES (?, 'RESTOCK', ?, ?, ?, ?, ?, ?)""",
            (product_id, old_quantity, received_base, new_quantity, owner.user_id, restock_id, now),
        )
        if purchase_centi != old_latest:
            _write_price_history(
                conn, product_id, "PURCHASE", old_latest, purchase_centi,
                "RESTOCK", owner.user_id, now, restock_id,
            )
        if new_selling != old_selling:
            _write_price_history(
                conn, product_id, "SELLING", old_selling, new_selling,
                "RESTOCK", owner.user_id, now, restock_id,
            )
        _write_audit(
            conn,
            owner.user_id,
            "PRODUCT_RESTOCKED",
            "RESTOCK",
            restock_id,
            {
                "product_id": product_id,
                "quantity_received_base": received_base,
                "purchase_price_centi_per_unit": purchase_centi,
                "new_quantity_base": new_quantity,
            },
            now,
        )
        return restock_id

def adjust_stock(
    conn: sqlite3.Connection,
    session_id: int,
    product_id: int,
    actual_quantity: int | float | str | Decimal,
    reason: str,
) -> int:
    """Set the physically counted quantity, recording the difference.

    This is Owner-only. A non-empty reason is mandatory. Returns the inserted
    stock movement ID. An unchanged count is rejected instead of creating a
    meaningless movement.
    """
    reason_text = _required_text(reason, "adjustment reason", _MAX_REASON_LENGTH)
    now = db.utc_now()

    with db.transaction(conn):
        owner = _require_permission(conn, session_id, "STOCK_ADJUSTMENT")
        row = conn.execute(
            """SELECT unit, quantity_base, average_purchase_cost_centi,
                      latest_purchase_price_centi, is_active
               FROM products WHERE product_id = ?""",
            (product_id,),
        ).fetchone()
        if row is None or row[4] != 1:
            raise ProductNotFoundError("Active product not found")
        unit, old_quantity, old_average, latest_purchase, _ = row
        actual_base = _quantity_to_base(actual_quantity, unit, "actual quantity")
        difference = actual_base - old_quantity
        if difference == 0:
            raise ValueError("actual quantity is unchanged; no adjustment is needed")

        # A positive correction adds stock at the current average-cost basis.
        # If no average cost has been established (stored as zero), fall back
        # to the latest purchase-price reference as required by the design.
        new_average = old_average
        if difference > 0 and old_average == 0:
            new_average = latest_purchase

        conn.execute(
            """UPDATE products SET quantity_base = ?, average_purchase_cost_centi = ?,
               updated_at = ? WHERE product_id = ?""",
            (actual_base, new_average, now, product_id),
        )
        cursor = conn.execute(
            """INSERT INTO stock_movements
               (product_id, movement_type, quantity_before_base, quantity_change_base,
                quantity_after_base, user_id, reason, created_at)
               VALUES (?, 'ADJUSTMENT', ?, ?, ?, ?, ?, ?)""",
            (product_id, old_quantity, difference, actual_base, owner.user_id, reason_text, now),
        )
        movement_id = int(cursor.lastrowid)
        _write_audit(
            conn,
            owner.user_id,
            "STOCK_ADJUSTED",
            "STOCK_MOVEMENT",
            movement_id,
            {
                "product_id": product_id,
                "quantity_before_base": old_quantity,
                "quantity_change_base": difference,
                "quantity_after_base": actual_base,
                "reason": reason_text,
            },
            now,
        )
        return movement_id

def get_low_stock_products(
    conn: sqlite3.Connection,
    session_id: int,
) -> list[LowStockWarning]:
    """Return only low-stock product details to users with Warnings permission.

    The result intentionally excludes purchase price, selling price and any
    other full-inventory fields. A warning exists when quantity is less than
    or equal to its configured minimum quantity.
    """
    _require_permission(conn, session_id, "WARNINGS")
    rows = conn.execute(
        """SELECT product_id, name, quantity_base, unit, minimum_quantity_base
           FROM products
           WHERE is_active = 1 AND quantity_base <= minimum_quantity_base
           ORDER BY name COLLATE NOCASE, product_id"""
    ).fetchall()
    return [
        LowStockWarning(
            product_id=int(row[0]),
            name=str(row[1]),
            quantity=_base_to_quantity(int(row[2]), str(row[3])),
            unit=str(row[3]),
            minimum_quantity=_base_to_quantity(int(row[4]), str(row[3])),
        )
        for row in rows
    ]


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


def _product_from_row(row) -> Product:
    unit = str(row[3])
    return Product(
        product_id=int(row[0]),
        name=str(row[1]),
        barcode=row[2],
        unit=unit,
        quantity=_base_to_quantity(int(row[4]), unit),
        minimum_quantity=_base_to_quantity(int(row[5]), unit),
        latest_purchase_price_da=_centi_to_da(int(row[6])),
        average_purchase_cost_da=_centi_to_da(int(row[7])),
        selling_price_da=_centi_to_da(int(row[8])),
        last_restock_at=row[9],
        is_active=bool(row[10]),
        created_at=str(row[11]),
        updated_at=str(row[12]),
    )


def _normalize_unit(unit: str) -> str:
    if not isinstance(unit, str):
        raise ValueError("unit must be KG or PIECE")
    normalized = unit.strip().upper()
    if normalized not in {"KG", "PIECE"}:
        raise ValueError("unit must be KG or PIECE")
    return normalized


def _quantity_to_base(
    value: int | float | str | Decimal,
    unit: str,
    field: str,
) -> int:
    amount = _to_decimal(value, field)
    if amount < 0:
        raise ValueError(f"{field} cannot be negative")
    if unit == "PIECE":
        if amount != amount.to_integral_value():
            raise ValueError(f"{field} for PIECE products must be a whole number")
        base = int(amount)
    else:
        scaled = amount * Decimal(1000)
        if scaled != scaled.to_integral_value():
            raise ValueError(f"{field} for KG products supports at most 3 decimal places")
        base = int(scaled)
    if base > 9_000_000_000_000_000:
        raise ValueError(f"{field} is too large")
    return base


def _base_to_quantity(value: int, unit: str) -> Decimal:
    return Decimal(value) / Decimal(1000) if unit == "KG" else Decimal(value)


def _money_to_centi(value: int | float | str | Decimal, field: str) -> int:
    amount = _to_decimal(value, field)
    if amount < 0:
        raise ValueError(f"{field} cannot be negative")
    scaled = amount * Decimal(100)
    if scaled != scaled.to_integral_value():
        raise ValueError(f"{field} supports at most 2 decimal places")
    cents = int(scaled)
    if cents > 9_000_000_000_000_000:
        raise ValueError(f"{field} is too large")
    return cents


def _centi_to_da(value: int) -> Decimal:
    return Decimal(value) / Decimal(100)


def _to_decimal(value, field: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a number")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as error:
        raise ValueError(f"{field} must be a valid number") from error
    if not amount.is_finite():
        raise ValueError(f"{field} must be finite")
    return amount


def _required_text(value: str, field: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text")
    value = value.strip()
    if not value:
        raise ValueError(f"{field} cannot be empty")
    if len(value) > maximum:
        raise ValueError(f"{field} cannot exceed {maximum} characters")
    return value


def _optional_text(value: str | None, field: str, maximum: int) -> str | None:
    if value is None:
        return None
    return _required_text(value, field, maximum)


def _normalize_barcode(value: str | None) -> str | None:
    if value is None:
        return None
    return _required_text(value, "barcode", _MAX_BARCODE_LENGTH)


def _barcode_exists(
    conn: sqlite3.Connection,
    barcode: str,
    *,
    exclude_product_id: int | None = None,
) -> bool:
    sql = "SELECT 1 FROM products WHERE barcode = ?"
    params: list[object] = [barcode]
    if exclude_product_id is not None:
        sql += " AND product_id <> ?"
        params.append(exclude_product_id)
    return conn.execute(sql + " LIMIT 1", params).fetchone() is not None


def _write_price_history(
    conn: sqlite3.Connection,
    product_id: int,
    price_type: str,
    old_price: int | None,
    new_price: int,
    change_source: str,
    user_id: int,
    changed_at: str,
    restock_id: int | None = None,
) -> None:
    conn.execute(
        """INSERT INTO price_history
           (product_id, price_type, old_price_centi_per_unit,
            new_price_centi_per_unit, change_source, user_id, restock_id, changed_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (product_id, price_type, old_price, new_price, change_source, user_id, restock_id, changed_at),
    )


def _write_audit(
    conn: sqlite3.Connection,
    user_id: int,
    action: str,
    entity_type: str,
    entity_id: int,
    details: dict | None,
    created_at: str,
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
            json.dumps(details, ensure_ascii=False, sort_keys=True) if details is not None else None,
            created_at,
        ),
    )
