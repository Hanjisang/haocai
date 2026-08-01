from __future__ import annotations

from pathlib import Path
import csv
import os
import subprocess
import tempfile
import json

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

from .file_paths import available_path
from .service import BusinessError, InventoryService


HEADERS = ["耗材编码", "耗材名称", "规格型号", "生产厂家", "分类", "单位", "参考单价（元）",
           "安全库存", "目标库存", "近效期预警天数", "状态"]


def _text(value) -> str:
    return "" if value is None else str(value).strip()


def _number_text(value) -> str:
    if value is None or value == "":
        return ""
    return str(value).strip()


def _active(value) -> bool:
    return _text(value).lower() not in {"停用", "否", "no", "false", "0"}


class ItemMasterWorkbook:
    @staticmethod
    def import_v7pis_xls(path: Path, service: InventoryService) -> tuple[int, int]:
        """导入旧版 v7pis 目录：已有编码完全跳过，只新增不存在的编码。"""
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as temp:
            json_path = Path(temp.name)
        ps = r'''$p=$env:CATALOG_SOURCE; $o=$env:CATALOG_JSON; $cs="Provider=Microsoft.ACE.OLEDB.12.0;Data Source=$p;Extended Properties='Excel 8.0;HDR=YES;IMEX=1'"; $cn=New-Object System.Data.OleDb.OleDbConnection($cs);$cn.Open();$cmd=$cn.CreateCommand();$cmd.CommandText='SELECT material_code,material_name,material_type,container_spec,min_stock,expiry_alert_days,deleted FROM [Sheet1$]';$rd=$cmd.ExecuteReader();$rows=@();while($rd.Read()){$rows += [pscustomobject]@{material_code=[string]$rd['material_code'];material_name=[string]$rd['material_name'];material_type=[string]$rd['material_type'];container_spec=[string]$rd['container_spec'];min_stock=[string]$rd['min_stock'];expiry_alert_days=[string]$rd['expiry_alert_days'];deleted=[string]$rd['deleted']}};$rows | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath $o -Encoding UTF8;$rd.Close();$cn.Close()'''
        env = os.environ.copy(); env["CATALOG_SOURCE"] = str(path.resolve()); env["CATALOG_JSON"] = str(json_path)
        try:
            result = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, check=True, env=env)
        except (OSError, subprocess.CalledProcessError) as exc:
            raise BusinessError("无法读取 .xls 目录，请确认已安装 Excel 数据连接组件") from exc
        rows = json.loads(json_path.read_text(encoding="utf-8-sig"))
        if isinstance(rows, dict): rows = [rows]
        inserted = skipped = 0
        existing = {item["code"].upper() for item in service.list_items(active_only=False)}
        for row in rows:
            code, name = str(row.get("material_code") or "").strip().upper(), str(row.get("material_name") or "").strip()
            if not code or not name or code in existing:
                skipped += 1; continue
            minimum = str(row.get("min_stock") or "").strip() or "1"
            try:
                if float(minimum) <= 0: minimum = "1"
            except ValueError: minimum = "1"
            service.add_item(code=code, name=name, specification=str(row.get("container_spec") or "").strip(), manufacturer="",
                             category=str(row.get("material_type") or "").strip(), unit="个", safety_stock=minimum,
                             target_stock=minimum, warning_days=int(float(row.get("expiry_alert_days") or 90)), unit_price="0")
            existing.add(code); inserted += 1
        json_path.unlink(missing_ok=True)
        return inserted, skipped

    @staticmethod
    def export(items, destination: Path) -> Path:
        from .reports import _apply_report_style

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "耗材基础资料"
        sheet.append(HEADERS)
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F4E78")
            cell.alignment = Alignment(horizontal="center")
        for item in items:
            sheet.append([
                item["code"], item["name"], item["specification"], item["manufacturer"],
                item["category"], item["unit"], item["unit_price_milli"] / 1000,
                item["safety_stock_milli"] / 1000, item["target_stock_milli"] / 1000,
                item["expiry_warning_days"], "启用" if item["active"] else "停用",
            ])
        for row in sheet.iter_rows(min_row=2, min_col=7, max_col=9):
            for cell in row:
                cell.number_format = "0.###"
        for index, width in enumerate((16, 22, 22, 20, 15, 10, 15, 12, 12, 18, 10), start=1):
            sheet.column_dimensions[chr(64 + index)].width = width
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = f"A1:K{max(sheet.max_row, 1)}"
        _apply_report_style(workbook)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination = available_path(destination)
        workbook.save(destination)
        return destination

    @staticmethod
    def import_items(path: Path, service: InventoryService) -> tuple[int, int]:
        try:
            sheet = load_workbook(path, data_only=True).active
        except Exception as exc:
            raise BusinessError("无法读取耗材基础资料 Excel 文件") from exc
        headers = {_text(cell.value): index for index, cell in enumerate(sheet[1])}
        required = {"耗材编码", "耗材名称", "单位"}
        if not required.issubset(headers):
            raise BusinessError("导入文件必须包含：耗材编码、耗材名称、单位")
        inserted = updated = 0
        for row_number, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
            def value(header: str):
                index = headers.get(header)
                return row[index] if index is not None and index < len(row) else None

            code, name, unit = _text(value("耗材编码")), _text(value("耗材名称")), _text(value("单位"))
            if not any(row):
                continue
            if not code or not name or not unit:
                raise BusinessError(f"第 {row_number} 行：耗材编码、耗材名称和单位不能为空")
            try:
                warning_days = int(float(value("近效期预警天数") or 90))
            except (TypeError, ValueError) as exc:
                raise BusinessError(f"第 {row_number} 行：近效期预警天数必须是整数") from exc
            existing = next((item for item in service.list_items(active_only=False) if item["code"] == code.upper()), None)
            values = dict(
                code=code, name=name, specification=_text(value("规格型号")), manufacturer=_text(value("生产厂家")),
                category=_text(value("分类")), unit=unit, safety_stock=_number_text(value("安全库存")),
                target_stock=_number_text(value("目标库存")), warning_days=warning_days,
                unit_price=_number_text(value("参考单价（元）")),
            )
            active = _active(value("状态"))
            try:
                if existing:
                    service.update_item(item_id=existing["id"], active=active, **values)
                    updated += 1
                else:
                    item_id = service.add_item(**values)
                    if not active:
                        service.set_item_active(item_id, False)
                    inserted += 1
            except (BusinessError, ValueError) as exc:
                raise BusinessError(f"第 {row_number} 行：{exc}") from exc
        return inserted, updated
