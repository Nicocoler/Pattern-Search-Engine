# -*- coding: utf-8 -*-
"""PSE M3 桌面复盘助手桥接服务（M3.1～M3.4 / L1～L4 安全状态机）。

核心原则（04-桌面复盘助手设计 / 05-分阶段开发与验收清单）：
1. 独立板块 `PSE新增` / `PSE待看` 仅作导航，不覆盖用户自建板块，也不修改 `PSE布林`/`PSE收藏`。
2. 切股指令已发出/已收到 ≠ 已切股成功；只有观测证券与预期一致或用户显式手动确认后才允许评价。
3. 迟到响应（request_seq < 当前 seq）一律丢弃，不得改变当前任务。
4. 断线重连与并发改评复用 M2 `op_id` 幂等与 `expected_version` 乐观锁。
"""

from __future__ import annotations

import threading
import time
from datetime import date
from typing import Any, Sequence

from backend.app import tdx_bridge
from backend.app.core import db
from backend.app.pse.common import DEFAULT_OWNER, InvalidInputError, parse_date_strict

BLOCK_DEFS: dict[str, dict[str, str]] = {
    "new": {"block_name": "PSE新增", "block_abbr": "PSEN"},
    "pending": {"block_name": "PSE待看", "block_abbr": "PSEP"},
}

RESERVED_PSE_BLOCKS = frozenset({"PSE新增", "PSE待看", "PSE布林", "PSE收藏"})


def normalize_codes_dedup(codes: Sequence[str]) -> tuple[list[str], int]:
    """规范化代码并保序去重，返回 (deduped_codes, duplicates_removed)。"""
    seen: set[str] = set()
    out: list[str] = []
    dups = 0
    for raw in codes:
        c = str(raw).strip().lower()
        if not c:
            continue
        if c in seen:
            dups += 1
            continue
        seen.add(c)
        out.append(c)
    return out, dups


def build_desktop_block_codes(
    block_kind: str,
    *,
    target_date: date | str | None = None,
    owner: str = DEFAULT_OWNER,
) -> dict[str, Any]:
    """生成 PSE 独立导航板块（PSE新增 / PSE待看）的保序去重代码列表。"""
    kind = str(block_kind).strip().lower()
    if kind not in BLOCK_DEFS:
        raise InvalidInputError(f"无效板块类型: {block_kind}（仅支持 new / pending）")

    meta = BLOCK_DEFS[kind]
    with db.db_cursor(dict_cursor=True) as (_conn, cur):
        if target_date is not None:
            td = parse_date_strict(target_date)
        else:
            cur.execute("SELECT MAX(trade_date) AS d FROM pse_daily_heads;")
            r = cur.fetchone()
            if r and r.get("d"):
                td = r["d"]
            else:
                cur.execute("SELECT MAX(target_date) AS d FROM pse_review_tasks WHERE owner = %s;", (owner,))
                r2 = cur.fetchone()
                td = r2["d"] if r2 and r2.get("d") else None

        if td is None:
            return {
                "kind": kind,
                "block_name": meta["block_name"],
                "block_abbr": meta["block_abbr"],
                "target_date": None,
                "codes": [],
                "code_count": 0,
            }

        if kind == "new":
            cur.execute(
                """
                SELECT code
                FROM pse_review_tasks
                WHERE owner = %s
                  AND target_date = %s
                  AND state <> 'withdrawn'
                  AND (sources && ARRAY['initial', 'first', 'returning', 'gap']::text[])
                ORDER BY position ASC, id ASC;
                """,
                (owner, td),
            )
        else:
            cur.execute(
                """
                SELECT code
                FROM pse_review_tasks
                WHERE owner = %s
                  AND target_date = %s
                  AND state = 'pending'
                ORDER BY CASE WHEN 'followup' = ANY(sources) THEN 0 ELSE 1 END ASC,
                         position ASC, id ASC;
                """,
                (owner, td),
            )
        raw_codes = [str(r["code"]) for r in cur.fetchall()]

    codes, dups = normalize_codes_dedup(raw_codes)
    return {
        "kind": kind,
        "block_name": meta["block_name"],
        "block_abbr": meta["block_abbr"],
        "target_date": td.isoformat(),
        "codes": codes,
        "code_count": len(codes),
        "duplicates_removed": dups,
    }


def reconcile_block_codes(
    expected_codes: Sequence[str],
    actual_codes: Sequence[str],
) -> dict[str, Any]:
    """对账网页队列名单与通达信板块实际代码列表（M3.1）。"""
    exp_list, exp_dups = normalize_codes_dedup(expected_codes)
    act_list, act_dups = normalize_codes_dedup(actual_codes)
    exp_set = set(exp_list)
    act_set = set(act_list)
    return {
        "matched": len(exp_set & act_set),
        "expected_count": len(exp_list),
        "actual_count": len(act_list),
        "missing_in_block": [c for c in exp_list if c not in act_set],
        "extra_in_block": [c for c in act_list if c not in exp_set],
        "expected_duplicates": exp_dups,
        "actual_duplicates": act_dups,
        "in_sync": (exp_set == act_set and act_dups == 0),
    }


def push_desktop_block(
    block_kind: str,
    *,
    target_date: date | str | None = None,
    owner: str = DEFAULT_OWNER,
) -> dict[str, Any]:
    """通过既有 tdx_bridge 推送 PSE 独立板块，不碰用户自建板块。"""
    payload = build_desktop_block_codes(block_kind, target_date=target_date, owner=owner)
    if not payload["codes"]:
        return {
            **payload,
            "pushed": False,
            "reason": "empty_codes",
            "job": None,
        }
    job = tdx_bridge.push_job(
        payload["codes"],
        block_name=payload["block_name"],
        block_abbr=payload["block_abbr"],
    )
    return {
        **payload,
        "pushed": True,
        "reason": None,
        "job": job,
    }


class FocusHandshakeState:
    """防错股切股握手状态机（线程安全，对应 M3.3 / 05 验收案例）。

    - select_task: 网页发出定位请求，递增 request_seq，进入 switching（禁止快捷评价）。
    - report_observed: 桌面端回报当前观测代码或超时/断线。
      - 若 request_seq < 当前 seq（迟到响应）→ 丢弃，不改当前任务！
      - 若观测代码与预期一致 → confirmed（允许快捷评价）。
      - 若观测代码与预期不符 → mismatch（暂停快捷评价，需人工确认或重新切股）。
      - 若 unreadable → manual_confirm（须用户在面板上显式确认）。
      - 若 timeout / disconnected → timeout / disconnected（停止自动推进）。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seq: int = 0
        self._state: dict[str, Any] = {
            "request_seq": 0,
            "task_id": None,
            "expected_code": None,
            "target_date": None,
            "expected_version": None,
            "observed_code": None,
            "link_state": "idle",
            "can_submit_shortcut": False,
            "updated_at": None,
            "last_message": None,
        }

    def select_task(
        self,
        *,
        task_id: str,
        code: str,
        target_date: str,
        expected_version: int,
        request_seq: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if request_seq is not None and int(request_seq) <= self._seq:
                # 丢弃迟到的定位请求
                snap = dict(self._state)
                snap["ignored"] = True
                snap["reason"] = "stale_request_seq"
                return snap
            self._seq = int(request_seq) if request_seq is not None else (self._seq + 1)
            self._state = {
                "request_seq": self._seq,
                "task_id": str(task_id),
                "expected_code": str(code).strip().lower(),
                "target_date": str(target_date)[:10],
                "expected_version": int(expected_version),
                "observed_code": None,
                "link_state": "switching",
                "can_submit_shortcut": False,
                "updated_at": time.time(),
                "last_message": "切股指令已发出，等待核对当前证券",
            }
            return dict(self._state)

    def report_observed(
        self,
        *,
        request_seq: int,
        observed_code: str | None = None,
        status: str = "observed",
        manual_confirmed: bool = False,
        message: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if int(request_seq) != self._seq:
                # 严格丢弃迟到响应，绝不修改当前任务
                snap = dict(self._state)
                snap["ignored"] = True
                snap["reason"] = "stale_response_dropped"
                return snap

            obs = str(observed_code).strip().lower() if observed_code else None
            expected = self._state.get("expected_code")
            st = str(status).strip().lower()

            if manual_confirmed:
                link_state = "confirmed"
                can_submit = True
                msg = message or f"已人工核对确认当前证券 {expected}"
            elif st in ("timeout", "disconnected"):
                link_state = st
                can_submit = False
                msg = message or ("通达信切股超时，已停止自动推进" if st == "timeout" else "桌面助手未连接，请使用网页复盘")
            elif st == "unreadable" or obs is None:
                link_state = "manual_confirm"
                can_submit = False
                msg = message or "无法可靠读取通达信当前代码，请人工核对后确认"
            elif expected and obs == expected:
                link_state = "confirmed"
                can_submit = True
                msg = message or f"已核对当前证券 {obs}"
            else:
                link_state = "mismatch"
                can_submit = False
                msg = message or f"证券不符：预期 {expected}，当前显示 {obs}，已禁止快捷评价"

            self._state["observed_code"] = obs
            self._state["link_state"] = link_state
            self._state["can_submit_shortcut"] = can_submit
            self._state["updated_at"] = time.time()
            self._state["last_message"] = msg
            out = dict(self._state)
            out["ignored"] = False
            return out

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)


# 进程级单例握手状态机
FOCUS_STATE = FocusHandshakeState()
