# -*- coding: utf-8 -*-
"""PSE 扫描执行器（M1-03 / M1-04 / M1-09）。

复用 BollPatternScanner 的行情准备、正则、edges、indicators 与打分逻辑，
但不清理或覆盖旧 pattern_match_result / stock_state_daily 表。
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Callable, Sequence

from psycopg2.extras import Json
import pandas as pd

from backend.app.boll_pattern.edges import apply_edge_filter_to_matches
from backend.app.boll_pattern.indicators import apply_indicator_filter_to_matches
from backend.app.boll_pattern.matcher import find_patterns_with_dates
from backend.app.boll_pattern.repository import normalize_bar_period
from backend.app.boll_pattern.scanner import BollPatternScanner
from backend.app.boll_pattern.scoring import score_match_detail_from_window
from backend.app.boll_pattern.zone import apply_denoise_to_states, state_string, zones_from_series
from backend.app.chart_subpane import apply_kdj
from backend.app.core import db
from backend.app.core.config import settings
from backend.app.core.timeutil import today_beijing
from backend.app.market_pipeline import CHART_WARMUP_BARS, aggregate_ohlcv, prepare_scan_bars
from backend.app.pse.aggregation import recent_end_dates_as_of
from backend.app.pse.common import (
    DEFAULT_END_WITHIN,
    DEFAULT_FORMAL_SCOPE,
    DEFAULT_OWNER,
    DEFAULT_WINDOW_BARS,
    InvalidInputError,
    make_auto_request_id,
)
from backend.app.pse.evidence import build_evidence_payload_from_frame, save_market_evidence
from backend.app.pse.members import upsert_raw_matches, upsert_scan_members
from backend.app.pse.publisher import publish_scan_run
from backend.app.pse.runs import create_or_get_scan_run, get_scan_run, transition_run_status
from backend.app.pse.snapshots import save_pattern_snapshots

logger = logging.getLogger("PseRunner")


def load_trading_calendar_as_of(trade_date: date, *, limit: int = 120) -> list[date]:
    """从 daily_bars 读取截至 trade_date 的全市场交易日历（升序）。"""
    with db.db_cursor(dict_cursor=True) as (_conn, cur):
        cur.execute(
            """
            SELECT DISTINCT date FROM daily_bars
            WHERE date <= %s
            ORDER BY date DESC
            LIMIT %s;
            """,
            (trade_date, int(limit)),
        )
        rows = cur.fetchall()
    dates = [
        r["date"] if isinstance(r["date"], date) else datetime.strptime(str(r["date"]), "%Y-%m-%d").date()
        for r in rows
    ]
    dates.sort()
    return dates


def _load_daily_raw_bars_as_of(code: str, as_of: date, lookback_calendar_days: int = 320) -> pd.DataFrame:
    """加载截至 as_of 的原始日线行情用于冻结证据切片（严格 <= as_of）。"""
    with db.db_cursor(dict_cursor=True) as (_conn, cur):
        cur.execute(
            """
            SELECT date, open, high, low, close, volume, amount, factor
            FROM daily_bars
            WHERE code = %s AND date <= %s AND date >= (%s::date - %s * interval '1 day')
            ORDER BY date ASC;
            """,
            (code, as_of, as_of, int(lookback_calendar_days)),
        )
        rows = cur.fetchall()
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows)


def _compute_eligible_end_dates(
    period: str,
    trade_date: date,
    end_within: int,
    trading_calendar: Sequence[date],
) -> set[date]:
    period_n = normalize_bar_period(period)
    if period_n == "daily":
        return set(recent_end_dates_as_of(trading_calendar, trade_date, end_within))
    if not trading_calendar:
        return set()
    df_cal = pd.DataFrame({
        "date": [d for d in trading_calendar if d <= trade_date],
        "open": 1.0,
        "high": 1.0,
        "low": 1.0,
        "close": 1.0,
        "volume": 1,
    })
    agg = aggregate_ohlcv(df_cal, period_n)  # type: ignore[arg-type]
    if agg.empty:
        return set()
    ends = list(agg["date"].tolist())
    return set(ends[-max(1, int(end_within)):])


def _list_pool_with_names(codes: Sequence[str] | None = None) -> list[tuple[str, str]]:
    with db.db_cursor(dict_cursor=True) as (_conn, cur):
        if codes:
            norm = sorted({str(c).strip().lower() for c in codes if str(c).strip()})
            if not norm:
                return []
            cur.execute(
                "SELECT code, name FROM stocks WHERE code = ANY(%s) ORDER BY code ASC;",
                (norm,),
            )
            found = {str(r["code"]).lower(): str(r.get("name") or "") for r in cur.fetchall()}
            return [(c, found.get(c, "")) for c in norm]
        cur.execute(
            """
            SELECT code, name FROM stocks
            WHERE is_st = FALSE AND is_suspended = FALSE
            ORDER BY code ASC;
            """
        )
        return [(str(r["code"]).lower(), str(r.get("name") or "")) for r in cur.fetchall()]


def _update_run_progress_counts(run_id: int, counts: dict[str, int]) -> None:
    """运行过程中原地刷新 pse_scan_runs.counts 供前端轮询展示实时进度。"""
    try:
        with db.db_cursor(dict_cursor=False) as (conn, cur):
            cur.execute(
                """
                UPDATE pse_scan_runs
                SET counts = %s,
                    updated_at = now()
                WHERE id = %s AND status = 'running';
                """,
                (Json(counts), int(run_id)),
            )
            conn.commit()
    except Exception as ex:
        logger.debug("刷新运行进度计数失败 run=%s: %s", run_id, ex)


def execute_scan_run(
    run_id: int,
    *,
    trading_calendar: Sequence[date] | None = None,
    owner: str = DEFAULT_OWNER,
    sync_tasks: bool = True,
    on_published: Callable[[dict[str, Any]], None] | None = None,
    scanner: BollPatternScanner | None = None,
) -> dict[str, Any]:
    """执行已创建的 pse_scan_runs 批次。

    - formal 批次：运行完进入 ready 后调用 publish_scan_run（单事务发布 + 任务同步）。
    - research 批次：运行完标记 completed，不写正式头指针与日常任务。
    """
    run = get_scan_run(run_id)
    if run["status"] != "queued":
        return run

    period = normalize_bar_period(run["period"])
    purpose = str(run["purpose"])
    window_bars = int(run["window_bars"])
    end_within = int(run["end_within"])
    trade_date = date.fromisoformat(str(run["trade_date"])[:10])
    req_codes = (run.get("config") or {}).get("codes")

    transition_run_status(run_id, "running")
    try:
        sc = scanner or BollPatternScanner()
        sc.reload_config(period)
        patterns = list(sc.enabled_patterns or [])
        if not patterns:
            transition_run_status(
                run_id,
                "failed",
                error=f"无启用的 {period} 编排",
                finished=True,
            )
            return get_scan_run(run_id)

        snapshot_map = save_pattern_snapshots(run_id, patterns, period=period)
        pool = _list_pool_with_names(req_codes if purpose == "research" and req_codes else None)
        if not pool:
            transition_run_status(
                run_id,
                "failed",
                error="扫描股票池为空",
                finished=True,
            )
            return get_scan_run(run_id)

        cal = list(trading_calendar) if trading_calendar is not None else load_trading_calendar_as_of(trade_date)
        eligible_ends = _compute_eligible_end_dates(period, trade_date, end_within, cal)

        min_bars = 25 if period == "daily" else 22
        need_lookback = max(window_bars + CHART_WARMUP_BARS, 120 if period != "daily" else window_bars + CHART_WARMUP_BARS)
        need_kdj = any(bool(p.get("indicators")) for p in patterns)

        member_rows: list[dict[str, Any]] = []
        raw_matches_by_code: dict[str, list[dict[str, Any]]] = {}
        evidence_ids_by_code: dict[str, int] = {}
        ok_count = 0
        skip_count = 0
        err_count = 0
        match_count = 0
        n_pool = len(pool)

        _update_run_progress_counts(
            run_id,
            {
                "pool": n_pool,
                "ok": 0,
                "skipped": 0,
                "errors": 0,
                "matches": 0,
                "candidates": 0,
            },
        )

        for idx_i, (code, name) in enumerate(pool, start=1):
            try:
                df_full = prepare_scan_bars(
                    code,
                    trade_date,
                    period=period,  # type: ignore[arg-type]
                    lookback_bars=need_lookback,
                )
                if df_full is None or df_full.empty:
                    member_rows.append({"code": code, "name": name, "outcome": "skipped", "reason": "无历史行情数据"})
                    skip_count += 1
                    continue
                if len(df_full) < min_bars:
                    member_rows.append({
                        "code": code,
                        "name": name,
                        "outcome": "skipped",
                        "reason": f"上市或可用周期不足暖机({len(df_full)}<{min_bars})",
                    })
                    skip_count += 1
                    continue

                if need_kdj:
                    apply_kdj(df_full)

                win = df_full.tail(window_bars).copy().reset_index(drop=True)
                if win.empty:
                    member_rows.append({"code": code, "name": name, "outcome": "skipped", "reason": "窗口切片为空"})
                    skip_count += 1
                    continue

                dates = list(win["date"].tolist())
                closes = [float(x) for x in win["close"].tolist()]
                ks = list(win["k"].tolist()) if "k" in win.columns else []
                ds = list(win["d"].tolist()) if "d" in win.columns else []
                js = list(win["j"].tolist()) if "j" in win.columns else []
                pct_series = win["pct_b"]

                all_hits: list[dict[str, Any]] = []
                for pat in patterns:
                    if normalize_bar_period(pat.get("period"), default="daily") != period:
                        continue
                    raw_zones = zones_from_series(pct_series, pat["zone_thresholds"])
                    match_zones = apply_denoise_to_states(raw_zones, int(pat["denoise_min_len"]))
                    s = state_string(match_zones)
                    hits = find_patterns_with_dates(s, dates, [pat])
                    edges = pat.get("edges") or []
                    if period == "daily" and edges:
                        hits = apply_edge_filter_to_matches(
                            hits, code=code, raw_zones=raw_zones, closes=closes, dates=dates, edges=edges,
                        )
                    else:
                        for m in hits:
                            m.setdefault("edge_hits", [])
                    indicators = pat.get("indicators") or []
                    if indicators:
                        if not ks or len(ks) != len(dates):
                            hits = []
                        else:
                            hits = apply_indicator_filter_to_matches(
                                hits, ks=ks, ds=ds, js=js, dates=dates, indicators=indicators,
                            )
                    else:
                        for m in hits:
                            m.setdefault("indicator_hits", [])
                    for m in hits:
                        try:
                            detail = score_match_detail_from_window(
                                m, win, df_full, zones_override=match_zones, zone_thresholds=pat["zone_thresholds"],
                            )
                            m["score"] = float(detail["score"])
                            m["score_detail"] = {k: v for k, v in detail.items() if k != "score"}
                        except Exception:
                            m["score"] = None
                            m["score_detail"] = {}
                        all_hits.append(m)

                # 为有命中的股票保存不可变冻结证据切片（严格 <= trade_date）
                if all_hits:
                    raw_bars = _load_daily_raw_bars_as_of(code, trade_date)
                    if not raw_bars.empty:
                        from_d, payload, digest = build_evidence_payload_from_frame(raw_bars, as_of=trade_date)
                        ev = save_market_evidence(
                            code=code, as_of=trade_date, from_date=from_d, payload=payload, mode="frozen", digest=digest,
                        )
                        evidence_ids_by_code[code] = int(ev["id"])
                    raw_matches_by_code[code] = all_hits
                    match_count += len(all_hits)

                member_rows.append({"code": code, "name": name, "outcome": "ok", "reason": None})
                ok_count += 1
            except Exception as ex:
                logger.warning("PSE 扫描个股失败 run=%s code=%s: %s", run_id, code, ex)
                member_rows.append({"code": code, "name": name, "outcome": "error", "reason": str(ex)[:300]})
                err_count += 1
            finally:
                if idx_i == 1 or idx_i % 50 == 0 or idx_i == n_pool:
                    _update_run_progress_counts(
                        run_id,
                        {
                            "pool": n_pool,
                            "ok": ok_count,
                            "skipped": skip_count,
                            "errors": err_count,
                            "matches": match_count,
                            "candidates": 0,
                        },
                    )

        upsert_scan_members(run_id, member_rows)
        for code, hits in raw_matches_by_code.items():
            upsert_raw_matches(
                run_id,
                code,
                hits,
                snapshot_map=snapshot_map,
                eligible_end_dates=eligible_ends,
            )

        counts = {
            "pool": len(pool),
            "ok": ok_count,
            "skipped": skip_count,
            "errors": err_count,
            "matches": match_count,
            "candidates": 0,
        }

        if purpose == "research":
            final_status = "completed" if err_count == 0 else "partial"
            transition_run_status(
                run_id,
                final_status,
                counts=counts,
                error=f"{err_count} 只股票失败" if err_count else None,
                finished=True,
            )
            return get_scan_run(run_id)

        # 正式批次：进入 ready 后交给发布事务做完整性核查、聚合与指针切换
        transition_run_status(run_id, "ready", counts=counts)
        try:
            publish_scan_run(
                run_id,
                evidence_ids_by_code=evidence_ids_by_code,
                trading_calendar=cal,
                owner=owner,
                sync_tasks=sync_tasks,
                on_published=on_published,
            )
        except InvalidInputError as ex:
            transition_run_status(run_id, "failed", error=ex.message, finished=True)
            raise
        return get_scan_run(run_id)
    except Exception as ex:
        cur_run = get_scan_run(run_id)
        if cur_run["status"] in ("queued", "running", "ready"):
            try:
                transition_run_status(run_id, "failed", error=str(ex)[:500], finished=True)
            except Exception:
                pass
        raise


def run_post_sync_pse_scan(
    sync_event_id: str,
    *,
    origin: str = "daemon",
    trade_date: date | None = None,
    window_days: int = DEFAULT_WINDOW_BARS,
) -> dict[str, Any] | None:
    """同步完成后的 PSE 正式扫描入口（由 PSE_PUBLICATION_ENABLED 控制开关）。"""
    if not settings.PSE_PUBLICATION_ENABLED:
        logger.info("PSE_PUBLICATION_ENABLED 未开启，跳过正式批次发布（event=%s）", sync_event_id)
        return None
    if trade_date is None:
        with db.db_cursor(dict_cursor=True) as (_conn, cur):
            cur.execute("SELECT MAX(date) AS d FROM daily_bars;")
            row = cur.fetchone()
        trade_date = row["d"] if row and row.get("d") else today_beijing()

    req_id = make_auto_request_id(sync_event_id, DEFAULT_FORMAL_SCOPE)
    run, _created = create_or_get_scan_run(
        request_id=req_id,
        origin=origin,
        purpose="formal",
        scope=DEFAULT_FORMAL_SCOPE,
        trade_date=trade_date,
        period="daily",
        window_bars=window_days,
        end_within=DEFAULT_END_WITHIN,
    )
    if run["status"] != "queued":
        return run
    return execute_scan_run(int(run["run_id"]))
