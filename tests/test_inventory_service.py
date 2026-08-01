from __future__ import annotations

import shutil
import sqlite3
import unittest
import uuid
from datetime import date, timedelta
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from pathology_inventory.database import Database, format_milli
from pathology_inventory.master_data import ItemMasterWorkbook
from pathology_inventory.service import BusinessError, InventoryService


class InventoryServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(__file__).resolve().parent / ".tmp" / uuid.uuid4().hex
        self.temp.mkdir(parents=True)
        self.db = Database(self.temp / "test.db")
        self.db.initialize()
        self.db.seed_reference_data()
        self.service = InventoryService(self.db)
        self.item = self.service.list_items()[0]
        self.location = self.service.list_locations()[0]

    def tearDown(self):
        shutil.rmtree(self.temp, ignore_errors=True)

    def test_database_health_check_passes_after_initialization(self):
        health = self.db.health_check()
        self.assertEqual(health["integrity"], "ok")
        self.assertEqual(health["foreign_keys"], [])
        self.assertEqual(health["schema_version"], "8")

    def test_stocktake_does_not_change_inventory_until_confirmation(self):
        self.inbound("ST-B01", 365, "10")
        stocktake_id, _ = self.service.create_stocktake(month=date.today().strftime("%Y-%m"))
        line = self.db.connect().execute("SELECT id FROM biz_stocktake_line WHERE stocktake_id=?", (stocktake_id,)).fetchone()
        before = self.service.inventory()[0]["quantity_milli"]
        self.service.update_stocktake_line(line_id=line["id"], actual="12", reason="盘点发现")
        self.assertEqual(self.service.inventory()[0]["quantity_milli"], before)
        self.service.confirm_stocktake(stocktake_id=stocktake_id)
        self.assertEqual(self.service.inventory()[0]["quantity_milli"], 12000)

    def test_stocktake_requires_reason_and_all_lines_before_confirmation(self):
        self.inbound("ST-B02", 365, "10")
        stocktake_id, _ = self.service.create_stocktake(month=date.today().strftime("%Y-%m"))
        line = self.db.connect().execute("SELECT id FROM biz_stocktake_line WHERE stocktake_id=?", (stocktake_id,)).fetchone()
        with self.assertRaises(BusinessError):
            self.service.update_stocktake_line(line_id=line["id"], actual="9")
        with self.assertRaises(BusinessError):
            self.service.confirm_stocktake(stocktake_id=stocktake_id)

    def test_stocktake_list_loads_draft_and_can_resume_operation(self):
        self.inbound("ST-LIST", 365, "10")
        stocktake_id, document_no = self.service.create_stocktake(month=date.today().strftime("%Y-%m"))
        listed = self.service.list_stocktakes(date.today().strftime("%Y-%m"))
        self.assertEqual(listed[0]["id"], stocktake_id)
        self.assertEqual(listed[0]["document_no"], document_no)
        self.assertEqual(listed[0]["status"], "草稿")
        self.assertEqual(listed[0]["line_count"], len(self.service.list_items(active_only=False)))
        line = self.service.stocktake_lines(stocktake_id)[0]
        self.service.update_stocktake_line(line_id=line["id"], actual="10")
        resumed = self.service.list_stocktakes(date.today().strftime("%Y-%m"))[0]
        self.assertEqual(resumed["counted_count"], 1)
        self.service.confirm_stocktake(stocktake_id=stocktake_id)
        self.assertEqual(self.service.list_stocktakes(date.today().strftime("%Y-%m"))[0]["status"], "已完成")

    def test_stocktake_scope_can_filter_by_location_and_category(self):
        self.inbound("ST-SCOPE", 365, "3")
        stocktake_id, _ = self.service.create_stocktake(
            month=date.today().strftime("%Y-%m"), location_id=self.location["id"],
            category=self.item["category"],
        )
        self.assertEqual(len(self.service.stocktake_lines(stocktake_id)), 1)

    def test_stocktake_loads_all_lines_beyond_one_hundred(self):
        future = (date.today() + timedelta(days=365)).isoformat()
        now = date.today().isoformat()
        with self.db.transaction() as conn:
            for index in range(125):
                batch_id = conn.execute(
                    "INSERT INTO inv_batch(item_id,batch_no,expiry_date,first_inbound_at) VALUES(?,?,?,?)",
                    (self.item["id"], f"ST-MANY-{index:03d}", future, now),
                ).lastrowid
                conn.execute(
                    "INSERT INTO inv_balance(batch_id,location_id,quantity_milli) VALUES(?,?,?)",
                    (batch_id, self.location["id"], 1000),
                )
        stocktake_id, _ = self.service.create_stocktake(month=date.today().strftime("%Y-%m"))
        expected = 125 + len(self.service.list_items(active_only=False)) - 1
        self.assertEqual(len(self.service.stocktake_lines(stocktake_id)), expected)
        self.assertEqual(self.service.list_stocktakes(date.today().strftime("%Y-%m"))[0]["line_count"], expected)

    def test_stocktake_includes_disabled_item_with_existing_balance(self):
        self.inbound("ST-DISABLED", 365, "1")
        self.service.post_issue(
            item_id=self.item["id"], quantity="1", recipient="盘点测试",
            position="测试", purpose="清零", operator="管理员",
        )
        with self.db.transaction() as conn:
            conn.execute("UPDATE md_item SET active=0 WHERE id=?", (self.item["id"],))
        stocktake_id, _ = self.service.create_stocktake(month=date.today().strftime("%Y-%m"))
        lines = self.service.stocktake_lines(stocktake_id)
        disabled = next(row for row in lines if row["item_code"] == self.item["code"])
        self.assertEqual(disabled["book_milli"], 0)

    def test_stocktake_includes_every_master_item_without_inventory(self):
        self.service.add_item(
            code="NO-STOCK", name="无库存耗材", specification="测试规格",
            manufacturer="测试厂家", category="常规耗材", unit="盒",
            safety_stock="", target_stock="", warning_days=90,
        )
        stocktake_id, _ = self.service.create_stocktake(month=date.today().strftime("%Y-%m"))
        lines = self.service.stocktake_lines(stocktake_id)
        self.assertEqual(
            {row["item_code"] for row in lines},
            {row["code"] for row in self.service.list_items(active_only=False)},
        )
        no_stock = next(row for row in lines if row["item_code"] == "NO-STOCK")
        self.assertLess(no_stock["id"], 0)
        self.assertEqual(no_stock["book_milli"], 0)
        self.service.update_stocktake_line(line_id=no_stock["id"], actual="0")

    def test_inbound_reversal_creates_reverse_flow_and_preserves_original(self):
        document = self.inbound("REV-B01", 365, "10")
        reversal = self.service.reverse_inbound(document_no=document, reason="录入批号错误")
        self.assertTrue(reversal.startswith("RKCX-"))
        self.assertEqual(self.service.inventory(), [])
        transactions = self.service.transactions()
        self.assertEqual(transactions[0]["transaction_type"], "入库冲销")
        with self.assertRaises(BusinessError):
            self.service.reverse_inbound(document_no=document, reason="重复冲销")

    def test_inbound_reversal_rejects_insufficient_current_stock(self):
        document = self.inbound("REV-B02", 365, "10")
        self.service.post_issue(item_id=self.item["id"], quantity="3", recipient="张技师",
                                position="技师", purpose="测试", operator="管理员")
        with self.assertRaises(BusinessError):
            self.service.reverse_inbound(document_no=document, reason="库存不足")

    def test_issue_return_restores_stock_and_rejects_over_return(self):
        self.inbound("RET-B01", 365, "10")
        document, allocations = self.service.post_issue(item_id=self.item["id"], quantity="4", recipient="张技师",
                                                        position="技师", purpose="退回测试", operator="管理员")
        allocation_id = self.db.connect().execute("SELECT id FROM biz_issue_allocation ORDER BY id DESC LIMIT 1").fetchone()[0]
        returned = self.service.return_issue(document_no=document, allocation_id=allocation_id, quantity="2", reason="未使用")
        self.assertTrue(returned.startswith("LYTH-"))
        with self.assertRaises(BusinessError):
            self.service.return_issue(document_no=document, allocation_id=allocation_id, quantity="3", reason="超量")

    def inbound(self, batch: str, days: int, quantity: str):
        return self.service.post_inbound(
            item_id=self.item["id"], location_id=self.location["id"], batch_no=batch,
            expiry_date=(date.today() + timedelta(days=days)).isoformat(), quantity=quantity,
            operator="测试员",
        )

    def test_inbound_creates_batch_balance_and_transaction(self):
        document = self.inbound("BATCH-A", 365, "5.5")
        self.assertTrue(document.startswith("RK-"))
        inventory = self.service.inventory("BATCH-A")
        self.assertEqual(len(inventory), 1)
        self.assertEqual(inventory[0]["quantity_milli"], 5500)
        transaction = self.service.transactions(1)[0]
        self.assertEqual(transaction["quantity_milli"], 5500)
        self.assertEqual(transaction["after_milli"], 5500)

    def test_issue_uses_fefo_and_can_split_batches(self):
        self.inbound("LATE", 365, "5")
        self.inbound("EARLY", 30, "2")
        document, allocations = self.service.post_issue(
            item_id=self.item["id"], quantity="4", recipient="张三", position="技师",
            purpose="常规制片", operator="管理员",
        )
        self.assertTrue(document.startswith("LY-"))
        self.assertEqual([x["batch_no"] for x in allocations], ["EARLY", "LATE"])
        self.assertEqual([x["quantity"] for x in allocations], ["2", "2"])

    def test_issue_rejects_insufficient_stock_without_partial_deduction(self):
        self.inbound("ONLY", 100, "1")
        with self.assertRaises(BusinessError):
            self.service.post_issue(item_id=self.item["id"], quantity="2", recipient="李四",
                                    position="", purpose="常规制片")
        inventory = self.service.inventory("ONLY")
        self.assertEqual(inventory[0]["quantity_milli"], 1000)

    def test_expired_batch_cannot_be_inbounded(self):
        with self.assertRaises(BusinessError):
            self.inbound("EXPIRED", -1, "1")

    def test_backup_is_readable(self):
        self.inbound("BACKUP", 100, "3")
        backup = self.temp / "backup.db"
        self.service.backup(backup)
        copy = Database(backup)
        self.assertEqual(len(InventoryService(copy).inventory("BACKUP")), 1)

    def test_quantity_display_keeps_integer_trailing_zeroes(self):
        self.assertEqual(format_milli(100000), "100")
        self.assertEqual(format_milli(1000000), "1000")
        self.assertEqual(format_milli(120500), "120.5")
        self.assertEqual(format_milli(-100000), "-100")

    def test_person_master_data_can_be_added_and_listed(self):
        self.service.add_person(code="RY-0099", name="李技师", position="病理技师",
                                person_type="科室人员")
        people = self.service.list_persons()
        added = next(row for row in people if row["code"] == "RY-0099")
        self.assertEqual(added["name"], "李技师")
        self.assertEqual(added["position"], "病理技师")
        with self.assertRaises(BusinessError):
            self.service.add_person(code="RY-0099", name="重复", position="", person_type="科室人员")

    def test_location_master_data_can_be_added_and_used_for_inbound(self):
        location_id = self.service.add_location(code="TEST-01", name="测试库位", area="测试区")
        location = next(row for row in self.service.list_locations() if row["id"] == location_id)
        self.assertEqual(location["name"], "测试库位")
        document = self.service.post_inbound(
            item_id=self.item["id"], location_id=location_id, batch_no="LOC-TEST",
            expiry_date=(date.today() + timedelta(days=60)).isoformat(), quantity="2",
        )
        self.assertTrue(document.startswith("RK-"))
        inventory = self.service.inventory("LOC-TEST")
        self.assertEqual(inventory[0]["location_name"], "测试库位")

    def test_issue_rejects_inactive_item_and_location(self):
        self.inbound("ACTIVE-CHECK", 60, "2")
        with self.db.transaction() as conn:
            conn.execute("UPDATE md_item SET active=0 WHERE id=?", (self.item["id"],))
        with self.assertRaises(BusinessError):
            self.service.post_issue(item_id=self.item["id"], quantity="1", recipient="张三",
                                    position="技师", purpose="测试")
        with self.db.transaction() as conn:
            conn.execute("UPDATE md_item SET active=1 WHERE id=?", (self.item["id"],))
            conn.execute("UPDATE md_location SET active=0 WHERE id=?", (self.location["id"],))
        with self.assertRaises(BusinessError):
            self.service.post_issue(item_id=self.item["id"], quantity="1", recipient="张三",
                                    position="技师", purpose="测试")

    def test_transactions_and_audits_cannot_be_changed(self):
        self.inbound("IMMUTABLE", 60, "1")
        with self.db.transaction() as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("DELETE FROM inv_transaction")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("DELETE FROM sys_audit_log")

    def test_item_can_be_edited_with_reference_price(self):
        self.service.update_item(
            item_id=self.item["id"], code="HC-EDIT", name="编辑后耗材", specification="新规格",
            manufacturer="厂家", category="测试", unit="盒", safety_stock="1", target_stock="2",
            warning_days=30, unit_price="12.345", active=True,
        )
        updated = next(row for row in self.service.list_items() if row["id"] == self.item["id"])
        self.assertEqual(updated["code"], "HC-EDIT")
        self.assertEqual(updated["unit_price_milli"], 12345)

    def test_business_time_controls_monthly_documents_and_summary(self):
        prior_day = date.today().replace(day=1) - timedelta(days=1)
        occurred = prior_day.strftime("%Y-%m-%d") + " 10:30"
        inbound = self.service.post_inbound(
            item_id=self.item["id"], location_id=self.location["id"], batch_no="DATED",
            expiry_date=(date.today() + timedelta(days=100)).isoformat(), quantity="5", posted_at=occurred,
        )
        self.assertIn(prior_day.strftime("%Y%m"), inbound)
        month = prior_day.strftime("%Y-%m")
        self.assertEqual(self.service.inbound_statistics(month)["document_count"], 1)
        summary = self.service.ledger_report(month)
        item_summary = next(row for row in summary if row["item_name"] == self.item["name"])
        self.assertEqual(item_summary["inbound_milli"], 5000)
        self.assertEqual(item_summary["closing_milli"], 5000)

    def test_ledger_report_includes_all_master_items_with_zero_stock(self):
        item_id = self.service.add_item(
            code="ZERO-STOCK", name="零库存耗材", specification="", manufacturer="",
            category="测试", unit="盒", safety_stock="", target_stock="", warning_days=90,
        )
        self.service.set_item_active(item_id, False)

        rows = self.service.ledger_report(date.today().strftime("%Y-%m"))
        zero_stock = next(row for row in rows if row["item_name"] == "零库存耗材")

        self.assertEqual(zero_stock["inbound_milli"], 0)
        self.assertEqual(zero_stock["issued_milli"], 0)
        self.assertEqual(zero_stock["closing_milli"], 0)
        self.assertTrue(any(row["item_name"] == self.item["name"] for row in rows))

    def test_unused_master_data_can_be_deleted_but_referenced_data_is_protected(self):
        person_id = self.service.add_person(code="DELETE-P", name="待删除人员", position="", person_type="科室人员")
        location_id = self.service.add_location(code="DELETE-L", name="待删除库位", area="")
        item_id = self.service.add_item(code="DELETE-I", name="待删除耗材", specification="", manufacturer="",
                                        category="其他", unit="盒", safety_stock="", target_stock="", warning_days=90)
        self.service.delete_person(person_id)
        self.service.delete_location(location_id)
        self.service.delete_item(item_id)
        self.assertFalse(any(row["id"] == item_id for row in self.service.list_items(False)))
        self.inbound("DELETE-PROTECT", 60, "1")
        with self.assertRaises(BusinessError):
            self.service.delete_item(self.item["id"])

    def test_item_master_export_import_and_active_toggle(self):
        self.service.update_item(
            item_id=self.item["id"], code=self.item["code"], name=self.item["name"],
            specification=self.item["specification"], manufacturer=self.item["manufacturer"],
            category=self.item["category"], unit=self.item["unit"], safety_stock="1", target_stock="2",
            warning_days=45, unit_price="12.5", active=True,
        )
        workbook = self.temp / "items.xlsx"
        ItemMasterWorkbook.export(self.service.list_items(active_only=False), workbook)
        second_db = Database(self.temp / "imported.db")
        second_db.initialize()
        second = InventoryService(second_db)
        inserted, updated = ItemMasterWorkbook.import_items(workbook, second)
        self.assertGreaterEqual(inserted, 1)
        self.assertEqual(updated, 0)
        imported = next(row for row in second.list_items() if row["code"] == self.item["code"])
        self.assertEqual(imported["unit_price_milli"], 12500)
        second.set_item_active(imported["id"], False)
        self.assertFalse(next(row for row in second.list_items(False) if row["id"] == imported["id"])["active"])

    def test_bulk_master_data_enable_disable_and_delete(self):
        first = self.service.add_person(code="BULK-01", name="批量一", position="", person_type="科室人员")
        second = self.service.add_person(code="BULK-02", name="批量二", position="", person_type="科室人员")
        self.service.set_many_active("person", [first, second], False)
        inactive = {row["id"] for row in self.service.list_persons(False) if not row["active"]}
        self.assertTrue({first, second}.issubset(inactive))
        self.service.set_many_active("person", [first, second], True)
        self.service.delete_many_master_data("person", [first, second])
        remaining = {row["id"] for row in self.service.list_persons(False)}
        self.assertFalse({first, second} & remaining)



if __name__ == "__main__":
    unittest.main()
