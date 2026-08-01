from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path


APP_NAME = "病理科试剂耗材二级库管理系统"


def application_home() -> Path:
    """Return the writable application directory beside the executable."""
    override = os.environ.get("PATHOLOGY_INVENTORY_HOME")
    if override:
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def resource_root() -> Path:
    """Return bundled read-only resources in development and packaged builds."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class AppPaths:
    home: Path
    data: Path
    backups: Path
    exports: Path
    logs: Path
    database: Path
    templates: Path

    @classmethod
    def create(cls) -> "AppPaths":
        home = application_home()
        paths = cls(
            home=home,
            data=home / "data",
            backups=home / "backups",
            exports=home / "exports",
            logs=home / "logs",
            database=home / "data" / "pathology_inventory.db",
            templates=resource_root() / "templates",
        )
        for folder in (paths.data, paths.backups, paths.exports, paths.logs):
            folder.mkdir(parents=True, exist_ok=True)
        return paths

    def missing_templates(self, names: tuple[str, ...]) -> list[str]:
        """Return missing bundled templates without touching the business database."""
        return [name for name in names if not (self.templates / name).is_file()]
