"""Opt-in stdio MCP forwarding to the single local engine service."""
import atexit
from functools import wraps
import inspect
import json
import math
import os
import threading
from pathlib import Path
import urllib.error
import urllib.parse
import urllib.request

from core.workbench_effects import TOOL_EFFECTS, ToolEffect
from core.workbench_state import CONTEXT_KEYS, PROTOCOL_VERSION

SERVICE_FILE = Path(__file__).resolve().parents[1] / "output" / "workbench_service" / "service.json"
HANDSHAKE_TIMEOUT_S = 10.0
DEFAULT_TOOL_TIMEOUT_S = 300.0
LONG_TOOL_TIMEOUT_S = 1200.0
LONG_TIMEOUT_TOOLS = frozenset({
    "zemax_run_optimization",
    "zemax_run_hammer",
    "zemax_run_analysis_suite",
    "zemax_run_tolerance_analysis",
    "zemax_export_cad",
    "zemax_export_solidworks_assembly",
    "zemax_export_optical_drawing",
    "zemax_new_file",
    "zemax_load_file",
    "zemax_load_template",
    "zemax_apply_prescription",
})


def loopback_connect_url(url: str) -> str:
    """Prefer numeric 127.0.0.1 for outbound loopback sockets to avoid Windows ::1 stalls."""
    if isinstance(url, str) and url.startswith("http://localhost:"):
        return "http://127.0.0.1:" + url[len("http://localhost:"):]
    return url


def encode_tool_arguments(value):
    """Encode optical infinity in strict JSON without hiding invalid NaN input.

    Numeric strings keep their original meaning; the receiving tool alone decides
    which parameters may represent infinity and performs its normal validation.
    """
    if isinstance(value, float):
        if math.isnan(value):
            raise ValueError("NaN is not a valid tool argument")
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
    if isinstance(value, dict):
        return {key: encode_tool_arguments(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [encode_tool_arguments(item) for item in value]
    return value


class WorkbenchClient:
    def __init__(self, url, session_file=None):
        parsed = urllib.parse.urlsplit(url)
        if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}
                or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in {"", "/"}):
            raise ValueError("Workbench service must use a loopback HTTP URL")
        self.url = url.rstrip("/")
        self.session_file = Path(session_file or SERVICE_FILE)
        self.lock = threading.RLock()
        self.handshake_lock = threading.Lock()
        self.context = None
        self.credential_instance = None
        self.generation = 0

    def _request(self, path, credentials, content=None, timeout=DEFAULT_TOOL_TIMEOUT_S):
        target = loopback_connect_url(self.url) + path
        request = urllib.request.Request(target, method="GET" if content is None else "POST", data=content,
            headers={"Content-Type": "application/json", "X-OptiForge-Token": credentials["token"]})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout) as response:
            return json.load(response)

    def _adopt(self, context, generation):
        with self.lock:
            if (not isinstance(context, dict) or generation != self.generation
                    or context.get("service_instance_id") != self.credential_instance):
                return
            if (self.context is None or self.context["service_instance_id"] != context["service_instance_id"]
                    or context["state_version"] >= self.context["state_version"]):
                self.context = {key: context[key] for key in CONTEXT_KEYS}

    def call(self, name, arguments):
        try:
            if not isinstance(name, str) or not isinstance(arguments, dict):
                raise ValueError("Tool name must be a string and arguments must be an object")
            encoded = encode_tool_arguments(arguments)
            # Validate before credential/network access (including recursive NaN).
            json.dumps(encoded, allow_nan=False)
        except (TypeError, ValueError, OverflowError, RecursionError) as error:
            return {"status": "error", "code": "INVALID_TOOL_ARGUMENTS",
                    "message": f"工具请求参数无法编码：{error}"}
        try:
            credentials = json.loads(self.session_file.read_text(encoding="utf-8"))
            if credentials["url"] != self.url:
                raise ValueError("Workbench address does not match the running service")
            if credentials.get("protocol_version") != PROTOCOL_VERSION or not credentials.get("service_instance_id"):
                return {"status": "error", "code": "WORKBENCH_PROTOCOL_INCOMPATIBLE", "message": "请更新并重启工程服务与 MCP 桥接器（协议 v2）。"}
            with self.lock:
                if self.credential_instance != credentials["service_instance_id"]:
                    self.credential_instance = credentials["service_instance_id"]
                    self.generation += 1
                generation = self.generation
            with self.handshake_lock:
                if self.context is None:
                    state = self._request("/api/state", credentials, timeout=HANDSHAKE_TIMEOUT_S)
                    if state.get("protocol_version") != PROTOCOL_VERSION:
                        return {"status": "error", "code": "WORKBENCH_PROTOCOL_INCOMPATIBLE", "message": "工程状态协议不兼容。"}
                    self._adopt(state, generation)
            with self.lock:
                expected = self.context.copy() if self.context else None
            content = json.dumps({"protocol_version": PROTOCOL_VERSION, "name": name, "arguments": encoded,
                                  "expected_context": expected}, allow_nan=False).encode("utf-8")
            timeout = LONG_TOOL_TIMEOUT_S if name in LONG_TIMEOUT_TOOLS else DEFAULT_TOOL_TIMEOUT_S
            envelope = self._request("/api/tool", credentials, content, timeout=timeout)
            if envelope.get("protocol_version") != PROTOCOL_VERSION or "result" not in envelope:
                return {"status": "error", "code": "WORKBENCH_PROTOCOL_INCOMPATIBLE", "message": "工具响应协议不兼容。"}
            result = envelope["result"]
            effect = TOOL_EFFECTS.get(name, ToolEffect())
            success = not isinstance(result, dict) or result.get("status") not in {"error", "rejected", "failed"}
            if success and (effect.protected or effect.observes_context):
                self._adopt(envelope["context"], generation)
            return result
        except urllib.error.HTTPError as error:
            if error.code == 409:
                return {"status": "error", "code": "WORKBENCH_PROTOCOL_INCOMPATIBLE", "message": "请更新工程服务与 MCP 桥接器（协议 v2）。"}
            return {"status": "error", "code": "WORKBENCH_UNAVAILABLE",
                    "message": f"本地工程服务不可用，请核对服务状态：{error}"}
        except (OSError, ValueError, KeyError, urllib.error.URLError) as error:
            return {"status": "error", "code": "WORKBENCH_UNAVAILABLE",
                    "message": f"本地工程服务不可用，请启动 OptiForge Studio（OptiForge Studio.exe 或 python optiforge.py）：{error}"}

    def wrap(self, function):
        signature = inspect.signature(function)
        @wraps(function)
        def proxy(*args, **kwargs):
            bound = signature.bind(*args, **kwargs)
            return self.call(function.__name__, bound.arguments)
        return proxy


# Tools whose results a user expects to see in the workbench.
VISIBLE_TOOLS = frozenset({
    "zemax_new_file", "zemax_load_file", "zemax_load_template", "zemax_apply_prescription",
    "zemax_run_optimization", "zemax_run_hammer", "zemax_run_analysis_suite",
    "zemax_register_design_proposal", "zemax_confirm_design_proposal",
})
STANDALONE_NOTE = ("未连接工作台：本次在独立的原生会话中执行，工作台不会显示这些结果。"
                   "启动工作台后需在 Agent 应用中重新连接本 MCP 服务才能接入；运行中不会自动切换引擎。")
OPTILAND_STANDALONE_NOTE = ("未连接工作台：本次在独立的内置光学物理引擎会话中执行，工作台不会显示这些结果。"
                            "如需实时画布联动，请先启动 OptiForge Studio（OptiForge Studio.exe 或 python optiforge.py）并重新连接 MCP。")
SUPPORTED_ENGINES = frozenset({"zemax", "optiland"})


def resolve_selected_engine() -> str:
    """Resolve the active standalone engine ('optiland' built-in default or 'zemax')."""
    raw = (os.environ.get("OPTIFORGE_ENGINE") or "optiland").strip().lower()
    if not raw:
        return "optiland"
    if raw == "builtin":
        return "optiland"
    if raw not in SUPPORTED_ENGINES:
        raise ValueError(f"Unsupported OPTIFORGE_ENGINE '{raw}'. Expected 'optiland' or 'zemax'.")
    return raw


class _OptilandStandaloneRouter:
    """Lazy, thread-safe standalone router dispatching tools.* calls to OptilandEngine."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._engine = None
        self._registry = None

    def _ensure_registry(self):
        with self._lock:
            if self._registry is not None:
                return self._registry
            from core.engines import OptilandEngine

            raw_dirs = os.environ.get("OPTIFORGE_AGF_DIRS", "")
            agf_dirs = [p for p in raw_dirs.split(os.pathsep) if p.strip()] if raw_dirs else None
            self._engine = OptilandEngine(agf_dirs=agf_dirs)
            registry, _, _, _ = self._engine.build_workbench_adapters()
            self._registry = registry
            atexit.register(self.close)
            return self._registry

    def close(self) -> None:
        with self._lock:
            if self._engine is not None:
                try:
                    self._engine.close()
                except Exception:
                    pass
                self._engine = None
            self._registry = None

    def wrap(self, function):
        signature = inspect.signature(function)
        tool_name = function.__name__

        @wraps(function)
        def routed(*args, **kwargs):
            bound = signature.bind(*args, **kwargs)
            try:
                registry = self._ensure_registry()
            except ImportError as exc:
                return {
                    "status": "error",
                    "code": "OPTILAND_UNAVAILABLE",
                    "message": (
                        f"内置光学内核加载失败，请检查当前 Python 环境的依赖（numpy/scipy/pandas/numba）：{exc}"
                    ),
                }
            target = registry.get(tool_name, function)
            with self._lock:
                return target(**bound.arguments)

        return routed


def _note_standalone(function, reason, *, engine: str = "zemax"):
    note_prefix = OPTILAND_STANDALONE_NOTE if engine == "optiland" else STANDALONE_NOTE

    @wraps(function)
    def noted(*args, **kwargs):
        result = function(*args, **kwargs)
        if isinstance(result, dict):
            result.setdefault("workbench_connection", f"{note_prefix}（{reason}）" if reason else note_prefix)
        return result

    return noted


def route_tool_aliases(namespace):
    """Keep every existing MCP handler/schema; change only its execution target."""
    url = os.environ.get("OPTIFORGE_SERVICE_URL")
    if not url:
        selected_engine = resolve_selected_engine()
        reason = os.environ.get("OPTIFORGE_STANDALONE_REASON")
        if selected_engine == "optiland":
            router = _OptilandStandaloneRouter()
            for name, function in list(namespace.items()):
                if (name.startswith("_") and callable(function)
                        and getattr(function, "__module__", "").startswith("tools.")):
                    wrapped = router.wrap(function)
                    if reason is not None and getattr(function, "__name__", "") in VISIBLE_TOOLS:
                        wrapped = _note_standalone(wrapped, reason, engine="optiland")
                    namespace[name] = wrapped
            return
        # Only the bridge sets the reason: plain server.py runs stay silent.
        if reason is None:
            return
        for name, function in list(namespace.items()):
            if (name.startswith("_") and callable(function)
                    and getattr(function, "__module__", "").startswith("tools.")
                    and getattr(function, "__name__", "") in VISIBLE_TOOLS):
                namespace[name] = _note_standalone(function, reason, engine="zemax")
        return
    client = WorkbenchClient(url, os.environ.get("OPTIFORGE_SERVICE_FILE"))
    for name, function in list(namespace.items()):
        if (name.startswith("_") and callable(function)
                and getattr(function, "__module__", "").startswith("tools.")):
            namespace[name] = client.wrap(function)
