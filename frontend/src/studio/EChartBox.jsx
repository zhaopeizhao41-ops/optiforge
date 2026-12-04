import React, { forwardRef, useEffect, useImperativeHandle, useRef } from 'react';
import * as echarts from 'echarts';

const EChartBox = forwardRef(function EChartBox(
  { option, height = 340, className = '', ariaLabel = 'Optical Chart', onPointClick = null },
  ref,
) {
  const hostRef = useRef(null);
  const chartRef = useRef(null);
  const clickHandlerRef = useRef(onPointClick);
  clickHandlerRef.current = onPointClick;

  useImperativeHandle(ref, () => ({
    exportPng(filename = 'optiforge-chart.png', backgroundColor = '#ffffff') {
      const chart = chartRef.current;
      if (!chart) return false;
      try {
        const url = chart.getDataURL({
          type: 'png',
          pixelRatio: 2.5,
          backgroundColor,
        });
        const a = document.createElement('a');
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
        return true;
      } catch {
        return false;
      }
    },
  }), []);

  useEffect(() => {
    const node = hostRef.current;
    if (!node) return undefined;
    const dpr = typeof window !== 'undefined' ? Math.min(window.devicePixelRatio || 2, 2.5) : 2;
    const chart = echarts.init(node, null, { renderer: 'canvas', devicePixelRatio: dpr });
    chartRef.current = chart;
    chart.on('click', (params) => {
      clickHandlerRef.current?.(params);
    });

    let rafId = 0;
    const ro = new ResizeObserver(() => {
      if (rafId) cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => {
        if (chartRef.current && node.clientWidth > 0 && node.clientHeight > 0) {
          chartRef.current.resize();
        }
      });
    });
    ro.observe(node);

    return () => {
      if (rafId) cancelAnimationFrame(rafId);
      ro.disconnect();
      chart.dispose();
      chartRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (chartRef.current && option) {
      chartRef.current.setOption(option, { notMerge: true, lazyUpdate: false });
    }
  }, [option]);

  return (
    <div
      ref={hostRef}
      role="img"
      aria-label={ariaLabel}
      className={`w-full ${className}`}
      style={height === 'auto' ? undefined : { height: typeof height === 'number' ? `${height}px` : height, minHeight: 200 }}
    />
  );
});

export default EChartBox;
