"""SQLite foundation: connections, schema, migrations, backup and validation.

Follows database-design.md. Business rules belong in the service modules.
"""

import os
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

BUSY_TIMEOUT_MS = 5000


class StoreDatabaseError(Exception):
    """The database cannot be opened, backed up or validated."""


class UnsupportedSchemaError(StoreDatabaseError):
    """The database was created by a newer version of the application."""


# STRICT tables reject values such as 1.5 in the integer quantity and money columns.
_MIGRATION_1 = (
    """
    CREATE TABLE users (
        user_id       INTEGER PRIMARY KEY,
        username      TEXT    NOT NULL COLLATE NOCASE,
        display_name  TEXT    NOT NULL,
        password_hash TEXT    NOT NULL,
        role          TEXT    NOT NULL CHECK (role IN ('OWNER', 'CASHIER')),
        is_active     INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
        created_at    TEXT    NOT NULL,
        updated_at    TEXT    NOT NULL
    ) STRICT
    """,
    """
    CREATE TABLE login_sessions (
        session_id    INTEGER PRIMARY KEY,
        user_id       INTEGER NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
        logged_in_at  TEXT    NOT NULL,
        logged_out_at TEXT,
        close_reason  TEXT    CHECK (close_reason IN
                              ('NORMAL', 'APP_SHUTDOWN', 'RECOVERED_AFTER_CRASH'))
    ) STRICT
    """,
    """
    CREATE TABLE products (
        product_id                  INTEGER PRIMARY KEY,
        name                        TEXT    NOT NULL,
        barcode                     TEXT    CHECK (trim(barcode) <> ''),
        unit                        TEXT    NOT NULL CHECK (unit IN ('KG', 'PIECE')),
        quantity_base               INTEGER NOT NULL CHECK (quantity_base >= 0),
        minimum_quantity_base       INTEGER NOT NULL CHECK (minimum_quantity_base >= 0),
        latest_purchase_price_centi INTEGER NOT NULL CHECK (latest_purchase_price_centi >= 0),
        average_purchase_cost_centi INTEGER NOT NULL CHECK (average_purchase_cost_centi >= 0),
        selling_price_centi         INTEGER NOT NULL CHECK (selling_price_centi >= 0),
        last_restock_at             TEXT,
        is_active                   INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
        created_at                  TEXT    NOT NULL,
        updated_at                  TEXT    NOT NULL
    ) STRICT
    """,
    """
    CREATE TABLE sales (
        sale_id               INTEGER PRIMARY KEY,
        receipt_number        TEXT    NOT NULL UNIQUE,
        user_id               INTEGER NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
        session_id            INTEGER NOT NULL
                              REFERENCES login_sessions (session_id) ON DELETE RESTRICT,
        sold_at               TEXT    NOT NULL,
        total_centi           INTEGER NOT NULL CHECK (total_centi >= 0),
        amount_received_centi INTEGER NOT NULL CHECK (amount_received_centi >= 0),
        change_centi          INTEGER NOT NULL CHECK (change_centi >= 0),
        CHECK (amount_received_centi = total_centi + change_centi)
    ) STRICT
    """,
    """
    CREATE TABLE sale_items (
        sale_item_id                 INTEGER PRIMARY KEY,
        sale_id                      INTEGER NOT NULL
                                     REFERENCES sales (sale_id) ON DELETE RESTRICT,
        product_id                   INTEGER NOT NULL
                                     REFERENCES products (product_id) ON DELETE RESTRICT,
        product_name_snapshot        TEXT    NOT NULL,
        unit_snapshot                TEXT    NOT NULL CHECK (unit_snapshot IN ('KG', 'PIECE')),
        quantity_base                INTEGER NOT NULL CHECK (quantity_base > 0),
        selling_price_centi_per_unit INTEGER NOT NULL CHECK (selling_price_centi_per_unit >= 0),
        purchase_cost_centi_per_unit INTEGER NOT NULL CHECK (purchase_cost_centi_per_unit >= 0),
        line_total_centi             INTEGER NOT NULL CHECK (line_total_centi >= 0),
        line_cost_centi              INTEGER NOT NULL CHECK (line_cost_centi >= 0)
    ) STRICT
    """,
    """
    CREATE TABLE refunds (
        refund_id          INTEGER PRIMARY KEY,
        original_sale_id   INTEGER NOT NULL REFERENCES sales (sale_id) ON DELETE RESTRICT,
        user_id            INTEGER NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
        session_id         INTEGER NOT NULL
                           REFERENCES login_sessions (session_id) ON DELETE RESTRICT,
        refunded_at        TEXT    NOT NULL,
        total_refund_centi INTEGER NOT NULL CHECK (total_refund_centi >= 0)
    ) STRICT
    """,
    """
    CREATE TABLE refund_items (
        refund_item_id      INTEGER PRIMARY KEY,
        refund_id           INTEGER NOT NULL
                            REFERENCES refunds (refund_id) ON DELETE RESTRICT,
        sale_item_id        INTEGER NOT NULL
                            REFERENCES sale_items (sale_item_id) ON DELETE RESTRICT,
        quantity_base       INTEGER NOT NULL CHECK (quantity_base > 0),
        refund_amount_centi INTEGER NOT NULL CHECK (refund_amount_centi >= 0),
        cost_reversed_centi INTEGER NOT NULL CHECK (cost_reversed_centi >= 0)
    ) STRICT
    """,
    """
    CREATE TABLE restocks (
        restock_id                         INTEGER PRIMARY KEY,
        product_id                         INTEGER NOT NULL
                                           REFERENCES products (product_id) ON DELETE RESTRICT,
        user_id                            INTEGER NOT NULL
                                           REFERENCES users (user_id) ON DELETE RESTRICT,
        quantity_received_base             INTEGER NOT NULL CHECK (quantity_received_base > 0),
        purchase_price_centi_per_unit      INTEGER NOT NULL
                                           CHECK (purchase_price_centi_per_unit >= 0),
        selling_price_after_centi_per_unit INTEGER
                                           CHECK (selling_price_after_centi_per_unit >= 0),
        restocked_at                       TEXT    NOT NULL,
        note                               TEXT
    ) STRICT
    """,
    """
    CREATE TABLE stock_movements (
        movement_id          INTEGER PRIMARY KEY,
        product_id           INTEGER NOT NULL
                             REFERENCES products (product_id) ON DELETE RESTRICT,
        movement_type        TEXT    NOT NULL,
        quantity_before_base INTEGER NOT NULL CHECK (quantity_before_base >= 0),
        quantity_change_base INTEGER NOT NULL,
        quantity_after_base  INTEGER NOT NULL CHECK (quantity_after_base >= 0),
        user_id              INTEGER NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
        sale_item_id         INTEGER
                             REFERENCES sale_items (sale_item_id) ON DELETE RESTRICT,
        refund_item_id       INTEGER
                             REFERENCES refund_items (refund_item_id) ON DELETE RESTRICT,
        restock_id           INTEGER REFERENCES restocks (restock_id) ON DELETE RESTRICT,
        reason               TEXT,
        created_at           TEXT    NOT NULL,
        CHECK (quantity_after_base = quantity_before_base + quantity_change_base),
        CHECK (
            (movement_type = 'SALE' AND sale_item_id IS NOT NULL
                AND refund_item_id IS NULL AND restock_id IS NULL)
            OR (movement_type = 'REFUND' AND refund_item_id IS NOT NULL
                AND sale_item_id IS NULL AND restock_id IS NULL)
            OR (movement_type = 'RESTOCK' AND restock_id IS NOT NULL
                AND sale_item_id IS NULL AND refund_item_id IS NULL)
            OR (movement_type IN ('INITIAL_STOCK', 'ADJUSTMENT')
                AND sale_item_id IS NULL AND refund_item_id IS NULL AND restock_id IS NULL
                AND reason IS NOT NULL AND trim(reason) <> '')
        )
    ) STRICT
    """,
    """
    CREATE TABLE price_history (
        price_history_id         INTEGER PRIMARY KEY,
        product_id               INTEGER NOT NULL
                                 REFERENCES products (product_id) ON DELETE RESTRICT,
        price_type               TEXT    NOT NULL CHECK (price_type IN ('PURCHASE', 'SELLING')),
        old_price_centi_per_unit INTEGER CHECK (old_price_centi_per_unit >= 0),
        new_price_centi_per_unit INTEGER NOT NULL CHECK (new_price_centi_per_unit >= 0),
        change_source            TEXT    NOT NULL CHECK (change_source IN
                                         ('PRODUCT_CREATION', 'RESTOCK', 'OWNER_EDIT')),
        user_id                  INTEGER NOT NULL
                                 REFERENCES users (user_id) ON DELETE RESTRICT,
        restock_id               INTEGER
                                 REFERENCES restocks (restock_id) ON DELETE RESTRICT,
        changed_at               TEXT    NOT NULL
    ) STRICT
    """,
    """
    CREATE TABLE audit_logs (
        audit_id     INTEGER PRIMARY KEY,
        user_id      INTEGER REFERENCES users (user_id) ON DELETE RESTRICT,
        action       TEXT    NOT NULL,
        entity_type  TEXT,
        entity_id    INTEGER,
        details_json TEXT,
        created_at   TEXT    NOT NULL
    ) STRICT
    """,
    """
    CREATE TABLE app_settings (
        setting_key   TEXT NOT NULL PRIMARY KEY,
        setting_value TEXT NOT NULL,
        updated_at    TEXT NOT NULL
    ) STRICT
    """,
    """
    CREATE TABLE schema_migrations (
        version     INTEGER PRIMARY KEY,
        description TEXT NOT NULL,
        applied_at  TEXT NOT NULL
    ) STRICT
    """,
    """
    CREATE TRIGGER trg_products_unit_immutable
    BEFORE UPDATE OF unit ON products WHEN NEW.unit <> OLD.unit
    BEGIN
        SELECT RAISE(ABORT, 'product unit cannot be changed');
    END
    """,
    "CREATE UNIQUE INDEX ux_users_username ON users (username COLLATE NOCASE)",
    "CREATE UNIQUE INDEX ux_products_barcode ON products (barcode) WHERE barcode IS NOT NULL",
    "CREATE INDEX ix_products_name ON products (name COLLATE NOCASE)",
    "CREATE INDEX ix_products_active_name ON products (is_active, name)",
    "CREATE INDEX ix_sales_sold_at ON sales (sold_at)",
    "CREATE INDEX ix_sales_user_sold_at ON sales (user_id, sold_at)",
    "CREATE INDEX ix_sale_items_sale ON sale_items (sale_id)",
    "CREATE INDEX ix_sale_items_product ON sale_items (product_id)",
    "CREATE INDEX ix_refunds_sale ON refunds (original_sale_id, refunded_at)",
    "CREATE INDEX ix_refund_items_sale_item ON refund_items (sale_item_id)",
    "CREATE INDEX ix_restocks_product ON restocks (product_id, restocked_at)",
    "CREATE INDEX ix_stock_movements_product ON stock_movements (product_id, created_at)",
    "CREATE INDEX ix_price_history_product ON price_history (product_id, changed_at)",
    "CREATE INDEX ix_login_sessions_user ON login_sessions (user_id, logged_in_at)",
    "CREATE INDEX ix_audit_logs_user ON audit_logs (user_id, created_at)",
)

_MIGRATION_2 = (
    # A single-PC installation can have only one active user session.
    "CREATE UNIQUE INDEX ux_login_sessions_single_active ON login_sessions ((1)) "
    "WHERE logged_out_at IS NULL",
    # A sale/refund must be attributed to the owner of the referenced session.
    """
    CREATE TRIGGER trg_sales_session_user_insert
    BEFORE INSERT ON sales
    WHEN NOT EXISTS (
        SELECT 1 FROM login_sessions
        WHERE session_id = NEW.session_id AND user_id = NEW.user_id
    )
    BEGIN SELECT RAISE(ABORT, 'sale user must own login session'); END
    """,
    """
    CREATE TRIGGER trg_sales_session_user_update
    BEFORE UPDATE OF user_id, session_id ON sales
    WHEN NOT EXISTS (
        SELECT 1 FROM login_sessions
        WHERE session_id = NEW.session_id AND user_id = NEW.user_id
    )
    BEGIN SELECT RAISE(ABORT, 'sale user must own login session'); END
    """,
    """
    CREATE TRIGGER trg_refunds_session_user_insert
    BEFORE INSERT ON refunds
    WHEN NOT EXISTS (
        SELECT 1 FROM login_sessions
        WHERE session_id = NEW.session_id AND user_id = NEW.user_id
    )
    BEGIN SELECT RAISE(ABORT, 'refund user must own login session'); END
    """,
    """
    CREATE TRIGGER trg_refunds_session_user_update
    BEFORE UPDATE OF user_id, session_id ON refunds
    WHEN NOT EXISTS (
        SELECT 1 FROM login_sessions
        WHERE session_id = NEW.session_id AND user_id = NEW.user_id
    )
    BEGIN SELECT RAISE(ABORT, 'refund user must own login session'); END
    """,
    """
    CREATE TRIGGER trg_login_session_user_immutable
    BEFORE UPDATE OF user_id ON login_sessions
    WHEN NEW.user_id <> OLD.user_id AND (
        EXISTS (SELECT 1 FROM sales WHERE session_id = OLD.session_id)
        OR EXISTS (SELECT 1 FROM refunds WHERE session_id = OLD.session_id)
    )
    BEGIN SELECT RAISE(ABORT, 'login session owner cannot change after a transaction'); END
    """,
    # Refund items must come from the sale named by their parent refund.
    """
    CREATE TRIGGER trg_refund_items_sale_insert
    BEFORE INSERT ON refund_items
    WHEN NOT EXISTS (
        SELECT 1
        FROM refunds r
        JOIN sale_items si ON si.sale_id = r.original_sale_id
        WHERE r.refund_id = NEW.refund_id AND si.sale_item_id = NEW.sale_item_id
    )
    BEGIN SELECT RAISE(ABORT, 'refund item must belong to original sale'); END
    """,
    """
    CREATE TRIGGER trg_refund_items_sale_update
    BEFORE UPDATE OF refund_id, sale_item_id ON refund_items
    WHEN NOT EXISTS (
        SELECT 1
        FROM refunds r
        JOIN sale_items si ON si.sale_id = r.original_sale_id
        WHERE r.refund_id = NEW.refund_id AND si.sale_item_id = NEW.sale_item_id
    )
    BEGIN SELECT RAISE(ABORT, 'refund item must belong to original sale'); END
    """,
    """
    CREATE TRIGGER trg_refund_original_sale_update
    BEFORE UPDATE OF original_sale_id ON refunds
    WHEN EXISTS (
        SELECT 1
        FROM refund_items ri
        JOIN sale_items si ON si.sale_item_id = ri.sale_item_id
        WHERE ri.refund_id = OLD.refund_id AND si.sale_id <> NEW.original_sale_id
    )
    BEGIN SELECT RAISE(ABORT, 'refund contains items from another sale'); END
    """,
    # Source records cannot be changed in ways that invalidate an existing movement.
    """
    CREATE TRIGGER trg_sale_item_product_update
    BEFORE UPDATE OF product_id ON sale_items
    WHEN EXISTS (
        SELECT 1 FROM stock_movements sm
        WHERE sm.product_id <> NEW.product_id
          AND (sm.sale_item_id = OLD.sale_item_id OR sm.refund_item_id IN (
              SELECT ri.refund_item_id FROM refund_items ri
              WHERE ri.sale_item_id = OLD.sale_item_id
          ))
    )
    BEGIN SELECT RAISE(ABORT, 'sale item product conflicts with stock movement'); END
    """,
    """
    CREATE TRIGGER trg_sale_item_sale_update
    BEFORE UPDATE OF sale_id ON sale_items
    WHEN EXISTS (
        SELECT 1
        FROM refund_items ri
        JOIN refunds r ON r.refund_id = ri.refund_id
        WHERE ri.sale_item_id = OLD.sale_item_id AND r.original_sale_id <> NEW.sale_id
    )
    BEGIN SELECT RAISE(ABORT, 'sale item is referenced by a refund for another sale'); END
    """,
    """
    CREATE TRIGGER trg_refund_item_sale_item_update
    BEFORE UPDATE OF sale_item_id ON refund_items
    WHEN EXISTS (
        SELECT 1
        FROM stock_movements sm
        JOIN sale_items si ON si.sale_item_id = NEW.sale_item_id
        WHERE sm.refund_item_id = OLD.refund_item_id AND sm.product_id <> si.product_id
    )
    BEGIN SELECT RAISE(ABORT, 'refund item product conflicts with stock movement'); END
    """,
    """
    CREATE TRIGGER trg_restock_product_update
    BEFORE UPDATE OF product_id ON restocks
    WHEN EXISTS (
        SELECT 1 FROM stock_movements sm
        WHERE sm.restock_id = OLD.restock_id AND sm.product_id <> NEW.product_id
    )
    BEGIN SELECT RAISE(ABORT, 'restock product conflicts with stock movement'); END
    """,
    # A movement's product must match the product in its source transaction.
    """
    CREATE TRIGGER trg_stock_movement_source_insert
    BEFORE INSERT ON stock_movements
    WHEN
        (NEW.movement_type = 'SALE' AND NOT EXISTS (
            SELECT 1 FROM sale_items si
            WHERE si.sale_item_id = NEW.sale_item_id AND si.product_id = NEW.product_id
        ))
        OR (NEW.movement_type = 'REFUND' AND NOT EXISTS (
            SELECT 1
            FROM refund_items ri
            JOIN sale_items si ON si.sale_item_id = ri.sale_item_id
            WHERE ri.refund_item_id = NEW.refund_item_id AND si.product_id = NEW.product_id
        ))
        OR (NEW.movement_type = 'RESTOCK' AND NOT EXISTS (
            SELECT 1 FROM restocks r
            WHERE r.restock_id = NEW.restock_id AND r.product_id = NEW.product_id
        ))
    BEGIN SELECT RAISE(ABORT, 'stock movement product does not match its source'); END
    """,
    """
    CREATE TRIGGER trg_stock_movement_source_update
    BEFORE UPDATE OF movement_type, product_id, sale_item_id, refund_item_id, restock_id
    ON stock_movements
    WHEN
        (NEW.movement_type = 'SALE' AND NOT EXISTS (
            SELECT 1 FROM sale_items si
            WHERE si.sale_item_id = NEW.sale_item_id AND si.product_id = NEW.product_id
        ))
        OR (NEW.movement_type = 'REFUND' AND NOT EXISTS (
            SELECT 1
            FROM refund_items ri
            JOIN sale_items si ON si.sale_item_id = ri.sale_item_id
            WHERE ri.refund_item_id = NEW.refund_item_id AND si.product_id = NEW.product_id
        ))
        OR (NEW.movement_type = 'RESTOCK' AND NOT EXISTS (
            SELECT 1 FROM restocks r
            WHERE r.restock_id = NEW.restock_id AND r.product_id = NEW.product_id
        ))
    BEGIN SELECT RAISE(ABORT, 'stock movement product does not match its source'); END
    """,
    # A source transaction can produce at most one corresponding stock movement.
    "CREATE UNIQUE INDEX ux_stock_movements_sale_item ON stock_movements (sale_item_id) "
    "WHERE movement_type = 'SALE'",
    "CREATE UNIQUE INDEX ux_stock_movements_refund_item ON stock_movements (refund_item_id) "
    "WHERE movement_type = 'REFUND'",
    "CREATE UNIQUE INDEX ux_stock_movements_restock ON stock_movements (restock_id) "
    "WHERE movement_type = 'RESTOCK'",
)

# (version, description, statements). Never edit a released migration: add a new one.
MIGRATIONS = (
    (1, "Initial schema", _MIGRATION_1),
    (2, "Enforce session and stock movement integrity", _MIGRATION_2),
)
SCHEMA_VERSION = MIGRATIONS[-1][0]


def utc_now() -> str:
    """Current time in the stored format, e.g. 2026-12-30T19:30:00Z."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def initialize_database(path) -> None:
    """Create the database, or validate and upgrade an existing one. Call at startup.

    Never deletes or replaces an existing database: raises StoreDatabaseError instead.
    """
    path = Path(path)
    if sqlite3.sqlite_version_info < (3, 37, 0):
        raise StoreDatabaseError("SQLite 3.37 or newer is required")
    if path.exists():
        if path.stat().st_size == 0:
            raise StoreDatabaseError(f"Database file is empty, not overwriting it: {path}")
    elif any(Path(f"{path}{suffix}").exists() for suffix in ("-wal", "-journal")):
        raise StoreDatabaseError(f"Database is missing but its journal remains: {path}")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)

    try:
        with closing(_open(path, "rwc")) as conn:
            version = _check(conn)  # reject bad files before writing anything
            conn.execute("PRAGMA journal_mode = WAL")
            with transaction(conn):
                for number, description, statements in MIGRATIONS:
                    if number <= version:
                        continue
                    if number == 2:
                        _validate_migration_2_data(conn)
                    for statement in statements:
                        conn.execute(statement)
                    conn.execute(
                        "INSERT INTO schema_migrations VALUES (?, ?, ?)",
                        (number, description, utc_now()),
                    )
    except sqlite3.Error as error:
        raise StoreDatabaseError(f"Cannot initialize {path}: {error}") from error


def _validate_migration_2_data(conn: sqlite3.Connection) -> None:
    """Refuse migration if version-1 data violates the new integrity rules."""
    checks = (
        (
            "more than one active login session",
            "SELECT 1 WHERE (SELECT COUNT(*) FROM login_sessions "
            "WHERE logged_out_at IS NULL) > 1",
        ),
        (
            "sales with a user/session mismatch",
            "SELECT 1 FROM sales s JOIN login_sessions ls ON ls.session_id = s.session_id "
            "WHERE s.user_id <> ls.user_id LIMIT 1",
        ),
        (
            "refunds with a user/session mismatch",
            "SELECT 1 FROM refunds r JOIN login_sessions ls ON ls.session_id = r.session_id "
            "WHERE r.user_id <> ls.user_id LIMIT 1",
        ),
        (
            "refund items belonging to a different sale",
            "SELECT 1 FROM refund_items ri "
            "JOIN refunds r ON r.refund_id = ri.refund_id "
            "JOIN sale_items si ON si.sale_item_id = ri.sale_item_id "
            "WHERE si.sale_id <> r.original_sale_id LIMIT 1",
        ),
        (
            "sale stock movements with the wrong product",
            "SELECT 1 FROM stock_movements sm "
            "JOIN sale_items si ON si.sale_item_id = sm.sale_item_id "
            "WHERE sm.movement_type = 'SALE' AND sm.product_id <> si.product_id LIMIT 1",
        ),
        (
            "refund stock movements with the wrong product",
            "SELECT 1 FROM stock_movements sm "
            "JOIN refund_items ri ON ri.refund_item_id = sm.refund_item_id "
            "JOIN sale_items si ON si.sale_item_id = ri.sale_item_id "
            "WHERE sm.movement_type = 'REFUND' AND sm.product_id <> si.product_id LIMIT 1",
        ),
        (
            "restock stock movements with the wrong product",
            "SELECT 1 FROM stock_movements sm "
            "JOIN restocks r ON r.restock_id = sm.restock_id "
            "WHERE sm.movement_type = 'RESTOCK' AND sm.product_id <> r.product_id LIMIT 1",
        ),
        (
            "duplicate sale stock movements",
            "SELECT 1 FROM stock_movements WHERE movement_type = 'SALE' "
            "GROUP BY sale_item_id HAVING COUNT(*) > 1 LIMIT 1",
        ),
        (
            "duplicate refund stock movements",
            "SELECT 1 FROM stock_movements WHERE movement_type = 'REFUND' "
            "GROUP BY refund_item_id HAVING COUNT(*) > 1 LIMIT 1",
        ),
        (
            "duplicate restock stock movements",
            "SELECT 1 FROM stock_movements WHERE movement_type = 'RESTOCK' "
            "GROUP BY restock_id HAVING COUNT(*) > 1 LIMIT 1",
        ),
    )
    for description, query in checks:
        if conn.execute(query).fetchone():
            raise StoreDatabaseError(
                f"Cannot apply database migration 2: existing data contains {description}"
            )


def connect(path) -> sqlite3.Connection:
    """Open an existing database. Never creates one. The caller must close it."""
    if not Path(path).is_file():
        raise StoreDatabaseError(f"Database not found: {path}")
    return _open(path, "rw")


@contextmanager
def transaction(conn: sqlite3.Connection):
    """Commit all changes made in the block, or roll all of them back.

    Do not call commit(), rollback() or executescript() inside the block.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def validate_database(path) -> int:
    """Check a database or backup without changing its data. Return its schema version."""
    if not Path(path).is_file():
        raise StoreDatabaseError(f"Database not found: {path}")
    try:
        with closing(_open(path, "ro")) as conn:
            version = _check(conn)
    except sqlite3.Error as error:
        raise StoreDatabaseError(f"Invalid database {path}: {error}") from error
    if version == 0:
        raise StoreDatabaseError(f"Not an Offline Store Manager database: {path}")
    return version


def backup_database(source, destination) -> Path:
    """Back up a live database and validate the copy. Never overwrites a file."""
    destination = Path(destination)
    if destination.exists():
        raise StoreDatabaseError(f"Backup destination already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=destination.parent, suffix=".partial")
    os.close(handle)
    partial = Path(name)
    try:
        with closing(connect(source)) as original, closing(_open(partial, "rw")) as copy:
            original.backup(copy)
            copy.execute("PRAGMA journal_mode = DELETE")  # one self-contained file
        validate_database(partial)
        os.rename(partial, destination)  # only a valid backup gets the final name
    except sqlite3.Error as error:
        raise StoreDatabaseError(f"Backup failed: {error}") from error
    finally:
        partial.unlink(missing_ok=True)
    return destination


def _open(path, mode: str) -> sqlite3.Connection:
    uri = f"{Path(path).absolute().as_uri()}?mode={mode}"
    conn = sqlite3.connect(uri, uri=True, isolation_level=None)
    try:
        conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA synchronous = FULL")  # keep committed sales after power loss
    except BaseException:
        conn.close()
        raise
    return conn


def _check(conn: sqlite3.Connection) -> int:
    """Return the schema version, or 0 if there are no tables. Raise if unusable."""
    # shortcut: full check on every start; use quick_check if startup gets slow.
    result = conn.execute("PRAGMA integrity_check").fetchall()
    if result != [("ok",)]:
        raise StoreDatabaseError(f"Integrity check failed: {result[0][0]}")
    if conn.execute("PRAGMA foreign_key_check").fetchone():
        raise StoreDatabaseError("Foreign key check failed")
    schema = _schema(conn)
    if not schema:
        return 0
    if ("table", "schema_migrations") not in schema:
        raise StoreDatabaseError("Not an Offline Store Manager database")
    version = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
    if not isinstance(version, int) or version < 1:
        raise StoreDatabaseError("Invalid schema version")
    if version > SCHEMA_VERSION:
        raise UnsupportedSchemaError(
            f"Database schema {version} is newer than supported schema {SCHEMA_VERSION}"
        )
    if schema != _expected_schema(version):
        raise StoreDatabaseError("Database structure does not match its schema version")
    return version


def _schema(conn: sqlite3.Connection) -> dict:
    rows = conn.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite!_%' ESCAPE '!'"
    )
    return {(kind, name): " ".join(sql.split()) for kind, name, sql in rows}


def _expected_schema(version: int) -> dict:
    with closing(sqlite3.connect(":memory:", isolation_level=None)) as conn:
        for number, _, statements in MIGRATIONS:
            if number <= version:
                for statement in statements:
                    conn.execute(statement)
        return _schema(conn)
