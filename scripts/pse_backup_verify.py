# -*- coding: utf-8 -*-
"""PSE M1 备份、恢复与完整性校验工具（M1-12 / T10）。

按依赖顺序导出与恢复 pse_* 历史表，并校验行数、头指针、规则快照摘要与行情证据摘要。
仅用于隔离环境演练或经明确授权的备份操作，默认不连接生产库做写操作。
"""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from psycopg2.extras import Json

from backend.app.pse.common import canonical_sha256
from backend.app.pse.history_samples import attachment_root, MAX_ATTACHMENT_BYTES

# 按外键依赖顺序排列
PSE_M1_TABLES: tuple[str, ...] = (
    "pse_schema_migrations",
    "pse_scan_runs",
    "pse_scan_pattern_snapshots",
    "pse_scan_members",
    "pse_market_evidence",
    "pse_scan_matches",
    "pse_scan_publications",
    "pse_daily_heads",
    "pse_scan_candidates",
    "pse_review_tasks",
)

PSE_M2_TABLES: tuple[str, ...] = (
    "pse_review_samples",
    "pse_review_operations",
    "pse_review_revisions",
    "pse_review_followups",
    "pse_review_preferences",
    "pse_review_tags",
    "pse_review_sample_tags",
)

PSE_M4_TABLES: tuple[str, ...] = (
    "pse_review_intervals",
    "pse_sample_attachments",
)

PSE_ALL_TABLES: tuple[str, ...] = PSE_M1_TABLES + PSE_M2_TABLES + PSE_M4_TABLES

JSONB_COLUMNS: dict[str, set[str]] = {
    "pse_scan_runs": {"config", "counts"},
    "pse_scan_pattern_snapshots": {"definition"},
    "pse_market_evidence": {"payload"},
    "pse_scan_matches": {"details"},
    "pse_scan_candidates": {"flags"},
    "pse_review_samples": {"view_state"},
    "pse_review_operations": {"response"},
    "pse_review_revisions": {"before_data", "after_data"},
    "pse_review_preferences": {"layout"},
}


def _serialize_val(val: Any) -> Any:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.isoformat()
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, Decimal):
        return format(val, "f")
    return val


def _attachment_path(row: dict[str, Any]) -> Path:
    root = attachment_root()
    rel = Path(row["storage_rel_path"])
    path = (root / rel).resolve()
    if (rel.is_absolute() or len(rel.parts) != 2 or rel.parts[0] != str(row["sample_id"])
            or not path.is_relative_to(root) or path != root / rel):
        raise ValueError("附件路径无效")
    return path


def _check_bytes(row: dict[str, Any], data: bytes) -> None:
    if (not 0 < len(data) <= MAX_ATTACHMENT_BYTES or len(data) != row["byte_size"]
            or hashlib.sha256(data).hexdigest() != row["sha256"]):
        raise ValueError(f"附件 {row['id']} 长度或 SHA256 不匹配")


def export_pse_m1_bundle(conn, *, include_m2: bool = False) -> dict[str, Any]:
    """导出全部 PSE 表数据及每表摘要（默认兼容 M1，传入 include_m2=True 含评价与复看）。"""
    tables = PSE_ALL_TABLES if include_m2 else PSE_M1_TABLES
    tables_data: dict[str, list[dict[str, Any]]] = {}
    checksums: dict[str, str] = {}
    counts: dict[str, int] = {}

    with conn.cursor() as cur:
        for table in tables:
            cur.execute(f"SELECT * FROM {table};")
            cols = [desc[0] for desc in cur.description]
            raw_rows = cur.fetchall()
            rows = [
                {col: _serialize_val(val) for col, val in zip(cols, row)}
                for row in raw_rows
            ]
            # 按主键或首列稳定排序，保证摘要确定
            rows.sort(key=lambda r: str(r.get("id", r.get("migration_key", ""))))
            tables_data[table] = rows
            counts[table] = len(rows)
            checksums[table] = canonical_sha256(rows)

    files = {}
    for row in tables_data.get("pse_sample_attachments", []):
        content = _attachment_path(row).read_bytes()
        _check_bytes(row, content)
        files[row["storage_rel_path"]] = base64.b64encode(content).decode("ascii")

    return {
        "schema_version": 2,
        "attachment_files": files,
        "tables": tables_data,
        "counts": counts,
        "checksums": checksums,
        "bundle_checksum": canonical_sha256(checksums),
    }


def restore_pse_m1_bundle(conn, bundle: dict[str, Any]) -> dict[str, int]:
    """仅恢复可信备份到空库。拒绝缺文件、摘要不匹配或覆盖不同内容。"""
    tables = bundle["tables"]
    digests = {name: canonical_sha256(rows) for name, rows in tables.items()}
    if digests != bundle["checksums"] or canonical_sha256(digests) != bundle["bundle_checksum"]:
        raise ValueError("备份摘要不一致")
    created: list[Path] = []
    try:
        for row in tables.get("pse_sample_attachments", []):
            path = _attachment_path(row)
            encoded = bundle.get("attachment_files", {}).get(row["storage_rel_path"])
            if encoded is None:
                # 旧版仅有附件元数据，必须先手工恢复原文件。
                _check_bytes(row, path.read_bytes())
                continue
            content = base64.b64decode(encoded, validate=True)
            _check_bytes(row, content)
            if path.exists():
                _check_bytes(row, path.read_bytes())
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as out:
                created.append(path)
                out.write(content)
            _check_bytes(row, path.read_bytes())
        return _restore_tables(conn, bundle)
    except Exception:
        conn.rollback()
        for path in created:
            path.unlink(missing_ok=True)
        raise


def _restore_tables(conn, bundle: dict[str, Any]) -> dict[str, int]:
    """将导出包恢复到已执行迁移的空测试库中（保留原始 ID 并同步序列）。"""
    tables_data = bundle["tables"]
    tables = [t for t in PSE_ALL_TABLES if t in tables_data]
    restored: dict[str, int] = {}
    with conn.cursor() as cur:
        for table in tables:
            rows = tables_data.get(table) or []
            restored[table] = len(rows)
            if not rows:
                continue
            if table == "pse_schema_migrations":
                cur.execute("SELECT migration_key, checksum FROM pse_schema_migrations;")
                existing_migs = {str(r[0]): str(r[1]) for r in cur.fetchall()}
                for row in rows:
                    mk = str(row["migration_key"])
                    if mk in existing_migs:
                        if existing_migs[mk] != str(row["checksum"]):
                            raise RuntimeError(f"目标库迁移 {mk} 校验和与备份不一致")
                        continue
                    cur.execute(
                        "INSERT INTO pse_schema_migrations (migration_key, checksum, applied_at) VALUES (%s, %s, %s);",
                        (row["migration_key"], row["checksum"], row["applied_at"]),
                    )
                continue
            cols = list(rows[0].keys())
            jsonb_cols = JSONB_COLUMNS.get(table, set())
            col_sql = ", ".join(cols)
            placeholders = ", ".join(["%s"] * len(cols))
            override_sql = " OVERRIDING SYSTEM VALUE" if "id" in cols else ""
            sql = f"INSERT INTO {table} ({col_sql}){override_sql} VALUES ({placeholders});"
            for row in rows:
                vals = []
                for c in cols:
                    v = row[c]
                    if c in jsonb_cols and v is not None:
                        vals.append(Json(v))
                    else:
                        vals.append(v)
                cur.execute(sql, tuple(vals))
            if "id" in cols:
                cur.execute(
                    f"""
                    SELECT setval(
                        pg_get_serial_sequence('{table}', 'id'),
                        COALESCE((SELECT MAX(id) FROM {table}), 1),
                        (SELECT COUNT(*) > 0 FROM {table})
                    );
                    """
                )
    conn.commit()
    return restored


def verify_pse_m1_bundle(conn, expected_bundle: dict[str, Any]) -> dict[str, Any]:
    """校验目标库中的 PSE 数据与预期导出包完全一致。"""
    include_m2 = any(t in expected_bundle["tables"] for t in PSE_M2_TABLES)
    try:
        actual = export_pse_m1_bundle(conn, include_m2=include_m2)
    except (OSError, ValueError) as exc:
        return {"ok": False, "mismatches": [str(exc)], "counts": {}, "bundle_checksum": None}
    tables = PSE_ALL_TABLES if include_m2 else PSE_M1_TABLES
    mismatches: list[str] = []
    for table in tables:
        exp_c = expected_bundle["counts"].get(table, 0)
        act_c = actual["counts"].get(table, 0)
        if exp_c != act_c:
            mismatches.append(f"{table}: 行数不一致 expected={exp_c} actual={act_c}")
        exp_h = expected_bundle["checksums"].get(table)
        act_h = actual["checksums"].get(table)
        if table == "pse_schema_migrations":
            exp_migs = sorted((r["migration_key"], r["checksum"]) for r in expected_bundle["tables"].get(table, []))
            act_migs = sorted((r["migration_key"], r["checksum"]) for r in actual["tables"].get(table, []))
            if exp_migs != act_migs:
                mismatches.append(f"{table}: 迁移键或校验和不一致")
            continue
        if exp_h != act_h:
            mismatches.append(f"{table}: 摘要不一致 expected={exp_h} actual={act_h}")
    return {
        "ok": len(mismatches) == 0,
        "mismatches": mismatches,
        "counts": actual["counts"],
        "bundle_checksum": actual["bundle_checksum"],
    }


def main() -> None:
    """供计划任务调用。只读一致快照，校验通过后再生成正式文件。"""
    import argparse
    import gzip
    import uuid
    from backend.app.core import db
    from backend.app.core.timeutil import now_beijing

    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", required=True, type=Path)
    folder = parser.parse_args().output_dir
    folder.mkdir(parents=True, exist_ok=True)
    stamp = now_beijing().strftime("%Y%m%d-%H%M%S")
    dst = folder / f"pse-{stamp}-{uuid.uuid4().hex[:8]}.json.gz"
    temp = dst.with_suffix(".partial")
    try:
        with db.db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            bundle = export_pse_m1_bundle(conn, include_m2=True)
            with gzip.open(temp, "xt", encoding="utf-8") as stream:
                json.dump(bundle, stream, ensure_ascii=False)
            with gzip.open(temp, "rt", encoding="utf-8") as stream:
                if json.load(stream) != bundle:
                    raise RuntimeError("备份文件回读失败")
            conn.rollback()
        temp.rename(dst)
        print(dst)
    finally:
        temp.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
