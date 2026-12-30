# Offline Store Manager — Database Design

**Document version:** 1.0  
**Status:** Design baseline for review; not yet implemented in Python  
**Database:** SQLite  
**Application:** Windows desktop, one PC, offline-first  
**Roles:** Owner and Cashier

---

## 1. Purpose and scope

This document defines the first-version database for Offline Store Manager. It is the reference for implementing `src/store_manager/database.py` and the inventory, sales, authentication and reporting modules.

The database must support:

- Owner and cashier accounts, permissions and login sessions.
- Products measured in kilograms or pieces.
- Product quantities, minimum-stock thresholds and barcode lookup.
- Restocking, purchase-price history and selling-price changes.
- Cash sales, receipt details and change calculation.
- Full and partial refunds linked to original sale items.
- A complete record of stock movements.
- Gross-profit calculations for selected date ranges.
- Audit records, application settings and schema migrations.
- Daily local backups and owner-only database export/import.

Out of scope for Version 1: product categories, customer accounts, suppliers, card payments, multiple PCs, mobile synchronization, cloud database hosting and operating-expense accounting.

## 2. Database conventions

### 2.1 SQLite settings

Every application database connection must enable foreign keys and set a sensible busy timeout. Use SQLite WAL mode for normal operation. Use explicit transactions for operations that modify more than one table.

Recommended connection settings:

- `PRAGMA foreign_keys = ON` on every connection.
- `PRAGMA journal_mode = WAL` during database initialization.
- `PRAGMA busy_timeout = 5000` (or an equivalent configured timeout).
- Use durable commit settings appropriate for a point-of-sale application.

Do not copy an actively used SQLite database file with ordinary file-copy operations for backups. Use SQLite's backup API.

### 2.2 Numeric storage

Do not use SQLite `REAL` or Python binary floating-point for quantities or money.

**Quantities:** store as integer base units:

- `KG`: store grams. For example, 1.750 kg is `1750`.
- `PIECE`: store the number of pieces. For example, 15 pieces is `15`.

The UI converts kilograms to/from grams. Piece quantities must be whole numbers.

**Money:** store integer centimes:

- 150.00 DA is `15000`.
- 125.50 DA is `12550`.

Product prices are expressed per the product's unit: DA/kg for KG products and DA/piece for PIECE products. The unit is stored on the product and cannot be changed after the product has stock or transaction history. To sell the same item in a different unit, create a separate product.

All monetary calculations must use integer arithmetic with one documented rounding rule (round half up to the nearest centime). Display values in DA.

### 2.3 Timestamps

Store timestamps as ISO-8601 UTC text, for example `2026-12-30T19:30:00Z`. Convert them to the configured local timezone for display and date-filter boundaries. The default display timezone is `Africa/Algiers`.

### 2.4 Common rules

- IDs are SQLite `INTEGER PRIMARY KEY` values unless otherwise stated.
- Boolean values are `INTEGER` constrained to `0` or `1`.
- Usernames and barcodes are unique where present.
- Historical transaction rows are retained. Do not physically delete users or products referenced by transactions.
- Product and user removal means deactivation/archiving.
- Passwords are stored only as salted, slow password hashes. Never store plaintext passwords.
- Do not store email passwords, Telegram bot tokens or other integration secrets in `app_settings`; use Windows-protected credential storage when those integrations are implemented.

---

## 3. Tables overview

| Table | Purpose |
|---|---|
| `users` | Owner and cashier accounts |
| `login_sessions` | Login and logout history |
| `products` | Current product information and stock |
| `sales` | Completed cash receipts |
| `sale_items` | Product lines belonging to a sale |
| `refunds` | Full or partial refund transactions |
| `refund_items` | Returned quantities linked to original sale lines |
| `restocks` | Actual quantities received and their purchase prices |
| `stock_movements` | Every stock quantity change |
| `price_history` | Purchase and selling price changes |
| `audit_logs` | Important user and system actions |
| `app_settings` | Non-secret application settings |
| `schema_migrations` | Database schema version history |

There is no separate table for categories, payment methods, suppliers or customers in Version 1.

## 4. Entity relationship diagram

```mermaid
erDiagram
    USERS ||--o{ LOGIN_SESSIONS : has
    USERS ||--o{ SALES : performs
    USERS ||--o{ REFUNDS : processes
    USERS ||--o{ RESTOCKS : records
    USERS ||--o{ STOCK_MOVEMENTS : performs
    USERS ||--o{ PRICE_HISTORY : changes
    USERS ||--o{ AUDIT_LOGS : generates

    PRODUCTS ||--o{ SALE_ITEMS : appears_in
    PRODUCTS ||--o{ RESTOCKS : receives
    PRODUCTS ||--o{ STOCK_MOVEMENTS : has
    PRODUCTS ||--o{ PRICE_HISTORY : has

    SALES ||--|{ SALE_ITEMS : contains
    SALES ||--o{ REFUNDS : may_receive
    SALE_ITEMS ||--o{ REFUND_ITEMS : may_be_returned
    REFUNDS ||--|{ REFUND_ITEMS : contains

    RESTOCKS ||--o{ STOCK_MOVEMENTS : creates
    SALE_ITEMS ||--o{ STOCK_MOVEMENTS : decreases_stock
    REFUND_ITEMS ||--o{ STOCK_MOVEMENTS : increases_stock
```

`stock_movements` also records manual stock adjustments and the initial stock entered when a product is created. Those two movement types do not need a separate source table; the movement itself records the reason and responsible owner.

---

## 5. Data dictionary

The following names and constraints are the target schema. `NOT NULL` is assumed for fields marked required. Foreign keys should use `ON DELETE RESTRICT` for historical records unless a specific exception is stated.

### 5.1 `users`

| Column | SQLite type | Rules / purpose |
|---|---|---|
| `user_id` | INTEGER | Primary key |
| `username` | TEXT | Required; unique, case-insensitive |
| `display_name` | TEXT | Required; name displayed in the application |
| `password_hash` | TEXT | Required; salted password hash, never plaintext |
| `role` | TEXT | Required; `OWNER` or `CASHIER` |
| `is_active` | INTEGER | Required; `0` or `1`; default `1` |
| `created_at` | TEXT | Required UTC timestamp |
| `updated_at` | TEXT | Required UTC timestamp |

The owner creates and manages accounts. Deactivated accounts cannot log in, but remain linked to their historical activity. The initial owner account must be created through a safe first-run setup flow.

### 5.2 `login_sessions`

| Column | SQLite type | Rules / purpose |
|---|---|---|
| `session_id` | INTEGER | Primary key |
| `user_id` | INTEGER | Required FK to `users.user_id` |
| `logged_in_at` | TEXT | Required UTC timestamp |
| `logged_out_at` | TEXT | Nullable until logout |
| `close_reason` | TEXT | Nullable; `NORMAL`, `APP_SHUTDOWN` or `RECOVERED_AFTER_CRASH` |

Because the store uses one PC with cashier rotation, the application should allow only one active user session at a time. If the application is closed unexpectedly, the next startup should close the previous open session as `RECOVERED_AFTER_CRASH` and record an audit event.

### 5.3 `products`

| Column | SQLite type | Rules / purpose |
|---|---|---|
| `product_id` | INTEGER | Primary key |
| `name` | TEXT | Required; product name |
| `barcode` | TEXT | Nullable; unique when present |
| `unit` | TEXT | Required; `KG` or `PIECE` |
| `quantity_base` | INTEGER | Required; current stock in grams or pieces; `>= 0` |
| `minimum_quantity_base` | INTEGER | Required; warning threshold in the same base unit; `>= 0` |
| `latest_purchase_price_centi` | INTEGER | Required; latest recorded purchase price per kg/piece in centimes; `>= 0` |
| `average_purchase_cost_centi` | INTEGER | Required; weighted-average cost per kg/piece in centimes; `>= 0` |
| `selling_price_centi` | INTEGER | Required; current selling price per kg/piece in centimes; `>= 0` |
| `last_restock_at` | TEXT | Nullable UTC timestamp |
| `is_active` | INTEGER | Required; `0` or `1`; default `1` |
| `created_at` | TEXT | Required UTC timestamp |
| `updated_at` | TEXT | Required UTC timestamp |

The Owner's Stock screen displays the latest purchase price, not the weighted-average cost. The weighted-average cost is retained internally for profit calculations and sale snapshots.

The cashier must not receive a general inventory query. The cashier can see a product's quantity only when that product appears in the low-stock Warnings view. The cashier is nevertheless allowed to generate the inventory export report, as explicitly agreed; that report contains the complete inventory.

Low-stock condition: `quantity_base <= minimum_quantity_base`. A threshold of zero means the product is warned when its quantity reaches zero.

The product unit is immutable after creation. Product names and prices can change; sale-line snapshots preserve historical values.

### 5.4 `sales`

| Column | SQLite type | Rules / purpose |
|---|---|---|
| `sale_id` | INTEGER | Primary key |
| `receipt_number` | TEXT | Required; unique human-readable receipt number |
| `user_id` | INTEGER | Required FK to the user who completed the sale |
| `session_id` | INTEGER | Required FK to `login_sessions.session_id` |
| `sold_at` | TEXT | Required UTC timestamp; transaction time |
| `total_centi` | INTEGER | Required; total sale amount in centimes; `>= 0` |
| `amount_received_centi` | INTEGER | Required; cash received |
| `change_centi` | INTEGER | Required; change returned; `>= 0` |

Constraint: `amount_received_centi = total_centi + change_centi`. Version 1 supports cash only, so no payment-method table or card-payment field is needed. Completed sales are immutable; do not add a status column merely to show sale status in the bill list. Refunds are separate records.

### 5.5 `sale_items`

| Column | SQLite type | Rules / purpose |
|---|---|---|
| `sale_item_id` | INTEGER | Primary key |
| `sale_id` | INTEGER | Required FK to `sales.sale_id` |
| `product_id` | INTEGER | Required FK to `products.product_id`; restrict deletion |
| `product_name_snapshot` | TEXT | Required; name at time of sale |
| `unit_snapshot` | TEXT | Required; `KG` or `PIECE` at time of sale |
| `quantity_base` | INTEGER | Required; sold grams or pieces; `> 0` |
| `selling_price_centi_per_unit` | INTEGER | Required; selling price at time of sale, per kg/piece |
| `purchase_cost_centi_per_unit` | INTEGER | Required; weighted-average purchase cost at time of sale, per kg/piece |
| `line_total_centi` | INTEGER | Required; rounded line selling amount |
| `line_cost_centi` | INTEGER | Required; rounded cost of goods sold for this line |

For KG products, line amounts are calculated using grams divided by 1000. For PIECE products, the base quantity is the number of pieces. Store the final rounded line totals and costs so historical receipts and reports do not depend on later product-price changes.

### 5.6 `refunds`

| Column | SQLite type | Rules / purpose |
|---|---|---|
| `refund_id` | INTEGER | Primary key |
| `original_sale_id` | INTEGER | Required FK to `sales.sale_id` |
| `user_id` | INTEGER | Required FK to the cashier/owner processing the refund |
| `session_id` | INTEGER | Required FK to `login_sessions.session_id` |
| `refunded_at` | TEXT | Required UTC timestamp |
| `total_refund_centi` | INTEGER | Required; total returned to customer; `>= 0` |

Cashiers can refund any previous sale without owner approval. The refund must be linked to the original receipt. Both full and partial refunds are supported.

### 5.7 `refund_items`

| Column | SQLite type | Rules / purpose |
|---|---|---|
| `refund_item_id` | INTEGER | Primary key |
| `refund_id` | INTEGER | Required FK to `refunds.refund_id` |
| `sale_item_id` | INTEGER | Required FK to the original `sale_items.sale_item_id` |
| `quantity_base` | INTEGER | Required returned grams or pieces; `> 0` |
| `refund_amount_centi` | INTEGER | Required amount returned for this line |
| `cost_reversed_centi` | INTEGER | Required original cost reversed for this returned quantity |

The total quantity refunded across all refund records for one sale item must never exceed the original quantity sold. This aggregate rule must be checked inside the refund transaction (and covered by tests). A refund restores the returned quantity to stock as agreed. It uses the original sale price and original cost snapshot, not the product's current prices.

### 5.8 `restocks`

| Column | SQLite type | Rules / purpose |
|---|---|---|
| `restock_id` | INTEGER | Primary key |
| `product_id` | INTEGER | Required FK to `products.product_id` |
| `user_id` | INTEGER | Required FK to the Owner performing the restock |
| `quantity_received_base` | INTEGER | Required received grams or pieces; `> 0` |
| `purchase_price_centi_per_unit` | INTEGER | Required actual purchase price for this receipt, per kg/piece |
| `selling_price_after_centi_per_unit` | INTEGER | Nullable; new selling price if changed during this restock |
| `restocked_at` | TEXT | Required UTC timestamp |
| `note` | TEXT | Optional note |

A restock increases existing stock. It does not replace the previous quantity. The actual purchase price for the received quantity updates the latest purchase price and the weighted-average cost. The selling price changes only if a new selling price is supplied.

A manual edit of the latest purchase-price reference without receiving stock does not change the weighted-average cost of existing inventory.

### 5.9 `stock_movements`

| Column | SQLite type | Rules / purpose |
|---|---|---|
| `movement_id` | INTEGER | Primary key |
| `product_id` | INTEGER | Required FK to `products.product_id` |
| `movement_type` | TEXT | Required: `INITIAL_STOCK`, `SALE`, `REFUND`, `RESTOCK` or `ADJUSTMENT` |
| `quantity_before_base` | INTEGER | Required; `>= 0` |
| `quantity_change_base` | INTEGER | Required signed quantity delta |
| `quantity_after_base` | INTEGER | Required; `>= 0` |
| `user_id` | INTEGER | Required FK to the responsible user |
| `sale_item_id` | INTEGER | Nullable FK to `sale_items.sale_item_id` |
| `refund_item_id` | INTEGER | Nullable FK to `refund_items.refund_item_id` |
| `restock_id` | INTEGER | Nullable FK to `restocks.restock_id` |
| `reason` | TEXT | Required for `INITIAL_STOCK` and `ADJUSTMENT`; otherwise optional |
| `created_at` | TEXT | Required UTC timestamp |

Constraint: `quantity_after_base = quantity_before_base + quantity_change_base`; the resulting quantity cannot be negative.

Source relationship rules:

- `SALE`: link to one `sale_item_id`.
- `REFUND`: link to one `refund_item_id`.
- `RESTOCK`: link to one `restock_id`.
- `INITIAL_STOCK`: no source FK; require a reason.
- `ADJUSTMENT`: no source FK; require a reason and Owner permission.

**Stock correction decision:** Owner only. The Owner enters the physically counted quantity; the application calculates the difference from the database quantity. A reason is mandatory. The application records the before quantity, signed difference, after quantity, user and timestamp. The quantity must never be edited directly without creating a stock movement.

For a positive correction, use the existing weighted-average cost as the cost basis; if no average cost exists, use the latest purchase-price reference. A negative correction reduces stock while leaving the per-unit weighted-average cost unchanged. Version 1 does not include a separate expense report for damaged/missing stock.

### 5.10 `price_history`

| Column | SQLite type | Rules / purpose |
|---|---|---|
| `price_history_id` | INTEGER | Primary key |
| `product_id` | INTEGER | Required FK to `products.product_id` |
| `price_type` | TEXT | Required: `PURCHASE` or `SELLING` |
| `old_price_centi_per_unit` | INTEGER | Nullable for initial price; otherwise previous price |
| `new_price_centi_per_unit` | INTEGER | Required; new price |
| `change_source` | TEXT | Required: `PRODUCT_CREATION`, `RESTOCK` or `OWNER_EDIT` |
| `user_id` | INTEGER | Required FK to the user making the change |
| `restock_id` | INTEGER | Nullable FK to `restocks.restock_id` |
| `changed_at` | TEXT | Required UTC timestamp |

Every purchase- or selling-price change must be recorded. A restock purchase price is stored both in `restocks` and in `price_history` to support a clear price timeline. The purchase-price history is not the same as the weighted-average inventory cost.

### 5.11 `audit_logs`

| Column | SQLite type | Rules / purpose |
|---|---|---|
| `audit_id` | INTEGER | Primary key |
| `user_id` | INTEGER | Nullable FK; null only for system-generated events |
| `action` | TEXT | Required event code, such as `LOGIN`, `SALE_COMPLETED`, `REFUND_PROCESSED`, `PRODUCT_ARCHIVED`, `STOCK_ADJUSTED`, `USER_DEACTIVATED`, `DB_EXPORTED` or `DB_IMPORTED` |
| `entity_type` | TEXT | Optional entity name, such as `PRODUCT`, `SALE` or `USER` |
| `entity_id` | INTEGER | Optional ID of the affected record |
| `details_json` | TEXT | Optional JSON details; never include passwords or secrets |
| `created_at` | TEXT | Required UTC timestamp |

`stock_movements` and `price_history` are the detailed records for stock and price changes. `audit_logs` provides a broader activity trail for security-sensitive and administrative operations.

### 5.12 `app_settings`

| Column | SQLite type | Rules / purpose |
|---|---|---|
| `setting_key` | TEXT | Primary key |
| `setting_value` | TEXT | Required setting value |
| `updated_at` | TEXT | Required UTC timestamp |

Use for non-secret settings such as display timezone, inventory-report destination, backup directory and UI preferences. Do not store service passwords or API tokens here.

### 5.13 `schema_migrations`

| Column | SQLite type | Rules / purpose |
|---|---|---|
| `version` | INTEGER | Primary key; migration number |
| `description` | TEXT | Required short description |
| `applied_at` | TEXT | Required UTC timestamp |

Every database schema change in a future release must be applied through a numbered migration. Do not silently recreate or discard an existing user's database when the application starts.

---

## 6. Core business calculations

### 6.1 Low-stock warning

A product is in Warnings when:

`quantity_base <= minimum_quantity_base`

The same rule is used for both Owner and Cashier views. The Cashier sees the quantity only for products in this warning result. The Stock Management screen remains Owner-only.

### 6.2 Unit price and line amount

Let:

- `q` = quantity in base units (grams for KG, pieces for PIECE).
- `p` = price in centimes per kg or per piece.
- `scale` = 1000 for KG and 1 for PIECE.

Then:

`line_amount_centi = round_half_up(q * p / scale)`

Use integer arithmetic for `round_half_up`; do not use Python `float`.

### 6.3 Weighted-average purchase cost

When a real restock is received:

`new_average_cost = (old_quantity * old_average_cost + received_quantity * new_purchase_price) / (old_quantity + received_quantity)`

Quantities use the same base unit on both sides, so the ratio is unchanged by using grams instead of kilograms. Round to the nearest centime using the documented integer rounding rule.

Special case: if old quantity is zero, the new average cost equals the new purchase price.

A manual edit to the latest purchase-price reference, without receiving stock, does not recalculate the weighted-average cost.

### 6.4 Sale cost and gross profit

At checkout, each sale line stores the current weighted-average purchase cost as a snapshot. The application also stores the rounded line cost.

For a selected reporting period:

- Net revenue = sale totals for sales completed in the period minus refund amounts processed in the period.
- Net cost of goods sold = sale-line costs for sales completed in the period minus the original costs reversed by refunds processed in the period.
- Gross profit = net revenue minus net cost of goods sold.

Refunds are attributed to the date they are processed. Therefore, a refund processed today for a sale made last week affects today's report, not the already completed report for last week. Operating expenses such as rent and electricity are outside Version 1.

### 6.5 Refund quantity and amount

A refund item must reference an original `sale_item`. The refundable quantity is:

`original quantity sold - sum(previously refunded quantities)`

The requested refund quantity cannot exceed that remaining amount. Refund prices and cost reversal are based on the original sale-item snapshots.

All refunded quantities are returned to stock in Version 1, as agreed. The stock movement is linked to the refund item.

---

## 7. Transactions and integrity rules

Use an explicit write transaction (`BEGIN IMMEDIATE` or an equivalent safe transaction wrapper) for each operation that changes related records. If any step fails, roll back all changes.

### 7.1 Checkout transaction

1. Confirm the user has permission to use Caisse and has an active login session.
2. Validate product IDs and quantities.
3. Check stock availability without exposing normal stock quantities to the Cashier.
4. Create the `sales` row and its `sale_items` rows with product name, unit, selling-price and weighted-cost snapshots.
5. Decrease each product quantity.
6. Create one corresponding `stock_movements` row per sale item.
7. Verify the sale total equals the sum of its line totals.
8. Commit.
9. Attempt receipt printing only after commit.

If the printer is unavailable, the sale remains committed and the application reports that printing failed. Printing failure must never roll back a completed sale.

### 7.2 Restock transaction

1. Confirm Owner permission.
2. Validate received quantity and purchase price.
3. Insert the `restocks` row.
4. Increase product quantity.
5. Update latest purchase price.
6. Recalculate weighted-average purchase cost using the quantity before the restock.
7. Apply a new selling price only if the Owner entered one.
8. Record any price changes in `price_history`.
9. Insert the `stock_movements` row.
10. Commit.

### 7.3 Refund transaction

1. Confirm cashier/owner permission and active login session.
2. Find the original receipt and requested original sale items.
3. Calculate previously refunded quantity for each original sale item.
4. Reject a refund that exceeds the remaining refundable quantity.
5. Calculate the refund amount and cost reversal using original sale snapshots.
6. Insert `refunds` and `refund_items` rows.
7. Increase product stock for every returned item.
8. Update weighted-average cost by adding returned quantity at the original sale item's purchase-cost snapshot.
9. Insert corresponding `stock_movements` rows and audit entry.
10. Commit.

### 7.4 Stock adjustment transaction

1. Confirm Owner permission.
2. Read current quantity and the Owner-entered physical count.
3. Calculate the signed difference.
4. Require a non-empty reason.
5. Update product quantity and insert an `ADJUSTMENT` movement with before, change and after values.
6. Insert an audit entry.
7. Commit.

Do not expose a general direct quantity-edit operation that bypasses this workflow.

---

## 8. Constraints and indexes

### 8.1 Required database constraints

- `users.username`: unique case-insensitive value.
- `products.barcode`: unique when not null.
- Role restricted to `OWNER` or `CASHIER`.
- Product unit restricted to `KG` or `PIECE`.
- Boolean columns restricted to `0` or `1`.
- Stock quantity and minimum quantity must be non-negative.
- Prices and stored monetary totals must be non-negative.
- Sale/refund/restock quantities must be positive.
- A stock movement's after quantity must equal before quantity plus its signed change.
- Sale amount received must equal total plus change.
- Receipt numbers must be unique.
- Foreign keys must be enabled and historical records must not be cascade-deleted.

Some rules involve sums across several rows and cannot be expressed as a simple `CHECK` constraint. Enforce them inside the relevant write transaction and cover them with tests. Examples: sale total equals its item totals; a refund does not exceed the original sold quantity; each completed sale has at least one sale item; and the movement source matches the movement type.

### 8.2 Recommended indexes

- Unique index on `users(username COLLATE NOCASE)`.
- Unique partial index on `products(barcode)` where barcode is not null.
- Index on `products(name COLLATE NOCASE)`.
- Index on `products(is_active, name)`.
- Index on `sales(sold_at)`.
- Index on `sales(user_id, sold_at)`.
- Index on `sale_items(sale_id)`.
- Index on `sale_items(product_id)`.
- Index on `refunds(original_sale_id, refunded_at)`.
- Index on `refund_items(sale_item_id)`.
- Index on `restocks(product_id, restocked_at)`.
- Index on `stock_movements(product_id, created_at)`.
- Index on `price_history(product_id, changed_at)`.
- Index on `login_sessions(user_id, logged_in_at)`.
- Index on `audit_logs(user_id, created_at)`.

Indexes should be created only where useful for actual queries; avoid duplicating indexes already provided by primary-key and unique constraints.

---

## 9. Permissions enforced by application services

SQLite does not provide per-application-user permissions for a shared local database file. The application must enforce roles in its service layer, not merely hide tabs in the UI.

| Operation | Owner | Cashier |
|---|---:|---:|
| Use Caisse | Yes | Yes |
| View Warnings and warned quantities | Yes | Yes |
| Browse full stock list | Yes | No |
| Add/edit/archive products | Yes | No |
| Restock and change prices | Yes | No |
| Adjust stock with reason | Yes | No |
| View Sales History | Yes | No |
| Calculate Profit | Yes | No |
| Manage users | Yes | No |
| Process refunds from original receipt | Yes | Yes |
| Export inventory report | Yes | Yes |
| Choose or change report recipient settings | Yes | No |
| Export complete database | Yes | No |
| Import complete database | Yes | No |

The inventory export deliberately remains available to both roles, even though the Cashier cannot browse Stock Management. The report contains product name, available quantity, and purchase price formatted as `DA/kg` or `DA/piece`; it has no separate Unit column and includes export date/time.

A user with direct Windows access to the SQLite file could bypass application permissions. Protect the Windows account and the database/backup directories accordingly. The application can prevent ordinary cashier actions, but it cannot make a local database file tamper-proof against a person with full operating-system access.

---

## 10. Backup, export and import

### 10.1 Automatic daily backup

Create a local database backup automatically once per day while the application is running, and check at application startup whether that day's backup is missing. If the PC is off for an entire day, no local application can run a backup that day; this limitation must be documented.

Use SQLite's online backup API. A backup must be validated before it is treated as successful. Backup retention duration and destination should be configurable; do not delete the only valid backup.

### 10.2 Manual full database export/import

- Owner only.
- Export a consistent SQLite backup to a location selected by the Owner.
- Import must validate the file, schema version and database integrity before replacing the current database.
- Before import, create a safety backup of the current database.
- Require explicit confirmation because import replaces the current store data.
- Log successful export/import operations in `audit_logs`.

### 10.3 Inventory report export

This is not a database backup. Both Owner and Cashier can choose:

- Save CSV/PDF locally using a file-location dialog; or
- Send the report to the Owner's preconfigured destination when internet is available.

The Cashier can use the configured recipient but cannot view or edit the destination settings. Email/Telegram delivery implementation is a later integration decision; normal POS operation remains offline.

---

## 11. Product lifecycle and history

- A product with historical sales, refunds, restocks or stock movements is archived, not physically deleted.
- Archived products do not appear in normal Caisse product search or the active Stock list.
- Historical sales and reports continue to display their snapshots.
- Do not change a product's unit after it has been created. Create a separate product if the unit must differ.
- Product name changes do not rewrite old receipts.
- Price changes do not rewrite old receipts or sale costs.
- The latest purchase price is the latest actual or Owner-recorded purchase-price reference. The weighted-average cost changes only when stock is received or returned, not when the reference price is manually edited.

---

## 12. Acceptance tests for the database layer

Before implementing the GUI, `test_database.py` and service tests should verify at least:

1. A new database initializes all expected tables and records its schema version.
2. Foreign keys are enabled for every connection.
3. Duplicate usernames are rejected regardless of letter case.
4. Duplicate non-empty barcodes are rejected.
5. KG quantities accept fractional kilograms through gram storage; PIECE quantities remain whole.
6. Product units cannot be changed after product creation.
7. A product at or below its threshold appears in the warning query.
8. Cashier queries cannot retrieve the general stock list through application services.
9. A sale decreases stock and records a receipt, sale items and stock movements atomically.
10. Insufficient stock rejects checkout without partial changes.
11. Printer failure does not undo a committed sale.
12. Restocking adds to existing stock, updates latest purchase price and recalculates weighted-average cost.
13. A manual latest-purchase-price edit does not change weighted-average cost.
14. Full and partial refunds use original sale prices and costs.
15. Cumulative refunds cannot exceed the original quantity sold.
16. Refunds restore stock and create stock movement records atomically.
17. Owner-only stock adjustment requires a reason and records before/change/after quantities.
18. Historical sales remain unchanged after product name or price edits.
19. Profit calculations correctly subtract refunds processed within the selected period.
20. Database backup can be opened and passes an integrity check.
21. Invalid or incompatible database imports are rejected without replacing the current database.
22. Deactivating a cashier preserves historical sales and login sessions.

---

## 13. Implementation order after this design is approved

1. Implement SQLite connection and initialization in `database.py`.
2. Implement schema creation and migration handling.
3. Add indexes, constraints and transaction helpers.
4. Write database initialization and integrity tests.
5. Implement authentication and login sessions in `auth.py`.
6. Implement products, restocks, stock movements and adjustments in `inventory.py`.
7. Implement checkout and refunds in `sales.py`.
8. Implement sales history, profit calculations and exports in `reports.py`.
9. Add automatic backup and Owner-only full database import/export.

Do not build GUI screens until the database operations and their tests are reliable.

---

## 14. Decisions fixed for Version 1

- Windows desktop application, one PC, offline-first.
- Python, PySide6 and SQLite.
- Owner and Cashier roles.
- Product units: KG or PIECE; no categories or product images.
- KG quantities stored as grams; piece quantities stored as integers.
- Money stored as integer centimes.
- Stock Management displays the latest purchase price; weighted-average cost is internal for profit.
- Cashiers cannot browse full stock, but can see quantities for low-stock warnings.
- Both roles can export inventory reports and send them to the Owner's configured destination.
- Only the Owner can export or import the full database.
- Cashiers can refund any previous sale, with full/partial quantity limits and original sale prices.
- Refunds restore returned quantities to stock.
- Stock corrections are Owner-only, require a reason and create a movement record.
- Completed sales are committed before receipt printing is attempted.
- Automatic local backup is daily; manual export remains Owner-only.
- Mobile app, multi-PC support, categories and card payments are future scope.
