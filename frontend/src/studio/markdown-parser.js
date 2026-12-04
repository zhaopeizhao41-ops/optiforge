/**
 * Streaming-safe rich Markdown parser + optical math symbol prettifier for Agent prose.
 * Produces structured AST blocks safe to render directly in React without innerHTML.
 */

const SAFE_URL_RE = /^(https?:|file:\/\/\/|mailto:)/i;

const MATH_REPLACEMENTS = [
  [/\^\{\s*\\circ\s*\}|\\circ\b|\\degree\b/g, '°'],
  [/\\lambda\b/g, 'λ'],
  [/\\mu\b/g, 'μ'],
  [/\\sigma\b/g, 'σ'],
  [/\\theta\b/g, 'θ'],
  [/\\phi\b/g, 'φ'],
  [/\\varphi\b/g, 'φ'],
  [/\\Delta\b/g, 'Δ'],
  [/\\delta\b/g, 'δ'],
  [/\\alpha\b/g, 'α'],
  [/\\beta\b/g, 'β'],
  [/\\gamma\b/g, 'γ'],
  [/\\pi\b/g, 'π'],
  [/\\Omega\b/g, 'Ω'],
  [/\\pm\b/g, '±'],
  [/\\mp\b/g, '∓'],
  [/\\le(?:q)?\b/g, '≤'],
  [/\\ge(?:q)?\b/g, '≥'],
  [/\\ne(?:q)?\b/g, '≠'],
  [/\\approx\b/g, '≈'],
  [/\\times\b/g, '×'],
  [/\\cdot\b/g, '·'],
  [/\\infty\b/g, '∞'],
  [/\\to\b|\\rightarrow\b/g, '→'],
  [/\\leftrightarrow\b/g, '↔'],
  [/\\frac\{([^{}]+)\}\{([^{}]+)\}/g, '$1/$2'],
  [/\\sqrt\{([^{}]+)\}/g, '√($1)'],
  [/\\(?:text|mathrm|mathbf|mathit)\{([^{}]*)\}/g, '$1'],
  [/\\[,;:!]|\\(?:thinspace|medspace|thickspace|quad|qquad)\b/g, ' '],
];

export function formatOpticalMath(expr) {
  let out = String(expr ?? '').trim();
  for (const [pattern, rep] of MATH_REPLACEMENTS) {
    out = out.replace(pattern, rep);
  }
  out = out.replace(/_\{([^{}]+)\}/g, '$1').replace(/\^\{([^{}]+)\}/g, '^$1').replace(/\s{2,}/g, ' ');
  return out.trim();
}

function isSafeLink(href) {
  return SAFE_URL_RE.test(String(href ?? '').trim());
}

/**
 * Tokenize inline markdown spans cleanly (streaming-safe on incomplete markers).
 * Supports: `code`, $math$, [label](url), **bold**, __bold__, *italic*, _italic_, ~~strike~~.
 */
export function parseInlineTokens(text) {
  const src = String(text ?? '');
  if (!src) return [];
  const tokens = [];
  let i = 0;
  let buf = '';

  const flushBuf = () => {
    if (buf) {
      tokens.push({ type: 'text', text: buf });
      buf = '';
    }
  };

  while (i < src.length) {
    const ch = src[i];

    // Backslash escape for markdown punctuation
    if (ch === '\\' && i + 1 < src.length && /[\\`*_{}[\]()#+\-.!|$~]/.test(src[i + 1])) {
      buf += src[i + 1];
      i += 2;
      continue;
    }

    // Inline code `...`
    if (ch === '`') {
      const end = src.indexOf('`', i + 1);
      if (end > i + 1) {
        flushBuf();
        tokens.push({ type: 'code', text: src.slice(i + 1, end) });
        i = end + 1;
        continue;
      }
    }

    // Inline math $...$ (avoid matching currency like $100 without closing math)
    if (ch === '$' && src[i + 1] !== '$' && src[i + 1] !== ' ') {
      const end = src.indexOf('$', i + 1);
      if (end > i + 1 && src[end - 1] !== ' ') {
        const inner = src.slice(i + 1, end);
        if (!/^\d[\d,.\s]*$/.test(inner) && !inner.includes('\n')) {
          flushBuf();
          tokens.push({ type: 'math', raw: inner, text: formatOpticalMath(inner) });
          i = end + 1;
          continue;
        }
      }
    }

    // Markdown link [label](url)
    if (ch === '[') {
      const closeBracket = src.indexOf(']', i + 1);
      if (closeBracket > i + 1 && src[closeBracket + 1] === '(') {
        const closeParen = src.indexOf(')', closeBracket + 2);
        if (closeParen > closeBracket + 2) {
          const label = src.slice(i + 1, closeBracket);
          const url = src.slice(closeBracket + 2, closeParen).trim();
          if (isSafeLink(url)) {
            flushBuf();
            tokens.push({ type: 'link', text: label, href: url });
            i = closeParen + 1;
            continue;
          }
        }
      }
    }

    // Bold **...** or __...__
    if ((src[i] === '*' && src[i + 1] === '*') || (src[i] === '_' && src[i + 1] === '_')) {
      const delim = src.slice(i, i + 2);
      const end = src.indexOf(delim, i + 2);
      if (end > i + 2) {
        flushBuf();
        tokens.push({ type: 'bold', tokens: parseInlineTokens(src.slice(i + 2, end)) });
        i = end + 2;
        continue;
      }
    }

    // Strikethrough ~~...~~
    if (src[i] === '~' && src[i + 1] === '~') {
      const end = src.indexOf('~~', i + 2);
      if (end > i + 2) {
        flushBuf();
        tokens.push({ type: 'strike', tokens: parseInlineTokens(src.slice(i + 2, end)) });
        i = end + 2;
        continue;
      }
    }

    // Italic *...* or _..._
    if ((ch === '*' && src[i + 1] !== '*' && src[i + 1] !== ' ') || (ch === '_' && src[i + 1] !== '_' && src[i + 1] !== ' ')) {
      const prevAlphaNum = i > 0 && /[A-Za-z0-9]/.test(src[i - 1]);
      if (!(ch === '_' && prevAlphaNum)) {
        const end = src.indexOf(ch, i + 1);
        if (end > i + 1 && src[end - 1] !== ' ') {
          flushBuf();
          tokens.push({ type: 'italic', tokens: parseInlineTokens(src.slice(i + 1, end)) });
          i = end + 1;
          continue;
        }
      }
    }

    buf += ch;
    i += 1;
  }

  flushBuf();
  return tokens;
}

function splitTableCells(line) {
  let trimmed = line.trim();
  if (trimmed.startsWith('|')) trimmed = trimmed.slice(1);
  if (trimmed.endsWith('|')) trimmed = trimmed.slice(0, -1);
  return trimmed.split('|').map((cell) => cell.trim());
}

function isTableSeparatorLine(line) {
  const cells = splitTableCells(line);
  return cells.length > 0 && cells.every((c) => /^:?-{2,}:?$/.test(c));
}

function parseTableAlignments(line) {
  return splitTableCells(line).map((c) => {
    const left = c.startsWith(':');
    const right = c.endsWith(':');
    if (left && right) return 'center';
    if (right) return 'right';
    return 'left';
  });
}

function isHrLine(trimmed) {
  return /^(?:-{3,}|\*{3,}|_{3,})$/.test(trimmed);
}

function isHeadingLine(trimmed) {
  return /^(#{1,4})\s+(.+)$/.test(trimmed);
}

function isFenceLine(trimmed) {
  return /^```/.test(trimmed);
}

function isListLine(trimmed) {
  return /^(?:[-*+]|\d+[.)])\s+/.test(trimmed);
}

function isBlockquoteLine(trimmed) {
  return /^>\s?/.test(trimmed);
}

/**
 * Parse rich Markdown document into typed block nodes.
 * Safe for partial/streaming AI outputs (unclosed code fences or tables).
 */
export function parseRichMarkdown(text) {
  const src = String(text ?? '').replace(/\r\n/g, '\n');
  if (!src.trim()) return [];

  const blocks = [];
  const lines = src.split('\n');
  let i = 0;

  while (i < lines.length) {
    const raw = lines[i];
    const trimmed = raw.trim();

    if (!trimmed) {
      i += 1;
      continue;
    }

    // Fenced code block (or streaming unclosed code block)
    if (isFenceLine(trimmed)) {
      const lang = trimmed.slice(3).trim();
      const codeLines = [];
      let unclosed = true;
      i += 1;
      while (i < lines.length) {
        if (lines[i].trim().startsWith('```')) {
          unclosed = false;
          i += 1;
          break;
        }
        codeLines.push(lines[i]);
        i += 1;
      }
      blocks.push({ type: 'code', lang, code: codeLines.join('\n'), unclosed });
      continue;
    }

    // Display math $$...$$
    if (trimmed.startsWith('$$')) {
      const single = trimmed.match(/^\$\$(.+)\$\$$/);
      if (single) {
        blocks.push({ type: 'math_block', raw: single[1], text: formatOpticalMath(single[1]) });
        i += 1;
        continue;
      }
      const mathLines = [trimmed.slice(2)];
      i += 1;
      while (i < lines.length) {
        const cur = lines[i].trim();
        if (cur.endsWith('$$')) {
          mathLines.push(cur.slice(0, -2));
          i += 1;
          break;
        }
        mathLines.push(cur);
        i += 1;
      }
      const joined = mathLines.join(' ').trim();
      blocks.push({ type: 'math_block', raw: joined, text: formatOpticalMath(joined) });
      continue;
    }

    // Horizontal rule
    if (isHrLine(trimmed)) {
      blocks.push({ type: 'hr' });
      i += 1;
      continue;
    }

    // Heading #..####
    const hMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (hMatch) {
      blocks.push({
        type: 'heading',
        level: hMatch[1].length,
        tokens: parseInlineTokens(hMatch[2].trim()),
      });
      i += 1;
      continue;
    }

    // GFM Table (header | sep | rows...)
    if (trimmed.includes('|') && i + 1 < lines.length && isTableSeparatorLine(lines[i + 1])) {
      const headers = splitTableCells(raw).map((c) => parseInlineTokens(c));
      const align = parseTableAlignments(lines[i + 1]);
      const rows = [];
      i += 2;
      while (i < lines.length) {
        const rTrim = lines[i].trim();
        if (!rTrim || !rTrim.includes('|')) break;
        const cells = splitTableCells(lines[i]).map((c) => parseInlineTokens(c));
        rows.push(cells);
        i += 1;
      }
      blocks.push({ type: 'table', headers, align, rows });
      continue;
    }

    // Blockquote / GitHub-style Callout (> [!NOTE], > [!TIP], > [!IMPORTANT], > [!WARNING], > [!CAUTION])
    if (isBlockquoteLine(trimmed)) {
      const quoteLines = [];
      while (i < lines.length && isBlockquoteLine(lines[i].trim())) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ''));
        i += 1;
      }
      let callout = null;
      if (quoteLines.length) {
        const cm = quoteLines[0].match(/^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]$/i);
        if (cm) {
          callout = cm[1].toUpperCase();
          quoteLines.shift();
        }
      }
      blocks.push({
        type: 'blockquote',
        callout,
        blocks: parseRichMarkdown(quoteLines.join('\n')),
      });
      continue;
    }

    // Ordered or unordered list (including task list checkboxes)
    if (isListLine(trimmed)) {
      const ordered = /^\d+[.)]\s+/.test(trimmed);
      const items = [];
      while (i < lines.length) {
        const t = lines[i].trim();
        const m = ordered ? t.match(/^\d+[.)]\s+(.+)$/) : t.match(/^[-*+]\s+(.+)$/);
        if (!m) break;
        let itemText = m[1].trim();
        let checked = null;
        const taskMatch = itemText.match(/^\[([ xX])\]\s+(.+)$/);
        if (taskMatch) {
          checked = taskMatch[1].toLowerCase() === 'x';
          itemText = taskMatch[2];
        }
        items.push({ tokens: parseInlineTokens(itemText), checked });
        i += 1;
      }
      blocks.push({ type: 'list', ordered, items });
      continue;
    }

    // Paragraph (coalesces consecutive prose lines until blank/block delimiter)
    const paraLines = [];
    while (i < lines.length) {
      const t = lines[i].trim();
      if (
        !t ||
        isFenceLine(t) ||
        t.startsWith('$$') ||
        isHrLine(t) ||
        isHeadingLine(t) ||
        isListLine(t) ||
        isBlockquoteLine(t) ||
        (t.includes('|') && i + 1 < lines.length && isTableSeparatorLine(lines[i + 1]))
      ) {
        break;
      }
      paraLines.push(t);
      i += 1;
    }
    blocks.push({ type: 'paragraph', tokens: parseInlineTokens(paraLines.join(' ')) });
  }

  return blocks;
}
