import { useEffect, useState } from 'react';
import './research.css';

import { research } from './researchApi';

type Pattern = {
  key: string;
  name: string;
  digest: string;
  total: number;
  unique: number;
  unique_approved: number;
  rated: number;
  approved: number;
  approval: number | null;
  perfect: number;
  reject: number;
};
type Stats = {
  total: number;
  rated: number;
  skipped: number;
  pending: number;
  approval: number | null;
  top: { k: number; slots: number; rated: number; approved: number; approval: number | null }[];
};
type Report = {
  day: string;
  run_id: string;
  patterns: Pattern[];
  all: Stats;
  new: Stats;
  overlap: { a: string; b: string; count: number }[];
};
const pct = (n: number | null) => (n == null ? '—' : (100 * n).toFixed(1) + '%');

export default function ResearchQuality({ api, day }: { api: string; day: string }) {
  const [result, set] = useState<Report | string>('读取中…');
  useEffect(() => {
    const c = new AbortController();
    research<Report>(api, '/quality?day=' + day, undefined, c.signal)
      .then(set)
      .catch((e) => {
        if (!c.signal.aborted) set(e.message);
      });
    return () => c.abort();
  }, [api, day]);
  if (typeof result === 'string') return <p>{result}</p>;
  const patterns = [...result.patterns].sort(
    (a, b) => (b.approval ?? -1) - (a.approval ?? -1) || b.rated - a.rated,
  );
  const best = patterns.find((p) => p.approved);
  const worst = [...patterns].sort((a, b) => b.reject - a.reject).find((p) => p.reject);
  const names = new Map(patterns.map((p) => [p.key, p.name]));
  return (
    <section className="rs rs-card">
      <h3>
        每日选股质量 · {result.day} <small>正式批次 #{result.run_id}</small>
      </h3>
      <div className="rs-row">
        <b>
          认可率领先{' '}
          {best
            ? best.name + ' ' + pct(best.approval) + '（' + best.approved + '/' + best.rated + '）'
            : '暂无认可'}
        </b>
        <strong>不符合最多 {worst ? worst.name + ' ' + worst.reject + ' 条' : '暂无'}</strong>
      </div>
      <p>认可含完美和符合。分母只计有效评价，跳过与未评保留原席位。小样本仅供复盘。</p>
      <table>
        <thead>
          <tr>
            <th>队列</th>
            <th>候选 / 有效</th>
            <th>跳过 / 未评</th>
            <th>认可率</th>
            <th>前 10 · 认可/有效</th>
            <th>前 20 · 认可/有效</th>
          </tr>
        </thead>
        <tbody>
          {(
            [
              ['新增', result.new],
              ['全部', result.all],
            ] as const
          ).map(([name, s]) => (
            <tr key={name}>
              <td>{name}</td>
              <td>
                {s.total} / {s.rated}
              </td>
              <td>
                {s.skipped} / {s.pending}
              </td>
              <td>{pct(s.approval)}</td>
              {s.top.map((t) => (
                <td key={t.k}>
                  {pct(t.approval)} {t.approved}/{t.rated} · {t.slots} 席
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <h4>编排贡献 · 同一候选在每个命中编排中各计一次</h4>
      <table>
        <thead>
          <tr>
            {['编排 / 版本', '候选', '独立 / 独立认可', '有效', '完美', '不符合', '认可率'].map((h) => (
              <th key={h}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {patterns.map((p) => (
            <tr key={p.key}>
              <td title={p.digest}>
                {p.name}
              </td>
              <td>{p.total}</td>
              <td>
                {p.unique} / {p.unique_approved}
              </td>
              <td>{p.rated}</td>
              <td>{p.perfect}</td>
              <td>{p.reject}</td>
              <td>{pct(p.approval)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p>
        两两重合{' '}
        {result.overlap
          .map((p) => names.get(p.a) + ' × ' + names.get(p.b) + ' · ' + p.count + ' 只')
          .join('  ') || '无'}
      </p>
    </section>
  );
}
