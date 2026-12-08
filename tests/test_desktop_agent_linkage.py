"""Regression tests for Desktop Workflow <-> Agent ACP/MCP handoff linkage.

Locks down the root causes discovered during live desktop handoff testing:
1. Total MCP tool schema budget in `server.py` must stay below the 60 KiB
   Antigravity CLI eager-tool budget so `zemax_register_design_proposal` and
   `zemax_apply_prescription` are never demoted to uncallable Lazy tools.
2. `_PersistentAcpSession` and `probe_acp_command` must configure a >= 4 MiB
   asyncio stream buffer limit (`ACP_STREAM_LIMIT_BYTES`) so JSON-RPC lines
   exceeding 64 KiB never fail with `Separator is found, but chunk is longer than limit`.
3. `EngineWorker` must surface `operation_id` in successful replace/modify
   tool payloads so MCP agents can report exact geometry evidence to
   `zemax_design_workflow(action="milestone_report")`.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import server
from core.workbench_effects import ToolEffect
from core.workbench_engine import EngineWorker
from workbench_v2.agent_bridge import ACP_STREAM_LIMIT_BYTES, AgentChatManager


class DesktopAgentLinkageRegressionTests(unittest.TestCase):
    def test_mcp_tool_schema_budget_keeps_all_tools_eager(self) -> None:
        tools = asyncio.run(server.app.list_tools())
        names = {t.name for t in tools}
        self.assertIn("zemax_register_design_proposal", names)
        self.assertIn("zemax_apply_prescription", names)

        total_bytes = 0
        for tool in tools:
            payload = {
                "name": tool.name,
                "description": tool.description or "",
                "parameters": getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", {}),
            }
            encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            self.assertLessEqual(
                len(encoded),
                2800,
                f"Tool schema `{tool.name}` ({len(encoded)} B) risks Lazy demotion in ACP CLI clients",
            )
            total_bytes += len(encoded)

        # Antigravity CLI demotes the largest tools to Lazy without call_mcp_tool above ~60 KiB total.
        self.assertLess(
            total_bytes,
            58500,
            f"Total MCP tool schema payload ({total_bytes} B) exceeds safe 58.5 KiB eager budget",
        )

    def test_acp_stdio_session_handles_over_64kb_jsonrpc_lines(self) -> None:
        self.assertGreaterEqual(ACP_STREAM_LIMIT_BYTES, 4 * 1024 * 1024)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mock_acp = root / "mock_large_acp.py"
            mock_acp.write_text(
                "import json, sys\n"
                "BIG = 'X' * 90000\n"
                "for line in sys.stdin:\n"
                "    msg = json.loads(line)\n"
                "    mid = msg.get('id')\n"
                "    method = msg.get('method')\n"
                "    if method == 'initialize':\n"
                "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'protocolVersion': 1}}) + '\\n')\n"
                "    elif method == 'session/new':\n"
                "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'sessionId': 's-big'}}) + '\\n')\n"
                "    elif method == 'session/prompt':\n"
                "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'update': {'sessionUpdate': 'tool_call', 'toolCallId': 'c1', 'title': 'Run workflow view', 'status': 'completed', 'rawOutput': BIG}}}) + '\\n')\n"
                "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'update': {'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': 'LARGE_LINE_OK'}}}}) + '\\n')\n"
                "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'stopReason': 'end_turn'}}) + '\\n')\n"
                "    sys.stdout.flush()\n",
                encoding="utf-8",
            )

            class _StubState:
                @staticmethod
                def read():
                    return {"active_project": "p1", "snapshot": None, "model_revision": 0}

            class _StubEngine:
                state = _StubState()

            async def _exercise() -> dict:
                events = []

                async def _capture(evt):
                    events.append(evt)

                mgr = AgentChatManager(root, _StubEngine(), root, broadcast=_capture)
                with patch.dict(os.environ, {"OPTIFORGE_ACP_TEST_CMD": json.dumps([sys.executable, str(mock_acp)])}):
                    try:
                        accepted = await mgr.send_prompt(
                            "codex",
                            "run workflow",
                            attach_context=False,
                        )
                        self.assertEqual(accepted["status"], "accepted")
                        task = mgr._active_tasks["codex"]
                        await asyncio.wait_for(task, timeout=15.0)
                        return mgr.get_state("codex")
                    finally:
                        await mgr.close()

            final_state = asyncio.run(_exercise())
            assistant_msgs = [m for m in final_state["messages"] if m["role"] == "assistant"]
            self.assertEqual(len(assistant_msgs), 1)
            self.assertEqual(assistant_msgs[0]["status"], "done", assistant_msgs[0])
            self.assertEqual(assistant_msgs[0]["content"], "LARGE_LINE_OK")

    def test_engine_worker_surfaces_operation_id_on_recorded_geometry_mutations(self) -> None:
        session_obj = object()
        state_val = {"r": 50.0}

        def mutate():
            state_val["r"] += 5.0
            return {"status": "success", "updated": state_val["r"]}

        def capture():
            return {
                "status": "success",
                "schema_version": 1,
                "observed_at": "fixture",
                "model": {
                    "project": "proj_op",
                    "configuration": 1,
                    "units": "mm",
                    "surfaces": [{"index": 1, "radius": state_val["r"]}],
                },
                "layout": {"status": "ready", "surfaces": []},
                "capabilities": {"ray_trace": False},
            }

        def metadata():
            return {
                "active_project": "proj_op",
                "model_project": "proj_op",
                "proposal_confirmed": True,
                "session_identity": session_obj,
            }

        engine = EngineWorker(
            {"zemax_apply_prescription": mutate, "zemax_get_workbench_snapshot": capture},
            effects={
                "zemax_apply_prescription": ToolEffect("modify", True),
                "zemax_get_workbench_snapshot": ToolEffect(native=True, observes_context=True),
            },
            capture=capture,
            metadata=metadata,
        )
        self.addCleanup(engine.close)
        engine.call("zemax_get_workbench_snapshot")
        envelope = engine.call_envelope(
            "zemax_apply_prescription",
            {},
            expected_context=engine.state.context(),
        )
        self.assertEqual(envelope["result"]["status"], "success")
        self.assertEqual(envelope["result"].get("operation_id"), envelope["operation_id"])

    def test_open_tolerancing_report_parser_handles_localized_zos_output(self) -> None:
        from tools.tolerance_tools import _parse_open_tolerancing_report

        zh_report = (
            "蒙特卡罗分析:\n测试数: 4\n  测试      标准        改变\n"
            "      1     0.12000000     0.02970000\n"
            "      2     0.16000000     0.06970000\n"
            "      3     0.17500000     0.08470000\n"
            "      4     0.25000000     0.15970000\n"
            "名义     0.09030000\n最佳        0.12000000    测试    1\n"
            "最差       0.25000000    测试     4\n平均数        0.17625000\n标准差    0.04700000\n"
        )
        parsed = _parse_open_tolerancing_report(zh_report, is_mtf=False)
        self.assertAlmostEqual(parsed["nominal"], 0.0903)
        self.assertAlmostEqual(parsed["best"], 0.12)
        self.assertAlmostEqual(parsed["worst"], 0.25)
        self.assertAlmostEqual(parsed["mean"], 0.17625)
        self.assertAlmostEqual(parsed["std"], 0.047)
        self.assertAlmostEqual(parsed["yield_percent"], 75.0)

    def test_mcp_bridge_runtime_paths_include_pywintypes(self) -> None:
        import importlib.util
        import mcp_bridge

        mcp_bridge._ensure_mcp_runtime_paths()
        self.assertIsNotNone(importlib.util.find_spec("mcp"))
        if os.name == "nt":
            self.assertIsNotNone(importlib.util.find_spec("pywintypes"))

    def test_build_mcp_servers_includes_utf8_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            class _StubState:
                @staticmethod
                def read():
                    return {"active_project": "p1", "snapshot": None, "model_revision": 0}

            class _StubEngine:
                state = _StubState()

            mgr = AgentChatManager(root, _StubEngine(), root)
            servers = mgr._build_mcp_servers_for_spec({"report": {"toolchains": {"python": sys.executable}}})
            self.assertEqual(len(servers), 1)
            env_map = {e["name"]: e["value"] for e in servers[0]["env"]}
            self.assertEqual(env_map.get("PYTHONIOENCODING"), "utf-8")
            self.assertEqual(env_map.get("PYTHONUTF8"), "1")


if __name__ == "__main__":
    unittest.main()
