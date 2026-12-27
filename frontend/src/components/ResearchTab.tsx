import {
  BarChart3,
  ChartCandlestick,
  GitCompareArrows,
  SlidersHorizontal,
  Download,
  ArrowLeft,
} from 'lucide-react';
import { useEffect, useState, useRef } from 'react';
import { connect, disconnect } from 'echarts';
import KlineBollSubpaneChart, { type KlineSubpaneBar } from './KlineBollSubpaneChart';
import ResearchQuality from './ResearchQuality';
import { research } from './researchApi';

const grades: Record<string, string> = {
  perfect: '完美',
  good: '符合',
  near: '差一点',
  reject: '不符合',
  skipped: '跳过',
  pending: '待评',
};
const origins: Record<string, string> = { daily: '日常', followup: '跟进', manual_history: '主动收录' };
const changes: Record<string, string> = {
  retained: '保留',
  added: '新增',
  removed: '移除',
  missed: '均未命中',
  insufficient: '行情不足',
};
type Row = {
  sample_id: string | null;
  task_id: string | null;
  code: string;
  name: string;
  as_of: string;
  origin: string;
  grade: string;
  note: string;
  score: number | null;
  rank_all: number | null;
  rank_new: number | null;
  patterns: string[];
};
type Grade = 'perfect' | 'good' | 'near' | 'reject' | 'skipped' | 'pending';
type Page = {
  groups: Partial<Record<Grade, { count: number; latest: string | null }>>;
  items: Row[];
  total: number;
  stocks: number;
  candidates: number;
} & Record<Grade, number>;
type Sample = Selected & {
  chart: { bars: KlineSubpaneBar[] };
  mode: string;
  evidence_id: string;
  version: number;
  intervals: { kind: string; start_date: string; end_date: string }[];
  tags: { name: string }[];
  attachments: { url: string; filename: string }[];
  after_attachments: unknown[];
};
type Bundle = { samples: Sample[] };
type Rule = {
  name: string;
  digest: string;
  pattern_key: string;
  regex: string;
  min_total_days: number;
  denoise_min_len: number;
};
type Trial = {
  lost_perfect: number;
  removed_reject: number;
  counts: Record<string, number>;
  items: (Row & { change: string; before?: { score: number }[]; after?: { score: number }[] })[];
};
const initial = { stock: '', start: '', end: '', origin: '', grade: 'rated', pattern: '', digest: '' };
const group = 'pse-compare';

function download(data: Bundle) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
  link.download = 'PSE-研究样本-' + data.samples[0].as_of + '.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function Coverage({ api, id }: { api: string; id: string }) {
  const [message, set] = useState('');
  async function replay() {
    set('逐日计算中…');
    try {
      const res = await fetch(api + '/api/pse/v1/samples/' + id + '/replay', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ window_bars: 60 }),
      });
      const { data, error } = await res.json();
      if (!data) throw Error(error?.message || '重放失败');
      const status =
        data.overall_status === 'covered'
          ? '首次命中 ' + data.first_hit_date
          : data.overall_status === 'missed'
            ? '漏选'
            : '数据或规则不足';
      set(
        status +
          ' · ' +
          data.start_date +
          ' ～ ' +
          data.end_date +
          ' · 规则 ' +
          data.rule_version.slice(0, 10) +
          (data.first_late_hit ? ' · 区间后命中 ' + data.first_late_hit.date : ''),
      );
    } catch (e) {
      set(String(e));
    }
  }
  return (
    <div className="rs-row">
      <button disabled={message === '逐日计算中…'} onClick={replay}>
        检查当前规则覆盖
      </button>
      {message}
    </div>
  );
}

function Comparison({ bundle, api }: { bundle: Bundle; api: string }) {
  useEffect(() => {
    connect(group);
    return () => {
      disconnect(group);
    };
  }, []);
  return (
    <div className="rs-grid">
      {bundle.samples.map((s) => (
        <article key={s.sample_id} className="rs-card">
          <div className="rs-row">
            <b>{grades[s.grade]}</b>
            <strong>
              {s.name} · {s.code}
            </strong>
            {s.as_of} {origins[s.origin]}
            <small>
              #{s.sample_id} v{s.version} · {s.mode === 'frozen' ? '冻结' : '重建'} {s.evidence_id}
            </small>
          </div>
          <p>
            {s.note} {s.tags.map((t) => t.name).join(' · ')} {s.patterns.map(patternName).join(' / ')}
          </p>
          {s.chart.bars.length ? (
            <KlineBollSubpaneChart
              bars={s.chart.bars}
              zoomGroup={group}
              height={380}
              highlightStart={s.intervals[0]?.start_date}
              highlightEnd={s.intervals[0]?.end_date}
            />
          ) : (
            <p>截止日前无可用行情</p>
          )}
          {s.origin === 'manual_history' && s.sample_id && <Coverage api={api} id={s.sample_id} />}
          {s.intervals.map((i, n) => (
            <span key={n}>
              {i.kind === 'ideal' ? '理想' : i.kind === 'focus' ? '重点' : '可见'} {i.start_date} ～{' '}
              {i.end_date}{' '}
            </span>
          ))}
          {s.attachments.map((a) => (
            <a key={a.url} href={api + a.url} target="_blank" rel="noreferrer">
              {a.filename}{' '}
            </a>
          ))}
          {!!s.after_attachments.length && (
            <small>已隔离 {s.after_attachments.length} 份含未来走势的附件</small>
          )}
        </article>
      ))}
    </div>
  );
}

function Lab({ api, ids, rules }: { api: string; ids: string[]; rules: Rule[] }) {
  const [rule, choose] = useState(rules[0]);
  const [result, set] = useState<Trial | string>('');
  const [busy, wait] = useState(false);
  if (!rule) return <p>暂无启用的日线编排</p>;
  return (
    <section className="rs-card">
      <h3>编排优化实验室 · {ids.length} 条样本</h3>
      <p>
        按截止日最后 60
        根日线试算单条编排，须在当天命中。当前规则与草案共用同份数据，其他编排仍可能选中该股。试算不会保存改动。
      </p>
      <select
        aria-label="当前编排"
        disabled={busy}
        value={rule.pattern_key}
        onChange={(e) => {
          choose(rules.find((r) => r.pattern_key === e.target.value)!);
          set('');
        }}
      >
        {rules.map((r) => (
          <option key={r.pattern_key} value={r.pattern_key}>
            {r.name}
          </option>
        ))}
      </select>
      <p>
        当前 {rule.regex} 最短 {rule.min_total_days} 天 去噪 {rule.denoise_min_len} 天
      </p>
      <p>第一次试算可以只把「最短天数」加 1，再点「运行对照」，看看哪些完美样本会被过滤掉。</p>
      <form
        key={rule.pattern_key}
        className="rs-row"
        onChange={() => set('')}
        onSubmit={async (e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          wait(true);
          set('');
          try {
            set(
              await research<Trial>(api, '/experiment', {
                ids,
                key: rule.pattern_key,
                digest: rule.digest,
                regex: f.get('regex'),
                min_total_days: Number(f.get('min')),
                denoise_min_len: Number(f.get('noise')),
              }),
            );
          } catch (e) {
            set(String(e));
          } finally {
            wait(false);
          }
        }}
      >
        <label>
          草案表达式
          <input disabled={busy} required name="regex" maxLength={120} defaultValue={rule.regex} />
        </label>
        <label>
          最短天数
          <input
            disabled={busy}
            required
            type="number"
            min={0}
            max={60}
            name="min"
            defaultValue={rule.min_total_days}
          />
        </label>
        <label>
          去噪天数
          <input
            disabled={busy}
            required
            type="number"
            min={0}
            max={60}
            name="noise"
            defaultValue={rule.denoise_min_len}
          />
        </label>
        <button disabled={busy}>{busy ? '试算中…' : '运行对照'}</button>
      </form>
      {typeof result === 'string' ? (
        <p>{result}</p>
      ) : (
        <>
          <h4>
            移除不符合 {result.removed_reject} 漏掉完美 {result.lost_perfect}
          </h4>
          <p>
            {Object.entries(changes)
              .map(([k, label]) => label + ' ' + result.counts[k])
              .join('  ')}
          </p>
          <table>
            <thead>
              <tr>
                <th>样本</th>
                <th>日期</th>
                <th>证券</th>
                <th>评价</th>
                <th>当前分</th>
                <th>草案分</th>
                <th>变化</th>
              </tr>
            </thead>
            <tbody>
              {result.items.map((r) => (
                <tr key={r.sample_id}>
                  <td>#{r.sample_id}</td>
                  <td>{r.as_of}</td>
                  <td>{r.code}</td>
                  <td>{grades[r.grade]}</td>
                  <td>{r.before?.[0]?.score ?? '—'}</td>
                  <td>{r.after?.[0]?.score ?? '—'}</td>
                  <td>{changes[r.change]}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </section>
  );
}

function patternName(value: string) {
  return value.replace(/ · [0-9a-f]{10}$/i, '');
}
const ratedGrades: Grade[] = ['perfect', 'good', 'near', 'reject'];
const labels: Record<string, string> = { rated: '已评价', ...grades, '': '全部记录' };
type Selected = Row & { sample_id: string };
function selectable(row: Row): row is Selected {
  return !!row.sample_id;
}

export default function ResearchTab({ apiBase: api, onReview }: { apiBase: string; onReview: () => void }) {
  const [form, edit] = useState(initial);
  const [query, search] = useState({ filters: initial, offset: 0 });
  const [page, show] = useState<Page>();
  const [chosen, select] = useState<Selected[]>([]);
  const [error, warn] = useState('');
  const [bundle, display] = useState<Bundle>();
  const [rules, lab] = useState<Rule[]>();
  const [busy, wait] = useState(false);
  const [period, cycle] = useState('daily');
  const [day, date] = useState('');
  const [report, toggle] = useState(false);
  const [advanced, expand] = useState(false);
  const [timeline, remember] = useState<typeof query>();
  const top = useRef<HTMLDivElement>(null);
  const ids = chosen.map((r) => r.sample_id);
  const grade = query.filters.grade;
  const groups = page?.groups ?? {};
  const counts: Record<string, number> = {
    rated: ratedGrades.reduce((sum, g) => sum + (groups[g]?.count ?? 0), 0),
  };
  for (const g of Object.keys(grades) as Grade[]) counts[g] = groups[g]?.count ?? 0;
  counts[''] = counts.rated + counts.pending + counts.skipped;
  const pair = [groups.perfect?.latest, groups.near?.latest].filter((id): id is string => !!id);
  const available = page?.items.filter(selectable) ?? [];
  const filtered = Object.entries(query.filters).some(([k, v]) => k !== 'grade' && v);
  useEffect(() => {
    const c = new AbortController();
    research<Page>(
      api,
      '?' + new URLSearchParams({ ...query.filters, offset: String(query.offset) }),
      undefined,
      c.signal,
    )
      .then((data) => {
        if (!c.signal.aborted) show(data);
      })
      .catch((e) => {
        if (!c.signal.aborted) warn(e.message);
      });
    return () => c.abort();
  }, [api, query]);
  function focusTop() {
    top.current?.scrollIntoView({ block: 'start' });
  }
  function load(filters: typeof form, offset = 0) {
    edit(filters);
    show(undefined);
    search({ filters, offset });
    warn('');
  }
  function reset() {
    expand(false);
    remember(undefined);
    load(initial);
  }
  function close() {
    display(undefined);
    lab(undefined);
    toggle(false);
    warn('');
    focusTop();
  }
  async function open(action: 'compare' | 'lab' | 'download', selection = ids, nextPeriod = period) {
    wait(true);
    warn('');
    try {
      if (action === 'lab') lab(await research<Rule[]>(api, '/rules'));
      else {
        const data = await research<Bundle>(api, '/export', { ids: selection, period: nextPeriod });
        if (action === 'download') download(data);
        else {
          cycle(nextPeriod);
          display(data);
        }
      }
      if (action !== 'download') focusTop();
    } catch (e) {
      warn(String(e));
      focusTop();
    } finally {
      wait(false);
    }
  }
  function input(key: keyof typeof form, title: string, type = 'text') {
    return (
      <label>
        {title}
        <input type={type} value={form[key]} onChange={(e) => edit({ ...form, [key]: e.target.value })} />
      </label>
    );
  }
  const detail = report || bundle || rules;
  const periods = (
    <select
      aria-label="图表周期"
      disabled={busy}
      value={period}
      onChange={(e) => {
        if (bundle)
          void open(
            'compare',
            bundle.samples.map((r) => r.sample_id),
            e.target.value,
          );
        else cycle(e.target.value);
      }}
    >
      <option value="daily">日线</option>
      <option value="weekly">周线</option>
      <option value="monthly">月线</option>
    </select>
  );
  return (
    <div ref={top} className="rs rs-study">
      <div className="rs-row rs-heading">
        {detail ? (
          <>
            <button disabled={busy} onClick={close}>
              <ArrowLeft />
              返回样本列表
            </button>
            <h2>
              {report
                ? '每日选股质量报告'
                : rules
                  ? '编排试算'
                  : bundle?.samples.length === 1
                    ? '查看形态'
                    : '多图对比'}
            </h2>
            {bundle && periods}
          </>
        ) : (
          <>
            <h2>样本研究</h2>
            <button
              disabled={busy}
              onClick={() => {
                toggle(true);
                warn('');
                focusTop();
              }}
            >
              <BarChart3 />
              每日选股质量报告
            </button>
          </>
        )}
      </div>
      {error && <p role="alert">{error}</p>}
      {busy && <p role="status">正在读取样本…</p>}
      {report ? (
        <>
          <p>查看哪些编排选出的股票最合你的偏好，以及哪些编排带来的「不符合」最多。</p>
          <label>
            交易日（留空查看最近一次正式扫描）
            <input type="date" value={day} onChange={(e) => date(e.target.value)} />
          </label>
          <ResearchQuality key={day} api={api} day={day} />
        </>
      ) : rules ? (
        <Lab api={api} ids={ids} rules={rules} />
      ) : bundle ? (
        <>
          <p>
            {bundle.samples.length > 1
              ? '滚动任意一张图可同步缩放。对照两张图的价格走势和布林带位置，找出影响评价的差别。'
              : '图表只展示截止日及之前的行情。返回列表勾选其他样本，可并排比较。'}
          </p>
          <Comparison bundle={bundle} api={api} />
        </>
      ) : (
        <>
          {page && (counts.rated > 0 || !filtered) && grade !== 'pending' && grade !== 'skipped' && (
            <div className="rs-start">
              <div>
                <h3>
                  {pair.length === 2
                    ? '「完美」和「差一点」，形态差在哪？'
                    : counts.rated
                      ? '从一张你评过的图开始'
                      : '回看你评过的股票'}
                </h3>
                <p>
                  {pair.length === 2
                    ? '从当前筛选范围各取最近一条，并排看两张 K 线图。'
                    : counts.rated
                      ? '点「看图」回到评价当天，或勾选 2～4 条样本并排比较。'
                      : '在「每日复盘」给股票打分，或在「历史采集」保存带评价和截止日的样本。'}
                </p>
              </div>
              {pair.length === 2 ? (
                <button className="rs-primary" disabled={busy} onClick={() => open('compare', pair)}>
                  <GitCompareArrows />
                  对比完美与差一点
                </button>
              ) : page && !counts.rated && !filtered ? (
                <button className="rs-primary" onClick={onReview}>
                  去每日复盘
                </button>
              ) : (
                available[0] && (
                  <button
                    className="rs-primary"
                    disabled={busy}
                    onClick={() => open('compare', [available[0].sample_id])}
                  >
                    <ChartCandlestick />
                    看最近一张图
                  </button>
                )
              )}
            </div>
          )}
          {timeline && (
            <div className="rs-row">
              <button
                onClick={() => {
                  load(timeline.filters, timeline.offset);
                  remember(undefined);
                }}
              >
                返回原筛选
              </button>
              <h3>{query.filters.stock} · 单股时间线</h3>
            </div>
          )}
          <form
            className="rs-filters"
            onSubmit={(e) => {
              e.preventDefault();
              remember(undefined);
              load(form);
            }}
          >
            <div className="rs-row">
              <input
                aria-label="证券名称或代码"
                placeholder="搜索股票名称或代码"
                value={form.stock}
                onChange={(e) => edit({ ...form, stock: e.target.value })}
              />
              <select
                aria-label="样本来源"
                value={form.origin}
                onChange={(e) => edit({ ...form, origin: e.target.value })}
              >
                <option value="">全部来源</option>
                {Object.entries(origins).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
              <button type="button" aria-expanded={advanced} onClick={() => expand(!advanced)}>
                <SlidersHorizontal />
                {advanced ? '收起条件' : '日期与编排'}
                {!advanced &&
                (query.filters.start || query.filters.end || query.filters.pattern || query.filters.digest)
                  ? ' · 已筛选'
                  : ''}
              </button>
              <button className="rs-primary">筛选</button>
              <button type="button" className="rs-link" onClick={reset}>
                重置
              </button>
            </div>
            {advanced && (
              <div className="rs-row">
                {input('start', '起始日', 'date')}
                {input('end', '截止日', 'date')}
                {input('pattern', '命中编排名称或 ID')}
                {input('digest', '编排版本前缀（选填）')}
                <small>编排只查原扫描命中，版本号可在列表「详情」查看。</small>
              </div>
            )}
          </form>
          <div className="rs-row rs-grades" aria-label="按评价筛选">
            {['rated', ...ratedGrades, 'pending', 'skipped', ''].map((k) => (
              <button
                key={k}
                data-grade={k}
                aria-pressed={grade === k}
                onClick={() => load({ ...query.filters, grade: k })}
              >
                {labels[k]} <span>{page ? counts[k] : '…'}</span>
              </button>
            ))}
          </div>
          {!page && !error && <p role="status">正在查找样本…</p>}
          {page && (
            <>
              {(grade === 'pending' || grade === 'skipped' || grade === '') && (
                <p>
                  待评和跳过的记录可以查历史，完成评价后才能看图、对比或试算。{' '}
                  <button onClick={onReview}>去每日复盘</button>
                </p>
              )}
              {(available.length > 0 || !!chosen.length) && (
                <div className="rs-row rs-guide">
                  <span>
                    {page.total} 条 · {page.stocks} 只证券
                  </span>
                  {!!available.length && (
                    <button
                      className="rs-link"
                      disabled={busy || ids.length >= 40}
                      onClick={() =>
                        select(
                          [...chosen, ...available.filter((r) => !ids.includes(r.sample_id))].slice(0, 40),
                        )
                      }
                    >
                      选本页已评价
                    </button>
                  )}
                  {!chosen.length && (
                    <small>勾选后可对比 K 线、试算编排或导出。点「时间线」查看同股历次评价。</small>
                  )}
                </div>
              )}
              {page.items.length > 0 ? (
                <div className="rs-list">
                  <table>
                    <thead>
                      <tr>
                        {['选择', '证券', '评价', '截止日', '操作', '来源', '命中编排', '备注'].map((h) => (
                          <th key={h}>{h}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {page.items.map((r) => {
                        const id = r.sample_id;
                        const selected = id && ids.includes(id);
                        return (
                          <tr key={id || 't' + r.task_id} className={selected ? 'rs-selected' : ''}>
                            <td>
                              {selectable(r) ? (
                                <input
                                  type="checkbox"
                                  aria-label={'选择 ' + r.name + ' ' + r.as_of + ' ' + grades[r.grade]}
                                  checked={!!selected}
                                  disabled={busy || (ids.length >= 40 && !selected)}
                                  onChange={(e) =>
                                    select(
                                      e.target.checked
                                        ? [...chosen, r]
                                        : chosen.filter((a) => a.sample_id !== id),
                                    )
                                  }
                                />
                              ) : (
                                '—'
                              )}
                            </td>
                            <td>
                              <b>{r.name || r.code}</b>
                              <small>{r.code}</small>
                            </td>
                            <td>
                              <span className="rs-badge" data-grade={r.grade}>
                                {grades[r.grade]}
                              </span>
                            </td>
                            <td>{r.as_of}</td>
                            <td>
                              {id && (
                                <button disabled={busy} onClick={() => open('compare', [id])}>
                                  <ChartCandlestick />
                                  看图
                                </button>
                              )}
                              <button
                                className="rs-link"
                                onClick={() => {
                                  remember(timeline ?? query);
                                  load({ ...initial, stock: r.code, grade: '' });
                                  focusTop();
                                }}
                              >
                                时间线
                              </button>
                            </td>
                            <td>{origins[r.origin]}</td>
                            <td>
                              {r.patterns.map(patternName).join('、') || '—'}
                              <details>
                                <summary>详情</summary>原始分 {r.score ?? '—'} · 全部排名 {r.rank_all ?? '—'}{' '}
                                · 新增排名 {r.rank_new ?? '—'}
                                {r.patterns.map((p) => (
                                  <div key={p}>{p}</div>
                                ))}
                              </details>
                            </td>
                            <td>{r.note || '—'}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="rs-empty">
                  <h3>
                    {!counts.rated && !filtered && grade === 'rated'
                      ? '还没有已评价的样本'
                      : '没有符合当前条件的记录'}
                  </h3>
                  {filtered || grade !== 'rated' ? (
                    <button onClick={reset}>查看全部已评价样本</button>
                  ) : (
                    <p>完成第一条评价后，回到这里点「看图」。</p>
                  )}
                </div>
              )}
              {page.total > 40 && (
                <div className="rs-row">
                  <button
                    disabled={!query.offset}
                    onClick={() => {
                      load(query.filters, query.offset - 40);
                      focusTop();
                    }}
                  >
                    上一页
                  </button>
                  第 {1 + query.offset / 40} / {Math.ceil(page.total / 40)} 页
                  <button
                    disabled={query.offset + 40 >= page.total}
                    onClick={() => {
                      load(query.filters, query.offset + 40);
                      focusTop();
                    }}
                  >
                    下一页
                  </button>
                </div>
              )}
            </>
          )}
          {!!chosen.length && (
            <section className="rs-tray">
              <div className="rs-row">
                <b>已选 {ids.length} / 40</b>
                {periods}
                {ids.length <= 4 ? (
                  <button className="rs-primary" disabled={busy} onClick={() => open('compare')}>
                    <GitCompareArrows />
                    {ids.length === 1 ? '查看所选 K 线' : '对比 ' + ids.length + ' 张图'}
                  </button>
                ) : (
                  <small>对比最多 4 张，请移除部分样本。</small>
                )}
                <button disabled={busy} onClick={() => open('lab')}>
                  <SlidersHorizontal />
                  编排优化实验室
                </button>
                <button disabled={busy} onClick={() => open('download')}>
                  <Download />
                  导出 JSON
                </button>
                <button className="rs-link" disabled={busy} onClick={() => select([])}>
                  清空选择
                </button>
              </div>
              <div className="rs-chips">
                {chosen.map((r) => (
                  <button
                    disabled={busy}
                    key={r.sample_id}
                    title="移除这个样本"
                    onClick={() => select(chosen.filter((a) => a !== r))}
                  >
                    {r.name} · {grades[r.grade]} · {r.as_of} ×
                  </button>
                ))}
              </div>
              <small>
                {ids.length === 1
                  ? '再选一条即可并排对比，切换评价会保留勾选。'
                  : '按勾选顺序对比，切换筛选会保留勾选。'}{' '}
                实验室可预览修改编排会漏掉哪些好样本，不会保存改动。
              </small>
            </section>
          )}
        </>
      )}
    </div>
  );
}
