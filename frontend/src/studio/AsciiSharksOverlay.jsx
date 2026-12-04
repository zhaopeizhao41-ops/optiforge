import React, { useEffect, useRef } from 'react';
import { motion } from 'motion/react';
import { OceanEngine } from './ascii-sharks/engine.js';

const DEFAULT_STAGE_SHARKS = [
  { kind: 'classic', size: 0.94 },
  { kind: 'mako', size: 0.74 },
  { kind: 'hammerhead', size: 0.66 },
];

export default function AsciiSharksOverlay({
  phase = 'hidden',
  theme = 'light',
  sharks = DEFAULT_STAGE_SHARKS,
  fish,
  opacity = 0.48,
  clearCentre = true,
  pointer = true,
  stage = 'full',
  contain = false,
  onDeparted,
  className = '',
  testId = 'ascii-sharks-canvas',
}) {
  const canvasRef = useRef(null);
  const engineRef = useRef(null);
  const onDepartedRef = useRef(onDeparted);
  onDepartedRef.current = onDeparted;

  const fading = phase === 'fading' || phase === 'departing';
  const active = phase === 'swimming' || fading;

  useEffect(() => {
    if (!active || !canvasRef.current) {
      if (engineRef.current) {
        engineRef.current.destroy();
        engineRef.current = null;
      }
      return undefined;
    }

    let engine = null;
    try {
      engine = new OceanEngine(canvasRef.current, sharks, {
        fish,
        theme,
        stage,
        clearCentre,
        pointer,
        contain,
        onDeparted: () => onDepartedRef.current?.(),
      });
      if (fading) {
        engine.setDeparting(true);
      }
      engineRef.current = engine;
    } catch {
      engineRef.current = null;
    }

    return () => {
      engine?.destroy();
      if (engineRef.current === engine) {
        engineRef.current = null;
      }
    };
    // Intentionally recreate engine only when mounting/unmounting active ocean
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active]);

  useEffect(() => {
    engineRef.current?.setTheme(theme);
  }, [theme]);

  useEffect(() => {
    if (!engineRef.current || !active) return;
    engineRef.current.setDeparting(fading);
  }, [fading, active]);

  if (!active) return null;

  return (
    <motion.div
      data-shark-phase={phase}
      initial={{ opacity: 0 }}
      animate={{ opacity: fading ? 0 : opacity }}
      transition={{ duration: fading ? 0.85 : 0.45, ease: [0.22, 1, 0.36, 1] }}
      className={`pointer-events-none select-none overflow-hidden ${className}`}
      aria-hidden="true"
    >
      <canvas
        ref={canvasRef}
        data-testid={testId}
        className="w-full h-full block"
      />
    </motion.div>
  );
}
