"""Start the OptiForge Visual Workbench v2 (ASGI + WebSocket + Desktop support)."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from workbench_v2.app import run_server


def main() -> None:
    parser = argparse.ArgumentParser(description="OptiForge Visual Workbench v2 (ASGI + WebSocket)")
    parser.add_argument("--port", type=int, default=8765, help="监听端口（0 为自动分配）")
    parser.add_argument("--model", help="读取已有 .zmx/.zos（不会自动授权仿真）")
    parser.add_argument("--workflow-only", action="store_true", help="只启动需求/提案/Agent 协作，不连接原生软件")
    parser.add_argument("--demo", action="store_true", help="启动隔离 SIMULATED 四阶段演示工作台（不连接 Zemax）")
    parser.add_argument("--desktop", action="store_true", help="标记为桌面端宿主模式（启用本地路径打开能力）")
    parser.add_argument("--service-file", help="服务凭据写入路径（必须位于本工作树 output/ 下）")
    args = parser.parse_args()

    if os.environ.get("OPTIFORGE_SERVICE_URL"):
        raise SystemExit("启动工程服务时请取消 OPTIFORGE_SERVICE_URL；该变量仅供 MCP 桥接入口使用。")
    if args.workflow_only and args.model:
        parser.error("--workflow-only 不能与 --model 同用")
    if args.demo and (args.model or args.workflow_only):
        parser.error("--demo 不能与 --model 或 --workflow-only 同用")

    credential_path = None
    if args.service_file:
        candidate = Path(args.service_file).resolve()
        output_root = (ROOT / "output").resolve()
        if output_root != candidate and output_root not in candidate.parents:
            parser.error("--service-file 必须位于本工作树 output/ 目录下")
        credential_path = candidate

    if args.demo:
        from workbench_v2.demo_launcher import SimulatedDemoSession
        demo = SimulatedDemoSession()
        try:
            demo.populate()
            run_server(
                demo.engine,
                port=args.port,
                model_import=False,
                desktop_mode=args.desktop,
                demo_mode=True,
                output_root=demo.temp,
                service_file=credential_path or demo.service_file,
            )
        finally:
            demo.cleanup()
        return

    from core.workbench_engine import EngineWorker
    from tools.project_manager import get_active_project_name

    if args.workflow_only:
        import tools
        from core.workbench_effects import CONTEXT_READS, CONTEXT_WRITES, KNOWLEDGE
        engine = EngineWorker(
            {name: getattr(tools, name) for name in KNOWLEDGE | CONTEXT_WRITES | CONTEXT_READS},
            native_enabled=False,
        )
    else:
        engine = EngineWorker()

    engine.state.publish(
        metadata={"active_project": get_active_project_name(), "model_project": None, "proposal_confirmed": False},
        snapshot=None,
        validity="unavailable",
        context_valid=False,
        error=None,
    )

    def _on_ready(_url: str) -> None:
        if args.model:
            engine.submit(
                "zemax_load_file",
                {"filepath": os.path.abspath(args.model)},
                expected_context=engine.state.context(),
                source="startup",
            )

    run_server(
        engine,
        port=args.port,
        model_import=not args.workflow_only,
        desktop_mode=args.desktop,
        demo_mode=False,
        output_root=ROOT / "output",
        service_file=credential_path,
        startup_callback=_on_ready if args.model else None,
    )


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
