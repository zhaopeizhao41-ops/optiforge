import React, { useEffect, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import {
  AlertCircle,
  ArrowUp,
  Brain,
  Check,
  ChevronRight,
  Copy,
  RefreshCw,
  Square,
  Wrench,
} from 'lucide-react';

const PANEL_EASE = [0.22, 1, 0.36, 1];

function ShimmerText({ children, active = true, className = '' }) {
  return (
    <span className={`${active ? 'studio-shimmer-text' : ''} ${className}`}>
      {children}
    </span>
  );
}

/**
 * Collapsible AI Reasoning / Thinking disclosure modeled on Vercel AI Elements <Reasoning>.
 * Auto-expands while thinking streams, then auto-collapses smoothly once response text begins
 * (always toggleable by the user).
 */
export function ThinkingDisclosure({
  thought = '',
  isThinking = false,
  durationMs = null,
  locale = 'zh',
}) {
  const [open, setOpen] = useState(Boolean(isThinking));
  const [userToggled, setUserToggled] = useState(false);
  const [liveSec, setLiveSec] = useState(0);

  useEffect(() => {
    if (isThinking && !userToggled) {
      setOpen(true);
    } else if (!isThinking && !userToggled) {
      const id = setTimeout(() => setOpen(false), 180);
      return () => clearTimeout(id);
    }
    return undefined;
  }, [isThinking, userToggled]);

  useEffect(() => {
    if (!isThinking) return undefined;
    const t0 = Date.now();
    const id = setInterval(() => {
      setLiveSec(Math.max(1, Math.round((Date.now() - t0) / 1000)));
    }, 500);
    return () => clearInterval(id);
  }, [isThinking]);

  if (!thought && !isThinking) return null;

  const isEn = locale === 'en';
  const settledSec = durationMs && durationMs > 0 ? Math.max(0.1, durationMs / 1000).toFixed(1) : null;
  const headerText = isThinking
    ? isEn
      ? `Thinking${liveSec > 0 ? ` (${liveSec}s)` : '…'}`
      : `正在思考方案${liveSec > 0 ? ` (${liveSec}s)` : '…'}`
    : settledSec
      ? isEn
        ? `Thought for ${settledSec}s`
        : `已完成思考 · ${settledSec}s`
      : isEn
        ? 'Reasoning trace'
        : '推理过程';

  return (
    <div className="rounded-xl border border-[var(--st-line)] bg-[var(--st-soft)]/55 overflow-hidden">
      <button
        type="button"
        onMouseDown={(e) => e.preventDefault()}
        onClick={() => {
          setUserToggled(true);
          setOpen((v) => !v);
        }}
        className="w-full h-7 px-2.5 flex items-center justify-between gap-2 text-[11px] font-medium text-[var(--st-muted)] hover:text-[var(--st-text)] transition-colors cursor-pointer"
      >
        <span className="inline-flex items-center gap-1.5 min-w-0">
          <Brain size={12} className={isThinking ? 'text-[#3b82f6] animate-pulse flex-shrink-0' : 'flex-shrink-0'} />
          <ShimmerText active={isThinking} className="truncate">
            {headerText}
          </ShimmerText>
        </span>
        <ChevronRight
          size={12}
          className={`flex-shrink-0 transition-transform duration-150 ${open ? 'rotate-90' : ''}`}
        />
      </button>

      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            key="thought-body"
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.18, ease: PANEL_EASE }}
            className="overflow-hidden"
          >
            <div className="px-2.5 pb-2.5 pt-0.5">
              <div className="border-l-2 border-[var(--st-line)] pl-2.5 text-[11.5px] leading-[1.6] text-[var(--st-muted)] whitespace-pre-wrap break-words max-h-[180px] overflow-y-auto">
                {thought}
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

/**
 * Collapsible Chain-of-Thought Tool Execution stepper modeled on AI Elements <ChainOfThought> & <Tool>.
 */
export function ToolExecutionTimeline({ toolCalls = [], locale = 'zh' }) {
  const hasRunning = toolCalls.some((tc) => tc.status === 'running' || tc.status === 'pending' || tc.status === 'in_progress');
  const hasError = toolCalls.some((tc) => tc.status === 'failed' || tc.status === 'error');
  const [open, setOpen] = useState(hasRunning || hasError);
  const [userToggled, setUserToggled] = useState(false);

  useEffect(() => {
    if (!userToggled) {
      if (hasRunning || hasError) setOpen(true);
    }
  }, [hasRunning, hasError, userToggled]);

  if (!toolCalls.length) return null;

  const isEn = locale === 'en';
  const summaryText = hasRunning
    ? isEn
      ? `Running ${toolCalls.length} optical tool${toolCalls.length > 1 ? 's' : ''}…`
      : `正在执行 ${toolCalls.length} 项工具调用…`
    : isEn
      ? `${toolCalls.length} tool step${toolCalls.length > 1 ? 's' : ''} completed`
      : `已完成 ${toolCalls.length} 步工具调用`;

  return (
    <div className="rounded-xl border border-[var(--st-line)] bg-[var(--st-soft)]/55 overflow-hidden">
      <button
        type="button"
        onMouseDown={(e) => e.preventDefault()}
        onClick={() => {
          setUserToggled(true);
          setOpen((v) => !v);
        }}
        className="w-full h-7 px-2.5 flex items-center justify-between gap-2 text-[11px] font-medium text-[var(--st-muted)] hover:text-[var(--st-text)] transition-colors cursor-pointer"
      >
        <span className="inline-flex items-center gap-1.5 min-w-0">
          {hasRunning ? (
            <span className="status-dot dot-warn animate-pulse" />
          ) : hasError ? (
            <AlertCircle size={12} className="text-[#ef4444] flex-shrink-0" />
          ) : (
            <Wrench size={11} className="text-[#10b981] flex-shrink-0" />
          )}
          <ShimmerText active={hasRunning} className="truncate">
            {summaryText}
          </ShimmerText>
        </span>
        <ChevronRight
          size={12}
          className={`flex-shrink-0 transition-transform duration-150 ${open ? 'rotate-90' : ''}`}
        />
      </button>

      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            key="tools-body"
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.18, ease: PANEL_EASE }}
            className="overflow-hidden"
          >
            <div className="px-2.5 pb-2 pt-0.5 space-y-1">
              {toolCalls.map((tc, idx) => {
                const running = tc.status === 'running' || tc.status === 'pending' || tc.status === 'in_progress';
                const err = tc.status === 'failed' || tc.status === 'error';
                const isLast = idx === toolCalls.length - 1;
                return (
                  <div key={tc.id || idx} className="relative flex items-center justify-between gap-2 pl-4 py-0.5 text-[11px]">
                    {!isLast && (
                      <span
                        aria-hidden="true"
                        className="absolute left-[5px] top-[14px] bottom-[-6px] w-px bg-[var(--st-line)]"
                      />
                    )}
                    <span
                      aria-hidden="true"
                      className={`absolute left-[2px] top-[7px] w-[7px] h-[7px] rounded-full ${
                        running
                          ? 'bg-[#f59e0b] animate-pulse'
                          : err
                            ? 'bg-[#ef4444]'
                            : 'bg-[#10b981]'
                      }`}
                    />
                    <span className="font-mono-tech text-[var(--st-text)] truncate">{tc.title}</span>
                    {typeof tc.duration_ms === 'number' && tc.duration_ms > 0 ? (
                      <span className="text-[10px] font-mono-tech text-[var(--st-muted)] flex-shrink-0 tabular-nums">
                        {tc.duration_ms < 1000 ? `${tc.duration_ms} ms` : `${(tc.duration_ms / 1000).toFixed(1)} s`}
                      </span>
                    ) : (
                      <span className="text-[10px] font-mono-tech text-[var(--st-muted)] flex-shrink-0">
                        {running ? 'running' : err ? 'error' : 'done'}
                      </span>
                    )}
                  </div>
                );
              })}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

export function fmtTok(n, empty = '') {
  const num = Number(n || 0);
  if (!Number.isFinite(num) || num <= 0) return empty;
  if (num >= 1_000_000_000) return `${(num / 1_000_000_000).toFixed(2)}B`;
  if (num >= 1_000_000) return `${(num / 1_000_000).toFixed(2)}M`;
  if (num >= 1_000) return `${(num / 1_000).toFixed(1)}K`;
  return String(Math.round(num));
}

/**
 * Editorial action toolbar rendered beneath assistant responses with tactile Copy & Retry triggers.
 */
export function MessageActionBar({
  content = '',
  usage = null,
  onRetry = null,
  isLatest = false,
  locale = 'zh',
}) {
  const [copied, setCopied] = useState(false);
  const isEn = locale === 'en';
  const tokLabel = usage?.total_tokens ? `${fmtTok(usage.total_tokens)} tok` : '';

  const onCopy = async () => {
    if (!content) return;
    try {
      await navigator.clipboard.writeText(content);
      setCopied(true);
      setTimeout(() => setCopied(false), 1400);
    } catch {
      /* ignore */
    }
  };

  return (
    <div
      className={`flex items-center justify-between gap-2 pt-1 text-[10.5px] text-[var(--st-muted)] transition-opacity duration-150 ${
        isLatest ? 'opacity-90' : 'opacity-0 group-hover/msg:opacity-95 focus-within:opacity-95'
      }`}
    >
      <div className="flex items-center gap-1">
        {content && (
          <motion.button
            type="button"
            whileHover={{ scale: 1.03 }}
            whileTap={{ scale: 0.94 }}
            onMouseDown={(e) => e.preventDefault()}
            onClick={onCopy}
            className="chip-btn !h-6 !px-2 text-[10.5px]"
            aria-label={isEn ? 'Copy Markdown' : '复制 Markdown'}
          >
            <AnimatePresence mode="wait" initial={false}>
              {copied ? (
                <motion.span
                  key="ok"
                  initial={{ scale: 0.7, opacity: 0 }}
                  animate={{ scale: 1, opacity: 1 }}
                  exit={{ scale: 0.7, opacity: 0 }}
                  transition={{ duration: 0.14 }}
                  className="inline-flex items-center gap-1 text-[#10b981]"
                >
                  <Check size={11} />
                  <span>{isEn ? 'Copied' : '已复制'}</span>
                </motion.span>
              ) : (
                <motion.span
                  key="cp"
                  initial={{ scale: 0.85, opacity: 0 }}
                  animate={{ scale: 1, opacity: 1 }}
                  exit={{ scale: 0.85, opacity: 0 }}
                  transition={{ duration: 0.14 }}
                  className="inline-flex items-center gap-1"
                >
                  <Copy size={11} />
                  <span>{isEn ? 'Copy' : '复制'}</span>
                </motion.span>
              )}
            </AnimatePresence>
          </motion.button>
        )}
        {onRetry && (
          <motion.button
            type="button"
            whileHover={{ scale: 1.03 }}
            whileTap={{ scale: 0.94 }}
            onMouseDown={(e) => e.preventDefault()}
            onClick={onRetry}
            className="chip-btn !h-6 !px-2 text-[10.5px]"
            aria-label={isEn ? 'Regenerate' : '重新生成'}
          >
            <RefreshCw size={10.5} />
            <span>{isEn ? 'Retry' : '重试'}</span>
          </motion.button>
        )}
      </div>

      {tokLabel && (
        <span className="font-mono-tech text-[10px] text-[var(--st-muted)] tabular-nums">
          {tokLabel}
          {usage?.input_tokens > 0 && usage?.output_tokens > 0
            ? ` (${fmtTok(usage.input_tokens)}/${fmtTok(usage.output_tokens)})`
            : ''}
        </span>
      )}
    </div>
  );
}

/**
 * Tactile precision circular Send / Stop composer button modeled on Linear, ChatGPT & AI Elements.
 */
export function SendStopButton({
  busy = false,
  disabled = false,
  onSend,
  onStop,
  sendLabel = 'Send',
  stopLabel = 'Stop',
}) {
  const isEmpty = !busy && disabled;
  return (
    <motion.button
      type="button"
      data-testid="agent-send-stop-btn"
      aria-label={busy ? stopLabel : sendLabel}
      title={busy ? stopLabel : sendLabel}
      disabled={isEmpty}
      whileHover={isEmpty ? undefined : { y: -0.5, scale: 1.04 }}
      whileTap={isEmpty ? undefined : { scale: 0.92 }}
      onMouseDown={(e) => e.preventDefault()}
      onClick={busy ? onStop : onSend}
      className={`tactile-send-circle relative w-7 h-7 rounded-full inline-flex items-center justify-center flex-shrink-0 ${
        busy ? 'is-stop' : isEmpty ? 'is-empty' : 'is-ready'
      }`}
    >
      <AnimatePresence mode="wait" initial={false}>
        {busy ? (
          <motion.span
            key="stop-ico"
            initial={{ scale: 0.7, opacity: 0 }}
            animate={{ scale: 1, opacity: 1 }}
            exit={{ scale: 0.7, opacity: 0 }}
            transition={{ duration: 0.12 }}
            className="inline-flex items-center justify-center"
          >
            <Square size={9.5} className="fill-current" />
          </motion.span>
        ) : (
          <motion.span
            key="send-ico"
            initial={{ scale: 0.75, opacity: 0 }}
            animate={{ scale: 1, opacity: 1 }}
            exit={{ scale: 0.75, opacity: 0 }}
            transition={{ duration: 0.12 }}
            className="inline-flex items-center justify-center"
          >
            <ArrowUp size={14} strokeWidth={2.3} />
          </motion.span>
        )}
      </AnimatePresence>
    </motion.button>
  );
}
