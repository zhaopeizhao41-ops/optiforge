"""Starlette ASGI + WebSocket host for OptiForge Visual Workbench v2."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import mimetypes
import os
from pathlib import Path
import re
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
from workbench_v2.agent_registry import AgentRegistry, restrict_file_permissions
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
SESSION_COOKIE_NAME = "optiforge_session"
MAX_JSON_BODY_BYTES = 1 * 1024 * 1024
MAX_MODEL_IMPORT_BYTES = 32 * 1024 * 1024
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; "
        "connect-src 'self' ws://127.0.0.1:* ws://localhost:*; "
        "object-src 'none'; "
        "base-uri 'none'; "
        "frame-ancestors 'none'"
    ),
}


def _json_response(payload: dict, status: int = 200) -> Response:
    body = json.dumps(
        json_safe({"protocol_version": PROTOCOL_VERSION, **payload}),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return Response(body, status_code=status, media_type="application/json; charset=utf-8", headers=SECURITY_HEADERS)


def _host_allowed(host_header: str | None, expected_port: int | None = None) -> tuple[bool, int | None]:
    if not host_header or any(ch in host_header for ch in (" ", "\t", "\r", "\n", "/", "\\", "@", "?", "#")):
        return False, None
    try:
        parsed = urllib.parse.urlsplit(f"http://{host_header}")
        port = parsed.port
    except ValueError:
        return False, None
    if (
        parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.hostname not in {"127.0.0.1", "localhost"}
    ):
        return False, None
    if expected_port is not None and port != expected_port:
        return False, None
    return True, port


def _origin_allowed(origin: str | None, host_port: int | None, *, allow_dev_origin: bool = False) -> bool:
    if not origin:
        return True
    try:
        parsed = urllib.parse.urlsplit(origin)
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in {"127.0.0.1", "localhost"}:
        return False
    allowed_ports: set[int] = set()
    if allow_dev_origin:
        allowed_ports.add(5173)
    if host_port is not None:
        allowed_ports.add(host_port)
    return port in allowed_ports


def _sec_fetch_allowed(sec_fetch_site: str | None, *, allow_dev_origin: bool = False) -> bool:
    if not sec_fetch_site:
        return True
    val = sec_fetch_site.strip().lower()
    allowed = {"same-origin", "none"}
    if allow_dev_origin:
        allowed.add("same-site")
    return val in allowed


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
        restrict_file_permissions(temporary)
        os.replace(temporary, target)
        restrict_file_permissions(target)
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
    optiland_engine=None,
    agf_dirs: list[str] | tuple[str, ...] | None = None,
    output_root: Path | str | None = None,
    token: str | None = None,
    service_url_provider=None,
    service_file: Path | str | None = None,
    ensure_credentials=None,
    registry_path: Path | str | None = None,
    model_cache_path: Path | str | None = None,
    chat_history_path: Path | str | None = None,
    allow_shell: bool = False,
    allow_dev_origin: bool = False,
    bootstrap_token: str | None = None,
    bound_port: int | None = None,
) -> Starlette:
    app_token = token or secrets.token_urlsafe(32)
    collaboration_enabled = engine.registry is None or "zemax_design_workflow" in engine.registry
    resolved_engine = (
        str(engine_backend).strip().lower()
        if engine_backend
        else ("demo" if demo_mode else ("zemax" if engine.native_enabled else "workflow_only"))
    )
    engine_state: dict[str, Any] = {
        "backend": resolved_engine,
        "optiland": optiland_engine,
        "agf_dirs": list(agf_dirs) if agf_dirs else None,
    }
    engine_switch_lock = asyncio.Lock()
    effective_allow_shell = bool(allow_shell) and not bool(demo_mode) and resolved_engine != "workflow_only"
    active_bootstrap_token = None if desktop_mode else (bootstrap_token or None)
    ui = WorkbenchUIController()
    dist_dir = Path(dist or ROOT / "frontend" / "dist").resolve()
    out_dir = Path(output_root or ROOT / "output").resolve()
    resolved_service_file = Path(service_file).resolve() if service_file is not None else SERVICE_FILE
    agent_registry = AgentRegistry(registry_path)
    resolved_cache_path = Path(model_cache_path) if model_cache_path is not None else None

    def capabilities() -> dict:
        cur_engine = engine_state["backend"]
        return {
            "model_import": model_import,
            "native_engine": engine.native_enabled,
            "engine_backend": cur_engine,
            "engine_switch": not demo_mode and cur_engine in {"optiland", "zemax"},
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
            "terminal": effective_allow_shell,
            "allow_custom_command": effective_allow_shell,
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
        allow_acp_terminal=effective_allow_shell,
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

    def _session_auth_source(headers, cookies) -> str | None:
        header_tok = headers.get("x-optiforge-token")
        if header_tok is not None and header_tok != "":
            return "header" if secrets.compare_digest(header_tok, app_token) else None
        cookie_tok = cookies.get(SESSION_COOKIE_NAME, "") if cookies else ""
        if cookie_tok and secrets.compare_digest(cookie_tok, app_token):
            return "cookie"
        return None

    def _valid_bootstrap(candidate: str | None) -> bool:
        return (
            not desktop_mode
            and bool(active_bootstrap_token)
            and isinstance(candidate, str)
            and bool(candidate)
            and secrets.compare_digest(candidate, active_bootstrap_token)
        )

    def _with_session_cookie(response: Response) -> Response:
        response.set_cookie(
            SESSION_COOKIE_NAME,
            app_token,
            httponly=True,
            samesite="strict",
            path="/",
        )
        return response

    def _guard_http(request: Request, authenticate: bool = True) -> Response | None:
        ok_host, host_port = _host_allowed(request.headers.get("host"), expected_port=bound_port)
        if not ok_host:
            return _json_response({"status": "error", "message": "Invalid local host"}, 403)
        origin = request.headers.get("origin")
        if (
            not _origin_allowed(origin, host_port, allow_dev_origin=allow_dev_origin)
            or not _sec_fetch_allowed(request.headers.get("sec-fetch-site"), allow_dev_origin=allow_dev_origin)
        ):
            return _json_response({"status": "error", "message": "Cross-origin access denied"}, 403)
        if authenticate and _session_auth_source(request.headers, request.cookies) is None:
            return _json_response({"status": "error", "code": "AUTH_REQUIRED", "message": "Local session token required"}, 403)
        return None

    async def _read_body_limited(request: Request, max_bytes: int) -> tuple[bytes | None, Response | None]:
        raw_cl = request.headers.get("content-length")
        if raw_cl is not None:
            try:
                if int(raw_cl) > max_bytes:
                    return None, _json_response({"status": "error", "code": "PAYLOAD_TOO_LARGE", "message": "请求体超过大小限制"}, 413)
            except ValueError:
                return None, _json_response({"status": "error", "message": "Invalid Content-Length header"}, 400)
        body = await request.body()
        if len(body) > max_bytes:
            return None, _json_response({"status": "error", "code": "PAYLOAD_TOO_LARGE", "message": "请求体超过大小限制"}, 413)
        return body, None

    async def _read_json_dict(
        request: Request,
        *,
        allow_empty: bool = False,
        strict_constants: bool = False,
        max_bytes: int = MAX_JSON_BODY_BYTES,
    ) -> tuple[dict | None, Response | None]:
        body, err = await _read_body_limited(request, max_bytes)
        if err:
            return None, err
        assert body is not None
        if not body:
            if allow_empty:
                return {}, None
            return None, _json_response({"status": "error", "message": "Request body cannot be empty"}, 400)
        try:
            if strict_constants:
                data = json.loads(body, parse_constant=lambda v: (_ for _ in ()).throw(ValueError(v)))
            else:
                data = json.loads(body)
        except ValueError as exc:
            return None, _json_response({"status": "error", "message": f"Invalid JSON body: {exc}"}, 400)
        if not isinstance(data, dict):
            return None, _json_response({"status": "error", "message": "Request body must be a JSON object"}, 400)
        return data, None

    async def health(request: Request):
        err = _guard_http(request, authenticate=False)
        if err:
            return err
        return _json_response({
            "status": "success",
            "service": "optiforge-workbench",
            "engine": engine_state["backend"],
            "schema_version": 1,
            "engine_v2": True,
        })

    async def session(request: Request):
        err = _guard_http(request, authenticate=False)
        if err:
            return err
        instance_id = engine.state.context()["service_instance_id"]
        auth_src = _session_auth_source(request.headers, request.cookies)
        if auth_src == "header":
            if desktop_mode:
                return _with_session_cookie(_json_response({
                    "service_instance_id": instance_id,
                    "capabilities": capabilities(),
                    "auth_mode": "desktop_ipc",
                }))
            return _with_session_cookie(_json_response({
                "token": app_token,
                "service_instance_id": instance_id,
                "capabilities": capabilities(),
                "auth_mode": "header",
            }))
        if auth_src == "cookie":
            payload = {
                "service_instance_id": instance_id,
                "capabilities": capabilities(),
                "auth_mode": "cookie",
            }
            if not desktop_mode:
                payload["token"] = app_token
            return _json_response(payload)
        if _valid_bootstrap(request.headers.get("x-optiforge-bootstrap")):
            return _with_session_cookie(_json_response({
                "token": app_token,
                "service_instance_id": instance_id,
                "capabilities": capabilities(),
                "auth_mode": "bootstrap",
            }))
        return _json_response(
            {"status": "error", "code": "AUTH_REQUIRED", "message": "Local session authentication required"},
            403,
        )

    async def post_session_bootstrap(request: Request):
        err = _guard_http(request, authenticate=False)
        if err:
            return err
        data, body_err = await _read_json_dict(request)
        if body_err:
            return body_err
        assert data is not None
        candidate = data.get("bootstrap_token")
        if not _valid_bootstrap(candidate if isinstance(candidate, str) else None):
            return _json_response(
                {"status": "error", "code": "AUTH_REQUIRED", "message": "Local session authentication required"},
                403,
            )
        return _with_session_cookie(_json_response({
            "token": app_token,
            "service_instance_id": engine.state.context()["service_instance_id"],
            "capabilities": capabilities(),
            "auth_mode": "bootstrap",
        }))

    async def get_state(request: Request):
        err = _guard_http(request)
        return err or _json_response(engine.state.read())

    async def get_engine_status(request: Request):
        err = _guard_http(request)
        if err:
            return err
        from core.zos_session import detect_zemax_installation

        cur = engine_state["backend"]
        zemax_info = await asyncio.to_thread(detect_zemax_installation)
        return _json_response({
            "status": "success",
            "engine_backend": cur,
            "can_switch": not demo_mode and cur in {"optiland", "zemax"},
            "engines": [
                {
                    "id": "optiland",
                    "available": True,
                    "active": cur == "optiland",
                },
                {
                    "id": "zemax",
                    "available": bool(zemax_info.get("available")),
                    "active": cur == "zemax",
                    "install_dir": zemax_info.get("install_dir"),
                    "reason": zemax_info.get("reason"),
                },
            ],
        })

    async def post_engine_switch(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data, body_err = await _read_json_dict(request)
        if body_err:
            return body_err
        assert data is not None
        target = str(data.get("engine") or "").strip().lower()
        preserve_model = data.get("preserve_model", True) is not False
        if target not in {"optiland", "zemax"}:
            return _json_response(
                {"status": "error", "code": "INVALID_ENGINE", "message": "engine 必须为 'optiland' 或 'zemax'"},
                400,
            )
        if demo_mode or engine_state["backend"] not in {"optiland", "zemax"}:
            return _json_response(
                {"status": "error", "code": "ENGINE_SWITCH_DISABLED", "message": "当前运行模式不支持切换光学引擎"},
                403,
            )

        async with engine_switch_lock:
            current = engine_state["backend"]
            if target == current:
                return _json_response({
                    "status": "success",
                    "engine_backend": current,
                    "switched": False,
                    "capabilities": capabilities(),
                    "state": engine.state.read(),
                })

            from core.zos_session import ZOSSession, detect_zemax_installation

            if target == "zemax":
                zemax_info = await asyncio.to_thread(detect_zemax_installation)
                if not zemax_info.get("available"):
                    return _json_response(
                        {
                            "status": "error",
                            "code": "ENGINE_UNAVAILABLE",
                            "message": "未检测到本机 Zemax OpticStudio 或 pythonnet 运行环境，无法切换到 Zemax 引擎。",
                            "detail": zemax_info.get("reason"),
                        },
                        409,
                    )

            def _perform_switch():
                import tempfile

                handoff_path: str | None = None
                handoff_is_temp = False
                model_sync_warning: str | None = None
                model_synced = False

                try:
                    # 1. Capture active model into a .zmx handoff file (best effort)
                    if preserve_model:
                        if current == "optiland":
                            old_opt = engine_state.get("optiland")
                            if old_opt is not None and getattr(old_opt, "_optic", None) is not None:
                                fd, tmp_zmx = tempfile.mkstemp(prefix="optiforge-handoff-", suffix=".zmx")
                                os.close(fd)
                                try:
                                    old_opt.save_file(tmp_zmx)
                                    handoff_path = tmp_zmx
                                    handoff_is_temp = True
                                except Exception as exc:
                                    try:
                                        os.unlink(tmp_zmx)
                                    except OSError:
                                        pass
                                    cand = getattr(old_opt, "current_filepath", None)
                                    if cand and str(cand).lower().endswith(".zmx") and os.path.isfile(cand):
                                        handoff_path = str(cand)
                                    else:
                                        model_sync_warning = f"原模型未能导出交接文件：{exc}"
                        elif current == "zemax":
                            zos = ZOSSession._instance
                            if zos is not None and zos.is_connected:
                                cand = zos.current_filepath
                                if cand and str(cand).lower().endswith(".zmx") and os.path.isfile(cand):
                                    handoff_path = str(cand)
                                elif zos.system is not None:
                                    fd, tmp_zmx = tempfile.mkstemp(prefix="optiforge-handoff-", suffix=".zmx")
                                    os.close(fd)
                                    try:
                                        zos.save_file(tmp_zmx)
                                        handoff_path = tmp_zmx
                                        handoff_is_temp = True
                                    except Exception as exc:
                                        try:
                                            os.unlink(tmp_zmx)
                                        except OSError:
                                            pass
                                        model_sync_warning = f"Zemax 模型未能导出交接文件：{exc}"

                    # 2. Swap EngineWorker adapters atomically
                    if target == "optiland":
                        from core.engines import OptilandEngine

                        zos = ZOSSession._instance
                        if zos is not None and getattr(zos, "mode", None) == "Standalone":
                            try:
                                zos.close()
                            except Exception:
                                pass
                        new_opt = OptilandEngine(agf_dirs=engine_state.get("agf_dirs"))
                        registry, metadata_fn, trace_fn, analysis_fn = new_opt.build_workbench_adapters()
                        engine.switch_adapters(
                            registry=registry,
                            metadata=metadata_fn,
                            trace=trace_fn,
                            analysis=analysis_fn,
                            native_enabled=True,
                        )
                        engine_state["optiland"] = new_opt
                        engine_state["backend"] = "optiland"
                    else:
                        old_opt = engine_state.get("optiland")
                        engine.switch_adapters(
                            registry=None,
                            metadata=None,
                            trace=None,
                            analysis=None,
                            native_enabled=True,
                        )
                        engine_state["optiland"] = None
                        engine_state["backend"] = "zemax"
                        if old_opt is not None:
                            try:
                                old_opt.close()
                            except Exception:
                                pass

                    chat_manager.set_engine_backend(target)

                    # 3. Reload preserved model into the new engine (best effort)
                    if handoff_path and os.path.isfile(handoff_path):
                        try:
                            env = engine.load_model(handoff_path, source="engine_switch")
                            res = env.get("result") if isinstance(env, dict) else None
                            if isinstance(res, dict) and res.get("status") == "success":
                                model_synced = True
                            else:
                                msg = (res or {}).get("message") if isinstance(res, dict) else "模型载入未成功"
                                model_sync_warning = f"已切换至 {target.upper()}，但未能自动同步当前模型：{msg}"
                        except Exception as exc:
                            model_sync_warning = f"已切换至 {target.upper()}，但未能自动同步当前模型：{exc}"
                finally:
                    if handoff_is_temp and handoff_path:
                        try:
                            os.unlink(handoff_path)
                        except OSError:
                            pass

                return engine.state.read(), model_synced, model_sync_warning

            new_state, model_synced, model_sync_warning = await asyncio.to_thread(_perform_switch)
            caps = capabilities()
            await hub.broadcast({
                "type": "engine_switched",
                "service_instance_id": new_state["service_instance_id"],
                "engine_backend": engine_state["backend"],
                "capabilities": caps,
                "state": new_state,
            })
            return _json_response({
                "status": "success",
                "engine_backend": engine_state["backend"],
                "switched": True,
                "model_synced": model_synced,
                **({"model_sync_warning": model_sync_warning} if model_sync_warning else {}),
                "capabilities": caps,
                "state": new_state,
            })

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
        data, body_err = await _read_json_dict(request, allow_empty=True)
        if body_err:
            return body_err
        assert data is not None
        try:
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
        content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if content_type != "application/json":
            return _json_response({"status": "error", "message": "Expected JSON tool arguments"}, 400)
        data, body_err = await _read_json_dict(request, strict_constants=True)
        if body_err:
            return body_err
        assert data is not None
        try:
            if not isinstance(data.get("name"), str) or not isinstance(data.get("arguments", {}), dict):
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
        content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if content_type != "application/json":
            return _json_response({"status": "error", "message": "Expected JSON settings"}, 400)
        data, body_err = await _read_json_dict(request, strict_constants=True)
        if body_err:
            return body_err
        assert data is not None
        try:
            if data.get("protocol_version") != PROTOCOL_VERSION:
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
        data, body_err = await _read_json_dict(request, allow_empty=True)
        if body_err:
            return body_err
        assert data is not None
        try:
            if data.get("protocol_version") != PROTOCOL_VERSION:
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
            content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
            if content_type != "application/octet-stream":
                raise ValueError("Expected optical file content")
            content, size_err = await _read_body_limited(request, MAX_MODEL_IMPORT_BYTES)
            if size_err:
                return size_err
            assert content is not None
            if not content:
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
        if not desktop_mode:
            return _json_response({"status": "error", "code": "DESKTOP_MODE_REQUIRED", "message": "仅桌面宿主模式允许直接按本地路径打开模型"}, 403)
        if not model_import:
            return _json_response({"status": "error", "code": "MODEL_IMPORT_UNAVAILABLE", "message": "只读模式下禁止加载模型"}, 403)
        data, body_err = await _read_json_dict(request)
        if body_err:
            return body_err
        assert data is not None
        try:
            if data.get("protocol_version") != PROTOCOL_VERSION:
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
        data, body_err = await _read_json_dict(request)
        if body_err:
            return body_err
        assert data is not None
        transport = str(data.get("transport") or "acp").strip().lower()
        if transport != "openai_compat" and not effective_allow_shell:
            return _json_response(
                {"status": "error", "code": "SHELL_DISABLED", "message": "Registering custom local command agents requires --allow-shell"},
                403,
            )
        try:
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
        data, body_err = await _read_json_dict(request, allow_empty=True)
        if body_err:
            return body_err
        assert data is not None
        try:
            proxy = agent_registry.set_proxy(bool(data.get("enabled", False)), data.get("url"))
        except ValueError as exc:
            return _json_response({"status": "error", "message": str(exc)}, 400)
        return _json_response({"status": "success", "proxy": proxy})

    async def post_agents_registry_privacy(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data, body_err = await _read_json_dict(request, allow_empty=True)
        if body_err:
            return body_err
        assert data is not None
        privacy = agent_registry.set_privacy(
            scan_external_cli=bool(data["scan_external_cli"]) if "scan_external_cli" in data else None
        )
        return _json_response({"status": "success", "privacy": privacy})

    async def post_agents_probe(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data, body_err = await _read_json_dict(request, allow_empty=True)
        if body_err:
            return body_err
        assert data is not None
        res = await chat_manager.probe_agent(str(data.get("agent_id") or "codex"))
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
        data, body_err = await _read_json_dict(request)
        if body_err:
            return body_err
        assert data is not None
        custom_cmd = data.get("custom_command")
        if isinstance(custom_cmd, str) and custom_cmd.strip() and not effective_allow_shell:
            return _json_response(
                {"status": "error", "code": "SHELL_DISABLED", "message": "Custom command execution requires --allow-shell"},
                403,
            )
        res = await chat_manager.send_prompt(
            str(data.get("agent_id") or "codex"),
            str(data.get("prompt") or ""),
            display_text=str(data["display_text"]) if isinstance(data.get("display_text"), str) else None,
            attach_context=bool(data.get("attach_context", True)),
            custom_command=custom_cmd,
        )
        code = 200 if res.get("status") in {"accepted", "success"} else 400
        return _json_response(res, code)

    async def post_agents_chat_permission(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data, body_err = await _read_json_dict(request)
        if body_err:
            return body_err
        assert data is not None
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
        data, body_err = await _read_json_dict(request)
        if body_err:
            return body_err
        assert data is not None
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
        data, body_err = await _read_json_dict(request, allow_empty=True)
        if body_err:
            return body_err
        assert data is not None
        res = await chat_manager.cancel(str(data.get("agent_id") or "codex"))
        return _json_response(res)

    async def post_agents_chat_reset(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data, body_err = await _read_json_dict(request, allow_empty=True)
        if body_err:
            return body_err
        assert data is not None
        res = await chat_manager.reset(str(data.get("agent_id") or "codex"))
        return _json_response(res)

    async def post_agents_chat_new(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data, body_err = await _read_json_dict(request, allow_empty=True)
        if body_err:
            return body_err
        assert data is not None
        res = await chat_manager.new_thread(str(data.get("agent_id") or "codex"))
        return _json_response(res)

    async def post_agents_chat_select(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data, body_err = await _read_json_dict(request)
        if body_err:
            return body_err
        assert data is not None
        res = await chat_manager.select_thread(
            str(data.get("agent_id") or "codex"),
            str(data.get("thread_id") or ""),
        )
        return _json_response(res, 200 if res.get("status") == "success" else 404)

    async def post_agents_chat_delete(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data, body_err = await _read_json_dict(request)
        if body_err:
            return body_err
        assert data is not None
        res = await chat_manager.delete_thread(
            str(data.get("agent_id") or "codex"),
            str(data.get("thread_id") or ""),
        )
        return _json_response(res, 200 if res.get("status") == "success" else 404)

    async def post_agents_connect(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data, body_err = await _read_json_dict(request, allow_empty=True)
        if body_err:
            return body_err
        assert data is not None
        custom_cmd = data.get("custom_command")
        if isinstance(custom_cmd, str) and custom_cmd.strip() and not effective_allow_shell:
            return _json_response(
                {"status": "error", "code": "SHELL_DISABLED", "message": "Custom command execution requires --allow-shell"},
                403,
            )
        res = await chat_manager.connect(
            str(data.get("agent_id") or "codex"),
            custom_command=custom_cmd,
            model_id=data.get("model_id"),
        )
        return _json_response(res, 200 if res.get("status") in {"success", "auth_required"} else 400)

    async def post_agents_install(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data, body_err = await _read_json_dict(request, allow_empty=True)
        if body_err:
            return body_err
        assert data is not None
        res = await chat_manager.install_agent(str(data.get("agent_id") or "codex"))
        return _json_response(res, 200 if res.get("status") == "success" else 400)

    async def post_agents_authenticate(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data, body_err = await _read_json_dict(request, allow_empty=True)
        if body_err:
            return body_err
        assert data is not None
        res = await chat_manager.authenticate(
            str(data.get("agent_id") or "codex"),
            str(data.get("method_id") or "oauth-personal"),
        )
        return _json_response(res, 200 if res.get("status") == "success" else 400)

    async def post_agents_disconnect(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data, body_err = await _read_json_dict(request, allow_empty=True)
        if body_err:
            return body_err
        assert data is not None
        res = await chat_manager.disconnect(str(data.get("agent_id") or "codex"))
        return _json_response(res)

    async def post_agents_model(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data, body_err = await _read_json_dict(request, allow_empty=True)
        if body_err:
            return body_err
        assert data is not None
        res = await chat_manager.set_model(
            str(data.get("agent_id") or "codex"),
            str(data.get("model_id") or ""),
        )
        return _json_response(res, 200 if res.get("status") == "success" else 400)

    async def post_agents_config(request: Request):
        err = _guard_http(request)
        if err:
            return err
        data, body_err = await _read_json_dict(request, allow_empty=True)
        if body_err:
            return body_err
        assert data is not None
        res = await chat_manager.set_config_option(
            str(data.get("agent_id") or "codex"),
            str(data.get("config_id") or ""),
            data.get("value"),
        )
        return _json_response(res, 200 if res.get("status") == "success" else 400)

    async def get_agents_usage(request: Request):
        err = _guard_http(request)
        if err:
            return err
        include_external = bool(agent_registry.get_privacy().get("scan_external_cli", False))
        report = await asyncio.to_thread(
            collect_usage_report,
            chat_manager.get_live_usage(),
            include_external_cli=include_external,
        )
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
            headers = dict(SECURITY_HEADERS)
            if rel_path.lower().endswith(".svg") or "svg" in mime.lower():
                safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(rel_path).name) or "file.svg"
                headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
                headers["Content-Disposition"] = f'attachment; filename="{safe_name}"'
            return Response(content, media_type=mime, headers=headers)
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

    def _ws_authorized(websocket: WebSocket) -> bool:
        ok_host, host_port = _host_allowed(websocket.headers.get("host"), expected_port=bound_port)
        origin = websocket.headers.get("origin")
        if (
            not ok_host
            or not _origin_allowed(origin, host_port, allow_dev_origin=allow_dev_origin)
            or not _sec_fetch_allowed(websocket.headers.get("sec-fetch-site"), allow_dev_origin=allow_dev_origin)
        ):
            return False
        token_param = (
            websocket.query_params.get("token")
            or websocket.headers.get("x-optiforge-token")
            or websocket.cookies.get(SESSION_COOKIE_NAME)
            or ""
        )
        return bool(token_param) and secrets.compare_digest(token_param, app_token)

    async def ws_workbench(websocket: WebSocket):
        if not _ws_authorized(websocket):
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
        if not effective_allow_shell or not _ws_authorized(websocket):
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
            opt_eng = engine_state.get("optiland")
            if opt_eng is not None:
                engine_state["optiland"] = None
                try:
                    opt_eng.close()
                except Exception:
                    pass

    routes = [
        Route("/api/health", health, methods=["GET"]),
        Route("/api/session", session, methods=["GET"]),
        Route("/api/session/bootstrap", post_session_bootstrap, methods=["POST"]),
        Route("/api/state", get_state, methods=["GET"]),
        Route("/api/engine", get_engine_status, methods=["GET"]),
        Route("/api/engine/switch", post_engine_switch, methods=["POST"]),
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
        Route("/api/agents/registry/privacy", post_agents_registry_privacy, methods=["POST"]),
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
    app.state.optiforge_bootstrap_token = active_bootstrap_token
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
    optiland_engine=None,
    agf_dirs: list[str] | tuple[str, ...] | None = None,
    output_root: Path | str | None = None,
    service_file: Path | str | None = None,
    startup_callback=None,
    allow_shell: bool = False,
    allow_dev_origin: bool = False,
    token: str | None = None,
) -> None:
    """Bind a loopback socket (supporting port=0), publish service.json, and serve with Uvicorn."""
    import socket

    resolved_token = token or os.environ.get("OPTIFORGE_SESSION_TOKEN") or secrets.token_urlsafe(32)
    bootstrap_token = None if desktop_mode else secrets.token_urlsafe(32)
    target_service_file = Path(service_file).resolve() if service_file is not None else SERVICE_FILE
    instance_id = engine.state.context()["service_instance_id"]

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", port))
    bound_port = sock.getsockname()[1]
    sock.setblocking(False)

    url = f"http://127.0.0.1:{bound_port}"
    actual_url = {"value": url, "ready": False}

    def _ensure_live_service_file() -> None:
        if actual_url["ready"]:
            ensure_v2_service_file(actual_url["value"], resolved_token, instance_id, target_service_file)

    try:
        app = create_app(
            engine,
            dist=dist,
            model_import=model_import,
            desktop_mode=desktop_mode,
            demo_mode=demo_mode,
            engine_backend=engine_backend,
            optiland_engine=optiland_engine,
            agf_dirs=agf_dirs,
            output_root=output_root,
            token=resolved_token,
            service_url_provider=lambda: actual_url["value"],
            service_file=target_service_file,
            ensure_credentials=_ensure_live_service_file,
            allow_shell=allow_shell,
            allow_dev_origin=allow_dev_origin,
            bootstrap_token=bootstrap_token,
            bound_port=bound_port,
        )
    except Exception:
        try:
            sock.close()
        except OSError:
            pass
        raise

    actual_url["ready"] = True
    write_v2_service_file(url, resolved_token, instance_id, target_service_file)

    if demo_mode and output_root is not None:
        print(f"OPTIFORGE_DEMO_DIR={Path(output_root).resolve()}", flush=True)
    print(f"OPTIFORGE_READY_URL={url}", flush=True)
    print(f"OptiForge Studio v2: {url}", flush=True)
    if bootstrap_token:
        print(f"OptiForge Studio v2 (auth): {url}/#bootstrap={bootstrap_token}", flush=True)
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
