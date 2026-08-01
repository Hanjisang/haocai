from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sqlite3
import unicodedata
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path


UNIT_SUFFIX = re.compile(r"\((瓶|箱|壶|盒)\)$", re.IGNORECASE)


def normalize(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).strip()
    return re.sub(r"\s+", "", text).casefold()


def split_source_name(value: object) -> tuple[str, str | None]:
    text = unicodedata.normalize("NFKC", str(value or "")).strip()
    match = UNIT_SUFFIX.search(text)
    if not match:
        return normalize(text), None
    return normalize(text[: match.start()]), normalize(match.group(1))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def price_to_milli(value: object) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        price = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise ValueError(f"无效价格：{value}") from exc
    if price < 0:
        raise ValueError(f"价格不能为负数：{value}")
    scaled = price * 1000
    if scaled != scaled.to_integral_value():
        raise ValueError(f"价格最多保留 3 位小数：{value}")
    return int(scaled)


def load_price_groups(json_path: Path) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    workbook = json.loads(json_path.read_text(encoding="utf-8"))
    if not workbook.get("sheets") or not workbook["sheets"][0].get("rows"):
        raise RuntimeError("价格表没有可读取的数据")
    rows = workbook["sheets"][0]["rows"]
    header = rows[0]
    required = {"material_name", "unit_price"}
    missing = required - set(header)
    if missing:
        raise RuntimeError(f"价格表缺少字段：{', '.join(sorted(missing))}")

    grouped: dict[str, list[dict[str, object]]] = defaultdict(list)
    for row_number, values in enumerate(rows[1:], start=2):
        record = dict(zip(header, values))
        name_key, unit_hint = split_source_name(record.get("material_name"))
        grouped[name_key].append(
            {
                "row": row_number,
                "name": record.get("material_name"),
                "unit_hint": unit_hint,
                "price_milli": price_to_milli(record.get("unit_price")),
            }
        )

    usable: list[dict[str, object]] = []
    skipped: list[dict[str, object]] = []
    for name_key, entries in grouped.items():
        positive_prices = sorted(
            {entry["price_milli"] for entry in entries if (entry["price_milli"] or 0) > 0}
        )
        units = sorted({entry["unit_hint"] for entry in entries if entry["unit_hint"]})
        summary = {
            "source_names": sorted({str(entry["name"]) for entry in entries}),
            "rows": [entry["row"] for entry in entries],
            "positive_prices_milli": positive_prices,
        }
        if not positive_prices:
            skipped.append({**summary, "reason": "zero_or_blank_price"})
        elif len(positive_prices) > 1:
            skipped.append({**summary, "reason": "conflicting_positive_prices"})
        elif len(units) > 1:
            skipped.append({**summary, "reason": "conflicting_units"})
        else:
            usable.append(
                {
                    **summary,
                    "name_key": name_key,
                    "unit_hint": units[0] if units else None,
                    "price_milli": positive_prices[0],
                }
            )
    return usable, skipped


def plan_updates(db_path: Path, usable: list[dict[str, object]]) -> dict[str, object]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        foreign_key_issues = len(conn.execute("PRAGMA foreign_key_check").fetchall())
        if integrity != "ok" or foreign_key_issues:
            raise RuntimeError(
                f"目标数据库校验失败：integrity={integrity}, foreign_keys={foreign_key_issues}"
            )
        items = list(
            conn.execute("SELECT id, code, name, unit, unit_price_milli FROM md_item")
        )
        updates: list[dict[str, object]] = []
        unmatched: list[dict[str, object]] = []
        ambiguous: list[dict[str, object]] = []
        for source in usable:
            candidates = [item for item in items if normalize(item["name"]) == source["name_key"]]
            if source["unit_hint"]:
                candidates = [
                    item for item in candidates if normalize(item["unit"]) == source["unit_hint"]
                ]
            if not candidates:
                unmatched.append(source)
                continue
            if len(candidates) > 1:
                ambiguous.append(
                    {
                        **source,
                        "candidates": [
                            {"code": item["code"], "name": item["name"], "unit": item["unit"]}
                            for item in candidates
                        ],
                    }
                )
                continue
            item = candidates[0]
            updates.append(
                {
                    "id": item["id"],
                    "code": item["code"],
                    "name": item["name"],
                    "unit": item["unit"],
                    "old_price_milli": item["unit_price_milli"],
                    "new_price_milli": source["price_milli"],
                    "source_rows": source["rows"],
                }
            )
        return {
            "updates": updates,
            "unmatched_positive": unmatched,
            "ambiguous_positive": ambiguous,
        }
    finally:
        conn.close()


def backup_database(source: Path, backup: Path) -> None:
    backup.parent.mkdir(parents=True, exist_ok=True)
    source_conn = sqlite3.connect(source)
    backup_conn = sqlite3.connect(backup)
    try:
        source_conn.backup(backup_conn)
    finally:
        backup_conn.close()
        source_conn.close()


def apply_updates(
    db_path: Path,
    updates: list[dict[str, object]],
    source_file: Path,
    occurred_at: str,
) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE")
        for update in updates:
            current = conn.execute(
                "SELECT code, name, unit_price_milli FROM md_item WHERE id = ?",
                (update["id"],),
            ).fetchone()
            if current is None or current[0] != update["code"] or current[2] != update["old_price_milli"]:
                raise RuntimeError(f"目标数据已变化，停止更新：{update['code']}")
            conn.execute(
                "UPDATE md_item SET unit_price_milli = ? WHERE id = ?",
                (update["new_price_milli"], update["id"]),
            )
        detail = json.dumps(
            {
                "source_sha256": sha256(source_file),
                "updated": [
                    {
                        "code": update["code"],
                        "old_price_milli": update["old_price_milli"],
                        "new_price_milli": update["new_price_milli"],
                    }
                    for update in updates
                ],
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        conn.execute(
            """
            INSERT INTO sys_audit_log(
                operator, action, object_type, object_no, detail, occurred_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("系统导入", "更新耗材参考单价", "md_item", source_file.name, detail, occurred_at),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path: Path, updates: list[dict[str, object]]) -> dict[str, object]:
    conn = sqlite3.connect(db_path)
    try:
        actual = {
            row[0]: row[1]
            for row in conn.execute(
                "SELECT code, unit_price_milli FROM md_item WHERE code IN ({})".format(
                    ",".join("?" for _ in updates)
                ),
                [update["code"] for update in updates],
            )
        }
        mismatches = [
            update["code"]
            for update in updates
            if actual.get(update["code"]) != update["new_price_milli"]
        ]
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        foreign_key_issues = len(conn.execute("PRAGMA foreign_key_check").fetchall())
        if mismatches or integrity != "ok" or foreign_key_issues:
            raise RuntimeError(
                f"更新后校验失败：mismatches={mismatches}, integrity={integrity}, "
                f"foreign_keys={foreign_key_issues}"
            )
        return {
            "path": str(db_path.resolve()),
            "integrity": integrity,
            "foreign_key_issues": foreign_key_issues,
            "prices": actual,
        }
    finally:
        conn.close()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="从 V7 PIS 库存表更新耗材参考单价")
    parser.add_argument("--input-json", required=True, type=Path)
    parser.add_argument("--source-file", required=True, type=Path)
    parser.add_argument("--target", action="append", required=True, type=Path)
    parser.add_argument("--backup-root", required=True, type=Path)
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    usable, skipped = load_price_groups(args.input_json.resolve())
    targets = [target.resolve() for target in args.target]
    plans = [plan_updates(target, usable) for target in targets]
    baseline = plans[0]
    for plan in plans[1:]:
        if plan != baseline:
            raise RuntimeError("开发库与发布库的价格更新计划不一致，已停止")

    result: dict[str, object] = {
        "source": str(args.source_file.resolve()),
        "source_sha256": sha256(args.source_file.resolve()),
        "updates": baseline["updates"],
        "unmatched_positive": baseline["unmatched_positive"],
        "ambiguous_positive": baseline["ambiguous_positive"],
        "zero_or_invalid_groups_skipped": len(skipped),
        "dry_run": args.dry_run,
    }
    if args.dry_run:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    occurred_at = datetime.now().isoformat(timespec="seconds")
    backups: list[dict[str, str]] = []
    for target in targets:
        label = "release" if "release" in target.parts else "staging"
        backup = args.backup_root.resolve() / f"{label}-{timestamp}-{target.name}"
        backup_database(target, backup)
        backups.append({"target": str(target), "backup": str(backup)})

    applied: list[Path] = []
    try:
        for target in targets:
            apply_updates(target, baseline["updates"], args.source_file.resolve(), occurred_at)
            applied.append(target)
    except Exception:
        for target, backup_info in zip(targets, backups):
            if target in applied:
                shutil.copy2(backup_info["backup"], target)
        raise

    result["backups"] = backups
    result["verified"] = [verify(target, baseline["updates"]) for target in targets]
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
