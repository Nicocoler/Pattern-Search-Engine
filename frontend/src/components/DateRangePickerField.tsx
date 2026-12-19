import { useEffect, useMemo, useRef, useState } from 'react';
import { Calendar, ChevronLeft, ChevronRight, X } from 'lucide-react';

export type DateRangePickerFieldProps = {
  start: string;
  end: string;
  onChange: (start: string, end: string) => void;
  /** 快捷范围的锚点日期（通常是样本截止日 YYYY-MM-DD） */
  anchorDate?: string;
  placeholder?: string;
};

function parseIso(iso: string): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec((iso || '').trim());
  if (!m) return null;
  return new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])));
}

function toIso(dt: Date): string {
  return dt.toISOString().slice(0, 10);
}

function shiftDays(iso: string, delta: number): string {
  const dt = parseIso(iso) || new Date();
  const out = new Date(Date.UTC(dt.getUTCFullYear(), dt.getUTCMonth(), dt.getUTCDate() + delta));
  return toIso(out);
}

function addMonths(year: number, month0: number, delta: number): { year: number; month0: number } {
  const d = new Date(Date.UTC(year, month0 + delta, 1));
  return { year: d.getUTCFullYear(), month0: d.getUTCMonth() };
}

function buildMonthCells(year: number, month0: number): (string | null)[] {
  const first = new Date(Date.UTC(year, month0, 1));
  const startOffset = first.getUTCDay(); // 0=周日
  const daysInMonth = new Date(Date.UTC(year, month0 + 1, 0)).getUTCDate();
  const cells: (string | null)[] = [];
  for (let i = 0; i < startOffset; i++) cells.push(null);
  for (let day = 1; day <= daysInMonth; day++) {
    cells.push(toIso(new Date(Date.UTC(year, month0, day))));
  }
  while (cells.length % 7 !== 0) cells.push(null);
  return cells;
}

const WEEKDAYS = ['日', '一', '二', '三', '四', '五', '六'];

export function DateRangePickerField({
  start,
  end,
  onChange,
  anchorDate,
  placeholder = '选择开始 ~ 结束日期',
}: DateRangePickerFieldProps) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [draftStart, setDraftStart] = useState<string>('');
  const [hoverIso, setHoverIso] = useState<string>('');

  const initAnchor = useMemo(() => {
    return parseIso(start) || parseIso(end) || parseIso(anchorDate || '') || new Date();
  }, [start, end, anchorDate]);

  const [leftYm, setLeftYm] = useState<{ year: number; month0: number }>(() => {
    const prev = addMonths(initAnchor.getUTCFullYear(), initAnchor.getUTCMonth(), -1);
    return prev;
  });

  const rightYm = useMemo(() => addMonths(leftYm.year, leftYm.month0, 1), [leftYm]);

  useEffect(() => {
    if (!open) return;
    const onDocClick = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false);
        setDraftStart('');
        setHoverIso('');
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false);
        setDraftStart('');
        setHoverIso('');
      }
    };
    document.addEventListener('mousedown', onDocClick);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDocClick);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const openPopover = () => {
    const refDt = parseIso(end) || parseIso(anchorDate || '') || parseIso(start) || new Date();
    setLeftYm(addMonths(refDt.getUTCFullYear(), refDt.getUTCMonth(), -1));
    setDraftStart('');
    setHoverIso('');
    setOpen(true);
  };

  const handlePickDay = (iso: string) => {
    if (!draftStart) {
      setDraftStart(iso);
      setHoverIso(iso);
      return;
    }
    const [a, b] = draftStart <= iso ? [draftStart, iso] : [iso, draftStart];
    onChange(a, b);
    setDraftStart('');
    setHoverIso('');
    setOpen(false);
  };

  const [previewStart, previewEnd] = useMemo(() => {
    if (draftStart && hoverIso) {
      return draftStart <= hoverIso ? [draftStart, hoverIso] : [hoverIso, draftStart];
    }
    if (draftStart) return [draftStart, draftStart];
    return [start, end];
  }, [draftStart, hoverIso, start, end]);

  const applyPreset = (daysBack: number) => {
    const base = (anchorDate || end || toIso(new Date())).slice(0, 10);
    onChange(shiftDays(base, -daysBack), base);
    setDraftStart('');
    setHoverIso('');
    setOpen(false);
  };

  const renderMonth = (ym: { year: number; month0: number }, isLeft: boolean) => {
    const cells = buildMonthCells(ym.year, ym.month0);
    return (
      <div style={{ width: 218 }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
          {isLeft ? (
            <button
              type="button"
              onClick={() => setLeftYm((p) => addMonths(p.year, p.month0, -1))}
              style={{ background: 'transparent', border: 'none', color: '#cbd5e1', cursor: 'pointer', padding: 2 }}
              title="上个月"
            >
              <ChevronLeft size={15} />
            </button>
          ) : (
            <span style={{ width: 19 }} />
          )}
          <strong style={{ fontSize: 12, color: '#f8fafc' }}>
            {ym.year} 年 {ym.month0 + 1} 月
          </strong>
          {!isLeft ? (
            <button
              type="button"
              onClick={() => setLeftYm((p) => addMonths(p.year, p.month0, 1))}
              style={{ background: 'transparent', border: 'none', color: '#cbd5e1', cursor: 'pointer', padding: 2 }}
              title="下个月"
            >
              <ChevronRight size={15} />
            </button>
          ) : (
            <span style={{ width: 19 }} />
          )}
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(7, 1fr)', textAlign: 'center', fontSize: 10, color: '#94a3b8', marginBottom: 4 }}>
          {WEEKDAYS.map((w) => (
            <span key={w}>{w}</span>
          ))}
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(7, 1fr)', gap: '2px 0' }}>
          {cells.map((iso, idx) => {
            if (!iso) return <span key={`e-${idx}`} />;
            const isStart = Boolean(previewStart && iso === previewStart);
            const isEnd = Boolean(previewEnd && iso === previewEnd);
            const inRange = Boolean(previewStart && previewEnd && iso > previewStart && iso < previewEnd);
            const dayNum = Number(iso.slice(8, 10));
            return (
              <button
                key={iso}
                type="button"
                onMouseEnter={() => {
                  if (draftStart) setHoverIso(iso);
                }}
                onClick={() => handlePickDay(iso)}
                style={{
                  height: 26,
                  border: 'none',
                  cursor: 'pointer',
                  fontSize: 11,
                  fontFamily: 'monospace',
                  color: isStart || isEnd ? '#ffffff' : inRange ? '#e0f2fe' : '#e2e8f0',
                  background: isStart || isEnd ? '#2563eb' : inRange ? 'rgba(37, 99, 235, 0.32)' : 'transparent',
                  borderRadius: isStart && isEnd ? 5 : isStart ? '5px 0 0 5px' : isEnd ? '0 5px 5px 0' : 0,
                  fontWeight: isStart || isEnd ? 700 : 400,
                }}
              >
                {dayNum}
              </button>
            );
          })}
        </div>
      </div>
    );
  };

  return (
    <div ref={wrapRef} style={{ position: 'relative', width: 248, flexShrink: 0 }}>
      <div
        role="button"
        tabIndex={0}
        onClick={() => (open ? setOpen(false) : openPopover())}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            if (open) setOpen(false);
            else openPopover();
          }
        }}
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
          padding: '5px 10px',
          borderRadius: 6,
          background: '#0f172a',
          border: open ? '1px solid #3b82f6' : '1px solid #334155',
          color: start && end ? '#f8fafc' : '#94a3b8',
          fontSize: 12,
          fontFamily: 'monospace',
          cursor: 'pointer',
        }}
      >
        <span>{start && end ? `${start}  →  ${end}` : placeholder}</span>
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
          {(start || end) && (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onChange('', '');
              }}
              title="清空范围"
              style={{ background: 'transparent', border: 'none', color: '#94a3b8', cursor: 'pointer', padding: 0, display: 'inline-flex' }}
            >
              <X size={13} />
            </button>
          )}
          <Calendar size={14} style={{ color: '#94a3b8' }} />
        </span>
      </div>

      {open && (
        <div
          style={{
            position: 'absolute',
            left: 0,
            top: '100%',
            marginTop: 6,
            zIndex: 60,
            padding: 12,
            borderRadius: 10,
            background: '#0f172a',
            border: '1px solid #334155',
            boxShadow: '0 14px 36px rgba(0,0,0,0.55)',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 10, paddingBottom: 8, borderBottom: '1px solid #1e293b', flexWrap: 'wrap' }}>
            <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
              {[
                ['当天', 0],
                ['近10天', 10],
                ['近40天', 40],
                ['近90天', 90],
                ['近180天', 180],
              ].map(([label, days]) => (
                <button
                  key={label as string}
                  type="button"
                  onClick={() => applyPreset(days as number)}
                  style={{
                    padding: '2px 8px',
                    borderRadius: 4,
                    border: '1px solid #334155',
                    background: '#1e293b',
                    color: '#cbd5e1',
                    fontSize: 11,
                    cursor: 'pointer',
                  }}
                >
                  {label}
                </button>
              ))}
            </div>
            <span style={{ fontSize: 11, color: draftStart ? '#fbbf24' : '#94a3b8' }}>
              {draftStart ? `已选开始 ${draftStart}，请点结束日` : '点选开始日 → 结束日'}
            </span>
          </div>
          <div style={{ display: 'flex', gap: 16 }}>
            {renderMonth(leftYm, true)}
            {renderMonth(rightYm, false)}
          </div>
        </div>
      )}
    </div>
  );
}
