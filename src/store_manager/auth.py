"""Authentication, login sessions and role-based permissions.

This module uses the SQLite schema managed by :mod:`store_manager.database`.
It deliberately contains no GUI code or inventory/sales business operations.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
from dataclasses import dataclass
from typing import Final

from . import database as db


_PASSWORD_ALGORITHM: Final = "scrypt"
_SCRYPT_N: Final = 1 << 14
_SCRYPT_R: Final = 8
_SCRYPT_P: Final = 1
_SCRYPT_DKLEN: Final = 64
_SCRYPT_MAXMEM: Final = 64 * 1024 * 1024
_SALT_BYTES: Final = 16
_MIN_PASSWORD_LENGTH: Final = 8
_MAX_PASSWORD_LENGTH: Final = 1024

_CLOSE_REASONS: Final = {"NORMAL", "APP_SHUTDOWN"}

# These permission names are stable identifiers for later UI/service modules.
_ROLE_PERMISSIONS: Final = {
    "OWNER": frozenset(
        {
            "CAISSE",
            "PROCESS_REFUND",
            "WARNINGS",
            "INVENTORY_EXPORT",
            "SEND_INVENTORY_REPORT",
            "STOCK_MANAGEMENT",
            "STOCK_ADJUSTMENT",
            "SALES_HISTORY",
            "PROFIT",
            "CASHIER_MANAGEMENT",
            "DATABASE_EXPORT",
            "DATABASE_IMPORT",
            "SETTINGS",
        }
    ),
    "CASHIER": frozenset(
        {
            "CAISSE",
            "PROCESS_REFUND",
            "WARNINGS",
            "INVENTORY_EXPORT",
            "SEND_INVENTORY_REPORT",
        }
    ),
}


class AuthenticationError(Exception):
    """Base class for authentication and account errors."""


class InvalidCredentialsError(AuthenticationError):
    """The username/password pair is invalid or the account is inactive."""


class OwnerSetupError(AuthenticationError):
    """The initial owner setup cannot be completed."""


class AccountConflictError(AuthenticationError):
    """An account conflicts with an existing account or operation."""


class ActiveSessionExistsError(AuthenticationError):
    """Another user session is already active on this single-PC installation."""


class SessionNotActiveError(AuthenticationError):
    """The requested session does not exist or is already closed."""


class AuthorizationError(AuthenticationError):
    """The active account does not have permission for the requested operation."""


class CashierNotFoundError(AuthenticationError):
    """The requested cashier account does not exist or is not a cashier."""


@dataclass(frozen=True)
class AuthenticatedSession:
    """Safe user/session details returned after a successful login."""

    session_id: int
    user_id: int
    username: str
    display_name: str
    role: str
    logged_in_at: str


@dataclass(frozen=True)
class CashierAccount:
    """Cashier information safe to display; never includes a password hash."""

    user_id: int
    username: str
    display_name: str
    is_active: bool
    created_at: str
    updated_at: str


def owner_setup_required(conn: sqlite3.Connection) -> bool:
    """Return True only while the database has no user accounts."""
    return conn.execute("SELECT NOT EXISTS (SELECT 1 FROM users)").fetchone()[0] == 1


def create_owner(
    conn: sqlite3.Connection,
    username: str,
    display_name: str,
    password: str,
) -> int:
    """Create the first owner account during first-run setup.

    This operation is allowed only when the users table is empty. It does not
    create a login session; the caller should subsequently use ``login``.
    """
    username = _required_text(username, "username", 64)
    display_name = _required_text(display_name, "display name", 100)
    password_hash = _hash_password(password)
    now = db.utc_now()

    try:
        with db.transaction(conn):
            if not owner_setup_required(conn):
                raise OwnerSetupError("Initial owner has already been created")
            cursor = conn.execute(
                """INSERT INTO users
                   (username, display_name, password_hash, role, is_active,
                    created_at, updated_at)
                   VALUES (?, ?, ?, 'OWNER', 1, ?, ?)""",
                (username, display_name, password_hash, now, now),
            )
            user_id = int(cursor.lastrowid)
            _write_audit(
                conn,
                user_id,
                "OWNER_CREATED",
                entity_type="USER",
                entity_id=user_id,
                details={"username": username, "role": "OWNER"},
            )
            return user_id
    except sqlite3.IntegrityError as error:
        if _username_exists(conn, username):
            raise AccountConflictError("Username is already in use") from error
        raise


def login(
    conn: sqlite3.Connection,
    username: str,
    password: str,
) -> AuthenticatedSession:
    """Verify credentials and create the one permitted active login session.

    Call ``recover_stale_session`` once during application startup, before
    presenting the login screen, to close a session left open by a crash.
    """
    username = _required_text(username, "username", 64)
    if not isinstance(password, str) or not password:
        raise InvalidCredentialsError("Invalid username or password")

    row = conn.execute(
        """SELECT user_id, username, display_name, password_hash, role, is_active
           FROM users WHERE username = ? COLLATE NOCASE""",
        (username,),
    ).fetchone()
    if row is None or row[5] != 1 or not _verify_password(password, row[3]):
        raise InvalidCredentialsError("Invalid username or password")

    user_id, stored_username, display_name, stored_hash, role, _ = row
    now = db.utc_now()
    try:
        with db.transaction(conn):
            # Recheck credentials inside the write transaction so a concurrent
            # password reset/deactivation cannot create a session with stale data.
            current = conn.execute(
                """SELECT password_hash, is_active, username, display_name, role
                   FROM users WHERE user_id = ?""",
                (user_id,),
            ).fetchone()
            if (
                current is None
                or current[0] != stored_hash
                or current[1] != 1
                or current[2] != stored_username
                or current[3] != display_name
                or current[4] != role
            ):
                raise InvalidCredentialsError("Invalid username or password")

            if conn.execute(
                "SELECT 1 FROM login_sessions WHERE logged_out_at IS NULL LIMIT 1"
            ).fetchone():
                raise ActiveSessionExistsError(
                    "Another user session is active. Close or recover it before logging in."
                )

            cursor = conn.execute(
                """INSERT INTO login_sessions (user_id, logged_in_at)
                   VALUES (?, ?)""",
                (user_id, now),
            )
            session_id = int(cursor.lastrowid)
            _write_audit(
                conn,
                user_id,
                "LOGIN",
                entity_type="LOGIN_SESSION",
                entity_id=session_id,
                details={"username": stored_username, "role": role},
            )

        return AuthenticatedSession(
            session_id=session_id,
            user_id=int(user_id),
            username=str(stored_username),
            display_name=str(display_name),
            role=str(role),
            logged_in_at=now,
        )
    except sqlite3.IntegrityError as error:
        # The unique partial index is the final concurrency-safe guard.
        if conn.execute(
            "SELECT 1 FROM login_sessions WHERE logged_out_at IS NULL LIMIT 1"
        ).fetchone():
            raise ActiveSessionExistsError("Another user session is already active") from error
        raise


def logout(
    conn: sqlite3.Connection,
    session_id: int,
    close_reason: str = "NORMAL",
) -> None:
    """Close an active session and record the logout in the audit log.

    ``close_reason`` may be ``NORMAL`` or ``APP_SHUTDOWN``. Crash recovery is
    handled separately by ``recover_stale_session``.
    """
    if close_reason not in _CLOSE_REASONS:
        raise ValueError("close_reason must be NORMAL or APP_SHUTDOWN")
    now = db.utc_now()
    with db.transaction(conn):
        row = conn.execute(
            """SELECT user_id FROM login_sessions
               WHERE session_id = ? AND logged_out_at IS NULL""",
            (session_id,),
        ).fetchone()
        if row is None:
            raise SessionNotActiveError("Login session is not active")
        user_id = int(row[0])
        cursor = conn.execute(
            """UPDATE login_sessions
               SET logged_out_at = ?, close_reason = ?
               WHERE session_id = ? AND logged_out_at IS NULL""",
            (now, close_reason, session_id),
        )
        if cursor.rowcount != 1:
            raise SessionNotActiveError("Login session is not active")
        _write_audit(
            conn,
            user_id,
            "LOGOUT" if close_reason == "NORMAL" else "APP_SHUTDOWN",
            entity_type="LOGIN_SESSION",
            entity_id=session_id,
            details={"close_reason": close_reason},
        )


def recover_stale_session(conn: sqlite3.Connection) -> int | None:
    """Close a session left open by an unexpected application termination.

    Call once during startup before allowing a new login. The database design
    permits at most one active session, so at most one row can be returned.
    Returns the recovered session ID, or None if no session was left open.
    """
    now = db.utc_now()
    with db.transaction(conn):
        row = conn.execute(
            """SELECT session_id, user_id FROM login_sessions
               WHERE logged_out_at IS NULL LIMIT 1"""
        ).fetchone()
        if row is None:
            return None
        session_id, user_id = int(row[0]), int(row[1])
        conn.execute(
            """UPDATE login_sessions
               SET logged_out_at = ?, close_reason = 'RECOVERED_AFTER_CRASH'
               WHERE session_id = ? AND logged_out_at IS NULL""",
            (now, session_id),
        )
        _write_audit(
            conn,
            user_id,
            "SESSION_RECOVERED_AFTER_CRASH",
            entity_type="LOGIN_SESSION",
            entity_id=session_id,
            details={"close_reason": "RECOVERED_AFTER_CRASH"},
        )
        return session_id


def get_current_session(
    conn: sqlite3.Connection,
    session_id: int,
) -> AuthenticatedSession:
    """Return safe details for an active session or raise if it is not active."""
    row = conn.execute(
        """SELECT ls.session_id, u.user_id, u.username, u.display_name,
                  u.role, ls.logged_in_at
           FROM login_sessions ls
           JOIN users u ON u.user_id = ls.user_id
           WHERE ls.session_id = ? AND ls.logged_out_at IS NULL AND u.is_active = 1""",
        (session_id,),
    ).fetchone()
    if row is None:
        raise SessionNotActiveError("Login session is not active")
    return AuthenticatedSession(
        session_id=int(row[0]),
        user_id=int(row[1]),
        username=str(row[2]),
        display_name=str(row[3]),
        role=str(row[4]),
        logged_in_at=str(row[5]),
    )


def has_permission(
    conn: sqlite3.Connection,
    session_id: int,
    permission: str,
) -> bool:
    """Return whether the active session's role has the named permission.

    Unknown permission names and inactive sessions return False.
    """
    if not isinstance(permission, str):
        return False
    try:
        current = get_current_session(conn, session_id)
    except SessionNotActiveError:
        return False
    return permission.upper() in _ROLE_PERMISSIONS.get(current.role, frozenset())


def list_cashiers(
    conn: sqlite3.Connection,
    owner_session_id: int,
    *,
    include_inactive: bool = True,
) -> list[CashierAccount]:
    """List cashier accounts. Requires an active Owner session."""
    _require_owner(conn, owner_session_id)
    query = """SELECT user_id, username, display_name, is_active, created_at, updated_at
               FROM users WHERE role = 'CASHIER'"""
    if not include_inactive:
        query += " AND is_active = 1"
    query += " ORDER BY display_name COLLATE NOCASE, user_id"
    return [CashierAccount(*row[:3], bool(row[3]), row[4], row[5]) for row in conn.execute(query)]


def create_cashier(
    conn: sqlite3.Connection,
    owner_session_id: int,
    username: str,
    display_name: str,
    password: str,
) -> int:
    """Create a cashier account. Requires an active Owner session."""
    username = _required_text(username, "username", 64)
    display_name = _required_text(display_name, "display name", 100)
    password_hash = _hash_password(password)
    now = db.utc_now()
    try:
        with db.transaction(conn):
            owner = _require_owner(conn, owner_session_id)
            cursor = conn.execute(
                """INSERT INTO users
                   (username, display_name, password_hash, role, is_active,
                    created_at, updated_at)
                   VALUES (?, ?, ?, 'CASHIER', 1, ?, ?)""",
                (username, display_name, password_hash, now, now),
            )
            cashier_id = int(cursor.lastrowid)
            _write_audit(
                conn,
                owner.user_id,
                "CASHIER_CREATED",
                entity_type="USER",
                entity_id=cashier_id,
                details={"username": username},
            )
            return cashier_id
    except sqlite3.IntegrityError as error:
        if _username_exists(conn, username):
            raise AccountConflictError("Username is already in use") from error
        raise


def update_cashier(
    conn: sqlite3.Connection,
    owner_session_id: int,
    cashier_id: int,
    *,
    username: str | None = None,
    display_name: str | None = None,
) -> None:
    """Update a cashier's username and/or display name; never edits history."""
    if username is None and display_name is None:
        raise ValueError("Provide a username or display_name to update")
    if username is not None:
        username = _required_text(username, "username", 64)
    if display_name is not None:
        display_name = _required_text(display_name, "display name", 100)

    now = db.utc_now()
    try:
        with db.transaction(conn):
            owner = _require_owner(conn, owner_session_id)
            _get_cashier_row(conn, cashier_id)
            fields: list[str] = []
            values: list[object] = []
            if username is not None:
                fields.append("username = ?")
                values.append(username)
            if display_name is not None:
                fields.append("display_name = ?")
                values.append(display_name)
            fields.append("updated_at = ?")
            values.append(now)
            values.append(cashier_id)
            conn.execute(
                f"UPDATE users SET {', '.join(fields)} WHERE user_id = ? AND role = 'CASHIER'",
                values,
            )
            _write_audit(
                conn,
                owner.user_id,
                "CASHIER_UPDATED",
                entity_type="USER",
                entity_id=cashier_id,
                details={"username_changed": username is not None,
                         "display_name_changed": display_name is not None},
            )
    except sqlite3.IntegrityError as error:
        if username is not None and _username_exists(conn, username):
            raise AccountConflictError("Username is already in use") from error
        raise


def deactivate_cashier(
    conn: sqlite3.Connection,
    owner_session_id: int,
    cashier_id: int,
) -> None:
    """Deactivate a cashier while retaining all historical records."""
    now = db.utc_now()
    with db.transaction(conn):
        owner = _require_owner(conn, owner_session_id)
        _get_cashier_row(conn, cashier_id)
        conn.execute(
            """UPDATE users SET is_active = 0, updated_at = ?
               WHERE user_id = ? AND role = 'CASHIER'""",
            (now, cashier_id),
        )
        _write_audit(
            conn,
            owner.user_id,
            "CASHIER_DEACTIVATED",
            entity_type="USER",
            entity_id=cashier_id,
        )


def activate_cashier(
    conn: sqlite3.Connection,
    owner_session_id: int,
    cashier_id: int,
) -> None:
    """Reactivate a previously deactivated cashier account. Requires Owner."""
    now = db.utc_now()
    with db.transaction(conn):
        owner = _require_owner(conn, owner_session_id)
        _get_cashier_row(conn, cashier_id)
        conn.execute(
            "UPDATE users SET is_active = 1, updated_at = ? WHERE user_id = ? AND role = 'CASHIER'",
            (now, cashier_id),
        )
        _write_audit(
            conn,
            owner.user_id,
            "CASHIER_REACTIVATED",
            entity_type="USER",
            entity_id=cashier_id,
        )


def reset_cashier_password(
    conn: sqlite3.Connection,
    owner_session_id: int,
    cashier_id: int,
    new_password: str,
) -> None:
    """Set a new cashier password. Requires an active Owner session."""
    password_hash = _hash_password(new_password)
    now = db.utc_now()
    with db.transaction(conn):
        owner = _require_owner(conn, owner_session_id)
        _get_cashier_row(conn, cashier_id)
        conn.execute(
            "UPDATE users SET password_hash = ?, updated_at = ? WHERE user_id = ?",
            (password_hash, now, cashier_id),
        )
        _write_audit(
            conn,
            owner.user_id,
            "CASHIER_PASSWORD_RESET",
            entity_type="USER",
            entity_id=cashier_id,
        )


def _require_owner(
    conn: sqlite3.Connection,
    owner_session_id: int,
) -> AuthenticatedSession:
    try:
        current = get_current_session(conn, owner_session_id)
    except SessionNotActiveError as error:
        raise AuthorizationError("An active Owner session is required") from error
    if current.role != "OWNER":
        raise AuthorizationError("Only the Owner can manage cashier accounts")
    return current


def _get_cashier_row(conn: sqlite3.Connection, cashier_id: int):
    row = conn.execute(
        "SELECT user_id FROM users WHERE user_id = ? AND role = 'CASHIER'",
        (cashier_id,),
    ).fetchone()
    if row is None:
        raise CashierNotFoundError("Cashier account not found")
    return row


def _write_audit(
    conn: sqlite3.Connection,
    user_id: int | None,
    action: str,
    *,
    entity_type: str | None = None,
    entity_id: int | None = None,
    details: dict | None = None,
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
            db.utc_now(),
        ),
    )


def _username_exists(conn: sqlite3.Connection, username: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM users WHERE username = ? COLLATE NOCASE LIMIT 1",
        (username,),
    ).fetchone() is not None


def _required_text(value: str, field: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text")
    value = value.strip()
    if not value:
        raise ValueError(f"{field} cannot be empty")
    if len(value) > maximum:
        raise ValueError(f"{field} cannot exceed {maximum} characters")
    return value


def _hash_password(password: str) -> str:
    if not isinstance(password, str):
        raise ValueError("password must be text")
    if len(password) < _MIN_PASSWORD_LENGTH:
        raise ValueError(f"password must contain at least {_MIN_PASSWORD_LENGTH} characters")
    if len(password) > _MAX_PASSWORD_LENGTH:
        raise ValueError(f"password cannot exceed {_MAX_PASSWORD_LENGTH} characters")

    salt = secrets.token_bytes(_SALT_BYTES)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
        maxmem=_SCRYPT_MAXMEM,
    )
    return "$".join(
        (
            _PASSWORD_ALGORITHM,
            str(_SCRYPT_N),
            str(_SCRYPT_R),
            str(_SCRYPT_P),
            salt.hex(),
            digest.hex(),
        )
    )


def _verify_password(password: str, encoded_hash: str) -> bool:
    try:
        algorithm, n_text, r_text, p_text, salt_hex, digest_hex = encoded_hash.split("$")
        if (
            algorithm != _PASSWORD_ALGORITHM
            or int(n_text) != _SCRYPT_N
            or int(r_text) != _SCRYPT_R
            or int(p_text) != _SCRYPT_P
        ):
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
        if len(salt) != _SALT_BYTES or len(expected) != _SCRYPT_DKLEN:
            return False
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=_SCRYPT_N,
            r=_SCRYPT_R,
            p=_SCRYPT_P,
            dklen=_SCRYPT_DKLEN,
            maxmem=_SCRYPT_MAXMEM,
        )
        return hmac.compare_digest(actual, expected)
    except (AttributeError, TypeError, ValueError, UnicodeError):
        return False
