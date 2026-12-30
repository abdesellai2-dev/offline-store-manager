# Offline Store Manager — Integration Test Report

**Scope:** Service-layer integration and static application checks for the current Version 1 implementation.

**Environment:** Linux test container, Python 3.13, SQLite available. PySide6 and Windows printer APIs are not available in this environment.

## 1. Automated test suite

The current database, authentication and inventory test suites were run together against the current service modules:

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

| Suite | Result |
|---|---:|
| Database | 47 passed |
| Authentication | 36 passed |
| Inventory | 53 passed |
| **Total** | **136 passed, 0 failed** |

## 2. Service integration smoke test

A fresh temporary SQLite database was used. The following end-to-end workflows were executed:

1. Initialize database and create the first Owner.
2. Owner login and cashier account creation.
3. Owner creates a KG product with initial stock and a barcode.
4. Owner logs out; Cashier logs in.
5. Cashier searches for a product by barcode; the returned sellable-product object contains no stock quantity or purchase price.
6. Cashier previews and completes a cash sale.
7. Sale deducts stock and commits receipt data.
8. Low-stock warning exposes the remaining quantity to the Cashier.
9. Cashier processes a partial refund against the original receipt.
10. Refund uses the original price and restores the returned quantity.
11. Owner logs in and restocks the product at a new purchase price.
12. Latest purchase price and weighted-average cost are maintained by the inventory service.
13. Owner retrieves sales history and original receipt details, including the refund.
14. Profit calculation accounts for sales, refunds and reversed product cost.
15. Inventory CSV export is generated.
16. Database backup is created and validated.

All assertions in this smoke test passed.

## 3. Static checks

- `database.py`, `auth.py`, `inventory.py`, `sales.py`, `reports.py`, `main.py` and `ui.py` compile successfully.
- Owner and Cashier navigation entries are defined in `MainWindow`.
- The current UI maps the planned screens to page classes/dialogs.
- The Cashier navigation excludes Stock Management, Sales History, Profit, Cashier Management and full database import/export.
- The Owner-only Settings dialog checks the SETTINGS permission.

## 4. Not verified in this environment

The following require a local GUI/hardware run and are not claimed as passed:

- Actual PySide6 window rendering and interactive navigation.
- First-run Owner setup and login through the GUI.
- Keyboard focus and USB barcode scanner behaviour in the real Caisse screen.
- Printing through an installed Windows thermal printer.
- Printer disconnection and recovery behaviour on Windows.
- PDF export (the PDF writer uses PySide6 Qt APIs).
- Windows application-data paths, daily backup startup behaviour and executable packaging.
- Database import through the GUI, including closing/restarting the running app.

## 5. External integrations deliberately pending

- Email, Telegram or WhatsApp delivery of inventory reports: provider not selected yet.
- Card payments: excluded from Version 1.
- Mobile synchronization: future version.

## 6. Conclusion

The database, authentication and inventory automated suites pass, and the core database/authentication/inventory/sales/reports service workflow passed the integration smoke test.

This does **not** constitute full Windows GUI acceptance. Before packaging, run the application on the target Windows machine, verify the hardware workflows, and complete the outstanding GUI acceptance checks above.
