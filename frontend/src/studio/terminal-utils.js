/** Terminal text formatting utilities for Studio v2 UI. */

// Strip ANSI/VT100 terminal escape sequences without touching readable Unicode text.
const ANSI_RE = /\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~]|\][^\x07\x1B]*(?:\x07|\x1B\\))/g;

export function stripAnsi(text) {
  return String(text ?? '').replace(ANSI_RE, '');
}
