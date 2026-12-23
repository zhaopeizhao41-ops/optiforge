"""OptiForge Studio — Primary Unified Entry Point (Visual Studio first, MCP secondary).

Usage:
    python optiforge.py                         # Launch OptiForge Studio Desktop (Built-in Optiland)
    python optiforge.py lens.zmx                # Open a model directly in OptiForge Studio Desktop
    python optiforge.py --web                   # Launch Visual Studio in browser (auto-auth URL)
    python optiforge.py --engine zemax          # Launch Studio Desktop backed by native Zemax ZOS-API
    python optiforge.py --demo                  # Launch isolated SIMULATED demo Studio
    python optiforge.py --allow-shell           # Explicitly opt into embedded terminal / custom CLI
    python optiforge.py mcp [--engine ...]      # Run headless MCP stdio server (secondary mode)
    python optiforge.py bridge [--engine ...]   # Run auto-bridging MCP stdio client
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
import threading
import webbrowser

ROOT = Path(__file__).resolve().parent


def _run_web_studio(args: argparse.Namespace) -> int:
    dist_index = ROOT / "frontend" / "dist" / "index.html"
    if not dist_index.is_file():
        print("[OptiForge] Building Visual Studio frontend...", flush=True)
        npm_cmd = "npm.cmd" if os.name == "nt" else "npm"
        res = subprocess.run([npm_cmd, "--prefix", str(ROOT / "frontend"), "run", "build"], cwd=str(ROOT))
        if res.returncode != 0:
            return res.returncode

    cmd = [sys.executable, "-B", str(ROOT / "workbench_v2.py"), "--port", str(args.port)]
    if args.demo:
        cmd.append("--demo")
    elif args.workflow_only:
        cmd.append("--workflow-only")
    else:
        cmd.extend(["--engine", args.engine])
    if args.model:
        cmd.extend(["--model", str(Path(args.model).resolve())])
    for d in args.agf_dir or []:
        cmd.extend(["--agf-dir", d])
    if args.allow_shell:
        cmd.append("--allow-shell")

    env = dict(os.environ)
    env.pop("OPTIFORGE_SERVICE_URL", None)
    proc = subprocess.Popen(
        cmd,
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    opened = False
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            print(line, end="", flush=True)
            if not opened and not args.no_open and "OptiForge Studio v2 (auth):" in line:
                url = line.split("OptiForge Studio v2 (auth):", 1)[1].strip()
                if url.startswith("http://127.0.0.1:"):
                    opened = True
                    threading.Timer(0.25, webbrowser.open, args=(url,)).start()
        return proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        try:
            return proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            return 130


def _run_desktop_studio(args: argparse.Namespace) -> int:
    if os.name == "nt":
        ps_cmd = [
            "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(ROOT / "start-desktop.ps1"),
            "-Engine", args.engine,
        ]
        if args.demo:
            ps_cmd.append("-Demo")
        if args.workflow_only:
            ps_cmd.append("-WorkflowOnly")
        if args.model:
            ps_cmd.extend(["-Model", str(Path(args.model).resolve())])
        if args.agf_dir:
            ps_cmd.extend(["-AgfDir", *args.agf_dir])
        if args.skip_build:
            ps_cmd.append("-SkipBuild")
        if args.smoke_test:
            ps_cmd.append("-SmokeTest")
        if args.allow_shell:
            ps_cmd.append("-AllowShell")
        return subprocess.call(ps_cmd, cwd=str(ROOT))

    # Non-Windows direct Electron launch
    electron = ROOT / "desktop" / "node_modules" / ".bin" / "electron"
    e_args = [str(electron), str(ROOT / "desktop"), "--", "--engine", args.engine]
    if args.demo:
        e_args.append("--demo")
    if args.workflow_only:
        e_args.append("--workflow-only")
    if args.model:
        e_args.extend(["--model", str(Path(args.model).resolve())])
    if args.allow_shell:
        e_args.append("--allow-shell")
    if args.smoke_test:
        e_args.append("--smoke-test")
    return subprocess.call(e_args, cwd=str(ROOT / "desktop"))


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] in {"mcp", "bridge"}:
        sub = raw_argv[0]
        target = ROOT / ("server.py" if sub == "mcp" else "mcp_bridge.py")
        return subprocess.call([sys.executable, "-B", str(target), *raw_argv[1:]], cwd=str(ROOT))

    parser = argparse.ArgumentParser(
        prog="optiforge",
        description="OptiForge Studio — AI-Native Optical Engineering Visual Studio (Built-in Optiland + Optional Zemax)",
    )
    parser.add_argument("model_pos", nargs="?", help="Optional .zmx/.zos/.json optical model file to open")
    parser.add_argument("--model", dest="model_opt", help="Optical model file to open on startup")
    parser.add_argument("--engine", choices=["optiland", "zemax"], default="optiland", help="Optical engine (default: built-in optiland)")
    parser.add_argument("--web", action="store_true", help="Run Visual Studio in system browser instead of Electron Desktop")
    parser.add_argument("--port", type=int, default=8765, help="Port for --web mode (default: 8765, 0=ephemeral)")
    parser.add_argument("--no-open", action="store_true", help="Do not auto-open browser tab in --web mode")
    parser.add_argument("--demo", action="store_true", help="Launch isolated SIMULATED demo Studio")
    parser.add_argument("--workflow-only", action="store_true", help="Launch collaboration workflow only")
    parser.add_argument("--agf-dir", action="append", default=None, help="Additional .agf glass catalog directory")
    parser.add_argument("--allow-shell", action="store_true", help="Explicitly opt into embedded terminal / custom CLI")
    parser.add_argument("--skip-build", action="store_true", help="Skip frontend build check if dist already exists")
    parser.add_argument("--smoke-test", action="store_true", help="Run Electron desktop headless smoke test")
    args = parser.parse_args(raw_argv)
    args.model = args.model_opt or args.model_pos

    return _run_web_studio(args) if args.web else _run_desktop_studio(args)


if __name__ == "__main__":
    raise SystemExit(main())
