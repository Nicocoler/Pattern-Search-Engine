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
from backend.app.pse.queries import get_candidate_detail, list_run_candidates
from backend.app.pse.replay import build_replay_bars
from backend.app.pse.runner import execute_scan_run
from backend.app.pse.runs import (
    create_or_get_scan_run,
    get_scan_run,
    get_scan_run_by_request_id,
    list_scan_runs,
)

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
