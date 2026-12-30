import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from store_manager import auth, database as db  # noqa: E402


PASSWORD = "correct-horse-battery"


class AuthTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.db_path = Path(temporary.name) / "store.db"
        db.initialize_database(self.db_path)
        self.conn = db.connect(self.db_path)
        self.addCleanup(self.conn.close)
        self.owner_id = auth.create_owner(
            self.conn, "owner", "Store Owner", PASSWORD
        )
        self.owner_session = auth.login(self.conn, "OWNER", PASSWORD)

    def login_cashier(self, username="cashier", password=PASSWORD, display_name="Cashier"):
        cashier_id = auth.create_cashier(
            self.conn, self.owner_session.session_id, username, display_name, password
        )
        auth.logout(self.conn, self.owner_session.session_id)
        cashier_session = auth.login(self.conn, username, password)
        return cashier_id, cashier_session


class OwnerSetupTests(AuthTestCase):
    def test_owner_setup_required_before_first_owner(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "empty.db"
            db.initialize_database(path)
            with closing(db.connect(path)) as conn:
                self.assertTrue(auth.owner_setup_required(conn))
                auth.create_owner(conn, "first", "First Owner", PASSWORD)
                self.assertFalse(auth.owner_setup_required(conn))

    def test_only_first_owner_can_be_created(self):
        with self.assertRaises(auth.OwnerSetupError):
            auth.create_owner(self.conn, "second", "Second Owner", PASSWORD)

    def test_owner_password_is_not_stored_as_plaintext(self):
        stored = self.conn.execute(
            "SELECT password_hash FROM users WHERE user_id = ?", (self.owner_id,)
        ).fetchone()[0]
        self.assertNotEqual(stored, PASSWORD)
        self.assertTrue(stored.startswith("scrypt$"))

    def test_password_hashes_use_independent_salts(self):
        first = self.conn.execute(
            "SELECT password_hash FROM users WHERE user_id = ?", (self.owner_id,)
        ).fetchone()[0]
        # Create the second account while the Owner session is active.
        cashier_id = auth.create_cashier(
            self.conn, self.owner_session.session_id, "cashier", "Cashier", PASSWORD
        )
        second = self.conn.execute(
            "SELECT password_hash FROM users WHERE user_id = ?", (cashier_id,)
        ).fetchone()[0]
        self.assertNotEqual(first, second)

    def test_password_minimum_length_is_checked(self):
        with self.assertRaises(ValueError):
            auth.create_cashier(
                self.conn, self.owner_session.session_id, "short", "Short", "123"
            )


class LoginTests(AuthTestCase):
    def test_successful_login_creates_session(self):
        auth.logout(self.conn, self.owner_session.session_id)
        session = auth.login(self.conn, "owner", PASSWORD)
        self.assertEqual(session.user_id, self.owner_id)
        self.assertEqual(session.role, "OWNER")
        row = self.conn.execute(
            "SELECT user_id, logged_out_at FROM login_sessions WHERE session_id = ?",
            (session.session_id,),
        ).fetchone()
        self.assertEqual(row, (self.owner_id, None))

    def test_username_is_case_insensitive(self):
        auth.logout(self.conn, self.owner_session.session_id)
        session = auth.login(self.conn, "OwNeR", PASSWORD)
        self.assertEqual(session.user_id, self.owner_id)

    def test_wrong_password_is_rejected(self):
        auth.logout(self.conn, self.owner_session.session_id)
        with self.assertRaises(auth.InvalidCredentialsError):
            auth.login(self.conn, "owner", "incorrect-password")

    def test_unknown_username_is_rejected(self):
        auth.logout(self.conn, self.owner_session.session_id)
        with self.assertRaises(auth.InvalidCredentialsError):
            auth.login(self.conn, "missing", PASSWORD)

    def test_deactivated_user_cannot_login(self):
        cashier_id = auth.create_cashier(
            self.conn, self.owner_session.session_id, "cashier", "Cashier", PASSWORD
        )
        auth.deactivate_cashier(self.conn, self.owner_session.session_id, cashier_id)
        auth.logout(self.conn, self.owner_session.session_id)
        with self.assertRaises(auth.InvalidCredentialsError):
            auth.login(self.conn, "cashier", PASSWORD)

    def test_second_active_session_is_rejected(self):
        cashier_id = auth.create_cashier(
            self.conn, self.owner_session.session_id, "cashier", "Cashier", PASSWORD
        )
        with self.assertRaises(auth.ActiveSessionExistsError):
            auth.login(self.conn, "cashier", PASSWORD)
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM login_sessions WHERE logged_out_at IS NULL"
            ).fetchone()[0],
            1,
        )
        self.assertIsNotNone(cashier_id)

    def test_login_allowed_after_previous_session_closes(self):
        cashier_id = auth.create_cashier(
            self.conn, self.owner_session.session_id, "cashier", "Cashier", PASSWORD
        )
        auth.logout(self.conn, self.owner_session.session_id)
        session = auth.login(self.conn, "cashier", PASSWORD)
        self.assertEqual(session.user_id, cashier_id)

    def test_empty_password_is_rejected(self):
        auth.logout(self.conn, self.owner_session.session_id)
        with self.assertRaises(auth.InvalidCredentialsError):
            auth.login(self.conn, "owner", "")


class SessionTests(AuthTestCase):
    def test_logout_closes_session_and_records_audit(self):
        session_id = self.owner_session.session_id
        auth.logout(self.conn, session_id)
        row = self.conn.execute(
            "SELECT logged_out_at, close_reason FROM login_sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        self.assertIsNotNone(row[0])
        self.assertEqual(row[1], "NORMAL")
        audit = self.conn.execute(
            "SELECT action FROM audit_logs WHERE entity_type = 'LOGIN_SESSION' "
            "AND entity_id = ? ORDER BY audit_id",
            (session_id,),
        ).fetchall()
        self.assertEqual([row[0] for row in audit], ["LOGIN", "LOGOUT"])

    def test_double_logout_is_rejected(self):
        auth.logout(self.conn, self.owner_session.session_id)
        with self.assertRaises(auth.SessionNotActiveError):
            auth.logout(self.conn, self.owner_session.session_id)

    def test_app_shutdown_close_reason(self):
        auth.logout(self.conn, self.owner_session.session_id, "APP_SHUTDOWN")
        reason = self.conn.execute(
            "SELECT close_reason FROM login_sessions WHERE session_id = ?",
            (self.owner_session.session_id,),
        ).fetchone()[0]
        self.assertEqual(reason, "APP_SHUTDOWN")

    def test_recovery_closes_stale_session_and_logs_event(self):
        session_id = self.owner_session.session_id
        recovered = auth.recover_stale_session(self.conn)
        self.assertEqual(recovered, session_id)
        row = self.conn.execute(
            "SELECT logged_out_at, close_reason FROM login_sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        self.assertIsNotNone(row[0])
        self.assertEqual(row[1], "RECOVERED_AFTER_CRASH")
        action = self.conn.execute(
            "SELECT action FROM audit_logs WHERE entity_type = 'LOGIN_SESSION' "
            "AND entity_id = ? ORDER BY audit_id DESC LIMIT 1",
            (session_id,),
        ).fetchone()[0]
        self.assertEqual(action, "SESSION_RECOVERED_AFTER_CRASH")

    def test_recovery_with_no_active_session_returns_none(self):
        auth.logout(self.conn, self.owner_session.session_id)
        self.assertIsNone(auth.recover_stale_session(self.conn))

    def test_invalid_recovery_reason_cannot_be_used_in_logout(self):
        with self.assertRaises(ValueError):
            auth.logout(
                self.conn, self.owner_session.session_id, "RECOVERED_AFTER_CRASH"
            )

    def test_current_session_returns_safe_user_data(self):
        current = auth.get_current_session(self.conn, self.owner_session.session_id)
        self.assertEqual(current.username, "owner")
        self.assertEqual(current.role, "OWNER")
        self.assertFalse(hasattr(current, "password_hash"))

    def test_closed_session_is_not_current(self):
        auth.logout(self.conn, self.owner_session.session_id)
        with self.assertRaises(auth.SessionNotActiveError):
            auth.get_current_session(self.conn, self.owner_session.session_id)


class PermissionTests(AuthTestCase):
    def test_owner_has_all_defined_permissions(self):
        for permission in (
            "CAISSE", "PROCESS_REFUND", "WARNINGS", "INVENTORY_EXPORT", "SEND_INVENTORY_REPORT",
            "STOCK_MANAGEMENT", "STOCK_ADJUSTMENT", "SALES_HISTORY", "PROFIT",
            "CASHIER_MANAGEMENT", "DATABASE_EXPORT", "DATABASE_IMPORT", "SETTINGS",
        ):
            with self.subTest(permission=permission):
                self.assertTrue(
                    auth.has_permission(self.conn, self.owner_session.session_id, permission)
                )

    def test_cashier_has_only_approved_permissions(self):
        _, cashier_session = self.login_cashier()
        allowed = {"CAISSE", "PROCESS_REFUND", "WARNINGS", "INVENTORY_EXPORT", "SEND_INVENTORY_REPORT"}
        denied = {
            "STOCK_MANAGEMENT", "STOCK_ADJUSTMENT", "SALES_HISTORY", "PROFIT",
            "CASHIER_MANAGEMENT", "DATABASE_EXPORT", "DATABASE_IMPORT", "SETTINGS",
        }
        for permission in allowed:
            with self.subTest(permission=permission):
                self.assertTrue(auth.has_permission(self.conn, cashier_session.session_id, permission))
        for permission in denied:
            with self.subTest(permission=permission):
                self.assertFalse(auth.has_permission(self.conn, cashier_session.session_id, permission))

    def test_unknown_permission_is_denied(self):
        self.assertFalse(
            auth.has_permission(self.conn, self.owner_session.session_id, "NOT_A_PERMISSION")
        )

    def test_closed_session_has_no_permissions(self):
        auth.logout(self.conn, self.owner_session.session_id)
        self.assertFalse(auth.has_permission(self.conn, self.owner_session.session_id, "CAISSE"))


class CashierManagementTests(AuthTestCase):
    def test_owner_can_create_and_list_cashier(self):
        cashier_id = auth.create_cashier(
            self.conn, self.owner_session.session_id, "ahmed", "Ahmed", PASSWORD
        )
        accounts = auth.list_cashiers(self.conn, self.owner_session.session_id)
        self.assertEqual(len(accounts), 1)
        self.assertEqual(accounts[0].user_id, cashier_id)
        self.assertEqual(accounts[0].username, "ahmed")
        self.assertFalse(hasattr(accounts[0], "password_hash"))

    def test_cashier_cannot_create_cashier(self):
        _, cashier_session = self.login_cashier()
        with self.assertRaises(auth.AuthorizationError):
            auth.create_cashier(
                self.conn, cashier_session.session_id, "other", "Other", PASSWORD
            )

    def test_cashier_cannot_list_cashiers(self):
        _, cashier_session = self.login_cashier()
        with self.assertRaises(auth.AuthorizationError):
            auth.list_cashiers(self.conn, cashier_session.session_id)

    def test_owner_can_update_cashier(self):
        cashier_id = auth.create_cashier(
            self.conn, self.owner_session.session_id, "old", "Old Name", PASSWORD
        )
        auth.update_cashier(
            self.conn, self.owner_session.session_id, cashier_id,
            username="new", display_name="New Name",
        )
        row = self.conn.execute(
            "SELECT username, display_name FROM users WHERE user_id = ?", (cashier_id,)
        ).fetchone()
        self.assertEqual(row, ("new", "New Name"))

    def test_update_cashier_requires_a_change(self):
        cashier_id = auth.create_cashier(
            self.conn, self.owner_session.session_id, "cashier", "Cashier", PASSWORD
        )
        with self.assertRaises(ValueError):
            auth.update_cashier(self.conn, self.owner_session.session_id, cashier_id)

    def test_duplicate_cashier_username_is_rejected(self):
        auth.create_cashier(
            self.conn, self.owner_session.session_id, "cashier", "Cashier", PASSWORD
        )
        with self.assertRaises(auth.AccountConflictError):
            auth.create_cashier(
                self.conn, self.owner_session.session_id, "CASHIER", "Other", PASSWORD
            )

    def test_owner_can_reset_cashier_password(self):
        cashier_id = auth.create_cashier(
            self.conn, self.owner_session.session_id, "cashier", "Cashier", PASSWORD
        )
        auth.reset_cashier_password(
            self.conn, self.owner_session.session_id, cashier_id, "new-secure-password"
        )
        auth.logout(self.conn, self.owner_session.session_id)
        with self.assertRaises(auth.InvalidCredentialsError):
            auth.login(self.conn, "cashier", PASSWORD)
        cashier_session = auth.login(self.conn, "cashier", "new-secure-password")
        self.assertEqual(cashier_session.user_id, cashier_id)

    def test_owner_can_deactivate_cashier_and_history_is_preserved(self):
        cashier_id = auth.create_cashier(
            self.conn, self.owner_session.session_id, "cashier", "Cashier", PASSWORD
        )
        auth.deactivate_cashier(self.conn, self.owner_session.session_id, cashier_id)
        row = self.conn.execute(
            "SELECT is_active FROM users WHERE user_id = ?", (cashier_id,)
        ).fetchone()
        self.assertEqual(row[0], 0)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM users WHERE user_id = ?", (cashier_id,)).fetchone()[0],
            1,
        )

    def test_cashier_cannot_deactivate_another_cashier(self):
        cashier_id, cashier_session = self.login_cashier()
        with self.assertRaises(auth.AuthorizationError):
            auth.deactivate_cashier(self.conn, cashier_session.session_id, cashier_id)

    def test_owner_cannot_manage_a_non_cashier_as_cashier(self):
        with self.assertRaises(auth.CashierNotFoundError):
            auth.deactivate_cashier(
                self.conn, self.owner_session.session_id, self.owner_id
            )

    def test_inactive_cashier_is_excluded_when_requested(self):
        cashier_id = auth.create_cashier(
            self.conn, self.owner_session.session_id, "cashier", "Cashier", PASSWORD
        )
        auth.deactivate_cashier(self.conn, self.owner_session.session_id, cashier_id)
        self.assertEqual(
            auth.list_cashiers(
                self.conn, self.owner_session.session_id, include_inactive=False
            ),
            [],
        )


if __name__ == "__main__":
    unittest.main()
