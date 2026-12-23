import { contextOf } from './workbench-api.js';

export function abortableDelay(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal.aborted) return reject(signal.reason);
    const cleanup = () => signal.removeEventListener('abort', cancel);
    const timer = setTimeout(() => { cleanup(); resolve(); }, ms);
    const cancel = () => { clearTimeout(timer); cleanup(); reject(signal.reason); };
    signal.addEventListener('abort', cancel, { once: true });
  });
}

export function canAdopt(current, incoming, instance) {
  if (incoming.service_instance_id !== instance) return false;
  return !current || current.service_instance_id !== instance || incoming.state_version > current.state_version
    || incoming.state_version === current.state_version && incoming.event_seq >= current.event_seq;
}

const WORKFLOW_TOOLS = new Set([
  'zemax_design_workflow',
  'zemax_register_design_proposal',
  'zemax_confirm_design_proposal',
  'zemax_claim_design_task',
  'zemax_update_design_task',
  'zemax_set_project',
  'zemax_load_file',
]);
export const isWorkflowEvent = (event) =>
  event?.kind === 'task_changed'
  || event?.kind === 'state_changed'
  || (event?.kind === 'finished' && WORKFLOW_TOOLS.has(event.tool));

function defaultWebSocketFactory(token) {
  if (!token || typeof globalThis.WebSocket !== 'function' || typeof globalThis.location !== 'object') return null;
  const proto = globalThis.location.protocol === 'https:' ? 'wss:' : 'ws:';
  if (!['http:', 'https:'].includes(globalThis.location.protocol)) return null;
  return new globalThis.WebSocket(`${proto}//${globalThis.location.host}/ws/workbench?token=${encodeURIComponent(token)}`);
}

export class WorkbenchSync {
  constructor(api, { delay = abortableDelay, random = Math.random, webSocketFactory = defaultWebSocketFactory } = {}) {
    this.api = api; this.delay = delay; this.random = random; this.webSocketFactory = webSocketFactory;
    this.listeners = new Set(); this.chatListeners = new Set(); this.epoch = 0; this.active = false; this.runGeneration = 0;
    this.view = {
      phase: 'connecting', transportConnected: false, transportMode: 'http',
      engine: null, snapshot: null, stale: true, error: '', authRequired: false, importing: false, canImportModel: true,
      engineBackend: null, capabilities: {}, canSwitchEngine: false, switchingEngine: false, workflowEventSeq: 0,
    };
  }
  subscribe(listener) { this.listeners.add(listener); return () => this.listeners.delete(listener); }
  subscribeAgentChat(listener) { this.chatListeners.add(listener); return () => this.chatListeners.delete(listener); }
  emit(changes) { this.view = { ...this.view, ...changes }; for (const listener of this.listeners) listener(this.view); }
  adopt(incoming, epoch) {
    if (!this.active || epoch !== this.epoch || this.abort?.signal.aborted || !canAdopt(this.view.engine, incoming, this.instance)) return false;
    this.cursor = Math.max(this.cursor || 0, incoming.event_seq);
    const running = incoming.tasks.pending.length > 0;
    const current = incoming.validity === 'valid' && Boolean(incoming.snapshot);
    const recent = incoming.tasks.recent[0];
    const taskError = !running && recent && ['failed', 'rejected'].includes(recent.status) ? recent.message || '操作失败' : '';
    this.emit({
      transportConnected: true, engine: incoming, snapshot: incoming.snapshot || this.view.snapshot,
      phase: running ? 'running' : current ? 'synced' : incoming.validity === 'initializing' ? 'connecting' : 'unavailable',
      stale: !current || running, error: incoming.error || taskError,
    });
    return true;
  }
  start() {
    if (this.active) return this.loop;
    this.active = true; this.loop = this.run(++this.runGeneration); return this.loop;
  }
  stop() { this.active = false; this.epoch += 1; this.runGeneration += 1; this.abort?.abort(); }
  reconnect() { this.abort?.abort(); }
  async _pumpWebSocket(session, epoch, signal) {
    const ws = this.webSocketFactory?.(session.token, session);
    if (!ws) return false;
    let opened = false;
    let refreshChain = Promise.resolve();
    const queueStateSync = () => {
      refreshChain = refreshChain.then(async () => {
        if (!this.active || epoch !== this.epoch || signal.aborted) return;
        const state = await this.api.readState(signal);
        if (state.service_instance_id !== this.instance) throw new Error('服务已重启，正在重新连接');
        this.adopt(state, epoch);
      });
      return refreshChain;
    };

    return new Promise((resolve, reject) => {
      const cleanup = () => {
        signal.removeEventListener('abort', onAbort);
        ws.onopen = ws.onmessage = ws.onerror = ws.onclose = null;
      };
      const onAbort = () => {
        cleanup();
        try { ws.close(); } catch { /* ignore */ }
        resolve(true);
      };
      signal.addEventListener('abort', onAbort, { once: true });

      ws.onopen = () => {
        opened = true;
        this.emit({ transportMode: 'ws' });
      };
      ws.onmessage = (event) => {
        let msg;
        try { msg = JSON.parse(event.data); } catch { return; }
        if (!msg || msg.protocol_version !== 2) return;
        if (msg.type === 'hello' && msg.state) {
          if (msg.state.service_instance_id !== this.instance) {
            cleanup();
            try { ws.close(); } catch { /* ignore */ }
            reject(new Error('服务已重启，正在重新连接'));
            return;
          }
          this.adopt(msg.state, epoch);
        } else if (msg.type === 'events') {
          if (msg.service_instance_id !== this.instance) {
            cleanup();
            try { ws.close(); } catch { /* ignore */ }
            reject(new Error('服务已停止，正在重新连接'));
            return;
          }
          if (msg.reset_required || (Array.isArray(msg.events) && msg.events.length > 0)) {
            const hasWorkflow = Boolean(msg.reset_required || (Array.isArray(msg.events) && msg.events.some(isWorkflowEvent)));
            queueStateSync()
              .then(() => {
                if (hasWorkflow && this.active && epoch === this.epoch && !signal.aborted) {
                  this.emit({ workflowEventSeq: this.view.workflowEventSeq + 1 });
                }
              })
              .catch((err) => {
                cleanup();
                try { ws.close(); } catch { /* ignore */ }
                reject(err);
              });
          }
          if (Number.isSafeInteger(msg.next_seq)) {
            this.cursor = Math.max(this.cursor || 0, msg.next_seq);
          }
        } else if (msg.type === 'engine_switched') {
          if (msg.service_instance_id !== this.instance) return;
          const caps = msg.capabilities || this.view.capabilities;
          this.emit({
            engineBackend: msg.engine_backend || caps?.engine_backend || this.view.engineBackend,
            capabilities: caps,
            canImportModel: caps?.model_import !== false,
            canRefreshNative: caps?.native_engine !== false,
            canAnalyze: caps?.analysis === true && caps?.analysis_schema_version === 1,
            canSwitchEngine: caps?.engine_switch === true,
            snapshot: msg.state?.snapshot || null,
            workflowEventSeq: this.view.workflowEventSeq + 1,
          });
          if (msg.state) this.adopt(msg.state, epoch);
        } else if (msg.type === 'agent_chat_event') {
          for (const listener of this.chatListeners) listener(msg);
        }
      };
      ws.onerror = () => {
        cleanup();
        try { ws.close(); } catch { /* ignore */ }
        if (!opened) resolve(false);
        else reject(new Error('WebSocket 连接已断开'));
      };
      ws.onclose = () => {
        cleanup();
        if (!opened) resolve(false);
        else reject(new Error('WebSocket 连接已关闭'));
      };
    });
  }
  async run(runGeneration) {
    let failures = 0;
    while (this.active && this.runGeneration === runGeneration) {
      const epoch = ++this.epoch;
      this.abort = new AbortController(); const signal = this.abort.signal;
      try {
        const session = await this.api.handshake(signal);
        if (!this.active || this.runGeneration !== runGeneration) return;
        if (epoch !== this.epoch || signal.aborted) continue;
        this.instance = session.service_instance_id; this.cursor = 0;
        this.emit({
          authRequired: false,
          canImportModel: session.capabilities?.model_import !== false,
          canRefreshNative: session.capabilities?.native_engine !== false,
          canCollaborate: session.capabilities?.collaboration === true && session.capabilities?.workflow_schema_version === 1,
          canAnalyze: session.capabilities?.analysis === true && session.capabilities?.analysis_schema_version === 1,
          canDesktopOpenPath: session.capabilities?.desktop_open_path === true,
          demoMode: session.capabilities?.demo_mode === true,
          canSwitchEngine: session.capabilities?.engine_switch === true,
          engineBackend: session.capabilities?.engine_backend
            || (session.capabilities?.demo_mode ? 'demo' : (session.capabilities?.native_engine === false ? 'workflow_only' : 'optiland')),
          capabilities: session.capabilities || {},
        });
        const initial = await this.api.readState(signal);
        if (initial.service_instance_id !== this.instance) throw new Error('服务已重启，正在重新连接');
        this.adopt(initial, epoch);
        failures = 0;

        if (session.capabilities?.websocket === true && this.webSocketFactory) {
          const handled = await this._pumpWebSocket(session, epoch, signal);
          if (handled) continue;
        }
        this.emit({ transportMode: 'http' });
        while (this.active && !signal.aborted) {
          const events = await this.api.events(this.instance, this.cursor, signal);
          if (!this.active || epoch !== this.epoch || signal.aborted) break;
          if (events.closed || events.service_instance_id !== this.instance) throw new Error('服务已停止，正在重新连接');
          failures = 0;
          if (events.reset_required || events.events.length) {
            const state = await this.api.readState(signal);
            if (state.service_instance_id !== this.instance) throw new Error('服务已重启，正在重新连接');
            this.adopt(state, epoch);
            if (events.reset_required || events.events.some(isWorkflowEvent)) {
              this.emit({ workflowEventSeq: this.view.workflowEventSeq + 1 });
            }
          }
          this.cursor = Math.max(this.cursor, events.next_seq);
        }
      } catch (error) {
        if (!this.active || this.runGeneration !== runGeneration) break;
        if (signal.aborted) continue;
        const authDenied = error?.status === 403 || error?.code === 'AUTH_REQUIRED';
        this.emit({
          transportConnected: false,
          authRequired: authDenied,
          phase: authDenied ? 'unavailable' : (this.view.snapshot ? 'reconnecting' : 'unavailable'),
          stale: true,
          error: authDenied
            ? (error.message || '需要本地授权令牌才能连接工程服务')
            : (this.view.snapshot ? '连接已断开，显示上次读取' : error.message || '本地工程服务未连接'),
        });
        const ms = Math.min(10000, 1000 * 2 ** Math.min(failures++, 4)) + Math.floor(this.random() * 150);
        this.abort = new AbortController();
        try { await this.delay(ms, this.abort.signal); } catch { /* resume/unmount */ }
      }
    }
  }
  async refresh() {
    if (!this.active) return;
    const signal = this.abort.signal, epoch = this.epoch;
    try { await this.api.refresh(signal); }
    catch (error) { if (this.active && epoch === this.epoch && !signal.aborted) this.emit({ error: error.message }); }
  }
  async importModel(file) {
    if (!this.active || !this.view.engine || !this.view.canImportModel || this.view.importing || ['reconnecting', 'connecting'].includes(this.view.phase)) return;
    const epoch = this.epoch, signal = this.abort.signal, context = contextOf(this.view.engine);
    this.emit({ importing: true, error: '' });
    try {
      const reply = await this.api.importModel(file, context, signal);
      this.adopt(reply.state || this.view.engine, epoch);
      if (reply.result?.status === 'error' || reply.result?.status === 'rejected') throw new Error(reply.result.message || '打开模型失败');
    } catch (error) {
      if (this.active) this.emit({ error: signal.aborted || epoch !== this.epoch ? '结果未知，请刷新核对' : error.message });
    } finally { if (this.active) this.emit({ importing: false }); }
  }
  async openModelPath(filepath) {
    if (!this.active || !this.view.engine || !this.view.canImportModel || this.view.importing || ['reconnecting', 'connecting'].includes(this.view.phase)) return;
    const epoch = this.epoch, signal = this.abort.signal, context = contextOf(this.view.engine);
    this.emit({ importing: true, error: '' });
    try {
      const reply = await this.api.openModelPath(filepath, context, signal);
      this.adopt(reply.state || this.view.engine, epoch);
      if (reply.result?.status === 'error' || reply.result?.status === 'rejected') throw new Error(reply.result.message || '打开模型失败');
    } catch (error) {
      if (this.active) this.emit({ error: signal.aborted || epoch !== this.epoch ? '结果未知，请刷新核对' : error.message });
    } finally { if (this.active) this.emit({ importing: false }); }
  }
  async switchEngine(targetEngine, opts = {}) {
    if (!this.active || !this.view.canSwitchEngine || this.view.switchingEngine) return null;
    const epoch = this.epoch, signal = this.abort?.signal;
    this.emit({ switchingEngine: true, error: '' });
    try {
      const reply = await this.api.switchEngine(targetEngine, opts, signal);
      if (this.active && epoch === this.epoch) {
        const caps = reply.capabilities || this.view.capabilities;
        this.emit({
          engineBackend: reply.engine_backend || caps?.engine_backend || targetEngine,
          capabilities: caps,
          canImportModel: caps?.model_import !== false,
          canRefreshNative: caps?.native_engine !== false,
          canAnalyze: caps?.analysis === true && caps?.analysis_schema_version === 1,
          canSwitchEngine: caps?.engine_switch === true,
          snapshot: reply.state?.snapshot || null,
          workflowEventSeq: this.view.workflowEventSeq + 1,
        });
        if (reply.state) this.adopt(reply.state, epoch);
      }
      return reply;
    } finally {
      if (this.active) this.emit({ switchingEngine: false });
    }
  }
}
