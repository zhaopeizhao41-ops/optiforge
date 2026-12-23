import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  Box,
  Check,
  Copy,
  Download,
  FileCode2,
  FileSpreadsheet,
  FolderOpen,
  Image as ImageIcon,
  MessageSquare,
  RefreshCw,
  Ruler,
  Search,
  ShieldAlert,
  ShieldCheck,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import { toast } from 'sonner';
import { isDesktopApp, revealPathInExplorer } from './desktop-bridge.js';
import MarkdownMessage from './MarkdownMessage.jsx';
import CompactPopoverSelect from './CompactPopoverSelect.jsx';
import { DxfBlueprintViewer, Mesh3DViewer } from './CadPreviewCanvas.jsx';
import { useLocale } from './i18n.js';

const PILL_SPRING = { type: 'spring', stiffness: 520, damping: 38, mass: 0.7 };
const DOC_EASE = [0.22, 1, 0.36, 1];
const formatBytes = (n) => (n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(2)} MB`);

const CATEGORY_ORDER = ['drawings', 'cad', 'rfq', 'reports', 'optomech', 'out', 'root'];
const STRUCTURED_EXTS = new Set(['.dxf', '.stl', '.step', '.stp', '.csv']);

function JsonTreeNode({ label, value, depth = 0 }) {
  const isObj = value !== null && typeof value === 'object';
  const isArr = Array.isArray(value);
  if (!isObj) {
    const cls = typeof value === 'number'
      ? 'text-[#255290] dark:text-[#6da1f5]'
      : typeof value === 'boolean'
        ? 'text-[#167262] dark:text-[#4dc3ae]'
        : 'text-[var(--st-text)]';
    return (
      <div className="py-0.5 flex items-baseline gap-2 font-mono-tech text-[11.5px]" style={{ paddingLeft: depth * 14 }}>
        {label !== undefined && <span className="text-[var(--st-muted)]">{label}:</span>}
        <span className={`${cls} break-all`}>{typeof value === 'string' ? JSON.stringify(value) : String(value)}</span>
      </div>
    );
  }
  const entries = isArr ? value.map((v, i) => [String(i), v]) : Object.entries(value);
  return (
    <details open={depth < 2} className="font-mono-tech text-[11.5px]" style={{ paddingLeft: depth * 12 }}>
      <summary className="cursor-pointer py-0.5 text-[var(--st-muted)] hover:text-[var(--st-text)]">
        {label !== undefined ? <strong className="text-[var(--st-text)] font-medium mr-1">{label}</strong> : null}
        <span>{isArr ? `[${entries.length}]` : `{${entries.length}}`}</span>
      </summary>
      <div className="border-l border-[var(--st-line)] ml-1.5 pl-1">
        {entries.slice(0, 80).map(([k, v]) => (
          <JsonTreeNode key={k} label={k} value={v} depth={depth + 1} />
        ))}
        {entries.length > 80 && (
          <div className="text-[10.5px] text-[var(--st-muted)] py-0.5 pl-3">… +{entries.length - 80} more</div>
        )}
      </div>
    </details>
  );
}

function fileIcon(item) {
  const ext = item.extension;
  if (item.preview_kind === 'image') return <ImageIcon size={13} className="flex-shrink-0 text-[var(--st-muted)]" />;
  if (ext === '.dxf') return <Ruler size={13} className="flex-shrink-0 text-[#255290] dark:text-[#6da1f5]" />;
  if (['.stl', '.step', '.stp', '.iges', '.igs', '.sldprt', '.sldasm'].includes(ext)) {
    return <Box size={13} className="flex-shrink-0 text-[#167262] dark:text-[#4dc3ae]" />;
  }
  if (ext === '.csv') return <FileSpreadsheet size={13} className="flex-shrink-0 text-[var(--st-muted)]" />;
  return <FileCode2 size={13} className="flex-shrink-0 text-[var(--st-muted)]" />;
}

export default function DeliverablesStage({ sync, resolvedTheme = 'light', onAskAgent = null }) {
  const { locale, t } = useLocale();
  const isEn = locale === 'en';
  const activeProject = sync.engine?.active_project || '';
  const [projects, setProjects] = useState([]);
  const [browseProject, setBrowseProject] = useState(activeProject);
  const [data, setData] = useState(null);
  const [selectedFile, setSelectedFile] = useState(null);
  const [preview, setPreview] = useState(null);
  const [loading, setLoading] = useState(false);
  const [loadingFile, setLoadingFile] = useState(false);
  const [filterKind, setFilterKind] = useState('all'); // 'all' | 'image' | 'cad' | 'report'
  const [query, setQuery] = useState('');
  const [csvQuery, setCsvQuery] = useState('');
  const [csvSort, setCsvSort] = useState({ col: -1, dir: null }); // dir: 'asc' | 'desc' | null
  const [imgZoom, setImgZoom] = useState(1);
  const [jsonRaw, setJsonRaw] = useState(false);
  const [mdRaw, setMdRaw] = useState(false);
  const [copied, setCopied] = useState(false);

  const prevActiveRef = useRef(activeProject);
  const prevRevRef = useRef(sync.engine?.model_revision);
  const projectsAbortRef = useRef(null);
  const listAbortRef = useRef(null);
  const listSeqRef = useRef(0);
  const previewAbortRef = useRef(null);
  const previewSeqRef = useRef(0);
  const activeBlobUrlRef = useRef(null);

  const replacePreview = useCallback((next) => {
    const nextUrl = next?.kind === 'image' && next?.url ? next.url : null;
    if (activeBlobUrlRef.current && activeBlobUrlRef.current !== nextUrl) {
      try { URL.revokeObjectURL(activeBlobUrlRef.current); } catch { /* ignore */ }
    }
    activeBlobUrlRef.current = nextUrl;
    setPreview(next);
  }, []);

  // Only adopt activeProject when the backend active project actually changes
  useEffect(() => {
    if (activeProject && activeProject !== prevActiveRef.current) {
      prevActiveRef.current = activeProject;
      setBrowseProject(activeProject);
    }
  }, [activeProject]);

  // Cleanup all in-flight fetches and blob URLs on unmount
  useEffect(() => () => {
    projectsAbortRef.current?.abort();
    listAbortRef.current?.abort();
    previewAbortRef.current?.abort();
    if (activeBlobUrlRef.current) {
      try { URL.revokeObjectURL(activeBlobUrlRef.current); } catch { /* ignore */ }
      activeBlobUrlRef.current = null;
    }
  }, []);

  const loadProjects = useCallback(async () => {
    projectsAbortRef.current?.abort();
    const controller = new AbortController();
    projectsAbortRef.current = controller;
    try {
      const res = await sync.api.listDeliverableProjects(controller.signal);
      if (controller.signal.aborted) return;
      const list = res.projects || [];
      setProjects(list);
      // Avoid single-project or empty-activeProject lock: pick first available project if none selected
      setBrowseProject((cur) => {
        if (cur) return cur;
        if (activeProject) return activeProject;
        return list[0]?.project_name || '';
      });
    } catch (err) {
      if (controller.signal.aborted || err?.name === 'AbortError') return;
      setProjects([]);
    }
  }, [sync.api, activeProject]);

  const targetProject = browseProject || activeProject || projects[0]?.project_name || '';

  const loadList = useCallback(async (proj, { silent = false } = {}) => {
    listAbortRef.current?.abort();
    const controller = new AbortController();
    listAbortRef.current = controller;
    const seq = ++listSeqRef.current;

    if (!proj) {
      setData({ files: [], _requestedProject: '' });
      setLoading(false);
      return;
    }

    if (!silent) setLoading(true);
    try {
      const res = await sync.api.listDeliverables(proj, controller.signal);
      if (seq !== listSeqRef.current || controller.signal.aborted) return;
      setData({ ...res, _requestedProject: proj });
      if (silent) {
        const nextSet = new Set((res.files || []).map((f) => f.rel_path));
        setSelectedFile((cur) => {
          if (cur && !nextSet.has(cur.rel_path)) {
            replacePreview(null);
            return null;
          }
          return cur;
        });
      }
    } catch (err) {
      if (seq !== listSeqRef.current || controller.signal.aborted || err?.name === 'AbortError') return;
      if (!silent) setData({ files: [], _requestedProject: proj });
    } finally {
      if (seq === listSeqRef.current) setLoading(false);
    }
  }, [sync.api, replacePreview]);

  useEffect(() => {
    loadProjects();
  }, [sync.engine?.service_instance_id, sync.engine?.model_revision, loadProjects]);

  // Reset active file, preview & search ONLY when switching service instance or project — NOT on background revision ticks
  useEffect(() => {
    previewAbortRef.current?.abort();
    previewSeqRef.current += 1;
    setData(null);
    setSelectedFile(null);
    setLoadingFile(false);
    setQuery('');
    setCsvQuery('');
    setCsvSort({ col: -1, dir: null });
    setMdRaw(false);
    replacePreview(null);
    loadList(targetProject);
  }, [sync.engine?.service_instance_id, targetProject, loadList, replacePreview]);

  // On background model_revision increment, silently refresh ONLY if browsing the active project, preserving preview & filters
  useEffect(() => {
    const rev = sync.engine?.model_revision;
    if (rev === prevRevRef.current) return;
    prevRevRef.current = rev;
    if (targetProject && activeProject && targetProject === activeProject) {
      loadList(targetProject, { silent: true });
    }
  }, [sync.engine?.model_revision, targetProject, activeProject, loadList]);

  const openPreview = useCallback(async (item, proj = targetProject) => {
    previewAbortRef.current?.abort();
    const controller = new AbortController();
    previewAbortRef.current = controller;
    const seq = ++previewSeqRef.current;

    setSelectedFile(item);
    setImgZoom(1);
    setJsonRaw(false);
    setMdRaw(false);
    setCsvQuery('');
    setCsvSort({ col: -1, dir: null });
    setLoadingFile(true);

    try {
      if (STRUCTURED_EXTS.has(item.extension)) {
        const res = await sync.api.previewDeliverable(item.rel_path, proj, controller.signal);
        if (seq !== previewSeqRef.current || controller.signal.aborted) return;
        replacePreview(res.preview);
      } else if (['image', 'markdown', 'json', 'text'].includes(item.preview_kind)) {
        const content = await sync.api.readDeliverableContent(item.rel_path, proj, controller.signal);
        if (seq !== previewSeqRef.current || controller.signal.aborted) {
          if (content?.kind === 'image' && content.url) {
            try { URL.revokeObjectURL(content.url); } catch { /* ignore */ }
          }
          return;
        }
        if (item.preview_kind === 'markdown') {
          replacePreview({ ...content, isMarkdown: true });
        } else if (item.preview_kind === 'json') {
          let parsed = null;
          try { parsed = JSON.parse(content.text); } catch { /* fallback raw */ }
          replacePreview({ ...content, isJson: true, parsed });
        } else {
          replacePreview(content);
        }
      } else {
        replacePreview({ kind: 'unsupported', ext: item.extension });
      }
    } catch (err) {
      if (seq !== previewSeqRef.current || controller.signal.aborted || err?.name === 'AbortError') return;
      replacePreview({ kind: 'error', message: err?.message || 'Preview failed' });
    } finally {
      if (seq === previewSeqRef.current) setLoadingFile(false);
    }
  }, [sync.api, targetProject, replacePreview]);

  const files = data?._requestedProject === targetProject ? (data?.files || []) : [];
  const filteredFiles = useMemo(() => {
    const q = query.trim().toLowerCase();
    return files.filter((f) => {
      if (q && !f.name.toLowerCase().includes(q) && !f.rel_path.toLowerCase().includes(q)) return false;
      if (filterKind === 'image') return f.preview_kind === 'image' || f.extension === '.dxf';
      if (filterKind === 'cad') return f.preview_kind === 'cad';
      if (filterKind === 'report') return ['markdown', 'json', 'text'].includes(f.preview_kind);
      return true;
    });
  }, [files, filterKind, query]);

  const groupedFiles = useMemo(() => {
    const map = new Map();
    for (const f of filteredFiles) {
      const cat = f.category || 'root';
      if (!map.has(cat)) map.set(cat, []);
      map.get(cat).push(f);
    }
    const ordered = CATEGORY_ORDER.filter((c) => map.has(c)).map((c) => [c, map.get(c)]);
    for (const [cat, items] of map.entries()) {
      if (!CATEGORY_ORDER.includes(cat)) ordered.push([cat, items]);
    }
    return ordered;
  }, [filteredFiles]);

  // Auto-select ONLY once the freshly loaded directory matches targetProject
  useEffect(() => {
    if (loading || !data || data._requestedProject !== targetProject) return;
    if (selectedFile || !filteredFiles.length) return;
    const preferred = filteredFiles.find((f) => f.extension === '.dxf')
      || filteredFiles.find((f) => f.extension === '.step' || f.extension === '.stp')
      || filteredFiles.find((f) => f.preview_kind === 'markdown')
      || filteredFiles[0];
    if (preferred) openPreview(preferred, targetProject);
  }, [loading, data, targetProject, selectedFile, filteredFiles, openPreview]);

  const catLabel = (cat) => {
    const key = `deliverables.cat_${cat}`;
    const label = t(key);
    return label === key ? cat : label;
  };

  const copyPreviewText = async () => {
    if (!preview?.text) return;
    try {
      await navigator.clipboard.writeText(preview.text);
      setCopied(true);
      toast.success(t('layout.copied'));
      setTimeout(() => setCopied(false), 1400);
    } catch { /* ignore */ }
  };

  const askAgentReview = () => {
    if (!onAskAgent || !selectedFile) return;
    const prompt = isEn
      ? `Review project deliverable "${selectedFile.rel_path}" (${selectedFile.extension}, ${formatBytes(selectedFile.size_bytes)}) in project "${targetProject}" for optical/optomechanical spec compliance, tolerances, and any manufacturing risks.`
      : `请审阅工程「${targetProject}」的交付物「${selectedFile.rel_path}」（${selectedFile.extension}，${formatBytes(selectedFile.size_bytes)}），核对其光学/光机规范符合性、公差完整性与潜在制造风险。`;
    onAskAgent(prompt);
  };

  const projectOptions = useMemo(() => {
    const names = new Set(projects.map((p) => p.project_name));
    if (activeProject) names.add(activeProject);
    if (browseProject) names.add(browseProject);
    return [...names].map((name) => {
      const meta = projects.find((p) => p.project_name === name);
      return {
        value: name,
        label: meta ? `${name} (${meta.total_files})` : name,
      };
    });
  }, [projects, activeProject, browseProject]);

  const filteredCsvRows = useMemo(() => {
    if (preview?.kind !== 'csv_table') return [];
    const rows = preview.rows || [];
    const q = csvQuery.trim().toLowerCase();
    const base = q
      ? rows.filter((row) => row.some((cell) => String(cell ?? '').toLowerCase().includes(q)))
      : rows;
    if (csvSort.col < 0 || !csvSort.dir) return base;
    const mul = csvSort.dir === 'asc' ? 1 : -1;
    return [...base].sort((ra, rb) => {
      const va = String(ra[csvSort.col] ?? '').trim();
      const vb = String(rb[csvSort.col] ?? '').trim();
      const na = va !== '' ? Number(va) : NaN;
      const nb = vb !== '' ? Number(vb) : NaN;
      if (Number.isFinite(na) && Number.isFinite(nb)) return (na - nb) * mul;
      return va.localeCompare(vb, undefined, { numeric: true, sensitivity: 'base' }) * mul;
    });
  }, [preview, csvQuery, csvSort]);

  const toggleCsvSort = (colIdx) => {
    setCsvSort((prev) => {
      if (prev.col !== colIdx) return { col: colIdx, dir: 'asc' };
      if (prev.dir === 'asc') return { col: colIdx, dir: 'desc' };
      return { col: -1, dir: null };
    });
  };

  const formatCsvTableText = () => {
    if (preview?.kind !== 'csv_table') return '';
    const esc = (v) => {
      const s = String(v ?? '');
      return /[",\n\r]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s;
    };
    const lines = [
      (preview.headers || []).map(esc).join(','),
      ...filteredCsvRows.map((row) => row.map(esc).join(',')),
    ];
    return lines.join('\n') + '\n';
  };

  const copyCsvTable = async () => {
    const text = formatCsvTableText();
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      toast.success(t('deliverables.csv_copied', { count: filteredCsvRows.length }));
    } catch { /* ignore */ }
  };

  const downloadCsvTable = () => {
    const text = formatCsvTableText();
    if (!text) return;
    try {
      const blob = new Blob([text], { type: 'text/csv;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = selectedFile?.name || 'optiforge_table.csv';
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch { /* ignore */ }
  };

  return (
    <div className="h-full grid grid-cols-1 md:grid-cols-[324px_1fr] divide-y md:divide-y-0 md:divide-x divide-[var(--st-line)]" data-view="deliverables">
      <div className="flex flex-col min-h-0 bg-[var(--st-panel)]">
        {/* Header with Project Browser Switcher */}
        <div className="h-10 px-2.5 flex items-center justify-between gap-1.5 border-b border-[var(--st-line)] text-xs">
          <div className="min-w-0 flex-1">
            {projectOptions.length >= 1 ? (
              <CompactPopoverSelect
                testId="deliverables-project-select"
                ariaLabel={t('deliverables.project_browser')}
                value={targetProject}
                options={projectOptions}
                onChange={(val) => setBrowseProject(val)}
                placement="bottom"
                align="left"
                maxWidth={210}
              />
            ) : (
              <span className="font-semibold truncate block px-1">{targetProject || t('deliverables.project_browser')}</span>
            )}
          </div>
          <div className="flex items-center gap-0.5 flex-shrink-0">
            {isDesktopApp() && data?.project_dir && (
              <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn" title={t('deliverables.open_dir')} onClick={() => revealPathInExplorer(data.project_dir)}>
                <FolderOpen size={13} />
              </button>
            )}
            <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn" title={t('deliverables.refresh')} onClick={() => { loadProjects(); loadList(targetProject); }} disabled={loading}>
              <RefreshCw size={13} className={loading ? 'animate-spin' : ''} />
            </button>
          </div>
        </div>

        {/* Filter Segmented Control + Search */}
        <div className="px-2.5 py-2 border-b border-[var(--st-line)] space-y-1.5">
          <div className="seg-control !p-0.5 w-full grid grid-cols-4">
            {[
              ['all', t('deliverables.all')],
              ['image', t('deliverables.image')],
              ['cad', t('deliverables.cad')],
              ['report', t('deliverables.report')],
            ].map(([k, lbl]) => (
              <button
                key={k}
                type="button"
                data-deliverables-filter={k}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => setFilterKind(k)}
                className={`seg-item !h-6 !px-1.5 text-[11px] ${filterKind === k ? 'is-active' : ''}`}
              >
                {filterKind === k && <motion.span className="seg-pill-bg" layoutId="deliverables-filter-pill" transition={PILL_SPRING} />}
                <span>{lbl}</span>
              </button>
            ))}
          </div>
          <label className="flex items-center gap-1.5 px-2 h-7 rounded-lg bg-[var(--st-panel)] border border-[var(--st-line-strong)] text-xs">
            <Search size={12} className="text-[var(--st-muted)] flex-shrink-0" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={t('deliverables.search')}
              className="bg-transparent outline-none w-full text-[11.5px]"
            />
          </label>
        </div>

        {/* Category-Grouped Deliverable List */}
        <div className="flex-1 overflow-y-auto p-2 space-y-3 text-xs">
          {!groupedFiles.length ? (
            <div className="py-12 text-center text-[var(--st-muted)]">{loading ? (isEn ? 'Loading files…' : '正在读取交付物…') : t('deliverables.empty')}</div>
          ) : (
            groupedFiles.map(([cat, items]) => (
              <div key={cat} className="space-y-0.5">
                <div className="px-2 py-1 text-[10.5px] font-semibold uppercase tracking-wider text-[var(--st-muted)] flex items-center justify-between">
                  <span>{catLabel(cat)}</span>
                  <span className="font-mono-tech opacity-70">{items.length}</span>
                </div>
                {items.map((item) => {
                  const dotIdx = item.name.lastIndexOf('.');
                  const hasExt = dotIdx > 0 && dotIdx < item.name.length - 1;
                  const stem = hasExt ? item.name.slice(0, dotIdx) : item.name;
                  const ext = hasExt ? item.name.slice(dotIdx) : '';
                  return (
                    <button
                      key={item.rel_path}
                      type="button"
                      title={item.name}
                      data-deliverable-file={item.name}
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => openPreview(item, targetProject)}
                      className={`w-full text-left px-2.5 py-2 rounded-xl flex items-center justify-between gap-2 transition-colors ${
                        selectedFile?.rel_path === item.rel_path ? 'bg-[var(--st-accent-soft)] font-medium' : 'hover:bg-[var(--st-soft)]'
                      }`}
                    >
                      <span className="flex items-center gap-2 min-w-0">
                        {fileIcon(item)}
                        <span className="flex items-baseline min-w-0">
                          <span className="truncate">{stem}</span>
                          {ext && <span className="flex-shrink-0 font-mono-tech text-[10.5px] opacity-80">{ext}</span>}
                        </span>
                      </span>
                      <span className="text-[10px] font-mono-tech text-[var(--st-muted)] flex-shrink-0">{formatBytes(item.size_bytes)}</span>
                    </button>
                  );
                })}
              </div>
            ))
          )}
        </div>
      </div>

      {/* Main Preview Stage */}
      <div className="overflow-auto p-5 text-xs flex flex-col min-h-0">
        {selectedFile && (
          <div className="pb-3 mb-3 border-b border-[var(--st-line)] flex items-center justify-between gap-2 flex-wrap">
            <div className="min-w-0 flex items-center gap-2">
              {fileIcon(selectedFile)}
              <span className="font-semibold text-[13px] truncate">{selectedFile.name}</span>
              <span className="badge-status badge-info font-mono-tech">{selectedFile.rel_path}</span>
              <span className="text-[11px] font-mono-tech text-[var(--st-muted)]">{formatBytes(selectedFile.size_bytes)}</span>
            </div>
            <div className="flex items-center gap-1.5">
              {preview?.text && (
                <button type="button" onMouseDown={(e) => e.preventDefault()} className="chip-btn is-subtle-active !h-7 text-[11px]" onClick={copyPreviewText}>
                  {copied ? <Check size={12} /> : <Copy size={12} />}
                  <span>{copied ? t('layout.copied') : t('deliverables.copy_content')}</span>
                </button>
              )}
              {onAskAgent && (
                <button type="button" onMouseDown={(e) => e.preventDefault()} className="chip-btn is-subtle-active !h-7 text-[11px]" onClick={askAgentReview}>
                  <MessageSquare size={12} />
                  <span>{t('deliverables.ask_agent')}</span>
                </button>
              )}
              {isDesktopApp() && (
                <button type="button" onMouseDown={(e) => e.preventDefault()} className="chip-btn is-subtle-active !h-7 text-[11px]" onClick={() => revealPathInExplorer(selectedFile.abs_path)}>
                  <FolderOpen size={12} />
                  <span>{t('deliverables.reveal')}</span>
                </button>
              )}
            </div>
          </div>
        )}

        <AnimatePresence mode="wait" initial={false}>
          <motion.div
            key={`${targetProject}:${selectedFile?.rel_path || 'none'}`}
            initial={{ opacity: 0, y: 5 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -3 }}
            transition={{ duration: 0.15, ease: DOC_EASE }}
            className="flex-1 min-h-0"
          >
            {!selectedFile ? (
              <div className="h-full flex items-center justify-center text-[var(--st-muted)]">{t('deliverables.pick')}</div>
            ) : loadingFile ? (
              <div className="py-16 text-center text-[var(--st-muted)]">{isEn ? 'Loading preview…' : '正在解析预览…'}</div>
            ) : preview?.kind === 'dxf_vector' ? (
              <DxfBlueprintViewer data={preview} resolvedTheme={resolvedTheme} />
            ) : preview?.kind === 'stl_mesh' ? (
              <Mesh3DViewer data={preview} resolvedTheme={resolvedTheme} />
            ) : preview?.kind === 'step_info' ? (
              <div className="space-y-4" data-testid="step-info-viewer">
                <div className="instrument-sheet p-4 space-y-3">
                  <div className="flex items-center justify-between flex-wrap gap-2">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="font-semibold font-mono-tech text-[13px]">{preview.schema}</span>
                      <span className="badge-status badge-info font-mono-tech" data-testid="step-unit-badge">
                        {t('deliverables.step_units')}: {preview.unit_hint || 'mm'}
                      </span>
                      <span className={`badge-status ${preview.ascii_pure ? 'badge-pass' : 'badge-fail'}`}>
                        {preview.ascii_pure ? <ShieldCheck size={11} /> : <ShieldAlert size={11} />}
                        <span>{preview.ascii_pure ? t('deliverables.ascii_pass') : t('deliverables.ascii_fail')}</span>
                      </span>
                      {preview.assembly_transform_count > 0 && (
                        <span className="badge-status badge-pass font-mono-tech" data-testid="step-xforms-badge">
                          {t('deliverables.step_xforms', { count: preview.assembly_transform_count })}
                        </span>
                      )}
                      {preview.excluded_aux_points > 0 && (
                        <span className="badge-status badge-info font-mono-tech">
                          {t('deliverables.aux_excluded', { count: preview.excluded_aux_points })}
                        </span>
                      )}
                    </div>
                    <span className="text-[11px] font-mono-tech text-[var(--st-muted)]">
                      {isEn
                        ? `${preview.solid_count} solids · ${preview.face_count} faces · ${preview.entity_total} entities`
                        : `${preview.solid_count} 实体 · ${preview.face_count} 面 · ${preview.entity_total} 图元`}
                    </span>
                  </div>

                  {preview.bounds?.size && (
                    <div className="px-3 py-2 rounded-lg bg-[var(--st-soft)]/75 border border-[var(--st-line)] flex items-center justify-between flex-wrap gap-2 text-[11px] font-mono-tech" data-testid="step-bounds-bar">
                      <span className="text-[var(--st-muted)] font-sans font-medium">{t('deliverables.step_bounds')}</span>
                      <span className="text-[var(--st-text)] font-semibold">
                        ΔX {preview.bounds.size[0]} × ΔY {preview.bounds.size[1]} × ΔZ {preview.bounds.size[2]} {preview.unit_hint || 'mm'}
                      </span>
                      <span className="text-[var(--st-muted)]">
                        [{preview.bounds.min.join(', ')}] → [{preview.bounds.max.join(', ')}]
                      </span>
                    </div>
                  )}

                  {preview.products?.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {preview.products.map((p) => (
                        <span key={p} className="badge-status badge-info font-mono-tech">{p}</span>
                      ))}
                    </div>
                  )}
                </div>

                {(preview.solid_mesh?.triangle_count > 0 || preview.wireframe_polylines?.length > 0 || preview.points?.length > 0) && (
                  <Mesh3DViewer data={preview} resolvedTheme={resolvedTheme} />
                )}

                {(preview.assemblies?.length > 0 || preview.solids?.length > 0) && (
                  <div className="instrument-sheet" data-testid="step-assembly-breakdown">
                    <div className="px-4 py-2 border-b border-[var(--st-line)] flex items-center justify-between text-xs">
                      <span className="font-semibold">{t('deliverables.step_assemblies')}</span>
                      <span className="text-[11px] font-mono-tech text-[var(--st-muted)]">
                        {preview.assemblies?.length
                          ? `${preview.assemblies.length} ${isEn ? 'components' : '个装配组件'}`
                          : `${preview.solids.length} ${isEn ? 'solids' : '个实体'}`}
                      </span>
                    </div>
                    <div className="overflow-x-auto max-h-[240px]">
                      <table className="lde-table">
                        <thead>
                          <tr>
                            <th>#</th>
                            <th>{isEn ? 'Component / Solid' : '组件 / 实体'}</th>
                            {preview.assemblies?.length > 0 && (
                              <>
                                <th>{isEn ? 'Solids' : '实体数'}</th>
                                <th>{isEn ? `Origin (${preview.unit_hint || 'mm'})` : `装配原点 (${preview.unit_hint || 'mm'})`}</th>
                                <th>{isEn ? `Bounds ΔX×ΔY×ΔZ` : '尺寸 ΔX×ΔY×ΔZ'}</th>
                              </>
                            )}
                          </tr>
                        </thead>
                        <tbody>
                          {preview.assemblies?.length > 0 ? (
                            preview.assemblies.map((asm, idx) => (
                              <tr key={`${asm.name}-${idx}`}>
                                <td className="font-mono-tech text-[var(--st-muted)]">{idx + 1}</td>
                                <td className="font-semibold font-mono-tech">{asm.name}</td>
                                <td className="font-mono-tech">{asm.solid_count}</td>
                                <td className="font-mono-tech text-[var(--st-muted)]">({asm.origin.join(', ')})</td>
                                <td className="font-mono-tech">
                                  {asm.bounds?.size ? `${asm.bounds.size[0]} × ${asm.bounds.size[1]} × ${asm.bounds.size[2]}` : '—'}
                                </td>
                              </tr>
                            ))
                          ) : (
                            preview.solids.map((sol, idx) => (
                              <tr key={`${sol}-${idx}`}>
                                <td className="font-mono-tech text-[var(--st-muted)]">{idx + 1}</td>
                                <td className="font-semibold font-mono-tech">{sol}</td>
                              </tr>
                            ))
                          )}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
              </div>
            ) : preview?.kind === 'csv_table' ? (
              <div className="instrument-sheet overflow-auto" data-testid="csv-table-viewer">
                <div className="px-4 py-2 border-b border-[var(--st-line)] flex items-center justify-between gap-2 flex-wrap">
                  <span className="text-[11px] font-mono-tech text-[var(--st-muted)]">
                    {filteredCsvRows.length} / {preview.total_rows} {isEn ? 'rows' : '行'} · {(preview.headers || []).length} {isEn ? 'cols' : '列'}{preview.truncated ? (isEn ? ' (capped)' : '（已截断）') : ''}
                  </span>
                  <div className="flex items-center gap-1.5 flex-wrap">
                    <label className="inline-flex items-center gap-1.5 px-2 h-6 rounded-md bg-[var(--st-panel)] border border-[var(--st-line-strong)]">
                      <Search size={11} className="text-[var(--st-muted)]" />
                      <input
                        value={csvQuery}
                        onChange={(e) => setCsvQuery(e.target.value)}
                        placeholder={t('deliverables.csv_filter')}
                        className="bg-transparent text-xs outline-none w-36"
                      />
                    </label>
                    <button
                      type="button"
                      data-action="csv-copy"
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={copyCsvTable}
                      className="chip-btn is-subtle-active !h-6 !px-2 text-[10.5px]"
                    >
                      <Copy size={11} />
                      <span>{t('deliverables.csv_copy')}</span>
                    </button>
                    <button
                      type="button"
                      data-action="csv-download"
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={downloadCsvTable}
                      className="chip-btn is-subtle-active !h-6 !px-2 text-[10.5px]"
                    >
                      <Download size={11} />
                      <span>{t('deliverables.csv_download')}</span>
                    </button>
                  </div>
                </div>
                <table className="lde-table">
                  <thead>
                    <tr>
                      {(preview.headers || []).map((h, i) => {
                        const activeSort = csvSort.col === i ? csvSort.dir : null;
                        return (
                          <th
                            key={i}
                            data-csv-sort-col={i}
                            onClick={() => toggleCsvSort(i)}
                            className="cursor-pointer select-none hover:text-[var(--st-text)]"
                          >
                            <span className="inline-flex items-center gap-1">
                              <span>{h}</span>
                              {activeSort === 'asc'
                                ? <ArrowUp size={10} />
                                : activeSort === 'desc'
                                  ? <ArrowDown size={10} />
                                  : <ArrowUpDown size={10} className="opacity-35" />}
                            </span>
                          </th>
                        );
                      })}
                    </tr>
                  </thead>
                  <tbody>
                    {filteredCsvRows.map((row, rIdx) => (
                      <tr key={rIdx}>
                        {row.map((cell, cIdx) => <td key={cIdx} className="font-mono-tech">{cell}</td>)}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : preview?.kind === 'image' ? (
              <div className="space-y-3">
                <div className="flex items-center justify-end gap-1">
                  <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn" title={isEn ? 'Zoom out' : '缩小'} onClick={() => setImgZoom((z) => Math.max(0.5, z - 0.25))}><ZoomOut size={14} /></button>
                  <button type="button" onMouseDown={(e) => e.preventDefault()} className="chip-btn is-subtle-active tabular-nums" onClick={() => setImgZoom(1)}>{Math.round(imgZoom * 100)}%</button>
                  <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn" title={isEn ? 'Zoom in' : '放大'} onClick={() => setImgZoom((z) => Math.min(3, z + 0.25))}><ZoomIn size={14} /></button>
                </div>
                <img
                  src={preview.url}
                  alt={selectedFile.name}
                  style={{ transform: `scale(${imgZoom})`, transformOrigin: 'top left' }}
                  className="max-w-full rounded-xl border border-[var(--st-line)] transition-transform"
                />
              </div>
            ) : preview?.kind === 'text' ? (
              preview.isMarkdown ? (
                <div className="max-w-[860px] instrument-sheet" data-testid="markdown-report-viewer">
                  <div className="px-4 py-2 border-b border-[var(--st-line)] flex items-center justify-between gap-2">
                    <span className="text-[11px] font-mono-tech text-[var(--st-muted)]">
                      Markdown · {String(preview.text || '').split(/\r?\n/).length} {isEn ? 'lines' : '行'}
                    </span>
                    <div className="seg-control !p-0.5">
                      {[
                        [false, t('deliverables.md_rich')],
                        [true, t('deliverables.md_raw')],
                      ].map(([rawFlag, lbl]) => (
                        <button
                          key={String(rawFlag)}
                          type="button"
                          data-md-mode={rawFlag ? 'raw' : 'rich'}
                          onMouseDown={(e) => e.preventDefault()}
                          onClick={() => setMdRaw(rawFlag)}
                          className={`seg-item !h-5 !px-2 text-[10.5px] ${mdRaw === rawFlag ? 'is-active' : ''}`}
                        >
                          {mdRaw === rawFlag && <motion.span className="seg-pill-bg" layoutId="deliverables-md-mode-pill" transition={PILL_SPRING} />}
                          <span>{lbl}</span>
                        </button>
                      ))}
                    </div>
                  </div>
                  {mdRaw ? (
                    <pre className="p-4 whitespace-pre-wrap break-words font-mono-tech text-[11.5px] leading-relaxed">{preview.text}</pre>
                  ) : (
                    <div className="p-5">
                      <MarkdownMessage text={preview.text} />
                    </div>
                  )}
                </div>
              ) : preview.isJson && preview.parsed !== null ? (
                <div className="max-w-[860px] instrument-sheet">
                  <div className="px-4 py-2 border-b border-[var(--st-line)] flex items-center justify-between">
                    <span className="text-[11px] font-mono-tech text-[var(--st-muted)]">{isEn ? 'JSON Inspector' : 'JSON 结构查看器'}</span>
                    <button type="button" onMouseDown={(e) => e.preventDefault()} className="chip-btn is-subtle-active !h-6 text-[10.5px]" onClick={() => setJsonRaw((v) => !v)}>
                      {jsonRaw ? (isEn ? 'Tree View' : '树状视图') : (isEn ? 'Raw JSON' : '原始 JSON')}
                    </button>
                  </div>
                  {jsonRaw ? (
                    <pre className="p-4 whitespace-pre-wrap break-words font-mono-tech text-[11.5px] leading-relaxed">{preview.text}</pre>
                  ) : (
                    <div className="p-4 overflow-auto max-h-[560px]">
                      <JsonTreeNode value={preview.parsed} />
                    </div>
                  )}
                </div>
              ) : (
                <pre className="max-w-[860px] whitespace-pre-wrap break-words font-mono-tech text-[12px] leading-relaxed p-4 rounded-2xl bg-[var(--st-panel)] border border-[var(--st-line)]">{preview.text}</pre>
              )
            ) : preview?.kind === 'error' ? (
              <div className="p-4 rounded-xl bg-[var(--st-soft)] border border-[var(--st-line)] text-[#ef4444]">
                {preview.message}
              </div>
            ) : (
              <div className="h-full flex flex-col items-center justify-center gap-3 text-[var(--st-muted)]">
                <span>{selectedFile.name} ({preview?.ext || selectedFile.extension})</span>
                {isDesktopApp() && (
                  <button type="button" className="chip-btn is-active h-8 px-3" onClick={() => revealPathInExplorer(selectedFile.abs_path)}>
                    <FolderOpen size={13} /> {t('deliverables.reveal')}
                  </button>
                )}
              </div>
            )}
          </motion.div>
        </AnimatePresence>
      </div>
    </div>
  );
}
