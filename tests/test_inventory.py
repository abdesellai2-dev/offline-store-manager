import sqlite3
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from store_manager import auth, database as db, inventory  # noqa: E402

NOW = "2026-12-30T12:00:00Z"


def add_user(conn, role="OWNER", username=None):
    username = username or role.lower()
    cursor = conn.execute(
        """INSERT INTO users
           (username, display_name, password_hash, role, is_active, created_at, updated_at)
           VALUES (?, ?, ?, ?, 1, ?, ?)""",
        (username, username.title(), "test-hash", role, NOW, NOW),
    )
    return int(cursor.lastrowid)


def add_session(conn, user_id):
    cursor = conn.execute(
        "INSERT INTO login_sessions (user_id, logged_in_at) VALUES (?, ?)",
        (user_id, NOW),
    )
    return int(cursor.lastrowid)


class InventoryTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = self.folder / "store.db"
        db.initialize_database(self.path)
        self.conn = db.connect(self.path)
        self.addCleanup(self.conn.close)
        self.owner_id = add_user(self.conn, "OWNER", "owner")
        self.owner_session = add_session(self.conn, self.owner_id)

    def scalar(self, sql, *params):
        return self.conn.execute(sql, params).fetchone()[0]

    def add_cashier_session(self):
        self.conn.execute(
            "UPDATE login_sessions SET logged_out_at = ?, close_reason = 'NORMAL' WHERE session_id = ?",
            (NOW, self.owner_session),
        )
        cashier_id = add_user(self.conn, "CASHIER", "cashier")
        return cashier_id, add_session(self.conn, cashier_id)

    def create_product(self, **kwargs):
        defaults = dict(
            name="Sugar",
            unit="KG",
            quantity="20",
            minimum_quantity="5",
            purchase_price_da="110",
            selling_price_da="150",
        )
        defaults.update(kwargs)
        return inventory.create_product(self.conn, self.owner_session, **defaults)


class ProductCreationTests(InventoryTestCase):
    def test_create_product_stores_kg_as_grams_and_prices_as_centi(self):
        product_id = self.create_product(
            quantity="1.250", minimum_quantity="0.500",
            purchase_price_da="120.50", selling_price_da="150.75", barcode="123456",
        )
        row = self.conn.execute(
            """SELECT name, barcode, unit, quantity_base, minimum_quantity_base,
                      latest_purchase_price_centi, average_purchase_cost_centi,
                      selling_price_centi FROM products WHERE product_id = ?""",
            (product_id,),
        ).fetchone()
        self.assertEqual(
            row,
            ("Sugar", "123456", "KG", 1250, 500, 12050, 12050, 15075),
        )
        product = inventory.get_product(self.conn, self.owner_session, product_id)
        self.assertEqual(product.quantity, Decimal("1.25"))
        self.assertEqual(product.minimum_quantity, Decimal("0.5"))
        self.assertEqual(product.latest_purchase_price_da, Decimal("120.5"))
        self.assertEqual(product.selling_price_da, Decimal("150.75"))

    def test_create_piece_product_uses_integer_quantity(self):
        product_id = self.create_product(
            name="Milk", unit="PIECE", quantity=12, minimum_quantity=3,
            purchase_price_da=90, selling_price_da=120,
        )
        self.assertEqual(
            self.scalar("SELECT quantity_base FROM products WHERE product_id = ?", product_id),
            12,
        )
        self.assertEqual(inventory.get_product(self.conn, self.owner_session, product_id).quantity,
                         Decimal("12"))

    def test_initial_quantity_creates_stock_movement(self):
        product_id = self.create_product(quantity="2.5")
        movement = self.conn.execute(
            """SELECT movement_type, quantity_before_base, quantity_change_base,
                      quantity_after_base, reason FROM stock_movements WHERE product_id = ?""",
            (product_id,),
        ).fetchone()
        self.assertEqual(movement, ("INITIAL_STOCK", 0, 2500, 2500, "Initial stock"))

    def test_initial_zero_quantity_does_not_create_movement(self):
        product_id = self.create_product(quantity=0)
        self.assertEqual(
            self.scalar("SELECT COUNT(*) FROM stock_movements WHERE product_id = ?", product_id),
            0,
        )

    def test_creation_records_initial_purchase_and_selling_prices(self):
        product_id = self.create_product()
        rows = self.conn.execute(
            """SELECT price_type, old_price_centi_per_unit, new_price_centi_per_unit,
                      change_source FROM price_history WHERE product_id = ? ORDER BY price_type""",
            (product_id,),
        ).fetchall()
        self.assertEqual(rows, [
            ("PURCHASE", None, 11000, "PRODUCT_CREATION"),
            ("SELLING", None, 15000, "PRODUCT_CREATION"),
        ])

    def test_duplicate_barcode_is_rejected(self):
        self.create_product(barcode="123")
        with self.assertRaises(inventory.ProductConflictError):
            self.create_product(name="Rice", barcode="123")

    def test_blank_barcode_is_rejected_but_missing_barcode_is_allowed(self):
        with self.assertRaises(ValueError):
            self.create_product(barcode="   ")
        self.create_product(name="Rice", barcode=None)

    def test_invalid_unit_is_rejected(self):
        with self.assertRaises(ValueError):
            self.create_product(unit="LITRE")

    def test_piece_quantity_must_be_whole_number(self):
        with self.assertRaises(ValueError):
            self.create_product(unit="PIECE", quantity="1.5")

    def test_kg_quantity_supports_at_most_three_decimal_places(self):
        with self.assertRaises(ValueError):
            self.create_product(quantity="0.0001")

    def test_prices_support_at_most_two_decimal_places(self):
        with self.assertRaises(ValueError):
            self.create_product(purchase_price_da="1.001")

    def test_negative_and_non_finite_values_are_rejected(self):
        for value in (-1, "NaN", "Infinity"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.create_product(quantity=value)

    def test_empty_or_too_long_product_name_is_rejected(self):
        for name in ("  ", "x" * 151):
            with self.subTest(name_length=len(name)), self.assertRaises(ValueError):
                self.create_product(name=name)


class ProductUpdateTests(InventoryTestCase):
    def test_update_product_details_and_prices(self):
        product_id = self.create_product(barcode="111")
        inventory.update_product(
            self.conn, self.owner_session, product_id,
            name="Granulated sugar", barcode="222", minimum_quantity="7.5",
            purchase_price_da="115", selling_price_da="160",
        )
        product = inventory.get_product(self.conn, self.owner_session, product_id)
        self.assertEqual(product.name, "Granulated sugar")
        self.assertEqual(product.barcode, "222")
        self.assertEqual(product.minimum_quantity, Decimal("7.5"))
        self.assertEqual(product.latest_purchase_price_da, Decimal("115"))
        self.assertEqual(product.selling_price_da, Decimal("160"))
        # Manual price editing does not revalue existing stock's weighted average cost.
        self.assertEqual(product.average_purchase_cost_da, Decimal("110"))

    def test_manual_purchase_price_edit_does_not_change_average_cost(self):
        product_id = self.create_product()
        inventory.update_product(self.conn, self.owner_session, product_id, purchase_price_da=130)
        row = self.conn.execute(
            "SELECT latest_purchase_price_centi, average_purchase_cost_centi FROM products WHERE product_id = ?",
            (product_id,),
        ).fetchone()
        self.assertEqual(row, (13000, 11000))

    def test_update_records_only_changed_prices(self):
        product_id = self.create_product()
        inventory.update_product(
            self.conn, self.owner_session, product_id,
            purchase_price_da=115, selling_price_da=155,
        )
        rows = self.conn.execute(
            """SELECT price_type, old_price_centi_per_unit, new_price_centi_per_unit,
                      change_source FROM price_history WHERE product_id = ? ORDER BY price_history_id""",
            (product_id,),
        ).fetchall()
        self.assertEqual(rows[-2:], [
            ("PURCHASE", 11000, 11500, "OWNER_EDIT"),
            ("SELLING", 15000, 15500, "OWNER_EDIT"),
        ])

    def test_barcode_can_be_removed(self):
        product_id = self.create_product(barcode="123")
        inventory.update_product(self.conn, self.owner_session, product_id, barcode=None)
        self.assertIsNone(
            self.scalar("SELECT barcode FROM products WHERE product_id = ?", product_id)
        )

    def test_duplicate_barcode_update_is_rejected(self):
        first = self.create_product(barcode="111")
        second = self.create_product(name="Rice", barcode="222")
        with self.assertRaises(inventory.ProductConflictError):
            inventory.update_product(self.conn, self.owner_session, second, barcode="111")
        self.assertEqual(
            self.scalar("SELECT barcode FROM products WHERE product_id = ?", second), "222"
        )
        self.assertGreater(first, 0)

    def test_update_requires_at_least_one_field(self):
        product_id = self.create_product()
        with self.assertRaises(ValueError):
            inventory.update_product(self.conn, self.owner_session, product_id)

    def test_update_missing_product_is_rejected(self):
        with self.assertRaises(inventory.ProductNotFoundError):
            inventory.update_product(self.conn, self.owner_session, 999, name="Unknown")

    def test_unit_is_not_exposed_as_an_editable_field(self):
        product_id = self.create_product()
        with self.assertRaises(TypeError):
            inventory.update_product(self.conn, self.owner_session, product_id, unit="PIECE")


class RestockTests(InventoryTestCase):
    def test_restock_updates_quantity_latest_price_and_weighted_average(self):
        product_id = self.create_product(quantity=20, purchase_price_da=110)
        restock_id = inventory.restock_product(
            self.conn, self.owner_session, product_id, 30, 125, selling_price_da=160,
            note="Supplier delivery",
        )
        product = inventory.get_product(self.conn, self.owner_session, product_id)
        self.assertEqual(product.quantity, Decimal("50"))
        self.assertEqual(product.latest_purchase_price_da, Decimal("125"))
        self.assertEqual(product.average_purchase_cost_da, Decimal("119"))
        self.assertEqual(product.selling_price_da, Decimal("160"))
        self.assertEqual(product.last_restock_at is not None, True)
        self.assertEqual(
            self.scalar("SELECT COUNT(*) FROM restocks WHERE restock_id = ?", restock_id), 1
        )
        movement = self.conn.execute(
            """SELECT movement_type, quantity_before_base, quantity_change_base,
                      quantity_after_base, restock_id FROM stock_movements
               WHERE restock_id = ?""",
            (restock_id,),
        ).fetchone()
        self.assertEqual(movement, ("RESTOCK", 20000, 30000, 50000, restock_id))

    def test_restock_records_price_history_with_restock_reference(self):
        product_id = self.create_product(quantity=10)
        restock_id = inventory.restock_product(
            self.conn, self.owner_session, product_id, 5, 120, selling_price_da=155
        )
        rows = self.conn.execute(
            """SELECT price_type, old_price_centi_per_unit, new_price_centi_per_unit,
                      change_source, restock_id FROM price_history
               WHERE restock_id = ? ORDER BY price_type""",
            (restock_id,),
        ).fetchall()
        self.assertEqual(rows, [
            ("PURCHASE", 11000, 12000, "RESTOCK", restock_id),
            ("SELLING", 15000, 15500, "RESTOCK", restock_id),
        ])

    def test_restock_without_selling_price_keeps_current_selling_price(self):
        product_id = self.create_product(quantity=10)
        inventory.restock_product(self.conn, self.owner_session, product_id, 5, 120)
        product = inventory.get_product(self.conn, self.owner_session, product_id)
        self.assertEqual(product.selling_price_da, Decimal("150"))

    def test_restock_with_zero_old_stock_sets_average_to_new_price(self):
        product_id = self.create_product(quantity=0, purchase_price_da=110)
        inventory.restock_product(self.conn, self.owner_session, product_id, 4, 125)
        product = inventory.get_product(self.conn, self.owner_session, product_id)
        self.assertEqual(product.average_purchase_cost_da, Decimal("125"))

    def test_restock_supports_fractional_kg(self):
        product_id = self.create_product(quantity="1.250")
        inventory.restock_product(self.conn, self.owner_session, product_id, "0.375", 120)
        product = inventory.get_product(self.conn, self.owner_session, product_id)
        self.assertEqual(product.quantity, Decimal("1.625"))

    def test_restock_rejects_zero_or_negative_quantity(self):
        product_id = self.create_product()
        for amount in (0, -1):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                inventory.restock_product(self.conn, self.owner_session, product_id, amount, 120)

    def test_restock_is_atomic_when_a_later_operation_fails(self):
        product_id = self.create_product()
        # Simulate an invalid audit record by installing a temporary rejecting trigger.
        self.conn.execute(
            """CREATE TRIGGER reject_inventory_audit BEFORE INSERT ON audit_logs
               WHEN NEW.action = 'PRODUCT_RESTOCKED'
               BEGIN SELECT RAISE(ABORT, 'forced test failure'); END"""
        )
        with self.assertRaises(sqlite3.IntegrityError):
            inventory.restock_product(self.conn, self.owner_session, product_id, 5, 120)
        product = inventory.get_product(self.conn, self.owner_session, product_id)
        self.assertEqual(product.quantity, Decimal("20"))
        self.assertEqual(
            self.scalar("SELECT COUNT(*) FROM restocks WHERE product_id = ?", product_id), 0
        )


class StockAdjustmentTests(InventoryTestCase):
    def test_adjust_stock_down_records_negative_movement_and_reason(self):
        product_id = self.create_product(quantity=20)
        movement_id = inventory.adjust_stock(
            self.conn, self.owner_session, product_id, 18, "Two kilograms damaged"
        )
        self.assertEqual(
            self.scalar("SELECT quantity_base FROM products WHERE product_id = ?", product_id),
            18000,
        )
        row = self.conn.execute(
            """SELECT quantity_before_base, quantity_change_base,
                      quantity_after_base, reason FROM stock_movements WHERE movement_id = ?""",
            (movement_id,),
        ).fetchone()
        self.assertEqual(row, (20000, -2000, 18000, "Two kilograms damaged"))

    def test_adjust_stock_up_is_allowed_and_recorded(self):
        product_id = self.create_product(quantity=20)
        inventory.adjust_stock(self.conn, self.owner_session, product_id, 21, "Count correction")
        self.assertEqual(
            self.scalar("SELECT quantity_base FROM products WHERE product_id = ?", product_id),
            21000,
        )

    def test_adjustment_reason_is_mandatory(self):
        product_id = self.create_product()
        for reason in (None, "  "):
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                inventory.adjust_stock(self.conn, self.owner_session, product_id, 18, reason)

    def test_unchanged_stock_count_is_rejected(self):
        product_id = self.create_product(quantity=20)
        with self.assertRaises(ValueError):
            inventory.adjust_stock(self.conn, self.owner_session, product_id, 20, "Counted")

    def test_adjustment_does_not_change_average_purchase_cost(self):
        product_id = self.create_product(quantity=20)
        inventory.adjust_stock(self.conn, self.owner_session, product_id, 18, "Damaged goods")
        product = inventory.get_product(self.conn, self.owner_session, product_id)
        self.assertEqual(product.average_purchase_cost_da, Decimal("110"))

    def test_positive_adjustment_uses_latest_price_when_average_cost_is_zero(self):
        product_id = self.create_product(quantity=0, purchase_price_da=125)
        self.conn.execute(
            "UPDATE products SET average_purchase_cost_centi = 0 WHERE product_id = ?",
            (product_id,),
        )
        inventory.adjust_stock(self.conn, self.owner_session, product_id, 2, "Count correction")
        product = inventory.get_product(self.conn, self.owner_session, product_id)
        self.assertEqual(product.average_purchase_cost_da, Decimal("125"))


class WarningAndPermissionTests(InventoryTestCase):
    def test_warning_is_generated_when_quantity_is_equal_to_minimum(self):
        product_id = self.create_product(quantity=5, minimum_quantity=5)
        warnings = inventory.get_low_stock_products(self.conn, self.owner_session)
        self.assertEqual([warning.product_id for warning in warnings], [product_id])

    def test_warning_is_generated_when_quantity_is_below_minimum(self):
        product_id = self.create_product(quantity=2, minimum_quantity=5)
        warnings = inventory.get_low_stock_products(self.conn, self.owner_session)
        self.assertEqual([warning.product_id for warning in warnings], [product_id])

    def test_warning_disappears_above_minimum(self):
        product_id = self.create_product(quantity=2, minimum_quantity=5)
        inventory.adjust_stock(self.conn, self.owner_session, product_id, 6, "Stock count")
        self.assertEqual(inventory.get_low_stock_products(self.conn, self.owner_session), [])

    def test_cashier_can_see_low_stock_quantity_only(self):
        product_id = self.create_product(quantity=2, minimum_quantity=5)
        _, cashier_session = self.add_cashier_session()
        warnings = inventory.get_low_stock_products(self.conn, cashier_session)
        self.assertEqual(len(warnings), 1)
        self.assertEqual(warnings[0].name, "Sugar")
        self.assertEqual(warnings[0].quantity, Decimal("2"))
        self.assertEqual(warnings[0].minimum_quantity, Decimal("5"))
        self.assertFalse(hasattr(warnings[0], "purchase_price_da"))
        self.assertFalse(hasattr(warnings[0], "selling_price_da"))
        self.assertEqual(warnings[0].product_id, product_id)

    def test_cashier_cannot_list_or_open_full_stock(self):
        product_id = self.create_product()
        _, cashier_session = self.add_cashier_session()
        with self.assertRaises(auth.AuthorizationError):
            inventory.list_products(self.conn, cashier_session)
        with self.assertRaises(auth.AuthorizationError):
            inventory.get_product(self.conn, cashier_session, product_id)
        with self.assertRaises(auth.AuthorizationError):
            inventory.update_product(
                self.conn, cashier_session, product_id, selling_price_da=1
            )

    def test_cashier_cannot_create_or_restock_products(self):
        product_id = self.create_product()
        _, cashier_session = self.add_cashier_session()
        with self.assertRaises(auth.AuthorizationError):
            inventory.create_product(
                self.conn, cashier_session, "Rice", "KG", 10, 2, 100, 150
            )
        with self.assertRaises(auth.AuthorizationError):
            inventory.restock_product(self.conn, cashier_session, product_id, 5, 120)

    def test_cashier_cannot_adjust_or_archive_stock(self):
        product_id = self.create_product()
        _, cashier_session = self.add_cashier_session()
        with self.assertRaises(auth.AuthorizationError):
            inventory.adjust_stock(self.conn, cashier_session, product_id, 10, "Correction")
        with self.assertRaises(auth.AuthorizationError):
            inventory.archive_product(self.conn, cashier_session, product_id)

    def test_inactive_or_unknown_session_is_rejected(self):
        product_id = self.create_product()
        self.conn.execute(
            "UPDATE login_sessions SET logged_out_at = ?, close_reason = 'NORMAL' WHERE session_id = ?",
            (NOW, self.owner_session),
        )
        with self.assertRaises(auth.AuthorizationError):
            inventory.get_low_stock_products(self.conn, self.owner_session)
        with self.assertRaises(auth.AuthorizationError):
            inventory.list_products(self.conn, 999)


class AuditTests(InventoryTestCase):
    def test_product_creation_restock_and_adjustment_are_audited(self):
        product_id = self.create_product(quantity=10)
        restock_id = inventory.restock_product(
            self.conn, self.owner_session, product_id, 2, 115
        )
        inventory.adjust_stock(
            self.conn, self.owner_session, product_id, 11, "Physical count correction"
        )
        actions = [
            row[0] for row in self.conn.execute(
                "SELECT action FROM audit_logs ORDER BY audit_id"
            )
        ]
        self.assertEqual(
            actions,
            ["PRODUCT_CREATED", "PRODUCT_RESTOCKED", "STOCK_ADJUSTED"],
        )
        self.assertEqual(
            self.scalar(
                "SELECT COUNT(*) FROM audit_logs WHERE entity_id = ? AND entity_type = 'RESTOCK'",
                restock_id,
            ),
            1,
        )

    def test_archiving_product_is_audited(self):
        product_id = self.create_product()
        inventory.archive_product(self.conn, self.owner_session, product_id)
        row = self.conn.execute(
            "SELECT action, entity_type, entity_id FROM audit_logs ORDER BY audit_id DESC LIMIT 1"
        ).fetchone()
        self.assertEqual(row, ("PRODUCT_ARCHIVED", "PRODUCT", product_id))


class SearchSortArchiveTests(InventoryTestCase):
    def test_list_products_searches_name_and_barcode(self):
        sugar = self.create_product(name="Sugar", barcode="111")
        rice = self.create_product(name="Rice", barcode="222")
        self.assertEqual(
            [p.product_id for p in inventory.list_products(self.conn, self.owner_session, search="sug")],
            [sugar],
        )
        self.assertEqual(
            [p.product_id for p in inventory.list_products(self.conn, self.owner_session, search="222")],
            [rice],
        )

    def test_sort_by_name(self):
        self.create_product(name="Sugar")
        self.create_product(name="Apple")
        names = [p.name for p in inventory.list_products(self.conn, self.owner_session, sort_by="name")]
        self.assertEqual(names, ["Apple", "Sugar"])

    def test_sort_by_quantity(self):
        self.create_product(name="Sugar", quantity=20)
        self.create_product(name="Rice", quantity=5)
        products = inventory.list_products(self.conn, self.owner_session, sort_by="quantity")
        self.assertEqual([p.name for p in products], ["Rice", "Sugar"])

    def test_sort_by_recently_added(self):
        first = self.create_product(name="First")
        second = self.create_product(name="Second")
        products = inventory.list_products(
            self.conn, self.owner_session, sort_by="recently_added"
        )
        self.assertEqual({p.product_id for p in products}, {first, second})
        self.assertEqual(products[0].product_id, second)

    def test_sort_by_restock_date_puts_never_restocked_last(self):
        first = self.create_product(name="Never restocked")
        second = self.create_product(name="Restocked")
        inventory.restock_product(self.conn, self.owner_session, second, 1, 110)
        products = inventory.list_products(
            self.conn, self.owner_session, sort_by="restock_date"
        )
        self.assertEqual([p.product_id for p in products], [second, first])

    def test_invalid_sort_is_rejected(self):
        with self.assertRaises(ValueError):
            inventory.list_products(self.conn, self.owner_session, sort_by="barcode")

    def test_archive_preserves_product_and_history(self):
        product_id = self.create_product()
        inventory.archive_product(self.conn, self.owner_session, product_id)
        self.assertEqual(inventory.list_products(self.conn, self.owner_session), [])
        archived = inventory.get_product(
            self.conn, self.owner_session, product_id, include_archived=True
        )
        self.assertFalse(archived.is_active)
        self.assertEqual(
            self.scalar("SELECT COUNT(*) FROM price_history WHERE product_id = ?", product_id),
            2,
        )

    def test_archiving_missing_or_already_archived_product_is_rejected(self):
        product_id = self.create_product()
        inventory.archive_product(self.conn, self.owner_session, product_id)
        with self.assertRaises(inventory.ProductNotFoundError):
            inventory.archive_product(self.conn, self.owner_session, product_id)
        with self.assertRaises(inventory.ProductNotFoundError):
            inventory.archive_product(self.conn, self.owner_session, 999)

    def test_archive_is_not_physical_deletion(self):
        product_id = self.create_product()
        inventory.archive_product(self.conn, self.owner_session, product_id)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM products WHERE product_id = ?", product_id), 1)


if __name__ == "__main__":
    unittest.main()
