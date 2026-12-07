"""Responsiveness, dual-lane isolation, quiet workflow reads, and MCP progress tests."""
import http.client
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import anyio

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import server  # noqa: E402
from core.workbench_client import (  # noqa: E402
    DEFAULT_TOOL_TIMEOUT_S,
    HANDSHAKE_TIMEOUT_S,
    LONG_TOOL_TIMEOUT_S,
    WorkbenchClient,
    loopback_connect_url,
)
from core.workbench_service import EngineWorker, WorkbenchHTTPServer, write_service_file  # noqa: E402
from core.workbench_state import WorkbenchState  # noqa: E402
from core.zos_session import ZOSSession  # noqa: E402
from mcp import Client  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
import tools  # noqa: E402
from tools import optimization_tools, project_manager as projects  # noqa: E402


class ResponsivenessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="optiforge-resp-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.patches = [
            patch.object(projects, "OUTPUT_BASE_DIR", str(self.root)),
            patch.object(projects, "ACTIVE_PROJECT_FILE", str(self.root / ".active_project.json")),
            patch("core.zos_session.ZOSSession.get_instance",
                  side_effect=AssertionError("tests must not open OpticStudio")),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.project = "resp_proj"
        projects.set_active_project(self.project)
        self.entered = threading.Event()
        self.release = threading.Event()
        self.session = object()

        def slow_native(**_kwargs):
            with ZOSSession.operation_lock:
                self.entered.set()
                if not self.release.wait(10):
                    raise RuntimeError("slow_native timed out waiting for release")
                return {"status": "success", "message": "done"}

        registry = {
            "zemax_run_optimization": slow_native,
            "zemax_get_workbench_snapshot": lambda: {
                "status": "success",
                "schema_version": 1,
                "revision": "rev1",
                "model": {"surfaces": [], "configuration": 1},
                "layout": {},
            },
            "zemax_design_workflow": tools.zemax_design_workflow,
            "zemax_list_design_tasks": tools.zemax_list_design_tasks,
            "zemax_lookup_manual": tools.zemax_lookup_manual,
            "zemax_audit_requirements": tools.zemax_audit_requirements,
        }
        self.engine = EngineWorker(
            registry,
            metadata=lambda: {
                "active_project": self.project,
                "model_project": self.project,
                "proposal_confirmed": False,
                "session_identity": self.session,
            },
            analysis=lambda *args: {"status": "success"},
        )
        self.server = WorkbenchHTTPServer(("127.0.0.1", 0), self.engine, dist=self.root)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.credentials = self.root / "service.json"
        write_service_file(self.server, self.credentials)
        self.addCleanup(self._stop_server)

    def _stop_server(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
        self.engine.close()

    def _get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        conn.request("GET", path, headers={"X-OptiForge-Token": self.server.token})
        resp = conn.getresponse()
        body = json.loads(resp.read())
        conn.close()
        return resp.status, body

    def _post_tool(self, name, arguments):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        conn.request(
            "POST",
            "/api/tool",
            json.dumps({"protocol_version": 2, "name": name, "arguments": arguments}),
            {"X-OptiForge-Token": self.server.token, "Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        body = json.loads(resp.read())
        conn.close()
        return resp.status, body

    def test_fast_lane_and_workflow_tools_do_not_block_behind_native_lock(self):
        self.engine.call("zemax_get_workbench_snapshot")
        _, future = self.engine.submit(
            "zemax_run_optimization",
            {},
            expected_context=self.engine.state.context(),
            source="mcp",
        )
        self.assertTrue(self.entered.wait(2))
        try:
            t0 = time.monotonic()
            status, wf = self._get("/api/workflow")
            self.assertEqual(status, 200)
            self.assertEqual(wf["status"], "success")
            self.assertEqual(wf["workflow_schema_version"], 1)
            self.assertEqual(wf["service_instance_id"], self.engine.state.context()["service_instance_id"])

            for name, args in (
                ("zemax_design_workflow", {"action": "view", "project_name": self.project}),
                ("zemax_list_design_tasks", {"project_name": self.project}),
                ("zemax_lookup_manual", {"query": "EFFL"}),
                ("zemax_audit_requirements", {"system_type": "imaging_lens", "specs": {"efl_mm": 50}}),
            ):
                code, envelope = self._post_tool(name, args)
                self.assertEqual(code, 200)
                self.assertIn(envelope["result"]["status"], {"success", "READY_FOR_DESIGN", "NEEDS_CLARIFICATION"})

            env = {"OPTIFORGE_SERVICE_URL": self.url, "OPTIFORGE_SERVICE_FILE": str(self.credentials)}
            with patch.dict(os.environ, env):
                waiter = json.loads(server.optiforge_workbench_wait_for_task(
                    self.engine.state.context()["service_instance_id"],
                    self.project,
                    after_seq=0,
                    timeout_ms=0,
                ))
                self.assertEqual(waiter["status"], "idle")
                view_blocks = server.optiforge_workbench_view(
                    self.engine.state.context()["service_instance_id"],
                    "stages",
                )
                self.assertEqual(json.loads(view_blocks[0])["status"], "success")
            self.assertLess(time.monotonic() - t0, 1.5)
        finally:
            self.release.set()
            future.result(3)

    def test_get_api_workflow_emits_zero_events_and_no_task_history(self):
        self.engine.call("zemax_get_workbench_snapshot")
        before = self.engine.state.read()
        for _ in range(5):
            status, body = self._get(f"/api/workflow?project_name={self.project}")
            self.assertEqual(status, 200)
            self.assertEqual(body["status"], "success")
            self.assertEqual(body["workflow_schema_version"], 1)
            self.assertEqual(body["service_instance_id"], before["service_instance_id"])
        after = self.engine.state.read()
        self.assertEqual(after["event_seq"], before["event_seq"])
        self.assertEqual(after["tasks"]["pending"], before["tasks"]["pending"])
        self.assertEqual(after["tasks"]["recent"], before["tasks"]["recent"])
        bad_status, _ = self._get("/api/workflow?unknown=1")
        self.assertEqual(bad_status, 400)


class StateAndClientContractTests(unittest.TestCase):
    def test_publish_workflow_metadata_preserves_concurrent_native_snapshot(self):
        state = WorkbenchState()
        self.addCleanup(state.close)
        native_snap = {
            "schema_version": 1,
            "model": {"surfaces": [{"index": 1, "radius": 42.0}], "configuration": 1},
        }
        state.publish(
            metadata={"active_project": "p1", "model_project": "p1", "proposal_confirmed": False},
            snapshot=native_snap,
            validity="valid",
            context_valid=True,
        )
        before_version = state.read()["state_version"]
        # Unchanged metadata should be a no-op.
        state.publish_workflow_metadata("p1", False)
        self.assertEqual(state.read()["state_version"], before_version)
        # Changed proposal_confirmed updates only metadata and retains native_snap intact.
        state.publish_workflow_metadata("p1", True)
        after = state.read()
        self.assertEqual(after["state_version"], before_version + 1)
        self.assertTrue(after["proposal_confirmed"])
        self.assertEqual(after["snapshot"]["model"]["surfaces"][0]["radius"], 42.0)
        self.assertEqual(after["snapshot"]["sync"]["state_version"], after["state_version"])

    def test_loopback_connect_url_and_bounded_client_timeouts(self):
        self.assertEqual(loopback_connect_url("http://localhost:8765"), "http://127.0.0.1:8765")
        self.assertEqual(loopback_connect_url("http://127.0.0.1:8765"), "http://127.0.0.1:8765")

        temp = tempfile.TemporaryDirectory(prefix="optiforge-client-to-")
        self.addCleanup(temp.cleanup)
        cred = Path(temp.name) / "service.json"
        cred.write_text(json.dumps({
            "url": "http://localhost:8765",
            "token": "tok",
            "protocol_version": 2,
            "service_instance_id": "inst-1",
        }), encoding="utf-8")
        client = WorkbenchClient("http://localhost:8765", cred)
        seen = []

        def fake_request(path, credentials, content=None, timeout=None):
            seen.append((path, timeout))
            if path == "/api/state":
                return {
                    "protocol_version": 2,
                    "service_instance_id": "inst-1",
                    "state_version": 1,
                    "model_id": "m1",
                    "active_project": "p1",
                    "model_project": "p1",
                }
            return {
                "protocol_version": 2,
                "context": {
                    "service_instance_id": "inst-1",
                    "state_version": 1,
                    "model_id": "m1",
                    "active_project": "p1",
                    "model_project": "p1",
                },
                "result": {"status": "success"},
            }

        with patch.object(client, "_request", side_effect=fake_request):
            client.call("zemax_lookup_manual", {"query": "EFFL"})
            client.call("zemax_run_optimization", {})
        self.assertEqual(seen[0], ("/api/state", HANDSHAKE_TIMEOUT_S))
        self.assertEqual(seen[1], ("/api/tool", DEFAULT_TOOL_TIMEOUT_S))
        self.assertEqual(seen[2], ("/api/tool", LONG_TOOL_TIMEOUT_S))
        self.assertLess(LONG_TOOL_TIMEOUT_S, 3600)


class MCPProgressTests(unittest.TestCase):
    def test_mcp_server_emits_progress_for_slow_tools_and_unwraps_errors(self):
        async def run():
            mcp_srv = server._OptiForgeMCPServer("test-progress")

            @mcp_srv.tool()
            def slow_tool() -> str:
                time.sleep(0.18)
                return "ok-slow"

            @mcp_srv.tool()
            def fast_tool() -> str:
                return "ok-fast"

            @mcp_srv.tool()
            def failing_tool() -> str:
                raise ToolError("boom")

            slow_updates = []
            fast_updates = []

            async def on_slow(progress, total, message):
                slow_updates.append((progress, total, message))

            async def on_fast(progress, total, message):
                fast_updates.append((progress, total, message))

            async with Client(mcp_srv) as client:
                with patch.object(server, "PROGRESS_INITIAL_DELAY_S", 0.04), \
                        patch.object(server, "PROGRESS_INTERVAL_S", 0.04):
                    res_slow = await client.call_tool("slow_tool", {}, progress_callback=on_slow)
                    res_fast = await client.call_tool("fast_tool", {}, progress_callback=on_fast)
                    res_fail = await client.call_tool("failing_tool", {}, progress_callback=on_fast)
            return res_slow, res_fast, res_fail, slow_updates, fast_updates

        res_slow, res_fast, res_fail, slow_updates, fast_updates = anyio.run(run)
        self.assertEqual(res_slow.content[0].text, "ok-slow")
        self.assertEqual(res_fast.content[0].text, "ok-fast")
        self.assertTrue(res_fail.is_error)
        self.assertIn("boom", res_fail.content[0].text)
        self.assertGreaterEqual(len(slow_updates), 2)
        self.assertTrue(all("slow_tool" in msg for _, _, msg in slow_updates))
        self.assertEqual(fast_updates, [])


class OptimizationDiagnosticTests(unittest.TestCase):
    def test_timed_out_optimization_skips_extra_focus_diagnostic(self):
        class FakeOp:
            def __init__(self, type_name, val, wt):
                self.Type = f"MeritOperandType.{type_name}"
                self.Value = val
                self.Weight = wt

        class FakeTool:
            def __init__(self, mf_val):
                self.Algorithm = None
                self.Cycles = None
                self.NumberOfCores = 1
                self.Variables = 1
                self.Targets = 1
                self.InitialMeritFunction = mf_val
                self.CurrentMeritFunction = mf_val
                self.IsRunning = True
                self.CanCancel = True

            def RunAndWaitWithTimeout(self, _timeout):
                pass

            def Cancel(self):
                self.IsRunning = False

            def Close(self):
                return True

        fake_mfe = SimpleNamespace(
            NumberOfOperands=1,
            CalculateMeritFunction=lambda: None,
            GetOperandAt=lambda _i: FakeOp("EFFL", 50.0, 1.0),
        )
        fake_analyses = SimpleNamespace(
            New_StandardSpot=lambda: (_ for _ in ()).throw(AssertionError("must not run focus diagnostic on timeout")),
        )
        fake_sys = SimpleNamespace(
            MFE=fake_mfe,
            Analyses=fake_analyses,
            CopySystem=lambda: SimpleNamespace(Close=lambda _s: None),
        )
        fake_zos = SimpleNamespace(
            Tools=SimpleNamespace(
                Optimization=SimpleNamespace(
                    OptimizationAlgorithm=SimpleNamespace(DampedLeastSquares="DLS", OrthogonalDescent="OD"),
                    OptimizationCycles=SimpleNamespace(
                        Fixed_1_Cycle="1", Fixed_5_Cycles="5", Fixed_10_Cycles="10", Fixed_50_Cycles="50"
                    ),
                )
            )
        )
        fake_session = SimpleNamespace(
            system=fake_sys,
            ZOSAPI=fake_zos,
            open_tool=lambda _name: FakeTool(0.5),
            _save_snapshot=lambda _snap: "recovery.zmx",
            _restore_recovery=lambda _path: None,
        )
        raw_fn = optimization_tools.zemax_run_optimization.__wrapped__.__wrapped__
        with patch.object(optimization_tools.ZOSSession, "get_instance", return_value=fake_session), \
                patch.object(optimization_tools, "_stage_reminder", side_effect=lambda r: r):
            result = raw_fn(max_rounds=2, round_timeout_seconds=0.01)
        self.assertEqual(result["status"], "partial")
        self.assertTrue(result["timed_out"])
        self.assertNotIn("focus_diagnostic", result)


if __name__ == "__main__":
    unittest.main()
