import React, { useEffect, useMemo, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import {
  Activity,
  ArrowDown,
  ArrowRight,
  Check,
  Copy,
  Download,
  FileText,
  History,
  Link2,
  Loader2,
  MessageSquare,
  Plus,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Terminal,
  Trash2,
  Unplug,
  Wrench,
  X,
  Zap,
} from 'lucide-react';
import { toast } from 'sonner';
import TerminalPane from './TerminalPane.jsx';
import CompactPopoverSelect from './CompactPopoverSelect.jsx';
import MarkdownMessage from './MarkdownMessage.jsx';
import { LensMarkIcon } from './OpticalIcons.jsx';
import {
  MessageActionBar,
  SendStopButton,
  ThinkingDisclosure,
  ToolExecutionTimeline,
} from './AgentActivityWidgets.jsx';
import { AgentBrandIcon, McpBrandIcon } from './AgentBrandIcons.jsx';
import { useLocale } from './i18n.js';
import { computeOpticalTelemetry } from './optical-metrics.js';
import {
  filterSlashCommands,
  formatConversationMarkdown,
  formatOpticalSummaryMarkdown,
} from './studio-state.js';

const PILL_SPRING = { type: 'spring', stiffness: 520, damping: 38, mass: 0.7 };
const PANEL_EASE = [0.22, 1, 0.36, 1];

const PINNED_AGENTS = [
  ['antigravity', 'Antigravity'],
  ['codex', 'Codex'],
  ['claude', 'Claude'],
];

const OPENAI_PRESETS = [
  { id: 'ollama', label: 'Ollama', name: 'Ollama Local', baseUrl: 'http://127.0.0.1:11434/v1', model: '' },
  { id: 'lmstudio', label: 'LM Studio', name: 'LM Studio', baseUrl: 'http://127.0.0.1:1234/v1', model: '' },
  { id: 'deepseek', label: 'DeepSeek', name: 'DeepSeek API', baseUrl: 'https://api.deepseek.com', model: 'deepseek-chat' },
  { id: 'openrouter', label: 'OpenRouter', name: 'OpenRouter', baseUrl: 'https://openrouter.ai/api/v1', model: '' },
];

const QUICK_PROMPTS = {
  zh: [
    '诊断当前 DFM 公差与加工风险',
    '解读当前 MTF / 波前像质短板',
    '给出下一步评价函数与优化建议',
  ],
  en: [
    'Diagnose current DFM tolerance & manufacturing risks',
    'Analyze MTF / wavefront OPD bottlenecks',
    'Recommend next merit function operands & optimization steps',
  ],
};

function fmtTokens(n) {
  const num = Number(n || 0);
  if (!Number.isFinite(num) || num <= 0) return '0';
  if (num >= 1_000_000_000) return `${(num / 1_000_000_000).toFixed(2)}B`;
  if (num >= 1_000_000) return `${(num / 1_000_000).toFixed(2)}M`;
  if (num >= 1_000) return `${(num / 1_000).toFixed(1)}K`;
  return String(Math.round(num));
}

function fmtUsd(v) {
  const n = Number(v || 0);
  if (!Number.isFinite(n) || n <= 0) return '$0.00';
  return n < 0.01 ? `$${n.toFixed(4)}` : `$${n.toFixed(2)}`;
}

function fmtThreadTime(isoStr) {
  if (!isoStr) return '';
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return '';
  const now = new Date();
  const sameDay = d.getFullYear() === now.getFullYear()
    && d.getMonth() === now.getMonth()
    && d.getDate() === now.getDate();
  const hh = String(d.getHours()).padStart(2, '0');
  const mm = String(d.getMinutes()).padStart(2, '0');
  if (sameDay) return `${hh}:${mm}`;
  const mo = String(d.getMonth() + 1).padStart(2, '0');
  const da = String(d.getDate()).padStart(2, '0');
  return `${mo}-${da}`;
}

const ACTIVE_AGENT_STORAGE_KEY = 'optiforge.studio.activeAgentId';

function loadSavedAgentId() {
  try {
    const raw = window.localStorage?.getItem(ACTIVE_AGENT_STORAGE_KEY);
    return raw && raw.trim() ? raw.trim() : 'antigravity';
  } catch {
    return 'antigravity';
  }
}

const STATUS_DOT = {
  ready: 'dot-pass',
  adapter_via_npx: 'dot-pass',
  npx_on_demand: 'dot-warn',
  external_mcp_ready: 'dot-pass',
  missing: 'dot-muted',
};

export default function AgentDrawer({
  sync,
  onClose,
  initialPrompt = '',
  resolvedTheme = 'light',
  onActivityChange = null,
}) {
  const { locale, t } = useLocale();
  const [drawerMode, setDrawerMode] = useState('chat'); // 'chat' | 'agents' | 'usage' | 'terminal'
  const [agentId, setAgentId] = useState(() => loadSavedAgentId());
  const [doctor, setDoctor] = useState(null);
  const [loadingDoc, setLoadingDoc] = useState(false);
  const [mcpFormat, setMcpFormat] = useState('antigravity_json');
  const [mcpOpen, setMcpOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);

  const [messages, setMessages] = useState([]);
  const [currentThreadId, setCurrentThreadId] = useState(null);
  const [threads, setThreads] = useState([]);
  const [runStatus, setRunStatus] = useState('idle');
  const [sessionAlive, setSessionAlive] = useState(false);
  const [sessionTransport, setSessionTransport] = useState('acp');
  const [agentInfo, setAgentInfo] = useState({});
  const [authRequired, setAuthRequired] = useState(false);
  const [authMethods, setAuthMethods] = useState([]);
  const [authBusyMethod, setAuthBusyMethod] = useState('');
  const [connecting, setConnecting] = useState('');
  const [probing, setProbing] = useState('');
  const [probeMap, setProbeMap] = useState({});
  const [currentModel, setCurrentModel] = useState('');
  const [availableModels, setAvailableModels] = useState([]);
  const [configOptions, setConfigOptions] = useState([]);
  const [preferredConfig, setPreferredConfig] = useState({});
  const [desktopPermissions, setDesktopPermissions] = useState(null);
  const [sessionUsage, setSessionUsage] = useState(null);
  const autoTriedRef = useRef(false);

  const [hubFilter, setHubFilter] = useState('detected'); // 'detected' | 'all'
  const [proxyEnabled, setProxyEnabled] = useState(false);
  const [proxyUrl, setProxyUrl] = useState('http://127.0.0.1:7890');
  const [proxyBusy, setProxyBusy] = useState(false);

  // Universal registration state
  const [regTransport, setRegTransport] = useState('acp'); // 'acp' | 'openai_compat'
  const [regName, setRegName] = useState('');
  const [regCmd, setRegCmd] = useState('');
  const [regEnvText, setRegEnvText] = useState('');
  const [regPreset, setRegPreset] = useState('ollama');
  const [regBaseUrl, setRegBaseUrl] = useState('http://127.0.0.1:11434/v1');
  const [regApiKey, setRegApiKey] = useState('');
  const [regDefaultModel, setRegDefaultModel] = useState('');
  const [regSaving, setRegSaving] = useState(false);

  const [elicitValues, setElicitValues] = useState({});
  const [terminalPrefill, setTerminalPrefill] = useState('');

  const [usageReport, setUsageReport] = useState(null);
  const [loadingUsage, setLoadingUsage] = useState(false);
  const [usageWindow, setUsageWindow] = useState('last_7d'); // 'today' | 'last_7d' | 'last_30d' | 'all_time'
  const [usageWinTouched, setUsageWinTouched] = useState(false);

  const [input, setInput] = useState(
    typeof initialPrompt === 'string' ? initialPrompt : (initialPrompt?.autoSend ? '' : (initialPrompt?.text || '')),
  );
  const [slashIndex, setSlashIndex] = useState(0);
  const [attachContext, setAttachContext] = useState(true);
  const [sending, setSending] = useState(false);
  const [copiedKey, setCopiedKey] = useState('');
  const [showScrollDown, setShowScrollDown] = useState(false);
  const [autoSendTick, setAutoSendTick] = useState(0);
  const streamBoxRef = useRef(null);
  const streamEndRef = useRef(null);
  const isNearBottomRef = useRef(true);
  const handledSeedRef = useRef(null);
  const pendingAutoSendRef = useRef(null);

  const slashMatches = useMemo(() => filterSlashCommands(input), [input]);
  useEffect(() => {
    setSlashIndex(0);
  }, [slashMatches.length, input]);

  const applySlashCommand = (cmdObj) => {
    const expanded = locale === 'en' ? cmdObj.promptEn : cmdObj.promptZh;
    setInput(expanded);
  };

  useEffect(() => {
    const isObj = initialPrompt && typeof initialPrompt === 'object';
    const nextText = typeof initialPrompt === 'string' ? initialPrompt : initialPrompt?.text;
    const nextDisplay = isObj && initialPrompt?.displayText ? String(initialPrompt.displayText) : '';
    const seedKey = isObj && initialPrompt.seq != null ? initialPrompt.seq : nextText;
    if (!nextText || handledSeedRef.current === seedKey) return;
    handledSeedRef.current = seedKey;
    setDrawerMode('chat');
    if (isObj && initialPrompt.autoSend) {
      pendingAutoSendRef.current = { prompt: nextText, displayText: nextDisplay };
      setAutoSendTick((n) => n + 1);
    } else {
      setInput(nextDisplay || nextText);
    }
  }, [initialPrompt]);

  const applyChatState = (res) => {
    if (!res) return;
    setMessages(res.messages || []);
    if (res.current_thread_id !== undefined) setCurrentThreadId(res.current_thread_id || null);
    if (Array.isArray(res.threads)) setThreads(res.threads);
    setRunStatus(res.run_status || 'idle');
    setSessionAlive(Boolean(res.session_alive));
    setSessionTransport(res.transport || 'acp');
    setAgentInfo(res.agent_info && typeof res.agent_info === 'object' ? res.agent_info : {});
    setAuthRequired(Boolean(res.auth_required));
    setAuthMethods(Array.isArray(res.auth_methods) ? res.auth_methods : []);
    setCurrentModel(res.current_model || '');
    setAvailableModels(Array.isArray(res.available_models) ? res.available_models : []);
    setConfigOptions(Array.isArray(res.config_options) ? res.config_options : []);
    setPreferredConfig(res.preferred_config && typeof res.preferred_config === 'object' ? res.preferred_config : {});
    setDesktopPermissions(res.desktop_permissions || res.agent_info?.desktop_permissions || null);
    setSessionUsage(res.session_usage || null);
  };

  const loadDoctor = async (showToast = false) => {
    setLoadingDoc(true);
    try {
      const res = await sync.api.detectAgents();
      setDoctor(res);
      if (res?.proxy) {
        setProxyEnabled(Boolean(res.proxy.enabled));
        if (res.proxy.url) setProxyUrl(res.proxy.url);
      }
      if (showToast) {
        toast.success(t('agent.rescan_toast', { count: res.detected_count ?? 0 }));
      }
    } catch {
      setDoctor(null);
    } finally {
      setLoadingDoc(false);
    }
  };

  const loadChatState = async (aid) => {
    try {
      applyChatState(await sync.api.getAgentChatState(aid));
    } catch {
      setMessages([]);
      setCurrentThreadId(null);
      setThreads([]);
      setRunStatus('idle');
      setSessionAlive(false);
      setAvailableModels([]);
      setConfigOptions([]);
      setPreferredConfig({});
      setSessionUsage(null);
    }
  };

  const loadUsage = async () => {
    setLoadingUsage(true);
    try {
      const rep = await sync.api.getAgentUsage();
      setUsageReport(rep);
      if (!usageWinTouched && rep?.windows) {
        if ((rep.windows.last_7d?.total_tokens || 0) > 0) setUsageWindow('last_7d');
        else if ((rep.windows.last_30d?.total_tokens || 0) > 0) setUsageWindow('last_30d');
        else if ((rep.windows.all_time?.total_tokens || 0) > 0) setUsageWindow('all_time');
      }
    } catch {
      setUsageReport(null);
    } finally {
      setLoadingUsage(false);
    }
  };

  useEffect(() => {
    if (!sync.engine?.service_instance_id) return;
    loadDoctor(false);
  }, [sync.engine?.service_instance_id]);

  useEffect(() => {
    try {
      window.localStorage?.setItem(ACTIVE_AGENT_STORAGE_KEY, agentId);
    } catch { /* ignore */ }
  }, [agentId]);

  useEffect(() => {
    if (!doctor || !Array.isArray(doctor.agents)) return;
    const known = doctor.agents.some((a) => a.id === agentId) || PINNED_AGENTS.some(([id]) => id === agentId);
    if (!known) setAgentId('antigravity');
  }, [doctor, agentId]);

  useEffect(() => {
    if (!sync.engine?.service_instance_id) return;
    loadChatState(agentId);
    setMcpFormat(
      agentId === 'codex' ? 'codex_toml'
        : agentId === 'claude' ? 'claude_json'
          : agentId === 'cursor' ? 'cursor_json'
            : 'antigravity_json',
    );
  }, [sync.engine?.service_instance_id, agentId]);

  useEffect(() => {
    if (drawerMode === 'usage' && sync.engine?.service_instance_id) {
      loadUsage();
    }
  }, [drawerMode, sync.engine?.service_instance_id]);

  useEffect(() => {
    if (!sync.engine?.service_instance_id || !doctor || autoTriedRef.current) return;
    autoTriedRef.current = true;
    const anti = (doctor.agents || []).find((a) => a.id === 'antigravity');
    if (anti?.status === 'ready') {
      (async () => {
        setConnecting('antigravity');
        try {
          const res = await sync.api.connectAgent({ agentId: 'antigravity' });
          applyChatState(res);
        } catch { /* silent auto-probe */ } finally {
          setConnecting('');
        }
      })();
    }
  }, [sync.engine?.service_instance_id, doctor]);

  useEffect(() => {
    if (typeof sync.subscribeAgentChat !== 'function') return undefined;
    return sync.subscribeAgentChat((evt) => {
      if (evt.agent_id !== agentId) return;
      if (evt.event === 'reset') {
        setMessages([]);
        if (evt.current_thread_id !== undefined) setCurrentThreadId(evt.current_thread_id || null);
        if (Array.isArray(evt.threads)) setThreads(evt.threads);
        setRunStatus('idle');
        setSessionAlive(false);
        return;
      }
      if (evt.event === 'thread_changed') {
        applyChatState(evt);
        return;
      }
      if (evt.event === 'session_state') {
        setSessionAlive(Boolean(evt.session_alive));
        if (evt.transport) setSessionTransport(evt.transport);
        if (evt.agent_info && typeof evt.agent_info === 'object') setAgentInfo(evt.agent_info);
        if (evt.auth_required !== undefined) setAuthRequired(Boolean(evt.auth_required));
        if (Array.isArray(evt.auth_methods)) setAuthMethods(evt.auth_methods);
        if (evt.current_model !== undefined) setCurrentModel(evt.current_model || '');
        if (Array.isArray(evt.available_models)) setAvailableModels(evt.available_models);
        if (Array.isArray(evt.config_options)) setConfigOptions(evt.config_options);
        if (evt.preferred_config && typeof evt.preferred_config === 'object') setPreferredConfig(evt.preferred_config);
        if (evt.desktop_permissions !== undefined || evt.agent_info?.desktop_permissions !== undefined) {
          setDesktopPermissions(evt.desktop_permissions || evt.agent_info?.desktop_permissions || null);
        }
        if (evt.session_usage !== undefined) setSessionUsage(evt.session_usage);
        return;
      }
      if (evt.event === 'usage_update') {
        if (evt.session_usage) setSessionUsage(evt.session_usage);
        return;
      }
      if (evt.run_status) {
        setRunStatus(evt.run_status);
        if (evt.run_status === 'running' || evt.run_status === 'awaiting_permission') setSessionAlive(true);
      }
      if (evt.session_usage) setSessionUsage(evt.session_usage);
      if (evt.current_model) setCurrentModel(evt.current_model);
      if (evt.current_thread_id !== undefined) setCurrentThreadId(evt.current_thread_id || null);
      if (Array.isArray(evt.threads)) setThreads(evt.threads);
      if (evt.message) {
        setMessages((prev) => {
          const idx = prev.findIndex((m) => m.id === evt.message.id);
          if (idx >= 0) {
            const copy = [...prev];
            copy[idx] = evt.message;
            return copy;
          }
          return [...prev, evt.message];
        });
      }
    });
  }, [sync, agentId]);

  useEffect(() => {
    const onShowcase = (ev) => {
      if (Array.isArray(ev?.detail?.messages)) setMessages(ev.detail.messages);
      if (ev?.detail?.runStatus) setRunStatus(ev.detail.runStatus);
    };
    window.addEventListener('optiforge-agent-showcase', onShowcase);
    return () => window.removeEventListener('optiforge-agent-showcase', onShowcase);
  }, []);

  useEffect(() => {
    if (isNearBottomRef.current) {
      streamEndRef.current?.scrollIntoView({ block: 'end' });
    }
  }, [messages, runStatus]);

  const handleStreamScroll = () => {
    const el = streamBoxRef.current;
    if (!el) return;
    const distFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const near = distFromBottom < 72;
    isNearBottomRef.current = near;
    setShowScrollDown(!near && el.scrollHeight > el.clientHeight + 40);
  };

  const allAgents = doctor?.agents || [];
  const customAgents = useMemo(() => allAgents.filter((a) => a.is_custom), [allAgents]);
  const catalogAgents = useMemo(() => allAgents.filter((a) => !a.is_custom), [allAgents]);
  const activeMeta = allAgents.find((a) => a.id === agentId);
  const activeName = activeMeta?.name || PINNED_AGENTS.find(([id]) => id === agentId)?.[1] || agentId;

  const EFFORT_SHORT = { low: 'Low', medium: 'Med', high: 'High', xhigh: 'XHigh' };
  const isEffortOption = (o) => {
    const cat = o?.category?.toLowerCase() || '';
    const oid = o?.id?.toLowerCase() || '';
    return cat === 'thought_level' || cat === 'reasoning_effort' || cat === 'thinking_level' || cat === 'effort'
      || oid === 'thought_level' || oid === 'reasoning_effort' || oid === 'thinking_level' || oid === 'effort';
  };

  const modelSource = sessionAlive && availableModels.length > 0 ? 'live' : 'local';
  const modelChoices = useMemo(() => {
    const localList = Array.isArray(activeMeta?.detected_models) ? activeMeta.detected_models : [];
    const localEffortsMap = new Map();
    for (const lm of localList) {
      if (lm?.value && Array.isArray(lm.efforts) && lm.efforts.length > 0) {
        localEffortsMap.set(lm.value, lm.efforts);
      }
    }
    const rawList = (sessionAlive && availableModels.length > 0)
      ? availableModels.filter((m) => m?.value)
      : localList;
    const seen = new Set();
    const merged = [];
    for (const m of rawList) {
      if (!m?.value || seen.has(m.value)) continue;
      seen.add(m.value);
      const efforts = (Array.isArray(m.efforts) && m.efforts.length > 0)
        ? m.efforts
        : (localEffortsMap.get(m.value) || []);
      merged.push({
        value: m.value,
        name: m.name || m.value,
        description: m.description || '',
        efforts,
      });
    }
    const anyHasEffort = merged.some((m) => m.efforts.length > 0);
    return merged.map((m) => {
      let badge = '';
      if (m.efforts.length >= 2) {
        badge = `${EFFORT_SHORT[m.efforts[0]] || m.efforts[0]}–${EFFORT_SHORT[m.efforts.at(-1)] || m.efforts.at(-1)}`;
      } else if (m.efforts.length === 1) {
        badge = EFFORT_SHORT[m.efforts[0]] || m.efforts[0];
      } else if (anyHasEffort && /orchestrator/i.test(m.value)) {
        badge = locale === 'en' ? 'Auto' : '自动';
      }
      return badge ? { ...m, badge } : m;
    });
  }, [sessionAlive, availableModels, activeMeta?.detected_models, locale]);

  const selectedModel = currentModel || activeMeta?.configured_model || modelChoices[0]?.value || '';
  const activeModelObj = useMemo(
    () => modelChoices.find((m) => m.value === selectedModel) || null,
    [modelChoices, selectedModel],
  );
  const agentHasEffortModels = useMemo(
    () => modelChoices.some((m) => Array.isArray(m.efforts) && m.efforts.length > 0),
    [modelChoices],
  );

  const effortConfig = useMemo(() => {
    const liveOpt = configOptions.find((o) => isEffortOption(o) && o.type === 'select' && o.options?.length > 0);
    const formatOpt = (opt) => {
      const localizeChoice = (c) => {
        const val = String(c.value || '').toLowerCase();
        const key = val === 'low' || val === 'medium' || val === 'high' || val === 'xhigh'
          ? `agent.effort_${val}`
          : '';
        return {
          ...c,
          name: key ? t(key) : (c.name || c.value),
        };
      };
      return {
        ...opt,
        options: (opt.options || []).map(localizeChoice),
      };
    };
    if (liveOpt) return formatOpt(liveOpt);

    // Offline / pre-connect fallback from model efforts metadata (live sessions omit thought_level for Orchestrator intentionally)
    const efforts = activeModelObj?.efforts || [];
    if (!sessionAlive && efforts.length > 0) {
      const prefVal = String(
        preferredConfig.thought_level || preferredConfig.reasoning_effort || preferredConfig.effort || '',
      ).toLowerCase();
      const chosen = efforts.includes(prefVal)
        ? prefVal
        : (efforts.includes('high') ? 'high' : efforts.at(-1));
      return formatOpt({
        id: 'thought_level',
        name: t('agent.effort_label'),
        category: 'thought_level',
        type: 'select',
        currentValue: chosen,
        options: efforts.map((e) => ({ value: e, name: e })),
      });
    }
    return null;
  }, [configOptions, activeModelObj, sessionAlive, preferredConfig, t]);

  const desktopPerms = agentId === 'antigravity'
    ? (desktopPermissions || agentInfo?.desktop_permissions || activeMeta?.desktop_permissions || null)
    : null;
  const extraConfigSelects = useMemo(
    () =>
      configOptions.filter((o) => {
        const isModel = o.category?.toLowerCase() === 'model' || o.id?.toLowerCase() === 'model';
        const isMode = o.category?.toLowerCase() === 'mode' || o.id?.toLowerCase() === 'mode';
        if (isModel || isEffortOption(o) || o.type !== 'select' || !(o.options?.length > 0)) return false;
        if (isMode && desktopPerms?.skip_permissions) return false;
        return true;
      }),
    [configOptions, desktopPerms?.skip_permissions],
  );
  const hasLoadedModel = Boolean(sync.snapshot?.model);
  const modelSurfaceCount = sync.snapshot?.model?.surfaces?.length || 0;

  const visibleAgentTabs = useMemo(() => {
    const isPinned = PINNED_AGENTS.some(([id]) => id === agentId);
    if (isPinned) return PINNED_AGENTS;
    return [...PINNED_AGENTS, [agentId, activeName]];
  }, [agentId, activeName]);

  const copyText = async (key, text) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      toast.success(key === 'mcp' ? t('agent.mcp_copied') : key === 'summary' ? t('agent.copied_optical_summary') : t('layout.copied'));
      setTimeout(() => setCopiedKey(''), 1500);
    } catch { /* ignore */ }
  };

  const handleCopyOpticalSummary = async () => {
    const mdl = sync.snapshot?.model;
    if (!mdl) return;
    const tel = computeOpticalTelemetry(mdl, null);
    const md = formatOpticalSummaryMarkdown({
      model: mdl,
      telemetry: tel,
      projectName: sync.engine?.active_project || '',
      revision: sync.engine?.model_revision ?? null,
      locale,
    });
    if (md) await copyText('summary', md);
  };

  const handleExportChatMarkdown = () => {
    if (!messages.length) return;
    const md = formatConversationMarkdown(messages, {
      agentName: activeName,
      modelName: selectedModel,
      projectName: sync.engine?.active_project || '',
      locale,
    });
    try {
      const blob = new Blob([md], { type: 'text/markdown;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      const slug = String(sync.engine?.active_project || 'session').replace(/[^a-zA-Z0-9_-]+/g, '_');
      a.href = url;
      a.download = `optiforge-chat-${slug}.md`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      toast.success(t('agent.export_chat_toast'));
    } catch {
      copyText('chat_export', md);
    }
  };

  const handleNewThread = async () => {
    try {
      const res = await sync.api.newAgentChatThread(agentId);
      applyChatState(res);
      setHistoryOpen(false);
      toast.success(t('agent.new_chat_toast'));
    } catch (err) {
      toast.error(err.message || 'Failed to start new chat');
    }
  };

  const handleSelectThread = async (threadId) => {
    if (!threadId) return;
    if (threadId === currentThreadId) {
      setHistoryOpen(false);
      return;
    }
    try {
      const res = await sync.api.selectAgentChatThread({ agentId, threadId });
      applyChatState(res);
      setHistoryOpen(false);
    } catch (err) {
      toast.error(err.message || 'Failed to load conversation');
    }
  };

  const handleDeleteThread = async (e, threadId) => {
    e.stopPropagation();
    if (!threadId) return;
    try {
      const res = await sync.api.deleteAgentChatThread({ agentId, threadId });
      applyChatState(res);
      toast.success(t('agent.history_deleted_toast'));
    } catch (err) {
      toast.error(err.message || 'Failed to delete conversation');
    }
  };

  const handleConnect = async (targetId, overrideCmd = null, openChatOnOk = false) => {
    const targetMeta = allAgents.find((a) => a.id === targetId);
    const label = targetMeta?.name || targetId;
    setConnecting(targetId);
    try {
      const res = await sync.api.connectAgent({
        agentId: targetId,
        customCommand: overrideCmd,
        modelId: targetId === agentId && selectedModel ? selectedModel : null,
      });
      setAgentId(targetId);
      applyChatState(res);
      if (openChatOnOk) setDrawerMode('chat');
      if (res.status === 'auth_required') {
        toast.info(`${label}: ${t('agent.auth_required')}`);
      } else {
        loadDoctor(false);
        toast.success(t('agent.connected_toast', { name: label }));
      }
    } catch (err) {
      toast.error(`${t('agent.connect_fail_toast', { name: label })}: ${err.message || ''}`);
    } finally {
      setConnecting('');
    }
  };

  const handleProbe = async (targetId) => {
    const targetMeta = allAgents.find((a) => a.id === targetId);
    const label = targetMeta?.name || targetId;
    setProbing(targetId);
    try {
      const res = await sync.api.probeAgent(targetId);
      const p = res.probe || res.saved;
      setProbeMap((prev) => ({ ...prev, [targetId]: p }));
      toast.success(t('agent.probe_ok', { name: p?.agent_name || label }));
      loadDoctor(false);
    } catch (err) {
      setProbeMap((prev) => ({ ...prev, [targetId]: { ok: false, error: err.message } }));
      toast.error(`${t('agent.probe_fail')}: ${err.message || ''}`);
    } finally {
      setProbing('');
    }
  };

  const handleSaveProxy = async (nextEnabled = proxyEnabled, nextUrl = proxyUrl) => {
    setProxyBusy(true);
    try {
      const res = await sync.api.setAgentProxy({ enabled: Boolean(nextEnabled), url: nextUrl });
      if (res?.proxy) {
        setProxyEnabled(Boolean(res.proxy.enabled));
        setProxyUrl(res.proxy.url || nextUrl);
      }
      toast.success(t('agent.proxy_saved'));
      loadDoctor(false);
    } catch (err) {
      toast.error(err.message || 'Proxy save failed');
    } finally {
      setProxyBusy(false);
    }
  };

  const handleRegisterAndConnect = async () => {
    setRegSaving(true);
    try {
      let payload;
      if (regTransport === 'acp') {
        const envObj = {};
        for (const rawLine of regEnvText.split(/\r?\n/)) {
          const line = rawLine.trim();
          if (!line || !line.includes('=')) continue;
          const idx = line.indexOf('=');
          const k = line.slice(0, idx).trim();
          const v = line.slice(idx + 1).trim();
          if (k) envObj[k] = v;
        }
        payload = {
          name: regName.trim() || regCmd.trim().split(/\s+/)[0] || 'Custom ACP',
          transport: 'acp',
          command: regCmd.trim(),
          env: envObj,
        };
      } else {
        payload = {
          name: regName.trim() || regPreset.toUpperCase(),
          transport: 'openai_compat',
          preset: regPreset,
          base_url: regBaseUrl.trim(),
          api_key: regApiKey.trim(),
          default_model: regDefaultModel.trim(),
        };
      }
      const res = await sync.api.saveCustomAgent(payload);
      const saved = res.agent;
      toast.success(t('agent.saved_toast', { name: saved.name }));
      await loadDoctor(false);
      await handleConnect(saved.id, null, true);
    } catch (err) {
      toast.error(err.message || 'Save failed');
    } finally {
      setRegSaving(false);
    }
  };

  const handleDeleteCustom = async (targetId, label) => {
    try {
      await sync.api.deleteCustomAgent(targetId);
      toast.success(t('agent.deleted_toast', { name: label }));
      if (agentId === targetId) setAgentId('antigravity');
      loadDoctor(false);
    } catch (err) {
      toast.error(err.message || 'Delete failed');
    }
  };

  const handleAuthenticate = async (methodId) => {
    setAuthBusyMethod(methodId);
    toast.info(t('agent.auth_waiting'));
    try {
      const res = await sync.api.authenticateAgent({ agentId, methodId });
      applyChatState(res);
      loadDoctor(false);
      toast.success(t('agent.auth_done', { name: activeName }));
    } catch (err) {
      toast.error(err.message || 'Authentication failed');
    } finally {
      setAuthBusyMethod('');
    }
  };

  const handleDisconnect = async (targetId) => {
    const label = allAgents.find((a) => a.id === targetId)?.name || targetId;
    try {
      const res = await sync.api.disconnectAgent(targetId);
      if (targetId === agentId) applyChatState(res);
      toast.success(t('agent.disconnected_toast', { name: label }));
    } catch { /* ignore */ }
  };

  const handleModelChange = async (nextModel) => {
    setCurrentModel(nextModel);
    try {
      const res = await sync.api.setAgentModel({ agentId, modelId: nextModel });
      applyChatState(res);
      toast.success(t('agent.model_changed', { model: nextModel }));
    } catch (err) {
      toast.error(err.message || 'Model change failed');
    }
  };

  const handleConfigChange = async (configId, value) => {
    setPreferredConfig((prev) => ({ ...prev, [configId]: value }));
    setConfigOptions((prev) => prev.map((o) => (o.id === configId ? { ...o, currentValue: value } : o)));
    try {
      const res = await sync.api.setAgentConfig({ agentId, configId, value });
      applyChatState(res);
      if (/thought|effort|reasoning/i.test(configId)) {
        const valNorm = String(value || '').toLowerCase();
        const label = (valNorm === 'low' || valNorm === 'medium' || valNorm === 'high' || valNorm === 'xhigh')
          ? t(`agent.effort_${valNorm}`)
          : String(value);
        toast.success(t('agent.effort_changed', { effort: label }));
      }
    } catch (err) {
      toast.error(err.message || 'Config update failed');
    }
  };

  const sendPrompt = async (overrideText = null, overrideDisplayText = null) => {
    const prompt = (overrideText ?? input).trim();
    if (!prompt || sending || runStatus === 'running' || runStatus === 'awaiting_permission') return;
    if (overrideText == null) setInput('');
    setSending(true);
    try {
      const res = await sync.api.sendAgentChat({
        agentId,
        prompt,
        displayText: overrideDisplayText || null,
        attachContext,
      });
      setRunStatus(res.run_status || 'idle');
      if (res.session_alive != null) setSessionAlive(Boolean(res.session_alive));
      if (res.current_thread_id !== undefined) setCurrentThreadId(res.current_thread_id || null);
      if (Array.isArray(res.threads)) setThreads(res.threads);
      setMessages((prev) => {
        const next = [...prev];
        for (const msg of [res.user_message, res.assistant_message]) {
          if (msg && !next.some((m) => m.id === msg.id)) next.push(msg);
        }
        return next;
      });
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        { id: `err-${Date.now()}`, role: 'assistant', status: 'error', content: err.message || 'Send failed' },
      ]);
    } finally {
      setSending(false);
    }
  };

  useEffect(() => {
    if (!pendingAutoSendRef.current) return;
    if (!sync.engine?.service_instance_id || loadingDoc || Boolean(connecting)) return;
    const item = pendingAutoSendRef.current;
    pendingAutoSendRef.current = null;
    if (sending || runStatus === 'running' || runStatus === 'awaiting_permission') {
      setInput(item.displayText || item.prompt);
      toast.info(t('agent.busy_prefilled_toast'));
      return;
    }
    sendPrompt(item.prompt, item.displayText || null);
  }, [autoSendTick, sync.engine?.service_instance_id, loadingDoc, connecting, sending, runStatus]);

  const respondPerm = async (requestId, optionId, cancelled = false) => {
    try {
      await sync.api.respondAgentPermission({ agentId, requestId, optionId, cancelled });
    } catch { /* handled via WS */ }
  };

  const respondElicit = async (requestId, action, schema) => {
    const content = {};
    if (action === 'accept') {
      const props = schema?.properties || {};
      for (const [k, def] of Object.entries(props)) {
        const val = elicitValues[`${requestId}:${k}`];
        if (val !== undefined) {
          content[k] = def?.type === 'number' || def?.type === 'integer' ? Number(val) : val;
        } else if (def?.default !== undefined) {
          content[k] = def.default;
        }
      }
    }
    try {
      await sync.api.respondAgentElicitation({ agentId, requestId, action, content });
    } catch { /* handled via WS */ }
  };

  const isBusy = runStatus === 'running' || runStatus === 'awaiting_permission' || sending;
  const latestAssistant = useMemo(
    () => [...messages].reverse().find((m) => m.role === 'assistant') || null,
    [messages],
  );
  const isThinkingActive = Boolean(
    isBusy && latestAssistant && !latestAssistant.content && (latestAssistant.thought || latestAssistant.status === 'streaming'),
  );
  const activeToolsCount = (latestAssistant?.tool_calls || []).filter(
    (tc) => tc.status === 'running' || tc.status === 'pending' || tc.status === 'in_progress',
  ).length;

  useEffect(() => {
    onActivityChange?.({
      running: isBusy,
      thinking: isThinkingActive,
      activeTools: activeToolsCount,
    });
  }, [isBusy, isThinkingActive, activeToolsCount, onActivityChange]);

  const findPrecedingUserPrompt = (idx) => {
    for (let k = idx - 1; k >= 0; k -= 1) {
      const m = messages[k];
      if (m?.role === 'user' && (m.raw_prompt || m.content)) {
        return { prompt: m.raw_prompt || m.content, displayText: m.raw_prompt ? m.content : null };
      }
    }
    return null;
  };
  const configs = doctor?.mcp_bridge?.configs;
  const mcpSnippetText = configs?.[mcpFormat] || (doctor?.mcp_bridge?.snippet ? JSON.stringify(doctor.mcp_bridge.snippet, null, 2) : '');

  const hubAgents = useMemo(() => {
    const sorted = [...catalogAgents].sort((a, b) => Number(b.detected_locally) - Number(a.detected_locally));
    return hubFilter === 'detected' ? sorted.filter((a) => a.detected_locally || a.id === agentId) : sorted;
  }, [catalogAgents, hubFilter, agentId]);

  const activeWindowStats = usageReport?.windows?.[usageWindow] || null;
  const maxDailyTokens = useMemo(
    () => Math.max(1, ...(usageReport?.daily_7d || []).map((d) => d.total_tokens || 0)),
    [usageReport?.daily_7d],
  );

  const contextPct = sessionUsage?.size > 0 && Number.isFinite(sessionUsage?.used)
    ? Math.min(100, Math.round((sessionUsage.used / sessionUsage.size) * 100))
    : null;

  const renderAgentRow = (a) => {
    const isSelected = a.id === agentId;
    const isConnected = isSelected && sessionAlive;
    const isBusyConn = connecting === a.id;
    const isProbing = probing === a.id;
    const probe = probeMap[a.id] || a.last_probe;
    const statusKey = isConnected ? 'agent.status_connected' : `agent.status_${a.status}`;
    const transportTag = a.transport === 'openai_compat' ? 'API' : (a.discovered_from || 'ACP').toUpperCase();
    return (
      <div key={a.id} data-hub-agent={a.id} className="px-3 py-2.5 flex items-center justify-between gap-2 bg-[var(--inst-bg)]">
        <div className="flex items-start gap-2.5 min-w-0">
          <div className="w-7 h-7 rounded-lg bg-[var(--st-soft)] border border-[var(--st-line)] flex items-center justify-center flex-shrink-0 mt-0.5">
            <AgentBrandIcon agentId={a.id} size={15} color />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-1.5">
              <span className="font-semibold text-[12px] truncate">{a.name}</span>
              <span className="text-[9.5px] font-mono-tech px-1 rounded bg-[var(--st-soft)] border border-[var(--st-line)] text-[var(--st-muted)]">
                {transportTag}
              </span>
            </div>
            <div className="flex items-center gap-1.5 mt-0.5 flex-wrap">
              <span className={`status-dot ${isConnected ? 'dot-pass' : STATUS_DOT[a.status] || 'dot-muted'}`} />
              <span className="text-[10.5px] font-mono-tech text-[var(--st-muted)]">
                {t(statusKey)}
              </span>
              {probe && (
                <span
                  className={`text-[9.5px] font-mono-tech ${probe.ok ? 'text-[#2e7d32] dark:text-[#7ec699]' : 'text-[#ef4444]'}`}
                  title={probe.error || `${probe.agent_name || ''} ${probe.agent_version || ''}`}
                >
                  · {probe.ok ? (probe.agent_version || (probe.models_count != null ? `${probe.models_count}m` : 'OK')) : t('agent.probe_fail')}
                </span>
              )}
            </div>
            <div className="text-[10.5px] text-[var(--st-muted)] truncate mt-0.5" title={locale === 'en' ? a.hint_en : a.hint_zh}>
              {locale === 'en' ? a.hint_en : a.hint_zh}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-1 flex-shrink-0">
          {(a.supports_chat || a.supports_acp || a.registry_installable) && (
            <button
              type="button"
              data-probe-agent={a.id}
              disabled={Boolean(probing) || Boolean(connecting)}
              onClick={() => handleProbe(a.id)}
              title={t('agent.probe')}
              className="icon-btn !w-6 !h-6"
            >
              {isProbing ? <Loader2 size={11} className="animate-spin" /> : <Activity size={11} />}
            </button>
          )}
          {(a.supports_chat || a.supports_acp || a.registry_installable) ? (
            isConnected ? (
              <button
                type="button"
                onClick={() => { setAgentId(a.id); setDrawerMode('chat'); }}
                className="chip-btn is-active !h-6 !px-2 text-[10.5px]"
              >
                {t('agent.use_in_chat')}
              </button>
            ) : (
              <button
                type="button"
                data-connect-agent={a.id}
                disabled={Boolean(connecting)}
                onClick={() => handleConnect(a.id, null, true)}
                className="chip-btn is-subtle-active !h-6 !px-2 text-[10.5px]"
              >
                {isBusyConn && <Loader2 size={10} className="animate-spin" />}
                <span>{!a.supports_acp && a.registry_installable ? t('agent.install_connect') : t('agent.connect')}</span>
              </button>
            )
          ) : (
            <button
              type="button"
              onClick={() => {
                setAgentId(a.id);
                setMcpOpen(true);
                setDrawerMode('chat');
              }}
              className="chip-btn is-subtle-active !h-6 !px-2 text-[10.5px]"
            >
              MCP
            </button>
          )}
          {a.is_custom && (
            <button
              type="button"
              data-delete-agent={a.id}
              onClick={() => handleDeleteCustom(a.id, a.name)}
              title="Delete"
              className="icon-btn !w-6 !h-6"
            >
              <Trash2 size={11} />
            </button>
          )}
        </div>
      </div>
    );
  };

  return (
    <aside className="w-full flex-shrink-0 h-full border-l border-[var(--st-line)] bg-[var(--st-panel)] flex flex-col" aria-label="Agent Hub">
      {/* Header: 4-tab Segmented Mode Switcher + Reset + Close */}
      <div className="px-2.5 py-2 border-b border-[var(--st-line)] flex items-center justify-between gap-1.5 flex-shrink-0">
        <div className="seg-control">
          {[
            ['chat', t('agent.tab_chat'), MessageSquare],
            ['agents', t('agent.tab_agents'), Link2],
            ['usage', t('agent.tab_usage'), null],
            ['terminal', t('agent.tab_terminal'), Terminal],
          ].map(([modeId, lbl, IconComp]) => (
              <button
                key={modeId}
                type="button"
                data-drawer-mode={modeId}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => setDrawerMode(modeId)}
                className={`seg-item !px-2 !h-6 text-[11px] ${drawerMode === modeId ? 'is-active' : ''}`}
              >
                {drawerMode === modeId && (
                  <motion.span className="seg-pill-bg" layoutId="agent-drawer-mode-pill" transition={PILL_SPRING} />
                )}
                <span className="inline-flex items-center gap-1">
                  {IconComp && <IconComp size={11} />}
                  <span>{lbl}</span>
                </span>
              </button>
          ))}
        </div>

        <div className="flex items-center gap-0.5 flex-shrink-0">
          {drawerMode === 'chat' && (
            <>
              <button
                type="button"
                data-action="new-chat"
                className="icon-btn !w-6 !h-6"
                title={t('agent.new_chat')}
                disabled={!messages.length && !currentThreadId && !isBusy}
                onClick={handleNewThread}
              >
                <Plus size={14} />
              </button>
              <button
                type="button"
                data-action="toggle-chat-history"
                className="relative icon-btn !w-6 !h-6"
                aria-pressed={historyOpen}
                title={t('agent.history_title')}
                onClick={() => {
                  setHistoryOpen((v) => {
                    const next = !v;
                    if (next) setMcpOpen(false);
                    return next;
                  });
                }}
              >
                <History size={13} />
                {threads.length > 0 && !historyOpen && (
                  <span className="absolute top-1 right-1 w-1.5 h-1.5 rounded-full bg-[var(--st-text)] opacity-55 pointer-events-none" />
                )}
              </button>
              <button
                type="button"
                data-action="copy-optical-summary"
                className="icon-btn !w-6 !h-6"
                title={t('agent.copy_optical_summary')}
                disabled={!hasLoadedModel}
                onClick={handleCopyOpticalSummary}
              >
                {copiedKey === 'summary' ? <Check size={13} /> : <FileText size={13} />}
              </button>
              <button
                type="button"
                data-action="export-chat-md"
                className="icon-btn !w-6 !h-6"
                title={t('agent.export_chat')}
                disabled={!messages.length}
                onClick={handleExportChatMarkdown}
              >
                <Download size={13} />
              </button>
              <button
                type="button"
                className="icon-btn !w-6 !h-6"
                aria-pressed={mcpOpen}
                title={t('agent.mcp_bridge_title')}
                onClick={() => {
                  setMcpOpen((v) => {
                    const next = !v;
                    if (next) setHistoryOpen(false);
                    return next;
                  });
                }}
              >
                <McpBrandIcon size={13} />
              </button>
            </>
          )}
          <button type="button" className="icon-btn !w-6 !h-6" title="Close (A)" onClick={onClose}>
            <X size={14} />
          </button>
        </div>
      </div>

      <AnimatePresence mode="wait" initial={false}>
      {drawerMode === 'terminal' ? (
        <motion.div
          key="mode-terminal"
          initial={{ opacity: 0, y: 5 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -4 }}
          transition={{ duration: 0.14, ease: PANEL_EASE }}
          className="flex-1 min-h-0 flex flex-col"
        >
          <TerminalPane sync={sync} initialCommand={terminalPrefill} />
        </motion.div>
      ) : drawerMode === 'agents' ? (
        /* ======================== AGENTS HUB TAB ======================== */
        <motion.div
          key="mode-agents"
          initial={{ opacity: 0, y: 5 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -4 }}
          transition={{ duration: 0.14, ease: PANEL_EASE }}
          className="flex-1 min-h-0 flex flex-col text-xs"
        >
          <div className="px-3 py-2 border-b border-[var(--st-line)] flex items-center justify-between gap-2 bg-[var(--st-soft)]/50 flex-shrink-0">
            <span className="text-[11px] font-mono-tech text-[var(--st-muted)] truncate">
              {t('agent.hub_summary', { detected: doctor?.detected_count ?? 0, total: doctor?.catalog_count ?? catalogAgents.length })}
            </span>
            <button
              type="button"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => loadDoctor(true)}
              disabled={loadingDoc}
              className="chip-btn is-subtle-active !h-6 !px-2 text-[11px] flex-shrink-0"
            >
              <RefreshCw size={11} className={loadingDoc ? 'animate-spin' : ''} />
              <span>{t('agent.rescan')}</span>
            </button>
          </div>

          <div className="px-3 py-1.5 border-b border-[var(--st-line)] flex items-center gap-1 flex-shrink-0">
            <div className="seg-control !p-0.5">
              {[
                ['detected', t('agent.filter_detected', { count: doctor?.detected_count ?? 0 })],
                ['all', t('agent.filter_all', { count: doctor?.catalog_count ?? catalogAgents.length })],
              ].map(([fid, flbl]) => (
                <button
                  key={fid}
                  type="button"
                  data-agents-filter={fid}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => setHubFilter(fid)}
                  className={`seg-item !h-6 !px-2.5 text-[11px] ${hubFilter === fid ? 'is-active' : ''}`}
                >
                  {hubFilter === fid && (
                    <motion.span className="seg-pill-bg" layoutId="agent-hub-filter-pill" transition={PILL_SPRING} />
                  )}
                  <span>{flbl}</span>
                </button>
              ))}
            </div>
          </div>

          <div className="flex-1 min-h-0 overflow-y-auto p-3 space-y-3">
            {/* Global Proxy Strip (Agentero-inspired) */}
            <div data-testid="agent-proxy-card" className="instrument-sheet p-2.5 space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5">
                  <span className={`status-dot ${proxyEnabled ? 'dot-pass' : 'dot-muted'}`} />
                  <span className="text-[11px] font-semibold">{t('agent.proxy_label')}</span>
                </div>
                <div className="flex items-center gap-1">
                  {doctor?.proxy?.detected_system_proxy && (
                    <button
                      type="button"
                      onClick={() => {
                        setProxyUrl(doctor.proxy.detected_system_proxy);
                        setProxyEnabled(true);
                      }}
                      className="chip-btn is-subtle-active !h-5 !px-1.5 text-[9.5px] font-mono-tech"
                      title={doctor.proxy.detected_system_proxy}
                    >
                      {t('agent.proxy_detected')}
                    </button>
                  )}
                  <button
                    type="button"
                    data-proxy-toggle="true"
                    disabled={proxyBusy}
                    onClick={() => handleSaveProxy(!proxyEnabled, proxyUrl)}
                    className={`chip-btn !h-5 !px-2 text-[10px] font-mono-tech ${proxyEnabled ? 'is-active' : 'is-subtle-active'}`}
                  >
                    {proxyEnabled ? 'ON' : 'OFF'}
                  </button>
                </div>
              </div>
              <div className="flex items-center gap-1.5">
                <input
                  value={proxyUrl}
                  onChange={(e) => setProxyUrl(e.target.value)}
                  placeholder={t('agent.proxy_placeholder')}
                  className="flex-1 min-w-0 h-6 px-2 rounded-md bg-[var(--st-panel)] border border-[var(--st-line-strong)] font-mono-tech text-[10.5px] outline-none"
                />
                <button
                  type="button"
                  disabled={proxyBusy || !proxyUrl.trim()}
                  onClick={() => handleSaveProxy(proxyEnabled, proxyUrl)}
                  className="chip-btn is-subtle-active !h-6 !px-2 text-[10.5px]"
                >
                  {t('agent.proxy_save')}
                </button>
              </div>
            </div>

            {/* Registered Custom Agents (ACP & OpenAI-Compat) */}
            {customAgents.length > 0 && (
              <div className="instrument-sheet divide-y divide-[var(--st-line)]">
                <div className="px-3 py-1.5 text-[10.5px] font-semibold text-[var(--st-muted)] bg-[var(--st-soft)]/40">
                  {t('agent.custom_agents_header')} ({customAgents.length})
                </div>
                {customAgents.map(renderAgentRow)}
              </div>
            )}

            {/* Catalog / Detected Local Harnesses */}
            <div className="instrument-sheet divide-y divide-[var(--st-line)]">
              {hubAgents.map(renderAgentRow)}
            </div>

            {/* Universal Agent Registration (ACP CLI | OpenAI-Compatible API) */}
            <div data-testid="universal-agent-card" className="instrument-sheet p-3 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-semibold">{t('agent.add_universal')}</span>
                <div className="seg-control !p-0.5">
                  {[
                    ['acp', t('agent.transport_acp')],
                    ['openai_compat', t('agent.transport_http')],
                  ].map(([tid, tlbl]) => (
                    <button
                      key={tid}
                      type="button"
                      data-reg-transport={tid}
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => setRegTransport(tid)}
                      className={`seg-item !h-5 !px-2 text-[10px] ${regTransport === tid ? 'is-active' : ''}`}
                    >
                      {regTransport === tid && (
                        <motion.span className="seg-pill-bg" layoutId="agent-reg-transport-pill" transition={PILL_SPRING} />
                      )}
                      <span>{tlbl}</span>
                    </button>
                  ))}
                </div>
              </div>

              <AnimatePresence mode="wait" initial={false}>
              {regTransport === 'acp' ? (
                <motion.div
                  key="reg-acp"
                  initial={{ opacity: 0, y: 4 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -3 }}
                  transition={{ duration: 0.14, ease: PANEL_EASE }}
                  className="space-y-1.5"
                >
                  <input
                    value={regName}
                    onChange={(e) => setRegName(e.target.value)}
                    placeholder={t('agent.name_label')}
                    className="w-full h-7 px-2.5 rounded-lg bg-[var(--st-panel)] border border-[var(--st-line-strong)] text-[11px] outline-none"
                  />
                  <input
                    value={regCmd}
                    onChange={(e) => setRegCmd(e.target.value)}
                    placeholder={t('agent.custom_placeholder')}
                    className="w-full h-7 px-2.5 rounded-lg bg-[var(--st-panel)] border border-[var(--st-line-strong)] font-mono-tech text-[11px] outline-none"
                  />
                  <textarea
                    rows={2}
                    value={regEnvText}
                    onChange={(e) => setRegEnvText(e.target.value)}
                    placeholder={t('agent.env_placeholder')}
                    className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--st-panel)] border border-[var(--st-line-strong)] font-mono-tech text-[10.5px] outline-none resize-none"
                  />
                  <button
                    type="button"
                    disabled={!regCmd.trim() || regSaving}
                    onClick={handleRegisterAndConnect}
                    className="chip-btn is-active !h-7 w-full justify-center text-[11px] disabled:opacity-40"
                  >
                    {regSaving && <Loader2 size={11} className="animate-spin" />}
                    <span>{t('agent.save_connect')}</span>
                  </button>
                </motion.div>
              ) : (
                <motion.div
                  key="reg-http"
                  initial={{ opacity: 0, y: 4 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -3 }}
                  transition={{ duration: 0.14, ease: PANEL_EASE }}
                  className="space-y-1.5"
                >
                  <div className="flex items-center gap-1 flex-wrap">
                    {OPENAI_PRESETS.map((p) => (
                      <button
                        key={p.id}
                        type="button"
                        data-openai-preset={p.id}
                        onClick={() => {
                          setRegPreset(p.id);
                          setRegName(p.name);
                          setRegBaseUrl(p.baseUrl);
                          setRegDefaultModel(p.model);
                        }}
                        className={`chip-btn !h-5 !px-2 text-[10px] ${regPreset === p.id ? 'is-active' : 'is-subtle-active'}`}
                      >
                        {p.label}
                      </button>
                    ))}
                  </div>
                  <input
                    value={regName}
                    onChange={(e) => setRegName(e.target.value)}
                    placeholder={t('agent.name_label')}
                    className="w-full h-7 px-2.5 rounded-lg bg-[var(--st-panel)] border border-[var(--st-line-strong)] text-[11px] outline-none"
                  />
                  <input
                    value={regBaseUrl}
                    onChange={(e) => setRegBaseUrl(e.target.value)}
                    placeholder={t('agent.base_url')}
                    className="w-full h-7 px-2.5 rounded-lg bg-[var(--st-panel)] border border-[var(--st-line-strong)] font-mono-tech text-[11px] outline-none"
                  />
                  <input
                    type="password"
                    value={regApiKey}
                    onChange={(e) => setRegApiKey(e.target.value)}
                    placeholder={t('agent.api_key')}
                    className="w-full h-7 px-2.5 rounded-lg bg-[var(--st-panel)] border border-[var(--st-line-strong)] font-mono-tech text-[11px] outline-none"
                  />
                  <input
                    value={regDefaultModel}
                    onChange={(e) => setRegDefaultModel(e.target.value)}
                    placeholder={t('agent.default_model')}
                    className="w-full h-7 px-2.5 rounded-lg bg-[var(--st-panel)] border border-[var(--st-line-strong)] font-mono-tech text-[11px] outline-none"
                  />
                  <button
                    type="button"
                    disabled={!regBaseUrl.trim() || regSaving}
                    onClick={handleRegisterAndConnect}
                    className="chip-btn is-active !h-7 w-full justify-center text-[11px] disabled:opacity-40"
                  >
                    {regSaving && <Loader2 size={11} className="animate-spin" />}
                    <span>{t('agent.save_connect')}</span>
                  </button>
                </motion.div>
              )}
              </AnimatePresence>
            </div>

            {/* External MCP Bridge Config Copy */}
            {mcpSnippetText && (
              <div className="instrument-sheet p-3 space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] font-semibold inline-flex items-center gap-1.5">
                    <McpBrandIcon size={13} />
                    {t('agent.mcp_bridge_title')}
                  </span>
                </div>
                <div className="flex items-center gap-1 flex-wrap">
                  {[['codex_toml', 'Codex TOML'], ['claude_json', 'Claude JSON'], ['antigravity_json', 'Antigravity JSON'], ['cursor_json', 'Cursor JSON']].map(([k, lbl]) => (
                    <button
                      key={k}
                      type="button"
                      onClick={() => setMcpFormat(k)}
                      className={`chip-btn !h-5 !px-1.5 text-[10px] ${mcpFormat === k ? 'is-active' : 'is-subtle-active'}`}
                    >
                      {lbl}
                    </button>
                  ))}
                </div>
                <button
                  type="button"
                  onClick={() => copyText('mcp', mcpSnippetText)}
                  className="w-full h-7 rounded-lg border border-[var(--st-line)] bg-[var(--st-soft)] hover:bg-[var(--st-tint)] flex items-center justify-center gap-1.5 font-medium transition-colors"
                >
                  {copiedKey === 'mcp' ? <Check size={12} /> : <Copy size={12} />}
                  <span>{copiedKey === 'mcp' ? t('layout.copied') : t('agent.copy_mcp')}</span>
                </button>
              </div>
            )}
          </div>
        </motion.div>
      ) : drawerMode === 'usage' ? (
        /* ======================== USAGE ANALYTICS TAB ======================== */
        <motion.div
          key="mode-usage"
          initial={{ opacity: 0, y: 5 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -4 }}
          transition={{ duration: 0.14, ease: PANEL_EASE }}
          className="flex-1 min-h-0 flex flex-col text-xs"
        >
          <div className="px-3 py-2 border-b border-[var(--st-line)] flex items-center justify-between gap-2 flex-shrink-0">
            <div className="seg-control !p-0.5">
              {[
                ['today', t('usage.window_today')],
                ['last_7d', t('usage.window_7d')],
                ['last_30d', t('usage.window_30d')],
                ['all_time', t('usage.window_all')],
              ].map(([wid, wlbl]) => (
                <button
                  key={wid}
                  type="button"
                  data-usage-window={wid}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => { setUsageWinTouched(true); setUsageWindow(wid); }}
                  className={`seg-item !h-6 !px-2 text-[10.5px] ${usageWindow === wid ? 'is-active' : ''}`}
                >
                  {usageWindow === wid && (
                    <motion.span className="seg-pill-bg" layoutId="agent-usage-win-pill" transition={PILL_SPRING} />
                  )}
                  <span>{wlbl}</span>
                </button>
              ))}
            </div>
            <button
              type="button"
              className="icon-btn"
              title="Refresh usage"
              onClick={loadUsage}
              disabled={loadingUsage}
            >
              <RefreshCw size={12} className={loadingUsage ? 'animate-spin' : ''} />
            </button>
          </div>

          <div className="flex-1 min-h-0 overflow-y-auto p-3 space-y-3">
            {/* Live Session Context Meter */}
            {(sessionAlive || (sessionUsage && (sessionUsage.total_tokens > 0 || sessionUsage.size > 0))) && (
              <div className="instrument-sheet p-3 space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-semibold inline-flex items-center gap-1.5">
                    <AgentBrandIcon agentId={agentId} size={13} color />
                    {t('usage.live_context')} · {activeName}
                  </span>
                  <span className="font-mono-tech text-[11px] text-[var(--st-muted)]">
                    {contextPct !== null ? `${contextPct}%` : `${fmtTokens(sessionUsage?.total_tokens)} tok`}
                  </span>
                </div>
                {sessionUsage?.size > 0 && (
                  <div className="space-y-1">
                    <div className="h-1.5 rounded-full bg-[var(--st-soft)] overflow-hidden">
                      <div
                        className="h-full transition-all"
                        style={{
                          width: `${contextPct ?? 0}%`,
                          background: (contextPct ?? 0) > 85 ? '#c93b47' : '#255290',
                        }}
                      />
                    </div>
                    <div className="flex items-center justify-between text-[10.5px] font-mono-tech text-[var(--st-muted)]">
                      <span>{fmtTokens(sessionUsage.used)} / {fmtTokens(sessionUsage.size)}</span>
                      {sessionUsage.cost && (
                        <span>{sessionUsage.cost.amount.toFixed(4)} {sessionUsage.cost.currency}</span>
                      )}
                    </div>
                  </div>
                )}
              </div>
            )}

            {/* Window KPI Strip */}
            <div className="instrument-sheet grid grid-cols-3 divide-x divide-[var(--st-line)]">
              <div className="p-2.5">
                <div className="text-[10px] text-[var(--st-muted)]">{t('usage.total_tokens')}</div>
                <div className="text-[15px] font-semibold font-mono-tech mt-0.5">
                  {fmtTokens(activeWindowStats?.total_tokens)}
                </div>
              </div>
              <div className="p-2.5">
                <div className="text-[10px] text-[var(--st-muted)]">{t('usage.input_cache')}</div>
                <div className="text-[15px] font-semibold font-mono-tech mt-0.5">
                  {fmtTokens((activeWindowStats?.input_tokens || 0) + (activeWindowStats?.cache_read_tokens || 0))}
                </div>
              </div>
              <div className="p-2.5">
                <div className="text-[10px] text-[var(--st-muted)]">{t('usage.est_cost')}</div>
                <div className="text-[15px] font-semibold font-mono-tech mt-0.5">
                  {fmtUsd(activeWindowStats?.estimated_usd)}
                </div>
              </div>
            </div>

            {activeWindowStats && (
              <div className="px-1 flex items-center justify-between text-[10.5px] font-mono-tech text-[var(--st-muted)]">
                <span>{t('usage.sessions_turns', { sessions: activeWindowStats.sessions, turns: activeWindowStats.turns })}</span>
                <span>Out {fmtTokens(activeWindowStats.output_tokens)}</span>
              </div>
            )}

            {/* 7-Day Daily Trend */}
            {usageReport?.daily_7d?.length > 0 && (
              <div className="instrument-sheet p-3 space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-semibold">{t('usage.daily_chart')}</span>
                  <span className="text-[10px] font-mono-tech text-[var(--st-muted)]">
                    max {fmtTokens(maxDailyTokens)}
                  </span>
                </div>
                <div className="h-[88px] flex items-end gap-1.5 pt-2">
                  {usageReport.daily_7d.map((day) => {
                    const hPct = day.total_tokens > 0 ? Math.max(6, Math.round((day.total_tokens / maxDailyTokens) * 100)) : 2;
                    return (
                      <div key={day.date} className="flex-1 flex flex-col items-center gap-1 h-full justify-end" title={`${day.date}: ${fmtTokens(day.total_tokens)} (${fmtUsd(day.estimated_usd)})`}>
                        <div className="w-full flex-1 flex items-end justify-center">
                          <motion.div
                            initial={{ height: '0%' }}
                            animate={{ height: `${hPct}%` }}
                            transition={{ duration: 0.35, ease: PANEL_EASE }}
                            className="w-full max-w-[24px] rounded-t-sm"
                            style={{
                              background: day.total_tokens > 0 ? 'var(--st-text)' : 'var(--st-line)',
                              opacity: day.total_tokens > 0 ? 0.84 : 0.45,
                            }}
                          />
                        </div>
                        <span className="text-[9.5px] font-mono-tech text-[var(--st-muted)]">
                          {day.date.slice(5)}
                        </span>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {/* Provider Breakdown */}
            {usageReport?.by_provider && (
              <div className="instrument-sheet divide-y divide-[var(--st-line)]">
                <div className="px-3 py-2 text-[11px] font-semibold">{t('usage.by_provider')}</div>
                {[
                  ['claude', 'Claude Code'],
                  ['codex', 'Codex CLI'],
                  ['live_acp', 'Live ACP'],
                ].map(([pid, plabel]) => {
                  const row = usageReport.by_provider[pid];
                  return (
                    <div key={pid} className="px-3 py-2 flex items-center justify-between gap-2 bg-[var(--inst-bg)]">
                      <span className="inline-flex items-center gap-1.5 font-medium">
                        <AgentBrandIcon agentId={pid === 'live_acp' ? agentId : pid} size={13} color />
                        {plabel}
                      </span>
                      <span className="font-mono-tech text-[11px] text-[var(--st-muted)]">
                        {fmtTokens(row?.total_tokens)} · {fmtUsd(row?.estimated_usd)}
                      </span>
                    </div>
                  );
                })}
              </div>
            )}

            {/* Top Models Breakdown */}
            {usageReport?.by_model?.length > 0 ? (
              <div className="instrument-sheet divide-y divide-[var(--st-line)]">
                <div className="px-3 py-2 text-[11px] font-semibold">{t('usage.by_model')}</div>
                {usageReport.by_model.slice(0, 6).map((m) => (
                  <div key={`${m.provider}-${m.model}`} className="px-3 py-2 flex items-center justify-between gap-2 bg-[var(--inst-bg)]">
                    <div className="min-w-0">
                      <div className="font-mono-tech text-[11px] font-medium truncate">{m.model}</div>
                      <div className="text-[10px] font-mono-tech text-[var(--st-muted)]">
                        In {fmtTokens(m.input_tokens)} · Cache {fmtTokens(m.cache_tokens)} · Out {fmtTokens(m.output_tokens)}
                      </div>
                    </div>
                    <div className="text-right font-mono-tech flex-shrink-0">
                      <div className="text-[11px] font-semibold">{fmtTokens(m.total_tokens)}</div>
                      <div className="text-[10px] text-[var(--st-muted)]">{fmtUsd(m.estimated_usd)}</div>
                    </div>
                  </div>
                ))}
              </div>
            ) : !loadingUsage && (
              <div className="p-4 rounded-xl border border-dashed border-[var(--st-line)] text-center text-[11px] text-[var(--st-muted)]">
                {t('usage.empty')}
              </div>
            )}

            <div className="text-[10px] text-[var(--st-muted)] text-center pb-1">
              {t('usage.estimate_note')}
            </div>
          </div>
        </motion.div>
      ) : (
        /* ======================== AGENT CHAT TAB ======================== */
        <motion.div
          key="mode-chat"
          initial={{ opacity: 0, y: 5 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -4 }}
          transition={{ duration: 0.14, ease: PANEL_EASE }}
          className="flex-1 min-h-0 flex flex-col"
        >
          {/* Agent Selector Bar + One-Click Connect / Connected Pill */}
          <div className="px-2.5 py-1.5 border-b border-[var(--st-line)] flex items-center justify-between gap-1.5 flex-shrink-0">
            <div className="flex items-center gap-1 min-w-0 overflow-x-auto">
              {visibleAgentTabs.map(([id, label]) => {
                const meta = allAgents.find((a) => a.id === id);
                const dot = STATUS_DOT[meta?.status] || 'dot-muted';
                const active = agentId === id;
                return (
                  <button
                    key={id}
                    type="button"
                    data-agent-tab={id}
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => setAgentId(id)}
                    className={`relative chip-btn !h-6 !px-2 text-[11px] flex-shrink-0 ${active ? 'text-[var(--st-text)] font-semibold' : ''}`}
                  >
                    {active && (
                      <motion.span
                        layoutId="agent-chat-tab-pill"
                        transition={PILL_SPRING}
                        className="absolute inset-0 rounded-lg bg-[var(--st-accent-soft)] border border-[var(--st-line)]"
                      />
                    )}
                    <span className="relative z-10 inline-flex items-center gap-1.5">
                      <AgentBrandIcon agentId={id} size={13} color={active} />
                      <span className="truncate max-w-[74px]">{label}</span>
                      <span className={`status-dot ${dot}`} />
                    </span>
                  </button>
                );
              })}
            </div>

            {sessionAlive ? (
              <button
                type="button"
                data-action="disconnect-agent"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => handleDisconnect(agentId)}
                className="chip-btn is-subtle-active !h-6 !px-2 text-[10.5px] flex-shrink-0"
                title={t('agent.disconnect')}
              >
                <span className="status-dot dot-pass" />
                <span>{agentInfo?.tier?.name?.includes('Pro') ? 'Pro' : t('agent.connected')}</span>
                <Unplug size={10} />
              </button>
            ) : (
              <button
                type="button"
                data-action="connect-agent"
                disabled={connecting === agentId}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => handleConnect(agentId, null, false)}
                className="chip-btn is-active !h-6 !px-2 text-[10.5px] flex-shrink-0"
              >
                {connecting === agentId ? <Loader2 size={10} className="animate-spin" /> : <Link2 size={10} />}
                <span>{connecting === agentId ? t('agent.connecting') : t('agent.connect')}</span>
              </button>
            )}
          </div>

          {/* Optional Inline Conversation History Drawer */}
          <AnimatePresence initial={false}>
          {historyOpen && (
            <motion.div
              key="history-drawer"
              data-testid="agent-history-drawer"
              initial={{ opacity: 0, height: 0 }}
              animate={{ opacity: 1, height: 'auto' }}
              exit={{ opacity: 0, height: 0 }}
              transition={{ duration: 0.16, ease: PANEL_EASE }}
              className="overflow-hidden border-b border-[var(--st-line)] bg-[var(--st-panel)] flex-shrink-0"
            >
              <div className="px-3 py-2.5 space-y-1.5 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[12px] font-semibold text-[var(--st-text)]">
                    {t('agent.history_title')}
                  </span>
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      data-action="history-new-chat"
                      disabled={!messages.length && !currentThreadId && !isBusy}
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={handleNewThread}
                      className="chip-btn is-subtle-active !h-6 !px-2 text-[11px]"
                    >
                      <Plus size={11} />
                      <span>{t('agent.new_chat')}</span>
                    </button>
                    <button
                      type="button"
                      className="icon-btn !w-5 !h-5"
                      onClick={() => setHistoryOpen(false)}
                    >
                      <X size={11} />
                    </button>
                  </div>
                </div>

                {threads.length === 0 ? (
                  <div className="py-4 text-center text-[11.5px] text-[var(--st-muted)]">
                    {t('agent.history_empty')}
                  </div>
                ) : (
                  <div className="max-h-56 overflow-y-auto space-y-0.5 pr-0.5">
                    {threads.map((thr) => {
                      const isCurrent = thr.id === currentThreadId;
                      const timeText = fmtThreadTime(thr.updated_at || thr.created_at);
                      return (
                        <div
                          key={thr.id}
                          role="button"
                          tabIndex={0}
                          data-thread-id={thr.id}
                          onClick={() => handleSelectThread(thr.id)}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault();
                              handleSelectThread(thr.id);
                            }
                          }}
                          className={`group/thr w-full rounded-xl px-2.5 py-1.5 flex items-center justify-between gap-2 cursor-pointer transition-colors ${
                            isCurrent
                              ? 'bg-[var(--st-accent-soft)] text-[var(--st-text)] font-medium'
                              : 'hover:bg-[var(--st-soft)] text-[var(--st-text)]'
                          }`}
                        >
                          <span className="text-[12px] truncate min-w-0 flex-1">
                            {thr.title || t('agent.new_chat')}
                          </span>
                          <div className="flex items-center gap-1.5 flex-shrink-0">
                            {timeText && (
                              <span className="text-[10.5px] font-mono-tech text-[var(--st-muted)]">
                                {timeText}
                              </span>
                            )}
                            <button
                              type="button"
                              data-delete-thread={thr.id}
                              title={t('agent.history_delete')}
                              onClick={(e) => handleDeleteThread(e, thr.id)}
                              className="icon-btn !w-5 !h-5 opacity-0 group-hover/thr:opacity-100 focus:opacity-100 transition-opacity"
                            >
                              <Trash2 size={11} />
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            </motion.div>
          )}
          </AnimatePresence>

          {/* Optional Inline MCP Bridge Drawer */}
          <AnimatePresence initial={false}>
          {mcpOpen && mcpSnippetText && (
            <motion.div
              key="mcp-drawer"
              initial={{ opacity: 0, height: 0 }}
              animate={{ opacity: 1, height: 'auto' }}
              exit={{ opacity: 0, height: 0 }}
              transition={{ duration: 0.16, ease: PANEL_EASE }}
              className="overflow-hidden border-b border-[var(--st-line)] bg-[var(--st-soft)]/70 flex-shrink-0"
            >
              <div className="p-3 space-y-2 text-[11px]">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold">{activeName} · MCP</span>
                  <button type="button" className="icon-btn !w-5 !h-5" onClick={() => setMcpOpen(false)}>
                    <X size={11} />
                  </button>
                </div>
                <div className="flex items-center gap-1 flex-wrap">
                  {[['codex_toml', 'Codex TOML'], ['claude_json', 'Claude JSON'], ['antigravity_json', 'Antigravity JSON'], ['cursor_json', 'Cursor JSON']].map(([k, lbl]) => (
                    <button
                      key={k}
                      type="button"
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => setMcpFormat(k)}
                      className={`chip-btn !h-5 !px-1.5 text-[10px] ${mcpFormat === k ? 'is-active' : 'is-subtle-active'}`}
                    >
                      {lbl}
                    </button>
                  ))}
                </div>
                <button
                  type="button"
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => copyText('mcp', mcpSnippetText)}
                  className="w-full h-7 rounded-lg border border-[var(--st-line)] bg-[var(--st-panel)] hover:bg-[var(--st-tint)] flex items-center justify-center gap-1.5 font-medium transition-colors"
                >
                  {copiedKey === 'mcp' ? <Check size={12} /> : <Copy size={12} />}
                  <span>{copiedKey === 'mcp' ? t('layout.copied') : t('agent.copy_mcp')}</span>
                </button>
              </div>
            </motion.div>
          )}
          </AnimatePresence>

          {/* Auth Required Banner with OAuth + CLI Login + Proxy Shortcut */}
          <AnimatePresence initial={false}>
          {authRequired && authMethods.length > 0 && (
            <motion.div
              key="auth-banner"
              data-testid="agent-auth-banner"
              initial={{ opacity: 0, y: -6, scale: 0.99 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: -6, scale: 0.99 }}
              transition={{ duration: 0.16, ease: PANEL_EASE }}
              className="mx-3 mt-2.5 p-3 instrument-sheet space-y-2 flex-shrink-0"
            >
              <div className="flex items-center justify-between gap-1.5 text-[11.5px] font-semibold">
                <span className="inline-flex items-center gap-1.5">
                  <span className="status-dot dot-warn" />
                  <span>{activeName} · {t('agent.auth_required')}</span>
                </span>
                <button
                  type="button"
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => setDrawerMode('agents')}
                  className="chip-btn is-subtle-active !h-5 !px-1.5 text-[10px]"
                >
                  {t('agent.proxy_label')}
                </button>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {authMethods.map((m) => (
                  <button
                    key={m.id}
                    type="button"
                    data-auth-method={m.id}
                    disabled={Boolean(authBusyMethod)}
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => handleAuthenticate(m.id)}
                    className="chip-btn is-active !h-6 !px-2.5 text-[11px]"
                    title={m.description || m.name}
                  >
                    {authBusyMethod === m.id && <Loader2 size={10} className="animate-spin" />}
                    <span>{m.name}</span>
                  </button>
                ))}
                {activeMeta?.login_command && (
                  <button
                    type="button"
                    data-action="cli-login"
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => {
                      setTerminalPrefill(activeMeta.login_command);
                      setDrawerMode('terminal');
                    }}
                    className="chip-btn is-subtle-active !h-6 !px-2 text-[11px]"
                  >
                    <Terminal size={10} />
                    <span>{t('agent.cli_login')}</span>
                  </button>
                )}
              </div>
            </motion.div>
          )}
          </AnimatePresence>

          {/* Message Stream */}
          <div className="relative flex-1 min-h-0 flex flex-col">
            <div
              ref={streamBoxRef}
              onScroll={handleStreamScroll}
              className={`flex-1 min-h-0 overflow-y-auto px-3 pt-3 ${showScrollDown ? 'pb-12' : 'pb-4'} space-y-4 text-xs`}
            >
              {!messages.length ? (
                <div className="h-full min-h-[260px] flex flex-col items-center justify-center text-center px-3">
                  <div className="w-full space-y-3.5 rounded-2xl bg-[var(--st-soft)]/55 border border-[var(--st-line)] p-4">
                    <div className="space-y-1.5">
                      <div className="w-10 h-10 mx-auto rounded-2xl bg-[var(--st-panel)] border border-[var(--st-line)] shadow-xs flex items-center justify-center text-[var(--st-text)]">
                        <AgentBrandIcon agentId={agentId} size={20} color />
                      </div>
                      <div className="font-semibold text-[13px] tracking-tight text-[var(--st-text)]">
                        {activeName}
                      </div>
                      <p className="text-[11px] text-[var(--st-muted)] leading-relaxed">
                        {t('agent.empty_subtitle')}
                      </p>
                    </div>
                    <div className="w-full space-y-1.5">
                      {(QUICK_PROMPTS[locale] || QUICK_PROMPTS.zh).map((q, idx) => (
                        <motion.button
                          key={q}
                          type="button"
                          initial={{ opacity: 0, y: 6 }}
                          animate={{ opacity: 1, y: 0 }}
                          transition={{ duration: 0.18, delay: idx * 0.04, ease: PANEL_EASE }}
                          whileHover={{ x: 2 }}
                          whileTap={{ scale: 0.985 }}
                          onMouseDown={(e) => e.preventDefault()}
                          onClick={() => sendPrompt(q)}
                          className="group/qp w-full text-left px-3 py-2 rounded-xl bg-[var(--st-panel)] hover:bg-[var(--st-tint)] border border-[var(--st-line)] text-[11px] transition-colors flex items-center justify-between gap-2 cursor-pointer"
                        >
                          <span className="truncate">{q}</span>
                          <ArrowRight size={12} className="text-[var(--st-muted)] opacity-60 group-hover/qp:opacity-100 group-hover/qp:translate-x-0.5 transition-all flex-shrink-0" />
                        </motion.button>
                      ))}
                    </div>
                  </div>
                </div>
              ) : (
                messages.map((msg, msgIdx) => {
                  if (msg.role === 'user') {
                    return (
                      <motion.div
                        key={msg.id}
                        initial={{ opacity: 0, y: 6, scale: 0.99 }}
                        animate={{ opacity: 1, y: 0, scale: 1 }}
                        transition={{ duration: 0.16, ease: PANEL_EASE }}
                        className="flex flex-col items-end"
                      >
                        <div className="max-w-[85%] rounded-2xl rounded-br-sm px-3.5 py-2 bg-[var(--st-nav)] text-[var(--st-nav-text)] text-[12.5px] leading-[1.6] break-words shadow-xs">
                          {msg.content}
                        </div>
                      </motion.div>
                    );
                  }

                  const streamingThis = msg.status === 'streaming';
                  const thinkingThis = Boolean(streamingThis && !msg.content);
                  const isLatest = msgIdx === messages.length - 1;
                  const retryPrompt = findPrecedingUserPrompt(msgIdx);

                  return (
                    <motion.div
                      key={msg.id}
                      initial={{ opacity: 0, y: 6 }}
                      animate={{ opacity: 1, y: 0 }}
                      transition={{ duration: 0.18, ease: PANEL_EASE }}
                      className="group/msg w-full space-y-2"
                    >
                      <div className="flex items-center justify-between gap-2 text-[11px]">
                        <span className="inline-flex items-center gap-1.5 min-w-0 font-medium text-[var(--st-text)]">
                          <span className="w-5 h-5 rounded-md bg-[var(--st-soft)] border border-[var(--st-line)] inline-flex items-center justify-center flex-shrink-0">
                            <AgentBrandIcon agentId={agentId} size={12} color />
                          </span>
                          <span className="truncate">{activeName}</span>
                          {selectedModel && (
                            <span className="text-[10px] font-mono-tech text-[var(--st-muted)] truncate max-w-[140px]">
                              · {selectedModel}
                            </span>
                          )}
                        </span>
                        {streamingThis && (
                          <span className="inline-flex items-center gap-1 text-[10px] font-mono-tech text-[var(--st-muted)] flex-shrink-0">
                            <span className="status-dot dot-warn animate-pulse" />
                            <span>LIVE</span>
                          </span>
                        )}
                      </div>

                      <div className="pl-0.5 space-y-2">
                        <ThinkingDisclosure
                          thought={msg.thought || ''}
                          isThinking={thinkingThis}
                          durationMs={msg.thought_duration_ms}
                          locale={locale}
                        />

                        <ToolExecutionTimeline
                          toolCalls={msg.tool_calls || []}
                          locale={locale}
                        />

                        {msg.content ? (
                          <MarkdownMessage text={msg.content} streaming={streamingThis} />
                        ) : streamingThis && !msg.thought ? (
                          <div className="inline-flex items-center gap-2 text-[11.5px] text-[var(--st-muted)] py-1">
                            <span className="status-dot dot-warn animate-pulse" />
                            <span className="studio-shimmer-text">{t('agent.thinking_active')}…</span>
                          </div>
                        ) : null}

                        {msg.pending_permission && (
                          <div className="p-2.5 rounded-xl bg-[var(--st-panel)] border border-[var(--st-line)] space-y-2">
                            <div className="flex items-center gap-1.5 font-medium text-[11px]">
                              <ShieldAlert size={13} className="text-[#f59e0b]" />
                              <span className="truncate">{msg.pending_permission.title}</span>
                            </div>
                            <div className="flex flex-wrap gap-1">
                              {msg.pending_permission.options.map((opt) => (
                                <button
                                  key={opt.optionId}
                                  type="button"
                                  onClick={() => respondPerm(msg.pending_permission.request_id, opt.optionId, opt.kind?.startsWith('reject'))}
                                  className={`chip-btn !h-6 !px-2 text-[11px] ${
                                    opt.kind?.startsWith('allow') ? 'is-active' : 'is-subtle-active'
                                  }`}
                                >
                                  {opt.name}
                                </button>
                              ))}
                            </div>
                          </div>
                        )}

                        {msg.pending_elicitation && (
                          <div data-testid="agent-elicitation-form" className="p-2.5 rounded-xl bg-[var(--st-panel)] border border-[var(--st-line)] space-y-2">
                            <div className="text-[11px] font-medium">{msg.pending_elicitation.message}</div>
                            <div className="space-y-1.5">
                              {Object.entries(msg.pending_elicitation.requestedSchema?.properties || {}).map(([fieldKey, propDef]) => {
                                const stateKey = `${msg.pending_elicitation.request_id}:${fieldKey}`;
                                const val = elicitValues[stateKey] ?? (propDef?.default ?? '');
                                return (
                                  <div key={fieldKey} className="space-y-0.5">
                                    <label className="block text-[10px] font-mono-tech text-[var(--st-muted)]">
                                      {propDef?.title || fieldKey}
                                    </label>
                                    {Array.isArray(propDef?.enum) ? (
                                      <CompactPopoverSelect
                                        value={val}
                                        options={propDef.enum.map((opt) => ({ value: String(opt), name: String(opt) }))}
                                        onChange={(nextVal) => setElicitValues((prev) => ({ ...prev, [stateKey]: nextVal }))}
                                        ariaLabel={propDef?.title || fieldKey}
                                        placement="bottom"
                                        maxWidth={260}
                                      />
                                    ) : (
                                      <input
                                        type={propDef?.type === 'number' || propDef?.type === 'integer' ? 'number' : 'text'}
                                        value={val}
                                        onChange={(e) => setElicitValues((prev) => ({ ...prev, [stateKey]: e.target.value }))}
                                        className="w-full h-6 px-2 rounded-md bg-[var(--st-panel)] border border-[var(--st-line-strong)] text-[11px] outline-none"
                                      />
                                    )}
                                  </div>
                                );
                              })}
                            </div>
                            <div className="flex items-center gap-1.5">
                              <button
                                type="button"
                                onClick={() => respondElicit(msg.pending_elicitation.request_id, 'accept', msg.pending_elicitation.requestedSchema)}
                                className="chip-btn is-active !h-6 !px-2.5 text-[11px]"
                              >
                                {t('agent.elicitation_submit')}
                              </button>
                              <button
                                type="button"
                                onClick={() => respondElicit(msg.pending_elicitation.request_id, 'cancel', msg.pending_elicitation.requestedSchema)}
                                className="chip-btn is-subtle-active !h-6 !px-2.5 text-[11px]"
                              >
                                {t('agent.elicitation_cancel')}
                              </button>
                            </div>
                          </div>
                        )}

                        {msg.copy_prompt && (
                          <button
                            type="button"
                            onClick={() => copyText(msg.id, msg.copy_prompt)}
                            className="chip-btn is-subtle-active !h-7 w-full justify-center text-[11px]"
                          >
                            {copiedKey === msg.id ? <Check size={12} /> : <Copy size={12} />}
                            <span>{copiedKey === msg.id ? t('layout.copied') : 'Copy Prompt'}</span>
                          </button>
                        )}

                        {!streamingThis && (
                          <MessageActionBar
                            content={msg.content || ''}
                            usage={msg.usage}
                            isLatest={isLatest}
                            locale={locale}
                            onRetry={retryPrompt ? () => sendPrompt(retryPrompt.prompt, retryPrompt.displayText) : null}
                          />
                        )}
                      </div>
                    </motion.div>
                  );
                })
              )}
              <div ref={streamEndRef} />
            </div>

            <AnimatePresence>
              {showScrollDown && (
                <motion.button
                  key="scroll-bottom"
                  type="button"
                  initial={{ opacity: 0, y: 8, scale: 0.94 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  exit={{ opacity: 0, y: 6, scale: 0.94 }}
                  transition={{ duration: 0.16, ease: PANEL_EASE }}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => {
                    isNearBottomRef.current = true;
                    setShowScrollDown(false);
                    streamEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
                  }}
                  className="absolute bottom-3 left-1/2 -translate-x-1/2 z-20 bg-[var(--st-panel)] border border-[var(--st-line-strong)] chip-btn !h-7 !px-3 text-[11px] rounded-full shadow-md"
                >
                  <ArrowDown size={11} />
                  <span>{t('agent.scroll_bottom')}</span>
                </motion.button>
              )}
            </AnimatePresence>
          </div>

          {/* Bottom Composer with Smooth Glass Model, Permission Sync & Config Popovers */}
          <div className="p-2.5 border-t border-[var(--st-line)] flex-shrink-0 space-y-1.5">
            <div className="flex items-center justify-between gap-1.5 flex-wrap text-[10.5px]">
              <div className="flex items-center gap-1.5 min-w-0 flex-wrap">
                {modelChoices.length > 0 ? (
                  <div className="inline-flex items-center gap-1 min-w-0">
                    <CompactPopoverSelect
                      testId="agent-model-select"
                      ariaLabel={t('agent.model_label')}
                      value={selectedModel}
                      options={modelChoices}
                      onChange={handleModelChange}
                      placement="top"
                      align="left"
                      maxWidth={192}
                      menuMinWidth={252}
                    />
                    <span className="text-[9.5px] font-mono-tech px-1.5 py-0.5 rounded bg-[var(--st-soft)] text-[var(--st-muted)] border border-[var(--st-line)] flex-shrink-0">
                      {sessionTransport === 'openai_compat' ? 'API' : 'ACP'} · {modelSource === 'live' ? t('agent.live_models_badge') : t('agent.local_models_badge')}
                    </span>
                  </div>
                ) : (
                  <button
                    type="button"
                    data-testid="agent-no-models-btn"
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => handleConnect(agentId, null, false)}
                    className="chip-btn is-subtle-active !h-6 !px-2 text-[10px] font-mono-tech"
                  >
                    {t('agent.no_models_yet')}
                  </button>
                )}
                {effortConfig ? (
                  <CompactPopoverSelect
                    key={`effort-${effortConfig.id}`}
                    testId="agent-effort-select"
                    ariaLabel={t('agent.effort_label')}
                    prefixLabel={t('agent.effort_label')}
                    value={effortConfig.currentValue ?? ''}
                    options={effortConfig.options}
                    onChange={(val) => handleConfigChange(effortConfig.id, val)}
                    placement="top"
                    align="left"
                    maxWidth={132}
                    menuMinWidth={164}
                  />
                ) : agentHasEffortModels && (
                  <span
                    data-testid="agent-effort-auto"
                    title={t('agent.effort_auto_tip')}
                    className="inline-flex items-center gap-1 h-6 px-2 rounded-md border border-[var(--st-line)] bg-[var(--st-soft)] text-[10px] font-mono-tech text-[var(--st-muted)] flex-shrink-0"
                  >
                    <span>{t('agent.effort_auto')}</span>
                  </span>
                )}
                {desktopPerms?.detected && (
                  <span
                    data-testid="agent-perm-badge"
                    title={`${t('agent.perm_synced')}${desktopPerms.permission_preset ? ` (${desktopPerms.permission_preset})` : ''}`}
                    className={`inline-flex items-center gap-1 h-6 px-2 rounded-md border text-[10px] font-mono-tech flex-shrink-0 ${
                      desktopPerms.skip_permissions
                        ? 'badge-pass'
                        : 'bg-[var(--st-soft)] border-[var(--st-line)] text-[var(--st-muted)]'
                    }`}
                  >
                    {desktopPerms.skip_permissions ? <Zap size={10} /> : <ShieldCheck size={10} />}
                    <span>{locale === 'en' ? desktopPerms.label_en : desktopPerms.label_zh}</span>
                  </span>
                )}
                {extraConfigSelects.slice(0, 2).map((opt, idx) => (
                  <CompactPopoverSelect
                    key={opt.id}
                    testId={`agent-config-${opt.id}`}
                    ariaLabel={opt.name || opt.id}
                    value={opt.currentValue ?? ''}
                    options={opt.options}
                    onChange={(val) => handleConfigChange(opt.id, val)}
                    placement="top"
                    align={idx > 0 ? 'right' : 'left'}
                    maxWidth={102}
                  />
                ))}
              </div>

              {(contextPct !== null || (sessionUsage?.total_tokens > 0)) && (
                <button
                  type="button"
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => setDrawerMode('usage')}
                  className="chip-btn is-subtle-active !h-5 !px-1.5 text-[10px] font-mono-tech"
                  title={t('usage.title')}
                >
                  {contextPct !== null
                    ? `${contextPct}% · ${fmtTokens(sessionUsage.used)}/${fmtTokens(sessionUsage.size)}`
                    : `${fmtTokens(sessionUsage.total_tokens)} tok`}
                </button>
              )}
            </div>

            <div className="relative">
              <AnimatePresence>
                {slashMatches.length > 0 && (
                  <motion.div
                    key="slash-menu"
                    initial={{ opacity: 0, y: 6, scale: 0.98 }}
                    animate={{ opacity: 1, y: 0, scale: 1 }}
                    exit={{ opacity: 0, y: 4, scale: 0.98 }}
                    transition={{ duration: 0.14, ease: PANEL_EASE }}
                    data-testid="agent-slash-menu"
                    className="absolute bottom-full left-0 right-0 mb-2 z-40 rounded-xl p-1 bg-[var(--st-panel)] border border-[var(--st-line-strong)] shadow-[var(--st-glass-shadow)] max-h-[340px] overflow-y-auto"
                  >
                    {slashMatches.map((item, idx) => (
                      <button
                        key={item.cmd}
                        type="button"
                        data-slash-cmd={item.cmd}
                        onMouseDown={(e) => e.preventDefault()}
                        onMouseEnter={() => setSlashIndex(idx)}
                        onClick={() => applySlashCommand(item)}
                        className={`w-full text-left px-2.5 py-1.5 rounded-lg flex items-center justify-between gap-2 text-[11.5px] transition-colors cursor-pointer ${
                          idx === slashIndex ? 'bg-[var(--st-accent-soft)] text-[var(--st-text)]' : 'text-[var(--st-muted)] hover:bg-[var(--st-soft)]'
                        }`}
                      >
                        <span className="font-mono-tech font-semibold text-[var(--st-text)]">{item.cmd}</span>
                        <span className="truncate">{locale === 'en' ? item.labelEn : item.labelZh}</span>
                      </button>
                    ))}
                  </motion.div>
                )}
              </AnimatePresence>
              <div className="composer-shell p-2 space-y-1.5">
                <textarea
                  rows={2}
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (slashMatches.length > 0) {
                      if (e.key === 'ArrowDown') {
                        e.preventDefault();
                        setSlashIndex((i) => (i + 1) % slashMatches.length);
                        return;
                      }
                      if (e.key === 'ArrowUp') {
                        e.preventDefault();
                        setSlashIndex((i) => (i - 1 + slashMatches.length) % slashMatches.length);
                        return;
                      }
                      if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey)) {
                        e.preventDefault();
                        applySlashCommand(slashMatches[slashIndex] || slashMatches[0]);
                        return;
                      }
                      if (e.key === 'Escape') {
                        e.preventDefault();
                        setInput('');
                        return;
                      }
                    }
                    if (e.key === 'Enter' && !e.shiftKey) {
                      e.preventDefault();
                      sendPrompt();
                    }
                  }}
                  placeholder={t('agent.placeholder', { name: activeName })}
                  className="w-full resize-none bg-transparent text-xs text-[var(--st-text)] placeholder:text-[var(--st-muted)] outline-none px-1 leading-relaxed"
                />
                <div className="flex items-center justify-between gap-2 pt-0.5">
                  <button
                    type="button"
                    data-testid="agent-attach-context-btn"
                    aria-pressed={attachContext}
                    title={t('agent.attach_context_tip')}
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => setAttachContext((v) => !v)}
                    className={`inline-flex items-center gap-1.5 h-6 px-2 rounded-lg border text-[10.5px] font-medium cursor-pointer transition-colors ${
                      attachContext
                        ? hasLoadedModel
                          ? 'bg-[var(--st-accent-soft)] border-[var(--st-line-strong)] text-[var(--st-text)]'
                          : 'bg-[var(--st-panel)]/70 border-[var(--st-line)] text-[var(--st-muted)]'
                        : 'bg-transparent border-transparent text-[var(--st-muted)] opacity-65 hover:opacity-100 hover:bg-[var(--st-tint)]'
                    }`}
                  >
                    <LensMarkIcon size={12} className={attachContext && hasLoadedModel ? 'text-[var(--st-text)]' : 'opacity-70'} />
                    <span>{t('agent.attach_context')}</span>
                    {attachContext && hasLoadedModel && (
                      <span className="font-mono-tech text-[9.5px] text-[var(--st-muted)]">
                        · {locale === 'en' ? `${modelSurfaceCount}S` : `${modelSurfaceCount}面`}
                      </span>
                    )}
                  </button>
                  <div className="flex items-center gap-1">
                    <SendStopButton
                      busy={isBusy}
                      disabled={!input.trim() || sending}
                      onSend={() => sendPrompt()}
                      onStop={() => sync.api.cancelAgentChat(agentId).catch(() => {})}
                      sendLabel={t('agent.send')}
                      stopLabel={t('agent.stop')}
                    />
                  </div>
                </div>
              </div>
            </div>
          </div>
        </motion.div>
      )}
      </AnimatePresence>
    </aside>
  );
}
