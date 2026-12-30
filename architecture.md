# Offline Store Manager — Software Architecture

**Document version:** 1.0  
**Status:** Architecture baseline for review  
**Target platform:** Windows desktop  
**Application type:** Single-PC, offline-first point-of-sale and inventory application  
**Technology:** Python, PySide6, SQLite

---

## 1. Purpose

This document explains how the Offline Store Manager modules fit together, which module owns each responsibility, how data moves through the application, and where application startup, permissions, transactions, backups, and errors are handled.

This is an architecture document, not an implementation specification for the GUI. The current service modules are designed to work without a GUI. The PySide6 presentation layer will be connected after the UI/UX and technical design phases.

## 2. Architecture principles

1. **Offline-first:** normal store operations must not require an internet connection.
2. **Single PC:** Version 1 runs on one Windows computer, shared by the owner and cashiers in rotation.
3. **One active application session:** only one Owner or Cashier session may be active at a time.
4. **Service logic is separate from the GUI:** the UI collects input and presents results; business rules remain in the service modules.
5. **One database layer:** application modules use `database.py` for SQLite connection, migration, transaction, validation, and backup infrastructure.
6. **Authorization is checked in service functions:** hiding a tab in the GUI is not sufficient protection.
7. **Historical transactions are preserved:** product/user changes must not rewrite completed sales, refunds, or historical price snapshots.
8. **Atomic operations:** checkout, refunds, restocking, and stock adjustments must not leave partially saved data.
9. **Minimal project structure:** keep the existing modules; add a new module only when a real responsibility requires it.

## 3. High-level architecture

The application is divided into three layers.

### 3.1 Presentation layer — `main.py` and `ui.py`

- `main.py` is the application entry point. It will coordinate startup and shutdown, initialize the database, perform first-run setup/session recovery, create the main window, and close resources safely.
- `ui.py` will contain the PySide6 main window, navigation, screens, forms, tables, dialogs, and user interaction.
- The presentation layer calls public functions in the service modules. It must not contain SQL statements or duplicate business rules.
- The GUI must show/hide navigation according to the authenticated role, but the service layer remains responsible for enforcing permissions.

**Current status:** `main.py` and `ui.py` are part of the project skeleton; the production GUI and application coordinator are not implemented yet.

### 3.2 Application/service layer

| Module | Responsibility | Must not do |
|---|---|---|
| `auth.py` | First Owner setup, password verification, login/logout, stale-session recovery, cashier account management, role permissions | Build GUI screens or implement product/sales operations |
| `inventory.py` | Product creation/editing/archiving, product search/listing for Owner, restocking, stock correction, stock movement recording, low-stock warnings | Build GUI or print receipts |
| `sales.py` | Cashier product search, checkout calculations, sale transaction, receipt data, refund lookup and refund transaction | Build GUI or directly operate a printer |
| `reports.py` | Owner sales history and receipt details, profit calculation, inventory report generation, local CSV/PDF export | Build GUI or send email/Telegram messages |

The service modules accept an existing `sqlite3.Connection` and a `session_id` where user permissions are required. They return data objects, identifiers, paths, or raise domain-specific exceptions. They do not create windows.

### 3.3 Infrastructure layer — `database.py`

`database.py` owns database infrastructure:

- SQLite connection configuration.
- Database initialization and schema migrations.
- Foreign-key enforcement and connection pragmas.
- Explicit transaction context manager.
- Schema/integrity validation.
- Consistent SQLite backup creation.

It does not own user-facing workflows such as login, checkout, restocking, or profit reporting.

### 3.4 Persistent/local resources

Version 1 uses local resources only:

- SQLite database file.
- Local daily backup files.
- User-selected inventory export files (CSV/PDF).
- A locally connected barcode scanner, used as keyboard input by the future UI.
- An optional receipt printer, called by the future UI after a sale commits.

The exact Windows data directory and backup-retention policy are technical-design decisions. The database and backups must not be stored inside the installed program directory or committed to Git.

## 4. Module dependency rules

The intended dependency direction is:

```mermaid
flowchart TD
    MAIN[main.py - startup and lifecycle]
    UI[ui.py - PySide6 presentation]
    AUTH[auth.py - authentication and permissions]
    INV[inventory.py - inventory services]
    SALES[sales.py - checkout and refunds]
    REPORTS[reports.py - history, profit, exports]
    DB[database.py - SQLite infrastructure]
    SQLITE[(Local SQLite database)]
    FS[(Local files: backups and exports)]

    MAIN --> UI
    MAIN --> AUTH
    MAIN --> DB
    UI --> AUTH
    UI --> INV
    UI --> SALES
    UI --> REPORTS
    AUTH --> DB
    INV --> AUTH
    INV --> DB
    SALES --> AUTH
    SALES --> DB
    REPORTS --> AUTH
    REPORTS --> DB
    DB --> SQLITE
    DB --> FS
    REPORTS --> FS
```

Rules:

- `database.py` must not import `auth.py`, `inventory.py`, `sales.py`, `reports.py`, or the GUI.
- `auth.py`, `inventory.py`, `sales.py`, and `reports.py` may import `database.py`.
- Service modules may use `auth.py` to validate the supplied session and permission.
- The GUI may call service modules, but service modules must not import the GUI.
- Avoid circular imports. If two modules appear to require each other, move the shared low-level helper to the appropriate existing infrastructure layer rather than adding an arbitrary new module.
- The UI must not read or write SQLite tables directly; it calls service functions.

**Current implementation note:** `sales.py` uses `auth.py` and `database.py` directly and performs the stock deduction/restoration inside the same sale/refund transaction. It does not call `inventory.py`. This is intentional for transaction atomicity: sale/refund records and their stock movements must commit or roll back together. `inventory.py` owns separate Owner stock-management operations such as product changes, restocking, corrections, and low-stock queries.

## 5. Database connection and transaction ownership

### 5.1 Connection lifecycle

- At startup, `main.py` determines the configured database path and calls `database.initialize_database(path)`.
- After initialization, the application opens a connection using `database.connect(path)`.
- The connection is passed to service functions that need it.
- The component that opened the connection is responsible for closing it during orderly shutdown.
- Do not create a new connection inside every service function unless a later technical design identifies a concrete need.
- Do not share a SQLite connection across Qt threads. Version 1 database operations run through the GUI/application thread. If background work is introduced later, each worker must own its own connection.

### 5.2 Transaction rules

- Multi-table writes use `database.transaction(conn)`.
- Service functions own their operation transaction and must not call `commit()`, `rollback()`, or `executescript()` inside that transaction context.
- UI code must not begin a transaction around a service call.
- A successful operation commits all related writes together. An exception rolls back the operation.
- The UI displays a success message only after the service function returns successfully.

### 5.3 Precision and timestamps

- Quantities are stored as integer grams for KG products and integer counts for PIECE products.
- Money is stored as integer centimes.
- Service functions convert validated user-facing DA/KG/piece values to/from the database representation.
- Database timestamps are UTC ISO-8601 text. The UI/report layer displays them in `Africa/Algiers` local time.

## 6. Authentication and authorization flow

### 6.1 Startup flow

1. Determine the local database location.
2. Call `database.initialize_database()` to create or migrate the schema safely.
3. Open the SQLite connection.
4. Call `auth.recover_stale_session(conn)` once before presenting login. This closes a session left active by an unexpected previous shutdown and records the recovery.
5. Check `auth.owner_setup_required(conn)`.
6. If the database has no users, show the first-Owner setup UI and call `auth.create_owner()`.
7. Show the login UI and call `auth.login()`.
8. Keep the returned `AuthenticatedSession` in application state while the user is logged in.

### 6.2 Role permissions

The permission identifiers defined in `auth.py` are the authoritative permission names. The UI uses the authenticated role to construct the appropriate navigation, while every restricted service operation validates the current `session_id` and required permission.

Owner-only areas include Stock Management, Sales History, Profit, Cashier Management, database export/import, settings, and stock adjustment. Both roles may use Caisse, Warnings, and inventory report export/send actions as specified by the requirements. Cashiers must not receive a general stock-list query; their quantity visibility is limited to low-stock warning data and the complete inventory report export explicitly allowed by the requirements.

### 6.3 Logout and shutdown

- Normal logout calls `auth.logout(conn, session_id, "NORMAL")` before clearing the application session and showing login again.
- Orderly application shutdown calls `auth.logout(conn, session_id, "APP_SHUTDOWN")` for an active session.
- Unexpected termination is handled by `auth.recover_stale_session()` at the next startup.
- The database enforces the one-active-session rule as a final protection against concurrent login attempts.

## 7. Main business workflows

### 7.1 Checkout

1. The cashier searches by product name or barcode using `sales.search_sellable_products()`.
2. The returned cashier-safe product data contains name, barcode, unit, and selling price; it does not expose normal available stock quantity.
3. The UI builds the current bill and collects the amount received.
4. The UI calls `sales.complete_sale(conn, session_id, items, amount_received_da)`.
5. The sales service validates the active session/permission, product availability, quantities, stock, and cash amount.
6. Inside one database transaction, it writes the sale and sale-item snapshots, deducts stock, records stock movements, and writes audit information.
7. The service returns a receipt object only after commit.
8. The UI then attempts optional receipt printing. Printer failure must not undo or repeat the committed sale; the receipt remains available for later reprinting.

### 7.2 Refund

1. The cashier enters/scans the original receipt number.
2. The UI calls `sales.get_sale_for_refund()` to obtain refundable original sale lines and remaining refundable quantities.
3. The cashier selects one or more product lines and quantities to return.
4. The UI calls `sales.process_refund()`.
5. The sales service validates that the refund belongs to the original receipt and does not exceed the unrefunded quantity.
6. In one transaction, it records the refund and refund items, calculates amounts using original sale prices/cost snapshots, restores eligible quantities, records stock movements, and writes audit information.
7. The original sale remains unchanged; the refund is a separate historical transaction.

### 7.3 Owner inventory operations

- The Stock screen calls `inventory.list_products()` and `inventory.get_product()`.
- Product creation/editing/archiving calls the corresponding functions in `inventory.py`.
- Restocking calls `inventory.restock_product()` and records actual received quantity and price history.
- Physical stock correction calls `inventory.adjust_stock()` with the actual counted quantity and a mandatory reason.
- Warnings for both roles use `inventory.get_low_stock_products()`; it returns only the limited warning data needed by the Warnings tab.

### 7.4 Reports and inventory export

- Owner Sales History calls `reports.get_sales_history()` and opens details with `reports.get_sale_details()`.
- Owner Profit calls `reports.get_period_bounds()` or `reports.get_custom_period_bounds()`, then `reports.calculate_profit()`.
- Inventory export for either role uses `reports.get_inventory_report()` or `reports.export_inventory_report()`.
- The inventory report contains product name, available quantity, latest purchase price formatted as DA/kg or DA/piece, and generation timestamp; it has no separate Unit column.
- Email/Telegram delivery is not implemented in the current reporting service. When added, it must be optional and must not make offline checkout/inventory operations depend on internet access.

## 8. Application lifecycle and background responsibilities

`main.py` will coordinate the lifecycle; it must not contain product, sales, or profit business logic.

Planned startup responsibilities:

- Resolve/create the application data directory.
- Initialize/migrate the database.
- Open the database connection.
- Recover an interrupted login session.
- Ensure first-run Owner setup is completed.
- Run the daily-backup check using `database.backup_database()` if a backup for the current local business date has not been created.
- Launch the login/main UI.

Planned shutdown responsibilities:

- Close the active login session with `APP_SHUTDOWN` where possible.
- Close the database connection.
- Let Qt finish cleanly.

The daily-backup scheduler, backup retention, exact Windows paths, and database restore/import workflow are not fully implemented by the current modules. They will be specified during Technical Design and implemented in the application coordinator/database work. A manual database backup must be an Owner-only action. Inventory report export remains available to both roles.

## 9. Error handling

Service functions raise domain-specific exceptions for expected business errors. The UI should catch expected exceptions at the event-handler boundary and show a clear message without exposing SQL, stack traces, password hashes, or internal filesystem details to the user.

Examples:

| Error type | UI response |
|---|---|
| Invalid credentials | Show a generic username/password error |
| Active session exists | Explain that another session must be closed/recovered |
| Authorization error | Deny the action; do not reveal restricted data |
| Product not found / archived | Ask the user to search again or contact the Owner |
| Insufficient stock | Show that the requested quantity is unavailable; do not reveal normal stock to Cashier |
| Invalid cash received | Ask the Cashier to enter sufficient cash |
| Refund limit exceeded | Explain that the requested quantity exceeds the remaining refundable quantity |
| Database/backup error | Stop the affected operation, preserve existing data, and show a safe error message |
| Printer unavailable | Keep the committed sale and show that receipt printing failed; allow later reprint |

Unexpected exceptions should be recorded in a local application log without passwords, credentials, or unnecessary personal data. Logging implementation details belong to Technical Design.

## 10. Security boundaries

- Password hashes are stored in the database; plaintext passwords are never stored or logged.
- Authorization is enforced in service functions, not only in UI navigation.
- Cashier product search does not return normal stock quantities.
- The Warnings service returns only low-stock products and their quantities.
- Both Owner and Cashier can export the full inventory report, as explicitly required.
- Only Owner can access full database export/import and management functions.
- SQL queries use parameter binding; user input is never concatenated into SQL values.
- Local database files and backups are excluded from Git.
- Future email/Telegram credentials must use Windows-protected credential storage, not plaintext `app_settings` values.

## 11. Current implementation status and remaining integration work

| Component | Current status | Remaining work |
|---|---|---|
| `database.py` | SQLite infrastructure, schema migration, connection, transactions, validation, backup utilities | Integrate selected database path and daily backup lifecycle; implement Owner database restore/import workflow in its planned stage |
| `auth.py` | Owner setup, login/logout, sessions, recovery, permissions, cashier management | Connect to first-run and login UI |
| `inventory.py` | Products, search/list, restock, stock adjustment, movements, price history, warnings | Connect to Owner Stock and both-role Warnings screens |
| `sales.py` | Cashier-safe search, checkout, stock deduction, refund lookup and processing | Connect to Caisse, cash input/change, and receipt printing UI |
| `reports.py` | Sales history, receipt details, gross profit, inventory report, local CSV/PDF export | Connect to screens; optional email/Telegram delivery remains future work |
| `main.py` | Project entry-point file exists in the skeleton | Implement startup/shutdown orchestration |
| `ui.py` | Project UI file exists in the skeleton | Design and implement the PySide6 screens |

The service modules must be tested together against the same database schema before the GUI is considered integrated. Passing individual module tests does not, by itself, prove all cross-module workflows are correct.

## 12. Next project phase

After reviewing and approving this architecture document, the next phase is **UI/UX Design**. It will define each screen, navigation, tables, dialogs, forms, empty/error states, and Owner/Cashier visibility before GUI implementation begins.

Technical Design follows UI/UX Design and will specify the detailed PySide6 component structure, event handling, printer/scanner integration, Windows paths, backup lifecycle, and packaging approach.
