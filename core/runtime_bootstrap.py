"""Shared MCP runtime path bootstrap, CLI engine arg parsing, and workbench health probe."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import site
import sys
from typing import Any, Sequence
import urllib.request

DEFAULT_STANDALONE_ENGINE = "optiland"
SUPPORTED_ENGINES = frozenset({"zemax", "optiland"})


def mcp_runtime_ready() -> bool:
    for mod in ("mcp", "pydantic"):
        if importlib.util.find_spec(mod) is None:
            return False
    if os.name == "nt" and importlib.util.find_spec("pywintypes") is None:
        return False
    return True


def ensure_mcp_runtime_paths(root_dir: Path | str | None = None) -> None:
    if mcp_runtime_ready():
        return
    root = Path(root_dir) if root_dir is not None else Path(__file__).resolve().parents[1]
    py_ver = f"python{sys.version_info.major}.{sys.version_info.minor}"
    candidates = [
        Path(sys.base_prefix) / "Lib" / "site-packages",
        Path(sys.base_prefix) / "lib" / py_ver / "site-packages",
        root / ".venv" / "Lib" / "site-packages",
        root / ".venv" / "lib" / py_ver / "site-packages",
    ]
    for cand in candidates:
        if cand.is_dir():
            site.addsitedir(str(cand))
            if mcp_runtime_ready():
                return


def apply_cli_engine_args(argv: Sequence[str], *, exit_code: int = 2) -> None:
    """Parse --engine / --agf-dir CLI flags into OPTIFORGE_* environment variables."""
    selected_engine: str | None = None
    agf_dirs: list[str] = []
    i = 0
    while i < len(argv):
        token = argv[i]
        if token == "--engine":
            if i + 1 >= len(argv):
                print("[optiforge] --engine requires 'zemax' or 'optiland'", file=sys.stderr, flush=True)
                raise SystemExit(exit_code)
            selected_engine = argv[i + 1].strip().lower()
            i += 2
            continue
        if token.startswith("--engine="):
            selected_engine = token.split("=", 1)[1].strip().lower()
            i += 1
            continue
        if token == "--agf-dir":
            if i + 1 >= len(argv):
                print("[optiforge] --agf-dir requires a directory path", file=sys.stderr, flush=True)
                raise SystemExit(exit_code)
            agf_dirs.append(argv[i + 1])
            i += 2
            continue
        if token.startswith("--agf-dir="):
            agf_dirs.append(token.split("=", 1)[1])
            i += 1
            continue
        i += 1

    if selected_engine is not None:
        if selected_engine not in SUPPORTED_ENGINES:
            print(
                f"[optiforge] Unsupported --engine '{selected_engine}'. Expected 'zemax' or 'optiland'.",
                file=sys.stderr,
                flush=True,
            )
            raise SystemExit(exit_code)
        os.environ["OPTIFORGE_ENGINE"] = selected_engine
    if agf_dirs:
        os.environ["OPTIFORGE_AGF_DIRS"] = os.pathsep.join(agf_dirs)


def probe_workbench_health(url: str, timeout: float = 2.0) -> dict[str, Any] | None:
    """Return /api/health JSON dict when ``url`` is a live OptiForge workbench, else None."""
    try:
        target = "http://127.0.0.1:" + url[len("http://localhost:"):] if url.startswith("http://localhost:") else url
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(target.rstrip("/") + "/api/health", timeout=timeout) as response:
            health = json.load(response)
    except Exception:
        return None
    if isinstance(health, dict) and health.get("service") == "optiforge-workbench":
        return health
    return None
