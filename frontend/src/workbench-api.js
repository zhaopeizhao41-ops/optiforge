import { validateHistoryList, validateHistoryEntry } from './workbench-history.js';
import { validateAnalysisHistory, validateAnalysisHistoryEntry } from './workbench-analysis-history.js';
import { decodeDesignTaskHistoryResponse, designTaskHistoryRequest, validateDesignTaskHistory } from './design-task-history.js';
import { milestoneArtifactRequest, validateMilestoneArtifact } from './stage-geometry-artifact.js';
import { qualityArtifactRequest, validateQualityArtifact } from './stage-quality-artifact.js';
import { getDesktopSessionToken } from './studio/desktop-bridge.js';

const VERSION = 2;
const AUTH_REQUIRED_MESSAGE = '需要本地授权令牌才能连接工程服务，请通过桌面端或带启动令牌的链接打开';
const bootstrapByWindow = new WeakMap();

function consumeBootstrapToken() {
  const win = globalThis.window;
  if (!win || !win.location) return null;
  const hash = String(win.location.hash || '');
  if (hash) {
    const raw = hash.startsWith('#') ? hash.slice(1) : hash;
    const params = new URLSearchParams(raw);
    const token = params.get('bootstrap');
    if (token && token.trim()) {
      const clean = token.trim();
      bootstrapByWindow.set(win, clean);
      params.delete('bootstrap');
      const rest = params.toString();
      const nextUrl = `${win.location.pathname || ''}${win.location.search || ''}${rest ? `#${rest}` : ''}`;
      try {
        win.history?.replaceState?.(null, '', nextUrl);
      } catch { /* ignore history API restrictions */ }
      return clean;
    }
  }
  return bootstrapByWindow.get(win) || null;
}
const contextKeys = ['service_instance_id', 'state_version', 'model_id', 'active_project', 'model_project'];
export const contextOf = (value) => Object.fromEntries(contextKeys.map((key) => [key, value[key]]));

function check(condition, message = '本地工程服务协议不兼容，请更新并重启') {
  if (!condition) throw new Error(message);
}
function version(value) { check(value?.protocol_version === VERSION); return value; }
const counter = (value) => Number.isSafeInteger(value) && value >= 0;

export function validateState(value) {
  version(value);
  check(typeof value.service_instance_id === 'string' && counter(value.state_version) && counter(value.event_seq)
    && typeof value.context_valid === 'boolean'
    && counter(value.model_revision) && ['initializing', 'valid', 'uncertain', 'unavailable'].includes(value.validity)
    && Array.isArray(value.tasks?.pending) && Array.isArray(value.tasks?.recent));
  if (value.snapshot) {
    check(value.snapshot.schema_version === 1 && Array.isArray(value.snapshot.model?.surfaces)
      && value.snapshot_context?.service_instance_id === value.service_instance_id
      && value.snapshot_context.model_id === value.model_id && value.snapshot_context.state_version === value.state_version
      && value.snapshot_context.model_revision === value.model_revision);
  }
  check(value.validity !== 'valid' || Boolean(value.snapshot) && value.context_valid);
  return value;
}

function abortErrorOf(signal) {
  if (signal?.reason) return signal.reason;
  const err = new Error('Aborted');
  err.name = 'AbortError';
  return err;
}

function unwrapSignal(signalOrOpts) {
  if (!signalOrOpts) return undefined;
  if (typeof signalOrOpts === 'object' && 'signal' in signalOrOpts) return signalOrOpts.signal;
  return signalOrOpts;
}

export function createWorkbenchApi(fetcher = globalThis.fetch.bind(globalThis)) {
  let session;
  let handshakeGeneration = 0;
  async function request(path, { signal, read = false, decode, skipSessionToken = false, ...options } = {}, retry = true) {
    let response;
    try {
      const baseHeaders = !skipSessionToken && session ? { 'X-OptiForge-Token': session.token } : {};
      response = await fetcher(path, { ...options, signal, cache: 'no-store',
        headers: { ...baseHeaders, ...options.headers } });
    } catch (error) {
      if (signal?.aborted) throw error;
      throw new Error(read ? '连接已断开，显示上次读取' : '结果未知，请刷新核对');
    }
    if (response.status === 403 && read && retry) {
      await handshake(signal);
      return request(path, { signal, read, decode, skipSessionToken, ...options }, false);
    }
    const isSessionAuthDenied = path === '/api/session' && response.status === 403;
    let result;
    try { result = decode && response.ok ? await decode(response) : await response.json(); }
    catch (error) {
      if (signal?.aborted || error?.name === 'AbortError') throw abortErrorOf(signal);
      if (isSessionAuthDenied) {
        throw Object.assign(new Error(AUTH_REQUIRED_MESSAGE), { status: 403, code: 'AUTH_REQUIRED' });
      }
      throw Object.assign(new Error(read ? '无法读取工程服务响应' : '结果未知，请刷新核对'), { status: response.status });
    }
    if (!response.ok) {
      const fallbackMsg = isSessionAuthDenied
        ? AUTH_REQUIRED_MESSAGE
        : (read ? '工程服务暂不可用' : '结果未知，请刷新核对');
      throw Object.assign(new Error(result?.message || fallbackMsg),
        { status: response.status, code: result?.code || (isSessionAuthDenied ? 'AUTH_REQUIRED' : undefined) });
    }
    if (signal?.aborted) throw abortErrorOf(signal);
    return version(result);
  }
  async function handshake(signal) {
    const generation = ++handshakeGeneration;
    const desktopToken = await getDesktopSessionToken();
    const sessionHeaders = {};
    if (desktopToken) {
      sessionHeaders['X-OptiForge-Token'] = desktopToken;
    } else {
      const bootstrapToken = consumeBootstrapToken();
      if (bootstrapToken) {
        sessionHeaders['X-OptiForge-Bootstrap'] = bootstrapToken;
      }
    }
    const value = await request('/api/session', {
      signal,
      read: true,
      skipSessionToken: true,
      ...(Object.keys(sessionHeaders).length ? { headers: sessionHeaders } : {}),
    }, false);
    const effectiveToken = typeof value.token === 'string' && value.token ? value.token : desktopToken;
    check(typeof effectiveToken === 'string' && effectiveToken.length > 0 && typeof value.service_instance_id === 'string');
    const resolved = value.token === effectiveToken ? value : { ...value, token: effectiveToken };
    if (generation === handshakeGeneration) session = resolved;
    return resolved;
  }
  return {
    handshake,
    getSession() { return session; },
    async getEngineStatus(signal) {
      return request('/api/engine', { read: true, signal });
    },
    async switchEngine(engine, { preserveModel = true } = {}, signal) {
      const value = await request('/api/engine/switch', {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ engine, preserve_model: preserveModel }),
      });
      if (value.state) validateState(value.state);
      return value;
    },
    async detectAgents(signal) {
      return request('/api/agents/detect', { read: true, signal });
    },
    async saveCustomAgent(payload, signal) {
      return request('/api/agents/registry/agent', {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
    },
    async deleteCustomAgent(agentId, signal) {
      return request(`/api/agents/registry/agent/${encodeURIComponent(agentId)}`, {
        method: 'DELETE',
        signal,
      });
    },
    async setAgentProxy({ enabled, url }, signal) {
      return request('/api/agents/registry/proxy', {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled, url }),
      });
    },
    async probeAgent(agentId, signal) {
      return request('/api/agents/probe', {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ agent_id: agentId }),
      });
    },
    async respondAgentElicitation({ agentId, requestId, action = 'accept', content = null }, signal) {
      return request('/api/agents/chat/elicitation', {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ agent_id: agentId, request_id: requestId, action, content }),
      });
    },
    async getAgentChatState(agentId, signal) {
      const q = agentId ? `?agent_id=${encodeURIComponent(agentId)}` : '';
      return request(`/api/agents/chat/state${q}`, { read: true, signal });
    },
    async sendAgentChat({ agentId, prompt, displayText = null, attachContext = true, customCommand = null }, signal) {
      return request('/api/agents/chat/send', {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          agent_id: agentId,
          prompt,
          ...(displayText ? { display_text: displayText } : {}),
          attach_context: attachContext,
          ...(customCommand ? { custom_command: customCommand } : {}),
        }),
      });
    },
    async respondAgentPermission({ agentId, requestId, optionId = null, cancelled = false }, signal) {
      return request('/api/agents/chat/permission', {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          agent_id: agentId,
          request_id: requestId,
          option_id: optionId,
          cancelled,
        }),
      });
    },
    async cancelAgentChat(agentId, signal) {
      return request('/api/agents/chat/cancel', {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ agent_id: agentId }),
      });
    },
    async newAgentChatThread(agentId, signal) {
      return request('/api/agents/chat/new', {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ agent_id: agentId }),
      });
    },
    async selectAgentChatThread({ agentId, threadId }, signal) {
      return request('/api/agents/chat/select', {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ agent_id: agentId, thread_id: threadId }),
      });
    },
    async deleteAgentChatThread({ agentId, threadId }, signal) {
      return request('/api/agents/chat/delete', {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ agent_id: agentId, thread_id: threadId }),
      });
    },
    async connectAgent({ agentId, customCommand = null, modelId = null }, signal) {
      return request('/api/agents/connect', {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          agent_id: agentId,
          ...(customCommand ? { custom_command: customCommand } : {}),
          ...(modelId ? { model_id: modelId } : {}),
        }),
      });
    },
    async authenticateAgent({ agentId, methodId }, signal) {
      return request('/api/agents/authenticate', {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ agent_id: agentId, method_id: methodId }),
      });
    },
    async disconnectAgent(agentId, signal) {
      return request('/api/agents/disconnect', {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ agent_id: agentId }),
      });
    },
    async setAgentModel({ agentId, modelId }, signal) {
      return request('/api/agents/model', {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ agent_id: agentId, model_id: modelId }),
      });
    },
    async setAgentConfig({ agentId, configId, value }, signal) {
      return request('/api/agents/config', {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ agent_id: agentId, config_id: configId, value }),
      });
    },
    async getAgentUsage(signal) {
      return request('/api/agents/usage', { read: true, signal });
    },
    async checkDfm(signal) {
      return request('/api/dfm/check', { read: true, signal });
    },
    async listDeliverables(projectName = null, signalOrOpts) {
      const signal = unwrapSignal(signalOrOpts);
      const q = projectName ? `?project_name=${encodeURIComponent(projectName)}` : '';
      return request(`/api/deliverables${q}`, { read: true, signal });
    },
    async listDeliverableProjects(signalOrOpts) {
      const signal = unwrapSignal(signalOrOpts);
      return request('/api/deliverables/projects', { read: true, signal });
    },
    async previewDeliverable(relPath, projectName = null, signalOrOpts) {
      const signal = unwrapSignal(signalOrOpts);
      const params = new URLSearchParams({ path: relPath });
      if (projectName) params.set('project_name', projectName);
      return request(`/api/deliverables/preview?${params}`, { read: true, signal });
    },
    async readDeliverableContent(relPath, projectName = null, signalOrOpts) {
      const signal = unwrapSignal(signalOrOpts);
      if (signal?.aborted) throw abortErrorOf(signal);
      const params = new URLSearchParams({ path: relPath });
      if (projectName) params.set('project_name', projectName);
      let response;
      try {
        response = await fetcher(`/api/deliverables/file?${params}`, {
          signal,
          cache: 'no-store',
          headers: session ? { 'X-OptiForge-Token': session.token } : {},
        });
      } catch (err) {
        if (signal?.aborted || err?.name === 'AbortError') throw abortErrorOf(signal);
        throw err;
      }
      if (signal?.aborted) throw abortErrorOf(signal);
      if (response.status === 403) {
        await handshake(signal);
        if (signal?.aborted) throw abortErrorOf(signal);
        try {
          response = await fetcher(`/api/deliverables/file?${params}`, {
            signal,
            cache: 'no-store',
            headers: session ? { 'X-OptiForge-Token': session.token } : {},
          });
        } catch (err) {
          if (signal?.aborted || err?.name === 'AbortError') throw abortErrorOf(signal);
          throw err;
        }
      }
      if (signal?.aborted) throw abortErrorOf(signal);
      if (!response.ok) throw new Error('Failed to load deliverable content');
      const contentType = response.headers.get('content-type') || '';
      if (contentType.startsWith('image/')) {
        const blob = await response.blob();
        if (signal?.aborted) throw abortErrorOf(signal);
        return { kind: 'image', url: URL.createObjectURL(blob), mime: contentType };
      }
      const text = await response.text();
      if (signal?.aborted) throw abortErrorOf(signal);
      return { kind: 'text', text, mime: contentType };
    },
    async openModelPath(filepath, context, signal) {
      const value = await request('/api/model/open-path', {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ protocol_version: VERSION, expected_context: contextOf(context), filepath }),
      });
      check('result' in value && value.context && 'operation_id' in value);
      if (value.state) validateState(value.state);
      return value;
    },
    async readMilestoneArtifact(scope, options, signal) {
      const payload = milestoneArtifactRequest(scope, options);
      const value = await request('/api/tool', { method: 'POST', read: true, signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ protocol_version: VERSION, name: 'zemax_design_workflow',
          arguments: { action: 'milestone_artifact', project_name: payload.source.project_name, payload } }) });
      const validated = await validateMilestoneArtifact(value, payload.source);
      check(validated.artifact.id === payload.artifact_id, '阶段几何归档与请求 ID 不一致');
      if (signal?.aborted) throw signal.reason || new Error('Aborted');
      return value;
    },
    async readMilestoneQualityArtifact(scope, options, signal) {
      const payload = qualityArtifactRequest(scope, options);
      const value = await request('/api/tool', { method: 'POST', read: true, signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ protocol_version: VERSION, name: 'zemax_design_workflow',
          arguments: { action: 'milestone_quality_artifact', project_name: payload.source.project_name, payload } }) });
      const validated = await validateQualityArtifact(value, payload.source);
      check(validated.artifact.id === payload.artifact_id, '阶段像质归档与请求 ID 不一致');
      if (signal?.aborted) throw signal.reason || new Error('Aborted');
      return value;
    },
    async readDesignTaskHistory(scope, options = {}, signal) {
      const history = designTaskHistoryRequest(scope, options);
      const value = await request('/api/tool', { method: 'POST', read: true, signal, decode: decodeDesignTaskHistoryResponse,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ protocol_version: VERSION, name: 'zemax_list_design_tasks',
          arguments: { project_name: history.source.project_name, history } }) });
      return validateDesignTaskHistory(value, history.source, { limit: history.limit });
    },
    async readAnalysisHistory(scope, signal) {
      const query = new URLSearchParams({instance_id:scope.service_instance_id,project_name:scope.project_name});
      return validateAnalysisHistory(await request(`/api/analysis-history?${query}`,{read:true,signal}),scope);
    },
    async readAnalysisHistoryEntry(id, scope, signal) {
      const query = new URLSearchParams({instance_id:scope.service_instance_id,project_name:scope.project_name});
      const value = validateAnalysisHistoryEntry(await request(`/api/analysis-history/${encodeURIComponent(id)}?${query}`,{read:true,signal}),scope);
      check(value.entry.id===id,'分析记录与请求不一致');
      return value;
    },
    async readHistory(scope, signal) {
      const query = new URLSearchParams({instance_id:scope.service_instance_id,project_name:scope.project_name});
      return validateHistoryList(await request(`/api/history?${query}`,{read:true,signal}),scope);
    },
    async readHistoryEntry(id, scope, signal) {
      const query = new URLSearchParams({instance_id:scope.service_instance_id,project_name:scope.project_name});
      const value = validateHistoryEntry(await request(`/api/history/${encodeURIComponent(id)}?${query}`,{read:true,signal}),scope);
      check(value.entry.id===id,'历史条目与请求不一致');
      return value;
    },
    async workflow(action='view',project_name=null,payload={},expected_workflow=null,expectedInstance=null) {
      if (action === 'view') {
        const query = project_name ? `?project_name=${encodeURIComponent(project_name)}` : '';
        const result = await request(`/api/workflow${query}`, { read: true });
        if (result?.status !== 'success') throw Object.assign(new Error(result?.message || '流程操作未完成'), { code: result?.code });
        check(result.workflow_schema_version === 1 && result.context && result.draft && result.tasks, '流程数据版本不兼容');
        check(!expectedInstance || result.service_instance_id === expectedInstance, '服务实例已改变，请重新读取后核对');
        return result;
      }
      const state=await request('/api/state',{read:true});
      check(!expectedInstance || expectedInstance===state.service_instance_id,'服务实例已改变，请重新读取后核对');
      const value=await request('/api/tool',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({protocol_version:VERSION,name:'zemax_design_workflow',
          arguments:{action,project_name,payload,expected_workflow},expected_context:contextOf(state)})});
      const result=value.result;
      if(result?.status!=='success')throw Object.assign(new Error(result?.message || '流程操作未完成'),{code:result?.code});
      check(result.workflow_schema_version===1 && result.context && result.draft && result.tasks,'流程数据版本不兼容');
      check(result.service_instance_id===state.service_instance_id,'服务实例已改变，请重新读取后核对');
      return result;
    },
    async analysis(settings, context, signal) {
      const value = await request('/api/analysis', { method:'POST',signal,
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify({protocol_version:VERSION,expected_context:contextOf(context),settings}) });
      check(value.status==='accepted' && typeof value.key==='string' && typeof value.operation_id==='string',value.message || '分析请求未接受');
      return value;
    },
    async readAnalysis(id, signal) {
      const value = await request(`/api/analyses/${encodeURIComponent(id)}`,{read:true,signal});
      check(value.analysis_schema_version===1 && value.source && value.items && value.settings
        && typeof value.result_id==='string' && typeof value.key==='string' && Array.isArray(value.verdicts),'分析结果格式不兼容');
      return value;
    },
    async trace(settings, context, signal) {
      const value = await request('/api/trace', { method: 'POST', signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ protocol_version: VERSION, expected_context: contextOf(context), settings }) });
      check(value.status === 'accepted' && typeof value.operation_id === 'string' && typeof value.key === 'string', value.message || '追迹请求未接受');
      return value;
    },
    async readTrace(id, signal) {
      const value = await request(`/api/traces/${encodeURIComponent(id)}`, { read: true, signal });
      check(value.trace_schema_version === 1 && typeof value.settings_hash === 'string' && value.source
        && Array.isArray(value.rays) && value.rays.length <= 243 && value.units
        && rayArrayValid(value.rays), '追迹结果格式不兼容');
      return value;
    },
    async readState(signal) { return validateState(await request('/api/state', { signal, read: true })); },
    async events(instance, after, signal) {
      const value = await request(`/api/events?instance_id=${encodeURIComponent(instance)}&after_seq=${after}&timeout_ms=20000`, { signal, read: true });
      check(typeof value.service_instance_id === 'string' && counter(value.next_seq) && typeof value.reset_required === 'boolean'
        && Array.isArray(value.events) && value.events.every((event) => counter(event.seq) && typeof event.kind === 'string'));
      return value;
    },
    async refresh(signal) {
      const value = await request('/api/refresh', { method: 'POST', read: true, signal,
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ protocol_version: VERSION }) });
      check(value.status === 'accepted' && typeof value.operation_id === 'string', value.message || '刷新任务未接受');
      return value;
    },
    async importModel(file, context, signal) {
      check(/\.(zmx|zos)$/i.test(file.name), '请选择 .zmx 或 .zos 文件');
      check(file.size > 0 && file.size <= 32 * 1024 * 1024, '文件大小应在 0–32 MB 之间');
      const value = await request('/api/model/import', { method: 'POST', body: file, signal,
        headers: { 'Content-Type': 'application/octet-stream', 'X-File-Name': encodeURIComponent(file.name),
          'X-OptiForge-Protocol': String(VERSION), 'X-Expected-Context': encodeURIComponent(JSON.stringify(contextOf(context))) } });
      check('result' in value && value.context && 'operation_id' in value);
      if (value.state) validateState(value.state);
      return value;
    },
    async uiRegister(instanceId, uiSessionId, page, signal) {
      const value = await request('/api/ui/session', { method: 'POST', signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ protocol_version: VERSION, service_instance_id: instanceId,
          ui_session_id: uiSessionId, page }) });
      check(value.online === true && value.ui_session_id === uiSessionId && value.service_instance_id === instanceId, '前端会话注册失败');
      return value;
    },
    async uiHeartbeat(instanceId, uiSessionId, page, signal) {
      const value = await request('/api/ui/heartbeat', { method: 'POST', signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ protocol_version: VERSION, service_instance_id: instanceId,
          ui_session_id: uiSessionId, page }) });
      check(value.protocol_version === VERSION && value.ui_session_id === uiSessionId && value.service_instance_id === instanceId, '前端心跳响应不兼容');
      return value;
    },
    async uiAck(instanceId, uiSessionId, commandId, status, actualPage, reason = null, signal, actualFocus = null) {
      const value = await request('/api/ui/ack', { method: 'POST', signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ protocol_version: VERSION, service_instance_id: instanceId,
          ui_session_id: uiSessionId, command_id: commandId, status, actual_page: actualPage, reason,
          ...(actualFocus ? { actual_focus: actualFocus } : {}) }) });
      check(value.receipt?.command_id === commandId && value.receipt?.status === status
        && value.service_instance_id === instanceId, '前端确认未被工作台接受');
      return value;
    },
  };
}

function rayArrayValid(rays) {
  return rays.every((ray) => Array.isArray(ray.points) && ray.points.length <= 200
    && ray.points.every((p) => Number.isInteger(p.surface) && Array.isArray(p.xyz) && p.xyz.length === 3 && p.xyz.every(Number.isFinite)));
}
