# -*- coding: utf-8 -*-
"""PSE 候选聚合排序、跨日新增识别与同日重扫对账纯函数（M1-05 / M1-06 / M1-07）。"""

from __future__ import annotations

from datetime import date
from typing import Any, Mapping, Sequence

from backend.app.pse.common import DEFAULT_END_WITHIN


def _to_date(val: Any) -> date:
    if isinstance(val, date):
        return val
    return date.fromisoformat(str(val)[:10])


def _score_sort_key(score: float | None) -> tuple[bool, float]:
    return (score is None, -(float(score) if score is not None else 0.0))


def recent_end_dates_as_of(
    trading_dates: Sequence[date | str],
    trade_date: date | str,
    end_within: int = DEFAULT_END_WITHIN,
) -> list[date]:
    """以批次截止日为上界，取最近 end_within 个交易日（新 -> 旧）。"""
    cutoff = _to_date(trade_date)
    n = max(1, int(end_within))
    valid = sorted({_to_date(d) for d in trading_dates if _to_date(d) <= cutoff}, reverse=True)
    return valid[:n]


def aggregate_candidates(
    raw_matches: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """按证券代码聚合合格命中并生成稳定排名 rank_all（B05）。

    - 仅 eligible=True 的命中参与最高分、match_count 与展示。
    - 最高分并列取 end_date 较近者，再按 pattern_key / id 稳定决胜。
    - 候选排序：最高分降序（空分在末），end_date 降序，code 升序。
    """
    by_code: dict[str, list[Mapping[str, Any]]] = {}
    for m in raw_matches:
        if not bool(m.get("eligible")):
            continue
        code = str(m["code"]).strip().lower()
        by_code.setdefault(code, []).append(m)

    aggregated: list[dict[str, Any]] = []
    for code, hits in by_code.items():
        # 按 score 降序（None 在末）、end_date 降序、pattern_key 升序、id 升序
        ordered = sorted(
            hits,
            key=lambda x: (
                _score_sort_key(float(x["score"]) if x.get("score") is not None else None),
                -_to_date(x["end_date"]).toordinal(),
                str(x.get("pattern_key") or x.get("pattern_id") or ""),
                int(x.get("id") or 0),
            ),
        )
        best = ordered[0]
        best_score = float(best["score"]) if best.get("score") is not None else None
        best_end = _to_date(best["end_date"])
        pattern_keys = sorted({
            str(h.get("pattern_key") or h.get("pattern_id") or "")
            for h in ordered
            if (h.get("pattern_key") or h.get("pattern_id"))
        })
        aggregated.append({
            "code": code,
            "best_match_id": int(best["id"]),
            "score": best_score,
            "best_end_date": best_end,
            "match_count": len(ordered),
            "pattern_keys": pattern_keys,
        })

    aggregated.sort(
        key=lambda c: (
            _score_sort_key(c["score"]),
            -c["best_end_date"].toordinal(),
            c["code"],
        )
    )
    for idx, item in enumerate(aggregated, start=1):
        item["rank_all"] = idx
    return aggregated


def select_previous_trading_day(
    trading_calendar: Sequence[date | str] | None,
    trade_date: date | str,
) -> tuple[date | None, str | None]:
    """从可靠交易日历中选取前一交易日。

    禁止用自然日减一或“最近有发布记录的日期”冒充前一交易日。
    返回 (prev_trade_date, unavailable_reason)。
    """
    if not trading_calendar:
        return None, "missing_calendar"
    td = _to_date(trade_date)
    dates = sorted({_to_date(d) for d in trading_calendar})
    if td not in dates:
        return None, "trade_date_not_in_calendar"
    idx = dates.index(td)
    if idx == 0:
        return None, "no_previous_trading_day_in_calendar"
    return dates[idx - 1], None


def classify_cross_day_candidates(
    candidates: Sequence[dict[str, Any]],
    *,
    has_any_prior_history: bool,
    prev_trade_date: date | None,
    prev_run_id: int | None,
    prev_candidates_by_code: Mapping[str, Mapping[str, Any]] | None,
    earlier_codes: set[str],
    calendar_error: str | None = None,
) -> dict[str, Any]:
    """执行跨日新增识别（B06 / B07）。

    返回:
      {
        "baseline_id": int | None,
        "baseline_mode": "initial" | "comparable" | "gap",
        "gap_reason": str | None,
        "candidates": [...enriched with status, rank_new, flags...],
        "exited_codes": [...],
      }
    """
    enriched = [dict(c) for c in candidates]
    prev_map = dict(prev_candidates_by_code or {})
    prev_codes = set(prev_map.keys())
    cur_codes = {str(c["code"]).strip().lower() for c in enriched}

    # 情形 1：初次建库（此前无任何已发布历史）
    if not has_any_prior_history:
        for idx, c in enumerate(enriched, start=1):
            c["status"] = "initial"
            c["rank_new"] = idx
            c["flags"] = {
                "baseline_mode": "initial",
                "match_count": int(c.get("match_count") or 0),
                "pattern_keys": list(c.get("pattern_keys") or []),
                "added_patterns": [],
                "removed_patterns": [],
                "pattern_changed": False,
            }
        return {
            "baseline_id": None,
            "baseline_mode": "initial",
            "gap_reason": None,
            "candidates": enriched,
            "exited_codes": [],
        }

    # 情形 2：已有历史，但日历不可靠或前一个交易日缺失正式发布批次
    if calendar_error or prev_trade_date is None or prev_run_id is None:
        reason = calendar_error or "missing_previous_trading_day_publication"
        for idx, c in enumerate(enriched, start=1):
            c["status"] = "gap"
            c["rank_new"] = idx
            c["flags"] = {
                "baseline_mode": "gap",
                "gap_reason": reason,
                "match_count": int(c.get("match_count") or 0),
                "pattern_keys": list(c.get("pattern_keys") or []),
                "added_patterns": [],
                "removed_patterns": [],
                "pattern_changed": False,
            }
        return {
            "baseline_id": None,
            "baseline_mode": "gap",
            "gap_reason": reason,
            "candidates": enriched,
            "exited_codes": [],
        }

    # 情形 3：前交易日正式发布存在（允许为空集合），可精确比较
    rank_new_seq = 0
    for c in enriched:
        code = str(c["code"]).strip().lower()
        cur_patterns = set(c.get("pattern_keys") or [])
        if code in prev_codes:
            prev_patterns = set(prev_map[code].get("pattern_keys") or [])
            added = sorted(cur_patterns - prev_patterns)
            removed = sorted(prev_patterns - cur_patterns)
            c["status"] = "continuing"
            c["rank_new"] = None
            c["flags"] = {
                "baseline_mode": "comparable",
                "baseline_trade_date": prev_trade_date.isoformat(),
                "match_count": int(c.get("match_count") or 0),
                "pattern_keys": sorted(cur_patterns),
                "added_patterns": added,
                "removed_patterns": removed,
                "pattern_changed": bool(added or removed),
            }
        else:
            rank_new_seq += 1
            status = "returning" if code in earlier_codes else "first"
            c["status"] = status
            c["rank_new"] = rank_new_seq
            c["flags"] = {
                "baseline_mode": "comparable",
                "baseline_trade_date": prev_trade_date.isoformat(),
                "match_count": int(c.get("match_count") or 0),
                "pattern_keys": sorted(cur_patterns),
                "added_patterns": sorted(cur_patterns),
                "removed_patterns": [],
                "pattern_changed": False,
            }

    return {
        "baseline_id": int(prev_run_id),
        "baseline_mode": "comparable",
        "gap_reason": None,
        "candidates": enriched,
        "exited_codes": sorted(prev_codes - cur_codes),
    }


def _merge_sources(existing_sources: Sequence[str], new_source: str | None) -> list[str]:
    merged: list[str] = []
    for s in existing_sources:
        sn = str(s).strip()
        if sn and sn not in merged:
            merged.append(sn)
    if new_source:
        ns = str(new_source).strip()
        if ns and ns not in merged:
            merged.append(ns)
    return merged


def plan_same_day_reconciliation(
    new_candidates: Sequence[Mapping[str, Any]],
    existing_tasks: Sequence[Mapping[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """同日重扫纯差分对账计划（M1-07 / B08 / B09）。

    输入新批次已分类候选（含 candidate_id, evidence_id, code, status, rank_new, rank_all）
    与当日既有 review_tasks。输出 add / rebind / withdraw / restore / keep。
    continuing 不新增每日待办任务。
    """
    tasks_by_code = {str(t["code"]).strip().lower(): t for t in existing_tasks}
    new_by_code = {str(c["code"]).strip().lower(): c for c in new_candidates}

    plan: dict[str, list[dict[str, Any]]] = {
        "add": [],
        "rebind": [],
        "withdraw": [],
        "restore": [],
        "keep": [],
    }

    # 按 rank_new、rank_all、code 稳定计算任务 position
    ordered_new = sorted(
        new_candidates,
        key=lambda c: (
            c.get("rank_new") is None,
            int(c.get("rank_new") or 0),
            int(c.get("rank_all") or 0),
            str(c["code"]).strip().lower(),
        ),
    )

    for cand in ordered_new:
        code = str(cand["code"]).strip().lower()
        status = str(cand["status"]).strip().lower()
        cand_id = int(cand["id"]) if "id" in cand and cand["id"] is not None else (
            int(cand["candidate_id"]) if cand.get("candidate_id") is not None else None
        )
        ev_id = int(cand["evidence_id"])
        position = int(cand["rank_new"]) if cand.get("rank_new") is not None else int(cand.get("rank_all") or 0)
        new_source = status if status != "continuing" else None

        existing = tasks_by_code.get(code)
        if existing is None:
            if status == "continuing":
                continue
            plan["add"].append({
                "code": code,
                "candidate_id": cand_id,
                "evidence_id": ev_id,
                "sources": [status],
                "state": "pending",
                "position": position,
            })
            continue

        state = str(existing["state"]).strip().lower()
        old_sources = list(existing.get("sources") or [])
        merged_sources = _merge_sources(old_sources, new_source)
        # 复看优先，其次新增名次
        has_followup = "followup" in merged_sources

        if state in ("rated", "skipped"):
            # 已处理保留原证据和评价，绝不重绑
            plan["keep"].append({
                "task_id": existing.get("id") or existing.get("task_id"),
                "code": code,
                "reason": "already_processed",
            })
        elif state == "withdrawn":
            if status == "continuing" and not has_followup:
                plan["keep"].append({
                    "task_id": existing.get("id") or existing.get("task_id"),
                    "code": code,
                    "reason": "withdrawn_continuing",
                })
            else:
                plan["restore"].append({
                    "task_id": existing.get("id") or existing.get("task_id"),
                    "code": code,
                    "candidate_id": cand_id,
                    "evidence_id": ev_id,
                    "sources": merged_sources,
                    "state": "pending",
                    "position": position,
                })
        elif state == "pending":
            old_cand_id = int(existing["candidate_id"]) if existing.get("candidate_id") is not None else None
            old_ev_id = int(existing["evidence_id"]) if existing.get("evidence_id") is not None else None
            old_pos = int(existing.get("position") or 0)
            if (
                old_cand_id != cand_id
                or old_ev_id != ev_id
                or old_sources != merged_sources
                or (not has_followup and old_pos != position)
            ):
                plan["rebind"].append({
                    "task_id": existing.get("id") or existing.get("task_id"),
                    "code": code,
                    "candidate_id": cand_id,
                    "evidence_id": ev_id,
                    "sources": merged_sources,
                    "position": old_pos if has_followup else position,
                })
            else:
                plan["keep"].append({
                    "task_id": existing.get("id") or existing.get("task_id"),
                    "code": code,
                    "reason": "unchanged",
                })

    # 处理旧任务中已不在新批次候选里的股票
    for code, existing in sorted(tasks_by_code.items()):
        if code in new_by_code:
            continue
        state = str(existing["state"]).strip().lower()
        sources = list(existing.get("sources") or [])
        if state == "pending" and "followup" not in sources:
            plan["withdraw"].append({
                "task_id": existing.get("id") or existing.get("task_id"),
                "code": code,
                "reason": "exited_on_rescan",
            })
        else:
            plan["keep"].append({
                "task_id": existing.get("id") or existing.get("task_id"),
                "code": code,
                "reason": "retained_followup_or_processed",
            })

    return plan
