"""将 v7pis 耗材目录（BIFF .xls）按当前 schema 导入 staging 数据库。"""
from __future__ import annotations

import csv
import subprocess
import tempfile
import sys
import os
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.pathology_inventory.config import AppPaths
from app.pathology_inventory.database import Database
from app.pathology_inventory.service import InventoryService


def main(source: str) -> None:
    src = Path(source).resolve()
    if src.suffix.lower() != ".xls":
        raise SystemExit("目录必须是 .xls 文件")
    ps = r'''$p = $env:CATALOG_SOURCE; $cs="Provider=Microsoft.ACE.OLEDB.12.0;Data Source=$p;Extended Properties='Excel 8.0;HDR=YES;IMEX=1'"; $cn=New-Object System.Data.OleDb.OleDbConnection($cs); $cn.Open(); $cmd=$cn.CreateCommand(); $cmd.CommandText='SELECT material_code,material_name,material_type,container_spec,min_stock,expiry_alert_days,deleted FROM [Sheet1$]'; $da=New-Object System.Data.OleDb.OleDbDataAdapter($cmd); $dt=New-Object System.Data.DataTable; [void]$da.Fill($dt); $dt | ConvertTo-Csv -NoTypeInformation; $cn.Close()'''
    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as f:
        csv_path = Path(f.name)
    try:
        env = os.environ.copy(); env["CATALOG_SOURCE"] = str(src)
        result = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, check=True, env=env)
        csv_path.write_text(result.stdout, encoding="utf-8-sig")
        paths = AppPaths.create()
        db = Database(paths.database)
        db.initialize()
        service = InventoryService(db)
        inserted = updated = 0
        with csv_path.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                code, name, unit = row["material_code"].strip().upper(), row["material_name"].strip(), "个"
                if not code or not name: continue
                minimum = row["min_stock"].strip() or "1"
                try:
                    if float(minimum) <= 0: minimum = "1"
                except ValueError: minimum = "1"
                values = dict(code=code, name=name, specification=row["container_spec"].strip(),
                              manufacturer="", category=row["material_type"].strip(), unit=unit,
                              safety_stock=minimum, target_stock=minimum,
                              warning_days=int(float(row["expiry_alert_days"] or 90)), unit_price="0")
                existing = next((x for x in service.list_items(False) if x["code"] == code), None)
                if existing:
                    service.update_item(item_id=existing["id"], active=row["deleted"] != "1", **values); updated += 1
                else:
                    service.add_item(**values); inserted += 1
        print(f"新增 {inserted} 条，更新 {updated} 条")
    finally:
        csv_path.unlink(missing_ok=True)


if __name__ == "__main__":
    import sys
    main(sys.argv[1])
