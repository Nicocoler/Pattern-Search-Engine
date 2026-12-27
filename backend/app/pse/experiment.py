"""对同一份截止日数据分别运行当前单条日线编排与临时副本。"""

import re
from datetime import timedelta

from backend.app.boll_pattern.edges import validate_pattern_edges
from backend.app.boll_pattern.repository import list_enabled_effective
from backend.app.market_pipeline import (
    CHART_WARMUP_BARS,
    prepare_scan_bars,
    prepare_scan_indicators,
    scan_load_calendar_days,
)
from backend.app.pse.common import (
    InvalidInputError,
    canonical_sha256,
    parse_date_strict,
)
from backend.app.pse.evidence import get_market_evidence
from backend.app.pse.matching import match_window
from backend.app.pse.replay import _bars_list_to_df
from backend.app.pse.research import selected
from backend.app.pse.snapshots import build_pattern_snapshot_definition


def _patterns():
    return list_enabled_effective("daily", read_only=True)


def _version(pattern):
    definition = build_pattern_snapshot_definition(pattern, expected_period="daily")
    return dict(definition, digest=canonical_sha256(definition))


def rules():
    return [_version(p) for p in _patterns()]


def _validate_regex(value):
    # 只允许平铺状态串，限制变长量词数，防止试验引入高开销回溯。
    token = r"(?:[LMHU]|\[[LMHU]{1,4}\])(?:[+*?]|\{\d{1,2}(?:,\d{0,2})?\})?"
    if not re.fullmatch(f"(?:{token})+", value) or len(re.findall(r"[+*?,]", value)) > 3:
        raise InvalidInputError("仅支持 LMHU、字符组和简单量词，变长量词不超过三个")
    try:
        if re.compile(value).match(""):
            raise InvalidInputError("编排不能匹配空串")
    except re.error as exc:
        raise InvalidInputError("量词范围无效") from exc


def experiment(ids, key, regex=None, min_total_days=None, denoise_min_len=None, digest=None):
    base = next((p for p in _patterns() if str(p["id"]) == key), None)
    if not base or (digest and _version(base)["digest"] != digest):
        raise InvalidInputError("日线编排已变更或停用，请刷新")
    if regex is not None and regex != base["regex"]:
        _validate_regex(regex)
    draft = dict(base)
    for field, value in [
        ("regex", regex),
        ("min_total_days", min_total_days),
        ("denoise_min_len", denoise_min_len),
    ]:
        if value is not None:
            draft[field] = value
    try:
        validate_pattern_edges(draft["regex"], draft.get("edges"))
    except ValueError as exc:
        raise InvalidInputError(str(exc)) from exc
    rows = []
    for sample in selected(ids)["samples"]:
        code, day = sample["code"], sample["as_of"]
        td = parse_date_strict(day)
        if sample["evidence_id"]:
            ev = get_market_evidence(int(sample["evidence_id"]))
            if ev["code"] != code or str(ev["as_of"])[:10] != day:
                raise InvalidInputError("冻结证据与样本不一致")
            start = td - timedelta(days=scan_load_calendar_days("daily", 60 + CHART_WARMUP_BARS))
            raw = [b for b in ev["payload"]["bars"] if str(start) <= str(b["date"])[:10] <= day]
            frame = prepare_scan_indicators(_bars_list_to_df(raw))
        else:
            frame = prepare_scan_bars(code, td, period="daily", lookback_bars=60 + CHART_WARMUP_BARS)
        row = {k: sample[k] for k in ("sample_id", "version", "code", "grade", "as_of", "origin")}
        rows.append(row)
        if frame is None or len(frame) < 25 or str(frame["date"].iloc[-1])[:10] != day:
            row["change"] = "insufficient"
            continue
        for field, pattern in [("before", base), ("after", draft)]:
            row[field] = [
                dict(start=str(m["start_date"])[:10], score=m["score"], states=m["matched_states"])
                for m in match_window(code, frame.copy(), [pattern], period="daily", window_bars=60)
                if str(m["end_date"])[:10] == day
            ]
        row["change"] = {
            (True, True): "retained",
            (False, True): "added",
            (True, False): "removed",
            (False, False): "missed",
        }[bool(row["before"]), bool(row["after"])]
    return dict(
        before=_version(base),
        after=_version(draft),
        items=rows,
        counts={
            k: sum(r["change"] == k for r in rows)
            for k in ("retained", "added", "removed", "missed", "insufficient")
        },
        lost_perfect=sum(r["change"] == "removed" and r["grade"] == "perfect" for r in rows),
        removed_reject=sum(r["change"] == "removed" and r["grade"] == "reject" for r in rows),
    )
