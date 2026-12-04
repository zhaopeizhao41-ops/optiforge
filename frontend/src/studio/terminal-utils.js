/** Pure formatting & lightweight Markdown block parser for Studio v2.2 UI. */

// Strip ANSI/VT100 terminal escape sequences without touching readable Unicode text.
const ANSI_RE = /\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~]|\][^\x07\x1B]*(?:\x07|\x1B\\))/g;

export function stripAnsi(text) {
  return String(text ?? '').replace(ANSI_RE, '');
}

/**
 * Parse Markdown into structured React-safe block objects:
 * - { type: 'heading', level: 1..3, text }
 * - { type: 'code', lang, code }
 * - { type: 'list', items: string[] }
 * - { type: 'paragraph', text }
 */
export function parseMarkdownBlocks(text) {
  const src = String(text ?? '').replace(/\r\n/g, '\n');
  if (!src.trim()) return [];

  const blocks = [];
  const lines = src.split('\n');
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      i += 1;
      continue;
    }

    if (trimmed.startsWith('```')) {
      const lang = trimmed.slice(3).trim();
      const codeLines = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith('```')) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1;
      blocks.push({ type: 'code', lang, code: codeLines.join('\n') });
      continue;
    }

    const heading = trimmed.match(/^(#{1,3})\s+(.+)$/);
    if (heading) {
      blocks.push({ type: 'heading', level: heading[1].length, text: heading[2].trim() });
      i += 1;
      continue;
    }

    if (/^[-*+]\s+/.test(trimmed) || /^\d+\.\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length) {
        const t = lines[i].trim();
        const m = t.match(/^(?:[-*+]|\d+\.)\s+(.+)$/);
        if (!m) break;
        items.push(m[1].trim());
        i += 1;
      }
      blocks.push({ type: 'list', items });
      continue;
    }

    const paraLines = [];
    while (i < lines.length) {
      const t = lines[i].trim();
      if (!t || t.startsWith('```') || /^(#{1,3})\s+/.test(t) || /^(?:[-*+]|\d+\.)\s+/.test(t)) break;
      paraLines.push(t);
      i += 1;
    }
    blocks.push({ type: 'paragraph', text: paraLines.join(' ') });
  }

  return blocks;
}
