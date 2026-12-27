"""只读样本中心和截止日研究清单。一个任务或一个主动样本只占一行。"""

from collections import Counter
from itertools import combinations

from backend.app.core import db
from backend.app.pse.common import (
    DEFAULT_FORMAL_SCOPE,
    DEFAULT_OWNER,
    InvalidInputError,
    NotFoundError,
    canonical_sha256,
    parse_date_strict,
    parse_id_int,
)
from backend.app.pse.history_samples import get_history_sample_detail, get_sample_bars
from backend.app.pse.replay import build_replay_bars
from backend.app.pse.review_constants import APPROVED_GRADES, VALID_GRADES
from backend.app.pse.stats import compute_daily_stats

_BASE = """
WITH records AS (
    SELECT s.id sample_id, s.version, s.task_id, s.candidate_id, s.evidence_id,
           s.code,s.as_of,s.origin,s.grade,s.note,t.sources
    FROM pse_review_samples s LEFT JOIN pse_review_tasks t ON t.id=s.task_id
    WHERE s.owner=%s AND s.state='active' AND s.as_of IS NOT NULL AND s.grade IS NOT NULL
    UNION ALL
    SELECT NULL,NULL,t.id,t.candidate_id,t.evidence_id,t.code,t.target_date,
           CASE WHEN t.candidate_id IS NULL THEN 'followup' ELSE 'daily' END,
           t.state,COALESCE((SELECT note FROM pse_review_samples WHERE task_id=t.id),''),t.sources
    FROM pse_review_tasks t WHERE t.owner=%s AND t.state IN ('pending','skipped')
        AND NOT EXISTS (SELECT 1 FROM pse_review_samples s WHERE s.task_id=t.id
                        AND s.state='active' AND s.grade IS NOT NULL)
), filtered AS (
    SELECT r.*,st.name,c.run_id,c.rank_all,c.rank_new,c.score,c.best_match_id,
           e.source_version,e.digest evidence_digest,e.mode
    FROM records r LEFT JOIN stocks st ON st.code=r.code
    LEFT JOIN pse_scan_candidates c ON c.id=r.candidate_id
    LEFT JOIN pse_market_evidence e ON e.id=r.evidence_id
    WHERE {where}
)
"""
_FIELDS = """
SELECT sample_id::text,version,task_id::text,candidate_id::text,evidence_id::text,
       code,as_of::text,origin,grade,note,sources,name,run_id::text,rank_all,rank_new,
       score::float,best_match_id::text,source_version,evidence_digest,mode,
       (SELECT id::text FROM pse_review_revisions WHERE sample_id=f.sample_id
        ORDER BY pse_review_revisions.id DESC LIMIT 1) revision_id,
       ARRAY(SELECT DISTINCT p.name || ' · ' || left(p.digest,10)
             FROM pse_scan_matches m JOIN pse_scan_pattern_snapshots p ON p.id=m.pattern_snapshot_id
             WHERE m.run_id=f.run_id AND m.code=f.code AND m.eligible ORDER BY 1) patterns
FROM filtered f ORDER BY f.as_of DESC,f.code,f.sample_id DESC,f.task_id DESC
"""


def search_samples(
    *, start="", end="", stock="", origin="", grade="", pattern="", digest="", limit=40, offset=0, ids=None
):
    filters = dict(
        start=start, end=end, stock=stock, origin=origin, grade=grade, pattern=pattern, digest=digest
    )
    where, args = ["TRUE"], [DEFAULT_OWNER, DEFAULT_OWNER]
    if start and end and parse_date_strict(start) > parse_date_strict(end):
        raise InvalidInputError("起始日须在截止日或之前")
    for value, op in [(start, ">="), (end, "<=")]:
        if value:
            where.append(f"r.as_of {op} %s")
            args.append(parse_date_strict(value))
    if stock:
        where.append("(strpos(lower(r.code),lower(%s))>0 OR strpos(st.name,%s)>0)")
        args.extend([stock, stock])
    if origin:
        where.append("r.origin=%s")
        args.append(origin)
    if pattern or digest:
        where.append("""EXISTS (SELECT 1 FROM pse_scan_matches m
            JOIN pse_scan_pattern_snapshots p ON p.id=m.pattern_snapshot_id
            WHERE m.run_id=c.run_id AND m.code=c.code AND m.eligible
            AND (strpos(lower(p.name),lower(%s))>0 OR p.pattern_key=%s)
            AND starts_with(p.digest,lower(%s)))""")
        args.extend([pattern, pattern, digest])
    if ids is not None:
        where.append("r.sample_id=ANY(%s)")
        args.append(ids)
    # 等级导航在日期、证券等筛选范围内计数，切换等级时仍能看到其他分组。
    with db.db_cursor(dict_cursor=True) as (_, cur):
        groups = {}
        if ids is None:
            cur.execute(
                _BASE.format(where=" AND ".join(where))
                + """SELECT DISTINCT ON (grade) grade, count(*) OVER (PARTITION BY grade) AS count,
                           sample_id::text AS latest
                     FROM filtered ORDER BY grade, as_of DESC, code, filtered.sample_id DESC""",
                args,
            )
            groups = {r["grade"]: dict(count=r["count"], latest=r["latest"]) for r in cur.fetchall()}
        if grade == "rated":
            where.append("r.sample_id IS NOT NULL")
        elif grade:
            where.append("r.grade=%s")
            args.append(grade)
        sql = _BASE.format(where=" AND ".join(where))
        cur.execute(
            sql
            + """SELECT count(*) total,count(distinct code) stocks,
            count(candidate_id) candidates, count(*) FILTER (WHERE grade='perfect') perfect,
            count(*) FILTER (WHERE grade='good') good,count(*) FILTER (WHERE grade='near') near,
            count(*) FILTER (WHERE grade='reject') reject,count(*) FILTER (WHERE grade='skipped') skipped,
            count(*) FILTER (WHERE grade='pending') pending FROM filtered""",
            args,
        )
        summary = dict(cur.fetchone())
        if ids is None:
            summary["groups"] = groups
        cur.execute(sql + _FIELDS + " LIMIT %s OFFSET %s", [*args, limit, offset])
        return dict(summary, filters=filters, items=[dict(r) for r in cur.fetchall()])


def selected(ids):
    keys = [parse_id_int(i) for i in ids]
    if not 1 <= len(keys) <= 40 or len(set(keys)) != len(keys):
        raise InvalidInputError("请选择 1～40 个不同样本")
    data = search_samples(ids=keys)
    by_id = {int(r["sample_id"]): r for r in data.pop("items")}
    if len(by_id) != len(keys):
        raise NotFoundError("部分样本不存在或已失效，请重新筛选")
    data["filters"] = {"ids": list(map(str, keys))}
    return dict(data, samples=[by_id[i] for i in keys])


def export_samples(ids, period="daily"):
    out = selected(ids)
    for row in out["samples"]:
        sid = int(row["sample_id"])
        row.update(matches=[], intervals=[], tags=[], attachments=[], after_attachments=[])
        if row["origin"] == "manual_history":
            detail = get_history_sample_detail(sid)
            if detail["version"] != row["version"]:
                raise InvalidInputError("样本版本已变更，请刷新")
            row.update(intervals=detail["intervals"], tags=detail["tags"], mode="rebuilt")
            for att in detail["attachments"]:
                if att["contains_future"]:
                    row["after_attachments"].append(
                        {k: att[k] for k in ("attachment_id", "contains_future", "source", "sha256")}
                    )
                else:
                    row["attachments"].append(att)
            chart = get_sample_bars(sid, period=period, view="as_of")
        else:
            chart = build_replay_bars(
                int(row["evidence_id"]), period=period, view="as_of", to_date=row["as_of"]
            )
        if chart["code"] != row["code"] or chart["cutoff"] != row["as_of"]:
            raise InvalidInputError("样本与图表截止日或证券不一致，请刷新")
        row.update(chart=chart, chart_digest=canonical_sha256(chart))
        if row["mode"] == "rebuilt" and not row["source_version"]:
            row["source_version"] = "rebuilt:" + row["chart_digest"]
        if row["run_id"]:
            with db.db_cursor(dict_cursor=True) as (_, cur):
                cur.execute(
                    """SELECT m.id::text match_id,p.id::text snapshot_id,p.pattern_key,
                    p.name,p.digest,p.definition,m.start_date::text,m.end_date::text,
                    m.eligible,m.score::float,m.details
                    FROM pse_scan_matches m JOIN pse_scan_pattern_snapshots p ON p.id=m.pattern_snapshot_id
                    WHERE m.run_id=%s AND m.code=%s AND m.end_date<=%s ORDER BY m.id""",
                    (row["run_id"], row["code"], row["as_of"]),
                )
                row["matches"] = [dict(r) for r in cur.fetchall()]
    return dict(out, schema="pse.research.v1", period=period, view="as_of")


def daily_quality(day=None):
    with db.db_cursor(dict_cursor=True) as (_, cur):
        cur.execute(
            """SELECT run_id,trade_date FROM pse_daily_heads WHERE scope=%s
            AND (%s::date IS NULL OR trade_date=%s) ORDER BY trade_date DESC LIMIT 1""",
            (DEFAULT_FORMAL_SCOPE, day, day),
        )
        head = cur.fetchone()
        if not head:
            raise NotFoundError("该日暂无正式扫描批次")
        run = head["run_id"]
        cur.execute(
            """SELECT DISTINCT c.id,p.pattern_key,p.name,p.digest,s.grade
            FROM pse_scan_candidates c JOIN pse_scan_matches m
            ON m.run_id=c.run_id AND m.code=c.code AND m.eligible
            JOIN pse_scan_pattern_snapshots p ON p.id=m.pattern_snapshot_id
            LEFT JOIN pse_review_samples s ON s.candidate_id=c.id AND s.owner=%s
                AND s.state='active' AND s.origin<>'manual_history'
            WHERE c.run_id=%s ORDER BY c.id,p.pattern_key""",
            (DEFAULT_OWNER, run),
        )
        groups, metrics, approved = {}, {}, set()
        for r in cur.fetchall():
            key = r["pattern_key"]
            groups.setdefault(r["id"], []).append(key)
            item = metrics.setdefault(
                key,
                dict(
                    key=key,
                    name=r["name"],
                    digest=r["digest"],
                    total=0,
                    unique=0,
                    unique_approved=0,
                    rated=0,
                    approved=0,
                    perfect=0,
                    reject=0,
                ),
            )
            item["total"] += 1
            item["rated"] += int(r["grade"] in VALID_GRADES)
            item["approved"] += int(r["grade"] in APPROVED_GRADES)
            item["perfect"] += int(r["grade"] == "perfect")
            item["reject"] += int(r["grade"] == "reject")
            if r["grade"] in APPROVED_GRADES:
                approved.add(r["id"])
    pairs = Counter()
    for cid, keys in groups.items():
        if len(keys) == 1:
            metrics[keys[0]]["unique"] += 1
            metrics[keys[0]]["unique_approved"] += int(cid in approved)
        pairs.update(combinations(keys, 2))
    for m in metrics.values():
        m["approval"] = m["approved"] / m["rated"] if m["rated"] else None
    day = head["trade_date"]
    return dict(
        day=str(day),
        run_id=str(run),
        patterns=list(metrics.values()),
        overlap=[dict(a=a, b=b, count=n) for (a, b), n in pairs.most_common()],
        **{scope: compute_daily_stats(target_date=day, scope=scope, run_id=run) for scope in ("all", "new")},
    )
