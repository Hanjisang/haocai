from __future__ import annotations

import shutil
import sys
import unittest
import uuid
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from pathology_inventory.database import Database
from pathology_inventory.service import BusinessError, InventoryService
from pathology_inventory.services.document_service import DocumentService
from pathology_inventory.reports import ReportExporter
from openpyxl import load_workbook


class MultiDocumentServiceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).resolve().parent / ".tmp" / uuid.uuid4().hex
        self.root.mkdir(parents=True)
        self.db = Database(self.root / "test.db")
        self.db.initialize(); self.db.seed_reference_data()
        self.facade = InventoryService(self.db)
        self.service = DocumentService(self.facade)
        self.items = self.facade.list_items()
        self.location = self.facade.list_locations()[0]
        self.future = (date.today() + timedelta(days=365)).isoformat()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def inbound_lines(self):
        return [
            {"item_id":self.items[0]["id"],"location_id":self.location["id"],"batch_no":"M-A","expiry_date":self.future,"quantity":"10","unit_price":"2.5"},
            {"item_id":self.items[1]["id"],"location_id":self.location["id"],"batch_no":"M-B","expiry_date":self.future,"quantity":"8","unit_price":"3"},
        ]

    def post_inbound(self, details=None):
        return self.service.post_inbound(inbound_date=date.today().isoformat(),source_no="SPD-M01",
            inspector="本机管理员",note="多明细",details=details or self.inbound_lines())

    def test_multi_item_inbound_is_one_atomic_document(self):
        number = self.post_inbound()
        with self.db.connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM biz_inbound_order WHERE document_no=?",(number,)).fetchone()[0],1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM biz_inbound_order_detail").fetchone()[0],2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM inv_transaction WHERE document_no=?",(number,)).fetchone()[0],2)

    def test_same_item_different_batch_is_allowed_but_exact_duplicate_is_not(self):
        lines=self.inbound_lines(); lines[1]["item_id"]=lines[0]["item_id"]
        self.post_inbound(lines)
        duplicate=[dict(lines[0]),dict(lines[0])]
        with self.assertRaisesRegex(BusinessError,"完全相同"):
            self.post_inbound(duplicate)

    def test_invalid_middle_line_rolls_back_whole_inbound(self):
        lines=self.inbound_lines(); lines.insert(1,{"item_id":999999,"location_id":self.location["id"],"batch_no":"BAD","expiry_date":self.future,"quantity":"1"})
        with self.assertRaises(BusinessError): self.post_inbound(lines)
        with self.db.connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM biz_inbound_order").fetchone()[0],0)
            self.assertEqual(conn.execute("SELECT COALESCE(SUM(quantity_milli),0) FROM inv_balance").fetchone()[0],0)

    def test_whole_and_partial_inbound_reversal_and_over_reversal(self):
        number=self.post_inbound()
        with self.db.connect() as conn:
            details=conn.execute("SELECT id,quantity_milli FROM biz_inbound_order_detail ORDER BY line_no").fetchall()
        self.service.reverse_inbound(document_no=number,reason="部分纠错",detail_quantities={details[0]["id"]:"3"})
        with self.assertRaises(BusinessError):
            self.service.reverse_inbound(document_no=number,reason="超量",detail_quantities={details[0]["id"]:"8"})
        self.service.reverse_inbound(document_no=number,reason="剩余整单")
        with self.db.connect() as conn:
            self.assertEqual(conn.execute("SELECT COALESCE(SUM(quantity_milli),0) FROM inv_balance").fetchone()[0],0)
            self.assertEqual(conn.execute("SELECT status FROM biz_inbound_order").fetchone()[0],"已冲销")

    def test_inbound_reversal_rejects_stock_consumed_by_issue(self):
        number=self.post_inbound()
        self.facade.post_issue(item_id=self.items[0]["id"],quantity="4",recipient="本机管理员",position="",purpose="测试")
        with self.assertRaisesRegex(BusinessError,"当前可用库存"):
            self.service.reverse_inbound(document_no=number,reason="不能超库存")

    def test_multi_item_issue_fefo_and_atomic_rollback(self):
        near=(date.today()+timedelta(days=30)).isoformat(); far=(date.today()+timedelta(days=90)).isoformat()
        lines=self.inbound_lines(); lines[0]["batch_no"]="FAR"; lines[0]["expiry_date"]=far; self.post_inbound(lines)
        self.post_inbound([{**lines[0],"batch_no":"NEAR","expiry_date":near,"quantity":"2"}])
        document,allocations=self.service.post_issue(issue_date=date.today().isoformat(),recipient="本机管理员",purpose="制片",note="",
            details=[{"item_id":self.items[0]["id"],"quantity":"4"},{"item_id":self.items[1]["id"],"quantity":"2"}])
        item_alloc=[a for a in allocations if a["item_id"]==self.items[0]["id"]]
        self.assertEqual(item_alloc[0]["batch_no"],"NEAR")
        before=len(self.facade.transactions())
        with self.assertRaisesRegex(BusinessError,"缺少"):
            self.service.post_issue(issue_date=date.today().isoformat(),recipient="本机管理员",purpose="制片",note="",
                details=[{"item_id":self.items[0]["id"],"quantity":"1"},{"item_id":self.items[1]["id"],"quantity":"999"}])
        self.assertEqual(len(self.facade.transactions()),before)
        self.assertTrue(document.startswith("LY-"))

    def test_partial_whole_and_excess_issue_return(self):
        self.post_inbound()
        number,allocations=self.service.post_issue(issue_date=date.today().isoformat(),recipient="本机管理员",purpose="制片",note="",
            details=[{"item_id":self.items[0]["id"],"quantity":"4"},{"item_id":self.items[1]["id"],"quantity":"2"}])
        first=allocations[0]["allocation_id"]
        self.service.return_issue(document_no=number,reason="部分退回",allocation_quantities={first:"1"})
        with self.assertRaises(BusinessError):
            self.service.return_issue(document_no=number,reason="超量",allocation_quantities={first:"4"})
        self.service.return_issue(document_no=number,reason="整单剩余")
        with self.db.connect() as conn:
            self.assertEqual(conn.execute("SELECT status FROM biz_issue_order").fetchone()[0],"已退回")

    def test_legacy_single_line_apis_still_work(self):
        inbound=self.facade.post_inbound(item_id=self.items[0]["id"],location_id=self.location["id"],batch_no="LEGACY",
            expiry_date=self.future,quantity="2")
        issue,_=self.facade.post_issue(item_id=self.items[0]["id"],quantity="1",recipient="本机管理员",position="",purpose="兼容")
        self.assertTrue(inbound.startswith("RK-")); self.assertTrue(issue.startswith("LY-"))

    def test_schema_five_six_and_seven_upgrade_to_eight(self):
        new_tables=("biz_inbound_order_reversal","biz_inbound_order_detail","biz_inbound_order",
                    "biz_issue_order_return","biz_issue_order_allocation","biz_issue_order_detail","biz_issue_order",
                    "biz_stocktake_item_line","sys_setting")
        for old_version in (5,6,7):
            path=self.root / f"schema_{old_version}.db"; db=Database(path); db.initialize(); db.seed_reference_data()
            with db.transaction() as conn:
                for table in new_tables: conn.execute(f"DROP TABLE IF EXISTS {table}")
                conn.execute("UPDATE app_meta SET value=? WHERE key='schema_version'",(str(old_version),))
            db.initialize()
            health=db.health_check()
            self.assertEqual(health["schema_version"],"8")
            self.assertEqual(health["integrity"],"ok")
            self.assertEqual(health["foreign_keys"],[])

    def test_new_documents_are_in_detail_reports(self):
        inbound=self.post_inbound()
        issue,_=self.service.post_issue(issue_date=date.today().isoformat(),recipient="本机管理员",purpose="制片",note="",
            details=[{"item_id":self.items[0]["id"],"quantity":"2"}])
        paths=SimpleNamespace(templates=Path(__file__).resolve().parents[1]/"app"/"templates",exports=self.root/"exports")
        exporter=ReportExporter(self.facade,paths)
        inbound_book=load_workbook(exporter.export_inbound_detail(),data_only=True)
        issue_book=load_workbook(exporter.export_issue_detail(),data_only=True)
        self.assertIn(inbound,{row[1] for row in inbound_book["入库明细"].iter_rows(min_row=2,values_only=True)})
        self.assertIn(issue,{row[1] for row in issue_book["领用明细"].iter_rows(min_row=2,values_only=True)})
