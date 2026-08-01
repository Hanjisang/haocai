from __future__ import annotations

from copy import copy
from datetime import date, datetime
from pathlib import Path
from typing import Iterable, Sequence

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.worksheet import Worksheet

from .config import AppPaths
from .database import format_milli
from .file_paths import available_path
from .service import BusinessError, InventoryService


TEMPLATES = {
    "ledger": "ledger_template.xlsx",
    "issue": "issue_register_template.xlsx",
    "stocktake": "stocktake_template.xlsx",
    "discrepancy": "discrepancy_template.xlsx",
}


def _number(milli: int | None) -> int | float | None:
    if milli is None:
        return None
    return milli // 1000 if milli % 1000 == 0 else milli / 1000


def _as_date(value: str | None) -> date | None:
    if not value:
        return None
    return date.fromisoformat(value[:10])


def _safe_cell_value(value):
    """Prevent user-entered text from becoming an Excel formula on export."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


def _chunks(rows: Sequence, capacity: int) -> list[Sequence]:
    if not rows:
        return [rows]
    return [rows[index:index + capacity] for index in range(0, len(rows), capacity)]


class ReportExporter:
    def __init__(self, service: InventoryService, paths: AppPaths):
        self.service = service
        self.paths = paths

    def _template(self, kind: str) -> Path:
        path = self.paths.templates / TEMPLATES[kind]
        if not path.exists():
            raise BusinessError(f"报表模板缺失：{TEMPLATES[kind]}")
        return path

    @staticmethod
    def _month_parts(month: str) -> tuple[str, str]:
        normalized = InventoryService.validate_month(month)
        return normalized.split("-", 1)

    @staticmethod
    def _prepare_pages(workbook, sheet_name: str, chunks: list[Sequence]) -> list[Worksheet]:
        base = workbook[sheet_name]
        pages = [base]
        for number in range(2, len(chunks) + 1):
            copied = workbook.copy_worksheet(base)
            copied.title = f"{sheet_name[:27]}{number}"
            copied.print_area = base.print_area
            copied.page_setup.orientation = base.page_setup.orientation
            copied.page_setup.paperSize = base.page_setup.paperSize
            copied.sheet_properties.pageSetUpPr.fitToPage = True
            pages.append(copied)
        return pages

    @staticmethod
    def _finish(workbook, destination: Path) -> Path:
        workbook.properties.creator = "病理科试剂耗材二级库管理系统"
        workbook.properties.lastModifiedBy = "病理科试剂耗材二级库管理系统"
        workbook.properties.modified = datetime.now()
        if getattr(workbook, "calculation", None):
            workbook.calculation.fullCalcOnLoad = True
            workbook.calculation.forceFullCalc = True
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination = available_path(destination)
        workbook.save(destination)
        return destination

    def _simple_export(self, sheet_name: str, headers: list[str], rows: Iterable[Iterable],
                       filename: str, output_dir: Path | None = None) -> Path:
        """Create a stable standalone report without depending on a template."""
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = sheet_name[:31]
        sheet.append(headers)
        for row in rows:
            sheet.append([_safe_cell_value(value) for value in row])
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            font = copy(cell.font)
            font.bold = True
            cell.font = font
        for column in sheet.columns:
            values = ["" if cell.value is None else str(cell.value) for cell in column]
            sheet.column_dimensions[column[0].column_letter].width = min(max(map(len, values), default=8) + 2, 36)
        return self._finish(workbook, (output_dir or self.paths.exports) / filename)

    def export_inventory(self, output_dir: Path | None = None) -> Path:
        rows = self.service.inventory(include_zero=True)
        return self._simple_export(
            "实时库存", ["耗材编码", "耗材名称", "规格", "单位", "批号", "有效期", "库位", "数量", "库存状态", "效期状态"],
            ([r["code"], r["name"], r["specification"], r["unit"], r["batch_no"], r["expiry_date"],
              r["location_name"], _number(r["quantity_milli"]), r["stock_status"], r["expiry_status"]] for r in rows),
            "实时库存表.xlsx", output_dir,
        )

    def export_inbound_detail(self, output_dir: Path | None = None) -> Path:
        with self.service.db.connect() as conn:
            rows = conn.execute("""SELECT x.posted_at,x.document_no,x.source_no,i.code,i.name,i.specification,
                b.batch_no,b.expiry_date,l.name location_name,x.quantity_milli,x.operator,x.note
                FROM biz_inbound x JOIN md_item i ON i.id=x.item_id JOIN inv_batch b ON b.id=x.batch_id
                JOIN md_location l ON l.id=x.location_id
                UNION ALL
                SELECT o.inbound_date,o.document_no,o.source_no,i.code,i.name,i.specification,
                b.batch_no,b.expiry_date,l.name,d.quantity_milli,o.inspector,d.note
                FROM biz_inbound_order o JOIN biz_inbound_order_detail d ON d.order_id=o.id
                JOIN md_item i ON i.id=d.item_id JOIN inv_batch b ON b.id=d.batch_id
                JOIN md_location l ON l.id=d.location_id
                ORDER BY 1 DESC,2 DESC""").fetchall()
        return self._simple_export("入库明细", ["入库时间","入库单号","来源单号","耗材编码","耗材名称","规格","批号","有效期","库位","数量","验收人","备注"],
            ([r["posted_at"].replace("T", " "),r["document_no"],r["source_no"],r["code"],r["name"],r["specification"],r["batch_no"],r["expiry_date"],r["location_name"],_number(r["quantity_milli"]),r["operator"],r["note"]] for r in rows),
            "入库明细表.xlsx", output_dir)

    def export_issue_detail(self, output_dir: Path | None = None) -> Path:
        with self.service.db.connect() as conn:
            rows = conn.execute("""SELECT x.posted_at,x.document_no,i.code,i.name,x.recipient,x.purpose,
                b.batch_no,b.expiry_date,l.name location_name,a.quantity_milli,x.operator,x.note
                FROM biz_issue x JOIN md_item i ON i.id=x.item_id JOIN biz_issue_allocation a ON a.issue_id=x.id
                JOIN inv_batch b ON b.id=a.batch_id JOIN md_location l ON l.id=a.location_id
                UNION ALL
                SELECT o.issue_date,o.document_no,i.code,i.name,o.recipient,o.purpose,
                b.batch_no,b.expiry_date,l.name,a.quantity_milli,o.operator,d.note
                FROM biz_issue_order o JOIN biz_issue_order_detail d ON d.order_id=o.id
                JOIN md_item i ON i.id=d.item_id JOIN biz_issue_order_allocation a ON a.detail_id=d.id
                JOIN inv_batch b ON b.id=a.batch_id JOIN md_location l ON l.id=a.location_id
                ORDER BY 1 DESC,2 DESC""").fetchall()
        return self._simple_export("领用明细", ["领用时间","领用单号","耗材编码","耗材名称","领用人","用途","批号","有效期","库位","数量","操作人","备注"],
            ([r["posted_at"].replace("T", " "),r["document_no"],r["code"],r["name"],r["recipient"],r["purpose"],r["batch_no"],r["expiry_date"],r["location_name"],_number(r["quantity_milli"]),r["operator"],r["note"]] for r in rows),
            "领用明细表.xlsx", output_dir)

    def export_alerts(self, output_dir: Path | None = None) -> Path:
        rows = self.service.inventory(include_zero=True)
        filtered = [r for r in rows if r["stock_status"] != "正常" or r["expiry_status"] != "正常"]
        return self._simple_export("库存预警", ["耗材编码","耗材名称","批号","有效期","库位","数量","库存状态","效期状态"],
            ([r["code"],r["name"],r["batch_no"],r["expiry_date"],r["location_name"],_number(r["quantity_milli"]),r["stock_status"],r["expiry_status"]] for r in filtered),
            "近效期和低库存表.xlsx", output_dir)

    def export_ledger(self, month: str, manager: str, output_dir: Path | None = None) -> Path:
        month = self.service.validate_month(month)
        year, month_number = self._month_parts(month)
        rows = self.service.ledger_report(month)
        # 二级台账要求所有明细在同一个工作表中；不再按 100 行分页。
        chunks = [rows]
        workbook = load_workbook(self._template("ledger"))
        pages = self._prepare_pages(workbook, "耗材二级台账", chunks)
        for page_no, (sheet, page_rows) in enumerate(zip(pages, chunks), start=1):
            sheet["K4"] = "单价（元）"
            for blank_row in range(5 + len(page_rows), 105):
                sheet.cell(blank_row, 11).value = None
                sheet.cell(blank_row, 12).value = None
            sheet["E2"] = f"台账期间：{year}年{month_number}月"
            sheet["I2"] = f"管理员：{manager or '________'}"
            if len(chunks) > 1:
                sheet["M2"] = f"第 {page_no}/{len(chunks)} 页"
            for offset, row in enumerate(page_rows, start=5):
                inbound = _number(row["inbound_milli"])
                issued = _number(row["issued_milli"])
                values = [
                    offset - 4, _as_date(row["occurred_at"]), "月度汇总",
                    row["item_name"], row["specification"], row["manufacturer"],
                    row["batch_no"], _as_date(row["expiry_date"]), inbound, issued,
                    _number(row["unit_price_milli"]), _number(row["closing_milli"]),
                    row["unit"], row["location_name"],
                    None, None, row["note"],
                ]
                for column, value in enumerate(values, start=1):
                    sheet.cell(offset, column).value = _safe_cell_value(value)
                sheet.cell(offset, 2).number_format = "yyyy-mm-dd"
                sheet.cell(offset, 8).number_format = "yyyy-mm-dd"
                for column in (9, 10, 12):
                    sheet.cell(offset, column).number_format = "0.###"
                sheet.cell(offset, 11).number_format = '¥#,##0.000'
        directory = output_dir or self.paths.exports
        return self._finish(workbook, directory / f"{month}_病理科耗材二级台账.xlsx")

    def export_transactions(self, manager: str = "", output_dir: Path | None = None) -> Path:
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "库存流水"
        headers = ["发生时间", "类型", "业务单号", "耗材编码", "耗材名称", "批号", "库位", "变动", "变动前", "变动后", "经办人", "单据类型"]
        sheet.append(headers)
        for row in self.service.transaction_report():
            sheet.append([row["occurred_at"].replace("T", " "), row["transaction_type"], row["document_no"],
                          row["item_code"], row["item_name"], row["batch_no"], row["location_name"],
                          _number(row["quantity_milli"]), _number(row["before_milli"]), _number(row["after_milli"]),
                          row["operator"], row["document_type"]])
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]: cell.font = copy(cell.font); cell.font = cell.font.copy(bold=True)
        directory = output_dir or self.paths.exports
        return self._finish(workbook, directory / "库存流水.xlsx")

    def export_issue(self, month: str, manager: str, output_dir: Path | None = None) -> Path:
        month = self.service.validate_month(month)
        year, month_number = self._month_parts(month)
        rows = self.service.issue_report(month)
        totals = self.service.monthly_amount_summary(month)
        chunks = _chunks(rows, 40)
        workbook = load_workbook(self._template("issue"))
        pages = self._prepare_pages(workbook, "耗材领用登记表", chunks)
        for page_no, (sheet, page_rows) in enumerate(zip(pages, chunks), start=1):
            sheet["D2"] = f"登记月份：{year}年{month_number}月"
            sheet["G2"] = f"管理员：{manager or '________'}"
            sheet["J2"] = f"表单编号：BLK-HC-LY-001  第{page_no}/{len(chunks)}页"
            for offset, row in enumerate(page_rows, start=4):
                values = [
                    offset - 3, _as_date(row["posted_at"]), row["item_name"],
                    row["specification"], row["batch_no"], _as_date(row["expiry_date"]),
                    _number(row["quantity_milli"]), row["unit"], row["purpose"],
                    row["signature"] or row["recipient"], row["operator"],
                    f"{row['document_no']} {row['note']}".strip(),
                ]
                for column, value in enumerate(values, start=1):
                    sheet.cell(offset, column).value = _safe_cell_value(value)
                sheet.cell(offset, 2).number_format = "yyyy-mm-dd"
                sheet.cell(offset, 6).number_format = "yyyy-mm-dd"
                sheet.cell(offset, 7).number_format = "0.###"
            for column in range(1, 13):
                source = sheet.cell(43, column)
                target = sheet.cell(44, column)
                target._style = source._style
                target.alignment = copy(source.alignment)
                target.border = copy(source.border)
            sheet.merge_cells("A44:C44")
            sheet.merge_cells("D44:F44")
            sheet.merge_cells("G44:I44")
            sheet.merge_cells("J44:L44")
            sheet["A44"] = "本月入库总金额（元）"
            sheet["D44"] = totals["inbound_amount_micro"] / 1_000_000
            sheet["G44"] = "本月出库总金额（元）"
            sheet["J44"] = totals["issued_amount_micro"] / 1_000_000
            for cell in ("D44", "J44"):
                sheet[cell].number_format = '¥#,##0.00'
            for cell in ("A44", "G44"):
                sheet[cell].font = copy(sheet["A3"].font)
                sheet[cell].fill = copy(sheet["A3"].fill)
            sheet.row_dimensions[44].height = 24
        directory = output_dir or self.paths.exports
        return self._finish(workbook, directory / f"{month}_病理科耗材领用登记表.xlsx")

    def export_stocktake(self, month: str, manager: str, output_dir: Path | None = None) -> Path:
        month = self.service.validate_month(month)
        year, month_number = self._month_parts(month)
        rows = self.service.stocktake_report(month)
        chunks = _chunks(rows, 40)
        workbook = load_workbook(self._template("stocktake"))
        pages = self._prepare_pages(workbook, "月度盘点记录表", chunks)
        today = date.today()
        for page_no, (sheet, page_rows) in enumerate(zip(pages, chunks), start=1):
            sheet["C2"] = f"盘点月份：{year}年{month_number}月"
            sheet["E2"] = f"盘点日期：{today:%Y年%m月%d日}"
            sheet["G2"] = f"盘点人：{manager or '________'}"
            sheet["K2"] = f"表单编号：BLK-HC-PD-001  第{page_no}/{len(chunks)}页"
            for offset, row in enumerate(page_rows, start=4):
                values = [
                    offset - 3, row["item_name"], row["specification"], row["batch_no"],
                    _as_date(row["expiry_date"]), row["unit"], _number(row["book_milli"]),
                    _number(row["actual_milli"]), None, row["difference_type"] or None,
                    row["reason"] or None,
                    " / ".join(value for value in (row["handling"], row["status"]) if value),
                ]
                for column, value in enumerate(values, start=1):
                    if column == 9 and value is None:
                        continue
                    if column == 10 and value is None:
                        continue
                    sheet.cell(offset, column).value = _safe_cell_value(value)
                sheet.cell(offset, 5).number_format = "yyyy-mm-dd"
                for column in (7, 8, 9):
                    sheet.cell(offset, column).number_format = "0.###"
        directory = output_dir or self.paths.exports
        return self._finish(workbook, directory / f"{month}_病理科耗材月度盘点记录表.xlsx")

    def export_discrepancy(self, month: str, manager: str, output_dir: Path | None = None) -> Path:
        month = self.service.validate_month(month)
        year, month_number = self._month_parts(month)
        rows = self.service.discrepancy_report(month)
        chunks = _chunks(rows, 40)
        workbook = load_workbook(self._template("discrepancy"))
        pages = self._prepare_pages(workbook, "盘盈盘亏处理记录表", chunks)
        today = date.today()
        for page_no, (sheet, page_rows) in enumerate(zip(pages, chunks), start=1):
            sheet["C2"] = f"处理月份：{year}年{month_number}月"
            sheet["E2"] = f"记录编号：BLK-HC-CYCK-001-{page_no:02d}"
            sheet["G2"] = f"经办人：{manager or '________'}"
            sheet["K2"] = f"日期：{today:%Y年%m月%d日}"
            opinions, approvals, reviews = [], [], []
            for offset, row in enumerate(page_rows, start=4):
                values = [
                    offset - 3, _as_date(row["discovered_at"]), row["item_name"],
                    row["specification"], row["batch_no"], _as_date(row["expiry_date"]),
                    row["unit"], _number(row["book_milli"]), _number(row["actual_milli"]),
                    _number(row["difference_milli"]), row["difference_type"], row["reason"],
                ]
                for column, value in enumerate(values, start=1):
                    sheet.cell(offset, column).value = _safe_cell_value(value)
                sheet.cell(offset, 2).number_format = "yyyy-mm-dd"
                sheet.cell(offset, 6).number_format = "yyyy-mm-dd"
                for column in (8, 9, 10):
                    sheet.cell(offset, column).number_format = "0.###"
                if row["handling_opinion"]:
                    opinions.append(row["handling_opinion"])
                if row["approval_opinion"]:
                    approvals.append(row["approval_opinion"])
                if row["review_result"]:
                    reviews.append(row["review_result"])
            sheet["A46"] = _safe_cell_value("；".join(dict.fromkeys(opinions)))
            sheet["E46"] = _safe_cell_value("；".join(dict.fromkeys(approvals)))
            sheet["I46"] = _safe_cell_value("；".join(dict.fromkeys(reviews)))
        directory = output_dir or self.paths.exports
        return self._finish(workbook, directory / f"{month}_病理科耗材盘盈盘亏处理记录表.xlsx")

    def export_all(self, month: str, manager: str) -> list[Path]:
        month = self.service.validate_month(month)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        directory = available_path(self.paths.exports / f"{month}_月度报表_{stamp}")
        outputs = [
            self.export_ledger(month, manager, directory),
            self.export_issue(month, manager, directory),
            self.export_stocktake(month, manager, directory),
            self.export_discrepancy(month, manager, directory),
        ]
        self.service.record_export("月度四表", month, manager, directory)
        return outputs
