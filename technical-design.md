# Offline Store Manager — Technical Design

**Document version:** 1.0  
**Status:** Technical baseline for review  
**Target platform:** Windows desktop  
**Application type:** Single-PC, offline-first point-of-sale and inventory application  
**Language and GUI:** Python and PySide6 (Qt Widgets)  
**Database:** SQLite  
**Related documents:** `database-design.md`, `architecture.md`, `ui-ux-design.md`

---

## 1. Purpose and scope

This document converts the approved requirements, database design, software architecture, and UI/UX specification into concrete implementation decisions for Version 1.

It defines:

- The responsibilities of `main.py` and `ui.py`.
- The PySide6 window and screen structure.
- How UI events call the existing service modules.
- How login state and role-based navigation are maintained.
- Barcode scanner and receipt printer integration.
- Windows application-data paths and local logging.
- Daily backup, manual database export/import, and inventory report export flows.
- Error handling, shutdown, and Windows packaging.

This is a technical design document, not GUI implementation. No screens or new application functionality are implemented by this document.

### 1.1 Version 1 boundaries

Version 1 remains:

- Windows only.
- One PC shared by the Owner and Cashiers in rotation.
- Offline for normal store operation.
- Cash payment only.
- SQLite stored locally.
- No product images or product categories.
- No mobile application, multi-PC support, customer accounts, supplier module, cloud database, or live cashier activity screen.
- Inventory report export available to Owner and Cashier.
- Full database export/import available to Owner only.

Email/Telegram delivery of inventory reports is a planned UI choice, but the provider and credential integration are not selected or implemented yet. The application must never pretend that a report was sent if the integration is unavailable or the PC is offline.

---

## 2. Runtime and dependency decisions

### 2.1 Runtime components

| Component | Technical choice | Responsibility |
|---|---|---|
| Python application | Python 3 | Application and service logic |
| Desktop UI | PySide6 Qt Widgets | Windows interface and dialogs |
| Local database | Python `sqlite3` + SQLite | Persistent store data |
| Date/time | `datetime` + `zoneinfo` | UTC storage and `Africa/Algiers` display |
| CSV export | Python `csv` | Inventory spreadsheet-compatible export |
| PDF export | PySide6 `QPdfWriter` / Qt painting | Inventory report PDF |
| Receipt printing | PySide6 `QtPrintSupport` | Print through an installed Windows printer driver |
| File paths | `pathlib` + Qt `QStandardPaths` | Windows application-data locations |
| Logging | Python `logging` | Local diagnostic log |

The application should avoid extra packages when the Python standard library or PySide6 already supplies the required capability.

### 2.2 Dependency file

`requirements.txt` currently contains PySide6. The existing `reports.py` uses `ZoneInfo("Africa/Algiers")`. For reliable IANA timezone data on Windows, include the `tzdata` package in the runtime dependencies unless the packaged runtime is verified to contain the required timezone database.

PyInstaller is a build/deployment dependency, not a runtime application dependency. Add and pin it when the Windows packaging stage begins, rather than adding it to the store application's runtime requirements prematurely.

### 2.3 No network dependency

The following must work with the network disconnected:

- First-run Owner setup and login.
- Caisse product search and checkout.
- Refunds.
- Stock management and restocking.
- Low-stock warnings.
- Sales history and profit calculations.
- Local CSV/PDF inventory export.
- Local database backup and export/import.
- Receipt printing through a locally installed printer.

Only future email/Telegram delivery requires internet access.

---

## 3. Source-file responsibilities

Keep the existing project structure. Do not create new modules merely to split small responsibilities.

| File | Technical responsibility |
|---|---|
| `main.py` | Configure Qt application metadata, resolve paths, initialize the database, recover sessions, run daily backup check, manage the database connection and launch/close the UI. |
| `ui.py` | All PySide6 windows, pages, tables, forms, dialogs, event handlers, UI formatting, and receipt-printing interaction for Version 1. |
| `database.py` | SQLite connection, migrations, transactions, integrity checks, backup, and later safe database restoration. |
| `auth.py` | Owner setup, login/logout, session recovery, permissions, cashier accounts. |
| `inventory.py` | Product operations, restocking, stock adjustments, stock movement and low-stock query. |
| `sales.py` | Cashier-safe product lookup, checkout, sale persistence, refund lookup and refund processing. |
| `reports.py` | Sales history, receipt details, gross profit, inventory report and local CSV/PDF export. |
| `tests/` | Automated tests for infrastructure and service behaviour. |

### 3.1 UI structure inside `ui.py`

Keep the first UI implementation in the existing `ui.py` file. It may contain clearly separated classes such as:

- `OwnerSetupDialog` — first-run Owner account creation.
- `LoginDialog` — username/password login.
- `MainWindow` — application shell, header, navigation and screen container.
- `CaissePage` — product search, barcode input, bill and checkout.
- `WarningsPage` — low-stock warning list.
- `StockPage` — Owner product table and product/restock/adjustment dialogs.
- `SalesHistoryPage` — Owner sales history and receipt details.
- `ProfitPage` — period selection and profit result.
- `CashierManagementPage` — Owner cashier account management.
- `ExportImportPage` — inventory report export and Owner database operations.
- `SettingsDialog` — only settings approved for Version 1.

These are classes within `ui.py`, not separate files. Split the UI into additional modules only if the file becomes difficult to maintain and that change is explicitly reviewed before implementation.

### 3.2 Main-window shell

Use one `QMainWindow` after successful login:

```text
MainWindow (QMainWindow)
├── Header (QWidget)
│   ├── Current screen title
│   ├── Logged-in display name and role
│   └── Logout button
├── Body (QWidget / QHBoxLayout)
│   ├── Navigation sidebar
│   └── QStackedWidget
│       ├── CaissePage
│       ├── WarningsPage
│       ├── StockPage              [Owner]
│       ├── SalesHistoryPage       [Owner]
│       ├── ProfitPage             [Owner]
│       ├── CashierManagementPage [Owner]
│       └── ExportImportPage
└── Status/message area (optional, non-modal feedback)
```

The starting size is approximately 1200 × 760 pixels, resizable. Layouts must adapt to smaller windows. Tables may scroll horizontally where necessary; important checkout controls must remain visible and usable.

---

## 4. Service-to-UI integration contract

### 4.1 General rules

1. The UI must not execute SQL or access tables directly.
2. UI handlers call public functions in the service modules.
3. The existing database connection and authenticated `session_id` are passed to service functions that require them.
4. UI handlers pass validated values as `Decimal`, strings, integers, or the service module's request dataclasses as appropriate.
5. UI code displays returned dataclasses and values; it must not recalculate business totals, weighted cost, profit, stock or refund limits independently.
6. Service exceptions are caught at the UI event-handler boundary and translated into clear user messages.
7. Do not show a success message until the service function has returned successfully, meaning its transaction has committed.
8. The UI must clear or refresh relevant screen data after a successful operation.

### 4.2 Service functions used by screens

| Screen/action | Service call |
|---|---|
| First-run setup | `auth.owner_setup_required()` then `auth.create_owner()` |
| Login | `auth.login()` |
| Logout | `auth.logout()` |
| Recover interrupted session at startup | `auth.recover_stale_session()` |
| Caisse product search | `sales.search_sellable_products()` |
| Complete cash sale | `sales.complete_sale()` |
| Find original receipt for refund | `sales.get_sale_for_refund()` |
| Process partial/full refund | `sales.process_refund()` |
| Owner product list/search/sort | `inventory.list_products()` |
| Product details | `inventory.get_product()` |
| Create/edit/archive product | `inventory.create_product()`, `inventory.update_product()`, `inventory.archive_product()` |
| Restock | `inventory.restock_product()` |
| Correct stock | `inventory.adjust_stock()` |
| Refresh low-stock warnings | `inventory.get_low_stock_products()` |
| Sales history | `reports.get_period_bounds()` / `reports.get_custom_period_bounds()` and `reports.get_sales_history()` |
| Receipt details | `reports.get_sale_details()` |
| Profit | Period helper and `reports.calculate_profit()` |
| Inventory report | `reports.get_inventory_report()` |
| Save inventory report | `reports.export_inventory_report()` |
| Daily/full database backup | `database.backup_database()` |
| Database integrity/schema validation | `database.validate_database()` |

### 4.3 Authentication state

After `auth.login()` succeeds, `main.py` keeps the returned `AuthenticatedSession` as application state. The state includes at least the session ID, user ID, username, display name, role, and login timestamp.

The UI passes the session ID to service calls. It does not accept a role typed or selected by the user. Navigation is built from the authenticated role and the permission names in `auth.py`.

Do not store the plaintext password after login. Do not put the password or password hash in application settings, logs, or UI state.

### 4.4 Owner/Cashier navigation

**Owner:** Caisse, Warnings, Stock Management, Sales History, Profit, Cashier Management, Export/Import, and approved Settings.

**Cashier:** Caisse, Warnings, and Inventory Export action only.

Hiding navigation items is a usability measure, not the security boundary. Service functions continue to verify session permissions.

---

## 5. PySide6 widgets and interaction patterns

Use Qt Widgets, not QML, web views, or an embedded browser.

| UI need | Recommended widget |
|---|---|
| Main application | `QMainWindow` |
| Screen navigation | `QListWidget` or compact navigation buttons |
| Screen container | `QStackedWidget` |
| Forms | `QFormLayout`, `QLineEdit`, `QComboBox`, `QSpinBox` / `QDoubleSpinBox` where suitable |
| Decimal quantity and DA entry | `QLineEdit` with explicit parsing to `Decimal`, or a suitable decimal input widget; do not convert money calculations to binary float |
| Date filters | `QDateEdit` |
| Search | `QLineEdit` |
| Data tables | `QTableView` with a small `QAbstractTableModel` defined in `ui.py`, or `QTableWidget` for a simple static dialog |
| Confirmation and errors | `QMessageBox` |
| Save/open file selection | `QFileDialog` |
| Receipt preview/printing | `QPrinter`, `QPrintDialog` if selection is needed, and `QPainter` or `QTextDocument` |
| Progress for longer export/restore | `QProgressDialog` only when the operation is long enough to justify it |

### 5.1 Tables and sorting

For the Stock, Sales History and Cashier Management tables, prefer `QTableView` and a simple model so sorting and refreshing do not require manually rebuilding every cell. Keep the model in `ui.py`; it is a presentation adapter only and must not issue SQL.

The Owner Stock table displays product name, quantity, latest purchase price, selling price, and the two requested action buttons (edit/restock via pencil, archive/delete via confirmation). It must not display the internal weighted-average cost unless the requirements are changed later.

The Cashier does not get a Stock table or a general product-list operation. Caisse search results show only product name, unit, barcode where useful, and selling price. The Caisse bill does not show available stock.

### 5.2 Decimal input and display

- Parse user-entered quantities and prices into `Decimal` before passing them to the services.
- KG accepts decimal quantities; PIECE accepts whole numbers only.
- Show KG quantities in kg (for example, `1.750 KG`), not grams.
- Show prices as DA/kg or DA/piece according to the product unit.
- Show money with two decimal places where needed and the `DA` label.
- Never use Python `float` for a final financial calculation in the UI.
- UI formatting is display-only; service modules remain responsible for authoritative validation and monetary rounding.

### 5.3 Signal/slot rules

- Connect Qt signals to small named handler methods (slots) on the relevant page or main window.
- A handler gathers input, calls the appropriate service, handles known exceptions, and refreshes the affected view.
- Do not place SQL or business calculations in a Qt signal callback.
- Disable a submit button while its synchronous operation is executing to prevent accidental double-click submissions; re-enable it after success or failure.
- On checkout, clear the bill only after `sales.complete_sale()` succeeds.

---

## 6. Caisse and checkout event flow

### 6.1 Product search

1. The Cashier types a name or scans a barcode into the product search field.
2. The UI calls `sales.search_sellable_products(conn, session_id, search_text)`.
3. The result is shown with product name, unit and selling price.
4. No ordinary stock quantity is displayed or returned to the cashier.
5. The Cashier adds a product to the temporary bill and enters the requested quantity.

The unsaved bill exists only in UI memory. It must not change stock or create a sale until checkout succeeds.

### 6.2 Barcode scanner

Version 1 assumes a USB HID/keyboard-wedge barcode scanner:

- Windows recognizes it as a keyboard input device.
- The scanner types the barcode into the focused barcode/search `QLineEdit`.
- The scanner sends an Enter/Return suffix after the barcode.
- The UI handles `returnPressed`, searches the barcode through the existing sale-search service, and selects/adds the matching product.
- The UI must not depend on a scanner SDK or network service.
- If no matching product is found, show a concise message and keep the Caisse usable for manual search.

If a future scanner does not operate as a keyboard device, its model and protocol must be reviewed before adding a new dependency.

### 6.3 Checkout

1. The UI displays the bill lines and total returned/calculated using the established service rules.
2. The Cashier enters the amount received.
3. The UI displays the change due.
4. The UI calls `sales.complete_sale(conn, session_id, items, amount_received_da)` with `SaleItemRequest` items.
5. The service validates current stock and payment and commits the sale, sale lines, stock changes, stock movements and audit information atomically.
6. Only after success does the UI clear the pending bill and show the completed receipt.
7. The UI refreshes Warnings so the tab colour reflects any new low-stock products.
8. Receipt printing is attempted after the commit.

If checkout fails, the UI keeps the pending bill, displays the safe error, and does not print a receipt as if the sale had completed.

### 6.4 Receipt printing

Receipt printing belongs to the presentation/device interaction layer, not `sales.py`.

Use the installed Windows printer driver through PySide6 `QtPrintSupport`:

- Read available printers through Qt printer APIs.
- Allow the Owner to select/configure the receipt printer in Settings, or use the Windows default printer until a printer is selected.
- Render receipt number, local date/time, product lines, quantities, unit prices, line totals, overall total, amount received, and change.
- Do not print internal IDs, cost prices, weighted-average cost, or cashier-only stock information.
- Attempt printing only after the sale transaction has committed.
- If the printer is missing, disconnected, or reports an error, keep the sale and stock changes committed. Show “Sale completed; receipt could not be printed” and allow the receipt to be retried without creating another sale.

The printer model and paper width (commonly 58 mm or 80 mm) have not been supplied. Therefore, final paper size, margins, and printer-specific settings remain to be confirmed when the actual printer is known. Do not introduce direct ESC/POS commands or a printer-specific package before that decision.

---

## 7. Refund event flow

1. Cashier selects Refund in Caisse.
2. UI requests the original receipt number.
3. UI calls `sales.get_sale_for_refund(conn, session_id, receipt_number)`.
4. Display the original receipt lines, original quantities, previously refunded quantities, and original selling prices.
5. Cashier selects the product line(s) and quantity to return.
6. UI calls `sales.process_refund(conn, session_id, receipt_number, items)` with `RefundItemRequest` objects.
7. Service validates that each item belongs to the receipt, the remaining refundable quantity is not exceeded, and the refund uses the original selling price.
8. Service restores the returned stock and records refund, refund items, stock movement, and audit entry atomically.
9. UI shows the refund result and refreshes Warnings.

Refunding does not delete or alter the original sale. Do not allow a second refund to exceed the original sold quantity after earlier partial refunds.

---

## 8. Inventory and Warnings event flow

### 8.1 Owner Stock Management

- On page open, call `inventory.list_products(conn, session_id, ...)` and display the active products.
- Search and sorting are passed to the service where supported; do not build SQL in the UI.
- Add Product dialog calls `inventory.create_product()`.
- Pencil/Edit dialog calls `inventory.update_product()` for allowed product information. Restock fields call `inventory.restock_product()`; stock is increased by the received quantity and is never replaced with the entered received quantity.
- Stock correction requires the Owner to enter the actual counted quantity and a non-empty reason; call `inventory.adjust_stock()`.
- Archive action uses a confirmation dialog and calls `inventory.archive_product()`.
- After successful product, restock or adjustment operations, refresh the product table and Warnings.

### 8.2 Warnings for both roles

- On login and whenever the Warnings page is opened, call `inventory.get_low_stock_products(conn, session_id)`.
- Refresh after checkout, refund, restocking, stock adjustment, and product creation/archive when the operation can affect low-stock status.
- The navigation item uses a neutral style when no warning exists and a red style when one or more low-stock products exist.
- Do not create pop-up, sound, or OS notifications for normal low-stock events.
- The warning list displays only products meeting the low-stock rule and their remaining quantities. This is the Cashier's only normal in-app view of product quantity.
- Do not cache warning quantities indefinitely; refresh when the page opens and after relevant operations.

---

## 9. Sales History and Profit event flow

### 9.1 Sales History — Owner only

- The page calls `reports.get_period_bounds()` for presets or `reports.get_custom_period_bounds()` for a custom date range.
- It calls `reports.get_sales_history()` with the selected period and paging/search/filter options supported by the service.
- The table columns follow the UI/UX document: receipt number, date/time, cashier, and total. There is no status column.
- Opening a row calls `reports.get_sale_details()` and displays original sale lines plus linked refund details.
- A completed transaction is never deleted from history.

### 9.2 Profit — Owner only

- Preset filters: Last 24 hours, Today, Yesterday, Last 7 days, Last 30 days.
- Custom range uses start and end dates interpreted in `Africa/Algiers` local time.
- The UI obtains the period bounds using the report service and calls `reports.calculate_profit()`.
- Display revenue, refunds, net revenue, cost of goods sold after cost reversals, and gross profit as returned by the service.
- Do not calculate profit from the current product purchase price in the UI. Historical sale cost snapshots are authoritative.
- Do not label gross profit as net business profit; rent, electricity and other operating expenses are outside Version 1.

---

## 10. Export, import and backup flows

### 10.1 Inventory report export — Owner and Cashier

The Export Inventory action opens a choice:

- Save locally.
- Send to owner.
- Cancel.

**Save locally:**

1. Open `QFileDialog.getSaveFileName()`.
2. Offer CSV and PDF file types.
3. Call `reports.export_inventory_report(conn, session_id, destination)`.
4. Show success and the resulting file path only after the service succeeds.

The exported report includes product name, available quantity, latest purchase price formatted as DA/kg or DA/piece, and export date/time. It has no separate Unit column.

**Send to owner:**

- The Owner's recipient is configured by the Owner only.
- The Cashier cannot see or edit recipient configuration.
- The provider (email/Telegram/other) has not been selected; sending remains unavailable until a provider is selected and implemented.
- If no integration is configured or there is no internet, show a clear unavailable/offline result and offer Save locally.
- Never report a successful send unless the provider confirms success.

### 10.2 Full database export — Owner only

- Use a Save File dialog.
- Call `database.backup_database()` to produce a consistent SQLite backup.
- Validate the resulting file with `database.validate_database()` before showing success.
- Never overwrite an existing backup silently.
- Record the export operation in `audit_logs` in the application-level workflow.

### 10.3 Full database import — Owner only

Database restoration is not currently part of the implemented `database.py` public interface and must be implemented there before this UI action is enabled. Do not improvise replacement logic in `ui.py`.

Required restore procedure:

1. Owner selects a database file.
2. Validate SQLite integrity, foreign keys, and supported Offline Store Manager schema version.
3. If older supported versions are allowed, restore to a staging copy and run migrations on the staging copy first. Reject newer unsupported versions.
4. Ask the Owner to confirm that import replaces the current store database.
5. Create and validate a safety backup of the current database.
6. Close the application's active database connection and stop any operations that could use it.
7. Replace the database using a safe same-volume temporary file and atomic replacement where supported. Handle SQLite `-wal` and `-shm` sidecar files only after all connections are closed and the database has been checkpointed/closed safely.
8. Reopen and validate the restored database.
9. Require application restart and a fresh login, because the imported database may contain different users and sessions.
10. If any stage fails, preserve the original database and report failure.

Do not enable the Import button until the restoration function and its tests exist.

### 10.4 Automatic daily backup

- Backup is local and automatic; it does not require a reminder or user action.
- Check once during application startup whether a valid backup exists for the current `Africa/Algiers` business date.
- If today's valid backup already exists, do not create another routine daily backup.
- Otherwise call `database.backup_database()` and validate the result.
- Store backups under the application data directory, not beside the executable or in the Git repository.
- If the PC is powered off for an entire day, no daily backup can run for that day; the UI/documentation must not imply otherwise.
- Backup retention duration is not yet decided. Do not silently delete older backups or the only known valid backup. Retention policy must be settled before implementing automatic deletion.
- A backup failure must be logged and surfaced as an operational error; it must not corrupt or replace the live database. Do not turn normal daily backups into reminder notifications.

---

## 11. Windows application-data and log paths

### 11.1 Resolve application paths

Before asking Qt for `QStandardPaths.AppLocalDataLocation`, set stable organization and application names, for example:

- Organization name: `OfflineStoreManager`
- Application name: `OfflineStoreManager`

Use the returned AppLocalDataLocation as the root. Do not hard-code a user's Windows profile path, and do not write the live database into the installation directory or project folder.

Recommended logical layout:

```text
<AppLocalDataLocation>/
├── store.db
├── backups/
│   ├── store_backup_YYYY-MM-DD.db
│   └── ...
└── logs/
    └── application.log
```

Inventory exports are saved to the user-selected path and are not automatically placed in this private directory.

### 11.2 Permissions and protection

- Use the normal per-user Windows application-data directory.
- Do not run the application as Administrator by default.
- Restrict local files using normal Windows user-profile permissions.
- Database and backup files contain private business data and must not be committed to Git.
- Do not store plaintext passwords, email passwords, Telegram bot tokens, or other secrets in logs or `app_settings`.

### 11.3 Logging

Use Python's standard `logging` module and a rotating file handler in `logs/application.log`.

Log:

- Application startup/shutdown.
- Database initialization/migration result.
- Daily backup success/failure.
- Unexpected exceptions.
- Printer/export/import failures.
- Important operation identifiers where useful for diagnostics.

Never log:

- Plaintext passwords or password hashes.
- Integration secrets.
- Full payment credentials (Version 1 only handles cash).
- Unnecessary personal data.

Expected business errors should be shown to the user in a clear way and need not produce a full traceback. Unexpected errors should be logged with diagnostic details while the UI displays a safe message.

---

## 12. Threading and responsiveness

Version 1 uses one SQLite connection owned by the application thread, and all normal service calls are made synchronously from the GUI thread. This keeps transaction and connection ownership straightforward for the single-PC store.

Rules:

- Never pass the active SQLite connection into a worker thread.
- Never share one SQLite connection across Qt threads.
- Do not move checkout or refund to a background thread unless a future design gives that worker its own connection and a carefully defined transaction lifecycle.
- Initial inventory lists, searches, checkout, refunds and normal report queries should remain synchronous and bounded.
- If a later operation is measurably slow (for example, large PDF generation or database restore), use a Qt worker object/thread. That worker must open and close its own database connection if it accesses SQLite.
- Prevent duplicate actions while an operation is running.

---

## 13. Error handling at the UI boundary

| Exception/condition | UI behaviour |
|---|---|
| Invalid credentials | Generic “Username or password is incorrect” message. |
| Active session exists | Explain that another session is active or needs startup recovery. |
| Authorization error | Deny action; do not expose restricted data. |
| Product missing/archived | Ask user to search again or contact Owner. |
| Insufficient stock | Show “Requested quantity is unavailable”; do not disclose normal stock to Cashier. |
| Invalid payment | Ask Cashier to enter an amount at least equal to the bill total. |
| Refund limit exceeded | Explain that the requested quantity exceeds the remaining refundable quantity. |
| Database error | Stop the affected operation; do not show success; log details. |
| Printer unavailable | Keep completed sale; offer receipt reprint without repeating checkout. |
| Export failure | Preserve source data and show a safe file/export error. |
| Import validation failure | Do not replace the current database. |
| Backup failure | Keep the current database intact, log the failure, and make the issue visible to the Owner. |

Do not show Python tracebacks, SQL statements, filesystem internals, or password-related data in ordinary dialogs.

---

## 14. Startup and shutdown sequence

### 14.1 Startup

1. Create `QApplication` and set stable organization/application names.
2. Resolve the AppLocalDataLocation root and create the `backups/` and `logs/` directories.
3. Configure local logging.
4. Resolve the SQLite path (`store.db`).
5. Call `database.initialize_database(path)`.
6. Open the one application database connection with `database.connect(path)`.
7. Call `auth.recover_stale_session(conn)` once before login UI is shown.
8. Check `auth.owner_setup_required(conn)`.
9. If Owner setup is required, show the first-run setup dialog and call `auth.create_owner()`.
10. Check/create the automatic daily backup for today's local business date using the SQLite backup API.
11. Show Login and call `auth.login()` after valid credentials.
12. Construct `MainWindow` with the authenticated session and existing connection.

If database initialization, validation, or connection fails, do not open the normal application screens. Display a safe startup error and preserve the database file.

### 14.2 Shutdown and logout

- On normal Logout, call `auth.logout(conn, session_id, "NORMAL")`, clear session state, and return to Login.
- On orderly application close, call `auth.logout(conn, session_id, "APP_SHUTDOWN")` where possible.
- Close the SQLite connection after the session is closed.
- Stop/finish any active Qt worker before closing the connection.
- If the process crashes, next startup uses `auth.recover_stale_session()` before login.

---

## 15. Windows packaging and release approach

Use PyInstaller when the application is ready for packaging.

Recommended initial packaging approach:

1. Build and test on Windows, since Version 1 targets Windows.
2. Start with PyInstaller one-folder output for easier troubleshooting of Qt plugins and resources.
3. Use windowed mode so the user does not see a terminal window during normal operation.
4. Verify Qt platform plugins and Qt PrintSupport are included.
5. Verify timezone data for `Africa/Algiers` is included or provided by `tzdata`.
6. Verify the application writes only to AppLocalDataLocation, not its installation folder.
7. Test on a clean Windows user account without Python installed.
8. Test printer absence, printer connection, barcode scanner keyboard input, offline operation, backup creation, and database restoration.
9. Only after the one-folder build is stable, decide whether to create an installer (for example with Inno Setup) or a one-file executable.

Do not bundle a live store database, real passwords, or test business data in the release.

---

## 16. Decisions still pending before implementation

These are genuinely unresolved hardware/provider choices and must not be guessed:

| Decision | Current position |
|---|---|
| Thermal printer model | Not supplied; use installed Windows printer driver; confirm model and 58/80 mm paper width before final layout. |
| Barcode scanner model | Assume standard USB HID keyboard-wedge scanner; confirm model if it requires a special driver/protocol. |
| Inventory report delivery provider | Email/Telegram/other not selected; local CSV/PDF export works without it. |
| Automatic backup retention | Not decided; do not implement automatic deletion until a retention policy is approved. |
| Database import support | Required for Owner, but a safe restore function must be implemented and tested before enabling the UI action. |
| Final Windows installer | Decide after the PyInstaller build is tested. |
| Visual theme details | Use the UI/UX specification; exact palette/fonts may be finalized during visual implementation without changing business behaviour. |

---

## 17. Technical implementation checklist

Before considering the technical layer complete:

- [ ] `main.py` owns startup, shutdown, path resolution, logging, and connection lifecycle.
- [ ] `ui.py` uses one `QMainWindow` and role-specific navigation.
- [ ] UI pages call service functions; UI contains no SQL.
- [ ] All service calls receive the current connection and session ID where required.
- [ ] All restricted operations remain protected in service modules.
- [ ] Cashier Caisse search and bill do not show normal available quantities.
- [ ] Warnings refresh after stock-changing operations and use only low-stock data.
- [ ] Checkout commits before receipt printing.
- [ ] Printer failure cannot repeat or reverse a committed sale.
- [ ] Barcode scanning works as keyboard input without a network dependency.
- [ ] Inventory export works locally for both roles.
- [ ] Send-to-owner reports are not marked sent until a provider integration confirms delivery.
- [ ] Database export/import is Owner-only; import is not enabled until safe restore is implemented.
- [ ] Daily backup uses SQLite backup API and validates the result.
- [ ] No backup retention deletion occurs before a policy is approved.
- [ ] Application data and logs use Windows AppLocalDataLocation.
- [ ] The application runs with internet disconnected.
- [ ] Windows packaged build includes required Qt and timezone resources.

---

## 18. Next phase

After this Technical Design is reviewed and approved, the project can move to **GUI and application integration implementation**.

The first implementation task should be a minimal `main.py` + `ui.py` application shell: Qt startup, application paths, database initialization, session recovery, first-run Owner setup, login, role-specific main navigation, and orderly logout/shutdown. Then connect the existing Caisse, Warnings, Stock, Sales History, Profit, Cashier Management, and Export/Import pages to their existing service modules one screen at a time.

Do not implement all screens in one large change. Each screen should be connected, exercised, and reviewed before the next one is integrated.
