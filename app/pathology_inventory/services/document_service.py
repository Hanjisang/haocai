from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
import json

from ..database import format_milli, to_milli
from ..service import BusinessError, InventoryService


def _price_milli(value: object) -> int:
    text = str(value or "").strip()
    if not text:
        return 0
    try:
        number = Decimal(text)
    except InvalidOperation as exc:
        raise BusinessError("单价必须是数字") from exc
    if number < 0 or number.as_tuple().exponent < -3:
        raise BusinessError("单价不能小于 0，且最多保留 3 位小数")
    return int(number * 1000)


class DocumentService:
    """Atomic multi-line inbound and issue documents.

    New additive Schema 7 tables are used; legacy single-line tables and APIs
    remain untouched for historical queries and compatibility.
    """

    def __init__(self, facade: InventoryService):
        self.facade = facade
        self.db = facade.db

    def save_draft(self, key: str, value: dict) -> None:
        with self.db.transaction() as conn:
            conn.execute("""INSERT INTO sys_setting(key,value,updated_at) VALUES(?,?,?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at""",
                (f"draft.{key}",json.dumps(value,ensure_ascii=False),self.facade._now()))

    def load_draft(self, key: str) -> dict | None:
        with self.db.connect() as conn:
            row=conn.execute("SELECT value FROM sys_setting WHERE key=?",(f"draft.{key}",)).fetchone()
        return json.loads(row[0]) if row else None

    def clear_draft(self, key: str) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM sys_setting WHERE key=?",(f"draft.{key}",))

    def inbound_details(self, document_no: str):
        with self.db.connect() as conn:
            return conn.execute("""SELECT d.id,d.line_no,i.code,i.name,b.batch_no,b.expiry_date,l.name location_name,
                d.quantity_milli,d.reversed_milli,d.unit_price_milli,d.amount_micro,d.note
                FROM biz_inbound_order o JOIN biz_inbound_order_detail d ON d.order_id=o.id
                JOIN md_item i ON i.id=d.item_id JOIN inv_batch b ON b.id=d.batch_id
                JOIN md_location l ON l.id=d.location_id WHERE o.document_no=? ORDER BY d.line_no""",(document_no,)).fetchall()

    def issue_allocations(self, document_no: str):
        with self.db.connect() as conn:
            return conn.execute("""SELECT a.id allocation_id,d.id detail_id,d.line_no,i.code,i.name,b.batch_no,b.expiry_date,
                l.name location_name,a.quantity_milli,a.returned_milli
                FROM biz_issue_order o JOIN biz_issue_order_detail d ON d.order_id=o.id
                JOIN md_item i ON i.id=d.item_id JOIN biz_issue_order_allocation a ON a.detail_id=d.id
                JOIN inv_batch b ON b.id=a.batch_id JOIN md_location l ON l.id=a.location_id
                WHERE o.document_no=? ORDER BY d.line_no,a.id""",(document_no,)).fetchall()

    def post_inbound(self, *, inbound_date: str, source_no: str, inspector: str,
                     note: str, details: list[dict], operator: str = "本机管理员") -> str:
        inspector = inspector.strip()
        if not inspector:
            raise BusinessError("验收人不能为空")
        if not details:
            raise BusinessError("入库明细不能为空")
        posted_at = self.facade._posted_at(inbound_date)
        normalized: list[dict] = []
        duplicate_keys: set[tuple[int, str, str, int]] = set()
        errors: list[str] = []
        for index, detail in enumerate(details, 1):
            try:
                item_id = int(detail["item_id"])
                location_id = int(detail["location_id"])
                batch_no = str(detail.get("batch_no", "")).strip()
                expiry_date = str(detail.get("expiry_date", "")).strip()
                if not batch_no:
                    raise BusinessError("批号不能为空")
                expiry = date.fromisoformat(expiry_date)
                if expiry < date.today():
                    raise BusinessError("已过期批次不能办理入库")
                quantity = to_milli(detail.get("quantity", ""))
                price = _price_milli(detail.get("unit_price", ""))
                key = (item_id, batch_no, expiry_date, location_id)
                if key in duplicate_keys:
                    raise BusinessError("与本单已有明细的耗材、批号、有效期和库位完全相同，请合并数量")
                duplicate_keys.add(key)
                normalized.append({"item_id": item_id, "location_id": location_id,
                    "batch_no": batch_no, "expiry_date": expiry_date, "quantity": quantity,
                    "price": price, "amount": quantity * price,
                    "note": str(detail.get("note", "")).strip()})
            except (KeyError, TypeError, ValueError, BusinessError) as exc:
                errors.append(f"第 {index} 条：{exc}")
        if errors:
            raise BusinessError("\n".join(errors))

        with self.db.transaction() as conn:
            item_ids = {row["item_id"] for row in normalized}
            location_ids = {row["location_id"] for row in normalized}
            active_items = {row[0] for row in conn.execute(
                f"SELECT id FROM md_item WHERE active=1 AND id IN ({','.join('?' for _ in item_ids)})", tuple(item_ids))}
            active_locations = {row[0] for row in conn.execute(
                f"SELECT id FROM md_location WHERE active=1 AND id IN ({','.join('?' for _ in location_ids)})", tuple(location_ids))}
            for index, row in enumerate(normalized, 1):
                if row["item_id"] not in active_items:
                    raise BusinessError(f"第 {index} 条：耗材不存在或已停用")
                if row["location_id"] not in active_locations:
                    raise BusinessError(f"第 {index} 条：库位不存在或已停用")

            document_no = self.facade._next_document_no(conn, "RK", "biz_inbound_order", posted_at)
            order_id = conn.execute("""INSERT INTO biz_inbound_order
                (document_no,inbound_date,source_no,inspector,operator,note,created_at)
                VALUES(?,?,?,?,?,?,?)""", (document_no, posted_at, source_no.strip(), inspector,
                operator.strip() or "本机管理员", note.strip(), posted_at)).lastrowid
            for line_no, row in enumerate(normalized, 1):
                batch = conn.execute("SELECT id FROM inv_batch WHERE item_id=? AND batch_no=? AND expiry_date=?",
                    (row["item_id"], row["batch_no"], row["expiry_date"])).fetchone()
                batch_id = batch[0] if batch else conn.execute(
                    "INSERT INTO inv_batch(item_id,batch_no,expiry_date,first_inbound_at) VALUES(?,?,?,?)",
                    (row["item_id"], row["batch_no"], row["expiry_date"], posted_at)).lastrowid
                balance = conn.execute("SELECT id,quantity_milli FROM inv_balance WHERE batch_id=? AND location_id=?",
                    (batch_id, row["location_id"])).fetchone()
                before = balance["quantity_milli"] if balance else 0
                after = before + row["quantity"]
                if balance:
                    conn.execute("UPDATE inv_balance SET quantity_milli=?,version=version+1 WHERE id=?", (after, balance["id"]))
                else:
                    conn.execute("INSERT INTO inv_balance(batch_id,location_id,quantity_milli) VALUES(?,?,?)",
                                 (batch_id, row["location_id"], after))
                detail_id = conn.execute("""INSERT INTO biz_inbound_order_detail
                    (order_id,line_no,item_id,batch_id,location_id,quantity_milli,unit_price_milli,amount_micro,note)
                    VALUES(?,?,?,?,?,?,?,?,?)""", (order_id, line_no, row["item_id"], batch_id, row["location_id"],
                    row["quantity"], row["price"], row["amount"], row["note"])).lastrowid
                conn.execute("""INSERT INTO inv_transaction(transaction_type,batch_id,location_id,quantity_milli,
                    before_milli,after_milli,document_type,document_id,document_no,operator,reason,occurred_at)
                    VALUES('入库',?,?,?,?,?,'多明细入库单',?,?,?,?,?)""",
                    (batch_id,row["location_id"],row["quantity"],before,after,detail_id,document_no,
                     operator.strip() or "本机管理员",row["note"],posted_at))
            self.facade._audit(conn, operator, "确认入库", "多明细入库单", order_id, document_no,
                               f"共 {len(normalized)} 条明细")
            return document_no

    def reverse_inbound(self, *, document_no: str, reason: str,
                        detail_quantities: dict[int, str] | None = None,
                        operator: str = "本机管理员") -> str:
        reason = reason.strip()
        if not reason:
            raise BusinessError("冲销原因不能为空")
        now = self.facade._now()
        with self.db.transaction() as conn:
            order = conn.execute("SELECT * FROM biz_inbound_order WHERE document_no=?", (document_no.strip(),)).fetchone()
            if not order:
                raise BusinessError("多明细入库单不存在")
            details = conn.execute("SELECT * FROM biz_inbound_order_detail WHERE order_id=? ORDER BY line_no", (order["id"],)).fetchall()
            selected: list[tuple[object, int]] = []
            for row in details:
                remaining = row["quantity_milli"] - row["reversed_milli"]
                if detail_quantities is None:
                    quantity = remaining
                elif row["id"] in detail_quantities:
                    quantity = to_milli(detail_quantities[row["id"]])
                else:
                    continue
                if quantity > remaining:
                    raise BusinessError(f"第 {row['line_no']} 条冲销数量超过尚可冲销数量 {format_milli(remaining)}")
                balance = conn.execute("SELECT id,quantity_milli FROM inv_balance WHERE batch_id=? AND location_id=?",
                    (row["batch_id"], row["location_id"])).fetchone()
                available = balance["quantity_milli"] if balance else 0
                if quantity > available:
                    raise BusinessError(f"第 {row['line_no']} 条当前可用库存 {format_milli(available)}，不能冲销 {format_milli(quantity)}")
                selected.append((row, quantity))
            if not selected:
                raise BusinessError("没有可冲销的入库明细")
            reversal_no = self.facade._next_document_no(conn, "RKCX", "biz_inbound_order_reversal", now)
            for row, quantity in selected:
                balance = conn.execute("SELECT id,quantity_milli FROM inv_balance WHERE batch_id=? AND location_id=?",
                    (row["batch_id"],row["location_id"])).fetchone()
                before, after = balance["quantity_milli"], balance["quantity_milli"] - quantity
                conn.execute("UPDATE inv_balance SET quantity_milli=?,version=version+1 WHERE id=?", (after,balance["id"]))
                reversal_id = conn.execute("""INSERT INTO biz_inbound_order_reversal
                    (document_no,order_id,detail_id,quantity_milli,reason,operator,reversed_at)
                    VALUES(?,?,?,?,?,?,?)""", (f"{reversal_no}-{row['line_no']:02d}",order["id"],row["id"],quantity,
                    reason,operator.strip() or "本机管理员",now)).lastrowid
                conn.execute("UPDATE biz_inbound_order_detail SET reversed_milli=reversed_milli+? WHERE id=?", (quantity,row["id"]))
                conn.execute("""INSERT INTO inv_transaction(transaction_type,batch_id,location_id,quantity_milli,
                    before_milli,after_milli,document_type,document_id,document_no,operator,reason,occurred_at)
                    VALUES('入库冲销',?,?,?,?,?,'多明细入库冲销',?,?,?,?,?)""",
                    (row["batch_id"],row["location_id"],-quantity,before,after,reversal_id,reversal_no,operator,reason,now))
            remaining_count = conn.execute("SELECT COUNT(*) FROM biz_inbound_order_detail WHERE order_id=? AND reversed_milli<quantity_milli", (order["id"],)).fetchone()[0]
            conn.execute("UPDATE biz_inbound_order SET status=? WHERE id=?", ("已冲销" if not remaining_count else "部分冲销",order["id"]))
            self.facade._audit(conn,operator,"入库冲销","多明细入库单",order["id"],document_no,reason)
            return reversal_no

    def post_issue(self, *, issue_date: str, recipient: str, purpose: str, note: str,
                   details: list[dict], operator: str = "本机管理员") -> tuple[str, list[dict]]:
        recipient, purpose = recipient.strip(), purpose.strip()
        if not recipient or not purpose:
            raise BusinessError("领用人和用途不能为空")
        if not details:
            raise BusinessError("领用明细不能为空")
        posted_at = self.facade._posted_at(issue_date)
        requested: list[dict] = []
        seen: set[int] = set()
        errors: list[str] = []
        for index, detail in enumerate(details, 1):
            try:
                item_id = int(detail["item_id"])
                if item_id in seen:
                    raise BusinessError("同一耗材请合并为一条明细")
                seen.add(item_id)
                requested.append({"item_id": item_id,"quantity": to_milli(detail.get("quantity", "")),
                                  "note": str(detail.get("note", "")).strip()})
            except (KeyError,TypeError,ValueError,BusinessError) as exc:
                errors.append(f"第 {index} 条：{exc}")
        if errors:
            raise BusinessError("\n".join(errors))
        today = date.today().isoformat()
        with self.db.transaction() as conn:
            plans: list[tuple[dict,list]] = []
            shortages: list[str] = []
            for row in requested:
                item = conn.execute("SELECT name FROM md_item WHERE id=? AND active=1", (row["item_id"],)).fetchone()
                if not item:
                    shortages.append(f"耗材 ID {row['item_id']} 不存在或已停用")
                    continue
                candidates = conn.execute("""SELECT b.id batch_id,b.batch_no,b.expiry_date,b.first_inbound_at,
                    bal.id balance_id,bal.location_id,bal.quantity_milli,l.name location_name
                    FROM inv_balance bal JOIN inv_batch b ON b.id=bal.batch_id JOIN md_location l ON l.id=bal.location_id
                    WHERE b.item_id=? AND b.expiry_date>=? AND b.quality_status='合格' AND l.active=1 AND bal.quantity_milli>0
                    ORDER BY b.expiry_date,b.first_inbound_at,bal.id""", (row["item_id"],today)).fetchall()
                available = sum(x["quantity_milli"] for x in candidates)
                if available < row["quantity"]:
                    shortages.append(f"{item['name']}：可用 {format_milli(available)}，申请 {format_milli(row['quantity'])}，缺少 {format_milli(row['quantity']-available)}")
                plans.append((row,candidates))
            if shortages:
                raise BusinessError("库存预检查未通过：\n" + "\n".join(shortages))
            document_no = self.facade._next_document_no(conn,"LY","biz_issue_order",posted_at)
            order_id = conn.execute("""INSERT INTO biz_issue_order(document_no,issue_date,recipient,purpose,operator,note,created_at)
                VALUES(?,?,?,?,?,?,?)""", (document_no,posted_at,recipient,purpose,operator.strip() or "本机管理员",note.strip(),posted_at)).lastrowid
            output: list[dict] = []
            for line_no,(row,candidates) in enumerate(plans,1):
                detail_id = conn.execute("""INSERT INTO biz_issue_order_detail(order_id,line_no,item_id,requested_milli,issued_milli,note)
                    VALUES(?,?,?,?,?,?)""", (order_id,line_no,row["item_id"],row["quantity"],row["quantity"],row["note"])).lastrowid
                remaining = row["quantity"]
                for candidate in candidates:
                    if remaining <= 0: break
                    quantity = min(remaining,candidate["quantity_milli"])
                    after = candidate["quantity_milli"] - quantity
                    conn.execute("UPDATE inv_balance SET quantity_milli=?,version=version+1 WHERE id=?", (after,candidate["balance_id"]))
                    allocation_id = conn.execute("""INSERT INTO biz_issue_order_allocation(detail_id,batch_id,location_id,quantity_milli)
                        VALUES(?,?,?,?)""", (detail_id,candidate["batch_id"],candidate["location_id"],quantity)).lastrowid
                    conn.execute("""INSERT INTO inv_transaction(transaction_type,batch_id,location_id,quantity_milli,before_milli,
                        after_milli,document_type,document_id,document_no,operator,reason,occurred_at)
                        VALUES('领用',?,?,?,?,?,'多明细领用单',?,?,?,?,?)""", (candidate["batch_id"],candidate["location_id"],-quantity,
                        candidate["quantity_milli"],after,allocation_id,document_no,operator,row["note"],posted_at))
                    output.append({"detail_id":detail_id,"allocation_id":allocation_id,"item_id":row["item_id"],
                        "batch_no":candidate["batch_no"],"expiry_date":candidate["expiry_date"],
                        "location":candidate["location_name"],"quantity":format_milli(quantity)})
                    remaining -= quantity
            self.facade._audit(conn,operator,"确认领用","多明细领用单",order_id,document_no,f"共 {len(requested)} 条明细")
            return document_no,output

    def return_issue(self, *, document_no: str, reason: str,
                     allocation_quantities: dict[int, str] | None = None,
                     operator: str = "本机管理员") -> list[str]:
        reason = reason.strip()
        if not reason:
            raise BusinessError("退回原因不能为空")
        now = self.facade._now()
        with self.db.transaction() as conn:
            order = conn.execute("SELECT * FROM biz_issue_order WHERE document_no=?",(document_no.strip(),)).fetchone()
            if not order:
                raise BusinessError("多明细领用单不存在")
            allocations = conn.execute("""SELECT a.*,d.order_id,d.line_no FROM biz_issue_order_allocation a
                JOIN biz_issue_order_detail d ON d.id=a.detail_id WHERE d.order_id=? ORDER BY d.line_no,a.id""",(order["id"],)).fetchall()
            selected: list[tuple[object,int]] = []
            for row in allocations:
                remaining = row["quantity_milli"] - row["returned_milli"]
                if allocation_quantities is None:
                    quantity = remaining
                elif row["id"] in allocation_quantities:
                    quantity = to_milli(allocation_quantities[row["id"]])
                else:
                    continue
                if quantity > remaining:
                    raise BusinessError(f"分配批次 {row['id']} 最多可退回 {format_milli(remaining)}")
                selected.append((row,quantity))
            if not selected:
                raise BusinessError("没有可退回的批次")
            base_no = self.facade._next_document_no(conn,"LYTH","biz_issue_order_return",now)
            numbers: list[str] = []
            for index,(row,quantity) in enumerate(selected,1):
                number = f"{base_no}-{index:02d}"
                balance = conn.execute("SELECT id,quantity_milli FROM inv_balance WHERE batch_id=? AND location_id=?",
                    (row["batch_id"],row["location_id"])).fetchone()
                before,after = balance["quantity_milli"],balance["quantity_milli"]+quantity
                conn.execute("UPDATE inv_balance SET quantity_milli=?,version=version+1 WHERE id=?",(after,balance["id"]))
                return_id = conn.execute("""INSERT INTO biz_issue_order_return(document_no,order_id,detail_id,allocation_id,
                    quantity_milli,reason,operator,returned_at) VALUES(?,?,?,?,?,?,?,?)""",
                    (number,order["id"],row["detail_id"],row["id"],quantity,reason,operator.strip() or "本机管理员",now)).lastrowid
                conn.execute("UPDATE biz_issue_order_allocation SET returned_milli=returned_milli+? WHERE id=?",(quantity,row["id"]))
                conn.execute("""INSERT INTO inv_transaction(transaction_type,batch_id,location_id,quantity_milli,before_milli,
                    after_milli,document_type,document_id,document_no,operator,reason,occurred_at)
                    VALUES('领用退回',?,?,?,?,?,'多明细领用退回',?,?,?,?,?)""",
                    (row["batch_id"],row["location_id"],quantity,before,after,return_id,base_no,operator,reason,now))
                numbers.append(number)
            remaining_count = conn.execute("""SELECT COUNT(*) FROM biz_issue_order_allocation a JOIN biz_issue_order_detail d ON d.id=a.detail_id
                WHERE d.order_id=? AND a.returned_milli<a.quantity_milli""",(order["id"],)).fetchone()[0]
            conn.execute("UPDATE biz_issue_order SET status=? WHERE id=?",("已退回" if not remaining_count else "部分退回",order["id"]))
            self.facade._audit(conn,operator,"领用退回","多明细领用单",order["id"],document_no,reason)
            return numbers
