import React, { useEffect } from 'react';
import { Command } from 'cmdk';
import { getViewLabels, useLocale } from './i18n.js';

export default function CommandPalette({ open, onOpenChange, actions }) {
  const { locale } = useLocale();
  const isEn = locale === 'en';
  const viewLabels = getViewLabels(locale);
  const {
    surfaces,
    canCollaborate,
    canImportModel,
    viewMode = '2d',
    setView,
    onSelectSurface,
    onToggleLde,
    onToggleInspector,
    onToggleAgent,
    onToggleViewMode,
    onToggleRays,
    onOpenGlassMap,
    onOpenAnalysisTab,
    onOpenAnalysisHistory,
    onApply3dPreset,
    onOpenShortcuts,
    onToggleTheme,
    onToggleLocale,
    onOpenModel,
    onRefresh,
    onOpenHistory,
  } = actions;

  useEffect(() => {
    const onKeyDown = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        onOpenChange(!open);
      } else if (e.key === 'Escape' && open) {
        onOpenChange(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, onOpenChange]);

  if (!open) return null;

  const run = (fn) => {
    fn();
    onOpenChange(false);
  };

  return (
    <div className="cmdk-overlay" onClick={() => onOpenChange(false)}>
      <div className="cmdk-dialog" onClick={(e) => e.stopPropagation()}>
        <Command label={isEn ? 'OptiForge Command Palette' : 'OptiForge 命令面板'}>
          <Command.Input autoFocus className="cmdk-input" placeholder={isEn ? 'Jump to S1, switch view, toggle LDE or language…' : '跳转表面 S1、切换视图、开关处方表或语言…'} />
          <Command.List className="cmdk-list">
            <Command.Empty className="p-4 text-xs text-[var(--st-muted)] text-center">{isEn ? 'No matches' : '无匹配项'}</Command.Empty>

            <Command.Group heading={isEn ? 'Views & Panels' : '视图与面板'} className="cmdk-group">
              {Object.entries(viewLabels).map(([key, label]) => {
                if (key === 'workflow' && !canCollaborate) return null;
                return (
                  <Command.Item key={key} className="cmdk-item" onSelect={() => run(() => setView(key))}>
                    <span>{isEn ? `View: ${label}` : `视图：${label}`}</span>
                  </Command.Item>
                );
              })}
              <Command.Item className="cmdk-item" onSelect={() => run(onToggleLde)}><span>{isEn ? 'Toggle LDE Table (L)' : '开关处方表 (L)'}</span></Command.Item>
              <Command.Item className="cmdk-item" onSelect={() => run(onToggleInspector)}><span>{isEn ? 'Toggle Inspector (I)' : '开关属性面板 (I)'}</span></Command.Item>
              <Command.Item className="cmdk-item" onSelect={() => run(onToggleAgent)}><span>{isEn ? 'Toggle Agent Hub (A)' : '开关 Agent 侧栏 (A)'}</span></Command.Item>
              {onToggleViewMode && (
                <Command.Item className="cmdk-item" onSelect={() => run(onToggleViewMode)}>
                  <span>{isEn ? `Switch to ${viewMode === '3d' ? '2D Section' : '3D Solid'} View (3)` : `切换至 ${viewMode === '3d' ? '2D 截面' : '3D 实体'}光路 (3)`}</span>
                </Command.Item>
              )}
              {onToggleRays && (
                <Command.Item className="cmdk-item" onSelect={() => run(onToggleRays)}>
                  <span>{isEn ? 'Toggle Real Ray Tracing (R)' : '开关实时光线追迹 (R)'}</span>
                </Command.Item>
              )}
              {onOpenGlassMap && (
                <Command.Item className="cmdk-item" onSelect={() => run(onOpenGlassMap)}>
                  <span>{isEn ? 'Open Abbe Glass Map & Power Table (G)' : '打开阿贝玻璃图与光焦度表 (G)'}</span>
                </Command.Item>
              )}
            </Command.Group>

            {(onOpenAnalysisTab || onApply3dPreset) && (
              <Command.Group heading={isEn ? 'Optical Analysis & 3D Camera' : '像质模块与 3D 视角'} className="cmdk-group">
                {onOpenAnalysisTab && [
                  ['mtf', isEn ? 'Analysis: Polychromatic FFT MTF' : '像质：MTF 调制传递函数'],
                  ['wavefront', isEn ? 'Analysis: Wavefront OPD & Strehl' : '像质：波前 OPD 与 Strehl'],
                  ['spot', isEn ? 'Analysis: Spot Diagrams' : '像质：点列图 (Spot Diagram)'],
                  ['ray_fan', isEn ? 'Analysis: Transverse Ray Fan' : '像质：光线像差扇 (Ray Fan)'],
                  ['field_curvature', isEn ? 'Analysis: Field Curvature & Distortion' : '像质：场曲与畸变'],
                  ['paraxial', isEn ? 'Analysis: Per-Surface Paraxial & RAID Table (P)' : '像质：逐面近轴光线与光焦度表 (P)'],
                ].map(([tid, label]) => (
                  <Command.Item key={tid} className="cmdk-item" onSelect={() => run(() => onOpenAnalysisTab(tid))}>
                    <span>{label}</span>
                  </Command.Item>
                ))}
                {onOpenAnalysisHistory && (
                  <Command.Item className="cmdk-item" onSelect={() => run(onOpenAnalysisHistory)}>
                    <span>{isEn ? 'Analysis: A/B Revision Comparison' : '像质：历史修订 A/B 定量对比'}</span>
                  </Command.Item>
                )}
                {onApply3dPreset && [
                  ['iso', isEn ? '3D Camera: Isometric View' : '3D 视角：等轴测'],
                  ['side_yz', isEn ? '3D Camera: YZ Meridional Side' : '3D 视角：YZ 子午侧视'],
                  ['top_xz', isEn ? '3D Camera: XZ Sagittal Top' : '3D 视角：XZ 弧矢俯视'],
                  ['front_z', isEn ? '3D Camera: Front Optical Axis' : '3D 视角：光轴正视'],
                ].map(([pid, label]) => (
                  <Command.Item key={pid} className="cmdk-item" onSelect={() => run(() => onApply3dPreset(pid))}>
                    <span>{label}</span>
                  </Command.Item>
                ))}
              </Command.Group>
            )}

            <Command.Group heading={isEn ? 'Actions' : '操作'} className="cmdk-group">
              {canImportModel && <Command.Item className="cmdk-item" onSelect={() => run(onOpenModel)}><span>{isEn ? 'Open Model (.zmx / .zos)' : '打开模型 (.zmx / .zos)'}</span></Command.Item>}
              <Command.Item className="cmdk-item" onSelect={() => run(onRefresh)}><span>{isEn ? 'Refresh Model' : '刷新模型'}</span></Command.Item>
              <Command.Item className="cmdk-item" onSelect={() => run(onOpenHistory)}><span>{isEn ? 'History' : '操作历史'}</span></Command.Item>
              {onOpenShortcuts && <Command.Item className="cmdk-item" onSelect={() => run(onOpenShortcuts)}><span>{isEn ? 'Keyboard Shortcuts (?)' : '键盘快捷键 (?)'}</span></Command.Item>}
              {onToggleLocale && <Command.Item className="cmdk-item" onSelect={() => run(onToggleLocale)}><span>{isEn ? 'Switch Language (中文 / English)' : '切换中英文 (ZH / EN)'}</span></Command.Item>}
              <Command.Item className="cmdk-item" onSelect={() => run(onToggleTheme)}><span>{isEn ? 'Toggle Dark / Light Theme' : '切换深色 / 浅色'}</span></Command.Item>
            </Command.Group>

            {surfaces.length > 0 && (
              <Command.Group heading={isEn ? 'Surfaces' : '表面'} className="cmdk-group">
                {surfaces.map((s) => (
                  <Command.Item
                    key={s.index}
                    className="cmdk-item"
                    value={`S${s.index} ${s.comment || ''} ${s.material || 'AIR'}`}
                    onSelect={() => run(() => {
                      onSelectSurface(s.index);
                      setView('layout');
                    })}
                  >
                    <span>S{s.index} · {s.comment || (s.is_stop ? (isEn ? 'Stop' : '光阑') : (isEn ? 'Surface' : '表面'))}</span>
                    <span className="text-xs text-[var(--st-muted)]">{s.material || 'AIR'}</span>
                  </Command.Item>
                ))}
              </Command.Group>
            )}
          </Command.List>
        </Command>
      </div>
    </div>
  );
}
