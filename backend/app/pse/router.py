# -*- coding: utf-8 -*-
"""PSE M1 FastAPI 路由（前缀 /api/pse/v1）。

契约见 docs/选股进化/08-API接口契约.md。
统一信封：
  成功：{"success": true, "data": ..., "error": null}
  失败：{"success": false, "data": null, "error": {"code": ..., "message": ..., "current": ...}}
"""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from backend.app.core import db
from backend.app.core.config import settings
from backend.app.core.timeutil import today_beijing
from backend.app.pse.common import (
    DEFAULT_END_WITHIN,
    DEFAULT_PERIOD,
    DEFAULT_WINDOW_BARS,
    SCOPE_DAILY_MARKET_V1,
    SCOPE_RESEARCH_PREFIX,
    InvalidInputError,
    PseError,
    PublicationDisabledError,
    compute_request_hash,
    make_manual_request_id,
    parse_date_strict,
    parse_id_int,
)
from backend.app.pse.desktop_bridge import (
    FOCUS_STATE,
    build_desktop_block_codes,
    push_desktop_block,
    reconcile_block_codes,
)
from backend.app.pse.queries import get_candidate_detail, list_run_candidates
from backend.app.pse.replay import build_replay_bars
from backend.app.pse.reviews import (
    get_preferences,
    get_review_detail,
    list_review_history,
    list_reviews,
    perform_review_action,
    update_preferences,
)
from backend.app.pse.runner import execute_scan_run
from backend.app.pse.runs import (
    create_or_get_scan_run,
    get_scan_run,
    get_scan_run_by_request_id,
    list_scan_runs,
)
from backend.app.pse.stats import compute_daily_stats

router = APIRouter(prefix="/api/pse/v1", tags=["PSE"])


def _ok(data: Any, *, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"success": True, "data": data, "error": None},
    )


def _err(ex: PseError) -> JSONResponse:
    body: dict[str, Any] = {
        "code": ex.code,
        "message": ex.message,
    }
    if ex.current is not None:
        body["current"] = ex.current
    return JSONResponse(
        status_code=ex.http_status,
        content={"success": False, "data": None, "error": body},
    )


class CreateRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op_id: UUID
    purpose: Literal["formal", "research"] = "research"
    trade_date: str | None = None
    period: Literal["daily", "weekly", "monthly"] = DEFAULT_PERIOD  # type: ignore[assignment]
    window_bars: int = Field(default=DEFAULT_WINDOW_BARS, gt=0, le=500)
    end_within: int = Field(default=DEFAULT_END_WITHIN, gt=0, le=60)
    codes: list[str] | None = None


def _resolve_latest_trade_date():
    with db.db_cursor(dict_cursor=True) as (_conn, cur):
        cur.execute("SELECT MAX(date) AS d FROM daily_bars;")
        row = cur.fetchone()
    if row and row.get("d"):
        return row["d"]
    return today_beijing()


def _run_background_safe(run_id: int) -> None:
    try:
        execute_scan_run(run_id)
    except Exception:
        # runner 内已将状态落库为 failed
        pass


@router.post("/runs")
def post_run(body: CreateRunRequest, background_tasks: BackgroundTasks):
    try:
        req_id = make_manual_request_id(str(body.op_id))
        purpose = body.purpose
        period = body.period
        if purpose == "formal" and not settings.PSE_PUBLICATION_ENABLED:
            # 拒绝时不得占用成功操作键
            raise PublicationDisabledError("正式发布开关未开启（PSE_PUBLICATION_ENABLED=false）")
        if purpose == "formal" and body.codes:
            raise InvalidInputError("formal 正式批次不允许传入 codes 子集")
        if purpose == "formal" and period != "daily":
            raise InvalidInputError("formal 正式批次仅允许 daily 周期")

        scope = SCOPE_DAILY_MARKET_V1 if purpose == "formal" else f"{SCOPE_RESEARCH_PREFIX}{period}_v1"

        # 优先检查是否已有同 request_id 记录，避免重试时重新解析最新交易日
        existing = get_scan_run_by_request_id(req_id)
        if existing is not None:
            td = parse_date_strict(body.trade_date) if body.trade_date else parse_date_strict(existing["trade_date"])
            expected_hash = compute_request_hash(
                origin="manual",
                purpose=purpose,
                scope=scope,
                trade_date=td,
                period=period,
                window_bars=body.window_bars,
                end_within=body.end_within,
                codes=body.codes,
            )
            if existing["request_hash"] != expected_hash:
                return _err(
                    PseError(
                        "相同 op_id 但请求内容不一致",
                        code="IDEMPOTENCY_CONFLICT",
                        http_status=409,
                        current=existing,
                    )
                )
            return _ok(
                {"run_id": existing["run_id"], "status": existing["status"]},
                status_code=202,
            )

        td = parse_date_strict(body.trade_date) if body.trade_date else _resolve_latest_trade_date()
        run, created = create_or_get_scan_run(
            request_id=req_id,
            origin="manual",
            purpose=purpose,
            scope=scope,
            trade_date=td,
            period=period,
            window_bars=body.window_bars,
            end_within=body.end_within,
            codes=body.codes,
        )
        if created:
            background_tasks.add_task(_run_background_safe, int(run["run_id"]))
        return _ok({"run_id": run["run_id"], "status": run["status"]}, status_code=202)
    except PseError as ex:
        return _err(ex)


@router.get("/runs")
def get_runs(
    trade_date: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=50),
    offset: int = Query(default=0),
):
    try:
        data = list_scan_runs(
            trade_date=trade_date,
            status=status,
            limit=limit,
            offset=offset,
        )
        return _ok(data)
    except PseError as ex:
        return _err(ex)


@router.get("/runs/{run_id}")
def get_run_detail(run_id: str):
    try:
        rid = parse_id_int(run_id, field_name="run_id")
        return _ok(get_scan_run(rid))
    except PseError as ex:
        return _err(ex)


@router.get("/runs/{run_id}/candidates")
def get_run_candidates(
    run_id: str,
    group: str = Query(default="all"),
    limit: int = Query(default=50),
    offset: int = Query(default=0),
):
    try:
        rid = parse_id_int(run_id, field_name="run_id")
        return _ok(list_run_candidates(rid, group=group, limit=limit, offset=offset))
    except PseError as ex:
        return _err(ex)


@router.get("/candidates/{candidate_id}")
def get_candidate(candidate_id: str):
    try:
        cid = parse_id_int(candidate_id, field_name="candidate_id")
        return _ok(get_candidate_detail(cid))
    except PseError as ex:
        return _err(ex)


@router.get("/evidence/{evidence_id}/bars")
def get_evidence_bars(
    evidence_id: str,
    period: str = Query(default="daily"),
    view: str = Query(default="as_of"),
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
):
    try:
        eid = parse_id_int(evidence_id, field_name="evidence_id")
        data = build_replay_bars(
            eid,
            period=period,
            view=view,
            from_date=from_date,
            to_date=to_date,
        )
        return _ok(data)
    except PseError as ex:
        return _err(ex)


# -----------------------------------------------------------------------------
# M2 每日复盘工作台、偏好与统计
# -----------------------------------------------------------------------------


class ReviewActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op_id: UUID
    expected_version: int = Field(ge=1)
    target_date: str
    code: str
    candidate_id: str | None = None
    evidence_id: str
    client: Literal["web", "desktop"] = "web"
    action: Literal["rate", "skip", "reopen", "undo", "annotate", "schedule", "cancel_schedule"]
    grade: Literal["perfect", "good", "near", "reject"] | None = None
    note: str | None = None
    view_state: dict[str, Any] | None = None
    revision_id: str | None = None
    kind: Literal["once", "continuous"] | None = None
    offset_sessions: int | None = None
    due_date: str | None = None
    followup_id: str | None = None


class PreferencesPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op_id: UUID
    expected_version: int = Field(ge=1)
    auto_near: bool | None = None
    blind: bool | None = None
    layout: dict[str, Any] | None = None


@router.get("/reviews")
def get_reviews(
    target_date: str | None = Query(default=None),
    state: str | None = Query(default=None),
    source: str | None = Query(default=None),
    pattern_key: str | None = Query(default=None),
    group: str = Query(default="today"),
    limit: int = Query(default=50),
    offset: int = Query(default=0),
):
    try:
        return _ok(
            list_reviews(
                target_date=target_date,
                state=state,
                source=source,
                pattern_key=pattern_key,
                group=group,
                limit=limit,
                offset=offset,
            )
        )
    except PseError as ex:
        return _err(ex)


@router.get("/reviews/{task_id}")
def get_review(task_id: str):
    try:
        tid = parse_id_int(task_id, field_name="task_id")
        return _ok(get_review_detail(tid))
    except PseError as ex:
        return _err(ex)


@router.post("/reviews/{task_id}/actions")
def post_review_action(task_id: str, body: ReviewActionRequest):
    try:
        tid = parse_id_int(task_id, field_name="task_id")
        cid = parse_id_int(body.candidate_id, field_name="candidate_id") if body.candidate_id is not None else None
        eid = parse_id_int(body.evidence_id, field_name="evidence_id")
        rev_id = parse_id_int(body.revision_id, field_name="revision_id") if body.revision_id is not None else None
        fu_id = parse_id_int(body.followup_id, field_name="followup_id") if body.followup_id is not None else None
        data = perform_review_action(
            tid,
            op_id=str(body.op_id),
            expected_version=body.expected_version,
            target_date=body.target_date,
            code=body.code,
            candidate_id=cid,
            evidence_id=eid,
            client=body.client,
            action=body.action,
            grade=body.grade,
            note=body.note,
            view_state=body.view_state,
            revision_id=rev_id,
            kind=body.kind,
            offset_sessions=body.offset_sessions,
            due_date=body.due_date,
            followup_id=fu_id,
        )
        return _ok(data)
    except PseError as ex:
        return _err(ex)


@router.get("/reviews/{task_id}/history")
def get_review_history(
    task_id: str,
    limit: int = Query(default=50),
    offset: int = Query(default=0),
):
    try:
        tid = parse_id_int(task_id, field_name="task_id")
        return _ok(list_review_history(tid, limit=limit, offset=offset))
    except PseError as ex:
        return _err(ex)


@router.get("/preferences")
def read_preferences():
    try:
        return _ok(get_preferences())
    except PseError as ex:
        return _err(ex)


@router.patch("/preferences")
def patch_preferences(body: PreferencesPatchRequest):
    try:
        data = update_preferences(
            op_id=str(body.op_id),
            expected_version=body.expected_version,
            auto_near=body.auto_near,
            blind=body.blind,
            layout=body.layout,
        )
        return _ok(data)
    except PseError as ex:
        return _err(ex)


@router.get("/stats/daily")
def get_daily_stats(
    target_date: str | None = Query(default=None),
    scope: str = Query(default="workload"),
    run_id: str | None = Query(default=None),
):
    try:
        rid = parse_id_int(run_id, field_name="run_id") if run_id is not None else None
        return _ok(compute_daily_stats(target_date=target_date, scope=scope, run_id=rid))
    except PseError as ex:
        return _err(ex)


# -----------------------------------------------------------------------------
# M3 桌面复盘助手桥接（L1 独立板块同步/对账 + L3/L4 防错股握手）
# -----------------------------------------------------------------------------


class DesktopBlockPushRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["new", "pending"] = "pending"
    target_date: str | None = None


class DesktopBlockReconcileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["new", "pending"] = "pending"
    target_date: str | None = None
    actual_codes: list[str] = Field(default_factory=list)


class DesktopFocusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str
    code: str
    target_date: str
    expected_version: int = Field(ge=1)
    request_seq: int | None = None


class DesktopFocusReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_seq: int = Field(ge=1)
    observed_code: str | None = None
    status: Literal["observed", "timeout", "disconnected", "unreadable"] = "observed"
    manual_confirmed: bool = False
    message: str | None = None


@router.get("/desktop/blocks/preview")
def desktop_block_preview(
    kind: Literal["new", "pending"] = Query(default="pending"),
    target_date: str | None = Query(default=None),
):
    try:
        return _ok(build_desktop_block_codes(kind, target_date=target_date))
    except PseError as ex:
        return _err(ex)


@router.post("/desktop/blocks/push")
def desktop_block_push(body: DesktopBlockPushRequest):
    try:
        return _ok(push_desktop_block(body.kind, target_date=body.target_date))
    except PseError as ex:
        return _err(ex)


@router.post("/desktop/blocks/reconcile")
def desktop_block_reconcile(body: DesktopBlockReconcileRequest):
    try:
        expected = build_desktop_block_codes(body.kind, target_date=body.target_date)
        report = reconcile_block_codes(expected["codes"], body.actual_codes)
        return _ok({
            "kind": body.kind,
            "block_name": expected["block_name"],
            "target_date": expected["target_date"],
            **report,
        })
    except PseError as ex:
        return _err(ex)


@router.get("/desktop/status")
def desktop_status():
    from backend.app import tdx_bridge

    return _ok({
        "bridge": tdx_bridge.status(),
        "focus": FOCUS_STATE.snapshot(),
    })


@router.post("/desktop/focus")
def desktop_focus(body: DesktopFocusRequest):
    try:
        parse_id_int(body.task_id, field_name="task_id")
        return _ok(
            FOCUS_STATE.select_task(
                task_id=body.task_id,
                code=body.code,
                target_date=body.target_date,
                expected_version=body.expected_version,
                request_seq=body.request_seq,
            )
        )
    except PseError as ex:
        return _err(ex)


@router.post("/desktop/focus/report")
def desktop_focus_report(body: DesktopFocusReportRequest):
    return _ok(
        FOCUS_STATE.report_observed(
            request_seq=body.request_seq,
            observed_code=body.observed_code,
            status=body.status,
            manual_confirmed=body.manual_confirmed,
            message=body.message,
        )
    )
