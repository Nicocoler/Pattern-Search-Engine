import { useEffect, useMemo, useRef } from 'react';
import ReactECharts from 'echarts-for-react';

export interface KlineSubpaneBar {
  date: string;
  open: number | null;
  high: number | null;
  low: number | null;
  close: number | null;
  volume?: number;
  boll_mid?: number | null;
  boll_upper?: number | null;
  boll_lower?: number | null;
  pct_b?: number | null;
  dif?: number | null;
  dea?: number | null;
  macd?: number | null;
  k?: number | null;
  d?: number | null;
  j?: number | null;
}

const CHART_UP_RED = '#ef4444';
const CHART_DOWN_GREEN = '#10b981';
const WEEKDAY_CN = ['日', '一', '二', '三', '四', '五', '六'];

function formatDateWithWeekday(dateStr: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(dateStr);
  if (!m) return dateStr;
  const dt = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  if (Number.isNaN(dt.getTime())) return dateStr;
  return `${m[0]} 星期${WEEKDAY_CN[dt.getDay()]}`;
}

const fmtIndicatorNum = (v: number | null | undefined, digits = 2) =>
  v == null || Number.isNaN(Number(v)) ? 'N/A' : Number(v).toFixed(digits);

const fmtPx = (v: number | null | undefined, digits = 2) =>
  v == null || Number.isNaN(Number(v)) ? 'N/A' : `￥${Number(v).toFixed(digits)}`;

function buildMacdSubpaneTitle(bar: KlineSubpaneBar | undefined) {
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

function buildKdjSubpaneTitle(bar: KlineSubpaneBar | undefined) {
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

function periodCandleName(period: string | undefined): string {
  if (period === 'weekly') return '周K';
  if (period === 'monthly') return '月K';
  return '日K';
}

export default function KlineBollSubpaneChart({
  bars,
  period = 'daily',
  height = 520,
  highlightStart,
  highlightEnd,
}: {
  bars: KlineSubpaneBar[];
  period?: string;
  height?: number;
  highlightStart?: string;
  highlightEnd?: string;
}) {
  const chartRef = useRef<InstanceType<typeof ReactECharts> | null>(null);
  const idxRef = useRef<number | null>(null);
  const barsRef = useRef<KlineSubpaneBar[]>(bars);
  const tooltipCacheRef = useRef<{ index: number; html: string } | null>(null);

  const candleName = periodCandleName(period);

  useEffect(() => {
    barsRef.current = bars;
    idxRef.current = null;
    tooltipCacheRef.current = null;
  }, [bars]);

  const option = useMemo(() => {
    if (!bars.length) return {};

    const xAxisDates = bars.map((b) => b.date);
    const klineData = bars.map((b) => [b.open ?? 0, b.close ?? 0, b.low ?? 0, b.high ?? 0]);
    const bollMid = bars.map((b) => b.boll_mid ?? null);
    const bollUpper = bars.map((b) => b.boll_upper ?? null);
    const bollLower = bars.map((b) => b.boll_lower ?? null);
    const dif = bars.map((b) => b.dif ?? null);
    const dea = bars.map((b) => b.dea ?? null);
    const macdHist = bars.map((b) => b.macd ?? null);
    const kLine = bars.map((b) => b.k ?? null);
    const dLine = bars.map((b) => b.d ?? null);
    const jLine = bars.map((b) => b.j ?? null);

    const axisCommon = {
      type: 'category' as const,
      data: xAxisDates,
      boundaryGap: true,
      axisLine: { lineStyle: { color: 'rgba(255, 255, 255, 0.1)' } },
      axisTick: { alignWithLabel: true },
    };
    const ySplit = { lineStyle: { color: 'rgba(255, 255, 255, 0.04)', type: 'dashed' as const } };
    const lastBar = bars[bars.length - 1];
    const hasHighlight = Boolean(highlightStart && highlightEnd);

    return {
      backgroundColor: 'transparent',
      animation: false,
      title: [
        {
          id: 'subpane-macd',
          left: 56,
          top: '32.55%',
          padding: 0,
          ...buildMacdSubpaneTitle(lastBar),
        },
        {
          id: 'subpane-kdj',
          left: 56,
          top: '50.55%',
          padding: 0,
          ...buildKdjSubpaneTitle(lastBar),
        },
      ],
      axisPointer: {
        link: [{ xAxisIndex: [0, 1, 2] }],
      },
      dataZoom: [
        {
          type: 'inside',
          xAxisIndex: [0, 1, 2],
          start: Math.max(0, 100 - (120 / Math.max(xAxisDates.length, 1)) * 100),
          end: 100,
        },
      ],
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
        formatter: (params: Array<{ seriesName?: string; dataIndex?: number }>) => {
          const kParam = (params || []).find((p) => p.seriesName === candleName);
          if (!kParam || typeof kParam.dataIndex !== 'number') {
            return tooltipCacheRef.current?.html ?? '';
          }
          const idx = kParam.dataIndex;
          const b = bars[idx];
          if (!b) return tooltipCacheRef.current?.html ?? '';
          if (tooltipCacheRef.current?.index === idx) return tooltipCacheRef.current.html;

          const prev = idx > 0 ? bars[idx - 1] : null;
          const chgPct =
            prev && prev.close != null && b.close != null && prev.close > 0
              ? ((b.close - prev.close) / prev.close) * 100
              : null;
          const chgColor = chgPct == null ? '#94a3b8' : chgPct >= 0 ? CHART_UP_RED : CHART_DOWN_GREEN;
          const chgText = chgPct == null ? 'N/A' : `${chgPct >= 0 ? '+' : ''}${chgPct.toFixed(2)}%`;
          const closeColor = (b.close ?? 0) >= (b.open ?? 0) ? CHART_UP_RED : CHART_DOWN_GREEN;
          const pctB = b.pct_b == null || Number.isNaN(Number(b.pct_b)) ? 'N/A' : Number(b.pct_b).toFixed(3);

          let html = `<div style="padding:2px 6px;line-height:1.45;max-width:148px;font-size:11px;">`;
          html += `<b style="color:#94a3b8;">${formatDateWithWeekday(b.date)}</b><br/>`;
          html += `开 ${fmtPx(b.open)}<br/>`;
          html += `收 <b style="color:${closeColor};">${fmtPx(b.close)}</b><br/>`;
          html += `低 ${fmtPx(b.low)}<br/>`;
          html += `高 ${fmtPx(b.high)}<br/>`;
          html += `涨跌 <b style="color:${chgColor};font-family:monospace;">${chgText}</b><br/>`;
          html += `<div style="margin-top:4px;padding-top:4px;border-top:1px solid rgba(255,255,255,0.1);">`;
          html += `M <b style="color:#e2e8f0;font-family:monospace;">${fmtPx(b.boll_mid, 3)}</b><br/>`;
          html += `UB <b style="color:#f59e0b;font-family:monospace;">${fmtPx(b.boll_upper, 3)}</b><br/>`;
          html += `LB <b style="color:#d946ef;font-family:monospace;">${fmtPx(b.boll_lower, 3)}</b><br/>`;
          html += `%B <b style="color:#38bdf8;font-family:monospace;">${pctB}</b>`;
          html += `</div></div>`;
          tooltipCacheRef.current = { index: idx, html };
          return html;
        },
        position: (
          point: number[],
          _params: unknown,
          _dom: HTMLElement,
          _rect: unknown,
          size: { contentSize: number[]; viewSize: number[] },
        ) => {
          const mainGridBottom = size.viewSize[1] * 0.265;
          const maxX = Math.max(8, size.viewSize[0] - size.contentSize[0] - 8);
          const maxY = Math.max(8, size.viewSize[1] - size.contentSize[1] - 8);
          return [
            Math.min(Math.max(8, point[0] + 16), maxX),
            Math.min(Math.max(mainGridBottom + 4, 8), maxY),
          ];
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
        { left: 48, right: 16, top: '5%', height: '21.42%', containLabel: false },
        { left: 48, right: 16, top: '32.42%', height: '12%', containLabel: false },
        { left: 48, right: 16, top: '50.42%', bottom: '4%', containLabel: false },
      ],
      xAxis: [
        { ...axisCommon, gridIndex: 0, axisLabel: { show: false } },
        { ...axisCommon, gridIndex: 1, axisLabel: { show: false } },
        {
          ...axisCommon,
          gridIndex: 2,
          axisLabel: { color: '#94a3b8', fontSize: 9, hideOverlap: true, showMaxLabel: true },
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
          ...(hasHighlight
            ? {
                markArea: {
                  silent: true,
                  itemStyle: { color: 'rgba(56, 189, 248, 0.08)' },
                  data: [[{ xAxis: highlightStart }, { xAxis: highlightEnd }]],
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
          barWidth: 1,
          barCategoryGap: '80%',
          itemStyle: {
            color: (params: { value?: number | null }) =>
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
  }, [bars, candleName, highlightStart, highlightEnd]);

  const onEvents = useMemo(
    () => ({
      updateAxisPointer: (event: { axesInfo?: Array<{ seriesDataIndices?: Array<{ dataIndex?: number }>; value?: string }> }) => {
        const list = barsRef.current;
        if (!list.length) return;
        let found: number | null = null;
        for (const info of event?.axesInfo || []) {
          const di = info?.seriesDataIndices?.[0]?.dataIndex;
          if (typeof di === 'number' && di >= 0 && di < list.length) {
            found = di;
            break;
          }
          if (typeof info?.value === 'string') {
            const idx = list.findIndex((b) => b.date === info.value);
            if (idx >= 0) {
              found = idx;
              break;
            }
          }
        }
        if (found == null || idxRef.current === found) return;
        idxRef.current = found;
        const bar = list[found];
        const inst = chartRef.current?.getEchartsInstance?.();
        inst?.setOption(
          {
            title: [
              { id: 'subpane-macd', ...buildMacdSubpaneTitle(bar) },
              { id: 'subpane-kdj', ...buildKdjSubpaneTitle(bar) },
            ],
          },
          { lazyUpdate: true },
        );
      },
      globalout: () => {
        const list = barsRef.current;
        if (!list.length) return;
        const lastIdx = list.length - 1;
        if (idxRef.current === lastIdx) return;
        idxRef.current = lastIdx;
        const bar = list[lastIdx];
        const inst = chartRef.current?.getEchartsInstance?.();
        inst?.setOption(
          {
            title: [
              { id: 'subpane-macd', ...buildMacdSubpaneTitle(bar) },
              { id: 'subpane-kdj', ...buildKdjSubpaneTitle(bar) },
            ],
          },
          { lazyUpdate: true },
        );
      },
    }),
    [],
  );

  if (!bars.length) {
    return null;
  }

  return (
    <ReactECharts
      ref={chartRef}
      option={option}
      onEvents={onEvents}
      style={{ height, width: '100%' }}
      notMerge
    />
  );
}
