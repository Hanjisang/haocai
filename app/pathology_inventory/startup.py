from __future__ import annotations

import logging
from datetime import datetime

from .config import AppPaths
from .database import Database, SCHEMA_VERSION


def configure_logging(paths: AppPaths) -> None:
    logging.basicConfig(
        filename=paths.logs / "pathology_inventory.log",
        level=logging.INFO,
        encoding="utf-8",
        format="%(asctime)s %(levelname)s %(message)s",
    )


def initialize_database(database: Database, paths: AppPaths) -> dict[str, object]:
    """Back up an existing database before any versioned schema upgrade."""
    needs_upgrade = False
    if paths.database.exists() and paths.database.stat().st_size:
        try:
            with database.connect() as conn:
                row = conn.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()
                needs_upgrade = row is None or int(row[0]) < SCHEMA_VERSION
        except Exception:
            needs_upgrade = True
    if needs_upgrade:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        database.backup_to(paths.backups / "before_upgrade" / f"pathology_inventory_{stamp}.db")
    database.initialize()
    database.seed_reference_data()
    return database.health_check()
