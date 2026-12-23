"""Print the MCP configuration that connects an Agent app to OptiForge (Workbench Bridge or Dual-Engine Headless).

    python -B connect_agent.py                              # live workbench config (backward-compatible default)
    python -B connect_agent.py --mode bridge --engine optiland
    python -B connect_agent.py --mode headless --engine optiland
    python -B connect_agent.py --mode headless --engine both
    python -B connect_agent.py --host cursor                # one host
    python -B connect_agent.py --check                      # also check the running service

Nothing is written to any config file and no token is printed: any workbench token
stays in the service credential file, which only server.py / mcp_bridge.py reads.
"""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.runtime_bootstrap import DEFAULT_STANDALONE_ENGINE, probe_workbench_health  # noqa: E402

SERVICE_FILE = ROOT / "output" / "workbench_service" / "service.json"
NAME = "optiforge"
HOSTS = ("claude-desktop", "claude-code", "cursor", "vscode", "codex", "gemini")


def _default_server_name(mode: str, engine: str, name: str | None) -> str:
    if name:
        return name
    if mode == "headless":
        target = "zemax" if engine == "zemax" else DEFAULT_STANDALONE_ENGINE
        return f"optiforge-{target}"
    return NAME


def server_entry(url=None, python=None, *, mode: str = "workbench", engine: str = "auto", agf_dirs=None):
    py = python or sys.executable
    if mode == "bridge":
        args = ["-B", str(ROOT / "mcp_bridge.py")]
        env = {"OPTIFORGE_SERVICE_FILE": str(SERVICE_FILE)}
        if engine in {"optiland", "zemax"}:
            args.extend(["--engine", engine])
            env["OPTIFORGE_ENGINE"] = engine
        if agf_dirs:
            for d in agf_dirs:
                args.extend(["--agf-dir", str(d)])
        return {"command": py, "args": args, "env": env}
    if mode == "headless":
        target_engine = "zemax" if engine == "zemax" else DEFAULT_STANDALONE_ENGINE
        args = ["-B", str(ROOT / "server.py"), "--engine", target_engine]
        env = {"OPTIFORGE_ENGINE": target_engine}
        if agf_dirs:
            for d in agf_dirs:
                args.extend(["--agf-dir", str(d)])
            env["OPTIFORGE_AGF_DIRS"] = ";".join(str(d) for d in agf_dirs) if sys.platform == "win32" else ":".join(str(d) for d in agf_dirs)
        return {"command": py, "args": args, "env": env}
    # mode == "workbench" (default backward-compatible output)
    resolved_url = url or service_url()
    env = {"OPTIFORGE_SERVICE_URL": resolved_url, "OPTIFORGE_SERVICE_FILE": str(SERVICE_FILE)}
    if engine in {"optiland", "zemax"}:
        env["OPTIFORGE_ENGINE"] = engine
    return {"command": py, "args": ["-B", str(ROOT / "server.py")], "env": env}


def _toml_string(value):
    return json.dumps(value, ensure_ascii=False)


def _format_host_entries(host: str, entries: dict[str, dict]):
    if host in {"claude-desktop", "cursor", "gemini"}:
        where = {
            "claude-desktop": r"%APPDATA%\Claude\claude_desktop_config.json（macOS: ~/Library/Application Support/Claude/）",
            "cursor": "~/.cursor/mcp.json（全局）或 <工作区>/.cursor/mcp.json",
            "gemini": "~/.gemini/settings.json（或 <工作区>/.gemini/settings.json）",
        }[host]
        return where, json.dumps({"mcpServers": entries}, ensure_ascii=False, indent=2)
    if host == "vscode":
        vscode_servers = {srv: {"type": "stdio", **cfg} for srv, cfg in entries.items()}
        return "<工作区>/.vscode/mcp.json（或用户配置 MCP: Open User Configuration）", json.dumps(
            {"servers": vscode_servers}, ensure_ascii=False, indent=2
        )
    if host == "claude-code":
        cmds = []
        for srv, entry in entries.items():
            env = " ".join(f'--env {key}="{value}"' for key, value in entry["env"].items())
            args = " ".join(f'"{arg}"' for arg in entry["args"])
            cmds.append(f'claude mcp add {srv} --scope user {env} -- "{entry["command"]}" {args}')
        return "终端执行（--scope user 对所有项目生效）", "\n".join(cmds)
    if host == "codex":
        blocks = []
        for srv, entry in entries.items():
            lines = [
                f"[mcp_servers.{srv}]",
                f"command = {_toml_string(entry['command'])}",
                f"args = [{', '.join(_toml_string(arg) for arg in entry['args'])}]",
                "",
                f"[mcp_servers.{srv}.env]",
            ]
            lines += [f"{key} = {_toml_string(value)}" for key, value in entry["env"].items()]
            blocks.append("\n".join(lines))
        return "~/.codex/config.toml", "\n\n".join(blocks)
    raise ValueError(f"unknown host {host}")


def render(
    host,
    url=None,
    python=None,
    *,
    mode: str = "workbench",
    engine: str = "auto",
    name: str | None = None,
    agf_dirs=None,
    python_optiland=None,
    python_zemax=None,
):
    """Return (where, text) for one host. Pure; used by tests."""
    if engine == "both":
        entries = {
            "optiforge-optiland": server_entry(
                url,
                python_optiland or python,
                mode="headless",
                engine="optiland",
                agf_dirs=agf_dirs,
            ),
            "optiforge-zemax": server_entry(
                url,
                python_zemax or python,
                mode="headless",
                engine="zemax",
            ),
        }
        return _format_host_entries(host, entries)
    srv_name = _default_server_name(mode, engine, name)
    entry = server_entry(url, python, mode=mode, engine=engine, agf_dirs=agf_dirs)
    return _format_host_entries(host, {srv_name: entry})


def service_url():
    """URL of the running service from its credential file, else the default port."""
    try:
        return json.loads(SERVICE_FILE.read_text(encoding="utf-8"))["url"]
    except (OSError, ValueError, KeyError):
        return "http://127.0.0.1:8765"


def check(url):
    lines = [f"凭据文件：{'存在' if SERVICE_FILE.is_file() else '缺失（先启动 OptiForge Studio.exe 或运行 python optiforge.py）'}"]
    health = probe_workbench_health(url, timeout=3.0)
    if health is not None:
        eng = health.get("engine") or "unknown"
        lines.append(f"工作台服务：在线（{url}，引擎 {eng}，schema {health.get('schema_version')}）")
    else:
        lines.append(f"工作台服务：未连接（{url}）。Agent 可以先配置；用到工作台时再启动服务，或使用 --mode headless。")
    return lines


def main():
    parser = argparse.ArgumentParser(description="打印连接 OptiForge 工作台或独立双引擎的 Agent MCP 配置")
    parser.add_argument("--host", choices=HOSTS + ("all",), default="all")
    parser.add_argument("--mode", choices=("workbench", "bridge", "headless"), default="workbench",
                        help="workbench=直连指定服务 URL；bridge=自动桥接已打开桌面；headless=无界面独立引擎")
    parser.add_argument("--engine", choices=("auto", "optiland", "zemax", "both"), default="auto",
                        help="引擎选择：auto/optiland/zemax，或 both 同时打印 optiforge-optiland 与 optiforge-zemax")
    parser.add_argument("--name", help="覆盖生成的 MCP 服务名")
    parser.add_argument("--url", help="工作台服务地址（默认读取凭据文件，否则 http://127.0.0.1:8765）")
    parser.add_argument("--python", help="启动 server.py / mcp_bridge.py 的 Python（默认当前解释器）")
    parser.add_argument("--python-optiland", help="--engine both 时指定 Optiland 环境的 Python 路径")
    parser.add_argument("--python-zemax", help="--engine both 时指定 Zemax 环境的 Python 路径")
    parser.add_argument("--agf-dir", action="append", default=None, help="Optiland 附加 .agf 玻璃库目录")
    parser.add_argument("--check", action="store_true", help="同时检查凭据文件与服务是否在线")
    args = parser.parse_args()
    url = args.url or service_url()
    for host in HOSTS if args.host == "all" else (args.host,):
        where, text = render(
            host,
            url,
            args.python,
            mode=args.mode,
            engine=args.engine,
            name=args.name,
            agf_dirs=args.agf_dir,
            python_optiland=args.python_optiland,
            python_zemax=args.python_zemax,
        )
        print(f"## {host}\n位置：{where}\n{text}\n")
    print("连接后可通过 zemax_system_info 查看 `engine` 字段（'optiland' 或 'zemax'）；"
          "桌面联动模式另有 optiforge_workbench_status / optiforge_workbench_view。")
    if args.check:
        print("\n".join(check(url)))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
