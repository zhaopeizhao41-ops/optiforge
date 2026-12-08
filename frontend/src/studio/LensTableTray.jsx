import React, { useMemo, useState } from 'react';
import { flexRender, getCoreRowModel, getFilteredRowModel, getSortedRowModel, useReactTable } from '@tanstack/react-table';
import { ArrowUpDown, Check, Copy, FileText, MessageSquare, Search, X } from 'lucide-react';
import { toast } from 'sonner';
import { useLocale } from './i18n.js';
import { lookupOpticalGlass } from './optical-metrics.js';

const fmtNum = (value) => {
  if (value === 'Infinity') return '∞';
  if (value === '-Infinity') return '−∞';
  if (typeof value === 'number') return value.toLocaleString('en-US', { useGrouping: false, maximumFractionDigits: 5 });
  return value ?? '—';
};

const dfmDotCls = (status) => (status === 'critical' ? 'dot-fail' : status === 'warn' ? 'dot-warn' : 'dot-pass');

export default function LensTableTray({ sync, selected, onSelect, onClose, dfm = null, onAskAgent = null }) {
  const { locale, t } = useLocale();
  const isEn = locale === 'en';
  const model = sync.snapshot?.model;
  const surfaces = model?.surfaces || [];
  const last = surfaces.at(-1)?.index;
  const [globalFilter, setGlobalFilter] = useState('');
  const [quickFilter, setQuickFilter] = useState('all'); // 'all' | 'glass' | 'dfm'
  const [sorting, setSorting] = useState([]);
  const [copiedMode, setCopiedMode] = useState('');

  const dfmBySurface = useMemo(() => {
    const map = new Map();
    if (dfm?.status === 'success') {
      for (const el of dfm.elements || []) {
        map.set(el.front_surface, el);
      }
    }
    return map;
  }, [dfm]);

  const filteredData = useMemo(() => {
    if (quickFilter === 'glass') {
      return surfaces.filter((s) => {
        const m = String(s.material || '').trim().toUpperCase();
        return m && m !== 'AIR';
      });
    }
    if (quickFilter === 'dfm') {
      return surfaces.filter((s) => {
        const d = dfmBySurface.get(s.index);
        return d && (d.status === 'critical' || d.status === 'warn');
      });
    }
    return surfaces;
  }, [surfaces, quickFilter, dfmBySurface]);

  const columns = useMemo(() => [
    {
      accessorKey: 'index',
      header: isEn ? 'Surf' : '面',
      cell: (info) => {
        const row = info.row.original;
        const elDfm = dfmBySurface.get(row.index);
        return (
          <span className="inline-flex items-center gap-1.5 font-semibold font-mono-tech">
            {elDfm && <span className={`status-dot ${dfmDotCls(elDfm.status)}`} title={`DFM ${elDfm.label}: ${elDfm.status.toUpperCase()}`} />}
            <span>S{row.index}</span>
            {row.is_stop && <span className="badge-status badge-warn">STOP</span>}
            {row.index === 0 && <span className="badge-status badge-info">OBJ</span>}
            {row.index === last && <span className="badge-status badge-info">IMA</span>}
          </span>
        );
      },
    },
    { accessorKey: 'comment', header: isEn ? 'Comment' : '备注', cell: (info) => info.getValue() || '—' },
    { accessorKey: 'type', header: isEn ? 'Type' : '面型', cell: (info) => String(info.getValue() || 'Standard').split('.').at(-1) },
    { accessorKey: 'radius', header: `${isEn ? 'Radius' : '半径'} (${model?.units || 'mm'})`, cell: (info) => <span className="font-mono-tech">{fmtNum(info.getValue())}</span> },
    { accessorKey: 'thickness', header: `${isEn ? 'Thickness' : '厚度'} (${model?.units || 'mm'})`, cell: (info) => <span className="font-mono-tech">{fmtNum(info.getValue())}</span> },
    {
      accessorKey: 'material',
      header: isEn ? 'Glass' : '材料',
      cell: (info) => {
        const mat = info.getValue() || 'AIR';
        if (mat === 'AIR') return <span className="text-[var(--st-muted)] font-mono-tech">AIR</span>;
        const g = lookupOpticalGlass(mat);
        return (
          <span
            className="badge-status badge-info font-mono-tech"
            title={g ? `${g.name} (${g.catalog}) · nd=${g.nd.toFixed(4)} · Vd=${g.vd.toFixed(2)}` : mat}
          >
            {mat}
          </span>
        );
      },
    },
    { accessorKey: 'semi_diameter', header: isEn ? 'Semi-Dia' : '半口径', cell: (info) => <span className="font-mono-tech">{fmtNum(info.getValue())}</span> },
    { accessorKey: 'conic', header: isEn ? 'Conic' : '圆锥 k', cell: (info) => <span className="font-mono-tech">{fmtNum(info.getValue())}</span> },
    {
      id: 'solves',
      header: isEn ? 'Solve' : '求解',
      accessorFn: (row) => `${row.radius_solve || 'Fixed'} / ${row.thickness_solve || 'Fixed'}`,
    },
  ], [last, model?.units, isEn, dfmBySurface]);

  const table = useReactTable({
    data: filteredData,
    columns,
    state: { globalFilter, sorting },
    onGlobalFilterChange: setGlobalFilter,
    onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    getSortedRowModel: getSortedRowModel(),
  });

  const selectedSurfObj = surfaces.find((s) => s.index === selected) || null;
  const askSelectedSurface = () => {
    if (!onAskAgent || !selectedSurfObj) return;
    const s = selectedSurfObj;
    const prompt = isEn
      ? `Inspect surface S${s.index} (${s.comment || s.type}, R=${fmtNum(s.radius)}, T=${fmtNum(s.thickness)}, Mat=${s.material || 'AIR'}, SD=${fmtNum(s.semi_diameter)}) from the LDE table and check its aberration/DFM impact.`
      : `请分析处方表中 S${s.index}（${s.comment || s.type}，R=${fmtNum(s.radius)}，T=${fmtNum(s.thickness)}，材料=${s.material || 'AIR'}，半口径=${fmtNum(s.semi_diameter)}）的像差与可制造性影响。`;
    onAskAgent(prompt);
  };

  const copyCsv = async () => {
    const header = ['Surface', 'Comment', 'Type', 'Radius', 'Thickness', 'Material', 'SemiDiameter', 'Conic'];
    const lines = [header.join(','), ...surfaces.map((s) => [
      `S${s.index}`, JSON.stringify(s.comment || ''), s.type, s.radius, s.thickness, s.material || 'AIR', s.semi_diameter, s.conic,
    ].join(','))];
    try {
      await navigator.clipboard.writeText(lines.join('\n'));
      setCopiedMode('csv');
      toast.success(t('layout.csv_copied', { count: surfaces.length }));
      setTimeout(() => setCopiedMode(''), 1600);
    } catch { /* ignore */ }
  };

  const copyMarkdown = async () => {
    const u = model?.units || 'mm';
    const lines = [
      `| Surf | Comment | Type | Radius (${u}) | Thickness (${u}) | Glass | Semi-Dia | Conic |`,
      '| :--- | :--- | :--- | ---: | ---: | :--- | ---: | ---: |',
      ...surfaces.map((s) => `| S${s.index}${s.is_stop ? ' (STOP)' : ''} | ${s.comment || '—'} | ${String(s.type || 'Standard').split('.').at(-1)} | ${fmtNum(s.radius)} | ${fmtNum(s.thickness)} | ${s.material || 'AIR'} | ${fmtNum(s.semi_diameter)} | ${fmtNum(s.conic)} |`),
    ];
    try {
      await navigator.clipboard.writeText(lines.join('\n'));
      setCopiedMode('md');
      toast.success(t('layout.md_copied'));
      setTimeout(() => setCopiedMode(''), 1600);
    } catch { /* ignore */ }
  };

  return (
    <div className="h-full flex flex-col bg-[var(--st-panel)]">
      <div className="h-9 px-3 flex items-center justify-between border-b border-[var(--st-line)] flex-shrink-0 gap-2">
        <div className="flex items-center gap-2 text-xs min-w-0">
          <span className="font-semibold">{t('layout.lde')}</span>
          <span className="text-[var(--st-muted)] font-mono-tech tabular-nums">{t('layout.surface_count', { count: surfaces.length })}</span>
          <div className="hidden sm:flex items-center gap-0.5 ml-1">
            {[
              ['all', t('layout.all_surfaces')],
              ['glass', t('layout.glass_only')],
              ...(dfm?.status === 'success' ? [['dfm', t('layout.dfm_issues')]] : []),
            ].map(([k, lbl]) => (
              <button
                key={k}
                type="button"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => setQuickFilter(k)}
                className={`chip-btn !h-5 !px-1.5 text-[10.5px] ${quickFilter === k ? 'is-subtle-active' : ''}`}
              >
                {lbl}
              </button>
            ))}
          </div>
        </div>
        <div className="flex items-center gap-1.5 flex-shrink-0">
          <label className="inline-flex items-center gap-1.5 px-2 h-6 rounded-md bg-[var(--st-panel)] border border-[var(--st-line-strong)]">
            <Search size={11} className="text-[var(--st-muted)]" />
            <input
              value={globalFilter}
              onChange={(e) => setGlobalFilter(e.target.value)}
              placeholder={t('layout.search_surface')}
              className="bg-transparent text-xs outline-none w-28"
            />
          </label>
          {onAskAgent && selectedSurfObj && (
            <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn" title={`${t('layout.ask_surface_agent')} (S${selectedSurfObj.index})`} onClick={askSelectedSurface}>
              <MessageSquare size={13} />
            </button>
          )}
          <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn" title={t('layout.copy_csv')} disabled={!surfaces.length} onClick={copyCsv}>
            {copiedMode === 'csv' ? <Check size={13} /> : <Copy size={13} />}
          </button>
          <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn" title={t('layout.copy_md')} disabled={!surfaces.length} onClick={copyMarkdown}>
            {copiedMode === 'md' ? <Check size={13} /> : <FileText size={13} />}
          </button>
          <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn" title="Close LDE" onClick={onClose}>
            <X size={14} />
          </button>
        </div>
      </div>
      {!surfaces.length ? (
        <div className="flex-1 flex items-center justify-center text-xs text-[var(--st-muted)]">{t('layout.no_surfaces')}</div>
      ) : (
        <div className="flex-1 min-h-0 overflow-auto">
          <table className="lde-table">
            <thead>
              {table.getHeaderGroups().map((hg) => (
                <tr key={hg.id}>
                  {hg.headers.map((header) => (
                    <th
                      key={header.id}
                      onClick={header.column.getToggleSortingHandler()}
                      className="cursor-pointer select-none hover:text-[var(--st-text)]"
                    >
                      <span className="inline-flex items-center gap-1">
                        {flexRender(header.column.columnDef.header, header.getContext())}
                        {header.column.getIsSorted() && <ArrowUpDown size={10} className="opacity-70" />}
                      </span>
                    </th>
                  ))}
                </tr>
              ))}
            </thead>
            <tbody>
              {table.getRowModel().rows.map((row) => (
                <tr
                  key={row.id}
                  className={selected === row.original.index ? 'is-selected' : ''}
                  onClick={() => onSelect(row.original.index)}
                >
                  {row.getVisibleCells().map((cell) => (
                    <td key={cell.id}>{flexRender(cell.column.columnDef.cell, cell.getContext())}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
