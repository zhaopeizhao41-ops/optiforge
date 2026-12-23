"""Universal multi-driver Agent Host supporting ACP stdio & OpenAI-compatible HTTP endpoints."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import threading
import time
from typing import Any, Awaitable, Callable
import urllib.error
from urllib.parse import urlparse
import urllib.request
import uuid

from core.workbench_client import SERVICE_FILE
from workbench_v2.acp_capabilities import AcpTerminalManager, AcpWorkspaceFs
from workbench_v2.acp_installer import get_cached_agent_models, install_registry_agent, save_agent_models
from workbench_v2.agent_doctor import (
    SUPPORTED_AGENT_IDS,
    detect_agents,
    discover_local_models,
    merge_acp_models,
    parse_antigravity_models,
)
from workbench_v2.agent_registry import (
    AgentRegistry,
    resolve_api_key,
    restrict_file_permissions,
    validate_openai_base_url,
)
from workbench_v2.dfm_audit import audit_snapshot_dfm
from workbench_v2.harness_discovery import build_child_env, wrap_windows_command

MAX_HISTORY_MESSAGES = 60
MAX_SAVED_THREADS = 100
STREAM_PERSIST_INTERVAL_S = 0.8
ACP_PROMPT_TIMEOUT_S = 1500.0
ACP_STREAM_LIMIT_BYTES = 16 * 1024 * 1024  # 16 MiB (default asyncio 64 KiB overflows on large tool outputs)


def _derive_thread_title(text: str, max_chars: int = 38) -> str:
    clean = " ".join(str(text or "").strip().split())
    if not clean:
        return "新对话"
    if len(clean) <= max_chars:
        return clean
    return clean[: max_chars - 1].rstrip() + "…"


def _sanitize_persisted_message(msg: dict[str, Any]) -> dict[str, Any]:
    out = deepcopy(msg)
    out["pending_permission"] = None
    out["pending_elicitation"] = None
    tcs = out.get("tool_calls")
    if isinstance(tcs, list):
        for tc in tcs:
            if isinstance(tc, dict) and tc.get("status") in {"running", "pending", "in_progress"}:
                tc["status"] = "cancelled"
    if out.get("status") in {"streaming", "awaiting_permission"}:
        has_body = bool(
            str(out.get("content") or "").strip()
            or str(out.get("thought") or "").strip()
            or (isinstance(tcs, list) and len(tcs) > 0)
        )
        if has_body:
            out["status"] = "done"
        else:
            out["status"] = "cancelled"
            out["content"] = "（上次会话已中断）"
    return out


def _format_resumed_history_block(messages: list[dict[str, Any]], *, max_turns: int = 12, max_chars: int = 6000) -> str:
    entries: list[str] = []
    for m in messages[-max_turns:]:
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        if role not in {"user", "assistant"}:
            continue
        if role == "assistant" and m.get("status") in {"error", "external_only"}:
            continue
        body = str(m.get("content") or "").strip()
        if not body:
            continue
        if len(body) > 1200:
            body = body[:1197] + "..."
        speaker = "User" if role == "user" else "Assistant"
        entries.append(f"{speaker}: {body}")
    if not entries:
        return ""
    joined = "\n\n".join(entries)
    if len(joined) > max_chars:
        joined = "…\n" + joined[-max_chars:]
    return (
        "[历史会话上下文恢复 / Restored Prior Conversation]\n"
        "以下为桌面端恢复的本轮历史对话记录，请在此上下文基础上继续响应最新请求：\n"
        f"{joined}"
    )


class _AcpAuthRequiredError(RuntimeError):
    """Raised when session/new requires explicit ACP authenticate()."""

    def __init__(self, message: str, auth_methods: list[dict[str, str]]) -> None:
        super().__init__(message)
        self.auth_methods = auth_methods


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _extract_chunk_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        if isinstance(content.get("text"), str):
            return content["text"]
        if "content" in content:
            return _extract_chunk_text(content["content"])
    if isinstance(content, list):
        return "".join(_extract_chunk_text(item) for item in content)
    return ""


def _latest_analysis_summary(state: dict[str, Any]) -> str | None:
    snap = state.get("snapshot") or {}
    meta = snap.get("analysis_summary") or state.get("analysis_summary")
    if isinstance(meta, str) and meta.strip():
        return meta.strip()
    return None


def _format_workflow_context_lines(workflow_view: dict[str, Any] | None) -> list[str]:
    if not isinstance(workflow_view, dict) or workflow_view.get("status") == "error":
        return []
    lines: list[str] = []
    wf_project = workflow_view.get("project_name")
    wf_stage = workflow_view.get("stage")
    proposal = workflow_view.get("proposal") if isinstance(workflow_view.get("proposal"), dict) else None
    gate_open = bool(proposal and proposal.get("user_confirmed_to_simulate"))
    if wf_project or wf_stage:
        lines.append(
            f"- 流程状态：工程={wf_project or '—'} | 阶段={wf_stage or '—'} | 仿真门禁={'已解锁' if gate_open else '未解锁'}"
        )
    draft = workflow_view.get("draft") if isinstance(workflow_view.get("draft"), dict) else {}
    specs = draft.get("specs") if isinstance(draft.get("specs"), dict) else {}
    non_empty_specs = [f"{k}={v}" for k, v in specs.items() if v is not None and str(v).strip() != ""]
    if non_empty_specs:
        lines.append(f"- 已录入需求规格：{', '.join(non_empty_specs[:12])}")
    user_goal = str(draft.get("user_prompt") or "").strip()
    if user_goal:
        lines.append(f"- 需求草稿目标：{user_goal[:240]}")
    tasks = workflow_view.get("tasks") if isinstance(workflow_view.get("tasks"), list) else []
    pending = [t for t in tasks if isinstance(t, dict) and t.get("status") == "pending"]
    if pending:
        latest = pending[0]
        lines.append(
            f"- 待领取交接任务（共 {len(pending)} 项）：最新 request_id={latest.get('request_id')} "
            f"(v{latest.get('version')}, kind={latest.get('kind')}) — "
            "请先调用 zemax_design_workflow(action=\"view\") 与 zemax_list_design_tasks / zemax_claim_design_task 领取并推进。"
        )
    return lines


def _engine_context_line(engine_backend: str | None) -> str | None:
    norm = (engine_backend or "").strip().lower()
    if norm == "optiland":
        return "- 计算引擎：Optiland 内置独立物理引擎（零 Zemax 依赖）"
    if norm == "zemax":
        return "- 计算引擎：Zemax OpticStudio 原生 ZOS-API"
    if norm == "demo":
        return "- 计算引擎：隔离演示模拟引擎 (SIMULATED)"
    if norm == "workflow_only":
        return "- 计算引擎：仅协作工作流模式"
    return None


def build_optical_context(
    state: dict[str, Any],
    dfm: dict[str, Any] | None = None,
    workflow_view: dict[str, Any] | None = None,
    engine_backend: str | None = None,
) -> str:
    """Build a compact, high-signal optical & workflow context prefix for embedded agents."""
    snap = state.get("snapshot") or {}
    model = snap.get("model") or {}
    mcp_hint = (
        "- MCP 联动路由：当前位于 OptiForge Studio 桌面工作台内，请优先调用本会话注入的 "
        "`optiforge` 服务工具（`mcp_optiforge_*`），确保光路画布、像质图表与五步流程实时同步"
        "（若客户端全局配置中另有独立的原生会话 MCP 服务，请勿混用）。"
    )
    engine_line = _engine_context_line(engine_backend)
    wf_lines = _format_workflow_context_lines(workflow_view)
    if not model:
        project = (workflow_view or {}).get("project_name") or state.get("active_project") or "未指定"
        lines = [
            f"[OptiForge Context] Project: {project}; no optical model loaded.",
            mcp_hint,
        ]
        if engine_line:
            lines.append(engine_line)
        lines.extend(wf_lines)
        return "\n".join(lines)

    units = model.get("units", "mm")
    settings = model.get("settings") or {}
    aperture_type = str(settings.get("aperture_type", "")).split(".")[-1] or "EPD"
    aperture_val = settings.get("aperture_value", "—")
    surfaces = model.get("surfaces") or []
    fields = model.get("fields") or []
    waves = model.get("wavelengths") or []

    lines = [
        "[OptiForge 当前光学模型上下文]",
        mcp_hint,
    ]
    if engine_line:
        lines.append(engine_line)
    lines.extend([
        f"- 工程：{state.get('active_project') or '—'} | 模型：{model.get('name') or '—'} (rev {state.get('model_revision', 0)})",
        f"- 系统规格：孔径 {aperture_type}={aperture_val} {units} | 表面 {len(surfaces)} 面 | 视场 {len(fields)} 个 | 波长 {', '.join(str(w.get('wavelength_um')) + 'μm' for w in waves[:5])}",
        *wf_lines,
    ])

    if dfm and dfm.get("status") == "success":
        s = dfm.get("summary") or {}
        lines.append(
            f"- DFM 体检：CRITICAL={s.get('critical', 0)} · WARN={s.get('warn', 0)} · PASS={s.get('pass', 0)}"
        )
        top_issues = [f for f in (dfm.get("findings") or []) if f.get("level") in {"critical", "warn"}][:3]
        if top_issues:
            lines.append("- 主要公差/制造风险：" + "；".join(
                f"{item.get('scope') or item.get('surface_label', '')} {item.get('message', '')}".strip()
                for item in top_issues
            ))

    phys = [s for s in surfaces if 0 < s.get("index", 0) < len(surfaces) - 1][:10]
    if phys:
        surf_rows = ", ".join(
            f"S{s['index']}(R={s.get('radius')}, T={s.get('thickness')}, {s.get('material') or 'AIR'})"
            for s in phys
        )
        lines.append(f"- 镜面摘要：{surf_rows}")

    extra = _latest_analysis_summary(state)
    if extra:
        lines.append(f"- 最新像质：{extra}")
    return "\n".join(lines)


async def _terminate_proc(proc: asyncio.subprocess.Process | None) -> None:
    if proc is None or proc.returncode is not None:
        return
    pid = proc.pid
    try:
        proc.terminate()
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(proc.wait(), timeout=1.5)
        return
    except asyncio.TimeoutError:
        pass
    if os.name == "nt" and pid:
        try:
            subprocess.run(
                ["taskkill", "/pid", str(pid), "/T", "/F"],
                capture_output=True,
                check=False,
                timeout=3,
            )
        except Exception:
            pass
    try:
        proc.kill()
    except ProcessLookupError:
        pass
    try:
        await asyncio.wait_for(proc.wait(), timeout=1.5)
    except Exception:
        pass


def _to_int(val: Any) -> int:
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 0


def _normalize_config_option(opt: dict[str, Any]) -> dict[str, Any]:
    raw_choices = opt.get("options") or []
    flat_choices: list[dict[str, str]] = []
    for item in raw_choices:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("options"), list):
            group_label = str(item.get("name") or "")
            for sub in item["options"]:
                if isinstance(sub, dict) and sub.get("value") is not None:
                    sub_name = str(sub.get("name") or sub["value"])
                    flat_choices.append({
                        "value": str(sub["value"]),
                        "name": f"{group_label} / {sub_name}" if group_label else sub_name,
                        "description": str(sub.get("description") or ""),
                    })
        elif item.get("value") is not None:
            flat_choices.append({
                "value": str(item["value"]),
                "name": str(item.get("name") or item["value"]),
                "description": str(item.get("description") or ""),
            })
    return {
        "id": str(opt.get("id") or opt.get("configId") or ""),
        "name": str(opt.get("name") or opt.get("id") or ""),
        "category": str(opt.get("category") or ""),
        "type": str(opt.get("type") or "select"),
        "currentValue": opt.get("currentValue"),
        "options": flat_choices,
    }


def _extract_turn_usage(raw: Any) -> dict[str, int] | None:
    if not isinstance(raw, dict):
        return None
    inp = _to_int(
        raw.get("inputTokens")
        if "inputTokens" in raw
        else (raw.get("input_tokens") if "input_tokens" in raw else raw.get("prompt_tokens"))
    )
    out = _to_int(
        raw.get("outputTokens")
        if "outputTokens" in raw
        else (raw.get("output_tokens") if "output_tokens" in raw else raw.get("completion_tokens"))
    )
    cached = _to_int(
        raw.get("cachedReadTokens")
        if "cachedReadTokens" in raw
        else raw.get("cached_read_tokens") or raw.get("cached_tokens")
    )
    thought = _to_int(
        raw.get("thoughtTokens")
        if "thoughtTokens" in raw
        else raw.get("thought_tokens") or raw.get("reasoning_tokens")
    )
    total = _to_int(
        raw.get("totalTokens") if "totalTokens" in raw else raw.get("total_tokens")
    ) or (inp + out + cached + thought)
    if total <= 0 and inp <= 0 and out <= 0:
        return None
    return {
        "input_tokens": inp,
        "output_tokens": out,
        "cached_tokens": cached,
        "thought_tokens": thought,
        "total_tokens": total,
    }


async def probe_acp_command(
    cmd: list[str],
    cwd: Path,
    env: dict[str, str],
    *,
    timeout: float = 15.0,
    allow_acp_terminal: bool = False,
) -> dict[str, Any]:
    """Non-destructive ACP handshake probe (`initialize` -> agentInfo & capabilities)."""
    proc: asyncio.subprocess.Process | None = None
    stderr_lines: list[str] = []
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(cwd),
            env=env,
            limit=ACP_STREAM_LIMIT_BYTES,
            creationflags=creationflags,
        )

        async def _drain_err() -> None:
            if proc is None or proc.stderr is None:
                return
            while True:
                raw = await proc.stderr.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").rstrip()
                if line:
                    stderr_lines.append(line)
                    if len(stderr_lines) > 20:
                        stderr_lines.pop(0)

        err_task = asyncio.create_task(_drain_err())
        init_payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": 1,
                "clientCapabilities": {
                    "fs": {"readTextFile": True, "writeTextFile": False},
                    "terminal": bool(allow_acp_terminal),
                    "elicitation": {"form": {}},
                },
                "clientInfo": {"name": "OptiForge Studio", "version": "3.2"},
            },
        }
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write((json.dumps(init_payload) + "\n").encode("utf-8"))
        await proc.stdin.drain()

        async def _read_init() -> dict[str, Any]:
            while True:
                raw = await proc.stdout.readline()  # type: ignore[union-attr]
                if not raw:
                    rc = proc.returncode if proc.returncode is not None else await proc.wait()
                    tail = " | ".join(stderr_lines[-3:])
                    raise RuntimeError(f"Process exited (code={rc}){': ' + tail if tail else ''}")
                text = raw.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except ValueError:
                    continue
                if isinstance(msg, dict) and msg.get("id") == 1:
                    return msg

        resp = await asyncio.wait_for(_read_init(), timeout=timeout)
        if not err_task.done():
            err_task.cancel()
        if resp.get("error"):
            err = resp["error"]
            return {
                "ok": False,
                "transport": "acp",
                "error": str(err.get("message") or "ACP initialize failed"),
                "probed_at": _now_iso(),
            }
        res = resp.get("result") or {}
        info = res.get("agentInfo") if isinstance(res.get("agentInfo"), dict) else {}
        auth_methods = [
            {
                "id": str(a.get("id") or ""),
                "name": str(a.get("name") or a.get("id") or ""),
                "description": str(a.get("description") or ""),
            }
            for a in (res.get("authMethods") or [])
            if isinstance(a, dict) and a.get("id")
        ]
        return {
            "ok": True,
            "transport": "acp",
            "agent_name": info.get("name"),
            "agent_version": info.get("version"),
            "protocol_version": str(res.get("protocolVersion") or "1"),
            "auth_methods": auth_methods,
            "capabilities": dict(res.get("agentCapabilities") or {}) if isinstance(res.get("agentCapabilities"), dict) else {},
            "error": None,
            "probed_at": _now_iso(),
        }
    except asyncio.TimeoutError:
        return {
            "ok": False,
            "transport": "acp",
            "error": f"ACP initialize timed out after {int(timeout)}s",
            "probed_at": _now_iso(),
        }
    except Exception as exc:
        tail = " | ".join(stderr_lines[-2:])
        msg = f"{exc}" + (f" ({tail})" if tail and tail not in str(exc) else "")
        return {
            "ok": False,
            "transport": "acp",
            "error": msg,
            "probed_at": _now_iso(),
        }
    finally:
        await _terminate_proc(proc)


class _PersistentAcpSession:
    """Long-lived stdio ACP JSON-RPC 2.0 session with fs/terminal/elicitation support."""

    transport = "acp"

    def __init__(
        self,
        agent_id: str,
        cmd: list[str],
        workspace_root: Path,
        mcp_servers: list[dict[str, Any]],
        emit_cb: Callable[[dict[str, Any]], Awaitable[None]],
        status_cb: Callable[[str], None],
        *,
        child_env: dict[str, str] | None = None,
        output_root: Path | None = None,
        model_cache_path: Path | None = None,
        desktop_permissions: dict[str, Any] | None = None,
        allow_acp_terminal: bool = False,
    ) -> None:
        self.agent_id = agent_id
        self.cmd = cmd
        self.workspace_root = workspace_root
        self.output_root = output_root
        self.model_cache_path = model_cache_path
        self.desktop_permissions = None
        self.allow_acp_terminal = bool(allow_acp_terminal)
        self.mcp_servers = mcp_servers
        self.child_env = dict(child_env if child_env is not None else os.environ)
        self._emit = emit_cb
        self._set_status = status_cb

        allowed_roots = [workspace_root] + ([output_root] if output_root else [])
        self._fs = AcpWorkspaceFs(allowed_roots)
        self._terminals = AcpTerminalManager(workspace_root, allowed_roots, self.child_env)

        self.proc: asyncio.subprocess.Process | None = None
        self.session_id: str | None = None
        self.agent_info: dict[str, Any] = {}
        self.agent_capabilities: dict[str, Any] = {}
        self.auth_methods: list[dict[str, str]] = []
        self.auth_required: bool = False
        self.config_options: list[dict[str, Any]] = []
        self.available_models: list[dict[str, str]] = []
        self._cli_supplemental_models: list[dict[str, str]] = []
        self.current_model: str | None = None
        self.available_modes: list[dict[str, str]] = []
        self.current_mode: str | None = None
        self.session_usage: dict[str, Any] = {
            "used": None,
            "size": None,
            "cost": None,
            "input_tokens": 0,
            "output_tokens": 0,
            "cached_tokens": 0,
            "thought_tokens": 0,
            "total_tokens": 0,
            "turns": 0,
        }

        self._rpc_seq = 0
        self._pending_rpc: dict[int, asyncio.Future] = {}
        self._pending_perms: dict[str, dict[str, Any]] = {}
        self._pending_elicitations: dict[str, dict[str, Any]] = {}
        self._reader_task: asyncio.Task | None = None
        self._stderr_task: asyncio.Task | None = None
        self._model_refresh_task: asyncio.Task | None = None
        self._stderr_lines: list[str] = []
        self._active_msg: dict[str, Any] | None = None
        self._thought_t0: float | None = None
        self._tool_t0: dict[str, float] = {}
        self._write_lock = asyncio.Lock()
        self.bound_thread_id: str | None = None

    @property
    def spec_signature(self) -> Any:
        mcp_sig = tuple(
            (
                s.get("name"),
                s.get("command"),
                tuple(s.get("args") or ()),
                tuple((e.get("name"), e.get("value")) for e in (s.get("env") or [])),
            )
            for s in (self.mcp_servers or [])
        )
        return ("acp", tuple(self.cmd), self.child_env.get("HTTPS_PROXY", ""), mcp_sig)

    @property
    def is_alive(self) -> bool:
        return self.proc is not None and self.proc.returncode is None and bool(self.session_id)

    def current_permission(self) -> dict[str, Any] | None:
        if not self._pending_perms:
            return None
        first = next(iter(self._pending_perms.values()))
        return {
            "request_id": first["request_id"],
            "title": first["title"],
            "kind": first["kind"],
            "options": first["options"],
        }

    def current_elicitation(self) -> dict[str, Any] | None:
        if not self._pending_elicitations:
            return None
        first = next(iter(self._pending_elicitations.values()))
        return {
            "request_id": first["request_id"],
            "message": first["message"],
            "requestedSchema": deepcopy(first["requestedSchema"]),
        }

    def metadata_snapshot(self) -> dict[str, Any]:
        return {
            "transport": self.transport,
            "session_alive": self.is_alive,
            "auth_required": self.auth_required,
            "auth_methods": deepcopy(self.auth_methods),
            "agent_info": deepcopy(self.agent_info),
            "agent_capabilities": deepcopy(self.agent_capabilities),
            "config_options": deepcopy(self.config_options),
            "available_models": deepcopy(self.available_models),
            "current_model": self.current_model,
            "available_modes": deepcopy(self.available_modes),
            "current_mode": self.current_mode,
            "desktop_permissions": deepcopy(self.desktop_permissions),
            "session_usage": deepcopy(self.session_usage),
            "pending_elicitation": self.current_elicitation(),
        }

    def _apply_config_options(self, raw_opts: Any) -> None:
        if not isinstance(raw_opts, list):
            return
        normalized = [_normalize_config_option(o) for o in raw_opts if isinstance(o, dict)]
        normalized = [o for o in normalized if o["id"]]
        self.config_options = normalized
        for opt in normalized:
            cat = opt["category"].lower()
            oid = opt["id"].lower()
            if cat == "model" or oid == "model":
                if opt["options"]:
                    base_models = [
                        {"value": c["value"], "name": c["name"], "description": c.get("description", "")}
                        for c in opt["options"]
                    ]
                    self.available_models = merge_acp_models(
                        base_models,
                        [*self.available_models, *self._cli_supplemental_models],
                    )
                if opt["currentValue"] is not None:
                    self.current_model = str(opt["currentValue"])
            elif cat == "mode" or oid == "mode":
                if opt["options"]:
                    self.available_modes = [
                        {"value": c["value"], "name": c["name"]}
                        for c in opt["options"]
                    ]
                if opt["currentValue"] is not None:
                    self.current_mode = str(opt["currentValue"])

    def _apply_session_metadata(self, result: dict[str, Any]) -> None:
        meta = result.get("_meta")
        if isinstance(meta, dict) and isinstance(meta.get("antigravity"), dict):
            tier = meta["antigravity"].get("tier")
            if isinstance(tier, dict):
                self.agent_info["tier"] = dict(tier)
        if isinstance(result.get("configOptions"), list):
            self._apply_config_options(result["configOptions"])
        models = result.get("models")
        if isinstance(models, dict):
            raw_avail = models.get("availableModels") or models.get("available") or []
            if raw_avail:
                merged = merge_acp_models(self.available_models, raw_avail)
                if merged:
                    self.available_models = merged
            cur = models.get("currentModelId") or models.get("current")
            if not self.current_model and cur is not None:
                self.current_model = str(cur)
        modes = result.get("modes")
        if isinstance(modes, dict) and not self.available_modes:
            raw_modes = modes.get("availableModes") or []
            parsed_m = []
            for m in raw_modes:
                if isinstance(m, dict) and m.get("id"):
                    parsed_m.append({"value": str(m["id"]), "name": str(m.get("name") or m["id"])})
            if parsed_m:
                self.available_modes = parsed_m
            cur_m = modes.get("currentModeId")
            if cur_m is not None:
                self.current_mode = str(cur_m)

    async def _send_json(self, payload: dict[str, Any]) -> None:
        if self.proc is None or self.proc.stdin is None or self.proc.returncode is not None:
            raise RuntimeError("ACP process is not running")
        line = json.dumps(payload, ensure_ascii=False) + "\n"
        async with self._write_lock:
            self.proc.stdin.write(line.encode("utf-8"))
            await self.proc.stdin.drain()

    async def _rpc(self, method: str, params: dict[str, Any], timeout: float) -> dict[str, Any]:
        self._rpc_seq += 1
        req_id = self._rpc_seq
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self._pending_rpc[req_id] = fut
        try:
            await self._send_json({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending_rpc.pop(req_id, None)

    async def _drain_stderr(self) -> None:
        if self.proc is None or self.proc.stderr is None:
            return
        while True:
            raw = await self.proc.stderr.readline()
            if not raw:
                break
            text = raw.decode("utf-8", errors="replace").rstrip()
            if text:
                self._stderr_lines.append(text)
                if len(self._stderr_lines) > 40:
                    self._stderr_lines.pop(0)

    async def _await_permission_and_reply(self, perm: dict[str, Any]) -> None:
        try:
            outcome = await perm["future"]
        except Exception:
            outcome = {"outcome": "cancelled"}
        finally:
            self._pending_perms.pop(perm["request_id"], None)

        if self._active_msg is not None and self._active_msg.get("pending_permission", {}).get("request_id") == perm["request_id"]:
            self._active_msg["pending_permission"] = None
            if self._active_msg.get("status") == "awaiting_permission":
                self._active_msg["status"] = "streaming"
            self._set_status("running")
            await self._emit({
                "event": "delta",
                "agent_id": self.agent_id,
                "message": deepcopy(self._active_msg),
                "run_status": "running",
            })

        try:
            await self._send_json({
                "jsonrpc": "2.0",
                "id": perm["rpc_id"],
                "result": {"outcome": outcome},
            })
        except Exception:
            pass

    async def _await_elicitation_and_reply(self, elicit: dict[str, Any]) -> None:
        try:
            result_obj = await elicit["future"]
        except Exception:
            result_obj = {"action": "cancel"}
        finally:
            self._pending_elicitations.pop(elicit["request_id"], None)

        if self._active_msg is not None and (self._active_msg.get("pending_elicitation") or {}).get("request_id") == elicit["request_id"]:
            self._active_msg["pending_elicitation"] = None
            if self._active_msg.get("status") == "awaiting_permission":
                self._active_msg["status"] = "streaming"
            self._set_status("running")
            await self._emit({
                "event": "delta",
                "agent_id": self.agent_id,
                "message": deepcopy(self._active_msg),
                "run_status": "running",
            })

        try:
            await self._send_json({
                "jsonrpc": "2.0",
                "id": elicit["rpc_id"],
                "result": result_obj,
            })
        except Exception:
            pass

    async def _handle_reverse_request(self, msg: dict[str, Any]) -> None:
        raw_method = str(msg.get("method") or "")
        method = raw_method[len("_antigravity/"):] if raw_method.startswith("_antigravity/") else raw_method
        rpc_id = msg.get("id")
        params = msg.get("params") or {}

        if method == "session/request_permission":
            tc = params.get("toolCall") or {}
            raw_opts = params.get("options") or [
                {"optionId": "allow_once", "name": "Allow Once", "kind": "allow_once"},
                {"optionId": "allow_always", "name": "Always Allow", "kind": "allow_always"},
                {"optionId": "reject_once", "name": "Reject", "kind": "reject_once"},
            ]
            options = [
                {
                    "optionId": str(o.get("optionId") or o.get("id") or f"opt-{i}"),
                    "name": str(o.get("name") or o.get("label") or o.get("optionId") or "Confirm"),
                    "kind": str(o.get("kind") or "allow_once"),
                }
                for i, o in enumerate(raw_opts)
                if isinstance(o, dict)
            ]
            req_id = uuid.uuid4().hex[:10]
            loop = asyncio.get_running_loop()
            perm = {
                "request_id": req_id,
                "rpc_id": rpc_id,
                "title": str(tc.get("title") or tc.get("name") or "Permission Request"),
                "kind": str(tc.get("kind") or "tool"),
                "options": options,
                "future": loop.create_future(),
            }
            self._pending_perms[req_id] = perm
            if self._active_msg is not None:
                self._active_msg["status"] = "awaiting_permission"
                self._active_msg["pending_permission"] = {
                    "request_id": req_id,
                    "title": perm["title"],
                    "kind": perm["kind"],
                    "options": options,
                }
                self._set_status("awaiting_permission")
                await self._emit({
                    "event": "permission_request",
                    "agent_id": self.agent_id,
                    "permission": deepcopy(self._active_msg["pending_permission"]),
                    "message": deepcopy(self._active_msg),
                    "run_status": "awaiting_permission",
                })
            asyncio.create_task(self._await_permission_and_reply(perm))
            return

        if method == "elicitation/create":
            req_id = uuid.uuid4().hex[:10]
            schema = params.get("requestedSchema") if isinstance(params.get("requestedSchema"), dict) else {}
            message = str(params.get("message") or params.get("title") or "Additional input required")
            loop = asyncio.get_running_loop()
            elicit = {
                "request_id": req_id,
                "rpc_id": rpc_id,
                "message": message,
                "requestedSchema": schema,
                "future": loop.create_future(),
            }
            self._pending_elicitations[req_id] = elicit
            if self._active_msg is not None:
                self._active_msg["status"] = "awaiting_permission"
                self._active_msg["pending_elicitation"] = {
                    "request_id": req_id,
                    "message": message,
                    "requestedSchema": schema,
                }
                self._set_status("awaiting_permission")
                await self._emit({
                    "event": "elicitation_request",
                    "agent_id": self.agent_id,
                    "elicitation": deepcopy(self._active_msg["pending_elicitation"]),
                    "message": deepcopy(self._active_msg),
                    "run_status": "awaiting_permission",
                })
            asyncio.create_task(self._await_elicitation_and_reply(elicit))
            return

        if method == "fs/read_text_file":
            try:
                result = await asyncio.to_thread(
                    self._fs.read_text_file,
                    str(params.get("path") or ""),
                    line=params.get("line"),
                    limit=params.get("limit"),
                )
                await self._send_json({"jsonrpc": "2.0", "id": rpc_id, "result": result})
            except PermissionError as exc:
                await self._send_json({"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32003, "message": str(exc)}})
            except FileNotFoundError as exc:
                await self._send_json({"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32002, "message": str(exc)}})
            except Exception as exc:
                await self._send_json({"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32603, "message": str(exc)}})
            return

        if method.startswith("terminal/"):
            if not self.allow_acp_terminal:
                await self._send_json({
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "error": {"code": -32601, "message": "ACP terminal capability is disabled (permission denied)"},
                })
                return
            try:
                tid = str(params.get("terminalId") or "")
                if method == "terminal/create":
                    result = await self._terminals.create(params)
                elif method == "terminal/output":
                    result = self._terminals.output(tid)
                elif method == "terminal/wait_for_exit":
                    result = await self._terminals.wait_for_exit(tid)
                elif method == "terminal/kill":
                    result = await self._terminals.kill(tid)
                elif method == "terminal/release":
                    result = await self._terminals.release(tid)
                else:
                    await self._send_json({
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "error": {"code": -32601, "message": f"Unsupported terminal method: {raw_method}"},
                    })
                    return
                await self._send_json({"jsonrpc": "2.0", "id": rpc_id, "result": result})
            except KeyError as exc:
                await self._send_json({"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32002, "message": str(exc)}})
            except PermissionError as exc:
                await self._send_json({"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32003, "message": str(exc)}})
            except Exception as exc:
                await self._send_json({"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32603, "message": str(exc)}})
            return

        await self._send_json({
            "jsonrpc": "2.0",
            "id": rpc_id,
            "error": {"code": -32601, "message": f"Unsupported client request: {raw_method}"},
        })

    async def _handle_update(self, msg: dict[str, Any]) -> None:
        if msg.get("method") != "session/update":
            return
        params = msg.get("params") or {}
        upd = params.get("update") if isinstance(params.get("update"), dict) else params
        kind = str(upd.get("sessionUpdate") or upd.get("type") or "")

        if kind == "config_option_update":
            self._apply_config_options(upd.get("configOptions"))
            await self._emit({
                "event": "session_state",
                "agent_id": self.agent_id,
                **self.metadata_snapshot(),
            })
            return

        if kind == "current_mode_update":
            mid = upd.get("currentModeId") or upd.get("modeId")
            if mid is not None:
                self.current_mode = str(mid)
            await self._emit({
                "event": "session_state",
                "agent_id": self.agent_id,
                **self.metadata_snapshot(),
            })
            return

        if kind == "usage_update":
            if upd.get("used") is not None:
                self.session_usage["used"] = _to_int(upd.get("used"))
            if upd.get("size") is not None:
                self.session_usage["size"] = _to_int(upd.get("size"))
            if isinstance(upd.get("cost"), dict):
                self.session_usage["cost"] = {
                    "amount": float(upd["cost"].get("amount", 0.0) or 0.0),
                    "currency": str(upd["cost"].get("currency") or "USD"),
                }
            await self._emit({
                "event": "usage_update",
                "agent_id": self.agent_id,
                "session_usage": deepcopy(self.session_usage),
            })
            return

        if self._active_msg is None:
            return

        if kind == "agent_message_chunk":
            delta = _extract_chunk_text(upd.get("content", upd))
            if delta:
                if (
                    self._thought_t0 is not None
                    and self._active_msg.get("thought")
                    and "thought_duration_ms" not in self._active_msg
                ):
                    self._active_msg["thought_duration_ms"] = max(1, int((time.monotonic() - self._thought_t0) * 1000))
                self._active_msg["content"] += delta
                await self._emit({
                    "event": "delta",
                    "agent_id": self.agent_id,
                    "message": deepcopy(self._active_msg),
                    "run_status": "running",
                })
        elif kind == "agent_thought_chunk":
            delta = _extract_chunk_text(upd.get("content", upd))
            if delta:
                if self._thought_t0 is None:
                    self._thought_t0 = time.monotonic()
                self._active_msg["thought"] = (self._active_msg.get("thought", "") + delta)[-6000:]
                await self._emit({
                    "event": "delta",
                    "agent_id": self.agent_id,
                    "message": deepcopy(self._active_msg),
                    "run_status": "running",
                })
        elif kind in {"tool_call", "tool_call_update"}:
            call_id = str(upd.get("toolCallId") or upd.get("id") or f"call-{len(self._active_msg['tool_calls'])}")
            title = str(upd.get("title") or upd.get("name") or upd.get("kind") or "Tool call")
            status = str(upd.get("status") or ("running" if kind == "tool_call" else "completed"))
            now = time.monotonic()
            existing = next((t for t in self._active_msg["tool_calls"] if t["id"] == call_id), None)
            if existing:
                existing["status"] = status
                if upd.get("title"):
                    existing["title"] = title
                if status in {"completed", "done", "failed", "error"} and "duration_ms" not in existing:
                    t0 = self._tool_t0.get(call_id)
                    if t0 is not None:
                        existing["duration_ms"] = max(1, int((now - t0) * 1000))
            else:
                self._tool_t0[call_id] = now
                entry: dict[str, Any] = {"id": call_id, "title": title, "status": status}
                self._active_msg["tool_calls"].append(entry)
            await self._emit({
                "event": "tool_call",
                "agent_id": self.agent_id,
                "message": deepcopy(self._active_msg),
                "run_status": "running",
            })

    async def _read_stdout_loop(self) -> None:
        err_msg = "ACP process terminated"
        try:
            assert self.proc is not None and self.proc.stdout is not None
            while True:
                raw = await self.proc.stdout.readline()
                if not raw:
                    rc = self.proc.returncode if self.proc.returncode is not None else await self.proc.wait()
                    tail = " | ".join(self._stderr_lines[-4:])
                    err_msg = f"ACP exited (code={rc}){': ' + tail if tail else ''}"
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if "id" in msg and ("result" in msg or "error" in msg):
                    fut = self._pending_rpc.pop(msg["id"], None)
                    if fut and not fut.done():
                        fut.set_result(msg)
                elif "id" in msg and "method" in msg:
                    # Spawn reverse requests concurrently so terminal/wait_for_exit never blocks stdout reads
                    asyncio.create_task(self._handle_reverse_request(msg))
                else:
                    await self._handle_update(msg)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            err_msg = str(exc)
        finally:
            for fut in list(self._pending_rpc.values()):
                if not fut.done():
                    fut.set_exception(RuntimeError(err_msg))
            self._pending_rpc.clear()
            for perm in list(self._pending_perms.values()):
                fut = perm.get("future")
                if fut and not fut.done():
                    fut.set_result({"outcome": "cancelled"})
            for el in list(self._pending_elicitations.values()):
                fut = el.get("future")
                if fut and not fut.done():
                    fut.set_result({"action": "cancel"})
            self.session_id = None

    async def ensure_ready(self) -> str:
        if self.is_alive and self.session_id:
            return self.session_id
        if self.proc is None or self.proc.returncode is not None:
            await self.close()
            self._stderr_lines.clear()
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            self.proc = await asyncio.create_subprocess_exec(
                *self.cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(self.workspace_root),
                env=self.child_env,
                limit=ACP_STREAM_LIMIT_BYTES,
                creationflags=creationflags,
            )
            self._stderr_task = asyncio.create_task(self._drain_stderr())
            self._reader_task = asyncio.create_task(self._read_stdout_loop())

            init_resp = await self._rpc("initialize", {
                "protocolVersion": 1,
                "clientCapabilities": {
                    "fs": {"readTextFile": True, "writeTextFile": False},
                    "terminal": bool(self.allow_acp_terminal),
                    "elicitation": {"form": {}},
                },
                "clientInfo": {"name": "OptiForge Studio", "version": "3.2"},
            }, timeout=25.0)
            if init_resp.get("error"):
                raise RuntimeError(init_resp["error"].get("message") or "ACP initialize failed")
            init_res = init_resp.get("result") or {}
            if isinstance(init_res.get("agentInfo"), dict):
                self.agent_info = dict(init_res["agentInfo"])
                if self.desktop_permissions:
                    self.agent_info["desktop_permissions"] = deepcopy(self.desktop_permissions)
            if isinstance(init_res.get("agentCapabilities"), dict):
                self.agent_capabilities = dict(init_res["agentCapabilities"])
            raw_auth = init_res.get("authMethods") or []
            self.auth_methods = [
                {
                    "id": str(a.get("id") or ""),
                    "name": str(a.get("name") or a.get("id") or ""),
                    "description": str(a.get("description") or ""),
                }
                for a in raw_auth
                if isinstance(a, dict) and a.get("id")
            ]

        sess_resp = await self._rpc("session/new", {
            "cwd": str(self.workspace_root),
            "mcpServers": self.mcp_servers,
        }, timeout=25.0)
        if sess_resp.get("error"):
            err = sess_resp["error"]
            msg = str(err.get("message") or "ACP session/new failed")
            detail = str((err.get("data") or {}).get("message") or "")
            if err.get("code") == -32000 or "authentication" in msg.lower():
                self.auth_required = True
                raise _AcpAuthRequiredError(detail or msg, self.auth_methods)
            raise RuntimeError(msg)
        sess_result = sess_resp.get("result") or {}
        sid = sess_result.get("sessionId") or sess_result.get("id")
        if not sid:
            raise RuntimeError("ACP session/new did not return sessionId")
        self.session_id = str(sid)
        self.bound_thread_id = None
        self.auth_required = False
        self._apply_session_metadata(sess_result)

        is_live_antigravity = (
            self.agent_id == "antigravity"
            and not os.environ.get("OPTIFORGE_ACP_TEST_CMD")
        )
        if is_live_antigravity:
            try:
                cached_models, _ = get_cached_agent_models("antigravity", cache_path=self.model_cache_path)
                if cached_models:
                    self._cli_supplemental_models = merge_acp_models(self._cli_supplemental_models, cached_models)
                    self.available_models = merge_acp_models(self.available_models, cached_models)
            except Exception:
                pass
            if self.cmd and Path(self.cmd[0]).stem.lower() == "agy":
                if self._model_refresh_task and not self._model_refresh_task.done():
                    self._model_refresh_task.cancel()
                self._model_refresh_task = asyncio.create_task(self._refresh_antigravity_cli_models())

        if not os.environ.get("OPTIFORGE_ACP_TEST_CMD") and (self.available_models or self.current_model):
            try:
                save_agent_models(
                    self.agent_id,
                    self.available_models,
                    self.current_model,
                    cache_path=self.model_cache_path,
                    preserve_richer_cache=(self.agent_id == "antigravity"),
                )
            except Exception:
                pass
        return self.session_id

    async def _refresh_antigravity_cli_models(self) -> None:
        if not self.cmd or Path(self.cmd[0]).stem.lower() != "agy":
            return
        try:
            def _run_agy_models() -> str:
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
                p = subprocess.run(
                    [self.cmd[0], "models"],
                    capture_output=True, text=True, timeout=25.0, check=False,
                    env=self.child_env, cwd=str(self.workspace_root), creationflags=flags,
                )
                return p.stdout or ""

            cli_out = await asyncio.to_thread(_run_agy_models)
            cli_models = parse_antigravity_models(cli_out)
            if not cli_models:
                return
            self._cli_supplemental_models = merge_acp_models(self._cli_supplemental_models, cli_models)
            before_sig = [(m.get("value"), tuple(m.get("efforts") or ())) for m in self.available_models]
            self.available_models = merge_acp_models(self.available_models, cli_models)
            after_sig = [(m.get("value"), tuple(m.get("efforts") or ())) for m in self.available_models]
            save_agent_models(
                self.agent_id,
                self.available_models,
                self.current_model,
                cache_path=self.model_cache_path,
                preserve_richer_cache=True,
            )
            if after_sig != before_sig and self.is_alive:
                await self._emit({
                    "event": "session_state",
                    "agent_id": self.agent_id,
                    **self.metadata_snapshot(),
                })
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    async def authenticate(self, method_id: str) -> str:
        if self.proc is None or self.proc.returncode is not None:
            try:
                return await self.ensure_ready()
            except _AcpAuthRequiredError:
                pass
        resp = await self._rpc("authenticate", {"methodId": str(method_id)}, timeout=120.0)
        if resp.get("error"):
            raise RuntimeError(resp["error"].get("message") or "ACP authentication failed")
        self.auth_required = False
        return await self.ensure_ready()

    async def set_config_option(self, config_id: str, value: Any) -> dict[str, Any]:
        sid = await self.ensure_ready()
        cid = str(config_id)
        resp = await self._rpc("session/set_config_option", {
            "sessionId": sid,
            "configId": cid,
            "value": value,
        }, timeout=15.0)
        if resp.get("error"):
            err_msg = str(resp["error"].get("message") or "Failed to update config option")
            if cid.lower() in {"thought_level", "reasoning_effort", "effort"} and self.current_model:
                candidate = f"{self.current_model}-{str(value).strip().lower()}"
                try:
                    fb = await self._rpc("session/set_model", {
                        "sessionId": sid,
                        "modelId": candidate,
                    }, timeout=12.0)
                    if not fb.get("error"):
                        for opt in self.config_options:
                            if opt["id"] == cid:
                                opt["currentValue"] = value
                        return self.metadata_snapshot()
                except Exception:
                    pass
            raise RuntimeError(err_msg)
        res = resp.get("result") or {}
        if isinstance(res.get("configOptions"), list):
            self._apply_config_options(res["configOptions"])
        else:
            for opt in self.config_options:
                if opt["id"] == cid:
                    opt["currentValue"] = value
                    if opt["category"].lower() == "model" or opt["id"].lower() == "model":
                        self.current_model = str(value)
        return self.metadata_snapshot()

    async def set_model(self, model_id: str) -> dict[str, Any]:
        sid = await self.ensure_ready()
        model_opt = next(
            (o for o in self.config_options if o["category"].lower() == "model" or o["id"].lower() == "model"),
            None,
        )
        if model_opt:
            return await self.set_config_option(model_opt["id"], model_id)
        try:
            resp = await self._rpc("session/set_model", {
                "sessionId": sid,
                "modelId": str(model_id),
            }, timeout=12.0)
            if resp.get("error") and resp["error"].get("code") != -32601:
                raise RuntimeError(resp["error"].get("message") or "Failed to set model")
        except asyncio.TimeoutError:
            pass
        self.current_model = str(model_id)
        return self.metadata_snapshot()

    async def run_prompt(self, full_prompt: str, assistant_msg: dict[str, Any], *, user_text: str | None = None) -> None:
        self._active_msg = assistant_msg
        self._thought_t0 = None
        self._tool_t0.clear()
        try:
            sid = await self.ensure_ready()
            resp = await self._rpc("session/prompt", {
                "sessionId": sid,
                "prompt": [{"type": "text", "text": full_prompt}],
            }, timeout=ACP_PROMPT_TIMEOUT_S)
            if resp.get("error"):
                raise RuntimeError(resp["error"].get("message") or "ACP prompt error")
            result_obj = resp.get("result") or {}
            if not assistant_msg["content"].strip():
                fallback = _extract_chunk_text(result_obj.get("content") or result_obj)
                assistant_msg["content"] = fallback or "（Agent 已完成处理 / Completed without text output）"
            if self._thought_t0 is not None and assistant_msg.get("thought") and "thought_duration_ms" not in assistant_msg:
                assistant_msg["thought_duration_ms"] = max(1, int((time.monotonic() - self._thought_t0) * 1000))

            turn_usage = _extract_turn_usage(result_obj.get("usage"))
            if turn_usage:
                assistant_msg["usage"] = turn_usage
                self.session_usage["input_tokens"] += turn_usage["input_tokens"]
                self.session_usage["output_tokens"] += turn_usage["output_tokens"]
                self.session_usage["cached_tokens"] += turn_usage["cached_tokens"]
                self.session_usage["thought_tokens"] += turn_usage["thought_tokens"]
                self.session_usage["total_tokens"] += turn_usage["total_tokens"]
                self.session_usage["turns"] += 1
            else:
                self.session_usage["turns"] += 1

            assistant_msg["pending_permission"] = None
            assistant_msg["pending_elicitation"] = None
            assistant_msg["status"] = "done"
            self._set_status("idle")
            await self._emit({
                "event": "done",
                "agent_id": self.agent_id,
                "message": deepcopy(assistant_msg),
                "run_status": "idle",
                "session_usage": deepcopy(self.session_usage),
                "current_model": self.current_model,
            })
        except asyncio.CancelledError:
            assistant_msg["pending_permission"] = None
            assistant_msg["pending_elicitation"] = None
            assistant_msg["status"] = "cancelled"
            if not assistant_msg["content"]:
                assistant_msg["content"] = "Stopped generation."
            self._set_status("idle")
            await self._emit({
                "event": "done",
                "agent_id": self.agent_id,
                "message": deepcopy(assistant_msg),
                "run_status": "idle",
            })
        except Exception as exc:
            tail = " | ".join(self._stderr_lines[-3:])
            detail = f"{exc}" + (f"\n{tail}" if tail and tail not in str(exc) else "")
            assistant_msg["pending_permission"] = None
            assistant_msg["pending_elicitation"] = None
            assistant_msg["status"] = "error"
            assistant_msg["content"] = (assistant_msg["content"] + "\n\n" if assistant_msg["content"] else "") + f"ACP error: {detail}"
            assistant_msg["copy_prompt"] = full_prompt
            self._set_status("idle")
            await self.close()
            await self._emit({
                "event": "error",
                "agent_id": self.agent_id,
                "message": deepcopy(assistant_msg),
                "run_status": "idle",
            })
        finally:
            self._active_msg = None

    def resolve_permission(self, request_id: str, option_id: str | None = None, *, cancelled: bool = False) -> bool:
        perm = self._pending_perms.get(request_id)
        if not perm:
            return False
        fut = perm.get("future")
        if fut and not fut.done():
            if cancelled or not option_id:
                fut.set_result({"outcome": "cancelled"})
            else:
                fut.set_result({"outcome": "selected", "optionId": option_id})
            return True
        return False

    def resolve_elicitation(self, request_id: str, action: str = "accept", content: dict[str, Any] | None = None) -> bool:
        elicit = self._pending_elicitations.get(request_id)
        if not elicit:
            return False
        fut = elicit.get("future")
        if fut and not fut.done():
            act = str(action or "cancel").lower()
            if act == "accept":
                fut.set_result({"action": "accept", "content": content or {}})
            elif act == "decline":
                fut.set_result({"action": "decline"})
            else:
                fut.set_result({"action": "cancel"})
            return True
        return False

    async def cancel_turn(self) -> None:
        for req_id in list(self._pending_perms.keys()):
            self.resolve_permission(req_id, cancelled=True)
        for req_id in list(self._pending_elicitations.keys()):
            self.resolve_elicitation(req_id, action="cancel")
        if self.session_id:
            try:
                await self._send_json({
                    "jsonrpc": "2.0",
                    "method": "session/cancel",
                    "params": {"sessionId": self.session_id},
                })
            except Exception:
                pass

    async def rotate_session(self) -> None:
        await self.cancel_turn()
        self.bound_thread_id = None
        if self.proc is not None and self.proc.returncode is None:
            self.session_id = None
            try:
                await self.ensure_ready()
            except Exception:
                await self.close()

    async def close(self) -> None:
        self.bound_thread_id = None
        for req_id in list(self._pending_perms.keys()):
            self.resolve_permission(req_id, cancelled=True)
        for req_id in list(self._pending_elicitations.keys()):
            self.resolve_elicitation(req_id, action="cancel")
        for fut in list(self._pending_rpc.values()):
            if not fut.done():
                fut.cancel()
        self._pending_rpc.clear()
        self.session_id = None
        await self._terminals.close_all()
        proc = self.proc
        self.proc = None
        await _terminate_proc(proc)
        for task in (self._reader_task, self._stderr_task, self._model_refresh_task):
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except BaseException:
                    pass
        self._reader_task = None
        self._stderr_task = None
        self._model_refresh_task = None


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Fail-closed redirect handler preventing SSRF and API key leakage via HTTP redirects."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            f"HTTP redirects are disabled for OpenAI-compatible endpoints ({code})",
            headers,
            fp,
        )


class _OpenAiCompatSession:
    """Universal HTTP OpenAI-compatible session (Ollama, LM Studio, DeepSeek, OpenRouter, etc.)."""

    transport = "openai_compat"

    def __init__(
        self,
        agent_id: str,
        *,
        name: str,
        base_url: str,
        api_key: str,
        default_model: str,
        proxy_url: str | None,
        emit_cb: Callable[[dict[str, Any]], Awaitable[None]],
        status_cb: Callable[[str], None],
        allow_model_cache: bool = True,
    ) -> None:
        self.agent_id = agent_id
        self.name = name
        self.base_url = validate_openai_base_url(base_url, resolve_dns=False)
        self.api_key = api_key
        self.default_model = default_model
        self.proxy_url = proxy_url
        self._emit = emit_cb
        self._set_status = status_cb
        self.allow_model_cache = allow_model_cache
        self.model_cache_path: Path | None = None

        self.session_id: str | None = None
        self.agent_info: dict[str, Any] = {"name": name, "version": "OpenAI-Compat"}
        self.agent_capabilities: dict[str, Any] = {"streaming": True, "models": True}
        self.auth_methods: list[dict[str, str]] = []
        self.auth_required: bool = False
        self.config_options: list[dict[str, Any]] = []
        self.available_models: list[dict[str, str]] = []
        self.current_model: str | None = default_model or None
        self.available_modes: list[dict[str, str]] = []
        self.current_mode: str | None = None
        self.session_usage: dict[str, Any] = {
            "used": None,
            "size": None,
            "cost": None,
            "input_tokens": 0,
            "output_tokens": 0,
            "cached_tokens": 0,
            "thought_tokens": 0,
            "total_tokens": 0,
            "turns": 0,
        }
        self._chat_messages: list[dict[str, str]] = []
        self._cancel_event = threading.Event()
        self.bound_thread_id: str | None = None

    @property
    def cmd(self) -> list[str]:
        return ["openai_compat", self.base_url]

    @property
    def spec_signature(self) -> Any:
        return ("openai_compat", self.base_url, self.api_key, self.default_model, self.proxy_url or "")

    @property
    def is_alive(self) -> bool:
        return bool(self.session_id)

    def current_permission(self) -> None:
        return None

    def current_elicitation(self) -> None:
        return None

    def metadata_snapshot(self) -> dict[str, Any]:
        return {
            "transport": self.transport,
            "session_alive": self.is_alive,
            "auth_required": False,
            "auth_methods": [],
            "agent_info": deepcopy(self.agent_info),
            "agent_capabilities": deepcopy(self.agent_capabilities),
            "config_options": [],
            "available_models": deepcopy(self.available_models),
            "current_model": self.current_model,
            "available_modes": [],
            "current_mode": None,
            "session_usage": deepcopy(self.session_usage),
            "pending_elicitation": None,
        }

    def _endpoint(self, suffix: str) -> str:
        parsed = urlparse(self.base_url)
        path = parsed.path.rstrip("/")
        if not path:
            return f"{self.base_url}/v1{suffix}"
        return f"{self.base_url}{suffix}"

    def _opener(self) -> urllib.request.OpenerDirector:
        host = (urlparse(self.base_url).hostname or "").lower()
        if self.proxy_url and host not in {"127.0.0.1", "localhost", "::1"}:
            return urllib.request.build_opener(
                _NoRedirectHandler(),
                urllib.request.ProxyHandler({"http": self.proxy_url, "https": self.proxy_url}),
            )
        return urllib.request.build_opener(_NoRedirectHandler(), urllib.request.ProxyHandler({}))

    def _headers(self) -> dict[str, str]:
        hdrs = {
            "Accept": "application/json",
            "User-Agent": "OptiForge-Studio/3.2",
        }
        if self.api_key:
            hdrs["Authorization"] = f"Bearer {self.api_key}"
        return hdrs

    def _fetch_models_sync(self, timeout: float = 12.0) -> list[dict[str, str]]:
        validate_openai_base_url(self.base_url, resolve_dns=True)
        url = self._endpoint("/models")
        req = urllib.request.Request(url, headers=self._headers(), method="GET")
        opener = self._opener()
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:200]
            if exc.code == 404 and self.default_model:
                return [{"value": self.default_model, "name": self.default_model}]
            raise RuntimeError(f"HTTP {exc.code} from {url}: {detail or exc.reason}") from exc
        data = json.loads(raw)
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list) and isinstance(data, dict):
            items = data.get("models")
        models: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in items or []:
            if not isinstance(item, dict):
                continue
            mid = str(item.get("id") or item.get("name") or "").strip()
            if mid and mid not in seen:
                seen.add(mid)
                models.append({"value": mid, "name": str(item.get("name") or mid)})
        if not models and self.default_model:
            models.append({"value": self.default_model, "name": self.default_model})
        return models

    async def probe(self) -> dict[str, Any]:
        try:
            models = await asyncio.to_thread(self._fetch_models_sync, 10.0)
            return {
                "ok": True,
                "transport": self.transport,
                "agent_name": self.name,
                "agent_version": "OpenAI-Compat",
                "protocol_version": "v1",
                "auth_methods": [],
                "capabilities": {"streaming": True, "models": True},
                "models_count": len(models),
                "models": models,
                "error": None,
                "probed_at": _now_iso(),
            }
        except Exception as exc:
            return {
                "ok": False,
                "transport": self.transport,
                "agent_name": self.name,
                "models_count": 0,
                "error": str(exc),
                "probed_at": _now_iso(),
            }

    async def ensure_ready(self) -> str:
        if self.is_alive and self.session_id:
            return self.session_id
        models = await asyncio.to_thread(self._fetch_models_sync, 15.0)
        if not models:
            raise RuntimeError(f"No live models returned from {self._endpoint('/models')}")
        self.available_models = models
        if self.current_model and any(m["value"] == self.current_model for m in models):
            pass
        elif self.default_model:
            if not any(m["value"] == self.default_model for m in models):
                self.available_models.insert(0, {"value": self.default_model, "name": self.default_model})
            self.current_model = self.default_model
        else:
            self.current_model = models[0]["value"]
        self.session_id = f"http-{uuid.uuid4().hex[:10]}"
        self._chat_messages.clear()
        self.bound_thread_id = None
        if self.allow_model_cache and self.available_models:
            try:
                save_agent_models(self.agent_id, self.available_models, self.current_model, cache_path=self.model_cache_path)
            except Exception:
                pass
        return self.session_id

    async def authenticate(self, method_id: str) -> str:
        return await self.ensure_ready()

    async def set_config_option(self, config_id: str, value: Any) -> dict[str, Any]:
        return self.metadata_snapshot()

    async def set_model(self, model_id: str) -> dict[str, Any]:
        mid = str(model_id or "").strip()
        if mid:
            self.current_model = mid
            if not any(m["value"] == mid for m in self.available_models):
                self.available_models.append({"value": mid, "name": mid})
        return self.metadata_snapshot()

    async def run_prompt(self, full_prompt: str, assistant_msg: dict[str, Any], *, user_text: str | None = None) -> None:
        self._cancel_event.clear()
        try:
            await self.ensure_ready()
            model = self.current_model or (self.available_models[0]["value"] if self.available_models else "")
            if not model:
                raise RuntimeError("No model available for OpenAI-compatible request")

            turn_history = list(self._chat_messages[-20:])
            turn_history.append({"role": "user", "content": full_prompt})
            payload = {
                "model": model,
                "messages": turn_history,
                "stream": True,
                "stream_options": {"include_usage": True},
            }
            loop = asyncio.get_running_loop()
            queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

            def _stream_worker() -> None:
                validate_openai_base_url(self.base_url, resolve_dns=True)
                url = self._endpoint("/chat/completions")
                headers = {**self._headers(), "Content-Type": "application/json", "Accept": "text/event-stream"}
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                req = urllib.request.Request(url, data=body, headers=headers, method="POST")
                opener = self._opener()
                usage_obj: dict[str, Any] | None = None
                try:
                    with opener.open(req, timeout=180.0) as resp:
                        ctype = (resp.headers.get("Content-Type") or "").lower()
                        if "text/event-stream" not in ctype and "ndjson" not in ctype:
                            raw_text = resp.read().decode("utf-8", errors="replace")
                            parsed = json.loads(raw_text)
                            choices = parsed.get("choices") or []
                            if choices:
                                msg_obj = choices[0].get("message") or {}
                                content_str = str(msg_obj.get("content") or "")
                                if content_str:
                                    loop.call_soon_threadsafe(queue.put_nowait, ("delta", content_str))
                            if isinstance(parsed.get("usage"), dict):
                                usage_obj = parsed["usage"]
                            loop.call_soon_threadsafe(queue.put_nowait, ("done", usage_obj))
                            return

                        for raw_line in resp:
                            if self._cancel_event.is_set():
                                loop.call_soon_threadsafe(queue.put_nowait, ("cancelled", None))
                                return
                            line = raw_line.decode("utf-8", errors="replace").strip()
                            if not line:
                                continue
                            if line.startswith("data:"):
                                line = line[5:].strip()
                            if line == "[DONE]":
                                break
                            try:
                                chunk = json.loads(line)
                            except ValueError:
                                continue
                            if isinstance(chunk.get("usage"), dict):
                                usage_obj = chunk["usage"]
                            for ch in chunk.get("choices") or []:
                                delta = ch.get("delta") or {}
                                r_txt = delta.get("reasoning_content") or delta.get("reasoning")
                                if isinstance(r_txt, str) and r_txt:
                                    loop.call_soon_threadsafe(queue.put_nowait, ("thought", r_txt))
                                c_txt = delta.get("content")
                                if isinstance(c_txt, str) and c_txt:
                                    loop.call_soon_threadsafe(queue.put_nowait, ("delta", c_txt))
                    loop.call_soon_threadsafe(queue.put_nowait, ("done", usage_obj))
                except Exception as exc:
                    loop.call_soon_threadsafe(queue.put_nowait, ("error", str(exc)))

            worker_fut = asyncio.to_thread(_stream_worker)
            worker_task = asyncio.create_task(worker_fut)
            final_usage_raw: dict[str, Any] | None = None
            thought_t0: float | None = None

            while True:
                kind, data = await queue.get()
                if kind == "delta":
                    if thought_t0 is not None and assistant_msg.get("thought") and "thought_duration_ms" not in assistant_msg:
                        assistant_msg["thought_duration_ms"] = max(1, int((time.monotonic() - thought_t0) * 1000))
                    assistant_msg["content"] += data
                    await self._emit({
                        "event": "delta",
                        "agent_id": self.agent_id,
                        "message": deepcopy(assistant_msg),
                        "run_status": "running",
                    })
                elif kind == "thought":
                    if thought_t0 is None:
                        thought_t0 = time.monotonic()
                    assistant_msg["thought"] = (assistant_msg.get("thought", "") + data)[-6000:]
                    await self._emit({
                        "event": "delta",
                        "agent_id": self.agent_id,
                        "message": deepcopy(assistant_msg),
                        "run_status": "running",
                    })
                elif kind == "cancelled":
                    raise asyncio.CancelledError()
                elif kind == "error":
                    raise RuntimeError(str(data))
                elif kind == "done":
                    if thought_t0 is not None and assistant_msg.get("thought") and "thought_duration_ms" not in assistant_msg:
                        assistant_msg["thought_duration_ms"] = max(1, int((time.monotonic() - thought_t0) * 1000))
                    final_usage_raw = data if isinstance(data, dict) else None
                    break
            await worker_task

            self._chat_messages.append({"role": "user", "content": user_text or full_prompt})
            self._chat_messages.append({"role": "assistant", "content": assistant_msg["content"]})

            turn_usage = _extract_turn_usage(final_usage_raw)
            if turn_usage:
                assistant_msg["usage"] = turn_usage
                self.session_usage["input_tokens"] += turn_usage["input_tokens"]
                self.session_usage["output_tokens"] += turn_usage["output_tokens"]
                self.session_usage["cached_tokens"] += turn_usage["cached_tokens"]
                self.session_usage["thought_tokens"] += turn_usage["thought_tokens"]
                self.session_usage["total_tokens"] += turn_usage["total_tokens"]
            self.session_usage["turns"] += 1

            assistant_msg["status"] = "done"
            self._set_status("idle")
            await self._emit({
                "event": "done",
                "agent_id": self.agent_id,
                "message": deepcopy(assistant_msg),
                "run_status": "idle",
                "session_usage": deepcopy(self.session_usage),
                "current_model": self.current_model,
            })
        except asyncio.CancelledError:
            self._cancel_event.set()
            assistant_msg["status"] = "cancelled"
            if not assistant_msg["content"]:
                assistant_msg["content"] = "Stopped generation."
            self._set_status("idle")
            await self._emit({
                "event": "done",
                "agent_id": self.agent_id,
                "message": deepcopy(assistant_msg),
                "run_status": "idle",
            })
        except Exception as exc:
            assistant_msg["status"] = "error"
            assistant_msg["content"] = (assistant_msg["content"] + "\n\n" if assistant_msg["content"] else "") + f"API error: {exc}"
            assistant_msg["copy_prompt"] = full_prompt
            self._set_status("idle")
            await self._emit({
                "event": "error",
                "agent_id": self.agent_id,
                "message": deepcopy(assistant_msg),
                "run_status": "idle",
            })

    def hydrate_history(self, prior_messages: list[dict[str, Any]]) -> None:
        hydrated: list[dict[str, str]] = []
        for m in prior_messages[-24:]:
            if not isinstance(m, dict):
                continue
            role = m.get("role")
            if role not in {"user", "assistant"}:
                continue
            if role == "assistant" and m.get("status") in {"error", "external_only"}:
                continue
            body = str(m.get("content") or "").strip()
            if body:
                hydrated.append({"role": role, "content": body})
        self._chat_messages = hydrated

    async def rotate_session(self) -> None:
        self._cancel_event.set()
        self._chat_messages.clear()
        self.bound_thread_id = None

    async def cancel_turn(self) -> None:
        self._cancel_event.set()

    async def close(self) -> None:
        self._cancel_event.set()
        self._chat_messages.clear()
        self.bound_thread_id = None
        self.session_id = None


_EFFORT_OPTION_IDS = {"thought_level", "reasoning_effort", "thinking_level", "effort"}
_EFFORT_DISPLAY_LABELS = {"low": "Low", "medium": "Medium", "high": "High", "xhigh": "Extra"}


class AgentChatManager:
    """Manages multi-transport sessions (ACP stdio + OpenAI-compat HTTP), probes, proxy, and usage."""

    def __init__(
        self,
        workspace_root: Path,
        engine,
        output_root: Path,
        *,
        service_url_provider: Callable[[], str] | None = None,
        broadcast: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        service_file: Path | str = SERVICE_FILE,
        ensure_credentials: Callable[[], None] | None = None,
        registry: AgentRegistry | None = None,
        model_cache_path: Path | None = None,
        chat_history_path: Path | str | None = None,
        engine_backend: str = "zemax",
        allow_acp_terminal: bool = False,
    ) -> None:
        self.workspace_root = Path(workspace_root)
        self.engine = engine
        self._engine_backend = (engine_backend or "zemax").strip().lower()
        self.allow_acp_terminal = bool(allow_acp_terminal)
        self.output_root = Path(output_root)
        self.service_url_provider = service_url_provider
        self.broadcast = broadcast
        self.service_file = str(service_file)
        self.ensure_credentials = ensure_credentials
        self.registry = registry if registry is not None else AgentRegistry()
        self.model_cache_path = Path(model_cache_path) if model_cache_path is not None else None
        self.chat_history_path = (
            Path(chat_history_path)
            if chat_history_path is not None
            else (self.output_root / "workbench_service" / "agent_conversations.json")
        )
        self._store_lock = threading.RLock()
        self._threads: dict[str, dict[str, Any]] = {}
        self._active_threads: dict[str, str | None] = {}
        self._last_persist_mono: float = 0.0
        self._statuses: dict[str, str] = {}
        self._sessions: dict[str, _PersistentAcpSession | _OpenAiCompatSession] = {}
        self._active_tasks: dict[str, asyncio.Task] = {}
        self._preferred_models: dict[str, str] = {}
        self._preferred_config: dict[str, dict[str, Any]] = {}
        self._custom_commands: dict[str, str] = {}
        self._load_persisted_state()

    def set_engine_backend(self, engine_backend: str) -> None:
        self._engine_backend = (engine_backend or "optiland").strip().lower()

    def _load_persisted_state(self) -> None:
        with self._store_lock:
            if not self.chat_history_path.exists():
                return
            try:
                raw = json.loads(self.chat_history_path.read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError):
                return
            if not isinstance(raw, dict):
                return
            prefs = raw.get("preferences") if isinstance(raw.get("preferences"), dict) else {}
            if isinstance(prefs.get("models"), dict):
                self._preferred_models = {
                    str(k): str(v) for k, v in prefs["models"].items() if k and isinstance(v, str) and v.strip()
                }
            if isinstance(prefs.get("config"), dict):
                self._preferred_config = {
                    str(k): dict(v) for k, v in prefs["config"].items() if k and isinstance(v, dict)
                }
            if isinstance(prefs.get("custom_commands"), dict):
                self._custom_commands = {
                    str(k): str(v) for k, v in prefs["custom_commands"].items() if k and isinstance(v, str) and v.strip()
                }
            loaded_threads: dict[str, dict[str, Any]] = {}
            for item in raw.get("threads") or []:
                if not isinstance(item, dict):
                    continue
                tid = str(item.get("id") or "").strip()
                aid = str(item.get("agent_id") or "").strip().lower()
                raw_msgs = item.get("messages")
                if not tid or not aid or not isinstance(raw_msgs, list):
                    continue
                clean_msgs = [
                    _sanitize_persisted_message(m)
                    for m in raw_msgs[-MAX_HISTORY_MESSAGES:]
                    if isinstance(m, dict) and m.get("role") in {"user", "assistant"}
                ]
                if not clean_msgs:
                    continue
                first_user = next((m for m in clean_msgs if m.get("role") == "user"), None)
                title = str(item.get("title") or "").strip() or _derive_thread_title(
                    (first_user or {}).get("content") or ""
                )
                created_at = str(item.get("created_at") or clean_msgs[0].get("created_at") or _now_iso())
                updated_at = str(item.get("updated_at") or clean_msgs[-1].get("created_at") or created_at)
                loaded_threads[tid] = {
                    "id": tid,
                    "agent_id": aid,
                    "title": title,
                    "project_name": str(item.get("project_name") or ""),
                    "model": str(item.get("model") or ""),
                    "created_at": created_at,
                    "updated_at": updated_at,
                    "messages": clean_msgs,
                }
            self._threads = loaded_threads
            raw_active = raw.get("active_threads") if isinstance(raw.get("active_threads"), dict) else {}
            active_map: dict[str, str | None] = {}
            for aid_key, tid_val in raw_active.items():
                aid_norm = str(aid_key or "").strip().lower()
                if not aid_norm:
                    continue
                if tid_val is None:
                    active_map[aid_norm] = None
                elif isinstance(tid_val, str) and tid_val in self._threads and self._threads[tid_val]["agent_id"] == aid_norm:
                    active_map[aid_norm] = tid_val
            by_agent: dict[str, list[dict[str, Any]]] = {}
            for thr in self._threads.values():
                by_agent.setdefault(thr["agent_id"], []).append(thr)
            for aid_norm, thr_list in by_agent.items():
                if aid_norm not in active_map:
                    thr_list.sort(key=lambda t: (t.get("updated_at") or "", t.get("created_at") or ""), reverse=True)
                    active_map[aid_norm] = thr_list[0]["id"]
            self._active_threads = active_map

    def _persist_state(self) -> None:
        with self._store_lock:
            active_ids = {tid for tid in self._active_threads.values() if tid}
            all_threads = [t for t in self._threads.values() if t.get("messages")]
            all_threads.sort(
                key=lambda t: (t["id"] in active_ids, t.get("updated_at") or "", t.get("created_at") or ""),
                reverse=True,
            )
            if len(all_threads) > MAX_SAVED_THREADS:
                kept = all_threads[:MAX_SAVED_THREADS]
                kept_ids = {t["id"] for t in kept}
                for tid in list(self._threads.keys()):
                    if tid not in kept_ids:
                        self._threads.pop(tid, None)
                all_threads = kept
            payload = {
                "version": 1,
                "active_threads": dict(self._active_threads),
                "preferences": {
                    "models": dict(self._preferred_models),
                    "config": deepcopy(self._preferred_config),
                    "custom_commands": dict(self._custom_commands),
                },
                "threads": deepcopy(all_threads),
            }
            try:
                self.chat_history_path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.chat_history_path.with_name(
                    f"{self.chat_history_path.name}.tmp-{os.getpid()}-{threading.get_ident()}"
                )
                tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
                restrict_file_permissions(tmp)
                os.replace(tmp, self.chat_history_path)
                restrict_file_permissions(self.chat_history_path)
                self._last_persist_mono = time.monotonic()
            except OSError:
                pass

    def _get_active_messages(self, aid: str) -> list[dict[str, Any]]:
        with self._store_lock:
            tid = self._active_threads.get(aid)
            if tid and tid in self._threads:
                return self._threads[tid]["messages"]
            return []

    def list_threads(self, agent_id: str | None = None) -> list[dict[str, Any]]:
        aid = self._normalize_id(agent_id) if agent_id is not None else None
        with self._store_lock:
            items = [
                t
                for t in self._threads.values()
                if t.get("messages") and (aid is None or t.get("agent_id") == aid)
            ]
            items.sort(key=lambda t: (t.get("updated_at") or "", t.get("created_at") or ""), reverse=True)
            return [
                {
                    "id": t["id"],
                    "agent_id": t["agent_id"],
                    "title": t["title"],
                    "project_name": t.get("project_name") or "",
                    "model": t.get("model") or "",
                    "message_count": len(t.get("messages") or []),
                    "created_at": t.get("created_at") or "",
                    "updated_at": t.get("updated_at") or "",
                }
                for t in items
            ]

    def _normalize_id(self, agent_id: str | None) -> str:
        raw = str(agent_id or "").strip().lower()
        if raw in SUPPORTED_AGENT_IDS:
            return raw
        if self.registry.get_custom_agent(raw) is not None:
            return raw
        return "codex"

    async def _emit(self, payload: dict[str, Any]) -> None:
        ev = payload.get("event")
        aid = payload.get("agent_id")
        if isinstance(aid, str) and payload.get("message"):
            with self._store_lock:
                tid = self._active_threads.get(aid)
                thr = self._threads.get(tid) if tid else None
                if thr is not None:
                    thr["updated_at"] = _now_iso()
                    if payload.get("current_model"):
                        thr["model"] = str(payload["current_model"])
            if ev == "delta":
                if time.monotonic() - self._last_persist_mono >= STREAM_PERSIST_INTERVAL_S:
                    await asyncio.to_thread(self._persist_state)
            else:
                await asyncio.to_thread(self._persist_state)
            if ev in {"done", "error"}:
                payload = {
                    **payload,
                    "current_thread_id": self._active_threads.get(aid),
                    "threads": self.list_threads(aid),
                }
        if self.broadcast is None:
            return
        try:
            await self.broadcast({"type": "agent_chat_event", **payload})
        except Exception:
            pass

    def _synthesize_effort_option(
        self,
        aid: str,
        current_model: str | None,
        available_models: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        models_pool = list(available_models or [])
        if not models_pool:
            local_models, local_cur = discover_local_models(
                aid, Path.home(), cache_path=self.model_cache_path
            )
            models_pool = local_models
            if not current_model:
                current_model = local_cur
        target_id = str(current_model or (models_pool[0]["value"] if models_pool else "")).strip()
        if not target_id:
            return None
        match = next((m for m in models_pool if str(m.get("value") or "") == target_id), None)
        efforts = [str(e).strip().lower() for e in (match.get("efforts") or []) if str(e).strip()] if isinstance(match, dict) else []
        if not efforts:
            return None
        prefs = self._preferred_config.get(aid) or {}
        pref_effort = str(prefs.get("thought_level") or prefs.get("reasoning_effort") or prefs.get("effort") or "").strip().lower()
        chosen = pref_effort if pref_effort in efforts else ("high" if "high" in efforts else efforts[-1])
        return {
            "id": "thought_level",
            "name": "Thinking Level",
            "category": "thought_level",
            "type": "select",
            "currentValue": chosen,
            "options": [
                {"value": e, "name": _EFFORT_DISPLAY_LABELS.get(e, e.title()), "description": ""}
                for e in efforts
            ],
        }

    def get_state(self, agent_id: str) -> dict[str, Any]:
        aid = self._normalize_id(agent_id)
        sess = self._sessions.get(aid)
        custom_entry = self.registry.get_custom_agent(aid, include_secrets=False)
        default_transport = (custom_entry or {}).get("transport") or "acp"
        meta = sess.metadata_snapshot() if sess else {
            "transport": default_transport,
            "session_alive": False,
            "auth_required": False,
            "auth_methods": [],
            "agent_info": {},
            "agent_capabilities": {},
            "config_options": [],
            "available_models": [],
            "current_model": self._preferred_models.get(aid) or (custom_entry or {}).get("default_model") or None,
            "available_modes": [],
            "current_mode": None,
            "session_usage": None,
            "pending_elicitation": None,
        }
        if meta["current_model"] is None and self._preferred_models.get(aid):
            meta["current_model"] = self._preferred_models[aid]
        if not meta.get("session_alive"):
            cfg_opts = list(meta.get("config_options") or [])
            has_effort = any(
                (str(o.get("category") or "").lower() in _EFFORT_OPTION_IDS)
                or (str(o.get("id") or "").lower() in _EFFORT_OPTION_IDS)
                for o in cfg_opts
                if isinstance(o, dict)
            )
            if not has_effort:
                synth = self._synthesize_effort_option(
                    aid, meta.get("current_model"), meta.get("available_models") or []
                )
                if synth is not None:
                    cfg_opts.append(synth)
                    meta["config_options"] = cfg_opts
        with self._store_lock:
            active_tid = self._active_threads.get(aid)
            if active_tid and active_tid not in self._threads:
                active_tid = None
                self._active_threads[aid] = None
            active_messages = deepcopy(self._get_active_messages(aid))
        return {
            "status": "success",
            "agent_id": aid,
            "run_status": self._statuses.get(aid, "idle"),
            "pending_permission": sess.current_permission() if sess else None,
            "current_thread_id": active_tid,
            "threads": self.list_threads(aid),
            "messages": active_messages,
            "custom_command": self._custom_commands.get(aid, ""),
            "preferred_config": dict(self._preferred_config.get(aid, {})),
            **meta,
        }

    def get_live_usage(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for aid, sess in self._sessions.items():
            usage = dict(sess.session_usage)
            usage["model"] = sess.current_model or self._preferred_models.get(aid) or aid
            usage["session_alive"] = sess.is_alive
            usage["transport"] = getattr(sess, "transport", "acp")
            out[aid] = usage
        return out

    def _append_message(
        self,
        agent_id: str,
        msg: dict[str, Any],
        *,
        project_name: str | None = None,
        model: str | None = None,
    ) -> str:
        now = _now_iso()
        with self._store_lock:
            tid = self._active_threads.get(agent_id)
            thr = self._threads.get(tid) if tid else None
            if thr is None:
                tid = f"thr_{uuid.uuid4().hex[:12]}"
                title_src = msg.get("content") if msg.get("role") == "user" else ""
                thr = {
                    "id": tid,
                    "agent_id": agent_id,
                    "title": _derive_thread_title(str(title_src or "")),
                    "project_name": str(project_name or ""),
                    "model": str(model or ""),
                    "created_at": str(msg.get("created_at") or now),
                    "updated_at": now,
                    "messages": [],
                }
                self._threads[tid] = thr
                self._active_threads[agent_id] = tid
            else:
                thr["updated_at"] = now
                if project_name:
                    thr["project_name"] = str(project_name)
                if model:
                    thr["model"] = str(model)
            bucket = thr["messages"]
            bucket.append(msg)
            if len(bucket) > MAX_HISTORY_MESSAGES:
                del bucket[: len(bucket) - MAX_HISTORY_MESSAGES]
            return tid

    def _build_env_for_agent(
        self,
        *,
        executable_path: str | None = None,
        extra_env: dict[str, str] | None = None,
        report: dict[str, Any] | None = None,
    ) -> dict[str, str]:
        proxy = self.registry.get_proxy()
        node_path = ((report or {}).get("toolchains") or {}).get("node")
        return build_child_env(
            extra_env=extra_env,
            proxy_enabled=bool(proxy.get("enabled")),
            proxy_url=proxy.get("url"),
            executable_path=executable_path,
            node_path=node_path,
        )

    def _resolve_session_spec(
        self,
        agent_id: str,
        custom_command: str | None = None,
    ) -> dict[str, Any]:
        svc_url = self.service_url_provider() if self.service_url_provider else None
        report = detect_agents(
            self.workspace_root,
            svc_url,
            self.service_file,
            model_cache_path=self.model_cache_path,
            registry=self.registry,
        )

        override = os.environ.get("OPTIFORGE_ACP_TEST_CMD")
        if override:
            try:
                parsed = json.loads(override)
                if isinstance(parsed, list) and all(isinstance(x, str) for x in parsed) and parsed:
                    return {
                        "transport": "acp",
                        "cmd": parsed,
                        "env": self._build_env_for_agent(report=report),
                        "report": report,
                        "reason": None,
                    }
            except ValueError:
                pass

        eff_custom = custom_command if custom_command and custom_command.strip() else self._custom_commands.get(agent_id)
        if eff_custom and eff_custom.strip():
            parts = shlex.split(eff_custom.strip(), posix=(os.name != "nt"))
            if parts:
                wrapped = wrap_windows_command(parts)
                return {
                    "transport": "acp",
                    "cmd": wrapped,
                    "env": self._build_env_for_agent(executable_path=parts[0], report=report),
                    "report": report,
                    "reason": None,
                }

        custom_entry = self.registry.get_custom_agent(agent_id, include_secrets=True)
        if custom_entry is not None:
            if custom_entry.get("transport") == "openai_compat":
                proxy = self.registry.get_proxy()
                proxy_url = proxy.get("url") if proxy.get("enabled") else None
                return {
                    "transport": "openai_compat",
                    "entry": custom_entry,
                    "proxy_url": proxy_url,
                    "report": report,
                    "reason": None,
                }
            cmd_str = str(custom_entry.get("command") or "").strip()
            args_list = [str(a) for a in (custom_entry.get("args") or [])]
            parts = [cmd_str, *args_list]
            wrapped = wrap_windows_command(parts)
            return {
                "transport": "acp",
                "cmd": wrapped,
                "env": self._build_env_for_agent(
                    executable_path=cmd_str,
                    extra_env=custom_entry.get("env") or {},
                    report=report,
                ),
                "report": report,
                "reason": None,
            }

        agent = next((a for a in (report.get("agents") or []) if a.get("id") == agent_id), None)
        if agent and agent.get("acp_exec"):
            raw_exec = list(agent["acp_exec"])
            ov = self.registry.get_agent_override(agent_id) or {}
            wrapped = wrap_windows_command(raw_exec)
            return {
                "transport": "acp",
                "cmd": wrapped,
                "env": self._build_env_for_agent(
                    executable_path=raw_exec[0] if raw_exec else None,
                    extra_env=ov.get("env") or {},
                    report=report,
                ),
                "desktop_permissions": agent.get("desktop_permissions"),
                "report": report,
                "reason": None,
            }

        reason = "external_only" if (agent_id == "antigravity" or (agent and not agent.get("supports_acp"))) else "missing_runtime"
        return {"transport": "acp", "cmd": None, "env": {}, "desktop_permissions": None, "report": report, "reason": reason}

    def _build_mcp_servers_for_spec(self, spec: dict[str, Any]) -> list[dict[str, Any]]:
        report = spec["report"]
        bridge_script = str((self.workspace_root / "mcp_bridge.py").resolve())
        svc_url = self.service_url_provider() if self.service_url_provider else None
        mcp_env = [
            {"name": "OPTIFORGE_SERVICE_FILE", "value": self.service_file},
            {"name": "PYTHONIOENCODING", "value": "utf-8"},
            {"name": "PYTHONUTF8", "value": "1"},
        ]
        if svc_url:
            mcp_env.append({"name": "OPTIFORGE_SERVICE_URL", "value": svc_url})
        python_exe = (report.get("toolchains") or {}).get("python") or sys.executable
        return [{
            "name": "optiforge",
            "command": python_exe,
            "args": ["-B", bridge_script],
            "env": mcp_env,
        }]

    def _expected_spec_signature(self, spec: dict[str, Any]) -> Any:
        if spec.get("transport") == "openai_compat":
            entry = spec["entry"]
            return (
                "openai_compat",
                entry["base_url"],
                resolve_api_key(entry.get("api_key")),
                entry.get("default_model", ""),
                spec.get("proxy_url") or "",
            )
        mcp_servers = self._build_mcp_servers_for_spec(spec)
        mcp_sig = tuple(
            (
                s.get("name"),
                s.get("command"),
                tuple(s.get("args") or ()),
                tuple((e.get("name"), e.get("value")) for e in (s.get("env") or [])),
            )
            for s in mcp_servers
        )
        return ("acp", tuple(spec["cmd"]), spec["env"].get("HTTPS_PROXY", ""), mcp_sig)

    def _create_session_from_spec(
        self,
        aid: str,
        spec: dict[str, Any],
    ) -> _PersistentAcpSession | _OpenAiCompatSession:
        if spec.get("transport") == "openai_compat":
            entry = spec["entry"]
            sess: _PersistentAcpSession | _OpenAiCompatSession = _OpenAiCompatSession(
                aid,
                name=str(entry.get("name") or aid),
                base_url=str(entry["base_url"]),
                api_key=resolve_api_key(entry.get("api_key")),
                default_model=str(entry.get("default_model") or ""),
                proxy_url=spec.get("proxy_url"),
                emit_cb=self._emit,
                status_cb=lambda st, agent=aid: self._statuses.__setitem__(agent, st),
                allow_model_cache=True,
            )
            sess.model_cache_path = self.model_cache_path
            self._sessions[aid] = sess
            return sess

        mcp_servers = self._build_mcp_servers_for_spec(spec)
        sess = _PersistentAcpSession(
            aid,
            spec["cmd"],
            self.workspace_root,
            mcp_servers,
            self._emit,
            lambda st, agent=aid: self._statuses.__setitem__(agent, st),
            child_env=spec["env"],
            output_root=self.output_root,
            model_cache_path=self.model_cache_path,
            allow_acp_terminal=self.allow_acp_terminal,
        )
        self._sessions[aid] = sess
        return sess

    async def probe_agent(self, agent_id: str) -> dict[str, Any]:
        aid = self._normalize_id(agent_id)
        spec = self._resolve_session_spec(aid)
        if spec.get("transport") == "openai_compat":
            entry = spec["entry"]
            temp_sess = _OpenAiCompatSession(
                aid,
                name=str(entry.get("name") or aid),
                base_url=str(entry["base_url"]),
                api_key=resolve_api_key(entry.get("api_key")),
                default_model=str(entry.get("default_model") or ""),
                proxy_url=spec.get("proxy_url"),
                emit_cb=self._emit,
                status_cb=lambda _st: None,
                allow_model_cache=False,
            )
            res = await temp_sess.probe()
        elif spec.get("cmd"):
            res = await probe_acp_command(
                spec["cmd"],
                self.workspace_root,
                spec["env"],
                allow_acp_terminal=self.allow_acp_terminal,
            )
        else:
            res = {
                "ok": False,
                "transport": "acp",
                "error": f"No executable runtime found for `{aid}`.",
                "probed_at": _now_iso(),
            }
        saved = self.registry.record_probe(aid, res)
        return {"status": "success" if saved["ok"] else "error", "agent_id": aid, "probe": res, "saved": saved}

    async def install_agent(self, agent_id: str) -> dict[str, Any]:
        aid = self._normalize_id(agent_id)
        svc_url = self.service_url_provider() if self.service_url_provider else None
        report = detect_agents(
            self.workspace_root,
            svc_url,
            self.service_file,
            model_cache_path=self.model_cache_path,
            registry=self.registry,
        )
        agent = next((a for a in (report.get("agents") or []) if a.get("id") == aid), None)
        if not agent or not agent.get("registry_id"):
            return {"status": "error", "message": f"Agent `{aid}` does not have a Registry binary package."}
        return await asyncio.to_thread(install_registry_agent, agent["registry_id"])

    async def _apply_preferred_config(
        self,
        aid: str,
        sess: _PersistentAcpSession | _OpenAiCompatSession,
        *,
        only_ids: set[str] | None = None,
    ) -> None:
        prefs = self._preferred_config.get(aid) or {}
        if not prefs or not getattr(sess, "is_alive", False):
            return
        opts = getattr(sess, "config_options", None) or []
        for cid, val in list(prefs.items()):
            if only_ids is not None and cid.lower() not in only_ids:
                continue
            opt = next(
                (o for o in opts if str(o.get("id") or "").lower() == cid.lower() or str(o.get("category") or "").lower() == cid.lower()),
                None,
            )
            if opt is None:
                continue
            choices = [str(c.get("value")) for c in (opt.get("options") or []) if c.get("value") is not None]
            if choices and str(val) not in choices:
                continue
            if str(opt.get("currentValue") or "") == str(val):
                continue
            try:
                await sess.set_config_option(opt["id"], val)
            except Exception:
                pass

    async def connect(
        self,
        agent_id: str,
        *,
        custom_command: str | None = None,
        model_id: str | None = None,
        auto_install: bool = False,
    ) -> dict[str, Any]:
        aid = self._normalize_id(agent_id)
        if self.ensure_credentials is not None:
            await asyncio.to_thread(self.ensure_credentials)
        if custom_command and custom_command.strip():
            self._custom_commands[aid] = custom_command.strip()
        if model_id and str(model_id).strip():
            self._preferred_models[aid] = str(model_id).strip()
        if (custom_command and custom_command.strip()) or (model_id and str(model_id).strip()):
            await asyncio.to_thread(self._persist_state)

        spec = self._resolve_session_spec(aid, custom_command=custom_command)
        if spec.get("transport") == "acp" and spec.get("cmd") is None and auto_install:
            agent = next((a for a in (spec["report"].get("agents") or []) if a.get("id") == aid), None)
            if agent and agent.get("registry_installable") and agent.get("registry_id"):
                try:
                    await asyncio.to_thread(install_registry_agent, agent["registry_id"])
                    spec = self._resolve_session_spec(aid, custom_command=custom_command)
                except Exception as exc:
                    return {"status": "error", "code": "INSTALL_FAILED", "message": str(exc), **self.get_state(aid)}

        if spec.get("transport") == "acp" and spec.get("cmd") is None:
            reason = spec.get("reason")
            msg = (
                "Current desktop agent bridges via MCP; paste the MCP snippet into its settings to collaborate."
                if reason == "external_only"
                else f"No executable ACP/CLI runtime found for `{aid}`."
            )
            return {"status": "error", "code": reason or "UNAVAILABLE", "message": msg, **self.get_state(aid)}

        expected_sig = self._expected_spec_signature(spec)
        existing = self._sessions.get(aid)
        if existing and existing.spec_signature != expected_sig:
            await existing.close()
            existing = None
        if existing is None:
            existing = self._create_session_from_spec(aid, spec)

        try:
            await existing.ensure_ready()
            target_model = model_id or self._preferred_models.get(aid)
            if target_model and target_model != existing.current_model:
                await existing.set_model(str(target_model))
            await self._apply_preferred_config(aid, existing)
        except _AcpAuthRequiredError as exc:
            state = self.get_state(aid)
            state["status"] = "auth_required"
            state["message"] = str(exc)
            await self._emit({"event": "session_state", **state})
            return state
        except Exception as exc:
            await existing.close()
            self._sessions.pop(aid, None)
            return {"status": "error", "code": "CONNECT_FAILED", "message": str(exc), **self.get_state(aid)}

        state = self.get_state(aid)
        await self._emit({"event": "session_state", **state})
        return state

    async def authenticate(self, agent_id: str, method_id: str) -> dict[str, Any]:
        aid = self._normalize_id(agent_id)
        sess = self._sessions.get(aid)
        if not sess:
            spec = self._resolve_session_spec(aid)
            if spec.get("transport") == "acp" and spec.get("cmd") is None:
                return {"status": "error", "message": f"No ACP binary available for `{aid}`.", **self.get_state(aid)}
            sess = self._create_session_from_spec(aid, spec)
        try:
            await sess.authenticate(method_id)
            pref = self._preferred_models.get(aid)
            if pref and pref != sess.current_model:
                await sess.set_model(pref)
        except Exception as exc:
            return {"status": "error", "code": "AUTH_FAILED", "message": str(exc), **self.get_state(aid)}
        state = self.get_state(aid)
        await self._emit({"event": "session_state", **state})
        return state

    async def disconnect(self, agent_id: str) -> dict[str, Any]:
        aid = self._normalize_id(agent_id)
        await self.cancel(aid)
        sess = self._sessions.pop(aid, None)
        if sess:
            await sess.close()
        state = self.get_state(aid)
        await self._emit({"event": "session_state", **state})
        return state

    async def set_model(self, agent_id: str, model_id: str) -> dict[str, Any]:
        aid = self._normalize_id(agent_id)
        mid = str(model_id or "").strip()
        if not mid:
            return {"status": "error", "message": "model_id is required"}
        self._preferred_models[aid] = mid
        await asyncio.to_thread(self._persist_state)
        sess = self._sessions.get(aid)
        if sess and sess.is_alive:
            try:
                await sess.set_model(mid)
                await self._apply_preferred_config(aid, sess, only_ids=_EFFORT_OPTION_IDS)
            except Exception as exc:
                return {"status": "error", "message": str(exc), **self.get_state(aid)}
        state = self.get_state(aid)
        await self._emit({"event": "session_state", **state})
        return state

    async def set_config_option(self, agent_id: str, config_id: str, value: Any) -> dict[str, Any]:
        aid = self._normalize_id(agent_id)
        cid = str(config_id or "").strip()
        if not cid:
            return {"status": "error", "message": "config_id is required"}
        self._preferred_config.setdefault(aid, {})[cid] = value
        await asyncio.to_thread(self._persist_state)
        sess = self._sessions.get(aid)
        if sess and sess.is_alive:
            try:
                await sess.set_config_option(cid, value)
            except Exception as exc:
                return {"status": "error", "message": str(exc), **self.get_state(aid)}
        state = self.get_state(aid)
        await self._emit({"event": "session_state", **state})
        return state

    async def send_prompt(
        self,
        agent_id: str,
        prompt: str,
        *,
        display_text: str | None = None,
        attach_context: bool = True,
        custom_command: str | None = None,
        model_id: str | None = None,
    ) -> dict[str, Any]:
        aid = self._normalize_id(agent_id)
        text = (prompt or "").strip()
        if not text:
            return {"status": "error", "message": "Prompt cannot be empty."}
        visible_text = (display_text or "").strip() or text

        if self._statuses.get(aid) in {"running", "awaiting_permission"}:
            return {"status": "error", "code": "AGENT_BUSY", "message": "Agent is currently busy."}

        if custom_command and custom_command.strip():
            self._custom_commands[aid] = custom_command.strip()
        if model_id and str(model_id).strip():
            self._preferred_models[aid] = str(model_id).strip()
        if (custom_command and custom_command.strip()) or (model_id and str(model_id).strip()):
            await asyncio.to_thread(self._persist_state)

        if self.ensure_credentials is not None:
            await asyncio.to_thread(self.ensure_credentials)

        state = self.engine.state.read()
        dfm = audit_snapshot_dfm(state.get("snapshot"), state.get("model_revision"))
        workflow_view = None
        if attach_context and hasattr(self.engine, "read_workflow_view"):
            try:
                workflow_view = await asyncio.to_thread(self.engine.read_workflow_view)
            except Exception:
                workflow_view = None
        context_block = (
            build_optical_context(state, dfm, workflow_view, engine_backend=self._engine_backend)
            if attach_context else ""
        )
        full_prompt = f"{context_block}\n\n[User Request]\n{text}" if context_block else text
        active_project = str(state.get("active_project") or "")
        prior_messages = deepcopy(self._get_active_messages(aid))

        user_msg: dict[str, Any] = {
            "id": uuid.uuid4().hex[:12],
            "role": "user",
            "content": visible_text,
            "has_context": bool(context_block),
            "created_at": _now_iso(),
            "status": "done",
        }
        if visible_text != text:
            user_msg["raw_prompt"] = text
        thread_id = self._append_message(
            aid,
            user_msg,
            project_name=active_project,
            model=self._preferred_models.get(aid),
        )
        await asyncio.to_thread(self._persist_state)

        spec = self._resolve_session_spec(aid, custom_command=custom_command)
        if spec.get("transport") == "acp" and spec.get("cmd") is None:
            reason = spec.get("reason")
            if reason == "external_only":
                assistant_msg = {
                    "id": uuid.uuid4().hex[:12],
                    "role": "assistant",
                    "content": (
                        "本机未检测到独立 ACP 命令行，该客户端当前通过 MCP 桥接与画布实时联动。"
                        "可点击下方按钮复制附带光学上下文的 Prompt，直接粘贴到外部对话窗口中执行。"
                    ),
                    "copy_prompt": full_prompt,
                    "created_at": _now_iso(),
                    "status": "external_only",
                    "tool_calls": [],
                }
                self._append_message(aid, assistant_msg, project_name=active_project)
                self._statuses[aid] = "idle"
                await self._emit({"event": "done", "agent_id": aid, "message": deepcopy(assistant_msg), "run_status": "idle"})
                return {
                    "status": "success",
                    "agent_id": aid,
                    "run_status": "idle",
                    "current_thread_id": thread_id,
                    "threads": self.list_threads(aid),
                    "user_message": user_msg,
                    "assistant_message": assistant_msg,
                }

            assistant_msg = {
                "id": uuid.uuid4().hex[:12],
                "role": "assistant",
                "content": f"未检测到 `{aid}` 可执行的 ACP/npx 运行环境，可复制下方带上下文 Prompt 到外部终端使用。",
                "copy_prompt": full_prompt,
                "created_at": _now_iso(),
                "status": "error",
                "tool_calls": [],
            }
            self._append_message(aid, assistant_msg, project_name=active_project)
            self._statuses[aid] = "idle"
            await self._emit({"event": "error", "agent_id": aid, "message": deepcopy(assistant_msg), "run_status": "idle"})
            return {
                "status": "success",
                "agent_id": aid,
                "run_status": "idle",
                "current_thread_id": thread_id,
                "threads": self.list_threads(aid),
                "user_message": user_msg,
                "assistant_message": assistant_msg,
            }

        expected_sig = self._expected_spec_signature(spec)
        existing = self._sessions.get(aid)
        if existing and existing.spec_signature != expected_sig:
            await existing.close()
            existing = None
        if existing is None:
            existing = self._create_session_from_spec(aid, spec)

        assistant_msg = {
            "id": uuid.uuid4().hex[:12],
            "role": "assistant",
            "content": "",
            "thought": "",
            "tool_calls": [],
            "pending_permission": None,
            "pending_elicitation": None,
            "created_at": _now_iso(),
            "status": "streaming",
        }
        self._append_message(
            aid,
            assistant_msg,
            project_name=active_project,
            model=existing.current_model or self._preferred_models.get(aid),
        )
        await asyncio.to_thread(self._persist_state)
        self._statuses[aid] = "running"

        async def _drive() -> None:
            pref = self._preferred_models.get(aid)
            try:
                await existing.ensure_ready()
                if pref and pref != existing.current_model:
                    await existing.set_model(pref)
                await self._apply_preferred_config(aid, existing)
            except _AcpAuthRequiredError as exc:
                assistant_msg["pending_permission"] = None
                assistant_msg["pending_elicitation"] = None
                assistant_msg["status"] = "error"
                assistant_msg["content"] = f"Authentication required: {exc}"
                self._statuses[aid] = "idle"
                await self._emit({"event": "session_state", **self.get_state(aid)})
                await self._emit({"event": "error", "agent_id": aid, "message": deepcopy(assistant_msg), "run_status": "idle"})
                return
            except Exception:
                pass

            prompt_for_turn = full_prompt
            if getattr(existing, "bound_thread_id", None) != thread_id:
                if isinstance(existing, _OpenAiCompatSession):
                    existing.hydrate_history(prior_messages)
                elif prior_messages:
                    resumed_block = _format_resumed_history_block(prior_messages)
                    if resumed_block:
                        if context_block:
                            prompt_for_turn = f"{context_block}\n\n{resumed_block}\n\n[User Request]\n{text}"
                        else:
                            prompt_for_turn = f"{resumed_block}\n\n[User Request]\n{text}"
                if existing.is_alive:
                    existing.bound_thread_id = thread_id

            await existing.run_prompt(prompt_for_turn, assistant_msg, user_text=text)
            if existing.is_alive and getattr(existing, "bound_thread_id", None) is None:
                existing.bound_thread_id = thread_id

        task = asyncio.create_task(_drive(), name=f"optiforge-agent-{aid}")
        self._active_tasks[aid] = task
        return {
            "status": "accepted",
            "agent_id": aid,
            "run_status": "running",
            "session_alive": existing.is_alive,
            "current_thread_id": thread_id,
            "threads": self.list_threads(aid),
            "user_message": user_msg,
            "assistant_message": assistant_msg,
        }

    async def respond_permission(
        self,
        agent_id: str,
        request_id: str,
        option_id: str | None = None,
        *,
        cancelled: bool = False,
    ) -> dict[str, Any]:
        aid = self._normalize_id(agent_id)
        sess = self._sessions.get(aid)
        if not isinstance(sess, _PersistentAcpSession):
            return {"status": "error", "message": "No active ACP session."}
        ok = sess.resolve_permission(request_id, option_id, cancelled=cancelled)
        if not ok:
            return {"status": "error", "message": "Permission request expired or resolved."}
        return {"status": "success", "agent_id": aid, "run_status": self._statuses.get(aid, "running")}

    async def respond_elicitation(
        self,
        agent_id: str,
        request_id: str,
        action: str = "accept",
        content: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        aid = self._normalize_id(agent_id)
        sess = self._sessions.get(aid)
        if not isinstance(sess, _PersistentAcpSession):
            return {"status": "error", "message": "No active ACP session."}
        ok = sess.resolve_elicitation(request_id, action, content)
        if not ok:
            return {"status": "error", "message": "Elicitation request expired or resolved."}
        return {"status": "success", "agent_id": aid, "run_status": self._statuses.get(aid, "running")}

    async def cancel(self, agent_id: str) -> dict[str, Any]:
        aid = self._normalize_id(agent_id)
        sess = self._sessions.get(aid)
        if sess:
            await sess.cancel_turn()
        task = self._active_tasks.get(aid)
        if task and not task.done():
            try:
                await asyncio.wait_for(task, timeout=2.0)
            except asyncio.TimeoutError:
                task.cancel()
                if sess:
                    await sess.close()
            except Exception:
                pass
        self._active_tasks.pop(aid, None)
        self._statuses[aid] = "idle"
        return self.get_state(aid)

    async def new_thread(self, agent_id: str) -> dict[str, Any]:
        aid = self._normalize_id(agent_id)
        await self.cancel(aid)
        sess = self._sessions.get(aid)
        if sess is not None:
            await sess.rotate_session()
        with self._store_lock:
            self._active_threads[aid] = None
        self._statuses[aid] = "idle"
        await asyncio.to_thread(self._persist_state)
        state = self.get_state(aid)
        await self._emit({"event": "thread_changed", **state})
        return state

    async def select_thread(self, agent_id: str, thread_id: str) -> dict[str, Any]:
        aid = self._normalize_id(agent_id)
        tid = str(thread_id or "").strip()
        with self._store_lock:
            thr = self._threads.get(tid)
            if thr is None or thr.get("agent_id") != aid:
                return {"status": "error", "code": "THREAD_NOT_FOUND", "message": f"Conversation `{tid}` not found."}
            prev_tid = self._active_threads.get(aid)
        if prev_tid != tid:
            await self.cancel(aid)
            sess = self._sessions.get(aid)
            if sess is not None:
                await sess.rotate_session()
            with self._store_lock:
                self._active_threads[aid] = tid
            self._statuses[aid] = "idle"
            await asyncio.to_thread(self._persist_state)
        state = self.get_state(aid)
        await self._emit({"event": "thread_changed", **state})
        return state

    async def delete_thread(self, agent_id: str, thread_id: str) -> dict[str, Any]:
        aid = self._normalize_id(agent_id)
        tid = str(thread_id or "").strip()
        with self._store_lock:
            thr = self._threads.get(tid)
            if thr is None or thr.get("agent_id") != aid:
                return {"status": "error", "code": "THREAD_NOT_FOUND", "message": f"Conversation `{tid}` not found."}
            was_active = self._active_threads.get(aid) == tid
        if was_active:
            await self.cancel(aid)
            sess = self._sessions.get(aid)
            if sess is not None:
                await sess.rotate_session()
        with self._store_lock:
            self._threads.pop(tid, None)
            if was_active:
                remaining = [t for t in self._threads.values() if t.get("agent_id") == aid and t.get("messages")]
                remaining.sort(key=lambda t: (t.get("updated_at") or "", t.get("created_at") or ""), reverse=True)
                self._active_threads[aid] = remaining[0]["id"] if remaining else None
        self._statuses[aid] = "idle"
        await asyncio.to_thread(self._persist_state)
        state = self.get_state(aid)
        await self._emit({"event": "thread_changed", **state})
        return state

    async def reset(self, agent_id: str) -> dict[str, Any]:
        aid = self._normalize_id(agent_id)
        await self.cancel(aid)
        sess = self._sessions.pop(aid, None)
        if sess:
            await sess.close()
        with self._store_lock:
            active_tid = self._active_threads.get(aid)
            if active_tid:
                self._threads.pop(active_tid, None)
            self._active_threads[aid] = None
        self._statuses[aid] = "idle"
        await asyncio.to_thread(self._persist_state)
        state = self.get_state(aid)
        await self._emit({"event": "reset", **state})
        return state

    async def close(self) -> None:
        for aid in list(self._active_tasks.keys()):
            await self.cancel(aid)
        for sess in list(self._sessions.values()):
            await sess.close()
        self._sessions.clear()
        self._active_tasks.clear()
        await asyncio.to_thread(self._persist_state)
