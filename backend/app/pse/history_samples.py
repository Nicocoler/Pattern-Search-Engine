# -*- coding: utf-8 -*-
"""PSE M4 历史形态采集、精细区间、标签、附件与规则覆盖重放（M4.1～M4.4）。

业务边界：
1. 主动采集样本固定 origin='manual_history' 且 task_id=NULL，绝不改变日常认可率/完美率（B13）。
2. 草稿允许缺少截止日 as_of，保存后可随时补齐、修订与恢复。
3. 观察范围（visible）、重点区间（focus）、理想时间段（ideal）分开存储。
4. 按当前规则逐日重放为纯模拟读操作，不写 pse_daily_heads / pse_review_tasks / 旧结果表。
5. 当时视角（view='as_of'）严格先截断至 <= as_of 再聚合并计算 BOLL/MACD/KDJ（B17）。
"""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from datetime import date
from pathlib import Path
from typing import Any, Sequence

import pandas as pd
from psycopg2.extras import Json

from backend.app.boll_pattern.edges import apply_edge_filter_to_matches
from backend.app.boll_pattern.indicators import apply_indicator_filter_to_matches
from backend.app.boll_pattern.matcher import find_patterns_with_dates
from backend.app.boll_pattern.pct_b import calc_pct_b
from backend.app.boll_pattern.repository import normalize_bar_period
from backend.app.boll_pattern.scanner import BollPatternScanner
from backend.app.boll_pattern.scoring import score_match_detail_from_window
from backend.app.boll_pattern.zone import apply_denoise_to_states, state_string, zones_from_series
from backend.app.chart_subpane import apply_chart_subpanes, apply_kdj
from backend.app.core import db
from backend.app.core.timeutil import isoformat_beijing
from backend.app.indicator_engine.engine import apply_boll
from backend.app.market_pipeline import CHART_WARMUP_BARS, aggregate_ohlcv, prepare_scan_bars
from backend.app.pse.common import (
    DEFAULT_OWNER,
    InvalidInputError,
    NotFoundError,
    make_id_str,
    parse_date_strict,
)
from backend.app.pse.review_constants import VALID_GRADES, VALID_SAMPLE_STATES

VALID_INTERVAL_KINDS = frozenset({"visible", "focus", "ideal"})
VALID_ATTACHMENT_SOURCES = frozenset({"original_screenshot", "replay_image", "other"})
ALLOWED_IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024  # 10 MB

_DEFAULT_ATTACH_ROOT = Path(__file__).resolve().parents[3] / "data" / "pse_attachments"


def attachment_root() -> Path:
    env_dir = os.getenv("PSE_ATTACHMENT_DIR", "").strip()
    root = Path(env_dir) if env_dir else _DEFAULT_ATTACH_ROOT
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def _safe_filename(name: str) -> str:
    base = os.path.basename(str(name or "attachment.png")).strip()
    cleaned = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", base)
    return cleaned[:120] or "attachment.png"


def _format_sample_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "sample_id": make_id_str(row["id"]),
        "code": row["code"],
        "name": row.get("name") or "",
        "as_of": isoformat_beijing(row.get("as_of")),
        "origin": row["origin"],
        "grade": row.get("grade"),
        "note": row.get("note") or "",
        "view_state": row.get("view_state") or {},
        "state": row["state"],
        "version": int(row.get("version") or 1),
        "created_at": isoformat_beijing(row.get("created_at")),
        "updated_at": isoformat_beijing(row.get("updated_at")),
    }


def _format_interval_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "interval_id": make_id_str(row["id"]),
        "sample_id": make_id_str(row["sample_id"]),
        "kind": row["kind"],
        "start_date": isoformat_beijing(row["start_date"]),
        "end_date": isoformat_beijing(row["end_date"]),
        "note": row.get("note") or "",
    }


def _format_attachment_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "attachment_id": make_id_str(row["id"]),
        "sample_id": make_id_str(row["sample_id"]),
        "filename": row["filename"],
        "content_type": row["content_type"],
        "byte_size": int(row["byte_size"]),
        "sha256": row["sha256"],
        "source": row["source"],
        "contains_future": bool(row.get("contains_future")),
        "caption": row.get("caption") or "",
        "url": f"/api/pse/v1/attachments/{row['id']}",
        "created_at": isoformat_beijing(row.get("created_at")),
    }


def create_history_sample(
    *,
    code: str,
    grade: str | None = None,
    as_of: date | str | None = None,
    note: str = "",
    state: str | None = None,
    view_state: dict[str, Any] | None = None,
    owner: str = DEFAULT_OWNER,
) -> dict[str, Any]:
    """快速三步录入主动历史样本（草稿允许无截止日）。"""
    code_n = str(code or "").strip().lower()
    if not code_n:
        raise InvalidInputError("证券代码不能为空")
    grade_n = str(grade).strip().lower() if grade else None
    if grade_n is not None and grade_n not in VALID_GRADES:
        raise InvalidInputError(f"无效评价等级: {grade}")
    as_of_d = parse_date_strict(as_of) if as_of else None
    if state is None:
        state_n = "draft" if (as_of_d is None or grade_n is None) else "active"
    else:
        state_n = str(state).strip().lower()
    if state_n not in VALID_SAMPLE_STATES:
        raise InvalidInputError(f"无效样本状态: {state}")

    with db.db_cursor(dict_cursor=True) as (conn, cur):
        cur.execute(
            """
            INSERT INTO pse_review_samples (
                owner, task_id, candidate_id, evidence_id, code, as_of,
                origin, grade, note, view_state, state
            )
            VALUES (%s, NULL, NULL, NULL, %s, %s, 'manual_history', %s, %s, %s, %s)
            RETURNING *;
            """,
            (owner, code_n, as_of_d, grade_n, str(note or ""), Json(view_state or {}), state_n),
        )
        row = dict(cur.fetchone())
        cur.execute("SELECT name FROM stocks WHERE code = %s;", (code_n,))
        st = cur.fetchone()
        row["name"] = st["name"] if st else ""
        conn.commit()
    return _format_sample_row(row)


def list_history_samples(
    *,
    code: str | None = None,
    state: str | None = None,
    grade: str | None = None,
    limit: int = 50,
    offset: int = 0,
    owner: str = DEFAULT_OWNER,
) -> dict[str, Any]:
    if limit < 1 or limit > 200:
        raise InvalidInputError("limit 范围必须为 1～200")
    if offset < 0:
        raise InvalidInputError("offset 必须 >= 0")
    conds = ["s.owner = %s", "s.origin = 'manual_history'"]
    params: list[Any] = [owner]
    if code:
        conds.append("s.code = %s")
        params.append(str(code).strip().lower())
    if state:
        conds.append("s.state = %s")
        params.append(str(state).strip().lower())
    if grade:
        conds.append("s.grade = %s")
        params.append(str(grade).strip().lower())
    where_sql = " AND ".join(conds)

    with db.db_cursor(dict_cursor=True) as (_conn, cur):
        cur.execute(f"SELECT COUNT(*) AS total FROM pse_review_samples s WHERE {where_sql};", tuple(params))
        total = int(cur.fetchone()["total"])
        cur.execute(
            f"""
            SELECT s.*, COALESCE(st.name, '') AS name
            FROM pse_review_samples s
            LEFT JOIN stocks st ON st.code = s.code
            WHERE {where_sql}
            ORDER BY s.id DESC
            LIMIT %s OFFSET %s;
            """,
            tuple(params) + (int(limit), int(offset)),
        )
        items = [_format_sample_row(dict(r)) for r in cur.fetchall()]
    return {"items": items, "total": total, "limit": int(limit), "offset": int(offset)}


def get_history_sample_detail(sample_id: int, *, owner: str = DEFAULT_OWNER) -> dict[str, Any]:
    with db.db_cursor(dict_cursor=True) as (_conn, cur):
        cur.execute(
            """
            SELECT s.*, COALESCE(st.name, '') AS name
            FROM pse_review_samples s
            LEFT JOIN stocks st ON st.code = s.code
            WHERE s.id = %s AND s.owner = %s AND s.origin = 'manual_history';
            """,
            (int(sample_id), owner),
        )
        row = cur.fetchone()
        if row is None:
            raise NotFoundError(f"历史样本不存在: {sample_id}")
        cur.execute(
            "SELECT * FROM pse_review_intervals WHERE sample_id = %s ORDER BY kind ASC, start_date ASC, id ASC;",
            (int(sample_id),),
        )
        intervals = [_format_interval_row(dict(r)) for r in cur.fetchall()]
        cur.execute(
            """
            SELECT t.id, t.name, t.active
            FROM pse_review_sample_tags st
            JOIN pse_review_tags t ON t.id = st.tag_id
            WHERE st.sample_id = %s
            ORDER BY t.name ASC;
            """,
            (int(sample_id),),
        )
        tags = [{"tag_id": make_id_str(r["id"]), "name": r["name"], "active": bool(r["active"])} for r in cur.fetchall()]
        cur.execute(
            "SELECT * FROM pse_sample_attachments WHERE sample_id = %s ORDER BY id DESC;",
            (int(sample_id),),
        )
        attachments = [_format_attachment_row(dict(r)) for r in cur.fetchall()]
    out = _format_sample_row(dict(row))
    out["intervals"] = intervals
    out["tags"] = tags
    out["attachments"] = attachments
    return out


def update_history_sample(
    sample_id: int,
    *,
    as_of: date | str | None = None,
    clear_as_of: bool = False,
    grade: str | None = None,
    note: str | None = None,
    state: str | None = None,
    view_state: dict[str, Any] | None = None,
    owner: str = DEFAULT_OWNER,
) -> dict[str, Any]:
    with db.db_cursor(dict_cursor=True) as (conn, cur):
        cur.execute(
            "SELECT * FROM pse_review_samples WHERE id = %s AND owner = %s AND origin = 'manual_history' FOR UPDATE;",
            (int(sample_id), owner),
        )
        row = cur.fetchone()
        if row is None:
            raise NotFoundError(f"历史样本不存在: {sample_id}")
        cur_row = dict(row)
        new_as_of = None if clear_as_of else (parse_date_strict(as_of) if as_of is not None else cur_row.get("as_of"))
        if grade is not None:
            g_n = str(grade).strip().lower()
            if g_n not in VALID_GRADES:
                raise InvalidInputError(f"无效评价等级: {grade}")
            new_grade = g_n
        else:
            new_grade = cur_row.get("grade")
        new_note = str(note) if note is not None else str(cur_row.get("note") or "")
        if state is not None:
            s_n = str(state).strip().lower()
            if s_n not in VALID_SAMPLE_STATES:
                raise InvalidInputError(f"无效样本状态: {state}")
            new_state = s_n
        else:
            new_state = str(cur_row["state"])
        new_view = view_state if view_state is not None else (cur_row.get("view_state") or {})
        cur.execute(
            """
            UPDATE pse_review_samples
            SET as_of = %s,
                grade = %s,
                note = %s,
                state = %s,
                view_state = %s,
                updated_at = now(),
                version = version + 1
            WHERE id = %s;
            """,
            (new_as_of, new_grade, new_note, new_state, Json(new_view), int(sample_id)),
        )
        conn.commit()
    return get_history_sample_detail(sample_id, owner=owner)


def delete_history_sample(sample_id: int, *, owner: str = DEFAULT_OWNER) -> bool:
    """删除主动采集的历史样本及其关联区间、标签引用与附件文件（仅限 manual_history）。"""
    rel_paths: list[str] = []
    with db.db_cursor(dict_cursor=True) as (conn, cur):
        cur.execute(
            "SELECT id FROM pse_review_samples WHERE id = %s AND owner = %s AND origin = 'manual_history' FOR UPDATE;",
            (int(sample_id), owner),
        )
        if cur.fetchone() is None:
            raise NotFoundError(f"历史样本不存在: {sample_id}")
        cur.execute(
            "SELECT storage_rel_path FROM pse_sample_attachments WHERE sample_id = %s;",
            (int(sample_id),),
        )
        rel_paths = [str(r["storage_rel_path"]) for r in cur.fetchall()]
        cur.execute("DELETE FROM pse_sample_attachments WHERE sample_id = %s;", (int(sample_id),))
        cur.execute("DELETE FROM pse_review_sample_tags WHERE sample_id = %s;", (int(sample_id),))
        cur.execute("DELETE FROM pse_review_intervals WHERE sample_id = %s;", (int(sample_id),))
        cur.execute("DELETE FROM pse_review_samples WHERE id = %s AND origin = 'manual_history';", (int(sample_id),))
        conn.commit()

    root = attachment_root()
    for rel in rel_paths:
        full_path = (root / rel).resolve()
        if str(full_path).startswith(str(root)) and full_path.is_file():
            try:
                full_path.unlink()
            except Exception:
                pass
    return True


def replace_sample_intervals(
    sample_id: int,
    intervals: Sequence[dict[str, Any]],
    *,
    owner: str = DEFAULT_OWNER,
) -> list[dict[str, Any]]:
    """整体更新样本的三个精细区间（visible / focus / ideal）。"""
    cleaned: list[tuple[str, date, date, str]] = []
    for item in intervals:
        kind = str(item.get("kind") or "").strip().lower()
        if kind not in VALID_INTERVAL_KINDS:
            raise InvalidInputError(f"无效区间类型 kind: {kind}（仅支持 visible / focus / ideal）")
        sd = parse_date_strict(item["start_date"])
        ed = parse_date_strict(item["end_date"])
        if sd > ed:
            raise InvalidInputError(f"区间起始日 {sd} 不得晚于结束日 {ed}")
        cleaned.append((kind, sd, ed, str(item.get("note") or "")))

    with db.db_cursor(dict_cursor=True) as (conn, cur):
        cur.execute(
            "SELECT id FROM pse_review_samples WHERE id = %s AND owner = %s AND origin = 'manual_history';",
            (int(sample_id), owner),
        )
        if cur.fetchone() is None:
            raise NotFoundError(f"历史样本不存在: {sample_id}")
        cur.execute("DELETE FROM pse_review_intervals WHERE sample_id = %s;", (int(sample_id),))
        saved: list[dict[str, Any]] = []
        for kind, sd, ed, note in cleaned:
            cur.execute(
                """
                INSERT INTO pse_review_intervals (sample_id, kind, start_date, end_date, note)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING *;
                """,
                (int(sample_id), kind, sd, ed, note),
            )
            saved.append(_format_interval_row(dict(cur.fetchone())))
        conn.commit()
    return saved


def list_tags(*, owner: str = DEFAULT_OWNER) -> list[dict[str, Any]]:
    with db.db_cursor(dict_cursor=True) as (_conn, cur):
        cur.execute("SELECT id, name, active FROM pse_review_tags WHERE owner = %s ORDER BY name ASC;", (owner,))
        return [{"tag_id": make_id_str(r["id"]), "name": r["name"], "active": bool(r["active"])} for r in cur.fetchall()]


def create_or_get_tag(name: str, *, owner: str = DEFAULT_OWNER) -> dict[str, Any]:
    clean = str(name or "").strip()
    if not clean:
        raise InvalidInputError("标签名不能为空")
    with db.db_cursor(dict_cursor=True) as (conn, cur):
        cur.execute(
            """
            INSERT INTO pse_review_tags (owner, name, active)
            VALUES (%s, %s, true)
            ON CONFLICT (owner, name) DO UPDATE SET name = EXCLUDED.name
            RETURNING id, name, active;
            """,
            (owner, clean[:64]),
        )
        row = dict(cur.fetchone())
        conn.commit()
    return {"tag_id": make_id_str(row["id"]), "name": row["name"], "active": bool(row["active"])}


def set_sample_tags(
    sample_id: int,
    tag_ids: Sequence[int | str],
    *,
    owner: str = DEFAULT_OWNER,
) -> list[dict[str, Any]]:
    ids = sorted({int(t) for t in tag_ids})
    with db.db_cursor(dict_cursor=True) as (conn, cur):
        cur.execute(
            "SELECT id FROM pse_review_samples WHERE id = %s AND owner = %s AND origin = 'manual_history';",
            (int(sample_id), owner),
        )
        if cur.fetchone() is None:
            raise NotFoundError(f"历史样本不存在: {sample_id}")
        cur.execute("DELETE FROM pse_review_sample_tags WHERE sample_id = %s;", (int(sample_id),))
        for tid in ids:
            cur.execute("SELECT id FROM pse_review_tags WHERE id = %s AND owner = %s;", (tid, owner))
            if cur.fetchone() is None:
                raise NotFoundError(f"标签不存在: {tid}")
            cur.execute(
                "INSERT INTO pse_review_sample_tags (sample_id, tag_id) VALUES (%s, %s) ON CONFLICT DO NOTHING;",
                (int(sample_id), tid),
            )
        cur.execute(
            """
            SELECT t.id, t.name, t.active
            FROM pse_review_sample_tags st
            JOIN pse_review_tags t ON t.id = st.tag_id
            WHERE st.sample_id = %s
            ORDER BY t.name ASC;
            """,
            (int(sample_id),),
        )
        out = [{"tag_id": make_id_str(r["id"]), "name": r["name"], "active": bool(r["active"])} for r in cur.fetchall()]
        conn.commit()
    return out


def save_sample_attachment(
    sample_id: int,
    *,
    filename: str,
    content_type: str,
    content: bytes,
    source: str = "original_screenshot",
    contains_future: bool = True,
    caption: str = "",
    owner: str = DEFAULT_OWNER,
) -> dict[str, Any]:
    ct = str(content_type or "").strip().lower()
    if ct not in ALLOWED_IMAGE_TYPES:
        raise InvalidInputError(f"不支持的附件类型: {content_type}（仅支持 PNG/JPEG/WEBP/GIF）")
    if not content:
        raise InvalidInputError("附件内容为空")
    if len(content) > MAX_ATTACHMENT_BYTES:
        raise InvalidInputError("附件大小超过 10MB 限制")
    src = str(source or "original_screenshot").strip().lower()
    if src not in VALID_ATTACHMENT_SOURCES:
        raise InvalidInputError(f"无效附件来源: {source}")

    safe_name = _safe_filename(filename)
    ext = os.path.splitext(safe_name)[1].lower() or ".png"
    sha = hashlib.sha256(content).hexdigest()
    rel_path = f"{int(sample_id)}/{uuid.uuid4().hex}{ext}"

    root = attachment_root()
    full_path = (root / rel_path).resolve()
    if not str(full_path).startswith(str(root)):
        raise InvalidInputError("非法附件路径")

    with db.db_cursor(dict_cursor=True) as (conn, cur):
        cur.execute(
            "SELECT id FROM pse_review_samples WHERE id = %s AND owner = %s AND origin = 'manual_history';",
            (int(sample_id), owner),
        )
        if cur.fetchone() is None:
            raise NotFoundError(f"历史样本不存在: {sample_id}")

        full_path.parent.mkdir(parents=True, exist_ok=True)
        full_path.write_bytes(content)

        cur.execute(
            """
            INSERT INTO pse_sample_attachments (
                sample_id, owner, filename, content_type, byte_size,
                sha256, storage_rel_path, source, contains_future, caption
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *;
            """,
            (
                int(sample_id),
                owner,
                safe_name,
                ct,
                len(content),
                sha,
                rel_path,
                src,
                bool(contains_future),
                str(caption or ""),
            ),
        )
        row = dict(cur.fetchone())
        conn.commit()
    return _format_attachment_row(row)


def get_attachment_file(attachment_id: int, *, owner: str = DEFAULT_OWNER) -> tuple[Path, dict[str, Any]]:
    with db.db_cursor(dict_cursor=True) as (_conn, cur):
        cur.execute(
            "SELECT * FROM pse_sample_attachments WHERE id = %s AND owner = %s;",
            (int(attachment_id), owner),
        )
        row = cur.fetchone()
    if row is None:
        raise NotFoundError(f"附件不存在: {attachment_id}")
    r = dict(row)
    root = attachment_root()
    full_path = (root / r["storage_rel_path"]).resolve()
    if not str(full_path).startswith(str(root)) or not full_path.is_file():
        raise NotFoundError("附件文件缺失")
    return full_path, _format_attachment_row(r)


def delete_attachment(attachment_id: int, *, owner: str = DEFAULT_OWNER) -> bool:
    with db.db_cursor(dict_cursor=True) as (conn, cur):
        cur.execute(
            "DELETE FROM pse_sample_attachments WHERE id = %s AND owner = %s RETURNING storage_rel_path;",
            (int(attachment_id), owner),
        )
        row = cur.fetchone()
        if row is None:
            raise NotFoundError(f"附件不存在: {attachment_id}")
        rel_path = row["storage_rel_path"]
        conn.commit()
    root = attachment_root()
    full_path = (root / rel_path).resolve()
    if str(full_path).startswith(str(root)) and full_path.is_file():
        try:
            full_path.unlink()
        except Exception:
            pass
    return True


def replay_sample_against_current_rules(
    sample_id: int,
    *,
    window_bars: int = 60,
    owner: str = DEFAULT_OWNER,
) -> dict[str, Any]:
    """按当前启用日线编排逐日重放历史样本（M4.3）。

    纯模拟：绝不写入 pse_daily_heads、pse_review_tasks 或旧 pattern_match_result。
    明确区分：covered（范围内覆盖）/ missed（数据完整但未命中）/ insufficient_data（行情不足）。
    """
    detail = get_history_sample_detail(sample_id, owner=owner)
    code = str(detail["code"])
    ideal_list = [i for i in detail["intervals"] if i["kind"] == "ideal"]
    focus_list = [i for i in detail["intervals"] if i["kind"] == "focus"]

    if ideal_list:
        start_d = date.fromisoformat(ideal_list[0]["start_date"])
        end_d = date.fromisoformat(ideal_list[-1]["end_date"])
        range_source = "ideal"
    elif focus_list:
        start_d = date.fromisoformat(focus_list[0]["start_date"])
        end_d = date.fromisoformat(focus_list[-1]["end_date"])
        range_source = "focus"
    elif detail.get("as_of"):
        d_as = date.fromisoformat(str(detail["as_of"])[:10])
        start_d = d_as
        end_d = d_as
        range_source = "as_of"
    else:
        raise InvalidInputError("样本缺少截止日与理想/重点区间，无法重放")

    with db.db_cursor(dict_cursor=True) as (_conn, cur):
        cur.execute(
            """
            SELECT DISTINCT date FROM daily_bars
            WHERE code = %s AND date >= %s AND date <= %s
            ORDER BY date ASC;
            """,
            (code, start_d, end_d),
        )
        trading_days = [r["date"] for r in cur.fetchall()]

    scanner = BollPatternScanner()
    scanner.reload_config("daily")
    patterns = list(scanner.enabled_patterns or [])
    need_kdj = any(bool(p.get("indicators")) for p in patterns)

    if not trading_days:
        return {
            "sample_id": detail["sample_id"],
            "code": code,
            "range_source": range_source,
            "start_date": start_d.isoformat(),
            "end_date": end_d.isoformat(),
            "overall_status": "insufficient_data",
            "pattern_count": len(patterns),
            "days": [],
        }

    days_out: list[dict[str, Any]] = []
    any_covered = False
    any_missed = False

    for td in trading_days:
        df_full = prepare_scan_bars(code, td, period="daily", lookback_bars=int(window_bars) + CHART_WARMUP_BARS)
        if df_full is None or df_full.empty or len(df_full) < 25:
            days_out.append({"date": td.isoformat(), "status": "insufficient_data", "hits": []})
            continue

        if need_kdj:
            apply_kdj(df_full)
        win = df_full.tail(int(window_bars)).copy().reset_index(drop=True)
        dates = list(win["date"].tolist())
        closes = [float(x) for x in win["close"].tolist()]
        ks = list(win["k"].tolist()) if "k" in win.columns else []
        ds = list(win["d"].tolist()) if "d" in win.columns else []
        js = list(win["j"].tolist()) if "j" in win.columns else []
        pct_series = win["pct_b"]

        hits_today: list[dict[str, Any]] = []
        for pat in patterns:
            if normalize_bar_period(pat.get("period"), default="daily") != "daily":
                continue
            raw_zones = zones_from_series(pct_series, pat["zone_thresholds"])
            match_zones = apply_denoise_to_states(raw_zones, int(pat["denoise_min_len"]))
            s = state_string(match_zones)
            hits = find_patterns_with_dates(s, dates, [pat])
            edges = pat.get("edges") or []
            if edges:
                hits = apply_edge_filter_to_matches(hits, code=code, raw_zones=raw_zones, closes=closes, dates=dates, edges=edges)
            indicators = pat.get("indicators") or []
            if indicators:
                if not ks or len(ks) != len(dates):
                    hits = []
                else:
                    hits = apply_indicator_filter_to_matches(hits, ks=ks, ds=ds, js=js, dates=dates, indicators=indicators)
            for m in hits:
                score = None
                try:
                    sc = score_match_detail_from_window(m, win, df_full, zones_override=match_zones, zone_thresholds=pat["zone_thresholds"])
                    score = float(sc["score"])
                except Exception:
                    score = None
                hits_today.append({
                    "pattern_id": str(pat["id"]),
                    "pattern_name": str(pat.get("name") or pat["id"]),
                    "start_date": m["start_date"].isoformat() if hasattr(m["start_date"], "isoformat") else str(m["start_date"]),
                    "end_date": m["end_date"].isoformat() if hasattr(m["end_date"], "isoformat") else str(m["end_date"]),
                    "matched_states": m.get("matched_states", ""),
                    "score": score,
                })

        if hits_today:
            any_covered = True
            days_out.append({"date": td.isoformat(), "status": "covered", "hits": hits_today})
        else:
            any_missed = True
            days_out.append({"date": td.isoformat(), "status": "missed", "hits": []})

    if any_covered:
        overall = "covered"
    elif any_missed:
        overall = "missed"
    else:
        overall = "insufficient_data"

    return {
        "sample_id": detail["sample_id"],
        "code": code,
        "range_source": range_source,
        "start_date": start_d.isoformat(),
        "end_date": end_d.isoformat(),
        "overall_status": overall,
        "pattern_count": len(patterns),
        "days": days_out,
    }


def get_sample_bars(
    sample_id: int,
    *,
    period: str = "daily",
    view: str = "as_of",
    owner: str = DEFAULT_OWNER,
) -> dict[str, Any]:
    """历史样本 K 线重放（M4.4）。

    即使原截图含未来走势，view='as_of' 仍严格截断至 <= as_of 后再聚合与计算指标。
    """
    period_n = normalize_bar_period(period)
    view_n = str(view).strip().lower()
    if view_n not in ("as_of", "after"):
        raise InvalidInputError(f"无效 view 参数: {view}")

    detail = get_history_sample_detail(sample_id, owner=owner)
    if not detail.get("as_of"):
        raise InvalidInputError("样本尚未设置截止日 as_of，无法重放当时视角")
    as_of_d = date.fromisoformat(str(detail["as_of"])[:10])
    code = str(detail["code"])

    with db.db_cursor(dict_cursor=True) as (_conn, cur):
        if view_n == "as_of":
            cur.execute(
                """
                SELECT date, open, high, low, close, volume, amount, factor
                FROM daily_bars
                WHERE code = %s AND date <= %s AND date >= (%s::date - interval '420 days')
                ORDER BY date ASC;
                """,
                (code, as_of_d, as_of_d),
            )
        else:
            cur.execute(
                """
                SELECT date, open, high, low, close, volume, amount, factor
                FROM daily_bars
                WHERE code = %s AND date >= (%s::date - interval '420 days')
                ORDER BY date ASC;
                """,
                (code, as_of_d),
            )
        rows = [dict(r) for r in cur.fetchall()]

    if not rows:
        return {
            "sample_id": detail["sample_id"],
            "code": code,
            "as_of": as_of_d.isoformat(),
            "period": period_n,
            "view": view_n,
            "cutoff": as_of_d.isoformat() if view_n == "as_of" else None,
            "bars": [],
        }

    df = pd.DataFrame(rows)
    for col in ("open", "high", "low", "close"):
        df[col] = df[col].astype(float)
    df["volume"] = df["volume"].fillna(0).astype(int)
    agg = aggregate_ohlcv(df, period_n)  # type: ignore[arg-type]
    apply_boll(agg)
    if "boll_upper" in agg.columns and "boll_lower" in agg.columns:
        agg["pct_b"] = calc_pct_b(agg["close"], agg["boll_lower"], agg["boll_upper"])
    apply_chart_subpanes(agg)

    def _f(v: Any, d: int = 4) -> float | None:
        return None if v is None or pd.isna(v) else round(float(v), d)

    out_bars = []
    for _, r in agg.iterrows():
        dv = r["date"]
        out_bars.append({
            "date": dv.isoformat() if hasattr(dv, "isoformat") else str(dv)[:10],
            "open": _f(r.get("open")),
            "high": _f(r.get("high")),
            "low": _f(r.get("low")),
            "close": _f(r.get("close")),
            "volume": int(r["volume"]) if not pd.isna(r.get("volume")) else 0,
            "boll_mid": _f(r.get("boll_mid")),
            "boll_upper": _f(r.get("boll_upper")),
            "boll_lower": _f(r.get("boll_lower")),
            "pct_b": _f(r.get("pct_b"), 6),
            "dif": _f(r.get("dif")),
            "dea": _f(r.get("dea")),
            "macd": _f(r.get("macd")),
            "k": _f(r.get("k")),
            "d": _f(r.get("d")),
            "j": _f(r.get("j")),
        })

    return {
        "sample_id": detail["sample_id"],
        "code": code,
        "as_of": as_of_d.isoformat(),
        "period": period_n,
        "view": view_n,
        "cutoff": as_of_d.isoformat() if view_n == "as_of" else (out_bars[-1]["date"] if out_bars else None),
        "bars": out_bars,
    }
