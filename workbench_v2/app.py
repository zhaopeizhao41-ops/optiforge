"""Starlette ASGI + WebSocket host for OptiForge Visual Workbench v2."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import mimetypes
import os
from pathlib import Path
import secrets
import urllib.parse
import uuid

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect
import uvicorn

from core.workbench_analysis_history import AnalysisHistoryError
from core.workbench_client import SERVICE_FILE
from core.workbench_history import HistoryError
from core.workbench_snapshot import json_safe
from core.workbench_state import PROTOCOL_VERSION
from core.workbench_ui import WorkbenchUIController, WorkbenchUIError
from workbench_v2.agent_bridge import AgentChatManager
from workbench_v2.agent_doctor import detect_agents
from workbench_v2.agent_registry import AgentRegistry
from workbench_v2.cad_preview import preview_deliverable_payload
from workbench_v2.deliverables import (
    DeliverableError,
    list_deliverable_projects,
    list_deliverables,
    read_deliverable_file,
)
from workbench_v2.dfm_audit import audit_snapshot_dfm
from workbench_v2.terminal_bridge import TerminalManager
from workbench_v2.usage_tracker import collect_usage_report
from workbench_v2.ws_hub import WorkbenchEventHub

ROOT = Path(__file__).resolve().parents[1]
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}


def _json_response(payload: dict, status: int = 200) -> Response:
    body = json.dumps(
        json_safe({"protocol_version": PROTOCOL_VERSION, **payload}),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return Response(body, status_code=status, media_type="application/json; charset=utf-8", headers=SECURITY_HEADERS)


def _host_allowed(host_header: str | None) -> tuple[bool, int | None]:
    if not host_header:
        return False, None
    parsed = urllib.parse.urlsplit(f"http://{host_header}")
    if parsed.hostname not in {"127.0.0.1", "localhost"}:
        return False, None
    return True, parsed.port


def _origin_allowed(origin: str | None, host_port: int | None) -> bool:
    if not origin:
        return True
    parsed = urllib.parse.urlsplit(origin)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in {"127.0.0.1", "localhost"}:
        return False
    allowed_ports = {5173}
    if host_port is not None:
        allowed_ports.add(host_port)
    return parsed.port in allowed_ports


def _service_url_alive(url: str, timeout: float = 1.2) -> bool:
    """Return True if a loopback workbench URL currently answers /api/health."""
    if not isinstance(url, str) or not url.startswith(("http://127.0.0.1:", "http://localhost:")):
        return False
    import urllib.request

    target = (
        "http://127.0.0.1:" + url[len("http://localhost:"):]
        if url.startswith("http://localhost:")
        else url
    ).rstrip("/") + "/api/health"
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(target, timeout=timeout) as resp:
            data = json.load(resp)
        return isinstance(data, dict) and data.get("service") == "optiforge-workbench"
    except Exception:
        return False


def write_v2_service_file(url: str, token: str, service_instance_id: str, path: Path | str = SERVICE_FILE) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f"{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(
            json.dumps({
                "url": url.rstrip("/"),
                "token": token,
                "protocol_version": PROTOCOL_VERSION,
                "service_instance_id": service_instance_id,
            }),
            encoding="utf-8",
        )
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def ensure_v2_service_file(
    url: str,
    token: str,
    service_instance_id: str,
    path: Path | str = SERVICE_FILE,
    *,
    probe=_service_url_alive,
) -> bool:
    """Ensure ``path`` holds this live server's credentials unless another live workbench owns it."""
    target = Path(path)
    clean_url = url.rstrip("/")
    try:
        existing = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        existing = None
    if isinstance(existing, dict):
        if (
            existing.get("url") == clean_url
            and existing.get("token") == token
            and existing.get("service_instance_id") == service_instance_id
            and existing.get("protocol_version") == PROTOCOL_VERSION
        ):
            return True
        other_url = existing.get("url")
        if isinstance(other_url, str) and other_url != clean_url and probe(other_url):
            return False
    write_v2_service_file(clean_url, token, service_instance_id, target)
    return True


def cleanup_v2_service_file(service_instance_id: str, path: Path | str = SERVICE_FILE) -> None:
    """Remove ``path`` on clean exit only if it still belongs to ``service_instance_id``."""
    target = Path(path)
    try:
        existing = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(existing, dict) and existing.get("service_instance_id") == service_instance_id:
            target.unlink(missing_ok=True)
    except (OSError, ValueError, TypeError):
        pass


def create_app(
    engine,
    *,
    dist: Path | str | None = None,
    model_import: bool = True,
    desktop_mode: bool = False,
    demo_mode: bool = False,
    engine_backend: str | None = None,
    output_root: Path | str | None = None,
    token: str | None = None,
    service_url_provider=None,
    service_file: Path | str | None = None,
    ensure_credentials=None,
    registry_path: Path | str | None = None,
    model_cache_path: Path | str | None = None,
    chat_history_path: Path | str | None = None,
) -> Starlette:
    app_token = token or secrets.token_urlsafe(32)
    collaboration_enabled = engine.registry is None or "zemax_design_workflow" in engine.registry
    resolved_engine = (
        str(engine_backend).strip().lower()
        if engine_backend
        else ("demo" if demo_mode else ("zemax" if engine.native_enabled else "workflow_only"))
    )
    ui = WorkbenchUIController()
    dist_dir = Path(dist or ROOT / "frontend" / "dist").resolve()
    out_dir = Path(output_root or ROOT / "output").resolve()
    resolved_service_file = Path(service_file).resolve() if service_file is not None else SERVICE_FILE
    agent_registry = AgentRegistry(registry_path)
    resolved_cache_path = Path(model_cache_path) if model_cache_path is not None else None

    def capabilities() -> dict:
        return {
            "model_import": model_import,
            "native_engine": engine.native_enabled,
            "engine_backend": resolved_engine,
            "collaboration": collaboration_enabled,
            "workflow_schema_version": 1 if collaboration_enabled else None,
            "analysis": engine.analysis_enabled,
            "analysis_schema_version": 1 if engine.analysis_enabled else None,
            "websocket": True,
            "dfm": True,
            "deliverables": True,
            "cad_preview": True,
            "agent_doctor": True,
            "agent_chat": True,
            "agent_chat_history": True,
            "agent_permissions": True,
            "agent_registry": True,
            "agents_connect": True,
            "agents_usage": True,
            "terminal": True,
            "desktop_open_path": desktop_mode,
            "demo_mode": demo_mode,
        }

    hub = WorkbenchEventHub(engine.state, ui, capabilities)
    chat_manager = AgentChatManager(
        ROOT,
        engine,
        out_dir,
        service_url_provider=service_url_provider,
        service_file=resolved_service_file,
        ensure_credentials=ensure_credentials,
        broadcast=hub.broadcast,
        registry=agent_registry,
        model_cache_path=resolved_cache_path,
        chat_history_path=chat_history_path,
        engine_backend=resolved_engine,
    )
    terminal_manager = TerminalManager(
        ROOT,
        service_url_provider=service_url_provider,
        service_file=resolved_service_file,
        ensure_credentials=ensure_credentials,
    )

    def _follow(page, focus=None):
        if page == "workflow" and not collaboration_enabled:
            return []
        ids = ui.follow(page, focus)
        hub.notify_ui_follow(page, focus, ids)
        return ids

    engine.navigator = _follow

    def _guard_http(request: Request, authenticate: bool = True) -> Response | None:
        ok_host, host_port = _host_allowed(request.headers.get("host"))
        if not ok_host:
            return _json_response({"status": "error", "message": "Invalid local host"}, 403)
        origin = request.headers.get("origin")
        if not _origin_allowed(origin, host_port) or request.headers.get("sec-fetch-site") == "cross-site":
            return _json_response({"status": "error", "message": "Cross-origin access denied"}, 403)
        if authenticate and not secrets.compare_digest(request.headers.get("x-optiforge-token", ""), app_token):
            return _json_response({"status": "error", "message": "Local session token required"}, 403)
        return None

    async def health(request: Request):
        err = _guard_http(request, authenticate=False)
        if err:
            return err
        return _json_response({
            "status": "success",
            "service": "optiforge-workbench",
            "engine": resolved_engine,
            "schema_version": 1,
            "engine_v2": True,
        })

    async def session(request: Request):
        err = _guard_http(request, authenticate=False)
        if err:
            return err
        return _json_response({
            "token": app_token,
            "service_instance_id": engine.state.context()["service_instance_id"],
            "capabilities": capabilities(),
        })

    async def get_state(request: Request):
        err = _guard_http(request)
        return err or _json_response(engine.state.read())

    async def get_workflow(request: Request):
        err = _guard_http(request)
        if err:
            return err
        if not collaboration_enabled:
            return _json_response({"status": "error", "code": "WORKFLOW_UNAVAILABLE", "message": "当前服务未启用工程协作"}, 403)
        query = urllib.parse.parse_qs(str(request.url.query), keep_blank_values=True)
        if set(query) - {"project_name"} or any(len(values) != 1 or not values[0].strip() for values in query.values()):
            return _json_response({"status": "error", "code": "WORKFLOW_INPUT_INVALID", "message": "无效的工程查询参数"}, 400)
        project_name = query["project_name"][0] if "project_name" in query else None
        result = await asyncio.to_thread(engine.read_workflow_view, project_name)
        return _json_response(result)

    async def ui_status(request: Request):
        err = _guard_http(request)
        if err:
            return err
        context = engine.state.context()
        return _json_response({
            "service_instance_id": context["service_instance_id"],
            "capabilities": capabilities(),
            "context": context,
            "ui": ui.status(),
        })

    async def get_history(request: Request):
        err = _guard_http(request)
        if err:
            return err
        try:
            query = urllib.parse.parse_qs(str(request.url.query), keep_blank_values=True)
            if set(query) != {"instance_id", "project_name"} or any(len(v) != 1 or not v[0] for v in query.values()):
                raise HistoryError("HISTORY_SCOPE_REQUIRED", "请提供明确的服务实例和活动工程", 400)
            instance, project = query["instance_id"][0], query["project_name"][0]
            entry_id = request.path_params.get("entry_id")
            if entry_id:
                result = engine.state.history_detail(instance, project, entry_id)
            else:
                result = engine.state.history_list(instance, project)
            return _json_response(result)
        except HistoryError as error:
            return _json_response({"status": "error", "code": error.code, "message": error.message}, error.status)

    async def get_analysis_history(request: Request):
        err = _guard_http(request)
        if err:
            return err
        try:
            query = urllib.parse.parse_qs(str(request.url.query), keep_blank_values=True)
            if set(query) != {"instance_id", "project_name"} or any(len(v) != 1 or not v[0].strip() for v in query.values()):
                raise AnalysisHistoryError("ANALYSIS_HISTORY_SCOPE_REQUIRED", "请提供明确的服务实例和活动工程", 400)
            instance, project = query["instance_id"][0], query["project_name"][0]
            result_id = request.path_params.get("result_id")
            if result_id:
                result = engine.state.analysis_history_detail(instance, project, result_id)
            else:
                result = engine.state.analysis_history_list(instance, project)
            return _json_response(result)
        except AnalysisHistoryError as error:
            return _json_response({"status": "error", "code": error.code, "message": error.message}, error.status)

    async def get_trace(request: Request):
        err = _guard_http(request)
        if err:
            return err
        result = engine.state.get_trace(request.path_params["result_id"])
        if not result:
            return _json_response({"status": "error", "code": "TRACE_NOT_FOUND", "message": "结果不存在或已淘汰"}, 404)
        return _json_response(result)

    async def get_analysis(request: Request):
        err = _guard_http(request)
        if err:
            return err
        result = engine.state.get_analysis(request.path_params["result_id"])
        if not result:
            return _json_response({"status": "error", "code": "ANALYSIS_NOT_FOUND", "message": "分析结果不存在或已淘汰"}, 404)
        return _json_response(result)

    async def get_events(request: Request):
        err = _guard_http(request)
        if err:
            return err
        try:
            after = int(request.query_params["after_seq"])
            timeout = int(request.query_params.get("timeout_ms", "20000"))
            instance = request.query_params["instance_id"]
            if not 0 <= timeout <= 20000:
                raise ValueError("事件等待最长 20 秒")
            result = await asyncio.to_thread(engine.state.wait_events, instance, after, timeout)
            return _json_response(result)
        except (KeyError, ValueError) as error:
            return _json_response({"status": "error", "message": f"Invalid event cursor: {error}"}, 400)

    async def post_ui(request: Request):
        err = _guard_http(request)
        if err:
            return err
        try:
            body = await request.body()
            if len(body) > 32 * 1024 * 1024:
                raise ValueError("请求体过大")
            data = json.loads(body) if body else {}
            if not isinstance(data, dict):
                raise ValueError("UI request must be a JSON object")
            if data.get("protocol_version") != PROTOCOL_VERSION:
                raise WorkbenchUIError("WORKBENCH_PROTOCOL_INCOMPATIBLE", "需要工作台协议 v2")
            context = engine.state.context()
            if data.get("service_instance_id") != context["service_instance_id"]:
                raise WorkbenchUIError("SERVICE_INSTANCE_MISMATCH", "服务实例不匹配")
            page = data.get("page")
            actual_page = data.get("actual_page")
            if (page == "workflow" or actual_page == "workflow") and not collaboration_enabled:
                raise WorkbenchUIError("PAGE_UNAVAILABLE", "当前服务未启用工程协作页面")
            action = request.path_params["action"]
            if action == "session":
                result = ui.register(data.get("ui_session_id"), page)
            elif action == "heartbeat":
                result = ui.heartbeat(data.get("ui_session_id"), page)
            elif action == "ack":
                result = ui.ack(
                    data.get("ui_session_id"), data.get("command_id"),
                    data.get("status"), data.get("actual_page"),
                    data.get("reason"), data.get("actual_focus"),
                )
            elif action == "navigate":
                result = ui.navigate(data.get("ui_session_id"), page, data.get("request_id"), data.get("focus"))
                hub.notify_ui_follow(page, data.get("focus"), [result["command_id"]])
            else:
                return _json_response({"status": "error", "message": "Unknown UI endpoint"}, 404)
            result["service_instance_id"] = context["service_instance_id"]
            return _json_response(result)
        except WorkbenchUIError as error:
            return _json_response({"status": "error", "code": error.code, "message": error.message}, 409)
        except (ValueError, OSError) as error:
            return _json_response({"status": "error", "message": str(error)}, 400)

    async def post_tool(request: Request):
        err = _guard_http(request)
        if err:
            return err
        try:
            content_type = request.headers.get("content-type", "").split(";")[0]
            if content_type != "application/json":
                raise ValueError("Expected JSON tool arguments")
            body = await request.body()
            if not 0 < len(body) <= 32 * 1024 * 1024:
                raise ValueError("请求大小应在 0–32 MB 之间")
            data = json.loads(body, parse_constant=lambda v: (_ for _ in ()).throw(ValueError(v)))
            if not isinstance(data, dict) or not isinstance(data.get("name"), str) or not isinstance(data.get("arguments", {}), dict):
                raise ValueError("Invalid tool request")
            if data.get("protocol_version") != PROTOCOL_VERSION:
                return _json_response({"status": "error", "code": "WORKBENCH_PROTOCOL_INCOMPATIBLE", "message": "请更新 MCP 桥接器（协议 v2）。"}, 409)
            envelope = await asyncio.to_thread(
                engine.call_envelope, data["name"], data.get("arguments", {}),
                expected_context=data.get("expected_context"),
            )
            return _json_response(envelope)
        except (ValueError, OSError) as error:
            return _json_response({"status": "error", "message": str(error)}, 400)

    async def post_trace_or_analysis(request: Request):
        err = _guard_http(request)
        if err:
            return err
        try:
            content_type = request.headers.get("content-type", "").split(";")[0]
            if content_type != "application/json":
                raise ValueError("Expected JSON settings")
            body = await request.body()
            data = json.loads(body, parse_constant=lambda v: (_ for _ in ()).throw(ValueError(v)))
            if not isinstance(data, dict) or data.get("protocol_version") != PROTOCOL_VERSION:
                return _json_response({"status": "error", "code": "WORKBENCH_PROTOCOL_INCOMPATIBLE", "message": "请更新工作台客户端（协议 v2）。"}, 409)
            submit = engine.request_analysis if request.url.path == "/api/analysis" else engine.request_trace
            result = await asyncio.to_thread(submit, data.get("settings"), expected_context=data.get("expected_context"))
            return _json_response(result, 202 if result.get("status") == "accepted" else 200)
        except (ValueError, OSError) as error:
            return _json_response({"status": "error", "message": str(error)}, 400)

    async def post_refresh(request: Request):
        err = _guard_http(request)
        if err:
            return err
        try:
            body = await request.body()
            data = json.loads(body) if body else {}
            if not isinstance(data, dict) or data.get("protocol_version") != PROTOCOL_VERSION:
                return _json_response({"status": "error", "code": "WORKBENCH_PROTOCOL_INCOMPATIBLE", "message": "请更新工作台客户端（协议 v2）。"}, 409)
            result = await asyncio.to_thread(engine.refresh)
            return _json_response(result, 202)
        except (ValueError, OSError) as error:
            return _json_response({"status": "error", "message": str(error)}, 400)

    async def post_model_import(request: Request):
        err = _guard_http(request)
        if err:
            return err
        if not model_import:
            return _json_response({"status": "error", "code": "MODEL_IMPORT_UNAVAILABLE", "message": "当前为固定模型的只读验收预览"}, 403)
        try:
            if request.headers.get("x-optiforge-protocol") != str(PROTOCOL_VERSION):
                return _json_response({"status": "error", "code": "WORKBENCH_PROTOCOL_INCOMPATIBLE", "message": "请更新工作台客户端（协议 v2）。"}, 409)
            expected = json.loads(urllib.parse.unquote(request.headers.get("x-expected-context", "null")))
            conflict = engine.state.validate_context(expected)
            if conflict:
                return _json_response({"operation_id": None, "result": conflict, "context": engine.state.context()})
            content_type = request.headers.get("content-type", "").split(";")[0]
            if content_type != "application/octet-stream":
                raise ValueError("Expected optical file content")
            content = await request.body()
            if not 0 < len(content) <= 32 * 1024 * 1024:
                raise ValueError("文件大小应在 0–32 MB 之间")
            name = urllib.parse.unquote(request.headers.get("x-file-name", ""))
            allowed_exts = {".zmx", ".zos", ".json"} if resolved_engine == "optiland" else {".zmx", ".zos"}
            if (not name or any(ord(c) < 32 or c in '/\\:<>"|?*' for c in name)
                    or name.rstrip(". ") != name
                    or Path(name).stem.upper() in {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1, 10)], *[f"LPT{i}" for i in range(1, 10)]}
                    or Path(name).suffix.lower() not in allowed_exts):
                raise ValueError("请选择 .zmx、.zos 或 .json 文件" if resolved_engine == "optiland" else "请选择 .zmx 或 .zos 文件")
            from tools.project_manager import sanitize_project_name
            project = "import_" + sanitize_project_name(Path(name).stem)[:64] + "_" + uuid.uuid4().hex[:8]
            folder = out_dir / project / "source"
            folder.mkdir(parents=True, exist_ok=False)
            destination = folder / name
            destination.write_bytes(content)
            envelope = await asyncio.to_thread(engine.load_model, destination, expected_context=expected)
            return _json_response(envelope)
        except (ValueError, OSError) as error:
            return _json_response({"status": "error", "message": str(error)}, 400)

    async def post_model_open_path(request: Request):
        err = _guard_http(request)
        if err:
            return err
        if not model_import:
            return _json_response({"status": "error", "code": "MODEL_IMPORT_UNAVAILABLE", "message": "只读模式下禁止加载模型"}, 403)
        try:
            data = await request.json()
            if not isinstance(data, dict) or data.get("protocol_version") != PROTOCOL_VERSION:
                return _json_response({"status": "error", "code": "WORKBENCH_PROTOCOL_INCOMPATIBLE", "message": "协议版本不匹配"}, 409)
            expected = data.get("expected_context")
            conflict = engine.state.validate_context(expected)
            if conflict:
                return _json_response({"operation_id": None, "result": conflict, "context": engine.state.context()})
            filepath = data.get("filepath")
            if not isinstance(filepath, str) or not filepath.strip():
                raise ValueError("请提供有效模型文件路径")
            resolved = Path(filepath).expanduser().resolve()
            allowed_exts = {".zmx", ".zos", ".json"} if resolved_engine == "optiland" else {".zmx", ".zos"}
            if not resolved.is_file() or resolved.suffix.lower() not in allowed_exts:
                raise ValueError("文件不存在或不受支持的模型格式" if resolved_engine == "optiland" else "文件不存在或不是 .zmx / .zos 文件")
            envelope = await asyncio.to_thread(engine.load_model, resolved, expected_context=expected, source="desktop")
            return _json_response(envelope)
        except (ValueError, OSError) as error:
            return _json_response({"status": "error", "message": str(error)}, 400)

    async def get_agents_detect(request: Request):
        err = _guard_http(request)
        if err:
            return err
        if ensure_credentials is not None:
            await asyncio.to_thread(ensure_credentials)
        url = service_url_provider() if service_url_provider else f"http://{request.headers.get('host', '127.0.0.1:8765')}"
        result = await asyncio.to_thread(
            detect_agents,
            ROOT,
            url,
            str(resolved_service_file),
            model_cache_path=resolved_cache_path,
            registry=agent_registry,
        )
        return _json_response(result)

    async def get_agents_registry(request: Request):
        err = _guard_http(request)
        if err:
            return err
        return _json_response(agent_registry.public_snapshot())

    async def post_agents_registry_agent(request: Request):
        err = _guard_http(request)
        if err:
            return err
        try:
            data = await request.json()
            entry = agent_registry.upsert_custom_agent(data)
        except ValueError as exc:
            return _json_response({"status": "error", "message": str(exc)}, 400)
        await chat_manager.disconnect(entry["id"])
        return _json_response({"status": "success", "agent": entry, "registry": agent_registry.public_snapshot()})

    async def delete_agents_registry_agent(request: Request):
        err = _guard_http(request)
        if err:
            return err
        aid = request.path_params.get("agent_id", "")
        await chat_manager.disconnect(aid)
        removed = agent_registry.delete_custom_agent(aid)
        if not removed:
            return _json_response({"status": "error", "message": f"Custom agent `{aid}` not found"}, 404)
        return _json_response({"status": "success", "deleted": aid, "registry": agent_registry.public_snapshot()})

    async def post_agents_registry_proxy(request: Request):
        err = _guard_http(request)
        if err:
            return err
        try:
            data = await request.json() if await request.body() else {}
            if not isinstance(data, dict):
                raise ValueError("Invalid JSON body")
            proxy = agent_registry.set_proxy(bool(data.get("enabled", False)), data.get("url"))
        except ValueError as exc:
            return _json_response({"status": "error", "message": str(exc)}, 400)
        return _json_response({"status": "success", "proxy": proxy})

    async def post_agents_probe(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data = await request.json() if await request.body() else {}
        res = await chat_manager.probe_agent(str((data or {}).get("agent_id") or "codex"))
        return _json_response(res, 200 if res.get("status") == "success" else 400)

    async def get_agents_chat_state(request: Request):
        err = _guard_http(request)
        if err:
            return err
        agent_id = request.query_params.get("agent_id", "codex")
        return _json_response(chat_manager.get_state(agent_id))

    async def post_agents_chat_send(request: Request):
        err = _guard_http(request)
        if err:
            return err
        try:
            data = await request.json()
        except ValueError:
            return _json_response({"status": "error", "message": "Invalid JSON body"}, 400)
        if not isinstance(data, dict):
            return _json_response({"status": "error", "message": "Invalid request body"}, 400)
        res = await chat_manager.send_prompt(
            str(data.get("agent_id") or "codex"),
            str(data.get("prompt") or ""),
            display_text=str(data["display_text"]) if isinstance(data.get("display_text"), str) else None,
            attach_context=bool(data.get("attach_context", True)),
            custom_command=data.get("custom_command"),
        )
        code = 200 if res.get("status") in {"accepted", "success"} else 400
        return _json_response(res, code)

    async def post_agents_chat_permission(request: Request):
        err = _guard_http(request)
        if err:
            return err
        try:
            data = await request.json()
        except ValueError:
            return _json_response({"status": "error", "message": "Invalid JSON body"}, 400)
        if not isinstance(data, dict):
            return _json_response({"status": "error", "message": "Invalid request body"}, 400)
        res = await chat_manager.respond_permission(
            str(data.get("agent_id") or "codex"),
            str(data.get("request_id") or ""),
            data.get("option_id"),
            cancelled=bool(data.get("cancelled", False)),
        )
        return _json_response(res, 200 if res.get("status") == "success" else 400)

    async def post_agents_chat_elicitation(request: Request):
        err = _guard_http(request)
        if err:
            return err
        try:
            data = await request.json()
        except ValueError:
            return _json_response({"status": "error", "message": "Invalid JSON body"}, 400)
        if not isinstance(data, dict):
            return _json_response({"status": "error", "message": "Invalid request body"}, 400)
        res = await chat_manager.respond_elicitation(
            str(data.get("agent_id") or "codex"),
            str(data.get("request_id") or ""),
            str(data.get("action") or "accept"),
            data.get("content") if isinstance(data.get("content"), dict) else None,
        )
        return _json_response(res, 200 if res.get("status") == "success" else 400)

    async def post_agents_chat_cancel(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data = await request.json() if await request.body() else {}
        res = await chat_manager.cancel(str((data or {}).get("agent_id") or "codex"))
        return _json_response(res)

    async def post_agents_chat_reset(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data = await request.json() if await request.body() else {}
        res = await chat_manager.reset(str((data or {}).get("agent_id") or "codex"))
        return _json_response(res)

    async def post_agents_chat_new(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data = await request.json() if await request.body() else {}
        res = await chat_manager.new_thread(str((data or {}).get("agent_id") or "codex"))
        return _json_response(res)

    async def post_agents_chat_select(request: Request):
        err = _guard_http(request)
        if err:
            return err
        try:
            data = await request.json()
        except ValueError:
            return _json_response({"status": "error", "message": "Invalid JSON body"}, 400)
        if not isinstance(data, dict):
            return _json_response({"status": "error", "message": "Invalid request body"}, 400)
        res = await chat_manager.select_thread(
            str(data.get("agent_id") or "codex"),
            str(data.get("thread_id") or ""),
        )
        return _json_response(res, 200 if res.get("status") == "success" else 404)

    async def post_agents_chat_delete(request: Request):
        err = _guard_http(request)
        if err:
            return err
        try:
            data = await request.json()
        except ValueError:
            return _json_response({"status": "error", "message": "Invalid JSON body"}, 400)
        if not isinstance(data, dict):
            return _json_response({"status": "error", "message": "Invalid request body"}, 400)
        res = await chat_manager.delete_thread(
            str(data.get("agent_id") or "codex"),
            str(data.get("thread_id") or ""),
        )
        return _json_response(res, 200 if res.get("status") == "success" else 404)

    async def post_agents_connect(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data = await request.json() if await request.body() else {}
        res = await chat_manager.connect(
            str((data or {}).get("agent_id") or "codex"),
            custom_command=(data or {}).get("custom_command"),
            model_id=(data or {}).get("model_id"),
        )
        return _json_response(res, 200 if res.get("status") in {"success", "auth_required"} else 400)

    async def post_agents_install(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data = await request.json() if await request.body() else {}
        res = await chat_manager.install_agent(str((data or {}).get("agent_id") or "codex"))
        return _json_response(res, 200 if res.get("status") == "success" else 400)

    async def post_agents_authenticate(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data = await request.json() if await request.body() else {}
        res = await chat_manager.authenticate(
            str((data or {}).get("agent_id") or "codex"),
            str((data or {}).get("method_id") or "oauth-personal"),
        )
        return _json_response(res, 200 if res.get("status") == "success" else 400)

    async def post_agents_disconnect(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data = await request.json() if await request.body() else {}
        res = await chat_manager.disconnect(str((data or {}).get("agent_id") or "codex"))
        return _json_response(res)

    async def post_agents_model(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data = await request.json() if await request.body() else {}
        res = await chat_manager.set_model(
            str((data or {}).get("agent_id") or "codex"),
            str((data or {}).get("model_id") or ""),
        )
        return _json_response(res, 200 if res.get("status") == "success" else 400)

    async def post_agents_config(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data = await request.json() if await request.body() else {}
        res = await chat_manager.set_config_option(
            str((data or {}).get("agent_id") or "codex"),
            str((data or {}).get("config_id") or ""),
            (data or {}).get("value"),
        )
        return _json_response(res, 200 if res.get("status") == "success" else 400)

    async def get_agents_usage(request: Request):
        err = _guard_http(request)
        if err:
            return err
        report = await asyncio.to_thread(collect_usage_report, chat_manager.get_live_usage())
        return _json_response(report)

    async def get_dfm_check(request: Request):
        err = _guard_http(request)
        if err:
            return err
        state = engine.state.read()
        result = audit_snapshot_dfm(state.get("snapshot"), state.get("model_revision"))
        return _json_response(result)

    async def get_deliverables(request: Request):
        err = _guard_http(request)
        if err:
            return err
        project = request.query_params.get("project_name") or engine.state.read().get("active_project")
        try:
            return _json_response(list_deliverables(out_dir, project))
        except DeliverableError as error:
            return _json_response({"status": "error", "code": error.code, "message": error.message}, error.status)

    async def get_deliverable_projects(request: Request):
        err = _guard_http(request)
        if err:
            return err
        result = await asyncio.to_thread(list_deliverable_projects, out_dir)
        return _json_response(result)

    async def get_deliverable_file(request: Request):
        err = _guard_http(request)
        if err:
            return err
        project = request.query_params.get("project_name") or engine.state.read().get("active_project")
        rel_path = request.query_params.get("path", "")
        try:
            content, mime, _kind = read_deliverable_file(out_dir, project, rel_path)
            return Response(content, media_type=mime, headers=SECURITY_HEADERS)
        except DeliverableError as error:
            return _json_response({"status": "error", "code": error.code, "message": error.message}, error.status)

    async def get_deliverable_preview(request: Request):
        err = _guard_http(request)
        if err:
            return err
        project = request.query_params.get("project_name") or engine.state.read().get("active_project")
        rel_path = request.query_params.get("path", "")
        try:
            payload = await asyncio.to_thread(preview_deliverable_payload, out_dir, project, rel_path)
            return _json_response(payload)
        except DeliverableError as error:
            return _json_response({"status": "error", "code": error.code, "message": error.message}, error.status)

    async def ws_workbench(websocket: WebSocket):
        ok_host, host_port = _host_allowed(websocket.headers.get("host"))
        origin = websocket.headers.get("origin")
        token_param = websocket.query_params.get("token") or websocket.headers.get("x-optiforge-token") or ""
        if not ok_host or not _origin_allowed(origin, host_port) or not secrets.compare_digest(token_param, app_token):
            await websocket.close(code=4403)
            return
        await websocket.accept()
        await hub.connect(websocket)
        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if msg.get("type") == "ping":
                    await websocket.send_text(json.dumps({"protocol_version": PROTOCOL_VERSION, "type": "pong"}))
                elif msg.get("type") == "ui_page":
                    try:
                        ui.register(msg.get("ui_session_id"), msg.get("page"))
                    except WorkbenchUIError:
                        pass
        except WebSocketDisconnect:
            pass
        finally:
            await hub.disconnect(websocket)

    async def ws_terminal(websocket: WebSocket):
        ok_host, host_port = _host_allowed(websocket.headers.get("host"))
        origin = websocket.headers.get("origin")
        token_param = websocket.query_params.get("token") or websocket.headers.get("x-optiforge-token") or ""
        if not ok_host or not _origin_allowed(origin, host_port) or not secrets.compare_digest(token_param, app_token):
            await websocket.close(code=4403)
            return
        await websocket.accept()
        await terminal_manager.connect(websocket)
        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                mtype = msg.get("type")
                if mtype == "ping":
                    await websocket.send_text(json.dumps({"type": "pong"}))
                elif mtype == "input" and isinstance(msg.get("data"), str):
                    await terminal_manager.write_input(msg["data"])
                elif mtype == "clear":
                    terminal_manager.clear_scrollback()
                elif mtype == "restart":
                    await terminal_manager.restart()
        except WebSocketDisconnect:
            pass
        finally:
            await terminal_manager.disconnect(websocket)

    async def api_unknown(request: Request):
        err = _guard_http(request)
        return err or _json_response({"status": "error", "message": "Unknown endpoint"}, 404)

    async def serve_spa(request: Request):
        err = _guard_http(request, authenticate=False)
        if err:
            return err
        path = request.url.path
        target = (dist_dir / urllib.parse.unquote(path).lstrip("/")).resolve()
        if not target.is_relative_to(dist_dir):
            return _json_response({"status": "error", "message": "Invalid path"}, 403)
        if path == "/" or not target.exists():
            target = dist_dir / "index.html"
        if not target.is_file():
            return _json_response({"status": "error", "message": "请先在 frontend 中运行 npm run build"}, 404)
        mime = {".js": "text/javascript", ".css": "text/css", ".html": "text/html"}.get(target.suffix)
        content_type = (mime or mimetypes.guess_type(target.name)[0] or "application/octet-stream") + "; charset=utf-8"
        return Response(target.read_bytes(), media_type=content_type, headers=SECURITY_HEADERS)

    @asynccontextmanager
    async def lifespan(_app):
        hub.start()
        try:
            yield
        finally:
            await terminal_manager.close()
            await chat_manager.close()
            await hub.stop()

    routes = [
        Route("/api/health", health, methods=["GET"]),
        Route("/api/session", session, methods=["GET"]),
        Route("/api/state", get_state, methods=["GET"]),
        Route("/api/workflow", get_workflow, methods=["GET"]),
        Route("/api/ui/status", ui_status, methods=["GET"]),
        Route("/api/history", get_history, methods=["GET"]),
        Route("/api/history/{entry_id:path}", get_history, methods=["GET"]),
        Route("/api/analysis-history", get_analysis_history, methods=["GET"]),
        Route("/api/analysis-history/{result_id:path}", get_analysis_history, methods=["GET"]),
        Route("/api/traces/{result_id}", get_trace, methods=["GET"]),
        Route("/api/analyses/{result_id}", get_analysis, methods=["GET"]),
        Route("/api/events", get_events, methods=["GET"]),
        Route("/api/agents/detect", get_agents_detect, methods=["GET"]),
        Route("/api/agents/registry", get_agents_registry, methods=["GET"]),
        Route("/api/agents/registry/agent", post_agents_registry_agent, methods=["POST"]),
        Route("/api/agents/registry/agent/{agent_id}", delete_agents_registry_agent, methods=["DELETE"]),
        Route("/api/agents/registry/proxy", post_agents_registry_proxy, methods=["POST"]),
        Route("/api/agents/probe", post_agents_probe, methods=["POST"]),
        Route("/api/agents/usage", get_agents_usage, methods=["GET"]),
        Route("/api/agents/install", post_agents_install, methods=["POST"]),
        Route("/api/agents/authenticate", post_agents_authenticate, methods=["POST"]),
        Route("/api/agents/connect", post_agents_connect, methods=["POST"]),
        Route("/api/agents/disconnect", post_agents_disconnect, methods=["POST"]),
        Route("/api/agents/model", post_agents_model, methods=["POST"]),
        Route("/api/agents/config", post_agents_config, methods=["POST"]),
        Route("/api/agents/chat/state", get_agents_chat_state, methods=["GET"]),
        Route("/api/agents/chat/send", post_agents_chat_send, methods=["POST"]),
        Route("/api/agents/chat/permission", post_agents_chat_permission, methods=["POST"]),
        Route("/api/agents/chat/elicitation", post_agents_chat_elicitation, methods=["POST"]),
        Route("/api/agents/chat/cancel", post_agents_chat_cancel, methods=["POST"]),
        Route("/api/agents/chat/reset", post_agents_chat_reset, methods=["POST"]),
        Route("/api/agents/chat/new", post_agents_chat_new, methods=["POST"]),
        Route("/api/agents/chat/select", post_agents_chat_select, methods=["POST"]),
        Route("/api/agents/chat/delete", post_agents_chat_delete, methods=["POST"]),
        Route("/api/dfm/check", get_dfm_check, methods=["GET"]),
        Route("/api/deliverables", get_deliverables, methods=["GET"]),
        Route("/api/deliverables/projects", get_deliverable_projects, methods=["GET"]),
        Route("/api/deliverables/file", get_deliverable_file, methods=["GET"]),
        Route("/api/deliverables/preview", get_deliverable_preview, methods=["GET"]),
        Route("/api/ui/{action}", post_ui, methods=["POST"]),
        Route("/api/tool", post_tool, methods=["POST"]),
        Route("/api/trace", post_trace_or_analysis, methods=["POST"]),
        Route("/api/analysis", post_trace_or_analysis, methods=["POST"]),
        Route("/api/refresh", post_refresh, methods=["POST"]),
        Route("/api/model/import", post_model_import, methods=["POST"]),
        Route("/api/model/open-path", post_model_open_path, methods=["POST"]),
        Route("/api/{rest:path}", api_unknown, methods=["GET", "POST", "PUT", "DELETE"]),
        WebSocketRoute("/ws/workbench", ws_workbench),
        WebSocketRoute("/ws/terminal", ws_terminal),
        Route("/", serve_spa, methods=["GET"]),
        Route("/{rest:path}", serve_spa, methods=["GET"]),
    ]

    app = Starlette(routes=routes, lifespan=lifespan)
    app.state.optiforge_token = app_token
    app.state.optiforge_engine = engine
    app.state.optiforge_ui = ui
    app.state.optiforge_hub = hub
    return app


def run_server(
    engine,
    *,
    port: int = 8765,
    dist: Path | str | None = None,
    model_import: bool = True,
    desktop_mode: bool = False,
    demo_mode: bool = False,
    engine_backend: str | None = None,
    output_root: Path | str | None = None,
    service_file: Path | str | None = None,
    startup_callback=None,
) -> None:
    """Bind a loopback socket (supporting port=0), publish service.json, and serve with Uvicorn."""
    import socket

    token = secrets.token_urlsafe(32)
    target_service_file = Path(service_file).resolve() if service_file is not None else SERVICE_FILE
    instance_id = engine.state.context()["service_instance_id"]
    actual_url = {"value": f"http://127.0.0.1:{port}", "ready": False}

    def _ensure_live_service_file() -> None:
        if actual_url["ready"]:
            ensure_v2_service_file(actual_url["value"], token, instance_id, target_service_file)

    app = create_app(
        engine,
        dist=dist,
        model_import=model_import,
        desktop_mode=desktop_mode,
        demo_mode=demo_mode,
        engine_backend=engine_backend,
        output_root=output_root,
        token=token,
        service_url_provider=lambda: actual_url["value"],
        service_file=target_service_file,
        ensure_credentials=_ensure_live_service_file,
    )

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", port))
    bound_port = sock.getsockname()[1]
    sock.setblocking(False)

    url = f"http://127.0.0.1:{bound_port}"
    actual_url["value"] = url
    actual_url["ready"] = True
    write_v2_service_file(url, token, instance_id, target_service_file)

    print(f"OPTIFORGE_READY_URL={url}", flush=True)
    print(f"OptiForge Studio v2: {url}", flush=True)
    if startup_callback:
        startup_callback(url)

    config = uvicorn.Config(app, host="127.0.0.1", port=bound_port, log_level="warning")
    server = uvicorn.Server(config)

    async def _serve():
        try:
            await server.serve(sockets=[sock])
        finally:
            try:
                sock.close()
            except OSError:
                pass

    try:
        asyncio.run(_serve())
    except KeyboardInterrupt:
        pass
    finally:
        cleanup_v2_service_file(instance_id, target_service_file)
        engine.close()
