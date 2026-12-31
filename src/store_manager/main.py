"""Application entry point and lifecycle coordinator for Offline Store Manager.

Run from the project root with ``PYTHONPATH=src python -m store_manager.main``.
The GUI and service modules are kept separate: this file owns startup, paths,
logging, database connection lifetime, stale-session recovery and shutdown.
"""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PySide6.QtCore import QLockFile, QStandardPaths
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from . import auth, database as db
from .ui import APP_STYLESHEET, ApplicationController, OwnerSetupDialog


ORGANIZATION_NAME = "OfflineStoreManager"
APPLICATION_NAME = "OfflineStoreManager"


@dataclass(frozen=True)
class ApplicationPaths:
    root: Path
    database: Path
    backups: Path
    logs: Path


def resolve_application_paths() -> ApplicationPaths:
    """Resolve writable per-user paths; never write beside the executable."""
    root_text = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppLocalDataLocation
    )
    if not root_text:
        raise RuntimeError("Windows did not provide an application data directory")

    root = Path(root_text)
    backups = root / "backups"
    logs = root / "logs"
    backups.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    return ApplicationPaths(
        root=root,
        database=root / "store.db",
        backups=backups,
        logs=logs,
    )


def configure_logging(log_directory: Path) -> logging.Logger:
    """Configure a rotating local log without recording credentials."""
    logger = logging.getLogger("offline_store_manager")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    if not logger.handlers:
        handler = RotatingFileHandler(
            log_directory / "application.log",
            maxBytes=2_000_000,
            backupCount=5,
            encoding="utf-8",
        )
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s %(name)s: %(message)s"
            )
        )
        logger.addHandler(handler)

    return logger


def _business_date_text() -> str:
    """Return the machine's configured local business date (Algeria on store PC)."""
    # Windows uses the machine's configured local timezone. The store PC should
    # be configured for Africa/Algiers as documented in technical-design.md.
    return datetime.now().astimezone().date().isoformat()


def create_daily_backup(
    database_path: Path,
    backup_directory: Path,
    logger: logging.Logger,
) -> Path | None:
    """Create one validated backup for the current local business date.

    Existing daily backups are validated and preserved. If an existing file for
    today is invalid, it is not overwritten; a timestamped new backup is used.
    No old backup is automatically deleted.
    """
    date_text = _business_date_text()
    target = backup_directory / f"store_backup_{date_text}.db"

    if target.exists():
        try:
            db.validate_database(target)
            logger.info("Daily backup already exists and is valid: %s", target.name)
            return target
        except db.StoreDatabaseError:
            logger.exception("Existing daily backup is invalid; preserving it")
            target = backup_directory / (
                f"store_backup_{date_text}_{datetime.now().strftime('%H%M%S')}.db"
            )

    created = db.backup_database(database_path, target)
    db.validate_database(created)
    logger.info("Daily database backup created: %s", created.name)
    return created


def run() -> int:
    """Start the Qt application and keep resources alive for its event loop."""
    app = QApplication(sys.argv)
    app.setOrganizationName(ORGANIZATION_NAME)
    app.setApplicationName(APPLICATION_NAME)
    app.setApplicationDisplayName("Offline Store Manager")
    app.setStyle("Fusion")
    # Apply the selected theme and font before any setup/login dialogs are shown.
    app.setStyleSheet(APP_STYLESHEET)
    app.setFont(QFont("Berthold Block", 10, QFont.Weight.DemiBold))

    try:
        paths = resolve_application_paths()
        logger = configure_logging(paths.logs)
    except Exception as error:
        QMessageBox.critical(
            None,
            "Startup error",
            f"The application data directory could not be prepared.\n\n{error}",
        )
        return 1

    logger.info("Application startup")
    instance_lock = QLockFile(str(paths.root / "application.lock"))
    if not instance_lock.tryLock(0):
        QMessageBox.information(
            None,
            "Offline Store Manager is already running",
            "Another Offline Store Manager window is already open on this computer.",
        )
        return 1

    connection = None
    try:
        db.initialize_database(paths.database)
        connection = db.connect(paths.database)
        recovered_session_id = auth.recover_stale_session(connection)
        if recovered_session_id is not None:
            logger.warning(
                "Recovered an unfinished login session (session id %s)",
                recovered_session_id,
            )

        if auth.owner_setup_required(connection):
            setup_dialog = OwnerSetupDialog(connection)
            if setup_dialog.exec() != QDialog.DialogCode.Accepted:
                logger.info("First-run Owner setup was cancelled")
                connection.close()
                return 0

        try:
            create_daily_backup(paths.database, paths.backups, logger)
        except Exception as error:
            # A backup failure must be visible, but it must not replace or
            # damage the live database or make offline checkout unavailable.
            logger.exception("Automatic daily backup failed")
            QMessageBox.warning(
                None,
                "Automatic backup failed",
                "The store database is still available, but today's automatic "
                "backup could not be created. The Owner should check the local "
                "backup folder and available disk space. See application.log "
                "for technical details.",
            )

        controller = ApplicationController(connection, logger)
        app.aboutToQuit.connect(controller.close_resources)
        controller.start()
        return app.exec()

    except Exception:
        logger.exception("Application startup failed")
        QMessageBox.critical(
            None,
            "Startup error",
            "Offline Store Manager could not start. The existing database "
            "has not been intentionally replaced. See application.log for "
            "technical details.",
        )
        if connection is not None:
            try:
                connection.close()
            except Exception:
                logger.exception("Could not close database connection after startup failure")
        return 1
    finally:
        if instance_lock.isLocked():
            instance_lock.unlock()


if __name__ == "__main__":
    raise SystemExit(run())
