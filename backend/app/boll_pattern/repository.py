# -*- coding: utf-8 -*-
"""
布林编排仓储：DB 为权威源；YAML 仅补缺种子。
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any

from psycopg2.extras import Json

from backend.app.boll_pattern.edges import normalize_edges, validate_pattern_edges
from backend.app.boll_pattern.indicators import (
    normalize_indicators,
    validate_pattern_indicators,
)
from backend.app.boll_pattern.loader import (
    load_boll_patterns,
    normalize_zone_thresholds,
    thresholds_to_jsonable,
)
from backend.app.boll_pattern.zone import DEFAULT_ZONE_THRESHOLDS
from backend.app.core import db
from backend.app.core.timeutil import isoformat_beijing

logger = logging.getLogger("BollPatternRepo")

ENSURE_PATTERN_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS boll_pattern_settings (
    id INT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    zone_thresholds JSONB NOT NULL,
    denoise_min_len INT NOT NULL DEFAULT 0,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS boll_patterns (
    id VARCHAR(64) PRIMARY KEY,
    name VARCHAR(128) NOT NULL,
    regex TEXT NOT NULL,
    min_total_days INT NOT NULL DEFAULT 0,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    zone_thresholds JSONB,
    denoise_min_len INT,
    edges JSONB NOT NULL DEFAULT '[]'::jsonb,
    indicators JSONB NOT NULL DEFAULT '[]'::jsonb,
    period VARCHAR(16) NOT NULL DEFAULT 'daily',
    sort_order INT NOT NULL DEFAULT 0,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);
"""

VALID_BAR_PERIODS = frozenset({"daily", "weekly", "monthly"})


def normalize_bar_period(raw: Any, *, default: str = "daily") -> str:
    p = str(raw or default).strip().lower()
    if p not in VALID_BAR_PERIODS:
        raise ValueError("period 须为 daily | weekly | monthly")
    return p


def ensure_pattern_tables() -> None:
    with db.db_cursor(dict_cursor=False) as (conn, cur):
        cur.execute(ENSURE_PATTERN_TABLES_SQL)
        # 旧库补列（CREATE IF NOT EXISTS 不会加新列）
        cur.execute(
            """
            ALTER TABLE boll_patterns
            ADD COLUMN IF NOT EXISTS edges JSONB NOT NULL DEFAULT '[]'::jsonb;
            """
        )
        cur.execute(
            """
            ALTER TABLE boll_patterns
            ADD COLUMN IF NOT EXISTS indicators JSONB NOT NULL DEFAULT '[]'::jsonb;
            """
        )
        cur.execute(
            """
            ALTER TABLE boll_patterns
            ADD COLUMN IF NOT EXISTS period VARCHAR(16) NOT NULL DEFAULT 'daily';
            """
        )
        cur.execute(
            """
            UPDATE boll_patterns
            SET period = 'daily'
            WHERE period IS NULL OR TRIM(period) = '' OR period NOT IN ('daily', 'weekly', 'monthly');
            """
        )
        cur.execute(
            """
            ALTER TABLE boll_patterns
            ADD COLUMN IF NOT EXISTS sort_order INT;
            """
        )
        # 存量按当前 id ASC 回填，保持升级前列表观感
        cur.execute(
            """
            WITH ordered AS (
                SELECT id, ROW_NUMBER() OVER (ORDER BY id ASC) AS rn
                FROM boll_patterns
                WHERE sort_order IS NULL
            )
            UPDATE boll_patterns p
            SET sort_order = o.rn
            FROM ordered o
            WHERE p.id = o.id;
            """
        )
        cur.execute(
            """
            UPDATE boll_patterns
            SET sort_order = 0
            WHERE sort_order IS NULL;
            """
        )
        cur.execute(
            """
            ALTER TABLE boll_patterns
            ALTER COLUMN sort_order SET DEFAULT 0,
            ALTER COLUMN sort_order SET NOT NULL;
            """
        )
        conn.commit()
    _migrate_legacy_pattern_ids()


_AUTO_PATTERN_ID_RE = re.compile(r"^bp_[0-9a-f]{12}$")


def _migrate_legacy_pattern_ids() -> None:
    """将手填/中文等旧 id 改为 bp_xxxxxxxxxxxx，并同步命中与收藏引用。"""
    with db.db_cursor(dict_cursor=False) as (conn, cur):
        cur.execute("SELECT id FROM boll_patterns;")
        rows = cur.fetchall() or []
        existing = {str(r[0]) for r in rows}
        legacy = [pid for pid in existing if not _AUTO_PATTERN_ID_RE.match(pid)]
        if not legacy:
            return

        def _alloc() -> str:
            for _ in range(8):
                cand = f"bp_{uuid.uuid4().hex[:12]}"
                if cand not in existing:
                    existing.add(cand)
                    return cand
            raise RuntimeError("无法生成唯一编排 id")

        mapping = [(old, _alloc()) for old in legacy]

        cur.execute("SELECT to_regclass('public.pattern_match_result');")
        has_matches = bool(cur.fetchone()[0])
        cur.execute("SELECT to_regclass('public.pattern_match_favorite');")
        has_favorites = bool(cur.fetchone()[0])

        for old_id, new_id in mapping:
            if has_matches:
                cur.execute(
                    "UPDATE pattern_match_result SET pattern_id = %s WHERE pattern_id = %s;",
                    (new_id, old_id),
                )
            if has_favorites:
                cur.execute(
                    "UPDATE pattern_match_favorite SET pattern_id = %s WHERE pattern_id = %s;",
                    (new_id, old_id),
                )
            cur.execute(
                "UPDATE boll_patterns SET id = %s WHERE id = %s;",
                (new_id, old_id),
            )
            logger.info("编排 id 迁移: %s -> %s", old_id, new_id)
        conn.commit()


def _row_thresholds(raw: Any) -> dict[str, tuple[float, float]] | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = json.loads(raw)
    return normalize_zone_thresholds(raw)


def _row_edges(raw: Any) -> list[dict[str, str]]:
    """读路径只做轻量规范化；写路径才与 regex 交叉校验。"""
    try:
        return normalize_edges(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return []


def _row_indicators(raw: Any) -> list[dict[str, Any]]:
    """读路径轻量规范化；非法则 []。"""
    try:
        return normalize_indicators(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return []


def _pattern_from_row(row: dict) -> dict[str, Any]:
    zt = row.get("zone_thresholds")
    try:
        period = normalize_bar_period(row.get("period"), default="daily")
    except ValueError:
        period = "daily"
    return {
        "id": row["id"],
        "name": row["name"],
        "regex": row["regex"],
        "min_total_days": int(row["min_total_days"] or 0),
        "enabled": bool(row["enabled"]),
        "period": period,
        "zone_thresholds": _row_thresholds(zt) if zt is not None else None,
        "denoise_min_len": (
            int(row["denoise_min_len"]) if row.get("denoise_min_len") is not None else None
        ),
        "edges": _row_edges(row.get("edges")),
        "indicators": _row_indicators(row.get("indicators")),
        "sort_order": int(row["sort_order"] or 0) if row.get("sort_order") is not None else 0,
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def get_settings(*, read_only: bool = False) -> dict[str, Any]:
    if not read_only:
        ensure_pattern_tables()
    with db.db_cursor(dict_cursor=True) as (conn, cur):
        cur.execute(
            "SELECT zone_thresholds, denoise_min_len, updated_at FROM boll_pattern_settings WHERE id = 1;"
        )
        row = cur.fetchone()
    if not row:
        # 极端空库：返回代码默认，并落库
        settings = {
            "zone_thresholds": dict(DEFAULT_ZONE_THRESHOLDS),
            "denoise_min_len": 0,
        }
        if not read_only:
            update_settings(settings["zone_thresholds"], settings["denoise_min_len"])
        return {**settings, "updated_at": None}
    return {
        "zone_thresholds": normalize_zone_thresholds(row["zone_thresholds"]),
        "denoise_min_len": int(row["denoise_min_len"] or 0),
        "updated_at": row.get("updated_at"),
    }


def update_settings(
    zone_thresholds: dict | None,
    denoise_min_len: int | None,
) -> dict[str, Any]:
    ensure_pattern_tables()
    current = None
    with db.db_cursor(dict_cursor=True) as (conn, cur):
        cur.execute(
            "SELECT zone_thresholds, denoise_min_len FROM boll_pattern_settings WHERE id = 1;"
        )
        current = cur.fetchone()

    if current:
        zt = (
            normalize_zone_thresholds(zone_thresholds)
            if zone_thresholds is not None
            else normalize_zone_thresholds(current["zone_thresholds"])
        )
        dnl = (
            int(denoise_min_len)
            if denoise_min_len is not None
            else int(current["denoise_min_len"] or 0)
        )
    else:
        zt = normalize_zone_thresholds(zone_thresholds) if zone_thresholds else dict(DEFAULT_ZONE_THRESHOLDS)
        dnl = int(denoise_min_len or 0)

    payload = Json(thresholds_to_jsonable(zt))
    with db.db_cursor(dict_cursor=False) as (conn, cur):
        cur.execute(
            """
            INSERT INTO boll_pattern_settings (id, zone_thresholds, denoise_min_len, updated_at)
            VALUES (1, %s, %s, NOW())
            ON CONFLICT (id) DO UPDATE SET
                zone_thresholds = EXCLUDED.zone_thresholds,
                denoise_min_len = EXCLUDED.denoise_min_len,
                updated_at = NOW();
            """,
            (payload, dnl),
        )
        conn.commit()
    return get_settings()


def list_patterns(include_disabled: bool = True, *, read_only: bool = False) -> list[dict[str, Any]]:
    if not read_only:
        ensure_pattern_tables()
    sql = """
        SELECT id, name, regex, min_total_days, enabled, period,
               zone_thresholds, denoise_min_len, edges, indicators,
               sort_order, created_at, updated_at
        FROM boll_patterns
    """
    if read_only:
        # 旧库可能还没有 sort_order 等扩展列。只读研究不能触发表迁移。
        sql = "SELECT * FROM boll_patterns"
    if not include_disabled:
        sql += " WHERE enabled = TRUE"
    if not read_only:
        sql += " ORDER BY sort_order ASC, id ASC;"
    with db.db_cursor(dict_cursor=True) as (conn, cur):
        cur.execute(sql)
        rows = cur.fetchall()
    patterns = [_pattern_from_row(dict(r)) for r in rows]
    if read_only:
        patterns.sort(key=lambda p: (p["sort_order"], p["id"]))
    return patterns


def get_pattern(pattern_id: str) -> dict[str, Any] | None:
    ensure_pattern_tables()
    with db.db_cursor(dict_cursor=True) as (conn, cur):
        cur.execute(
            """
            SELECT id, name, regex, min_total_days, enabled, period,
                   zone_thresholds, denoise_min_len, edges, indicators,
                   sort_order, created_at, updated_at
            FROM boll_patterns WHERE id = %s;
            """,
            (pattern_id,),
        )
        row = cur.fetchone()
    return _pattern_from_row(dict(row)) if row else None


def _next_sort_order(cur) -> int:
    cur.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 AS n FROM boll_patterns;")
    row = cur.fetchone()
    if row is None:
        return 1
    if isinstance(row, dict):
        return int(row.get("n") or 1)
    return int(row[0] or 1)


def reorder_patterns(ordered_ids: list[str]) -> list[dict[str, Any]]:
    """按有序 id 列表重写全局 sort_order（须覆盖全部编排）。"""
    ensure_pattern_tables()
    ids = [str(x).strip() for x in ordered_ids if str(x).strip()]
    if len(ids) != len(set(ids)):
        raise ValueError("ordered_ids 含重复 id")
    existing = list_patterns(include_disabled=True)
    existing_ids = {p["id"] for p in existing}
    if set(ids) != existing_ids:
        raise ValueError("ordered_ids 必须包含且仅包含全部编排 id")
    with db.db_cursor(dict_cursor=False) as (conn, cur):
        for i, pid in enumerate(ids, start=1):
            cur.execute(
                "UPDATE boll_patterns SET sort_order = %s WHERE id = %s;",
                (i, pid),
            )
        conn.commit()
    return list_patterns(include_disabled=True)


def validate_regex(regex: str) -> None:
    if not regex or not str(regex).strip():
        raise ValueError("regex 不能为空")
    try:
        re.compile(regex)
    except re.error as e:
        raise ValueError(f"非法正则: {e}") from e


def _validate_edges_for_period(period: str, regex: str, edges_raw: Any) -> list[dict[str, str]]:
    edges = validate_pattern_edges(regex, edges_raw)
    if period != "daily" and edges:
        raise ValueError("周/月编排禁止配置 edges（ADR 0006）；仅日线支持 limit_up 等边条件")
    return edges


def _generate_pattern_id() -> str:
    """新建编排默认 id：bp_ + 12 位十六进制（碰撞则重试）。"""
    for _ in range(8):
        pid = f"bp_{uuid.uuid4().hex[:12]}"
        if not get_pattern(pid):
            return pid
    raise RuntimeError("无法生成唯一编排 id")


def create_pattern(payload: dict[str, Any]) -> dict[str, Any]:
    ensure_pattern_tables()
    raw_id = str(payload.get("id") or "").strip()
    if raw_id and get_pattern(raw_id):
        raise ValueError(f"编排 id 已存在: {raw_id}")
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("名称不能为空")
    regex = str(payload.get("regex") or "").strip()
    validate_regex(regex)
    period = normalize_bar_period(payload.get("period"), default="daily")
    edges = _validate_edges_for_period(period, regex, payload.get("edges"))
    indicators = validate_pattern_indicators(payload.get("indicators"))
    min_days = int(payload.get("min_total_days") or 0)
    enabled = bool(payload.get("enabled", True))
    zt_raw = payload.get("zone_thresholds")
    zt = normalize_zone_thresholds(zt_raw) if zt_raw is not None else None
    dnl = payload.get("denoise_min_len")
    dnl_val = int(dnl) if dnl is not None else None

    with db.db_cursor(dict_cursor=False) as (conn, cur):
        pid = raw_id or _generate_pattern_id()
        sort_order = _next_sort_order(cur)
        cur.execute(
            """
            INSERT INTO boll_patterns (
                id, name, regex, min_total_days, enabled, period,
                zone_thresholds, denoise_min_len, edges, indicators,
                sort_order, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), NOW());
            """,
            (
                pid,
                name,
                regex,
                min_days,
                enabled,
                period,
                Json(thresholds_to_jsonable(zt)) if zt is not None else None,
                dnl_val,
                Json(edges),
                Json(indicators),
                sort_order,
            ),
        )
        conn.commit()
    return get_pattern(pid)  # type: ignore


def update_pattern(pattern_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    ensure_pattern_tables()
    existing = get_pattern(pattern_id)
    if not existing:
        raise ValueError(f"编排不存在: {pattern_id}")
    if "id" in payload and str(payload["id"]).strip() != pattern_id:
        raise ValueError("不允许修改编排 id")
    if "period" in payload and payload["period"] is not None:
        new_p = normalize_bar_period(payload["period"])
        if new_p != existing["period"]:
            raise ValueError("不允许修改编排 period（ADR 0006）；请复制新建")

    name = str(payload["name"]).strip() if "name" in payload else existing["name"]
    regex = str(payload["regex"]).strip() if "regex" in payload else existing["regex"]
    validate_regex(regex)
    period = existing["period"]
    if "edges" in payload:
        edges = _validate_edges_for_period(period, regex, payload.get("edges"))
    else:
        # regex 变更时仍须与既有 edges 交叉校验
        edges = _validate_edges_for_period(period, regex, existing.get("edges") or [])
    if "indicators" in payload:
        indicators = validate_pattern_indicators(payload.get("indicators"))
    else:
        indicators = validate_pattern_indicators(existing.get("indicators") or [])
    min_days = (
        int(payload["min_total_days"])
        if "min_total_days" in payload
        else existing["min_total_days"]
    )
    enabled = bool(payload["enabled"]) if "enabled" in payload else existing["enabled"]

    if "zone_thresholds" in payload:
        zt_raw = payload["zone_thresholds"]
        zt = normalize_zone_thresholds(zt_raw) if zt_raw is not None else None
    else:
        zt = existing["zone_thresholds"]

    if "denoise_min_len" in payload:
        dnl = payload["denoise_min_len"]
        dnl_val = int(dnl) if dnl is not None else None
    else:
        dnl_val = existing["denoise_min_len"]

    with db.db_cursor(dict_cursor=False) as (conn, cur):
        cur.execute(
            """
            UPDATE boll_patterns SET
                name = %s,
                regex = %s,
                min_total_days = %s,
                enabled = %s,
                zone_thresholds = %s,
                denoise_min_len = %s,
                edges = %s,
                indicators = %s,
                updated_at = NOW()
            WHERE id = %s;
            """,
            (
                name,
                regex,
                min_days,
                enabled,
                Json(thresholds_to_jsonable(zt)) if zt is not None else None,
                dnl_val,
                Json(edges),
                Json(indicators),
                pattern_id,
            ),
        )
        conn.commit()
    # 命中表 pattern_name 为冗余展示字段：改名后立刻对齐
    try:
        sync_match_pattern_names(pattern_id)
    except Exception as ex:
        logger.warning("同步命中表编排名失败 pattern_id=%s: %s", pattern_id, ex)
    return get_pattern(pattern_id)  # type: ignore


def sync_match_pattern_names(pattern_id: str | None = None) -> int:
    """
    用 boll_patterns.name 刷新 pattern_match_result.pattern_name。
    pattern_id 给定则只刷该编排；否则刷全部有目录行的命中。
    """
    ensure_pattern_tables()
    with db.db_cursor(dict_cursor=False) as (conn, cur):
        # 命中表可能尚未创建（从未扫描）
        cur.execute(
            """
            SELECT 1 FROM information_schema.tables
            WHERE table_schema = 'public' AND table_name = 'pattern_match_result';
            """
        )
        if cur.fetchone() is None:
            return 0
        if pattern_id:
            cur.execute(
                """
                UPDATE pattern_match_result AS m
                SET pattern_name = p.name, updated_at = NOW()
                FROM boll_patterns AS p
                WHERE m.pattern_id = p.id
                  AND p.id = %s
                  AND m.pattern_name IS DISTINCT FROM p.name;
                """,
                (pattern_id,),
            )
        else:
            cur.execute(
                """
                UPDATE pattern_match_result AS m
                SET pattern_name = p.name, updated_at = NOW()
                FROM boll_patterns AS p
                WHERE m.pattern_id = p.id
                  AND m.pattern_name IS DISTINCT FROM p.name;
                """
            )
        n = cur.rowcount if cur.rowcount is not None and cur.rowcount >= 0 else 0
        conn.commit()
    return int(n)


def disable_pattern(pattern_id: str) -> dict[str, Any]:
    return update_pattern(pattern_id, {"enabled": False})


def effective_config(pattern: dict[str, Any], settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """稀疏合并：编排覆盖为空则用全局默认。"""
    settings = settings or get_settings()
    zt = pattern.get("zone_thresholds")
    if zt is None:
        zt = settings["zone_thresholds"]
    else:
        zt = normalize_zone_thresholds(zt)
    dnl = pattern.get("denoise_min_len")
    if dnl is None:
        dnl = int(settings["denoise_min_len"])
    else:
        dnl = int(dnl)
    return {
        "id": pattern["id"],
        "name": pattern["name"],
        "regex": pattern["regex"],
        "min_total_days": int(pattern.get("min_total_days") or 0),
        "enabled": bool(pattern.get("enabled", True)),
        "period": normalize_bar_period(pattern.get("period"), default="daily"),
        "zone_thresholds": zt,
        "denoise_min_len": dnl,
        "edges": list(pattern.get("edges") or []),
        "indicators": list(pattern.get("indicators") or []),
    }


def list_enabled_effective(period: str | None = None, *, read_only: bool = False) -> list[dict[str, Any]]:
    settings = get_settings(read_only=read_only)
    patterns = list_patterns(include_disabled=False, read_only=read_only)
    want = normalize_bar_period(period) if period is not None else None
    out = []
    for p in patterns:
        if not p.get("regex"):
            continue
        eff = effective_config(p, settings)
        if want is not None and eff["period"] != want:
            continue
        out.append(eff)
    return out


def serialize_pattern_for_api(pattern: dict[str, Any], settings: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    eff = effective_config(pattern, settings)
    return {
        "id": pattern["id"],
        "name": pattern["name"],
        "regex": pattern["regex"],
        "min_total_days": pattern["min_total_days"],
        "enabled": pattern["enabled"],
        "period": pattern.get("period") or "daily",
        "zone_thresholds": (
            thresholds_to_jsonable(pattern["zone_thresholds"])
            if pattern.get("zone_thresholds") is not None
            else None
        ),
        "denoise_min_len": pattern.get("denoise_min_len"),
        "edges": list(pattern.get("edges") or []),
        "indicators": list(pattern.get("indicators") or []),
        "sort_order": int(pattern.get("sort_order") or 0),
        "effective": {
            "zone_thresholds": thresholds_to_jsonable(eff["zone_thresholds"]),
            "denoise_min_len": eff["denoise_min_len"],
        },
        "created_at": isoformat_beijing(pattern.get("created_at")),
        "updated_at": isoformat_beijing(pattern.get("updated_at")),
    }


def seed_from_yaml(yaml_path: str | None = None) -> dict[str, Any]:
    """
    补缺不覆盖：
    - settings 仅当不存在时从 YAML 灌入
    - patterns 仅插入库中缺失的 id
    """
    ensure_pattern_tables()
    cfg = load_boll_patterns(yaml_path)
    inserted_settings = False
    inserted_patterns: list[str] = []

    with db.db_cursor(dict_cursor=True) as (conn, cur):
        cur.execute("SELECT 1 FROM boll_pattern_settings WHERE id = 1;")
        has_settings = cur.fetchone() is not None

    if not has_settings:
        update_settings(cfg["zone_thresholds"], cfg["denoise_min_len"])
        inserted_settings = True
        logger.info("已从 YAML 种子灌入全局编排尺子")

    existing_ids = {p["id"] for p in list_patterns(include_disabled=True)}
    for p in cfg["patterns"]:
        if p["id"] in existing_ids:
            continue
        create_pattern({
            "id": p["id"],
            "name": p["name"],
            "regex": p["regex"],
            "min_total_days": p["min_total_days"],
            "enabled": p["enabled"],
            "period": p.get("period") or "daily",
            "zone_thresholds": None,
            "denoise_min_len": None,
        })
        inserted_patterns.append(p["id"])
        logger.info("已从 YAML 种子补入编排: %s", p["id"])

    return {
        "inserted_settings": inserted_settings,
        "inserted_patterns": inserted_patterns,
    }
