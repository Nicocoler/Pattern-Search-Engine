import { useCallback, useEffect, useMemo, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { RefreshCw, ChevronDown, ChevronRight, AlertTriangle, Clock } from 'lucide-react';

type PseRunCounts = {
  pool?: number;
  ok?: number;
  skipped?: number;
  errors?: number;
  matches?: number;
  candidates?: number;
};

type PseRun = {
  run_id: string;
  trade_date: string;
  period: string;
  scope: string;
  purpose: string;
  origin: string;
  status: string;
  baseline_id: string | null;
  is_current: boolean;
  error: string | null;
  counts: PseRunCounts;
  published_at: string | null;
  created_at: string | null;
  finished_at: string | null;
};

type PseCandidateItem = {
  candidate_id: string;
  run_id: string;
  code: string;
  name: string;
  status: 'initial' | 'first' | 'returning' | 'continuing' | 'gap';
  score: number | null;
  rank_all: number;
  rank_new: number | null;
  match_count: number;
  evidence_id: string;
  flags?: Record<string, unknown>;
};

type PseMatchDetail = {
  match_id: string;
  pattern_snapshot_id: string;
  pattern_key: string;
  pattern_name: string;
  pattern_digest: string;
  start_date: string;
  end_date: string;
  eligible: boolean;
  score: number | null;
  matched_states: string;
  score_detail: Record<string, unknown>;
  edge_hits: unknown[];
  indicator_hits: unknown[];
  is_best: boolean;
};

type PseCandidateDetail = PseCandidateItem & {
  trade_date: string;
  period: string;
  matches: PseMatchDetail[];
};

type PseReplayBar = {
  date: string;
  open: number | null;
  high: number | null;
  low: number | null;
  close: number | null;
  volume: number;
  boll_mid: number | null;
  boll_upper: number | null;
  boll_lower: number | null;
  dif: number | null;
  dea: number | null;
  macd: number | null;
  k: number | null;
  d: number | null;
  j: number | null;
};

type PseReplayResp = {
  evidence_id: string;
  code: string;
  as_of: string;
  mode: string;
  period: string;
  view: 'as_of' | 'after';
  available_from: string;
  cutoff: string | null;
  bars: PseReplayBar[];
};

type QueueGroup = 'all' | 'new' | 'initial' | 'gap';

const STATUS_LABEL: Record<string, string> = {
  initial: '初始',
  first: '首次',
  returning: '重入',
  continuing: '持续',
  gap: '基准缺口',
};

const RUN_STATUS_LABEL: Record<string, string> = {
  queued: '排队中',
  running: '扫描中',
  ready: '待发布',
  published: '已发布',
  superseded: '已替代',
  completed: '研究完成',
  partial: '部分失败',
  failed: '失败',
};

function ReplayChartPanel({
  apiBase,
  evidenceId,
  code,
}: {
  apiBase: string;
  evidenceId: string;
  code: string;
}) {
  const [period, setPeriod] = useState<'daily' | 'weekly' | 'monthly'>('daily');
  const [view, setView] = useState<'as_of' | 'after'>('as_of');
  const [data, setData] = useState<PseReplayResp | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    const url = `${apiBase}/api/pse/v1/evidence/${encodeURIComponent(evidenceId)}/bars?period=${period}&view=${view}`;
    Promise.resolve()
      .then(() => {
        if (cancelled) return null;
        setLoading(true);
        setError(null);
        return fetch(url);
      })
      .then((res) => (res ? res.json() : null))
      .then((json) => {
        if (cancelled || !json) return;
        if (!json?.success) {
          setError(json?.error?.message || '加载重放行情失败');
          setData(null);
          return;
        }
        setData(json.data as PseReplayResp);
      })
      .catch(() => {
        if (!cancelled) setError('网络错误，无法加载重放行情');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [apiBase, evidenceId, period, view]);

  const chartOption = useMemo(() => {
    if (!data || data.bars.length === 0) return null;
    const dates = data.bars.map((b) => b.date);
    const candles = data.bars.map((b) => [b.open ?? 0, b.close ?? 0, b.low ?? 0, b.high ?? 0]);
    const upper = data.bars.map((b) => b.boll_upper);
    const mid = data.bars.map((b) => b.boll_mid);
    const lower = data.bars.map((b) => b.boll_lower);
    const macd = data.bars.map((b) => b.macd);
    const kLine = data.bars.map((b) => b.k);
    const dLine = data.bars.map((b) => b.d);
    const jLine = data.bars.map((b) => b.j);

    return {
      animation: false,
      tooltip: { trigger: 'axis', axisPointer: { type: 'cross' } },
      grid: [
        { left: 50, right: 16, top: 28, height: '48%' },
        { left: 50, right: 16, top: '60%', height: '16%' },
        { left: 50, right: 16, top: '80%', height: '14%' },
      ],
      xAxis: [
        { type: 'category', data: dates, boundaryGap: true, axisLabel: { show: false } },
        { type: 'category', gridIndex: 1, data: dates, axisLabel: { show: false } },
        { type: 'category', gridIndex: 2, data: dates, axisLabel: { fontSize: 10 } },
      ],
      yAxis: [
        { scale: true, splitArea: { show: false } },
        { gridIndex: 1, scale: true, splitNumber: 2, axisLabel: { fontSize: 10 } },
        { gridIndex: 2, scale: true, splitNumber: 2, axisLabel: { fontSize: 10 } },
      ],
      dataZoom: [
        { type: 'inside', xAxisIndex: [0, 1, 2], start: Math.max(0, 100 - (120 / Math.max(dates.length, 1)) * 100), end: 100 },
      ],
      series: [
        {
          name: code,
          type: 'candlestick',
          data: candles,
          itemStyle: {
            color: '#ef4444',
            color0: '#10b981',
            borderColor: '#ef4444',
            borderColor0: '#10b981',
          },
        },
        { name: 'BOLL上轨', type: 'line', data: upper, smooth: false, showSymbol: false, lineStyle: { width: 1, color: '#f59e0b' } },
        { name: 'BOLL中轨', type: 'line', data: mid, smooth: false, showSymbol: false, lineStyle: { width: 1, color: '#3b82f6' } },
        { name: 'BOLL下轨', type: 'line', data: lower, smooth: false, showSymbol: false, lineStyle: { width: 1, color: '#a855f7' } },
        { name: 'MACD', type: 'bar', xAxisIndex: 1, yAxisIndex: 1, data: macd },
        { name: 'K', type: 'line', xAxisIndex: 2, yAxisIndex: 2, data: kLine, showSymbol: false, lineStyle: { width: 1 } },
        { name: 'D', type: 'line', xAxisIndex: 2, yAxisIndex: 2, data: dLine, showSymbol: false, lineStyle: { width: 1 } },
        { name: 'J', type: 'line', xAxisIndex: 2, yAxisIndex: 2, data: jLine, showSymbol: false, lineStyle: { width: 1 } },
      ],
    };
  }, [data, code]);

  return (
    <div style={{ marginTop: 12, padding: 12, borderRadius: 8, background: 'rgba(15, 23, 42, 0.55)', border: '1px solid rgba(148, 163, 184, 0.25)' }}>
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 8 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <Clock size={14} />
          <strong>行情重放</strong>
          {(['daily', 'weekly', 'monthly'] as const).map((p) => (
            <button
              key={p}
              type="button"
              onClick={() => setPeriod(p)}
              style={{
                padding: '2px 8px',
                borderRadius: 4,
                border: '1px solid rgba(148,163,184,0.35)',
                background: period === p ? '#2563eb' : 'transparent',
                color: '#f8fafc',
                cursor: 'pointer',
              }}
            >
              {p === 'daily' ? '日' : p === 'weekly' ? '周' : '月'}
            </button>
          ))}
          <span style={{ opacity: 0.5 }}>|</span>
          <button
            type="button"
            onClick={() => setView('as_of')}
            style={{
              padding: '2px 8px',
              borderRadius: 4,
              border: '1px solid rgba(148,163,184,0.35)',
              background: view === 'as_of' ? '#059669' : 'transparent',
              color: '#f8fafc',
              cursor: 'pointer',
            }}
          >
            当时视角
          </button>
          <button
            type="button"
            onClick={() => setView('after')}
            style={{
              padding: '2px 8px',
              borderRadius: 4,
              border: '1px solid rgba(245,158,11,0.5)',
              background: view === 'after' ? '#d97706' : 'transparent',
              color: '#f8fafc',
              cursor: 'pointer',
            }}
          >
            事后视角
          </button>
        </div>
        {data && (
          <div style={{ fontSize: 12, opacity: 0.85 }}>
            来源: {data.mode} · 截止: {data.cutoff || data.as_of} · 区间: {data.available_from} ~ {data.cutoff || '最新'} · {data.bars.length} 根
          </div>
        )}
      </div>

      {view === 'after' && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '6px 10px', marginBottom: 8, borderRadius: 6, background: 'rgba(217, 119, 6, 0.2)', border: '1px solid rgba(245, 158, 11, 0.5)', fontSize: 12 }}>
          <AlertTriangle size={14} />
          事后视角包含截止日 {data?.as_of || ''} 之后的行情数据，仅用于复盘对照，不代表当时可见信息。
        </div>
      )}

      {data && data.mode === 'rebuilt' && view === 'as_of' && (
        <div style={{ padding: '6px 10px', marginBottom: 8, borderRadius: 6, background: 'rgba(59, 130, 246, 0.18)', border: '1px solid rgba(59, 130, 246, 0.45)', fontSize: 12 }}>
          当前为重建来源（mode=rebuilt），非扫描当时冻结切片。
        </div>
      )}

      {loading && <div style={{ padding: 16, fontSize: 13, opacity: 0.8 }}>正在加载 K 线与指标…</div>}
      {error && <div style={{ padding: 12, color: '#fca5a5', fontSize: 13 }}>{error}</div>}
      {!loading && !error && chartOption && (
        <ReactECharts option={chartOption} style={{ height: 320, width: '100%' }} notMerge />
      )}
      {!loading && !error && data && data.bars.length === 0 && (
        <div style={{ padding: 12, fontSize: 13, opacity: 0.75 }}>暂无可重放行情数据。</div>
      )}
    </div>
  );
}

export default function PseHistoryTab({ apiBase }: { apiBase: string }) {
  const [dateFilter, setDateFilter] = useState('');
  const [runs, setRuns] = useState<PseRun[]>([]);
  const [runsLoading, setRunsLoading] = useState(false);
  const [runsError, setRunsError] = useState<string | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string>('');
  const [group, setGroup] = useState<QueueGroup>('all');
  const [candidates, setCandidates] = useState<PseCandidateItem[]>([]);
  const [candsTotal, setCandsTotal] = useState(0);
  const [candsLoading, setCandsLoading] = useState(false);
  const [candsError, setCandsError] = useState<string | null>(null);
  const [localFilter, setLocalFilter] = useState('');
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [detailCache, setDetailCache] = useState<Record<string, PseCandidateDetail>>({});

  const selectedRun = useMemo(
    () => runs.find((r) => r.run_id === selectedRunId) || null,
    [runs, selectedRunId],
  );

  const loadRuns = useCallback(() => {
    setRunsLoading(true);
    setRunsError(null);
    const qs = new URLSearchParams({ limit: '50', offset: '0' });
    if (dateFilter.trim()) qs.set('trade_date', dateFilter.trim());
    fetch(`${apiBase}/api/pse/v1/runs?${qs.toString()}`)
      .then(async (res) => {
        const text = await res.text();
        let json: { success?: boolean; data?: { items?: PseRun[] }; error?: { message?: string } } | null = null;
        try {
          json = JSON.parse(text);
        } catch {
          json = null;
        }
        if (!res.ok || !json?.success) {
          setRunsError(json?.error?.message || `读取扫描批次失败（HTTP ${res.status}）`);
          setRuns([]);
          return;
        }
        const items: PseRun[] = json.data?.items || [];
        setRuns(items);
        setSelectedRunId((prev) => {
          if (prev && items.some((r) => r.run_id === prev)) return prev;
          const current = items.find((r) => r.is_current);
          return current?.run_id || items[0]?.run_id || '';
        });
      })
      .catch(() => setRunsError('网络错误，无法读取扫描批次'))
      .finally(() => setRunsLoading(false));
  }, [apiBase, dateFilter]);

  useEffect(() => {
    let cancelled = false;
    Promise.resolve().then(() => {
      if (!cancelled) loadRuns();
    });
    return () => {
      cancelled = true;
    };
  }, [loadRuns]);

  useEffect(() => {
    let cancelled = false;
    Promise.resolve().then(() => {
      if (cancelled) return;
      if (!selectedRun) {
        setCandidates([]);
        setCandsTotal(0);
        return;
      }
      if (selectedRun.purpose === 'formal' && selectedRun.status !== 'published' && selectedRun.status !== 'superseded') {
        setCandidates([]);
        setCandsTotal(0);
        setCandsError(null);
        return;
      }
      setCandsLoading(true);
      setCandsError(null);
      setExpandedId(null);
      const qs = new URLSearchParams({ group, limit: '200', offset: '0' });
      fetch(`${apiBase}/api/pse/v1/runs/${encodeURIComponent(selectedRun.run_id)}/candidates?${qs.toString()}`)
        .then((res) => res.json())
        .then((json) => {
          if (cancelled) return;
          if (!json?.success) {
            setCandsError(json?.error?.message || '读取候选列表失败');
            setCandidates([]);
            setCandsTotal(0);
            return;
          }
          setCandidates(json.data?.items || []);
          setCandsTotal(Number(json.data?.total || 0));
        })
        .catch(() => {
          if (!cancelled) setCandsError('网络错误，无法读取候选列表');
        })
        .finally(() => {
          if (!cancelled) setCandsLoading(false);
        });
    });
    return () => {
      cancelled = true;
    };
  }, [apiBase, selectedRun, group]);

  const toggleExpand = (candidateId: string) => {
    if (expandedId === candidateId) {
      setExpandedId(null);
      return;
    }
    setExpandedId(candidateId);
    if (detailCache[candidateId]) return;
    fetch(`${apiBase}/api/pse/v1/candidates/${encodeURIComponent(candidateId)}`)
      .then((res) => res.json())
      .then((json) => {
        if (json?.success && json.data) {
          setDetailCache((prev) => ({ ...prev, [candidateId]: json.data as PseCandidateDetail }));
        }
      })
      .catch(() => undefined);
  };

  const filteredCandidates = useMemo(() => {
    const kw = localFilter.trim().toLowerCase();
    if (!kw) return candidates;
    return candidates.filter(
      (c) => c.code.toLowerCase().includes(kw) || (c.name || '').toLowerCase().includes(kw),
    );
  }, [candidates, localFilter]);

  return (
    <section className="glass-card" style={{ padding: 20, color: '#e2e8f0' }}>
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 12, marginBottom: 16 }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 18, color: '#f8fafc' }}>PSE 扫描历史与批次追溯</h2>
          <div style={{ fontSize: 12, color: '#cbd5e1', marginTop: 4 }}>
            按行情日与批次只读查看历史候选、编排规则快照及当时视角行情（不覆盖已有评价）。
          </div>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <input
            type="date"
            value={dateFilter}
            onChange={(e) => setDateFilter(e.target.value)}
            aria-label="行情日筛选"
            style={{ padding: '4px 8px', borderRadius: 6, border: '1px solid rgba(148,163,184,0.35)', background: 'rgba(15,23,42,0.5)', color: '#f8fafc' }}
          />
          {dateFilter && (
            <button
              type="button"
              onClick={() => setDateFilter('')}
              style={{ padding: '4px 8px', borderRadius: 6, border: '1px solid rgba(148,163,184,0.35)', background: 'transparent', color: '#f8fafc', cursor: 'pointer' }}
            >
              全部日期
            </button>
          )}
          <button
            type="button"
            onClick={loadRuns}
            disabled={runsLoading}
            style={{ display: 'inline-flex', alignItems: 'center', gap: 6, padding: '5px 12px', borderRadius: 6, border: '1px solid rgba(148,163,184,0.35)', background: 'rgba(37,99,235,0.25)', color: '#f8fafc', cursor: 'pointer' }}
          >
            <RefreshCw size={14} /> 刷新
          </button>
        </div>
      </div>

      {runsError && <div style={{ padding: 12, borderRadius: 8, background: 'rgba(239,68,68,0.18)', color: '#fca5a5', marginBottom: 12 }}>{runsError}</div>}

      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 12, marginBottom: 16 }}>
        <label style={{ fontSize: 13 }}>
          批次：
          <select
            value={selectedRunId}
            onChange={(e) => setSelectedRunId(e.target.value)}
            style={{ marginLeft: 6, padding: '5px 10px', borderRadius: 6, border: '1px solid rgba(148,163,184,0.35)', background: 'rgba(15,23,42,0.75)', color: '#f8fafc' }}
          >
            {runs.length === 0 && <option value="">暂无批次</option>}
            {runs.map((r) => (
              <option key={r.run_id} value={r.run_id}>
                #{r.run_id} · {r.trade_date} · {RUN_STATUS_LABEL[r.status] || r.status}
                {r.is_current ? ' [当前]' : ''}
                {r.purpose === 'research' ? ' [研究]' : ''}
              </option>
            ))}
          </select>
        </label>

        <div style={{ display: 'flex', gap: 6 }}>
          {(['all', 'new', 'initial', 'gap'] as QueueGroup[]).map((g) => (
            <button
              key={g}
              type="button"
              onClick={() => setGroup(g)}
              style={{
                padding: '4px 10px',
                borderRadius: 6,
                border: '1px solid rgba(148,163,184,0.35)',
                background: group === g ? '#2563eb' : 'transparent',
                color: '#f8fafc',
                cursor: 'pointer',
                fontSize: 13,
              }}
            >
              {g === 'all' ? '全部' : g === 'new' ? '新增' : g === 'initial' ? '初始' : '基准缺口'}
            </button>
          ))}
        </div>

        <input
          type="text"
          placeholder="临时筛选代码/名称（仅前端显示）"
          value={localFilter}
          onChange={(e) => setLocalFilter(e.target.value)}
          style={{ marginLeft: 'auto', padding: '5px 10px', borderRadius: 6, border: '1px solid rgba(148,163,184,0.35)', background: 'rgba(15,23,42,0.5)', color: '#f8fafc', minWidth: 220 }}
        />
      </div>

      {selectedRun && (
        <div style={{ padding: 12, borderRadius: 8, background: 'rgba(15,23,42,0.45)', border: '1px solid rgba(148,163,184,0.2)', marginBottom: 16, fontSize: 13, display: 'flex', flexWrap: 'wrap', gap: 16 }}>
          <span>批次: <strong>#{selectedRun.run_id}</strong> {selectedRun.is_current && <span style={{ color: '#34d399', fontWeight: 600 }}>（当前正式）</span>}</span>
          <span>行情日: <strong>{selectedRun.trade_date}</strong></span>
          <span>状态: <strong>{RUN_STATUS_LABEL[selectedRun.status] || selectedRun.status}</strong></span>
          <span>周期: <strong>{selectedRun.period}</strong></span>
          <span>池: {selectedRun.counts?.pool ?? 0}</span>
          <span>正常: {selectedRun.counts?.ok ?? 0}</span>
          <span>跳过: {selectedRun.counts?.skipped ?? 0}</span>
          <span>异常: {selectedRun.counts?.errors ?? 0}</span>
          <span>原始命中: {selectedRun.counts?.matches ?? 0}</span>
          <span>去重候选: {selectedRun.counts?.candidates ?? 0}</span>
          {selectedRun.baseline_id && <span>基准批: #{selectedRun.baseline_id}</span>}
          {selectedRun.error && <span style={{ color: '#fca5a5' }}>错误: {selectedRun.error}</span>}
        </div>
      )}

      {!selectedRun && !runsLoading && (
        <div style={{ padding: 24, textAlign: 'center', opacity: 0.75 }}>暂无扫描批次记录。</div>
      )}

      {selectedRun && (selectedRun.status === 'failed' || selectedRun.status === 'partial') && (
        <div style={{ padding: 16, borderRadius: 8, background: 'rgba(239,68,68,0.15)', border: '1px solid rgba(239,68,68,0.4)', color: '#fecaca', marginBottom: 12 }}>
          本批次状态为「{RUN_STATUS_LABEL[selectedRun.status]}」：{selectedRun.error || '请检查扫描成员异常明细'}
        </div>
      )}

      {selectedRun && selectedRun.purpose === 'formal' && ['queued', 'running', 'ready'].includes(selectedRun.status) && (
        <div style={{ padding: 20, borderRadius: 8, background: 'rgba(59,130,246,0.12)', border: '1px solid rgba(59,130,246,0.35)' }}>
          本批次尚未正式发布（{RUN_STATUS_LABEL[selectedRun.status]}），暂不展示候选名单。
        </div>
      )}

      {candsError && <div style={{ padding: 12, color: '#fca5a5' }}>{candsError}</div>}
      {candsLoading && <div style={{ padding: 16, opacity: 0.8 }}>正在加载候选名单…</div>}

      {selectedRun &&
        !candsLoading &&
        (selectedRun.status === 'published' || selectedRun.status === 'superseded' || selectedRun.status === 'completed') &&
        candidates.length === 0 && (
          <div style={{ padding: 24, textAlign: 'center', opacity: 0.8 }}>
            {group === 'gap'
              ? '当前批次无基准缺口候选。'
              : (selectedRun.counts?.candidates ?? 0) === 0
                ? '本批次已成功完成，但符合条件的命中为零（有效零命中）。'
                : '当前队列筛选下暂无候选。'}
          </div>
        )}

      {filteredCandidates.length > 0 && (
        <div style={{ overflowX: 'auto' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
            <thead>
              <tr style={{ borderBottom: '1px solid rgba(148,163,184,0.25)', textAlign: 'left', opacity: 0.85 }}>
                <th style={{ padding: '8px 6px', width: 32 }} />
                <th style={{ padding: '8px 6px' }}>总名次</th>
                <th style={{ padding: '8px 6px' }}>新增名次</th>
                <th style={{ padding: '8px 6px' }}>代码</th>
                <th style={{ padding: '8px 6px' }}>名称</th>
                <th style={{ padding: '8px 6px' }}>最高分</th>
                <th style={{ padding: '8px 6px' }}>状态</th>
                <th style={{ padding: '8px 6px' }}>合格命中数</th>
              </tr>
            </thead>
            <tbody>
              {filteredCandidates.map((c) => {
                const isOpen = expandedId === c.candidate_id;
                const detail = detailCache[c.candidate_id];
                return (
                  <>
                    <tr
                      key={c.candidate_id}
                      onClick={() => toggleExpand(c.candidate_id)}
                      style={{ borderBottom: '1px solid rgba(148,163,184,0.12)', cursor: 'pointer', background: isOpen ? 'rgba(37,99,235,0.12)' : 'transparent' }}
                    >
                      <td style={{ padding: '8px 6px' }}>{isOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}</td>
                      <td style={{ padding: '8px 6px' }}>{c.rank_all}</td>
                      <td style={{ padding: '8px 6px' }}>{c.rank_new ?? '—'}</td>
                      <td style={{ padding: '8px 6px', fontFamily: 'monospace' }}>{c.code}</td>
                      <td style={{ padding: '8px 6px' }}>{c.name || '—'}</td>
                      <td style={{ padding: '8px 6px' }}>{c.score !== null ? c.score.toFixed(2) : '—'}</td>
                      <td style={{ padding: '8px 6px' }}>{STATUS_LABEL[c.status] || c.status}</td>
                      <td style={{ padding: '8px 6px' }}>{c.match_count}</td>
                    </tr>
                    {isOpen && (
                      <tr key={`${c.candidate_id}-detail`}>
                        <td colSpan={8} style={{ padding: '12px 16px', background: 'rgba(15,23,42,0.35)' }}>
                          {!detail && <div style={{ opacity: 0.75 }}>正在加载命中明细…</div>}
                          {detail && (
                            <div>
                              <div style={{ fontSize: 12, marginBottom: 8, opacity: 0.85 }}>
                                原始命中 {detail.matches.length} 条（合格 {detail.match_count} 条） · 证据 ID #{detail.evidence_id}
                              </div>
                              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                                {detail.matches.map((m) => (
                                  <div
                                    key={m.match_id}
                                    style={{
                                      padding: '8px 10px',
                                      borderRadius: 6,
                                      border: '1px solid rgba(148,163,184,0.2)',
                                      background: m.is_best ? 'rgba(16,185,129,0.12)' : 'rgba(15,23,42,0.45)',
                                      fontSize: 12,
                                    }}
                                  >
                                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12 }}>
                                      <strong>{m.pattern_name}</strong>
                                      <span style={{ opacity: 0.7 }}>{m.pattern_key}</span>
                                      <span>区间: {m.start_date} ~ {m.end_date}</span>
                                      <span>序列: <code>{m.matched_states}</code></span>
                                      <span>得分: {m.score !== null ? m.score.toFixed(2) : '—'}</span>
                                      <span>{m.eligible ? '合格' : '非近端(过期)'}</span>
                                      {m.is_best && <span style={{ color: '#34d399' }}>主展示</span>}
                                      <span style={{ opacity: 0.55 }}>快照: {m.pattern_digest.slice(0, 10)}</span>
                                    </div>
                                    {(m.edge_hits.length > 0 || m.indicator_hits.length > 0) && (
                                      <div style={{ marginTop: 4, opacity: 0.8, display: 'flex', gap: 12 }}>
                                        {m.edge_hits.length > 0 && <span>边条件命中: {m.edge_hits.length} 条</span>}
                                        {m.indicator_hits.length > 0 && <span>指标条件命中: {m.indicator_hits.length} 条</span>}
                                      </div>
                                    )}
                                  </div>
                                ))}
                              </div>
                              <ReplayChartPanel
                                apiBase={apiBase}
                                evidenceId={detail.evidence_id}
                                code={detail.code}
                              />
                            </div>
                          )}
                        </td>
                      </tr>
                    )}
                  </>
                );
              })}
            </tbody>
          </table>
          <div style={{ marginTop: 8, fontSize: 12, opacity: 0.7 }}>
            当前显示 {filteredCandidates.length} / {candsTotal} 只候选。
          </div>
        </div>
      )}
    </section>
  );
}
