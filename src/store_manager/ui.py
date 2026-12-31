"""PySide6 application shell and Caisse screen for Offline Store Manager.

The Caisse page uses the sales service for cashier-safe product search,
checkout previews, committed sales and refunds. It does not query or display
ordinary stock quantities and contains no SQL business logic.
"""

from __future__ import annotations

import html
import logging
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QDialog,
    QDialogButtonBox,
    QDateEdit,
    QFormLayout,
    QFileDialog,
    QFrame,
    QGroupBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QHeaderView,
    QInputDialog,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import auth, database as db, inventory, reports, sales


APP_STYLESHEET = """
QWidget {
    background: #FFF2DF;
    color: #3E2522;
    font-family: "Berthold Block";
    font-size: 11pt;
    font-weight: 600;
}
QFrame#header {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                stop:0 #FFF2DF, stop:1 #FFE0B2);
    border-bottom: 1px solid #D3A376;
}
QFrame#sidebar {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 #3E2522, stop:1 #8C6E63);
    border-right: 1px solid #8C6E63;
}
QFrame#sidebar QLabel {
    color: #FFF2DF;
}
QLabel#appTitle {
    font-family: "Berthold Block";
    font-size: 16pt;
    font-weight: 700;
    color: #3E2522;
}
QLabel#pageTitle {
    font-family: "Berthold Block";
    font-size: 17pt;
    font-weight: 700;
    color: #3E2522;
}
QLabel#muted {
    color: #76584E;
    background: transparent;
    border: none;
    padding: 0;
    font-weight: 600;
}
QFrame#sidebar QLabel#muted {
    color: #FFE0B2;
}
QLabel#roleBadge {
    background: #D3A376;
    color: #3E2522;
    border-radius: 8px;
    padding: 5px 9px;
    font-weight: 700;
}
QLineEdit, QComboBox, QDateEdit, QDoubleSpinBox, QSpinBox {
    background: #FFF2DF;
    color: #3E2522;
    font-weight: 600;
    border: 1px solid #D3A376;
    border-radius: 6px;
    padding: 8px 10px;
    selection-background-color: #D3A376;
    selection-color: #3E2522;
}
QLineEdit:focus, QComboBox:focus, QDateEdit:focus,
QDoubleSpinBox:focus, QSpinBox:focus {
    border: 2px solid #8C6E63;
}
QTableWidget {
    background: #FFF2DF;
    color: #3E2522;
    font-weight: 600;
    border: 1px solid #D3A376;
    border-radius: 8px;
    gridline-color: #FFE0B2;
    selection-background-color: #FFE0B2;
    selection-color: #3E2522;
    alternate-background-color: #FFE0B2;
}
QHeaderView::section {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 #FFE0B2, stop:1 #D3A376);
    color: #3E2522;
    border: none;
    border-bottom: 1px solid #8C6E63;
    padding: 8px;
    font-weight: 700;
}
/* Every button uses the same warm-brown gradient, including primary buttons. */
QPushButton, QPushButton#primaryButton {
    color: #FFF2DF;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                                stop:0 #8C6E63, stop:1 #3E2522);
    border: 1px solid #8C6E63;
    border-radius: 7px;
    padding: 8px 13px;
    font-family: "Berthold Block";
    font-weight: 700;
}
QPushButton:hover, QPushButton#primaryButton:hover {
    color: #3E2522;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                                stop:0 #FFE0B2, stop:1 #D3A376);
    border: 1px solid #8C6E63;
}
QPushButton:pressed, QPushButton#primaryButton:pressed {
    color: #FFF2DF;
    background: #3E2522;
    border: 1px solid #3E2522;
}
QPushButton:disabled, QPushButton#primaryButton:disabled {
    color: #FFF2DF;
    background: #8C6E63;
    border: 1px solid #8C6E63;
}
QListWidget {
    background: transparent;
    color: #FFF2DF;
    font-weight: 600;
    border: none;
    outline: none;
    padding: 10px 8px;
}
QListWidget::item {
    color: #FFF2DF;
    min-height: 38px;
    padding: 4px 10px;
    margin: 2px 0;
    border-radius: 6px;
}
QListWidget::item:hover {
    background: rgba(255, 224, 178, 0.22);
    color: #FFF2DF;
}
QListWidget::item:selected {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                stop:0 #D3A376, stop:1 #FFE0B2);
    color: #3E2522;
    font-weight: 700;
}
QStackedWidget QWidget#placeholderPage {
    background: #FFF2DF;
    border: 1px solid #D3A376;
    border-radius: 10px;
}
QDialog {
    background: #FFF2DF;
    color: #3E2522;
}
QToolTip {
    background: #3E2522;
    color: #FFF2DF;
    border: 1px solid #D3A376;
    padding: 5px;
}
"""


class OwnerSetupDialog(QDialog):
    """Collect and create the first Owner account; no normal signup is offered."""

    def __init__(self, connection: sqlite3.Connection, parent: QWidget | None = None):
        super().__init__(parent)
        self.connection = connection
        self.setWindowTitle("Create the Owner account")
        self.setModal(True)
        self.setMinimumWidth(420)

        layout = QVBoxLayout(self)
        title = QLabel("Welcome to Offline Store Manager")
        title.setObjectName("appTitle")
        description = QLabel(
            "Create the first Owner account. The Owner will manage cashier accounts and store settings."
        )
        description.setWordWrap(True)
        description.setObjectName("muted")
        layout.addWidget(title)
        layout.addWidget(description)

        form = QFormLayout()
        self.display_name_input = QLineEdit()
        self.display_name_input.setMaxLength(100)
        self.display_name_input.setPlaceholderText("Owner display name")
        self.username_input = QLineEdit()
        self.username_input.setMaxLength(64)
        self.username_input.setPlaceholderText("Username")
        self.password_input = QLineEdit()
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.setPlaceholderText("At least 8 characters")
        self.confirm_input = QLineEdit()
        self.confirm_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm_input.setPlaceholderText("Repeat password")
        form.addRow("Display name", self.display_name_input)
        form.addRow("Username", self.username_input)
        form.addRow("Password", self.password_input)
        form.addRow("Confirm password", self.confirm_input)
        layout.addLayout(form)

        self.error_label = QLabel("")
        self.error_label.setStyleSheet("color: #b91c1c;")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)

        buttons = QDialogButtonBox()
        self.create_button = buttons.addButton(
            "Create Owner", QDialogButtonBox.ButtonRole.AcceptRole
        )
        self.create_button.setObjectName("primaryButton")
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._create_owner)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.display_name_input.setFocus()

    def _create_owner(self) -> None:
        display_name = self.display_name_input.text().strip()
        username = self.username_input.text().strip()
        password = self.password_input.text()
        confirmation = self.confirm_input.text()

        if not display_name or not username or not password:
            self.error_label.setText("Complete all fields.")
            return
        if password != confirmation:
            self.error_label.setText("The passwords do not match.")
            return
        if len(password) < 8:
            self.error_label.setText("The password must contain at least 8 characters.")
            return

        self.create_button.setEnabled(False)
        try:
            auth.create_owner(
                self.connection,
                username=username,
                display_name=display_name,
                password=password,
            )
        except (auth.AuthenticationError, ValueError) as error:
            self.error_label.setText(str(error))
            self.create_button.setEnabled(True)
            return
        except sqlite3.Error:
            logging.getLogger("offline_store_manager").exception(
                "Initial Owner account creation failed"
            )
            self.error_label.setText(
                "The Owner account could not be created. Check application.log."
            )
            self.create_button.setEnabled(True)
            return
        finally:
            # Do not retain plaintext credentials in the dialog after the call.
            self.password_input.clear()
            self.confirm_input.clear()

        self.accept()


class LoginDialog(QDialog):
    """Login dialog that emits a safe AuthenticatedSession on success."""

    login_succeeded = Signal(object)

    def __init__(self, connection: sqlite3.Connection, parent: QWidget | None = None):
        super().__init__(parent)
        self.connection = connection
        self.setWindowTitle("Login — Offline Store Manager")
        self.setModal(False)
        self.setMinimumWidth(390)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 28, 28, 24)
        layout.setSpacing(12)

        title = QLabel("Offline Store Manager")
        title.setObjectName("appTitle")
        subtitle = QLabel("Sign in to continue")
        subtitle.setObjectName("muted")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        form = QFormLayout()
        self.username_input = QLineEdit()
        self.username_input.setMaxLength(64)
        self.username_input.setPlaceholderText("Username")
        self.password_input = QLineEdit()
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.setPlaceholderText("Password")
        form.addRow("Username", self.username_input)
        form.addRow("Password", self.password_input)
        layout.addLayout(form)

        self.error_label = QLabel("")
        self.error_label.setObjectName("loginError")
        self.error_label.setStyleSheet(
            "QLabel#loginError {"
            " color: #B42318;"
            " background: transparent;"
            " border: none;"
            " padding: 2px 1px;"
            " font-weight: 700;"
            " }"
        )
        self.error_label.setWordWrap(True)
        self.error_label.setMinimumHeight(20)
        self.error_label.hide()
        layout.addWidget(self.error_label)

        actions = QHBoxLayout()
        self.login_button = QPushButton("Login")
        self.login_button.setObjectName("primaryButton")
        self.exit_button = QPushButton("Exit")
        actions.addStretch(1)
        actions.addWidget(self.exit_button)
        actions.addWidget(self.login_button)
        layout.addLayout(actions)

        self.login_button.clicked.connect(self._login)
        self.password_input.returnPressed.connect(self._login)
        self.exit_button.clicked.connect(self.reject)
        # Clear an old error only when the user edits a field. Programmatic
        # clearing of the password after a failed attempt must not hide it.
        self.username_input.textEdited.connect(self._clear_login_error)
        self.password_input.textEdited.connect(self._clear_login_error)
        self.username_input.setFocus()

    def _show_login_error(self, message: str) -> None:
        """Show a visible inline error between the password and action buttons."""
        self.error_label.setText(message)
        self.error_label.show()

    def _clear_login_error(self, *_args) -> None:
        """Hide the previous error once the user starts correcting credentials."""
        self.error_label.clear()
        self.error_label.hide()

    def _login(self) -> None:
        username = self.username_input.text().strip()
        password = self.password_input.text()
        if not username or not password:
            self._show_login_error("Enter your username and password.")
            (self.username_input if not username else self.password_input).setFocus()
            return

        self.login_button.setEnabled(False)
        try:
            session = auth.login(self.connection, username, password)
        except auth.InvalidCredentialsError:
            self._show_login_error("Wrong username or password. Please try again.")
            self.password_input.setFocus()
            return
        except auth.ActiveSessionExistsError as error:
            self._show_login_error(str(error))
            return
        except (auth.AuthenticationError, ValueError, sqlite3.Error):
            logging.getLogger("offline_store_manager").exception("Login failed")
            self._show_login_error(
                "Login could not be completed. Please try again or contact the Owner."
            )
            self.password_input.setFocus()
            return
        except Exception:
            # Never let an unexpected authentication/database exception escape
            # a Qt signal callback and terminate the desktop application.
            logging.getLogger("offline_store_manager").exception(
                "Unexpected error during login"
            )
            self._show_login_error(
                "Login failed unexpectedly. Please try again or contact the Owner."
            )
            self.password_input.setFocus()
            return
        finally:
            self.password_input.clear()
            self.login_button.setEnabled(True)

        self._clear_login_error()
        self.login_succeeded.emit(session)
        self.accept()


def _format_da(value: Decimal) -> str:
    """Format a DA amount consistently without binary floating-point math."""
    return f"{value:,.2f} DA"


def _format_quantity(value: Decimal, unit: str) -> str:
    if unit == "PIECE":
        return f"{int(value)} pcs"
    return f"{format(value.normalize(), 'f')} KG"


def _display_local_datetime(value: str) -> str:
    """Display a stored UTC timestamp in the store's Africa/Algiers timezone."""
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(ZoneInfo("Africa/Algiers")).strftime("%d/%m/%Y %H:%M")


class CaissePage(QWidget):
    """Cash checkout and refunds for both Owner and Cashier roles."""

    checkout_completed = Signal()

    def __init__(
        self,
        connection: sqlite3.Connection,
        session: auth.AuthenticatedSession,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.connection = connection
        self.session = session
        self.cart: dict[int, tuple[sales.SellableProduct, Decimal]] = {}
        self.current_preview: sales.SalePreview | None = None
        self._bill_rows: dict[int, dict[str, object]] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 22)
        root.setSpacing(14)

        heading = QLabel("Caisse")
        heading.setObjectName("pageTitle")
        description = QLabel(
            "Search or scan products, prepare the bill, collect cash and complete checkout."
        )
        description.setObjectName("muted")
        root.addWidget(heading)
        root.addWidget(description)

        content = QHBoxLayout()
        content.setSpacing(14)
        root.addLayout(content, 1)

        # Left side: search results. This only uses the cashier-safe service DTO.
        left = QFrame()
        left.setStyleSheet("QFrame { background: #FFF2DF; border: 1px solid #D3A376; border-radius: 9px; }")
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(14, 14, 14, 14)
        left_layout.setSpacing(10)
        search_heading = QLabel("Find a product")
        search_heading.setStyleSheet("font-size: 12pt; font-weight: 650; border: none;")
        left_layout.addWidget(search_heading)

        search_row = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Product name or scan barcode…")
        self.search_button = QPushButton("Search")
        self.search_button.setObjectName("primaryButton")
        search_row.addWidget(self.search_input, 1)
        search_row.addWidget(self.search_button)
        left_layout.addLayout(search_row)

        self.search_message = QLabel("Search by product name or scan a barcode.")
        self.search_message.setObjectName("muted")
        self.search_message.setWordWrap(True)
        # Keep the helper line as plain text: no rounded outline or input-like frame.
        self.search_message.setStyleSheet(
            "QLabel { background: transparent; border: none; padding: 0; margin: 0; }"
        )
        left_layout.addWidget(self.search_message)

        self.results_table = QTableWidget(0, 4)
        self.results_table.setHorizontalHeaderLabels(
            ["Product", "Unit", "Selling price", ""]
        )
        self._configure_table(self.results_table)
        self.results_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.results_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.results_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.results_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        left_layout.addWidget(self.results_table, 1)
        content.addWidget(left, 5)

        # Right side: pending bill, payment and refund actions.
        right = QFrame()
        right.setStyleSheet("QFrame { background: #FFF2DF; border: 1px solid #D3A376; border-radius: 9px; }")
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(14, 14, 14, 14)
        right_layout.setSpacing(10)
        bill_heading = QLabel("Current bill")
        bill_heading.setStyleSheet("font-size: 12pt; font-weight: 650; border: none;")
        right_layout.addWidget(bill_heading)

        self.bill_table = QTableWidget(0, 5)
        self.bill_table.setHorizontalHeaderLabels(
            ["Product", "Quantity", "Unit price", "Line total", ""]
        )
        self._configure_table(self.bill_table)
        self.bill_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2, 3, 4):
            self.bill_table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        right_layout.addWidget(self.bill_table, 1)

        payment_frame = QFrame()
        payment_frame.setStyleSheet("QFrame { background: #FFE0B2; border: 1px solid #D3A376; border-radius: 8px; }")
        payment_layout = QVBoxLayout(payment_frame)
        payment_layout.setContentsMargins(12, 10, 12, 10)
        payment_layout.setSpacing(8)

        total_row = QHBoxLayout()
        total_title = QLabel("Total")
        total_title.setStyleSheet("font-weight: 650; border: none;")
        self.total_value = QLabel("0.00 DA")
        self.total_value.setStyleSheet("font-size: 16pt; font-weight: 750; border: none;")
        total_row.addWidget(total_title)
        total_row.addStretch(1)
        total_row.addWidget(self.total_value)
        payment_layout.addLayout(total_row)

        received_row = QHBoxLayout()
        received_label = QLabel("Amount received")
        received_label.setStyleSheet("border: none;")
        self.amount_received = QDoubleSpinBox()
        self.amount_received.setDecimals(2)
        self.amount_received.setRange(0, 9_000_000_000_000)
        self.amount_received.setSingleStep(100)
        self.amount_received.setKeyboardTracking(False)
        self.amount_received.setSuffix(" DA")
        received_row.addWidget(received_label)
        received_row.addStretch(1)
        received_row.addWidget(self.amount_received)
        payment_layout.addLayout(received_row)

        self.change_value = QLabel("Change: 0.00 DA")
        self.change_value.setStyleSheet("font-size: 12pt; font-weight: 650; border: none;")
        self.change_value.setAlignment(Qt.AlignmentFlag.AlignRight)
        payment_layout.addWidget(self.change_value)
        right_layout.addWidget(payment_frame)

        self.bill_message = QLabel("The pending bill does not change stock until checkout.")
        self.bill_message.setObjectName("muted")
        self.bill_message.setWordWrap(True)
        right_layout.addWidget(self.bill_message)

        actions = QHBoxLayout()
        self.refund_button = QPushButton("Refund")
        self.clear_button = QPushButton("Clear bill")
        self.checkout_button = QPushButton("Complete Checkout")
        self.checkout_button.setObjectName("primaryButton")
        actions.addWidget(self.refund_button)
        actions.addWidget(self.clear_button)
        actions.addStretch(1)
        actions.addWidget(self.checkout_button)
        right_layout.addLayout(actions)
        content.addWidget(right, 6)

        # Refresh product matches on every keystroke. Keep barcode auto-add tied
        # to Enter so a partially typed/scanned barcode cannot add prematurely.
        self.search_input.textChanged.connect(self._on_search_text_changed)
        self.search_button.clicked.connect(self._search_products)
        self.search_input.returnPressed.connect(self._search_products)
        self.amount_received.valueChanged.connect(self._update_change)
        self.checkout_button.clicked.connect(self._complete_checkout)
        self.clear_button.clicked.connect(self._clear_bill)
        self.refund_button.clicked.connect(self._start_refund)
        self._update_change()

    @staticmethod
    def _configure_table(table: QTableWidget) -> None:
        table.setAlternatingRowColors(True)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.setWordWrap(False)
        table.setShowGrid(False)

    def _on_search_text_changed(self, _text: str) -> None:
        """Show matching products immediately while the cashier types."""
        self._search_products(allow_barcode_add=False)

    def _search_products(self, allow_barcode_add: bool = True) -> None:
        term = self.search_input.text().strip()
        if not term:
            self.results_table.setRowCount(0)
            self.search_message.setText("Enter a product name or scan a barcode.")
            return
        try:
            found = sales.search_sellable_products(
                self.connection, self.session.session_id, term
            )
        except Exception:
            logging.getLogger("offline_store_manager").exception("Caisse product search failed")
            self.search_message.setText("Product search could not be completed.")
            return

        exact_barcode = [product for product in found if product.barcode == term]
        if allow_barcode_add and len(exact_barcode) == 1:
            self._add_product(exact_barcode[0])
            self.search_input.clear()
            self.search_message.setText(f"Added barcode item: {exact_barcode[0].name}")
            self.results_table.setRowCount(0)
            return

        self.results_table.setRowCount(0)
        for product in found:
            row = self.results_table.rowCount()
            self.results_table.insertRow(row)
            self.results_table.setItem(row, 0, QTableWidgetItem(product.name))
            self.results_table.setItem(row, 1, QTableWidgetItem(product.unit))
            self.results_table.setItem(
                row, 2, QTableWidgetItem(f"{_format_da(product.selling_price_da)}/{product.unit}")
            )
            add_button = QPushButton("Add")
            add_button.clicked.connect(
                lambda checked=False, selected=product: self._add_product(selected)
            )
            self.results_table.setCellWidget(row, 3, add_button)

        if found:
            self.search_message.setText(f"{len(found)} product(s) found. Stock quantities are not shown here.")
        else:
            self.search_message.setText("No matching product found.")

    def _add_product(self, product: sales.SellableProduct) -> None:
        existing = self.cart.get(product.product_id)
        quantity = (existing[1] if existing else Decimal(0)) + Decimal(1)
        self.cart[product.product_id] = (product, quantity)
        self._render_bill()
        self.bill_message.setText(f"Added {product.name} to the pending bill.")
        self.search_input.setFocus()

    def _render_bill(self) -> None:
        self.bill_table.setRowCount(0)
        self._bill_rows.clear()
        for product_id, (product, quantity) in self.cart.items():
            row = self.bill_table.rowCount()
            self.bill_table.insertRow(row)
            self.bill_table.setItem(row, 0, QTableWidgetItem(product.name))

            quantity_input = QDoubleSpinBox()
            quantity_input.setDecimals(0 if product.unit == "PIECE" else 3)
            quantity_input.setRange(1 if product.unit == "PIECE" else 0.001, 9_000_000_000)
            quantity_input.setSingleStep(1 if product.unit == "PIECE" else 0.1)
            quantity_input.setValue(float(quantity))
            quantity_input.setMaximumWidth(105)
            quantity_input.valueChanged.connect(
                lambda value, selected_id=product_id: self._change_quantity(selected_id, value)
            )
            self.bill_table.setCellWidget(row, 1, quantity_input)

            unit_price = QTableWidgetItem(
                f"{_format_da(product.selling_price_da)}/{product.unit}"
            )
            unit_price.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.bill_table.setItem(row, 2, unit_price)

            line_total = QTableWidgetItem("—")
            line_total.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.bill_table.setItem(row, 3, line_total)

            remove_button = QPushButton("Remove")
            remove_button.clicked.connect(
                lambda checked=False, selected_id=product_id: self._remove_product(selected_id)
            )
            self.bill_table.setCellWidget(row, 4, remove_button)
            self._bill_rows[product_id] = {"line_total": line_total, "quantity": quantity_input}

        self._update_preview()

    def _change_quantity(self, product_id: int, value: float) -> None:
        if product_id not in self.cart:
            return
        product, _ = self.cart[product_id]
        self.cart[product_id] = (product, Decimal(str(value)))
        self._update_preview()

    def _remove_product(self, product_id: int) -> None:
        self.cart.pop(product_id, None)
        self._render_bill()

    def _update_preview(self) -> None:
        if not self.cart:
            self.current_preview = None
            self.total_value.setText("0.00 DA")
            self.bill_message.setText("The pending bill does not change stock until checkout.")
            self._update_change()
            return

        requests = [
            sales.SaleItemRequest(product_id, quantity)
            for product_id, (_, quantity) in self.cart.items()
        ]
        try:
            preview = sales.preview_sale(
                self.connection, self.session.session_id, requests
            )
        except sales.InsufficientStockError:
            self.current_preview = None
            self.bill_message.setText(
                "Requested quantity is unavailable. Reduce the quantity or ask the Owner."
            )
            self._set_line_totals_unavailable()
            self._update_change()
            return
        except (sales.SalesError, auth.AuthorizationError, ValueError):
            self.current_preview = None
            self.bill_message.setText("The pending bill could not be validated. Review the quantities.")
            self._set_line_totals_unavailable()
            self._update_change()
            return
        except sqlite3.Error:
            logging.getLogger("offline_store_manager").exception("Caisse bill preview failed")
            self.current_preview = None
            self.bill_message.setText("The bill could not be checked against the database.")
            self._set_line_totals_unavailable()
            self._update_change()
            return

        self.current_preview = preview
        totals = {line.product_id: line.line_total_da for line in preview.items}
        for product_id, widgets in self._bill_rows.items():
            item = widgets["line_total"]
            if isinstance(item, QTableWidgetItem):
                item.setText(_format_da(totals[product_id]))
        self.total_value.setText(_format_da(preview.total_da))
        self.bill_message.setText("Bill is ready. Stock changes only after successful checkout.")
        self._update_change()

    def _set_line_totals_unavailable(self) -> None:
        for widgets in self._bill_rows.values():
            item = widgets["line_total"]
            if isinstance(item, QTableWidgetItem):
                item.setText("—")
        self.total_value.setText("—")
        self.checkout_button.setEnabled(False)

    def _update_change(self) -> None:
        if self.current_preview is None:
            if not self.cart:
                self.change_value.setText("Change: 0.00 DA")
            else:
                self.change_value.setText("Change: —")
            self.checkout_button.setEnabled(False)
            return

        received = Decimal(str(self.amount_received.value()))
        difference = received - self.current_preview.total_da
        if difference < 0:
            self.change_value.setStyleSheet("color: #b91c1c; font-size: 12pt; font-weight: 650; border: none;")
            self.change_value.setText(f"Remaining: {_format_da(abs(difference))}")
            self.checkout_button.setEnabled(False)
        else:
            self.change_value.setStyleSheet("color: #15803d; font-size: 12pt; font-weight: 650; border: none;")
            self.change_value.setText(f"Change: {_format_da(difference)}")
            self.checkout_button.setEnabled(bool(self.cart))

    def _clear_bill(self) -> None:
        if not self.cart:
            return
        answer = QMessageBox.question(
            self,
            "Clear current bill",
            "Remove all products from this uncommitted bill?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.cart.clear()
        self.amount_received.setValue(0)
        self._render_bill()

    def _complete_checkout(self) -> None:
        if self.current_preview is None or not self.cart:
            QMessageBox.warning(self, "Cannot complete checkout", "Review the bill before checkout.")
            return
        amount_received = Decimal(str(self.amount_received.value()))
        if amount_received < self.current_preview.total_da:
            QMessageBox.warning(self, "Insufficient payment", "Amount received is less than the bill total.")
            return

        requests = [
            sales.SaleItemRequest(product_id, quantity)
            for product_id, (_, quantity) in self.cart.items()
        ]
        self.checkout_button.setEnabled(False)
        try:
            receipt = sales.complete_sale(
                self.connection,
                self.session.session_id,
                requests,
                amount_received,
            )
        except sales.InsufficientStockError:
            QMessageBox.warning(
                self,
                "Requested quantity unavailable",
                "The requested quantity is unavailable. No sale was completed. Review the bill.",
            )
            self._update_preview()
            return
        except (sales.SalesError, sales.InvalidPaymentError, auth.AuthorizationError, ValueError) as error:
            QMessageBox.warning(self, "Checkout not completed", str(error))
            self._update_preview()
            return
        except sqlite3.Error:
            logging.getLogger("offline_store_manager").exception("Checkout database error")
            QMessageBox.critical(
                self,
                "Checkout not completed",
                "The sale could not be saved. The pending bill has been kept.",
            )
            self._update_preview()
            return
        except Exception:
            logging.getLogger("offline_store_manager").exception("Unexpected checkout error")
            QMessageBox.critical(
                self,
                "Checkout error",
                "An unexpected error occurred. Check application.log. The pending bill was kept.",
            )
            self._update_preview()
            return

        # The service has committed the sale. Only now clear the pending bill
        # and attempt printing; a printer error must not repeat or reverse it.
        self.cart.clear()
        self.amount_received.setValue(0)
        self._render_bill()
        printed, print_message = self._print_receipt(receipt)
        self.checkout_completed.emit()

        summary = (
            f"Receipt: {receipt.receipt_number}\n"
            f"Total: {_format_da(receipt.total_da)}\n"
            f"Amount received: {_format_da(receipt.amount_received_da)}\n"
            f"Change: {_format_da(receipt.change_da)}"
        )
        if printed:
            QMessageBox.information(
                self,
                "Sale completed",
                summary + f"\n\n{print_message}",
            )
        else:
            QMessageBox.warning(
                self,
                "Sale completed — receipt not printed",
                summary + f"\n\nSale was saved successfully. {print_message}",
            )

    def _print_receipt(self, receipt: sales.SaleReceipt) -> tuple[bool, str]:
        """Print a committed receipt using the Owner-selected or Windows default printer."""
        try:
            from PySide6.QtGui import QTextDocument
            from PySide6.QtPrintSupport import QPrinter, QPrinterInfo

            setting = self.connection.execute(
                "SELECT setting_value FROM app_settings WHERE setting_key = ?",
                ("receipt_printer_name",),
            ).fetchone()
            configured_name = str(setting[0]).strip() if setting and setting[0] else ""

            if configured_name:
                printer_info = next(
                    (
                        info for info in QPrinterInfo.availablePrinters()
                        if info.printerName() == configured_name
                    ),
                    None,
                )
                if printer_info is None:
                    return (
                        False,
                        f"The configured printer '{configured_name}' is unavailable. "
                        "Choose another printer in Settings. The sale remains saved.",
                    )
            else:
                printer_info = QPrinterInfo.defaultPrinter()
                if printer_info.isNull():
                    return False, "No default printer is available. The sale remains saved."

            printer = QPrinter(QPrinter.PrinterMode.HighResolution)
            printer.setPrinterName(printer_info.printerName())
            if not printer.isValid():
                return False, "The selected printer is unavailable. The sale remains saved."

            sold_local = datetime.fromisoformat(receipt.sold_at.replace("Z", "+00:00")).astimezone()
            rows = []
            for line in receipt.items:
                name = html.escape(line.product_name)
                qty = html.escape(_format_quantity(line.quantity, line.unit))
                price = html.escape(_format_da(line.selling_price_da))
                line_total = html.escape(_format_da(line.line_total_da))
                rows.append(
                    f"<tr><td>{name}<br><small>{qty} × {price}/{line.unit}</small></td>"
                    f"<td align='right'>{line_total}</td></tr>"
                )
            document = QTextDocument()
            document.setDefaultFont(QFont("Berthold Block", 9))
            document.setHtml(
                "<html><body style='font-family:&quot;Berthold Block&quot;; font-size:9pt;'>"
                "<h3 align='center'>STORE RECEIPT</h3>"
                f"<p>Receipt: {html.escape(receipt.receipt_number)}<br>"
                f"Date: {sold_local.strftime('%Y-%m-%d %H:%M:%S')}</p>"
                "<hr><table width='100%' cellspacing='3'>"
                + "".join(rows)
                + "</table><hr>"
                f"<p>Total: <b>{html.escape(_format_da(receipt.total_da))}</b><br>"
                f"Received: {html.escape(_format_da(receipt.amount_received_da))}<br>"
                f"Change: <b>{html.escape(_format_da(receipt.change_da))}</b></p>"
                "<p align='center'>Thank you</p></body></html>"
            )
            printer.setDocName(f"Receipt {receipt.receipt_number}")
            document.print_(printer)
            if printer.printerState() == QPrinter.PrinterState.Error:
                return False, "The printer reported an error. The sale remains saved."
            return True, f"Receipt sent to printer: {printer_info.printerName()}"
        except Exception:
            logging.getLogger("offline_store_manager").exception("Receipt printing failed")
            return False, "Printing failed or no compatible printer is available. The sale remains saved."

    def _start_refund(self) -> None:
        receipt_number, accepted = QInputDialog.getText(
            self,
            "Refund",
            "Enter or scan the original receipt number:",
        )
        if not accepted:
            return
        if not receipt_number.strip():
            QMessageBox.warning(self, "Refund", "Enter a receipt number.")
            return
        try:
            refundable = sales.get_sale_for_refund(
                self.connection, self.session.session_id, receipt_number.strip()
            )
        except sales.SaleNotFoundError:
            QMessageBox.warning(self, "Refund", "Receipt not found.")
            return
        except (sales.SalesError, auth.AuthorizationError, ValueError) as error:
            QMessageBox.warning(self, "Refund", str(error))
            return
        except sqlite3.Error:
            logging.getLogger("offline_store_manager").exception("Refund receipt lookup failed")
            QMessageBox.critical(self, "Refund", "Receipt lookup failed. Check application.log.")
            return

        dialog = QDialog(self)
        dialog.setWindowTitle(f"Refund receipt {refundable.receipt_number}")
        dialog.setMinimumWidth(880)
        layout = QVBoxLayout(dialog)
        title = QLabel(f"Receipt {refundable.receipt_number}")
        title.setObjectName("pageTitle")
        layout.addWidget(title)
        info = QLabel(
            "Select the quantities being returned. Original selling prices are used; "
            "already-refunded quantities cannot be returned again."
        )
        info.setWordWrap(True)
        info.setObjectName("muted")
        layout.addWidget(info)

        refund_table = QTableWidget(0, 6)
        refund_table.setHorizontalHeaderLabels(
            ["Product", "Sold", "Already refunded", "Remaining", "Original price", "Return qty"]
        )
        self._configure_table(refund_table)
        refund_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, 6):
            refund_table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        layout.addWidget(refund_table)

        refund_inputs: dict[int, QDoubleSpinBox] = {}
        for line in refundable.items:
            row = refund_table.rowCount()
            refund_table.insertRow(row)
            refund_table.setItem(row, 0, QTableWidgetItem(line.product_name))
            refund_table.setItem(row, 1, QTableWidgetItem(_format_quantity(line.sold_quantity, line.unit)))
            refund_table.setItem(row, 2, QTableWidgetItem(_format_quantity(line.refunded_quantity, line.unit)))
            refund_table.setItem(row, 3, QTableWidgetItem(_format_quantity(line.remaining_quantity, line.unit)))
            refund_table.setItem(
                row, 4,
                QTableWidgetItem(f"{_format_da(line.selling_price_da)}/{line.unit}"),
            )

            quantity_input = QDoubleSpinBox()
            quantity_input.setDecimals(0 if line.unit == "PIECE" else 3)
            quantity_input.setRange(0, float(line.remaining_quantity))
            quantity_input.setSingleStep(1 if line.unit == "PIECE" else 0.1)
            quantity_input.setMaximumWidth(115)
            if line.remaining_quantity <= 0:
                quantity_input.setEnabled(False)
            refund_table.setCellWidget(row, 5, quantity_input)
            refund_inputs[line.sale_item_id] = quantity_input

        total_row = QHBoxLayout()
        total_row.addWidget(QLabel("Refund total"))
        total_row.addStretch(1)
        refund_total_label = QLabel("0.00 DA")
        refund_total_label.setStyleSheet("font-size: 15pt; font-weight: 750;")
        total_row.addWidget(refund_total_label)
        layout.addLayout(total_row)

        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        process_button = button_box.button(QDialogButtonBox.StandardButton.Ok)
        process_button.setText("Process Refund")
        process_button.setEnabled(False)
        button_box.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancel")
        layout.addWidget(button_box)

        def selected_refund_items() -> list[sales.RefundItemRequest]:
            return [
                sales.RefundItemRequest(item_id, Decimal(str(control.value())))
                for item_id, control in refund_inputs.items()
                if control.value() > 0
            ]

        def refresh_refund_preview() -> None:
            selected = selected_refund_items()
            if not selected:
                refund_total_label.setText("0.00 DA")
                process_button.setEnabled(False)
                return
            try:
                total = sales.preview_refund_total(refundable, selected)
            except (sales.SalesError, ValueError):
                refund_total_label.setText("Invalid quantity")
                process_button.setEnabled(False)
                return
            refund_total_label.setText(_format_da(total))
            process_button.setEnabled(total >= 0)

        for control in refund_inputs.values():
            control.valueChanged.connect(refresh_refund_preview)
        button_box.accepted.connect(dialog.accept)
        button_box.rejected.connect(dialog.reject)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        selected = selected_refund_items()
        if not selected:
            return
        try:
            result = sales.process_refund(
                self.connection,
                self.session.session_id,
                refundable.receipt_number,
                selected,
            )
        except (sales.SalesError, auth.AuthorizationError, ValueError) as error:
            QMessageBox.warning(self, "Refund not processed", str(error))
            return
        except sqlite3.Error:
            logging.getLogger("offline_store_manager").exception("Refund processing failed")
            QMessageBox.critical(self, "Refund not processed", "Refund failed. Check application.log.")
            return

        self.checkout_completed.emit()
        QMessageBox.information(
            self,
            "Refund completed",
            f"Receipt: {result.receipt_number}\n"
            f"Refund amount: {_format_da(result.total_refunded_da)}\n"
            f"Returned items: {len(result.items)}",
        )


class SalesHistoryPage(QWidget):
    """Owner-only completed-sales history with receipt details.

    All data is loaded through the reports service. The list intentionally has
    no status column and there is no live-activity view.
    """

    PAGE_SIZE = 100
    LOCAL_TIMEZONE = ZoneInfo("Africa/Algiers")

    def __init__(
        self,
        connection: sqlite3.Connection,
        session: auth.AuthenticatedSession,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.connection = connection
        self.session = session
        self._page_number = 0
        self._total_count = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 22)
        root.setSpacing(13)

        heading = QLabel("Sales History")
        heading.setObjectName("pageTitle")
        description = QLabel(
            "Completed receipts and their details. Refunds are displayed separately "
            "and never change the original receipt."
        )
        description.setObjectName("muted")
        description.setWordWrap(True)
        root.addWidget(heading)
        root.addWidget(description)

        filters = QFrame()
        filters.setStyleSheet(
            "QFrame { background: #FFF2DF; border: 1px solid #D3A376; border-radius: 9px; }"
        )
        filters_layout = QVBoxLayout(filters)
        filters_layout.setContentsMargins(12, 12, 12, 12)
        filters_layout.setSpacing(9)

        first_filter_row = QHBoxLayout()
        self.receipt_search = QLineEdit()
        self.receipt_search.setPlaceholderText("Search receipt number…")
        self.receipt_search.setClearButtonEnabled(True)
        self.receipt_search.setMaxLength(80)
        first_filter_row.addWidget(self.receipt_search, 2)

        self.cashier_filter = QComboBox()
        self.cashier_filter.setMinimumWidth(180)
        self.cashier_filter.addItem("All cashiers", None)
        first_filter_row.addWidget(self.cashier_filter, 1)

        self.period_filter = QComboBox()
        self.period_filter.addItem("All time", "all")
        self.period_filter.addItem("Last 24 hours", "last_24_hours")
        self.period_filter.addItem("Today", "today")
        self.period_filter.addItem("Yesterday", "yesterday")
        self.period_filter.addItem("Last 7 days", "last_7_days")
        self.period_filter.addItem("Last 30 days", "last_30_days")
        self.period_filter.addItem("Custom dates", "custom")
        self.period_filter.setMinimumWidth(155)
        first_filter_row.addWidget(self.period_filter, 1)

        self.apply_button = QPushButton("Apply filters")
        self.apply_button.setObjectName("primaryButton")
        first_filter_row.addWidget(self.apply_button)
        filters_layout.addLayout(first_filter_row)

        custom_dates = QHBoxLayout()
        custom_dates.addWidget(QLabel("From"))
        local_today = datetime.now(ZoneInfo("Africa/Algiers")).date()
        today = QDate(local_today.year, local_today.month, local_today.day)
        self.start_date = QDateEdit(today.addDays(-6))
        self.start_date.setCalendarPopup(True)
        self.start_date.setDisplayFormat("dd/MM/yyyy")
        self.start_date.setMaximumWidth(145)
        custom_dates.addWidget(self.start_date)
        custom_dates.addSpacing(10)
        custom_dates.addWidget(QLabel("To"))
        self.end_date = QDateEdit(today)
        self.end_date.setCalendarPopup(True)
        self.end_date.setDisplayFormat("dd/MM/yyyy")
        self.end_date.setMaximumWidth(145)
        custom_dates.addWidget(self.end_date)
        custom_dates.addStretch(1)
        self.custom_dates_widget = QWidget()
        self.custom_dates_widget.setLayout(custom_dates)
        self.custom_dates_widget.hide()
        filters_layout.addWidget(self.custom_dates_widget)
        root.addWidget(filters)

        self.summary_label = QLabel("Loading sales history…")
        self.summary_label.setObjectName("muted")
        root.addWidget(self.summary_label)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(
            ["Receipt number", "Date/time", "Cashier", "Total"]
        )
        CaissePage._configure_table(self.table)
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch
        )
        self.table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.cellDoubleClicked.connect(self._open_receipt_at_row)
        root.addWidget(self.table, 1)

        self.empty_label = QLabel("No sales match the selected filters.")
        self.empty_label.setObjectName("muted")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setStyleSheet("padding: 20px; font-size: 11pt;")
        self.empty_label.hide()
        root.addWidget(self.empty_label)

        footer = QHBoxLayout()
        self.open_button = QPushButton("View receipt")
        self.previous_button = QPushButton("Previous")
        self.next_button = QPushButton("Next")
        self.page_label = QLabel("Page 1")
        self.page_label.setObjectName("muted")
        footer.addWidget(self.open_button)
        footer.addStretch(1)
        footer.addWidget(self.previous_button)
        footer.addWidget(self.page_label)
        footer.addWidget(self.next_button)
        root.addLayout(footer)

        self.apply_button.clicked.connect(self._apply_filters)
        self.receipt_search.returnPressed.connect(self._apply_filters)
        self.period_filter.currentIndexChanged.connect(self._update_custom_date_visibility)
        self.open_button.clicked.connect(self._open_selected_receipt)
        self.previous_button.clicked.connect(self._previous_page)
        self.next_button.clicked.connect(self._next_page)

        self._populate_cashiers()
        self._update_custom_date_visibility()

    def _populate_cashiers(self) -> None:
        """Include the Owner and active/inactive Cashier accounts in the filter."""
        self.cashier_filter.clear()
        self.cashier_filter.addItem("All cashiers", None)
        self.cashier_filter.addItem(
            f"Owner — {self.session.display_name}", self.session.user_id
        )
        try:
            cashiers = auth.list_cashiers(
                self.connection, self.session.session_id, include_inactive=True
            )
        except (auth.AuthorizationError, auth.AuthenticationError, sqlite3.Error):
            logging.getLogger("offline_store_manager").exception(
                "Could not load cashier filter options"
            )
            return
        for cashier in cashiers:
            label = cashier.display_name
            if not cashier.is_active:
                label += " (inactive)"
            self.cashier_filter.addItem(label, cashier.user_id)

    def _update_custom_date_visibility(self) -> None:
        self.custom_dates_widget.setVisible(
            self.period_filter.currentData() == "custom"
        )

    def _apply_filters(self) -> None:
        self._page_number = 0
        self.refresh()

    def _selected_period(self) -> reports.PeriodBounds | None:
        selected = self.period_filter.currentData()
        if selected in (None, "all"):
            return None
        if selected == "custom":
            start = self.start_date.date()
            end = self.end_date.date()
            if start > end:
                raise ValueError("The start date must be on or before the end date.")
            return reports.get_custom_period_bounds(
                start.toString("yyyy-MM-dd"), end.toString("yyyy-MM-dd")
            )
        return reports.get_period_bounds(str(selected))

    def refresh(self) -> None:
        """Reload the current history page using the reporting service."""
        try:
            period = self._selected_period()
            cashier_id = self.cashier_filter.currentData()
            search = self.receipt_search.text().strip() or None
            result = reports.get_sales_history(
                self.connection,
                self.session.session_id,
                period=period,
                cashier_id=int(cashier_id) if cashier_id is not None else None,
                receipt_search=search,
                limit=self.PAGE_SIZE,
                offset=self._page_number * self.PAGE_SIZE,
            )
        except (reports.ReportsError, auth.AuthorizationError, ValueError) as error:
            self.table.setRowCount(0)
            self.table.hide()
            self.empty_label.setText(str(error))
            self.empty_label.show()
            self.summary_label.setText("Sales history could not be loaded.")
            self.open_button.setEnabled(False)
            self.previous_button.setEnabled(False)
            self.next_button.setEnabled(False)
            self.page_label.setText("—")
            return
        except sqlite3.Error:
            logging.getLogger("offline_store_manager").exception(
                "Sales history query failed"
            )
            self.table.setRowCount(0)
            self.table.hide()
            self.empty_label.setText("Sales history could not be loaded. Check application.log.")
            self.empty_label.show()
            self.summary_label.setText("Database error")
            self.open_button.setEnabled(False)
            self.previous_button.setEnabled(False)
            self.next_button.setEnabled(False)
            self.page_label.setText("—")
            return

        self._total_count = result.total_count
        self.table.setRowCount(0)
        for entry in result.entries:
            row = self.table.rowCount()
            self.table.insertRow(row)
            receipt_item = QTableWidgetItem(entry.receipt_number)
            receipt_item.setData(Qt.ItemDataRole.UserRole, entry.sale_id)
            self.table.setItem(row, 0, receipt_item)
            self.table.setItem(row, 1, QTableWidgetItem(_display_local_datetime(entry.sold_at)))
            self.table.setItem(row, 2, QTableWidgetItem(entry.cashier_name))
            total_item = QTableWidgetItem(_format_da(entry.total_da))
            total_item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            self.table.setItem(row, 3, total_item)

        if result.total_count == 0:
            self.table.hide()
            self.empty_label.setText("No sales match the selected filters.")
            self.empty_label.show()
        else:
            self.table.show()
            self.empty_label.hide()

        first = result.offset + 1 if result.entries else 0
        last = result.offset + len(result.entries)
        self.summary_label.setText(
            f"Showing {first}–{last} of {result.total_count} completed sales"
            if result.total_count
            else "No completed sales found."
        )
        page_count = max(1, (result.total_count + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        self.page_label.setText(f"Page {self._page_number + 1} of {page_count}")
        self.previous_button.setEnabled(self._page_number > 0)
        self.next_button.setEnabled(
            (self._page_number + 1) * self.PAGE_SIZE < result.total_count
        )
        self.open_button.setEnabled(bool(result.entries))

    def _previous_page(self) -> None:
        if self._page_number > 0:
            self._page_number -= 1
            self.refresh()

    def _next_page(self) -> None:
        if (self._page_number + 1) * self.PAGE_SIZE < self._total_count:
            self._page_number += 1
            self.refresh()

    def _open_receipt_at_row(self, row: int, _column: int) -> None:
        self._open_receipt(row)

    def _open_selected_receipt(self) -> None:
        row = self.table.currentRow()
        if row >= 0:
            self._open_receipt(row)

    def _open_receipt(self, row: int) -> None:
        receipt_item = self.table.item(row, 0)
        if receipt_item is None:
            return
        sale_id = receipt_item.data(Qt.ItemDataRole.UserRole)
        if sale_id is None:
            return
        try:
            details = reports.get_sale_details(
                self.connection, self.session.session_id, int(sale_id)
            )
        except (reports.ReportsError, auth.AuthorizationError, ValueError) as error:
            QMessageBox.warning(self, "Receipt details", str(error))
            return
        except sqlite3.Error:
            logging.getLogger("offline_store_manager").exception(
                "Receipt details lookup failed"
            )
            QMessageBox.critical(
                self, "Receipt details", "Receipt details could not be loaded. Check application.log."
            )
            return

        dialog = QDialog(self)
        dialog.setWindowTitle(f"Receipt {details.sale.receipt_number}")
        dialog.setMinimumSize(850, 650)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        title = QLabel(f"Receipt {details.sale.receipt_number}")
        title.setObjectName("pageTitle")
        meta = QLabel(
            f"{_display_local_datetime(details.sale.sold_at)}  •  "
            f"Cashier: {details.sale.cashier_name}"
        )
        meta.setObjectName("muted")
        layout.addWidget(title)
        layout.addWidget(meta)

        item_table = QTableWidget(0, 5)
        item_table.setHorizontalHeaderLabels(
            ["Product", "Unit", "Quantity", "Selling price", "Line total"]
        )
        CaissePage._configure_table(item_table)
        item_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, 5):
            item_table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        for line in details.items:
            row_index = item_table.rowCount()
            item_table.insertRow(row_index)
            values = (
                line.product_name,
                line.unit,
                _format_quantity(line.quantity, line.unit),
                f"{_format_da(line.selling_price_da)}/{line.unit}",
                _format_da(line.line_total_da),
            )
            for column, value in enumerate(values):
                item_table.setItem(row_index, column, QTableWidgetItem(value))
        item_table.setMinimumHeight(150)
        layout.addWidget(item_table, 1)

        payment_frame = QFrame()
        payment_frame.setStyleSheet(
            "QFrame { background: #FFE0B2; border: 1px solid #D3A376; border-radius: 8px; }"
        )
        payment_layout = QFormLayout(payment_frame)
        payment_layout.addRow("Bill total", QLabel(_format_da(details.sale.total_da)))
        payment_layout.addRow("Amount received", QLabel(_format_da(details.amount_received_da)))
        payment_layout.addRow("Change returned", QLabel(_format_da(details.change_da)))
        layout.addWidget(payment_frame)

        refund_heading = QLabel("Related refunds")
        refund_heading.setStyleSheet("font-size: 12pt; font-weight: 650;")
        layout.addWidget(refund_heading)
        if details.refunds:
            refund_table = QTableWidget(0, 6)
            refund_table.setHorizontalHeaderLabels(
                ["Date/time", "Cashier", "Product", "Unit", "Quantity", "Refund amount"]
            )
            CaissePage._configure_table(refund_table)
            refund_table.horizontalHeader().setSectionResizeMode(
                2, QHeaderView.ResizeMode.Stretch
            )
            for column in (0, 1, 3, 4, 5):
                refund_table.horizontalHeader().setSectionResizeMode(
                    column, QHeaderView.ResizeMode.ResizeToContents
                )
            total_refunded = Decimal("0")
            for refund in details.refunds:
                total_refunded += refund.total_refund_da
                for item in refund.items:
                    refund_row = refund_table.rowCount()
                    refund_table.insertRow(refund_row)
                    values = (
                        _display_local_datetime(refund.refunded_at),
                        refund.cashier_name,
                        item.product_name,
                        item.unit,
                        _format_quantity(item.quantity, item.unit),
                        _format_da(item.refund_amount_da),
                    )
                    for column, value in enumerate(values):
                        refund_table.setItem(refund_row, column, QTableWidgetItem(value))
            refund_table.setMaximumHeight(190)
            layout.addWidget(refund_table)
            refund_total_label = QLabel(f"Total refunded separately: {_format_da(total_refunded)}")
            refund_total_label.setObjectName("muted")
            layout.addWidget(refund_total_label)
        else:
            no_refunds = QLabel("No refunds have been recorded for this receipt.")
            no_refunds.setObjectName("muted")
            layout.addWidget(no_refunds)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        buttons.accepted.connect(dialog.accept)
        layout.addWidget(buttons)
        dialog.exec()


class ProfitPage(QWidget):
    """Owner-only gross-profit dashboard backed by the reports service."""

    LOCAL_TIMEZONE = ZoneInfo("Africa/Algiers")

    def __init__(
        self,
        connection: sqlite3.Connection,
        session: auth.AuthenticatedSession,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.connection = connection
        self.session = session

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 22)
        root.setSpacing(13)

        heading = QLabel("Profit")
        heading.setObjectName("pageTitle")
        description = QLabel(
            "Gross profit calculated from completed sales and refunds using "
            "the purchase costs recorded at the time of each sale. "
            "Operating expenses are not included."
        )
        description.setObjectName("muted")
        description.setWordWrap(True)
        root.addWidget(heading)
        root.addWidget(description)

        filters = QFrame()
        filters.setStyleSheet(
            "QFrame { background: #FFF2DF; border: 1px solid #D3A376; border-radius: 9px; }"
        )
        filters_layout = QVBoxLayout(filters)
        filters_layout.setContentsMargins(12, 12, 12, 12)
        filters_layout.setSpacing(9)

        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Period"))
        self.period_filter = QComboBox()
        self.period_filter.addItem("Last 24 hours", "last_24_hours")
        self.period_filter.addItem("Today", "today")
        self.period_filter.addItem("Yesterday", "yesterday")
        self.period_filter.addItem("Last 7 days", "last_7_days")
        self.period_filter.addItem("Last 30 days", "last_30_days")
        self.period_filter.addItem("Custom dates", "custom")
        self.period_filter.setCurrentIndex(1)
        self.period_filter.setMinimumWidth(175)
        filter_row.addWidget(self.period_filter)

        self.calculate_button = QPushButton("Calculate")
        self.calculate_button.setObjectName("primaryButton")
        filter_row.addWidget(self.calculate_button)
        filter_row.addStretch(1)
        filters_layout.addLayout(filter_row)

        local_today = datetime.now(self.LOCAL_TIMEZONE).date()
        today = QDate(local_today.year, local_today.month, local_today.day)
        custom_row = QHBoxLayout()
        custom_row.addWidget(QLabel("Start date"))
        self.start_date = QDateEdit(today.addDays(-6))
        self.start_date.setCalendarPopup(True)
        self.start_date.setDisplayFormat("dd/MM/yyyy")
        self.start_date.setMaximumWidth(145)
        custom_row.addWidget(self.start_date)
        custom_row.addSpacing(12)
        custom_row.addWidget(QLabel("End date"))
        self.end_date = QDateEdit(today)
        self.end_date.setCalendarPopup(True)
        self.end_date.setDisplayFormat("dd/MM/yyyy")
        self.end_date.setMaximumWidth(145)
        custom_row.addWidget(self.end_date)
        custom_row.addStretch(1)
        self.custom_dates_widget = QWidget()
        self.custom_dates_widget.setLayout(custom_row)
        self.custom_dates_widget.hide()
        filters_layout.addWidget(self.custom_dates_widget)
        root.addWidget(filters)

        self.period_bounds_label = QLabel("Select a period and calculate gross profit.")
        self.period_bounds_label.setObjectName("muted")
        self.period_bounds_label.setWordWrap(True)
        root.addWidget(self.period_bounds_label)

        metrics = QGridLayout()
        metrics.setHorizontalSpacing(12)
        metrics.setVerticalSpacing(12)
        self.metric_values: dict[str, QLabel] = {}

        metric_specs = (
            ("sales_revenue", "Sales revenue"),
            ("refunds", "Refunds"),
            ("net_sales_revenue", "Net sales revenue"),
            ("cost_of_goods_sold", "Cost of goods sold"),
            ("cost_reversed", "Cost reversed by refunds"),
            ("net_cost_of_goods_sold", "Net cost of goods sold"),
        )
        for index, (key, title) in enumerate(metric_specs):
            card = self._create_metric_card(title, key)
            metrics.addWidget(card, index // 3, index % 3)

        gross_card = self._create_metric_card("Gross profit", "gross_profit", prominent=True)
        metrics.addWidget(gross_card, 2, 0, 1, 2)

        count_card = QFrame()
        count_card.setObjectName("profitMetricCard")
        count_card.setStyleSheet(
            "QFrame#profitMetricCard { background: #FFF2DF; border: 1px solid #D3A376; border-radius: 9px; }"
        )
        count_layout = QVBoxLayout(count_card)
        count_layout.setContentsMargins(14, 12, 14, 12)
        count_title = QLabel("Transactions")
        count_title.setObjectName("muted")
        count_title.setStyleSheet(
            "color: #76584E; background: transparent; border: none; padding: 0;"
        )
        self.transaction_count_label = QLabel("Sales: 0  ·  Refunds: 0")
        self.transaction_count_label.setWordWrap(True)
        self.transaction_count_label.setStyleSheet(
            "font-size: 12pt; font-weight: 650; color: #3E2522; "
            "background: transparent; border: none; border-radius: 0; padding: 0;"
        )
        count_layout.addWidget(count_title)
        count_layout.addWidget(self.transaction_count_label)
        count_layout.addStretch(1)
        metrics.addWidget(count_card, 2, 2)

        root.addLayout(metrics)

        self.empty_label = QLabel("No sales or refunds were recorded in this period.")
        self.empty_label.setObjectName("muted")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setStyleSheet("padding: 16px; font-size: 11pt;")
        self.empty_label.hide()
        root.addWidget(self.empty_label)
        root.addStretch(1)

        self.period_filter.currentIndexChanged.connect(self._update_custom_date_visibility)
        self.calculate_button.clicked.connect(self.refresh)
        self._update_custom_date_visibility()
        self.refresh()

    def _create_metric_card(
        self,
        title: str,
        key: str,
        *,
        prominent: bool = False,
    ) -> QFrame:
        card = QFrame()
        card.setObjectName("profitMetricCard")
        if prominent:
            card.setStyleSheet(
                "QFrame#profitMetricCard { background: #FFE0B2; border: 1px solid #D3A376; border-radius: 9px; }"
            )
        else:
            card.setStyleSheet(
                "QFrame#profitMetricCard { background: #FFF2DF; border: 1px solid #D3A376; border-radius: 9px; }"
            )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(6)
        title_label = QLabel(title)
        title_label.setObjectName("muted")
        # Explicitly clear inherited QFrame card borders from the metric label.
        title_label.setStyleSheet(
            "color: #76584E; background: transparent; border: none; padding: 0;"
        )
        value_label = QLabel("0.00 DA")
        value_label.setWordWrap(True)
        value_label.setStyleSheet(
            (
                "font-size: 17pt; font-weight: 750; color: #3E2522;"
                if prominent
                else "font-size: 14pt; font-weight: 700; color: #3E2522;"
            )
            + " background: transparent; border: none; border-radius: 0; padding: 0;"
        )
        layout.addWidget(title_label)
        layout.addWidget(value_label)
        layout.addStretch(1)
        self.metric_values[key] = value_label
        return card

    def _update_custom_date_visibility(self) -> None:
        self.custom_dates_widget.setVisible(
            self.period_filter.currentData() == "custom"
        )

    def _selected_period(self) -> reports.PeriodBounds:
        selected = self.period_filter.currentData()
        if selected == "custom":
            start = self.start_date.date()
            end = self.end_date.date()
            if start > end:
                raise ValueError("The start date must be on or before the end date.")
            return reports.get_custom_period_bounds(
                start.toString("yyyy-MM-dd"), end.toString("yyyy-MM-dd")
            )
        if not selected:
            raise ValueError("Select a reporting period.")
        return reports.get_period_bounds(str(selected))

    def refresh(self) -> None:
        """Calculate and display the selected period using reports.py."""
        try:
            period = self._selected_period()
            summary = reports.calculate_profit(
                self.connection,
                self.session.session_id,
                period=period,
            )
        except (reports.ReportsError, auth.AuthorizationError, ValueError) as error:
            self.period_bounds_label.setText(str(error))
            self.empty_label.setText("Profit could not be calculated for this period.")
            self.empty_label.show()
            for value_label in self.metric_values.values():
                value_label.setText("—")
            self.transaction_count_label.setText("Sales: —  ·  Refunds: —")
            return
        except sqlite3.Error:
            logging.getLogger("offline_store_manager").exception(
                "Profit calculation failed"
            )
            self.period_bounds_label.setText("Database error while calculating profit.")
            self.empty_label.setText(
                "Profit could not be loaded. Check application.log for details."
            )
            self.empty_label.show()
            for value_label in self.metric_values.values():
                value_label.setText("—")
            self.transaction_count_label.setText("Sales: —  ·  Refunds: —")
            return

        self.period_bounds_label.setText(
            f"{period.label}: {_display_local_datetime(summary.start_at_utc)} "
            f"to {_display_local_datetime(summary.end_at_utc)} "
            "(end time exclusive, Africa/Algiers)"
        )
        values = {
            "sales_revenue": summary.sales_revenue_da,
            "refunds": summary.refunds_da,
            "net_sales_revenue": summary.net_sales_revenue_da,
            "cost_of_goods_sold": summary.cost_of_goods_sold_da,
            "cost_reversed": summary.cost_reversed_da,
            "net_cost_of_goods_sold": summary.net_cost_of_goods_sold_da,
            "gross_profit": summary.gross_profit_da,
        }
        for key, amount in values.items():
            self.metric_values[key].setText(_format_da(amount))

        self.transaction_count_label.setText(
            f"Completed sales: {summary.sales_count}  ·  "
            f"Refund transactions: {summary.refunds_count}"
        )
        no_transactions = summary.sales_count == 0 and summary.refunds_count == 0
        self.empty_label.setVisible(no_transactions)


class ExportImportPage(QWidget):
    """Inventory report export for both roles and full database tools for Owner."""

    database_imported = Signal()

    def __init__(
        self,
        connection: sqlite3.Connection,
        session: auth.AuthenticatedSession,
        *,
        owner_tools: bool,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.connection = connection
        self.session = session
        self.owner_tools = owner_tools

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.setSpacing(16)

        intro = QLabel(
            "Export the current inventory to a file. The report contains product name, "
            "available quantity and latest purchase price, with the export date/time."
        )
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        layout.addWidget(intro)

        inventory_box = QGroupBox("Inventory report")
        inventory_layout = QVBoxLayout(inventory_box)
        inventory_description = QLabel(
            "Available to Owner and Cashier. Choose CSV (spreadsheet-compatible) or PDF, "
            "then select where to save the file."
        )
        inventory_description.setWordWrap(True)
        inventory_description.setObjectName("muted")
        inventory_layout.addWidget(inventory_description)

        format_row = QHBoxLayout()
        format_row.addWidget(QLabel("File format"))
        self.inventory_format = QComboBox()
        self.inventory_format.addItem("CSV", "csv")
        self.inventory_format.addItem("PDF", "pdf")
        self.inventory_format.setMaximumWidth(180)
        format_row.addWidget(self.inventory_format)
        format_row.addStretch(1)
        inventory_layout.addLayout(format_row)

        self.export_inventory_button = QPushButton("Save inventory report…")
        self.export_inventory_button.setObjectName("primaryButton")
        self.export_inventory_button.clicked.connect(self._export_inventory)
        inventory_layout.addWidget(self.export_inventory_button, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(inventory_box)

        delivery_note = QLabel(
            "Sending the report to the Owner by email, Telegram or WhatsApp is not enabled yet; "
            "the delivery provider will be selected in a later integration."
        )
        delivery_note.setWordWrap(True)
        delivery_note.setObjectName("muted")
        layout.addWidget(delivery_note)

        if self.owner_tools:
            database_box = QGroupBox("Complete database backup")
            database_layout = QVBoxLayout(database_box)
            database_description = QLabel(
                "Owner only. Export saves the complete store database. Import replaces the "
                "current database after validation and creates a safety backup first. "
                "The application will close after a successful import; start it again to use the restored data."
            )
            database_description.setWordWrap(True)
            database_description.setObjectName("muted")
            database_layout.addWidget(database_description)

            buttons = QHBoxLayout()
            self.export_database_button = QPushButton("Export database…")
            self.export_database_button.clicked.connect(self._export_database)
            self.import_database_button = QPushButton("Import database…")
            self.import_database_button.clicked.connect(self._import_database)
            buttons.addWidget(self.export_database_button)
            buttons.addWidget(self.import_database_button)
            buttons.addStretch(1)
            database_layout.addLayout(buttons)
            layout.addWidget(database_box)

        layout.addStretch(1)

    def _has_permission(self, permission: str) -> bool:
        return auth.has_permission(self.connection, self.session.session_id, permission)

    def _active_database_path(self) -> Path:
        row = self.connection.execute("PRAGMA database_list").fetchone()
        if row is None or not row[2]:
            raise db.StoreDatabaseError("The active database file path is unavailable")
        return Path(str(row[2])).expanduser().resolve()

    def _choose_save_destination(
        self,
        title: str,
        suggested_name: str,
        name_filters: list[str],
        *,
        selected_filter: str | None = None,
        default_suffix: str | None = None,
    ) -> tuple[str | None, str]:
        """Open a predictable Qt save dialog and return its selected path/filter.

        The non-native dialog avoids desktop portal/file-dialog integration
        problems seen on some Linux Wayland desktops. It also lets us reliably
        read the selected filename after the user presses Save.
        """
        dialog = QFileDialog(self, title)
        dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setFileMode(QFileDialog.FileMode.AnyFile)
        dialog.setNameFilters(name_filters)
        dialog.setDirectory(str(Path.home()))
        if selected_filter:
            dialog.selectNameFilter(selected_filter)
        if default_suffix:
            dialog.setDefaultSuffix(default_suffix)
        dialog.selectFile(suggested_name)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None, ""

        selected_files = dialog.selectedFiles()
        if not selected_files or not selected_files[0].strip():
            raise OSError("The save dialog closed without returning a file path")
        return selected_files[0], dialog.selectedNameFilter()

    def _export_inventory(self) -> None:
        if not self._has_permission("INVENTORY_EXPORT"):
            QMessageBox.warning(self, "Permission denied", "You cannot export the inventory report.")
            return

        file_format = str(self.inventory_format.currentData())
        extension = ".csv" if file_format == "csv" else ".pdf"
        suggested = f"inventory_{datetime.now().astimezone():%Y%m%d_%H%M%S}{extension}"
        selected_filter = "CSV files (*.csv)" if file_format == "csv" else "PDF files (*.pdf)"
        try:
            destination, selected_filter = self._choose_save_destination(
                "Save inventory report",
                suggested,
                ["CSV files (*.csv)", "PDF files (*.pdf)"],
                selected_filter=selected_filter,
                default_suffix=extension.lstrip("."),
            )
        except Exception as error:
            logging.getLogger("offline_store_manager").exception(
                "Could not open inventory save dialog"
            )
            QMessageBox.critical(self, "Export failed", str(error))
            return
        if not destination:
            return

        if "PDF" in selected_filter:
            file_format = "pdf"
        elif "CSV" in selected_filter:
            file_format = "csv"
        target = Path(destination).expanduser().with_suffix(f".{file_format}")
        overwrite = False
        if target.exists():
            answer = QMessageBox.question(
                self,
                "Replace existing report?",
                f"The file already exists:\n{target}\n\nReplace it?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            overwrite = True

        try:
            saved = reports.export_inventory_report(
                self.connection,
                self.session.session_id,
                target,
                file_format=file_format,
                overwrite=overwrite,
            )
        except Exception as error:
            logging.getLogger("offline_store_manager").exception(
                "Inventory report export failed"
            )
            QMessageBox.critical(self, "Export failed", str(error))
            return

        QMessageBox.information(self, "Inventory exported", f"Inventory report saved to:\n{saved}")

    def _export_database(self) -> None:
        if not self.owner_tools or not self._has_permission("DATABASE_EXPORT"):
            QMessageBox.warning(self, "Permission denied", "Only the Owner can export the database.")
            return

        suggested = f"offline_store_backup_{datetime.now().astimezone():%Y%m%d_%H%M%S}.db"
        try:
            destination, _ = self._choose_save_destination(
                "Export complete database",
                suggested,
                ["SQLite database (*.db)"],
                selected_filter="SQLite database (*.db)",
                default_suffix="db",
            )
        except Exception as error:
            logging.getLogger("offline_store_manager").exception(
                "Could not open database save dialog"
            )
            QMessageBox.critical(self, "Database export failed", str(error))
            return
        if not destination:
            return
        target = Path(destination).expanduser().with_suffix(".db")

        try:
            source = self._active_database_path()
            if target.exists():
                answer = QMessageBox.question(
                    self,
                    "Replace existing backup?",
                    f"The file already exists:\n{target}\n\nReplace it?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
                # Create and validate a new backup beside the destination, then
                # atomically replace the old file only after backup succeeds.
                import os
                import tempfile
                handle, temporary_name = tempfile.mkstemp(
                    prefix=f".{target.stem}_", suffix=".partial.db", dir=target.parent
                )
                os.close(handle)
                temporary = Path(temporary_name)
                temporary.unlink(missing_ok=True)
                try:
                    saved_temp = db.backup_database(source, temporary)
                    saved_temp.replace(target)
                    saved = target
                finally:
                    temporary.unlink(missing_ok=True)
            else:
                saved = db.backup_database(source, target)
        except Exception as error:
            logging.getLogger("offline_store_manager").exception(
                "Full database export failed"
            )
            QMessageBox.critical(self, "Database export failed", str(error))
            return

        QMessageBox.information(self, "Database exported", f"Complete database backup saved to:\n{saved}")

    def _import_database(self) -> None:
        if not self.owner_tools or not self._has_permission("DATABASE_IMPORT"):
            QMessageBox.warning(self, "Permission denied", "Only the Owner can import a database.")
            return

        source_text, _ = QFileDialog.getOpenFileName(
            self,
            "Select database backup to import",
            "",
            "SQLite database (*.db *.sqlite *.sqlite3)",
        )
        if not source_text:
            return

        source = Path(source_text).expanduser().resolve()
        try:
            current_path = self._active_database_path()
            if source == current_path:
                raise db.StoreDatabaseError(
                    "Choose an exported backup, not the currently open database."
                )
            if self.connection.in_transaction:
                raise db.StoreDatabaseError(
                    "A database transaction is active. Finish it before importing."
                )
            imported_version = db.validate_database(source)
            if imported_version != db.SCHEMA_VERSION:
                raise db.StoreDatabaseError(
                    f"This backup uses schema version {imported_version}; "
                    f"this application requires version {db.SCHEMA_VERSION}."
                )
        except Exception as error:
            QMessageBox.critical(self, "Invalid database backup", str(error))
            return

        answer = QMessageBox.warning(
            self,
            "Replace the current database?",
            "Importing replaces all current store data with the selected backup. "
            "A safety backup of the current database will be created first. "
            "After a successful import, the application will close and must be started again.\n\n"
            "Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S_%f")
        backup_directory = current_path.parent / "backups"
        safety_backup = backup_directory / f"before_import_{stamp}.db"

        # Create and validate the safety copy before touching the live database.
        try:
            backup_directory.mkdir(parents=True, exist_ok=True)
            safety_backup = db.backup_database(current_path, safety_backup)
        except Exception as error:
            logging.getLogger("offline_store_manager").exception(
                "Could not create safety backup; database import was cancelled"
            )
            QMessageBox.critical(
                self,
                "Import cancelled",
                "The current database could not be backed up. Nothing was imported.\n\n"
                f"{error}",
            )
            return

        # Restore from a read-only source connection into the current connection.
        # If the restore or its validation fails, restore the safety copy.
        try:
            source_uri = source.as_uri() + "?mode=ro"
            with sqlite3.connect(source_uri, uri=True, isolation_level=None) as source_connection:
                source_connection.backup(self.connection)

            restored_version = db.validate_database(current_path)
            if restored_version != imported_version:
                raise db.StoreDatabaseError(
                    "The restored database version does not match the selected backup."
                )
        except Exception as error:
            logging.getLogger("offline_store_manager").exception(
                "Database import failed; attempting to restore the safety backup"
            )
            try:
                safety_uri = safety_backup.resolve().as_uri() + "?mode=ro"
                with sqlite3.connect(safety_uri, uri=True, isolation_level=None) as safety_connection:
                    safety_connection.backup(self.connection)
                db.validate_database(current_path)
            except Exception as recovery_error:
                logging.getLogger("offline_store_manager").critical(
                    "Database import and safety restoration both failed",
                    exc_info=True,
                )
                QMessageBox.critical(
                    self,
                    "Database recovery requires attention",
                    "The import failed and automatic restoration also failed. "
                    f"Keep the safety backup at:\n{safety_backup}\n\n"
                    f"Import error: {error}\nRecovery error: {recovery_error}",
                )
                return
            QMessageBox.critical(
                self,
                "Database import failed",
                "The import failed. The previous database was restored from:\n"
                f"{safety_backup}\n\n{error}",
            )
            return

        logging.getLogger("offline_store_manager").warning(
            "Owner imported database backup %s; application will exit for a clean restart",
            source,
        )
        QMessageBox.information(
            self,
            "Database restored",
            "The database was imported successfully. The application will now close. "
            "Start Offline Store Manager again to log in using the restored accounts.",
        )
        self.database_imported.emit()


class PlaceholderPage(QWidget):
    """Temporary page container used while individual screens are integrated."""

    def __init__(self, title: str, description: str):
        super().__init__()
        self.setObjectName("placeholderPage")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 28, 32, 28)
        heading = QLabel(title)
        heading.setObjectName("pageTitle")
        message = QLabel(description)
        message.setObjectName("muted")
        message.setWordWrap(True)
        layout.addWidget(heading)
        layout.addSpacing(8)
        layout.addWidget(message)
        layout.addStretch(1)


class WarningsPage(QWidget):
    """Low-stock products visible to both Owner and Cashier roles.

    This page intentionally displays only the limited fields returned by
    inventory.get_low_stock_products: product name, available quantity,
    unit and minimum quantity. It never queries or displays full inventory
    details such as purchase or selling prices.
    """

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 22)
        root.setSpacing(14)

        heading = QLabel("Warnings")
        heading.setObjectName("pageTitle")
        description = QLabel(
            "Products at or below their minimum stock quantity. "
            "Available quantities are shown here for both Owner and Cashier."
        )
        description.setObjectName("muted")
        description.setWordWrap(True)
        root.addWidget(heading)
        root.addWidget(description)

        self.summary_label = QLabel("Checking low-stock products…")
        self.summary_label.setStyleSheet("font-weight: 650; font-size: 11pt;")
        root.addWidget(self.summary_label)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(
            ["Product", "Available quantity", "Minimum quantity"]
        )
        CaissePage._configure_table(self.table)
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.ResizeToContents
        )
        root.addWidget(self.table, 1)

        self.empty_label = QLabel("No low-stock products right now.")
        self.empty_label.setObjectName("muted")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setStyleSheet("padding: 18px; font-size: 11pt;")
        root.addWidget(self.empty_label)
        self.empty_label.hide()

    def set_warnings(self, warnings: list[inventory.LowStockWarning]) -> None:
        """Render only the low-stock fields returned by the inventory service."""
        self.table.setRowCount(len(warnings))
        for row, warning in enumerate(warnings):
            values = (
                warning.name,
                _format_quantity(warning.quantity, warning.unit),
                _format_quantity(warning.minimum_quantity, warning.unit),
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column > 0:
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                self.table.setItem(row, column, item)

        count = len(warnings)
        if count:
            self.summary_label.setText(
                f"{count} product{'s' if count != 1 else ''} need restocking."
            )
            self.summary_label.setStyleSheet(
                "font-weight: 650; font-size: 11pt; color: #991b1b;"
            )
            self.table.show()
            self.empty_label.hide()
        else:
            self.summary_label.setText("No active stock warnings.")
            self.summary_label.setStyleSheet(
                "font-weight: 650; font-size: 11pt; color: #166534;"
            )
            self.table.hide()
            self.empty_label.show()

    def set_error(self) -> None:
        """Show an error distinctly from an empty warning list."""
        self.table.setRowCount(0)
        self.table.hide()
        self.empty_label.hide()
        self.summary_label.setText("Warnings could not be loaded. Check application.log.")
        self.summary_label.setStyleSheet(
            "font-weight: 650; font-size: 11pt; color: #991b1b;"
        )


class ProductCreateDialog(QDialog):
    """Collect the fields required to create an inventory product."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Add product")
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.name_input = QLineEdit()
        self.name_input.setMaxLength(150)
        self.name_input.setPlaceholderText("Product name")
        self.barcode_input = QLineEdit()
        self.barcode_input.setMaxLength(128)
        self.barcode_input.setPlaceholderText("Optional barcode")
        self.unit_input = QComboBox()
        self.unit_input.addItems(["KG", "PIECE"])
        self.quantity_input = self._quantity_spin("KG")
        self.minimum_input = self._quantity_spin("KG")
        self.purchase_input = self._money_spin()
        self.selling_input = self._money_spin()

        self.unit_input.currentTextChanged.connect(self._unit_changed)
        form.addRow("Product name", self.name_input)
        form.addRow("Barcode (optional)", self.barcode_input)
        form.addRow("Unit", self.unit_input)
        form.addRow("Initial quantity", self.quantity_input)
        form.addRow("Minimum quantity", self.minimum_input)
        form.addRow("Purchase price (DA / unit)", self.purchase_input)
        form.addRow("Selling price (DA / unit)", self.selling_input)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Add product")
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @staticmethod
    def _quantity_spin(unit: str) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(0, 9_000_000_000)
        spin.setDecimals(3 if unit == "KG" else 0)
        spin.setSingleStep(0.1 if unit == "KG" else 1)
        spin.setKeyboardTracking(False)
        return spin

    @staticmethod
    def _money_spin(value: float = 0.0) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(0, 99_999_999_999.99)
        spin.setDecimals(2)
        spin.setSingleStep(1)
        spin.setKeyboardTracking(False)
        spin.setValue(value)
        return spin

    def _unit_changed(self, unit: str) -> None:
        decimals = 3 if unit == "KG" else 0
        step = 0.1 if unit == "KG" else 1
        for spin in (self.quantity_input, self.minimum_input):
            old_value = spin.value()
            spin.setDecimals(decimals)
            spin.setSingleStep(step)
            spin.setValue(old_value if decimals else round(old_value))

    def _validate_and_accept(self) -> None:
        if not self.name_input.text().strip():
            QMessageBox.warning(self, "Missing product name", "Enter a product name.")
            self.name_input.setFocus()
            return
        self.accept()

    def values(self) -> dict[str, object]:
        return {
            "name": self.name_input.text().strip(),
            "barcode": self.barcode_input.text().strip() or None,
            "unit": self.unit_input.currentText(),
            "quantity": Decimal(str(self.quantity_input.value())),
            "minimum_quantity": Decimal(str(self.minimum_input.value())),
            "purchase_price_da": Decimal(str(self.purchase_input.value())),
            "selling_price_da": Decimal(str(self.selling_input.value())),
        }


class ProductEditDialog(QDialog):
    """Edit product details or record a separate restock operation."""

    save_requested = Signal()
    restock_requested = Signal()

    def __init__(self, product: inventory.Product, parent: QWidget | None = None):
        super().__init__(parent)
        self.product = product
        self.setWindowTitle(f"Edit product — {product.name}")
        self.setMinimumWidth(500)
        root = QVBoxLayout(self)

        details_group = QGroupBox("Product details")
        details_form = QFormLayout(details_group)
        self.name_input = QLineEdit(product.name)
        self.name_input.setMaxLength(150)
        self.barcode_input = QLineEdit(product.barcode or "")
        self.barcode_input.setMaxLength(128)
        self.unit_label = QLabel(product.unit)
        self.quantity_label = QLabel(_format_quantity(product.quantity, product.unit))
        self.minimum_input = ProductCreateDialog._quantity_spin(product.unit)
        self.minimum_input.setValue(float(product.minimum_quantity))
        self.purchase_input = ProductCreateDialog._money_spin(
            float(product.latest_purchase_price_da)
        )
        self.selling_input = ProductCreateDialog._money_spin(float(product.selling_price_da))
        details_form.addRow("Product name", self.name_input)
        details_form.addRow("Barcode", self.barcode_input)
        details_form.addRow("Unit (cannot be changed)", self.unit_label)
        details_form.addRow("Available quantity", self.quantity_label)
        details_form.addRow("Minimum quantity", self.minimum_input)
        details_form.addRow("Latest purchase price (DA / unit)", self.purchase_input)
        details_form.addRow("Selling price (DA / unit)", self.selling_input)
        root.addWidget(details_group)

        restock_group = QGroupBox("Restock")
        restock_form = QFormLayout(restock_group)
        self.received_input = ProductCreateDialog._quantity_spin(product.unit)
        self.restock_purchase_input = ProductCreateDialog._money_spin(
            float(product.latest_purchase_price_da)
        )
        self.change_selling_checkbox = QCheckBox("Set a new selling price")
        self.restock_selling_input = ProductCreateDialog._money_spin(
            float(product.selling_price_da)
        )
        self.restock_selling_input.setEnabled(False)
        self.change_selling_checkbox.toggled.connect(self.restock_selling_input.setEnabled)
        self.restock_note_input = QLineEdit()
        self.restock_note_input.setMaxLength(500)
        self.restock_note_input.setPlaceholderText("Optional note")
        restock_form.addRow("Quantity received", self.received_input)
        restock_form.addRow("New purchase price (DA / unit)", self.restock_purchase_input)
        restock_form.addRow(self.change_selling_checkbox)
        restock_form.addRow("New selling price", self.restock_selling_input)
        restock_form.addRow("Note", self.restock_note_input)
        root.addWidget(restock_group)

        hint = QLabel(
            "Save changes edits product details and prices. Record restock adds the "
            "received quantity and updates the weighted average purchase cost."
        )
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        root.addWidget(hint)

        buttons = QDialogButtonBox()
        self.save_button = buttons.addButton(
            "Save changes", QDialogButtonBox.ButtonRole.AcceptRole
        )
        self.restock_button = buttons.addButton(
            "Record restock", QDialogButtonBox.ButtonRole.ActionRole
        )
        self.cancel_button = buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        self.save_button.clicked.connect(self.save_requested.emit)
        self.restock_button.clicked.connect(self.restock_requested.emit)
        self.cancel_button.clicked.connect(self.reject)
        root.addWidget(buttons)

    def update_values(self) -> dict[str, object]:
        return {
            "name": self.name_input.text().strip(),
            "barcode": self.barcode_input.text().strip() or None,
            "minimum_quantity": Decimal(str(self.minimum_input.value())),
            "purchase_price_da": Decimal(str(self.purchase_input.value())),
            "selling_price_da": Decimal(str(self.selling_input.value())),
        }

    def restock_values(self) -> dict[str, object]:
        quantity = Decimal(str(self.received_input.value()))
        if quantity <= 0:
            raise ValueError("Enter a quantity greater than zero to restock.")
        return {
            "quantity_received": quantity,
            "purchase_price_da": Decimal(str(self.restock_purchase_input.value())),
            "selling_price_da": (
                Decimal(str(self.restock_selling_input.value()))
                if self.change_selling_checkbox.isChecked() else None
            ),
            "note": self.restock_note_input.text().strip() or None,
        }


class StockAdjustmentDialog(QDialog):
    """Enter the physically counted quantity and mandatory correction reason."""

    def __init__(self, product: inventory.Product, parent: QWidget | None = None):
        super().__init__(parent)
        self.product = product
        self.setWindowTitle(f"Correct stock — {product.name}")
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.current_label = QLabel(_format_quantity(product.quantity, product.unit))
        self.actual_input = ProductCreateDialog._quantity_spin(product.unit)
        self.actual_input.setValue(float(product.quantity))
        self.reason_input = QLineEdit()
        self.reason_input.setMaxLength(500)
        self.reason_input.setPlaceholderText("Required: damaged, missing, count correction…")
        form.addRow("Current recorded quantity", self.current_label)
        form.addRow("Actual counted quantity", self.actual_input)
        form.addRow("Reason", self.reason_input)
        layout.addLayout(form)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Apply correction")
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _validate_and_accept(self) -> None:
        if not self.reason_input.text().strip():
            QMessageBox.warning(self, "Reason required", "Enter a reason for the stock correction.")
            self.reason_input.setFocus()
            return
        self.accept()

    def values(self) -> tuple[Decimal, str]:
        return Decimal(str(self.actual_input.value())), self.reason_input.text().strip()


class StockManagementPage(QWidget):
    """Owner-only product list and stock operations."""

    stock_changed = Signal()

    def __init__(
        self,
        connection: sqlite3.Connection,
        session: auth.AuthenticatedSession,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.connection = connection
        self.session = session
        self._products_by_id: dict[int, inventory.Product] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 22)
        root.setSpacing(12)

        heading = QLabel("Stock Management")
        heading.setObjectName("pageTitle")
        description = QLabel(
            "Manage active products, prices and stock. Restocking and stock corrections "
            "are recorded in the inventory history."
        )
        description.setObjectName("muted")
        description.setWordWrap(True)
        root.addWidget(heading)
        root.addWidget(description)

        toolbar = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search product name or barcode…")
        self.search_input.setClearButtonEnabled(True)
        self.sort_input = QComboBox()
        self.sort_input.addItem("Name (A–Z)", ("name", False))
        self.sort_input.addItem("Quantity (low to high)", ("quantity", False))
        self.sort_input.addItem("Quantity (high to low)", ("quantity", True))
        self.sort_input.addItem("Recently added", ("recently_added", True))
        self.sort_input.addItem("Last restock date", ("restock_date", True))
        self.add_button = QPushButton("Add product")
        self.add_button.setObjectName("primaryButton")
        toolbar.addWidget(self.search_input, 1)
        toolbar.addWidget(QLabel("Sort:"))
        toolbar.addWidget(self.sort_input)
        toolbar.addWidget(self.add_button)
        root.addLayout(toolbar)

        actions = QHBoxLayout()
        self.adjust_button = QPushButton("Correct selected stock")
        self.adjust_button.setEnabled(False)
        self.result_label = QLabel("")
        self.result_label.setObjectName("muted")
        actions.addWidget(self.adjust_button)
        actions.addStretch(1)
        actions.addWidget(self.result_label)
        root.addLayout(actions)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["Product", "Barcode", "Quantity", "Latest purchase", "Selling price", "Last restock", "Actions"]
        )
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2, 3, 4, 5):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        # Keep enough room for two consistently sized action buttons.
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(6, 190)
        root.addWidget(self.table, 1)

        self.search_input.textChanged.connect(self.refresh)
        self.sort_input.currentIndexChanged.connect(self.refresh)
        self.add_button.clicked.connect(self._add_product)
        self.adjust_button.clicked.connect(self._adjust_selected_product)
        self.table.itemSelectionChanged.connect(self._update_selection_actions)
        self.refresh()

    def refresh(self) -> None:
        """Reload products through the Owner-only inventory service."""
        sort_by, descending = self.sort_input.currentData() or ("name", False)
        search = self.search_input.text().strip() or None
        try:
            products = inventory.list_products(
                self.connection,
                self.session.session_id,
                search=search,
                sort_by=sort_by,
                descending=descending,
            )
        except (inventory.InventoryError, auth.AuthorizationError, ValueError, sqlite3.Error):
            logging.getLogger("offline_store_manager").exception(
                "Could not load stock management products"
            )
            self.table.setRowCount(0)
            self._products_by_id.clear()
            self.result_label.setText("Products could not be loaded. Check application.log.")
            self.adjust_button.setEnabled(False)
            return

        self._products_by_id = {product.product_id: product for product in products}
        self.table.setRowCount(len(products))
        for row, product in enumerate(products):
            values = (
                product.name,
                product.barcode or "—",
                _format_quantity(product.quantity, product.unit),
                f"{_format_da(product.latest_purchase_price_da)} /{product.unit.lower()}",
                f"{_format_da(product.selling_price_da)} /{product.unit.lower()}",
                product.last_restock_at.replace("T", " ")[:16] if product.last_restock_at else "—",
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if column in (2, 3, 4):
                    cell.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                if column == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, product.product_id)
                self.table.setItem(row, column, cell)

            actions = QWidget()
            action_layout = QHBoxLayout(actions)
            action_layout.setContentsMargins(6, 4, 6, 4)
            action_layout.setSpacing(8)
            action_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

            edit_button = QPushButton("Edit")
            edit_button.setMinimumSize(74, 34)
            edit_button.setMaximumHeight(36)
            edit_button.setToolTip("Edit product details, prices or record a restock")
            delete_button = QPushButton("Delete")
            delete_button.setMinimumSize(84, 34)
            delete_button.setMaximumHeight(36)
            delete_button.setToolTip("Archive this product while preserving its history")
            edit_button.clicked.connect(
                lambda checked=False, product_id=product.product_id: self._edit_product(product_id)
            )
            delete_button.clicked.connect(
                lambda checked=False, product_id=product.product_id: self._archive_product(product_id)
            )
            action_layout.addWidget(edit_button)
            action_layout.addWidget(delete_button)
            self.table.setCellWidget(row, 6, actions)
            self.table.setRowHeight(row, 46)

        self.result_label.setText(f"{len(products)} active product(s)")
        self._update_selection_actions()

    def _update_selection_actions(self) -> None:
        self.adjust_button.setEnabled(self._selected_product_id() is not None)

    def _selected_product_id(self) -> int | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        if item is None:
            return None
        value = item.data(Qt.ItemDataRole.UserRole)
        return int(value) if value is not None else None

    def _add_product(self) -> None:
        dialog = ProductCreateDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            values = dialog.values()
            inventory.create_product(
                self.connection,
                self.session.session_id,
                values["name"],
                values["unit"],
                values["quantity"],
                values["minimum_quantity"],
                values["purchase_price_da"],
                values["selling_price_da"],
                barcode=values["barcode"],
            )
        except (inventory.InventoryError, auth.AuthorizationError, ValueError, sqlite3.Error) as error:
            QMessageBox.warning(self, "Product not added", str(error))
            return
        self._after_change("Product added successfully.")

    def _edit_product(self, product_id: int) -> None:
        try:
            product = inventory.get_product(
                self.connection, self.session.session_id, product_id
            )
        except (inventory.InventoryError, auth.AuthorizationError, sqlite3.Error) as error:
            QMessageBox.warning(self, "Product unavailable", str(error))
            self.refresh()
            return

        dialog = ProductEditDialog(product, self)
        dialog.save_requested.connect(lambda: self._save_product_edits(dialog))
        dialog.restock_requested.connect(lambda: self._record_restock(dialog))
        dialog.exec()

    def _save_product_edits(self, dialog: ProductEditDialog) -> None:
        try:
            inventory.update_product(
                self.connection,
                self.session.session_id,
                dialog.product.product_id,
                **dialog.update_values(),
            )
        except (inventory.InventoryError, auth.AuthorizationError, ValueError, sqlite3.Error) as error:
            QMessageBox.warning(dialog, "Changes not saved", str(error))
            return
        dialog.accept()
        self._after_change("Product details updated.")

    def _record_restock(self, dialog: ProductEditDialog) -> None:
        try:
            values = dialog.restock_values()
            inventory.restock_product(
                self.connection,
                self.session.session_id,
                dialog.product.product_id,
                values["quantity_received"],
                values["purchase_price_da"],
                selling_price_da=values["selling_price_da"],
                note=values["note"],
            )
        except (inventory.InventoryError, auth.AuthorizationError, ValueError, sqlite3.Error) as error:
            QMessageBox.warning(dialog, "Restock not recorded", str(error))
            return
        dialog.accept()
        self._after_change("Restock recorded successfully.")

    def _archive_product(self, product_id: int) -> None:
        product = self._products_by_id.get(product_id)
        product_name = product.name if product else "this product"
        answer = QMessageBox.question(
            self,
            "Delete product",
            f"Archive '{product_name}'? It will disappear from active stock, but its "
            "sales and stock history will be preserved.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            inventory.archive_product(self.connection, self.session.session_id, product_id)
        except (inventory.InventoryError, auth.AuthorizationError, ValueError, sqlite3.Error) as error:
            QMessageBox.warning(self, "Product not deleted", str(error))
            return
        self._after_change("Product archived.")

    def _adjust_selected_product(self) -> None:
        product_id = self._selected_product_id()
        if product_id is None:
            return
        try:
            product = inventory.get_product(
                self.connection, self.session.session_id, product_id
            )
        except (inventory.InventoryError, auth.AuthorizationError, sqlite3.Error) as error:
            QMessageBox.warning(self, "Product unavailable", str(error))
            self.refresh()
            return
        dialog = StockAdjustmentDialog(product, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        actual_quantity, reason = dialog.values()
        try:
            inventory.adjust_stock(
                self.connection,
                self.session.session_id,
                product_id,
                actual_quantity,
                reason,
            )
        except (inventory.InventoryError, auth.AuthorizationError, ValueError, sqlite3.Error) as error:
            QMessageBox.warning(self, "Stock not corrected", str(error))
            return
        self._after_change("Stock quantity corrected.")

    def _after_change(self, message: str) -> None:
        self.refresh()
        self.stock_changed.emit()
        parent = self.parent()
        if parent is not None and hasattr(parent, "statusBar"):
            parent.statusBar().showMessage(message, 5000)



class CashierFormDialog(QDialog):
    """Create or edit a cashier account without ever displaying stored credentials."""

    def __init__(
        self,
        account: auth.CashierAccount | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.account = account
        self.setWindowTitle("Edit cashier" if account else "Add cashier")
        self.setModal(True)
        self.setMinimumWidth(430)

        layout = QVBoxLayout(self)
        heading = QLabel("Edit cashier account" if account else "Create cashier account")
        heading.setObjectName("pageTitle")
        description = QLabel(
            "Update the cashier's username and display name."
            if account
            else "Create a separate login for this cashier. Passwords must contain at least 8 characters."
        )
        description.setObjectName("muted")
        description.setWordWrap(True)
        layout.addWidget(heading)
        layout.addWidget(description)

        form = QFormLayout()
        self.display_name_input = QLineEdit(account.display_name if account else "")
        self.display_name_input.setMaxLength(100)
        self.display_name_input.setPlaceholderText("Cashier display name")
        self.username_input = QLineEdit(account.username if account else "")
        self.username_input.setMaxLength(64)
        self.username_input.setPlaceholderText("Unique username")
        form.addRow("Display name", self.display_name_input)
        form.addRow("Username", self.username_input)

        self.password_input: QLineEdit | None = None
        self.confirm_input: QLineEdit | None = None
        if account is None:
            self.password_input = QLineEdit()
            self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
            self.password_input.setPlaceholderText("At least 8 characters")
            self.confirm_input = QLineEdit()
            self.confirm_input.setEchoMode(QLineEdit.EchoMode.Password)
            self.confirm_input.setPlaceholderText("Repeat password")
            form.addRow("Password", self.password_input)
            form.addRow("Confirm password", self.confirm_input)
        layout.addLayout(form)

        self.error_label = QLabel("")
        self.error_label.setStyleSheet("color: #b91c1c;")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.display_name_input.setFocus()

    def _validate_and_accept(self) -> None:
        if not self.display_name_input.text().strip():
            self.error_label.setText("Enter a display name.")
            return
        if not self.username_input.text().strip():
            self.error_label.setText("Enter a username.")
            return
        if self.password_input is not None and self.confirm_input is not None:
            password = self.password_input.text()
            confirmation = self.confirm_input.text()
            if len(password) < 8:
                self.error_label.setText("The password must contain at least 8 characters.")
                return
            if password != confirmation:
                self.error_label.setText("The passwords do not match.")
                return
        self.accept()

    def values(self) -> dict[str, str]:
        values = {
            "username": self.username_input.text().strip(),
            "display_name": self.display_name_input.text().strip(),
        }
        if self.password_input is not None:
            values["password"] = self.password_input.text()
        return values

    def clear_passwords(self) -> None:
        if self.password_input is not None:
            self.password_input.clear()
        if self.confirm_input is not None:
            self.confirm_input.clear()


class CashierPasswordDialog(QDialog):
    """Collect a new password twice and discard the plaintext after use."""

    def __init__(self, cashier_name: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Reset cashier password")
        self.setModal(True)
        self.setMinimumWidth(400)
        layout = QVBoxLayout(self)
        message = QLabel(f"Set a new password for {cashier_name}.")
        message.setWordWrap(True)
        layout.addWidget(message)
        form = QFormLayout()
        self.password_input = QLineEdit()
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.setPlaceholderText("At least 8 characters")
        self.confirm_input = QLineEdit()
        self.confirm_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm_input.setPlaceholderText("Repeat new password")
        form.addRow("New password", self.password_input)
        form.addRow("Confirm password", self.confirm_input)
        layout.addLayout(form)
        self.error_label = QLabel("")
        self.error_label.setStyleSheet("color: #b91c1c;")
        layout.addWidget(self.error_label)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.password_input.setFocus()

    def _validate_and_accept(self) -> None:
        password = self.password_input.text()
        if len(password) < 8:
            self.error_label.setText("The password must contain at least 8 characters.")
            return
        if password != self.confirm_input.text():
            self.error_label.setText("The passwords do not match.")
            return
        self.accept()

    def password(self) -> str:
        return self.password_input.text()

    def clear_passwords(self) -> None:
        self.password_input.clear()
        self.confirm_input.clear()


class CashierManagementPage(QWidget):
    """Owner-only cashier account management backed by auth.py services."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        session: auth.AuthenticatedSession,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.connection = connection
        self.session = session
        self._accounts_by_id: dict[int, auth.CashierAccount] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 22)
        root.setSpacing(12)

        heading = QLabel("Cashier Management")
        heading.setObjectName("pageTitle")
        description = QLabel(
            "Create and manage individual cashier accounts. Deactivated accounts cannot log in; "
            "their historical sales and login records are preserved."
        )
        description.setObjectName("muted")
        description.setWordWrap(True)
        root.addWidget(heading)
        root.addWidget(description)

        toolbar = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search by cashier name or username…")
        self.search_input.setClearButtonEnabled(True)
        self.show_inactive_checkbox = QCheckBox("Show deactivated accounts")
        self.add_button = QPushButton("Add cashier")
        self.add_button.setObjectName("primaryButton")
        toolbar.addWidget(self.search_input, 1)
        toolbar.addWidget(self.show_inactive_checkbox)
        toolbar.addWidget(self.add_button)
        root.addLayout(toolbar)

        self.result_label = QLabel("")
        self.result_label.setObjectName("muted")
        root.addWidget(self.result_label)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Display name", "Username", "Created", "Last modified", "Account", "Actions"]
        )
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2, 3, 4):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        # Reserve enough room for all three cashier actions; otherwise Qt can
        # compress the buttons into an unreadable, overlapping cell.
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(5, 355)
        root.addWidget(self.table, 1)

        self.search_input.textChanged.connect(self.refresh)
        self.show_inactive_checkbox.toggled.connect(self.refresh)
        self.add_button.clicked.connect(self._add_cashier)
        self.refresh()

    @staticmethod
    def _format_timestamp(value: str) -> str:
        return value.replace("T", " ")[:16] if value else "—"

    def refresh(self) -> None:
        """Reload cashier accounts through the Owner-protected auth service."""
        try:
            accounts = auth.list_cashiers(
                self.connection,
                self.session.session_id,
                include_inactive=self.show_inactive_checkbox.isChecked(),
            )
        except (auth.AuthenticationError, ValueError, sqlite3.Error):
            logging.getLogger("offline_store_manager").exception(
                "Could not load cashier accounts"
            )
            self.table.setRowCount(0)
            self._accounts_by_id.clear()
            self.result_label.setText("Cashier accounts could not be loaded. Check application.log.")
            return

        query = self.search_input.text().strip().casefold()
        if query:
            accounts = [
                account for account in accounts
                if query in account.display_name.casefold()
                or query in account.username.casefold()
            ]

        self._accounts_by_id = {account.user_id: account for account in accounts}
        self.table.setRowCount(len(accounts))
        for row, account in enumerate(accounts):
            values = (
                account.display_name,
                account.username,
                self._format_timestamp(account.created_at),
                self._format_timestamp(account.updated_at),
                "Active" if account.is_active else "Deactivated",
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if column == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, account.user_id)
                if column == 4:
                    cell.setForeground(QColor("#166534" if account.is_active else "#991b1b"))
                self.table.setItem(row, column, cell)

            actions = QWidget()
            action_layout = QHBoxLayout(actions)
            action_layout.setContentsMargins(6, 4, 6, 4)
            action_layout.setSpacing(7)
            action_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

            edit_button = QPushButton("Edit")
            edit_button.setMinimumSize(76, 34)
            edit_button.setMaximumHeight(36)
            reset_button = QPushButton("Reset password")
            reset_button.setMinimumSize(132, 34)
            reset_button.setMaximumHeight(36)
            state_button = QPushButton("Deactivate" if account.is_active else "Reactivate")
            state_button.setMinimumSize(112, 34)
            state_button.setMaximumHeight(36)

            edit_button.clicked.connect(
                lambda checked=False, cashier_id=account.user_id: self._edit_cashier(cashier_id)
            )
            reset_button.clicked.connect(
                lambda checked=False, cashier_id=account.user_id: self._reset_password(cashier_id)
            )
            state_button.clicked.connect(
                lambda checked=False, cashier_id=account.user_id, active=account.is_active:
                    self._change_active_state(cashier_id, active)
            )
            action_layout.addWidget(edit_button)
            action_layout.addWidget(reset_button)
            action_layout.addWidget(state_button)
            self.table.setCellWidget(row, 5, actions)
            self.table.setRowHeight(row, 46)

        active_count = sum(1 for account in accounts if account.is_active)
        inactive_count = len(accounts) - active_count
        self.result_label.setText(
            f"{len(accounts)} cashier account(s) shown · {active_count} active · {inactive_count} deactivated"
        )

    def _add_cashier(self) -> None:
        dialog = CashierFormDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            dialog.clear_passwords()
            return
        values = dialog.values()
        try:
            auth.create_cashier(
                self.connection,
                self.session.session_id,
                values["username"],
                values["display_name"],
                values["password"],
            )
        except (auth.AuthenticationError, ValueError, sqlite3.Error) as error:
            logging.getLogger("offline_store_manager").exception("Could not create cashier")
            QMessageBox.warning(self, "Cashier not created", str(error))
            dialog.clear_passwords()
            return
        dialog.clear_passwords()
        self.refresh()
        parent = self.parent()
        if parent is not None and hasattr(parent, "statusBar"):
            parent.statusBar().showMessage("Cashier account created.", 5000)

    def _edit_cashier(self, cashier_id: int) -> None:
        account = self._accounts_by_id.get(cashier_id)
        if account is None:
            self.refresh()
            return
        dialog = CashierFormDialog(account, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = dialog.values()
        try:
            auth.update_cashier(
                self.connection,
                self.session.session_id,
                cashier_id,
                username=values["username"],
                display_name=values["display_name"],
            )
        except (auth.AuthenticationError, ValueError, sqlite3.Error) as error:
            logging.getLogger("offline_store_manager").exception("Could not update cashier")
            QMessageBox.warning(self, "Changes not saved", str(error))
            return
        self.refresh()

    def _reset_password(self, cashier_id: int) -> None:
        account = self._accounts_by_id.get(cashier_id)
        if account is None:
            self.refresh()
            return
        dialog = CashierPasswordDialog(account.display_name, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            dialog.clear_passwords()
            return
        new_password = dialog.password()
        try:
            auth.reset_cashier_password(
                self.connection,
                self.session.session_id,
                cashier_id,
                new_password,
            )
        except (auth.AuthenticationError, ValueError, sqlite3.Error) as error:
            logging.getLogger("offline_store_manager").exception(
                "Could not reset cashier password"
            )
            QMessageBox.warning(self, "Password not changed", str(error))
            return
        finally:
            dialog.clear_passwords()
        QMessageBox.information(
            self,
            "Password changed",
            f"The password for {account.display_name} has been reset.",
        )
        self.refresh()

    def _change_active_state(self, cashier_id: int, is_active: bool) -> None:
        account = self._accounts_by_id.get(cashier_id)
        if account is None:
            self.refresh()
            return
        if is_active:
            answer = QMessageBox.question(
                self,
                "Deactivate cashier?",
                f"Deactivate {account.display_name}? They will no longer be able to log in. "
                "Their historical sales and login records will be preserved.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            operation = auth.deactivate_cashier
            success_message = "Cashier account deactivated."
        else:
            answer = QMessageBox.question(
                self,
                "Reactivate cashier?",
                f"Allow {account.display_name} to log in again?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            operation = auth.activate_cashier
            success_message = "Cashier account reactivated."

        try:
            operation(self.connection, self.session.session_id, cashier_id)
        except (auth.AuthenticationError, ValueError, sqlite3.Error) as error:
            logging.getLogger("offline_store_manager").exception(
                "Could not change cashier account state"
            )
            QMessageBox.warning(self, "Account not changed", str(error))
            return
        self.refresh()
        parent = self.parent()
        if parent is not None and hasattr(parent, "statusBar"):
            parent.statusBar().showMessage(success_message, 5000)


class SettingsDialog(QDialog):
    """Owner settings approved for Version 1: receipt printer selection only."""

    PRINTER_SETTING_KEY = "receipt_printer_name"

    def __init__(
        self,
        connection: sqlite3.Connection,
        session: auth.AuthenticatedSession,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.connection = connection
        self.session = session
        self._printer_api_available = False
        self._printer_list_loaded = False

        if session.role != "OWNER" or not auth.has_permission(
            connection, session.session_id, "SETTINGS"
        ):
            raise auth.AuthorizationError("Only the Owner can open Settings")

        self.setWindowTitle("Settings")
        self.setModal(True)
        self.setMinimumWidth(520)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(14)

        heading = QLabel("Settings")
        heading.setObjectName("pageTitle")
        description = QLabel(
            "Configure the receipt printer used after a sale is successfully saved. "
            "If no specific printer is selected, Windows' default printer is used."
        )
        description.setWordWrap(True)
        description.setObjectName("muted")
        root.addWidget(heading)
        root.addWidget(description)

        printer_group = QGroupBox("Receipt printer")
        printer_layout = QVBoxLayout(printer_group)
        printer_help = QLabel(
            "Choose an installed Windows printer. Printer disconnection never cancels "
            "a completed sale; the receipt can be printed again later."
        )
        printer_help.setWordWrap(True)
        printer_help.setObjectName("muted")
        printer_layout.addWidget(printer_help)

        selection_row = QHBoxLayout()
        self.printer_combo = QComboBox()
        self.printer_combo.setMinimumWidth(300)
        self.refresh_button = QPushButton("Refresh printers")
        self.refresh_button.clicked.connect(self._load_printers)
        selection_row.addWidget(self.printer_combo, 1)
        selection_row.addWidget(self.refresh_button)
        printer_layout.addLayout(selection_row)

        self.printer_status = QLabel("")
        self.printer_status.setWordWrap(True)
        self.printer_status.setObjectName("muted")
        printer_layout.addWidget(self.printer_status)
        root.addWidget(printer_group)

        note = QLabel(
            "Paper width and printer-specific options are not configured yet; "
            "they depend on the actual receipt printer model."
        )
        note.setWordWrap(True)
        note.setObjectName("muted")
        root.addWidget(note)

        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #b91c1c;")
        root.addWidget(self.error_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        row = self.connection.execute(
            "SELECT setting_value FROM app_settings WHERE setting_key = ?",
            (self.PRINTER_SETTING_KEY,),
        ).fetchone()
        self._saved_printer_name = str(row[0]) if row and row[0] else ""
        self._load_printers()

    def _load_printers(self) -> None:
        """Refresh installed printers while preserving the current selection."""
        if self._printer_list_loaded:
            preferred_name = str(self.printer_combo.currentData() or "")
        else:
            preferred_name = self._saved_printer_name
        try:
            from PySide6.QtPrintSupport import QPrinterInfo

            printers = sorted(
                QPrinterInfo.availablePrinters(),
                key=lambda info: info.printerName().casefold(),
            )
            default_info = QPrinterInfo.defaultPrinter()
            default_name = default_info.printerName() if not default_info.isNull() else ""
            self._printer_api_available = True
        except Exception as error:
            logging.getLogger("offline_store_manager").exception(
                "Could not enumerate Windows printers"
            )
            self._printer_api_available = False
            self.printer_combo.clear()
            self.printer_combo.addItem("Use Windows default printer", "")
            self.printer_status.setText(f"Printer information is unavailable: {error}")
            return

        self.printer_combo.blockSignals(True)
        self.printer_combo.clear()
        self.printer_combo.addItem("Use Windows default printer", "")
        available_names = {info.printerName() for info in printers}
        for info in printers:
            name = info.printerName()
            self.printer_combo.addItem(name, name)

        if preferred_name and preferred_name not in available_names:
            self.printer_combo.addItem(
                f"{preferred_name} (not currently available)",
                preferred_name,
            )

        selected_index = self.printer_combo.findData(preferred_name)
        self.printer_combo.setCurrentIndex(max(0, selected_index))
        self.printer_combo.blockSignals(False)
        self._printer_list_loaded = True

        if preferred_name:
            if preferred_name in available_names:
                self.printer_status.setText(
                    f"Selected printer: {preferred_name}"
                )
            else:
                self.printer_status.setText(
                    "The selected printer is not currently available. "
                    "Reconnect it or choose another printer."
                )
        elif default_name:
            self.printer_status.setText(f"Windows default printer: {default_name}")
        else:
            self.printer_status.setText(
                "No Windows default printer is currently available. You can still save "
                "a printer selection and complete sales without printing."
            )

    def _save(self) -> None:
        """Persist the selected printer; empty value means Windows default."""
        if not auth.has_permission(
            self.connection, self.session.session_id, "SETTINGS"
        ):
            QMessageBox.warning(self, "Permission denied", "Only the Owner can change Settings.")
            return
        if not self._printer_api_available:
            QMessageBox.warning(
                self,
                "Printer information unavailable",
                "Windows printer information could not be read. Settings were not changed.",
            )
            return

        printer_name = str(self.printer_combo.currentData() or "")
        try:
            with db.transaction(self.connection):
                self.connection.execute(
                    """INSERT INTO app_settings (setting_key, setting_value, updated_at)
                       VALUES (?, ?, ?)
                       ON CONFLICT(setting_key) DO UPDATE SET
                           setting_value = excluded.setting_value,
                           updated_at = excluded.updated_at""",
                    (self.PRINTER_SETTING_KEY, printer_name, db.utc_now()),
                )
        except (sqlite3.Error, db.StoreDatabaseError) as error:
            logging.getLogger("offline_store_manager").exception(
                "Could not save receipt printer setting"
            )
            self.error_label.setText(f"Settings could not be saved: {error}")
            return

        self._saved_printer_name = printer_name
        self.accept()


class MainWindow(QMainWindow):
    """Authenticated application shell with role-specific navigation."""

    logout_requested = Signal()
    exit_requested = Signal()
    database_imported = Signal()

    OWNER_PAGES = (
        ("Caisse", "Caisse"),
        ("Warnings", "Warnings"),
        ("Stock Management", "Stock Management"),
        ("Sales History", "Sales History"),
        ("Profit", "Profit"),
        ("Cashier Management", "Cashier Management"),
        ("Export / Import", "Export / Import"),
    )
    CASHIER_PAGES = (
        ("Caisse", "Caisse"),
        ("Warnings", "Warnings"),
        ("Export Inventory", "Export Inventory"),
    )

    def __init__(
        self,
        connection: sqlite3.Connection,
        session: auth.AuthenticatedSession,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setStyleSheet(APP_STYLESHEET)
        self.connection = connection
        self.session = session
        self._allow_close = False
        self._page_items: dict[str, QListWidgetItem] = {}
        self._page_widgets: dict[str, QWidget] = {}
        self._page_index: dict[str, int] = {}

        self.setWindowTitle("Offline Store Manager")
        self.resize(1200, 760)
        self.setMinimumSize(940, 620)

        central = QWidget()
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        header = QFrame()
        header.setObjectName("header")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(22, 12, 20, 12)
        self.current_title = QLabel("Caisse")
        self.current_title.setObjectName("pageTitle")
        header_layout.addWidget(self.current_title)
        header_layout.addStretch(1)

        self.user_label = QLabel(session.display_name)
        self.role_label = QLabel("Owner" if session.role == "OWNER" else "Cashier")
        self.role_label.setObjectName("roleBadge")
        self.settings_button = QPushButton("Settings")
        self.settings_button.clicked.connect(self._open_settings)
        self.settings_button.setVisible(session.role == "OWNER")
        self.logout_button = QPushButton("Logout")
        self.logout_button.clicked.connect(self.logout_requested.emit)
        header_layout.addWidget(self.user_label)
        header_layout.addWidget(self.role_label)
        if session.role == "OWNER":
            header_layout.addWidget(self.settings_button)
        header_layout.addWidget(self.logout_button)

        body = QWidget()
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(218)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(10, 12, 10, 12)
        sidebar_heading = QLabel("STORE")
        sidebar_heading.setObjectName("muted")
        sidebar_heading.setStyleSheet("font-weight: 700; padding: 6px 10px;")
        self.navigation = QListWidget()
        self.stack = QStackedWidget()
        sidebar_layout.addWidget(sidebar_heading)
        sidebar_layout.addWidget(self.navigation, 1)

        body_layout.addWidget(sidebar)
        body_layout.addWidget(self.stack, 1)
        root_layout.addWidget(header)
        root_layout.addWidget(body, 1)
        self.setCentralWidget(central)

        self._build_pages()
        self.navigation.currentRowChanged.connect(self._select_page)
        self.navigation.setCurrentRow(0)
        self.statusBar().showMessage("Offline mode — local database")
        self._refresh_warning_indicator()

    def _build_pages(self) -> None:
        pages = self.OWNER_PAGES if self.session.role == "OWNER" else self.CASHIER_PAGES
        descriptions = {
            "Caisse": "Checkout, cash received, change and refunds will be connected here.",
            "Warnings": "Only products at or below their minimum stock level will appear here.",
            "Stock Management": "Owner-only product list, search, sorting, editing, restocking and stock correction.",
            "Sales History": "Owner-only completed sales and receipt details. No status column and no live activity view.",
            "Profit": "Owner-only gross profit calculations using historical sales and refund costs.",
            "Cashier Management": "Owner-only cashier account creation, editing, password reset and deactivation.",
            "Export / Import": "Inventory report export is available to both roles. Full database export/import is Owner-only.",
            "Export Inventory": "Generate the complete inventory report and choose a local file destination. Sending to the Owner requires a future provider integration.",
        }

        for page_key, title in pages:
            item = QListWidgetItem(page_key)
            item.setData(Qt.ItemDataRole.UserRole, page_key)
            self.navigation.addItem(item)
            self._page_items[page_key] = item

            if page_key == "Caisse":
                page = CaissePage(self.connection, self.session, self)
                page.checkout_completed.connect(self._on_checkout_completed)
            elif page_key == "Warnings":
                page = WarningsPage(self)
            elif page_key == "Stock Management":
                page = StockManagementPage(self.connection, self.session, self)
                page.stock_changed.connect(self._refresh_warning_indicator)
            elif page_key == "Sales History":
                page = SalesHistoryPage(self.connection, self.session, self)
            elif page_key == "Profit":
                page = ProfitPage(self.connection, self.session, self)
            elif page_key == "Cashier Management":
                page = CashierManagementPage(self.connection, self.session, self)
            elif page_key == "Export / Import":
                page = ExportImportPage(
                    self.connection, self.session, owner_tools=True, parent=self
                )
                page.database_imported.connect(self.database_imported.emit)
            elif page_key == "Export Inventory":
                page = ExportImportPage(
                    self.connection, self.session, owner_tools=False, parent=self
                )
            else:
                page = PlaceholderPage(
                    title,
                    descriptions.get(page_key, "This screen will be connected in a later integration step."),
                )
            index = self.stack.addWidget(page)
            self._page_widgets[page_key] = page
            self._page_index[page_key] = index

    def _select_page(self, row: int) -> None:
        if row < 0 or row >= self.navigation.count():
            return
        item = self.navigation.item(row)
        page_key = item.data(Qt.ItemDataRole.UserRole)
        self.stack.setCurrentIndex(self._page_index[page_key])
        self.current_title.setText(page_key)
        if page_key == "Warnings":
            self._refresh_warning_indicator()
        elif page_key == "Stock Management":
            page = self._page_widgets.get("Stock Management")
            if isinstance(page, StockManagementPage):
                page.refresh()
        elif page_key == "Sales History":
            page = self._page_widgets.get("Sales History")
            if isinstance(page, SalesHistoryPage):
                page.refresh()
        elif page_key == "Profit":
            page = self._page_widgets.get("Profit")
            if isinstance(page, ProfitPage):
                page.refresh()
        elif page_key == "Cashier Management":
            page = self._page_widgets.get("Cashier Management")
            if isinstance(page, CashierManagementPage):
                page.refresh()

    def _on_checkout_completed(self) -> None:
        """Refresh owner stock data and low-stock indicators after a sale/refund."""
        self._refresh_warning_indicator()
        stock_page = self._page_widgets.get("Stock Management")
        if isinstance(stock_page, StockManagementPage):
            stock_page.refresh()

    def _refresh_warning_indicator(self) -> None:
        """Refresh the limited warning list and its navigation colour."""
        try:
            warnings = inventory.get_low_stock_products(
                self.connection, self.session.session_id
            )
        except Exception:
            logging.getLogger("offline_store_manager").exception(
                "Could not refresh low-stock warnings"
            )
            page = self._page_widgets.get("Warnings")
            if isinstance(page, WarningsPage):
                page.set_error()
            self.statusBar().showMessage("Warnings could not be refreshed", 8000)
            return

        page = self._page_widgets.get("Warnings")
        if isinstance(page, WarningsPage):
            page.set_warnings(warnings)

        item = self._page_items.get("Warnings")
        if item is None:
            return
        count = len(warnings)
        if count:
            item.setText(f"Warnings ({count})")
            item.setBackground(QColor("#fee2e2"))
            item.setForeground(QColor("#991b1b"))
        else:
            item.setText("Warnings")
            item.setBackground(QColor("#FFE0B2"))
            item.setForeground(QColor("#3E2522"))

    def set_warning_count(self, count: int) -> None:
        """Allow connected screens to update the warning navigation state."""
        item = self._page_items.get("Warnings")
        if item is None:
            return
        if count > 0:
            item.setText(f"Warnings ({count})")
            item.setBackground(QColor("#fee2e2"))
            item.setForeground(QColor("#991b1b"))
        else:
            item.setText("Warnings")
            item.setBackground(QColor("#FFE0B2"))
            item.setForeground(QColor("#3E2522"))

    def _open_settings(self) -> None:
        """Open the Owner-only Version 1 settings dialog."""
        if self.session.role != "OWNER" or not auth.has_permission(
            self.connection, self.session.session_id, "SETTINGS"
        ):
            QMessageBox.warning(self, "Permission denied", "Only the Owner can open Settings.")
            return
        try:
            dialog = SettingsDialog(self.connection, self.session, self)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.statusBar().showMessage("Settings saved.", 5000)
        except (auth.AuthorizationError, sqlite3.Error) as error:
            logging.getLogger("offline_store_manager").exception(
                "Could not open Settings"
            )
            QMessageBox.critical(self, "Settings unavailable", str(error))

    def allow_close(self) -> None:
        self._allow_close = True

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt event naming
        if self._allow_close:
            event.accept()
            return
        answer = QMessageBox.question(
            self,
            "Exit Offline Store Manager",
            "Close the application and end the current session?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            event.ignore()
            self.exit_requested.emit()
        else:
            event.ignore()


class ApplicationController:
    """Coordinate login, main-window lifetime, logout and database resources."""

    def __init__(self, connection: sqlite3.Connection, logger: logging.Logger):
        self.connection = connection
        self.logger = logger
        self.login_dialog: LoginDialog | None = None
        self.main_window: MainWindow | None = None
        self.session: auth.AuthenticatedSession | None = None
        self._resources_closed = False

    def start(self) -> None:
        self._show_login()

    def _show_login(self) -> None:
        self.login_dialog = LoginDialog(self.connection)
        self.login_dialog.login_succeeded.connect(self._on_login_success)
        self.login_dialog.rejected.connect(self._on_login_cancelled)
        self.login_dialog.show()

    def _on_login_success(self, session: auth.AuthenticatedSession) -> None:
        self.session = session
        if self.login_dialog is not None:
            self.login_dialog.deleteLater()
            self.login_dialog = None

        self.main_window = MainWindow(self.connection, session)
        self.main_window.logout_requested.connect(self._logout)
        self.main_window.exit_requested.connect(self._exit_application)
        self.main_window.database_imported.connect(self._on_database_imported)
        self.main_window.show()
        self.logger.info(
            "Authenticated session started for user id %s with role %s",
            session.user_id,
            session.role,
        )

    def _on_database_imported(self) -> None:
        """Exit without logging out the old session from the newly imported database.

        The next application startup will recover any active session contained
        in the restored backup before showing the login screen.
        """
        self.logger.warning("Database import completed; closing for a clean restart")
        self.session = None
        old_window = self.main_window
        self.main_window = None
        if old_window is not None:
            old_window.allow_close()
            old_window.close()
            old_window.deleteLater()

        from PySide6.QtWidgets import QApplication

        QApplication.instance().quit()

    def _on_login_cancelled(self) -> None:
        if self.session is None and self.main_window is None:
            from PySide6.QtWidgets import QApplication

            QApplication.instance().quit()

    def _logout(self) -> None:
        if self.session is None:
            return
        try:
            auth.logout(self.connection, self.session.session_id, "NORMAL")
        except Exception:
            self.logger.exception("Normal logout failed")
            QMessageBox.critical(
                self.main_window,
                "Logout failed",
                "The session could not be closed safely. The application will remain open.",
            )
            return

        self.logger.info("User session %s logged out", self.session.session_id)
        self.session = None
        old_window = self.main_window
        self.main_window = None
        self._show_login()
        if old_window is not None:
            old_window.allow_close()
            old_window.close()
            old_window.deleteLater()

    def _exit_application(self) -> None:
        if self.session is not None:
            try:
                auth.logout(
                    self.connection,
                    self.session.session_id,
                    "APP_SHUTDOWN",
                )
                self.logger.info("Application session closed on shutdown")
            except Exception:
                # The next startup performs stale-session recovery. Do not leave
                # the application trapped if the database is already unavailable.
                self.logger.exception("Could not close session during application shutdown")
            self.session = None

        old_window = self.main_window
        self.main_window = None
        if old_window is not None:
            old_window.allow_close()
            old_window.close()
            old_window.deleteLater()

        from PySide6.QtWidgets import QApplication

        QApplication.instance().quit()

    def close_resources(self) -> None:
        """Close the database connection once Qt is finishing shutdown."""
        if self._resources_closed:
            return
        if self.session is not None:
            try:
                auth.logout(
                    self.connection,
                    self.session.session_id,
                    "APP_SHUTDOWN",
                )
            except Exception:
                self.logger.exception("Final session close failed; startup recovery will handle it")
            self.session = None
        try:
            self.connection.close()
        except Exception:
            self.logger.exception("Database connection close failed")
        self._resources_closed = True
        self.logger.info("Application resources closed")
