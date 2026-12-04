import React from 'react';
import {
  Amp,
  Antigravity,
  ClaudeCode,
  Cline,
  Copilot,
  Cursor,
  DeepSeek,
  Gemini,
  Goose,
  Grok,
  HermesAgent,
  Kimi,
  Kiro,
  LmStudio,
  MCP,
  Minimax,
  Mistral,
  Ollama,
  OpenAI,
  OpenCode,
  OpenRouter,
  Pi,
  Qoder,
  Qwen,
  Tencent,
  Trae,
} from '@lobehub/icons';
import { Globe, Terminal } from 'lucide-react';

/**
 * 统一映射 ACP Registry / 本地 CLI / OpenAI 兼容端点品牌图标（来自 @lobehub/icons）。
 */
export function AgentBrandIcon({ agentId, size = 14, color = true, className = '' }) {
  const id = String(agentId || '').toLowerCase();
  const pick = (Comp) => {
    if (!Comp) return null;
    const Resolved = color && Comp.Color ? Comp.Color : Comp;
    return <Resolved size={size} className={className} aria-hidden="true" />;
  };

  if (id === 'codex') return pick(OpenAI);
  if (id === 'claude' || id === 'claude-code') return pick(ClaudeCode);
  if (id === 'antigravity' || id === 'agy') return pick(Antigravity);
  if (id === 'gemini') return pick(Gemini);
  if (id === 'cursor') return pick(Cursor);
  if (id === 'opencode') return pick(OpenCode);
  if (id === 'qwen' || id === 'qwen-code') return pick(Qwen);
  if (id === 'kimi' || id === 'kimi-code') return pick(Kimi);
  if (id === 'copilot' || id === 'github-copilot-cli') return pick(Copilot);
  if (id === 'cline') return pick(Cline);
  if (id === 'goose') return pick(Goose);
  if (id === 'kiro') return pick(Kiro);
  if (id === 'codebuddy' || id === 'codebuddy-code') return pick(Tencent);
  if (id === 'minimax' || id === 'minimax-code') return pick(Minimax);
  if (id === 'amp' || id === 'amp-acp') return pick(Amp);
  if (id === 'mistral' || id === 'mistral-vibe') return pick(Mistral);
  if (id === 'trae') return pick(Trae);
  if (id === 'deepseek' || id === 'dsh' || id.includes('deepseek')) return pick(DeepSeek);
  if (id === 'hermes') return pick(HermesAgent);
  if (id === 'pi' || id === 'pi-acp') return pick(Pi);
  if (id === 'qoder' || id === 'qodercli') return pick(Qoder);
  if (id === 'grok' || id === 'grok-build') return pick(Grok);
  if (id.includes('ollama')) return pick(Ollama);
  if (id.includes('lmstudio')) return pick(LmStudio);
  if (id.includes('openrouter')) return pick(OpenRouter);
  if (id.startsWith('custom-api') || id.includes('openai')) return <Globe size={size} className={className} aria-hidden="true" />;
  return <Terminal size={size} className={className} aria-hidden="true" />;
}

export function McpBrandIcon({ size = 14, className = '' }) {
  return <MCP size={size} className={className} aria-hidden="true" />;
}
