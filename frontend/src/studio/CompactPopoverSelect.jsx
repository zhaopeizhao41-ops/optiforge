import React, { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { AnimatePresence, motion } from 'motion/react';
import { Check, ChevronDown } from 'lucide-react';

const POPOVER_EASE = [0.22, 1, 0.36, 1];

export default function CompactPopoverSelect({
  value,
  options = [],
  onChange,
  ariaLabel = '',
  testId = '',
  placement = 'top',
  align = 'left',
  maxWidth = 180,
  menuMinWidth = 220,
  prefixLabel = '',
}) {
  const [open, setOpen] = useState(false);
  const [menuPos, setMenuPos] = useState({ side: placement, left: 12, top: 0, bottom: 0, maxWidth: 320, maxHeight: 320 });
  const rootRef = useRef(null);
  const btnRef = useRef(null);
  const menuRef = useRef(null);

  const selectedOption = useMemo(
    () => options.find((o) => String(o.value) === String(value)) || options[0] || null,
    [options, value],
  );

  const computeMenuPos = () => {
    const btn = btnRef.current;
    if (!btn) return null;
    const rect = btn.getBoundingClientRect();
    const vp = window.visualViewport;
    const vpLeft = vp?.offsetLeft || 0;
    const vpTop = vp?.offsetTop || 0;
    const vpW = vp?.width || window.innerWidth;
    const vpH = vp?.height || window.innerHeight;
    const margin = 12;
    const clampedMaxW = Math.min(320, Math.max(160, vpW - margin * 2));
    const estW = Math.min(clampedMaxW, Math.max(menuMinWidth, Math.round(rect.width)));
    const preferredLeft = align === 'right' ? Math.round(rect.right - estW) : Math.round(rect.left);
    const left = Math.max(vpLeft + margin, Math.min(preferredLeft, vpLeft + vpW - estW - margin));

    const below = Math.max(0, vpTop + vpH - 12 - rect.bottom - 6);
    const above = Math.max(0, rect.top - (vpTop + 12) - 6);
    let side = placement === 'bottom' ? 'bottom' : 'top';
    if (side === 'top' && above < 160 && below > above) side = 'bottom';
    if (side === 'bottom' && below < 160 && above > below) side = 'top';
    const availableH = side === 'top' ? above : below;

    return {
      side,
      left,
      top: Math.round(rect.bottom + 6),
      bottom: Math.round(vpH - rect.top + 6),
      maxWidth: clampedMaxW,
      maxHeight: Math.min(320, Math.max(120, Math.floor(availableH))),
    };
  };

  useEffect(() => {
    if (!open) return undefined;
    const updatePos = () => {
      const next = computeMenuPos();
      if (next) setMenuPos(next);
    };
    const raf = requestAnimationFrame(updatePos);
    const onPointerDown = (e) => {
      if (
        rootRef.current && !rootRef.current.contains(e.target)
        && (!menuRef.current || !menuRef.current.contains(e.target))
      ) {
        setOpen(false);
      }
    };
    const onKeyDown = (e) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        setOpen(false);
        btnRef.current?.focus();
      }
    };
    window.addEventListener('pointerdown', onPointerDown);
    window.addEventListener('keydown', onKeyDown);
    window.addEventListener('resize', updatePos);
    window.addEventListener('scroll', updatePos, true);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener('pointerdown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('resize', updatePos);
      window.removeEventListener('scroll', updatePos, true);
    };
  }, [open, placement, align, menuMinWidth]);

  const portalTarget = typeof document !== 'undefined'
    ? (rootRef.current?.closest('dialog') || document.getElementById('optiforge-soft-studio') || document.body)
    : null;

  const menuNode = (
    <AnimatePresence>
      {open && (
        <motion.div
          ref={menuRef}
          role="listbox"
          aria-label={ariaLabel}
          data-testid={testId ? `${testId}-menu` : undefined}
          style={{
            position: 'fixed',
            left: menuPos.left,
            top: menuPos.side === 'bottom' ? menuPos.top : 'auto',
            bottom: menuPos.side === 'top' ? menuPos.bottom : 'auto',
            minWidth: Math.min(menuMinWidth, menuPos.maxWidth),
            maxWidth: menuPos.maxWidth,
            maxHeight: menuPos.maxHeight,
            zIndex: 145,
            transformOrigin: menuPos.side === 'bottom' ? 'top center' : 'bottom center',
          }}
          initial={{ opacity: 0, y: menuPos.side === 'bottom' ? -5 : 6, scale: 0.97 }}
          animate={{ opacity: 1, y: 0, scale: 1 }}
          exit={{ opacity: 0, y: menuPos.side === 'bottom' ? -3 : 4, scale: 0.98 }}
          transition={{ duration: 0.15, ease: POPOVER_EASE }}
          className="overflow-y-auto p-1 rounded-xl bg-[var(--st-panel)] border border-[var(--st-line-strong)] shadow-[var(--st-glass-shadow)]"
        >
          {options.map((opt) => {
            const active = String(opt.value) === String(selectedOption?.value ?? '');
            return (
              <button
                key={opt.value}
                type="button"
                role="option"
                aria-selected={active}
                data-option-value={opt.value}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => {
                  setOpen(false);
                  btnRef.current?.blur();
                  if (String(opt.value) !== String(value)) {
                    onChange?.(opt.value);
                  }
                }}
                className={`w-full text-left px-2.5 py-1.5 rounded-lg flex items-start justify-between gap-2 text-[11px] cursor-pointer transition-colors ${
                  active
                    ? 'bg-[var(--st-accent-soft)] text-[var(--st-text)] font-medium'
                    : 'text-[var(--st-text)]/90 hover:bg-[var(--st-soft)]'
                }`}
              >
                <div className="min-w-0 flex-1">
                  <div className="font-mono-tech leading-snug break-words">{opt.name || opt.value}</div>
                  {opt.description && opt.description !== opt.value && opt.description !== opt.name && (
                    <div className="text-[9.5px] text-[var(--st-muted)] leading-tight mt-0.5 break-words">
                      {opt.description}
                    </div>
                  )}
                </div>
                <div className="flex items-center gap-1.5 flex-shrink-0 mt-0.5">
                  {opt.badge && (
                    <span className="text-[9.5px] font-mono-tech px-1.5 py-0.5 rounded bg-[var(--st-soft)] text-[var(--st-muted)] border border-[var(--st-line)]">
                      {opt.badge}
                    </span>
                  )}
                  {active && <Check size={12} className="text-[var(--st-text)]" />}
                </div>
              </button>
            );
          })}
        </motion.div>
      )}
    </AnimatePresence>
  );

  return (
    <div ref={rootRef} className="relative inline-flex min-w-0">
      <button
        ref={btnRef}
        type="button"
        data-testid={testId || undefined}
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={() => {
          if (open) {
            setOpen(false);
          } else {
            const next = computeMenuPos();
            if (next) setMenuPos(next);
            setOpen(true);
          }
        }}
        onMouseDown={(e) => {
          // Avoid leaving keyboard focus rectangle after pointer click
          e.preventDefault();
        }}
        style={{ maxWidth }}
        className={`h-6 px-2 rounded-md bg-[var(--st-soft)] border text-[10.5px] font-mono-tech text-[var(--st-text)] inline-flex items-center gap-1.5 cursor-pointer transition-colors ${
          open ? 'border-[var(--st-muted)]/60 bg-[var(--st-tint)]' : 'border-[var(--st-line)] hover:border-[var(--st-muted)]/45'
        }`}
      >
        {prefixLabel && (
          <span className="text-[9.5px] text-[var(--st-muted)] flex-shrink-0">{prefixLabel}</span>
        )}
        <span className="truncate">{selectedOption?.name || value || '—'}</span>
        <ChevronDown
          size={11}
          className={`flex-shrink-0 text-[var(--st-muted)] transition-transform duration-150 ${open ? 'rotate-180' : ''}`}
        />
      </button>

      {portalTarget ? createPortal(menuNode, portalTarget) : menuNode}
    </div>
  );
}
