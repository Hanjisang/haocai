from __future__ import annotations

import shutil
import sys
import unittest
import uuid
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from openpyxl import load_workbook

from pathology_inventory.database import Database
from pathology_inventory.master_data import ItemMasterWorkbook
from pathology_inventory.reports import ReportExporter
from pathology_inventory.reports import _number
from pathology_inventory.service import BusinessError, InventoryService


class ReportExporterTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parent
        self.temp = root / ".tmp" / uuid.uuid4().hex
        self.temp.mkdir(parents=True)
        db = Database(self.temp / "test.db")
        db.initialize()
        db.seed_reference_data()
        self.service = InventoryService(db)
        self.item = self.service.list_items()[0]
        self.location = self.service.list_locations()[0]
        self.month = date.today().strftime("%Y-%m")
        self.service.post_inbound(
            item_id=self.item["id"], location_id=self.location["id"], batch_no="REPORT-B01",
            expiry_date=(date.today() + timedelta(days=365)).isoformat(), quantity="8",
            source_no="SPD-R001", operator="王管理员", note="验收合格",
        )
        self.service.post_issue(
            item_id=self.item["id"], quantity="2.5", recipient="张技师", position="病理技师",
            purpose="常规制片", operator="王管理员", signature="张技师", note="常规领用",
        )
        paths = SimpleNamespace(
            templates=Path(__file__).resolve().parents[1] / "app" / "templates",
            exports=self.temp / "exports",
        )
        self.exporter = ReportExporter(self.service, paths)

    def tearDown(self):
        shutil.rmtree(self.temp, ignore_errors=True)

    def test_named_templates_are_present(self):
        expected = {
            "ledger_template.xlsx", "issue_register_template.xlsx",
            "stocktake_template.xlsx", "discrepancy_template.xlsx",
        }
        self.assertTrue(expected.issubset({p.name for p in self.exporter.paths.templates.glob("*_template.xlsx")}))

    def test_all_report_types_use_the_same_visual_theme(self):
        outputs = [
            self.exporter.export_inventory(), self.exporter.export_inbound_detail(),
            self.exporter.export_issue_detail(), self.exporter.export_transactions(),
            self.exporter.export_alerts(), self.exporter.export_ledger(self.month, "王管理员"),
            self.exporter.export_issue(self.month, "王管理员"),
            self.exporter.export_stocktake(self.month, "王管理员"),
            self.exporter.export_discrepancy(self.month, "王管理员"),
        ]
        for output in outputs:
            workbook = load_workbook(output, data_only=False)
            primary = workbook.worksheets[0]
            header_row = 1 if primary.cell(1, 2).value else (4 if primary.title == "耗材二级台账" else 3)
            self.assertEqual(primary.cell(header_row, 1).fill.fgColor.rgb[-6:], "1B597F")
            self.assertEqual(primary.cell(header_row, 1).font.color.rgb[-6:], "FFFFFF")
            self.assertEqual(primary.cell(header_row, 1).font.name, "Microsoft YaHei UI")
            self.assertFalse(primary.sheet_view.showGridLines)
            self.assertEqual(primary.page_setup.orientation, "landscape")

    def test_ledger_export_uses_original_template_and_actual_balance(self):
        output = self.exporter.export_ledger(self.month, "王管理员")
        workbook = load_workbook(output, data_only=False)
        sheet = workbook["耗材二级台账"]
        self.assertEqual(sheet["A1"].value, "病理科耗材二级台账")
        self.assertIn(self.month[:4], sheet["E2"].value)
        self.assertEqual(sheet["C5"].value, "月度汇总")
        self.assertEqual(sheet["G5"].value, "汇总")
        self.assertEqual(sheet["I5"].value, 8)
        self.assertEqual(sheet["J5"].value, 2.5)
        self.assertEqual(sheet["L5"].value, 5.5)

    def test_ledger_export_includes_all_master_items_with_zero_stock(self):
        item_id = self.service.add_item(
            code="ZERO-EXPORT", name="零库存导出耗材", specification="", manufacturer="",
            category="测试", unit="盒", safety_stock="", target_stock="", warning_days=90,
        )
        self.service.set_item_active(item_id, False)

        output = self.exporter.export_ledger(self.month, "王管理员")
        workbook = load_workbook(output, data_only=False)
        exported = [
            row
            for sheet in workbook.worksheets
            for row in sheet.iter_rows(min_row=5, values_only=True)
            if row[3] == "零库存导出耗材"
        ]

        self.assertEqual(len(exported), 1)
        self.assertEqual(exported[0][8], 0)
        self.assertEqual(exported[0][9], 0)
        self.assertEqual(exported[0][11], 0)

    def test_issue_export_maps_allocation_and_signatures(self):
        output = self.exporter.export_issue(self.month, "王管理员")
        workbook = load_workbook(output, data_only=False)
        sheet = workbook["耗材领用登记表"]
        self.assertEqual(sheet["A1"].value, "病理科耗材领用登记表")
        self.assertEqual(sheet["E4"].value, "REPORT-B01")
        self.assertEqual(sheet["G4"].value, 2.5)
        self.assertEqual(sheet["J4"].value, "张技师")
        self.assertEqual(sheet["K4"].value, "王管理员")

    def test_ledger_price_and_issue_monthly_amount_totals(self):
        self.service.update_item(
            item_id=self.item["id"], code=self.item["code"], name=self.item["name"],
            specification=self.item["specification"], manufacturer=self.item["manufacturer"],
            category=self.item["category"], unit=self.item["unit"],
            safety_stock=str(self.item["safety_stock_milli"] / 1000),
            target_stock=str(self.item["target_stock_milli"] / 1000),
            warning_days=self.item["expiry_warning_days"], unit_price="12.5", active=True,
        )
        ledger = load_workbook(
            self.exporter.export_ledger(self.month, "王管理员"), data_only=False
        )["耗材二级台账"]
        self.assertEqual(ledger["K4"].value, "单价（元）")
        self.assertEqual(ledger["K5"].value, 12.5)

        issue = load_workbook(
            self.exporter.export_issue(self.month, "王管理员"), data_only=False
        )["耗材领用登记表"]
        self.assertEqual(issue["A44"].value, "本月入库总金额（元）")
        self.assertEqual(issue["D44"].value, 100)
        self.assertEqual(issue["G44"].value, "本月出库总金额（元）")
        self.assertEqual(issue["J44"].value, 31.25)

    def test_stocktake_export_prefills_book_stock_and_keeps_formulas(self):
        output = self.exporter.export_stocktake(self.month, "盘点人")
        workbook = load_workbook(output, data_only=False)
        sheet = workbook["月度盘点记录表"]
        item_row = next(row for row in range(4, sheet.max_row + 1) if sheet.cell(row, 2).value == self.item["name"])
        self.assertEqual(sheet.cell(item_row, 7).value, 5.5)
        self.assertIsNone(sheet.cell(item_row, 8).value)
        self.assertTrue(str(sheet.cell(item_row, 9).value).startswith("=IF("))

    def test_export_all_creates_four_workbooks(self):
        outputs = self.exporter.export_all(self.month, "王管理员")
        self.assertEqual(len(outputs), 4)
        self.assertTrue(all(path.exists() for path in outputs))
        self.assertEqual(len({path.parent for path in outputs}), 1)

    def test_repeated_report_export_uses_numbered_filename(self):
        first = self.exporter.export_ledger(self.month, "王管理员")
        first_content = first.read_bytes()
        second = self.exporter.export_ledger(self.month, "王管理员")
        third = self.exporter.export_ledger(self.month, "王管理员")

        self.assertEqual(second.stem, f"{first.stem}（2）")
        self.assertEqual(third.stem, f"{first.stem}（3）")
        self.assertEqual(first.read_bytes(), first_content)
        self.assertTrue(second.exists())
        self.assertTrue(third.exists())

    def test_repeated_item_master_export_uses_numbered_filename(self):
        destination = self.temp / "耗材基础资料.xlsx"
        first = ItemMasterWorkbook.export(
            self.service.list_items(active_only=False), destination
        )
        first_content = first.read_bytes()
        second = ItemMasterWorkbook.export(
            self.service.list_items(active_only=False), destination
        )

        self.assertEqual(first, destination)
        self.assertEqual(second.stem, "耗材基础资料（2）")
        self.assertEqual(first.read_bytes(), first_content)
        self.assertTrue(second.exists())
        workbook = load_workbook(first)
        header = workbook["耗材基础资料"]["A1"]
        self.assertEqual(header.fill.fgColor.rgb[-6:], "1B597F")
        self.assertEqual(header.font.name, "Microsoft YaHei UI")

    def test_context_workbench_statistics_match_business_records(self):
        inbound = self.service.inbound_statistics(self.month)
        issue = self.service.issue_statistics(self.month)
        inventory = self.service.inventory_statistics()
        stocktake = self.service.stocktake_statistics(self.month)
        self.assertEqual(inbound["document_count"], 1)
        self.assertEqual(inbound["batch_count"], 1)
        self.assertEqual(issue["document_count"], 1)
        self.assertEqual(issue["allocation_count"], 1)
        self.assertEqual(issue["recipient_count"], 1)
        self.assertEqual(inventory["item_count"], 1)
        self.assertEqual(inventory["batch_count"], 1)
        self.assertEqual(stocktake["inventory_count"], 1)
        self.assertEqual(stocktake["discrepancy_count"], 0)

    def test_export_escapes_excel_formulas_in_user_data(self):
        self.service.post_inbound(
            item_id=self.item["id"], location_id=self.location["id"], batch_no="=1+1",
            expiry_date=(date.today() + timedelta(days=500)).isoformat(), quantity="1",
            note="=HYPERLINK(\"https://example.invalid\",\"click\")",
        )
        self.service.post_issue(
            item_id=self.item["id"], quantity="1", recipient="张技师", position="病理技师",
            purpose="=HYPERLINK(\"https://example.invalid\",\"click\")",
        )
        output = self.exporter.export_ledger(self.month, "王管理员")
        workbook = load_workbook(output, data_only=False)
        sheet = workbook["耗材二级台账"]
        self.assertEqual(sheet["G5"].value, "汇总")
        issue_output = self.exporter.export_issue(self.month, "王管理员")
        issue_sheet = load_workbook(issue_output, data_only=False)["耗材领用登记表"]
        self.assertTrue(any(str(issue_sheet.cell(row, 9).value).startswith("'=HYPERLINK")
                            for row in range(4, 10)))

    def test_historical_stocktake_requires_saved_snapshot(self):
        prior_month = (date.today().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        with self.assertRaises(BusinessError):
            self.exporter.export_stocktake(prior_month, "盘点人")

    def test_expiry_warning_uses_item_specific_setting(self):
        item_id = self.service.add_item(
            code="EXP-TEST", name="效期测试", specification="", manufacturer="", category="测试",
            unit="盒", safety_stock="", target_stock="", warning_days=3,
        )
        self.service.post_inbound(
            item_id=item_id, location_id=self.location["id"], batch_no="EXP-TEST-01",
            expiry_date=(date.today() + timedelta(days=2)).isoformat(), quantity="1",
        )
        self.assertGreaterEqual(self.service.inventory_statistics()["expiring_count"], 1)

    def test_export_numbers_preserve_integer_and_decimal_types(self):
        self.assertEqual(_number(5000), 5)
        self.assertIsInstance(_number(5000), int)
        self.assertEqual(_number(2500), 2.5)
        self.assertIsInstance(_number(2500), float)


if __name__ == "__main__":
    unittest.main()
