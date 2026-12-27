# -*- coding: utf-8 -*-
"""PSE scan_runs（扫描批次）服务。"""

from __future__ import annotations

from datetime import date
from typing import Any

from psycopg2.extras import Json

from backend.app.core import db
from backend.app.core.timeutil import isoformat_beijing
from backend.app.pse.trading_days import known_day, sessions_between
from backend.app.pse.common import (
    ALLOWED_RUN_TRANSITIONS,
    DEFAULT_END_WITHIN,
    DEFAULT_PERIOD,
    DEFAULT_WINDOW_BARS,
    DEFAULT_FORMAL_SCOPE,
    VALID_ORIGINS,
    VALID_PERIODS,
    VALID_PURPOSES,
    IdempotencyConflictError,
    InvalidInputError,
    NotFoundError,
    VersionConflictError,
    DataUnavailableError,
    compute_request_hash,
    initial_run_counts,
    make_id_str,
    normalize_codes,
    parse_date_strict,
)


def _format_run_row(row: dict[str, Any], *, current_run_id: int | None = None) -> dict[str, Any]:
    run_id = int(row["id"])
    return {
        "run_id": make_id_str(run_id),
        "request_id": row["request_id"],
        "request_hash": row["request_hash"],
        "origin": row["origin"],
        "purpose": row["purpose"],
        "scope": row["scope"],
        "trade_date": isoformat_beijing(row["trade_date"]),
        "period": row["period"],
        "window_bars": int(row["window_bars"]),
        "end_within": int(row["end_within"]),
        "baseline_id": make_id_str(row.get("baseline_id")),
        "status": row["status"],
        "config": row.get("config") or {},
        "counts": row.get("counts") or initial_run_counts(),
        "error": row.get("error"),
        "finished_at": isoformat_beijing(row.get("finished_at")),
        "created_at": isoformat_beijing(row.get("created_at")),
        "updated_at": isoformat_beijing(row.get("updated_at")),
        "version": int(row.get("version") or 1),
        "is_current": (current_run_id is not None and run_id == int(current_run_id))
        if row.get("is_current") is None
        else bool(row.get("is_current")),
        "published_at": isoformat_beijing(row.get("published_at")),
    }


def validate_formal_params(
    scope: str, period: str, window_bars: int, end_within: int, codes: list[str] | None,
) -> None:
    if (scope != DEFAULT_FORMAL_SCOPE or period != DEFAULT_PERIOD or codes
            or window_bars != DEFAULT_WINDOW_BARS or end_within != DEFAULT_END_WITHIN):
        raise InvalidInputError("正式扫描仅支持全市场日线、60 根窗口、近 1 根结束，其他参数请使用研究扫描")


def validate_formal_date(cur, td: date) -> None:
    cur.execute("SELECT MAX(date) AS latest FROM daily_bars")
    if cur.fetchone()["latest"] != td or (known_day(td) and not sessions_between(td, td)):
        raise InvalidInputError("正式扫描只允许最新有效行情日，历史日期请使用研究扫描")


def _validate_run_request(
    *,
    request_id: str,
    origin: str,
    purpose: str,
    scope: str,
    period: str,
    window_bars: int,
    end_within: int,
    codes: list[str] | None,
) -> tuple[str, str, str, str, str]:
    req_id = str(request_id).strip()
    if not req_id:
        raise InvalidInputError("request_id 不能为空")
    origin_n = str(origin).strip().lower()
    if origin_n not in VALID_ORIGINS:
        raise InvalidInputError(f"无效 origin: {origin}")
    purpose_n = str(purpose).strip().lower()
    if purpose_n not in VALID_PURPOSES:
        raise InvalidInputError(f"无效 purpose: {purpose}")
    scope_n = str(scope).strip()
    if not scope_n:
        raise InvalidInputError("scope 不能为空")
    period_n = str(period).strip().lower()
    if period_n not in VALID_PERIODS:
        raise InvalidInputError(f"无效 period: {period}")
    if int(window_bars) <= 0:
        raise InvalidInputError("window_bars 必须 > 0")
    if int(end_within) <= 0:
        raise InvalidInputError("end_within 必须 > 0")
    if purpose_n == "formal":
        validate_formal_params(scope_n, period_n, window_bars, end_within, codes)
    return req_id, origin_n, purpose_n, scope_n, period_n


def create_or_get_scan_run(
    *,
    request_id: str,
    origin: str,
    purpose: str,
    trade_date: date | str,
    scope: str = DEFAULT_FORMAL_SCOPE,
    period: str = DEFAULT_PERIOD,
    window_bars: int = DEFAULT_WINDOW_BARS,
    end_within: int = DEFAULT_END_WITHIN,
    codes: list[str] | tuple[str, ...] | None = None,
    config: dict[str, Any] | None = None,
    request_hash_override: str | None = None,
    conn=None,
) -> tuple[dict[str, Any], bool]:
    """创建或按 request_id 幂等复用扫描批次。

    返回 (run_dict, created)。
    相同 request_id 不同 request_hash 抛出 IdempotencyConflictError。
    """
    norm_codes = normalize_codes(codes)
    req_id, origin_n, purpose_n, scope_n, period_n = _validate_run_request(
        request_id=request_id,
        origin=origin,
        purpose=purpose,
        scope=scope,
        period=period,
        window_bars=window_bars,
        end_within=end_within,
        codes=norm_codes,
    )
    td = parse_date_strict(trade_date)
    req_hash = request_hash_override or compute_request_hash(
        origin=origin_n,
        purpose=purpose_n,
        scope=scope_n,
        trade_date=td,
        period=period_n,
        window_bars=int(window_bars),
        end_within=int(end_within),
        codes=norm_codes,
    )

    cfg = dict(config or {})
    if norm_codes is not None:
        cfg["codes"] = norm_codes

    owns_conn = conn is None
    if owns_conn:
        conn = db.acquire(dict_cursor=True)
    try:
        with conn.cursor() as cur:
            if purpose_n == "formal":
                # 已处理请求应能跨日重试。新请求在插入前校验，不占用操作键。
                cur.execute("SELECT 1 FROM pse_scan_runs WHERE request_id = %s", (req_id,))
                if not cur.fetchone():
                    validate_formal_date(cur, td)
            # 先尝试原子插入；若 request_id 冲突则读取既有记录校验摘要
            cur.execute(
                """
                INSERT INTO pse_scan_runs (
                    request_id, request_hash, origin, purpose, scope,
                    trade_date, period, window_bars, end_within,
                    status, config, counts
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'queued', %s, %s)
                ON CONFLICT (request_id) DO NOTHING
                RETURNING *;
                """,
                (
                    req_id,
                    req_hash,
                    origin_n,
                    purpose_n,
                    scope_n,
                    td,
                    period_n,
                    int(window_bars),
                    int(end_within),
                    Json(cfg),
                    Json(initial_run_counts()),
                ),
            )
            inserted = cur.fetchone()
            if inserted is not None:
                if owns_conn:
                    conn.commit()
                return _format_run_row(dict(inserted)), True

            cur.execute(
                "SELECT * FROM pse_scan_runs WHERE request_id = %s;",
                (req_id,),
            )
            existing = cur.fetchone()
            if existing is None:
                raise IdempotencyConflictError("无法读取已存在的请求记录")
            if str(existing["request_hash"]) != req_hash:
                if owns_conn:
                    conn.rollback()
                raise IdempotencyConflictError(
                    "相同请求键但请求内容不一致",
                    current=_format_run_row(dict(existing)),
                )
            if owns_conn:
                conn.commit()
            return _format_run_row(dict(existing)), False
    except Exception:
        if owns_conn:
            conn.rollback()
        raise
    finally:
        if owns_conn:
            db.release(conn)


def get_scan_run_by_request_id(request_id: str, *, conn=None) -> dict[str, Any] | None:
    """按 request_id 读取已有批次（供重试时避免重新解析最新交易日）。"""
    owns_conn = conn is None
    if owns_conn:
        conn = db.acquire(dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM pse_scan_runs WHERE request_id = %s;",
                (str(request_id).strip(),),
            )
            row = cur.fetchone()
        return _format_run_row(dict(row)) if row else None
    finally:
        if owns_conn:
            db.release(conn)


def _has_pub_tables(cur) -> bool:
    cur.execute(
        "SELECT to_regclass('public.pse_scan_publications') AS p, to_regclass('public.pse_daily_heads') AS h;"
    )
    row = cur.fetchone()
    return bool(row and row.get("p") and row.get("h"))


def get_scan_run(run_id: int, *, conn=None) -> dict[str, Any]:
    """查询单个扫描批次，含 is_current 和 published_at（若发布表存在）。"""
    owns_conn = conn is None
    if owns_conn:
        conn = db.acquire(dict_cursor=True)
    try:
        with conn.cursor() as cur:
            if _has_pub_tables(cur):
                cur.execute(
                    """
                    SELECT r.*,
                           p.published_at,
                           (h.run_id IS NOT NULL AND h.run_id = r.id) AS is_current
                    FROM pse_scan_runs r
                    LEFT JOIN pse_scan_publications p ON p.run_id = r.id
                    LEFT JOIN pse_daily_heads h
                        ON h.scope = r.scope AND h.trade_date = r.trade_date
                    WHERE r.id = %s;
                    """,
                    (int(run_id),),
                )
            else:
                cur.execute(
                    """
                    SELECT r.*, NULL::timestamptz AS published_at, FALSE AS is_current
                    FROM pse_scan_runs r
                    WHERE r.id = %s;
                    """,
                    (int(run_id),),
                )
            row = cur.fetchone()
        if row is None:
            raise NotFoundError(f"扫描批次不存在: {run_id}")
        return _format_run_row(dict(row))
    finally:
        if owns_conn:
            db.release(conn)


def list_scan_runs(
    *,
    trade_date: date | str | None = None,
    status: str | None = None,
    scope: str | None = None,
    limit: int = 50,
    offset: int = 0,
    conn=None,
) -> dict[str, Any]:
    """分页查询扫描批次（按 id 倒序）。"""
    if limit < 1 or limit > 200:
        raise InvalidInputError("limit 范围必须为 1～200")
    if offset < 0:
        raise InvalidInputError("offset 必须 >= 0")

    conds: list[str] = []
    params: list[Any] = []
    if trade_date is not None:
        conds.append("r.trade_date = %s")
        params.append(parse_date_strict(trade_date))
    if status is not None:
        st = str(status).strip().lower()
        conds.append("r.status = %s")
        params.append(st)
    if scope is not None:
        conds.append("r.scope = %s")
        params.append(str(scope).strip())

    where_sql = f"WHERE {' AND '.join(conds)}" if conds else ""

    owns_conn = conn is None
    if owns_conn:
        conn = db.acquire(dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.pse_scan_runs') AS r;")
            reg = cur.fetchone()
            if not reg or not reg.get("r"):
                raise DataUnavailableError("PSE 历史表尚未初始化，请先执行增量迁移（0001～0006）")
            cur.execute(
                f"SELECT COUNT(*) AS total FROM pse_scan_runs r {where_sql};",
                tuple(params),
            )
            total = int(cur.fetchone()["total"])

            if _has_pub_tables(cur):
                cur.execute(
                    f"""
                    SELECT r.*,
                           p.published_at,
                           (h.run_id IS NOT NULL AND h.run_id = r.id) AS is_current
                    FROM pse_scan_runs r
                    LEFT JOIN pse_scan_publications p ON p.run_id = r.id
                    LEFT JOIN pse_daily_heads h
                        ON h.scope = r.scope AND h.trade_date = r.trade_date
                    {where_sql}
                    ORDER BY r.id DESC
                    LIMIT %s OFFSET %s;
                    """,
                    tuple(params) + (int(limit), int(offset)),
                )
            else:
                cur.execute(
                    f"""
                    SELECT r.*, NULL::timestamptz AS published_at, FALSE AS is_current
                    FROM pse_scan_runs r
                    {where_sql}
                    ORDER BY r.id DESC
                    LIMIT %s OFFSET %s;
                    """,
                    tuple(params) + (int(limit), int(offset)),
                )
            rows = cur.fetchall()
        return {
            "items": [_format_run_row(dict(r)) for r in rows],
            "total": total,
            "limit": int(limit),
            "offset": int(offset),
        }
    finally:
        if owns_conn:
            db.release(conn)


def transition_run_status(
    run_id: int,
    new_status: str,
    *,
    counts: dict[str, Any] | None = None,
    error: str | None = None,
    baseline_id: int | None = None,
    config_patch: dict[str, Any] | None = None,
    finished: bool = False,
    expected_version: int | None = None,
    conn=None,
) -> dict[str, Any]:
    """按允许的状态机转换批次状态并递增 version。"""
    target = str(new_status).strip().lower()
    owns_conn = conn is None
    if owns_conn:
        conn = db.acquire(dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM pse_scan_runs WHERE id = %s FOR UPDATE;",
                (int(run_id),),
            )
            row = cur.fetchone()
            if row is None:
                raise NotFoundError(f"扫描批次不存在: {run_id}")
            if expected_version is not None and int(row["version"]) != int(expected_version):
                raise VersionConflictError(
                    "扫描批次版本已变化",
                    current=_format_run_row(dict(row)),
                )
            cur_status = str(row["status"])
            allowed = ALLOWED_RUN_TRANSITIONS.get(cur_status, frozenset())
            if target not in allowed:
                raise InvalidInputError(f"不允许的批次状态转换: {cur_status} -> {target}")

            new_counts = dict(row.get("counts") or initial_run_counts())
            if counts is not None:
                new_counts.update(counts)

            new_config = dict(row.get("config") or {})
            if config_patch:
                new_config.update(config_patch)

            new_error = error if error is not None else row.get("error")
            if new_error is not None:
                new_error = str(new_error)[:500]

            new_baseline_id = int(baseline_id) if baseline_id is not None else row.get("baseline_id")

            cur.execute(
                """
                UPDATE pse_scan_runs
                SET status = %s,
                    counts = %s,
                    config = %s,
                    error = %s,
                    baseline_id = %s,
                    finished_at = CASE WHEN %s THEN now() ELSE finished_at END,
                    updated_at = now(),
                    version = version + 1
                WHERE id = %s
                RETURNING *;
                """,
                (
                    target,
                    Json(new_counts),
                    Json(new_config),
                    new_error,
                    new_baseline_id,
                    bool(finished),
                    int(run_id),
                ),
            )
            updated = cur.fetchone()
        if owns_conn:
            conn.commit()
        return _format_run_row(dict(updated))
    except Exception:
        if owns_conn:
            conn.rollback()
        raise
    finally:
        if owns_conn:
            db.release(conn)
