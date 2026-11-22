// =============================================================================
// Pattern Search Engine (PSE) - 归一化研盘工作台 UI 主程序 (App.tsx)
// 职责：实现极速扫描大PK、起始点归零百分比重合 Kline 绘制、高斯事件悬浮气泡标注、滚动无偏回测图表、自适应反馈闭环
// =============================================================================

import { useState, useEffect, useLayoutEffect, useRef, type CSSProperties, type MutableRefObject, type ReactNode } from 'react';
import type { KeyboardEvent as ReactKeyboardEvent, MouseEvent as ReactMouseEvent } from 'react';
import ReactECharts from 'echarts-for-react';
import {
  TrendingUp,
  BarChart2,
  Calendar,
  Settings,
  Play,
  RotateCcw,
  Star,
  Trash2,
  AlertTriangle,
  Award,
  Sliders,
  Sparkles,
  Database,
  Info,
  Search,
  ChevronDown,
  ChevronUp,
  GripVertical,
  Ruler,
  X
} from 'lucide-react';
import './App.css';
import { DatePickerField } from './components/DatePickerField';

// -----------------------------------------------------------------------------
// 1. 类型定义 (TypeScript Interface)
// -----------------------------------------------------------------------------
interface Template {
  id: number;
  name: string;
  type: string;
  created_at: string;
  config?: any;
  weights?: Record<string, number>;
}

interface ScanResult {
  id: number;
  date: string;
  code: string;
  name: string;
  similarity_score: number;
  sub_scores: {
    trend_score: number;
    boll_score: number;
    volume_score: number;
    candle_score: number;
    volatility_score: number;
    event_score?: number;
  };
  explanation: string;
  risk_tips: string;
}

interface Bar {
  date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  boll_mid?: number;
  boll_upper?: number;
  boll_lower?: number;
  pct_b?: number | null;
  /** Chart Subpane — 通达信 MACD/KDJ（仅 /api/stocks/.../bars） */
  dif?: number | null;
  dea?: number | null;
  macd?: number | null;
  k?: number | null;
  d?: number | null;
  j?: number | null;
}

interface StockSearchItem {
  code: string;
  name: string;
  board?: string;
  industry?: string;
}

interface BollEdgeHit {
  from: string;
  to: string;
  when: string;
  date: string;
  idx?: number;
}

interface BollIndicatorHit {
  type: string;
  date?: string;
  idx?: number;
  max_breach_bars?: number;
  breach_count?: number;
  breach_dates?: string[];
}

interface BollPatternIndicator {
  type: 'kdj_golden_cross' | 'j_above_kd' | string;
  max_breach_bars?: number;
}

/** 看盘 / 编排共用 K 线周期（ADR 0005 / 0006） */
type ChartPeriod = 'daily' | 'weekly' | 'monthly';

interface BollPatternEdge {
  from: string;
  to: string;
  when: string;
}

interface BollPatternMatch {
  id: number;
  code: string;
  name?: string;
  pattern_id: string;
  pattern_name: string;
  period?: ChartPeriod;
  start_date: string;
  end_date: string;
  matched_states: string;
  score: number | null;
  edge_hits?: BollEdgeHit[];
  indicator_hits?: BollIndicatorHit[];
  scan_date: string | null;
  window_days: number;
  favorited?: boolean;
  favorite_id?: number | null;
  favorite_note?: string;
}

/** 布林命中收藏快照（与扫描结果脱钩）；source=stock 为个股走势收藏 */
interface BollPatternFavorite {
  id: number;
  code: string;
  name?: string;
  pattern_id: string;
  pattern_name: string;
  period?: ChartPeriod;
  start_date: string;
  end_date: string;
  matched_states: string;
  score: number | null;
  edge_hits?: BollEdgeHit[];
  indicator_hits?: BollIndicatorHit[];
  scan_date: string | null;
  window_days: number | null;
  source_match_id?: number | null;
  note: string;
  favorited_at?: string | null;
  /** pattern=布林命中快照；stock=个股走势收藏（通达信 PSE收藏） */
  source?: 'pattern' | 'stock';
}

const STOCK_FAVORITE_PATTERN_ID = '__stock__';

interface BollPatternMeta {
  id: string;
  name: string;
  enabled: boolean;
  period?: ChartPeriod;
  regex?: string;
  min_total_days?: number;
  zone_thresholds?: Record<string, [string | number, string | number]> | null;
  denoise_min_len?: number | null;
  edges?: BollPatternEdge[];
  indicators?: BollPatternIndicator[];
  sort_order?: number;
  effective?: {
    zone_thresholds: Record<string, [string | number, string | number]>;
    denoise_min_len: number;
  };
}

interface BollScanProgress {
  running: boolean;
  phase: 'idle' | 'preparing' | 'scanning' | 'done' | 'failed' | string;
  current: number;
  total: number;
  scanned: number;
  skipped: number;
  errors: number;
  matches: number;
  percent: number;
  window_days: number | null;
  period?: string | null;
  scan_date: string | null;
  current_code: string | null;
  message: string;
  started_at: string | null;
  finished_at: string | null;
  summary: Record<string, unknown> | null;
  error: string | null;
}

interface MatchedEvent {
  event_type: string;
  date: string;
  confidence: number;
  evidence: string;
}

interface ComparePayload {
  template_symbol: string;
  candidate_symbol: string;
  window_size: number;
  temp_bars: Bar[];
  cand_bars: Bar[];
  similarity_scores: {
    total_score: number;
    breakdown: Record<string, number>;
  };
  alignment_path: [number, number][];
  matched_events: MatchedEvent[];
  explanation_facts: {
    positive_facts: { field: string; text: string; confidence: number }[];
    negative_facts: { field: string; text: string; confidence: number }[];
  };
}

interface BacktestResult {
  backtest_id: string;
  template_id: number;
  summary: {
    total_signals: number;
    winning_rate_5d: number;
    winning_rate_10d: number;
    winning_rate_20d: number;
    avg_return_5d: number;
    avg_return_10d: number;
    avg_return_20d: number;
    avg_alpha_5d: number;
    avg_alpha_10d: number;
    avg_alpha_20d: number;
    profit_loss_ratio: number;
    max_drawdown: number;
  };
  equity_curve: {
    trade_date: string;
    portfolio_value: number;
    benchmark_value: number;
  }[];
  trade_details: any[];
}

type ZoneBounds = { m: number; h: number; u: number };

/** 个股走势 · 回看 K 根数快捷选项（当前周期） */
const STOCK_VIEW_LOOKBACK_PRESETS = [60, 100, 120, 250] as const;

const CHART_PERIOD_OPTIONS: { value: ChartPeriod; label: string }[] = [
  { value: 'daily', label: '日' },
  { value: 'weekly', label: '周' },
  { value: 'monthly', label: '月' },
];

const CHART_PERIOD_LOOKBACK_DEFAULTS: Record<ChartPeriod, number> = {
  daily: 60,
  weekly: 104,
  monthly: 60,
};

const CHART_PERIOD_LABEL: Record<ChartPeriod, string> = {
  daily: '日',
  weekly: '周',
  monthly: '月',
};

/** zone 验真条：日线读库，周/月现算（edges 仍仅日线） */
const bollStatesUrl = (apiBase: string, code: string, period: ChartPeriod, limit = 60) =>
  `${apiBase}/api/stocks/${code}/boll-states?limit=${limit}&period=${period}`;

/** A股看盘：涨红跌绿；阴线 RGB(84,255,255) */
const CHART_UP_RED = '#ef4444';
const CHART_DOWN_GREEN = '#54ffff';

/** 布林命中详情：命中结束日后最多再展示的同周期 K 根数（有多少拉多少，直到库内最新） */
const BOLL_MATCH_FORWARD_BARS = 500;


/** %B 轴上的合法分区：0 ≤ m < h < u ≤ 1（越界值一律视为非法，禁止落库） */
function isZoneBoundsOrdered(b: ZoneBounds): boolean {
  return (
    Number.isFinite(b.m) &&
    Number.isFinite(b.h) &&
    Number.isFinite(b.u) &&
    b.m >= 0 &&
    b.u <= 1 &&
    b.m < b.h &&
    b.h < b.u
  );
}

/** 说清到底哪一项不对：越界 / 倒序 / 间隔过小，给出可直接照做的修正值
 *  文案统一为「A 的 x 必须小于 B 的 y」句式，拖手柄和手输共用同一句，避免两套说法。 */
function describeZoneConflict(b: ZoneBounds): string | null {
  if (!Number.isFinite(b.m) || !Number.isFinite(b.h) || !Number.isFinite(b.u)) {
    return '三个分界都必须是数字';
  }
  if (b.m < 0) return `L↔M 的 ${formatZoneBound(b.m)} 不能小于 0（%B 轴的下限）`;
  if (b.u > 1) return `H↔U 的 ${formatZoneBound(b.u)} 不能大于 1（%B 轴的上限）`;
  if (b.m >= b.h) {
    return `L↔M 的 ${formatZoneBound(b.m)} 必须小于 M↔H 的 ${formatZoneBound(b.h)}（建议把 L↔M 改到 ${formatZoneBound(Math.max(0, b.h - 0.01))} 或更小）`;
  }
  if (b.h >= b.u) {
    return `M↔H 的 ${formatZoneBound(b.h)} 必须小于 H↔U 的 ${formatZoneBound(b.u)}（建议把 M↔H 改到 ${formatZoneBound(Math.max(b.m + 0.01, b.u - 0.01))} 或更小）`;
  }
  if (b.h - b.m < 0.01) {
    return `L↔M 的 ${formatZoneBound(b.m)} 与 M↔H 的 ${formatZoneBound(b.h)} 只差 ${formatZoneBound(b.h - b.m)}，相邻分界至少要差 0.01`;
  }
  if (b.u - b.h < 0.01) {
    return `M↔H 的 ${formatZoneBound(b.h)} 与 H↔U 的 ${formatZoneBound(b.u)} 只差 ${formatZoneBound(b.u - b.h)}，相邻分界至少要差 0.01`;
  }
  return null;
}

/** 冲突文案里的数字与界面统一：固定两位小数（v1.3 全站唯一精度规则） */
function formatZoneBound(n: number): string {
  if (!Number.isFinite(n)) return '—';
  return n.toFixed(2);
}

const WEEKDAY_CN = ['日', '一', '二', '三', '四', '五', '六'] as const;

/** 图表悬浮框：`YYYY-MM-DD` → `YYYY-MM-DD 星期四`（按本地日历解析，避免 UTC 偏一天） */
function formatDateWithWeekday(dateStr: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(dateStr);
  if (!m) return dateStr;
  const y = Number(m[1]);
  const mo = Number(m[2]);
  const d = Number(m[3]);
  const dt = new Date(y, mo - 1, d);
  if (Number.isNaN(dt.getTime())) return dateStr;
  return `${m[0]} 星期${WEEKDAY_CN[dt.getDay()]}`;
}

const fmtIndicatorNum = (v: number | null | undefined, digits = 2) =>
  v == null || Number.isNaN(Number(v)) ? 'N/A' : Number(v).toFixed(digits);

/** 通达信式副图抬头：MACD(12,26,9) DIF: … DEA: … MACD: … */
function buildMacdSubpaneTitle(bar: Bar | undefined) {
  const macd = bar?.macd;
  const macdColor =
    macd == null || Number.isNaN(Number(macd))
      ? '#94a3b8'
      : Number(macd) >= 0
        ? CHART_UP_RED
        : CHART_DOWN_GREEN;
  return {
    text: `{name|MACD(12,26,9)}  {dif|DIF: ${fmtIndicatorNum(bar?.dif)}}  {dea|DEA: ${fmtIndicatorNum(bar?.dea)}}  {macd|MACD: ${fmtIndicatorNum(macd)}}`,
    textStyle: {
      fontSize: 10,
      rich: {
        name: { color: '#94a3b8' },
        dif: { color: '#e2e8f0', fontFamily: 'monospace', fontWeight: 600 },
        dea: { color: '#facc15', fontFamily: 'monospace', fontWeight: 600 },
        macd: { color: macdColor, fontFamily: 'monospace', fontWeight: 600 },
      },
    },
  };
}

/** 通达信式副图抬头：KDJ(9,3,3) K: … D: … J: … */
function buildKdjSubpaneTitle(bar: Bar | undefined) {
  return {
    text: `{name|KDJ(9,3,3)}  {k|K: ${fmtIndicatorNum(bar?.k)}}  {d|D: ${fmtIndicatorNum(bar?.d)}}  {j|J: ${fmtIndicatorNum(bar?.j)}}`,
    textStyle: {
      fontSize: 10,
      rich: {
        name: { color: '#94a3b8' },
        k: { color: '#e2e8f0', fontFamily: 'monospace', fontWeight: 600 },
        d: { color: '#facc15', fontFamily: 'monospace', fontWeight: 600 },
        j: { color: '#d946ef', fontFamily: 'monospace', fontWeight: 600 },
      },
    },
  };
}

function subpaneTitlesOption(bar: Bar | undefined) {
  return [
    {
      id: 'subpane-macd',
      left: 56,
      top: '32.55%',
      padding: 0,
      ...buildMacdSubpaneTitle(bar),
    },
    {
      id: 'subpane-kdj',
      left: 56,
      top: '50.55%',
      padding: 0,
      ...buildKdjSubpaneTitle(bar),
    },
  ];
}

/** 从 updateAxisPointer 事件解析当前 K 线 dataIndex */
function axisPointerDataIndex(event: any, bars: Bar[]): number | null {
  const infos = event?.axesInfo;
  if (!Array.isArray(infos)) return null;
  for (const info of infos) {
    const di = info?.seriesDataIndices?.[0]?.dataIndex;
    if (typeof di === 'number' && di >= 0 && di < bars.length) return di;
    if (typeof info?.value === 'string') {
      const found = bars.findIndex((b) => b.date === info.value);
      if (found >= 0) return found;
    }
  }
  return null;
}

/** 十字光标移动时刷新 MACD/KDJ 副图左上角数值（通达信式） */
function syncSubpaneTitles(
  chart: { setOption: (opt: object, opts?: object) => void } | null | undefined,
  bars: Bar[],
  idx: number,
  idxRef: MutableRefObject<number | null>,
) {
  if (!chart || !bars.length) return;
  const safeIdx = Math.max(0, Math.min(idx, bars.length - 1));
  if (idxRef.current === safeIdx) return;
  idxRef.current = safeIdx;
  const bar = bars[safeIdx];
  chart.setOption(
    {
      title: [
        { id: 'subpane-macd', ...buildMacdSubpaneTitle(bar) },
        { id: 'subpane-kdj', ...buildKdjSubpaneTitle(bar) },
      ],
    },
    { lazyUpdate: true },
  );
}

function makeSubpanePointerEvents(
  chartRef: MutableRefObject<{ getEchartsInstance: () => { setOption: (opt: object, opts?: object) => void } } | null>,
  barsRef: MutableRefObject<Bar[]>,
  idxRef: MutableRefObject<number | null>,
) {
  return {
    updateAxisPointer: (event: any) => {
      const bars = barsRef.current;
      const idx = axisPointerDataIndex(event, bars);
      if (idx == null) return;
      syncSubpaneTitles(chartRef.current?.getEchartsInstance?.(), bars, idx, idxRef);
    },
    globalout: () => {
      const bars = barsRef.current;
      if (!bars.length) return;
      syncSubpaneTitles(
        chartRef.current?.getEchartsInstance?.(),
        bars,
        bars.length - 1,
        idxRef,
      );
    },
  };
}

const ZONE_CHAR_LABEL: Record<string, string> = {
  L: '中轨下方',
  M: '贴中轨',
  H: '中轨↔上轨',
  U: '触及/突破上轨',
  N: '无效',
};

/** 把 "MUUHMM" 这类 zone 串折成「贴中轨×1 → 触及/突破上轨×2 → …」，供 tooltip 与图例使用 */
function expandZoneString(s: string | null | undefined): string {
  if (!s) return '';
  const runs: { ch: string; n: number }[] = [];
  for (const ch of s) {
    const last = runs[runs.length - 1];
    if (last && last.ch === ch) last.n += 1;
    else runs.push({ ch, n: 1 });
  }
  return runs.map(r => `${ZONE_CHAR_LABEL[r.ch] ?? r.ch}×${r.n}`).join(' → ');
}

const ZONE_LEGEND = 'L 中轨下方 · M 贴中轨 · H 中轨与上轨之间 · U 触及/突破上轨（悬停可看中文展开）';

/** 与 backend zone.py 一致：左闭右开 L/M/H/U；无效 → N */
function zoneFromPctB(pctB: number | null | undefined, bounds: ZoneBounds): string {
  if (pctB == null || Number.isNaN(Number(pctB))) return 'N';
  const x = Number(pctB);
  if (!Number.isFinite(x)) return 'N';
  if (x < bounds.m) return 'L';
  if (x < bounds.h) return 'M';
  if (x < bounds.u) return 'H';
  return 'U';
}

const BOLL_ZONE_LABEL: Record<string, string> = {
  L: '中轨下方',
  M: '贴中轨',
  H: '中上轨之间',
  U: '触及/突破上轨',
};

type BollRegexDescribe = {
  ok: boolean;
  text: string;
  kind: 'ok' | 'empty' | 'unsupported' | 'invalid';
};

function describeBollQuantifier(q: string): string {
  if (!q) return '1日';
  if (q === '+') return '持续1日以上';
  if (q === '*') return '可有可无';
  if (q === '?') return '可选1日';
  let m = q.match(/^\{(\d+)\}$/);
  if (m) return `${m[1]}日`;
  m = q.match(/^\{(\d+),\}$/);
  if (m) return `至少${m[1]}日`;
  m = q.match(/^\{(\d+),(\d+)\}$/);
  if (m) return `${m[1]}～${m[2]}日`;
  return '未知量词';
}

/** 将简单 L/M/H/U 编排正则译为「→」阶段链；复杂写法不硬译。 */
function describeBollRegex(regex: string): BollRegexDescribe {
  const raw = (regex || '').trim();
  if (!raw) return { ok: false, text: '请填写 regex', kind: 'empty' };

  try {
    // 与后端 re.compile 一致：先确认语法可编译
    // eslint-disable-next-line no-new
    new RegExp(raw);
  } catch {
    return { ok: false, text: '正则语法无效', kind: 'invalid' };
  }

  const compact = raw.replace(/\s+/g, '');
  const simpleFull = /^([LMHU](\+|\*|\?|\{\d+,\d+\}|\{\d+,\}|\{\d+\})?)+$/;
  if (!simpleFull.test(compact)) {
    return {
      ok: false,
      text: '暂不支持该写法（仅支持 L/M/H/U + 简单量词连续串）',
      kind: 'unsupported',
    };
  }

  const stages: string[] = [];
  const tokenRe = /([LMHU])(\+|\*|\?|\{\d+,\d+\}|\{\d+,\}|\{\d+\})?/g;
  let m: RegExpExecArray | null;
  while ((m = tokenRe.exec(compact)) !== null) {
    const label = BOLL_ZONE_LABEL[m[1]] || m[1];
    stages.push(`${label}（${describeBollQuantifier(m[2] || '')}）`);
  }
  if (stages.length === 0) {
    return { ok: false, text: '暂不支持该写法（仅支持 L/M/H/U + 简单量词连续串）', kind: 'unsupported' };
  }
  return { ok: true, text: stages.join(' → '), kind: 'ok' };
}

function bollRegexDescribeColor(kind: BollRegexDescribe['kind']): string {
  if (kind === 'ok') return 'var(--color-text-muted)';
  if (kind === 'empty') return 'var(--color-text-muted)';
  return '#fbbf24';
}

function ZoneBoundStepper({
  value,
  onChange,
  invalid = false,
  title,
  disabled = false,
}: {
  value: number;
  onChange: (n: number) => void;
  invalid?: boolean;
  title?: string;
  disabled?: boolean;
}) {
  const step = 0.01;
  /** 输入中的原样文本：不在这里补零，否则用户打 0.5 会被撑成 0.50、光标乱跳 */
  const [draft, setDraft] = useState<string | null>(null);
  /** %B 轴是 0–1：± 按钮是常态操作，必须自己夹住，不能把越界值交给用户去发现 */
  const clampBound = (n: number) => {
    if (!Number.isFinite(n)) return 0;
    return Math.min(1, Math.max(0, Math.round(n * 10000) / 10000));
  };
  const bump = (dir: 1 | -1) => {
    if (disabled) return;
    setDraft(null);
    onChange(clampBound(value + dir * step));
  };
  const atMin = value <= 0;
  const atMax = value >= 1;
  const border = invalid ? '#ef4444' : 'rgba(96, 165, 250, 0.55)';
  const btnStyle: CSSProperties = {
    width: '1.7rem',
    height: '1.7rem',
    padding: 0,
    border: `1px solid ${border}`,
    borderRadius: '4px',
    background: 'rgba(59, 130, 246, 0.28)',
    color: '#e2e8f0',
    fontSize: '1rem',
    fontWeight: 700,
    lineHeight: 1,
    cursor: disabled ? 'not-allowed' : 'pointer',
    display: 'inline-flex',
    alignItems: 'center',
    justifyContent: 'center',
    flexShrink: 0,
    opacity: disabled ? 0.45 : 1,
  };

  return (
    <div className="zone-bound-stepper" style={{ display: 'flex', alignItems: 'center', gap: '0.3rem' }} title={title}>
      <button type="button" aria-label="减小" className="zone-bound-stepper__btn" disabled={disabled || atMin} style={{ ...btnStyle, opacity: disabled || atMin ? 0.45 : 1, cursor: disabled || atMin ? 'not-allowed' : 'pointer' }} onClick={() => bump(-1)}>−</button>
      <input
        type="number"
        step={step}
        value={draft ?? formatZoneBound(value)}
        disabled={disabled}
        onChange={e => {
          setDraft(e.target.value);
          if (e.target.value.trim() === '') return;
          const n = Number(e.target.value);
          if (Number.isFinite(n)) onChange(n);
        }}
        onBlur={() => setDraft(null)}
        className="zone-bound-stepper__input"
        style={{
          width: '4.2rem',
          height: '1.7rem',
          border: `1px solid ${border}`,
          borderRadius: '4px',
          padding: '0 0.3rem',
          textAlign: 'center',
          background: 'rgba(15, 23, 42, 0.85)',
          color: '#f8fafc',
          fontFamily: 'monospace',
          fontSize: '0.82rem',
          opacity: disabled ? 0.55 : 1,
        }}
      />
      <button type="button" aria-label="增大" className="zone-bound-stepper__btn" disabled={disabled || atMax} style={{ ...btnStyle, opacity: disabled || atMax ? 0.45 : 1, cursor: disabled || atMax ? 'not-allowed' : 'pointer' }} onClick={() => bump(1)}>+</button>
    </div>
  );
}

/** 整数步进：显式 +/-，避免深色主题下原生 spinner 几乎看不见 */
function IntStepper({
  value,
  onChange,
  min,
  max,
  step = 1,
  title,
  disabled = false,
}: {
  value: number;
  onChange: (n: number) => void;
  min?: number;
  max?: number;
  step?: number;
  title?: string;
  disabled?: boolean;
}) {
  const clamp = (n: number) => {
    let next = Number.isFinite(n) ? n : (min ?? 0);
    if (min != null) next = Math.max(min, next);
    if (max != null) next = Math.min(max, next);
    return Math.trunc(next);
  };
  const bump = (dir: 1 | -1) => {
    if (disabled) return;
    onChange(clamp((value || 0) + dir * step));
  };
  const atMin = min != null && value <= min;
  const atMax = max != null && value >= max;

  return (
    <div
      className="zone-bound-stepper"
      style={{ display: 'flex', alignItems: 'center', gap: '0.35rem' }}
      title={title}
    >
      <button
        type="button"
        aria-label="减小"
        className="zone-bound-stepper__btn"
        disabled={disabled || atMin}
        onClick={() => bump(-1)}
      >
        −
      </button>
      <input
        type="number"
        min={min}
        max={max}
        step={step}
        value={value}
        disabled={disabled}
        className="zone-bound-stepper__input"
        onChange={e => onChange(Number(e.target.value))}
        onBlur={() => onChange(clamp(value))}
      />
      <button
        type="button"
        aria-label="增大"
        className="zone-bound-stepper__btn"
        disabled={disabled || atMax}
        onClick={() => bump(1)}
      >
        +
      </button>
    </div>
  );
}

/** 分区尺子：一条 %B 轴（0→1，两端 ±∞）+ 3 个可拖手柄 + 3 个数字框（双向同步）。
 *  手柄拖动时由控件自身保证 单调不交叉（不需要用户思考约束）；数字框允许输入非法值，交给保存校验拦截。 */
const RULER_MIN_GAP = 0.01;

/** 分区尺子的出厂默认值：仅用于「库里还没有全局值」这种情况，不能拿未保存的草稿顶替 */
const DEFAULT_ZONE_BOUNDS: ZoneBounds = { m: 0.35, h: 0.65, u: 0.95 };

function sameZoneBounds(a: ZoneBounds, b: ZoneBounds): boolean {
  return (
    Math.abs(a.m - b.m) < 1e-9 &&
    Math.abs(a.h - b.h) < 1e-9 &&
    Math.abs(a.u - b.u) < 1e-9
  );
}

function ZoneRuler({
  bounds,
  onChange,
  showInvalid = false,
  disabled = false,
}: {
  bounds: ZoneBounds;
  onChange: (next: ZoneBounds) => void;
  showInvalid?: boolean;
  disabled?: boolean;
}) {
  const trackRef = useRef<HTMLDivElement | null>(null);
  const [dragKey, setDragKey] = useState<keyof ZoneBounds | null>(null);
  // 输入即校验：只要三个分界不满足 m < h < u 就红框 + 内联提示，不等点保存
  const invalid = showInvalid || !isZoneBoundsOrdered(bounds);

  const clampAt = (key: keyof ZoneBounds, raw: number) => {
    const v = Math.min(1, Math.max(0, raw));
    if (key === 'm') return Math.round(Math.min(v, bounds.h - RULER_MIN_GAP) * 10000) / 10000;
    if (key === 'u') return Math.round(Math.max(v, bounds.h + RULER_MIN_GAP) * 10000) / 10000;
    const lo = bounds.m + RULER_MIN_GAP;
    const hi = bounds.u - RULER_MIN_GAP;
    const clamped = lo <= hi ? Math.min(Math.max(v, lo), hi) : v;
    return Math.round(clamped * 10000) / 10000;
  };

  const ratioAt = (clientX: number) => {
    const el = trackRef.current;
    if (!el) return 0;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0) return 0;
    return (clientX - rect.left) / rect.width;
  };

  const dragTo = (key: keyof ZoneBounds, clientX: number) => {
    if (disabled) return;
    onChange({ ...bounds, [key]: clampAt(key, ratioAt(clientX)) });
  };

  /** 键盘/步进走这里：直接给比例值，不经过 clientX 通道 */
  const stepTo = (key: keyof ZoneBounds, delta: number) => {
    if (disabled) return;
    onChange({ ...bounds, [key]: clampAt(key, bounds[key] + delta) });
  };

  const pct = (n: number) => `${Math.min(100, Math.max(0, n * 100))}%`;
  const segments = [
    { key: 'L', from: 0, to: bounds.m, color: '#64748b', label: 'L' },
    { key: 'M', from: bounds.m, to: bounds.h, color: '#3b82f6', label: 'M' },
    { key: 'H', from: bounds.h, to: bounds.u, color: '#f59e0b', label: 'H' },
    { key: 'U', from: bounds.u, to: 1, color: '#ef4444', label: 'U' },
  ];
  const handles: Array<{ key: keyof ZoneBounds; label: string; color: string }> = [
    { key: 'm', label: 'L↔M', color: '#94a3b8' },
    { key: 'h', label: 'M↔H', color: '#60a5fa' },
    { key: 'u', label: 'H↔U', color: '#fbbf24' },
  ];
  // 数值标签常显：相邻太近会互相压住。分行阈值必须用实测像素，不能写死比例——
  // 抽屉里轴约 350px、编辑面板里更窄，同一个百分比对应的像素宽度差很多。
  const [metrics, setMetrics] = useState({ axisW: 0, labelW: 0, tickW: 0, padX: 0 });
  const firstValueRef = useRef<HTMLSpanElement | null>(null);
  const firstTickRef = useRef<HTMLSpanElement | null>(null);
  useLayoutEffect(() => {
    const track = trackRef.current;
    if (!track) return;
    const root = track.closest('.zone-ruler');
    const measure = () => {
      const axisW = track.getBoundingClientRect().width;
      const labelW = firstValueRef.current?.getBoundingClientRect().width ?? 0;
      const tickW = firstTickRef.current?.getBoundingClientRect().width ?? 0;
      const padX = root ? parseFloat(getComputedStyle(root).paddingLeft) || 0 : 0;
      setMetrics(prev =>
        Math.abs(prev.axisW - axisW) < 0.5 &&
        Math.abs(prev.labelW - labelW) < 0.5 &&
        Math.abs(prev.tickW - tickW) < 0.5 &&
        Math.abs(prev.padX - padX) < 0.5
          ? prev
          : { axisW, labelW, tickW, padX }
      );
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(track);
    if (firstValueRef.current) ro.observe(firstValueRef.current);
    if (firstTickRef.current) ro.observe(firstTickRef.current);
    return () => ro.disconnect();
  }, []);

  /**
   * 半宽夹取：值落在 0 或 1 时标签会伸出轴外。可用的边界不是轴本身，
   * 而是带内边距的根容器（轨道两侧各有 padX 的留白），否则端点刻度会被
   * 推离手柄，出现「上下两个 0.00 不在同一点」的错觉。内边距够宽时位移为 0。
   */
  const centerShift = (v: number, width: number) => {
    const half = width / 2;
    if (metrics.axisW <= 1 || width <= 0) return 0;
    const cx = v * metrics.axisW;
    const lo = half - metrics.padX;
    const hi = metrics.axisW - half + metrics.padX;
    if (lo >= hi) return 0;
    const clamped = Math.min(Math.max(cx, lo), hi);
    return clamped - cx;
  };
  const labelOffset = (v: number) => centerShift(v, metrics.labelW);
  const tickOffset = (v: number) => centerShift(v, metrics.tickW);

  const minLabelGap =
    metrics.axisW > 1 && metrics.labelW > 0 ? (metrics.labelW + 4) / metrics.axisW : 0.11;
  const labelRows = (() => {
    const MIN_GAP = minLabelGap;
    const rows: Record<keyof ZoneBounds, number> = { m: 0, h: 0, u: 0 };
    const lastInRow: number[] = [bounds.m, -Infinity, -Infinity];
    (['h', 'u'] as Array<keyof ZoneBounds>).forEach(key => {
      const v = bounds[key];
      let row = 0;
      while (row < lastInRow.length && v - lastInRow[row] < MIN_GAP) row += 1;
      rows[key] = row;
      lastInRow[row] = v;
    });
    return rows;
  })();
  const maxLabelRow = Math.max(labelRows.m, labelRows.h, labelRows.u);
  const rulerTop = `${(2.25 + maxLabelRow * 1.05).toFixed(2)}rem`;
  const labelRowStyle = (key: keyof ZoneBounds): CSSProperties =>
    labelRows[key] === 0 ? {} : { bottom: `calc(100% + ${(0.375 + labelRows[key] * 1.05).toFixed(2)}rem)` };

  return (
    <div className="zone-ruler" style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem', width: '100%' }}>
      <div
        className="zone-ruler__track-wrap"
        style={{
          position: 'relative',
          paddingTop: rulerTop,
          paddingBottom: '0.2rem',
          transition: 'padding-top 120ms ease',
        }}
      >
        <div
          ref={trackRef}
          className="zone-ruler__track"
          style={{ opacity: disabled ? 0.5 : 1, cursor: disabled ? 'not-allowed' : 'default' }}
        >
          {segments.map(seg => (
            <div
              key={seg.key}
              className={`zone-ruler__seg zone-ruler__seg--${seg.key}`}
              title={`${seg.label}: ${formatZoneBound(seg.from)} → ${formatZoneBound(seg.to)}`}
              style={{
                left: pct(seg.from),
                width: pct(Math.max(0, seg.to - seg.from)),
                background: seg.color,
              }}
            />))}
        </div>
        {handles.map(h => (
          <div
            key={h.key}
            className={`zone-ruler__handle ${dragKey === h.key ? 'dragging' : ''}`}
            style={{ left: pct(bounds[h.key]), top: rulerTop }}
            role="slider"
            aria-label={h.label}
            aria-valuemin={0}
            aria-valuemax={1}
            aria-valuenow={bounds[h.key]}
            aria-disabled={disabled}
            tabIndex={disabled ? -1 : 0}
            onPointerDown={e => {
              if (disabled) return;
              e.currentTarget.setPointerCapture(e.pointerId);
              setDragKey(h.key);
              dragTo(h.key, e.clientX);
            }}
            onPointerMove={e => {
              if (dragKey !== h.key) return;
              dragTo(h.key, e.clientX);
            }}
            onPointerUp={e => {
              if (e.currentTarget.hasPointerCapture(e.pointerId)) {
                e.currentTarget.releasePointerCapture(e.pointerId);
              }
              setDragKey(null);
            }}
            onPointerCancel={() => setDragKey(null)}
            onKeyDown={e => {
              if (disabled) return;
              if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
              e.preventDefault();
              const delta = (e.key === 'ArrowLeft' ? -0.01 : 0.01) * (e.shiftKey ? 10 : 1);
              stepTo(h.key, delta);
            }}
          >
            <span className="zone-ruler__knob" style={{ borderColor: h.color }} />
            <span
              ref={h.key === 'm' ? firstValueRef : undefined}
              className="zone-ruler__handle-value"
              style={{
                color: '#e2e8f0',
                ...labelRowStyle(h.key),
                /* 端点上按半宽夹取，避免数值露到容器外 */
                transform: `translateX(calc(-50% + ${labelOffset(bounds[h.key]).toFixed(2)}px))`,
              }}
              title={`${h.label} 分界 = ${formatZoneBound(bounds[h.key])}`}
            >
              {formatZoneBound(bounds[h.key])}
            </span>
            <span className="zone-ruler__handle-label">{h.label}</span>
          </div>
        ))}
        <div className="zone-ruler__ticks">
          {/* 与手柄同一套坐标系：直接按百分比定位，±∞ 由摘要行表达，不占轨道 */}
          {[0, 0.25, 0.5, 0.75, 1].map(v => (
            <span
              key={v}
              ref={v === 0 ? firstTickRef : undefined}
              style={{
                left: pct(v),
                transform: `translateX(calc(-50% + ${tickOffset(v).toFixed(2)}px))`,
              }}
            >
              {v.toFixed(2)}
            </span>
          ))}
        </div>
      </div>

      <div className="zone-ruler__inputs">
        {handles.map(h => (
          <div key={h.key} className="zone-ruler__field">
            <span className="zone-ruler__field-label">{h.label} 分界</span>
            <ZoneBoundStepper
              value={bounds[h.key]}
              invalid={invalid}
              disabled={disabled}
              title={`${h.label} 分界（0–1）`}
              onChange={n => onChange({ ...bounds, [h.key]: n })}
            />
          </div>
        ))}
      </div>

      <p className="zone-ruler__summary">
        L &lt;{formatZoneBound(bounds.m)} · M {formatZoneBound(bounds.m)}–{formatZoneBound(bounds.h)} ·
        H {formatZoneBound(bounds.h)}–{formatZoneBound(bounds.u)} · U &gt;{formatZoneBound(bounds.u)}
      </p>
      {invalid && (
        <p style={{ fontSize: '0.7rem', color: '#f87171', margin: 0, lineHeight: 1.45 }}>
          {describeZoneConflict(bounds) ??
            '分界须满足 L↔M < M↔H < H↔U（即 m < h < u，且相邻分界至少相差 0.01）；把冲突项改到相邻分界之外再保存。'}
        </p>
      )}
    </div>
  );
}

/** 右侧抽屉容器：全局入口，ESC/点遮罩关闭，420px */
function RulerDrawer({
  open,
  onClose,
  title,
  subtitle,
  children,
  footer,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  children: ReactNode;
  footer?: ReactNode;
}) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;
  return (
    <>
      <div className="ruler-drawer__mask" onClick={onClose} />
      <aside className="ruler-drawer" role="dialog" aria-modal="true" aria-label={title}>
        <header className="ruler-drawer__head">
          <div style={{ minWidth: 0 }}>
            <div className="ruler-drawer__title"><Ruler size={16} /> {title}</div>
            {subtitle && <div className="ruler-drawer__subtitle">{subtitle}</div>}
          </div>
          <button type="button" className="ruler-drawer__close" aria-label="关闭分区尺子" onClick={onClose}>
            <X size={18} />
          </button>
        </header>
        <div className="ruler-drawer__body">{children}</div>
        {footer && <footer className="ruler-drawer__foot">{footer}</footer>}
      </aside>
    </>
  );
}

export default function App() {
  // -----------------------------------------------------------------------------
  // 2. 状态管理 (State Management)
  // -----------------------------------------------------------------------------
  // 开发：直连本机后端；生产构建：同域相对路径（空字符串 → /api/...）
  const apiBase =
    (import.meta.env.VITE_API_BASE as string | undefined) ??
    (import.meta.env.DEV ? 'http://localhost:8000' : '');
  const [activeTab, setActiveTab] = useState<'scan' | 'backtest' | 'templates' | 'settings' | 'boll_pattern' | 'stock_view'>('boll_pattern');
  const [moreTabsOpen, setMoreTabsOpen] = useState(false);
  const moreTabsRef = useRef<HTMLDivElement>(null);
  const [loading, setLoading] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);
  const [syncingToday, setSyncingToday] = useState(false);

  // 扩展可配置参数（持久化存储到本地 localStorage，重启后自动无缝读取）
  const [windowSize, setWindowSize] = useState(() => Number(localStorage.getItem('window_size') || '60'));
  const [maxWorkers, setMaxWorkers] = useState(() => Number(localStorage.getItem('max_workers') || '8'));
  const [delayMin, setDelayMin] = useState(() => Number(localStorage.getItem('delay_min') || '100'));
  const [delayMax, setDelayMax] = useState(() => Number(localStorage.getItem('delay_max') || '300'));
  const [retryLimit, setRetryLimit] = useState(() => Number(localStorage.getItem('retry_limit') || '3'));
  const [learningRate, setLearningRate] = useState(() => Number(localStorage.getItem('learning_rate') || '0.05'));
  // 数据库及同步日志全局状态
  const [dbStats, setDbStats] = useState({ total_stocks: 0, total_bars: 0, latest_bar_date: 'N/A' });
  const [liveLogs, setLiveLogs] = useState<string[]>(['⚙️ 等待一键同步命令激活...']);

  // 形态模板前台注册管理表单状态
  const [newTplName, setNewTplName] = useState('');
  const [newTplSymbol, setNewTplSymbol] = useState('');
  const [newTplEndDate, setNewTplEndDate] = useState('2026-07-19');
  const [newTplWindowSize, setNewTplWindowSize] = useState(60);
  const [resolvedStockName, setResolvedStockName] = useState(''); // 实时代码转中文名
  const [weightsMap, setWeightsMap] = useState<Record<string, number>>({
    close_norm: 0.25,
    boll_mid_dist: 0.20,
    volume_ratio_20: 0.15,
    close_position: 0.15,
    return_5d: 0.10,
    range_ratio: 0.10,
    atr_ratio: 0.05
  });

  // 侧滑抽屉与局部比对加载控制状态
  const [compareLoading, setCompareLoading] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [chartView, setChartView] = useState<'compare' | 'boll_kline'>('compare');

  // 模板数据
  const [templates, setTemplates] = useState<Template[]>([]);
  const [selectedTemplateId, setSelectedTemplateId] = useState<number | null>(null);
  const [selectedTemplateDetail, setSelectedTemplateDetail] = useState<Template | null>(null);

  // 模板 Schema（后端元数据）
  const [templateSchema, setTemplateSchema] = useState<any>(null);

  // 内置事件类型兜底（schema 未加载时也能显示选项）
  const defaultEventTypes = [
    { key: "TREND_UP", name: "上升趋势" },
    { key: "TOUCH_BOLL_UPPER", name: "碰触布林上轨" },
    { key: "PULLBACK", name: "良性缩量回踩" },
    { key: "VOLUME_SHRINK", name: "极度缩量清洗" },
    { key: "TOUCH_BOLL_MIDDLE", name: "触及布林中轨" },
    { key: "BOLL_MIDDLE_SUPPORT", name: "中轨企稳撑住" },
    { key: "STOP_FALLING_CANDLE", name: "收盘十字企稳" },
    { key: "VOLUME_BREAKOUT", name: "二次放量突破" },
  ];

  // hard_filters 状态
  const [hfMinAmount, setHfMinAmount] = useState(10000000);
  const [hfAllowSt, setHfAllowSt] = useState(false);
  const [hfMaxSuspended, setHfMaxSuspended] = useState(3);

  // required_events 状态
  const [requiredEvents, setRequiredEvents] = useState<string[]>([
    "TREND_UP", "TOUCH_BOLL_UPPER", "PULLBACK", "VOLUME_SHRINK",
    "TOUCH_BOLL_MIDDLE", "BOLL_MIDDLE_SUPPORT"
  ]);

  // default_backtest_config 状态
  const [btConfigHoldingPeriods, setBtConfigHoldingPeriods] = useState<number[]>([5, 10, 20]);
  const [btConfigBenchmark, setBtConfigBenchmark] = useState("sz399300");
  const [btConfigScoreThreshold, setBtConfigScoreThreshold] = useState(80.0);

  // 每日扫描
  const [runDate, setRunDate] = useState(() => {
    const d = new Date();
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, '0');
    const day = String(d.getDate()).padStart(2, '0');
    return `${y}-${m}-${day}`;
  });
  const [scanResults, setScanResults] = useState<ScanResult[]>([]);
  const [selectedStock, setSelectedStock] = useState<ScanResult | null>(null);
  const [compareData, setCompareData] = useState<ComparePayload | null>(null);
  const [userComment, setUserComment] = useState('');
  const [feedbackVoted, setFeedbackVoted] = useState<Record<number, 'good_match' | 'bad_match'>>({});

  // 历史回测
  const [btStartDate, setBtStartDate] = useState('2026-03-01');
  const [btEndDate, setBtEndDate] = useState('2026-07-19');
  const [btScoreThreshold, setBtScoreThreshold] = useState(80);
  const [backtestResult, setBacktestResult] = useState<BacktestResult | null>(null);

  // 布林编排（Pattern）独立页
  const [bollPatterns, setBollPatterns] = useState<BollPatternMeta[]>([]);
  const [bollMatches, setBollMatches] = useState<BollPatternMatch[]>([]);
  const [bollMatchTotal, setBollMatchTotal] = useState(0);
  const [bollPatternFilter, setBollPatternFilter] = useState('');
  const [bollEndWithinDays, setBollEndWithinDays] = useState(3);
  const [bollWindowDays, setBollWindowDays] = useState(60);
  /** 编排扫描 / 命中列表周期（ADR 0006：一次扫描单周期） */
  const [bollScanPeriod, setBollScanPeriod] = useState<ChartPeriod>('daily');
  const SCAN_WINDOW_DEFAULTS: Record<ChartPeriod, number> = {
    daily: 60,
    weekly: 52,
    monthly: 36,
  };
  const [bollScanning, setBollScanning] = useState(false);
  const [bollScanProgress, setBollScanProgress] = useState<BollScanProgress | null>(null);
  const [bollLoading, setBollLoading] = useState(false);
  /** 左侧列表：扫描命中 | 收藏夹 */
  const [bollListMode, setBollListMode] = useState<'matches' | 'favorites'>('matches');
  const [bollFavorites, setBollFavorites] = useState<BollPatternFavorite[]>([]);
  const [bollFavoriteTotal, setBollFavoriteTotal] = useState(0);
  const [bollFavoriteNoteDraft, setBollFavoriteNoteDraft] = useState('');
  const [bollFavoriteBusy, setBollFavoriteBusy] = useState(false);
  const [selectedBollMatch, setSelectedBollMatch] = useState<BollPatternMatch | null>(null);
  const [bollBars, setBollBars] = useState<Bar[]>([]);
  const [bollStateString, setBollStateString] = useState('');
  const [bollSettings, setBollSettings] = useState<{
    zone_thresholds: Record<string, [string | number, string | number]>;
    denoise_min_len: number;
  } | null>(null);

  // 清扫：B 降级前那条「覆盖值基线」已经无人读写，老用户 localStorage 里可能还留着一份，进来顺手删掉。
  // 键名在这里拼出来而不是写字面量，免得它被当成「又被引用了」。
  useEffect(() => {
    try {
      window.localStorage.removeItem(['pse', 'boll', 'zoneBaseline', 'v1'].join(':'));
    } catch {
      // 隐私模式下拿不到 storage，跳过即可，不影响主流程
    }
  }, []);

  // 个股走势（独立看盘页）
  const [stockSearchQuery, setStockSearchQuery] = useState('');
  const [stockSearchItems, setStockSearchItems] = useState<StockSearchItem[]>([]);
  const [stockSearchOpen, setStockSearchOpen] = useState(false);
  const [stockSearchLoading, setStockSearchLoading] = useState(false);
  const [stockSearchHighlightIndex, setStockSearchHighlightIndex] = useState(0);
  const [selectedStockView, setSelectedStockView] = useState<StockSearchItem | null>(null);
  const [stockViewFavorited, setStockViewFavorited] = useState(false);
  const [stockViewFavoriteBusy, setStockViewFavoriteBusy] = useState(false);
  const [stockViewEndDate, setStockViewEndDate] = useState('');
  /** ①② 共用周期；默认日线，不持久化（ADR 0005） */
  const [chartPeriod, setChartPeriod] = useState<ChartPeriod>('daily');
  const [lookbackByPeriod, setLookbackByPeriod] = useState<Record<ChartPeriod, number>>({
    ...CHART_PERIOD_LOOKBACK_DEFAULTS,
  });
  const stockViewLookback = lookbackByPeriod[chartPeriod];
  const setStockViewLookback = (next: number | ((prev: number) => number)) => {
    setLookbackByPeriod((prev) => {
      const cur = prev[chartPeriod];
      const resolved = typeof next === 'function' ? next(cur) : next;
      return { ...prev, [chartPeriod]: resolved };
    });
  };
  const [stockViewBars, setStockViewBars] = useState<Bar[]>([]);
  const [stockViewLoading, setStockViewLoading] = useState(false);
  const [stockViewZoneOpen, setStockViewZoneOpen] = useState(false);
  const [stockViewZoneString, setStockViewZoneString] = useState('');
  const [stockViewZoneLoading, setStockViewZoneLoading] = useState(false);
  const stockViewReqKeyRef = useRef('');
  /** 周期切换已立即拉图时，跳过随后的 lookback 防抖 effect，避免重复请求 */
  const skipBarsDebounceRef = useRef(false);
  const stockSearchWrapRef = useRef<HTMLDivElement | null>(null);
  const bollAxisTooltipCacheRef = useRef<{ key: string; index: number; html: string } | null>(null);
  const stockViewAxisTooltipCacheRef = useRef<{ key: string; index: number; html: string } | null>(null);
  const bollAxisTooltipPosRef = useRef<{ key: string; index: number; pos: [number, number] } | null>(null);
  const stockViewAxisTooltipPosRef = useRef<{ key: string; index: number; pos: [number, number] } | null>(null);
  const bollChartRef = useRef<InstanceType<typeof ReactECharts> | null>(null);
  const stockViewChartRef = useRef<InstanceType<typeof ReactECharts> | null>(null);
  const bollBarsRef = useRef<Bar[]>([]);
  const stockViewBarsRef = useRef<Bar[]>([]);
  const bollSubpaneIdxRef = useRef<number | null>(null);
  const stockViewSubpaneIdxRef = useRef<number | null>(null);
  const bollSubpanePointerEvents = useRef(
    makeSubpanePointerEvents(bollChartRef, bollBarsRef, bollSubpaneIdxRef),
  ).current;
  const stockViewSubpanePointerEvents = useRef(
    makeSubpanePointerEvents(stockViewChartRef, stockViewBarsRef, stockViewSubpaneIdxRef),
  ).current;
  bollBarsRef.current = bollBars;
  stockViewBarsRef.current = stockViewBars;
  const [bollShowManage, setBollShowManage] = useState(false);
  const [bollManageOnlyEnabled, setBollManageOnlyEnabled] = useState(
    () => localStorage.getItem('boll_manage_only_enabled') === '1',
  );
  const [bollReorderBusy, setBollReorderBusy] = useState(false);
  const [bollDragId, setBollDragId] = useState<string | null>(null);
  const [bollEditId, setBollEditId] = useState<string | null>(null);
  const [bollForm, setBollForm] = useState({
    id: '',
    name: '',
    regex: '',
    period: 'daily' as ChartPeriod,
    min_total_days: 10,
    enabled: true,
    override_zone: false,
    override_denoise: false,
    bounds: { m: 0.35, h: 0.65, u: 0.95 },
    denoise: 0,
    edges: [] as BollPatternEdge[],
    indicators: [] as BollPatternIndicator[],
  });
  const [bollGlobalDenoise, setBollGlobalDenoise] = useState(0);
  const [bollGlobalBounds, setBollGlobalBounds] = useState({ m: 0.35, h: 0.65, u: 0.95 });
  const [bollGlobalBoundsInvalid, setBollGlobalBoundsInvalid] = useState(false);
  // 库中已生效的全局尺子：判「与全局相同 / 圆点 / 页底摘要 / 继承种子」一律只看这一份，
  // 抽屉里改而未存的值（bollGlobalBounds）不算数，否则用户会以为已经生效。
  const bollSavedGlobalBounds: ZoneBounds = (() => {
    const zt = bollSettings?.zone_thresholds;
    const num = (v: string | number | undefined, fb: number) => {
      if (v === undefined || v === null || v === '-inf' || v === 'inf') return fb;
      const n = Number(v);
      return Number.isFinite(n) ? n : fb;
    };
    if (!zt) return DEFAULT_ZONE_BOUNDS;
    return {
      m: num(zt.M?.[0] ?? zt.L?.[1], DEFAULT_ZONE_BOUNDS.m),
      h: num(zt.H?.[0] ?? zt.M?.[1], DEFAULT_ZONE_BOUNDS.h),
      u: num(zt.U?.[0] ?? zt.H?.[1], DEFAULT_ZONE_BOUNDS.u),
    };
  })();
  const bollGlobalDirty =
    bollGlobalBounds.m !== bollSavedGlobalBounds.m ||
    bollGlobalBounds.h !== bollSavedGlobalBounds.h ||
    bollGlobalBounds.u !== bollSavedGlobalBounds.u ||
    bollGlobalDenoise !== Number(bollSettings?.denoise_min_len ?? 0);
  const [bollFormBoundsInvalid, setBollFormBoundsInvalid] = useState(false);
  // 分区尺子抽屉：全局入口；编辑编排时锁定全局尺子；保存后 5s 内可撤销
  const [rulerDrawerOpen, setRulerDrawerOpen] = useState(false);
  const [bollGlobalUndo, setBollGlobalUndo] = useState<{ bounds: ZoneBounds; denoise: number } | null>(null);
  const bollGlobalUndoTimer = useRef<number | null>(null);
  // 关掉「单独定义分区阈值」时暂存已填值，再次打开时预填（不删值）
  const [bollZoneDraft, setBollZoneDraft] = useState<ZoneBounds | null>(null);
  const [bollTryCode, setBollTryCode] = useState('');
  const [bollTrySearchItems, setBollTrySearchItems] = useState<StockSearchItem[]>([]);
  const [bollTrySearchOpen, setBollTrySearchOpen] = useState(false);
  const [bollTrySearchLoading, setBollTrySearchLoading] = useState(false);
  const [bollTrySelected, setBollTrySelected] = useState<StockSearchItem | null>(null);
  const bollTrySearchWrapRef = useRef<HTMLDivElement | null>(null);
  const [bollTryAsOf, setBollTryAsOf] = useState('');
  const [bollTryRunning, setBollTryRunning] = useState(false);
  const [bollTryHits, setBollTryHits] = useState<BollPatternMatch[]>([]);
  const [bollChartSource, setBollChartSource] = useState<'scan' | 'preview'>('scan');
  const [bollPreviewMeta, setBollPreviewMeta] = useState<{
    code: string;
    name?: string;
    asOf?: string;
  } | null>(null);
  const [bollTryMessage, setBollTryMessage] = useState('');
  const [bollTryStateString, setBollTryStateString] = useState('');

  // -----------------------------------------------------------------------------
  // 3. 通用辅助函数 (Helpers)
  // -----------------------------------------------------------------------------
  const showToast = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 3000);
  };

  const getChineseEventName = (type: string) => {
    const names: Record<string, string> = {
      "TREND_UP": "上升趋势",
      "TOUCH_BOLL_UPPER": "碰触布林上轨",
      "PULLBACK": "良性缩量回踩",
      "VOLUME_SHRINK": "极度缩量清洗",
      "TOUCH_BOLL_MIDDLE": "触及布林中轨",
      "BOLL_MIDDLE_SUPPORT": "中轨企稳撑住",
      "STOP_FALLING_CANDLE": "收盘十字企稳",
      "VOLUME_BREAKOUT": "二次放量突破"
    };
    return names[type] || type;
  };

  // -----------------------------------------------------------------------------
  // 4. API 数据交互 (Side Effects)
  // -----------------------------------------------------------------------------
  // 4.0 拉取模板 Schema 元数据
  useEffect(() => {
    const fetchSchema = async () => {
      try {
        const res = await fetch(`${apiBase}/api/templates/schema`);
        const json = await res.json();
        if (json.success && json.data) {
          setTemplateSchema(json.data);
        }
      } catch (e) {
        console.error('拉取模板 Schema 失败:', e);
      }
    };
    fetchSchema();
  }, [apiBase]);

  // 4.1 拉取模板列表
  useEffect(() => {
    fetchTemplates();
  }, [apiBase]);

  const fetchTemplates = async () => {
    try {
      const res = await fetch(`${apiBase}/api/templates`);
      const json = await res.json();
      if (json.success && json.data.templates) {
        setTemplates(json.data.templates);
        if (json.data.templates.length > 0 && selectedTemplateId === null) {
          setSelectedTemplateId(json.data.templates[0].id);
        }
      } else {
        showToast('拉取特征模板失败：' + (json.error || '未知错误'));
      }
    } catch (e) {
      showToast('连接后端微服务失败，请确认 API 端口是否正确。');
    }
  };

  const handleSyncMarketData = async () => {
    setSyncing(true);
    showToast('🚀 正在发送全市场时序行情增量抓取指令，后端已接管...');
    try {
      const res = await fetch(`${apiBase}/api/jobs/sync-market-data`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          max_workers: maxWorkers,
          retry_limit: retryLimit,
          delay_min: delayMin,
          delay_max: delayMax
        })
      });
      const json = await res.json();
      if (json.success) {
        showToast('✅ 同步指令启动成功！后端已开始全速搬运数据，请查看 Terminal 日志监控！');
      } else {
        showToast('同步启动失败：' + (json.error || json.message));
      }
    } catch (e) {
      showToast('未连接上后端服务，同步指令发送超时。');
    } finally {
      setTimeout(() => setSyncing(false), 3000);
    }
  };

  const handleSyncTodayData = async () => {
    setSyncingToday(true);
    showToast('正在发送当日数据同步指令，后端已接管...');
    try {
      const res = await fetch(`${apiBase}/api/jobs/sync-today-data`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          max_workers: maxWorkers,
          retry_limit: retryLimit,
          delay_min: delayMin,
          delay_max: delayMax
        })
      });
      const json = await res.json();
      if (json.success) {
        showToast('当日数据同步指令启动成功！后端已开始快速抓取缺失数据，请查看 Terminal 日志监控！');
      } else {
        showToast('同步启动失败：' + (json.error || json.message));
      }
    } catch (e) {
      showToast('未连接上后端服务，同步指令发送超时。');
    } finally {
      setTimeout(() => setSyncingToday(false), 3000);
    }
  };

  // 4.2 当选中的模板 ID 改变时，拉取模板详情
  useEffect(() => {
    if (selectedTemplateId !== null) {
      fetchTemplateDetails(selectedTemplateId);
      setScanResults([]);
      setSelectedStock(null);
      setCompareData(null);
      setBacktestResult(null);
    }
  }, [selectedTemplateId, apiBase]);

  const fetchTemplateDetails = async (id: number) => {
    try {
      const res = await fetch(`${apiBase}/api/templates/${id}`);
      const json = await res.json();
      if (json.success) {
        setSelectedTemplateDetail(json.data);
        if (json.data.weights) {
          setWeightsMap(json.data.weights);
        }
        if (json.data.config) {
          if (json.data.name) setNewTplName(json.data.name);
          if (json.data.config.source_symbol) setNewTplSymbol(json.data.config.source_symbol);
          if (json.data.config.source_end) setNewTplEndDate(json.data.config.source_end);
          if (json.data.config.window_size) setNewTplWindowSize(json.data.config.window_size);

          if (json.data.config.hard_filters) {
            setHfMinAmount(json.data.config.hard_filters.min_amount_20d ?? 10000000);
            setHfAllowSt(json.data.config.hard_filters.allow_st ?? false);
            setHfMaxSuspended(json.data.config.hard_filters.max_suspended_days ?? 3);
          }
          if (json.data.config.required_events) {
            setRequiredEvents(json.data.config.required_events);
          }
          if (json.data.config.default_backtest_config) {
            const btc = json.data.config.default_backtest_config;
            setBtConfigHoldingPeriods(btc.holding_periods ?? [5, 10, 20]);
            setBtConfigBenchmark(btc.benchmark ?? "sz399300");
            setBtConfigScoreThreshold(btc.score_threshold ?? 80.0);
          }
        }
      }
    } catch (e) {
      console.error(e);
    }
  };

  // 4.3 触发一键全市场扫描大PK
  const handleRunMarketScan = async () => {
    if (selectedTemplateId === null) return;
    setLoading(true);
    showToast('🚀 正在激活全市场自动扫描哨兵，极速计算相似度中，请稍候...');
    try {
      const res = await fetch(`${apiBase}/api/search-runs`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          template_id: selectedTemplateId,
          run_date: runDate
        })
      });
      const json = await res.json();
      if (json.success) {
        showToast(`🎉 扫描推荐大PK成功！共搜寻到 ${json.data.results_count} 只神似个股！`);
        fetchScanResults();
      } else {
        showToast('每日扫描失败：' + json.error);
      }
    } catch (e) {
      showToast('请求超时，请检查后端运行状态。');
    } finally {
      setLoading(false);
    }
  };

  // 4.4 载入扫描持久化记录
  const fetchScanResults = async () => {
    if (selectedTemplateId === null) return;
    setLoading(true);
    try {
      const res = await fetch(`${apiBase}/api/search-runs/results?run_date=${runDate}&template_id=${selectedTemplateId}`);
      const json = await res.json();
      if (json.success) {
        setScanResults(json.data.results);
        if (json.data.results.length > 0) {
          handleSelectStockForCompare(json.data.results[0], false);
        } else {
          setSelectedStock(null);
          setCompareData(null);
        }
      } else {
        showToast('拉取历史扫描失败：' + json.error);
      }
    } catch (e) {
      showToast('加载扫描记录异常。');
    } finally {
      setLoading(false);
    }
  };

  // 4.4b 布林编排：列表 / 扫描 / 选中画图
  const fetchBollPatterns = async () => {
    try {
      const res = await fetch(`${apiBase}/api/boll-patterns?include_disabled=true`);
      const json = await res.json();
      if (json.success) {
        setBollPatterns(json.data.patterns || []);
        if (json.data.settings) {
          setBollSettings(json.data.settings);
          const zt = json.data.settings.zone_thresholds || {};
          setBollGlobalDenoise(Number(json.data.settings.denoise_min_len || 0));
          setBollGlobalBounds({
            m: Number(zt.M?.[0] ?? 0.35),
            h: Number(zt.H?.[0] ?? 0.65),
            u: Number(zt.U?.[0] ?? 0.95),
          });
        }
      }
    } catch {
      /* ignore */
    }
  };

  const parseZoneBounds = (
    zt?: Record<string, [string | number, string | number]> | null,
  ) => {
    const fallback = { ...DEFAULT_ZONE_BOUNDS };
    if (!zt) return fallback;
    const num = (v: string | number | undefined, fb: number) => {
      if (v === undefined || v === null) return fb;
      if (v === '-inf' || v === 'inf') return fb;
      const n = Number(v);
      return Number.isFinite(n) ? n : fb;
    };
    return {
      m: num(zt.M?.[0] ?? zt.L?.[1], fallback.m),
      h: num(zt.H?.[0] ?? zt.M?.[1], fallback.h),
      u: num(zt.U?.[0] ?? zt.H?.[1], fallback.u),
    };
  };

  // 返回类型显式写成二元组：调用方要把它塞回 bollSettings.zone_thresholds（PUT 的 body 同款结构）
  const buildZoneThresholds = (
    bounds: { m: number; h: number; u: number }
  ): Record<string, [string | number, string | number]> => ({
    L: ['-inf', bounds.m],
    M: [bounds.m, bounds.h],
    H: [bounds.h, bounds.u],
    U: [bounds.u, 'inf'],
  });

  const openNewBollForm = () => {
    setBollEditId(null);
    setBollForm({
      id: '',
      name: '',
      regex: 'L+M{3,}H*U+H*M{3,}',
      period: 'daily',
      min_total_days: 10,
      enabled: true,
      override_zone: false,
      override_denoise: false,
      bounds: { ...bollGlobalBounds },
      denoise: bollGlobalDenoise,
      edges: [],
      indicators: [],
    });
    setBollShowManage(true);
    setBollFormBoundsInvalid(false);
    setBollZoneDraft(null);
  };

  const openEditBollForm = (p: BollPatternMeta) => {
    setBollEditId(p.id);
    const hasZoneOverride = p.zone_thresholds != null;
    const hasDenoiseOverride = p.denoise_min_len != null;
    setBollForm({
      id: p.id,
      name: p.name,
      regex: p.regex || '',
      period: (p.period as ChartPeriod) || 'daily',
      min_total_days: p.min_total_days ?? 0,
      enabled: p.enabled,
      override_zone: hasZoneOverride,
      override_denoise: hasDenoiseOverride,
      bounds: parseZoneBounds(hasZoneOverride ? p.zone_thresholds : p.effective?.zone_thresholds),
      denoise: hasDenoiseOverride
        ? Number(p.denoise_min_len)
        : Number(p.effective?.denoise_min_len ?? bollGlobalDenoise),
      edges: Array.isArray(p.edges) ? p.edges.map(e => ({ ...e })) : [],
      indicators: Array.isArray(p.indicators) ? p.indicators.map(ind => ({ ...ind })) : [],
    });
    setBollShowManage(true);
    setBollFormBoundsInvalid(false);
    setBollZoneDraft(hasZoneOverride ? parseZoneBounds(p.zone_thresholds) : null);
  };

  const handleSaveBollPattern = async () => {
    try {
      if (bollForm.override_zone && !isZoneBoundsOrdered(bollForm.bounds)) {
        setBollFormBoundsInvalid(true);
        showToast(describeZoneConflict(bollForm.bounds) ?? '本编排分区边界须满足 0 ≤ m < h < u ≤ 1');
        return;
      }
      setBollFormBoundsInvalid(false);

      const zonePayload = bollForm.override_zone
        ? buildZoneThresholds(bollForm.bounds)
        : null;
      const denoisePayload = bollForm.override_denoise ? bollForm.denoise : null;

      if (bollEditId) {
        const body: Record<string, unknown> = {
          name: bollForm.name,
          regex: bollForm.regex,
          min_total_days: bollForm.min_total_days,
          enabled: bollForm.enabled,
          edges: bollForm.period === 'daily' ? bollForm.edges : [],
          indicators: bollForm.indicators,
          clear_zone_override: !bollForm.override_zone,
          clear_denoise_override: !bollForm.override_denoise,
        };
        if (bollForm.override_zone) body.zone_thresholds = zonePayload;
        if (bollForm.override_denoise) body.denoise_min_len = denoisePayload;

        const res = await fetch(`${apiBase}/api/boll-patterns/${bollEditId}`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        const json = await res.json();
        if (!json.success) {
          showToast('更新编排失败：' + (json.error || ''));
          return;
        }
        showToast('编排已更新');
      } else {
        if (!bollForm.name.trim()) {
          showToast('请填写编排名称');
          return;
        }
        const res = await fetch(`${apiBase}/api/boll-patterns`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            name: bollForm.name.trim(),
            regex: bollForm.regex,
            period: bollForm.period,
            min_total_days: bollForm.min_total_days,
            enabled: bollForm.enabled,
            zone_thresholds: zonePayload,
            denoise_min_len: denoisePayload,
            edges: bollForm.period === 'daily' ? bollForm.edges : [],
            indicators: bollForm.indicators,
          }),
        });
        const json = await res.json();
        if (!json.success) {
          showToast('创建编排失败：' + (json.error || ''));
          return;
        }
        showToast('编排已创建');
      }
      setBollShowManage(false);
      void fetchBollPatterns();
    } catch {
      showToast('保存编排失败');
    }
  };

  /**
   * 一键把「自定义但与全局相同」的编排恢复为继承全局。
   * 只清 zone 覆盖，denoise 覆盖保持不动（两个开关本就独立）。
   */
  const handleClearBollZoneOverride = async (p: BollPatternMeta) => {
    if (!window.confirm(`把「${p.name}」的分区尺子恢复为沿用全局？本编排已填的三个阈值会被清除。`)) {
      return;
    }
    try {
      const res = await fetch(`${apiBase}/api/boll-patterns/${p.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ clear_zone_override: true }),
      });
      const json = await res.json();
      if (!json.success) {
        showToast('恢复为继承失败：' + (json.error || ''));
        return;
      }
      showToast('已恢复为沿用全局尺子');
      void fetchBollPatterns();
    } catch {
      showToast('恢复为继承异常');
    }
  };

  const handleToggleBollEnabled = async (p: BollPatternMeta, enabled: boolean) => {
    try {
      const res = await fetch(`${apiBase}/api/boll-patterns/${p.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled }),
      });
      const json = await res.json();
      if (!json.success) {
        showToast('更新启用状态失败：' + (json.error || ''));
        return;
      }
      void fetchBollPatterns();
    } catch {
      showToast('更新启用状态异常');
    }
  };

  const persistBollPatternOrder = async (next: BollPatternMeta[]) => {
    const prev = bollPatterns;
    setBollPatterns(next);
    setBollReorderBusy(true);
    try {
      const res = await fetch(`${apiBase}/api/boll-patterns/reorder`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ordered_ids: next.map(p => p.id) }),
      });
      const json = await res.json();
      if (!json.success) {
        setBollPatterns(prev);
        showToast('调整顺序失败：' + (json.error || ''));
        return;
      }
      if (Array.isArray(json.data?.patterns)) {
        setBollPatterns(json.data.patterns);
      }
    } catch {
      setBollPatterns(prev);
      showToast('调整顺序异常');
    } finally {
      setBollReorderBusy(false);
    }
  };

  const moveBollPattern = (id: string, delta: -1 | 1) => {
    if (bollReorderBusy || bollManageOnlyEnabled) return;
    const idx = bollPatterns.findIndex(p => p.id === id);
    if (idx < 0) return;
    const target = idx + delta;
    if (target < 0 || target >= bollPatterns.length) return;
    const next = [...bollPatterns];
    const [row] = next.splice(idx, 1);
    next.splice(target, 0, row);
    void persistBollPatternOrder(next);
  };

  const handleBollPatternDrop = (targetId: string) => {
    if (bollReorderBusy || bollManageOnlyEnabled || !bollDragId || bollDragId === targetId) {
      setBollDragId(null);
      return;
    }
    const from = bollPatterns.findIndex(p => p.id === bollDragId);
    const to = bollPatterns.findIndex(p => p.id === targetId);
    setBollDragId(null);
    if (from < 0 || to < 0 || from === to) return;
    const next = [...bollPatterns];
    const [row] = next.splice(from, 1);
    next.splice(to, 0, row);
    void persistBollPatternOrder(next);
  };

  const persistBollGlobalSettings = async (bounds: ZoneBounds, denoise: number): Promise<boolean> => {
    // 兜底：所有落库路径都从这里走，越界/倒序直接拒绝，绝不把非法尺子写进库
    const conflict = describeZoneConflict(bounds);
    if (conflict) {
      setBollGlobalBoundsInvalid(true);
      showToast(conflict);
      return false;
    }
    if (!Number.isInteger(denoise) || denoise < 0) {
      showToast('denoise_min_len 必须是不小于 0 的整数');
      return false;
    }
    try {
      const res = await fetch(`${apiBase}/api/boll-pattern-settings`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          zone_thresholds: buildZoneThresholds(bounds),
          denoise_min_len: denoise,
        }),
      });
      const json = await res.json();
      if (!json.success) {
        showToast('保存全局尺子失败：' + (json.error || ''));
        return false;
      }
      return true;
    } catch {
      showToast('保存全局尺子异常');
      return false;
    }
  };

  // 保存/撤销成功后，以提交成功的值为准回写本地：摘要、橙点、继承种子都读 bollSettings，
  // 而 fetchBollPatterns 会用后端返回的 settings 覆盖一遍，所以必须放在它之后调用。
  const applyBollGlobalLocal = (bounds: ZoneBounds, denoise: number) => {
    setBollSettings(s => ({
      ...(s ?? { zone_thresholds: {}, denoise_min_len: 0 }),
      zone_thresholds: buildZoneThresholds(bounds),
      denoise_min_len: denoise,
    }));
    setBollGlobalBounds({ ...bounds });
    setBollGlobalDenoise(denoise);
    setBollGlobalBoundsInvalid(false);
  };

  const armBollGlobalUndo = (prev: { bounds: ZoneBounds; denoise: number }) => {
    if (bollGlobalUndoTimer.current != null) window.clearTimeout(bollGlobalUndoTimer.current);
    setBollGlobalUndo(prev);
    bollGlobalUndoTimer.current = window.setTimeout(() => setBollGlobalUndo(null), 5000);
  };

  const handleSaveBollSettings = async () => {
    if (!isZoneBoundsOrdered(bollGlobalBounds)) {
      setBollGlobalBoundsInvalid(true);
      showToast(describeZoneConflict(bollGlobalBounds) ?? '全局分区边界须满足 0 ≤ m < h < u ≤ 1');
      return;
    }
    setBollGlobalBoundsInvalid(false);
    // 整表提交（D2）：撤销 = 用上一份快照再提交一次，不涉及单字段保存
    const submittedBounds = { ...bollGlobalBounds };
    const submittedDenoise = bollGlobalDenoise;
    // 撤销快照必须取「库里已保存的值」，不能取抽屉里的草稿：保存时草稿就等于提交值，
    // 拿草稿当快照会让「撤销」原地再提交一次同样的值。
    const prev = {
      bounds: { ...bollSavedGlobalBounds },
      denoise: Number(bollSettings?.denoise_min_len ?? 0),
    };
    const ok = await persistBollGlobalSettings(submittedBounds, submittedDenoise);
    if (!ok) return;
    showToast('全局尺子已保存（下次扫描生效）');
    armBollGlobalUndo(prev);
    await fetchBollPatterns();
    // 必须在拉取之后回写：否则会被后端返回的旧 settings 盖回保存前的值
    applyBollGlobalLocal(submittedBounds, submittedDenoise);
  };

  const handleUndoBollGlobal = async () => {
    if (!bollGlobalUndo) return;
    const prev = bollGlobalUndo;
    setBollGlobalUndo(null);
    if (bollGlobalUndoTimer.current != null) window.clearTimeout(bollGlobalUndoTimer.current);
    setBollGlobalBounds(prev.bounds);
    setBollGlobalDenoise(prev.denoise);
    const ok = await persistBollGlobalSettings(prev.bounds, prev.denoise);
    showToast(ok ? '已撤销，恢复保存前的尺子' : '撤销失败');
    if (!ok) return;
    await fetchBollPatterns();
    applyBollGlobalLocal(prev.bounds, prev.denoise);
  };

  const bollMatchNaturalKey = (m: {
    code: string;
    pattern_id: string;
    start_date: string;
    end_date: string;
  }) => `${m.code.toLowerCase()}|${m.pattern_id}|${m.start_date}|${m.end_date}`;

  const favoriteToMatchView = (f: BollPatternFavorite): BollPatternMatch => ({
    id: f.source_match_id || f.id,
    code: f.code,
    name: f.name,
    pattern_id: f.pattern_id,
    pattern_name: f.pattern_name,
    period: f.period,
    start_date: f.start_date,
    end_date: f.end_date,
    matched_states: f.matched_states,
    score: f.score,
    edge_hits: f.edge_hits || [],
    indicator_hits: f.indicator_hits || [],
    scan_date: f.scan_date,
    window_days: f.window_days ?? 0,
    favorited: true,
    favorite_id: f.id,
    favorite_note: f.note || '',
  });

  const fetchBollMatches = async () => {
    setBollLoading(true);
    try {
      const qs = new URLSearchParams({
        end_within_days: String(bollEndWithinDays),
        order_by: 'score',
        limit: '100',
        period: bollScanPeriod,
      });
      if (bollPatternFilter) qs.set('pattern_id', bollPatternFilter);
      const res = await fetch(`${apiBase}/api/boll-pattern-matches?${qs}`);
      const json = await res.json();
      if (json.success) {
        const items: BollPatternMatch[] = json.data.items || [];
        setBollMatches(items);
        setBollMatchTotal(json.data.total || 0);
        if (bollListMode === 'matches') {
          if (items.length > 0) {
            void handleSelectBollMatch(items[0]);
          } else {
            setSelectedBollMatch(null);
            setBollBars([]);
            setBollStateString('');
          }
        }
      } else {
        showToast('拉取编排命中失败：' + (json.error || ''));
      }
    } catch (err) {
      const msg = err instanceof TypeError
        ? '无法连接后端（本机未起 API 或 VITE_API_BASE 未指向服务器）'
        : '拉取编排命中异常，请检查后端。';
      showToast(msg);
    } finally {
      setBollLoading(false);
    }
  };

  const fetchBollFavorites = async (opts?: { selectFirst?: boolean }) => {
    setBollLoading(true);
    try {
      const [bollRes, stockRes] = await Promise.all([
        fetch(`${apiBase}/api/boll-pattern-favorites?limit=200`),
        fetch(`${apiBase}/api/stock-favorites?limit=500`),
      ]);
      const bollJson = await bollRes.json();
      const stockJson = await stockRes.json();
      if (!bollJson.success) {
        showToast('拉取收藏夹失败：' + (bollJson.error || ''));
        return;
      }
      const patternItems: BollPatternFavorite[] = (bollJson.data?.items || []).map(
        (f: BollPatternFavorite) => ({ ...f, source: 'pattern' as const }),
      );
      const stockItems: BollPatternFavorite[] = stockJson.success
        ? (stockJson.data?.items || []).map(
            (
              s: { code: string; name?: string; note?: string; favorited_at?: string | null },
              i: number,
            ) => ({
              id: -1 - i,
              code: s.code,
              name: s.name || '',
              pattern_id: STOCK_FAVORITE_PATTERN_ID,
              pattern_name: '个股收藏',
              start_date: '',
              end_date: '',
              matched_states: '',
              score: null,
              scan_date: null,
              window_days: null,
              note: s.note || '',
              favorited_at: s.favorited_at || null,
              source: 'stock' as const,
            }),
          )
        : [];
      const items = [...patternItems, ...stockItems].sort((a, b) =>
        String(b.favorited_at || '').localeCompare(String(a.favorited_at || '')),
      );
      const total =
        Number(bollJson.data?.total || patternItems.length) +
        Number(stockJson.success ? stockJson.data?.total || stockItems.length : 0);
      setBollFavorites(items);
      setBollFavoriteTotal(total);
      if (opts?.selectFirst || bollListMode === 'favorites') {
        const firstPattern = items.find((x) => x.source !== 'stock');
        if (opts?.selectFirst && items[0]?.source === 'stock') {
          handleSelectStockView({ code: items[0].code, name: items[0].name || '' });
          setActiveTab('stock_view');
        } else if (firstPattern) {
          const view = favoriteToMatchView(firstPattern);
          setBollFavoriteNoteDraft(firstPattern.note || '');
          void handleSelectBollMatch(view);
        } else if (items.length === 0) {
          setSelectedBollMatch(null);
          setBollBars([]);
          setBollStateString('');
          setBollFavoriteNoteDraft('');
        }
      }
    } catch {
      showToast('拉取收藏夹异常，请检查后端。');
    } finally {
      setBollLoading(false);
    }
  };

  const syncFavoriteOntoMatches = (fav: BollPatternFavorite | null, naturalKey: string) => {
    setBollMatches((prev) =>
      prev.map((m) => {
        if (bollMatchNaturalKey(m) !== naturalKey) return m;
        if (!fav) {
          return { ...m, favorited: false, favorite_id: null, favorite_note: '' };
        }
        return {
          ...m,
          favorited: true,
          favorite_id: fav.id,
          favorite_note: fav.note || '',
        };
      }),
    );
  };

  const handleToggleBollFavorite = async (m: BollPatternMatch, e?: ReactMouseEvent) => {
    e?.stopPropagation();
    if (bollChartSource === 'preview' && !m.favorited) {
      showToast('试跑命中不支持收藏，请先扫描落库');
      return;
    }
    if (bollFavoriteBusy) return;
    setBollFavoriteBusy(true);
    const key = bollMatchNaturalKey(m);
    try {
      if (m.favorited && m.favorite_id) {
        const res = await fetch(`${apiBase}/api/boll-pattern-favorites/${m.favorite_id}`, {
          method: 'DELETE',
        });
        const json = await res.json();
        if (!json.success) {
          showToast('取消收藏失败：' + (json.error || ''));
          return;
        }
        showToast('已取消收藏');
        syncFavoriteOntoMatches(null, key);
        setBollFavorites((prev) => prev.filter((f) => f.id !== m.favorite_id));
        setBollFavoriteTotal((n) => Math.max(0, n - 1));
        if (selectedBollMatch && bollMatchNaturalKey(selectedBollMatch) === key) {
          setSelectedBollMatch({
            ...selectedBollMatch,
            favorited: false,
            favorite_id: null,
            favorite_note: '',
          });
          setBollFavoriteNoteDraft('');
        }
        if (bollListMode === 'favorites') {
          void fetchBollFavorites({ selectFirst: true });
        }
      } else {
        const res = await fetch(`${apiBase}/api/boll-pattern-favorites`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            code: m.code,
            name: m.name,
            pattern_id: m.pattern_id,
            pattern_name: m.pattern_name,
            period: m.period || 'daily',
            start_date: m.start_date,
            end_date: m.end_date,
            matched_states: m.matched_states,
            score: m.score,
            edge_hits: m.edge_hits || [],
            indicator_hits: m.indicator_hits || [],
            scan_date: m.scan_date,
            window_days: m.window_days,
            source_match_id: m.id,
            id: m.id,
          }),
        });
        const json = await res.json();
        if (!json.success) {
          showToast('收藏失败：' + (json.error || ''));
          return;
        }
        const fav = json.data as BollPatternFavorite;
        showToast('已收藏');
        const wasNew = !m.favorited;
        syncFavoriteOntoMatches(fav, key);
        setBollFavorites((prev) => {
          const rest = prev.filter(
            (f) => bollMatchNaturalKey(f) !== key,
          );
          return [fav, ...rest];
        });
        if (wasNew) setBollFavoriteTotal((n) => n + 1);
        if (selectedBollMatch && bollMatchNaturalKey(selectedBollMatch) === key) {
          setSelectedBollMatch({
            ...selectedBollMatch,
            favorited: true,
            favorite_id: fav.id,
            favorite_note: fav.note || '',
          });
          setBollFavoriteNoteDraft(fav.note || '');
        }
      }
    } catch {
      showToast('收藏操作异常');
    } finally {
      setBollFavoriteBusy(false);
    }
  };

  const handleSaveBollFavoriteNote = async () => {
    if (!selectedBollMatch?.favorite_id) return;
    if (bollFavoriteBusy) return;
    setBollFavoriteBusy(true);
    try {
      const res = await fetch(
        `${apiBase}/api/boll-pattern-favorites/${selectedBollMatch.favorite_id}`,
        {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ note: bollFavoriteNoteDraft }),
        },
      );
      const json = await res.json();
      if (!json.success) {
        showToast('保存备注失败：' + (json.error || ''));
        return;
      }
      const fav = json.data as BollPatternFavorite;
      showToast('备注已保存');
      const key = bollMatchNaturalKey(selectedBollMatch);
      syncFavoriteOntoMatches(fav, key);
      setBollFavorites((prev) =>
        prev.map((f) => (f.id === fav.id ? fav : f)),
      );
      setSelectedBollMatch({
        ...selectedBollMatch,
        favorite_note: fav.note || '',
      });
    } catch {
      showToast('保存备注异常');
    } finally {
      setBollFavoriteBusy(false);
    }
  };

  const fetchBollScanStatus = async (): Promise<BollScanProgress | null> => {
    try {
      const res = await fetch(`${apiBase}/api/jobs/scan-boll-patterns/status`);
      const json = await res.json();
      if (json.success && json.data) {
        const prog = json.data as BollScanProgress;
        setBollScanProgress(prog);
        return prog;
      }
    } catch {
      /* 轮询失败不打断 UI */
    }
    return null;
  };

  const handleTriggerBollScan = async () => {
    setBollScanning(true);
    setBollScanProgress({
      running: true,
      phase: 'preparing',
      current: 0,
      total: 0,
      scanned: 0,
      skipped: 0,
      errors: 0,
      matches: 0,
      percent: 0,
      window_days: bollWindowDays,
      scan_date: null,
      current_code: null,
      message: '正在启动扫描…',
      started_at: null,
      finished_at: null,
      summary: null,
      error: null,
    });
    showToast(`布林编排扫描已启动（${CHART_PERIOD_LABEL[bollScanPeriod]}线 · window=${bollWindowDays}）...`);
    try {
      const res = await fetch(`${apiBase}/api/jobs/scan-boll-patterns`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ window_days: bollWindowDays, period: bollScanPeriod }),
      });
      const json = await res.json();
      if (json.success) {
        showToast(json.message || '扫描已在后台运行');
        // 保持 bollScanning=true，由进度轮询在结束后关闭
      } else {
        showToast('启动编排扫描失败：' + (json.error || ''));
        setBollScanning(false);
        setBollScanProgress(null);
      }
    } catch {
      showToast('无法连接后端启动编排扫描');
      setBollScanning(false);
      setBollScanProgress(null);
    }
  };

  const buildBarsQuery = (
    endDate: string | undefined,
    lookback: number,
    period: ChartPeriod,
    forwardBars: number = 0,
  ) => {
    const lb = Math.min(500, Math.max(30, lookback || CHART_PERIOD_LOOKBACK_DEFAULTS[period]));
    const qs = new URLSearchParams();
    qs.set('period', period);
    qs.set('lookback_bars', String(lb));
    if (endDate) qs.set('end_date', endDate);
    if (forwardBars > 0 && endDate) qs.set('forward_bars', String(forwardBars));
    return { qs, lb };
  };

  const loadBollBarsForChart = async (
    code: string,
    endDate?: string,
    period: ChartPeriod = chartPeriod,
    lookback: number = stockViewLookback,
    forwardBars: number = 0,
  ) => {
    setBollLoading(true);
    try {
      const { qs } = buildBarsQuery(endDate, lookback, period, forwardBars);
      const barsRes = await fetch(`${apiBase}/api/stocks/${code}/bars?${qs.toString()}`);
      const barsJson = await barsRes.json();
      if (barsJson.success) {
        setBollBars(barsJson.data.bars || []);
      } else {
        setBollBars([]);
        showToast('加载 K 线失败：' + (barsJson.error || ''));
      }
    } catch {
      setBollBars([]);
      showToast('加载试跑图表异常');
    } finally {
      setBollLoading(false);
    }
  };

  const handleSelectBollMatch = async (m: BollPatternMatch) => {
    setBollChartSource('scan');
    setBollPreviewMeta(null);
    setSelectedBollMatch(m);
    setBollFavoriteNoteDraft(m.favorite_note || '');
    const matchPeriod = (m.period as ChartPeriod) || 'daily';
    // 选中命中强制切到编排周期（ADR 0006）
    if (matchPeriod !== chartPeriod) {
      skipBarsDebounceRef.current = true;
      setChartPeriod(matchPeriod);
    }
    setBollLoading(true);
    try {
      const lb = lookbackByPeriod[matchPeriod];
      const { qs } = buildBarsQuery(m.end_date, lb, matchPeriod, BOLL_MATCH_FORWARD_BARS);
      const [barsRes, stateRes] = await Promise.all([
        fetch(`${apiBase}/api/stocks/${m.code}/bars?${qs.toString()}`),
        fetch(bollStatesUrl(apiBase, m.code, matchPeriod)),
      ]);
      const barsJson = await barsRes.json();
      if (barsJson.success) {
        setBollBars(barsJson.data.bars || []);
      } else {
        setBollBars([]);
        showToast('加载 K 线失败：' + (barsJson.error || ''));
      }
      const stateJson = await stateRes.json();
      if (stateJson.success) {
        setBollStateString(stateJson.data.state_string || '');
      } else {
        setBollStateString('');
      }
    } catch {
      showToast('加载编排个股图表异常');
      setBollBars([]);
    } finally {
      setBollLoading(false);
    }
  };

  const applyBollPreviewMatch = async (
    m: BollPatternMatch,
    stateString: string,
    chartEndDate: string,
  ) => {
    setBollChartSource('preview');
    setBollPreviewMeta(null);
    setSelectedBollMatch(m);
    setBollStateString(stateString);
    const matchPeriod = (m.period as ChartPeriod) || bollForm.period || 'daily';
    if (matchPeriod !== chartPeriod) {
      skipBarsDebounceRef.current = true;
      setChartPeriod(matchPeriod);
    }
    await loadBollBarsForChart(
      m.code,
      chartEndDate || m.end_date,
      matchPeriod,
      lookbackByPeriod[matchPeriod],
      BOLL_MATCH_FORWARD_BARS,
    );
  };

  const handleSelectBollTryStock = (item: StockSearchItem) => {
    setBollTrySelected(item);
    setBollTryCode(`${item.code.toUpperCase()} ${item.name || ''}`.trim());
    setBollTrySearchOpen(false);
    setBollTrySearchItems([]);
  };

  const handleBollTryRun = async () => {
    const code = (
      bollTrySelected?.code ||
      bollTryCode.trim().split(/\s+/)[0] ||
      ''
    ).toLowerCase();
    if (!code) {
      showToast('请填写试跑股票代码');
      return;
    }
    if (!bollForm.regex.trim()) {
      showToast('请填写 regex');
      return;
    }
    if (bollForm.override_zone && !isZoneBoundsOrdered(bollForm.bounds)) {
      setBollFormBoundsInvalid(true);
      showToast(describeZoneConflict(bollForm.bounds) ?? '本编排分区边界须满足 0 ≤ m < h < u ≤ 1');
      return;
    }
    if (!bollForm.override_zone && !isZoneBoundsOrdered(bollSavedGlobalBounds)) {
      setBollGlobalBoundsInvalid(true);
      showToast(describeZoneConflict(bollSavedGlobalBounds) ?? '库中全局分区边界须满足 0 ≤ m < h < u ≤ 1');
      return;
    }

    const zone_thresholds = bollForm.override_zone
      ? buildZoneThresholds(bollForm.bounds)
      : buildZoneThresholds(bollGlobalBounds);
    const denoise_min_len = bollForm.override_denoise ? bollForm.denoise : bollGlobalDenoise;

    setBollTryRunning(true);
    setBollTryMessage('');
    try {
      const body: Record<string, unknown> = {
        code,
        window_days: bollWindowDays,
        period: bollForm.period,
        pattern_id: (bollEditId || bollForm.id || '').trim() || null,
        pattern_name: (bollForm.name || '').trim() || '草稿',
        regex: bollForm.regex,
        min_total_days: bollForm.min_total_days,
        zone_thresholds,
        denoise_min_len,
        edges: bollForm.period === 'daily' ? bollForm.edges : [],
        indicators: bollForm.indicators,
      };
      if (bollTryAsOf.trim()) body.as_of = bollTryAsOf.trim();

      const res = await fetch(`${apiBase}/api/boll-patterns/preview`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const json = await res.json();
      if (!json.success) {
        setBollTryHits([]);
        setBollTryMessage(json.error || '试跑失败');
        showToast('试跑失败：' + (json.error || ''));
        return;
      }

      const data = json.data || {};
      const stateString = data.state_string || '';
      const asOf = data.as_of || bollTryAsOf.trim();
      if (!bollTryAsOf.trim() && asOf) setBollTryAsOf(asOf);

      const hits: BollPatternMatch[] = (data.matches || []).map((m: {
        pattern_id?: string;
        pattern_name?: string;
        start_date: string;
        end_date: string;
        matched_states: string;
        score: number | null;
        edge_hits?: BollEdgeHit[];
        indicator_hits?: BollIndicatorHit[];
      }, i: number) => ({
        id: -(i + 1),
        code: data.code || code,
        name: data.name || undefined,
        pattern_id: m.pattern_id || data.pattern_id || 'draft',
        pattern_name: m.pattern_name || data.pattern_name || '草稿',
        start_date: m.start_date,
        end_date: m.end_date,
        matched_states: m.matched_states,
        score: m.score,
        edge_hits: m.edge_hits || [],
        indicator_hits: m.indicator_hits || [],
        scan_date: asOf || null,
        window_days: data.window_days ?? bollWindowDays,
      }));

      setBollTryHits(hits);
      setBollTryStateString(stateString);
      setBollTryMessage(data.message || (hits.length ? `命中 ${hits.length} 条` : '窗口内无匹配'));
      showToast(data.message || (hits.length ? `试跑命中 ${hits.length} 条` : '试跑：窗口内无匹配'));

      if (hits.length > 0) {
        await applyBollPreviewMatch(hits[0], stateString, asOf);
      } else {
        setBollChartSource('preview');
        setSelectedBollMatch(null);
        setBollStateString(stateString);
        setBollPreviewMeta({
          code: (data.code || code).toLowerCase(),
          name: data.name || bollTrySelected?.name,
          asOf: asOf || undefined,
        });
        await loadBollBarsForChart(
          data.code || code,
          asOf || undefined,
          chartPeriod,
          stockViewLookback,
          asOf ? BOLL_MATCH_FORWARD_BARS : 0,
        );
      }
    } catch {
      setBollTryHits([]);
      setBollTryMessage('无法连接后端试跑');
      showToast('无法连接后端试跑');
    } finally {
      setBollTryRunning(false);
    }
  };

  const loadStockViewBars = async (
    code: string,
    endDate: string | undefined,
    lookback: number,
    period: ChartPeriod = chartPeriod,
  ) => {
    const { qs, lb } = buildBarsQuery(endDate, lookback, period);
    const key = `${code}|${endDate || 'latest'}|${period}|${lb}`;
    if (stockViewReqKeyRef.current === key) return;
    stockViewReqKeyRef.current = key;
    setStockViewLoading(true);
    try {
      const res = await fetch(`${apiBase}/api/stocks/${code}/bars?${qs.toString()}`);
      const json = await res.json();
      if (json.success) {
        const resolvedEnd = json.data?.end_date || endDate || '';
        if (!endDate && resolvedEnd) {
          stockViewReqKeyRef.current = `${code}|${resolvedEnd}|${period}|${lb}`;
          setStockViewEndDate(resolvedEnd);
        }
        setStockViewBars(json.data.bars || []);
      } else {
        setStockViewBars([]);
        showToast('加载 K 线失败：' + (json.error || ''));
      }
    } catch {
      setStockViewBars([]);
      showToast('加载个股走势异常');
    } finally {
      setStockViewLoading(false);
    }
  };

  const handleSelectStockView = (item: StockSearchItem) => {
    setSelectedStockView(item);
    setStockSearchQuery(`${item.code.toUpperCase()} ${item.name || ''}`.trim());
    setStockSearchOpen(false);
    setStockSearchItems([]);
    setStockSearchHighlightIndex(0);
    setStockViewFavorited(false);
    setStockViewZoneOpen(false);
    setStockViewZoneString('');
    stockViewReqKeyRef.current = '';
    setStockViewEndDate('');
  };

  /** 合并布林收藏 + 个股收藏代码，经桥接推送到通达信 PSE收藏板块 */
  const pushStockFavoritesToTdx = async (codes: string[]) => {
    const unique = Array.from(new Set(codes.map((c) => String(c || '').trim()).filter(Boolean)));
    if (unique.length === 0) return { pushed: false, error: '收藏列表为空' };
    const bridgeToken =
      (localStorage.getItem('tdx_bridge_token') || 'pse-tdx-bridge').trim() || 'pse-tdx-bridge';
    const name = (localStorage.getItem('tdx_fav_block_name') || 'PSE收藏').trim() || 'PSE收藏';
    const abbr = (
      (localStorage.getItem('tdx_fav_block_abbr') || 'PSEFAV').trim() || 'PSEFAV'
    ).toUpperCase();
    const pushRes = await fetch(`${apiBase}/api/tdx/bridge/push`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-TDX-Bridge-Token': bridgeToken,
      },
      body: JSON.stringify({ codes: unique, block_name: name, block_abbr: abbr }),
    });
    const pushJson = await pushRes.json();
    if (!pushJson.success) {
      return { pushed: false, error: String(pushJson.error || '桥接推送失败') };
    }
    return { pushed: true, error: null as string | null, name, abbr, count: unique.length };
  };

  const collectFavoriteCodesForTdx = async (): Promise<string[]> => {
    const codes: string[] = [];
    try {
      const [bollRes, stockRes] = await Promise.all([
        fetch(`${apiBase}/api/boll-pattern-favorites?limit=500`),
        fetch(`${apiBase}/api/stock-favorites?limit=500`),
      ]);
      const bollJson = await bollRes.json();
      const stockJson = await stockRes.json();
      if (bollJson.success) {
        for (const it of bollJson.data?.items || []) {
          if (it?.code) codes.push(String(it.code));
        }
      }
      if (stockJson.success) {
        for (const it of stockJson.data?.items || []) {
          if (it?.code) codes.push(String(it.code));
        }
      }
    } catch {
      /* 推送失败由调用方 toast */
    }
    return codes;
  };

  const handleToggleStockViewFavorite = async () => {
    if (!selectedStockView?.code || stockViewFavoriteBusy) return;
    setStockViewFavoriteBusy(true);
    const code = selectedStockView.code;
    try {
      if (stockViewFavorited) {
        const res = await fetch(`${apiBase}/api/stock-favorites/${encodeURIComponent(code)}`, {
          method: 'DELETE',
        });
        const json = await res.json();
        if (!json.success) {
          showToast('取消收藏失败：' + (json.error || ''));
          return;
        }
        setStockViewFavorited(false);
        setBollFavoriteTotal((n) => Math.max(0, n - 1));
        if (bollListMode === 'favorites') void fetchBollFavorites({ selectFirst: false });
        const codes = await collectFavoriteCodesForTdx();
        if (codes.length === 0) {
          showToast('已取消收藏（收藏夹已空，本机助手同步时将跳过写入）');
        } else {
          const push = await pushStockFavoritesToTdx(codes);
          if (push.pushed) {
            showToast(`已取消收藏，并同步通达信 ${push.name || 'PSE收藏'}（${push.count} 只）`);
          } else {
            showToast(`已取消收藏；通达信同步失败：${push.error || '请确认本机助手在线'}`);
          }
        }
      } else {
        const res = await fetch(`${apiBase}/api/stock-favorites`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ code, name: selectedStockView.name || '' }),
        });
        const json = await res.json();
        if (!json.success) {
          showToast('收藏失败：' + (json.error || ''));
          return;
        }
        setStockViewFavorited(true);
        setBollFavoriteTotal((n) => n + 1);
        if (bollListMode === 'favorites') void fetchBollFavorites({ selectFirst: false });
        const codes = await collectFavoriteCodesForTdx();
        const push = await pushStockFavoritesToTdx(codes);
        if (push.pushed) {
          showToast(`已收藏，并推送到通达信 ${push.name || 'PSE收藏'}（${push.count} 只）`);
        } else {
          showToast(`已收藏；通达信推送失败：${push.error || '请确认本机助手在线'}`);
        }
      }
    } catch {
      showToast('收藏操作异常');
    } finally {
      setStockViewFavoriteBusy(false);
    }
  };

  const handleStockSearchKeyDown = (e: ReactKeyboardEvent<HTMLInputElement>) => {
    if (!stockSearchOpen || stockSearchItems.length === 0) return;
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setStockSearchHighlightIndex((i) => (i + 1) % stockSearchItems.length);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setStockSearchHighlightIndex(
        (i) => (i - 1 + stockSearchItems.length) % stockSearchItems.length,
      );
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const item = stockSearchItems[stockSearchHighlightIndex] ?? stockSearchItems[0];
      if (item) handleSelectStockView(item);
    } else if (e.key === 'Escape') {
      e.preventDefault();
      setStockSearchOpen(false);
    }
  };

  // 4.5 点击股票拉取核心同屏对齐比对数据
  const handleSelectStockForCompare = async (stock: ScanResult, triggerDrawer: boolean = false) => {
    setSelectedStock(stock);
    setCompareLoading(true);
    setChartView('compare');
    if (triggerDrawer) {
      setDrawerOpen(true);
    }
    try {
      const res = await fetch(`${apiBase}/api/compare/template/${selectedTemplateId}/stock/${stock.code}?end_date=${runDate}`);
      const json = await res.json();
      if (json.success) {
        setCompareData(json.data);
        setUserComment('');
      } else {
        showToast('加载同屏比对失败：' + json.error);
        setCompareData(null);
      }
    } catch (e) {
      showToast('获取个股形态对齐路径异常。');
      setCompareData(null);
    } finally {
      setCompareLoading(false);
    }
  };

  // 4.6 提交人工正负标注反馈
  const handleSubmitFeedback = async (label: 'good_match' | 'bad_match') => {
    if (!selectedStock || selectedTemplateId === null) return;
    try {
      const res = await fetch(`${apiBase}/api/feedback`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          result_id: selectedStock.id,
          label: label,
          comment: userComment || (label === 'good_match' ? '好匹配' : '不像'),
          learning_rate: learningRate
        })
      });
      const json = await res.json();
      if (json.success) {
        setFeedbackVoted(prev => ({ ...prev, [selectedStock.id]: label }));
        showToast(`👍 反馈提交成功！模板特征权重已自更新归一化！`);
        fetchTemplateDetails(selectedTemplateId);
      } else {
        showToast('提交反馈失败：' + json.error);
      }
    } catch (e) {
      showToast('反馈网络交互失败。');
    }
  };

  // 4.7 发起形态滚动无偏回测
  const handleRunBacktest = async () => {
    if (selectedTemplateId === null) return;
    setLoading(true);
    showToast('👉 正在暖机预加载并开启 60 日滑动滚动仿真回测，100% 无未来函数，请静待 10~20 秒...');
    try {
      const res = await fetch(`${apiBase}/api/backtests`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          template_id: selectedTemplateId,
          start_date: btStartDate,
          end_date: btEndDate,
          score_threshold: btScoreThreshold
        })
      });
      const json = await res.json();
      if (json.success) {
        setBacktestResult(json.data);
        showToast(`📈 回测完成！总搜寻到买入信号 ${json.data.summary.total_signals} 个，科学大捷！`);
      } else {
        showToast('回测失败：' + json.error);
      }
    } catch (e) {
      showToast('回测计算超时或异常，请检查后台日志。');
    } finally {
      setLoading(false);
    }
  };

  // 4.11 【核心黑客机制】特征权重滑块拉动 L1 物理自平衡算法
  const handleWeightSliderChange = (featureKey: string, newValue: number) => {
    const targetVal = Math.max(0.01, Math.min(0.99, newValue));
    const otherKeys = Object.keys(weightsMap).filter(k => k !== featureKey);
    const otherSum = otherKeys.reduce((sum, k) => sum + weightsMap[k], 0);

    const nextWeights = { ...weightsMap };
    nextWeights[featureKey] = targetVal;
    const remaining = 1.0 - targetVal;

    if (otherSum > 0) {
      otherKeys.forEach(k => {
        nextWeights[k] = Number(((weightsMap[k] / otherSum) * remaining).toFixed(4));
      });
    } else {
      otherKeys.forEach(k => {
        nextWeights[k] = Number((remaining / otherKeys.length).toFixed(4));
      });
    }

    const finalSum = Object.values(nextWeights).reduce((sum, v) => sum + v, 0);
    const diff = 1.0 - finalSum;
    if (Math.abs(diff) > 0.0001) {
      const maxKey = Object.keys(nextWeights).reduce((a, b) => nextWeights[a] > nextWeights[b] ? a : b);
      nextWeights[maxKey] = Number((nextWeights[maxKey] + diff).toFixed(4));
    }

    setWeightsMap(nextWeights);
  };

  // 4.12 股票代码输入实时查询中文名
  useEffect(() => {
    const resolveName = async () => {
      const cleanSym = newTplSymbol.toLowerCase().trim();
      if (cleanSym.length !== 8) {
        setResolvedStockName('');
        return;
      }
      try {
        const res = await fetch(`${apiBase}/api/stocks/${cleanSym}`);
        const json = await res.json();
        if (json.success && json.data) {
          setResolvedStockName(`${json.data.name} (${json.data.board})`);
        } else {
          setResolvedStockName('⚠️ 未查到该个股代码');
        }
      } catch (e) {
        setResolvedStockName('');
      }
    };
    resolveName();
  }, [newTplSymbol, apiBase]);

  // 4.13 一键注册全新形态匹配标尺
  const handleCreateTemplate = async () => {
    if (!newTplName.trim()) {
      showToast('⚠️ 注册失败：请输入形态模板名称！');
      return;
    }
    const cleanSym = newTplSymbol.toLowerCase().trim();
    if (cleanSym.length !== 8) {
      showToast('⚠️ 注册失败：请输入 8 位带市场前缀的代码（如 sz000002）！');
      return;
    }

    setLoading(true);
    try {
      const payload = {
        name: newTplName,
        type: 'historical',
        config: {
          window_size: newTplWindowSize,
          source_symbol: cleanSym,
          source_start: "2026-01-01",
          source_end: newTplEndDate,
          hard_filters: {
            min_amount_20d: hfMinAmount,
            allow_st: hfAllowSt,
            max_suspended_days: hfMaxSuspended,
          },
          required_events: requiredEvents,
          default_backtest_config: {
            holding_periods: btConfigHoldingPeriods,
            benchmark: btConfigBenchmark,
            score_threshold: btConfigScoreThreshold,
          },
        },
        weights: weightsMap
      };

      const res = await fetch(`${apiBase}/api/templates`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const json = await res.json();
      if (json.success) {
        showToast(`🎉 形态标尺 [${newTplName}] 一键注册点火成功！`);
        await fetchTemplates();
        setNewTplName('');
        setNewTplSymbol('');
        setNewTplEndDate('2026-07-19');
        setNewTplWindowSize(60);
        setHfMinAmount(10000000);
        setHfAllowSt(false);
        setHfMaxSuspended(3);
        setRequiredEvents(["TREND_UP", "TOUCH_BOLL_UPPER", "PULLBACK", "VOLUME_SHRINK", "TOUCH_BOLL_MIDDLE", "BOLL_MIDDLE_SUPPORT"]);
        setBtConfigHoldingPeriods([5, 10, 20]);
        setBtConfigBenchmark("sz399300");
        setBtConfigScoreThreshold(80.0);
        setResolvedStockName('');
      } else {
        showToast('创建模板失败：' + json.error);
      }
    } catch (e) {
      showToast('模板创建网络交互超时。');
    } finally {
      setLoading(false);
    }
  };

  // 4.14 覆盖更新当前选中模板的全部参数
  const handleUpdateTemplate = async () => {
    if (!selectedTemplateId || selectedTemplateDetail === null) return;
    setLoading(true);
    try {
      const cleanSym = newTplSymbol.toLowerCase().trim();
      const payload = {
        name: newTplName.trim() || selectedTemplateDetail.name,
        type: selectedTemplateDetail.type,
        config: {
          window_size: newTplWindowSize,
          source_symbol: cleanSym || selectedTemplateDetail.config?.source_symbol,
          source_start: selectedTemplateDetail.config?.source_start || "2026-01-01",
          source_end: newTplEndDate || selectedTemplateDetail.config?.source_end,
          hard_filters: {
            min_amount_20d: hfMinAmount,
            allow_st: hfAllowSt,
            max_suspended_days: hfMaxSuspended,
          },
          required_events: requiredEvents,
          default_backtest_config: {
            holding_periods: btConfigHoldingPeriods,
            benchmark: btConfigBenchmark,
            score_threshold: btConfigScoreThreshold,
          },
        },
        weights: weightsMap
      };

      const res = await fetch(`${apiBase}/api/templates/${selectedTemplateId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const json = await res.json();
      if (json.success) {
        showToast(`💾 成功覆盖更新形态模板 [${selectedTemplateDetail.name}] 全部参数！`);
        await fetchTemplateDetails(selectedTemplateId);
      } else {
        showToast('更新模板失败：' + json.error);
      }
    } catch (e) {
      showToast('模板权重保存超时。');
    } finally {
      setLoading(false);
    }
  };

  // 4.15 一键物理清除该形态
  const handleDeleteTemplate = async () => {
    if (selectedTemplateId === null || !selectedTemplateDetail) return;

    const confirmDel = window.confirm(`🚨 物理拔线警告：\n确定要一键销毁形态模板 [${selectedTemplateDetail.name}] 吗？\n删除后将不可恢复，且关联的扫描历史也会自动幂等清理！`);
    if (!confirmDel) return;

    setLoading(true);
    try {
      const res = await fetch(`${apiBase}/api/templates/${selectedTemplateId}`, {
        method: 'DELETE'
      });
      const json = await res.json();
      if (json.success) {
        showToast(`🗑️ 形态标尺 [${selectedTemplateDetail.name}] 物理销毁及大账清扫完成！`);
        setSelectedTemplateId(null);
        setSelectedTemplateDetail(null);
        await fetchTemplates();
      } else {
        showToast('物理销毁失败：' + json.error);
      }
    } catch (e) {
      showToast('物理销毁接口交互超时。');
    } finally {
      setLoading(false);
    }
  };

  // 4.16 渲染全新、高扩展可视化形态模板前台
  const renderTemplatesTab = () => {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: '1.5rem' }}>

        {/* 顶部：模板大卡片 Grid 列表 */}
        <div className="templates-grid">
          {templates.map(tpl => (
            <div
              key={tpl.id}
              className={`tpl-item-card ${selectedTemplateId === tpl.id ? 'active' : ''}`}
              onClick={() => setSelectedTemplateId(tpl.id)}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span className={`tpl-badge ${tpl.type}`}>{tpl.type === 'historical' ? '历史切片母体' : '抽象逻辑'}</span>
                <span style={{ fontSize: '0.7rem', color: 'var(--color-text-muted)' }}>ID: {tpl.id}</span>
              </div>
              <h3 style={{ fontSize: '1.05rem', fontWeight: '750', marginTop: '0.4rem', color: '#fff' }}>{tpl.name}</h3>
              <p style={{ fontSize: '0.75rem', color: 'var(--color-text-muted)' }}>
                {tpl.config?.source_symbol ? `锚定: ${tpl.config.source_symbol.toUpperCase()}` : '未锚定个股'}
              </p>
            </div>
          ))}
        </div>

        {/* 中部：创建标尺与管理卡片 (Grid 1:1) */}
        <div className="settings-container">

          {/* 左卡：注册全新形态标尺 */}
          <div className="settings-left-card">
            <div className="settings-section-title">➕ 注册全新形态对比标尺 (Add New Pattern)</div>

            <div className="settings-form">
              <div className="form-item">
                <label>形态模板名称 (name)</label>
                <input
                  type="text"
                  value={newTplName}
                  onChange={(e) => setNewTplName(e.target.value)}
                  placeholder="如：回踩中轨缩量专属形态"
                />
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '1rem' }}>
                <div className="form-item">
                  <label>锚定母体代码 (source_symbol)</label>
                  <input
                    type="text"
                    value={newTplSymbol}
                    onChange={(e) => setNewTplSymbol(e.target.value)}
                    placeholder="如：sz000002"
                  />
                  {resolvedStockName && (
                    <span className="form-item-tip" style={{ color: resolvedStockName.startsWith('⚠️') ? '#fca5a5' : 'var(--color-primary)', fontWeight: 'bold' }}>
                      ℹ️ {resolvedStockName}
                    </span>
                  )}
                </div>
                <div className="form-item">
                  <label>历史截止日期 (source_end)</label>
                  <DatePickerField
                    value={newTplEndDate}
                    onChange={setNewTplEndDate}
                    title="选择历史截止日期"
                  />
                </div>
              </div>

              <div className="form-item">
                <label>计算滑动窗口步长 (window_size): <b style={{ color: 'var(--color-primary)' }}>{newTplWindowSize}天</b></label>
                <input
                  type="range"
                  value={newTplWindowSize}
                  onChange={(e) => setNewTplWindowSize(Number(e.target.value))}
                  min={15}
                  max={120}
                  style={{ height: '6px', background: 'rgba(255,255,255,0.05)', borderRadius: '3px', outline: 'none', WebkitAppearance: 'none' }}
                />
              </div>

              {/* 📡 必需事件序列 */}
              <div style={{ borderTop: '1px solid var(--border-color)', paddingTop: '0.8rem', marginTop: '0.4rem' }}>
                <span style={{ fontSize: '0.8rem', fontWeight: '700', color: 'var(--color-text-main)', display: 'block', marginBottom: '0.6rem' }}>
                  📡 必需事件序列 (required_events)
                </span>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0.5rem' }}>
                  {(templateSchema?.event_types || defaultEventTypes).map((evt: any) => (
                    <label key={evt.key} style={{ display: 'flex', alignItems: 'center', gap: '0.4rem', fontSize: '0.85rem' }}>
                      <input
                        type="checkbox"
                        checked={requiredEvents.includes(evt.key)}
                        onChange={(e) => {
                          setRequiredEvents(prev =>
                            e.target.checked
                              ? [...prev, evt.key]
                              : prev.filter(x => x !== evt.key)
                          );
                        }}
                      />
                      {evt.name}
                    </label>
                  ))}
                </div>
              </div>

              {/* 🛡️ 硬性过滤条件 */}
              <div style={{ borderTop: '1px solid var(--border-color)', paddingTop: '0.8rem', marginTop: '0.4rem' }}>
                <span style={{ fontSize: '0.8rem', fontWeight: '700', color: 'var(--color-text-main)', display: 'block', marginBottom: '0.6rem' }}>
                  🛡️ 硬性过滤条件 (hard_filters)
                </span>
                <div className="settings-form">
                  <div className="form-item">
                    <label>20日均成交额最低门槛 (min_amount_20d)</label>
                    <input
                      type="number"
                      value={hfMinAmount}
                      onChange={(e) => setHfMinAmount(Number(e.target.value))}
                      min={0}
                      step={1000000}
                      style={{ background: '#0a0d16', border: '1px solid var(--border-color)', borderRadius: '6px', color: '#fff', padding: '0.45rem 0.8rem', fontSize: '0.85rem', outline: 'none' }}
                    />
                    <span className="form-item-tip">单位：元。低于此值视为僵尸股剔除。</span>
                  </div>
                  <div className="form-item" style={{ display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
                    <input
                      type="checkbox"
                      checked={hfAllowSt}
                      onChange={(e) => setHfAllowSt(e.target.checked)}
                      style={{ width: 'auto', margin: 0 }}
                    />
                    <label style={{ fontSize: '0.85rem' }}>允许 ST / 退市整理股 (allow_st)</label>
                    <span className="form-item-tip">默认关闭，绝缘 ST 股。</span>
                  </div>
                  <div className="form-item">
                    <label>最大允许停牌天数 (max_suspended_days)</label>
                    <input
                      type="number"
                      value={hfMaxSuspended}
                      onChange={(e) => setHfMaxSuspended(Number(e.target.value))}
                      min={0}
                      max={30}
                      style={{ background: '#0a0d16', border: '1px solid var(--border-color)', borderRadius: '6px', color: '#fff', padding: '0.45rem 0.8rem', fontSize: '0.85rem', outline: 'none' }}
                    />
                  </div>
                </div>
              </div>

              {/* 📈 回测默认配置 */}
              <div style={{ borderTop: '1px solid var(--border-color)', paddingTop: '0.8rem', marginTop: '0.4rem' }}>
                <span style={{ fontSize: '0.8rem', fontWeight: '700', color: 'var(--color-text-main)', display: 'block', marginBottom: '0.6rem' }}>
                  📈 回测默认配置 (default_backtest_config)
                </span>
                <div className="settings-form">
                  <div className="form-item">
                    <label>持股周期 (holding_periods)</label>
                    <input
                      type="text"
                      value={btConfigHoldingPeriods.join(', ')}
                      readOnly
                      style={{ background: '#0a0d16', border: '1px solid var(--border-color)', borderRadius: '6px', color: '#94a3b8', padding: '0.45rem 0.8rem', fontSize: '0.85rem', outline: 'none' }}
                    />
                    <span className="form-item-tip">当前: {btConfigHoldingPeriods.join(', ')} 天。在回测 Tab 可覆盖。</span>
                  </div>
                  <div className="form-item">
                    <label>业绩基准 (benchmark)</label>
                    <input
                      type="text"
                      value={btConfigBenchmark}
                      onChange={(e) => setBtConfigBenchmark(e.target.value)}
                      placeholder="如 sz399300"
                      style={{ background: '#0a0d16', border: '1px solid var(--border-color)', borderRadius: '6px', color: '#fff', padding: '0.45rem 0.8rem', fontSize: '0.85rem', outline: 'none' }}
                    />
                  </div>
                  <div className="form-item">
                    <label>默认买入阈值 (score_threshold)</label>
                    <input
                      type="number"
                      value={btConfigScoreThreshold}
                      onChange={(e) => setBtConfigScoreThreshold(Number(e.target.value))}
                      min={0}
                      max={100}
                      step={1}
                      style={{ background: '#0a0d16', border: '1px solid var(--border-color)', borderRadius: '6px', color: '#fff', padding: '0.45rem 0.8rem', fontSize: '0.85rem', outline: 'none' }}
                    />
                  </div>
                </div>
              </div>

              {/* 7 大核心权重手工微调 (自平衡) */}
              <div style={{ borderTop: '1px solid var(--border-color)', paddingTop: '0.8rem', marginTop: '0.4rem' }}>
                <span style={{ fontSize: '0.8rem', fontWeight: '700', color: 'var(--color-text-main)', display: 'block', marginBottom: '0.6rem' }}>
                  🎯 7 大特征维度权重手动微调 (L1 自动 100% 守恒配平)
                </span>

                <div style={{ display: 'flex', flexDirection: 'column', gap: '0.8rem' }}>
                  {Object.entries(weightsMap).map(([feature, val]) => (
                    <div key={feature} style={{ display: 'flex', flexDirection: 'column', gap: '0.2rem' }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.72rem', color: 'var(--color-text-muted)', fontWeight: 'bold' }}>
                        <span>
                          {feature === 'close_norm' && '📈 归一化首日价格对齐 (close_norm)'}
                          {feature === 'boll_mid_dist' && '🧭 距离布林中轨偏离度 (boll_mid_dist)'}
                          {feature === 'volume_ratio_20' && '📊 20日均量成交缩量比 (volume_ratio_20)'}
                          {feature === 'close_position' && '🕯️ K线收盘落脚点位置 (close_position)'}
                          {feature === 'return_5d' && '⚡ 5日局部变动收益排布 (return_5d)'}
                          {feature === 'range_ratio' && '🏹 滑动价格最高最低振幅 (range_ratio)'}
                          {feature === 'atr_ratio' && '🌊 真实波动率 ATR 振荡比 (atr_ratio)'}
                        </span>
                        <span style={{ color: 'var(--color-primary)', fontFamily: 'monospace' }}>{(val * 100).toFixed(2)}%</span>
                      </div>
                      <input
                        type="range"
                        value={val}
                        onChange={(e) => handleWeightSliderChange(feature, Number(e.target.value))}
                        step={0.01}
                        min={0.01}
                        max={0.99}
                        style={{ height: '4px', background: 'rgba(255,255,255,0.05)', borderRadius: '2px', outline: 'none', WebkitAppearance: 'none' }}
                      />
                    </div>
                  ))}
                </div>
              </div>

              <button
                className="btn-primary"
                style={{ marginTop: '0.5rem', background: 'linear-gradient(135deg, #3b82f6 0%, #8b5cf6 100%)' }}
                onClick={handleCreateTemplate}
              >
                <Sparkles size={14} /> 一键点火注册全新形态标尺
              </button>
            </div>
          </div>

          {/* 右卡：覆写更新与删除已有标尺 */}
          <div className="settings-right-card">
            <div className="settings-section-title">⚙️ 覆写微调与物理管护 (Update & Delete)</div>

            {selectedTemplateDetail ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '1.2rem', height: '100%', justifyContent: 'space-between' }}>

                <div style={{ display: 'flex', flexDirection: 'column', gap: '0.8rem' }}>
                  <div style={{ background: 'rgba(255,255,255,0.01)', padding: '1rem', borderRadius: '8px', border: '1px solid var(--border-color)' }}>
                    <h4 style={{ fontSize: '0.9rem', color: '#fff', fontWeight: 'bold', marginBottom: '0.4rem' }}>
                      📋 当前选中形态：<b style={{ color: 'var(--color-primary)' }}>{selectedTemplateDetail.name}</b>
                    </h4>
                    <p style={{ fontSize: '0.75rem', color: 'var(--color-text-muted)', lineHeight: '1.5' }}>
                      该模板当前锚定股票代码为 <b>{selectedTemplateDetail.config?.source_symbol?.toUpperCase()}</b>，
                      历史截止交易日为 <b>{selectedTemplateDetail.config?.source_end}</b>，
                      形态滑窗为 <b>{selectedTemplateDetail.config?.window_size}</b> 天。
                    </p>
                  </div>

                  {/* 实时雷达图 */}
                  <div style={{ height: '300px', width: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                    <ReactECharts
                      option={getRadarOption()}
                      style={{ height: '100%', width: '100%' }}
                    />
                  </div>
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: '0.8rem', borderTop: '1px solid var(--border-color)', paddingTop: '1rem' }}>
                  <button
                    className="btn-primary"
                    style={{ background: 'linear-gradient(135deg, #10b981 0%, #059669 100%)', boxShadow: '0 4px 12px rgba(16, 185, 129, 0.2)' }}
                    onClick={handleUpdateTemplate}
                  >
                    💾 覆写并保存当前模板全部参数
                  </button>
                  <button
                    className="btn-primary"
                    style={{ background: 'linear-gradient(135deg, #ef4444 0%, #dc2626 100%)', boxShadow: '0 4px 12px rgba(239, 68, 68, 0.2)' }}
                    onClick={handleDeleteTemplate}
                  >
                    🗑️ 一键物理拔线清除此形态标尺
                  </button>
                </div>

              </div>
            ) : (
              <div className="empty-wrapper" style={{ height: '100%', justifyContent: 'center', margin: 'auto' }}>
                <Settings size={32} className="spinner" style={{ animationDuration: '4s' }} />
                <p style={{ fontSize: '0.85rem' }}>朔哥哥，请选择上方大列表中的任何一个已有模板卡片，即可激活该形态的覆写与物理删除管护面板。</p>
              </div>
            )}
          </div>

        </div>

      </div>
    );
  };

  // 4.8 保存系统全局配置项到本地 localStorage
  const handleSaveConfigs = () => {
    localStorage.setItem('window_size', String(windowSize));
    localStorage.setItem('max_workers', String(maxWorkers));
    localStorage.setItem('delay_min', String(delayMin));
    localStorage.setItem('delay_max', String(delayMax));
    localStorage.setItem('retry_limit', String(retryLimit));
    localStorage.setItem('learning_rate', String(learningRate));
    showToast('⚙️ 系统配置参数一键持久化成功！已应用到全模块。');
  };

  // 点击外部关闭「更多」下拉
  useEffect(() => {
    if (!moreTabsOpen) return;
    const onPointerDown = (e: globalThis.MouseEvent) => {
      if (moreTabsRef.current && !moreTabsRef.current.contains(e.target as Node)) {
        setMoreTabsOpen(false);
      }
    };
    document.addEventListener('mousedown', onPointerDown);
    return () => document.removeEventListener('mousedown', onPointerDown);
  }, [moreTabsOpen]);

  // 4.9 数据库宏观事实与实时日志轮询器 (仅在 settings Tab 被激活时工作)
  useEffect(() => {
    if (activeTab !== 'settings') return;

    const fetchStats = async () => {
      try {
        const res = await fetch(`${apiBase}/api/stats`);
        const json = await res.json();
        if (json.success) {
          setDbStats(json.data);
        }
      } catch (e) {
        console.error('获取数据库宏观统计失败:', e);
      }
    };

    const fetchLogs = async () => {
      try {
        const res = await fetch(`${apiBase}/api/logs?lines=25`);
        const json = await res.json();
        if (json.success && json.data.logs) {
          setLiveLogs(json.data.logs);
        }
      } catch (e) {
        console.error('获取实时日志事实失败:', e);
      }
    };

    fetchStats();
    fetchLogs();

    const interval = setInterval(() => {
      fetchStats();
      fetchLogs();
    }, syncing ? 1500 : 3000);

    return () => clearInterval(interval);
  }, [activeTab, syncing, syncingToday, apiBase]);

  useEffect(() => {
    if (activeTab !== 'boll_pattern') return;
    void fetchBollPatterns();
    if (bollListMode === 'favorites') {
      void fetchBollFavorites({ selectFirst: false });
    } else {
      void fetchBollMatches();
    }
    // 预取收藏数量，供「收藏夹 N」角标（布林命中 + 个股）
    void (async () => {
      try {
        const [bollRes, stockRes] = await Promise.all([
          fetch(`${apiBase}/api/boll-pattern-favorites?limit=1`),
          fetch(`${apiBase}/api/stock-favorites?limit=1`),
        ]);
        const bollJson = await bollRes.json();
        const stockJson = await stockRes.json();
        const n =
          (bollJson.success ? Number(bollJson.data?.total || 0) : 0) +
          (stockJson.success ? Number(stockJson.data?.total || 0) : 0);
        setBollFavoriteTotal(n);
      } catch {
        /* ignore */
      }
    })();
    // 进入页时若后台已在扫，恢复进度展示
    void (async () => {
      const prog = await fetchBollScanStatus();
      if (prog?.running || prog?.phase === 'preparing' || prog?.phase === 'scanning') {
        setBollScanning(true);
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab, apiBase, bollEndWithinDays, bollPatternFilter, bollScanPeriod]);

  // 个股走势：模糊搜索联想
  useEffect(() => {
    if (activeTab !== 'stock_view') return;
    const q = stockSearchQuery.trim();
    if (q.length < 1) {
      setStockSearchItems([]);
      setStockSearchOpen(false);
      setStockSearchHighlightIndex(0);
      return;
    }
    // 已选中且输入框仍是「代码 名称」展示时，不重复搜
    if (
      selectedStockView &&
      q === `${selectedStockView.code.toUpperCase()} ${selectedStockView.name || ''}`.trim()
    ) {
      return;
    }
    let cancelled = false;
    const t = setTimeout(async () => {
      setStockSearchLoading(true);
      try {
        const res = await fetch(
          `${apiBase}/api/stocks/search?q=${encodeURIComponent(q)}&limit=10`,
        );
        const json = await res.json();
        if (cancelled) return;
        if (json.success) {
          setStockSearchItems(json.data?.items || []);
          setStockSearchHighlightIndex(0);
          setStockSearchOpen(true);
        } else {
          setStockSearchItems([]);
          setStockSearchHighlightIndex(0);
        }
      } catch {
        if (!cancelled) {
          setStockSearchItems([]);
          setStockSearchHighlightIndex(0);
        }
      } finally {
        if (!cancelled) setStockSearchLoading(false);
      }
    }, 250);
    return () => {
      cancelled = true;
      clearTimeout(t);
    };
  }, [activeTab, apiBase, stockSearchQuery, selectedStockView]);

  // 个股走势：查询是否已收藏
  useEffect(() => {
    if (activeTab !== 'stock_view' || !selectedStockView?.code) {
      setStockViewFavorited(false);
      return;
    }
    let cancelled = false;
    const code = selectedStockView.code;
    (async () => {
      try {
        const res = await fetch(
          `${apiBase}/api/stock-favorites?code=${encodeURIComponent(code)}`,
        );
        const json = await res.json();
        if (cancelled) return;
        setStockViewFavorited(Boolean(json.success && json.data?.favorited));
      } catch {
        if (!cancelled) setStockViewFavorited(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [activeTab, apiBase, selectedStockView?.code]);

  // 布林编排试跑：模糊搜索联想
  useEffect(() => {
    if (activeTab !== 'boll_pattern') return;
    const q = bollTryCode.trim();
    if (q.length < 1) {
      setBollTrySearchItems([]);
      setBollTrySearchOpen(false);
      return;
    }
    if (
      bollTrySelected &&
      q === `${bollTrySelected.code.toUpperCase()} ${bollTrySelected.name || ''}`.trim()
    ) {
      return;
    }
    let cancelled = false;
    const t = setTimeout(async () => {
      setBollTrySearchLoading(true);
      try {
        const res = await fetch(
          `${apiBase}/api/stocks/search?q=${encodeURIComponent(q)}&limit=10`,
        );
        const json = await res.json();
        if (cancelled) return;
        if (json.success) {
          setBollTrySearchItems(json.data?.items || []);
          setBollTrySearchOpen(true);
        } else {
          setBollTrySearchItems([]);
        }
      } catch {
        if (!cancelled) setBollTrySearchItems([]);
      } finally {
        if (!cancelled) setBollTrySearchLoading(false);
      }
    }, 250);
    return () => {
      cancelled = true;
      clearTimeout(t);
    };
  }, [activeTab, apiBase, bollTryCode, bollTrySelected]);

  // 个股走势：截止日 / 回看变更防抖拉图（周期切换立即请求，见 setChartPeriod）
  useEffect(() => {
    if (activeTab !== 'stock_view') return;
    if (!selectedStockView) return;
    if (stockViewLookback < 30 || stockViewLookback > 500) return;
    if (skipBarsDebounceRef.current) {
      skipBarsDebounceRef.current = false;
      return;
    }
    const t = setTimeout(() => {
      void loadStockViewBars(
        selectedStockView.code,
        stockViewEndDate || undefined,
        stockViewLookback,
        chartPeriod,
      );
    }, 300);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab, selectedStockView?.code, stockViewEndDate, stockViewLookback, chartPeriod, apiBase]);

  // 个股走势：展开 zone 时再请求（日/周/月）
  useEffect(() => {
    if (activeTab !== 'stock_view' || !stockViewZoneOpen || !selectedStockView) return;
    let cancelled = false;
    setStockViewZoneLoading(true);
    void (async () => {
      try {
        const res = await fetch(bollStatesUrl(apiBase, selectedStockView.code, chartPeriod));
        const json = await res.json();
        if (cancelled) return;
        if (json.success) {
          setStockViewZoneString(json.data?.state_string || '');
        } else {
          setStockViewZoneString('');
          showToast('加载 zone 失败：' + (json.error || ''));
        }
      } catch {
        if (!cancelled) {
          setStockViewZoneString('');
          showToast('加载 zone 异常');
        }
      } finally {
        if (!cancelled) setStockViewZoneLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab, stockViewZoneOpen, selectedStockView?.code, chartPeriod, apiBase]);

  // 布林编排详情图：回看变更防抖重拉（周期切换立即请求）
  useEffect(() => {
    if (activeTab !== 'boll_pattern') return;
    if (stockViewLookback < 30 || stockViewLookback > 500) return;
    const code =
      selectedBollMatch?.code ||
      bollPreviewMeta?.code ||
      '';
    if (!code) return;
    if (skipBarsDebounceRef.current) {
      skipBarsDebounceRef.current = false;
      return;
    }
    const end =
      selectedBollMatch?.end_date ||
      bollPreviewMeta?.asOf ||
      undefined;
    const forward = end ? BOLL_MATCH_FORWARD_BARS : 0;
    const t = setTimeout(() => {
      void loadBollBarsForChart(code, end, chartPeriod, stockViewLookback, forward);
      if (bollChartSource !== 'preview' && selectedBollMatch?.code) {
        void (async () => {
          try {
            const stateRes = await fetch(
              bollStatesUrl(apiBase, selectedBollMatch.code, chartPeriod),
            );
            const stateJson = await stateRes.json();
            if (stateJson.success) {
              setBollStateString(stateJson.data.state_string || '');
            }
          } catch {
            /* ignore */
          }
        })();
      }
    }, 300);
    return () => clearTimeout(t);
    // 回看变更防抖；选中命中由 handleSelectBollMatch 负责
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab, chartPeriod, stockViewLookback, apiBase]);

  // 点击外部关闭搜索下拉
  useEffect(() => {
    const onDocClick = (e: globalThis.MouseEvent) => {
      const target = e.target as Node;
      if (stockSearchWrapRef.current && !stockSearchWrapRef.current.contains(target)) {
        setStockSearchOpen(false);
      }
      if (bollTrySearchWrapRef.current && !bollTrySearchWrapRef.current.contains(target)) {
        setBollTrySearchOpen(false);
      }
    };
    document.addEventListener('mousedown', onDocClick);
    return () => document.removeEventListener('mousedown', onDocClick);
  }, []);

  // 布林编排扫描进度轮询
  useEffect(() => {
    if (!bollScanning) return;
    let cancelled = false;
    let seenActive = false;

    const tick = async () => {
      const prog = await fetchBollScanStatus();
      if (cancelled || !prog) return;

      const active = prog.running || prog.phase === 'preparing' || prog.phase === 'scanning';
      if (active) {
        seenActive = true;
        return;
      }

      // 未确认过 active 前，忽略残留的 done/failed（避免误判结束）
      if (!seenActive) return;

      if (prog.phase === 'done') {
        setBollScanning(false);
        const matched = prog.matches ?? (prog.summary as { match_rows_upserted?: number } | null)?.match_rows_upserted;
        showToast(
          prog.message ||
            `编排扫描完成${matched != null ? `，命中 ${matched} 条` : ''}`,
        );
        void fetchBollMatches();
        return;
      }

      if (prog.phase === 'failed') {
        setBollScanning(false);
        showToast('编排扫描失败：' + (prog.error || prog.message || '未知错误'));
        return;
      }

      if (prog.phase === 'idle') {
        setBollScanning(false);
      }
    };

    void tick();
    const interval = setInterval(() => { void tick(); }, 1200);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bollScanning, apiBase]);

  // 4.10 渲染高可扩展系统设置 Tab 面板
  const renderSettingsTab = () => {
    return (
      <div className="settings-container">

        {/* 左卡：数据仓库管护与 Terminal 实况监视 */}
        <div className="settings-left-card">
          <div className="settings-section-title">📦 A 股时序行情数据仓库管护</div>

          <div className="stats-dashboard">
            <div className="stats-card">
              <span className="stats-label">基本面个股池总数</span>
              <span className="stats-value">{dbStats.total_stocks} 只</span>
            </div>
            <div className="stats-card">
              <span className="stats-label">实际已落库行情个股数</span>
              <span className="stats-value" style={{ color: 'var(--color-primary)' }}>
                {dbStats.total_bars.toLocaleString()} 只
              </span>
            </div>
            <div className="stats-card">
              <span className="stats-label">行情数据最新交易日</span>
              <span className="stats-value" style={{ color: 'var(--color-gold)' }}>
                {dbStats.latest_bar_date}
              </span>
            </div>
          </div>

          <div className="sync-control-box">
            <button
              className="btn-primary"
              style={{
                padding: '0.65rem 1.5rem',
                fontSize: '0.9rem',
                background: 'linear-gradient(135deg, #10b981 0%, #059669 100%)',
                boxShadow: '0 4px 12px rgba(16, 185, 129, 0.3)',
                border: 'none',
                cursor: 'pointer',
                borderRadius: '6px',
                fontWeight: 'bold'
              }}
              onClick={handleSyncMarketData}
              disabled={syncing}
            >
              <Database size={16} className={syncing ? 'spinner' : ''} style={{ marginRight: '0.4rem', verticalAlign: 'middle' }} />
              {syncing ? '全市场高并发增量同步抓取中...' : '一键同步全市场 A 股行情 (增量续传)'}
            </button>
            <button
              className="btn-primary"
              style={{
                padding: '0.65rem 1.5rem',
                fontSize: '0.9rem',
                background: 'linear-gradient(135deg, #3b82f6 0%, #2563eb 100%)',
                boxShadow: '0 4px 12px rgba(59, 130, 246, 0.3)',
                border: 'none',
                cursor: 'pointer',
                borderRadius: '6px',
                fontWeight: 'bold'
              }}
              onClick={handleSyncTodayData}
              disabled={syncing || syncingToday}
            >
              <Calendar size={16} className={syncingToday ? 'spinner' : ''} style={{ marginRight: '0.4rem', verticalAlign: 'middle' }} />
              {syncingToday ? '当日数据快速同步中...' : '更新获取当日最新数据'}
            </button>
            <p className="sync-safety-tip" style={{ color: 'var(--color-text-muted)', fontSize: '0.72rem', lineHeight: '1.5' }}>
              快速模式仅同步当日缺失数据，已落库当日数据的股票会直接跳过，速度更快、请求更少。
            </p>
            <p className="sync-safety-tip">
              🛡️ <b>自适应断点续传已激活：</b> 重启后端或同步中断后再次启动，系统会自动执行毫秒级秒传，自动跳过已更新完成的历史个股，绝不重头拉取！
            </p>
          </div>

          {/* 极客 Terminal */}
          <div className="terminal-monitor">
            <div className="terminal-header">
              <div className="terminal-dots">
                <span className="dot red"></span>
                <span className="dot yellow"></span>
                <span className="dot green"></span>
              </div>
              <span className="terminal-title">LIVE SYNC FLOW MONITOR (backend_app.log)</span>
            </div>
            <div className="terminal-body">
              {liveLogs.map((log, index) => (
                <div key={index} className="terminal-line">
                  {log}
                </div>
              ))}
            </div>
          </div>
        </div>

        {/* 右卡：扩展参数微调面板 */}
        <div className="settings-right-card">
          <div className="settings-section-title">⚙️ 后期扩展量化参数微调配置</div>

          <div className="settings-form">
            <div className="form-item">
              <label>量化计算特征滑动窗口步长 (window_size)</label>
              <input
                type="number"
                value={windowSize}
                onChange={(e) => setWindowSize(Number(e.target.value))}
                min={10}
                max={250}
              />
              <span className="form-item-tip">用于对齐比对和相似度计算中取用个股时序的最大 K 线天数。</span>
            </div>

            <div className="form-item">
              <label>最高并发拉取线程规模 (max_workers)</label>
              <input
                type="number"
                value={maxWorkers}
                onChange={(e) => setMaxWorkers(Number(e.target.value))}
                min={1}
                max={32}
              />
              <span className="form-item-tip">全市场高并发增量拉取时的并行请求线程池规模，8 线程最均衡。</span>
            </div>

            <div className="form-item">
              <label>网络反爬延迟下限 (delay_min, 毫秒)</label>
              <input
                type="number"
                value={delayMin}
                onChange={(e) => setDelayMin(Number(e.target.value))}
                min={0}
                max={5000}
              />
              <span className="form-item-tip">单次请求行情接口后的随机微小延迟下限，防爬封锁守护。</span>
            </div>

            <div className="form-item">
              <label>网络反爬延迟上限 (delay_max, 毫秒)</label>
              <input
                type="number"
                value={delayMax}
                onChange={(e) => setDelayMax(Number(e.target.value))}
                min={0}
                max={5000}
              />
              <span className="form-item-tip">随机微眠延迟上限，过大虽防封，但会导致拉取进度过慢。</span>
            </div>

            <div className="form-item">
              <label>个股行情失败重试上限 (retry_limit)</label>
              <input
                type="number"
                value={retryLimit}
                onChange={(e) => setRetryLimit(Number(e.target.value))}
                min={1}
                max={10}
              />
              <span className="form-item-tip">单只股票网络阻断时的最高重试次数，重试后会自动触发指数级退避。</span>
            </div>

            <div className="form-item">
              <label>标注自更新在线自演化学习率 (η)</label>
              <input
                type="number"
                value={learningRate}
                onChange={(e) => setLearningRate(Number(e.target.value))}
                step={0.01}
                min={0.01}
                max={0.5}
              />
              <span className="form-item-tip">人工 👍极品 / 👎不像 标签对模板特征权重的微调偏置步伐大小。</span>
            </div>

            <button
              className="btn-primary"
              style={{ marginTop: '1.5rem', width: '100%', background: 'linear-gradient(135deg, var(--color-primary) 0%, var(--color-secondary) 100%)' }}
              onClick={handleSaveConfigs}
            >
              保存系统全局参数配置 (一键持久化)
            </button>
          </div>
        </div>

      </div>
    );
  };

  // -----------------------------------------------------------------------------
  // 5. 核心图表渲染配置 (ECharts Custom Configurations)
  // -----------------------------------------------------------------------------

  // 5.0 【大盘看手级专配】 🕯️ 真实行情复权日 K 线烛台 + BOLL 经典三轨主图折线图
  const getBollKlineOption = () => {
    if (!compareData) return {};
    const { cand_bars, candidate_symbol } = compareData;

    const xAxisDates = cand_bars.map(b => b.date);
    const klineData = cand_bars.map(b => [b.open, b.close, b.low, b.high]);
    const bollMid = cand_bars.map(b => b.boll_mid);
    const bollUpper = cand_bars.map(b => b.boll_upper);
    const bollLower = cand_bars.map(b => b.boll_lower);

    const lastBar = cand_bars[cand_bars.length - 1];
    const boSubtitle = lastBar
      ? `MID: ${lastBar.boll_mid?.toFixed(2)}  UB: ${lastBar.boll_upper?.toFixed(2)}  LB: ${lastBar.boll_lower?.toFixed(2)}`
      : '';

    return {
      title: {
        text: `🕯️ 【日K复权主图】 ${candidate_symbol.toUpperCase()} (BOLL 20, 2)`,
        subtext: boSubtitle,
        textStyle: { color: '#f1f5f9', fontSize: 13, fontWeight: 'bold' },
        subtextStyle: { color: '#f59e0b', fontSize: 11, fontFamily: 'monospace' },
        left: 'left',
        top: 0
      },
      backgroundColor: 'transparent',
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'cross', label: { backgroundColor: '#1e293b' } },
        backgroundColor: 'rgba(15, 23, 42, 0.95)',
        borderColor: 'rgba(255,255,255,0.12)',
        textStyle: { color: '#e2e8f0', fontSize: 11 },
        formatter: (params: any) => {
          let html = `<div style="padding: 4px 8px; line-height: 1.6;">`;
          const kParam = params.find((p: any) => p.seriesName === '日K (前复权)');
          if (kParam) {
            const idx = kParam.dataIndex;
            const b = cand_bars[idx];
            const prev = idx > 0 ? cand_bars[idx - 1] : null;
            const chgPct =
              prev && prev.close > 0
                ? ((b.close - prev.close) / prev.close) * 100
                : null;
            const chgColor =
              chgPct == null ? '#94a3b8' : chgPct >= 0 ? CHART_UP_RED : CHART_DOWN_GREEN;
            const chgText =
              chgPct == null
                ? 'N/A'
                : `${chgPct >= 0 ? '+' : ''}${chgPct.toFixed(2)}%`;
            html += `<b style="color: #94a3b8;">交易日期: ${b.date}</b><br/>`;
            html += `开盘价: <b style="color:#fff; font-family: monospace;">￥${b.open.toFixed(2)}</b><br/>`;
            html += `收盘价: <b style="color:${b.close >= b.open ? CHART_UP_RED : CHART_DOWN_GREEN}; font-family: monospace;">￥${b.close.toFixed(2)}</b><br/>`;
            html += `最高价: <b style="color:${CHART_UP_RED}; font-family: monospace;">￥${b.high.toFixed(2)}</b><br/>`;
            html += `最低价: <b style="color:${CHART_DOWN_GREEN}; font-family: monospace;">￥${b.low.toFixed(2)}</b><br/>`;
            html += `涨跌幅: <b style="color:${chgColor}; font-family: monospace;">${chgText}</b><br/>`;

            const mid = b.boll_mid ? `￥${b.boll_mid.toFixed(2)}` : 'N/A';
            const upp = b.boll_upper ? `￥${b.boll_upper.toFixed(2)}` : 'N/A';
            const low = b.boll_lower ? `￥${b.boll_lower.toFixed(2)}` : 'N/A';

            html += `<div style="margin-top: 6px; padding-top: 6px; border-top: 1px solid rgba(255,255,255,0.1);">`;
            html += `中轨 BOLL-M: <b style="color:#e2e8f0; font-family: monospace;">${mid}</b><br/>`;
            html += `上轨 UB(20): <b style="color:#f59e0b; font-family: monospace;">${upp}</b><br/>`;
            html += `下轨 LB(20): <b style="color:#d946ef; font-family: monospace;">${low}</b><br/>`;
            html += `</div>`;
          }
          html += `</div>`;
          return html;
        }
      },
      legend: {
        data: ['日K (前复权)', 'BOLL-M(20)', 'UB', 'LB'],
        textStyle: { color: '#94a3b8', fontSize: 10 },
        bottom: 5,
        left: 'center'
      },
      grid: { left: '5%', right: '5%', top: '18%', bottom: '15%' },
      xAxis: {
        type: 'category',
        data: xAxisDates,
        axisLine: { lineStyle: { color: 'rgba(255, 255, 255, 0.1)' } },
        axisLabel: { color: '#94a3b8', fontSize: 10 }
      },
      yAxis: {
        type: 'value',
        scale: true,
        axisLabel: { color: '#94a3b8', fontSize: 10, formatter: '￥{value}' },
        splitLine: { lineStyle: { color: 'rgba(255, 255, 255, 0.04)', type: 'dashed' } }
      },
      series: [
        {
          name: '日K (前复权)',
          type: 'candlestick',
          data: klineData,
          itemStyle: {
            color: CHART_UP_RED,
            color0: CHART_DOWN_GREEN,
            borderColor: CHART_UP_RED,
            borderColor0: CHART_DOWN_GREEN,
          },
          markPoint: {
            data: [
              { type: 'max', valueDim: 'highest', name: '最高', label: { show: true, position: 'top', color: '#fff', fontSize: 9, backgroundColor: 'rgba(239, 68, 68, 0.85)', padding: [3, 5], borderRadius: 3 } },
              { type: 'min', valueDim: 'lowest', name: '最低', label: { show: true, position: 'bottom', color: '#fff', fontSize: 9, backgroundColor: 'rgba(84, 255, 255, 0.85)', padding: [3, 5], borderRadius: 3 } }
            ]
          }
        },
        {
          name: 'BOLL-M(20)',
          type: 'line',
          data: bollMid,
          smooth: true,
          showSymbol: false,
          lineStyle: { color: '#e2e8f0', width: 1.5, opacity: 0.8 }
        },
        {
          name: 'UB',
          type: 'line',
          data: bollUpper,
          smooth: true,
          showSymbol: false,
          lineStyle: { color: '#f59e0b', width: 1.5, opacity: 0.8 }
        },
        {
          name: 'LB',
          type: 'line',
          data: bollLower,
          smooth: true,
          showSymbol: false,
          lineStyle: { color: '#d946ef', width: 1.5, opacity: 0.8 }
        }
      ]
    };
  };

  // 5.0b 布林编排页：单股 K 线 + 布林 + 命中区间 markArea
  // 5.0b/c 布林主图 + 通达信 MACD/KDJ 副图（三 grid；仅编排页 / 个股走势）
  const buildKlineBollSubpaneOption = (args: {
    bars: Bar[];
    tooltipCacheKey: string;
    tooltipCacheRef: MutableRefObject<{ key: string; index: number; html: string } | null>;
    tooltipPosRef: MutableRefObject<{ key: string; index: number; pos: [number, number] } | null>;
    highlightStart?: string;
    highlightEnd?: string;
    hasHighlight?: boolean;
    edgeHits?: BollEdgeHit[];
    candleName?: string;
    /** 编排分区尺子；传入则悬浮框在 %B 旁显示 L/M/H/U */
    zoneBounds?: ZoneBounds;
    /** 十字光标落在某根 K 时回调，用于刷新副图左上角 MACD/KDJ */
    onHoverBarIndex?: (idx: number) => void;
  }) => {
    const {
      bars,
      tooltipCacheKey,
      tooltipCacheRef,
      tooltipPosRef,
      highlightStart,
      highlightEnd,
      hasHighlight = false,
      edgeHits = [],
      candleName = '日K',
      zoneBounds,
      onHoverBarIndex,
    } = args;
    if (!bars.length) return {};

    const xAxisDates = bars.map(b => b.date);
    const klineData = bars.map(b => [b.open, b.close, b.low, b.high]);
    const bollMid = bars.map(b => b.boll_mid ?? null);
    const bollUpper = bars.map(b => b.boll_upper ?? null);
    const bollLower = bars.map(b => b.boll_lower ?? null);
    const dif = bars.map(b => b.dif ?? null);
    const dea = bars.map(b => b.dea ?? null);
    const macdHist = bars.map(b => b.macd ?? null);
    const kLine = bars.map(b => b.k ?? null);
    const dLine = bars.map(b => b.d ?? null);
    const jLine = bars.map(b => b.j ?? null);

    const fmtPx = (v: number | null | undefined, digits = 2) =>
      v == null || Number.isNaN(Number(v)) ? 'N/A' : `￥${Number(v).toFixed(digits)}`;

    const edgeMarkPoints = (edgeHits || [])
      .filter(h => h?.date)
      .map(h => {
        const bar = bars.find(b => b.date === h.date);
        return {
          name: `${h.from}→${h.to}`,
          coord: [h.date, bar?.high ?? bar?.close ?? 0],
          value: h.when,
          itemStyle: { color: '#f97316' },
          label: {
            show: true,
            formatter: `${h.from}→${h.to}\n${h.when}`,
            color: '#fdba74',
            fontSize: 9,
            position: 'top',
          },
        };
      });

    const axisCommon = {
      type: 'category' as const,
      data: xAxisDates,
      boundaryGap: true,
      axisLine: { lineStyle: { color: 'rgba(255, 255, 255, 0.1)' } },
      axisTick: { alignWithLabel: true },
    };
    const ySplit = { lineStyle: { color: 'rgba(255, 255, 255, 0.04)', type: 'dashed' as const } };

    const lastBar = bars[bars.length - 1];

    return {
      backgroundColor: 'transparent',
      // 周期切换时禁止新旧序列 morph，避免布林线拉丝错乱
      animation: false,
      title: subpaneTitlesOption(lastBar),
      axisPointer: {
        link: [{ xAxisIndex: [0, 1, 2] }],
      },
      tooltip: {
        trigger: 'axis',
        triggerOn: 'mousemove',
        alwaysShowContent: false,
        hideDelay: 0,
        transitionDuration: 0,
        axisPointer: {
          type: 'line',
          lineStyle: { color: 'rgba(148,163,184,0.45)' },
          label: { show: false },
        },
        backgroundColor: 'rgba(15, 23, 42, 0.95)',
        borderColor: 'rgba(255,255,255,0.12)',
        textStyle: { color: '#e2e8f0', fontSize: 11 },
        formatter: (params: any) => {
          const kParam = (params || []).find((p: any) => p.seriesName === candleName);
          const cached = tooltipCacheRef.current;
          if (!kParam) return cached?.html ?? '';
          const idx = kParam.dataIndex as number;
          onHoverBarIndex?.(idx);
          if (cached && cached.key === tooltipCacheKey && cached.index === idx) {
            return cached.html;
          }
          const b = bars[idx];
          if (!b) return cached?.html ?? '';
          const prev = idx > 0 ? bars[idx - 1] : null;
          const chgPct =
            prev && prev.close > 0
              ? ((b.close - prev.close) / prev.close) * 100
              : null;
          const chgColor =
            chgPct == null ? '#94a3b8' : chgPct >= 0 ? CHART_UP_RED : CHART_DOWN_GREEN;
          const chgText =
            chgPct == null
              ? 'N/A'
              : `${chgPct >= 0 ? '+' : ''}${chgPct.toFixed(2)}%`;
          let html = `<div style="padding:2px 6px;line-height:1.45;max-width:148px;font-size:11px;">`;
          html += `<b style="color:#94a3b8;">${formatDateWithWeekday(b.date)}</b><br/>`;
          html += `开 ${fmtPx(b.open)}<br/>`;
          html += `收 <b style="color:${b.close >= b.open ? CHART_UP_RED : CHART_DOWN_GREEN};">${fmtPx(b.close)}</b><br/>`;
          html += `低 ${fmtPx(b.low)}<br/>`;
          html += `高 ${fmtPx(b.high)}<br/>`;
          html += `涨跌 <b style="color:${chgColor};font-family:monospace;">${chgText}</b><br/>`;
          html += `<div style="margin-top:4px;padding-top:4px;border-top:1px solid rgba(255,255,255,0.1);">`;
          html += `M <b style="color:#e2e8f0;font-family:monospace;">${fmtPx(b.boll_mid, 3)}</b><br/>`;
          html += `UB <b style="color:#f59e0b;font-family:monospace;">${fmtPx(b.boll_upper, 3)}</b><br/>`;
          html += `LB <b style="color:#d946ef;font-family:monospace;">${fmtPx(b.boll_lower, 3)}</b><br/>`;
          const pctB =
            b.pct_b == null || Number.isNaN(Number(b.pct_b))
              ? 'N/A'
              : Number(b.pct_b).toFixed(3);
          html += `%B <b style="color:#38bdf8;font-family:monospace;">${pctB}</b>`;
          if (zoneBounds) {
            const z = zoneFromPctB(b.pct_b, zoneBounds);
            html += `<br/>分区 <b style="color:#a78bfa;font-family:monospace;">${z}</b>`;
            const zLabel = BOLL_ZONE_LABEL[z];
            if (zLabel) {
              html += `<br/><span style="color:#64748b;font-size:10px;">${zLabel}</span>`;
            }
          }
          html += `</div></div>`;
          tooltipCacheRef.current = { key: tooltipCacheKey, index: idx, html };
          return html;
        },
        position: (point: number[], params: any, _dom: HTMLElement, _rect: any, size: { contentSize: number[]; viewSize: number[] }) => {
          const list = Array.isArray(params) ? params : params ? [params] : [];
          const kParam = list.find((p: any) => p?.seriesName === candleName);
          const idx = typeof kParam?.dataIndex === 'number'
            ? kParam.dataIndex
            : tooltipCacheRef.current?.index;
          const posCache = tooltipPosRef.current;
          if (posCache && posCache.key === tooltipCacheKey && posCache.index === idx && idx != null) {
            return posCache.pos;
          }
          // 固定落在主图 K 线 grid 下方（约 26.5%），避免挡住蜡烛；水平随光标并夹紧
          const mainGridBottom = size.viewSize[1] * 0.265;
          const maxX = Math.max(8, size.viewSize[0] - size.contentSize[0] - 8);
          const maxY = Math.max(8, size.viewSize[1] - size.contentSize[1] - 8);
          const x = Math.min(Math.max(8, point[0] + 16), maxX);
          const y = Math.min(Math.max(mainGridBottom + 4, 8), maxY);
          const pos: [number, number] = [x, y];
          if (idx != null) {
            tooltipPosRef.current = { key: tooltipCacheKey, index: idx, pos };
          }
          return pos;
        },
      },
      legend: {
        data: [candleName, 'BOLL-M', 'UB', 'LB'],
        top: '1%',
        left: 'center',
        itemGap: 14,
        itemWidth: 14,
        itemHeight: 8,
        icon: 'roundRect',
        textStyle: { color: '#94a3b8', fontSize: 10, padding: [0, 0, 0, 4] },
      },
      grid: [
        // 主图再收 10%；多出高度给 KDJ，MACD 保持原高度并上移
        { left: 48, right: 16, top: '5%', height: '21.42%', containLabel: false },
        { left: 48, right: 16, top: '32.42%', height: '12%', containLabel: false },
        { left: 48, right: 16, top: '50.42%', bottom: '3%', containLabel: false },
      ],
      xAxis: [
        {
          ...axisCommon,
          gridIndex: 0,
          axisLabel: { show: false },
        },
        {
          ...axisCommon,
          gridIndex: 1,
          axisLabel: { show: false },
        },
        {
          ...axisCommon,
          gridIndex: 2,
          axisLabel: {
            color: '#94a3b8',
            fontSize: 9,
            hideOverlap: true,
            showMaxLabel: true,
          },
        },
      ],
      yAxis: [
        {
          type: 'value',
          gridIndex: 0,
          scale: true,
          axisLabel: { color: '#94a3b8', fontSize: 9, formatter: '￥{value}' },
          splitLine: ySplit,
        },
        {
          type: 'value',
          gridIndex: 1,
          scale: true,
          splitNumber: 2,
          axisLabel: { color: '#94a3b8', fontSize: 8 },
          splitLine: ySplit,
        },
        {
          type: 'value',
          gridIndex: 2,
          scale: true,
          splitNumber: 2,
          axisLabel: { color: '#94a3b8', fontSize: 8 },
          splitLine: ySplit,
        },
      ],
      series: [
        {
          name: candleName,
          type: 'candlestick',
          xAxisIndex: 0,
          yAxisIndex: 0,
          data: klineData,
          itemStyle: {
            color: CHART_UP_RED,
            color0: CHART_DOWN_GREEN,
            borderColor: CHART_UP_RED,
            borderColor0: CHART_DOWN_GREEN,
          },
          ...(hasHighlight && highlightStart && highlightEnd
            ? {
                markArea: {
                  silent: true,
                  itemStyle: { color: 'rgba(56, 189, 248, 0.08)' },
                  data: [[{ xAxis: highlightStart }, { xAxis: highlightEnd }]],
                },
              }
            : {}),
          ...(edgeMarkPoints.length
            ? {
                markPoint: {
                  symbol: 'pin',
                  symbolSize: 42,
                  data: edgeMarkPoints,
                },
              }
            : {}),
        },
        {
          name: 'BOLL-M',
          type: 'line',
          xAxisIndex: 0,
          yAxisIndex: 0,
          data: bollMid,
          smooth: true,
          showSymbol: false,
          lineStyle: { color: '#e2e8f0', width: 1.5, opacity: 0.85 },
        },
        {
          name: 'UB',
          type: 'line',
          xAxisIndex: 0,
          yAxisIndex: 0,
          data: bollUpper,
          smooth: true,
          showSymbol: false,
          lineStyle: { color: '#f59e0b', width: 1.5, opacity: 0.85 },
        },
        {
          name: 'LB',
          type: 'line',
          xAxisIndex: 0,
          yAxisIndex: 0,
          data: bollLower,
          smooth: true,
          showSymbol: false,
          lineStyle: { color: '#d946ef', width: 1.5, opacity: 0.85 },
        },
        {
          name: 'MACD',
          type: 'bar',
          xAxisIndex: 1,
          yAxisIndex: 1,
          data: macdHist,
          // 通达信式细线（1px），非宽柱
          barWidth: 1,
          barCategoryGap: '80%',
          itemStyle: {
            color: (params: any) =>
              (params.value ?? 0) >= 0 ? CHART_UP_RED : CHART_DOWN_GREEN,
            borderRadius: 0,
          },
        },
        {
          name: 'DIF',
          type: 'line',
          xAxisIndex: 1,
          yAxisIndex: 1,
          data: dif,
          showSymbol: false,
          lineStyle: { color: '#e2e8f0', width: 1 },
        },
        {
          name: 'DEA',
          type: 'line',
          xAxisIndex: 1,
          yAxisIndex: 1,
          data: dea,
          showSymbol: false,
          lineStyle: { color: '#facc15', width: 1 },
        },
        {
          name: 'K',
          type: 'line',
          xAxisIndex: 2,
          yAxisIndex: 2,
          data: kLine,
          showSymbol: false,
          lineStyle: { color: '#e2e8f0', width: 1 },
          // J 超 100 警示线（浅黄虚线，盖过默认 splitLine）
          markLine: {
            silent: true,
            symbol: 'none',
            label: { show: false },
            data: [{ yAxis: 100 }],
            lineStyle: {
              color: 'rgba(253, 224, 71, 0.7)',
              type: 'dashed',
              width: 1,
            },
          },
        },
        {
          name: 'D',
          type: 'line',
          xAxisIndex: 2,
          yAxisIndex: 2,
          data: dLine,
          showSymbol: false,
          lineStyle: { color: '#facc15', width: 1 },
        },
        {
          name: 'J',
          type: 'line',
          xAxisIndex: 2,
          yAxisIndex: 2,
          data: jLine,
          showSymbol: false,
          lineStyle: { color: '#d946ef', width: 1 },
        },
      ],
    };
  };

  const getBollPatternChartOption = () => {
    if (!bollBars.length) return {};
    const rawStart = selectedBollMatch?.start_date;
    const rawEnd = selectedBollMatch?.end_date;
    let highlightStart = rawStart;
    let highlightEnd = rawEnd;
    if (chartPeriod !== 'daily' && rawStart && rawEnd) {
      const inRange = bollBars.filter((b) => b.date >= rawStart && b.date <= rawEnd);
      if (inRange.length) {
        highlightStart = inRange[0].date;
        highlightEnd = inRange[inRange.length - 1].date;
      } else {
        highlightStart = undefined;
        highlightEnd = undefined;
      }
    }
    const hasHighlight = !!(
      selectedBollMatch &&
      highlightStart &&
      highlightEnd &&
      selectedBollMatch.matched_states
    );
    // 试跑用表单/全局草稿尺子；扫描命中用该编排 effective（含覆盖）
    let zoneBounds: ZoneBounds = bollGlobalBounds;
    if (bollChartSource === 'preview') {
      zoneBounds = bollForm.override_zone ? bollForm.bounds : bollGlobalBounds;
    } else if (selectedBollMatch?.pattern_id) {
      const p = bollPatterns.find((x) => x.id === selectedBollMatch.pattern_id);
      if (p) {
        zoneBounds = parseZoneBounds(p.zone_thresholds ?? p.effective?.zone_thresholds);
      }
    }
    const zbKey = `${zoneBounds.m}:${zoneBounds.h}:${zoneBounds.u}`;
    // option 会 notMerge 重建副图抬头，清掉 index 缓存以便光标再移时刷新
    bollSubpaneIdxRef.current = null;
    return buildKlineBollSubpaneOption({
      bars: bollBars,
      tooltipCacheKey: selectedBollMatch
        ? `${selectedBollMatch.id}:${chartPeriod}:${zbKey}`
        : `preview:${bollPreviewMeta?.code || 'na'}:${chartPeriod}:${zbKey}`,
      tooltipCacheRef: bollAxisTooltipCacheRef,
      tooltipPosRef: bollAxisTooltipPosRef,
      highlightStart,
      highlightEnd,
      hasHighlight,
      // 边命中打点仅日线（ADR 0005）
      edgeHits: chartPeriod === 'daily' ? (selectedBollMatch?.edge_hits || []) : [],
      candleName: `${CHART_PERIOD_LABEL[chartPeriod]}K`,
      zoneBounds,
      onHoverBarIndex: (idx) => {
        // 避免在 tooltip formatter 主流程里同步 setOption
        queueMicrotask(() => {
          syncSubpaneTitles(
            bollChartRef.current?.getEchartsInstance?.(),
            bollBarsRef.current,
            idx,
            bollSubpaneIdxRef,
          );
        });
      },
    });
  };

  const switchChartPeriod = (p: ChartPeriod) => {
    if (p === chartPeriod) return;
    const nextLookback = lookbackByPeriod[p];
    skipBarsDebounceRef.current = true;
    setChartPeriod(p);
    // 立刻清空旧周期序列，避免 ECharts 日→周/月 morph 拉丝
    setStockViewBars([]);
    stockViewReqKeyRef.current = '';
    bollAxisTooltipCacheRef.current = null;
    stockViewAxisTooltipCacheRef.current = null;
    bollAxisTooltipPosRef.current = null;
    stockViewAxisTooltipPosRef.current = null;
    bollSubpaneIdxRef.current = null;
    stockViewSubpaneIdxRef.current = null;

    if (activeTab === 'stock_view' && selectedStockView) {
      setStockViewLoading(true);
      void loadStockViewBars(
        selectedStockView.code,
        stockViewEndDate || undefined,
        nextLookback,
        p,
      );
    }

    const bollCode = selectedBollMatch?.code || bollPreviewMeta?.code;
    if (activeTab === 'boll_pattern' && bollCode) {
      setBollBars([]);
      setBollLoading(true);
      const end = selectedBollMatch?.end_date || bollPreviewMeta?.asOf || undefined;
      const forward = end ? BOLL_MATCH_FORWARD_BARS : 0;
      void loadBollBarsForChart(bollCode, end, p, nextLookback, forward);
      if (bollChartSource !== 'preview' && selectedBollMatch?.code) {
        void (async () => {
          try {
            const stateRes = await fetch(
              bollStatesUrl(apiBase, selectedBollMatch.code, p),
            );
            const stateJson = await stateRes.json();
            if (stateJson.success) {
              setBollStateString(stateJson.data.state_string || '');
            }
          } catch {
            /* ignore */
          }
        })();
      }
    } else if (bollCode) {
      // 非编排页切周期：清缓存，进编排页时由 effect / 选中逻辑重拉
      setBollBars([]);
      setBollStateString('');
    }
  };

  const renderChartPeriodSwitcher = (disabled = false) => (
    <div className="chart-period-switch" role="group" aria-label="K 线周期">
      {CHART_PERIOD_OPTIONS.map((opt) => (
        <button
          key={opt.value}
          type="button"
          className={`chart-period-btn${chartPeriod === opt.value ? ' active' : ''}`}
          disabled={disabled}
          onClick={() => switchChartPeriod(opt.value)}
        >
          {opt.label}
        </button>
      ))}
    </div>
  );

  const renderLookbackStepper = (disabled = false) => (
    <div
      className="lookback-stepper"
      role="group"
      aria-label={`回看根数（${CHART_PERIOD_LABEL[chartPeriod]}K）`}
      title={`回看根数（${CHART_PERIOD_LABEL[chartPeriod]}K）`}
    >
      <button
        type="button"
        aria-label="减少回看根数"
        className="lookback-stepper__btn"
        disabled={disabled || stockViewLookback <= 30}
        onClick={() => {
          setStockViewLookback((v) => Math.min(500, Math.max(30, (v || 120) - 10)));
        }}
      >
        −
      </button>
      <input
        type="number"
        min={30}
        max={500}
        step={10}
        value={stockViewLookback}
        disabled={disabled}
        className="lookback-stepper__input"
        onChange={(e) => setStockViewLookback(Number(e.target.value) || 0)}
        onBlur={() => {
          setStockViewLookback((v) => Math.min(500, Math.max(30, v || 120)));
        }}
      />
      <button
        type="button"
        aria-label="增加回看根数"
        className="lookback-stepper__btn"
        disabled={disabled || stockViewLookback >= 500}
        onClick={() => {
          setStockViewLookback((v) => Math.min(500, Math.max(30, (v || 120) + 10)));
        }}
      >
        +
      </button>
      <select
        className="lookback-stepper__preset"
        disabled={disabled}
        title="快捷回看根数"
        aria-label="快捷回看根数"
        value={
          (STOCK_VIEW_LOOKBACK_PRESETS as readonly number[]).includes(stockViewLookback)
            ? String(stockViewLookback)
            : ''
        }
        onChange={(e) => {
          const next = Number(e.target.value);
          if (!Number.isFinite(next) || next <= 0) return;
          setStockViewLookback(Math.min(500, Math.max(30, next)));
        }}
      >
        <option value="" disabled>
          快捷
        </option>
        {STOCK_VIEW_LOOKBACK_PRESETS.map((days) => (
          <option key={days} value={days}>
            {days}
          </option>
        ))}
      </select>
    </div>
  );

  // 5.0c 个股走势页：单股 K 线 + 布林 + MACD/KDJ
  const getStockViewChartOption = () => {
    if (!stockViewBars.length || !selectedStockView) return {};
    stockViewSubpaneIdxRef.current = null;
    return buildKlineBollSubpaneOption({
      bars: stockViewBars,
      tooltipCacheKey: `${selectedStockView.code}:${chartPeriod}`,
      tooltipCacheRef: stockViewAxisTooltipCacheRef,
      tooltipPosRef: stockViewAxisTooltipPosRef,
      candleName: `${CHART_PERIOD_LABEL[chartPeriod]}K`,
      onHoverBarIndex: (idx) => {
        queueMicrotask(() => {
          syncSubpaneTitles(
            stockViewChartRef.current?.getEchartsInstance?.(),
            stockViewBarsRef.current,
            idx,
            stockViewSubpaneIdxRef,
          );
        });
      },
    });
  };

  // 5.1 【最强神级 KlineCompareChart 归一化重合 K 线图】
  const getKlineCompareOption = () => {
    if (!compareData) return {};
    const { temp_bars, cand_bars, matched_events } = compareData;

    const tempFirstClose = temp_bars[0]?.close || 1.0;
    const candFirstClose = cand_bars[0]?.close || 1.0;

    const tempClosePercent = temp_bars.map(b => ((b.close - tempFirstClose) / tempFirstClose) * 100);
    const candClosePercent = cand_bars.map(b => ((b.close - candFirstClose) / candFirstClose) * 100);

    const xAxisData = Array.from({ length: temp_bars.length }, (_, i) => `T+${i + 1}`);

    const markPointData = matched_events.map(evt => {
      const idx = cand_bars.findIndex(b => b.date === evt.date);
      if (idx === -1) return null;

      const percentClose = candClosePercent[idx];
      return {
        name: evt.event_type,
        coord: [idx, percentClose + 2.5],
        value: getChineseEventName(evt.event_type),
        label: {
          show: true,
          position: 'top',
          color: '#fff',
          fontSize: 10,
          backgroundColor: 'rgba(16, 20, 35, 0.85)',
          borderColor: evt.confidence >= 0.8 ? '#f59e0b' : '#3b82f6',
          borderWidth: 1,
          borderRadius: 4,
          padding: [4, 6],
          shadowBlur: 8,
          shadowColor: 'rgba(0,0,0,0.5)',
          formatter: (params: any) => {
            return `{title|${params.value}}\n{sub|置信: ${(evt.confidence * 100).toFixed(0)}%}`;
          },
          rich: {
            title: { fontWeight: 'bold', fontSize: 10, color: '#f8fafc' },
            sub: { fontSize: 8, color: '#94a3b8', height: 14 }
          }
        },
        symbol: 'pin',
        symbolSize: 14,
        itemStyle: {
          color: evt.confidence >= 0.8 ? '#f59e0b' : '#3b82f6',
          shadowBlur: 10,
          shadowColor: evt.confidence >= 0.8 ? 'rgba(245, 158, 11, 0.4)' : 'rgba(59, 130, 246, 0.4)'
        },
        evidence: evt.evidence
      };
    }).filter(Boolean);

    return {
      title: {
        text: `【形态重叠对比】 ${compareData.template_symbol.toUpperCase()} (母体) VS ${compareData.candidate_symbol.toUpperCase()} (候选)`,
        textStyle: { color: '#f1f5f9', fontSize: 13, fontWeight: 'bold' },
        left: 'center',
        top: 5
      },
      backgroundColor: 'transparent',
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'cross', label: { backgroundColor: '#1e293b' } },
        backgroundColor: 'rgba(15, 23, 42, 0.95)',
        borderColor: 'rgba(255,255,255,0.12)',
        textStyle: { color: '#e2e8f0', fontSize: 11 },
        formatter: (params: any) => {
          let html = `<div style="padding: 4px 8px; line-height: 1.6;">`;
          const param0 = params[0];
          if (param0) {
            const idx = param0.dataIndex;
            const tDate = temp_bars[idx]?.date || '';
            const cDate = cand_bars[idx]?.date || '';
            html += `<b style="color: #94a3b8;">对齐序列: ${param0.name}</b><br/>`;
            html += `<span style="color: #60a5fa;">● 模板日期: ${tDate}</span><br/>`;
            html += `<span style="color: #f59e0b;">● 候选日期: ${cDate}</span><br/>`;

            params.forEach((p: any) => {
              if (p.seriesName === '模板 (Close%)') {
                html += `模板折算百分比: <b style="color:#60a5fa; font-family: monospace;">${p.value.toFixed(2)}%</b><br/>`;
              } else if (p.seriesName === '候选 (Close%)') {
                html += `候选折算百分比: <b style="color:#f59e0b; font-family: monospace;">${p.value.toFixed(2)}%</b><br/>`;
              }
            });

            const eventToday = markPointData.find((m: any) => m.coord[0] === idx);
            if (eventToday) {
              html += `<div style="margin-top: 6px; padding-top: 6px; border-top: 1px solid rgba(255,255,255,0.1); color: #f59e0b;">`;
              html += `📍 <b>今日捕获事件: ${eventToday.value}</b><br/>`;
              html += `<span style="font-size: 10px; color: #cbd5e1;">证据: ${eventToday.evidence}</span>`;
              html += `</div>`;
            }
          }
          html += `</div>`;
          return html;
        }
      },
      legend: {
        data: ['模板 (Close%)', '候选 (Close%)'],
        textStyle: { color: '#94a3b8', fontSize: 11 },
        bottom: 5,
        left: 'center'
      },
      grid: { left: '5%', right: '5%', top: '15%', bottom: '15%' },
      xAxis: {
        type: 'category',
        data: xAxisData,
        axisLine: { lineStyle: { color: 'rgba(255, 255, 255, 0.1)' } },
        axisLabel: { color: '#94a3b8', fontSize: 10 }
      },
      yAxis: {
        type: 'value',
        name: '起始点归零累计涨跌幅 (%)',
        nameTextStyle: { color: '#94a3b8', fontSize: 9 },
        axisLabel: { color: '#94a3b8', fontSize: 10, formatter: '{value}%' },
        splitLine: { lineStyle: { color: 'rgba(255, 255, 255, 0.04)', type: 'dashed' } }
      },
      series: [
        {
          name: '模板 (Close%)',
          type: 'line',
          data: tempClosePercent,
          smooth: true,
          showSymbol: false,
          lineStyle: { color: '#3b82f6', width: 2, opacity: 0.8 },
          itemStyle: { color: '#3b82f6' }
        },
        {
          name: '候选 (Close%)',
          type: 'line',
          data: candClosePercent,
          smooth: true,
          showSymbol: false,
          lineStyle: { color: '#f59e0b', width: 3, shadowBlur: 10, shadowColor: 'rgba(245, 158, 11, 0.3)' },
          itemStyle: { color: '#f59e0b' },
          markPoint: {
            data: markPointData
          }
        }
      ]
    };
  };

  // 5.2 【雷达图：特征维度权重/分项得分对比】
  const getRadarOption = () => {
    if (activeTab === 'scan' && selectedStock) {
      const breakdown = selectedStock.sub_scores;
      return {
        title: {
          text: `【多维特征对齐雷达】 ${selectedStock.code.toUpperCase()}`,
          textStyle: { color: '#f1f5f9', fontSize: 11, fontWeight: 'bold' },
          left: 'center'
        },
        backgroundColor: 'transparent',
        radar: {
          indicator: [
            { name: '大盘趋势 (Trend)', max: 100 },
            { name: '布林轨道 (Boll)', max: 100 },
            { name: '成交缩量 (Volume)', max: 100 },
            { name: '烛台形态 (Candle)', max: 100 },
            { name: '异常波动 (Volatility)', max: 100 }
          ],
          shape: 'circle',
          axisName: { color: '#94a3b8', fontSize: 9 },
          splitArea: { show: false },
          splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } },
          axisLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } }
        },
        series: [{
          name: '分项得分',
          type: 'radar',
          data: [{
            value: [
              breakdown.trend_score,
              breakdown.boll_score,
              breakdown.volume_score,
              breakdown.candle_score,
              breakdown.volatility_score
            ],
            name: '得分',
            areaStyle: { color: 'rgba(139, 92, 246, 0.2)' },
            lineStyle: { color: '#8b5cf6', width: 2 },
            itemStyle: { color: '#8b5cf6' }
          }]
        }]
      };
    }

    if (selectedTemplateDetail) {
      const w = selectedTemplateDetail.weights || {};
      const indicators = Object.keys(w).map(key => ({ name: key, max: 0.5 }));
      const values = Object.values(w);
      return {
        title: {
          text: `【模板特征权重分配雷达】`,
          textStyle: { color: '#f1f5f9', fontSize: 11, fontWeight: 'bold' },
          left: 'center'
        },
        backgroundColor: 'transparent',
        radar: {
          indicator: indicators,
          shape: 'circle',
          axisName: { color: '#94a3b8', fontSize: 9 },
          splitArea: { show: false },
          splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } },
          axisLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } }
        },
        series: [{
          name: '维度权重',
          type: 'radar',
          data: [{
            value: values,
            name: '特征权重',
            areaStyle: { color: 'rgba(59, 130, 246, 0.25)' },
            lineStyle: { color: '#3b82f6', width: 2 },
            itemStyle: { color: '#3b82f6' }
          }]
        }]
      };
    }

    return {};
  };

  // 5.3 【回测累计净值渐变面积图 (Equity Curve vs Benchmark)】
  const getBacktestOption = () => {
    if (!backtestResult) return {};
    const { equity_curve } = backtestResult;

    const dates = equity_curve.map(e => e.trade_date);
    const portfolioVals = equity_curve.map(e => e.portfolio_value);
    const benchmarkVals = equity_curve.map(e => e.benchmark_value);

    return {
      title: {
        text: '【回测科学底座】形态持股组合累计净值走势大PK',
        textStyle: { color: '#f1f5f9', fontSize: 13, fontWeight: 'bold' },
        left: 'center',
        top: 5
      },
      backgroundColor: 'transparent',
      tooltip: {
        trigger: 'axis',
        backgroundColor: 'rgba(15, 23, 42, 0.95)',
        borderColor: 'rgba(255,255,255,0.12)',
        textStyle: { color: '#e2e8f0', fontSize: 11 }
      },
      legend: {
        data: ['形态持仓组合净值', '业绩对比基准'],
        textStyle: { color: '#94a3b8', fontSize: 11 },
        bottom: 5
      },
      grid: { left: '5%', right: '5%', top: '15%', bottom: '15%' },
      xAxis: {
        type: 'category',
        data: dates,
        axisLine: { lineStyle: { color: 'rgba(255, 255, 255, 0.1)' } },
        axisLabel: { color: '#94a3b8', fontSize: 10 }
      },
      yAxis: {
        type: 'value',
        scale: true,
        axisLabel: { color: '#94a3b8', fontSize: 10, formatter: (val: number) => val.toFixed(2) },
        splitLine: { lineStyle: { color: 'rgba(255, 255, 255, 0.04)', type: 'dashed' } }
      },
      series: [
        {
          name: '形态持仓组合净值',
          type: 'line',
          data: portfolioVals,
          smooth: true,
          lineStyle: { color: '#3b82f6', width: 2.5 },
          itemStyle: { color: '#3b82f6' },
          areaStyle: {
            color: {
              type: 'linear',
              x: 0, y: 0, x2: 0, y2: 1,
              colorStops: [
                { offset: 0, color: 'rgba(59, 130, 246, 0.3)' },
                { offset: 1, color: 'rgba(59, 130, 246, 0.0)' }
              ]
            }
          }
        },
        {
          name: '业绩对比基准',
          type: 'line',
          data: benchmarkVals,
          smooth: true,
          lineStyle: { color: '#64748b', width: 1.5, type: 'dashed' },
          itemStyle: { color: '#64748b' }
        }
      ]
    };
  };

  // -----------------------------------------------------------------------------
  // 6. UI 主结构渲染 (Main JSX Render)
  // -----------------------------------------------------------------------------
  const bollPatternsForManage = bollManageOnlyEnabled
    ? bollPatterns.filter(p => p.enabled)
    : bollPatterns;
  const bollReorderLocked = bollReorderBusy || bollManageOnlyEnabled;
  // 编辑编排态下锁定全局尺子：防止误点左侧按钮改掉全部编排的全局阈值
  const bollRulerLocked = bollShowManage && Boolean(bollEditId);

  return (
    <div className="dashboard-container">

      {/* 6.1 Toast 气泡提醒 */}
      {toast && <div className="toast-msg">{toast}</div>}

      {/* 6.2 Header */}
      <header className="dashboard-header">
        <div className="header-left">
          <h1><Sparkles size={20} color="#f59e0b" /> 形态选股工作台</h1>
        </div>
      </header>

      {/* 6.3 Tabs 导航（扫描/回测/模板拟废弃，收入「更多」） */}
      <nav className="dashboard-tabs">
        <button
          className={`tab-btn ${activeTab === 'boll_pattern' ? 'active' : ''}`}
          onClick={() => { setMoreTabsOpen(false); setActiveTab('boll_pattern'); }}
        >
          <Sparkles size={16} /> 布林编排
        </button>
        <button
          className={`tab-btn ${activeTab === 'stock_view' ? 'active' : ''}`}
          onClick={() => { setMoreTabsOpen(false); setActiveTab('stock_view'); }}
        >
          <Search size={16} /> 个股走势
        </button>
        <button
          className={`tab-btn ${activeTab === 'settings' ? 'active' : ''}`}
          onClick={() => { setMoreTabsOpen(false); setActiveTab('settings'); }}
        >
          <Settings size={16} /> 系统设置与数据仓库管护
        </button>
        <div className="tab-more" ref={moreTabsRef}>
          <button
            type="button"
            className={`tab-btn ${['scan', 'backtest', 'templates'].includes(activeTab) ? 'active' : ''}`}
            aria-expanded={moreTabsOpen}
            aria-haspopup="menu"
            onClick={() => setMoreTabsOpen((open) => !open)}
          >
            更多 <ChevronDown size={16} className={moreTabsOpen ? 'tab-more-chevron open' : 'tab-more-chevron'} />
          </button>
          {moreTabsOpen && (
            <div className="tab-more-menu" role="menu">
              <button
                type="button"
                role="menuitem"
                className={`tab-more-item ${activeTab === 'scan' ? 'active' : ''}`}
                onClick={() => { setActiveTab('scan'); setMoreTabsOpen(false); }}
              >
                <TrendingUp size={16} /> 极速形态每日扫描大PK
              </button>
              <button
                type="button"
                role="menuitem"
                className={`tab-more-item ${activeTab === 'backtest' ? 'active' : ''}`}
                onClick={() => { setActiveTab('backtest'); setMoreTabsOpen(false); }}
              >
                <BarChart2 size={16} /> 历史形态滚动仿真回测
              </button>
              <button
                type="button"
                role="menuitem"
                className={`tab-more-item ${activeTab === 'templates' ? 'active' : ''}`}
                onClick={() => { setActiveTab('templates'); setMoreTabsOpen(false); }}
              >
                <Sliders size={16} /> 形态模板与权重参数自进化
              </button>
              <button
                type="button"
                role="menuitem"
                className="tab-more-item"
                onClick={() => { setRulerDrawerOpen(true); setMoreTabsOpen(false); }}
              >
                <Ruler size={16} /> 分区尺子
              </button>
            </div>
          )}
        </div>
      </nav>

      {/* 6.4 内容主体布局 */}
      <main className={(activeTab === 'templates' || activeTab === 'settings' || activeTab === 'boll_pattern' || activeTab === 'stock_view') ? 'full-width-grid' : 'dashboard-grid'}>

        {/* 左侧控制栏 (除模板管理、系统设置、布林编排、个股走势外) */}
        {(activeTab !== 'templates' && activeTab !== 'settings' && activeTab !== 'boll_pattern' && activeTab !== 'stock_view') && (
          <aside className="panel-card">
            <h2 className="panel-title">研盘控制核心</h2>

            <div className="form-group">
              <label>形态模板选择</label>
              <select
                value={selectedTemplateId || ''}
                onChange={(e) => setSelectedTemplateId(Number(e.target.value))}
              >
                {templates.map(tpl => (
                  <option key={tpl.id} value={tpl.id}>{tpl.name}</option>
                ))}
              </select>
            </div>

            {activeTab === 'scan' && (
              <>
                <div className="form-group">
                  <label>扫描交易日期</label>
                  <DatePickerField
                    value={runDate}
                    onChange={setRunDate}
                    title="选择扫描交易日期"
                  />
                </div>

                <button
                  className="btn-primary"
                  onClick={handleRunMarketScan}
                  disabled={loading}
                >
                  <Play size={16} /> 一键激活全市场扫描
                </button>

                <button
                  className="btn-primary"
                  style={{ background: 'rgba(255,255,255,0.04)', color: '#fff', border: '1px solid var(--border-color)', boxShadow: 'none' }}
                  onClick={fetchScanResults}
                  disabled={loading}
                >
                  <RotateCcw size={16} /> 拉取今日扫描结果
                </button>
              </>
            )}

            {activeTab === 'backtest' && (
              <>
                <div className="form-group">
                  <label>回测开始日期</label>
                  <DatePickerField
                    value={btStartDate}
                    onChange={setBtStartDate}
                    title="选择回测开始日期"
                  />
                </div>
                <div className="form-group">
                  <label>回测结束日期</label>
                  <DatePickerField
                    value={btEndDate}
                    onChange={setBtEndDate}
                    title="选择回测结束日期"
                  />
                </div>
                <div className="form-group">
                  <label>相似度买入阈值</label>
                  <input
                    type="number"
                    value={btScoreThreshold}
                    onChange={(e) => setBtScoreThreshold(Number(e.target.value))}
                    min={40}
                    max={100}
                  />
                </div>

                <button
                  className="btn-primary"
                  onClick={handleRunBacktest}
                  disabled={loading}
                >
                  <Play size={16} /> 开始形态滚动仿真回测
                </button>
              </>
            )}
          </aside>
        )}

        {/* 右侧展示核心 */}
        <section className="display-area">

          {/* ==================== 1. 每日形态扫描 Tab ==================== */}
          {activeTab === 'scan' && loading && (
            <div className="data-card loading-wrapper">
              <div className="spinner"></div>
              <p>系统哨兵正在全市场极速抓取切片特征大表，扫描 5500 股相似度，请静候 15~40 秒...</p>
            </div>
          )}
          {activeTab === 'scan' && !loading && (
            <>
              {scanResults.length === 0 ? (
                <div className="data-card empty-wrapper">
                  <AlertTriangle size={32} color="#f59e0b" />
                  <p>朔哥哥，当日还没有运行过全市场扫描大PK配置呢。</p>
                  <p style={{ fontSize: '0.8rem' }}>可以配置并点击左侧按钮立即发起，或者拉取最新扫描结果。</p>
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: '1.5rem', width: '100%' }}>

                  {/* 100% 全宽平铺推荐大表格卡片 */}
                  <div className="data-card" style={{ display: 'flex', flexDirection: 'column', gap: '1rem', width: '100%' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.2rem' }}>
                      <h3 style={{ fontSize: '1.1rem', fontWeight: 'bold', color: '#fff' }}>🎯 全市场形态相似度 Top 推荐大PK</h3>
                      <span style={{ fontSize: '0.8rem', color: 'var(--color-text-muted)' }}>交易日: {runDate}</span>
                    </div>

                    <div className="table-wrapper">
                      <table className="scan-table">
                        <thead>
                          <tr>
                            <th>代码</th>
                            <th>个股名称</th>
                            <th>匹配综合分</th>
                            <th>趋势/布林/成交量/烛台/波动得分</th>
                            <th>反馈标注</th>
                          </tr>
                        </thead>
                        <tbody>
                          {scanResults.map(item => (
                            <tr
                              key={item.id}
                              className={selectedStock?.id === item.id ? 'active-row' : ''}
                              onClick={() => handleSelectStockForCompare(item, true)}
                            >
                              <td style={{ fontWeight: 'bold', fontFamily: 'monospace' }}>{item.code.toUpperCase()}</td>
                              <td>{item.name}</td>
                              <td>
                                <span className={`score-badge ${item.similarity_score >= 0.8 ? 'high-score' : ''}`}>
                                  {(item.similarity_score * 100).toFixed(1)}分
                                </span>
                              </td>
                              <td>
                                <div style={{ fontSize: '0.75rem', color: 'var(--color-text-muted)', display: 'flex', gap: '0.8rem', fontFamily: 'monospace' }}>
                                  <span>势: {item.sub_scores.trend_score.toFixed(0)}分</span>
                                  <span>轨: {item.sub_scores.boll_score.toFixed(0)}分</span>
                                  <span>量: {item.sub_scores.volume_score.toFixed(0)}分</span>
                                  <span>烛: {item.sub_scores.candle_score.toFixed(0)}分</span>
                                  <span>波: {item.sub_scores.volatility_score.toFixed(0)}分</span>
                                </div>
                              </td>
                              <td>
                                <div className="feedback-actions" onClick={e => e.stopPropagation()}>
                                  <button
                                    className={`feedback-btn good ${feedbackVoted[item.id] === 'good_match' ? 'voted' : ''}`}
                                    title="形态极像，一键加星(权重正更新)"
                                    onClick={() => {
                                      setSelectedStock(item);
                                      handleSubmitFeedback('good_match');
                                    }}
                                  >
                                    <Star size={13} fill={feedbackVoted[item.id] === 'good_match' ? 'currentColor' : 'none'} />
                                  </button>
                                  <button
                                    className={`feedback-btn bad ${feedbackVoted[item.id] === 'bad_match' ? 'voted' : ''}`}
                                    title="不像，误判屏蔽(权重负更新)"
                                    onClick={() => {
                                      setSelectedStock(item);
                                      handleSubmitFeedback('bad_match');
                                    }}
                                  >
                                    <Trash2 size={13} fill={feedbackVoted[item.id] === 'bad_match' ? 'currentColor' : 'none'} />
                                  </button>
                                </div>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>

                  {/* 侧滑抽屉背景遮罩 (磨砂高透) */}
                  {drawerOpen && (
                    <div
                      className="drawer-mask"
                      onClick={() => setDrawerOpen(false)}
                    ></div>
                  )}

                  {/* 核心右侧侧滑抽屉面板 (Bloomberg Drawer Style) */}
                  <div className={`slide-over-drawer ${drawerOpen ? 'open' : ''}`}>
                    <div className="drawer-header">
                      <div className="drawer-header-left">
                        <Sparkles size={16} color="#f59e0b" style={{ marginRight: '0.4rem', verticalAlign: 'middle' }} />
                        <span style={{ fontSize: '1.1rem', fontWeight: 'bold', color: '#fff' }}>
                          {selectedStock ? `🔍 【形态重叠对比】 ${selectedStock.name} (${selectedStock.code.toUpperCase()})` : '正在拉取比对数据...'}
                        </span>
                      </div>
                      <button
                        className="drawer-close-btn"
                        onClick={() => setDrawerOpen(false)}
                      >
                        ✕
                      </button>
                    </div>

                    <div className="drawer-body">
                      {compareLoading ? (
                        <div className="empty-wrapper" style={{ height: '350px', display: 'flex', flexDirection: 'column', justifyContent: 'center' }}>
                          <div className="spinner"></div>
                          <p style={{ fontSize: '0.85rem', color: 'var(--color-text-muted)' }}>系统哨兵正在微秒对齐 K 线特征通道中，请稍候...</p>
                        </div>
                      ) : compareData && selectedStock ? (
                        <div style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>

                          {/* 图表视角双 Tabs 切换 */}
                          <div style={{ display: 'flex', gap: '0.6rem', marginBottom: '1.2rem', borderBottom: '1px solid rgba(255,255,255,0.06)', paddingBottom: '0.8rem' }}>
                            <button
                              className={`tab-btn ${chartView === 'compare' ? 'active' : ''}`}
                              style={{ padding: '0.45rem 1rem', fontSize: '0.8rem', height: 'auto', borderRadius: '6px' }}
                              onClick={() => setChartView('compare')}
                            >
                              🧩 异时空形态百分比归一重合对比
                            </button>
                            <button
                              className={`tab-btn ${chartView === 'boll_kline' ? 'active' : ''}`}
                              style={{ padding: '0.45rem 1rem', fontSize: '0.8rem', height: 'auto', borderRadius: '6px' }}
                              onClick={() => setChartView('boll_kline')}
                            >
                              🕯️ 真实日K线 + BOLL主图指标
                            </button>
                          </div>

                          <div className="compare-container" style={{ margin: 0, border: 'none', background: 'transparent', boxShadow: 'none' }}>

                            {/* 左列：百分比价格走势重叠曲线 */}
                            <div style={{ display: 'flex', flexDirection: 'column', gap: '1.2rem' }}>
                              <div style={{ height: '420px', width: '100%', background: 'rgba(255,255,255,0.01)', borderRadius: '12px', border: '1px solid var(--border-color)', padding: '1rem' }}>
                                <ReactECharts
                                  option={chartView === 'compare' ? getKlineCompareOption() : getBollKlineOption()}
                                  style={{ height: '100%', width: '100%' }}
                                />
                              </div>

                              {/* 人机交互评语微调 */}
                              <div style={{ background: 'rgba(255,255,255,0.02)', padding: '1rem', borderRadius: '10px', border: '1px solid var(--border-color)' }}>
                                <h4 style={{ fontSize: '0.85rem', fontWeight: 'bold', marginBottom: '0.5rem', display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
                                  <Sparkles size={14} color="#f59e0b" /> 人机反馈微调面板 (Adaptive Learning)
                                </h4>
                                <div style={{ display: 'flex', gap: '1rem', alignItems: 'center' }}>
                                  <input
                                    type="text"
                                    style={{ flex: 1, background: '#0a0d16', border: '1px solid var(--border-color)', borderRadius: '6px', color: '#fff', padding: '0.45rem 0.8rem', fontSize: '0.8rem', outline: 'none' }}
                                    placeholder="输入感性研判评语（例如：经典缩量，大赞）..."
                                    value={userComment}
                                    onChange={e => setUserComment(e.target.value)}
                                  />
                                  <button
                                    className="btn-primary"
                                    style={{ padding: '0.45rem 1rem', fontSize: '0.8rem' }}
                                    onClick={() => handleSubmitFeedback('good_match')}
                                  >
                                    极品 (👍)
                                  </button>
                                  <button
                                    className="btn-primary"
                                    style={{ padding: '0.45rem 1rem', fontSize: '0.8rem', background: 'linear-gradient(135deg, #4b5563 0%, #1f2937 100%)', color: '#fff', boxShadow: 'none' }}
                                    onClick={() => handleSubmitFeedback('bad_match')}
                                  >
                                    不像 (👎)
                                  </button>
                                </div>
                              </div>
                            </div>

                            {/* 右列：5维雷达图与AI事实证据 */}
                            <div style={{ display: 'flex', flexDirection: 'column', gap: '1.2rem', justifyContent: 'space-between' }}>
                              <div style={{ height: '200px', width: '100%', background: 'rgba(255,255,255,0.01)', borderRadius: '12px', border: '1px solid var(--border-color)' }}>
                                <ReactECharts
                                  option={getRadarOption()}
                                  style={{ height: '100%', width: '100%' }}
                                />
                              </div>

                              <div className="explanation-section" style={{ padding: '1.2rem', gap: '0.8rem', flex: 1, minHeight: '260px' }}>
                                <h4 style={{ fontSize: '0.9rem', fontWeight: 'bold', borderBottom: '1px solid var(--border-color)', paddingBottom: '0.4rem', color: '#f1f5f9' }}>
                                  💡 AI 物理事实对齐研判 (Evidences)
                                </h4>
                                <ul className="explanation-list" style={{ gap: '0.6rem' }}>
                                  {compareData.explanation_facts?.positive_facts?.map((fact, idx) => (
                                    <li key={idx} className="explanation-item positive" style={{ fontSize: '0.85rem' }}>
                                      <span className="bullet-dot pos"></span>
                                      <p>{fact.text}</p>
                                    </li>
                                  ))}
                                  {compareData.explanation_facts?.negative_facts?.map((fact, idx) => (
                                    <li key={idx} className="explanation-item negative" style={{ fontSize: '0.85rem' }}>
                                      <span className="bullet-dot neg"></span>
                                      <p>{fact.text}</p>
                                    </li>
                                  ))}
                                </ul>
                                {selectedStock.risk_tips && (
                                  <div style={{ marginTop: '0.5rem', padding: '0.5rem 0.6rem', background: 'rgba(239, 68, 68, 0.04)', borderRadius: '6px', border: '1px solid rgba(239, 68, 68, 0.12)', display: 'flex', gap: '0.4rem', alignItems: 'flex-start' }}>
                                    <AlertTriangle size={12} color="#ef4444" style={{ flexShrink: 0, marginTop: '2px' }} />
                                    <p style={{ fontSize: '0.75rem', color: '#fca5a5', lineHeight: 1.4 }}><b>破位警告：</b>{selectedStock.risk_tips}</p>
                                  </div>
                                )}
                              </div>
                            </div>

                          </div>
                        </div>
                      ) : (
                        <div className="empty-wrapper" style={{ height: '300px', display: 'flex', flexDirection: 'column', justifyContent: 'center' }}>
                          <Info size={32} color="#3b82f6" />
                          <p style={{ fontSize: '0.85rem', color: 'var(--color-text-muted)' }}>暂无股票选中比对数据</p>
                        </div>
                      )}
                    </div>
                  </div>

                </div>
              )}
            </>
          )}

          {/* ==================== 2. 历史形态滚动仿真回测 Tab ==================== */}
          {activeTab === 'backtest' && loading && (
            <div className="data-card loading-wrapper">
              <div className="spinner"></div>
              <p>形态滚动回测引擎正在 A 股历史长河中滚动复盘，无偏回算胜率，请稍候 5~15 秒...</p>
            </div>
          )}
          {activeTab === 'backtest' && !loading && (
            <>
              {backtestResult === null ? (
                <div className="data-card empty-wrapper">
                  <Award size={32} color="#3b82f6" />
                  <p>朔哥哥，当日还未开始滚动形态仿真回测。</p>
                  <p style={{ fontSize: '0.8rem' }}>请在左侧配置历史回测的时间范围及相似度阈值，然后一键发起仿真重演大pk！</p>
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: '1.5rem' }}>

                  {/* 汇总绩效指标 (Metrics Grid) */}
                  <div className="metrics-grid">
                    <div className="metric-card">
                      <span className="metric-label">触发买入信号数</span>
                      <span className="metric-value" style={{ color: '#fff' }}>{backtestResult.summary.total_signals}</span>
                    </div>
                    <div className="metric-card">
                      <span className="metric-label">5日持有胜率 / 均益</span>
                      <span className="metric-value pos">
                        {backtestResult.summary.winning_rate_5d}% / {backtestResult.summary.avg_return_5d >= 0 ? '+' : ''}{backtestResult.summary.avg_return_5d}%
                      </span>
                    </div>
                    <div className="metric-card">
                      <span className="metric-label">10日持有胜率 / 均益</span>
                      <span className="metric-value pos">
                        {backtestResult.summary.winning_rate_10d}% / {backtestResult.summary.avg_return_10d >= 0 ? '+' : ''}{backtestResult.summary.avg_return_10d}%
                      </span>
                    </div>
                    <div className="metric-card">
                      <span className="metric-label">20日持有胜率 / 均益</span>
                      <span className="metric-value pos">
                        {backtestResult.summary.winning_rate_20d}% / {backtestResult.summary.avg_return_20d >= 0 ? '+' : ''}{backtestResult.summary.avg_return_20d}%
                      </span>
                    </div>
                    <div className="metric-card">
                      <span className="metric-label">最大模拟回撤率</span>
                      <span className="metric-value neg">{backtestResult.summary.max_drawdown}%</span>
                    </div>
                    <div className="metric-card">
                      <span className="metric-label">组合盈亏比</span>
                      <span className="metric-value" style={{ color: '#f59e0b' }}>{backtestResult.summary.profit_loss_ratio}</span>
                    </div>
                  </div>

                  {/* 净值走势图 */}
                  <div className="data-card" style={{ height: '400px' }}>
                    <ReactECharts
                      option={getBacktestOption()}
                      style={{ height: '100%', width: '100%' }}
                    />
                  </div>

                  {/* 成交交易详情列表 */}
                  <div className="data-card">
                    <h4 style={{ fontSize: '1rem', fontWeight: 'bold', marginBottom: '1rem' }}>📋 仿真滚动回测信号落地账单详情 ({backtestResult.trade_details.length}笔)</h4>
                    <div className="table-wrapper">
                      <table className="scan-table" style={{ fontSize: '0.8rem' }}>
                        <thead>
                          <tr>
                            <th>买入日期</th>
                            <th>股票代码</th>
                            <th>个股名称</th>
                            <th>相似评分</th>
                            <th>买入均价</th>
                            <th>5日收益</th>
                            <th>10日收益</th>
                            <th>20日收益</th>
                          </tr>
                        </thead>
                        <tbody>
                          {backtestResult.trade_details.slice(0, 100).map((trade, idx) => (
                            <tr key={idx}>
                              <td>{trade.buy_date}</td>
                              <td style={{ fontWeight: 'bold', fontFamily: 'monospace' }}>{trade.symbol.toUpperCase()}</td>
                              <td>{trade.name || 'A股标的'}</td>
                              <td><span className="score-badge">{trade.score.toFixed(1)}分</span></td>
                              <td style={{ fontFamily: 'monospace' }}>￥{trade.buy_price.toFixed(2)}</td>
                              <td style={{ color: trade.return_5d >= 0 ? 'var(--color-success)' : 'var(--color-danger)', fontFamily: 'monospace', fontWeight: '600' }}>
                                {trade.return_5d >= 0 ? '+' : ''}{(trade.return_5d * 100).toFixed(2)}%
                              </td>
                              <td style={{ color: trade.return_10d >= 0 ? 'var(--color-success)' : 'var(--color-danger)', fontFamily: 'monospace', fontWeight: '600' }}>
                                {trade.return_10d >= 0 ? '+' : ''}{(trade.return_10d * 100).toFixed(2)}%
                              </td>
                              <td style={{ color: trade.return_20d >= 0 ? 'var(--color-success)' : 'var(--color-danger)', fontFamily: 'monospace', fontWeight: '600' }}>
                                {trade.return_20d >= 0 ? '+' : ''}{(trade.return_20d * 100).toFixed(2)}%
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>

                </div>
              )}
            </>
          )}

          {/* ==================== 2b. 布林编排 Tab ==================== */}
          {activeTab === 'boll_pattern' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: '1rem', width: '100%' }}>
            <div className="boll-pattern-layout" style={{ display: 'grid', gridTemplateColumns: 'minmax(320px, 1fr) minmax(420px, 1.4fr)', gap: '1rem', width: '100%' }}>
              <div className="data-card" style={{ padding: '1rem' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.75rem', marginBottom: '0.8rem', flexWrap: 'wrap' }}>
                  <h2 className="panel-title" style={{ margin: 0 }}>布林编排命中</h2>
                  <div className="chart-period-switch" role="group" aria-label="列表模式">
                    <button
                      type="button"
                      className={`chart-period-btn${bollListMode === 'matches' ? ' active' : ''}`}
                      onClick={() => {
                        setBollListMode('matches');
                        void fetchBollMatches();
                      }}
                    >
                      命中列表
                    </button>
                    <button
                      type="button"
                      className={`chart-period-btn${bollListMode === 'favorites' ? ' active' : ''}`}
                      onClick={() => {
                        setBollListMode('favorites');
                        void fetchBollFavorites({ selectFirst: true });
                      }}
                    >
                      收藏夹{bollFavoriteTotal > 0 ? ` ${bollFavoriteTotal}` : ''}
                    </button>
                  </div>
                </div>
                {bollListMode === 'matches' && (
                <div className="form-group">
                  <label>扫描 / 列表周期</label>
                  <select
                    value={bollScanPeriod}
                    onChange={(e) => {
                      const p = e.target.value as ChartPeriod;
                      setBollScanPeriod(p);
                      setBollWindowDays(SCAN_WINDOW_DEFAULTS[p]);
                    }}
                  >
                    <option value="daily">日线</option>
                    <option value="weekly">周线</option>
                    <option value="monthly">月线</option>
                  </select>
                </div>
                )}
                {bollListMode === 'matches' ? (
                  <>
                <div className="form-group">
                  <label>编排筛选</label>
                  <select
                    value={bollPatternFilter}
                    onChange={(e) => setBollPatternFilter(e.target.value)}
                  >
                    <option value="">全部 enabled（本周期）</option>
                    {bollPatterns
                      .filter(p => p.enabled && ((p.period || 'daily') === bollScanPeriod))
                      .map(p => (
                      <option key={p.id} value={p.id}>{p.name}</option>
                    ))}
                  </select>
                </div>
                <div className="form-group">
                  <label>近端结束（0=全量）</label>
                  <select
                    value={bollEndWithinDays}
                    onChange={(e) => setBollEndWithinDays(Number(e.target.value))}
                  >
                    <option value={3}>近 3 根{CHART_PERIOD_LABEL[bollScanPeriod]}K 内结束</option>
                    <option value={1}>仅最近 1 根结束</option>
                    <option value={0}>全量历史命中</option>
                  </select>
                </div>
                <div className="form-group">
                  <label>扫描窗口（{CHART_PERIOD_LABEL[bollScanPeriod]}K 根数）</label>
                  <select
                    value={bollWindowDays}
                    onChange={(e) => setBollWindowDays(Number(e.target.value))}
                  >
                    <option value={60}>60</option>
                    <option value={52}>52</option>
                    <option value={36}>36</option>
                    <option value={120}>120</option>
                    <option value={104}>104</option>
                  </select>
                </div>
                <div style={{ display: 'flex', gap: '0.45rem', flexWrap: 'wrap', alignItems: 'center', marginTop: '0.15rem', marginBottom: '0.75rem' }}>
                  <button className="btn-primary btn-sm" onClick={handleTriggerBollScan} disabled={bollScanning}>
                    <Play size={13} /> {bollScanning ? '扫描进行中...' : '触发编排扫描'}
                  </button>
                  <button
                    className="btn-primary btn-sm"
                    style={{ background: 'rgba(255,255,255,0.04)', color: '#fff', border: '1px solid var(--border-color)', boxShadow: 'none' }}
                    onClick={() => { void fetchBollMatches(); }}
                    disabled={bollLoading}
                  >
                    <RotateCcw size={13} /> 刷新列表
                  </button>
                </div>
                {(bollScanning || (bollScanProgress && bollScanProgress.phase !== 'idle')) && bollScanProgress && (
                  <div className="boll-scan-progress" style={{ marginBottom: '0.8rem' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: '0.5rem', marginBottom: '0.35rem' }}>
                      <span style={{ fontSize: '0.78rem', color: 'var(--color-text-muted)' }}>
                        {bollScanProgress.message || '扫描中…'}
                        {bollScanProgress.current_code ? ` · ${bollScanProgress.current_code.toUpperCase()}` : ''}
                      </span>
                      <span style={{ fontSize: '0.78rem', color: 'var(--color-primary)', fontVariantNumeric: 'tabular-nums' }}>
                        {bollScanProgress.total > 0
                          ? `${bollScanProgress.current}/${bollScanProgress.total}（${bollScanProgress.percent}%）`
                          : bollScanProgress.phase === 'preparing'
                            ? '准备中'
                            : bollScanProgress.phase === 'done'
                              ? '完成'
                              : ''}
                      </span>
                    </div>
                    <div className="boll-scan-progress-track">
                      <div
                        className={`boll-scan-progress-fill${bollScanProgress.phase === 'failed' ? ' failed' : ''}${bollScanning && bollScanProgress.total === 0 ? ' indeterminate' : ''}`}
                        style={{
                          width: bollScanProgress.total > 0
                            ? `${Math.min(100, Math.max(bollScanProgress.percent, bollScanning ? 1 : 0))}%`
                            : bollScanProgress.phase === 'done'
                              ? '100%'
                              : bollScanning
                                ? '30%'
                                : '0%',
                        }}
                      />
                    </div>
                    {(bollScanProgress.scanned > 0 || bollScanProgress.matches > 0 || bollScanProgress.errors > 0) && (
                      <p style={{ fontSize: '0.7rem', color: 'var(--color-text-muted)', marginTop: '0.35rem' }}>
                        已扫 {bollScanProgress.scanned}
                        {bollScanProgress.skipped > 0 ? ` · 跳过 ${bollScanProgress.skipped}` : ''}
                        {` · 命中 ${bollScanProgress.matches}`}
                        {bollScanProgress.errors > 0 ? ` · 失败 ${bollScanProgress.errors}` : ''}
                      </p>
                    )}
                  </div>
                )}
                <p style={{ fontSize: '0.75rem', color: 'var(--color-text-muted)', marginBottom: '0.6rem' }}>
                  共 {bollMatchTotal} 条 · 按 score 降序
                </p>
                {bollLoading && bollMatches.length === 0 ? (
                  <div className="loading-wrapper"><div className="spinner" /></div>
                ) : bollMatches.length === 0 ? (
                  <div className="empty-wrapper" style={{ padding: '1.5rem 0' }}>
                    <AlertTriangle size={24} color="#f59e0b" />
                    <p style={{ fontSize: '0.85rem' }}>暂无命中。可先触发编排扫描，或将 end_within_days 设为 0。</p>
                  </div>
                ) : (
                  <div className="table-wrapper" style={{ maxHeight: '42vh', overflow: 'auto' }}>
                    <table className="scan-table">
                      <thead>
                        <tr>
                          <th style={{ width: 36 }} />
                          <th>代码</th>
                          <th>编排</th>
                          <th>区间</th>
                          <th>分</th>
                        </tr>
                      </thead>
                      <tbody>
                        {bollMatches.map(m => (
                          <tr
                            key={m.id}
                            className={
                              selectedBollMatch && bollMatchNaturalKey(selectedBollMatch) === bollMatchNaturalKey(m)
                                ? 'active-row'
                                : ''
                            }
                            onClick={() => { void handleSelectBollMatch(m); }}
                            style={{ cursor: 'pointer' }}
                          >
                            <td>
                              <button
                                type="button"
                                className="boll-fav-star-btn"
                                title={m.favorited ? '取消收藏' : '收藏'}
                                aria-label={m.favorited ? '取消收藏' : '收藏'}
                                disabled={bollFavoriteBusy}
                                onClick={(e) => { void handleToggleBollFavorite(m, e); }}
                              >
                                <Star
                                  size={14}
                                  fill={m.favorited ? '#fbbf24' : 'none'}
                                  color={m.favorited ? '#fbbf24' : '#64748b'}
                                />
                              </button>
                            </td>
                            <td>
                              <div style={{ fontWeight: 700, fontFamily: 'monospace' }}>{m.code.toUpperCase()}</div>
                              <div style={{ fontSize: '0.7rem', color: 'var(--color-text-muted)' }}>{m.name || ''}</div>
                            </td>
                            <td style={{ fontSize: '0.75rem' }}>
                              {m.pattern_name}
                              {m.period ? (
                                <span style={{ marginLeft: 4, color: '#94a3b8', fontSize: '0.68rem' }}>
                                  ·{CHART_PERIOD_LABEL[m.period as ChartPeriod] || m.period}
                                </span>
                              ) : null}
                            </td>
                            <td style={{ fontSize: '0.72rem', fontFamily: 'monospace' }}>
                              {m.start_date}<br />~ {m.end_date}
                            </td>
                            <td>
                              <span className="score-badge">
                                {m.score != null ? m.score.toFixed(1) : '—'}
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                  </>
                ) : (
                  <>
                    <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap', marginBottom: '0.8rem' }}>
                      <button
                        className="btn-primary"
                        style={{ background: 'rgba(255,255,255,0.04)', color: '#fff', border: '1px solid var(--border-color)', boxShadow: 'none' }}
                        onClick={() => { void fetchBollFavorites({ selectFirst: false }); }}
                        disabled={bollLoading}
                      >
                        <RotateCcw size={14} /> 刷新收藏
                      </button>
                    </div>
                    <p style={{ fontSize: '0.75rem', color: 'var(--color-text-muted)', marginBottom: '0.6rem' }}>
                      共 {bollFavoriteTotal} 条 · 按收藏时间倒序
                    </p>
                    {bollLoading && bollFavorites.length === 0 ? (
                      <div className="loading-wrapper"><div className="spinner" /></div>
                    ) : bollFavorites.length === 0 ? (
                      <div className="empty-wrapper" style={{ padding: '1.5rem 0' }}>
                        <Star size={24} color="#fbbf24" />
                        <p style={{ fontSize: '0.85rem' }}>
                          暂无收藏。在命中列表点星标，或在个股走势点「收藏」。
                        </p>
                      </div>
                    ) : (
                      <div className="table-wrapper" style={{ maxHeight: '42vh', overflow: 'auto' }}>
                        <table className="scan-table">
                          <thead>
                            <tr>
                              <th style={{ width: 36 }} />
                              <th>代码</th>
                              <th>编排</th>
                              <th>区间</th>
                              <th>备注</th>
                            </tr>
                          </thead>
                          <tbody>
                            {bollFavorites.map((f) => {
                              const isStock = f.source === 'stock' || f.pattern_id === STOCK_FAVORITE_PATTERN_ID;
                              const view = isStock ? null : favoriteToMatchView(f);
                              const selected =
                                !isStock &&
                                selectedBollMatch &&
                                bollMatchNaturalKey(selectedBollMatch) === bollMatchNaturalKey(f);
                              return (
                                <tr
                                  key={isStock ? `stock:${f.code}` : f.id}
                                  className={selected ? 'active-row' : ''}
                                  onClick={() => {
                                    if (isStock) {
                                      handleSelectStockView({ code: f.code, name: f.name || '' });
                                      setActiveTab('stock_view');
                                      return;
                                    }
                                    setBollFavoriteNoteDraft(f.note || '');
                                    void handleSelectBollMatch(view!);
                                  }}
                                  style={{ cursor: 'pointer' }}
                                >
                                  <td>
                                    <button
                                      type="button"
                                      className="boll-fav-star-btn"
                                      title="取消收藏"
                                      aria-label="取消收藏"
                                      disabled={bollFavoriteBusy || stockViewFavoriteBusy}
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        if (isStock) {
                                          void (async () => {
                                            if (stockViewFavoriteBusy) return;
                                            setStockViewFavoriteBusy(true);
                                            try {
                                              const res = await fetch(
                                                `${apiBase}/api/stock-favorites/${encodeURIComponent(f.code)}`,
                                                { method: 'DELETE' },
                                              );
                                              const json = await res.json();
                                              if (!json.success) {
                                                showToast('取消收藏失败：' + (json.error || ''));
                                                return;
                                              }
                                              showToast('已取消个股收藏');
                                              if (
                                                selectedStockView &&
                                                selectedStockView.code.toLowerCase() === f.code.toLowerCase()
                                              ) {
                                                setStockViewFavorited(false);
                                              }
                                              void fetchBollFavorites({ selectFirst: false });
                                            } catch {
                                              showToast('取消收藏异常');
                                            } finally {
                                              setStockViewFavoriteBusy(false);
                                            }
                                          })();
                                          return;
                                        }
                                        void handleToggleBollFavorite(view!, e);
                                      }}
                                    >
                                      <Star size={14} fill="#fbbf24" color="#fbbf24" />
                                    </button>
                                  </td>
                                  <td>
                                    <div style={{ fontWeight: 700, fontFamily: 'monospace' }}>{f.code.toUpperCase()}</div>
                                    <div style={{ fontSize: '0.7rem', color: 'var(--color-text-muted)' }}>{f.name || ''}</div>
                                  </td>
                                  <td style={{ fontSize: '0.75rem' }}>
                                    {f.pattern_name}
                                    {f.period ? (
                                      <span style={{ marginLeft: 4, color: '#94a3b8', fontSize: '0.68rem' }}>
                                        ·{CHART_PERIOD_LABEL[f.period as ChartPeriod] || f.period}
                                      </span>
                                    ) : null}
                                  </td>
                                  <td style={{ fontSize: '0.72rem', fontFamily: 'monospace' }}>
                                    {isStock ? (
                                      <span style={{ opacity: 0.45 }}>—</span>
                                    ) : (
                                      <>
                                        {f.start_date}<br />~ {f.end_date}
                                      </>
                                    )}
                                  </td>
                                  <td style={{ fontSize: '0.7rem', color: '#94a3b8', maxWidth: 120 }}>
                                    {f.note ? (
                                      <span title={f.note} style={{ display: 'block', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                                        {f.note}
                                      </span>
                                    ) : (
                                      <span style={{ opacity: 0.45 }}>—</span>
                                    )}
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </>
                )}
              </div>

              <div className="data-card boll-pattern-chart-card" style={{ padding: '1rem', minHeight: '280px' }}>
                {!selectedBollMatch && bollBars.length === 0 ? (
                  <div className="empty-wrapper">
                    <Info size={28} color="#94a3b8" />
                    <p>
                      {bollChartSource === 'preview' && bollStateString
                        ? '试跑窗口内无匹配。下方为窗口 zone 串；可改 regex / as_of 再试。'
                        : '选择左侧命中行，或在编排表单中试跑，查看布林 K 线与高亮区间。'}
                    </p>
                    {bollChartSource === 'preview' && bollStateString && (
                      <div style={{ marginTop: '0.8rem', width: '100%', textAlign: 'left' }}>
                        <b style={{ color: '#cbd5e1', fontSize: '0.75rem' }}>试跑窗口 zone</b>
                        <div className="boll-zone-string" title={expandZoneString(bollStateString)}>
                          {bollStateString}
                        </div>
                        <p style={{ margin: '0.25rem 0 0', fontSize: '0.7rem', color: '#64748b' }}>{ZONE_LEGEND}</p>
                      </div>
                    )}
                  </div>
                ) : (
                  <>
                    <div style={{ marginBottom: '0.45rem', display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '0.75rem', flexWrap: 'wrap', flexShrink: 0 }}>
                      <div style={{ minWidth: 0, flex: '1 1 200px' }}>
                        <div style={{ fontSize: '0.85rem', fontWeight: 600, color: '#f1f5f9', lineHeight: 1.3, display: 'flex', alignItems: 'center', gap: '0.5rem', flexWrap: 'wrap' }}>
                          <span>
                            {bollChartSource === 'preview' ? '试跑 · ' : '布林编排 · '}
                            {(selectedBollMatch?.code || bollPreviewMeta?.code || '').toUpperCase()}{' '}
                            {selectedBollMatch?.name || bollPreviewMeta?.name || ''}
                          </span>
                          {selectedBollMatch && bollChartSource !== 'preview' ? (
                            <button
                              type="button"
                              className={`boll-fav-action-btn${selectedBollMatch.favorited ? ' is-on' : ''}`}
                              disabled={bollFavoriteBusy}
                              onClick={() => { void handleToggleBollFavorite(selectedBollMatch); }}
                            >
                              <Star
                                size={13}
                                fill={selectedBollMatch.favorited ? '#fbbf24' : 'none'}
                                color={selectedBollMatch.favorited ? '#fbbf24' : 'currentColor'}
                              />
                              {selectedBollMatch.favorited ? '已收藏' : '收藏'}
                            </button>
                          ) : null}
                        </div>
                        <div style={{ fontSize: '0.72rem', color: '#94a3b8', marginTop: '0.15rem', lineHeight: 1.35 }}>
                          {CHART_PERIOD_LABEL[chartPeriod]}K
                          {selectedBollMatch ? (
                            <>
                              {' · '}
                              {selectedBollMatch.pattern_name} | {selectedBollMatch.start_date} ~ {selectedBollMatch.end_date}
                              {' | score '}
                              {selectedBollMatch.score != null ? Number(selectedBollMatch.score).toFixed(2) : '—'}
                              {bollChartSource === 'preview' ? ' | 不落库' : ''}
                            </>
                          ) : (
                            <>
                              {' · '}
                              窗口内无匹配
                              {bollPreviewMeta?.asOf ? ` | as_of ${bollPreviewMeta.asOf}` : ''}
                              {' | 不落库'}
                            </>
                          )}
                        </div>
                        {selectedBollMatch?.favorited && selectedBollMatch.favorite_id ? (
                          <div className="boll-fav-note-row">
                            <input
                              type="text"
                              className="boll-fav-note-input"
                              placeholder="备注（可选）"
                              value={bollFavoriteNoteDraft}
                              maxLength={200}
                              onChange={(e) => setBollFavoriteNoteDraft(e.target.value)}
                              onKeyDown={(e) => {
                                if (e.key === 'Enter') {
                                  e.preventDefault();
                                  void handleSaveBollFavoriteNote();
                                }
                              }}
                            />
                            <button
                              type="button"
                              className="boll-fav-note-save"
                              disabled={
                                bollFavoriteBusy ||
                                bollFavoriteNoteDraft === (selectedBollMatch.favorite_note || '')
                              }
                              onClick={() => { void handleSaveBollFavoriteNote(); }}
                            >
                              保存备注
                            </button>
                          </div>
                        ) : null}
                      </div>
                      <div className="boll-chart-toolbar">
                        <span className="boll-chart-toolbar__label">回看</span>
                        {renderLookbackStepper()}
                        {renderChartPeriodSwitcher(bollLoading)}
                      </div>
                    </div>
                    {bollLoading && bollBars.length === 0 ? (
                      <div className="loading-wrapper boll-pattern-chart-host">
                        <div className="spinner" />
                      </div>
                    ) : (
                      <div className="boll-pattern-chart-host">
                        <ReactECharts
                          ref={bollChartRef}
                          key={`boll-chart-${chartPeriod}`}
                          option={getBollPatternChartOption()}
                          style={{ height: '100%', width: '100%' }}
                          notMerge
                          opts={{ renderer: 'canvas' }}
                          onEvents={bollSubpanePointerEvents}
                        />
                      </div>
                    )}
                    <div style={{ marginTop: '0.8rem', fontSize: '0.75rem', color: 'var(--color-text-muted)', flexShrink: 0 }}>
                      {selectedBollMatch?.matched_states ? (
                        <div style={{ marginBottom: '0.45rem' }}>
                          <b style={{ color: '#cbd5e1' }}>命中状态串</b>
                          <div className="boll-zone-string" title={expandZoneString(selectedBollMatch.matched_states)}>
                            {selectedBollMatch.matched_states}
                          </div>
                          <p style={{ margin: '0.2rem 0 0', fontSize: '0.7rem', color: '#64748b' }}>
                            {expandZoneString(selectedBollMatch.matched_states)}
                          </p>
                        </div>
                      ) : null}
                      {chartPeriod === 'daily' && selectedBollMatch?.edge_hits && selectedBollMatch.edge_hits.length > 0 ? (
                        <div style={{ marginBottom: '0.45rem' }}>
                          <b style={{ color: '#fdba74' }}>边条件命中</b>
                          <div style={{ fontFamily: 'monospace', marginTop: '0.2rem', lineHeight: 1.5 }}>
                            {selectedBollMatch.edge_hits.map((h, i) => (
                              <div key={`${h.date}-${i}`}>
                                {h.date} · {h.from}→{h.to} · {h.when}
                              </div>
                            ))}
                          </div>
                        </div>
                      ) : null}
                      {selectedBollMatch?.indicator_hits && selectedBollMatch.indicator_hits.length > 0 ? (
                        <div style={{ marginBottom: '0.45rem' }}>
                          <b style={{ color: '#93c5fd' }}>指标条件命中</b>
                          <div style={{ fontFamily: 'monospace', marginTop: '0.2rem', lineHeight: 1.5 }}>
                            {selectedBollMatch.indicator_hits.map((h, i) => (
                              <div key={`${h.type}-${i}`}>
                                {h.type === 'kdj_golden_cross'
                                  ? `金叉 · ${h.date || '?'}`
                                  : h.type === 'j_above_kd'
                                    ? `J领先 · 违约${h.breach_count ?? 0}/${h.max_breach_bars ?? '?'}根${
                                        h.breach_dates && h.breach_dates.length
                                          ? `（${h.breach_dates.join(', ')}）`
                                          : ''
                                      }`
                                    : `${h.type}`}
                              </div>
                            ))}
                          </div>
                        </div>
                      ) : null}
                      {bollStateString && (
                        <div>
                          <b style={{ color: '#cbd5e1' }}>
                            {bollChartSource === 'preview'
                              ? '试跑窗口 zone'
                              : `近 60 ${CHART_PERIOD_LABEL[chartPeriod]} zone`}
                          </b>
                          <div className="boll-zone-string" title={expandZoneString(bollStateString)}>
                            {bollStateString}
                          </div>
                          <p style={{ margin: '0.2rem 0 0', fontSize: '0.7rem', color: '#64748b' }}>{ZONE_LEGEND}</p>
                        </div>
                      )}
                      {chartPeriod !== 'daily' &&
                      selectedBollMatch?.edge_hits &&
                      selectedBollMatch.edge_hits.length > 0 ? (
                        <p style={{ margin: '0.35rem 0 0', fontSize: '0.72rem', color: '#64748b' }}>
                          边命中仅日线可用
                        </p>
                      ) : null}
                    </div>
                  </>
                )}
              </div>
            </div>

            {/* 编排管理：全局尺子 + CRUD */}
            <div className="data-card" style={{ padding: '1rem' }}>
              <div style={{ marginBottom: '0.8rem', display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '0.75rem', flexWrap: 'wrap' }}>
                <h2 className="panel-title" style={{ margin: 0 }}>编排管理（自定义）</h2>
                <button className="btn-primary" onClick={openNewBollForm}>
                  <Sparkles size={14} /> 新建编排
                </button>
              </div>

              <div className="table-wrapper" style={{ maxHeight: '480px', overflow: 'auto', marginBottom: '1rem' }}>
                <table className="scan-table">
                  <thead>
                    <tr>
                      <th style={{ width: 88, padding: '0.8rem 0.5rem' }}>顺序</th>
                      <th>id</th>
                      <th>名称</th>
                      <th style={{ whiteSpace: 'nowrap' }}>
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                          启用
                          <label
                            title={
                              bollManageOnlyEnabled
                                ? `仅已启用（显示 ${bollPatternsForManage.length}/${bollPatterns.length}，筛选中不可调序）`
                                : `仅已启用（显示 ${bollPatternsForManage.length}/${bollPatterns.length}）`
                            }
                            style={{
                              display: 'inline-flex',
                              alignItems: 'center',
                              gap: 3,
                              fontSize: '0.72rem',
                              fontWeight: 500,
                              color: 'var(--color-text-muted)',
                              cursor: 'pointer',
                              userSelect: 'none',
                            }}
                            onClick={e => e.stopPropagation()}
                          >
                            <input
                              type="checkbox"
                              checked={bollManageOnlyEnabled}
                              onChange={e => {
                                const on = e.target.checked;
                                setBollManageOnlyEnabled(on);
                                localStorage.setItem('boll_manage_only_enabled', on ? '1' : '0');
                              }}
                            />
                            仅已启用
                          </label>
                        </span>
                      </th>
                      <th>尺子</th>
                      <th>regex / 走势</th>
                      <th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {bollPatternsForManage.map((p, idx) => (
                      <tr
                        key={p.id}
                        onDragOver={(e) => { e.preventDefault(); }}
                        onDrop={() => handleBollPatternDrop(p.id)}
                        style={{
                          opacity: bollDragId === p.id ? 0.55 : 1,
                        }}
                      >
                        <td style={{ padding: '0.5rem', verticalAlign: 'middle' }}>
                          <div
                            style={{
                              display: 'inline-flex',
                              alignItems: 'center',
                              gap: 2,
                            }}
                          >
                            <span
                              draggable={!bollReorderLocked}
                              title={bollManageOnlyEnabled ? '显示全部后可调整顺序' : '拖拽调整顺序'}
                              onDragStart={(e) => {
                                if (bollReorderLocked) {
                                  e.preventDefault();
                                  return;
                                }
                                e.dataTransfer.effectAllowed = 'move';
                                e.dataTransfer.setData('text/plain', p.id);
                                setBollDragId(p.id);
                              }}
                              onDragEnd={() => setBollDragId(null)}
                              style={{
                                display: 'inline-flex',
                                alignItems: 'center',
                                justifyContent: 'center',
                                width: 22,
                                height: 28,
                                color: 'var(--color-text-muted)',
                                cursor: bollReorderLocked ? 'default' : 'grab',
                                borderRadius: 4,
                                opacity: bollManageOnlyEnabled ? 0.4 : 1,
                              }}
                            >
                              <GripVertical size={14} />
                            </span>
                            <button
                              type="button"
                              title={bollManageOnlyEnabled ? '显示全部后可调整顺序' : '上移'}
                              disabled={bollReorderLocked || idx === 0}
                              onClick={() => moveBollPattern(p.id, -1)}
                              style={{
                                display: 'inline-flex',
                                alignItems: 'center',
                                justifyContent: 'center',
                                width: 22,
                                height: 22,
                                padding: 0,
                                margin: 0,
                                color: 'var(--color-text-muted)',
                                background: 'transparent',
                                border: '1px solid var(--border-color)',
                                borderRadius: 4,
                                cursor: bollReorderLocked || idx === 0 ? 'not-allowed' : 'pointer',
                                opacity: bollManageOnlyEnabled || idx === 0 ? 0.35 : 1,
                              }}
                            >
                              <ChevronUp size={12} />
                            </button>
                            <button
                              type="button"
                              title={bollManageOnlyEnabled ? '显示全部后可调整顺序' : '下移'}
                              disabled={bollReorderLocked || idx === bollPatternsForManage.length - 1}
                              onClick={() => moveBollPattern(p.id, 1)}
                              style={{
                                display: 'inline-flex',
                                alignItems: 'center',
                                justifyContent: 'center',
                                width: 22,
                                height: 22,
                                padding: 0,
                                margin: 0,
                                color: 'var(--color-text-muted)',
                                background: 'transparent',
                                border: '1px solid var(--border-color)',
                                borderRadius: 4,
                                cursor: bollReorderLocked || idx === bollPatternsForManage.length - 1 ? 'not-allowed' : 'pointer',
                                opacity: bollManageOnlyEnabled || idx === bollPatternsForManage.length - 1 ? 0.35 : 1,
                              }}
                            >
                              <ChevronDown size={12} />
                            </button>
                          </div>
                        </td>
                        <td style={{ fontFamily: 'monospace', fontSize: '0.75rem' }}>{p.id}</td>
                        <td>
                          {p.name}
                          <span style={{ marginLeft: 6, color: '#94a3b8', fontSize: '0.68rem' }}>
                            {CHART_PERIOD_LABEL[(p.period as ChartPeriod) || 'daily']}
                          </span>
                        </td>
                        <td>
                          <input
                            type="checkbox"
                            checked={p.enabled}
                            onChange={e => { void handleToggleBollEnabled(p, e.target.checked); }}
                          />
                        </td>
                        <td style={{ fontSize: '0.7rem', color: 'var(--color-text-muted)', whiteSpace: 'nowrap' }}>
                          {(() => {
                            // denoise 只在"覆盖值与全局不同"时才值得显示，否则 ·d0 会让人误以为有差异
                            const denoiseOverridden =
                              p.denoise_min_len != null && p.denoise_min_len !== bollGlobalDenoise;
                            const denoiseTag = denoiseOverridden ? (
                              <span title="本编排单独定义 denoise_min_len" style={{ marginLeft: 4 }}>
                                ·d{p.denoise_min_len}
                              </span>
                            ) : null;
                            if (p.zone_thresholds == null) {
                              return (
                                <span title={denoiseOverridden ? '分区沿用全局，仅 denoise 单独覆盖' : '沿用全局尺子'}>
                                  全局{denoiseTag}
                                </span>
                              );
                            }
                            const zb = parseZoneBounds(p.zone_thresholds);
                            const sameAsGlobal = sameZoneBounds(zb, bollSavedGlobalBounds);
                            return (
                              <div>
                                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                                  <span
                                    style={{ fontFamily: 'monospace' }}
                                    title={
                                      sameAsGlobal
                                        ? '自定义但与全局相同，可不开覆盖'
                                        : `自定义值，与当前全局 ${formatZoneBound(bollSavedGlobalBounds.m)}/${formatZoneBound(bollSavedGlobalBounds.h)}/${formatZoneBound(bollSavedGlobalBounds.u)} 不同`
                                    }
                                  >
                                    自定义 {formatZoneBound(zb.m)}/{formatZoneBound(zb.h)}/{formatZoneBound(zb.u)}
                                    {!sameAsGlobal && (
                                      <span
                                        style={{
                                          display: 'inline-block',
                                          width: 6,
                                          height: 6,
                                          borderRadius: '50%',
                                          background: '#f59e0b',
                                          marginLeft: 4,
                                          verticalAlign: 'middle',
                                        }}
                                      />
                                    )}
                                    {denoiseTag}
                                  </span>
                                  {sameAsGlobal && (
                                    <button
                                      type="button"
                                      className="ruler-clear-btn"
                                      title="值与全局完全一致，可直接改为沿用全局（后续全局变更会自动跟随）"
                                      onClick={e => {
                                        e.stopPropagation();
                                        void handleClearBollZoneOverride(p);
                                      }}
                                    >
                                      恢复为继承
                                    </button>
                                  )}
                                </span>
                              </div>
                            );
                          })()}
                        </td>
                        <td style={{ fontSize: '0.7rem', maxWidth: 260 }}>
                          <div style={{ fontFamily: 'monospace', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {p.regex}
                          </div>
                          {(() => {
                            const d = describeBollRegex(p.regex || '');
                            return (
                              <div
                                style={{
                                  marginTop: '0.2rem',
                                  color: bollRegexDescribeColor(d.kind),
                                  lineHeight: 1.35,
                                  display: '-webkit-box',
                                  WebkitLineClamp: 2,
                                  WebkitBoxOrient: 'vertical',
                                  overflow: 'hidden',
                                }}
                                title={d.text}
                              >
                                {d.text}
                              </div>
                            );
                          })()}
                        </td>
                        <td>
                          <button
                            className="btn-primary"
                            style={{ padding: '0.2rem 0.5rem', fontSize: '0.72rem' }}
                            onClick={() => openEditBollForm(p)}
                          >
                            编辑
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div
                className="boll-manage-grid"
                style={{
                  display: 'grid',
                  gridTemplateColumns: bollShowManage
                    ? 'repeat(2, minmax(300px, 1fr))'
                    : 'minmax(300px, 440px)',
                  gap: '1.25rem',
                  marginBottom: '1rem',
                  alignItems: 'start',
                }}
              >
                <div>
                  <h3 style={{ fontSize: '0.85rem', marginBottom: '0.5rem', color: 'var(--color-text-main)' }}>全局尺子</h3>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '0.6rem', flexWrap: 'wrap' }}>
                    <button
                      type="button"
                      className="ruler-entry-btn"
                      disabled={bollRulerLocked}
                      title={bollRulerLocked ? '正在编辑编排，全局尺子已锁定，关闭编辑面板后可修改' : '打开分区尺子'}
                      onClick={() => setRulerDrawerOpen(true)}
                    >
                      <Ruler size={14} /> 打开分区尺子
                    </button>
                    <span style={{ fontSize: '0.72rem', color: 'var(--color-text-muted)', fontFamily: 'monospace' }}>
                      L&lt;{formatZoneBound(bollSavedGlobalBounds.m)} · M {formatZoneBound(bollSavedGlobalBounds.m)}–{formatZoneBound(bollSavedGlobalBounds.h)}
                      {' '}· H {formatZoneBound(bollSavedGlobalBounds.h)}–{formatZoneBound(bollSavedGlobalBounds.u)}
                      {' '}· U&gt;{formatZoneBound(bollSavedGlobalBounds.u)} · denoise={bollSettings?.denoise_min_len ?? 0}
                      {bollGlobalDirty && (
                        <span style={{ color: '#fbbf24' }} title="抽屉里有改动还没保存，库里的值仍是左边这份">
                          {' · 未保存'}
                        </span>
                      )}
                    </span>
                  </div>
                  <p style={{ fontSize: '0.68rem', color: 'var(--color-text-muted)', margin: '0.4rem 0 0', lineHeight: 1.5 }}>
                    控件已移入右侧抽屉（顶栏「更多」→ 分区尺子），这里只显示库中已生效的值。
                    {bollEditId ? ' 正在编辑编排，全局尺子已锁定。' : ''}
                    {bollGlobalDirty ? ' 抽屉里有未保存的改动。' : ''}
                  </p>
                </div>

                {bollShowManage && (
                  <div style={{ minWidth: 0 }}>
                    <h3 style={{ fontSize: '0.85rem', marginBottom: '0.5rem' }}>
                      {bollEditId ? '编辑编排' : '新建编排'}
                    </h3>
                    {bollEditId && (
                      <div className="form-group">
                        <label>id（系统生成，不可改）</label>
                        <input value={bollEditId} disabled style={{ fontFamily: 'monospace', opacity: 0.75 }} />
                      </div>
                    )}
                    <div className="form-group">
                      <label>名称</label>
                      <input value={bollForm.name} onChange={e => setBollForm(f => ({ ...f, name: e.target.value }))} placeholder="如 中轨突破回落横盘" />
                    </div>
                    <div className="form-group">
                      <label>周期（创建后不可改）</label>
                      <select
                        value={bollForm.period}
                        disabled={!!bollEditId}
                        onChange={e => {
                          const period = e.target.value as ChartPeriod;
                          setBollForm(f => ({
                            ...f,
                            period,
                            edges: period === 'daily' ? f.edges : [],
                          }));
                        }}
                      >
                        <option value="daily">日线</option>
                        <option value="weekly">周线</option>
                        <option value="monthly">月线</option>
                      </select>
                    </div>
                    <div className="form-group">
                      <label>regex（例 L+M{'{3,}'}H*U+H*M{'{3,}'}）</label>
                      <input value={bollForm.regex} onChange={e => setBollForm(f => ({ ...f, regex: e.target.value }))} style={{ fontFamily: 'monospace' }} />
                      {(() => {
                        const d = describeBollRegex(bollForm.regex);
                        return (
                          <p style={{ fontSize: '0.72rem', color: bollRegexDescribeColor(d.kind), margin: '0.4rem 0 0', lineHeight: 1.5 }}>
                            <b style={{ color: 'var(--color-text-main)' }}>走势说明：</b>{d.text}
                          </p>
                        );
                      })()}
                    </div>
                    <div className="form-group">
                      <label>min_total_days（最少 Bar 数）</label>
                      <IntStepper
                        min={0}
                        value={bollForm.min_total_days}
                        onChange={n => setBollForm(f => ({ ...f, min_total_days: n }))}
                        title="命中最短总天数"
                      />
                    </div>
                    {bollForm.period === 'daily' ? (
                    <div className="form-group">
                      <label>转移边条件（可选，仅日线）</label>
                      <p style={{ fontSize: '0.7rem', color: 'var(--color-text-muted)', margin: '0 0 0.45rem', lineHeight: 1.45 }}>
                        硬过滤：命中区间内须出现相邻 from→to，且 Arrival 日满足 when。v1 仅 limit_up；from/to 在 regex 里须为相邻阶段（中间不能夹其它 zone，例如 L 与 M 之间不能有 H*）。
                      </p>
                      {bollForm.edges.map((edge, idx) => (
                        <div
                          key={idx}
                          style={{
                            display: 'flex',
                            flexWrap: 'wrap',
                            gap: '0.35rem',
                            alignItems: 'center',
                            marginBottom: '0.35rem',
                          }}
                        >
                          <select
                            value={edge.from}
                            onChange={e => {
                              const from = e.target.value;
                              setBollForm(f => {
                                const edges = f.edges.slice();
                                edges[idx] = { ...edges[idx], from };
                                return { ...f, edges };
                              });
                            }}
                            style={{ width: '3.6rem' }}
                          >
                            {['L', 'M', 'H', 'U'].map(z => (
                              <option key={z} value={z}>{z}</option>
                            ))}
                          </select>
                          <span style={{ color: 'var(--color-text-muted)', fontSize: '0.75rem' }}>→</span>
                          <select
                            value={edge.to}
                            onChange={e => {
                              const to = e.target.value;
                              setBollForm(f => {
                                const edges = f.edges.slice();
                                edges[idx] = { ...edges[idx], to };
                                return { ...f, edges };
                              });
                            }}
                            style={{ width: '3.6rem' }}
                          >
                            {['L', 'M', 'H', 'U'].map(z => (
                              <option key={z} value={z}>{z}</option>
                            ))}
                          </select>
                          <select
                            value={edge.when}
                            onChange={e => {
                              const when = e.target.value;
                              setBollForm(f => {
                                const edges = f.edges.slice();
                                edges[idx] = { ...edges[idx], when };
                                return { ...f, edges };
                              });
                            }}
                            style={{ minWidth: '6.5rem' }}
                          >
                            <option value="limit_up">limit_up</option>
                          </select>
                          <button
                            type="button"
                            className="btn-secondary"
                            style={{ padding: '0.15rem 0.45rem', fontSize: '0.72rem' }}
                            onClick={() => setBollForm(f => ({
                              ...f,
                              edges: f.edges.filter((_, i) => i !== idx),
                            }))}
                          >
                            删除
                          </button>
                        </div>
                      ))}
                      <button
                        type="button"
                        className="btn-secondary"
                        style={{ padding: '0.2rem 0.55rem', fontSize: '0.75rem' }}
                        onClick={() => setBollForm(f => ({
                          ...f,
                          edges: [...f.edges, { from: 'L', to: 'M', when: 'limit_up' }],
                        }))}
                      >
                        + 添加边条件
                      </button>
                    </div>
                    ) : (
                      <p style={{ fontSize: '0.72rem', color: '#64748b', marginBottom: '0.6rem' }}>
                        周/月编排不支持边条件（ADR 0006）
                      </p>
                    )}
                    <div className="form-group">
                      <label>指标条件（可选，KDJ）</label>
                      <p style={{ fontSize: '0.7rem', color: 'var(--color-text-muted)', margin: '0 0 0.45rem', lineHeight: 1.45 }}>
                        硬过滤：与 zone 正则（及边条件）AND。作用在整段命中区间；参数固定 (9,3,3)。日/周/月均可。
                      </p>
                      <label style={{ display: 'flex', alignItems: 'center', gap: '0.4rem', fontSize: '0.8rem', marginBottom: '0.35rem' }}>
                        <input
                          type="checkbox"
                          checked={bollForm.indicators.some(i => i.type === 'kdj_golden_cross')}
                          onChange={e => {
                            const on = e.target.checked;
                            setBollForm(f => {
                              const rest = f.indicators.filter(i => i.type !== 'kdj_golden_cross');
                              return {
                                ...f,
                                indicators: on
                                  ? [...rest, { type: 'kdj_golden_cross' }]
                                  : rest,
                              };
                            });
                          }}
                        />
                        区间内出现 KDJ 金叉（K 上穿 D）
                      </label>
                      <label style={{ display: 'flex', alignItems: 'center', gap: '0.4rem', fontSize: '0.8rem', marginBottom: '0.35rem' }}>
                        <input
                          type="checkbox"
                          checked={bollForm.indicators.some(i => i.type === 'j_above_kd')}
                          onChange={e => {
                            const on = e.target.checked;
                            setBollForm(f => {
                              const rest = f.indicators.filter(i => i.type !== 'j_above_kd');
                              if (!on) return { ...f, indicators: rest };
                              const prev = f.indicators.find(i => i.type === 'j_above_kd');
                              return {
                                ...f,
                                indicators: [
                                  ...rest,
                                  {
                                    type: 'j_above_kd',
                                    max_breach_bars: prev?.max_breach_bars ?? 1,
                                  },
                                ],
                              };
                            });
                          }}
                        />
                        区间内 J ≥ K 且 J ≥ D（允许少量违约）
                      </label>
                      {bollForm.indicators.some(i => i.type === 'j_above_kd') ? (
                        <div style={{ display: 'flex', alignItems: 'center', gap: '0.4rem', marginLeft: '1.4rem', marginBottom: '0.35rem' }}>
                          <span style={{ fontSize: '0.75rem', color: 'var(--color-text-muted)' }}>max_breach_bars</span>
                          <IntStepper
                            min={0}
                            value={
                              bollForm.indicators.find(i => i.type === 'j_above_kd')?.max_breach_bars ?? 1
                            }
                            onChange={n => setBollForm(f => ({
                              ...f,
                              indicators: f.indicators.map(ind =>
                                ind.type === 'j_above_kd'
                                  ? { ...ind, max_breach_bars: n }
                                  : ind,
                              ),
                            }))}
                            title="最多允许违约根数"
                          />
                        </div>
                      ) : null}
                    </div>
                    <label style={{ display: 'flex', alignItems: 'center', gap: '0.4rem', fontSize: '0.8rem', marginBottom: '0.6rem' }}>
                      <input type="checkbox" checked={bollForm.enabled} onChange={e => setBollForm(f => ({ ...f, enabled: e.target.checked }))} />
                      启用（参与扫描）
                    </label>

                    <div
                      style={{
                        fontSize: '0.72rem',
                        color: 'var(--color-text-muted)',
                        borderTop: '1px solid var(--border-color)',
                        paddingTop: '0.6rem',
                        marginBottom: '0.5rem',
                      }}
                    >
                      尺子覆盖（可选）：不勾选则沿用全局尺子
                    </div>
                    {(() => {
                      const gm = formatZoneBound(bollSavedGlobalBounds.m);
                      const gh = formatZoneBound(bollSavedGlobalBounds.h);
                      const gu = formatZoneBound(bollSavedGlobalBounds.u);
                      const om = formatZoneBound(bollForm.bounds.m);
                      const oh = formatZoneBound(bollForm.bounds.h);
                      const ou = formatZoneBound(bollForm.bounds.u);
                      const sameAsGlobal =
                        Math.abs(bollForm.bounds.m - bollSavedGlobalBounds.m) < 1e-9 &&
                        Math.abs(bollForm.bounds.h - bollSavedGlobalBounds.h) < 1e-9 &&
                        Math.abs(bollForm.bounds.u - bollSavedGlobalBounds.u) < 1e-9;
                      return (
                        <div className="ruler-inherit">
                          <div className="ruler-inherit__status">
                            当前使用：
                            {bollForm.override_zone ? (
                              <>
                                <span className="ruler-inherit__badge ruler-inherit__badge--own">本编排</span>
                                <span className="ruler-inherit__values">
                                  L&lt;{om} · M {om}–{oh} · H {oh}–{ou} · U&gt;{ou}
                                </span>
                              </>
                            ) : (
                              <>
                                <span className="ruler-inherit__badge">全局</span>
                                <span className="ruler-inherit__values">
                                  L&lt;{gm} · M {gm}–{gh} · H {gh}–{gu} · U&gt;{gu}
                                </span>
                              </>
                            )}
                          </div>
                          <label style={{ display: 'flex', alignItems: 'center', gap: '0.4rem', fontSize: '0.8rem', marginBottom: '0.4rem' }}>
                            <input
                              type="checkbox"
                              checked={bollForm.override_zone}
                              onChange={e => {
                                const checked = e.target.checked;
                                if (checked) {
                                  // 关闭期间保留的已填值优先；没有则以全局当前值为起点
                                  const seed = bollZoneDraft ?? { ...bollSavedGlobalBounds };
                                  setBollForm(f => ({ ...f, override_zone: true, bounds: seed }));
                                } else {
                                  setBollZoneDraft(bollForm.bounds);
                                  setBollForm(f => ({ ...f, override_zone: false }));
                                  setBollFormBoundsInvalid(false);
                                }
                              }}
                            />
                            单独定义分区阈值（覆盖全局）
                          </label>
                          {bollForm.override_zone && (
                            <div className="ruler-inherit__actions">
                              <button
                                type="button"
                                className="ruler-inherit__btn"
                                onClick={() => setBollForm(f => ({ ...f, bounds: { ...bollSavedGlobalBounds } }))}
                              >
                                复制全局值
                              </button>
                              <button
                                type="button"
                                className="ruler-inherit__btn"
                                onClick={() => {
                                  setBollZoneDraft(bollForm.bounds);
                                  setBollForm(f => ({ ...f, override_zone: false }));
                                  setBollFormBoundsInvalid(false);
                                }}
                              >
                                恢复为沿用全局
                              </button>
                              {sameAsGlobal && (
                                <span className="ruler-inherit__hint">与全局相同，可不开覆盖</span>
                              )}
                            </div>
                          )}
                          {bollForm.override_zone && (
                            <ZoneRuler
                              bounds={bollForm.bounds}
                              showInvalid={bollFormBoundsInvalid}
                              onChange={next => {
                                setBollForm(f => ({ ...f, bounds: next }));
                                if (bollFormBoundsInvalid && isZoneBoundsOrdered(next)) {
                                  setBollFormBoundsInvalid(false);
                                }
                              }}
                            />
                          )}
                        </div>
                      );
                    })()}
                    <label style={{ display: 'flex', alignItems: 'center', gap: '0.4rem', fontSize: '0.8rem', marginBottom: '0.45rem' }}>
                      <input
                        type="checkbox"
                        checked={bollForm.override_denoise}
                        onChange={e => setBollForm(f => ({
                          ...f,
                          override_denoise: e.target.checked,
                          denoise: e.target.checked ? f.denoise : bollGlobalDenoise,
                        }))}
                      />
                      单独定义 denoise_min_len（最短持续天数去抖）
                    </label>
                    {bollForm.override_denoise ? (
                      <div className="form-group">
                        <label>本编排 denoise_min_len（0=关闭）</label>
                        <IntStepper
                          min={0}
                          value={bollForm.denoise}
                          onChange={n => setBollForm(f => ({ ...f, denoise: n }))}
                          title="本编排去抖最短持续天数"
                        />
                        <p style={{ fontSize: '0.7rem', color: 'var(--color-text-muted)', margin: '0.35rem 0 0', lineHeight: 1.5 }}>
                          仅本编排生效：短于该天数的 zone 段并入相邻段后再匹配；0=不去抖。
                        </p>
                      </div>
                    ) : (
                      <p style={{ fontSize: '0.7rem', color: 'var(--color-text-muted)', margin: '0 0 0.6rem' }}>
                        当前沿用全局 denoise={bollGlobalDenoise}（0=关闭去抖）
                      </p>
                    )}

                    <div
                      style={{
                        borderTop: '1px solid var(--border-color)',
                        paddingTop: '0.7rem',
                        marginTop: '0.35rem',
                        marginBottom: '0.55rem',
                      }}
                    >
                      <h4 style={{ fontSize: '0.8rem', margin: '0 0 0.5rem', color: 'var(--color-text-main)' }}>
                        试跑（不落库）
                      </h4>
                      {!bollForm.enabled && (
                        <p style={{ fontSize: '0.7rem', color: '#f59e0b', margin: '0 0 0.45rem', lineHeight: 1.45 }}>
                          当前未启用：可试跑，但正式扫描不会跑它。
                        </p>
                      )}
                      <div className="form-group stock-view-search" ref={bollTrySearchWrapRef}>
                        <label>搜索股票（名称 / 代码 / 拼音首字母）</label>
                        <div className="stock-search-input-wrap">
                          <Search size={14} className="stock-search-icon" />
                          <input
                            type="text"
                            value={bollTryCode}
                            placeholder="如 茅台、600519、sydq"
                            onChange={(e) => {
                              setBollTryCode(e.target.value);
                              setBollTrySelected(null);
                              setBollTrySearchOpen(true);
                            }}
                            onFocus={() => {
                              if (bollTrySearchItems.length > 0) setBollTrySearchOpen(true);
                            }}
                            autoComplete="off"
                            style={{ fontFamily: 'monospace' }}
                          />
                          {bollTrySearchLoading && <span className="stock-search-hint">搜索中…</span>}
                        </div>
                        {bollTrySearchOpen && bollTrySearchItems.length > 0 && (
                          <ul className="stock-search-dropdown">
                            {bollTrySearchItems.map((item) => (
                              <li key={item.code}>
                                <button
                                  type="button"
                                  onClick={() => handleSelectBollTryStock(item)}
                                >
                                  <span className="stock-search-code">{item.code.toUpperCase()}</span>
                                  <span className="stock-search-name">{item.name}</span>
                                  {item.board ? (
                                    <span className="stock-search-board">{item.board}</span>
                                  ) : null}
                                </button>
                              </li>
                            ))}
                          </ul>
                        )}
                        {bollTrySearchOpen &&
                          !bollTrySearchLoading &&
                          bollTryCode.trim().length > 0 &&
                          bollTrySearchItems.length === 0 &&
                          !(
                            bollTrySelected &&
                            bollTryCode.trim() ===
                              `${bollTrySelected.code.toUpperCase()} ${bollTrySelected.name || ''}`.trim()
                          ) && (
                            <div className="stock-search-empty">无匹配股票</div>
                          )}
                      </div>
                      <div className="form-group">
                        <label>as_of（截止日）</label>
                        <DatePickerField
                          value={bollTryAsOf}
                          onChange={setBollTryAsOf}
                          title="选择截止日"
                        />
                        <p style={{ fontSize: '0.7rem', color: 'var(--color-text-muted)', margin: '0.35rem 0 0', lineHeight: 1.5 }}>
                          截止日：假装这一天是「今天」。系统只使用该日及之前的行情，回看 window_days（左侧扫描窗口）根交易日做匹配。留空则用库里最新交易日。
                        </p>
                      </div>
                      {bollTryMessage && (
                        <p style={{ fontSize: '0.75rem', color: 'var(--color-text-muted)', margin: '0.35rem 0 0.2rem' }}>
                          {bollTryMessage} · 窗口 {bollWindowDays} 日
                        </p>
                      )}
                      {bollTryHits.length > 0 && (
                        <div className="table-wrapper" style={{ maxHeight: '140px', overflow: 'auto', marginTop: '0.35rem' }}>
                          <table className="scan-table">
                            <thead>
                              <tr>
                                <th>区间</th>
                                <th>分</th>
                                <th>状态串</th>
                              </tr>
                            </thead>
                            <tbody>
                              {bollTryHits.map(m => (
                                <tr
                                  key={m.id}
                                  className={
                                    bollChartSource === 'preview' && selectedBollMatch?.id === m.id
                                      ? 'active-row'
                                      : ''
                                  }
                                  onClick={() => {
                                    void applyBollPreviewMatch(m, bollTryStateString, bollTryAsOf || m.end_date);
                                  }}
                                  style={{ cursor: 'pointer' }}
                                >
                                  <td style={{ fontSize: '0.7rem', fontFamily: 'monospace' }}>
                                    {m.start_date}<br />~ {m.end_date}
                                  </td>
                                  <td>
                                    <span className="score-badge">
                                      {m.score != null ? m.score.toFixed(1) : '—'}
                                    </span>
                                  </td>
                                  <td style={{ fontSize: '0.68rem', fontFamily: 'monospace', maxWidth: 120, overflow: 'hidden', textOverflow: 'ellipsis' }}>
                                    {m.matched_states}
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      )}
                    </div>

                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem', alignItems: 'center', marginTop: '0.15rem' }}>
                      <button
                        className="btn-primary"
                        onClick={() => { void handleBollTryRun(); }}
                        disabled={bollTryRunning}
                        style={{ padding: '0.45rem 0.9rem', fontSize: '0.82rem' }}
                      >
                        {bollTryRunning ? '试跑中…' : '试跑'}
                      </button>
                      <button
                        className="btn-primary"
                        onClick={handleSaveBollPattern}
                        style={{ padding: '0.45rem 0.9rem', fontSize: '0.82rem' }}
                      >
                        保存
                      </button>
                      <button
                        className="btn-primary"
                        style={{
                          padding: '0.45rem 0.9rem',
                          fontSize: '0.82rem',
                          background: 'transparent',
                          border: '1px solid var(--border-color)',
                          boxShadow: 'none',
                        }}
                        onClick={() => setBollShowManage(false)}
                      >
                        取消
                      </button>
                    </div>
                  </div>
                )}
              </div>

            </div>
            </div>
          )}

          {/* ==================== 2c. 个股走势 Tab ==================== */}
          {activeTab === 'stock_view' && (
            <div className="data-card stock-view-panel" style={{ padding: '1rem', width: '100%' }}>
              <h2 className="panel-title" style={{ marginBottom: '0.9rem' }}>个股走势</h2>
              <div className="stock-view-toolbar">
                <div className="form-group stock-view-search" ref={stockSearchWrapRef}>
                  <label>搜索股票（名称 / 代码 / 拼音首字母）</label>
                  <div className="stock-search-input-wrap">
                    <Search size={14} className="stock-search-icon" />
                    <input
                      type="text"
                      value={stockSearchQuery}
                      placeholder="如 茅台、600519、sydq"
                      onChange={(e) => {
                        setStockSearchQuery(e.target.value);
                        setStockSearchOpen(true);
                        setStockSearchHighlightIndex(0);
                      }}
                      onFocus={() => {
                        if (stockSearchItems.length > 0) setStockSearchOpen(true);
                      }}
                      onKeyDown={handleStockSearchKeyDown}
                      autoComplete="off"
                    />
                    {stockSearchLoading && <span className="stock-search-hint">搜索中…</span>}
                  </div>
                  {stockSearchOpen && stockSearchItems.length > 0 && (
                    <ul className="stock-search-dropdown" role="listbox">
                      {stockSearchItems.map((item, index) => (
                        <li key={item.code} role="option" aria-selected={index === stockSearchHighlightIndex}>
                          <button
                            type="button"
                            className={
                              index === stockSearchHighlightIndex
                                ? 'stock-search-item-active'
                                : undefined
                            }
                            onMouseEnter={() => setStockSearchHighlightIndex(index)}
                            onClick={() => handleSelectStockView(item)}
                          >
                            <span className="stock-search-code">{item.code.toUpperCase()}</span>
                            <span className="stock-search-name">{item.name}</span>
                            {item.board ? (
                              <span className="stock-search-board">{item.board}</span>
                            ) : null}
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                  {stockSearchOpen &&
                    !stockSearchLoading &&
                    stockSearchQuery.trim().length > 0 &&
                    stockSearchItems.length === 0 &&
                    !(
                      selectedStockView &&
                      stockSearchQuery.trim() ===
                        `${selectedStockView.code.toUpperCase()} ${selectedStockView.name || ''}`.trim()
                    ) && (
                      <div className="stock-search-empty">无匹配股票</div>
                    )}
                </div>
                <div className="form-group">
                  <label>截止日</label>
                  <DatePickerField
                    value={stockViewEndDate}
                    onChange={setStockViewEndDate}
                    disabled={!selectedStockView}
                    title="选择截止日"
                  />
                </div>
                <div className="form-group">
                  <label>周期</label>
                  {renderChartPeriodSwitcher(!selectedStockView)}
                </div>
                <div className="form-group">
                  <label>回看根数（{CHART_PERIOD_LABEL[chartPeriod]}K）</label>
                  {renderLookbackStepper(!selectedStockView)}
                </div>
              </div>

              {!selectedStockView ? (
                <div className="empty-wrapper" style={{ padding: '2.5rem 0' }}>
                  <Info size={28} color="#94a3b8" />
                  <p>输入名称、代码或拼音首字母搜索股票，查看日/周/月 K + 布林走势。</p>
                </div>
              ) : (
                <>
                  <div style={{ marginBottom: '0.45rem' }}>
                    <div
                      style={{
                        fontSize: '0.85rem',
                        fontWeight: 600,
                        color: '#f1f5f9',
                        lineHeight: 1.3,
                        display: 'flex',
                        alignItems: 'center',
                        gap: '0.5rem',
                        flexWrap: 'wrap',
                      }}
                    >
                      <span>
                        {selectedStockView.code.toUpperCase()} {selectedStockView.name || ''}
                      </span>
                      <button
                        type="button"
                        className={`boll-fav-action-btn${stockViewFavorited ? ' is-on' : ''}`}
                        disabled={stockViewFavoriteBusy}
                        title={stockViewFavorited ? '取消收藏并同步通达信 PSE收藏' : '收藏并推送到通达信 PSE收藏'}
                        onClick={() => { void handleToggleStockViewFavorite(); }}
                      >
                        <Star
                          size={13}
                          fill={stockViewFavorited ? '#fbbf24' : 'none'}
                          color={stockViewFavorited ? '#fbbf24' : 'currentColor'}
                        />
                        {stockViewFavorited ? '已收藏' : '收藏'}
                      </button>
                      {stockViewLoading ? (
                        <span style={{ fontSize: '0.72rem', color: '#94a3b8', fontWeight: 400 }}>
                          刷新中…
                        </span>
                      ) : null}
                    </div>
                    <div style={{ fontSize: '0.72rem', color: '#94a3b8', marginTop: '0.15rem' }}>
                      截止 {stockViewEndDate || '—'} · {CHART_PERIOD_LABEL[chartPeriod]}K · 回看 {stockViewLookback} 根 · BOLL(20,2)
                    </div>
                  </div>
                  {stockViewLoading && stockViewBars.length === 0 ? (
                    <div className="loading-wrapper" style={{ padding: '2rem 0' }}>
                      <div className="spinner" />
                    </div>
                  ) : stockViewBars.length === 0 ? (
                    <div className="empty-wrapper" style={{ padding: '2rem 0' }}>
                      <AlertTriangle size={24} color="#f59e0b" />
                      <p>暂无行情数据，请换截止日或确认该股已同步。</p>
                    </div>
                  ) : (
                    <>
                      <ReactECharts
                        ref={stockViewChartRef}
                        key={`stock-view-${chartPeriod}`}
                        option={getStockViewChartOption()}
                        style={{ height: '640px', width: '100%' }}
                        notMerge
                        opts={{ renderer: 'canvas' }}
                        onEvents={stockViewSubpanePointerEvents}
                      />
                      <div style={{ marginTop: '0.75rem' }}>
                        <button
                          type="button"
                          className="stock-zone-toggle"
                          onClick={() => setStockViewZoneOpen((v) => !v)}
                        >
                          {stockViewZoneOpen ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                          {stockViewZoneOpen ? '收起 zone' : '显示 zone'}
                        </button>
                        {stockViewZoneOpen && (
                          <div style={{ marginTop: '0.5rem', fontSize: '0.75rem', color: 'var(--color-text-muted)' }}>
                            <b style={{ color: '#cbd5e1' }}>
                              近 60 {CHART_PERIOD_LABEL[chartPeriod]} zone
                            </b>
                            {stockViewZoneLoading ? (
                              <div style={{ marginTop: '0.35rem' }}>加载中…</div>
                            ) : (
                              <div className="boll-zone-string">{stockViewZoneString || '—'}</div>
                            )}
                          </div>
                        )}
                      </div>
                    </>
                  )}
                </>
              )}
            </div>
          )}

          {/* ==================== 3. 形态模板自学习自更新 Tab ==================== */}
          {activeTab === 'templates' && loading && (
            <div className="data-card loading-wrapper">
              <div className="spinner"></div>
              <p>特征模板管理器正在极速抓取最新自更新的模板权重，请稍候 1~2 秒...</p>
            </div>
          )}
          {activeTab === 'templates' && !loading && renderTemplatesTab()}

          {/* ==================== 4. 系统设置与数据仓库管护 Tab ==================== */}
          {activeTab === 'settings' && !loading && renderSettingsTab()}

        </section>
      </main>

      {/* 6.9 分区尺子抽屉：任何 tab 都能打开，ESC/点遮罩关闭 */}
      <RulerDrawer
        open={rulerDrawerOpen}
        onClose={() => {
          if (bollGlobalDirty && !window.confirm('分区尺子有未保存的改动，关闭后这些改动会丢弃（库里的值不变）。确认关闭？')) {
            return;
          }
          // 关闭即丢弃草稿：抽屉里的输入框直接绑 bollGlobalBounds，不还原就会污染下次打开和预填种子
          if (bollGlobalDirty) {
            setBollGlobalBounds({ ...bollSavedGlobalBounds });
            setBollGlobalDenoise(bollSettings?.denoise_min_len ?? 0);
            setBollGlobalBoundsInvalid(false);
          }
          setRulerDrawerOpen(false);
        }}
        title="分区尺子"
        subtitle={bollRulerLocked
          ? '正在编辑编排 · 全局尺子已锁定'
          : '全局默认 · 所有未覆盖的编排共用'}
        footer={
          <div className="ruler-drawer__foot-inner">
            {bollGlobalUndo && (
              <span className="ruler-drawer__applied">
                已应用
                <button type="button" className="ruler-drawer__undo" onClick={() => { void handleUndoBollGlobal(); }}>
                  撤销
                </button>
              </span>
            )}
            <span style={{ flex: '1 1 auto' }} />
            {bollGlobalDirty && !bollRulerLocked && (
              <span className="ruler-drawer__dirty" title="改动只在输入框里，还没写进库">
                未保存
              </span>
            )}
            <button
              type="button"
              className="btn-secondary"
              disabled={bollRulerLocked}
              onClick={() => {
                if (bollRulerLocked) return;
                if (!window.confirm('把分区恢复为 0.35 / 0.65 / 0.95 并保存？')) return;
                setBollGlobalBounds({ m: 0.35, h: 0.65, u: 0.95 });
                setBollGlobalBoundsInvalid(false);
                showToast('已恢复默认值，点「保存全局尺子」落库');
              }}
            >
              恢复默认
            </button>
            <button
              type="button"
              className="btn-primary"
              disabled={bollRulerLocked}
              title={bollRulerLocked ? '正在编辑编排，先关闭编辑面板' : '保存全局尺子'}
              onClick={() => { void handleSaveBollSettings(); }}
            >
              保存全局尺子
            </button>
          </div>
        }
      >
        {bollRulerLocked && (
          <div className="ruler-drawer__locked">
            正在编辑编排 {bollEditId}，全局尺子暂时锁定。关闭右侧编辑面板后可修改。
          </div>
        )}
        <div className="form-group">
          <label>分区（拖动 3 个手柄，或直接输入分界值）</label>
          <p style={{ fontSize: '0.68rem', color: 'var(--color-text-muted)', margin: '0 0 0.45rem', lineHeight: 1.5 }}>
            轴是 %B 的 0–1；三个分界必须递增，相邻至少相差 0.01（手柄拖不动时会自动停在相邻分界外 0.01 处），
            键盘方向键微调 0.01、Shift+方向键 0.1。
          </p>
          <ZoneRuler
            bounds={bollGlobalBounds}
            showInvalid={bollGlobalBoundsInvalid}
            disabled={bollRulerLocked}
            onChange={next => {
              setBollGlobalBounds(next);
              if (bollGlobalBoundsInvalid && isZoneBoundsOrdered(next)) {
                setBollGlobalBoundsInvalid(false);
              }
            }}
          />
        </div>
        <details className="ruler-drawer__advanced" open={bollGlobalDenoise > 0 || bollRulerLocked}>
          <summary>高级 · 去抖 denoise_min_len（默认 0，多数情况不用碰）</summary>
          <div className="form-group" style={{ marginTop: '0.6rem' }}>
            <label>denoise_min_len（最短持续天数去抖，0=关闭）</label>
          <IntStepper
            min={0}
            value={bollGlobalDenoise}
            onChange={n => setBollGlobalDenoise(n)}
            title="全局去抖最短持续天数"
            disabled={bollRulerLocked}
          />
          <p style={{ fontSize: '0.7rem', color: 'var(--color-text-muted)', margin: '0.35rem 0 0', lineHeight: 1.5 }}>
            匹配正则前，把 zone 游程里短于该天数的段并入相邻段，用来抹掉单日误穿轨等噪声。
            例：设为 2 会吃掉只持续 1 天的尖刺；过大可能抹掉真实短促突破。不确定时保持 0。
          </p>
          </div>
        </details>
        {bollSettings && (
          <p style={{ fontSize: '0.7rem', color: 'var(--color-text-muted)', margin: '0.5rem 0 0' }}>
            库中当前 denoise={bollSettings.denoise_min_len}；
            全局 L&lt;{formatZoneBound(bollSavedGlobalBounds.m)} · M {formatZoneBound(bollSavedGlobalBounds.m)}–{formatZoneBound(bollSavedGlobalBounds.h)}
            {' '}· H {formatZoneBound(bollSavedGlobalBounds.h)}–{formatZoneBound(bollSavedGlobalBounds.u)} · U&gt;{formatZoneBound(bollSavedGlobalBounds.u)}
          </p>
        )}
      </RulerDrawer>
    </div>
  );
}

