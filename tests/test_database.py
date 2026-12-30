import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from store_manager import database as db  # noqa: E402

NOW = "2026-01-01T00:00:00Z"

TABLES = {
    "users", "login_sessions", "products", "sales", "sale_items", "refunds",
    "refund_items", "restocks", "stock_movements", "price_history", "audit_logs",
    "app_settings", "schema_migrations",
}


def insert(conn, table, **values):
    columns = ", ".join(values)
    marks = ", ".join("?" * len(values))
    cursor = conn.execute(
        f"INSERT INTO {table} ({columns}) VALUES ({marks})", tuple(values.values())
    )
    return cursor.lastrowid


def add_user(conn, username="owner", role="OWNER", **extra):
    return insert(
        conn, "users", username=username, display_name="Test user",
        password_hash="test-hash", role=role, created_at=NOW, updated_at=NOW, **extra,
    )


def add_product(conn, **overrides):
    values = dict(
        name="Test product", unit="PIECE", quantity_base=10, minimum_quantity_base=2,
        latest_purchase_price_centi=100, average_purchase_cost_centi=100,
        selling_price_centi=150, created_at=NOW, updated_at=NOW,
    )
    values.update(overrides)
    return insert(conn, "products", **values)


class DatabaseTestCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "store.db"
        db.initialize_database(self.path)
        self.conn = db.connect(self.path)
        self.addCleanup(self.conn.close)  # runs before the folder cleanup

    def scalar(self, sql, *params):
        return self.conn.execute(sql, params).fetchone()[0]

    def names(self, kind):
        rows = self.conn.execute("SELECT name FROM sqlite_master WHERE type = ?", (kind,))
        return {name for (name,) in rows if not name.startswith("sqlite_")}

    def make_sale(self, receipt_number="R-1", product=None, user=None, session=None):
        if user is None:
            user = add_user(self.conn)
        if session is None:
            session = insert(self.conn, "login_sessions", user_id=user, logged_in_at=NOW)
        if product is None:
            product = add_product(self.conn)
        sale = insert(
            self.conn, "sales", receipt_number=receipt_number, user_id=user, session_id=session,
            sold_at=NOW, total_centi=300, amount_received_centi=500, change_centi=200,
        )
        item = insert(
            self.conn, "sale_items", sale_id=sale, product_id=product,
            product_name_snapshot="Test product", unit_snapshot="PIECE", quantity_base=2,
            selling_price_centi_per_unit=150, purchase_cost_centi_per_unit=100,
            line_total_centi=300, line_cost_centi=200,
        )
        return dict(user=user, session=session, product=product, sale=sale, item=item)

    def make_refund(self, ids):
        refund = insert(
            self.conn, "refunds", original_sale_id=ids["sale"], user_id=ids["user"],
            session_id=ids["session"], refunded_at=NOW, total_refund_centi=150,
        )
        item = insert(
            self.conn, "refund_items", refund_id=refund, sale_item_id=ids["item"],
            quantity_base=1, refund_amount_centi=150, cost_reversed_centi=100,
        )
        return dict(refund=refund, item=item)

    def make_restock(self, product, user):
        return insert(
            self.conn, "restocks", product_id=product, user_id=user,
            quantity_received_base=5, purchase_price_centi_per_unit=100,
            restocked_at=NOW,
        )


class InitializationTests(DatabaseTestCase):
    def test_all_13_tables_exist(self):
        self.assertEqual(self.names("table"), TABLES)

    def test_design_and_integrity_indexes_exist(self):
        indexes = self.names("index")
        expected = {
            "ux_users_username", "ux_products_barcode", "ux_login_sessions_single_active",
            "ux_stock_movements_sale_item", "ux_stock_movements_refund_item",
            "ux_stock_movements_restock", "ix_products_name", "ix_products_active_name",
            "ix_sales_sold_at", "ix_sales_user_sold_at", "ix_sale_items_sale",
            "ix_sale_items_product", "ix_refunds_sale", "ix_refund_items_sale_item",
            "ix_restocks_product", "ix_stock_movements_product", "ix_price_history_product",
            "ix_login_sessions_user", "ix_audit_logs_user",
        }
        self.assertTrue(expected.issubset(indexes))

    def test_schema_version_is_recorded(self):
        rows = self.conn.execute("SELECT version, description FROM schema_migrations")
        self.assertEqual(
            rows.fetchall(),
            [
                (1, "Initial schema"),
                (2, "Enforce session and stock movement integrity"),
            ],
        )
        self.assertEqual(db.validate_database(self.path), db.SCHEMA_VERSION)

    def test_connection_settings(self):
        self.assertEqual(self.scalar("PRAGMA foreign_keys"), 1)
        self.assertEqual(self.scalar("PRAGMA journal_mode"), "wal")
        self.assertEqual(self.scalar("PRAGMA busy_timeout"), 5000)
        self.assertEqual(self.scalar("PRAGMA synchronous"), 2)  # FULL

    def test_repeated_initialization_keeps_data(self):
        add_user(self.conn)
        db.initialize_database(self.path)
        db.initialize_database(self.path)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM users"), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM schema_migrations"), 2)

    def test_creates_missing_parent_folder(self):
        path = self.folder / "new" / "folder" / "store.db"
        db.initialize_database(path)
        self.assertEqual(db.validate_database(path), db.SCHEMA_VERSION)

    def test_path_with_special_characters(self):
        path = self.folder / "Épicerie محل #1 ?100%" / "store.db"
        if sys.platform == "win32":
            path = self.folder / "Épicerie محل #1 100%" / "store.db"  # no ? on Windows
        db.initialize_database(path)
        db.backup_database(path, path.with_name("copy.db"))
        self.assertTrue(path.is_file())
        self.assertEqual(db.validate_database(path.with_name("copy.db")), db.SCHEMA_VERSION)

    def test_connect_never_creates_a_database(self):
        missing = self.folder / "missing.db"
        with self.assertRaises(db.StoreDatabaseError):
            db.connect(missing)
        self.assertFalse(missing.exists())


class ConstraintTests(DatabaseTestCase):
    def rejects(self, function, *args, **kwargs):
        with self.assertRaises(sqlite3.IntegrityError):
            function(*args, **kwargs)

    def test_username_is_unique_ignoring_case(self):
        add_user(self.conn, "Owner")
        self.rejects(add_user, self.conn, "OWNER")

    def test_barcode_is_unique_when_present(self):
        add_product(self.conn, barcode="123")
        self.rejects(add_product, self.conn, barcode="123")
        self.rejects(add_product, self.conn, barcode="")
        add_product(self.conn)
        add_product(self.conn)  # several products may have no barcode

    def test_receipt_number_is_unique(self):
        ids = self.make_sale()
        self.rejects(
            insert, self.conn, "sales", receipt_number="R-1", user_id=ids["user"],
            session_id=ids["session"], sold_at=NOW, total_centi=0,
            amount_received_centi=0, change_centi=0,
        )

    def test_invalid_role_unit_and_boolean(self):
        self.rejects(add_user, self.conn, role="ADMIN")
        self.rejects(add_user, self.conn, is_active=2)
        self.rejects(add_product, self.conn, unit="LITRE")

    def test_product_unit_cannot_change(self):
        product = add_product(self.conn)
        self.rejects(
            self.conn.execute,
            "UPDATE products SET unit = 'KG' WHERE product_id = ?", (product,),
        )

    def test_invalid_product_quantities_and_prices(self):
        columns = (
            "quantity_base", "minimum_quantity_base", "latest_purchase_price_centi",
            "average_purchase_cost_centi", "selling_price_centi",
        )
        for column in columns:
            for value in (-1, 1.5, "abc"):
                with self.subTest(column=column, value=value):
                    self.rejects(add_product, self.conn, **{column: value})

    def test_kilograms_are_stored_as_grams(self):
        product = add_product(self.conn, unit="KG", quantity_base=1750)
        self.assertEqual(
            self.scalar("SELECT quantity_base FROM products WHERE product_id = ?", product),
            1750,
        )

    def test_sale_refund_and_restock_quantities_must_be_positive(self):
        ids = self.make_sale()
        refund = insert(
            self.conn, "refunds", original_sale_id=ids["sale"], user_id=ids["user"],
            session_id=ids["session"], refunded_at=NOW, total_refund_centi=0,
        )
        self.rejects(self.conn.execute, "UPDATE sale_items SET quantity_base = 0")
        self.rejects(
            insert, self.conn, "refund_items", refund_id=refund, sale_item_id=ids["item"],
            quantity_base=0, refund_amount_centi=0, cost_reversed_centi=0,
        )
        self.rejects(
            insert, self.conn, "restocks", product_id=ids["product"], user_id=ids["user"],
            quantity_received_base=0, purchase_price_centi_per_unit=100, restocked_at=NOW,
        )

    def test_sale_cash_amounts_must_balance(self):
        self.make_sale()
        self.rejects(self.conn.execute, "UPDATE sales SET change_centi = 199")
        self.rejects(
            self.conn.execute,
            "UPDATE sales SET amount_received_centi = 200, change_centi = -100",
        )

    def test_foreign_key_violations(self):
        self.rejects(insert, self.conn, "login_sessions", user_id=999, logged_in_at=NOW)
        ids = self.make_sale()
        self.rejects(self.conn.execute, "UPDATE sale_items SET product_id = 999")
        self.rejects(self.conn.execute, "DELETE FROM users WHERE user_id = ?", (ids["user"],))
        self.rejects(self.conn.execute, "DELETE FROM sales")

    def test_new_connections_enforce_foreign_keys(self):
        with closing(db.connect(self.path)) as other:
            self.rejects(insert, other, "login_sessions", user_id=999, logged_in_at=NOW)

    def test_stock_movement_rules(self):
        ids = self.make_sale()

        def move(**changes):
            values = dict(
                product_id=ids["product"], movement_type="SALE", quantity_before_base=10,
                quantity_change_base=-2, quantity_after_base=8, user_id=ids["user"],
                sale_item_id=ids["item"], created_at=NOW,
            )
            values.update(changes)
            return insert(self.conn, "stock_movements", **values)

        move()
        move(movement_type="ADJUSTMENT", sale_item_id=None, reason="Physical count")
        self.rejects(move, quantity_after_base=9)
        self.rejects(move, quantity_change_base=-11, quantity_after_base=-1)
        self.rejects(move, sale_item_id=None)
        self.rejects(move, movement_type="RESTOCK")
        self.rejects(move, movement_type="OTHER", sale_item_id=None)
        for movement_type in ("INITIAL_STOCK", "ADJUSTMENT"):
            for reason in (None, "  "):
                with self.subTest(movement_type=movement_type, reason=reason):
                    self.rejects(
                        move, movement_type=movement_type, sale_item_id=None, reason=reason
                    )


class SessionIntegrityTests(DatabaseTestCase):
    def rejects(self, function, *args, **kwargs):
        with self.assertRaises(sqlite3.IntegrityError):
            function(*args, **kwargs)

    def test_sale_user_must_match_session_owner_on_insert_and_update(self):
        ids = self.make_sale()
        other_user = add_user(self.conn, username="cashier", role="CASHIER")
        other_session = insert(
            self.conn, "login_sessions", user_id=other_user,
            logged_in_at=NOW, logged_out_at=NOW, close_reason="NORMAL",
        )

        self.rejects(
            insert, self.conn, "sales", receipt_number="R-2", user_id=ids["user"],
            session_id=other_session, sold_at=NOW, total_centi=0,
            amount_received_centi=0, change_centi=0,
        )
        self.rejects(
            self.conn.execute,
            "UPDATE sales SET session_id = ? WHERE sale_id = ?",
            (other_session, ids["sale"]),
        )
        self.rejects(
            self.conn.execute,
            "UPDATE sales SET user_id = ? WHERE sale_id = ?",
            (other_user, ids["sale"]),
        )

    def test_refund_user_must_match_session_owner_on_insert_and_update(self):
        ids = self.make_sale()
        other_user = add_user(self.conn, username="cashier", role="CASHIER")
        other_session = insert(
            self.conn, "login_sessions", user_id=other_user,
            logged_in_at=NOW, logged_out_at=NOW, close_reason="NORMAL",
        )
        self.rejects(
            insert, self.conn, "refunds", original_sale_id=ids["sale"],
            user_id=ids["user"], session_id=other_session, refunded_at=NOW,
            total_refund_centi=0,
        )
        refund = self.make_refund(ids)["refund"]
        self.rejects(
            self.conn.execute,
            "UPDATE refunds SET session_id = ? WHERE refund_id = ?",
            (other_session, refund),
        )
        self.rejects(
            self.conn.execute,
            "UPDATE refunds SET user_id = ? WHERE refund_id = ?",
            (other_user, refund),
        )

    def test_only_one_active_session_and_new_session_after_logout(self):
        first_user = add_user(self.conn)
        second_user = add_user(self.conn, username="cashier", role="CASHIER")
        first_session = insert(
            self.conn, "login_sessions", user_id=first_user, logged_in_at=NOW,
        )
        self.rejects(
            insert, self.conn, "login_sessions", user_id=second_user, logged_in_at=NOW,
        )
        self.conn.execute(
            "UPDATE login_sessions SET logged_out_at = ?, close_reason = 'NORMAL' "
            "WHERE session_id = ?",
            (NOW, first_session),
        )
        second_session = insert(
            self.conn, "login_sessions", user_id=second_user, logged_in_at=NOW,
        )
        self.assertIsInstance(second_session, int)

    def test_session_owner_cannot_change_after_it_has_a_transaction(self):
        ids = self.make_sale()
        other_user = add_user(self.conn, username="cashier", role="CASHIER")
        self.rejects(
            self.conn.execute,
            "UPDATE login_sessions SET user_id = ? WHERE session_id = ?",
            (other_user, ids["session"]),
        )


class RefundIntegrityTests(DatabaseTestCase):
    def rejects(self, function, *args, **kwargs):
        with self.assertRaises(sqlite3.IntegrityError):
            function(*args, **kwargs)

    def test_refund_items_must_belong_to_original_sale_on_insert_and_update(self):
        first = self.make_sale(receipt_number="R-1")
        second_product = add_product(self.conn, name="Other product")
        second = self.make_sale(
            receipt_number="R-2", product=second_product,
            user=first["user"], session=first["session"],
        )
        refund = insert(
            self.conn, "refunds", original_sale_id=first["sale"],
            user_id=first["user"], session_id=first["session"],
            refunded_at=NOW, total_refund_centi=150,
        )
        self.rejects(
            insert, self.conn, "refund_items", refund_id=refund,
            sale_item_id=second["item"], quantity_base=1,
            refund_amount_centi=150, cost_reversed_centi=100,
        )
        valid_item = insert(
            self.conn, "refund_items", refund_id=refund,
            sale_item_id=first["item"], quantity_base=1,
            refund_amount_centi=150, cost_reversed_centi=100,
        )
        self.rejects(
            self.conn.execute,
            "UPDATE refund_items SET sale_item_id = ? WHERE refund_item_id = ?",
            (second["item"], valid_item),
        )
        self.rejects(
            self.conn.execute,
            "UPDATE refunds SET original_sale_id = ? WHERE refund_id = ?",
            (second["sale"], refund),
        )


class StockMovementIntegrityTests(DatabaseTestCase):
    def rejects(self, function, *args, **kwargs):
        with self.assertRaises(sqlite3.IntegrityError):
            function(*args, **kwargs)

    def movement_values(self, product, user, movement_type, **source):
        values = dict(
            product_id=product, movement_type=movement_type,
            quantity_before_base=10, quantity_change_base=-1,
            quantity_after_base=9, user_id=user, created_at=NOW,
        )
        values.update(source)
        return values

    def test_sale_movement_product_match_and_duplicate_prevention(self):
        ids = self.make_sale()
        other_product = add_product(self.conn, name="Other product")
        self.rejects(
            insert, self.conn, "stock_movements",
            **self.movement_values(
                other_product, ids["user"], "SALE", sale_item_id=ids["item"],
            ),
        )
        movement = insert(
            self.conn, "stock_movements",
            **self.movement_values(
                ids["product"], ids["user"], "SALE", sale_item_id=ids["item"],
            ),
        )
        self.rejects(
            insert, self.conn, "stock_movements",
            **self.movement_values(
                ids["product"], ids["user"], "SALE", sale_item_id=ids["item"],
            ),
        )
        self.rejects(
            self.conn.execute,
            "UPDATE stock_movements SET product_id = ? WHERE movement_id = ?",
            (other_product, movement),
        )
        self.rejects(
            self.conn.execute,
            "UPDATE sale_items SET product_id = ? WHERE sale_item_id = ?",
            (other_product, ids["item"]),
        )

    def test_refund_movement_product_match_and_duplicate_prevention(self):
        ids = self.make_sale()
        refund = self.make_refund(ids)
        other_product = add_product(self.conn, name="Other product")
        self.rejects(
            insert, self.conn, "stock_movements",
            **self.movement_values(
                other_product, ids["user"], "REFUND", refund_item_id=refund["item"],
            ),
        )
        movement = insert(
            self.conn, "stock_movements",
            **self.movement_values(
                ids["product"], ids["user"], "REFUND", refund_item_id=refund["item"],
            ),
        )
        self.rejects(
            insert, self.conn, "stock_movements",
            **self.movement_values(
                ids["product"], ids["user"], "REFUND", refund_item_id=refund["item"],
            ),
        )
        self.rejects(
            self.conn.execute,
            "UPDATE stock_movements SET product_id = ? WHERE movement_id = ?",
            (other_product, movement),
        )
        other_item = insert(
            self.conn, "sale_items", sale_id=ids["sale"], product_id=other_product,
            product_name_snapshot="Other product", unit_snapshot="PIECE", quantity_base=1,
            selling_price_centi_per_unit=150, purchase_cost_centi_per_unit=100,
            line_total_centi=150, line_cost_centi=100,
        )
        self.rejects(
            self.conn.execute,
            "UPDATE refund_items SET sale_item_id = ? WHERE refund_item_id = ?",
            (other_item, refund["item"]),
        )

    def test_restock_movement_product_match_and_duplicate_prevention(self):
        ids = self.make_sale()
        other_product = add_product(self.conn, name="Other product")
        restock = self.make_restock(ids["product"], ids["user"])
        self.rejects(
            insert, self.conn, "stock_movements",
            **self.movement_values(
                other_product, ids["user"], "RESTOCK", restock_id=restock,
                quantity_change_base=5, quantity_after_base=15,
            ),
        )
        movement = insert(
            self.conn, "stock_movements",
            **self.movement_values(
                ids["product"], ids["user"], "RESTOCK", restock_id=restock,
                quantity_change_base=5, quantity_after_base=15,
            ),
        )
        self.rejects(
            insert, self.conn, "stock_movements",
            **self.movement_values(
                ids["product"], ids["user"], "RESTOCK", restock_id=restock,
                quantity_change_base=5, quantity_after_base=15,
            ),
        )
        self.rejects(
            self.conn.execute,
            "UPDATE stock_movements SET product_id = ? WHERE movement_id = ?",
            (other_product, movement),
        )
        self.rejects(
            self.conn.execute,
            "UPDATE restocks SET product_id = ? WHERE restock_id = ?",
            (other_product, restock),
        )

    def test_existing_product_unit_immutability_is_preserved(self):
        product = add_product(self.conn)
        self.rejects(
            self.conn.execute,
            "UPDATE products SET unit = 'KG' WHERE product_id = ?", (product,),
        )


class TransactionTests(DatabaseTestCase):
    def count_from_new_connection(self):
        with closing(db.connect(self.path)) as other:
            return other.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def test_commit(self):
        with db.transaction(self.conn):
            add_user(self.conn)
            self.assertEqual(self.count_from_new_connection(), 0)
        self.assertEqual(self.count_from_new_connection(), 1)

    def test_rollback_on_python_error(self):
        with self.assertRaises(RuntimeError):
            with db.transaction(self.conn):
                add_user(self.conn)
                raise RuntimeError("stop")
        self.assertFalse(self.conn.in_transaction)
        self.assertEqual(self.count_from_new_connection(), 0)

    def test_rollback_on_constraint_error(self):
        with self.assertRaises(sqlite3.IntegrityError):
            with db.transaction(self.conn):
                add_user(self.conn)
                add_user(self.conn)
        self.assertEqual(self.count_from_new_connection(), 0)


class BackupTests(DatabaseTestCase):
    def test_backup_is_valid_complete_and_single_file(self):
        add_user(self.conn)
        target = self.folder / "backups" / "copy.db"
        self.assertEqual(db.backup_database(self.path, target), target)
        self.assertEqual(db.validate_database(target), db.SCHEMA_VERSION)
        self.assertEqual([p.name for p in target.parent.iterdir()], ["copy.db"])
        with closing(db.connect(target)) as copy:
            self.assertEqual(copy.execute("SELECT username FROM users").fetchall(), [("owner",)])

    def test_backup_leaves_out_uncommitted_changes(self):
        target = self.folder / "copy.db"
        with db.transaction(self.conn):
            add_user(self.conn)
            db.backup_database(self.path, target)
        with closing(db.connect(target)) as copy:
            self.assertEqual(copy.execute("SELECT COUNT(*) FROM users").fetchone()[0], 0)

    def test_backup_never_overwrites(self):
        target = self.folder / "copy.db"
        target.write_bytes(b"keep me")
        with self.assertRaises(db.StoreDatabaseError):
            db.backup_database(self.path, target)
        with self.assertRaises(db.StoreDatabaseError):
            db.backup_database(self.path, self.path)
        self.assertEqual(target.read_bytes(), b"keep me")

    def test_invalid_backup_is_not_kept(self):
        self.conn.execute("DROP INDEX ix_sales_sold_at")
        target = self.folder / "backups" / "copy.db"
        with self.assertRaises(db.StoreDatabaseError):
            db.backup_database(self.path, target)
        self.assertEqual(list(target.parent.iterdir()), [])

    def test_validation_finds_broken_foreign_keys(self):
        self.conn.execute("PRAGMA foreign_keys = OFF")
        insert(self.conn, "login_sessions", user_id=999, logged_in_at=NOW)
        with self.assertRaisesRegex(db.StoreDatabaseError, "Foreign key"):
            db.validate_database(self.path)


class PreservationTests(DatabaseTestCase):
    def assert_refused_and_unchanged(self, path, error=db.StoreDatabaseError):
        before = path.read_bytes()
        with self.assertRaises(error):
            db.initialize_database(path)
        with self.assertRaises(error):
            db.validate_database(path)
        self.assertEqual(path.read_bytes(), before)

    def test_file_that_is_not_a_database(self):
        path = self.folder / "other.db"
        path.write_bytes(b"not a database " * 100)
        self.assert_refused_and_unchanged(path)

    def test_empty_file(self):
        path = self.folder / "empty.db"
        path.touch()
        self.assert_refused_and_unchanged(path)

    def test_database_of_another_application(self):
        path = self.folder / "other.db"
        with closing(sqlite3.connect(path)) as other:
            other.execute("CREATE TABLE notes (body TEXT)")
        self.assert_refused_and_unchanged(path)

    def test_damaged_database(self):
        self.conn.close()  # moves the WAL contents into the main file
        data = bytearray(self.path.read_bytes())
        data[4096:8192] = b"\xff" * 4096
        self.path.write_bytes(data)
        self.assert_refused_and_unchanged(self.path)

    def test_newer_schema_is_rejected(self):
        insert(self.conn, "schema_migrations", version=99, description="Future", applied_at=NOW)
        self.conn.close()
        self.assert_refused_and_unchanged(self.path, db.UnsupportedSchemaError)

    def test_missing_database_with_leftover_journal(self):
        path = self.folder / "gone.db"
        journal = self.folder / "gone.db-wal"
        journal.write_bytes(b"leftover")
        with self.assertRaises(db.StoreDatabaseError):
            db.initialize_database(path)
        self.assertFalse(path.exists())
        self.assertEqual(journal.read_bytes(), b"leftover")

    def test_version_1_with_multiple_active_sessions_is_not_migrated_or_changed(self):
        legacy_path = self.folder / "legacy-multiple-sessions.db"
        with mock.patch.multiple(db, MIGRATIONS=(db.MIGRATIONS[0],), SCHEMA_VERSION=1):
            db.initialize_database(legacy_path)
            with closing(db.connect(legacy_path)) as old:
                first = add_user(old)
                second = add_user(old, username="cashier", role="CASHIER")
                insert(old, "login_sessions", user_id=first, logged_in_at=NOW)
                insert(old, "login_sessions", user_id=second, logged_in_at=NOW)
            self.assertEqual(db.validate_database(legacy_path), 1)

        before = legacy_path.read_bytes()
        with self.assertRaisesRegex(db.StoreDatabaseError, "more than one active"):
            db.initialize_database(legacy_path)
        self.assertEqual(legacy_path.read_bytes(), before)
        self.assertEqual(db.validate_database(legacy_path), 1)

    def test_version_1_database_upgrades_to_version_2_and_preserves_data(self):
        legacy_path = self.folder / "legacy.db"
        with mock.patch.multiple(db, MIGRATIONS=(db.MIGRATIONS[0],), SCHEMA_VERSION=1):
            db.initialize_database(legacy_path)
            with closing(db.connect(legacy_path)) as old:
                user = add_user(old)
                insert(old, "login_sessions", user_id=user, logged_in_at=NOW)
            self.assertEqual(db.validate_database(legacy_path), 1)

        db.initialize_database(legacy_path)
        self.assertEqual(db.validate_database(legacy_path), 2)
        with closing(db.connect(legacy_path)) as upgraded:
            self.assertEqual(upgraded.execute("SELECT COUNT(*) FROM users").fetchone()[0], 1)
            self.assertEqual(
                upgraded.execute("SELECT COUNT(*) FROM login_sessions").fetchone()[0], 1
            )

    def patched_migration(self, *statements):
        version = db.SCHEMA_VERSION + 1
        migrations = db.MIGRATIONS + ((version, "Test migration", statements),)
        return mock.patch.multiple(db, MIGRATIONS=migrations, SCHEMA_VERSION=version)

    def test_upgrade_keeps_data(self):
        add_user(self.conn)
        with self.patched_migration("ALTER TABLE users ADD COLUMN note TEXT"):
            db.initialize_database(self.path)
            self.assertEqual(db.validate_database(self.path), db.SCHEMA_VERSION)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM users"), 1)

    def test_failed_upgrade_is_rolled_back(self):
        add_user(self.conn)
        with self.patched_migration("ALTER TABLE users ADD COLUMN note TEXT", "NOT SQL"):
            with self.assertRaises(db.StoreDatabaseError):
                db.initialize_database(self.path)
        self.assertEqual(db.validate_database(self.path), db.SCHEMA_VERSION)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM users"), 1)


if __name__ == "__main__":
    unittest.main()
