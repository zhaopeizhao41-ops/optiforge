"""MCP stdio entry that also joins the local workbench when one is running.

The Agent app starts this file instead of server.py. If the workbench left a
credential file in ``output/workbench_service/service.json`` (written by
workbench_v2.py / start-desktop.ps1), its loopback URL is exported as
OPTIFORGE_SERVICE_URL / OPTIFORGE_SERVICE_FILE before server.py imports, so
every tool runs against the same engine the browser shows. Without a credential
file the process runs standalone (defaulting to the built-in Optiland engine, or
``--engine zemax`` / ``OPTIFORGE_ENGINE=zemax``).

This only *reads* the credential file. It prints no token and never starts,
stops or reconfigures a service.
"""
import json
import os
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.runtime_bootstrap import (  # noqa: E402
    DEFAULT_STANDALONE_ENGINE,
    apply_cli_engine_args as _apply_cli_engine_args,
    ensure_mcp_runtime_paths,
    probe_workbench_health,
)

SERVICE_FILE = ROOT / "output" / "workbench_service" / "service.json"
HEALTH_TIMEOUT_S = 2.0


def _ensure_mcp_runtime_paths() -> None:
    ensure_mcp_runtime_paths(ROOT)


_ensure_mcp_runtime_paths()


def _probe_health(url: str) -> dict | None:
    return probe_workbench_health(url, timeout=HEALTH_TIMEOUT_S)


def _alive(url: str) -> bool:
    """True when the credential's service answers /api/health as the workbench."""
    return _probe_health(url) is not None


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
    fallback_engine = (os.environ.get("OPTIFORGE_ENGINE") or DEFAULT_STANDALONE_ENGINE).strip().lower() or DEFAULT_STANDALONE_ENGINE
    if not connected:
        os.environ.setdefault("OPTIFORGE_ENGINE", fallback_engine)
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
    print(f"[optiforge] workbench bridge: {mode_desc} ({reason})", file=sys.stderr, flush=True)
    runpy.run_path(str(ROOT / "server.py"), run_name="__main__")


if __name__ == "__main__":
    main()
