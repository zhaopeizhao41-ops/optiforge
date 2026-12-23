import React, { useEffect, useRef, useState } from 'react';
import { CornerDownLeft, Eraser, RotateCcw, ShieldAlert, Terminal } from 'lucide-react';
import { stripAnsi } from './terminal-utils.js';
import { useLocale } from './i18n.js';

export default function TerminalPane({ sync, initialCommand = '', disabled = false }) {
  const { t } = useLocale();
  const isDisabled = disabled || sync?.capabilities?.terminal === false;
  const quickCommands = [
    [t('term.check_env'), 'node -v; python --version'],
    [t('term.service_env'), '$env:OPTIFORGE_SERVICE_FILE'],
    ['Codex ACP', 'npx -y @agentclientprotocol/codex-acp --help'],
  ];
  const [chunks, setChunks] = useState([]);
  const [status, setStatus] = useState('connecting');
  const [cwd, setCwd] = useState('');
  const [cmd, setCmd] = useState(initialCommand || '');

  useEffect(() => {
    if (initialCommand) setCmd(initialCommand);
  }, [initialCommand]);
  const [history, setHistory] = useState([]);
  const [histIdx, setHistIdx] = useState(-1);
  const wsRef = useRef(null);
  const bottomRef = useRef(null);

  useEffect(() => {
    if (isDisabled) {
      setStatus('disabled');
      return undefined;
    }
    const token = sync.api.getSession()?.token;
    if (!token || typeof window === 'undefined' || typeof window.WebSocket !== 'function') {
      setStatus('unavailable');
      return undefined;
    }
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new window.WebSocket(`${proto}//${window.location.host}/ws/terminal?token=${encodeURIComponent(token)}`);
    wsRef.current = ws;

    ws.onopen = () => setStatus('connected');
    ws.onmessage = (event) => {
      let msg;
      try { msg = JSON.parse(event.data); } catch { return; }
      if (msg.type === 'ready') {
        setCwd(msg.cwd || '');
        setChunks((msg.scrollback || []).map((c, i) => ({
          id: `init-${i}`,
          stream: c.stream || 'stdout',
          text: stripAnsi(c.data),
        })));
      } else if (msg.type === 'output') {
        const text = stripAnsi(msg.data);
        if (text) {
          setChunks((prev) => [...prev.slice(-199), { id: `${Date.now()}-${Math.random()}`, stream: msg.stream || 'stdout', text }]);
        }
      } else if (msg.type === 'restarted') {
        setChunks([{ id: `rst-${Date.now()}`, stream: 'meta', text: `[终端已重启] ${msg.cwd || ''}\n` }]);
      }
    };
    ws.onerror = () => setStatus('error');
    ws.onclose = () => setStatus('closed');

    return () => {
      wsRef.current = null;
      try { ws.close(); } catch { /* ignore */ }
    };
  }, [sync.engine?.service_instance_id, isDisabled]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: 'end' });
  }, [chunks.length]);

  const sendLine = (raw) => {
    const line = String(raw ?? '').trim();
    if (!line || !wsRef.current || wsRef.current.readyState !== 1) return;
    setChunks((prev) => [...prev.slice(-199), { id: `in-${Date.now()}`, stream: 'input', text: `> ${line}\n` }]);
    wsRef.current.send(JSON.stringify({ type: 'input', data: `${line}\r\n` }));
    setHistory((prev) => [line, ...prev.filter((x) => x !== line)].slice(0, 30));
    setHistIdx(-1);
  };

  if (isDisabled) {
    return (
      <div className="flex-1 min-h-0 flex items-center justify-center p-5 bg-[var(--st-bg)]" data-testid="terminal-disabled-notice">
        <div className="instrument-sheet max-w-[320px] w-full p-4 space-y-2.5 text-center">
          <div className="flex justify-center">
            <span className="badge-status badge-warn inline-flex items-center gap-1.5">
              <ShieldAlert size={12} />
              <span>{t('term.disabled_badge')}</span>
            </span>
          </div>
          <div className="text-[12.5px] font-semibold text-[var(--st-text)]">
            {t('term.disabled_title')}
          </div>
          <p className="text-[11px] text-[var(--st-muted)] leading-relaxed">
            {t('term.disabled_desc')}
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="flex-1 min-h-0 flex flex-col">
      {/* Quick-launch chips & controls */}
      <div className="px-3 py-2 border-b border-[var(--st-line)] flex items-center justify-between gap-1.5 flex-shrink-0 flex-wrap">
        <div className="flex items-center gap-1 flex-wrap">
          {quickCommands.map(([label, command]) => (
            <button
              key={label}
              type="button"
              onClick={() => sendLine(command)}
              className="chip-btn is-subtle-active !h-6 !px-2 text-[11px]"
              title={command}
            >
              {label}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-0.5">
          <button
            type="button"
            className="icon-btn !w-6 !h-6"
            title={t('term.clear')}
            onClick={() => {
              setChunks([]);
              if (wsRef.current?.readyState === 1) wsRef.current.send(JSON.stringify({ type: 'clear' }));
            }}
          >
            <Eraser size={12} />
          </button>
          <button
            type="button"
            className="icon-btn !w-6 !h-6"
            title={t('term.restart')}
            onClick={() => {
              if (wsRef.current?.readyState === 1) wsRef.current.send(JSON.stringify({ type: 'restart' }));
            }}
          >
            <RotateCcw size={12} />
          </button>
        </div>
      </div>

      {/* Console output */}
      <div className="flex-1 min-h-0 overflow-y-auto p-3 font-mono text-[11px] leading-relaxed bg-[var(--st-bg)] select-text">
        <div className="flex items-center gap-1.5 text-[10px] text-[var(--st-muted)] mb-2 pb-1.5 border-b border-[var(--st-line)]">
          <Terminal size={11} />
          <span className="truncate">{cwd || t('term.cwd_default')}</span>
          <span className={`ml-auto status-dot ${status === 'connected' ? 'dot-pass' : status === 'connecting' ? 'dot-warn' : 'dot-fail'}`} />
        </div>
        {!chunks.length ? (
          <div className="text-[var(--st-muted)] text-[11px]">
            {t('term.empty_hint')}
          </div>
        ) : (
          <pre className="whitespace-pre-wrap break-words font-mono text-[11px] leading-relaxed">
            {chunks.map((c) => (
              <span
                key={c.id}
                className={
                  c.stream === 'stderr' ? 'text-[#ef4444]'
                    : c.stream === 'input' ? 'font-semibold text-[var(--st-text)]'
                      : c.stream === 'meta' ? 'text-[var(--st-muted)]'
                        : 'text-[var(--st-text)]/90'
                }
              >
                {c.text}
              </span>
            ))}
          </pre>
        )}
        <div ref={bottomRef} />
      </div>

      {/* Command input */}
      <form
        className="p-2.5 border-t border-[var(--st-line)] bg-[var(--st-panel)] flex items-center gap-1.5 flex-shrink-0"
        onSubmit={(e) => {
          e.preventDefault();
          sendLine(cmd);
          setCmd('');
        }}
      >
        <span className="text-xs font-mono text-[var(--st-muted)] pl-1">&gt;</span>
        <input
          value={cmd}
          onChange={(e) => setCmd(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'ArrowUp' && history.length) {
              e.preventDefault();
              const nextIdx = Math.min(history.length - 1, histIdx + 1);
              setHistIdx(nextIdx);
              setCmd(history[nextIdx]);
            } else if (e.key === 'ArrowDown' && histIdx >= 0) {
              e.preventDefault();
              const nextIdx = histIdx - 1;
              setHistIdx(nextIdx);
              setCmd(nextIdx >= 0 ? history[nextIdx] : '');
            }
          }}
          placeholder={t('term.placeholder')}
          className="flex-1 min-w-0 h-7 bg-transparent font-mono text-[11px] text-[var(--st-text)] placeholder:text-[var(--st-muted)] outline-none"
        />
        <button
          type="submit"
          disabled={!cmd.trim() || status !== 'connected'}
          className="chip-btn is-active !h-7 !px-2 text-[11px] disabled:opacity-40"
        >
          <CornerDownLeft size={11} />
        </button>
      </form>
    </div>
  );
}
