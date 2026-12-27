import { fetchPsePages } from '../psePages';
import { useCallback, useEffect, useState } from 'react';
import { Plus, Upload, Play, Trash2, Tag, AlertTriangle, RefreshCw } from 'lucide-react';
import KlineBollSubpaneChart, { type KlineSubpaneBar } from './KlineBollSubpaneChart';
import { DatePickerField } from './DatePickerField';
import { DateRangePickerField } from './DateRangePickerField';

function shiftDateIso(iso: string, deltaDays: number): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso.trim());
  if (!m) return iso;
  const dt = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])));
  dt.setUTCDate(dt.getUTCDate() + deltaDays);
  return dt.toISOString().slice(0, 10);
}

type SampleGrade = 'perfect' | 'good' | 'near' | 'reject';
type SampleState = 'draft' | 'active' | 'inactive';

type HistorySample = {
  sample_id: string;
  code: string;
  name: string;
  as_of: string | null;
  origin: string;
  grade: SampleGrade | null;
  note: string;
  state: SampleState;
  created_at: string;
};

type IntervalRow = {
  interval_id?: string;
  kind: 'visible' | 'focus' | 'ideal';
  start_date: string;
  end_date: string;
  note: string;
};

type TagItem = {
  tag_id: string;
  name: string;
  active: boolean;
};

type AttachmentItem = {
  attachment_id: string;
  filename: string;
  content_type: string;
  byte_size: number;
  source: string;
  contains_future: boolean;
  caption: string;
  url: string;
};

type SampleDetail = HistorySample & {
  intervals: IntervalRow[];
  tags: TagItem[];
  attachments: AttachmentItem[];
};

type ReplayDay = {
  date: string;
  status: 'covered' | 'missed' | 'insufficient_data';
  earlier_hits: { pattern_name: string; end_date: string }[];
  hits: { pattern_name: string; matched_states: string; score: number | null; start_date: string; end_date: string }[];
};

type ReplayResult = {
  sample_id: string;
  code: string;
  range_source: string;
  start_date: string;
  end_date: string;
  overall_status: 'covered' | 'missed' | 'insufficient_data';
  first_hit_date: string | null;
  first_late_hit: ReplayDay | null;
  data_complete: boolean;
  rule_version: string;
  pattern_count: number;
  days: ReplayDay[];
};

const GRADE_LABEL: Record<SampleGrade, string> = {
  perfect: '完美',
  good: '符合',
  near: '差一点',
  reject: '不符合',
};

const STATE_LABEL: Record<SampleState, string> = {
  draft: '草稿',
  active: '有效',
  inactive: '已停用',
};

const REPLAY_STATUS_LABEL: Record<string, string> = {
  covered: '命中（当日结束）',
  missed: '完整未命中',
  insufficient_data: '行情不足',
};

export default function PseHistorySampleTab({ apiBase }: { apiBase: string }) {
  const [samples, setSamples] = useState<HistorySample[]>([]);
  const [selectedId, setSelectedId] = useState<string>(() => {
    try {
      return new URLSearchParams(window.location.search).get('sample_id') || '';
    } catch {
      return '';
    }
  });
  const [detail, setDetail] = useState<SampleDetail | null>(null);
  const [allTags, setAllTags] = useState<TagItem[]>([]);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // 当前选中样本基本信息编辑
  const [editAsOf, setEditAsOf] = useState('');
  const [editGrade, setEditGrade] = useState<SampleGrade>('perfect');
  const [editState, setEditState] = useState<SampleState>('draft');
  const [editNote, setEditNote] = useState('');

  // 快速三步录入
  const [newCode, setNewCode] = useState('');
  const [selectedStockLabel, setSelectedStockLabel] = useState('');
  const [searchItems, setSearchItems] = useState<{ code: string; name: string }[]>([]);
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchLoading, setSearchLoading] = useState(false);
  const [searchIdx, setSearchIdx] = useState(0);
  const [newAsOf, setNewAsOf] = useState('');
  const [newGrade, setNewGrade] = useState<SampleGrade>('perfect');
  const [newNote, setNewNote] = useState('');

  // 三个精细区间
  const [visStart, setVisStart] = useState('');
  const [visEnd, setVisEnd] = useState('');
  const [focStart, setFocStart] = useState('');
  const [focEnd, setFocEnd] = useState('');
  const [idlStart, setIdlStart] = useState('');
  const [idlEnd, setIdlEnd] = useState('');

  // 标签
  const [newTagName, setNewTagName] = useState('');

  // 附件
  const [containsFuture, setContainsFuture] = useState(true);

  // 重放与图表
  const [lastReplay, setReplay] = useState<ReplayResult | null>(null);
  const replay = lastReplay?.sample_id === selectedId ? lastReplay : null;
  const [replaying, setReplaying] = useState(false);
  const [chartView, setChartView] = useState<'as_of' | 'after'>('as_of');
  const [chartBars, setChartBars] = useState<KlineSubpaneBar[]>([]);

  const loadList = useCallback(async (pickId?: string) => {
    try {
      const items = await fetchPsePages<HistorySample>(`${apiBase}/api/pse/v1/samples`, new URLSearchParams());
      setSamples(items);
      setSelectedId((prev) => pickId || (prev && items.some((x) => x.sample_id === prev) ? prev : items[0]?.sample_id || ''));
    } catch (error) {
      setErrorMsg(error instanceof Error ? error.message : '读取样本失败');
    }
  }, [apiBase]);

  const loadTags = useCallback(async () => {
    const res = await fetch(`${apiBase}/api/pse/v1/tags`);
    const json = await res.json().catch(() => null);
    if (res.ok && json?.success) {
      setAllTags(json.data?.items || []);
    }
  }, [apiBase]);

  const loadDetail = useCallback(async (sid: string) => {
    if (!sid) {
      setDetail(null);
      return;
    }
    const res = await fetch(`${apiBase}/api/pse/v1/samples/${encodeURIComponent(sid)}`);
    const json = await res.json().catch(() => null);
    if (!res.ok || !json?.success) return;
    const d = json.data as SampleDetail;
    setDetail(d);
    setEditAsOf(d.as_of || '');
    setEditGrade(d.grade || 'perfect');
    setEditState(d.state);
    setEditNote(d.note || '');
    const vis = d.intervals.find((i) => i.kind === 'visible');
    const foc = d.intervals.find((i) => i.kind === 'focus');
    const idl = d.intervals.find((i) => i.kind === 'ideal');
    setVisStart(vis?.start_date || '');
    setVisEnd(vis?.end_date || '');
    setFocStart(foc?.start_date || '');
    setFocEnd(foc?.end_date || '');
    setIdlStart(idl?.start_date || '');
    setIdlEnd(idl?.end_date || '');
  }, [apiBase]);

  useEffect(() => {
    let cancelled = false;
    Promise.resolve().then(() => {
      if (cancelled) return;
      loadList();
      loadTags();
    });
    return () => {
      cancelled = true;
    };
  }, [loadList, loadTags]);

  useEffect(() => {
    let cancelled = false;
    Promise.resolve().then(() => {
      if (cancelled) return;
      setReplay(null);
      loadDetail(selectedId);
    });
    return () => {
      cancelled = true;
    };
  }, [selectedId, loadDetail]);

  useEffect(() => {
    let cancelled = false;
    Promise.resolve().then(() => {
      if (cancelled) return;
      if (!detail?.as_of) {
        setChartBars([]);
        return;
      }
      fetch(`${apiBase}/api/pse/v1/samples/${encodeURIComponent(detail.sample_id)}/bars?period=daily&view=${chartView}`)
        .then((r) => r.json())
        .then((j) => {
          if (!cancelled && j?.success) setChartBars(j.data?.bars || []);
        })
        .catch(() => {
          if (!cancelled) setChartBars([]);
        });
    });
    return () => {
      cancelled = true;
    };
  }, [apiBase, detail?.sample_id, detail?.as_of, chartView]);

  useEffect(() => {
    const q = newCode.trim();
    if (!q || q === selectedStockLabel) {
      Promise.resolve().then(() => {
        setSearchItems([]);
        setSearchOpen(false);
      });
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      setSearchLoading(true);
      try {
        const res = await fetch(`${apiBase}/api/stocks/search?q=${encodeURIComponent(q)}&limit=10`);
        const json = await res.json().catch(() => null);
        if (cancelled) return;
        const items = json?.success ? (json.data?.items || []) : [];
        setSearchItems(items);
        setSearchIdx(0);
        setSearchOpen(true);
      } catch {
        if (!cancelled) {
          setSearchItems([]);
          setSearchOpen(false);
        }
      } finally {
        if (!cancelled) setSearchLoading(false);
      }
    }, 180);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [apiBase, newCode, selectedStockLabel]);

  const pickSearchItem = (item: { code: string; name: string }) => {
    const label = `${item.code}`;
    setNewCode(label);
    setSelectedStockLabel(label);
    setSearchOpen(false);
    setSearchItems([]);
  };

  const handleQuickCreate = async () => {
    if (!newCode.trim()) {
      setErrorMsg('请输入证券代码（如 sh600612 或 sz000001）');
      return;
    }
    setErrorMsg(null);
    setNotice(null);
    const payload: Record<string, unknown> = {
      code: newCode.trim(),
      grade: newGrade,
      note: newNote.trim(),
    };
    if (newAsOf.trim()) payload.as_of = newAsOf.trim();
    const res = await fetch(`${apiBase}/api/pse/v1/samples`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const json = await res.json().catch(() => null);
    if (!res.ok || !json?.success) {
      setErrorMsg(json?.error?.message || '创建失败');
      return;
    }
    setNewCode('');
    setSelectedStockLabel('');
    setSearchItems([]);
    setSearchOpen(false);
    setNewAsOf('');
    setNewNote('');
    setNotice(`已保存${json.data.state === 'draft' ? '草稿' : '样本'} #${json.data.sample_id}（不计入日常认可率）`);
    await loadList(json.data.sample_id);
  };

  const handleSaveBasic = async () => {
    if (!detail) return;
    setErrorMsg(null);
    const payload: Record<string, unknown> = {
      grade: editGrade,
      note: editNote,
      state: editState,
    };
    if (editAsOf.trim()) {
      payload.as_of = editAsOf.trim();
    } else {
      payload.clear_as_of = true;
    }
    const res = await fetch(`${apiBase}/api/pse/v1/samples/${encodeURIComponent(detail.sample_id)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const json = await res.json().catch(() => null);
    if (!res.ok || !json?.success) {
      setErrorMsg(json?.error?.message || '保存基本信息失败');
      return;
    }
    setNotice(`已保存样本 #${detail.sample_id}（当前状态：${STATE_LABEL[json.data.state as SampleState]}）`);
    await loadList(detail.sample_id);
    await loadDetail(detail.sample_id);
  };

  const handleDeleteSample = async (sid: string, codeLabel: string) => {
    if (!window.confirm(`确定删除历史样本 #${sid}（${codeLabel}）？相关区间与截图文件将一并删除。`)) return;
    setErrorMsg(null);
    const res = await fetch(`${apiBase}/api/pse/v1/samples/${encodeURIComponent(sid)}`, { method: 'DELETE' });
    const json = await res.json().catch(() => null);
    if (!res.ok || !json?.success) {
      setErrorMsg(json?.error?.message || '删除样本失败');
      return;
    }
    setNotice(`已删除历史样本 #${sid}（${codeLabel}）`);
    if (selectedId === sid) {
      setSelectedId('');
      setDetail(null);
    }
    await loadList();
  };

  const handleSaveIntervals = async () => {
    if (!detail) return;
    const intervals: IntervalRow[] = [];
    if (visStart && visEnd) intervals.push({ kind: 'visible', start_date: visStart, end_date: visEnd, note: '' });
    if (focStart && focEnd) intervals.push({ kind: 'focus', start_date: focStart, end_date: focEnd, note: '' });
    if (idlStart && idlEnd) intervals.push({ kind: 'ideal', start_date: idlStart, end_date: idlEnd, note: '' });
    const res = await fetch(`${apiBase}/api/pse/v1/samples/${encodeURIComponent(detail.sample_id)}/intervals`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ intervals }),
    });
    const json = await res.json().catch(() => null);
    if (!res.ok || !json?.success) {
      setErrorMsg(json?.error?.message || '保存区间失败');
      return;
    }
    setNotice('已保存观察范围 / 重点区间 / 理想时间段');
    await loadDetail(detail.sample_id);
  };

  const handleToggleTag = async (tagId: string) => {
    if (!detail) return;
    const curIds = new Set(detail.tags.map((t) => t.tag_id));
    if (curIds.has(tagId)) curIds.delete(tagId);
    else curIds.add(tagId);
    await fetch(`${apiBase}/api/pse/v1/samples/${encodeURIComponent(detail.sample_id)}/tags`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tag_ids: Array.from(curIds) }),
    });
    await loadDetail(detail.sample_id);
  };

  const handleCreateTag = async () => {
    if (!newTagName.trim()) return;
    const res = await fetch(`${apiBase}/api/pse/v1/tags`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: newTagName.trim() }),
    });
    const json = await res.json().catch(() => null);
    if (res.ok && json?.success) {
      setNewTagName('');
      await loadTags();
      if (detail) await handleToggleTag(json.data.tag_id);
    }
  };

  const handleUploadAttachment = async (file: File | null) => {
    if (!file || !detail) return;
    const base64 = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const resStr = String(reader.result || '');
        const idx = resStr.indexOf(',');
        resolve(idx >= 0 ? resStr.slice(idx + 1) : resStr);
      };
      reader.onerror = () => reject(new Error('read_failed'));
      reader.readAsDataURL(file);
    });
    const res = await fetch(`${apiBase}/api/pse/v1/samples/${encodeURIComponent(detail.sample_id)}/attachments`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        filename: file.name || 'attachment.png',
        content_type: file.type || 'image/png',
        content_base64: base64,
        source: 'original_screenshot',
        contains_future: containsFuture,
      }),
    });
    const json = await res.json().catch(() => null);
    if (!res.ok || !json?.success) {
      setErrorMsg(json?.error?.message || '上传失败');
      return;
    }
    setNotice('截图已上传');
    await loadDetail(detail.sample_id);
  };

  const handleReplay = async () => {
    if (!detail) return;
    setReplaying(true);
    setErrorMsg(null);
    try {
      const res = await fetch(`${apiBase}/api/pse/v1/samples/${encodeURIComponent(detail.sample_id)}/replay`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ window_bars: 60 }),
      });
      const json = await res.json().catch(() => null);
      if (!res.ok || !json?.success) {
        setErrorMsg(json?.error?.message || '规则重放失败');
        return;
      }
      setReplay(json.data as ReplayResult);
    } finally {
      setReplaying(false);
    }
  };

  const highlightInterval =
    detail?.intervals.find((i) => i.kind === 'focus') ||
    detail?.intervals.find((i) => i.kind === 'ideal');

  return (
    <section className="glass-card" style={{ padding: 18, color: '#e2e8f0' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 18, color: '#f8fafc' }}>历史形态采集（M4）</h2>
          <div style={{ fontSize: 12, color: '#cbd5e1', marginTop: 2 }}>
            主动补录理想历史案例，独立于日常统计，不改变日常认可率/完美率。
          </div>
        </div>
        <button
          type="button"
          onClick={() => loadList()}
          style={{ display: 'inline-flex', alignItems: 'center', gap: 4, padding: '5px 10px', borderRadius: 6, border: '1px solid rgba(148,163,184,0.35)', background: 'transparent', color: '#f8fafc', cursor: 'pointer', fontSize: 12 }}
        >
          <RefreshCw size={13} /> 刷新
        </button>
      </div>

      {/* 快速三步录入 */}
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, padding: 12, borderRadius: 8, background: 'rgba(15,23,42,0.55)', border: '1px solid rgba(148,163,184,0.2)', marginBottom: 12 }}>
        <div style={{ position: 'relative', width: 200 }}>
          <input
            placeholder="代码 / 名称 / 拼音缩写"
            value={newCode}
            onChange={(e) => {
              setNewCode(e.target.value);
              setSelectedStockLabel('');
            }}
            onFocus={() => {
              if (searchItems.length > 0) setSearchOpen(true);
            }}
            onBlur={() => {
              window.setTimeout(() => setSearchOpen(false), 150);
            }}
            onKeyDown={(e) => {
              if (!searchOpen || searchItems.length === 0) return;
              if (e.key === 'ArrowDown') {
                e.preventDefault();
                setSearchIdx((i) => (i + 1) % searchItems.length);
              } else if (e.key === 'ArrowUp') {
                e.preventDefault();
                setSearchIdx((i) => (i - 1 + searchItems.length) % searchItems.length);
              } else if (e.key === 'Enter') {
                e.preventDefault();
                pickSearchItem(searchItems[searchIdx] || searchItems[0]);
              } else if (e.key === 'Escape') {
                setSearchOpen(false);
              }
            }}
            style={{ width: '100%', padding: '5px 8px', borderRadius: 6, background: '#0f172a', color: '#f8fafc', border: '1px solid rgba(148,163,184,0.35)', boxSizing: 'border-box' }}
          />
          {searchOpen && (
            <div style={{ position: 'absolute', left: 0, right: 0, top: '100%', marginTop: 4, zIndex: 40, borderRadius: 6, background: '#0f172a', border: '1px solid #334155', boxShadow: '0 8px 24px rgba(0,0,0,0.45)', maxHeight: 240, overflowY: 'auto' }}>
              {searchLoading && <div style={{ padding: '6px 10px', fontSize: 12, color: '#94a3b8' }}>搜索中…</div>}
              {!searchLoading && searchItems.length === 0 && (
                <div style={{ padding: '6px 10px', fontSize: 12, color: '#94a3b8' }}>无匹配证券</div>
              )}
              {!searchLoading && searchItems.map((item, idx) => (
                <button
                  key={item.code}
                  type="button"
                  onMouseDown={(e) => {
                    e.preventDefault();
                    pickSearchItem(item);
                  }}
                  style={{
                    width: '100%',
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    padding: '6px 10px',
                    border: 'none',
                    background: idx === searchIdx ? 'rgba(37,99,235,0.35)' : 'transparent',
                    color: '#f8fafc',
                    cursor: 'pointer',
                    fontSize: 12,
                    textAlign: 'left',
                  }}
                >
                  <span style={{ fontFamily: 'monospace' }}>{item.code}</span>
                  <span style={{ color: '#cbd5e1' }}>{item.name}</span>
                </button>
              ))}
            </div>
          )}
        </div>
        <DatePickerField value={newAsOf} onChange={setNewAsOf} title="截止日（草稿可留空）" />
        <select value={newGrade} onChange={(e) => setNewGrade(e.target.value as SampleGrade)} style={{ padding: '5px 8px', borderRadius: 6, background: '#0f172a', color: '#f8fafc', border: '1px solid rgba(148,163,184,0.35)' }}>
          <option value="perfect">完美</option>
          <option value="good">符合</option>
          <option value="near">差一点</option>
          <option value="reject">不符合</option>
        </select>
        <input placeholder="选填原话/备注" value={newNote} onChange={(e) => setNewNote(e.target.value)} style={{ flex: 1, minWidth: 160, padding: '5px 8px', borderRadius: 6, background: '#0f172a', color: '#f8fafc', border: '1px solid rgba(148,163,184,0.35)' }} />
        <button type="button" onClick={handleQuickCreate} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, padding: '5px 12px', borderRadius: 6, border: 'none', background: '#059669', color: '#fff', cursor: 'pointer', fontWeight: 600 }}>
          <Plus size={14} /> 保存并继续
        </button>
      </div>

      {errorMsg && <div style={{ padding: 8, borderRadius: 6, background: 'rgba(239,68,68,0.2)', color: '#fecaca', marginBottom: 10, fontSize: 12 }}>{errorMsg}</div>}
      {notice && <div style={{ padding: 8, borderRadius: 6, background: 'rgba(16,185,129,0.18)', color: '#a7f3d0', marginBottom: 10, fontSize: 12 }}>{notice}</div>}

      <div style={{ display: 'flex', gap: 12, alignItems: 'flex-start' }}>
        {/* 样本列表 */}
        <aside style={{ width: 220, flexShrink: 0, maxHeight: 560, overflowY: 'auto', borderRadius: 8, background: 'rgba(15,23,42,0.5)', border: '1px solid rgba(148,163,184,0.2)', padding: 6 }}>
          {samples.length === 0 && <div style={{ padding: 12, fontSize: 12, opacity: 0.75 }}>暂无历史采集样本。</div>}
          {samples.map((s) => (
            <div
              key={s.sample_id}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 4,
                marginBottom: 4,
                padding: '6px 8px',
                borderRadius: 6,
                border: s.sample_id === selectedId ? '1px solid #3b82f6' : '1px solid transparent',
                background: s.sample_id === selectedId ? 'rgba(37,99,235,0.25)' : 'transparent',
              }}
            >
              <button
                type="button"
                onClick={() => setSelectedId(s.sample_id)}
                style={{
                  flex: 1,
                  minWidth: 0,
                  textAlign: 'left',
                  padding: 0,
                  border: 'none',
                  background: 'transparent',
                  color: '#f8fafc',
                  cursor: 'pointer',
                  fontSize: 12,
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <strong style={{ fontFamily: 'monospace' }}>{s.code}</strong>
                  <span style={{ fontSize: 11, color: s.state === 'active' ? '#34d399' : s.state === 'draft' ? '#fbbf24' : '#94a3b8' }}>
                    {STATE_LABEL[s.state]}
                  </span>
                </div>
                <div style={{ opacity: 0.75, fontSize: 11 }}>{s.as_of || '未填截止日'} · {s.grade ? GRADE_LABEL[s.grade] : '未评'}</div>
              </button>
              <button
                type="button"
                title="删除样本"
                onClick={() => handleDeleteSample(s.sample_id, s.code)}
                style={{ background: 'transparent', border: 'none', color: '#94a3b8', cursor: 'pointer', padding: 2 }}
              >
                <Trash2 size={13} />
              </button>
            </div>
          ))}
        </aside>

        {/* 样本详情 */}
        <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 12 }}>
          {!detail ? (
            <div style={{ padding: 30, textAlign: 'center', opacity: 0.75 }}>请先在上方录入或左侧选择一个样本。</div>
          ) : (
            <>
              {/* 步骤 1：基本记录与状态 */}
              <div style={{ padding: 12, borderRadius: 8, background: 'rgba(15,23,42,0.55)', border: '1px solid rgba(148,163,184,0.25)', fontSize: 12 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8, flexWrap: 'wrap', gap: 8 }}>
                  <strong>1. 基本记录 · #{detail.sample_id} {detail.code} {detail.name}</strong>
                  <div style={{ display: 'flex', gap: 6 }}>
                    <button type="button" onClick={handleSaveBasic} style={{ padding: '4px 12px', borderRadius: 4, border: 'none', background: '#059669', color: '#fff', cursor: 'pointer', fontWeight: 600 }}>保存修改</button>
                    <button type="button" onClick={() => handleDeleteSample(detail.sample_id, detail.code)} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, padding: '4px 10px', borderRadius: 4, border: '1px solid rgba(239,68,68,0.45)', background: 'rgba(239,68,68,0.12)', color: '#fca5a5', cursor: 'pointer' }}>
                      <Trash2 size={12} /> 删除样本
                    </button>
                  </div>
                </div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
                  <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>截止日：<DatePickerField value={editAsOf} onChange={setEditAsOf} title="选择截止日" /></label>
                  <label>评价：<select value={editGrade} onChange={(e) => setEditGrade(e.target.value as SampleGrade)} style={{ background: '#0f172a', color: '#f8fafc', border: '1px solid #334155', borderRadius: 4, padding: '3px 6px' }}>
                    <option value="perfect">完美</option>
                    <option value="good">符合</option>
                    <option value="near">差一点</option>
                    <option value="reject">不符合</option>
                  </select></label>
                  <label>状态：<select value={editState} onChange={(e) => setEditState(e.target.value as SampleState)} style={{ background: '#0f172a', color: '#f8fafc', border: '1px solid #334155', borderRadius: 4, padding: '3px 6px' }}>
                    <option value="draft">草稿（待完善）</option>
                    <option value="active">有效（已完成）</option>
                    <option value="inactive">已停用</option>
                  </select></label>
                  <input placeholder="备注/原话" value={editNote} onChange={(e) => setEditNote(e.target.value)} style={{ flex: 1, minWidth: 160, background: '#0f172a', color: '#f8fafc', border: '1px solid #334155', borderRadius: 4, padding: '4px 8px' }} />
                </div>
              </div>

              {/* 步骤 2：三个精细区间 */}
              <div style={{ padding: 12, borderRadius: 8, background: 'rgba(15,23,42,0.5)', border: '1px solid rgba(148,163,184,0.2)', fontSize: 12 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8, flexWrap: 'wrap', gap: 6 }}>
                  <strong>2. 精细区间（选填，保存后会在下方 K 线高亮）</strong>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    <button
                      type="button"
                      onClick={() => {
                        const base = (editAsOf || detail.as_of || '').slice(0, 10);
                        if (!base) {
                          setErrorMsg('请先在步骤 1 设置截止日后再一键填充');
                          return;
                        }
                        setVisStart(shiftDateIso(base, -180));
                        setVisEnd(base);
                        setFocStart(shiftDateIso(base, -40));
                        setFocEnd(base);
                        setIdlStart(base);
                        setIdlEnd(base);
                      }}
                      style={{ padding: '3px 10px', borderRadius: 4, border: '1px solid #334155', background: 'transparent', color: '#cbd5e1', cursor: 'pointer' }}
                    >
                      按截止日一键填充
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setVisStart(''); setVisEnd(''); setFocStart(''); setFocEnd(''); setIdlStart(''); setIdlEnd('');
                      }}
                      style={{ padding: '3px 8px', borderRadius: 4, border: '1px solid #334155', background: 'transparent', color: '#94a3b8', cursor: 'pointer' }}
                    >
                      清空
                    </button>
                    <button type="button" onClick={handleSaveIntervals} style={{ padding: '3px 10px', borderRadius: 4, border: 'none', background: '#2563eb', color: '#fff', cursor: 'pointer' }}>保存区间</button>
                  </div>
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                    <span style={{ width: 170, flexShrink: 0 }}>观察范围 <span style={{ color: '#94a3b8' }}>(前后背景)</span></span>
                    <DateRangePickerField
                      start={visStart}
                      end={visEnd}
                      anchorDate={(editAsOf || detail.as_of || '').slice(0, 10)}
                      onChange={(s, e) => { setVisStart(s); setVisEnd(e); }}
                    />
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                    <span style={{ width: 170, flexShrink: 0 }}>重点区间 <span style={{ color: '#94a3b8' }}>(核心形态段)</span></span>
                    <DateRangePickerField
                      start={focStart}
                      end={focEnd}
                      anchorDate={(editAsOf || detail.as_of || '').slice(0, 10)}
                      onChange={(s, e) => { setFocStart(s); setFocEnd(e); }}
                    />
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                    <span style={{ width: 170, flexShrink: 0 }}>理想时间段 <span style={{ color: '#94a3b8' }}>(期望入选日)</span></span>
                    <DateRangePickerField
                      start={idlStart}
                      end={idlEnd}
                      anchorDate={(editAsOf || detail.as_of || '').slice(0, 10)}
                      onChange={(s, e) => { setIdlStart(s); setIdlEnd(e); }}
                    />
                  </div>
                </div>
              </div>

              {/* 步骤 3：标签与附件 */}
              <div style={{ padding: 12, borderRadius: 8, background: 'rgba(15,23,42,0.5)', border: '1px solid rgba(148,163,184,0.2)', fontSize: 12 }}>
                <div style={{ marginBottom: 8 }}><strong>3. 标签、截图与规则重放</strong></div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginBottom: 8 }}>
                  <Tag size={13} /> <strong>标签：</strong>
                  {allTags.map((t) => {
                    const checked = detail.tags.some((dt) => dt.tag_id === t.tag_id);
                    return (
                      <button
                        key={t.tag_id}
                        type="button"
                        onClick={() => handleToggleTag(t.tag_id)}
                        style={{ padding: '2px 8px', borderRadius: 12, border: '1px solid #334155', background: checked ? '#2563eb' : 'transparent', color: '#f8fafc', cursor: 'pointer' }}
                      >
                        {t.name}
                      </button>
                    );
                  })}
                  <input placeholder="新标签" value={newTagName} onChange={(e) => setNewTagName(e.target.value)} style={{ width: 90, padding: '2px 6px', borderRadius: 4, background: '#0f172a', color: '#f8fafc', border: '1px solid #334155' }} />
                  <button type="button" onClick={handleCreateTag} style={{ padding: '2px 8px', borderRadius: 4, background: '#334155', border: 'none', color: '#f8fafc', cursor: 'pointer' }}>添加</button>
                </div>

                <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                  <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4, padding: '4px 10px', borderRadius: 6, background: '#334155', cursor: 'pointer' }}>
                    <Upload size={13} /> 上传截图
                    <input type="file" accept="image/png,image/jpeg,image/webp,image/gif" style={{ display: 'none' }} onChange={(e) => handleUploadAttachment(e.target.files?.[0] || null)} />
                  </label>
                  <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                    <input type="checkbox" checked={containsFuture} onChange={(e) => setContainsFuture(e.target.checked)} />
                    原图可能含未来走势（当时视角仍强制截断）
                  </label>
                </div>

                {detail.attachments.length > 0 && (
                  <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 8 }}>
                    {detail.attachments.map((att) => (
                      <div key={att.attachment_id} style={{ padding: 6, borderRadius: 6, background: '#0f172a', border: '1px solid #334155' }}>
                        <img src={`${apiBase}${att.url}`} alt={att.filename} style={{ maxWidth: 160, maxHeight: 100, display: 'block', borderRadius: 4 }} />
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 4, gap: 6 }}>
                          <span>{att.contains_future ? '含未来' : '截图'}</span>
                          <button
                            type="button"
                            onClick={async () => {
                              await fetch(`${apiBase}/api/pse/v1/attachments/${att.attachment_id}`, { method: 'DELETE' });
                              await loadDetail(detail.sample_id);
                            }}
                            style={{ background: 'transparent', border: 'none', color: '#fca5a5', cursor: 'pointer' }}
                          >
                            <Trash2 size={12} />
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* 规则覆盖逐日重放 + 当时视角图 */}
              <div style={{ padding: 12, borderRadius: 8, background: 'rgba(15,23,42,0.5)', border: '1px solid rgba(148,163,184,0.2)', fontSize: 12 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 8 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <button type="button" onClick={handleReplay} disabled={replaying} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, padding: '4px 10px', borderRadius: 6, border: 'none', background: '#4f46e5', color: '#fff', cursor: 'pointer' }}>
                      <Play size={13} /> {replaying ? '重放中…' : '按当前规则逐日重放'}
                    </button>
                    {replay && <span>总体结果：<strong>{REPLAY_STATUS_LABEL[replay.overall_status]}</strong>（{replay.start_date} ~ {replay.end_date}）
                      {replay.first_hit_date && " · 首次命中 " + replay.first_hit_date}
                      {replay.first_late_hit && " · 区间后才命中 " + replay.first_late_hit.date}
                      {!replay.data_complete && " · 数据或规则不完整"}
                      {" · 规则 " + replay.rule_version.slice(0, 8)}</span>}
                  </div>
                  <div style={{ display: 'flex', gap: 6 }}>
                    <button type="button" onClick={() => setChartView('as_of')} style={{ padding: '2px 8px', borderRadius: 4, border: '1px solid #334155', background: chartView === 'as_of' ? '#059669' : 'transparent', color: '#f8fafc', cursor: 'pointer' }}>当时视角</button>
                    <button type="button" onClick={() => setChartView('after')} style={{ padding: '2px 8px', borderRadius: 4, border: '1px solid #d97706', background: chartView === 'after' ? '#d97706' : 'transparent', color: '#f8fafc', cursor: 'pointer' }}>事后视角</button>
                  </div>
                </div>

                {chartView === 'after' && (
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '5px 8px', borderRadius: 4, background: 'rgba(217,119,6,0.2)', marginBottom: 8 }}>
                    <AlertTriangle size={13} /> 事后视角包含截止日 {detail.as_of} 之后行情。
                  </div>
                )}

                {replay && replay.days.length > 0 && (
                  <div style={{ maxHeight: 150, overflowY: 'auto', marginBottom: 8, padding: 6, borderRadius: 6, background: '#0f172a' }}>
                    {replay.days.map((d) => (
                      <div key={d.date} style={{ display: 'flex', gap: 10, padding: '2px 4px', borderBottom: '1px solid rgba(148,163,184,0.1)' }}>
                        <span style={{ fontFamily: 'monospace' }}>{d.date}</span>
                        <strong style={{ color: d.status === 'covered' ? '#34d399' : d.status === 'missed' ? '#fbbf24' : '#94a3b8' }}>
                          {REPLAY_STATUS_LABEL[d.status]}
                        </strong>
                        {d.earlier_hits.length > 0 && <span style={{ color: '#94a3b8' }}>
                          仅作参考，较早结束 {d.earlier_hits.map(h => h.pattern_name + ' ' + h.end_date).join('、')}
                        </span>}
                        <span>{d.hits.map((h) => `${h.pattern_name}(${h.score?.toFixed(1) ?? '—'})`).join(', ')}</span>
                      </div>
                    ))}
                  </div>
                )}

                {chartBars.length > 0 ? (
                  <KlineBollSubpaneChart
                    bars={chartBars}
                    period="daily"
                    height={460}
                    highlightStart={highlightInterval?.start_date}
                    highlightEnd={highlightInterval?.end_date}
                  />
                ) : (
                  <div style={{ padding: 14, opacity: 0.75 }}>{detail.as_of ? '暂无该日期行情数据。' : '设置截止日后可显示当时视角 K 线。'}</div>
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </section>
  );
}
