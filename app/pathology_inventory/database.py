from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Iterator


SCHEMA_VERSION = 8


class Database:
    def __init__(self, path: Path):
        self.path = path

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = FULL")
        return conn

    def health_check(self) -> dict[str, object]:
        with self.connect() as conn:
            return {
                "integrity": conn.execute("PRAGMA integrity_check").fetchone()[0],
                "foreign_keys": conn.execute("PRAGMA foreign_key_check").fetchall(),
                "schema_version": conn.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()[0],
            }

    def backup_to(self, destination: Path) -> Path:
        destination.parent.mkdir(parents=True, exist_ok=True)
        source = self.connect()
        target = sqlite3.connect(destination)
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
        return destination

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self) -> None:
        with self.transaction() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS app_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sys_setting (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS md_item (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    specification TEXT NOT NULL DEFAULT '',
                    manufacturer TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT '其他',
                    unit TEXT NOT NULL,
                    unit_price_milli INTEGER NOT NULL DEFAULT 0,
                    safety_stock_milli INTEGER NOT NULL DEFAULT 0,
                    target_stock_milli INTEGER NOT NULL DEFAULT 0,
                    expiry_warning_days INTEGER NOT NULL DEFAULT 90,
                    default_location_id INTEGER REFERENCES md_location(id),
                    remark TEXT NOT NULL DEFAULT '',
                    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS md_location (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    area TEXT NOT NULL DEFAULT '',
                    remark TEXT NOT NULL DEFAULT '',
                    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1))
                );

                CREATE TABLE IF NOT EXISTS md_person (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    position TEXT NOT NULL DEFAULT '',
                    person_type TEXT NOT NULL DEFAULT '科室人员',
                    remark TEXT NOT NULL DEFAULT '',
                    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS md_item_category (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL UNIQUE,
                    sort_no INTEGER NOT NULL DEFAULT 0,
                    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
                    remark TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS inv_batch (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    item_id INTEGER NOT NULL REFERENCES md_item(id),
                    batch_no TEXT NOT NULL,
                    expiry_date TEXT NOT NULL,
                    first_inbound_at TEXT NOT NULL,
                    quality_status TEXT NOT NULL DEFAULT '合格',
                    UNIQUE(item_id, batch_no, expiry_date)
                );

                CREATE TABLE IF NOT EXISTS inv_balance (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    batch_id INTEGER NOT NULL REFERENCES inv_batch(id),
                    location_id INTEGER NOT NULL REFERENCES md_location(id),
                    quantity_milli INTEGER NOT NULL DEFAULT 0 CHECK(quantity_milli >= 0),
                    version INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(batch_id, location_id)
                );

                CREATE TABLE IF NOT EXISTS biz_inbound (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    document_no TEXT NOT NULL UNIQUE,
                    source_no TEXT NOT NULL DEFAULT '',
                    item_id INTEGER NOT NULL REFERENCES md_item(id),
                    batch_id INTEGER NOT NULL REFERENCES inv_batch(id),
                    location_id INTEGER NOT NULL REFERENCES md_location(id),
                    quantity_milli INTEGER NOT NULL CHECK(quantity_milli > 0),
                    operator TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    posted_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT '已过账'
                );

                CREATE TABLE IF NOT EXISTS biz_issue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    document_no TEXT NOT NULL UNIQUE,
                    recipient TEXT NOT NULL,
                    position TEXT NOT NULL DEFAULT '',
                    purpose TEXT NOT NULL,
                    item_id INTEGER NOT NULL REFERENCES md_item(id),
                    requested_milli INTEGER NOT NULL CHECK(requested_milli > 0),
                    issued_milli INTEGER NOT NULL CHECK(issued_milli > 0),
                    operator TEXT NOT NULL,
                    signature TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    posted_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT '已完成'
                );

                CREATE TABLE IF NOT EXISTS biz_inbound_reversal (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    document_no TEXT NOT NULL UNIQUE,
                    inbound_id INTEGER NOT NULL REFERENCES biz_inbound(id),
                    reason TEXT NOT NULL,
                    operator TEXT NOT NULL,
                    reversed_at TEXT NOT NULL,
                    UNIQUE(inbound_id)
                );

                CREATE TABLE IF NOT EXISTS biz_inbound_order (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    document_no TEXT NOT NULL UNIQUE,
                    inbound_date TEXT NOT NULL,
                    source_no TEXT NOT NULL DEFAULT '',
                    inspector TEXT NOT NULL,
                    operator TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT '已确认',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS biz_inbound_order_detail (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    order_id INTEGER NOT NULL REFERENCES biz_inbound_order(id),
                    line_no INTEGER NOT NULL,
                    item_id INTEGER NOT NULL REFERENCES md_item(id),
                    batch_id INTEGER NOT NULL REFERENCES inv_batch(id),
                    location_id INTEGER NOT NULL REFERENCES md_location(id),
                    quantity_milli INTEGER NOT NULL CHECK(quantity_milli > 0),
                    unit_price_milli INTEGER NOT NULL DEFAULT 0 CHECK(unit_price_milli >= 0),
                    amount_micro INTEGER NOT NULL DEFAULT 0 CHECK(amount_micro >= 0),
                    reversed_milli INTEGER NOT NULL DEFAULT 0 CHECK(reversed_milli >= 0 AND reversed_milli <= quantity_milli),
                    note TEXT NOT NULL DEFAULT '',
                    UNIQUE(order_id, line_no),
                    UNIQUE(order_id, item_id, batch_id, location_id)
                );

                CREATE TABLE IF NOT EXISTS biz_inbound_order_reversal (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    document_no TEXT NOT NULL UNIQUE,
                    order_id INTEGER NOT NULL REFERENCES biz_inbound_order(id),
                    detail_id INTEGER NOT NULL REFERENCES biz_inbound_order_detail(id),
                    quantity_milli INTEGER NOT NULL CHECK(quantity_milli > 0),
                    reason TEXT NOT NULL,
                    operator TEXT NOT NULL,
                    reversed_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS biz_issue_allocation (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    issue_id INTEGER NOT NULL REFERENCES biz_issue(id),
                    batch_id INTEGER NOT NULL REFERENCES inv_batch(id),
                    location_id INTEGER NOT NULL REFERENCES md_location(id),
                    quantity_milli INTEGER NOT NULL CHECK(quantity_milli > 0)
                );

                CREATE TABLE IF NOT EXISTS biz_issue_return (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    document_no TEXT NOT NULL UNIQUE,
                    issue_id INTEGER NOT NULL REFERENCES biz_issue(id),
                    allocation_id INTEGER NOT NULL REFERENCES biz_issue_allocation(id),
                    quantity_milli INTEGER NOT NULL CHECK(quantity_milli > 0),
                    reason TEXT NOT NULL,
                    operator TEXT NOT NULL,
                    returned_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS biz_issue_order (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    document_no TEXT NOT NULL UNIQUE,
                    issue_date TEXT NOT NULL,
                    recipient TEXT NOT NULL,
                    purpose TEXT NOT NULL,
                    operator TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT '已完成',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS biz_issue_order_detail (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    order_id INTEGER NOT NULL REFERENCES biz_issue_order(id),
                    line_no INTEGER NOT NULL,
                    item_id INTEGER NOT NULL REFERENCES md_item(id),
                    requested_milli INTEGER NOT NULL CHECK(requested_milli > 0),
                    issued_milli INTEGER NOT NULL CHECK(issued_milli > 0),
                    note TEXT NOT NULL DEFAULT '',
                    UNIQUE(order_id, line_no),
                    UNIQUE(order_id, item_id)
                );

                CREATE TABLE IF NOT EXISTS biz_issue_order_allocation (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    detail_id INTEGER NOT NULL REFERENCES biz_issue_order_detail(id),
                    batch_id INTEGER NOT NULL REFERENCES inv_batch(id),
                    location_id INTEGER NOT NULL REFERENCES md_location(id),
                    quantity_milli INTEGER NOT NULL CHECK(quantity_milli > 0),
                    returned_milli INTEGER NOT NULL DEFAULT 0 CHECK(returned_milli >= 0 AND returned_milli <= quantity_milli)
                );

                CREATE TABLE IF NOT EXISTS biz_issue_order_return (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    document_no TEXT NOT NULL UNIQUE,
                    order_id INTEGER NOT NULL REFERENCES biz_issue_order(id),
                    detail_id INTEGER NOT NULL REFERENCES biz_issue_order_detail(id),
                    allocation_id INTEGER NOT NULL REFERENCES biz_issue_order_allocation(id),
                    quantity_milli INTEGER NOT NULL CHECK(quantity_milli > 0),
                    reason TEXT NOT NULL,
                    operator TEXT NOT NULL,
                    returned_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS inv_transaction (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    transaction_type TEXT NOT NULL,
                    batch_id INTEGER NOT NULL REFERENCES inv_batch(id),
                    location_id INTEGER NOT NULL REFERENCES md_location(id),
                    quantity_milli INTEGER NOT NULL,
                    before_milli INTEGER NOT NULL,
                    after_milli INTEGER NOT NULL,
                    document_type TEXT NOT NULL,
                    document_id INTEGER NOT NULL,
                    document_no TEXT NOT NULL,
                    operator TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    occurred_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sys_audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    operator TEXT NOT NULL,
                    action TEXT NOT NULL,
                    object_type TEXT NOT NULL,
                    object_id INTEGER,
                    object_no TEXT NOT NULL DEFAULT '',
                    detail TEXT NOT NULL DEFAULT '',
                    occurred_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS biz_stocktake (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    document_no TEXT NOT NULL UNIQUE,
                    stocktake_month TEXT NOT NULL,
                    stocktake_date TEXT NOT NULL,
                    operator TEXT NOT NULL,
                    reviewer TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT '盘点中',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS biz_stocktake_line (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    stocktake_id INTEGER NOT NULL REFERENCES biz_stocktake(id),
                    batch_id INTEGER NOT NULL REFERENCES inv_batch(id),
                    location_id INTEGER NOT NULL REFERENCES md_location(id),
                    book_milli INTEGER NOT NULL,
                    actual_milli INTEGER,
                    difference_milli INTEGER,
                    difference_type TEXT NOT NULL DEFAULT '',
                    reason TEXT NOT NULL DEFAULT '',
                    handling TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT '待盘点',
                    UNIQUE(stocktake_id, batch_id, location_id)
                );

                CREATE TABLE IF NOT EXISTS biz_stocktake_item_line (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    stocktake_id INTEGER NOT NULL REFERENCES biz_stocktake(id),
                    item_id INTEGER NOT NULL REFERENCES md_item(id),
                    location_id INTEGER REFERENCES md_location(id),
                    book_milli INTEGER NOT NULL DEFAULT 0,
                    actual_milli INTEGER,
                    difference_milli INTEGER,
                    difference_type TEXT NOT NULL DEFAULT '',
                    reason TEXT NOT NULL DEFAULT '',
                    handling TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT '待盘点',
                    UNIQUE(stocktake_id, item_id)
                );

                CREATE TABLE IF NOT EXISTS biz_discrepancy (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    document_no TEXT NOT NULL UNIQUE,
                    discrepancy_month TEXT NOT NULL,
                    discovered_at TEXT NOT NULL,
                    item_id INTEGER NOT NULL REFERENCES md_item(id),
                    batch_id INTEGER NOT NULL REFERENCES inv_batch(id),
                    location_id INTEGER NOT NULL REFERENCES md_location(id),
                    book_milli INTEGER NOT NULL,
                    actual_milli INTEGER NOT NULL,
                    difference_milli INTEGER NOT NULL,
                    difference_type TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    handling_opinion TEXT NOT NULL DEFAULT '',
                    approval_opinion TEXT NOT NULL DEFAULT '',
                    review_result TEXT NOT NULL DEFAULT '',
                    operator TEXT NOT NULL,
                    reviewer TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT '待处理',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_batch_expiry ON inv_batch(expiry_date);
                CREATE INDEX IF NOT EXISTS idx_batch_item_expiry ON inv_batch(item_id, expiry_date, first_inbound_at);
                CREATE INDEX IF NOT EXISTS idx_balance_batch ON inv_balance(batch_id);
                CREATE INDEX IF NOT EXISTS idx_balance_location ON inv_balance(location_id, quantity_milli);
                CREATE INDEX IF NOT EXISTS idx_txn_time ON inv_transaction(occurred_at DESC);
                CREATE INDEX IF NOT EXISTS idx_audit_time ON sys_audit_log(occurred_at DESC);
                CREATE INDEX IF NOT EXISTS idx_stocktake_month ON biz_stocktake(stocktake_month);
                CREATE INDEX IF NOT EXISTS idx_discrepancy_month ON biz_discrepancy(discrepancy_month);
                CREATE INDEX IF NOT EXISTS idx_inbound_reversal_inbound ON biz_inbound_reversal(inbound_id);
                CREATE INDEX IF NOT EXISTS idx_issue_return_issue ON biz_issue_return(issue_id);
                CREATE INDEX IF NOT EXISTS idx_inbound_order_date ON biz_inbound_order(inbound_date DESC);
                CREATE INDEX IF NOT EXISTS idx_inbound_order_detail_order ON biz_inbound_order_detail(order_id, line_no);
                CREATE INDEX IF NOT EXISTS idx_inbound_order_reversal_detail ON biz_inbound_order_reversal(detail_id);
                CREATE INDEX IF NOT EXISTS idx_issue_order_date ON biz_issue_order(issue_date DESC);
                CREATE INDEX IF NOT EXISTS idx_issue_order_detail_order ON biz_issue_order_detail(order_id, line_no);
                CREATE INDEX IF NOT EXISTS idx_issue_order_allocation_detail ON biz_issue_order_allocation(detail_id);
                CREATE INDEX IF NOT EXISTS idx_issue_order_return_allocation ON biz_issue_order_return(allocation_id);

                -- 业务流水与操作审计只能追加，防止应用内或误操作修改既有记录。
                CREATE TRIGGER IF NOT EXISTS trg_transaction_no_update
                BEFORE UPDATE ON inv_transaction
                BEGIN
                    SELECT RAISE(ABORT, '库存流水不允许修改');
                END;

                CREATE TRIGGER IF NOT EXISTS trg_transaction_no_delete
                BEFORE DELETE ON inv_transaction
                BEGIN
                    SELECT RAISE(ABORT, '库存流水不允许删除');
                END;

                CREATE TRIGGER IF NOT EXISTS trg_audit_no_update
                BEFORE UPDATE ON sys_audit_log
                BEGIN
                    SELECT RAISE(ABORT, '操作审计不允许修改');
                END;

                CREATE TRIGGER IF NOT EXISTS trg_audit_no_delete
                BEFORE DELETE ON sys_audit_log
                BEGIN
                    SELECT RAISE(ABORT, '操作审计不允许删除');
                END;
                """
            )
            item_columns = {row[1] for row in conn.execute("PRAGMA table_info(md_item)")}
            if "unit_price_milli" not in item_columns:
                conn.execute("ALTER TABLE md_item ADD COLUMN unit_price_milli INTEGER NOT NULL DEFAULT 0")
            if "default_location_id" not in item_columns:
                conn.execute("ALTER TABLE md_item ADD COLUMN default_location_id INTEGER REFERENCES md_location(id)")
            if "remark" not in item_columns:
                conn.execute("ALTER TABLE md_item ADD COLUMN remark TEXT NOT NULL DEFAULT ''")
            location_columns = {row[1] for row in conn.execute("PRAGMA table_info(md_location)")}
            if "remark" not in location_columns:
                conn.execute("ALTER TABLE md_location ADD COLUMN remark TEXT NOT NULL DEFAULT ''")
            person_columns = {row[1] for row in conn.execute("PRAGMA table_info(md_person)")}
            if "remark" not in person_columns:
                conn.execute("ALTER TABLE md_person ADD COLUMN remark TEXT NOT NULL DEFAULT ''")
            transaction_columns = {row[1] for row in conn.execute("PRAGMA table_info(inv_transaction)")}
            if "reason" not in transaction_columns:
                conn.execute("ALTER TABLE inv_transaction ADD COLUMN reason TEXT NOT NULL DEFAULT ''")
            conn.execute(
                """INSERT OR IGNORE INTO md_item_category(code, name, sort_no)
                   SELECT 'FL-' || printf('%03d', ROW_NUMBER() OVER (ORDER BY category)), category,
                          ROW_NUMBER() OVER (ORDER BY category)
                   FROM (SELECT DISTINCT category FROM md_item WHERE trim(category)<>'')"""
            )
            conn.execute(
                "INSERT OR REPLACE INTO app_meta(key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )

    def seed_reference_data(self) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        with self.transaction() as conn:
            if conn.execute("SELECT COUNT(*) FROM md_location").fetchone()[0] == 0:
                conn.executemany(
                    "INSERT INTO md_location(code, name, area) VALUES (?, ?, ?)",
                    [
                        ("KW-01", "科室库房 A 区", "科室库房"),
                        ("MY-01", "免疫组化试剂柜", "免疫组化室"),
                        ("BL-01", "病理耗材柜", "病理技术室"),
                    ],
                )
            if conn.execute("SELECT COUNT(*) FROM md_item").fetchone()[0] == 0:
                conn.executemany(
                    """INSERT INTO md_item(
                       code, name, specification, manufacturer, category, unit,
                       safety_stock_milli, target_stock_milli, expiry_warning_days, created_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    [
                        ("HC-0001", "载玻片", "磨砂边 25×75mm", "", "常规耗材", "盒", 5000, 20000, 180, now),
                        ("HC-0002", "苏木素染液", "500ml", "", "染色试剂", "瓶", 3000, 10000, 90, now),
                        ("HC-0003", "一次性切片刀片", "50片/盒", "", "切片耗材", "盒", 2000, 8000, 180, now),
                    ],
                )
            if conn.execute("SELECT COUNT(*) FROM md_person").fetchone()[0] == 0:
                conn.execute(
                    """INSERT INTO md_person(code, name, position, person_type, created_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    ("RY-0001", "本机管理员", "耗材管理员", "管理员", now),
                )


def to_milli(value: str | int | float | Decimal) -> int:
    try:
        number = Decimal(str(value).strip())
    except Exception as exc:
        raise ValueError("数量必须是数字") from exc
    if number <= 0:
        raise ValueError("数量必须大于 0")
    scaled = number * 1000
    if scaled != scaled.to_integral_value():
        raise ValueError("数量最多保留 3 位小数")
    return int(scaled)


def to_nonnegative_milli(value: str | int | float | Decimal) -> int:
    """Convert stocktake quantities, where zero is a valid physical count."""
    try:
        number = Decimal(str(value).strip())
    except Exception as exc:
        raise ValueError("数量必须是数字") from exc
    if number < 0:
        raise ValueError("数量不能小于 0")
    scaled = number * 1000
    if scaled != scaled.to_integral_value():
        raise ValueError("数量最多保留 3 位小数")
    return int(scaled)


def format_milli(value: int) -> str:
    number = Decimal(value) / Decimal(1000)
    text = f"{number:f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"
