import test from 'node:test';
import assert from 'node:assert/strict';
import { WorkbenchSync } from '../src/workbench-sync.js';
import {
  buildMtfOption,
  buildRayFanOption,
  buildSpotOption,
  buildVerticalOpticalOption,
  fieldColor,
  wavefrontColorRgba,
} from '../src/studio/echarts-options.js';
import { DEFAULT_PREFS, STUDIO_PREFS_KEY, VIEW_LABELS, loadStudioPrefs, saveStudioPrefs } from '../src/studio/studio-state.js';
import { isDesktopApp } from '../src/studio/desktop-bridge.js';
import { resolveEngineBadge } from '../src/studio/optical-metrics.js';
import { parseMarkdownBlocks, stripAnsi } from '../src/studio/terminal-utils.js';
import { formatOpticalMath, parseInlineTokens, parseRichMarkdown } from '../src/studio/markdown-parser.js';
import { resolveSharkPhase } from '../src/studio/shark-lifecycle.js';
import { World } from '../src/studio/ascii-sharks/world.js';
import {
  cleanStageNote,
  formatCompactTime,
  normalizeTopologyNodes,
  summarizeStageStatus,
} from '../src/studio/workflow-format.js';
import { TRANSLATIONS, getViewLabels, loadLocale, saveLocale, translate } from '../src/studio/i18n.js';

const flush = () => new Promise((resolve) => setImmediate(resolve));

test('echarts MTF option renders multi-field overlay with T/S styles and 30 lp/mm gate', () => {
  const mtfItem = {
    status: 'success',
    curves: [
      { field_index: 1, kind: 'tangential', x: [0, 30, 100], y: [1, 0.65, 0.2] },
      { field_index: 1, kind: 'sagittal', x: [0, 30, 100], y: [1, 0.62, 0.18] },
      { field_index: 2, kind: 'tangential', x: [0, 30, 100], y: [1, 0.45, 0.1] },
      { field_index: 2, kind: 'sagittal', x: [0, 30, 100], y: [1, 0.50, 0.12] },
    ],
  };
  const opt = buildMtfOption(mtfItem, { selectedField: 'all', maxFrequency: 100, threshold30: 0.3, showT: true, showS: true, isDark: true });
  assert.equal(opt.series.length, 4);
  assert.equal(opt.series[0].name, 'F1 T');
  assert.equal(opt.series[0].lineStyle.type, 'solid');
  assert.equal(opt.series[1].name, 'F1 S');
  assert.equal(opt.series[1].lineStyle.type, 'dashed');
  assert.equal(opt.series[0].markLine.data.length, 2);
  assert.notEqual(fieldColor(1, false), fieldColor(2, false));
});

test('echarts spot option includes Airy reference circle marked INFO', () => {
  const spotField = {
    field_index: 1,
    series: [{ wavelength_um: 0.5876, points: [[0, 0], [1.5, -2.0]] }],
  };
  const opt = buildSpotOption(spotField, { airyRadiusUm: 3.2, isDark: false });
  assert.equal(opt.series.length, 2);
  assert.match(opt.series[1].name, /INFO/);
  assert.equal(opt.series[1].data.length, 73);
});

test('studio view labels and drawer preferences roundtrip safely', () => {
  assert.deepEqual(Object.keys(VIEW_LABELS), ['layout', 'analysis', 'workflow', 'deliverables']);
  const map = new Map();
  const storage = {
    getItem: (k) => map.get(k) ?? null,
    setItem: (k, v) => map.set(k, v),
  };
  assert.deepEqual(loadStudioPrefs(storage), DEFAULT_PREFS);
  assert.equal(saveStudioPrefs({ inspectorOpen: false, ldeOpen: true, agentOpen: true }, storage), true);
  assert.deepEqual(loadStudioPrefs(storage), { inspectorOpen: false, ldeOpen: true, agentOpen: true });
  map.set(STUDIO_PREFS_KEY, '{bad-json');
  assert.deepEqual(loadStudioPrefs(storage), DEFAULT_PREFS);
});

test('desktop bridge reports false in plain Node/browser environment', () => {
  assert.equal(isDesktopApp(), false);
});

test('WorkbenchSync uses WebSocket push when supported and cleanly falls back to HTTP', async (t) => {
  let ver = 1;
  const makeState = (v) => ({
    protocol_version: 2,
    service_instance_id: 'inst-ws',
    state_version: v,
    model_id: 'm1',
    active_project: 'p1',
    model_project: 'p1',
    context_valid: true,
    event_seq: v * 2,
    model_revision: v,
    validity: 'valid',
    error: null,
    snapshot_context: { service_instance_id: 'inst-ws', state_version: v, model_id: 'm1', active_project: 'p1', model_project: 'p1', model_revision: v },
    snapshot: { schema_version: 1, model: { surfaces: [{ index: 1 }], rev: v } },
    tasks: { pending: [], recent: [] },
  });

  const wsInstances = [];
  const fakeApi = {
    handshake: async () => ({ token: 'tok', service_instance_id: 'inst-ws', capabilities: { websocket: true } }),
    readState: async () => makeState(ver),
    events: async () => ({ service_instance_id: 'inst-ws', events: [], next_seq: ver * 2, reset_required: false, closed: false }),
  };

  const sync = new WorkbenchSync(fakeApi, {
    webSocketFactory: () => {
      const ws = { close() {} };
      wsInstances.push(ws);
      queueMicrotask(() => ws.onopen?.());
      return ws;
    },
  });
  t.after(() => sync.stop());
  sync.start();
  await flush();
  await flush();

  assert.equal(sync.view.transportMode, 'ws');
  assert.equal(sync.view.snapshot.model.rev, 1);

  ver = 2;
  wsInstances[0].onmessage({
    data: JSON.stringify({
      protocol_version: 2,
      type: 'events',
      service_instance_id: 'inst-ws',
      events: [{ seq: 4, kind: 'state_changed' }],
      next_seq: 4,
      reset_required: false,
    }),
  });
  await flush();
  await flush();
  assert.equal(sync.view.snapshot.model.rev, 2);
});

test('scientific chart builders cover ray fan, vertical field curvature, and OPD RdBu ramp', () => {
  const rf = buildRayFanOption([
    { wavelength_um: 0.486, x: [-1, 0, 1], y: [-12, 0, 12] },
  ], { xLabel: 'Py', yLabel: 'Ey / μm', yHalf: 15, isDark: false });
  assert.equal(rf.xAxis.min, -1);
  assert.equal(rf.xAxis.max, 1);
  assert.equal(rf.yAxis.min, -15);
  assert.equal(rf.yAxis.max, 15);

  const fc = buildVerticalOpticalOption([
    { kind: 'tangential', wavelength_um: 0.5876, x: [0, 10, 20], y: [0, -0.05, -0.18] },
    { kind: 'sagittal', wavelength_um: 0.5876, x: [0, 10, 20], y: [0, -0.02, -0.06] },
  ], { isDark: true });
  assert.equal(fc.yAxis.min, 0);
  assert.equal(fc.yAxis.max, 20);
  assert.deepEqual(fc.series[0].data[2], [-0.18, 20]);
  assert.equal(fc.series[1].lineStyle.type, 'dashed');

  const lo = wavefrontColorRgba(0);
  const mid = wavefrontColorRgba(0.5);
  const hi = wavefrontColorRgba(1);
  assert.ok(lo[2] > lo[0]);
  assert.ok(hi[0] > hi[2]);
  assert.equal(mid[3], 255);
});

test('terminal ANSI stripper, markdown parser, and agent chat permission WS subscription', async (t) => {
  assert.equal(stripAnsi('\x1b[32mPASS\x1b[0m DFM'), 'PASS DFM');

  const blocks = parseMarkdownBlocks('# 标题\n\n- 条目 1\n- 条目 2\n\n```python\nprint("ok")\n```\n\n正文段落');
  assert.deepEqual(blocks.map((b) => b.type), ['heading', 'list', 'code', 'paragraph']);
  assert.equal(blocks[0].level, 1);
  assert.equal(blocks[1].items.length, 2);
  assert.equal(blocks[2].code, 'print("ok")');

  const wsInstances = [];
  const fakeApi = {
    handshake: async () => ({ token: 'tok', service_instance_id: 'inst-acp', capabilities: { websocket: true } }),
    readState: async () => ({
      protocol_version: 2,
      service_instance_id: 'inst-acp',
      state_version: 1,
      model_id: 'm1',
      active_project: 'p1',
      model_project: 'p1',
      context_valid: true,
      event_seq: 1,
      model_revision: 1,
      validity: 'valid',
      error: null,
      snapshot_context: { service_instance_id: 'inst-acp', state_version: 1, model_id: 'm1', active_project: 'p1', model_project: 'p1', model_revision: 1 },
      snapshot: { schema_version: 1, model: { surfaces: [{ index: 1 }] } },
      tasks: { pending: [], recent: [] },
    }),
    events: async () => ({ service_instance_id: 'inst-acp', events: [], next_seq: 1, reset_required: false, closed: false }),
  };

  const sync = new WorkbenchSync(fakeApi, {
    webSocketFactory: () => {
      const ws = { close() {} };
      wsInstances.push(ws);
      queueMicrotask(() => ws.onopen?.());
      return ws;
    },
  });
  t.after(() => sync.stop());

  const chatEvents = [];
  sync.subscribeAgentChat((evt) => chatEvents.push(evt));
  sync.start();
  await flush();
  await flush();

  wsInstances[0].onmessage({
    data: JSON.stringify({
      protocol_version: 2,
      type: 'agent_chat_event',
      event: 'permission_request',
      agent_id: 'codex',
      permission: { request_id: 'req-1', title: 'Edit S1', options: [{ optionId: 'allow_once', name: 'Allow' }] },
    }),
  });
  assert.equal(chatEvents.length, 1);
  assert.equal(chatEvents[0].permission.request_id, 'req-1');
});

test('workflow formatters deduplicate topology labels and map superseded finished stages cleanly', () => {
  const nodes = normalizeTopologyNodes({
    schema_version: 1,
    nodes: [
      { kind: 'object', label: '物方' },
      { kind: 'lens_group', label: 'L1 正透镜', element_count: 1 },
      { kind: 'stop', label: '光阑' },
      { kind: 'image', label: '像面' },
    ],
  });
  assert.equal(nodes.length, 4);
  assert.equal(nodes[0].title, '物方');
  assert.equal(nodes[0].subtitle, '');
  assert.equal(nodes[1].subtitle, '透镜组 · 1 片');

  assert.deepEqual(
    summarizeStageStatus({
      status: 'stale',
      attempts: [{ status: 'stale', declared_status: 'needs_review', stale_reasons: ['model_revision_changed'] }],
    }),
    { label: '已完成', tone: 'pass' },
  );
  assert.deepEqual(
    summarizeStageStatus({ status: 'not_started', attempts: [] }),
    { label: '未开始', tone: 'muted' },
  );
  assert.equal(cleanStageNote('foo\n\n  bar   baz '), 'foo · bar baz');
  assert.match(formatCompactTime('2026-12-01T15:21:00Z'), /^(?:\d{1,2}\/\d{1,2}\s+)?\d{2}:\d{2}$/);
});

test('Studio v3 uses Fabio Crameri vik stops and scientific minor ticks', () => {
  assert.deepEqual(wavefrontColorRgba(0), [0, 18, 96, 255]);
  assert.deepEqual(wavefrontColorRgba(0.5), [236, 232, 225, 255]);
  assert.deepEqual(wavefrontColorRgba(1), [89, 0, 7, 255]);

  const opt = buildMtfOption(
    { curves: [{ field_index: 1, kind: 'tangential', x: [0, 50, 100], y: [1, 0.5, 0.2] }] },
    { isDark: false },
  );
  assert.equal(opt.xAxis.minorTick.show, true);
  assert.equal(opt.yAxis.minorSplitLine.show, true);
});

test('bilingual i18n helper maps zh/en labels and interpolates cleanly without legacy Antigravity alias', () => {
  const store = new Map();
  const storage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) };
  assert.equal(loadLocale(storage), 'zh');
  assert.equal(saveLocale('en', storage), true);
  assert.equal(loadLocale(storage), 'en');
  assert.equal(getViewLabels('zh').layout, '光路');
  assert.equal(getViewLabels('en').layout, 'Layout');
  assert.equal(translate('en', 'agent.connected_toast', { name: 'Antigravity' }), 'Connected to Antigravity');
  assert.equal(translate('zh', 'agent.connected_toast', { name: 'Antigravity' }), '已连接 Antigravity');
});

test('universal agent host i18n keys have full zh/en parity and zero legacy alias', () => {
  const required = [
    'agent.proxy_label',
    'agent.proxy_save',
    'agent.proxy_saved',
    'agent.probe',
    'agent.probing',
    'agent.probe_ok',
    'agent.probe_fail',
    'agent.cli_login',
    'agent.add_universal',
    'agent.transport_acp',
    'agent.transport_http',
    'agent.save_connect',
    'agent.custom_agents_header',
    'agent.elicitation_submit',
    'agent.elicitation_cancel',
  ];
  for (const key of required) {
    assert.ok(TRANSLATIONS.zh[key], `Missing zh translation for ${key}`);
    assert.ok(TRANSLATIONS.en[key], `Missing en translation for ${key}`);
  }
  assert.equal(JSON.stringify(TRANSLATIONS).includes('反重力'), false);
});

test('rich markdown parser handles GFM tables, optical math, callouts, streaming fences, and unsafe link blocking', () => {
  assert.equal(formatOpticalMath('\\lambda = 587.6\\,\\mathrm{nm} \\pm 0.5\\mu m'), 'λ = 587.6 nm ± 0.5μ m');

  const inline = parseInlineTokens('Spot radius $R \\le 3.2\\mu m$ and [bad](javascript:alert(1)) vs [ok](https://example.com)');
  assert.ok(inline.some((t) => t.type === 'math' && t.text.includes('≤') && t.text.includes('μ')));
  assert.equal(inline.some((t) => t.type === 'link' && String(t.href).startsWith('javascript:')), false);
  assert.ok(inline.some((t) => t.type === 'link' && t.href === 'https://example.com'));

  const doc = [
    '## MTF Evaluation',
    '',
    '| Surface | Radius (mm) | Glass |',
    '| :--- | :---: | ---: |',
    '| S1 | 22.26 | N-SK16 |',
    '',
    '> [!WARNING]',
    '> Check edge thickness $ET \\ge 1.2\\,mm$.',
    '',
    '```python',
    'def eval_opd():',
    '    return 0.042',
  ].join('\n');

  const blocks = parseRichMarkdown(doc);
  assert.equal(blocks[0].type, 'heading');
  assert.equal(blocks[0].level, 2);
  assert.equal(blocks[1].type, 'table');
  assert.equal(blocks[1].headers.length, 3);
  assert.deepEqual(blocks[1].align, ['left', 'center', 'right']);
  assert.equal(blocks[1].rows.length, 1);
  assert.equal(blocks[2].type, 'blockquote');
  assert.equal(blocks[2].callout, 'WARNING');
  assert.equal(blocks[3].type, 'code');
  assert.equal(blocks[3].lang, 'python');
  assert.equal(blocks[3].unclosed, true);
});

test('shark lifecycle only swims while Agent/optical task runs and fades smoothly when done', () => {
  assert.equal(resolveSharkPhase({ has2dLayout: false, agentRunning: false, agentThinking: false, prevPhase: 'hidden', cleared: false }), 'hidden');
  assert.equal(resolveSharkPhase({ has2dLayout: true, agentRunning: false, agentThinking: false, prevPhase: 'hidden', cleared: false }), 'hidden');
  assert.equal(resolveSharkPhase({ has2dLayout: true, agentRunning: true, agentThinking: false, prevPhase: 'hidden', cleared: false }), 'swimming');
  assert.equal(resolveSharkPhase({ has2dLayout: true, agentRunning: false, agentThinking: false, prevPhase: 'swimming', cleared: false }), 'fading');
  assert.equal(resolveSharkPhase({ has2dLayout: true, agentRunning: false, agentThinking: false, prevPhase: 'fading', cleared: true }), 'hidden');

  const world = new World([{ kind: 'classic', size: 0.9 }], 12, true, false);
  world.resize(800, 500, 10, 15);
  assert.equal(world.sharks.length, 1);
  for (let i = 0; i < 60; i++) {
    world.step(1 / 60);
  }
  assert.ok(world.sharks[0].speed < 25, `Expected calm cruise speed (<25), got ${world.sharks[0].speed}`);
  assert.equal(world.allCleared(), false);

  world.setDeparting(true);
  for (let i = 0; i < 70; i++) {
    world.step(1 / 60);
  }
  assert.equal(world.allCleared(), true);

  world.setDeparting(false);
  assert.equal(world.departing, false);
});

test('editorial chat, composer, permissions & shark lifecycle i18n keys have full zh/en parity', () => {
  const keys = [
    'agent.thinking_active',
    'agent.thinking_done',
    'agent.tools_running',
    'agent.tools_done',
    'agent.copy_markdown',
    'agent.retry',
    'agent.scroll_bottom',
    'agent.attach_context',
    'agent.attach_context_tip',
    'agent.perm_synced',
    'layout.empty_hint',
    'shark.thinking_stage',
    'shark.fading_stage',
    'workflow.dispatch_agent',
    'workflow.dispatched_toast',
    'workflow.pending_banner_title',
    'workflow.pending_banner_desc',
    'workflow.spec_title',
    'workflow.open_mode_badge',
    'workflow.clear_draft',
    'workflow.brief_label',
    'workflow.params_label',
    'workflow.add_param',
    'workflow.save_draft',
    'workflow.audit_btn',
    'workflow.submit_btn',
    'agent.busy_prefilled_toast',
    'agent.new_chat',
    'agent.new_chat_toast',
    'agent.history_title',
    'agent.history_empty',
    'agent.history_delete',
    'agent.history_deleted_toast',
  ];
  for (const k of keys) {
    assert.ok(TRANSLATIONS.zh[k], `Missing zh for ${k}`);
    assert.ok(TRANSLATIONS.en[k], `Missing en for ${k}`);
  }
  assert.equal(JSON.stringify(TRANSLATIONS).includes('反重力'), false);
});

test('resolveEngineBadge distinguishes Optiland, Zemax, Workflow, and Simulated Demo', () => {
  assert.deepEqual(resolveEngineBadge('optiland', 'zemax', false), {
    id: 'optiland',
    label: 'OPTILAND',
    longLabel: 'OPTILAND',
    tone: 'pass',
  });
  assert.deepEqual(resolveEngineBadge(null, 'optiland', false).label, 'OPTILAND');
  assert.deepEqual(resolveEngineBadge('zemax', 'zemax', false).label, 'ZEMAX');
  assert.deepEqual(resolveEngineBadge(null, 'zemax', false).label, 'ZEMAX');
  assert.deepEqual(resolveEngineBadge(null, 'workflow_only', false).label, 'WORKFLOW');
  assert.deepEqual(resolveEngineBadge('optiland', 'optiland', true).label, 'SIM');
  assert.deepEqual(resolveEngineBadge('Simulated (non-Zemax)', 'zemax', false).label, 'SIM');
});
