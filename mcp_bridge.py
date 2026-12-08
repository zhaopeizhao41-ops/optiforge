"""MCP stdio entry that also joins the local workbench when one is running.

The Agent app starts this file instead of server.py. If the workbench left a
credential file in ``output/workbench_service/service.json`` (written by
workbench_v2.py / start-desktop.ps1), its loopback URL is exported as
OPTIFORGE_SERVICE_URL / OPTIFORGE_SERVICE_FILE before server.py imports, so
every tool runs against the same engine the browser shows. Without a credential
file the process runs exactly like server.py: an independent native session with
no workbench views (optiforge_* tools report WORKBENCH_CONFIG_MISSING).

This only *reads* the credential file. It prints no token and never starts,
stops or reconfigures a service.
"""
import importlib.util
import json
import os
from pathlib import Path
import site
import sys

ROOT = Path(__file__).resolve().parent
SERVICE_FILE = ROOT / "output" / "workbench_service" / "service.json"


def _mcp_runtime_ready() -> bool:
    for mod in ("mcp", "pydantic"):
        if importlib.util.find_spec(mod) is None:
            return False
    if os.name == "nt" and importlib.util.find_spec("pywintypes") is None:
        return False
    return True


def _ensure_mcp_runtime_paths() -> None:
    if _mcp_runtime_ready():
        return
    py_ver = f"python{sys.version_info.major}.{sys.version_info.minor}"
    candidates = [
        Path(sys.base_prefix) / "Lib" / "site-packages",
        Path(sys.base_prefix) / "lib" / py_ver / "site-packages",
        ROOT / ".venv" / "Lib" / "site-packages",
        ROOT / ".venv" / "lib" / py_ver / "site-packages",
    ]
    for cand in candidates:
        if cand.is_dir():
            site.addsitedir(str(cand))
            if _mcp_runtime_ready():
                return


_ensure_mcp_runtime_paths()


HEALTH_TIMEOUT_S = 2.0


def _probe_health(url: str) -> dict | None:
    """Return /api/health JSON dict when the service is a live OptiForge workbench, else None."""
    import urllib.request
    try:
        target = "http://127.0.0.1:" + url[len("http://localhost:"):] if url.startswith("http://localhost:") else url
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(target.rstrip("/") + "/api/health", timeout=HEALTH_TIMEOUT_S) as response:
            health = json.load(response)
    except Exception:
        return None
    if isinstance(health, dict) and health.get("service") == "optiforge-workbench":
        return health
    return None


def _alive(url: str) -> bool:
    """True when the credential's service answers /api/health as the workbench.

    A credential file outlives its service (crash, reboot, closed window). Routing
    every tool to a dead URL turns each call into WORKBENCH_UNAVAILABLE, so a
    stale file must fall back to the independent native session instead.
    """
    return _probe_health(url) is not None


def _apply_cli_engine_args(argv: list[str]) -> None:
    selected_engine = None
    agf_dirs: list[str] = []
    i = 0
    while i < len(argv):
        token = argv[i]
        if token == "--engine" and i + 1 < len(argv):
            selected_engine = argv[i + 1].strip().lower()
            i += 2
            continue
        if token.startswith("--engine="):
            selected_engine = token.split("=", 1)[1].strip().lower()
            i += 1
            continue
        if token == "--agf-dir" and i + 1 < len(argv):
            agf_dirs.append(argv[i + 1])
            i += 2
            continue
        if token.startswith("--agf-dir="):
            agf_dirs.append(token.split("=", 1)[1])
            i += 1
            continue
        i += 1
    if selected_engine is not None:
        if selected_engine not in {"zemax", "optiland"}:
            raise SystemExit(f"[optiforge] Unsupported --engine '{selected_engine}'. Expected 'zemax' or 'optiland'.")
        os.environ["OPTIFORGE_ENGINE"] = selected_engine
    if agf_dirs:
        os.environ["OPTIFORGE_AGF_DIRS"] = os.pathsep.join(agf_dirs)


def configure(probe=_alive):
    """Export the running workbench's loopback URL when its credentials are live.

    Returns (connected, reason) where reason is a short diagnostic for stderr.
    """
    if os.environ.get("OPTIFORGE_SERVICE_URL"):
        return True, "environment"
    svc_file_env = os.environ.get("OPTIFORGE_SERVICE_FILE")
    service_file = Path(svc_file_env) if svc_file_env else SERVICE_FILE
    try:
        credentials = json.loads(service_file.read_text(encoding="utf-8"))
        url = credentials["url"]
    except (OSError, ValueError, KeyError, TypeError):
        return False, "no credential file"
    if not isinstance(url, str) or not url.startswith(("http://127.0.0.1:", "http://localhost:")):
        return False, "credential URL is not loopback"
    if not probe(url):
        return False, f"credential file is stale: {url} did not answer /api/health"
    os.environ["OPTIFORGE_SERVICE_URL"] = url
    os.environ.setdefault("OPTIFORGE_SERVICE_FILE", str(service_file))
    return True, url


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    _apply_cli_engine_args(sys.argv[1:])
    # Diagnostic only: stderr is not part of the MCP stdio protocol.
    connected, reason = configure()
    fallback_engine = (os.environ.get("OPTIFORGE_ENGINE") or "zemax").strip().lower() or "zemax"
    if not connected:
        os.environ["OPTIFORGE_STANDALONE_REASON"] = reason
        mode_desc = f"standalone {fallback_engine}"
    else:
        wb_engine = None
        svc_url = os.environ.get("OPTIFORGE_SERVICE_URL")
        if svc_url:
            health = _probe_health(svc_url)
            if isinstance(health, dict):
                wb_engine = health.get("engine")
        mode_desc = f"connected (engine={wb_engine or 'workbench'})"
    print(f"[optiforge] workbench bridge: {mode_desc} ({reason})",
          file=sys.stderr, flush=True)
    sys.path.insert(0, str(ROOT))
    runpy_path = ROOT / "server.py"
    import runpy
    runpy.run_path(str(runpy_path), run_name="__main__")


if __name__ == "__main__":
    main()
