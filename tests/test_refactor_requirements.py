from __future__ import annotations

import shutil
import sys
import unittest
import uuid
import inspect
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from pathology_inventory.database import Database
from pathology_inventory.reports import ReportExporter
from pathology_inventory.ui import InventoryApp
from ui.widgets.document_widgets import filter_combobox_values
from pathology_inventory.service import BusinessError, InventoryService


class RefactorRequirementTests(unittest.TestCase):
    def test_consumable_search_matches_code_name_unit_and_multiple_terms(self):
        values = ["HC-001  苏木素 / 瓶", "HC-002  伊红 / 瓶", "SP-001  载玻片 / 盒"]
        self.assertEqual(filter_combobox_values(values, "hc-002"), [values[1]])
        self.assertEqual(filter_combobox_values(values, "载玻片"), [values[2]])
        self.assertEqual(filter_combobox_values(values, "HC 瓶"), values[:2])
        self.assertEqual(filter_combobox_values(values, ""), values)

    def test_report_page_has_no_one_click_four_report_area(self):
        source = inspect.getsource(InventoryApp._reports_page)
        self.assertNotIn("一键导出月度归档四表", source)
        self.assertNotIn("月度归档四表", source)

    def setUp(self):
        self.root = Path(__file__).resolve().parent / ".tmp" / uuid.uuid4().hex
        self.root.mkdir(parents=True)
        self.db = Database(self.root / "data" / "test.db")
        self.db.initialize()
        self.db.seed_reference_data()
        self.service = InventoryService(self.db)
        self.paths = SimpleNamespace(
            templates=Path(__file__).resolve().parents[1] / "app" / "templates",
            exports=self.root / "missing" / "nested" / "中文导出目录",
        )

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def inbound(self, quantity="10"):
        return self.service.post_inbound(
            item_id=self.service.list_items()[0]["id"],
            location_id=self.service.list_locations()[0]["id"], batch_no="RF-B01",
            expiry_date=(date.today() + timedelta(days=60)).isoformat(), quantity=quantity,
        )

    def test_schema_seven_has_categories_reason_and_required_indexes(self):
        self.assertEqual(self.db.health_check()["schema_version"], "8")
        with self.db.connect() as conn:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            columns = {row[1] for row in conn.execute("PRAGMA table_info(inv_transaction)")}
            indexes = {row[1] for row in conn.execute("PRAGMA index_list(inv_batch)")}
        self.assertIn("md_item_category", tables)
        self.assertIn("reason", columns)
        self.assertIn("idx_batch_item_expiry", indexes)

    def test_category_can_be_maintained_but_used_category_cannot_be_deleted(self):
        category_id = self.service.add_category(code="RF", name="重构测试", sort_no=10)
        self.service.update_category(category_id=category_id, code="RF", name="重构测试2", sort_no=20)
        self.assertIn("重构测试2", {row["name"] for row in self.service.list_categories()})
        item = self.service.list_items()[0]
        self.service.update_item(item_id=item["id"], code=item["code"], name=item["name"],
            specification=item["specification"], manufacturer=item["manufacturer"], category="重构测试2",
            unit=item["unit"], safety_stock="", target_stock="", warning_days=90,
            unit_price="0", active=True)
        with self.assertRaises(BusinessError):
            self.service.delete_many_master_data("category", [category_id])

    def test_stocktake_accepts_zero_and_creates_unique_discrepancy_number(self):
        self.inbound()
        stocktake_id, _ = self.service.create_stocktake(month=date.today().strftime("%Y-%m"))
        with self.db.connect() as conn:
            line_id = conn.execute("SELECT id FROM biz_stocktake_line WHERE stocktake_id=?", (stocktake_id,)).fetchone()[0]
        self.service.update_stocktake_line(line_id=line_id, actual="0", reason="实盘为零")
        self.service.confirm_stocktake(stocktake_id=stocktake_id)
        with self.db.connect() as conn:
            number = conn.execute("SELECT document_no FROM biz_discrepancy").fetchone()[0]
        self.assertTrue(number.startswith("CK-"))

    def test_standalone_reports_create_chinese_nested_output_directory(self):
        self.inbound()
        exporter = ReportExporter(self.service, self.paths)
        outputs = [exporter.export_inventory(), exporter.export_inbound_detail(),
                   exporter.export_issue_detail(), exporter.export_alerts()]
        self.assertTrue(all(path.exists() for path in outputs))
        self.assertTrue(all(path.parent == self.paths.exports for path in outputs))

    def test_inventory_can_show_zero_stock_with_expiry_status(self):
        document = self.inbound()
        self.service.reverse_inbound(document_no=document, reason="测试零库存")
        rows = self.service.inventory(include_zero=True)
        self.assertEqual(rows[0]["stock_status"], "零库存")
        self.assertEqual(rows[0]["expiry_status"], "60天内到期")
