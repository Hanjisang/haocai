import os
import logging
import tkinter.messagebox as messagebox

from pathology_inventory.config import APP_NAME, AppPaths
from pathology_inventory.database import Database
from pathology_inventory.service import InventoryService
from ui.main_window import MainWindow
from pathology_inventory.reports import TEMPLATES
from pathology_inventory.startup import configure_logging, initialize_database


def main() -> None:
    paths = AppPaths.create()
    configure_logging(paths)
    missing = paths.missing_templates(tuple(TEMPLATES.values()))
    if missing:
        messagebox.showerror("模板文件缺失", "缺少报表模板：\n" + "\n".join(missing))
        return
    database = Database(paths.database)
    try:
        health = initialize_database(database, paths)
    except Exception as exc:
        logging.exception("数据库启动失败")
        messagebox.showerror("程序启动失败", f"数据库初始化或升级失败：\n{exc}\n\n原数据库未被主动删除，请查看日志和升级前备份。")
        return
    if health["integrity"] != "ok" or health["foreign_keys"]:
        messagebox.showerror("数据库检查失败", "数据库完整性或外键检查未通过，请先备份并联系管理员。")
        return
    try:
        app = MainWindow(APP_NAME, InventoryService(database), paths)
    except Exception as exc:
        logging.exception("界面启动失败")
        messagebox.showerror("程序启动失败", f"界面初始化失败：\n{exc}")
        return
    qa_autoclose = os.environ.get("PATHOLOGY_INVENTORY_AUTOCLOSE_MS")
    if qa_autoclose:
        app.after(int(qa_autoclose), app.destroy)
    app.mainloop()


if __name__ == "__main__":
    main()
