# -*- coding: utf-8 -*-
"""PSE 选股进化系统公共常量、规范化哈希与异常定义。"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from backend.app.core.timeutil import isoformat_beijing

SCOPE_DAILY_MARKET_V1 = "daily_market_v1"
SCOPE_DAILY_MARKET_EW1_V1 = "daily_market_ew1_v1"
DEFAULT_FORMAL_SCOPE = SCOPE_DAILY_MARKET_EW1_V1
SCOPE_RESEARCH_PREFIX = "research_"
DEFAULT_OWNER = "local"
DEFAULT_PERIOD = "daily"
DEFAULT_WINDOW_BARS = 60
DEFAULT_END_WITHIN = 1
SCHEMA_VERSION = 1

VALID_ORIGINS = frozenset({"daemon", "web_sync", "manual"})
VALID_PURPOSES = frozenset({"formal", "research"})
VALID_PERIODS = frozenset({"daily", "weekly", "monthly"})
VALID_RUN_STATUSES = frozenset({
    "queued",
    "running",
    "ready",
    "published",
    "failed",
    "partial",
    "superseded",
    "completed",
})
VALID_MEMBER_OUTCOMES = frozenset({"pending", "ok", "skipped", "error"})
VALID_CANDIDATE_STATUSES = frozenset({"initial", "first", "returning", "continuing", "gap"})
VALID_EVIDENCE_MODES = frozenset({"frozen", "rebuilt"})

ALLOWED_RUN_TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset({"running", "failed", "superseded"}),
    "running": frozenset({"ready", "failed", "partial", "completed", "superseded"}),
    "ready": frozenset({"published", "failed", "superseded", "completed"}),
    "published": frozenset({"superseded"}),
    "partial": frozenset(),
    "failed": frozenset(),
    "superseded": frozenset(),
    "completed": frozenset(),
}


class PseError(Exception):
    """PSE 业务异常基类，对应 08-API接口契约 错误码。"""

    code: str = "INTERNAL_ERROR"
    http_status: int = 500

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        http_status: int | None = None,
        current: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if http_status is not None:
            self.http_status = http_status
        self.current = current


class IdempotencyConflictError(PseError):
    code = "IDEMPOTENCY_CONFLICT"
    http_status = 409


class VersionConflictError(PseError):
    code = "VERSION_CONFLICT"
    http_status = 409


class TargetMismatchError(PseError):
    code = "TARGET_MISMATCH"
    http_status = 409


class StaleRunError(PseError):
    code = "STALE_RUN"
    http_status = 409


class PublicationDisabledError(PseError):
    code = "PUBLICATION_DISABLED"
    http_status = 409


class NotFoundError(PseError):
    code = "NOT_FOUND"
    http_status = 404


class InvalidInputError(PseError):
    code = "INVALID_INPUT"
    http_status = 422


class DataUnavailableError(PseError):
    code = "DATA_UNAVAILABLE"
    http_status = 503


def _json_default(obj: Any) -> Any:
    if isinstance(obj, datetime):
        return isoformat_beijing(obj)
    if isinstance(obj, date):
        return obj.isoformat()
    if isinstance(obj, Decimal):
        # 避免 float 尾差影响摘要稳定性
        return format(obj.normalize(), "f")
    if isinstance(obj, (set, frozenset)):
        return sorted(obj)
    raise TypeError(f"Unsupported type for canonical JSON: {type(obj).__name__}")


def canonical_json(data: Any) -> str:
    """生成键序固定、紧凑无空格的规范化 JSON 字符串。"""
    return json.dumps(
        data,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=_json_default,
    )


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_sha256(data: Any) -> str:
    return sha256_hex(canonical_json(data))


def normalize_codes(codes: list[str] | tuple[str, ...] | set[str] | None) -> list[str] | None:
    if codes is None:
        return None
    normalized = sorted({str(c).strip().lower() for c in codes if str(c).strip()})
    return normalized


def normalize_date_str(value: date | str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    s = str(value).strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError as ex:
        raise InvalidInputError(f"无效日期格式: {value}") from ex


def parse_date_strict(value: date | str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    try:
        return date.fromisoformat(s)
    except ValueError as ex:
        raise InvalidInputError(f"无效日期格式: {value}") from ex


def compute_request_hash(
    *,
    origin: str,
    purpose: str,
    scope: str,
    trade_date: date | str | None,
    period: str,
    window_bars: int,
    end_within: int,
    codes: list[str] | tuple[str, ...] | None = None,
) -> str:
    """计算规范化扫描请求摘要（排除发起时刻与后续运行状态）。"""
    payload = {
        "schema_version": SCHEMA_VERSION,
        "origin": str(origin).strip().lower(),
        "purpose": str(purpose).strip().lower(),
        "scope": str(scope).strip(),
        "trade_date": normalize_date_str(trade_date),
        "period": str(period).strip().lower(),
        "window_bars": int(window_bars),
        "end_within": int(end_within),
        "codes": normalize_codes(codes),
    }
    return canonical_sha256(payload)


def make_auto_request_id(sync_event_id: str, scope: str = SCOPE_DAILY_MARKET_V1) -> str:
    """自动同步请求键：由上游同步事件 ID 与范围构成，不使用进程号或当前秒。"""
    event_id = str(sync_event_id).strip()
    if not event_id:
        raise InvalidInputError("sync_event_id 不能为空")
    return f"auto:{scope}:{event_id}"


def make_manual_request_id(op_id: str) -> str:
    """手动请求键：由客户端 op_id 派生。"""
    oid = str(op_id).strip().lower()
    if not oid:
        raise InvalidInputError("op_id 不能为空")
    return f"manual:{oid}"


def initial_run_counts() -> dict[str, int]:
    return {
        "pool": 0,
        "ok": 0,
        "skipped": 0,
        "errors": 0,
        "matches": 0,
        "candidates": 0,
    }


def make_id_str(value: Any) -> str | None:
    if value is None:
        return None
    return str(int(value))


def parse_id_int(value: str | int, *, field_name: str = "id") -> int:
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError) as ex:
        raise InvalidInputError(f"无效的 {field_name}: {value}") from ex
    if n <= 0:
        raise InvalidInputError(f"{field_name} 必须为正整数")
    return n


def scope_lock_key(scope: str) -> int:
    """将 scope 映射为稳定的 PostgreSQL advisory lock 64-bit 有符号整数。"""
    digest = hashlib.sha256(f"pse_publish:{scope}".encode("utf-8")).digest()
    val = int.from_bytes(digest[:8], byteorder="big", signed=True)
    return val
