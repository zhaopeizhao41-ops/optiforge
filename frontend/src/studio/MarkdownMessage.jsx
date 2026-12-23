import React, { useMemo, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { AlertCircle, AlertTriangle, Check, Copy, Info, Lightbulb, Sparkles } from 'lucide-react';
import { parseRichMarkdown } from './markdown-parser.js';

const CODE_TOKEN_RE = /(\/\/.*$|#.*$)|("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)|\b(const|let|var|function|return|import|from|export|default|if|else|for|while|async|await|def|class|try|except|with|as|pass|True|False|None|true|false|null)\b|\b(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)\b/gm;

function highlightCodeLine(line, lineKey) {
  const parts = [];
  let lastIdx = 0;
  CODE_TOKEN_RE.lastIndex = 0;
  let m;
  let tokIdx = 0;
  while ((m = CODE_TOKEN_RE.exec(line)) !== null) {
    if (m.index > lastIdx) {
      parts.push(line.slice(lastIdx, m.index));
    }
    const [full, comment, str, kw, num] = m;
    let cls = '';
    if (comment) cls = 'text-[var(--st-muted)] italic';
    else if (str) cls = 'text-[#059669] dark:text-[#34d399]';
    else if (kw) cls = 'text-[#2563eb] dark:text-[#60a5fa] font-medium';
    else if (num) cls = 'text-[#d97706] dark:text-[#fbbf24]';
    parts.push(
      <span key={`${lineKey}-${tokIdx++}`} className={cls}>
        {full}
      </span>,
    );
    lastIdx = m.index + full.length;
  }
  if (lastIdx < line.length) {
    parts.push(line.slice(lastIdx));
  }
  return parts.length ? parts : ' ';
}

function CodeBlock({ lang, code, unclosed }) {
  const [copied, setCopied] = useState(false);

  const onCopy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1400);
    } catch {
      /* ignore clipboard denial */
    }
  };

  const lines = useMemo(() => String(code ?? '').split('\n'), [code]);

  return (
    <div className="agent-code-card rounded-xl border border-[var(--st-line)] bg-[var(--st-bg)] overflow-hidden my-2">
      <div className="h-7 px-2.5 flex items-center justify-between border-b border-[var(--st-line)] bg-[var(--st-soft)]/75 text-[10.5px] font-mono-tech text-[var(--st-muted)]">
        <span className="inline-flex items-center gap-1.5">
          <span>{lang || 'text'}</span>
          {unclosed && <span className="status-dot dot-warn animate-pulse" />}
        </span>
        <button
          type="button"
          onMouseDown={(e) => e.preventDefault()}
          onClick={onCopy}
          className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md hover:bg-[var(--st-tint)] text-[var(--st-muted)] hover:text-[var(--st-text)] transition-colors cursor-pointer"
          aria-label="Copy code"
        >
          <AnimatePresence mode="wait" initial={false}>
            {copied ? (
              <motion.span
                key="ok"
                initial={{ scale: 0.75, opacity: 0 }}
                animate={{ scale: 1, opacity: 1 }}
                exit={{ scale: 0.75, opacity: 0 }}
                transition={{ duration: 0.14 }}
                className="inline-flex items-center gap-1 text-[#10b981]"
              >
                <Check size={11} />
                <span>Copied</span>
              </motion.span>
            ) : (
              <motion.span
                key="copy"
                initial={{ scale: 0.85, opacity: 0 }}
                animate={{ scale: 1, opacity: 1 }}
                exit={{ scale: 0.85, opacity: 0 }}
                transition={{ duration: 0.14 }}
                className="inline-flex items-center gap-1"
              >
                <Copy size={11} />
                <span>Copy</span>
              </motion.span>
            )}
          </AnimatePresence>
        </button>
      </div>
      <pre className="p-2.5 overflow-x-auto text-[11.5px] leading-[1.55] font-mono-tech text-[var(--st-text)]">
        {lines.map((line, idx) => (
          <div key={idx}>{highlightCodeLine(line, idx)}</div>
        ))}
      </pre>
    </div>
  );
}

function InlineTokens({ tokens }) {
  if (!tokens?.length) return null;
  return tokens.map((tok, idx) => {
    switch (tok.type) {
      case 'bold':
        return (
          <strong key={idx} className="font-semibold text-[var(--st-text)]">
            <InlineTokens tokens={tok.tokens} />
          </strong>
        );
      case 'italic':
        return (
          <em key={idx} className="italic">
            <InlineTokens tokens={tok.tokens} />
          </em>
        );
      case 'strike':
        return (
          <del key={idx} className="line-through opacity-70">
            <InlineTokens tokens={tok.tokens} />
          </del>
        );
      case 'code':
        return (
          <code
            key={idx}
            className="px-1.5 py-[1px] mx-[1px] rounded-md bg-[var(--st-soft)] border border-[var(--st-line)] font-mono-tech text-[11.5px] text-[var(--st-text)]"
          >
            {tok.text}
          </code>
        );
      case 'math':
        return (
          <span
            key={idx}
            className="px-1 py-[0.5px] rounded bg-[var(--st-soft)]/70 font-mono-tech text-[12px] text-[var(--st-text)] tracking-tight"
          >
            {tok.text}
          </span>
        );
      case 'link':
        return (
          <a
            key={idx}
            href={tok.href}
            target="_blank"
            rel="noopener noreferrer"
            className="underline decoration-[var(--st-muted)]/60 underline-offset-2 hover:decoration-[var(--st-text)] text-[var(--st-text)] transition-colors"
          >
            {tok.text}
          </a>
        );
      default:
        return <React.Fragment key={idx}>{tok.text}</React.Fragment>;
    }
  });
}

const CALLOUT_STYLE = {
  NOTE: { cls: 'border-l-[#3b82f6] bg-[#3b82f6]/[0.06]', labelCls: 'text-[#2563eb] dark:text-[#60a5fa]', Icon: Info },
  TIP: { cls: 'border-l-[#10b981] bg-[#10b981]/[0.06]', labelCls: 'text-[#059669] dark:text-[#34d399]', Icon: Lightbulb },
  IMPORTANT: { cls: 'border-l-[#8b5cf6] bg-[#8b5cf6]/[0.06]', labelCls: 'text-[#7c3aed] dark:text-[#a78bfa]', Icon: Sparkles },
  WARNING: { cls: 'border-l-[#f59e0b] bg-[#f59e0b]/[0.08]', labelCls: 'text-[#b45309] dark:text-[#fbbf24]', Icon: AlertTriangle },
  CAUTION: { cls: 'border-l-[#ef4444] bg-[#ef4444]/[0.07]', labelCls: 'text-[#dc2626] dark:text-[#fb7185]', Icon: AlertCircle },
};

function BlockList({ blocks, streaming }) {
  return blocks.map((block, idx) => {
    const isLast = streaming && idx === blocks.length - 1;
    const caret = isLast ? <span className="studio-stream-caret" aria-hidden="true" /> : null;

    switch (block.type) {
      case 'heading': {
        const clsMap = {
          1: 'text-[14.5px] font-semibold tracking-tight text-[var(--st-text)] pt-1.5',
          2: 'text-[13.5px] font-semibold tracking-tight text-[var(--st-text)] pt-1',
          3: 'text-[13px] font-semibold text-[var(--st-text)] pt-0.5',
          4: 'text-[12.5px] font-medium text-[var(--st-text)] pt-0.5',
        };
        return (
          <div key={idx} className={clsMap[block.level] || clsMap[3]}>
            <InlineTokens tokens={block.tokens} />
            {caret}
          </div>
        );
      }

      case 'code':
        return <CodeBlock key={idx} lang={block.lang} code={block.code} unclosed={block.unclosed} />;

      case 'math_block':
        return (
          <div
            key={idx}
            className="my-1.5 px-3 py-2 rounded-lg bg-[var(--st-soft)]/70 border border-[var(--st-line)] font-mono-tech text-[12px] text-[var(--st-text)] overflow-x-auto text-center"
          >
            {block.text}
            {caret}
          </div>
        );

      case 'hr':
        return <hr key={idx} className="my-2 border-0 border-t border-[var(--st-line)]" />;

      case 'table':
        return (
          <div key={idx} className="my-2 rounded-xl border border-[var(--st-line)] bg-[var(--st-panel)] overflow-x-auto">
            <table className="w-full border-collapse text-[11.5px] tabular-nums">
              <thead>
                <tr className="bg-[var(--st-soft)] border-b border-[var(--st-line)]">
                  {block.headers.map((hTokens, cIdx) => (
                    <th
                      key={cIdx}
                      style={{ textAlign: block.align[cIdx] || 'left' }}
                      className="px-2.5 py-1.5 font-semibold text-[var(--st-muted)] whitespace-nowrap"
                    >
                      <InlineTokens tokens={hTokens} />
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {block.rows.map((row, rIdx) => (
                  <tr
                    key={rIdx}
                    className="border-b last:border-b-0 border-[var(--st-line)] hover:bg-[var(--st-soft)]/50 transition-colors"
                  >
                    {row.map((cellTokens, cIdx) => (
                      <td
                        key={cIdx}
                        style={{ textAlign: block.align[cIdx] || 'left' }}
                        className="px-2.5 py-1.5 text-[var(--st-text)] align-top"
                      >
                        <InlineTokens tokens={cellTokens} />
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        );

      case 'blockquote': {
        const cStyle = block.callout ? CALLOUT_STYLE[block.callout] : null;
        const CalloutIcon = cStyle?.Icon;
        return (
          <div
            key={idx}
            className={`my-1.5 rounded-r-xl border-l-[3px] px-3 py-2 space-y-1 text-[12.5px] ${
              cStyle ? cStyle.cls : 'border-l-[var(--st-muted)]/45 bg-[var(--st-soft)]/55 text-[var(--st-muted)]'
            }`}
          >
            {cStyle && CalloutIcon && (
              <div className={`inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide ${cStyle.labelCls}`}>
                <CalloutIcon size={12} />
                <span>{block.callout}</span>
              </div>
            )}
            <BlockList blocks={block.blocks} streaming={isLast} />
          </div>
        );
      }

      case 'list': {
        const Tag = block.ordered ? 'ol' : 'ul';
        return (
          <Tag
            key={idx}
            className={`${block.ordered ? 'list-decimal' : 'list-disc'} pl-4.5 space-y-1 text-[13px] leading-[1.65]`}
          >
            {block.items.map((item, k) => {
              const lastItem = isLast && k === block.items.length - 1;
              if (item.checked !== null && item.checked !== undefined) {
                return (
                  <li key={k} className="list-none -ml-3 flex items-start gap-1.5">
                    <span
                      className={`mt-1 w-3.5 h-3.5 rounded flex-shrink-0 border flex items-center justify-center ${
                        item.checked
                          ? 'bg-[#10b981] border-[#10b981] text-white'
                          : 'border-[var(--st-muted)]/50 bg-[var(--st-panel)]'
                      }`}
                    >
                      {item.checked && <Check size={9} strokeWidth={3} />}
                    </span>
                    <span className={item.checked ? 'text-[var(--st-muted)]' : ''}>
                      <InlineTokens tokens={item.tokens} />
                      {lastItem ? caret : null}
                    </span>
                  </li>
                );
              }
              return (
                <li key={k}>
                  <InlineTokens tokens={item.tokens} />
                  {lastItem ? caret : null}
                </li>
              );
            })}
          </Tag>
        );
      }

      default:
        return (
          <p key={idx} className="text-[13px] leading-[1.68] text-[var(--st-text)]">
            <InlineTokens tokens={block.tokens} />
            {caret}
          </p>
        );
    }
  });
}

export default function MarkdownMessage({ text, streaming = false }) {
  const blocks = useMemo(() => parseRichMarkdown(text), [text]);
  if (!blocks.length) {
    return streaming ? <span className="studio-stream-caret" aria-hidden="true" /> : null;
  }
  return (
    <div className="agent-prose space-y-2 break-words min-w-0">
      <BlockList blocks={blocks} streaming={streaming} />
    </div>
  );
}
