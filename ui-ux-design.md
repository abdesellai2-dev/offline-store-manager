# Offline Store Manager — UI/UX Design Specification

**Document version:** 1.0  
**Status:** UI/UX design baseline for review  
**Target platform:** Windows desktop  
**Technology:** Python, PySide6  
**Application type:** Single-PC, offline-first point-of-sale and inventory application

---

## 1. Purpose and scope

This document defines the screens, navigation, layout, visible information, user actions, dialogs, and role-based visibility for Version 1 of Offline Store Manager.

It is a UI/UX specification. It does not implement the GUI or change the business rules defined in `database-design.md` and `architecture.md`.

### 1.1 Design principles

1. The application is designed for a Windows desktop and one shared PC.
2. The interface must remain usable without an internet connection.
3. Owner and Cashier see different navigation and data.
4. The cashier must not see general inventory quantities. The only in-app exception is the quantity shown for products in the low-stock Warnings screen.
5. Both roles can generate the complete inventory export report. This is an intentional exception to the cashier's in-app stock visibility restriction.
6. No product images are displayed.
7. No product categories are included in Version 1.
8. Caisse, Warnings, Stock, Sales History, Profit, Cashier Management, and Export/Import are separate functional areas as described below.
9. The UI calls existing service modules. It must not contain SQL or duplicate business calculations.
10. No popup, sound, or operating-system notification is used for low-stock warnings. The Warnings navigation item changes appearance instead.

### 1.2 Explicitly out of scope for Version 1

- Mobile application or mobile synchronization.
- Multiple computers or LAN synchronization.
- Card payments.
- Product images.
- Product categories.
- Live cashier activity monitoring.
- Customer accounts and supplier management.
- Expense accounting.
- Email/Telegram delivery implementation until its provider integration is selected and implemented.

The interface includes the agreed **Send to owner** inventory-export choice, but the actual email/Telegram provider and credential setup are future integration work. The core application must work normally without that integration or an internet connection.

---

## 2. Global window layout

### 2.1 Main application shell

After a successful login, the application uses one main window with:

- A left navigation sidebar.
- A top header showing the current section, logged-in user's display name, role, and Logout action.
- A central content area for the selected screen.
- Consistent search, table, form, and dialog styling.

Suggested starting window size: approximately 1200 × 760 pixels. The window should be resizable. Important controls must remain usable at smaller supported resolutions; tables should use sensible minimum widths and horizontal scrolling when necessary.

### 2.2 Navigation by role

**Owner navigation**

1. Caisse
2. Warnings
3. Stock Management
4. Sales History
5. Profit
6. Cashier Management
7. Export / Import

Owner-only Settings may be opened from the header or the Export / Import area. Settings must not become a general-purpose collection of unrelated options.

**Cashier navigation**

1. Caisse
2. Warnings
3. Export Inventory action

The Cashier must not see Stock Management, Sales History, Profit, Cashier Management, or full Database Export/Import navigation items. The cashier can use the same inventory-export workflow as the owner.

### 2.3 Header

The header shows:

- Current screen title.
- Logged-in display name.
- Role label: Owner or Cashier.
- Logout action.

The UI must not display password information or internal database identifiers.

### 2.4 Visual style

- Clean, practical desktop interface with compact tables and readable text.
- No product images or decorative product cards.
- Use text and clear icons for actions.
- Destructive actions use a warning colour and require confirmation.
- Success and error messages are shown near the relevant operation or in a brief application message area; they must not conceal important data.
- Low-stock state is communicated by the Warnings navigation item as specified in Section 5.

The exact colour palette, font, icon set, and theme implementation are Technical Design decisions.

---

## 3. First-run Owner setup screen

This screen appears only when the database has no user account and `auth.owner_setup_required()` reports that the initial Owner must be created.

### Fields

- Owner display name.
- Username.
- Password.
- Confirm password.

### Actions

- **Create Owner**: validates the fields and calls the authentication service to create the first Owner account.
- The Owner cannot proceed until the initial account is created successfully.

### Validation and errors

- Required fields cannot be empty.
- Username must satisfy the authentication service's rules and must be unique.
- Password and confirmation must match.
- Password policy feedback must be clear and must not reveal stored password information.
- On success, proceed to the Login screen.

This screen is not a normal account-registration screen. Cashiers cannot create their own accounts.

---

## 4. Login screen

### Layout

A compact centered login form containing:

- Application name.
- Username field.
- Password field.
- Login button.

### Behaviour

1. User enters credentials.
2. UI calls `auth.login()`.
3. If successful, the application opens the main window using the returned authenticated session and role.
4. If unsuccessful, remain on the Login screen.

### Error states

- Invalid username or password: show one generic message, such as **Incorrect username or password**.
- Deactivated account: show a safe account-unavailable message without exposing sensitive account details.
- Session/database error: show a clear safe message and do not open the main window.

The application startup process handles a stale session left after an unexpected shutdown before showing Login. The user should not be asked to manually edit the database.

---

## 5. Warnings screen — Owner and Cashier

### Purpose

Show products whose available quantity is at or below their configured minimum quantity.

### Navigation appearance

- No active warning: neutral/light navigation item, with no alert count.
- One or more active warnings: pale red background or red accent and a visible count.
- The colour/count updates when the screen is refreshed or after an operation that changes stock.
- Do not display popup notifications, sounds, or operating-system notifications.

### Screen contents

A simple table with only warning products:

| Column | Description |
|---|---|
| Product name | Product name |
| Available quantity | Remaining quantity, displayed with its unit |
| Minimum quantity | Configured warning threshold, displayed with its unit |

The table contains no normal-stock products.

### Permissions and visibility

- Both Owner and Cashier can open Warnings.
- The cashier sees quantities only for products returned by the low-stock warning query.
- The cashier must not receive or display a general product-stock list through this screen.
- The Owner may also see the warning list; the Owner's complete inventory remains in Stock Management.

### Empty state

When there are no warnings, show: **No low-stock products.**

### Refresh behaviour

The warning list is refreshed when the screen is opened and after successful stock-changing operations. It does not require internet access.

---

## 6. Caisse screen — Owner and Cashier

Caisse is the main checkout screen. Both roles can use it.

### 6.1 Layout

The screen is divided into two practical areas:

**Product entry area**

- Product search field.
- Barcode input support.
- Search results containing product name, unit, and selling price.
- Add-to-bill action.

**Current bill area**

- Added product name.
- Quantity.
- Unit selling price.
- Line total.
- Change quantity or remove a line before checkout.
- Bill total.
- Amount received field.
- Change due display.
- Complete Checkout button.
- Refund action.

There is no product image and no stock-quantity column in Caisse.

### 6.2 Product search and barcode scanning

- Search by product name.
- A USB barcode scanner is treated as keyboard input by the UI.
- When a full barcode is received, the matching product is added or selected according to the final scanner interaction design.
- Search results show name, unit, and selling price only.
- The cashier must not see normal available stock through search results, bill lines, or checkout messages.
- If the requested quantity cannot be sold, show a safe message such as **Requested quantity is unavailable** without exposing the remaining normal stock quantity.

### 6.3 Bill behaviour

- The cashier can add multiple products.
- Quantity is decimal for KG products and whole-number for PIECE products.
- The UI displays quantities in normal units (for example, `1.750 KG` or `2 pieces`).
- Line totals and bill total are supplied/calculated using the service layer's approved monetary rounding rules.
- The cashier can change quantities or remove uncommitted bill lines.
- A bill that has not been checked out is not a completed sale and must not change inventory.

### 6.4 Cash checkout sequence

1. Cashier reviews the bill total.
2. Cashier enters the amount received.
3. The UI displays the change due.
4. Cashier selects **Complete Checkout**.
5. UI calls `sales.complete_sale()`.
6. Only after the service confirms a successful commit does the UI show sale completion and attempt receipt printing.
7. If printing fails or the printer is disconnected, the sale remains completed and stock remains deducted. Show a message that the sale was saved but the receipt could not be printed.

The UI must not retry the checkout transaction automatically after a printer failure. Printing and sale commitment are separate actions.

### 6.5 Successful checkout state

Show:

- Receipt number.
- Total.
- Amount received.
- Change returned.
- Printing result.

Provide a clear action to start the next bill. Reprinting an already committed receipt may be offered from receipt details in a later UI implementation; it must never create a second sale.

### 6.6 Refund workflow from Caisse

The cashier can refund any previous sale without Owner approval.

1. Select **Refund**.
2. Enter or scan the original receipt number.
3. UI calls `sales.get_sale_for_refund()`.
4. Show the original receipt's refundable product lines, original prices, quantities sold, and remaining refundable quantities.
5. Cashier selects the returned product line(s) and quantity/quantities.
6. Show the refund amount calculated using the original sale price.
7. Cashier confirms **Process Refund**.
8. UI calls `sales.process_refund()`.
9. On success, show the refund receipt/details and confirmation.

Rules:

- Support full and partial refunds.
- The total refunded quantity for a sale line cannot exceed the original sold quantity minus previous refunds.
- A refund is a separate historical transaction; it does not delete or rewrite the original sale.
- Returned quantity is restored to stock according to the approved Version 1 refund rule.
- Record the cashier, time, original receipt, returned quantities, and refund amount.

### 6.7 Caisse error states

- Product not found.
- Product archived/unavailable.
- Invalid quantity or unit precision.
- Insufficient stock (do not disclose the exact normal remaining quantity to Cashier).
- Amount received is less than the bill total.
- Database/checkout error: keep the uncommitted bill visible where safe and clearly indicate that no sale was completed.
- Printer unavailable: sale remains committed; only printing is unsuccessful.
- Receipt not found for refund.
- Requested refund exceeds remaining refundable quantity.

---

## 7. Stock Management screen — Owner only

### Purpose

Provide the Owner with the complete active inventory and all product-management operations.

### 7.1 Main product table

The screen contains:

- **Add Product** button.
- Search field.
- Sort selector.
- Product table.

Suggested columns:

| Column | Description |
|---|---|
| Product name | Product name |
| Quantity | Quantity with unit, e.g. `12.500 KG` or `8 PIECE` |
| Latest purchase price | `DA/kg` or `DA/piece` |
| Selling price | `DA/kg` or `DA/piece` |
| Actions | Edit (pencil) and Archive/Delete action |

The Stock screen displays the **latest purchase price**. It does not display weighted-average purchase cost as the purchase-price column. Weighted-average cost is an internal value used for profit calculation.

### 7.2 Search and sorting

Search by product name and, where supported, barcode.

Sort options:

- Name (A–Z / Z–A).
- Quantity (ascending / descending).
- Recently added.
- Last restock date (newest / oldest).

Sorting must not change product data.

### 7.3 Add Product dialog

Fields:

- Product name.
- Unit: KG or PIECE.
- Initial quantity.
- Minimum quantity for warnings.
- Latest/initial purchase price per kg or piece.
- Selling price per kg or piece.
- Barcode (optional).

Actions:

- **Save Product**.
- **Cancel**.

Validation:

- Product name is required.
- Unit must be KG or PIECE.
- KG quantities support the specified decimal precision; PIECE quantity must be a whole number.
- Quantities and prices cannot be negative.
- Barcode, when entered, must be unique.
- A product's unit is not editable after creation.

Initial stock creation must be recorded as an initial stock movement with the responsible Owner.

### 7.4 Edit Product dialog (pencil button)

The edit dialog is opened from the pencil button and groups the Owner's operations without adding separate unnecessary screens.

**Product details**

- Name.
- Barcode.
- Minimum stock quantity.
- Unit shown read-only.

**Prices**

- Latest purchase price.
- Selling price.

A manual price edit records the old and new values in price history and records the responsible Owner. Manual editing of the latest purchase price does not silently recalculate weighted-average cost; actual restocking performs the weighted-average calculation.

**Restocking section**

- Quantity received.
- Purchase price for the received quantity.
- Optional new selling price after restocking.
- Confirm Restock action.

Restocking adds the received quantity to existing stock; it does not replace the old quantity. It records a restock, stock movement, price history where applicable, latest purchase price, weighted-average purchase cost, and last restock date.

**Stock correction section**

- Actual counted quantity.
- Mandatory reason.
- Difference preview (actual quantity minus recorded quantity).
- Confirm Adjustment action.

Stock correction is Owner-only and must be recorded as a stock movement and audit event. The user must confirm before it is saved.

### 7.5 Archive/Delete action

The product-row delete action archives/deactivates the product rather than physically deleting historical records.

Confirmation dialog:

**Archive this product?**

- Yes, Archive.
- Cancel.

Archived products no longer appear in normal sale search or the active Stock list. Historical sales, refunds, price history, restocks, and stock movements remain preserved.

### 7.6 Stock Management restrictions

- Owner only.
- Cashier must not see this navigation item or receive a product-list query.
- Service-level permission checks remain mandatory; hiding the navigation item is not sufficient security.

---

## 8. Sales History screen — Owner only

### Purpose

Show completed sales in one history view. Version 1 does not include a separate live activity view.

### Main table

| Column | Description |
|---|---|
| Receipt number | Unique receipt identifier |
| Date/time | Sale date/time in `Africa/Algiers` local time |
| Cashier | Display name of the cashier who completed the sale |
| Total | Total amount in DA |

**Do not add a Status column.** The Owner can open a row to inspect the receipt.

### Filters and search

- Search by receipt number.
- Filter by cashier.
- Filter by date or date range.
- Sort by date/time, newest first by default.

### Receipt details view/dialog

Show:

- Receipt number.
- Sale date/time.
- Cashier.
- Product lines, including historical product name, unit, quantity, selling price, and line total.
- Bill total.
- Amount received.
- Change returned.
- Related refund records, if any, displayed separately from the original sale.

The original sale remains unchanged after a refund. Do not merge a refund into the original receipt or display a misleading status column in the bill list.

### Empty state

Show a simple message when no sales match the selected filters.

---

## 9. Profit screen — Owner only

### Purpose

Calculate gross profit from historical sales and refund records for a selected period.

### Period selection

Provide preset period controls:

- Last 24 hours (rolling 24-hour interval).
- Today (current local calendar day in `Africa/Algiers`).
- Yesterday (previous local calendar day).
- Last 7 days.
- Last 30 days.
- Custom period (start date and end date).

The screen must show the selected date/time boundaries so the Owner can understand exactly what is included.

### Results

Display at least:

- Sales revenue in the selected period.
- Refund amount in the selected period.
- Net sales revenue.
- Net cost of goods sold after reversing costs for refunded quantities in the period.
- Gross profit.
- Number of completed sales, where available from the report service.

Calculation:

`Net sales revenue = sales revenue - refunds processed in the selected period`

`Net cost of goods sold = cost of products sold - cost reversed by refunds processed in the selected period`

`Gross profit = net sales revenue - net cost of goods sold`

The report uses historical purchase-cost snapshots recorded on sale lines. Later price changes and restocking must not rewrite historical sale costs.

This is **gross profit**, not net profit. Rent, electricity, salaries, and other operating expenses are not included in Version 1.

### Empty state

If no transactions exist in the selected period, display zero totals and a clear no-data message. Do not show an error for a valid period with no sales.

---

## 10. Cashier Management screen — Owner only

### Main table

Suggested columns:

- Display name.
- Username.
- Account actions.

Do not display passwords or password hashes.

### Actions

**Add Cashier**

Fields:

- Display name.
- Username.
- Password.
- Confirm password.

**Edit Cashier**

- Change display name.
- Change username, subject to uniqueness rules.

**Reset Password**

- Enter new password.
- Confirm new password.
- Save securely through `auth.py`.

**Deactivate / Reactivate**

- Ask for confirmation before deactivation.
- Deactivated cashiers cannot log in.
- Their previous sales, refunds, and sessions remain in history.

The Owner is the only role allowed to manage cashier accounts. Cashiers cannot create accounts or change their own roles.

---

## 11. Export / Import screen and inventory export dialog

There are two distinct operations: inventory report export and complete database export/import. They must never be confused.

### 11.1 Inventory report export — Owner and Cashier

Both roles can open **Export Inventory**.

First show a choice:

- **Save locally**.
- **Send to owner**.
- **Cancel**.

**Save locally flow**

1. User selects Save locally.
2. Show a Save File dialog to select the destination and filename.
3. Allow CSV or PDF format.
4. Generate the report and save it.
5. Show the saved location and export completion result.

**Send to owner flow**

1. User selects Send to owner.
2. Use the Owner's preconfigured destination; the Cashier cannot change the recipient.
3. Generate the report and send it when the selected provider integration is available and internet access exists.
4. Show success or a clear delivery error.
5. If unavailable/offline, do not pretend the report was sent. Offer local saving instead.

Owner and Cashier use the same report-generation operation. Only the Owner can configure the destination/integration settings.

**Inventory report contents**

- Product name.
- Available quantity.
- Latest purchase price, formatted as DA/kg or DA/piece.
- Export generation date and time.

There is no separate Unit column. The price format identifies the unit. The report contains the full inventory, including normal-stock products. This is the explicitly authorized export exception for Cashiers; the full list is not displayed in the Cashier's in-app Stock screen because that screen does not exist for Cashiers.

### 11.2 Full database export — Owner only

- Button: **Export Database**.
- Open a Save File dialog.
- Create a consistent full SQLite backup using the database backup service.
- Validate the backup before reporting success.
- Do not overwrite an existing destination without explicit confirmation or a new filename.
- Cashiers must not see or invoke this operation.

### 11.3 Full database import — Owner only

- Button: **Import Database**.
- Open a file picker.
- Validate that the selected file is a supported Offline Store Manager database and that its integrity and schema are valid.
- Show a clear warning that importing replaces the current application database.
- Require explicit Owner confirmation.
- Create a backup of the current database before replacement.
- Restore only after validation succeeds.
- If validation or restoration fails, preserve the current database and display a safe error.
- Cashiers must not see or invoke this operation.

Automatic daily backup is not a manual export/import action and does not require a reminder. Its scheduling and status belong to application lifecycle/technical design.

---

## 12. Settings — Owner only

Keep Settings limited to actual Version 1 configuration.

Potential settings in Version 1:

- Owner's inventory-report delivery destination once the email/Telegram integration is selected and implemented.
- Display preferences only if they are actually configurable.

Do not store email passwords, Telegram bot tokens, or other secrets as plain values in SQLite `app_settings`. Use Windows-protected credential storage when external delivery is implemented.

Do not add category management, customer management, supplier management, or unrelated settings.

---

## 13. Shared dialogs and feedback

Use consistent dialogs for the following cases:

| Situation | Dialog/feedback |
|---|---|
| Archive product | Confirmation required |
| Stock adjustment | Show quantity difference and require reason/confirmation |
| Restock | Confirm received quantity and purchase price before saving |
| Refund | Show original receipt, returned lines, refundable quantities, and refund total before confirmation |
| Database import | High-impact replacement warning and explicit confirmation |
| Database export | Destination picker and result |
| Inventory export | Local save or Send to owner choice |
| Printer failure | Sale remains completed; clearly report print failure |
| Validation error | Explain which field/action needs correction |
| Database failure | Safe error; do not show SQL or traceback to user |

Never show success before the service operation has committed successfully.

---

## 14. Role-based screen matrix

| Screen/action | Owner | Cashier |
|---|:---:|:---:|
| First-run Owner setup | First-run only | No |
| Login / Logout | Yes | Yes |
| Caisse | Yes | Yes |
| See normal stock in Caisse search/bill | Not required | No |
| Warnings and low-stock quantities | Yes | Yes |
| Full Stock Management list | Yes | No |
| Add/edit/archive products | Yes | No |
| Restock | Yes | No |
| Stock correction | Yes | No |
| Sales History | Yes | No |
| Receipt details from Sales History | Yes | No |
| Refund from Caisse using receipt lookup | Yes | Yes |
| Profit | Yes | No |
| Cashier Management | Yes | No |
| Inventory report export | Yes | Yes |
| Save inventory report locally | Yes | Yes |
| Send inventory report to Owner | Yes | Yes |
| Configure report recipient | Yes | No |
| Full database export | Yes | No |
| Full database import | Yes | No |
| Application settings | Yes | No |

The service layer must enforce permissions. UI navigation visibility is an additional usability layer, not the security boundary.

---

## 15. Keyboard and interaction requirements

- Keyboard navigation must be possible between fields and primary actions.
- Enter in the product search field should select/submit the search result when unambiguous.
- Barcode scanner input should be handled as keyboard input and must not accidentally submit a checkout.
- Enter in the amount-received field may calculate/update change, but it must not complete a sale without an explicit checkout action.
- Destructive actions must not be triggered by an accidental single keypress.
- Numeric fields must validate the correct precision for KG, PIECE, DA/kg, and DA/piece.

Exact shortcuts and scanner timing behaviour are Technical Design details.

---

## 16. UI/service integration rules

The UI uses the service layer as follows:

| UI screen | Service module |
|---|---|
| First-run Owner setup / Login / Logout | `auth.py` |
| Cashier Management | `auth.py` |
| Stock Management | `inventory.py` |
| Warnings | `inventory.py` |
| Caisse product search / checkout / refund | `sales.py` |
| Sales History / receipt details | `reports.py` |
| Profit | `reports.py` |
| Inventory report generation | `reports.py` |
| Full database export/import | `database.py` and application coordinator |
| Startup/shutdown and daily backup check | `main.py` and `database.py` |

Rules:

- UI functions receive or access the current authenticated session and database connection through the application coordinator.
- UI event handlers call service functions and handle their documented results/exceptions.
- UI code must not issue SQL queries directly.
- UI code must not duplicate stock, refund, or profit calculations.
- The UI must not start a database transaction around a service operation.
- Printer access occurs only after a successful checkout commit.

---

## 17. Screen design completion checklist

Before GUI implementation begins, verify that:

- [ ] Owner and Cashier navigation are distinct.
- [ ] Cashier cannot access the full Stock screen or normal stock quantities through Caisse search/bill.
- [ ] Cashier can see quantity only in Warnings for low-stock products.
- [ ] Both roles can export the full inventory report.
- [ ] Inventory report offers Save locally and Send to owner.
- [ ] Only Owner can export/import the full database.
- [ ] Caisse supports product search, barcode entry, bill editing, cash received, change, and checkout.
- [ ] Printer failure does not undo a committed sale.
- [ ] Refunds are started from Caisse using the original receipt.
- [ ] Stock Management has Add, Search, Sort, Edit/Restock, Stock Adjustment, and Archive actions.
- [ ] Stock sorting includes last restock date.
- [ ] Warnings navigation changes appearance when warning items exist, without popups.
- [ ] Sales History is one history view and has no Status column.
- [ ] Profit supports preset and custom periods.
- [ ] Cashier Management is Owner-only.
- [ ] No product images, categories, card payments, mobile app, or live activity screen are introduced.

---

## 18. Next project phase

After this UI/UX specification is reviewed and approved, the next phase is **Technical Design**. It will define the concrete PySide6 widget/component structure, event handlers, formatting/validation helpers, printer and barcode-scanner integration, Windows application-data paths, daily backup lifecycle, database import replacement procedure, and packaging approach.

GUI implementation begins only after the UI/UX and Technical Design are approved.
