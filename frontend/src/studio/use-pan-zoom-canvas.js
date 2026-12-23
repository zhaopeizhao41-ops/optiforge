import { useEffect, useRef, useState } from 'react';

/**
 * Shared ResizeObserver + non-passive wheel + pointer-capture drag hook
 * for interactive 2D/3D CAD and optical viewport canvases.
 */
export function usePanZoomCanvas({
  initialSize = { width: 760, height: 480 },
  onWheel,
  onDrag,
  onClick,
  onHover,
  onLeave,
  onDoubleClick,
  canStartDrag,
  hoverDuringDrag = false,
  clickThreshold = 4,
} = {}) {
  const hostRef = useRef(null);
  const canvasRef = useRef(null);
  const dragRef = useRef(null);
  const sizeRef = useRef(initialSize);
  const [size, setSize] = useState(initialSize);
  sizeRef.current = size;

  const handlersRef = useRef(null);
  handlersRef.current = {
    onWheel,
    onDrag,
    onClick,
    onHover,
    onLeave,
    onDoubleClick,
    canStartDrag,
    hoverDuringDrag,
    clickThreshold,
  };

  useEffect(() => {
    const el = hostRef.current;
    if (!el) return undefined;
    const update = () => {
      const r = el.getBoundingClientRect();
      if (r.width > 20 && r.height > 20) {
        setSize({ width: Math.round(r.width), height: Math.round(r.height) });
      }
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;
    const handleWheel = (e) => {
      if (!e.deltaY || !Number.isFinite(e.deltaY)) return;
      e.preventDefault();
      const rect = canvas.getBoundingClientRect();
      handlersRef.current.onWheel?.(e, {
        mx: e.clientX - rect.left,
        my: e.clientY - rect.top,
        size: sizeRef.current,
      });
    };
    canvas.addEventListener('wheel', handleWheel, { passive: false });
    return () => canvas.removeEventListener('wheel', handleWheel);
  }, []);

  const releaseDrag = (e, emitClick) => {
    const d = dragRef.current;
    if (!d || d.id !== e.pointerId) return;
    dragRef.current = null;
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    if (emitClick && !d.moved && handlersRef.current.onClick) {
      const rect = e.currentTarget.getBoundingClientRect();
      handlersRef.current.onClick(e, { mx: e.clientX - rect.left, my: e.clientY - rect.top });
    }
  };

  const canvasHandlers = {
    onPointerDown: (e) => {
      const check = handlersRef.current.canStartDrag;
      if (check && check(e) === false) return;
      dragRef.current = {
        id: e.pointerId,
        startX: e.clientX,
        startY: e.clientY,
        lastX: e.clientX,
        lastY: e.clientY,
        moved: false,
        pan: e.button === 2 || e.shiftKey,
      };
      e.currentTarget.setPointerCapture(e.pointerId);
    },
    onPointerMove: (e) => {
      const h = handlersRef.current;
      const d = dragRef.current;
      const draggingThis = Boolean(d && d.id === e.pointerId);
      if (draggingThis) {
        const dx = e.clientX - d.lastX;
        const dy = e.clientY - d.lastY;
        if (Math.hypot(e.clientX - d.startX, e.clientY - d.startY) > h.clickThreshold) {
          d.moved = true;
        }
        d.lastX = e.clientX;
        d.lastY = e.clientY;
        h.onDrag?.({ dx, dy, pan: d.pan, event: e });
      }
      if (h.onHover && (h.hoverDuringDrag || !draggingThis)) {
        const rect = e.currentTarget.getBoundingClientRect();
        h.onHover(e, { mx: e.clientX - rect.left, my: e.clientY - rect.top });
      }
    },
    onPointerUp: (e) => releaseDrag(e, true),
    onPointerCancel: (e) => releaseDrag(e, false),
    onPointerLeave: (e) => handlersRef.current.onLeave?.(e),
    onDoubleClick: (e) => handlersRef.current.onDoubleClick?.(e),
  };

  return { hostRef, canvasRef, size, canvasHandlers };
}
