from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP_ROOT = ROOT / "app"
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from pathology_inventory.database import Database, SCHEMA_VERSION


TABLE_ORDER = (
    "md_item",
    "md_location",
    "md_person",
    "inv_batch",
    "inv_balance",
    "biz_inbound",
    "biz_issue",
    "biz_issue_allocation",
    "inv_transaction",
    "biz_stocktake",
    "biz_stocktake_line",
    "biz_discrepancy",
    "sys_audit_log",
)


def quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def table_columns(conn: sqlite3.Connection, table: str) -> list[sqlite3.Row]:
    return list(conn.execute(f"PRAGMA table_info({quote(table)})"))


def table_count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) FROM {quote(table)}").fetchone()[0])


def validate_source(source: sqlite3.Connection) -> dict[str, int]:
    integrity = source.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity != "ok":
        raise RuntimeError(f"源数据库完整性检查失败：{integrity}")
    foreign_key_issues = list(source.execute("PRAGMA foreign_key_check"))
    if foreign_key_issues:
        raise RuntimeError(f"源数据库存在 {len(foreign_key_issues)} 个外键问题")
    source_tables = {
        row[0]
        for row in source.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    missing = [table for table in TABLE_ORDER if table not in source_tables]
    if missing:
        raise RuntimeError(f"源数据库缺少业务表：{', '.join(missing)}")
    return {table: table_count(source, table) for table in TABLE_ORDER}


def copy_table(
    source: sqlite3.Connection,
    target: sqlite3.Connection,
    table: str,
) -> int:
    source_columns = {row[1] for row in table_columns(source, table)}
    target_info = table_columns(target, table)
    columns: list[str] = []
    missing_required: list[str] = []
    for column in target_info:
        name = column[1]
        if name in source_columns:
            columns.append(name)
        elif column[3] is None and column[5] == 0:
            missing_required.append(name)
    if missing_required:
        raise RuntimeError(
            f"{table} 缺少新版必填字段且无默认值：{', '.join(missing_required)}"
        )
    if not columns:
        return 0
    column_sql = ", ".join(quote(column) for column in columns)
    placeholders = ", ".join("?" for _ in columns)
    rows = source.execute(f"SELECT {column_sql} FROM {quote(table)} ORDER BY id").fetchall()
    target.executemany(
        f"INSERT INTO {quote(table)} ({column_sql}) VALUES ({placeholders})",
        (tuple(row[column] for column in columns) for row in rows),
    )
    return len(rows)


def reset_sequences(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM sqlite_sequence")
    for table in TABLE_ORDER:
        maximum = conn.execute(
            f"SELECT COALESCE(MAX(id), 0) FROM {quote(table)}"
        ).fetchone()[0]
        if maximum:
            conn.execute(
                "INSERT INTO sqlite_sequence(name, seq) VALUES (?, ?)",
                (table, maximum),
            )


def validate_business_consistency(conn: sqlite3.Connection) -> None:
    allocation_issues = conn.execute(
        """
        SELECT COUNT(*)
        FROM biz_issue AS issue
        LEFT JOIN (
            SELECT issue_id, SUM(quantity_milli) AS allocated_milli
            FROM biz_issue_allocation
            GROUP BY issue_id
        ) AS allocation ON allocation.issue_id = issue.id
        WHERE COALESCE(allocation.allocated_milli, 0) <> issue.issued_milli
        """
    ).fetchone()[0]
    if allocation_issues:
        raise RuntimeError(f"有 {allocation_issues} 笔领用记录的批次分配数量不一致")

    balance_issues = conn.execute(
        """
        WITH movement AS (
            SELECT batch_id, location_id, SUM(quantity_milli) AS quantity_milli
            FROM inv_transaction
            GROUP BY batch_id, location_id
        )
        SELECT COUNT(*)
        FROM inv_balance AS balance
        LEFT JOIN movement
          ON movement.batch_id = balance.batch_id
         AND movement.location_id = balance.location_id
        WHERE COALESCE(movement.quantity_milli, 0) <> balance.quantity_milli
        """
    ).fetchone()[0]
    if balance_issues:
        raise RuntimeError(f"有 {balance_issues} 个库存余额与库存流水不一致")

    orphan_movements = conn.execute(
        """
        SELECT COUNT(*)
        FROM (
            SELECT transaction_row.batch_id, transaction_row.location_id
            FROM inv_transaction AS transaction_row
            LEFT JOIN inv_balance AS balance
              ON balance.batch_id = transaction_row.batch_id
             AND balance.location_id = transaction_row.location_id
            WHERE balance.id IS NULL
            GROUP BY transaction_row.batch_id, transaction_row.location_id
            HAVING SUM(transaction_row.quantity_milli) <> 0
        )
        """
    ).fetchone()[0]
    if orphan_movements:
        raise RuntimeError(f"有 {orphan_movements} 组库存流水没有对应余额记录")


def build_database(source_path: Path, output_path: Path) -> dict[str, object]:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.exists():
        output_path.unlink()
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(output_path) + suffix)
        if sidecar.exists():
            sidecar.unlink()

    source = sqlite3.connect(source_path)
    source.row_factory = sqlite3.Row
    source.execute("PRAGMA foreign_keys = ON")
    source.execute("PRAGMA query_only = ON")
    source_counts = validate_source(source)

    Database(output_path).initialize()
    target = sqlite3.connect(output_path)
    target.row_factory = sqlite3.Row
    target.execute("PRAGMA foreign_keys = ON")
    imported: dict[str, int] = {}
    try:
        target.execute("BEGIN IMMEDIATE")
        for table in TABLE_ORDER:
            imported[table] = copy_table(source, target, table)
        reset_sequences(target)
        target.execute(
            """
            INSERT INTO sys_audit_log(
                operator, action, object_type, object_no, detail, occurred_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                "系统迁移",
                "导入业务数据库",
                "database",
                source_path.name,
                f"按新版 schema {SCHEMA_VERSION} 导入；源文件 SHA-256={sha256(source_path)}",
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        reset_sequences(target)
        target.commit()
        validate_business_consistency(target)
        integrity = target.execute("PRAGMA integrity_check").fetchone()[0]
        foreign_key_issues = list(target.execute("PRAGMA foreign_key_check"))
        if integrity != "ok" or foreign_key_issues:
            raise RuntimeError(
                f"迁移结果校验失败：integrity={integrity}, foreign_keys={len(foreign_key_issues)}"
            )
        target_counts = {table: table_count(target, table) for table in TABLE_ORDER}
        for table in TABLE_ORDER:
            expected = source_counts[table] + (1 if table == "sys_audit_log" else 0)
            if target_counts[table] != expected:
                raise RuntimeError(
                    f"{table} 数量不符：预期 {expected}，实际 {target_counts[table]}"
                )
        schema_version = target.execute(
            "SELECT value FROM app_meta WHERE key = 'schema_version'"
        ).fetchone()[0]
        if schema_version != str(SCHEMA_VERSION):
            raise RuntimeError(
                f"目标 schema 版本不符：预期 {SCHEMA_VERSION}，实际 {schema_version}"
            )
    finally:
        target.close()
        source.close()

    return {
        "source": str(source_path.resolve()),
        "output": str(output_path.resolve()),
        "schema_version": SCHEMA_VERSION,
        "source_sha256": sha256(source_path),
        "output_sha256": sha256(output_path),
        "source_counts": source_counts,
        "output_counts": target_counts,
        "integrity": "ok",
        "foreign_key_issues": 0,
    }


def deploy_database(output_path: Path, targets: list[Path], backup_root: Path) -> list[dict[str, str]]:
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    deployed: list[dict[str, str]] = []
    for target_path in targets:
        target_path = target_path.resolve()
        target_path.parent.mkdir(parents=True, exist_ok=True)
        backup_root.mkdir(parents=True, exist_ok=True)
        backup_path = backup_root / f"{target_path.parent.parent.name}-{timestamp}-{target_path.name}"
        if target_path.exists():
            shutil.copy2(target_path, backup_path)
        temporary = target_path.with_name(target_path.name + ".migrating")
        shutil.copy2(output_path, temporary)
        if sha256(temporary) != sha256(output_path):
            temporary.unlink(missing_ok=True)
            raise RuntimeError(f"部署前复制校验失败：{target_path}")
        temporary.replace(target_path)
        for suffix in ("-wal", "-shm"):
            Path(str(target_path) + suffix).unlink(missing_ok=True)
        deployed.append(
            {
                "target": str(target_path),
                "backup": str(backup_path) if backup_path.exists() else "",
                "sha256": sha256(target_path),
            }
        )
    return deployed


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="按当前应用 schema 迁移业务 SQLite 数据")
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--target", action="append", default=[], type=Path)
    parser.add_argument("--backup-root", type=Path, default=ROOT / "backups")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    result = build_database(args.source.resolve(), args.output.resolve())
    if args.target:
        result["deployed"] = deploy_database(
            args.output.resolve(), args.target, args.backup_root.resolve()
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
