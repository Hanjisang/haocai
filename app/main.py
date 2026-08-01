import os
import tkinter.messagebox as messagebox

from pathology_inventory.config import APP_NAME, AppPaths
from pathology_inventory.database import Database
from pathology_inventory.service import InventoryService
from pathology_inventory.ui import InventoryApp
from pathology_inventory.reports import TEMPLATES


def main() -> None:
    paths = AppPaths.create()
    missing = paths.missing_templates(tuple(TEMPLATES.values()))
    if missing:
        messagebox.showerror("模板文件缺失", "缺少报表模板：\n" + "\n".join(missing))
        return
    database = Database(paths.database)
    database.initialize()
    database.seed_reference_data()
    health = database.health_check()
    if health["integrity"] != "ok" or health["foreign_keys"]:
        messagebox.showerror("数据库检查失败", "数据库完整性或外键检查未通过，请先备份并联系管理员。")
        return
    app = InventoryApp(APP_NAME, InventoryService(database), paths)
    qa_autoclose = os.environ.get("PATHOLOGY_INVENTORY_AUTOCLOSE_MS")
    if qa_autoclose:
        app.after(int(qa_autoclose), app.destroy)
    app.mainloop()


if __name__ == "__main__":
    main()
