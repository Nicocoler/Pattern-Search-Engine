import ResearchQuality from './ResearchQuality';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  CheckCircle2,
  Copy,
  RotateCcw,
  CalendarClock,
  EyeOff,
  Eye,
  BarChart3,
  AlertTriangle,
  MessageSquare,
  HelpCircle,
} from 'lucide-react';
import KlineBollSubpaneChart, { type KlineSubpaneBar } from './KlineBollSubpaneChart';

type ReviewGrade = 'perfect' | 'good' | 'near' | 'reject';
type ReviewState = 'pending' | 'rated' | 'skipped' | 'withdrawn';
type QueueTab = 'new' | 'continuing' | 'followup' | 'backlog' | 'all' | 'done' | 'report';

type ReviewTask = {
  task_id: string;
  target_date: string;
  code: string;
  name?: string;
  version: number;
  candidate_id: string | null;
  evidence_id: string;
  sources: string[];
  state: ReviewState;
  grade: ReviewGrade | null;
  note?: string;
  position: number;
  processed_at: string | null;
  score?: number | null;
  rank_all?: number | null;
  rank_new?: number | null;
  candidate_status?: string | null;
  best_pattern_key?: string | null;
  best_pattern_name?: string | null;
  match_start_date?: string | null;
  match_end_date?: string | null;
  pattern_keys?: string[];
};

type PatternGroup = {
  pattern_key: string;
  pattern_name: string;
  count: number;
};

type ReviewFollowup = {
  followup_id: string;
  code: string;
  source_task_id: string;
  due_date: string;
  kind: 'once' | 'continuous';
  state: 'active' | 'done' | 'cancelled';
  is_auto: boolean;
};

type ReviewDetail = {
  task: ReviewTask;
  sample: { sample_id: string; grade: ReviewGrade | null; note: string; state: string } | null;
  followups: ReviewFollowup[];
  revisions: { revision_id: string; action: string; undo_of: string | null; created_at: string }[];
};

type DailyStats = {
  target_date: string | null;
  scope: string;
  run_id: string | null;
  total: number;
  pending: number;
  skipped: number;
  rated: number;
  perfect: number;
  good: number;
  near: number;
  reject: number;
  completion: number | null;
  coverage: number | null;
  approval: number | null;
  perfect_rate: number | null;
};

type Preferences = {
  auto_near: boolean;
  blind: boolean;
  layout: Record<string, unknown>;
  version: number;
};

type ReplayData = {
  evidence_id: string;
  code: string;
  as_of: string;
  mode: string;
  period: string;
  view: 'as_of' | 'after';
  cutoff: string | null;
  bars: KlineSubpaneBar[];
};

const GRADE_LABEL: Record<ReviewGrade, string> = {
  perfect: '完美',
  good: '符合',
  near: '差一点',
  reject: '不符合',
};

const GRADE_COLOR: Record<ReviewGrade, string> = {
  perfect: '#10b981',
  good: '#3b82f6',
  near: '#f59e0b',
  reject: '#ef4444',
};

function makeUuid(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (ch) => {
    const r = (Math.random() * 16) | 0;
    const v = ch === 'x' ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

function fmtPct(val: number | null | undefined): string {
  if (val === null || val === undefined) return '暂无数据';
  return `${(val * 100).toFixed(1)}%`;
}

async function safeJson(res: Response) {
  const txt = await res.text();
  try {
    return JSON.parse(txt);
  } catch {
    return null;
  }
}

export default function PseReviewTab({ apiBase }: { apiBase: string }) {
  const [queueTab, setQueueTab] = useState<QueueTab>('all');
  const [tradeDate, setTradeDate] = useState<string | null>(null);
  const [stale, setStale] = useState(false);
  const [tasks, setTasks] = useState<ReviewTask[]>([]);
  const [currentTaskId, setCurrentTaskId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ReviewDetail | null>(null);
  const [stats, setStats] = useState<DailyStats | null>(null);
  const [prefs, setPrefs] = useState<Preferences>({ auto_near: false, blind: false, layout: {}, version: 1 });
  const [listCollapsed, setListCollapsed] = useState(false);
  const [period, setPeriod] = useState<'daily' | 'weekly' | 'monthly'>('daily');
  const [view, setView] = useState<'as_of' | 'after'>('as_of');
  const [bars, setBars] = useState<ReplayData | null>(null);
  const [queueLoading, setQueueLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [lastAction, setLastAction] = useState<{ taskId: string; code: string; revisionId: string } | null>(null);
  const [noteOpen, setNoteOpen] = useState<'current' | 'previous' | null>(null);
  const [noteDraft, setNoteDraft] = useState('');
  const [scheduleOpen, setScheduleOpen] = useState(false);
  const [scheduleKind, setScheduleKind] = useState<'once' | 'continuous'>('once');
  const [patternGroups, setPatternGroups] = useState<PatternGroup[]>([]);
  const [patternFilter, setPatternFilter] = useState<string>('');
  const chartReqRef = useRef(0);
  const queueReqRef = useRef<AbortController | null>(null);
  const [queuePage, setQueuePage] = useState({ offset: 0, total: 0 });
  const pageSize = 200;

  const currentTask = useMemo(
    () => tasks.find((t) => t.task_id === currentTaskId) || null,
    [tasks, currentTaskId],
  );

  const chartReady = Boolean(
    !queueLoading && currentTask && detail?.task.task_id === currentTask.task_id &&
    bars && bars.evidence_id === currentTask.evidence_id && bars.code === currentTask.code &&
    bars.as_of === currentTask.target_date && bars.period === period && bars.view === view && bars.bars.length,
  );

  const loadStats = useCallback(
    async (td?: string | null) => {
      const qs = new URLSearchParams({ scope: 'workload' });
      if (td) qs.set('target_date', td);
      const res = await fetch(`${apiBase}/api/pse/v1/stats/daily?${qs.toString()}`);
      const json = await safeJson(res);
      if (res.ok && json?.success) {
        setStats(json.data as DailyStats);
      }
    },
    [apiBase],
  );

  const loadPrefs = useCallback(async () => {
    const res = await fetch(`${apiBase}/api/pse/v1/preferences`);
    const json = await safeJson(res);
    if (res.ok && json?.success && json.data) {
      setPrefs(json.data as Preferences);
    }
  }, [apiBase]);

  const loadQueue = useCallback(
    async (preserveTaskId?: string | null, offset = 0) => {
      queueReqRef.current?.abort();
      const controller = new AbortController();
      queueReqRef.current = controller;
      setQueueLoading(true);
      const groupParam = queueTab === 'backlog' ? 'backlog' : 'today';
      const qs = new URLSearchParams({
        group: groupParam, pending_first: 'true', limit: String(pageSize), offset: String(offset),
      });
      if (queueTab === 'new') qs.set('source', 'new');
      if (queueTab === 'continuing') qs.set('source', 'continuing');
      if (queueTab === 'done') qs.set('state', 'done');
      if (queueTab === 'followup') qs.set('source', 'followup');
      if (patternFilter) qs.set('pattern_key', patternFilter);
      const res = await fetch(`${apiBase}/api/pse/v1/reviews?${qs.toString()}`, {
        signal: controller.signal,
      }).catch(() => null);
      if (controller.signal.aborted) return;
      if (!res) {
        setQueueLoading(false);
        setTasks([]);
        setCurrentTaskId(null);
        setErrorMsg('加载复盘队列失败，请刷新');
        return;
      }
      const json = await safeJson(res);
      if (controller.signal.aborted) return;
      setQueueLoading(false);
      if (!res.ok || !json?.success) {
        setErrorMsg(json?.error?.message || `读取复盘任务失败（HTTP ${res.status}）`);
        setTasks([]);
        return;
      }
      setErrorMsg(null);
      const data = json.data;
      setTradeDate(data.trade_date || null);
      setStale(Boolean(data.stale));
      setPatternGroups(Array.isArray(data.pattern_groups) ? (data.pattern_groups as PatternGroup[]) : []);
      const filtered: ReviewTask[] = data.items || [];
      setQueuePage({ offset, total: Number(data.total) });
      setTasks(filtered);
      setCurrentTaskId((prev) => {
        const want = preserveTaskId === undefined ? prev : preserveTaskId;
        if (want && filtered.some((t) => t.task_id === want)) return want;
        if (data.resume_task_id && filtered.some((t) => t.task_id === data.resume_task_id)) {
          return data.resume_task_id;
        }
        return filtered.find(t => t.state === 'pending')?.task_id ??
          (queueTab === 'done' || offset > 0 ? filtered[0]?.task_id : null) ?? null;
      });
      await loadStats(data.trade_date || null).catch(() => setErrorMsg('读取复盘统计失败'));
    },
    [apiBase, queueTab, patternFilter, loadStats],
  );

  useEffect(() => {
    let cancelled = false;
    Promise.resolve().then(() => {
      if (cancelled) return;
      loadPrefs();
      void loadQueue(null);
    });
    return () => {
      cancelled = true;
      queueReqRef.current?.abort();
    };
  }, [loadPrefs, loadQueue]);

  // 加载当前任务详情与行情（严格隔离迟到响应）
  useEffect(() => {
    const seq = ++chartReqRef.current;
    Promise.resolve().then(() => {
      if (chartReqRef.current !== seq) return;
      if (!currentTaskId) {
        setDetail(null);
        setBars(null);
        return;
      }
      setBars(null);
      fetch(`${apiBase}/api/pse/v1/reviews/${encodeURIComponent(currentTaskId)}`)
        .then((res) => safeJson(res))
        .then((json) => {
          if (chartReqRef.current !== seq) return;
          if (!json?.success || !json.data) return;
          const det = json.data as ReviewDetail;
          setDetail(det);
          const evId = det.task.evidence_id;
          return fetch(
            `${apiBase}/api/pse/v1/evidence/${encodeURIComponent(evId)}/bars?period=${period}&view=${view}`,
          )
            .then((r) => safeJson(r))
            .then((bj) => {
              if (chartReqRef.current !== seq) return;
              if (bj?.success && bj.data) {
                setBars(bj.data as ReplayData);
                if (!bj.data.bars?.length) setErrorMsg("该任务缺少可用行情，无法评价");
              }
            });
        })
        .catch(() => {
          if (chartReqRef.current === seq) {
            setErrorMsg('加载任务图表失败');
          }
        });
    });
  }, [apiBase, currentTaskId, currentTask?.evidence_id, period, view]);

  const togglePref = useCallback(
    async (field: 'auto_near' | 'blind') => {
      const res = await fetch(`${apiBase}/api/pse/v1/preferences`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          op_id: makeUuid(),
          expected_version: prefs.version,
          [field]: !prefs[field],
        }),
      });
      const json = await safeJson(res);
      if (res.ok && json?.success && json.data) {
        setPrefs(json.data as Preferences);
      } else {
        setErrorMsg(json?.error?.message || '更新偏好失败');
      }
    },
    [apiBase, prefs],
  );

  const submitAction = useCallback(
    async (
      target: ReviewTask,
      payload: Record<string, unknown>,
      { autoAdvance = false }: { autoAdvance?: boolean } = {},
    ) => {
      if (saving) return;
      setSaving(true);
      setErrorMsg(null);
      setNotice(null);
      try {
        const res = await fetch(`${apiBase}/api/pse/v1/reviews/${encodeURIComponent(target.task_id)}/actions`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            op_id: makeUuid(),
            expected_version: target.version,
            target_date: target.target_date,
            code: target.code,
            candidate_id: target.candidate_id,
            evidence_id: target.evidence_id,
            client: 'web',
            ...payload,
          }),
        });
        const json = await safeJson(res);
        if (!res.ok || !json?.success) {
          setErrorMsg(json?.error?.message || `保存失败（HTTP ${res.status}）`);
          if (json?.error?.code === 'VERSION_CONFLICT') {
            await loadQueue(target.task_id);
          }
          return;
        }
        const data = json.data;
        setLastAction({
          taskId: data.task.task_id,
          code: data.task.code,
          revisionId: data.revision_id,
        });
        if (data.auto_followup) {
          setNotice(`已自动安排复看：${data.task.code}（到期 ${data.auto_followup.due_date}）`);
        }
        const nextId = autoAdvance ? data.next_task_id ?? null : target.task_id;
        await loadQueue(nextId, autoAdvance ? 0 : queuePage.offset);
        if (nextId === target.task_id && target.task_id === currentTaskId) {
          const detRes = await fetch(`${apiBase}/api/pse/v1/reviews/${encodeURIComponent(target.task_id)}`);
          const detJson = await safeJson(detRes);
          if (detJson?.success) setDetail(detJson.data as ReviewDetail);
        }
      } catch {
        setErrorMsg('网络错误，保存失败，当前任务未前进');
      } finally {
        setSaving(false);
      }
    },
    [apiBase, saving, loadQueue, queuePage.offset, currentTaskId],
  );

  const handleUndo = useCallback(async () => {
    if (!lastAction || saving) return;
    const target = tasks.find((t) => t.task_id === lastAction.taskId);
    if (!target) {
      const detRes = await fetch(`${apiBase}/api/pse/v1/reviews/${encodeURIComponent(lastAction.taskId)}`);
      const detJson = await safeJson(detRes);
      if (detJson?.success && detJson.data?.task) {
        await submitAction(detJson.data.task as ReviewTask, { action: 'undo', revision_id: lastAction.revisionId });
      }
      return;
    }
    await submitAction(target, { action: 'undo', revision_id: lastAction.revisionId });
  }, [apiBase, lastAction, saving, tasks, submitAction]);

  const handleCopyCode = useCallback(() => {
    if (!currentTask) return;
    navigator.clipboard?.writeText(currentTask.code).catch(() => undefined);
    setNotice(`已复制代码 ${currentTask.code}（可切到通达信手动定位）`);
  }, [currentTask]);

  // 键盘快捷键（输入框内不触发；图表未就绪不触发评价）
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName?.toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select') {
        if (e.key === 'Escape') setNoteOpen(null);
        return;
      }
      if (e.key === 'Escape') {
        setNoteOpen(null);
        setScheduleOpen(false);
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
        e.preventDefault();
        handleUndo();
        return;
      }
      if (e.repeat || !currentTask || saving || queueTab === 'report') return;
      if (e.key.toLowerCase() === 't') {
        handleCopyCode();
        return;
      }
      if (e.key.toLowerCase() === 'r') {
        setScheduleOpen((v) => !v);
        return;
      }
      if (e.key.toLowerCase() === 'n') {
        setNoteDraft(detail?.sample?.note || '');
        setNoteOpen('current');
        return;
      }
      if (!chartReady) return;
      const keyMap: Record<string, ReviewGrade> = {
        '1': 'perfect',
        '2': 'good',
        '3': 'near',
        '4': 'reject',
      };
      if (keyMap[e.key]) {
        e.preventDefault();
        submitAction(currentTask, { action: 'rate', grade: keyMap[e.key] }, { autoAdvance: true });
      } else if (e.key === ' ') {
        e.preventDefault();
        submitAction(currentTask, { action: 'skip' }, { autoAdvance: true });
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [currentTask, detail, chartReady, saving, queueTab, submitAction, handleUndo, handleCopyCode]);

  const doneCount = stats ? stats.rated + stats.skipped : 0;

  return (
    <section className="glass-card" style={{ padding: 16, color: '#e2e8f0' }}>
      {/* 顶部进度与偏好栏 */}
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 10, marginBottom: 12 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
          <h2 style={{ margin: 0, fontSize: 18, color: '#f8fafc' }}>每日复盘</h2>
          <span style={{ fontSize: 13, color: '#cbd5e1' }}>
            行情日: <strong>{tradeDate || '暂无'}</strong>
            {stale && <span style={{ marginLeft: 6, color: '#fbbf24' }}>（数据滞后）</span>}
          </span>
          <span style={{ fontSize: 13 }}>
            已处理 <strong>{doneCount}/{stats?.total ?? 0}</strong>
          </span>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', fontSize: 12 }}>
          <button
            type="button"
            onClick={() => togglePref('blind')}
            title="盲评：开启后隐藏得分、名次、编排规则名与命中区间高亮，避免被系统打分带偏，只看 K 线和指标判断（已自动保存到数据库）。"
            style={{ display: 'inline-flex', alignItems: 'center', gap: 5, padding: '4px 10px', borderRadius: 6, border: '1px solid rgba(148,163,184,0.35)', background: prefs.blind ? '#4f46e5' : 'transparent', color: '#f8fafc', cursor: 'pointer' }}
          >
            {prefs.blind ? <EyeOff size={13} /> : <Eye size={13} />}
            <span>盲评：{prefs.blind ? '开' : '关'}</span>
            <HelpCircle size={12} style={{ opacity: 0.7 }} />
          </button>
          <button
            type="button"
            onClick={() => togglePref('auto_near')}
            title="差一点自动复看：开启后，每当评为「3 差一点」会自动安排下一交易日（按交易日历顺延）复看；改评/撤销/跳过时仅取消自动计划，不动手动计划（已自动保存到数据库）。"
            style={{ display: 'inline-flex', alignItems: 'center', gap: 5, padding: '4px 10px', borderRadius: 6, border: '1px solid rgba(148,163,184,0.35)', background: prefs.auto_near ? '#d97706' : 'transparent', color: '#f8fafc', cursor: 'pointer' }}
          >
            <CalendarClock size={13} />
            <span>差一点自动复看：{prefs.auto_near ? '开' : '关'}</span>
            <HelpCircle size={12} style={{ opacity: 0.7 }} />
          </button>
          <button
            type="button"
            onClick={() => setListCollapsed((v) => !v)}
            style={{ padding: '4px 10px', borderRadius: 6, border: '1px solid rgba(148,163,184,0.35)', background: 'transparent', color: '#f8fafc', cursor: 'pointer' }}
          >
            {listCollapsed ? '展开名单' : '折叠名单'}
          </button>
        </div>
      </div>

      {/* 队列标签 */}
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 12 }}>
        {([
          ['all', '全部'],
          ['new', '新增'],
          ['continuing', '持续命中'],
          ['followup', '到期复看'],
          ['backlog', '历史未完成'],
          ['done', '已处理'],
          ['report', '统计报告'],
        ] as [QueueTab, string][]).map(([k, label]) => (
          <button
            key={k}
            type="button"
            disabled={saving}
            onClick={() => { setPatternFilter(''); setQueueTab(k); }}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 4,
              padding: '5px 12px',
              borderRadius: 6,
              border: '1px solid rgba(148,163,184,0.35)',
              background: queueTab === k ? '#2563eb' : 'transparent',
              color: '#f8fafc',
              cursor: 'pointer',
              fontSize: 13,
            }}
          >
            {k === 'report' && <BarChart3 size={13} />}
            {label}
          </button>
        ))}
      </div>

      {errorMsg && <div style={{ padding: 10, borderRadius: 6, background: 'rgba(239,68,68,0.2)', color: '#fecaca', marginBottom: 10, fontSize: 13 }}>{errorMsg}</div>}
      {notice && <div style={{ padding: 8, borderRadius: 6, background: 'rgba(16,185,129,0.18)', color: '#a7f3d0', marginBottom: 10, fontSize: 12 }}>{notice}</div>}

      {/* 报告视图 */}
      {queueTab === 'report' && (
        <div style={{ padding: 16, borderRadius: 8, background: 'rgba(15,23,42,0.5)', border: '1px solid rgba(148,163,184,0.2)' }}>
          <h3 style={{ margin: '0 0 12px 0', fontSize: 16, color: '#f8fafc' }}>当日统计报告（{stats?.target_date || '暂无'}）</h3>
          {!stats || stats.total === 0 ? (
            <div style={{ opacity: 0.75 }}>暂无评价任务数据。</div>
          ) : (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(140px, 1fr))', gap: 12 }}>
              <div style={{ padding: 10, borderRadius: 6, background: 'rgba(30,41,59,0.8)' }}><div>总任务</div><strong style={{ fontSize: 20 }}>{stats.total}</strong></div>
              <div style={{ padding: 10, borderRadius: 6, background: 'rgba(30,41,59,0.8)' }}><div>完成率（含跳过）</div><strong style={{ fontSize: 20 }}>{fmtPct(stats.completion)}</strong></div>
              <div style={{ padding: 10, borderRadius: 6, background: 'rgba(30,41,59,0.8)' }}><div>覆盖率（不含跳过）</div><strong style={{ fontSize: 20 }}>{fmtPct(stats.coverage)}</strong></div>
              <div style={{ padding: 10, borderRadius: 6, background: 'rgba(30,41,59,0.8)' }}><div>认可率</div><strong style={{ fontSize: 20, color: '#34d399' }}>{fmtPct(stats.approval)}</strong></div>
              <div style={{ padding: 10, borderRadius: 6, background: 'rgba(30,41,59,0.8)' }}><div>完美率</div><strong style={{ fontSize: 20, color: '#60a5fa' }}>{fmtPct(stats.perfect_rate)}</strong></div>
              <div style={{ padding: 10, borderRadius: 6, background: 'rgba(30,41,59,0.8)' }}><div>完美 / 符合</div><strong>{stats.perfect} / {stats.good}</strong></div>
              <div style={{ padding: 10, borderRadius: 6, background: 'rgba(30,41,59,0.8)' }}><div>差一点 / 不符合</div><strong>{stats.near} / {stats.reject}</strong></div>
              <div style={{ padding: 10, borderRadius: 6, background: 'rgba(30,41,59,0.8)' }}><div>跳过 / 待处理</div><strong>{stats.skipped} / {stats.pending}</strong></div>
            </div>
          )}
          {stats?.target_date && <ResearchQuality key={stats.target_date} api={apiBase} day={stats.target_date} />}
        </div>
      )}

      {/* 工作台视图 */}
      {queueTab !== 'report' && (
        <div style={{ display: 'flex', gap: 12, alignItems: 'stretch', minHeight: 460 }}>
          {/* 左侧名单 */}
          {!listCollapsed && (
            <aside style={{ width: 256, flexShrink: 0, maxHeight: 620, overflowY: 'auto', borderRadius: 8, background: 'rgba(15,23,42,0.5)', border: '1px solid rgba(148,163,184,0.2)', padding: 6 }}>
              {!prefs.blind && patternGroups.length > 0 && (
                <div style={{ marginBottom: 8 }}>
                  <select
                    disabled={saving}
                    value={patternFilter}
                    onChange={(e) => setPatternFilter(e.target.value)}
                    aria-label="按编排规则分类筛选"
                    style={{
                      width: '100%',
                      padding: '6px 8px',
                      borderRadius: 6,
                      border: '1px solid rgba(56,189,248,0.35)',
                      background: 'rgba(15,23,42,0.9)',
                      color: '#f8fafc',
                      fontSize: 12,
                    }}
                  >
                    <option value="">全部编排规则（{patternGroups.reduce((s, g) => s + g.count, 0)}）</option>
                    {patternGroups.map((pg) => (
                      <option key={pg.pattern_key} value={pg.pattern_key}>
                        {pg.pattern_name}（{pg.count}）
                      </option>
                    ))}
                  </select>
                </div>
              )}
              {queuePage.total > pageSize && (
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 12 }}>
                  <button type="button" disabled={saving || !queuePage.offset}
                    onClick={() => void loadQueue(null, queuePage.offset - pageSize)}>上一页</button>
                  {queuePage.offset + 1}–{queuePage.offset + tasks.length} / {queuePage.total}
                  <button type="button" disabled={saving || queuePage.offset + pageSize >= queuePage.total}
                    onClick={() => void loadQueue(null, queuePage.offset + pageSize)}>下一页</button>
                </div>
              )}
              {tasks.length === 0 && <div style={{ padding: 12, fontSize: 12, opacity: 0.75 }}>当前队列暂无任务。</div>}
              {tasks.map((t) => {
                const active = t.task_id === currentTaskId;
                const extraPatCount = Math.max(0, (t.pattern_keys?.length || 0) - 1);
                return (
                  <button
                    key={t.task_id}
                    type="button"
                    disabled={saving || queueLoading}
                    onClick={() => setCurrentTaskId(t.task_id)}
                    style={{
                      width: '100%',
                      textAlign: 'left',
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'flex-start',
                      gap: 6,
                      padding: '7px 8px',
                      marginBottom: 4,
                      borderRadius: 6,
                      border: active ? '1px solid #3b82f6' : '1px solid transparent',
                      background: active ? 'rgba(37,99,235,0.25)' : 'transparent',
                      color: '#f8fafc',
                      cursor: 'pointer',
                      fontSize: 12,
                    }}
                  >
                    <span style={{ minWidth: 0, flex: 1 }}>
                      <div>
                        <strong style={{ fontFamily: 'monospace' }}>{t.code}</strong>
                        <span style={{ marginLeft: 6, opacity: 0.8 }}>{t.name || t.target_date}</span>
                      </div>
                      {!prefs.blind && t.best_pattern_name && (
                        <div
                          style={{
                            marginTop: 2,
                            fontSize: 11,
                            color: '#7dd3fc',
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                            whiteSpace: 'nowrap',
                          }}
                          title={t.best_pattern_name}
                        >
                          {t.best_pattern_name}
                          {extraPatCount > 0 ? ` +${extraPatCount}` : ''}
                        </div>
                      )}
                    </span>
                    <span style={{ textAlign: 'right', flexShrink: 0 }}>
                      {t.state === 'rated' && t.grade && (
                        <span style={{ color: GRADE_COLOR[t.grade], fontWeight: 600 }}>{GRADE_LABEL[t.grade]}</span>
                      )}
                      {t.state === 'skipped' && <span style={{ opacity: 0.7 }}>跳过</span>}
                      {t.state === 'pending' && <span style={{ color: '#fbbf24' }}>待看</span>}
                      {t.sources.includes('followup') && <div style={{ fontSize: 10, color: '#a78bfa' }}>复看</div>}
                      {t.sources.includes('continuing') && <div style={{ fontSize: 10, color: '#38bdf8' }}>持续</div>}
                    </span>
                  </button>
                );
              })}
            </aside>
          )}

          {/* 右侧主图与控制区 */}
          <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 10 }}>
            {!currentTask ? (
              <div style={{ padding: 40, textAlign: 'center', opacity: 0.8, borderRadius: 8, background: 'rgba(15,23,42,0.4)' }}>
                {doneCount > 0 && stats && doneCount === stats.total && queueTab !== 'done' ? (
                  <div>
                    <CheckCircle2 size={28} style={{ color: '#10b981', marginBottom: 8 }} />
                    <div>今日复盘已全部完成。<button onClick={() => setQueueTab('report')}>查看每日选股质量报告</button></div>
                  </div>
                ) : !stats || stats.total === 0 ? (
                  '暂无待复盘任务（开启 PSE_PUBLICATION_ENABLED 并完成一次日线同步扫描后会自动生成）。'
                ) : (
                  `当前「${
                    queueTab === 'new'
                      ? '新增'
                      : queueTab === 'continuing'
                        ? '持续命中'
                        : queueTab === 'followup'
                          ? '到期复看'
                          : queueTab === 'backlog'
                            ? '历史未完成'
                            : queueTab === 'done'
                              ? '已处理'
                              : '全部'
                  }」队列暂无任务。`
                )}
              </div>
            ) : (
              <>
                <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                    <strong style={{ fontSize: 16, fontFamily: 'monospace', color: '#f8fafc' }}>{currentTask.code}</strong>
                    <span>{currentTask.name}</span>
                    {!prefs.blind && currentTask.sources.includes('continuing') && (
                      <span
                        style={{
                          padding: '2px 8px',
                          borderRadius: 999,
                          background: 'rgba(56,189,248,0.12)',
                          border: '1px solid rgba(56,189,248,0.35)',
                          color: '#38bdf8',
                          fontSize: 12,
                        }}
                      >
                        持续命中
                      </span>
                    )}
                    {!prefs.blind && currentTask.best_pattern_name && (
                      <span
                        style={{
                          padding: '2px 8px',
                          borderRadius: 999,
                          background: 'rgba(56,189,248,0.16)',
                          border: '1px solid rgba(56,189,248,0.4)',
                          color: '#7dd3fc',
                          fontSize: 12,
                        }}
                      >
                        {currentTask.best_pattern_name}
                        {currentTask.match_start_date && currentTask.match_end_date
                          ? `（${currentTask.match_start_date} ~ ${currentTask.match_end_date}）`
                          : ''}
                      </span>
                    )}
                    {!prefs.blind && currentTask.score !== null && currentTask.score !== undefined && (
                      <span style={{ fontSize: 12, opacity: 0.8 }}>得分 {currentTask.score.toFixed(2)} · 名次 #{currentTask.rank_all ?? '—'}</span>
                    )}
                    <button
                      type="button"
                      onClick={handleCopyCode}
                      style={{ display: 'inline-flex', alignItems: 'center', gap: 4, padding: '2px 8px', borderRadius: 4, border: '1px solid rgba(148,163,184,0.35)', background: 'transparent', color: '#f8fafc', cursor: 'pointer', fontSize: 12 }}
                    >
                      <Copy size={12} /> 复制代码 (T)
                    </button>
                  </div>
                  <div style={{ display: 'flex', gap: 6 }}>
                    {(['daily', 'weekly', 'monthly'] as const).map((p) => (
                      <button
                        key={p}
                        type="button"
                        onClick={() => setPeriod(p)}
                        style={{ padding: '3px 9px', borderRadius: 4, border: '1px solid rgba(148,163,184,0.35)', background: period === p ? '#2563eb' : 'transparent', color: '#f8fafc', cursor: 'pointer', fontSize: 12 }}
                      >
                        {p === 'daily' ? '日' : p === 'weekly' ? '周' : '月'}
                      </button>
                    ))}
                    <button
                      type="button"
                      onClick={() => setView(view === 'as_of' ? 'after' : 'as_of')}
                      style={{ padding: '3px 9px', borderRadius: 4, border: '1px solid rgba(245,158,11,0.5)', background: view === 'after' ? '#d97706' : 'transparent', color: '#f8fafc', cursor: 'pointer', fontSize: 12 }}
                    >
                      {view === 'as_of' ? '当时视角' : '事后视角'}
                    </button>
                  </div>
                </div>

                {view === 'after' && (
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '6px 10px', borderRadius: 6, background: 'rgba(217,119,6,0.2)', border: '1px solid rgba(245,158,11,0.5)', fontSize: 12 }}>
                    <AlertTriangle size={14} /> 当前为事后视角，包含截止日 {bars?.as_of} 之后行情。
                  </div>
                )}

                <div style={{ borderRadius: 8, background: 'rgba(15,23,42,0.5)', border: '1px solid rgba(148,163,184,0.2)', padding: 8, minHeight: 520 }}>
                  {!chartReady && <div style={{ padding: 24, textAlign: 'center', opacity: 0.75 }}>正在加载 {currentTask.code} 图表…</div>}
                  {chartReady && bars && bars.bars.length > 0 && (
                    <KlineBollSubpaneChart
                      bars={bars.bars}
                      period={period}
                      height={520}
                      highlightStart={!prefs.blind ? (currentTask.match_start_date || undefined) : undefined}
                      highlightEnd={!prefs.blind ? (currentTask.match_end_date || undefined) : undefined}
                    />
                  )}
                </div>

                {/* 底部评价操作栏 */}
                <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 8, padding: 10, borderRadius: 8, background: 'rgba(15,23,42,0.6)', border: '1px solid rgba(148,163,184,0.25)' }}>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    {([
                      ['perfect', '1 完美'],
                      ['good', '2 符合'],
                      ['near', '3 差一点'],
                      ['reject', '4 不符合'],
                    ] as [ReviewGrade, string][]).map(([g, label]) => (
                      <button
                        key={g}
                        type="button"
                        disabled={!chartReady || saving}
                        onClick={() => submitAction(currentTask, { action: 'rate', grade: g }, { autoAdvance: true })}
                        style={{
                          padding: '6px 14px',
                          borderRadius: 6,
                          border: `1px solid ${GRADE_COLOR[g]}`,
                          background: currentTask.grade === g ? GRADE_COLOR[g] : 'rgba(15,23,42,0.7)',
                          color: '#f8fafc',
                          cursor: !chartReady || saving ? 'not-allowed' : 'pointer',
                          fontWeight: 600,
                          opacity: !chartReady || saving ? 0.6 : 1,
                        }}
                      >
                        {label}
                      </button>
                    ))}
                    <button
                      type="button"
                      disabled={!chartReady || saving}
                      onClick={() => submitAction(currentTask, { action: 'skip' }, { autoAdvance: true })}
                      style={{ padding: '6px 12px', borderRadius: 6, border: '1px solid rgba(148,163,184,0.45)', background: 'transparent', color: '#f8fafc', cursor: 'pointer' }}
                    >
                      空格 跳过
                    </button>
                  </div>

                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    <button
                      type="button"
                      onClick={() => setScheduleOpen((v) => !v)}
                      style={{ display: 'inline-flex', alignItems: 'center', gap: 4, padding: '6px 10px', borderRadius: 6, border: '1px solid rgba(148,163,184,0.35)', background: 'transparent', color: '#f8fafc', cursor: 'pointer', fontSize: 12 }}
                    >
                      <CalendarClock size={13} /> 复看 (R)
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setNoteDraft(detail?.sample?.note || '');
                        setNoteOpen('current');
                      }}
                      style={{ display: 'inline-flex', alignItems: 'center', gap: 4, padding: '6px 10px', borderRadius: 6, border: '1px solid rgba(148,163,184,0.35)', background: 'transparent', color: '#f8fafc', cursor: 'pointer', fontSize: 12 }}
                    >
                      <MessageSquare size={13} /> 备注 (N)
                    </button>
                    {lastAction && (
                      <button
                        type="button"
                        onClick={async () => {
                          const detRes = await fetch(`${apiBase}/api/pse/v1/reviews/${encodeURIComponent(lastAction.taskId)}`);
                          const detJson = await safeJson(detRes);
                          setNoteDraft(detJson?.data?.sample?.note || '');
                          setNoteOpen('previous');
                        }}
                        style={{ padding: '6px 10px', borderRadius: 6, border: '1px solid rgba(148,163,184,0.35)', background: 'transparent', color: '#cbd5e1', cursor: 'pointer', fontSize: 12 }}
                      >
                        上一只补注 ({lastAction.code})
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={!lastAction || saving}
                      onClick={handleUndo}
                      style={{ display: 'inline-flex', alignItems: 'center', gap: 4, padding: '6px 10px', borderRadius: 6, border: '1px solid rgba(148,163,184,0.35)', background: 'transparent', color: '#f8fafc', cursor: lastAction ? 'pointer' : 'not-allowed', fontSize: 12, opacity: lastAction ? 1 : 0.5 }}
                    >
                      <RotateCcw size={13} /> 撤销
                    </button>
                  </div>
                </div>

                {/* 复看安排面板 */}
                {scheduleOpen && (
                  <div style={{ padding: 10, borderRadius: 8, background: 'rgba(15,23,42,0.7)', border: '1px solid rgba(148,163,184,0.3)', fontSize: 12, display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
                    <select
                      value={scheduleKind}
                      onChange={(e) => setScheduleKind(e.target.value as 'once' | 'continuous')}
                      style={{ padding: '4px 8px', borderRadius: 4, background: '#0f172a', color: '#f8fafc', border: '1px solid rgba(148,163,184,0.35)' }}
                    >
                      <option value="once">单次复看</option>
                      <option value="continuous">连续观察</option>
                    </select>
                    {([1, 3, 5] as const).map((off) => (
                      <button
                        key={off}
                        type="button"
                        onClick={() => {
                          submitAction(currentTask, { action: 'schedule', kind: scheduleKind, offset_sessions: off });
                          setScheduleOpen(false);
                        }}
                        style={{ padding: '4px 10px', borderRadius: 4, border: '1px solid rgba(59,130,246,0.5)', background: 'rgba(37,99,235,0.2)', color: '#f8fafc', cursor: 'pointer' }}
                      >
                        +{off} 个交易日
                      </button>
                    ))}
                    {detail && detail.followups.length > 0 && (
                      <div style={{ width: '100%', marginTop: 6, display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                        {detail.followups.map((fu) => (
                          <span key={fu.followup_id} style={{ padding: '2px 8px', borderRadius: 4, background: 'rgba(139,92,246,0.2)', border: '1px solid rgba(139,92,246,0.4)' }}>
                            {fu.is_auto ? '自动' : '手动'} · {fu.kind === 'once' ? '单次' : '连续'} · {fu.due_date}
                            <button
                              type="button"
                              onClick={() => submitAction(currentTask, { action: 'cancel_schedule', followup_id: fu.followup_id })}
                              style={{ marginLeft: 6, background: 'transparent', border: 'none', color: '#fca5a5', cursor: 'pointer' }}
                            >
                              取消
                            </button>
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {/* 备注编辑框 */}
                {noteOpen && (
                  <div style={{ padding: 10, borderRadius: 8, background: 'rgba(15,23,42,0.75)', border: '1px solid rgba(148,163,184,0.35)', fontSize: 12 }}>
                    <div style={{ marginBottom: 6 }}>
                      {noteOpen === 'previous' && lastAction
                        ? `为上一只 ${lastAction.code} 补充备注（不会写入当前股 ${currentTask.code}）`
                        : `为当前 ${currentTask.code} 添加备注`}
                    </div>
                    <div style={{ display: 'flex', gap: 8 }}>
                      <input
                        type="text"
                        value={noteDraft}
                        onChange={(e) => setNoteDraft(e.target.value)}
                        placeholder="选填原因/观察要点…"
                        style={{ flex: 1, padding: '6px 10px', borderRadius: 6, background: '#0f172a', color: '#f8fafc', border: '1px solid rgba(148,163,184,0.35)' }}
                      />
                      <button
                        type="button"
                        onClick={async () => {
                          if (noteOpen === 'previous' && lastAction) {
                            const detRes = await fetch(`${apiBase}/api/pse/v1/reviews/${encodeURIComponent(lastAction.taskId)}`);
                            const detJson = await safeJson(detRes);
                            if (detJson?.success && detJson.data?.task) {
                              await submitAction(detJson.data.task as ReviewTask, { action: 'annotate', note: noteDraft });
                            }
                          } else {
                            await submitAction(currentTask, { action: 'annotate', note: noteDraft });
                          }
                          setNoteOpen(null);
                        }}
                        style={{ padding: '6px 14px', borderRadius: 6, background: '#2563eb', border: 'none', color: '#f8fafc', cursor: 'pointer' }}
                      >
                        保存备注
                      </button>
                      <button
                        type="button"
                        onClick={() => setNoteOpen(null)}
                        style={{ padding: '6px 10px', borderRadius: 6, background: 'transparent', border: '1px solid rgba(148,163,184,0.35)', color: '#f8fafc', cursor: 'pointer' }}
                      >
                        取消
                      </button>
                    </div>
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
