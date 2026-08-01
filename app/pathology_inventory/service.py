from __future__ import annotations

import json
import sqlite3
from decimal import Decimal, InvalidOperation
from datetime import date, datetime, timedelta
from pathlib import Path

from .database import Database, format_milli, to_milli


class BusinessError(Exception):
    pass


class InventoryService:
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _now() -> str:
        return datetime.now().isoformat(timespec="seconds")

    @staticmethod
    def _next_document_no(conn: sqlite3.Connection, prefix: str, table: str,
                          occurred_at: str | None = None) -> str:
        month = (datetime.fromisoformat(occurred_at).strftime("%Y%m")
                 if occurred_at else datetime.now().strftime("%Y%m"))
        pattern = f"{prefix}-{month}-%"
        row = conn.execute(
            f"SELECT document_no FROM {table} WHERE document_no LIKE ? ORDER BY document_no DESC LIMIT 1",
            (pattern,),
        ).fetchone()
        sequence = int(row[0].split("-")[-1]) + 1 if row else 1
        return f"{prefix}-{month}-{sequence:04d}"

    @staticmethod
    def _audit(conn, operator, action, object_type, object_id, object_no, detail) -> None:
        conn.execute(
            """INSERT INTO sys_audit_log
               (operator, action, object_type, object_id, object_no, detail, occurred_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (operator, action, object_type, object_id, object_no, detail, InventoryService._now()),
        )

    @staticmethod
    def _posted_at(value: str | None) -> str:
        if not value or not value.strip():
            return InventoryService._now()
        try:
            return datetime.fromisoformat(value.strip().replace(" ", "T")).isoformat(timespec="seconds")
        except ValueError as exc:
            raise BusinessError("业务时间格式应为 YYYY-MM-DD HH:MM，例如 2026-07-22 14:30") from exc

    @staticmethod
    def _price_to_milli(value: str) -> int:
        text = value.strip()
        if not text:
            return 0
        try:
            number = Decimal(text)
        except InvalidOperation as exc:
            raise ValueError("参考单价必须是数字") from exc
        if number < 0:
            raise ValueError("参考单价不能小于 0")
        scaled = number * 1000
        if scaled != scaled.to_integral_value():
            raise ValueError("参考单价最多保留 3 位小数")
        return int(scaled)

    @staticmethod
    def _master_spec(kind: str) -> tuple[str, str]:
        specs = {
            "item": ("md_item", "耗材"),
            "person": ("md_person", "人员"),
            "location": ("md_location", "库位"),
        }
        try:
            return specs[kind]
        except KeyError as exc:
            raise BusinessError("不支持的基础资料类型") from exc

    def set_many_active(self, kind: str, record_ids: list[int], active: bool,
                        operator: str = "本机管理员") -> None:
        ids = sorted(set(record_ids))
        if not ids:
            raise BusinessError("请先勾选至少一条资料")
        table, object_type = self._master_spec(kind)
        placeholders = ",".join("?" for _ in ids)
        with self.db.transaction() as conn:
            rows = conn.execute(f"SELECT id, code, name FROM {table} WHERE id IN ({placeholders})", ids).fetchall()
            if len(rows) != len(ids):
                raise BusinessError("勾选的资料已不存在，请刷新列表")
            conn.execute(f"UPDATE {table} SET active=? WHERE id IN ({placeholders})", [int(active), *ids])
            action = "启用" if active else "停用"
            for row in rows:
                self._audit(conn, operator, action, object_type, row["id"], row["code"],
                            f"批量{action}{object_type}：{row['name']}")

    def delete_many_master_data(self, kind: str, record_ids: list[int],
                                operator: str = "本机管理员") -> None:
        ids = sorted(set(record_ids))
        if not ids:
            raise BusinessError("请先勾选至少一条资料")
        table, object_type = self._master_spec(kind)
        placeholders = ",".join("?" for _ in ids)
        with self.db.transaction() as conn:
            rows = conn.execute(f"SELECT id, code, name FROM {table} WHERE id IN ({placeholders})", ids).fetchall()
            if len(rows) != len(ids):
                raise BusinessError("勾选的资料已不存在，请刷新列表")
            if kind == "item" and conn.execute(
                f"SELECT 1 FROM inv_batch WHERE item_id IN ({placeholders}) LIMIT 1", ids
            ).fetchone():
                raise BusinessError("勾选耗材中存在入库或库存记录，不能删除；请改为停用")
            if kind == "location":
                reference_sql = (
                    f"SELECT 1 FROM inv_balance WHERE location_id IN ({placeholders}) LIMIT 1",
                    f"SELECT 1 FROM biz_inbound WHERE location_id IN ({placeholders}) LIMIT 1",
                    f"SELECT 1 FROM biz_issue_allocation WHERE location_id IN ({placeholders}) LIMIT 1",
                )
                if any(conn.execute(sql, ids).fetchone() for sql in reference_sql):
                    raise BusinessError("勾选库位中存在库存或业务记录，不能删除；请改为停用")
            conn.execute(f"DELETE FROM {table} WHERE id IN ({placeholders})", ids)
            for row in rows:
                self._audit(conn, operator, "删除", object_type, row["id"], row["code"],
                            f"批量删除{object_type}：{row['name']}")

    def list_items(self, active_only: bool = True) -> list[sqlite3.Row]:
        with self.db.connect() as conn:
            sql = "SELECT * FROM md_item"
            if active_only:
                sql += " WHERE active = 1"
            return conn.execute(sql + " ORDER BY code").fetchall()

    def list_locations(self, active_only: bool = True) -> list[sqlite3.Row]:
        with self.db.connect() as conn:
            sql = "SELECT * FROM md_location"
            if active_only:
                sql += " WHERE active = 1"
            return conn.execute(sql + " ORDER BY code").fetchall()

    def list_persons(self, active_only: bool = True) -> list[sqlite3.Row]:
        with self.db.connect() as conn:
            sql = "SELECT * FROM md_person"
            if active_only:
                sql += " WHERE active = 1"
            return conn.execute(sql + " ORDER BY code").fetchall()

    def add_person(self, *, code: str, name: str, position: str,
                   person_type: str, operator: str = "本机管理员") -> int:
        code, name = code.strip().upper(), name.strip()
        if not code or not name:
            raise BusinessError("人员编码和姓名不能为空")
        try:
            with self.db.transaction() as conn:
                person_id = conn.execute(
                    """INSERT INTO md_person(code, name, position, person_type, created_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    (code, name, position.strip(), person_type.strip() or "科室人员", self._now()),
                ).lastrowid
                self._audit(conn, operator, "新增", "人员", person_id, code,
                            f"新增人员：{name}")
                return person_id
        except sqlite3.IntegrityError as exc:
            raise BusinessError(f"人员编码 {code} 已存在") from exc

    def add_location(self, *, code: str, name: str, area: str,
                     operator: str = "本机管理员") -> int:
        code, name = code.strip().upper(), name.strip()
        if not code or not name:
            raise BusinessError("库位编码和名称不能为空")
        try:
            with self.db.transaction() as conn:
                location_id = conn.execute(
                    "INSERT INTO md_location(code, name, area) VALUES (?, ?, ?)",
                    (code, name, area.strip()),
                ).lastrowid
                self._audit(conn, operator, "新增", "库位", location_id, code,
                            f"新增库位：{name}")
                return location_id
        except sqlite3.IntegrityError as exc:
            raise BusinessError(f"库位编码 {code} 已存在") from exc

    def add_item(self, *, code: str, name: str, specification: str, manufacturer: str,
                  category: str, unit: str, safety_stock: str, target_stock: str,
                  warning_days: int, unit_price: str = "", operator: str = "本机管理员") -> int:
        code, name, unit = code.strip().upper(), name.strip(), unit.strip()
        if not code or not name or not unit:
            raise BusinessError("耗材编码、名称和单位不能为空")
        safety = 0 if not safety_stock.strip() else to_milli(safety_stock)
        target = 0 if not target_stock.strip() else to_milli(target_stock)
        price = self._price_to_milli(unit_price)
        if warning_days < 0:
            raise BusinessError("近效期预警天数不能小于 0")
        if target and target < safety:
            raise BusinessError("目标库存不能小于安全库存")
        try:
            with self.db.transaction() as conn:
                cur = conn.execute(
                    """INSERT INTO md_item(code, name, specification, manufacturer, category,
                       unit, unit_price_milli, safety_stock_milli, target_stock_milli, expiry_warning_days, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (code, name, specification.strip(), manufacturer.strip(), category.strip() or "其他",
                     unit, price, safety, target, warning_days, self._now()),
                )
                item_id = cur.lastrowid
                self._audit(conn, operator, "新增", "耗材", item_id, code, f"新增耗材：{name}")
                return item_id
        except sqlite3.IntegrityError as exc:
            raise BusinessError(f"耗材编码 {code} 已存在") from exc

    def update_item(self, *, item_id: int, code: str, name: str, specification: str,
                    manufacturer: str, category: str, unit: str, safety_stock: str,
                    target_stock: str, warning_days: int, unit_price: str, active: bool,
                    operator: str = "本机管理员") -> None:
        code, name, unit = code.strip().upper(), name.strip(), unit.strip()
        if not code or not name or not unit:
            raise BusinessError("耗材编码、名称和单位不能为空")
        safety = 0 if not safety_stock.strip() else to_milli(safety_stock)
        target = 0 if not target_stock.strip() else to_milli(target_stock)
        price = self._price_to_milli(unit_price)
        if target and target < safety:
            raise BusinessError("目标库存不能小于安全库存")
        if warning_days < 0:
            raise BusinessError("近效期预警天数不能小于 0")
        try:
            with self.db.transaction() as conn:
                if not conn.execute("SELECT 1 FROM md_item WHERE id=?", (item_id,)).fetchone():
                    raise BusinessError("耗材不存在")
                conn.execute(
                    """UPDATE md_item SET code=?, name=?, specification=?, manufacturer=?, category=?, unit=?,
                       unit_price_milli=?, safety_stock_milli=?, target_stock_milli=?, expiry_warning_days=?, active=?
                       WHERE id=?""",
                    (code, name, specification.strip(), manufacturer.strip(), category.strip() or "其他", unit,
                     price, safety, target, warning_days, int(active), item_id),
                )
                self._audit(conn, operator, "修改", "耗材", item_id, code, f"修改耗材：{name}")
        except sqlite3.IntegrityError as exc:
            raise BusinessError(f"耗材编码 {code} 已存在") from exc

    def update_person(self, *, person_id: int, code: str, name: str, position: str,
                      person_type: str, active: bool, operator: str = "本机管理员") -> None:
        code, name = code.strip().upper(), name.strip()
        if not code or not name:
            raise BusinessError("人员编码和姓名不能为空")
        try:
            with self.db.transaction() as conn:
                conn.execute("UPDATE md_person SET code=?, name=?, position=?, person_type=?, active=? WHERE id=?",
                             (code, name, position.strip(), person_type.strip() or "科室人员", int(active), person_id))
                if conn.total_changes == 0:
                    raise BusinessError("人员不存在")
                self._audit(conn, operator, "修改", "人员", person_id, code, f"修改人员：{name}")
        except sqlite3.IntegrityError as exc:
            raise BusinessError(f"人员编码 {code} 已存在") from exc

    def update_location(self, *, location_id: int, code: str, name: str, area: str,
                        active: bool, operator: str = "本机管理员") -> None:
        code, name = code.strip().upper(), name.strip()
        if not code or not name:
            raise BusinessError("库位编码和名称不能为空")
        try:
            with self.db.transaction() as conn:
                conn.execute("UPDATE md_location SET code=?, name=?, area=?, active=? WHERE id=?",
                             (code, name, area.strip(), int(active), location_id))
                if conn.total_changes == 0:
                    raise BusinessError("库位不存在")
                self._audit(conn, operator, "修改", "库位", location_id, code, f"修改库位：{name}")
        except sqlite3.IntegrityError as exc:
            raise BusinessError(f"库位编码 {code} 已存在") from exc

    def delete_item(self, item_id: int, operator: str = "本机管理员") -> None:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT code, name FROM md_item WHERE id=?", (item_id,)).fetchone()
            if not row:
                raise BusinessError("耗材不存在")
            if conn.execute("SELECT 1 FROM inv_batch WHERE item_id=? LIMIT 1", (item_id,)).fetchone():
                raise BusinessError("该耗材已有入库或库存记录，不能删除；请改为停用")
            conn.execute("DELETE FROM md_item WHERE id=?", (item_id,))
            self._audit(conn, operator, "删除", "耗材", item_id, row["code"], f"删除耗材：{row['name']}")

    def delete_person(self, person_id: int, operator: str = "本机管理员") -> None:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT code, name FROM md_person WHERE id=?", (person_id,)).fetchone()
            if not row:
                raise BusinessError("人员不存在")
            conn.execute("DELETE FROM md_person WHERE id=?", (person_id,))
            self._audit(conn, operator, "删除", "人员", person_id, row["code"], f"删除人员：{row['name']}")

    def delete_location(self, location_id: int, operator: str = "本机管理员") -> None:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT code, name FROM md_location WHERE id=?", (location_id,)).fetchone()
            if not row:
                raise BusinessError("库位不存在")
            references = (
                conn.execute("SELECT 1 FROM inv_balance WHERE location_id=? LIMIT 1", (location_id,)).fetchone()
                or conn.execute("SELECT 1 FROM biz_inbound WHERE location_id=? LIMIT 1", (location_id,)).fetchone()
                or conn.execute("SELECT 1 FROM biz_issue_allocation WHERE location_id=? LIMIT 1", (location_id,)).fetchone()
            )
            if references:
                raise BusinessError("该库位已有库存或业务记录，不能删除；请改为停用")
            conn.execute("DELETE FROM md_location WHERE id=?", (location_id,))
            self._audit(conn, operator, "删除", "库位", location_id, row["code"], f"删除库位：{row['name']}")

    def set_item_active(self, item_id: int, active: bool, operator: str = "本机管理员") -> None:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT code, name FROM md_item WHERE id=?", (item_id,)).fetchone()
            if not row:
                raise BusinessError("耗材不存在")
            conn.execute("UPDATE md_item SET active=? WHERE id=?", (int(active), item_id))
            action = "启用" if active else "停用"
            self._audit(conn, operator, action, "耗材", item_id, row["code"], f"{action}耗材：{row['name']}")

    def set_person_active(self, person_id: int, active: bool, operator: str = "本机管理员") -> None:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT code, name FROM md_person WHERE id=?", (person_id,)).fetchone()
            if not row:
                raise BusinessError("人员不存在")
            conn.execute("UPDATE md_person SET active=? WHERE id=?", (int(active), person_id))
            action = "启用" if active else "停用"
            self._audit(conn, operator, action, "人员", person_id, row["code"], f"{action}人员：{row['name']}")

    def set_location_active(self, location_id: int, active: bool, operator: str = "本机管理员") -> None:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT code, name FROM md_location WHERE id=?", (location_id,)).fetchone()
            if not row:
                raise BusinessError("库位不存在")
            conn.execute("UPDATE md_location SET active=? WHERE id=?", (int(active), location_id))
            action = "启用" if active else "停用"
            self._audit(conn, operator, action, "库位", location_id, row["code"], f"{action}库位：{row['name']}")

    def post_inbound(self, *, item_id: int, location_id: int, batch_no: str,
                     expiry_date: str, quantity: str, source_no: str = "",
                     operator: str = "本机管理员", note: str = "", posted_at: str = "") -> str:
        batch_no = batch_no.strip()
        if not batch_no:
            raise BusinessError("批号不能为空")
        try:
            expiry = date.fromisoformat(expiry_date)
        except ValueError as exc:
            raise BusinessError("有效期格式应为 YYYY-MM-DD") from exc
        if expiry < date.today():
            raise BusinessError("已过期批次不能办理入库")
        qty = to_milli(quantity)
        now = self._posted_at(posted_at)
        with self.db.transaction() as conn:
            if not conn.execute("SELECT 1 FROM md_item WHERE id=? AND active=1", (item_id,)).fetchone():
                raise BusinessError("所选耗材不存在或已停用")
            if not conn.execute("SELECT 1 FROM md_location WHERE id=? AND active=1", (location_id,)).fetchone():
                raise BusinessError("所选库位不存在或已停用")
            batch = conn.execute(
                "SELECT id FROM inv_batch WHERE item_id=? AND batch_no=? AND expiry_date=?",
                (item_id, batch_no, expiry_date),
            ).fetchone()
            if batch:
                batch_id = batch[0]
            else:
                batch_id = conn.execute(
                    """INSERT INTO inv_batch(item_id, batch_no, expiry_date, first_inbound_at)
                       VALUES (?, ?, ?, ?)""", (item_id, batch_no, expiry_date, now)
                ).lastrowid
            balance = conn.execute(
                "SELECT id, quantity_milli FROM inv_balance WHERE batch_id=? AND location_id=?",
                (batch_id, location_id),
            ).fetchone()
            before = balance["quantity_milli"] if balance else 0
            after = before + qty
            if balance:
                conn.execute(
                    "UPDATE inv_balance SET quantity_milli=?, version=version+1 WHERE id=?",
                    (after, balance["id"]),
                )
            else:
                conn.execute(
                    "INSERT INTO inv_balance(batch_id, location_id, quantity_milli) VALUES (?, ?, ?)",
                    (batch_id, location_id, after),
                )
            document_no = self._next_document_no(conn, "RK", "biz_inbound", now)
            inbound_id = conn.execute(
                """INSERT INTO biz_inbound(document_no, source_no, item_id, batch_id, location_id,
                   quantity_milli, operator, note, posted_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (document_no, source_no.strip(), item_id, batch_id, location_id, qty,
                 operator.strip() or "本机管理员", note.strip(), now),
            ).lastrowid
            conn.execute(
                """INSERT INTO inv_transaction(transaction_type, batch_id, location_id, quantity_milli,
                   before_milli, after_milli, document_type, document_id, document_no, operator, occurred_at)
                   VALUES ('入库', ?, ?, ?, ?, ?, '入库单', ?, ?, ?, ?)""",
                (batch_id, location_id, qty, before, after, inbound_id, document_no, operator, now),
            )
            self._audit(conn, operator, "过账", "入库单", inbound_id, document_no,
                        f"入库 {format_milli(qty)}")
            return document_no

    def post_issue(self, *, item_id: int, quantity: str, recipient: str, position: str,
                   purpose: str, operator: str = "本机管理员", signature: str = "",
                   note: str = "", posted_at: str = "") -> tuple[str, list[dict]]:
        recipient, purpose = recipient.strip(), purpose.strip()
        if not recipient or not purpose:
            raise BusinessError("领用人和用途不能为空")
        qty = to_milli(quantity)
        now = self._posted_at(posted_at)
        today = date.today().isoformat()
        with self.db.transaction() as conn:
            if not conn.execute("SELECT 1 FROM md_item WHERE id=? AND active=1", (item_id,)).fetchone():
                raise BusinessError("所选耗材不存在或已停用")
            candidates = conn.execute(
                """SELECT b.id AS batch_id, b.batch_no, b.expiry_date, b.first_inbound_at,
                          bal.id AS balance_id, bal.location_id, bal.quantity_milli, l.name AS location_name
                   FROM inv_balance bal
                   JOIN inv_batch b ON b.id=bal.batch_id
                   JOIN md_location l ON l.id=bal.location_id
                   WHERE b.item_id=? AND b.expiry_date>=? AND b.quality_status='合格'
                     AND l.active=1
                     AND bal.quantity_milli>0
                   ORDER BY b.expiry_date, b.first_inbound_at, bal.id""",
                (item_id, today),
            ).fetchall()
            available = sum(row["quantity_milli"] for row in candidates)
            if available < qty:
                raise BusinessError(
                    f"可用库存不足：需要 {format_milli(qty)}，当前仅有 {format_milli(available)}"
                )
            document_no = self._next_document_no(conn, "LY", "biz_issue", now)
            issue_id = conn.execute(
                """INSERT INTO biz_issue(document_no, recipient, position, purpose, item_id,
                   requested_milli, issued_milli, operator, signature, note, posted_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (document_no, recipient, position.strip(), purpose, item_id, qty, qty,
                 operator.strip() or "本机管理员", signature.strip() or recipient,
                 note.strip(), now),
            ).lastrowid
            remaining = qty
            allocations: list[dict] = []
            for row in candidates:
                if remaining <= 0:
                    break
                allocated = min(remaining, row["quantity_milli"])
                after = row["quantity_milli"] - allocated
                conn.execute(
                    "UPDATE inv_balance SET quantity_milli=?, version=version+1 WHERE id=?",
                    (after, row["balance_id"]),
                )
                conn.execute(
                    """INSERT INTO biz_issue_allocation(issue_id, batch_id, location_id, quantity_milli)
                       VALUES (?, ?, ?, ?)""",
                    (issue_id, row["batch_id"], row["location_id"], allocated),
                )
                conn.execute(
                    """INSERT INTO inv_transaction(transaction_type, batch_id, location_id, quantity_milli,
                       before_milli, after_milli, document_type, document_id, document_no, operator, occurred_at)
                       VALUES ('领用', ?, ?, ?, ?, ?, '领用单', ?, ?, ?, ?)""",
                    (row["batch_id"], row["location_id"], -allocated, row["quantity_milli"],
                     after, issue_id, document_no, operator, now),
                )
                allocations.append({
                    "batch_no": row["batch_no"], "expiry_date": row["expiry_date"],
                    "location": row["location_name"], "quantity": format_milli(allocated),
                })
                remaining -= allocated
            self._audit(conn, operator, "发放并签认", "领用单", issue_id, document_no,
                        json.dumps({"领用人": recipient, "数量": format_milli(qty)}, ensure_ascii=False))
            return document_no, allocations

    def inventory(self, keyword: str = "") -> list[sqlite3.Row]:
        like = f"%{keyword.strip()}%"
        with self.db.connect() as conn:
            return conn.execute(
                """SELECT i.id item_id, b.id batch_id, l.id location_id, i.code, i.name, i.specification, i.unit, i.safety_stock_milli,
                          b.batch_no, b.expiry_date, l.name AS location_name,
                          bal.quantity_milli,
                          CAST(julianday(b.expiry_date)-julianday(date('now','localtime')) AS INTEGER) days_left
                   FROM inv_balance bal
                   JOIN inv_batch b ON b.id=bal.batch_id
                   JOIN md_item i ON i.id=b.item_id
                   JOIN md_location l ON l.id=bal.location_id
                   WHERE bal.quantity_milli>0 AND (i.code LIKE ? OR i.name LIKE ? OR b.batch_no LIKE ?)
                   ORDER BY i.code, b.expiry_date, l.code""", (like, like, like)
            ).fetchall()

    def stocktake_candidates(self) -> list[sqlite3.Row]:
        """盘点候选必须包含已有库存余额记录，即使余额为零也可录入。"""
        with self.db.connect() as conn:
            return conn.execute(
                """SELECT i.id item_id, b.id batch_id, l.id location_id, i.code, i.name,
                          i.specification, i.unit, b.batch_no, b.expiry_date,
                          l.name location_name, bal.quantity_milli
                   FROM inv_balance bal JOIN inv_batch b ON b.id=bal.batch_id
                   JOIN md_item i ON i.id=b.item_id JOIN md_location l ON l.id=bal.location_id
                   WHERE i.active=1 AND l.active=1
                   ORDER BY i.code, b.expiry_date, l.code"""
            ).fetchall()

    def transactions(self, limit: int = 200) -> list[sqlite3.Row]:
        with self.db.connect() as conn:
            return conn.execute(
                """SELECT t.*, i.code item_code, i.name item_name, i.unit, b.batch_no, l.name location_name
                   FROM inv_transaction t JOIN inv_batch b ON b.id=t.batch_id
                   JOIN md_item i ON i.id=b.item_id JOIN md_location l ON l.id=t.location_id
                   ORDER BY t.id DESC LIMIT ?""", (limit,)
            ).fetchall()

    def transaction_report(self) -> list[sqlite3.Row]:
        """返回全部库存流水，供审计和 Excel 导出使用。"""
        return self.transactions(1_000_000)

    def record_stocktake(self, *, month: str, lines: list[dict], operator: str = "本机管理员",
                         stocktake_date: str = "") -> str:
        """保存盘点快照；差异必须填写原因，并以盘盈/盘亏流水调整库存。"""
        month = self.validate_month(month)
        if not lines:
            raise BusinessError("盘点明细不能为空")
        now = stocktake_date.strip() or datetime.now().isoformat(timespec="seconds")
        with self.db.transaction() as conn:
            no = self._next_document_no(conn, "PD", "biz_stocktake", now)
            stocktake_id = conn.execute(
                "INSERT INTO biz_stocktake(document_no, stocktake_month, stocktake_date, operator, created_at) VALUES(?,?,?,?,?)",
                (no, month, now[:10], operator.strip() or "本机管理员", now),
            ).lastrowid
            for line in lines:
                batch_id, location_id = int(line["batch_id"]), int(line["location_id"])
                actual = to_milli(line["actual"])
                row = conn.execute("""SELECT b.item_id, bal.quantity_milli, i.name
                    FROM inv_balance bal JOIN inv_batch b ON b.id=bal.batch_id JOIN md_item i ON i.id=b.item_id
                    WHERE bal.batch_id=? AND bal.location_id=?""", (batch_id, location_id)).fetchone()
                if not row:
                    raise BusinessError("盘点批次或库位不存在")
                book = row["quantity_milli"]
                diff = actual - book
                reason = str(line.get("reason", "")).strip()
                if diff and not reason:
                    raise BusinessError(f"耗材“{row['name']}”存在差异，必须填写原因")
                dtype = "盘盈" if diff > 0 else "盘亏" if diff < 0 else "无差异"
                conn.execute("""INSERT INTO biz_stocktake_line(stocktake_id,batch_id,location_id,book_milli,actual_milli,
                    difference_milli,difference_type,reason,status) VALUES(?,?,?,?,?,?,?,?,?)""",
                    (stocktake_id, batch_id, location_id, book, actual, diff, dtype, reason, "已盘点"))
                if diff:
                    balance = conn.execute("SELECT id FROM inv_balance WHERE batch_id=? AND location_id=?", (batch_id, location_id)).fetchone()
                    conn.execute("UPDATE inv_balance SET quantity_milli=?, version=version+1 WHERE id=?", (actual, balance["id"]))
                    dno = self._next_document_no(conn, "CY" if diff > 0 else "CK", "biz_discrepancy", now)
                    did = conn.execute("""INSERT INTO biz_discrepancy(document_no,discrepancy_month,discovered_at,item_id,batch_id,location_id,
                        book_milli,actual_milli,difference_milli,difference_type,reason,operator,status,created_at)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (dno,month,now,row["item_id"],batch_id,location_id,book,actual,diff,dtype,reason,operator,"已调整",now)).lastrowid
                    conn.execute("""INSERT INTO inv_transaction(transaction_type,batch_id,location_id,quantity_milli,before_milli,after_milli,
                        document_type,document_id,document_no,operator,occurred_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                        (dtype,batch_id,location_id,diff,book,actual,"盘点调整",did,dno,operator,now))
            self._audit(conn, operator, "完成盘点", "盘点单", stocktake_id, no, f"{month} 盘点 {len(lines)} 条")
            return no

    def audits(self, limit: int = 200) -> list[sqlite3.Row]:
        with self.db.connect() as conn:
            return conn.execute("SELECT * FROM sys_audit_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    @staticmethod
    def validate_month(month: str) -> str:
        try:
            parsed = datetime.strptime(month.strip(), "%Y-%m")
        except ValueError as exc:
            raise BusinessError("月份格式应为 YYYY-MM，例如 2026-07") from exc
        return parsed.strftime("%Y-%m")

    def ledger_report(self, month: str) -> list[sqlite3.Row]:
        month = self.validate_month(month)
        with self.db.connect() as conn:
            return conn.execute(
                """WITH item_month AS (
                       SELECT b.item_id,
                              SUM(CASE WHEN t.transaction_type='入库'
                                            AND substr(t.occurred_at, 1, 7)=?
                                       THEN t.quantity_milli ELSE 0 END) inbound_milli,
                              SUM(CASE WHEN t.transaction_type='领用'
                                            AND substr(t.occurred_at, 1, 7)=?
                                       THEN -t.quantity_milli ELSE 0 END) issued_milli,
                              SUM(CASE WHEN t.occurred_at < date(? || '-01', '+1 month')
                                       THEN t.quantity_milli ELSE 0 END) closing_milli
                       FROM inv_transaction t
                       JOIN inv_batch b ON b.id=t.batch_id
                       GROUP BY b.item_id
                   )
                   SELECT ? || '-01T00:00:00' occurred_at, '月度汇总' transaction_type,
                          COALESCE(inbound_milli, 0) quantity_milli,
                          COALESCE(closing_milli, 0) after_milli,
                          '' document_no, '' operator, i.name item_name, i.specification,
                          i.manufacturer, i.unit, i.unit_price_milli,
                          '汇总' batch_no, NULL expiry_date,
                          '全部库位' location_name, '' person, '' purpose,
                          '本月入库、领用与期末库存汇总' note,
                          COALESCE(inbound_milli, 0) inbound_milli,
                          COALESCE(issued_milli, 0) issued_milli,
                          COALESCE(closing_milli, 0) closing_milli
                   FROM md_item i LEFT JOIN item_month m ON m.item_id=i.id
                   ORDER BY i.code""", (month, month, month, month)
            ).fetchall()

    def issue_report(self, month: str) -> list[sqlite3.Row]:
        month = self.validate_month(month)
        with self.db.connect() as conn:
            return conn.execute(
                """SELECT issue.posted_at, issue.document_no, issue.recipient, issue.purpose,
                          issue.operator, issue.signature, issue.note, allocation.quantity_milli,
                          i.name item_name, i.specification, i.unit,
                          b.batch_no, b.expiry_date, l.name location_name
                   FROM biz_issue issue
                   JOIN biz_issue_allocation allocation ON allocation.issue_id=issue.id
                   JOIN inv_batch b ON b.id=allocation.batch_id
                   JOIN md_item i ON i.id=b.item_id
                   JOIN md_location l ON l.id=allocation.location_id
                   WHERE substr(issue.posted_at, 1, 7)=?
                   ORDER BY issue.posted_at, issue.id, allocation.id""", (month,)
            ).fetchall()

    def monthly_amount_summary(self, month: str) -> dict[str, int]:
        month = self.validate_month(month)
        with self.db.connect() as conn:
            row = conn.execute(
                """SELECT
                       COALESCE(SUM(CASE WHEN t.transaction_type='入库'
                                              THEN t.quantity_milli * i.unit_price_milli ELSE 0 END), 0)
                           inbound_amount_micro,
                       COALESCE(SUM(CASE WHEN t.transaction_type='领用'
                                              THEN -t.quantity_milli * i.unit_price_milli ELSE 0 END), 0)
                           issued_amount_micro
                   FROM inv_transaction t
                   JOIN inv_batch b ON b.id=t.batch_id
                   JOIN md_item i ON i.id=b.item_id
                   WHERE substr(t.occurred_at, 1, 7)=?""", (month,)
            ).fetchone()
            return {
                "inbound_amount_micro": row["inbound_amount_micro"],
                "issued_amount_micro": row["issued_amount_micro"],
            }

    def stocktake_report(self, month: str) -> list[sqlite3.Row]:
        month = self.validate_month(month)
        with self.db.connect() as conn:
            saved = conn.execute(
                """SELECT i.name item_name, i.specification, i.unit, b.batch_no, b.expiry_date,
                          l.name location_name, line.book_milli, line.actual_milli,
                          line.difference_milli, line.difference_type, line.reason,
                          line.handling, line.status
                   FROM biz_stocktake st
                   JOIN biz_stocktake_line line ON line.stocktake_id=st.id
                   JOIN inv_batch b ON b.id=line.batch_id
                   JOIN md_item i ON i.id=b.item_id
                   JOIN md_location l ON l.id=line.location_id
                   WHERE st.stocktake_month=? ORDER BY i.code, b.expiry_date, l.code""", (month,)
            ).fetchall()
            if saved:
                return saved
            if month != date.today().strftime("%Y-%m"):
                raise BusinessError("该月份没有已保存的盘点快照，不能用当前库存补打历史盘点表")
            return conn.execute(
                """SELECT i.name item_name, i.specification, i.unit, b.batch_no, b.expiry_date,
                          l.name location_name, bal.quantity_milli book_milli,
                          NULL actual_milli, NULL difference_milli, '' difference_type,
                          '' reason, '' handling, '待盘点' status
                   FROM inv_balance bal
                   JOIN inv_batch b ON b.id=bal.batch_id
                   JOIN md_item i ON i.id=b.item_id
                   JOIN md_location l ON l.id=bal.location_id
                   WHERE bal.quantity_milli>0
                   ORDER BY i.code, b.expiry_date, l.code"""
            ).fetchall()

    def discrepancy_report(self, month: str) -> list[sqlite3.Row]:
        month = self.validate_month(month)
        with self.db.connect() as conn:
            return conn.execute(
                """SELECT d.*, i.name item_name, i.specification, i.unit,
                          b.batch_no, b.expiry_date, l.name location_name
                   FROM biz_discrepancy d
                   JOIN md_item i ON i.id=d.item_id
                   JOIN inv_batch b ON b.id=d.batch_id
                   JOIN md_location l ON l.id=d.location_id
                   WHERE d.discrepancy_month=? ORDER BY d.discovered_at, d.id""", (month,)
            ).fetchall()

    def record_export(self, report_name: str, month: str, operator: str, path: Path) -> None:
        with self.db.transaction() as conn:
            self._audit(conn, operator or "本机管理员", "导出", "报表", None,
                        month, f"{report_name}：{path}")

    def inbound_statistics(self, month: str) -> dict:
        month = self.validate_month(month)
        with self.db.connect() as conn:
            row = conn.execute(
                """SELECT COUNT(*) document_count, COUNT(DISTINCT item_id) item_count,
                          COUNT(DISTINCT batch_id) batch_count,
                          COUNT(DISTINCT operator) operator_count
                   FROM biz_inbound WHERE substr(posted_at, 1, 7)=?""", (month,)
            ).fetchone()
        return dict(row)

    def issue_statistics(self, month: str) -> dict:
        month = self.validate_month(month)
        with self.db.connect() as conn:
            row = conn.execute(
                """SELECT COUNT(DISTINCT issue.id) document_count,
                          COUNT(allocation.id) allocation_count,
                          COUNT(DISTINCT issue.item_id) item_count,
                          COUNT(DISTINCT issue.recipient) recipient_count
                   FROM biz_issue issue
                   LEFT JOIN biz_issue_allocation allocation ON allocation.issue_id=issue.id
                   WHERE substr(issue.posted_at, 1, 7)=?""", (month,)
            ).fetchone()
        return dict(row)

    def inventory_statistics(self) -> dict:
        today = date.today()
        with self.db.connect() as conn:
            row = conn.execute(
                """SELECT COUNT(DISTINCT b.item_id) item_count,
                          COUNT(DISTINCT b.id || '-' || bal.location_id) batch_count,
                          COUNT(DISTINCT bal.location_id) location_count,
                          SUM(CASE WHEN b.expiry_date BETWEEN ?
                                   AND date(?, '+' || i.expiry_warning_days || ' days')
                                   THEN 1 ELSE 0 END) expiring_count
                   FROM inv_balance bal
                   JOIN inv_batch b ON b.id=bal.batch_id
                   JOIN md_item i ON i.id=b.item_id
                   WHERE bal.quantity_milli>0""", (today.isoformat(), today.isoformat())
            ).fetchone()
        result = dict(row)
        result["expiring_count"] = result["expiring_count"] or 0
        return result

    def stocktake_statistics(self, month: str) -> dict:
        month = self.validate_month(month)
        with self.db.connect() as conn:
            inventory_count = conn.execute(
                "SELECT COUNT(*) FROM inv_balance WHERE quantity_milli>0"
            ).fetchone()[0]
            row = conn.execute(
                """SELECT COUNT(*) discrepancy_count,
                          SUM(CASE WHEN difference_type='盘盈' THEN 1 ELSE 0 END) surplus_count,
                          SUM(CASE WHEN difference_type='盘亏' THEN 1 ELSE 0 END) shortage_count,
                          SUM(CASE WHEN status NOT IN ('已关闭','已复核','无需处理') THEN 1 ELSE 0 END) pending_count
                   FROM biz_discrepancy WHERE discrepancy_month=?""", (month,)
            ).fetchone()
        result = dict(row)
        return {
            "inventory_count": inventory_count,
            "discrepancy_count": result["discrepancy_count"] or 0,
            "surplus_count": result["surplus_count"] or 0,
            "shortage_count": result["shortage_count"] or 0,
            "pending_count": result["pending_count"] or 0,
        }

    def dashboard(self) -> dict:
        today = date.today()
        with self.db.connect() as conn:
            item_count = conn.execute(
                "SELECT COUNT(DISTINCT b.item_id) FROM inv_balance bal JOIN inv_batch b ON b.id=bal.batch_id WHERE bal.quantity_milli>0"
            ).fetchone()[0]
            batch_count = conn.execute("SELECT COUNT(*) FROM inv_balance WHERE quantity_milli>0").fetchone()[0]
            expiring = conn.execute(
                """SELECT COUNT(*)
                   FROM inv_balance bal
                   JOIN inv_batch b ON b.id=bal.batch_id
                   JOIN md_item i ON i.id=b.item_id
                   WHERE bal.quantity_milli>0
                     AND b.expiry_date BETWEEN ?
                         AND date(?, '+' || i.expiry_warning_days || ' days')""",
                (today.isoformat(), today.isoformat()),
            ).fetchone()[0]
            expired = conn.execute(
                """SELECT COUNT(*) FROM inv_balance bal JOIN inv_batch b ON b.id=bal.batch_id
                   WHERE bal.quantity_milli>0 AND b.expiry_date<?""", (today.isoformat(),)
            ).fetchone()[0]
            low_stock = conn.execute(
                """SELECT COUNT(*) FROM (
                   SELECT i.id FROM md_item i LEFT JOIN inv_batch b ON b.item_id=i.id
                   LEFT JOIN inv_balance bal ON bal.batch_id=b.id
                   WHERE i.active=1 AND i.safety_stock_milli>0
                   GROUP BY i.id HAVING COALESCE(SUM(bal.quantity_milli),0)<i.safety_stock_milli)"""
            ).fetchone()[0]
        return {"item_count": item_count, "batch_count": batch_count, "expiring": expiring,
                "expired": expired, "low_stock": low_stock}

    def backup(self, destination: Path) -> Path:
        destination.parent.mkdir(parents=True, exist_ok=True)
        source = self.db.connect()
        target = sqlite3.connect(destination)
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
        return destination
