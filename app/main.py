import os

from pathology_inventory.config import APP_NAME, AppPaths
from pathology_inventory.database import Database
from pathology_inventory.service import InventoryService
from pathology_inventory.ui import InventoryApp


def main() -> None:
    paths = AppPaths.create()
    database = Database(paths.database)
    database.initialize()
    database.seed_reference_data()
    app = InventoryApp(APP_NAME, InventoryService(database), paths)
    qa_autoclose = os.environ.get("PATHOLOGY_INVENTORY_AUTOCLOSE_MS")
    if qa_autoclose:
        app.after(int(qa_autoclose), app.destroy)
    app.mainloop()


if __name__ == "__main__":
    main()
