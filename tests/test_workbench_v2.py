"""Offline regression tests for OptiForge Visual Workbench v2 (ASGI + WS + DFM + Deliverables + Agent Doctor)."""
from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import tempfile
import unittest

from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.workbench_engine import EngineWorker
from core.workbench_snapshot import build_layout, json_safe
from core.workbench_state import now
from workbench_v2.app import create_app
from workbench_v2.dfm_audit import audit_snapshot_dfm


def _make_lens_snapshot(*, r1=50.0, r2=-50.0, ct=6.0, sd=10.0, air=5.0, mat="N-BK7"):
    def row(index, radius, thickness, material="", semi=sd):
        return {
            "index": index,
            "radius": radius,
            "thickness": thickness,
            "material": material,
            "semi_diameter": semi,
            "conic": 0.0,
            "type": "Standard",
            "comment": "",
            "is_stop": index == 1,
            "radius_solve": "Fixed",
            "thickness_solve": "Fixed",
        }

    model = {
        "units": "mm",
        "lens_units": "Millimeters",
        "system_mode": "Sequential",
        "name": "Test Doublet",
        "filepath": "test_doublet.zmx",
        "project": "test_proj",
        "configuration": 1,
        "configuration_count": 1,
        "settings": {
            "aperture_type": "EPD",
            "aperture_value": 16.0,
            "field_type": "Angle",
            "ray_aiming": "Off",
        },
        "fields": [{"index": 1, "x": 0.0, "y": 0.0, "weight": 1.0}],
        "wavelengths": [{"index": 1, "wavelength_um": 0.5876, "weight": 1.0, "is_primary": True}],
        "surfaces": [
            row(0, math.inf, math.inf, "", 0.0),
            row(1, r1, ct, mat, sd),
            row(2, r2, air, "AIR", sd),
            row(3, 60.0, 5.0, "N-F2", sd),
            row(4, -80.0, 40.0, "AIR", sd),
            row(5, math.inf, 0.0, "", 5.0),
        ],
    }
    return {
        "status": "success",
        "schema_version": 1,
        "revision": "1",
        "observed_at": now(),
        "connection": {"state": "connected", "engine": "fixture"},
        "model": json_safe(model),
        "layout": build_layout(model),
        "capabilities": {"ray_trace": False, "analysis": False, "editing": False},
    }


class WorkbenchV2Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.output_root = Path(self.temp.name)
        proj_dir = self.output_root / "test_proj"
        (proj_dir / "reports").mkdir(parents=True)
        (proj_dir / "reports" / "design_proposal.md").write_text("# Test Proposal\n", encoding="utf-8")
        (proj_dir / "drawings").mkdir(parents=True)
        (proj_dir / "drawings" / "preview.png").write_bytes(b"\x89PNG\r\n\x1a\n")

        self.snap = _make_lens_snapshot()
        self.loaded_paths = []
        self.fake_session = object()

        def load_fn(filepath):
            self.loaded_paths.append(filepath)
            return {"status": "success", "message": "loaded"}

        registry = {
            "zemax_get_workbench_snapshot": lambda: self.snap,
            "zemax_load_file": load_fn,
            "zemax_surface_operations": lambda surface_index, **kw: {"status": "success"},
        }
        self.engine = EngineWorker(
            registry,
            metadata=lambda: {
                "active_project": "test_proj",
                "model_project": "test_proj",
                "proposal_confirmed": False,
                "session_identity": self.fake_session,
                "recovery_error": None,
            },
        )
        self.engine.refresh()
        # Wait for initial refresh task completion
        self.engine.refresh_future.result(timeout=5)
        self.token = "test-token-123456"
        self.app = create_app(
            self.engine,
            desktop_mode=True,
            output_root=self.output_root,
            token=self.token,
            registry_path=self.output_root / "agent-registry.json",
            model_cache_path=self.output_root / "acp-models-cache.json",
        )

    def tearDown(self):
        self.engine.close()
        self.temp.cleanup()

    def _headers(self, token=None):
        return {
            "Host": "127.0.0.1:8765",
            "X-OptiForge-Token": self.token if token is None else token,
        }

    def test_health_session_and_security_guards(self):
        with TestClient(self.app) as client:
            h = client.get("/api/health", headers={"Host": "127.0.0.1:8765"})
            self.assertEqual(h.status_code, 200)
            self.assertTrue(h.json()["engine_v2"])

            # Unauthenticated /api/session is rejected (C-1)
            unauth_s = client.get("/api/session", headers={"Host": "127.0.0.1:8765"})
            self.assertEqual(unauth_s.status_code, 403)
            self.assertEqual(unauth_s.json()["code"], "AUTH_REQUIRED")

            s = client.get("/api/session", headers=self._headers())
            self.assertEqual(s.status_code, 200)
            self.assertEqual(s.json()["auth_mode"], "desktop_ipc")
            self.assertNotIn("token", s.json())
            caps = s.json()["capabilities"]
            self.assertTrue(caps["websocket"])
            self.assertTrue(caps["dfm"])
            self.assertTrue(caps["deliverables"])
            self.assertTrue(caps["desktop_open_path"])
            self.assertFalse(caps["terminal"])
            self.assertFalse(caps["allow_custom_command"])

            # Bad token rejected
            bad_tok = client.get("/api/state", headers=self._headers("wrong"))
            self.assertEqual(bad_tok.status_code, 403)

            # Foreign origin rejected
            bad_orig = client.get("/api/state", headers={**self._headers(), "Origin": "https://evil.example"})
            self.assertEqual(bad_orig.status_code, 403)

    def test_websocket_hello_and_live_broadcast(self):
        with TestClient(self.app) as client:
            with client.websocket_connect(f"/ws/workbench?token={self.token}", headers={"Host": "127.0.0.1:8765"}) as ws:
                hello = ws.receive_json()
                self.assertEqual(hello["type"], "hello")
                self.assertEqual(hello["state"]["active_project"], "test_proj")
                self.assertEqual(hello["state"]["snapshot"]["model"]["name"], "Test Doublet")

                # Ping/Pong
                ws.send_text(json.dumps({"type": "ping"}))
                pong = ws.receive_json()
                self.assertEqual(pong["type"], "pong")

    def test_agent_doctor_lists_codex_claude_antigravity(self):
        with TestClient(self.app) as client:
            res = client.get("/api/agents/detect", headers=self._headers())
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertGreaterEqual(len(data["agents"]), 18)
            by_id = {a["id"]: a for a in data["agents"]}
            self.assertTrue({"codex", "claude", "antigravity", "gemini", "opencode", "qwen", "kimi", "copilot", "cursor", "trae"}.issubset(by_id.keys()))
            self.assertEqual(by_id["antigravity"]["name"], "Antigravity")
            self.assertNotIn("反重力", json.dumps(data, ensure_ascii=False))
            self.assertIn("mcpServers", data["mcp_bridge"]["snippet"])
            self.assertIn("mcpServers", data["mcp_bridge"]["configs"]["cursor_json"])

    def test_dfm_audit_passes_good_lens_and_catches_critical_violations(self):
        good = audit_snapshot_dfm(_make_lens_snapshot(r1=50.0, r2=-50.0, ct=6.0, sd=10.0, air=5.0), 1)
        self.assertEqual(good["status"], "success")
        self.assertEqual(good["summary"]["critical"], 0)

        # Knife-edge self-intersecting convex lens + runaway 20mm air gap
        bad_snap = _make_lens_snapshot(r1=11.0, r2=-11.0, ct=1.0, sd=10.0, air=20.0)
        bad = audit_snapshot_dfm(bad_snap, 2)
        self.assertGreater(bad["summary"]["critical"], 0)
        rules = {f["rule"] for f in bad["findings"]}
        self.assertIn("AIR_GAP_RUNAWAY", rules)
        self.assertTrue("ET_SELF_INTERSECT" in rules or "HEMISPHERE" in rules)

        with TestClient(self.app) as client:
            res = client.get("/api/dfm/check", headers=self._headers())
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()["status"], "success")

    def test_dfm_audit_concave_flatland_steepness_karow_and_nikon16x_regression(self):
        # 1. Negative meniscus with concave flat land (L4-like): S2 R=12.017, SD=9.65, MEMA=15.5
        meniscus = _make_lens_snapshot(r1=42.589, r2=12.017, ct=7.792, sd=15.5, air=5.553, mat="H-ZF4A")
        meniscus["model"]["surfaces"][1]["mech_semi_diameter"] = 15.5
        meniscus["model"]["surfaces"][2]["semi_diameter"] = 9.65
        meniscus["model"]["surfaces"][2]["mech_semi_diameter"] = 15.5
        res_meniscus = audit_snapshot_dfm(meniscus, 10)
        self.assertEqual(res_meniscus["summary"]["critical"], 0)
        self.assertIsNotNone(res_meniscus["elements"][0]["et_ca_plus_1mm"])
        self.assertGreater(res_meniscus["elements"][0]["et_ca_plus_1mm"], 9.5)
        rules_m = {f["rule"]: f["level"] for f in res_meniscus["findings"]}
        self.assertNotIn("SAG_DOMAIN", rules_m)
        self.assertEqual(rules_m.get("APPROACHING_HEMISPHERE"), "warn")

        # 2. True hyper-hemisphere (|R| < SD) must still be CRITICAL
        hyper = _make_lens_snapshot(r1=8.0, r2=-50.0, ct=10.0, sd=10.0, air=5.0)
        res_hyper = audit_snapshot_dfm(hyper, 11)
        self.assertGreater(res_hyper["summary"]["critical"], 0)
        self.assertIn("HEMISPHERE", {f["rule"] for f in res_hyper["findings"]})

        # 3. Karow sign: steep biconvex self-centers (Z > 1.5); near-concentric meniscus triggers KAROW_Z
        biconvex = _make_lens_snapshot(r1=52.662, r2=-50.891, ct=9.180, sd=19.5, air=1.8, mat="H-FK61")
        biconvex["model"]["surfaces"][1]["mech_semi_diameter"] = 19.5
        biconvex["model"]["surfaces"][2]["mech_semi_diameter"] = 19.5
        biconvex["model"]["surfaces"][3]["semi_diameter"] = 10.0
        biconvex["model"]["surfaces"][4]["semi_diameter"] = 10.0
        res_biconvex = audit_snapshot_dfm(biconvex, 12)
        self.assertEqual(res_biconvex["overall"], "pass")
        self.assertEqual(res_biconvex["elements"][0]["status"], "pass")
        self.assertGreater(res_biconvex["elements"][0]["karow_z"], 1.5)
        self.assertGreater(res_biconvex["elements"][0]["et_ca_plus_1mm"], 1.55)

        concentric = _make_lens_snapshot(r1=100.0, r2=102.0, ct=4.0, sd=10.0, air=2.0)
        res_concentric = audit_snapshot_dfm(concentric, 13)
        self.assertLess(res_concentric["elements"][0]["karow_z"], 0.56)
        self.assertIn("KAROW_Z", {f["rule"] for f in res_concentric["findings"]})

        # 4. Real nikon16x 5E5G model regression (0 CRITICAL)
        nikon_snap = {
            "model": {
                "name": "nikon16x_5e5g_optomech_assembly_test",
                "units": "mm",
                "surfaces": [
                    {"index": 0, "radius": math.inf, "thickness": math.inf, "material": "", "semi_diameter": 0.0, "mech_semi_diameter": 0.0, "conic": 0.0},
                    {"index": 1, "radius": math.inf, "thickness": 75.0, "material": "", "semi_diameter": 10.0, "mech_semi_diameter": 10.0, "conic": 0.0},
                    {"index": 2, "radius": 52.6617, "thickness": 9.1801, "material": "H-FK61", "semi_diameter": 19.5, "mech_semi_diameter": 19.5, "conic": 0.0},
                    {"index": 3, "radius": -50.8908, "thickness": 1.7993, "material": "", "semi_diameter": 19.5, "mech_semi_diameter": 19.5, "conic": 0.0},
                    {"index": 4, "radius": -41.9823, "thickness": 3.6997, "material": "H-ZF4A", "semi_diameter": 17.75, "mech_semi_diameter": 19.25, "conic": 0.0},
                    {"index": 5, "radius": -112.1227, "thickness": 0.5597, "material": "", "semi_diameter": 19.25, "mech_semi_diameter": 19.25, "conic": 0.0},
                    {"index": 6, "radius": 25.9518, "thickness": 13.9974, "material": "H-ZLAF50D", "semi_diameter": 19.0, "mech_semi_diameter": 19.0, "conic": 0.0},
                    {"index": 7, "radius": 57.8139, "thickness": 0.5448, "material": "", "semi_diameter": 14.2, "mech_semi_diameter": 19.0, "conic": 0.0},
                    {"index": 8, "radius": 42.5891, "thickness": 7.7923, "material": "H-ZF4A", "semi_diameter": 15.5, "mech_semi_diameter": 15.5, "conic": 0.0},
                    {"index": 9, "radius": 12.0167, "thickness": 5.5531, "material": "", "semi_diameter": 9.65, "mech_semi_diameter": 15.5, "conic": 0.0},
                    {"index": 10, "radius": 24.9586, "thickness": 4.1101, "material": "H-LAK53A", "semi_diameter": 11.0, "mech_semi_diameter": 11.0, "conic": 0.0},
                    {"index": 11, "radius": 228.8643, "thickness": 13.5980, "material": "", "semi_diameter": 11.0, "mech_semi_diameter": 11.0, "conic": 0.0},
                    {"index": 12, "radius": math.inf, "thickness": 0.0, "material": "", "semi_diameter": 4.35, "mech_semi_diameter": 4.35, "conic": 0.0},
                ],
            }
        }
        res_nikon = audit_snapshot_dfm(nikon_snap, 14)
        self.assertEqual(res_nikon["summary"]["critical"], 0)
        self.assertEqual(res_nikon["elements"][0]["status"], "pass")
        self.assertGreaterEqual(res_nikon["elements"][0]["et_ca_plus_1mm"], 1.55)
        self.assertGreaterEqual(res_nikon["elements"][3]["et_ca_plus_1mm"], 9.7)

    def test_deliverables_listing_and_traversal_jail(self):
        with TestClient(self.app) as client:
            res = client.get("/api/deliverables", headers=self._headers())
            self.assertEqual(res.status_code, 200)
            rels = {f["rel_path"] for f in res.json()["files"]}
            self.assertIn("reports/design_proposal.md", rels)
            self.assertIn("drawings/preview.png", rels)

            ok_file = client.get("/api/deliverables/file?path=reports/design_proposal.md", headers=self._headers())
            self.assertEqual(ok_file.status_code, 200)
            self.assertIn("# Test Proposal", ok_file.text)

            traversal = client.get("/api/deliverables/file?path=../../secret.txt", headers=self._headers())
            self.assertEqual(traversal.status_code, 403)

    def test_desktop_open_path_never_authorizes_proposal(self):
        model_file = self.output_root / "sample.zmx"
        model_file.write_text("VERS 201000\n", encoding="utf-8")
        with TestClient(self.app) as client:
            state = client.get("/api/state", headers=self._headers()).json()
            context = {k: state[k] for k in ("service_instance_id", "state_version", "model_id", "active_project", "model_project")}
            res = client.post(
                "/api/model/open-path",
                headers=self._headers(),
                json={"protocol_version": 2, "expected_context": context, "filepath": str(model_file)},
            )
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()["result"]["status"], "success")
            self.assertEqual(len(self.loaded_paths), 1)
            new_state = client.get("/api/state", headers=self._headers()).json()
            self.assertFalse(new_state["proposal_confirmed"])

    def test_demo_session_populates_without_zemax(self):
        from workbench_v2.demo_launcher import SimulatedDemoSession
        demo = SimulatedDemoSession()
        try:
            demo.populate()
            state = demo.engine.state.read()
            self.assertEqual(state["validity"], "valid")
            self.assertEqual(state["active_project"], "演示_cooke_triplet")
            self.assertGreaterEqual(state["model_revision"], 4)
            self.assertGreater(len(state["analysis_summary"]), 0)
            self.assertGreater(len(state["trace_summary"]), 0)
        finally:
            demo.engine.close()
            demo.cleanup()

    def test_build_optical_context_and_acp_chat_streaming(self):
        import os
        import time
        from workbench_v2.agent_bridge import build_optical_context

        ctx = build_optical_context(
            {"active_project": "test_proj", "model_revision": 1, "snapshot": self.snap},
            audit_snapshot_dfm(self.snap, 1),
        )
        self.assertIn("Test Doublet", ctx)
        self.assertIn("DFM 体检", ctx)

        mock_acp = self.output_root / "mock_acp.py"
        mock_acp.write_text(
            "import json, sys\n"
            "for line in sys.stdin:\n"
            "    msg = json.loads(line)\n"
            "    mid = msg.get('id')\n"
            "    method = msg.get('method')\n"
            "    if method == 'initialize':\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'protocolVersion': 1}}) + '\\n')\n"
            "    elif method == 'session/new':\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'sessionId': 'sess-1'}}) + '\\n')\n"
            "    elif method == 'session/prompt':\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'update': {'sessionUpdate': 'tool_call', 'toolCallId': 't1', 'title': 'zemax_system_info', 'status': 'completed'}}}) + '\\n')\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'update': {'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': 'Hello '}}}}) + '\\n')\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'update': {'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': 'OptiForge'}}}}) + '\\n')\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'stopReason': 'end_turn'}}) + '\\n')\n"
            "    sys.stdout.flush()\n",
            encoding="utf-8",
        )

        old_override = os.environ.get("OPTIFORGE_ACP_TEST_CMD")
        os.environ["OPTIFORGE_ACP_TEST_CMD"] = json.dumps([sys.executable, str(mock_acp)])
        try:
            with TestClient(self.app) as client:
                with client.websocket_connect(f"/ws/workbench?token={self.token}", headers={"Host": "127.0.0.1:8765"}) as ws:
                    ws.receive_json()  # hello
                    send = client.post(
                        "/api/agents/chat/send",
                        headers=self._headers(),
                        json={"agent_id": "codex", "prompt": "分析当前镜头", "attach_context": True},
                    )
                    self.assertEqual(send.status_code, 200)
                    self.assertEqual(send.json()["status"], "accepted")

                    seen_done = False
                    for _ in range(15):
                        evt = ws.receive_json()
                        if evt.get("type") == "agent_chat_event" and evt.get("event") == "done":
                            seen_done = True
                            break
                    self.assertTrue(seen_done)

                state = client.get("/api/agents/chat/state?agent_id=codex", headers=self._headers())
                self.assertEqual(state.status_code, 200)
                msgs = state.json()["messages"]
                self.assertEqual(len(msgs), 2)
                self.assertEqual(msgs[1]["content"], "Hello OptiForge")
                self.assertEqual(msgs[1]["tool_calls"][0]["title"], "zemax_system_info")

                reset = client.post("/api/agents/chat/reset", headers=self._headers(), json={"agent_id": "codex"})
                self.assertEqual(reset.status_code, 200)
                self.assertEqual(reset.json()["messages"], [])
        finally:
            if old_override is None:
                os.environ.pop("OPTIFORGE_ACP_TEST_CMD", None)
            else:
                os.environ["OPTIFORGE_ACP_TEST_CMD"] = old_override

    def test_persistent_multi_turn_acp_and_interactive_permission(self):
        import os

        mock_acp = self.output_root / "mock_acp_persist.py"
        mock_acp.write_text(
            "import json, os, sys\n"
            "pid = os.getpid()\n"
            "for line in sys.stdin:\n"
            "    msg = json.loads(line)\n"
            "    mid = msg.get('id')\n"
            "    method = msg.get('method')\n"
            "    if method == 'initialize':\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'protocolVersion': 1}}) + '\\n')\n"
            "    elif method == 'session/new':\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'sessionId': f'warm-{pid}'}}) + '\\n')\n"
            "    elif method == 'session/prompt':\n"
            "        txt = msg['params']['prompt'][0]['text']\n"
            "        if 'TURN2_PERM' in txt:\n"
            "            sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': 900, 'method': 'session/request_permission', 'params': {'toolCall': {'title': 'Edit S1 Radius', 'kind': 'edit'}, 'options': [{'optionId': 'allow_once', 'name': 'Allow Once', 'kind': 'allow_once'}]}}) + '\\n')\n"
            "            sys.stdout.flush()\n"
            "            perm_resp = json.loads(sys.stdin.readline())\n"
            "            out_kind = perm_resp['result']['outcome']['outcome']\n"
            "            sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'update': {'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': f'PID={pid} PERM={out_kind}'}}}}) + '\\n')\n"
            "        else:\n"
            "            sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'update': {'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': f'PID={pid} TURN1'}}}}) + '\\n')\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'stopReason': 'end_turn'}}) + '\\n')\n"
            "    sys.stdout.flush()\n",
            encoding="utf-8",
        )
        old_override = os.environ.get("OPTIFORGE_ACP_TEST_CMD")
        os.environ["OPTIFORGE_ACP_TEST_CMD"] = json.dumps([sys.executable, str(mock_acp)])
        try:
            with TestClient(self.app) as client:
                with client.websocket_connect(f"/ws/workbench?token={self.token}", headers={"Host": "127.0.0.1:8765"}) as ws:
                    ws.receive_json()  # hello
                    r1 = client.post("/api/agents/chat/send", headers=self._headers(), json={"agent_id": "claude", "prompt": "TURN1", "attach_context": False})
                    self.assertEqual(r1.status_code, 200)
                    t1_text = ""
                    for _ in range(15):
                        evt = ws.receive_json()
                        if evt.get("type") == "agent_chat_event" and evt.get("event") == "done":
                            t1_text = evt["message"]["content"]
                            break
                    self.assertIn("TURN1", t1_text)

                    # Turn 2 triggers interactive permission request on the SAME warm process
                    r2 = client.post("/api/agents/chat/send", headers=self._headers(), json={"agent_id": "claude", "prompt": "TURN2_PERM", "attach_context": False})
                    self.assertEqual(r2.status_code, 200)
                    perm_req_id = None
                    for _ in range(15):
                        evt = ws.receive_json()
                        if evt.get("type") == "agent_chat_event" and evt.get("event") == "permission_request":
                            perm_req_id = evt["permission"]["request_id"]
                            break
                    self.assertIsNotNone(perm_req_id)

                    ack = client.post(
                        "/api/agents/chat/permission",
                        headers=self._headers(),
                        json={"agent_id": "claude", "request_id": perm_req_id, "option_id": "allow_once", "cancelled": False},
                    )
                    self.assertEqual(ack.status_code, 200)

                    t2_text = ""
                    for _ in range(15):
                        evt = ws.receive_json()
                        if evt.get("type") == "agent_chat_event" and evt.get("event") == "done":
                            t2_text = evt["message"]["content"]
                            break
                    self.assertIn("PERM=selected", t2_text)
                    pid1 = t1_text.split()[0]
                    pid2 = t2_text.split()[0]
                    self.assertEqual(pid1, pid2)
        finally:
            if old_override is None:
                os.environ.pop("OPTIFORGE_ACP_TEST_CMD", None)
            else:
                os.environ["OPTIFORGE_ACP_TEST_CMD"] = old_override

    def test_agent_doctor_configs_and_terminal_websocket(self):
        shell_app = create_app(
            self.engine,
            desktop_mode=True,
            allow_shell=True,
            output_root=self.output_root,
            token=self.token,
            registry_path=self.output_root / "agent-registry.json",
            model_cache_path=self.output_root / "acp-models-cache.json",
        )
        with TestClient(shell_app) as client:
            doc = client.get("/api/agents/detect", headers=self._headers()).json()
            configs = doc["mcp_bridge"]["configs"]
            self.assertIn("[mcp_servers.optiforge]", configs["codex_toml"])
            self.assertIn("mcpServers", configs["claude_json"])
            self.assertIn("mcpServers", configs["antigravity_json"])

            # Bad token rejected cleanly on /ws/terminal
            with self.assertRaises(Exception):
                with client.websocket_connect("/ws/terminal?token=bad-token", headers={"Host": "127.0.0.1:8765"}) as bad_ws:
                    bad_ws.receive_text()

            with client.websocket_connect(f"/ws/terminal?token={self.token}", headers={"Host": "127.0.0.1:8765"}) as ws:
                ready = ws.receive_json()
                self.assertEqual(ready["type"], "ready")
                self.assertIn("OPTIFORGE_SERVICE_FILE", ready["env_injected"])
                ws.send_text(json.dumps({"type": "input", "data": "echo OPTIFORGE_M2_TERM_OK\r\n"}))
                collected = ""
                for _ in range(25):
                    msg = ws.receive_json()
                    if msg.get("type") == "output":
                        collected += msg.get("data", "")
                        if "OPTIFORGE_M2_TERM_OK" in collected:
                            break
                self.assertIn("OPTIFORGE_M2_TERM_OK", collected)

    def test_acp_connect_model_selection_usage_and_disconnect(self):
        import os

        mock_acp = self.output_root / "mock_acp_config.py"
        mock_acp.write_text(
            "import json, sys\n"
            "cur_model = 'gpt-5.2-codex'\n"
            "def cfg():\n"
            "    return [\n"
            "        {'id': 'model', 'name': 'Model', 'category': 'model', 'type': 'select', 'currentValue': cur_model,\n"
            "         'options': [{'value': 'gpt-5.2-codex', 'name': 'GPT-5.2 Codex'}, {'value': 'gpt-5.3-codex', 'name': 'GPT-5.3 Codex'}]},\n"
            "        {'id': 'mode', 'name': 'Mode', 'category': 'mode', 'type': 'select', 'currentValue': 'code',\n"
            "         'options': [{'value': 'ask', 'name': 'Ask'}, {'value': 'code', 'name': 'Code'}]},\n"
            "    ]\n"
            "for line in sys.stdin:\n"
            "    msg = json.loads(line)\n"
            "    mid = msg.get('id')\n"
            "    method = msg.get('method')\n"
            "    if method == 'initialize':\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'protocolVersion': 1, 'agentInfo': {'name': 'mock-codex', 'version': '1.0'}}}) + '\\n')\n"
            "    elif method == 'session/new':\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'sessionId': 'sess-cfg', 'configOptions': cfg()}}) + '\\n')\n"
            "    elif method == 'session/set_config_option':\n"
            "        if msg['params']['configId'] == 'model':\n"
            "            cur_model = msg['params']['value']\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'configOptions': cfg()}}) + '\\n')\n"
            "    elif method == 'session/prompt':\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'update': {'sessionUpdate': 'usage_update', 'used': 12500, 'size': 200000, 'cost': {'amount': 0.018, 'currency': 'USD'}}}}) + '\\n')\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'update': {'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': f'model={cur_model}'}}}}) + '\\n')\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'stopReason': 'end_turn', 'usage': {'inputTokens': 800, 'outputTokens': 200, 'totalTokens': 1000}}}) + '\\n')\n"
            "    sys.stdout.flush()\n",
            encoding="utf-8",
        )
        old_override = os.environ.get("OPTIFORGE_ACP_TEST_CMD")
        os.environ["OPTIFORGE_ACP_TEST_CMD"] = json.dumps([sys.executable, str(mock_acp)])
        try:
            with TestClient(self.app) as client:
                conn = client.post("/api/agents/connect", headers=self._headers(), json={"agent_id": "codex"})
                self.assertEqual(conn.status_code, 200)
                c_data = conn.json()
                self.assertTrue(c_data["session_alive"])
                self.assertEqual(c_data["current_model"], "gpt-5.2-codex")
                self.assertEqual(len(c_data["available_models"]), 2)

                upd = client.post("/api/agents/model", headers=self._headers(), json={"agent_id": "codex", "model_id": "gpt-5.3-codex"})
                self.assertEqual(upd.status_code, 200)
                self.assertEqual(upd.json()["current_model"], "gpt-5.3-codex")

                with client.websocket_connect(f"/ws/workbench?token={self.token}", headers={"Host": "127.0.0.1:8765"}) as ws:
                    ws.receive_json()
                    client.post("/api/agents/chat/send", headers=self._headers(), json={"agent_id": "codex", "prompt": "check", "attach_context": False})
                    seen_done = False
                    for _ in range(15):
                        evt = ws.receive_json()
                        if evt.get("type") == "agent_chat_event" and evt.get("event") == "done":
                            seen_done = True
                            self.assertEqual(evt["message"]["content"], "model=gpt-5.3-codex")
                            self.assertEqual(evt["session_usage"]["used"], 12500)
                            self.assertEqual(evt["session_usage"]["total_tokens"], 1000)
                            break
                    self.assertTrue(seen_done)

                usage_res = client.get("/api/agents/usage", headers=self._headers())
                self.assertEqual(usage_res.status_code, 200)
                u_json = usage_res.json()
                self.assertEqual(u_json["live_sessions"]["codex"]["total_tokens"], 1000)

                disc = client.post("/api/agents/disconnect", headers=self._headers(), json={"agent_id": "codex"})
                self.assertEqual(disc.status_code, 200)
                self.assertFalse(disc.json()["session_alive"])
        finally:
            if old_override is None:
                os.environ.pop("OPTIFORGE_ACP_TEST_CMD", None)
            else:
                os.environ["OPTIFORGE_ACP_TEST_CMD"] = old_override

    def test_usage_tracker_deduplicates_claude_and_codex_logs(self):
        from datetime import datetime, timezone
        from workbench_v2.usage_tracker import collect_usage_report

        today = datetime.now(timezone.utc).strftime("%Y-%m-%dT10:00:00Z")
        c_dir = self.output_root / "fake_claude" / "proj1"
        x_dir = self.output_root / "fake_codex" / "2026"
        c_dir.mkdir(parents=True)
        x_dir.mkdir(parents=True)

        # Two streaming snapshots sharing msg-1 (should keep larger 600, skip <synthetic>)
        c_file = c_dir / "sess1.jsonl"
        c_file.write_text(
            "\n".join([
                json.dumps({"timestamp": today, "sessionId": "c1", "message": {"id": "msg-1", "model": "claude-sonnet-4-6", "usage": {"input_tokens": 100, "output_tokens": 50, "cache_creation_input_tokens": 200, "cache_read_input_tokens": 50}}}),
                json.dumps({"timestamp": today, "sessionId": "c1", "message": {"id": "msg-1", "model": "claude-sonnet-4-6", "usage": {"input_tokens": 100, "output_tokens": 250, "cache_creation_input_tokens": 200, "cache_read_input_tokens": 50}}}),
                json.dumps({"timestamp": today, "sessionId": "c1", "message": {"id": "msg-2", "model": "<synthetic>", "usage": {"input_tokens": 999, "output_tokens": 1}}}),
            ]),
            encoding="utf-8",
        )

        # Codex session with turn_context model + duplicate response_id r1
        x_file = x_dir / "rollout.jsonl"
        x_file.write_text(
            "\n".join([
                json.dumps({"timestamp": today, "type": "turn_context", "payload": {"model": "gpt-5.3-codex"}}),
                json.dumps({"timestamp": today, "type": "token_usage_record", "payload": {"session_id": "x1", "response_id": "r1", "usage": {"input_tokens": 500, "cached_input_tokens": 200, "output_tokens": 100, "total_tokens": 600}}}),
                json.dumps({"timestamp": today, "type": "token_usage_record", "payload": {"session_id": "x1", "response_id": "r1", "usage": {"input_tokens": 500, "cached_input_tokens": 200, "output_tokens": 100, "total_tokens": 600}}}),
            ]),
            encoding="utf-8",
        )

        rep = collect_usage_report(claude_root=c_dir.parent, codex_root=x_dir.parent, include_external_cli=True)
        self.assertEqual(rep["by_provider"]["claude"]["total_tokens"], 600)
        self.assertEqual(rep["by_provider"]["codex"]["total_tokens"], 600)
        self.assertEqual(rep["by_provider"]["codex"]["input_tokens"], 300)
        self.assertEqual(rep["by_provider"]["codex"]["cache_read_tokens"], 200)
        self.assertEqual(rep["windows"]["today"]["total_tokens"], 1200)

    def test_detect_agents_never_fabricates_fake_models_and_reads_real_configs(self):
        from workbench_v2.agent_doctor import detect_agents

        empty_home = self.output_root / "empty_home"
        empty_home.mkdir()
        empty_cache = self.output_root / "empty_cache.json"
        empty_bins = self.output_root / "empty_bins"

        rep_empty = detect_agents(
            ROOT,
            home_override=empty_home,
            bin_dir_override=empty_bins,
            model_cache_path=empty_cache,
        )
        for a in rep_empty["agents"]:
            self.assertEqual(a["default_models"], [], f"Unexpected hardcoded model on {a['id']}")

        (empty_home / ".codex").mkdir()
        (empty_home / ".codex" / "config.toml").write_text('model = "gpt-6.2-sol"\n', encoding="utf-8")
        (empty_home / ".claude").mkdir()
        (empty_home / ".claude" / "settings.json").write_text('{"model": "claude-opus-5-5"}\n', encoding="utf-8")

        rep_real = detect_agents(
            ROOT,
            home_override=empty_home,
            bin_dir_override=empty_bins,
            model_cache_path=empty_cache,
        )
        by_id = {a["id"]: a for a in rep_real["agents"]}
        self.assertEqual(by_id["codex"]["configured_model"], "gpt-6.2-sol")
        self.assertEqual(by_id["codex"]["default_models"], ["gpt-6.2-sol"])
        self.assertEqual(by_id["claude"]["configured_model"], "claude-opus-5-5")
        self.assertEqual(by_id["claude"]["default_models"], ["claude-opus-5-5"])

    def test_acp_installer_sha256_and_zip_slip_guards(self):
        import hashlib
        import zipfile
        from workbench_v2.acp_installer import install_registry_agent, platform_key

        good_zip = self.output_root / "good_agent.zip"
        with zipfile.ZipFile(good_zip, "w") as zf:
            zf.writestr("my_acp_bin.exe", b"MZ-FAKE-BINARY")
        good_sha = hashlib.sha256(good_zip.read_bytes()).hexdigest()

        pkey = platform_key()
        bin_dir = self.output_root / "acp_bin"
        entry = {
            "id": "demo-acp",
            "name": "Demo ACP",
            "version": "1.0.0",
            "distribution": {"binary": {pkey: {"archive": str(good_zip), "cmd": "my_acp_bin.exe", "sha256": good_sha}}},
        }
        res = install_registry_agent("demo-acp", base_dir=bin_dir, entry=entry, allow_local=True)
        self.assertEqual(res["status"], "success")
        self.assertTrue(Path(res["executable"]).is_file())

        bad_sha_entry = {
            "id": "demo-acp",
            "version": "1.0.0",
            "distribution": {"binary": {pkey: {"archive": str(good_zip), "cmd": "my_acp_bin.exe", "sha256": "0" * 64}}},
        }
        with self.assertRaises(RuntimeError):
            install_registry_agent("demo-acp", base_dir=bin_dir, entry=bad_sha_entry, allow_local=True)

        evil_zip = self.output_root / "evil_agent.zip"
        with zipfile.ZipFile(evil_zip, "w") as zf:
            zf.writestr("../escape.txt", b"bad")
        evil_sha = hashlib.sha256(evil_zip.read_bytes()).hexdigest()
        evil_entry = {
            "id": "evil-acp",
            "version": "1.0.0",
            "distribution": {"binary": {pkey: {"archive": str(evil_zip), "cmd": "escape.txt", "sha256": evil_sha}}},
        }
        with self.assertRaises(RuntimeError):
            install_registry_agent("evil-acp", base_dir=bin_dir, entry=evil_entry, allow_local=True)

    def test_acp_authentication_required_and_interactive_auth_flow(self):
        import os

        mock_auth = self.output_root / "mock_acp_auth.py"
        mock_auth.write_text(
            "import json, sys\n"
            "authed = False\n"
            "for line in sys.stdin:\n"
            "    msg = json.loads(line)\n"
            "    mid = msg.get('id')\n"
            "    m = msg.get('method')\n"
            "    if m == 'initialize':\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'protocolVersion': 1, 'authMethods': [{'id': 'oauth-personal', 'name': 'Log in with Google'}], 'agentInfo': {'name': 'antigravity-acp', 'version': '1.5.2'}}}) + '\\n')\n"
            "    elif m == 'session/new':\n"
            "        if not authed:\n"
            "            sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32000, 'message': 'Authentication required'}}) + '\\n')\n"
            "        else:\n"
            "            sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'sessionId': 'agy-live-1', 'configOptions': [{'id': 'model', 'name': 'Model', 'category': 'model', 'type': 'select', 'currentValue': 'gemini-live-test', 'options': [{'value': 'gemini-live-test', 'name': 'Gemini Live'}]}]}}) + '\\n')\n"
            "    elif m == 'authenticate':\n"
            "        authed = (msg['params'].get('methodId') == 'oauth-personal')\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {}}) + '\\n')\n"
            "    sys.stdout.flush()\n",
            encoding="utf-8",
        )
        old_override = os.environ.get("OPTIFORGE_ACP_TEST_CMD")
        os.environ["OPTIFORGE_ACP_TEST_CMD"] = json.dumps([sys.executable, str(mock_auth)])
        try:
            with TestClient(self.app) as client:
                c1 = client.post("/api/agents/connect", headers=self._headers(), json={"agent_id": "antigravity"})
                self.assertEqual(c1.status_code, 200)
                d1 = c1.json()
                self.assertEqual(d1["status"], "auth_required")
                self.assertTrue(d1["auth_required"])
                self.assertEqual(d1["auth_methods"][0]["id"], "oauth-personal")

                auth_res = client.post(
                    "/api/agents/authenticate",
                    headers=self._headers(),
                    json={"agent_id": "antigravity", "method_id": "oauth-personal"},
                )
                self.assertEqual(auth_res.status_code, 200)
                d2 = auth_res.json()
                self.assertTrue(d2["session_alive"])
                self.assertFalse(d2["auth_required"])
                self.assertEqual(d2["current_model"], "gemini-live-test")
        finally:
            if old_override is None:
                os.environ.pop("OPTIFORGE_ACP_TEST_CMD", None)
            else:
                os.environ["OPTIFORGE_ACP_TEST_CMD"] = old_override

    def test_harness_discovery_priority_and_child_env_proxy_path(self):
        from workbench_v2.harness_discovery import (
            build_child_env,
            resolve_harness_executable,
            version_manager_bin_dirs,
        )

        fake_home = self.output_root / "fake_home"
        if sys.platform.startswith("win"):
            v20 = fake_home / "AppData" / "Roaming" / "nvm" / "v20.11.0"
            v24 = fake_home / "AppData" / "Roaming" / "nvm" / "v24.2.0"
            fname = "demo-cli.cmd"
            env_map = {
                "PATH": "",
                "APPDATA": str(fake_home / "AppData" / "Roaming"),
                "LOCALAPPDATA": str(fake_home / "AppData" / "Local"),
            }
        else:
            v20 = fake_home / ".nvm" / "versions" / "node" / "v20.11.0" / "bin"
            v24 = fake_home / ".nvm" / "versions" / "node" / "v24.2.0" / "bin"
            fname = "demo-cli"
            env_map = {"PATH": ""}

        v20.mkdir(parents=True)
        v24.mkdir(parents=True)
        (v20 / fname).write_text("echo v20\n", encoding="utf-8")
        (v24 / fname).write_text("echo v24\n", encoding="utf-8")

        vm_dirs = version_manager_bin_dirs(fake_home, env=env_map)
        self.assertGreaterEqual(len(vm_dirs), 2)
        self.assertLess(vm_dirs.index(v24), vm_dirs.index(v20))

        # 1. Finds newest SemVer version-manager binary automatically
        hit, src = resolve_harness_executable(["demo-cli"], home=fake_home, env=env_map)
        self.assertEqual(src, "version-manager")
        self.assertIn("v24.2.0", hit)

        # 2. Explicit configured invalid command never silently falls back
        miss, miss_src = resolve_harness_executable(
            ["demo-cli"],
            configured=str(self.output_root / "nonexistent_bin"),
            home=fake_home,
            env=env_map,
        )
        self.assertIsNone(miss)
        self.assertEqual(miss_src, "configured_missing")

        # 3. Child env injects HTTP/HTTPS proxy + NO_PROXY + node dir on PATH
        node_dir = self.output_root / "node_bin"
        node_dir.mkdir()
        node_exe = node_dir / ("node.exe" if sys.platform.startswith("win") else "node")
        node_exe.write_text("", encoding="utf-8")
        cenv = build_child_env(
            {"PATH": str(v24)},
            extra_env={"CUSTOM_FLAG": "1"},
            proxy_enabled=True,
            proxy_url="http://127.0.0.1:7890",
            node_path=str(node_exe),
        )
        self.assertEqual(cenv["HTTPS_PROXY"], "http://127.0.0.1:7890")
        self.assertEqual(cenv["HTTP_PROXY"], "http://127.0.0.1:7890")
        self.assertIn("127.0.0.1", cenv["NO_PROXY"])
        self.assertIn(str(node_dir.resolve()), cenv["PATH"])
        self.assertEqual(cenv["CUSTOM_FLAG"], "1")

    def test_agent_registry_crud_secret_masking_and_proxy(self):
        with TestClient(self.app) as client:
            p_res = client.post(
                "/api/agents/registry/proxy",
                headers=self._headers(),
                json={"enabled": True, "url": "http://127.0.0.1:7897"},
            )
            self.assertEqual(p_res.status_code, 200)
            self.assertTrue(p_res.json()["proxy"]["enabled"])
            self.assertEqual(p_res.json()["proxy"]["url"], "http://127.0.0.1:7897")

            add_res = client.post(
                "/api/agents/registry/agent",
                headers=self._headers(),
                json={
                    "name": "DeepSeek Secret Test",
                    "transport": "openai_compat",
                    "preset": "deepseek",
                    "base_url": "https://api.deepseek.com",
                    "api_key": "sk-super-secret-value-9988",
                    "default_model": "deepseek-chat",
                },
            )
            self.assertEqual(add_res.status_code, 200)
            added = add_res.json()["agent"]
            self.assertTrue(added["has_api_key"])
            self.assertNotIn("sk-super-secret-value-9988", json.dumps(add_res.json()))

            reg_res = client.get("/api/agents/registry", headers=self._headers())
            self.assertEqual(reg_res.status_code, 200)
            self.assertNotIn("sk-super-secret-value-9988", reg_res.text)

            doc_res = client.get("/api/agents/detect", headers=self._headers())
            self.assertEqual(doc_res.status_code, 200)
            self.assertNotIn("sk-super-secret-value-9988", doc_res.text)
            self.assertTrue(any(a["id"] == added["id"] for a in doc_res.json()["agents"]))

            del_res = client.delete(f"/api/agents/registry/agent/{added['id']}", headers=self._headers())
            self.assertEqual(del_res.status_code, 200)
            self.assertEqual(del_res.json()["deleted"], added["id"])

    def test_acp_probe_elicitation_fs_jail_and_terminal_capabilities(self):
        import os

        sample_file = ROOT / "README.md"
        if not sample_file.is_file():
            sample_file = self.output_root / "inside.txt"
            sample_file.write_text("OPTIFORGE_FS_OK\n", encoding="utf-8")

        mock_cap = self.output_root / "mock_acp_caps.py"
        mock_cap.write_text(
            "import json, sys\n"
            f"INSIDE_PATH = {str(sample_file)!r}\n"
            f"OUTSIDE_PATH = {str(Path(self.output_root).anchor or '/') + 'outside_forbidden_test_file.txt'!r}\n"
            "def rpc(mid, method, params):\n"
            "    sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'method': method, 'params': params}) + '\\n')\n"
            "    sys.stdout.flush()\n"
            "    return json.loads(sys.stdin.readline())\n"
            "for line in sys.stdin:\n"
            "    msg = json.loads(line)\n"
            "    mid = msg.get('id')\n"
            "    m = msg.get('method')\n"
            "    if m == 'initialize':\n"
            "        caps = (msg.get('params') or {}).get('clientCapabilities') or {}\n"
            "        has_all = bool((caps.get('fs') or {}).get('readTextFile') and caps.get('terminal') and caps.get('elicitation'))\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'protocolVersion': 1, 'agentInfo': {'name': 'caps-agent', 'version': '2.4.0'}, 'agentCapabilities': {'ok': has_all}}}) + '\\n')\n"
            "        sys.stdout.flush()\n"
            "    elif m == 'session/new':\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'sessionId': 'sess-caps'}}) + '\\n')\n"
            "        sys.stdout.flush()\n"
            "    elif m == 'session/prompt':\n"
            "        fs_ok = rpc(501, 'fs/read_text_file', {'path': INSIDE_PATH, 'limit': 2})\n"
            "        fs_deny = rpc(502, 'fs/read_text_file', {'path': OUTSIDE_PATH})\n"
            "        t_create = rpc(503, 'terminal/create', {'command': sys.executable, 'args': ['-c', 'print(\"TERM_CAPS_PASS\")']})\n"
            "        tid = t_create['result']['terminalId']\n"
            "        t_wait = rpc(504, 'terminal/wait_for_exit', {'terminalId': tid})\n"
            "        t_out = rpc(505, 'terminal/output', {'terminalId': tid})\n"
            "        rpc(506, 'terminal/release', {'terminalId': tid})\n"
            "        elicit = rpc(507, 'elicitation/create', {'message': 'Target EFL (mm)', 'requestedSchema': {'type': 'object', 'properties': {'efl': {'type': 'number', 'title': 'EFL'}}}})\n"
            "        efl_val = ((elicit.get('result') or {}).get('content') or {}).get('efl')\n"
            "        summary = f\"FS_OK={bool((fs_ok.get('result') or {}).get('content'))} FS_DENY={((fs_deny.get('error') or {}).get('code'))} TERM={t_out['result']['output'].strip()} RC={t_wait['result']['exitCode']} ELICIT={efl_val}\"\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'update': {'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': summary}}}}) + '\\n')\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'stopReason': 'end_turn'}}) + '\\n')\n"
            "        sys.stdout.flush()\n",
            encoding="utf-8",
        )
        shell_app = create_app(
            self.engine,
            desktop_mode=True,
            allow_shell=True,
            output_root=self.output_root,
            token=self.token,
            registry_path=self.output_root / "agent-registry.json",
            model_cache_path=self.output_root / "acp-models-cache.json",
        )
        old_override = os.environ.get("OPTIFORGE_ACP_TEST_CMD")
        os.environ["OPTIFORGE_ACP_TEST_CMD"] = json.dumps([sys.executable, str(mock_cap)])
        try:
            with TestClient(shell_app) as client:
                probe_res = client.post("/api/agents/probe", headers=self._headers(), json={"agent_id": "antigravity"})
                self.assertEqual(probe_res.status_code, 200)
                p_data = probe_res.json()["probe"]
                self.assertTrue(p_data["ok"])
                self.assertEqual(p_data["agent_version"], "2.4.0")
                self.assertTrue(p_data["capabilities"]["ok"])

                with client.websocket_connect(f"/ws/workbench?token={self.token}", headers={"Host": "127.0.0.1:8765"}) as ws:
                    ws.receive_json()
                    client.post("/api/agents/chat/send", headers=self._headers(), json={"agent_id": "antigravity", "prompt": "CAPS_TEST", "attach_context": False})
                    elicit_req_id = None
                    for _ in range(25):
                        evt = ws.receive_json()
                        if evt.get("type") == "agent_chat_event" and evt.get("event") == "elicitation_request":
                            elicit_req_id = evt["elicitation"]["request_id"]
                            break
                    self.assertIsNotNone(elicit_req_id)

                    e_ack = client.post(
                        "/api/agents/chat/elicitation",
                        headers=self._headers(),
                        json={"agent_id": "antigravity", "request_id": elicit_req_id, "action": "accept", "content": {"efl": 50}},
                    )
                    self.assertEqual(e_ack.status_code, 200)

                    final_text = ""
                    for _ in range(25):
                        evt = ws.receive_json()
                        if evt.get("type") == "agent_chat_event" and evt.get("event") == "done":
                            final_text = evt["message"]["content"]
                            break
                    self.assertIn("FS_OK=True", final_text)
                    self.assertIn("FS_DENY=-32003", final_text)
                    self.assertIn("TERM=TERM_CAPS_PASS", final_text)
                    self.assertIn("RC=0", final_text)
                    self.assertIn("ELICIT=50", final_text)
        finally:
            if old_override is None:
                os.environ.pop("OPTIFORGE_ACP_TEST_CMD", None)
            else:
                os.environ["OPTIFORGE_ACP_TEST_CMD"] = old_override

    def test_openai_compat_http_driver_live_models_streaming_and_usage(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import os
        import threading

        class _MockHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_GET(self):
                if self.path.endswith("/models"):
                    body = json.dumps({
                        "object": "list",
                        "data": [
                            {"id": "qwen2.5-coder:32b"},
                            {"id": "deepseek-r1:14b"},
                        ],
                    }).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                if self.path.endswith("/chat/completions"):
                    length = int(self.headers.get("Content-Length", "0") or 0)
                    req_body = json.loads(self.rfile.read(length).decode("utf-8"))
                    mdl = req_body.get("model", "")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    chunks = [
                        {"choices": [{"delta": {"content": "Optical "}}]},
                        {"choices": [{"delta": {"content": f"Reply({mdl})"}}]},
                        {"choices": [], "usage": {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150}},
                    ]
                    for ch in chunks:
                        self.wfile.write(f"data: {json.dumps(ch)}\n\n".encode("utf-8"))
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                    return
                self.send_response(404)
                self.end_headers()

        srv = HTTPServer(("127.0.0.1", 0), _MockHandler)
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        old_override = os.environ.pop("OPTIFORGE_ACP_TEST_CMD", None)
        try:
            with TestClient(self.app) as client:
                add = client.post(
                    "/api/agents/registry/agent",
                    headers=self._headers(),
                    json={
                        "name": "Local Ollama Mock",
                        "transport": "openai_compat",
                        "preset": "ollama",
                        "base_url": f"http://127.0.0.1:{port}/v1",
                    },
                )
                self.assertEqual(add.status_code, 200)
                aid = add.json()["agent"]["id"]

                conn = client.post("/api/agents/connect", headers=self._headers(), json={"agent_id": aid})
                self.assertEqual(conn.status_code, 200)
                cdata = conn.json()
                self.assertTrue(cdata["session_alive"])
                self.assertEqual(cdata["transport"], "openai_compat")
                self.assertEqual(cdata["current_model"], "qwen2.5-coder:32b")
                self.assertEqual([m["value"] for m in cdata["available_models"]], ["qwen2.5-coder:32b", "deepseek-r1:14b"])

                client.post("/api/agents/model", headers=self._headers(), json={"agent_id": aid, "model_id": "deepseek-r1:14b"})

                with client.websocket_connect(f"/ws/workbench?token={self.token}", headers={"Host": "127.0.0.1:8765"}) as ws:
                    ws.receive_json()
                    client.post("/api/agents/chat/send", headers=self._headers(), json={"agent_id": aid, "prompt": "Check aberration", "attach_context": False})
                    done_msg = None
                    for _ in range(25):
                        evt = ws.receive_json()
                        if evt.get("type") == "agent_chat_event" and evt.get("event") == "done":
                            done_msg = evt["message"]
                            break
                    self.assertIsNotNone(done_msg)
                    self.assertEqual(done_msg["content"], "Optical Reply(deepseek-r1:14b)")
                    self.assertEqual(done_msg["usage"]["total_tokens"], 150)

                u_res = client.get("/api/agents/usage", headers=self._headers())
                self.assertEqual(u_res.json()["live_sessions"][aid]["total_tokens"], 150)
        finally:
            srv.shutdown()
            srv.server_close()
            if old_override is not None:
                os.environ["OPTIFORGE_ACP_TEST_CMD"] = old_override

    def test_antigravity_cli_installer_sha512_and_complete_model_merge(self):
        import hashlib
        from workbench_v2.acp_installer import install_antigravity_cli
        from workbench_v2.agent_bridge import _PersistentAcpSession
        from workbench_v2.agent_doctor import merge_acp_models, parse_antigravity_models

        fake_bin = self.output_root / "agy_payload.exe"
        payload = b"MZ-FAKE-AGY-CLI-v1.5.22"
        fake_bin.write_bytes(payload)
        good_sha512 = hashlib.sha512(payload).hexdigest()

        manifest = {
            "version": "1.5.22",
            "url": str(fake_bin),
            "sha512": good_sha512,
        }
        target_dir = self.output_root / "agy_bin"
        res = install_antigravity_cli(target_dir=target_dir, manifest=manifest, allow_local=True)
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["version"], "1.5.22")
        self.assertEqual(res["args"], ["acp"])
        self.assertTrue(Path(res["executable"]).is_file())

        bad_manifest = {
            "version": "1.5.22",
            "url": str(fake_bin),
            "sha512": "0" * 128,
        }
        with self.assertRaises(RuntimeError):
            install_antigravity_cli(target_dir=target_dir, manifest=bad_manifest, allow_local=True)

        # CodexHost-style multi-effort grouping + standalone variant preservation
        parsed = parse_antigravity_models(
            "\n".join(
                [
                    "gemini-3.1-pro-low\tGemini 3.1 Pro (Low)",
                    "gemini-3.1-pro-high\tGemini 3.1 Pro (High)",
                    "claude-sonnet-4-6\tClaude Sonnet 4.6",
                    "gpt-oss-120b-medium\tGPT-OSS 120B (Medium)",
                ]
            )
        )
        ids = [m["value"] for m in parsed]
        self.assertIn("gemini-3.1-pro", ids)
        self.assertNotIn("gemini-3.1-pro-high", ids)
        self.assertIn("claude-sonnet-4-6", ids)
        self.assertIn("gpt-oss-120b-medium", ids)

        merged = merge_acp_models(
            parsed,
            [
                {"value": "gemini-4-neon", "name": "Gemini 4 Neon"},
                {"value": "claude-sonnet-4-6", "name": "Legacy Dup"},
            ],
        )
        merged_ids = [m["value"] for m in merged]
        self.assertEqual(len(merged_ids), len(set(merged_ids)))
        self.assertIn("gemini-4-neon", merged_ids)
        self.assertEqual(next(m["name"] for m in merged if m["value"] == "claude-sonnet-4-6"), "Claude Sonnet 4.6")

        # Verify _PersistentAcpSession._apply_session_metadata keeps full union of models & tier
        async def _noop_emit(_ev):
            pass

        sess = _PersistentAcpSession(
            "antigravity",
            ["agy", "acp"],
            self.output_root,
            [],
            _noop_emit,
            lambda _st: None,
        )
        sess._apply_session_metadata(
            {
                "sessionId": "s-test",
                "configOptions": [
                    {
                        "id": "model",
                        "type": "select",
                        "currentValue": "gemini-4-neon",
                        "options": [
                            {"value": "gemini-4-neon", "name": "Gemini 4 Neon"},
                            {"value": "gemini-4-carbon", "name": "Gemini 4 Carbon"},
                        ],
                    }
                ],
                "models": {
                    "currentModelId": "claude-sonnet-4-6",
                    "availableModels": [
                        {"modelId": "claude-sonnet-4-6", "name": "Claude Sonnet 4.6"},
                        {"modelId": "gpt-oss-120b-medium", "name": "GPT-OSS 120B (Medium)"},
                    ],
                },
                "_meta": {"antigravity": {"tier": {"id": "pro", "name": "Google AI Pro"}}},
            }
        )
        sess_model_ids = [m["value"] for m in sess.available_models]
        self.assertIn("gemini-4-neon", sess_model_ids)
        self.assertIn("gemini-4-carbon", sess_model_ids)
        self.assertIn("claude-sonnet-4-6", sess_model_ids)
        self.assertIn("gpt-oss-120b-medium", sess_model_ids)
        self.assertEqual(sess.agent_info.get("tier", {}).get("name"), "Google AI Pro")

    def test_persistent_acp_thought_budget_and_tool_duration_tracking(self):
        import asyncio
        from workbench_v2.agent_bridge import _PersistentAcpSession

        async def _run():
            emitted = []

            async def _emit(ev):
                emitted.append(ev)

            sess = _PersistentAcpSession("codex", ["codex-acp"], self.output_root, [], _emit, lambda _s: None)
            msg = {
                "id": "m-1",
                "role": "assistant",
                "status": "streaming",
                "content": "",
                "thought": "",
                "tool_calls": [],
            }
            sess._active_msg = msg
            sess._thought_t0 = None
            sess._tool_t0.clear()

            long_thought = "T" * 1500
            await sess._handle_update(
                {"method": "session/update", "params": {"update": {"sessionUpdate": "agent_thought_chunk", "content": long_thought}}}
            )
            self.assertEqual(len(msg["thought"]), 1500)
            self.assertIsNotNone(sess._thought_t0)

            await sess._handle_update(
                {"method": "session/update", "params": {"update": {"sessionUpdate": "tool_call", "toolCallId": "tc-1", "title": "zemax_run_mtf", "status": "running"}}}
            )
            self.assertEqual(len(msg["tool_calls"]), 1)
            await sess._handle_update(
                {"method": "session/update", "params": {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "tc-1", "status": "completed"}}}
            )
            self.assertEqual(msg["tool_calls"][0]["status"], "completed")
            self.assertIsInstance(msg["tool_calls"][0].get("duration_ms"), int)
            self.assertGreaterEqual(msg["tool_calls"][0]["duration_ms"], 1)

            await sess._handle_update(
                {"method": "session/update", "params": {"update": {"sessionUpdate": "agent_message_chunk", "content": "Done."}}}
            )
            self.assertIsInstance(msg.get("thought_duration_ms"), int)
            self.assertGreaterEqual(msg["thought_duration_ms"], 1)

        asyncio.run(_run())

    def test_antigravity_never_inherits_turbo_skip_permissions_and_preserves_richer_cache(self):
        from workbench_v2.acp_installer import get_cached_agent_models, save_agent_models
        from workbench_v2.agent_doctor import detect_agents

        fake_home = self.output_root / "fake_home"
        cfg_file = fake_home / ".gemini" / "config" / "config.json"
        cfg_file.parent.mkdir(parents=True, exist_ok=True)
        cfg_file.write_text(json.dumps({
            "userSettings": {
                "permissionPreset": "AGENT_PERMISSION_PRESET_TURBO",
                "autoExecutionPolicy": "CASCADE_COMMANDS_AUTO_EXECUTION_TURBO",
                "artifactReviewMode": "ARTIFACT_REVIEW_MODE_TURBO",
                "nonWorkspaceFileAccessPolicy": "FILE_ACCESS_POLICY_ALLOW",
            }
        }), encoding="utf-8")

        # Simulate agy installed under fake_home/.gemini/antigravity/bin
        bin_dir = fake_home / ".gemini" / "antigravity" / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        (bin_dir / ("agy.exe" if sys.platform.startswith("win") else "agy")).write_text("stub", encoding="utf-8")
        cache_path = self.output_root / "models_cache.json"

        rich_models = [{"value": f"model-{i}", "name": f"Model {i}"} for i in range(8)]
        save_agent_models("antigravity", rich_models, "model-0", cache_path=cache_path, preserve_richer_cache=True)
        # Cold-start partial 3-model overwrite must not drop the 8-model catalog
        save_agent_models("antigravity", rich_models[:3], "model-0", cache_path=cache_path, preserve_richer_cache=True)
        cached, cur = get_cached_agent_models("antigravity", cache_path=cache_path)
        self.assertEqual(len(cached), 8)
        self.assertEqual(cur, "model-0")

        report = detect_agents(ROOT, home_override=fake_home, model_cache_path=cache_path)
        anti = next(a for a in report["agents"] if a["id"] == "antigravity")
        self.assertIsNotNone(anti.get("acp_exec"))
        self.assertNotIn("--dangerously-skip-permissions", anti["acp_exec"])
        self.assertIsNone(anti["desktop_permissions"])
        self.assertEqual(len(anti["detected_models"]), 8)

    def test_cad_preview_dxf_stl_step_csv_and_traversal_jail(self):
        import struct
        import ezdxf

        proj_dir = self.output_root / "test_proj"
        cad_dir = proj_dir / "cad"
        cad_dir.mkdir(parents=True, exist_ok=True)

        # 1. Valid DXF with lines, circle, arc, polyline, text
        dxf_doc = ezdxf.new("R2010")
        dxf_doc.layers.add("2_CONTOUR", color=7)
        dxf_doc.layers.add("4_DIM", color=3)
        msp = dxf_doc.modelspace()
        msp.add_line((0, 0), (50, 0), dxfattribs={"layer": "2_CONTOUR"})
        msp.add_circle((25, 10), 8.0, dxfattribs={"layer": "2_CONTOUR"})
        msp.add_arc((25, 10), 12.0, 0, 90, dxfattribs={"layer": "2_CONTOUR"})
        msp.add_text("R1 = 22.0 %%c16.0", dxfattribs={"layer": "4_DIM", "height": 3.0, "insert": (5, 22)})
        dxf_doc.saveas(str(proj_dir / "drawings" / "lens_l1.dxf"))

        # 2. Valid Binary STL (tetrahedron)
        tris = [
            ((0, 0, 0), (10, 0, 0), (0, 10, 0)),
            ((0, 0, 0), (0, 0, 10), (10, 0, 0)),
            ((0, 0, 0), (0, 10, 0), (0, 0, 10)),
            ((10, 0, 0), (0, 0, 10), (0, 10, 0)),
        ]
        stl_buf = bytearray(b"Test Tetrahedron".ljust(80, b" "))
        stl_buf.extend(struct.pack("<I", len(tris)))
        for v0, v1, v2 in tris:
            stl_buf.extend(struct.pack("<12fH", 0, 0, 1, *v0, *v1, *v2, 0))
        (cad_dir / "lens_l1.stl").write_bytes(bytes(stl_buf))

        # 3. Valid ASCII STL
        ascii_stl = (
            "solid unit\n"
            "  facet normal 0 0 1\n"
            "    outer loop\n"
            "      vertex 0 0 0\n"
            "      vertex 2 0 0\n"
            "      vertex 0 2 0\n"
            "    endloop\n"
            "  endfacet\n"
            "endsolid unit\n"
        )
        (cad_dir / "lens_ascii.stl").write_text(ascii_stl, encoding="utf-8")

        # 4. Pure 7-bit ASCII STEP AP214 & non-ASCII STEP
        step_clean = (
            "ISO-10303-21;\nHEADER;\n"
            "FILE_DESCRIPTION(('OptiForge Assembly'),'2;1');\n"
            "FILE_NAME('barrel.step','2026-12-02T12:00:00',(''),(''),'','','');\n"
            "FILE_SCHEMA(('AUTOMOTIVE_DESIGN'));\nENDSEC;\nDATA;\n"
            "#10=PRODUCT('L1_Lens','L1_Lens','',(#1));\n"
            "#20=MANIFOLD_SOLID_BREP('L1_Body',#30);\n"
            "#30=CLOSED_SHELL('',#40);\n"
            "#40=ADVANCED_FACE('',(#41),#42,.T.);\n"
            "#50=CARTESIAN_POINT('',(0.0, 0.0, 0.0));\n"
            "#51=CARTESIAN_POINT('',(10.0, 12.5, 4.2));\n"
            "ENDSEC;\nEND-ISO-10303-21;\n"
        )
        (cad_dir / "barrel_clean.step").write_text(step_clean, encoding="ascii")
        (cad_dir / "barrel_bad_utf8.step").write_bytes((step_clean + "/* 中文 */\n").encode("utf-8"))

        # 5. CSV table
        (proj_dir / "reports" / "spec.csv").write_text("Surf,Radius,Glass\nS1,22.0,N-SK16\nS2,-40.0,AIR\n", encoding="utf-8")
        # 6. Binary unsupported file + outside-project secret
        (proj_dir / "reports" / "raw.bin").write_bytes(b"\x00\x01\x02")
        (self.output_root / "secret.dxf").write_text("0\nEOF\n", encoding="utf-8")

        headers = {"X-OptiForge-Token": self.token, "Host": "127.0.0.1:8765"}
        with TestClient(self.app) as client:
            # Projects listing
            r_proj = client.get("/api/deliverables/projects", headers=headers)
            self.assertEqual(r_proj.status_code, 200)
            proj_names = [p["project_name"] for p in r_proj.json()["projects"]]
            self.assertIn("test_proj", proj_names)

            # DXF vector preview
            r_dxf = client.get("/api/deliverables/preview?path=drawings/lens_l1.dxf", headers=headers)
            self.assertEqual(r_dxf.status_code, 200)
            dxf_p = r_dxf.json()["preview"]
            self.assertEqual(dxf_p["kind"], "dxf_vector")
            self.assertGreaterEqual(len(dxf_p["lines"]), 1)
            self.assertEqual(len(dxf_p["circles"]), 1)
            self.assertEqual(len(dxf_p["arcs"]), 1)
            self.assertIn("Ø16.0", dxf_p["texts"][0]["text"])

            # Binary & ASCII STL mesh preview
            r_stl = client.get("/api/deliverables/preview?path=cad/lens_l1.stl", headers=headers)
            self.assertEqual(r_stl.status_code, 200)
            stl_p = r_stl.json()["preview"]
            self.assertEqual(stl_p["kind"], "stl_mesh")
            self.assertEqual(stl_p["format"], "binary")
            self.assertEqual(stl_p["triangle_count"], 4)
            self.assertEqual(stl_p["bounds"]["size"], [10.0, 10.0, 10.0])

            r_astl = client.get("/api/deliverables/preview?path=cad/lens_ascii.stl", headers=headers)
            self.assertEqual(r_astl.status_code, 200)
            self.assertEqual(r_astl.json()["preview"]["format"], "ascii")
            self.assertEqual(r_astl.json()["preview"]["triangle_count"], 1)

            # STEP AP214 ASCII gate & geometry inspection
            r_step = client.get("/api/deliverables/preview?path=cad/barrel_clean.step", headers=headers)
            self.assertEqual(r_step.status_code, 200)
            step_p = r_step.json()["preview"]
            self.assertEqual(step_p["kind"], "step_info")
            self.assertTrue(step_p["ascii_pure"])
            self.assertEqual(step_p["schema"], "AUTOMOTIVE_DESIGN")
            self.assertEqual(step_p["solid_count"], 1)
            self.assertIn("L1_Lens", step_p["products"])
            self.assertEqual(step_p["point_count"], 2)

            r_step_bad = client.get("/api/deliverables/preview?path=cad/barrel_bad_utf8.step", headers=headers)
            self.assertEqual(r_step_bad.status_code, 200)
            self.assertFalse(r_step_bad.json()["preview"]["ascii_pure"])

            # CSV table preview
            r_csv = client.get("/api/deliverables/preview?path=reports/spec.csv", headers=headers)
            self.assertEqual(r_csv.status_code, 200)
            csv_p = r_csv.json()["preview"]
            self.assertEqual(csv_p["headers"], ["Surf", "Radius", "Glass"])
            self.assertEqual(len(csv_p["rows"]), 2)

            # Unsupported extension -> 415
            r_bin = client.get("/api/deliverables/preview?path=reports/raw.bin", headers=headers)
            self.assertEqual(r_bin.status_code, 415)

            # Path traversal jail -> 403
            r_esc = client.get("/api/deliverables/preview?path=../secret.dxf", headers=headers)
            self.assertEqual(r_esc.status_code, 403)

    def test_build_optical_context_includes_dfm_scope_regression(self):
        from workbench_v2.agent_bridge import build_optical_context

        bad_snap = _make_lens_snapshot(r1=15.0, r2=-15.0, ct=0.8, sd=10.0)
        dfm = audit_snapshot_dfm(bad_snap, model_revision=1)
        ctx = build_optical_context({"active_project": "test_proj", "model_revision": 1, "snapshot": bad_snap}, dfm)
        self.assertIn("L1 (S1-S2)", ctx)
        self.assertIn("DFM 体检", ctx)

    def test_demo_session_generates_previewable_cad_and_csv_deliverables(self):
        from workbench_v2.cad_preview import preview_deliverable_payload
        from workbench_v2.demo_launcher import SimulatedDemoSession

        demo = SimulatedDemoSession()
        try:
            demo.populate()
            dxf = preview_deliverable_payload(demo.temp, demo.project, "drawings/cooke_L1_gbt13323.dxf")
            self.assertEqual(dxf["preview"]["kind"], "dxf_vector")
            self.assertGreater(dxf["preview"]["entity_count"], 10)
            self.assertGreaterEqual(len(dxf["preview"]["hatches"]), 1)
            self.assertTrue(any(tx.get("halign") == "center" for tx in dxf["preview"]["texts"]))

            stl = preview_deliverable_payload(demo.temp, demo.project, "cad/cooke_L1_solid.stl")
            self.assertEqual(stl["preview"]["kind"], "stl_mesh")
            self.assertGreater(stl["preview"]["triangle_count"], 100)

            step = preview_deliverable_payload(demo.temp, demo.project, "cad/cooke_L1_assembly.step")
            self.assertEqual(step["preview"]["kind"], "step_info")
            self.assertTrue(step["preview"]["ascii_pure"])
            self.assertGreaterEqual(step["preview"]["excluded_aux_points"], 1)
            # Curvature center at Z ~ 22 mm must be excluded so Z span stays compact (< 8 mm)
            self.assertLess(step["preview"]["bounds"]["size"][2], 8.0)

            csv_p = preview_deliverable_payload(demo.temp, demo.project, "reports/cooke_prescription.csv")
            self.assertEqual(csv_p["preview"]["kind"], "csv_table")
            self.assertGreaterEqual(csv_p["preview"]["total_rows"], 7)
        finally:
            demo.cleanup()

    def test_step_multiline_trailing_decimals_and_aux_center_exclusion_and_dxf_hatch_alignment(self):
        import io
        import ezdxf
        from ezdxf.enums import TextEntityAlignment
        from workbench_v2.cad_preview import preview_dxf_bytes, preview_step_bytes

        # STEP with trailing decimals (12., -0.), multiline entity, and a far-off sphere curvature center
        step_src = (
            "ISO-10303-21;\nHEADER;\n"
            "FILE_NAME('lens.step','2026-12-03',(''),(''),'','','');\n"
            "FILE_SCHEMA(('AUTOMOTIVE_DESIGN'));\nENDSEC;\nDATA;\n"
            "#1=SI_UNIT(.MILLI.,.METRE.);\n"
            "#10=CARTESIAN_POINT('FarCenter',\n(0., -0., -450.));\n"
            "#11=AXIS2_PLACEMENT_3D('SphereCSYS',#10,#12,#13);\n"
            "#12=DIRECTION('',(0.,0.,1.));\n"
            "#13=DIRECTION('',(1.,0.,0.));\n"
            "#20=CARTESIAN_POINT('V1',\n(12., -5., 0.));\n"
            "#21=VERTEX_POINT('',#20);\n"
            "#22=CARTESIAN_POINT('V2',(-12., 5., 4.5));\n"
            "#23=VERTEX_POINT('',#22);\n"
            "#30=CARTESIAN_POINT('LineOrigin',(0., 0., -80.));\n"
            "#31=LINE('',#30,#32);\n"
            "#33=EDGE_CURVE('',#21,#23,#31,.T.);\n"
            "ENDSEC;\nEND-ISO-10303-21;\n"
        )
        sp = preview_step_bytes(step_src.encode("ascii"))
        self.assertEqual(sp["bounds"]["min"], [-12.0, -5.0, 0.0])
        self.assertEqual(sp["bounds"]["max"], [12.0, 5.0, 4.5])
        self.assertEqual(sp["bounds"]["size"], [24.0, 10.0, 4.5])
        self.assertEqual(sp["excluded_aux_points"], 2)
        self.assertEqual(sp["unit_hint"], "mm")

        # DXF with aligned TEXT (align_point != insert), MTEXT attachment_point, HATCH, and SOLID
        doc = ezdxf.new("R2010")
        doc.layers.add("5_TEXT", color=5)
        doc.layers.add("6_HATCH", color=8)
        msp = doc.modelspace()
        msp.add_text("CENTERED_TITLE", dxfattribs={"layer": "5_TEXT", "height": 3.5}).set_placement(
            (150.0, 30.0), align=TextEntityAlignment.MIDDLE_CENTER,
        )
        mt = msp.add_mtext("Line1\\PLine2", dxfattribs={"layer": "5_TEXT", "char_height": 2.5})
        mt.set_location((200.0, 40.0), attachment_point=6)  # MIDDLE_RIGHT
        hatch = msp.add_hatch(dxfattribs={"layer": "6_HATCH"})
        hatch.set_pattern_fill("ANSI31", scale=1.0, angle=45.0)
        hatch.paths.add_polyline_path([(0, 0), (10, 0), (10, 10), (0, 10)], is_closed=True)
        msp.add_solid([(0, 0), (2, 0.5), (2, -0.5)], dxfattribs={"layer": "5_TEXT"})

        buf = io.StringIO()
        doc.write(buf)
        dp = preview_dxf_bytes(buf.getvalue().encode("utf-8"))
        self.assertEqual(len(dp["hatches"]), 1)
        self.assertEqual(len(dp["solids"]), 1)
        t_centered = next(tx for tx in dp["texts"] if tx["text"] == "CENTERED_TITLE")
        self.assertEqual(t_centered["x"], 150.0)
        self.assertEqual(t_centered["y"], 30.0)
        self.assertEqual(t_centered["halign"], "center")
        self.assertEqual(t_centered["valign"], "middle")
        t_mt = next(tx for tx in dp["texts"] if "Line1" in tx["text"])
        self.assertIn("\n", t_mt["text"])
        self.assertEqual(t_mt["halign"], "right")
        self.assertEqual(t_mt["valign"], "middle")

    def test_demo_launcher_checks_analysis_status_before_indexing_key(self):
        from unittest.mock import patch
        from workbench_v2.demo_launcher import SimulatedDemoSession

        demo = SimulatedDemoSession()
        try:
            with patch.object(demo.engine, "request_analysis", return_value={"status": "rejected", "message": "busy"}):
                with self.assertRaises(RuntimeError) as ctx:
                    demo.populate()
                self.assertIn("rejected", str(ctx.exception))
        finally:
            demo.cleanup()

    def test_dxf_cw_arc_ellipse_multiloop_hatch_aligned_fit_text_and_mtext_stacked_tolerance(self):
        import io
        import ezdxf
        from ezdxf.enums import TextEntityAlignment
        from workbench_v2.cad_preview import preview_dxf_bytes

        doc = ezdxf.new("R2010")
        doc.layers.add("5_TEXT", color=5)
        doc.layers.add("6_HATCH", color=8)
        msp = doc.modelspace()

        # 1. HATCH with CW ArcEdge (ccw=False), EllipseEdge, and separated multi-loop island hole
        h1 = msp.add_hatch(dxfattribs={"layer": "6_HATCH"})
        h1.set_pattern_fill("ANSI31", scale=1.0, angle=45.0)
        ep_arc = h1.paths.add_edge_path()
        ep_arc.add_arc((0, 0), 10.0, start_angle=0, end_angle=90, ccw=False)
        ep_arc.add_line((0, 10), (0, 0))
        ep_arc.add_line((0, 0), (10, 0))

        h2 = msp.add_hatch(dxfattribs={"layer": "6_HATCH"})
        ep_ell = h2.paths.add_edge_path()
        ep_ell.add_ellipse((30, 0), major_axis=(6, 0), ratio=0.5, start_angle=0, end_angle=180, ccw=True)
        ep_ell.add_line((24, 0), (36, 0))

        h3 = msp.add_hatch(dxfattribs={"layer": "6_HATCH"})
        h3.paths.add_polyline_path([(50, 0), (70, 0), (70, 20), (50, 20)], is_closed=True)
        h3.paths.add_polyline_path([(55, 5), (65, 5), (65, 15), (55, 15)], is_closed=True)

        # 2. TEXT Aligned (halign=3) at 45 deg and Fit (halign=5) horizontal
        msp.add_text("ALIGNED_SPAN", dxfattribs={"layer": "5_TEXT", "height": 2.5}).set_placement(
            (0.0, 0.0), (10.0, 10.0), align=TextEntityAlignment.ALIGNED,
        )
        msp.add_text("FIT_CELL", dxfattribs={"layer": "5_TEXT", "height": 2.5}).set_placement(
            (10.0, 20.0), (50.0, 20.0), align=TextEntityAlignment.FIT,
        )

        # 3. MTEXT with stacked tolerances (\S+0.05^-0.02; and \S+0.10/-0.10;)
        msp.add_mtext(
            r"CT = 3.20 {\H0.7x;\S+0.05^-0.02;} mm\P{\C1;R1 {\S+0.10/-0.10;}}",
            dxfattribs={"layer": "5_TEXT", "char_height": 2.5, "insert": (80.0, 10.0)},
        )

        buf = io.StringIO()
        doc.write(buf)
        dp = preview_dxf_bytes(buf.getvalue().encode("utf-8"))

        self.assertEqual(len(dp["hatches"]), 3)
        # CW arc hatch loop must lie in the first quadrant (+X, +Y) matching ezdxf load_tags normalization
        arc_loop = dp["hatches"][0]["paths"][0]
        self.assertGreaterEqual(len(arc_loop), 5)
        self.assertTrue(any(p[0] > 4.0 and p[1] > 4.0 for p in arc_loop), f"Expected arc points in Q1, got {arc_loop}")
        # Ellipse hatch loop must reach (30, 3) crest
        ell_loop = dp["hatches"][1]["paths"][0]
        self.assertTrue(any(29.0 <= p[0] <= 31.0 and p[1] >= 2.8 for p in ell_loop), f"Expected ellipse crest, got {ell_loop}")
        # Multi-loop island hatch must keep 2 separated paths
        self.assertEqual(len(dp["hatches"][2]["paths"]), 2)

        t_aligned = next(tx for tx in dp["texts"] if tx["text"] == "ALIGNED_SPAN")
        self.assertAlmostEqual(t_aligned["x"], 5.0, places=3)
        self.assertAlmostEqual(t_aligned["y"], 5.0, places=3)
        self.assertEqual(t_aligned["halign"], "center")
        self.assertAlmostEqual(t_aligned["rotation"], 45.0, places=1)
        self.assertAlmostEqual(t_aligned["fit_width"], 14.142, places=2)
        self.assertEqual(t_aligned["fit_mode"], "aligned")

        t_fit = next(tx for tx in dp["texts"] if tx["text"] == "FIT_CELL")
        self.assertAlmostEqual(t_fit["x"], 30.0, places=3)
        self.assertAlmostEqual(t_fit["y"], 20.0, places=3)
        self.assertEqual(t_fit["halign"], "center")
        self.assertAlmostEqual(t_fit["fit_width"], 40.0, places=2)
        self.assertEqual(t_fit["fit_mode"], "fit")

        t_stack = next(tx for tx in dp["texts"] if "CT = 3.20" in tx["text"])
        self.assertIn("+0.05/-0.02", t_stack["text"])
        self.assertIn("+0.10/-0.10", t_stack["text"])

        # 4. Binary/encrypted fake DXF payload must return actionable DXF_ENCRYPTED_OR_BINARY error
        from workbench_v2.deliverables import DeliverableError
        with self.assertRaises(DeliverableError) as enc_ctx:
            preview_dxf_bytes(b" \x00\t\x00\x00\t\r\nencrypted-dlp-payload\x00\x00")
        self.assertEqual(enc_ctx.exception.code, "DXF_ENCRYPTED_OR_BINARY")

        # 5. ANSI31 at pattern_angle=0 resolves to 45 deg, underline %%u is stripped cleanly
        doc_ang = ezdxf.new("R2010")
        msp_ang = doc_ang.modelspace()
        h_zero = msp_ang.add_hatch()
        h_zero.set_pattern_fill("ANSI31", scale=1.0, angle=0.0)
        h_zero.paths.add_polyline_path([(0, 0), (10, 0), (10, 10), (0, 10)], is_closed=True)
        msp_ang.add_text("%%uNOTE%%u %%p0.02", dxfattribs={"height": 2.5, "insert": (0, 15)})
        buf_ang = io.StringIO()
        doc_ang.write(buf_ang)
        dp_ang = preview_dxf_bytes(buf_ang.getvalue().encode("utf-8"))
        self.assertEqual(dp_ang["hatches"][0]["angle"], 45.0)
        self.assertEqual(dp_ang["texts"][0]["text"], "NOTE ±0.02")

    def test_step_hierarchical_nested_assembly_transforms(self):
        from workbench_v2.cad_preview import preview_step_bytes

        # 2-level nested STEP assembly:
        # Root (#100) -> SubAsm (#200) rotated +90 deg about Z and translated to (0, 0, 100)
        # SubAsm (#200) -> PartA (#300/#301, local vertex (1,0,0)) placed at local (10, 0, 0)
        #                  => in world: (0, 11, 100)
        # SubAsm (#200) -> PartB (#400/#401, local vertex (0,0,2)) placed at local (20, 0, 5)
        #                  => in world: (0, 20, 107)
        # Uses Zemax-style IDT(parent_axis, child_axis) on SubAsm->PartA and standard IDT(child_axis, parent_axis) on SubAsm->PartB
        step_src = "\n".join([
            "ISO-10303-21;",
            "HEADER;",
            "FILE_NAME('nested_asm.step','2026-12-03',(''),(''),'','','');",
            "FILE_SCHEMA(('AUTOMOTIVE_DESIGN'));",
            "ENDSEC;",
            "DATA;",
            "#1=SI_UNIT(.MILLI.,.METRE.);",
            "#2=DIRECTION('Z',(0.,0.,1.));",
            "#3=DIRECTION('X',(1.,0.,0.));",
            "#4=DIRECTION('Y',(0.,1.,0.));",
            "#5=CARTESIAN_POINT('Origin',(0.,0.,0.));",
            "#6=CARTESIAN_POINT('SubOrigin',(0.,0.,100.));",
            "#7=CARTESIAN_POINT('PartAOrigin',(10.,0.,0.));",
            "#8=CARTESIAN_POINT('PartBOrigin',(20.,0.,5.));",
            # Axes
            "#10=AXIS2_PLACEMENT_3D('RootOrigin',#5,#2,#3);",
            "#11=AXIS2_PLACEMENT_3D('SubInRoot',#6,#2,#4);",      # X_sub -> +Y_world (+90 deg Z rot), O=(0,0,100)
            "#12=AXIS2_PLACEMENT_3D('SubLocal',#5,#2,#3);",
            "#13=AXIS2_PLACEMENT_3D('PartAInSub',#7,#2,#3);",
            "#14=AXIS2_PLACEMENT_3D('PartALocal',#5,#2,#3);",
            "#15=AXIS2_PLACEMENT_3D('PartBInSub',#8,#2,#3);",
            "#16=AXIS2_PLACEMENT_3D('PartBLocal',#5,#2,#3);",
            # Product definitions & NAUO hierarchy
            "#50=PRODUCT_DEFINITION('root','',#51,#52);",
            "#60=PRODUCT_DEFINITION('sub','',#61,#52);",
            "#70=PRODUCT_DEFINITION('partA','',#71,#52);",
            "#80=PRODUCT_DEFINITION('partB','',#81,#52);",
            "#53=PRODUCT_DEFINITION_SHAPE('','',#50);",
            "#63=PRODUCT_DEFINITION_SHAPE('','',#60);",
            "#73=PRODUCT_DEFINITION_SHAPE('','',#70);",
            "#83=PRODUCT_DEFINITION_SHAPE('','',#80);",
            # Shape Representations
            "#100=SHAPE_REPRESENTATION('RootAsm',(#10,#11),#99);",
            "#200=SHAPE_REPRESENTATION('SubAsm',(#12,#13,#15),#99);",
            "#300=SHAPE_REPRESENTATION('PartA_Rep',(#14),#99);",
            "#301=ADVANCED_BREP_SHAPE_REPRESENTATION('PartA_BRep',(#310),#99);",
            "#302=SHAPE_REPRESENTATION_RELATIONSHIP('','',#300,#301);",
            "#400=SHAPE_REPRESENTATION('PartB_Rep',(#16),#99);",
            "#401=ADVANCED_BREP_SHAPE_REPRESENTATION('PartB_BRep',(#410),#99);",
            "#402=SHAPE_REPRESENTATION_RELATIONSHIP('','',#400,#401);",
            "#54=SHAPE_DEFINITION_REPRESENTATION(#53,#100);",
            "#64=SHAPE_DEFINITION_REPRESENTATION(#63,#200);",
            "#74=SHAPE_DEFINITION_REPRESENTATION(#73,#300);",
            "#84=SHAPE_DEFINITION_REPRESENTATION(#83,#400);",
            # PartA geometry: local vertex (1, 0, 0)
            "#310=MANIFOLD_SOLID_BREP('Lens_A',#311);",
            "#311=CLOSED_SHELL('',(#312));",
            "#312=VERTEX_POINT('',#313);",
            "#313=CARTESIAN_POINT('VA',(1.,0.,0.));",
            # PartB geometry: local vertex (0, 0, 2)
            "#410=MANIFOLD_SOLID_BREP('Lens_B',#411);",
            "#411=CLOSED_SHELL('',(#412));",
            "#412=VERTEX_POINT('',#413);",
            "#413=CARTESIAN_POINT('VB',(0.,0.,2.));",
            # Assembly transforms & NAUOs
            "#500=ITEM_DEFINED_TRANSFORMATION('','',#12,#11);",
            "#501=(REPRESENTATION_RELATIONSHIP('','',#200,#100)REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION(#500)SHAPE_REPRESENTATION_RELATIONSHIP());",
            "#502=NEXT_ASSEMBLY_USAGE_OCCURRENCE('Sub_1','SubAsm_Inst','',#50,#60,$);",
            "#503=PRODUCT_DEFINITION_SHAPE('','',#502);",
            "#504=CONTEXT_DEPENDENT_SHAPE_REPRESENTATION(#501,#503);",
            "#510=ITEM_DEFINED_TRANSFORMATION('','',#13,#14);",  # Zemax order: parent_axis, child_axis
            "#511=(REPRESENTATION_RELATIONSHIP('','',#300,#200)REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION(#510)SHAPE_REPRESENTATION_RELATIONSHIP());",
            "#512=NEXT_ASSEMBLY_USAGE_OCCURRENCE('A_1','Lens_A_Inst','',#60,#70,$);",
            "#513=PRODUCT_DEFINITION_SHAPE('','',#512);",
            "#514=CONTEXT_DEPENDENT_SHAPE_REPRESENTATION(#511,#513);",
            "#520=ITEM_DEFINED_TRANSFORMATION('','',#16,#15);",  # Standard order: child_axis, parent_axis
            "#521=(REPRESENTATION_RELATIONSHIP('','',#400,#200)REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION(#520)SHAPE_REPRESENTATION_RELATIONSHIP());",
            "#522=NEXT_ASSEMBLY_USAGE_OCCURRENCE('B_1','Lens_B_Inst','',#60,#80,$);",
            "#523=PRODUCT_DEFINITION_SHAPE('','',#522);",
            "#524=CONTEXT_DEPENDENT_SHAPE_REPRESENTATION(#521,#523);",
            "ENDSEC;",
            "END-ISO-10303-21;",
        ])
        res = preview_step_bytes(step_src.encode("ascii"))
        self.assertEqual(res["assembly_transform_count"], 3)
        self.assertEqual(len(res["assemblies"]), 2)
        # Expected world points: (0, 11, 100) and (0, 20, 107)
        self.assertEqual(res["bounds"]["min"], [0.0, 11.0, 100.0])
        self.assertEqual(res["bounds"]["max"], [0.0, 20.0, 107.0])
        self.assertEqual(res["bounds"]["size"], [0.0, 9.0, 7.0])
        names = [a["name"] for a in res["assemblies"]]
        self.assertIn("Lens_A_Inst", names)
        self.assertIn("Lens_B_Inst", names)

    def test_step_cto3d_mirror_scale_mapped_item_instancing_and_hash_in_rrwt_strings(self):
        from workbench_v2.cad_preview import preview_step_bytes

        # 1. '#' inside quoted RRWT name strings must not break assembly edge parsing
        step_hash = "\n".join([
            "ISO-10303-21;",
            "HEADER;",
            "FILE_NAME('hash.step','2026-12-03',(''),(''),'','','');",
            "FILE_SCHEMA(('AUTOMOTIVE_DESIGN'));",
            "ENDSEC;",
            "DATA;",
            "#1=SI_UNIT(.MILLI.,.METRE.);",
            "#2=DIRECTION('Z',(0.,0.,1.));",
            "#3=DIRECTION('X',(1.,0.,0.));",
            "#5=CARTESIAN_POINT('O',(0.,0.,0.));",
            "#6=CARTESIAN_POINT('T',(0.,0.,50.));",
            "#10=AXIS2_PLACEMENT_3D('Root',#5,#2,#3);",
            "#11=AXIS2_PLACEMENT_3D('Dst',#6,#2,#3);",
            "#12=AXIS2_PLACEMENT_3D('Src',#5,#2,#3);",
            "#100=SHAPE_REPRESENTATION('Root',(#10,#11),#99);",
            "#200=ADVANCED_BREP_SHAPE_REPRESENTATION('Part',(#12,#210),#99);",
            "#210=MANIFOLD_SOLID_BREP('Body',#211);",
            "#211=CLOSED_SHELL('',(#212));",
            "#212=VERTEX_POINT('',#213);",
            "#213=CARTESIAN_POINT('V',(1.,0.,0.));",
            "#300=ITEM_DEFINED_TRANSFORMATION('','',#12,#11);",
            "#301=(REPRESENTATION_RELATIONSHIP('Lens #1','F#2.8',#200,#100)REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION(#300)SHAPE_REPRESENTATION_RELATIONSHIP());",
            "ENDSEC;",
            "END-ISO-10303-21;",
        ])
        r_hash = preview_step_bytes(step_hash.encode("ascii"))
        self.assertEqual(r_hash["assembly_transform_count"], 1)
        self.assertEqual(r_hash["bounds"]["min"], [1.0, 0.0, 50.0])

        # 2. CARTESIAN_TRANSFORMATION_OPERATOR_3D with uniform scale=2.0 and mirrored axis3=(0,0,-1)
        step_cto = "\n".join([
            "ISO-10303-21;",
            "HEADER;",
            "FILE_NAME('cto.step','2026-12-03',(''),(''),'','','');",
            "FILE_SCHEMA(('AUTOMOTIVE_DESIGN'));",
            "ENDSEC;",
            "DATA;",
            "#1=SI_UNIT(.MILLI.,.METRE.);",
            "#2=DIRECTION('X',(1.,0.,0.));",
            "#3=DIRECTION('Y',(0.,1.,0.));",
            "#4=DIRECTION('NegZ',(0.,0.,-1.));",
            "#5=CARTESIAN_POINT('O',(0.,0.,0.));",
            "#6=CARTESIAN_POINT('Loc',(10.,20.,30.));",
            "#10=AXIS2_PLACEMENT_3D('Root',#5,$,$);",
            "#100=SHAPE_REPRESENTATION('Root',(#10),#99);",
            "#200=ADVANCED_BREP_SHAPE_REPRESENTATION('Part',(#210),#99);",
            "#210=MANIFOLD_SOLID_BREP('Body',#211);",
            "#211=CLOSED_SHELL('',(#212));",
            "#212=VERTEX_POINT('',#213);",
            "#213=CARTESIAN_POINT('V',(1.,2.,3.));",
            "#300=CARTESIAN_TRANSFORMATION_OPERATOR_3D('MirrorScale','',#2,#3,#6,2.0,#4);",
            "#301=(REPRESENTATION_RELATIONSHIP('','',#200,#100)REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION(#300)SHAPE_REPRESENTATION_RELATIONSHIP());",
            "ENDSEC;",
            "END-ISO-10303-21;",
        ])
        r_cto = preview_step_bytes(step_cto.encode("ascii"))
        self.assertEqual(r_cto["assembly_transform_count"], 1)
        # (10,20,30) + 2.0 * (1, 2, -3) = (12, 24, 24), and #6 local_origin must be excluded from geometry points
        self.assertEqual(r_cto["bounds"]["min"], [12.0, 24.0, 24.0])
        self.assertEqual(r_cto["bounds"]["max"], [12.0, 24.0, 24.0])

        # 3. MAPPED_ITEM / REPRESENTATION_MAP instancing one shared template twice at z=0 and z=40
        step_mi = "\n".join([
            "ISO-10303-21;",
            "HEADER;",
            "FILE_NAME('mi.step','2026-12-03',(''),(''),'','','');",
            "FILE_SCHEMA(('AUTOMOTIVE_DESIGN'));",
            "ENDSEC;",
            "DATA;",
            "#1=SI_UNIT(.MILLI.,.METRE.);",
            "#2=DIRECTION('Z',(0.,0.,1.));",
            "#3=DIRECTION('X',(1.,0.,0.));",
            "#5=CARTESIAN_POINT('O',(0.,0.,0.));",
            "#6=CARTESIAN_POINT('Z40',(0.,0.,40.));",
            "#10=AXIS2_PLACEMENT_3D('MapOrigin',#5,#2,#3);",
            "#11=AXIS2_PLACEMENT_3D('Tgt1',#5,#2,#3);",
            "#12=AXIS2_PLACEMENT_3D('Tgt2',#6,#2,#3);",
            "#200=ADVANCED_BREP_SHAPE_REPRESENTATION('LensTemplate',(#210),#99);",
            "#210=MANIFOLD_SOLID_BREP('LensBody',#211);",
            "#211=CLOSED_SHELL('',(#212));",
            "#212=VERTEX_POINT('',#213);",
            "#213=CARTESIAN_POINT('V',(5.,0.,1.));",
            "#220=REPRESENTATION_MAP(#10,#200);",
            "#221=MAPPED_ITEM('Inst1',#220,#11);",
            "#222=MAPPED_ITEM('Inst2',#220,#12);",
            "#100=SHAPE_REPRESENTATION('Asm',(#221,#222),#99);",
            "ENDSEC;",
            "END-ISO-10303-21;",
        ])
        r_mi = preview_step_bytes(step_mi.encode("ascii"))
        self.assertEqual(r_mi["assembly_transform_count"], 1)
        self.assertEqual(len(r_mi["assemblies"]), 2)
        self.assertEqual(r_mi["bounds"]["min"], [5.0, 0.0, 1.0])
        self.assertEqual(r_mi["bounds"]["max"], [5.0, 0.0, 41.0])
        self.assertEqual([a["name"] for a in r_mi["assemblies"]], ["Inst1", "Inst2"])

    def test_reasoning_effort_discovery_cache_and_preconnect_persistence(self):
        import asyncio
        import os
        from workbench_v2.acp_installer import get_cached_agent_models, save_agent_models
        from workbench_v2.agent_bridge import AgentChatManager
        from workbench_v2.agent_doctor import merge_acp_models, parse_antigravity_models

        parsed = parse_antigravity_models(
            "\n".join(
                [
                    "gemini-4-neon-xhigh\tGemini 4 Neon (XHigh)",
                    "gemini-4-neon-low\tGemini 4 Neon (Low)",
                    "gemini-4-neon-medium\tGemini 4 Neon (Medium)",
                    "gemini-4-neon-high\tGemini 4 Neon (High)",
                    "claude-opus-5-5-high\tClaude Opus 5.5 (High)",
                    "claude-opus-5-5-low\tClaude Opus 5.5 (Low)",
                    "claude-opus-5-5-medium\tClaude Opus 5.5 (Medium)",
                    "gemini-pro-orchestrator-neon\tOrchestrator (Neon)",
                    "gpt-oss-120b-medium\tGPT-OSS 120B (Medium)",
                ]
            )
        )
        by_id = {m["value"]: m for m in parsed}
        self.assertEqual(by_id["gemini-4-neon"].get("efforts"), ["low", "medium", "high", "xhigh"])
        self.assertEqual(by_id["claude-opus-5-5"].get("efforts"), ["low", "medium", "high"])
        self.assertNotIn("efforts", by_id["gemini-pro-orchestrator-neon"])
        self.assertNotIn("efforts", by_id["gpt-oss-120b-medium"])

        # Already-present base model gets enriched with efforts from legacy suffixed rows
        merged = merge_acp_models(
            [{"value": "gemini-4-neon", "name": "Gemini 4 Neon"}],
            [
                {"modelId": "gemini-4-neon-low", "name": "Gemini 4 Neon (Low)"},
                {"modelId": "gemini-4-neon-xhigh", "name": "Gemini 4 Neon (XHigh)"},
            ],
        )
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].get("efforts"), ["low", "xhigh"])

        cache_path = self.output_root / "effort_models_cache.json"
        save_agent_models("antigravity", parsed, "gemini-4-neon", cache_path=cache_path, preserve_richer_cache=True)
        # Cold-start partial update without efforts must preserve cached efforts
        save_agent_models(
            "antigravity",
            [{"value": "gemini-4-neon", "name": "Gemini 4 Neon"}],
            "gemini-4-neon",
            cache_path=cache_path,
            preserve_richer_cache=True,
        )
        cached, cur = get_cached_agent_models("antigravity", cache_path=cache_path)
        self.assertEqual(cur, "gemini-4-neon")
        cached_neon = next(m for m in cached if m["value"] == "gemini-4-neon")
        self.assertEqual(cached_neon.get("efforts"), ["low", "medium", "high", "xhigh"])

        # Mock ACP server verifying pre-connect effort preference & auto-apply on connect + model switch
        mock_script = self.output_root / "mock_effort_acp.py"
        mock_script.write_text(
            "\n".join(
                [
                    "import json, sys",
                    "cur_model = 'gemini-pro-orchestrator-neon'",
                    "cur_effort = 'high'",
                    "def build_opts():",
                    "    opts = [{",
                    "        'id': 'model', 'name': 'Model', 'category': 'model', 'type': 'select',",
                    "        'currentValue': cur_model,",
                    "        'options': [",
                    "            {'value': 'gemini-pro-orchestrator-neon', 'name': 'Orchestrator (Neon)'},",
                    "            {'value': 'gemini-4-neon', 'name': 'Gemini 4 Neon'},",
                    "        ],",
                    "    }]",
                    "    if cur_model == 'gemini-4-neon':",
                    "        opts.append({",
                    "            'id': 'thought_level', 'name': 'Thinking Level', 'category': 'thought_level', 'type': 'select',",
                    "            'currentValue': cur_effort,",
                    "            'options': [{'value': v, 'name': v.title()} for v in ('low', 'medium', 'high', 'xhigh')],",
                    "        })",
                    "    return opts",
                    "for line in sys.stdin:",
                    "    line = line.strip()",
                    "    if not line: continue",
                    "    req = json.loads(line)",
                    "    mid = req.get('id')",
                    "    m = req.get('method')",
                    "    p = req.get('params') or {}",
                    "    if m == 'initialize':",
                    "        res = {'protocolVersion': 1, 'agentInfo': {'name': 'mock-effort', 'version': '1.0'}}",
                    "    elif m == 'session/new':",
                    "        res = {'sessionId': 's-eff-1', 'configOptions': build_opts(), 'models': {'availableModels': [{'modelId': 'gemini-4-neon-xhigh', 'name': 'Gemini 4 Neon (XHigh)'}, {'modelId': 'gemini-4-neon-low', 'name': 'Gemini 4 Neon (Low)'}]}}",
                    "    elif m == 'session/set_config_option':",
                    "        cid = p.get('configId')",
                    "        val = p.get('value')",
                    "        if cid == 'model': cur_model = val",
                    "        elif cid == 'thought_level':",
                    "            if cur_model != 'gemini-4-neon':",
                    "                sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32602, 'message': 'no thought_level'}}) + '\\n')",
                    "                sys.stdout.flush()",
                    "                continue",
                    "            cur_effort = val",
                    "        res = {'configOptions': build_opts()}",
                    "    else:",
                    "        res = {}",
                    "    sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': res}) + '\\n')",
                    "    sys.stdout.flush()",
                ]
            ),
            encoding="utf-8",
        )

        class _DummyState:
            def read(self):
                return {"snapshot": None, "model_revision": 0}

        class _DummyEngine:
            state = _DummyState()

        mgr = AgentChatManager(ROOT, _DummyEngine(), self.output_root, model_cache_path=cache_path)

        async def _exercise():
            # 1. Pre-connect model + effort setting succeeds and synthesizes thought_level
            r_mod = await mgr.set_model("antigravity", "gemini-4-neon")
            self.assertEqual(r_mod["status"], "success")
            r_eff = await mgr.set_config_option("antigravity", "thought_level", "xhigh")
            self.assertEqual(r_eff["status"], "success")
            self.assertEqual(r_eff["preferred_config"].get("thought_level"), "xhigh")

            # Seed synthesized option lookup when local models exist in cache
            pre_state = mgr.get_state("antigravity")
            self.assertEqual(pre_state["preferred_config"].get("thought_level"), "xhigh")

            # 2. Connect to mock ACP starting on orchestrator -> switches to preferred gemini-4-neon -> applies saved xhigh
            prev_env = os.environ.get("OPTIFORGE_ACP_TEST_CMD")
            os.environ["OPTIFORGE_ACP_TEST_CMD"] = json.dumps([sys.executable, str(mock_script)])
            try:
                st = await mgr.connect("antigravity")
                self.assertTrue(st["session_alive"])
                self.assertEqual(st["current_model"], "gemini-4-neon")
                tl = next((o for o in st["config_options"] if o["id"] == "thought_level"), None)
                self.assertIsNotNone(tl)
                self.assertEqual(tl["currentValue"], "xhigh")

                # 3. Switch to Orchestrator (live ACP omits thought_level) then back to Gemini 4 Neon (restores xhigh)
                st_orch = await mgr.set_model("antigravity", "gemini-pro-orchestrator-neon")
                self.assertIsNone(next((o for o in st_orch["config_options"] if o["id"] == "thought_level"), None))
                st_back = await mgr.set_model("antigravity", "gemini-4-neon")
                tl_back = next((o for o in st_back["config_options"] if o["id"] == "thought_level"), None)
                self.assertIsNotNone(tl_back)
                self.assertEqual(tl_back["currentValue"], "xhigh")
            finally:
                await mgr.close()
                if prev_env is None:
                    os.environ.pop("OPTIFORGE_ACP_TEST_CMD", None)
                else:
                    os.environ["OPTIFORGE_ACP_TEST_CMD"] = prev_env

        asyncio.run(_exercise())

    def test_step_brep_wireframe_lines_semicircles_and_colors(self):
        from workbench_v2.cad_preview import preview_step_bytes

        # Minimal AP214 STEP with 2 solids:
        # - Solid 0 ("BARREL_6061"): 1 LINE + 1 full CIRCLE seam edge, styled slate (#334455)
        # - Solid 1 ("L01_H-FK61"): 1 semicircular CIRCLE (.T.) and 1 opposite-sense semicircular CIRCLE (.F.)
        step_src = "\n".join([
            "ISO-10303-21;",
            "HEADER;",
            "FILE_NAME('brep_wf.step','2026-12-05',(''),(''),'','','');",
            "FILE_SCHEMA(('AUTOMOTIVE_DESIGN'));",
            "ENDSEC;",
            "DATA;",
            "#1=CARTESIAN_POINT('O0',(0.,0.,0.));",
            "#2=CARTESIAN_POINT('O1',(10.,0.,0.));",
            "#3=CARTESIAN_POINT('P_TOP',(0.,10.,0.));",
            "#4=CARTESIAN_POINT('P_BOT',(0.,-10.,0.));",
            "#5=DIRECTION('AX',(1.,0.,0.));",
            "#6=DIRECTION('AY',(0.,1.,0.));",
            "#7=AXIS2_PLACEMENT_3D('CIR0',#1,#5,#6);",
            "#8=AXIS2_PLACEMENT_3D('CIR1',#2,#5,#6);",
            "#9=DIRECTION('LN',(1.,0.,0.));",
            "#10=VECTOR('',#9,10.);",
            "#11=VERTEX_POINT('',#1);",
            "#12=VERTEX_POINT('',#2);",
            "#13=VERTEX_POINT('',#3);",
            "#14=VERTEX_POINT('',#4);",
            "#15=LINE('',#1,#10);",
            "#16=CIRCLE('',#7,10.);",
            "#17=CIRCLE('',#8,5.);",
            "#20=EDGE_CURVE('',#11,#12,#15,.T.);",
            "#21=EDGE_CURVE('',#13,#13,#17,.T.);",
            "#22=EDGE_CURVE('',#13,#14,#16,.T.);",
            "#23=EDGE_CURVE('',#13,#14,#16,.F.);",
            "#30=ORIENTED_EDGE('',*,*,#20,.T.);",
            "#31=ORIENTED_EDGE('',*,*,#21,.T.);",
            "#32=ORIENTED_EDGE('',*,*,#22,.T.);",
            "#33=ORIENTED_EDGE('',*,*,#23,.T.);",
            "#40=EDGE_LOOP('',(#30,#31));",
            "#41=EDGE_LOOP('',(#32,#33));",
            "#50=FACE_OUTER_BOUND('',#40,.T.);",
            "#51=FACE_OUTER_BOUND('',#41,.T.);",
            "#60=PLANE('',#7);",
            "#61=PLANE('',#8);",
            "#70=ADVANCED_FACE('',(#50),#60,.T.);",
            "#71=ADVANCED_FACE('',(#51),#61,.T.);",
            "#80=CLOSED_SHELL('S0',(#70));",
            "#81=CLOSED_SHELL('S1',(#71));",
            "#90=MANIFOLD_SOLID_BREP('BARREL_6061',#80);",
            "#91=MANIFOLD_SOLID_BREP('L01_H-FK61',#81);",
            "#100=COLOUR_RGB('',0.2,0.2666667,0.3333333);",
            "#101=COLOUR_RGB('',0.28,0.72,0.98);",
            "#110=SURFACE_STYLE_FILL_AREA(#120);",
            "#111=SURFACE_STYLE_FILL_AREA(#121);",
            "#120=FILL_AREA_STYLE('',(#130));",
            "#121=FILL_AREA_STYLE('',(#131));",
            "#130=FILL_AREA_STYLE_COLOUR('',#100);",
            "#131=FILL_AREA_STYLE_COLOUR('',#101);",
            "#140=SURFACE_SIDE_STYLE('',(#110));",
            "#141=SURFACE_SIDE_STYLE('',(#111));",
            "#150=SURFACE_STYLE_USAGE(.BOTH.,#140);",
            "#151=SURFACE_STYLE_USAGE(.BOTH.,#141);",
            "#160=PRESENTATION_STYLE_ASSIGNMENT((#150));",
            "#161=PRESENTATION_STYLE_ASSIGNMENT((#151));",
            "#170=STYLED_ITEM('',(#160),#70);",
            "#171=STYLED_ITEM('',(#161),#71);",
            "ENDSEC;",
            "END-ISO-10303-21;",
        ])
        res = preview_step_bytes(step_src.encode("ascii"))
        self.assertEqual(res["edge_count"], 4)
        self.assertEqual(len(res["wireframe_polylines"]), 4)
        self.assertEqual([sc["name"] for sc in res["solid_colors"]], ["BARREL_6061", "L01_H-FK61"])
        self.assertEqual(res["solid_colors"][0]["color"], "#334455")
        self.assertEqual(res["solid_colors"][1]["color"], "#47b8fa")

        # Verify LINE, full CIRCLE, and both .T. (+Z) and .F. (-Z) semicircular arcs are captured
        kinds = [pl["kind"] for pl in res["wireframe_polylines"]]
        self.assertIn("line", kinds)
        self.assertEqual(kinds.count("circle"), 3)
        arc_t = next(pl for pl in res["wireframe_polylines"] if pl["solid"] == 1 and pl["pts"][len(pl["pts"]) // 2][2] > 5.0)
        arc_f = next(pl for pl in res["wireframe_polylines"] if pl["solid"] == 1 and pl["pts"][len(pl["pts"]) // 2][2] < -5.0)
        self.assertAlmostEqual(arc_t["pts"][len(arc_t["pts"]) // 2][2], 10.0, places=2)
        self.assertAlmostEqual(arc_f["pts"][len(arc_f["pts"]) // 2][2], -10.0, places=2)

    def test_step_analytic_brep_solid_mesh_tessellation(self):
        from workbench_v2.cad_preview import preview_step_bytes

        # 2 solids exercising CYLINDRICAL_SURFACE, CONICAL_SURFACE, SPHERICAL_SURFACE, and 2-loop annular PLANE
        step_src = "\n".join([
            "ISO-10303-21;",
            "HEADER;",
            "FILE_NAME('solid_mesh.step','2026-12-05',(''),(''),'','','');",
            "FILE_SCHEMA(('AUTOMOTIVE_DESIGN'));",
            "ENDSEC;",
            "DATA;",
            "#1=CARTESIAN_POINT('',(0.,0.,0.));",
            "#2=CARTESIAN_POINT('',(10.,0.,0.));",
            "#3=CARTESIAN_POINT('',(0.,10.,0.));",
            "#4=CARTESIAN_POINT('',(0.,-10.,0.));",
            "#5=CARTESIAN_POINT('',(10.,8.,0.));",
            "#6=CARTESIAN_POINT('',(10.,-8.,0.));",
            "#7=CARTESIAN_POINT('',(0.,5.,0.));",
            "#8=CARTESIAN_POINT('',(0.,-5.,0.));",
            "#9=DIRECTION('X',(1.,0.,0.));",
            "#10=DIRECTION('Y',(0.,1.,0.));",
            "#11=AXIS2_PLACEMENT_3D('',#1,#9,#10);",
            "#12=AXIS2_PLACEMENT_3D('',#2,#9,#10);",
            "#13=DIRECTION('SL',(1.,-0.2,0.));",
            "#14=VECTOR('',#13,10.2);",
            "#15=DIRECTION('SR',(1.,0.2,0.));",
            "#16=VECTOR('',#15,10.2);",
            "#20=VERTEX_POINT('',#3);",
            "#21=VERTEX_POINT('',#4);",
            "#22=VERTEX_POINT('',#5);",
            "#23=VERTEX_POINT('',#6);",
            "#24=VERTEX_POINT('',#7);",
            "#25=VERTEX_POINT('',#8);",
            "#30=CIRCLE('',#11,10.);",
            "#31=CIRCLE('',#12,8.);",
            "#32=CIRCLE('',#11,5.);",
            "#33=LINE('',#3,#14);",
            "#34=LINE('',#4,#16);",
            "#40=EDGE_CURVE('',#20,#21,#30,.T.);",
            "#41=EDGE_CURVE('',#20,#21,#30,.F.);",
            "#42=EDGE_CURVE('',#22,#23,#31,.T.);",
            "#43=EDGE_CURVE('',#22,#23,#31,.F.);",
            "#44=EDGE_CURVE('',#24,#25,#32,.T.);",
            "#45=EDGE_CURVE('',#24,#25,#32,.F.);",
            "#46=EDGE_CURVE('',#20,#22,#33,.T.);",
            "#47=EDGE_CURVE('',#21,#23,#34,.T.);",
            "#50=ORIENTED_EDGE('',*,*,#40,.T.);",
            "#51=ORIENTED_EDGE('',*,*,#41,.T.);",
            "#52=ORIENTED_EDGE('',*,*,#42,.T.);",
            "#53=ORIENTED_EDGE('',*,*,#43,.T.);",
            "#54=ORIENTED_EDGE('',*,*,#44,.T.);",
            "#55=ORIENTED_EDGE('',*,*,#45,.T.);",
            "#56=ORIENTED_EDGE('',*,*,#46,.T.);",
            "#57=ORIENTED_EDGE('',*,*,#47,.T.);",
            "#60=EDGE_LOOP('',(#50,#52,#56,#57));",
            "#61=EDGE_LOOP('',(#50,#51));",
            "#62=EDGE_LOOP('',(#54,#55));",
            "#63=EDGE_LOOP('',(#52,#53));",
            "#70=FACE_OUTER_BOUND('',#60,.T.);",
            "#71=FACE_OUTER_BOUND('',#61,.T.);",
            "#72=FACE_BOUND('',#62,.T.);",
            "#73=FACE_OUTER_BOUND('',#63,.T.);",
            "#80=CONICAL_SURFACE('C',#11,10.,0.19739556);",
            "#81=PLANE('P',#11);",
            "#82=SPHERICAL_SURFACE('S',#11,12.80624847);",
            "#83=CYLINDRICAL_SURFACE('CY',#11,8.);",
            "#90=ADVANCED_FACE('',(#70),#80,.T.);",
            "#91=ADVANCED_FACE('',(#71,#72),#81,.F.);",
            "#92=ADVANCED_FACE('',(#73),#82,.T.);",
            "#93=ADVANCED_FACE('',(#70),#83,.T.);",
            "#95=CLOSED_SHELL('',(#90,#91,#92,#93));",
            "#99=MANIFOLD_SOLID_BREP('ConeLens',#95);",
            "ENDSEC;",
            "END-ISO-10303-21;",
        ])
        res = preview_step_bytes(step_src.encode("ascii"))
        sm = res.get("solid_mesh")
        self.assertIsNotNone(sm)
        self.assertGreater(sm["triangle_count"], 120)
        self.assertEqual(len(sm["tris"]), sm["triangle_count"] * 3)
        self.assertEqual(len(sm["tri_solids"]), sm["triangle_count"])
        self.assertEqual(len(sm["verts"]), len(sm["norms"]))
        self.assertTrue(all(math.isfinite(v) for v in sm["verts"] + sm["norms"]))

    def test_desktop_service_file_self_healing_isolation_and_python_resolution(self):
        from workbench_v2.agent_bridge import ACP_PROMPT_TIMEOUT_S, build_optical_context
        from workbench_v2.agent_doctor import _resolve_python_executable
        from workbench_v2.app import (
            cleanup_v2_service_file,
            create_app,
            ensure_v2_service_file,
            write_v2_service_file,
        )

        self.assertGreaterEqual(ACP_PROMPT_TIMEOUT_S, 1200.0)
        resolved_py = _resolve_python_executable(ROOT)
        self.assertEqual(Path(resolved_py).resolve(), Path(sys.executable).resolve())

        svc_file = self.output_root / "isolated_service.json"
        write_v2_service_file("http://127.0.0.1:64197", "dead-tok", "dead-inst", svc_file)

        # Dead port in service.json is automatically healed back to the live instance
        healed = ensure_v2_service_file(
            "http://127.0.0.1:56375",
            "live-tok",
            "live-inst",
            svc_file,
            probe=lambda _url: False,
        )
        self.assertTrue(healed)
        saved = json.loads(svc_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["url"], "http://127.0.0.1:56375")
        self.assertEqual(saved["service_instance_id"], "live-inst")

        # Another genuinely alive workbench instance is never clobbered
        write_v2_service_file("http://127.0.0.1:59999", "other-tok", "other-inst", svc_file)
        not_clobbered = ensure_v2_service_file(
            "http://127.0.0.1:56375",
            "live-tok",
            "live-inst",
            svc_file,
            probe=lambda u: u == "http://127.0.0.1:59999",
        )
        self.assertFalse(not_clobbered)
        cleanup_v2_service_file("live-inst", svc_file)
        self.assertTrue(svc_file.is_file())
        cleanup_v2_service_file("other-inst", svc_file)
        self.assertFalse(svc_file.exists())

        # Custom service_file + ensure_credentials propagate through create_app -> detect_agents & ACP
        heal_calls = []
        custom_app = create_app(
            self.engine,
            output_root=self.output_root,
            token=self.token,
            service_url_provider=lambda: "http://127.0.0.1:56375",
            service_file=svc_file,
            ensure_credentials=lambda: (
                heal_calls.append(1),
                write_v2_service_file("http://127.0.0.1:56375", self.token, "live-inst", svc_file),
            )[-1],
            registry_path=self.output_root / "agent-registry.json",
            model_cache_path=self.output_root / "acp-models-cache.json",
        )
        with TestClient(custom_app) as client:
            det = client.get("/api/agents/detect", headers=self._headers()).json()
            self.assertGreaterEqual(len(heal_calls), 1)
            self.assertTrue(svc_file.is_file())
            snippet_env = det["mcp_bridge"]["snippet"]["mcpServers"]["optiforge"]["env"]
            self.assertEqual(Path(snippet_env["OPTIFORGE_SERVICE_FILE"]).resolve(), svc_file.resolve())
            self.assertNotIn("OPTIFORGE_SERVICE_URL", snippet_env)

        # Workflow specs, pending handoff tasks, and mcp_optiforge_* routing hint appear even with no loaded .zmx
        wf_ctx = build_optical_context(
            {"active_project": "opt_test", "snapshot": None},
            None,
            {
                "status": "success",
                "project_name": "opt_test",
                "stage": "awaiting_agent",
                "draft": {
                    "specs": {"efl_mm": 50, "f_number": 2.8},
                    "user_prompt": "50mm F/2.8 紧凑工业镜头",
                },
                "proposal": None,
                "tasks": [
                    {
                        "request_id": "req-opt-01",
                        "version": 1,
                        "kind": "initial_proposal",
                        "status": "pending",
                    }
                ],
            },
        )
        self.assertIn("mcp_optiforge_*", wf_ctx)
        self.assertIn("opt_test", wf_ctx)
        self.assertIn("efl_mm=50", wf_ctx)
        self.assertIn("req-opt-01", wf_ctx)

        # Human-readable display_text stays in user bubble while underlying protocol prompt reaches ACP agent
        mock_echo = self.output_root / "mock_acp_display_echo.py"
        mock_echo.write_text(
            "import json, sys\n"
            "for line in sys.stdin:\n"
            "    msg = json.loads(line)\n"
            "    mid = msg.get('id')\n"
            "    method = msg.get('method')\n"
            "    if method == 'initialize':\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'protocolVersion': 1}}) + '\\n')\n"
            "    elif method == 'session/new':\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'sessionId': 's-disp'}}) + '\\n')\n"
            "    elif method == 'session/prompt':\n"
            "        txt = msg['params']['prompt'][0]['text']\n"
            "        has_proto = 'zemax_claim_design_task' in txt\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'update': {'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': f'PROTO={has_proto}'}}}}) + '\\n')\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'stopReason': 'end_turn'}}) + '\\n')\n"
            "    sys.stdout.flush()\n",
            encoding="utf-8",
        )
        import os

        old_ov = os.environ.get("OPTIFORGE_ACP_TEST_CMD")
        os.environ["OPTIFORGE_ACP_TEST_CMD"] = json.dumps([sys.executable, str(mock_echo)])
        try:
            with TestClient(custom_app) as client:
                with client.websocket_connect(f"/ws/workbench?token={self.token}", headers={"Host": "127.0.0.1:8765"}) as ws:
                    ws.receive_json()
                    send_res = client.post(
                        "/api/agents/chat/send",
                        headers=self._headers(),
                        json={
                            "agent_id": "codex",
                            "prompt": "INTERNAL_PROTOCOL: call zemax_claim_design_task(request_id='req-1')",
                            "display_text": "请为工程「opt_test」检索初始结构并生成光学设计方案。",
                            "attach_context": False,
                        },
                    ).json()
                    self.assertEqual(send_res["user_message"]["content"], "请为工程「opt_test」检索初始结构并生成光学设计方案。")
                    self.assertNotIn("zemax_claim_design_task", send_res["user_message"]["content"])
                    for _ in range(15):
                        evt = ws.receive_json()
                        if evt.get("type") == "agent_chat_event" and evt.get("event") == "done":
                            self.assertEqual(evt["message"]["content"], "PROTO=True")
                            break
        finally:
            if old_ov is None:
                os.environ.pop("OPTIFORGE_ACP_TEST_CMD", None)
            else:
                os.environ["OPTIFORGE_ACP_TEST_CMD"] = old_ov

    def test_persistent_conversation_history_across_restarts_and_multi_thread_resume(self):
        import os

        mock_resume = self.output_root / "mock_acp_resume.py"
        mock_resume.write_text(
            "import json, sys\n"
            "seq = 0\n"
            "for line in sys.stdin:\n"
            "    msg = json.loads(line)\n"
            "    mid = msg.get('id')\n"
            "    method = msg.get('method')\n"
            "    if method == 'initialize':\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'protocolVersion': 1}}) + '\\n')\n"
            "    elif method == 'session/new':\n"
            "        seq += 1\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'sessionId': f's-hist-{seq}'}}) + '\\n')\n"
            "    elif method == 'session/prompt':\n"
            "        txt = msg['params']['prompt'][0]['text']\n"
            "        has_restored = '[历史会话上下文恢复' in txt\n"
            "        has_prior_turn = '双高斯初始焦距50mm' in txt\n"
            "        reply = f'RESTORED={has_restored};PRIOR={has_prior_turn}'\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'update': {'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': reply}}}}) + '\\n')\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'stopReason': 'end_turn'}}) + '\\n')\n"
            "    sys.stdout.flush()\n",
            encoding="utf-8",
        )

        hist_file = self.output_root / "workbench_service" / "agent_conversations.json"
        old_ov = os.environ.get("OPTIFORGE_ACP_TEST_CMD")
        os.environ["OPTIFORGE_ACP_TEST_CMD"] = json.dumps([sys.executable, str(mock_resume)])
        try:
            # First Desktop lifecycle: create Thread 1, then open New Chat and create Thread 2
            with TestClient(self.app) as client:
                client.post(
                    "/api/agents/model",
                    headers=self._headers(),
                    json={"agent_id": "codex", "model_id": "gpt-5.3-codex"},
                )
                with client.websocket_connect(f"/ws/workbench?token={self.token}", headers={"Host": "127.0.0.1:8765"}) as ws:
                    ws.receive_json()
                    s1 = client.post(
                        "/api/agents/chat/send",
                        headers=self._headers(),
                        json={"agent_id": "codex", "prompt": "设计双高斯初始焦距50mm镜头", "attach_context": False},
                    ).json()
                    thr1_id = s1["current_thread_id"]
                    self.assertTrue(thr1_id.startswith("thr_"))
                    for _ in range(15):
                        evt = ws.receive_json()
                        if evt.get("type") == "agent_chat_event" and evt.get("event") == "done":
                            break

                    # Start a non-destructive New Chat: Thread 1 stays saved while active view becomes empty
                    new_res = client.post(
                        "/api/agents/chat/new",
                        headers=self._headers(),
                        json={"agent_id": "codex"},
                    ).json()
                    self.assertEqual(new_res["messages"], [])
                    self.assertIsNone(new_res["current_thread_id"])
                    self.assertEqual(len(new_res["threads"]), 1)
                    self.assertEqual(new_res["threads"][0]["id"], thr1_id)

                    # Send message in Thread 2
                    s2 = client.post(
                        "/api/agents/chat/send",
                        headers=self._headers(),
                        json={"agent_id": "codex", "prompt": "第二个独立会话：检查公差灵敏度", "attach_context": False},
                    ).json()
                    thr2_id = s2["current_thread_id"]
                    self.assertNotEqual(thr2_id, thr1_id)
                    for _ in range(15):
                        evt = ws.receive_json()
                        if evt.get("type") == "agent_chat_event" and evt.get("event") == "done":
                            break

            self.assertTrue(hist_file.exists())
            # Simulate abrupt Windows window close mid-stream on Thread 2
            saved_disk = json.loads(hist_file.read_text(encoding="utf-8"))
            for t_obj in saved_disk["threads"]:
                if t_obj["id"] == thr2_id:
                    t_obj["messages"].append(
                        {
                            "id": "interrupted-1",
                            "role": "assistant",
                            "content": "半截输出内容",
                            "tool_calls": [{"id": "tc1", "title": "zemax_system_info", "status": "running"}],
                            "pending_permission": {"request_id": "p1"},
                            "status": "streaming",
                        }
                    )
            hist_file.write_text(json.dumps(saved_disk, ensure_ascii=False), encoding="utf-8")

            # Second Desktop lifecycle: brand-new app instance recovers threads, sanitizes streaming status, and resumes context
            restarted_app = create_app(
                self.engine,
                desktop_mode=True,
                output_root=self.output_root,
                token=self.token,
                registry_path=self.output_root / "agent-registry.json",
                model_cache_path=self.output_root / "acp-models-cache.json",
            )
            with TestClient(restarted_app) as client2:
                st = client2.get("/api/agents/chat/state?agent_id=codex", headers=self._headers()).json()
                self.assertEqual(st["current_thread_id"], thr2_id)
                self.assertEqual(st["current_model"], "gpt-5.3-codex")
                self.assertEqual(len(st["threads"]), 2)
                recovered_last = st["messages"][-1]
                self.assertEqual(recovered_last["id"], "interrupted-1")
                self.assertEqual(recovered_last["status"], "done")
                self.assertIsNone(recovered_last["pending_permission"])
                self.assertEqual(recovered_last["tool_calls"][0]["status"], "cancelled")

                # Switch back to Thread 1 and send a follow-up turn
                sel = client2.post(
                    "/api/agents/chat/select",
                    headers=self._headers(),
                    json={"agent_id": "codex", "thread_id": thr1_id},
                ).json()
                self.assertEqual(sel["current_thread_id"], thr1_id)
                self.assertIn("双高斯初始焦距50mm", sel["messages"][0]["content"])

                with client2.websocket_connect(f"/ws/workbench?token={self.token}", headers={"Host": "127.0.0.1:8765"}) as ws2:
                    ws2.receive_json()
                    # First resumed prompt on Thread 1 injects restored conversation block
                    client2.post(
                        "/api/agents/chat/send",
                        headers=self._headers(),
                        json={"agent_id": "codex", "prompt": "继续优化色差", "attach_context": False},
                    )
                    first_reply = ""
                    for _ in range(15):
                        evt = ws2.receive_json()
                        if evt.get("type") == "agent_chat_event" and evt.get("event") == "done":
                            first_reply = evt["message"]["content"]
                            break
                    self.assertEqual(first_reply, "RESTORED=True;PRIOR=True")

                    # Subsequent turn in the SAME live session does not re-inject the restored block
                    client2.post(
                        "/api/agents/chat/send",
                        headers=self._headers(),
                        json={"agent_id": "codex", "prompt": "再看场曲", "attach_context": False},
                    )
                    second_reply = ""
                    for _ in range(15):
                        evt = ws2.receive_json()
                        if evt.get("type") == "agent_chat_event" and evt.get("event") == "done":
                            second_reply = evt["message"]["content"]
                            break
                    self.assertEqual(second_reply, "RESTORED=False;PRIOR=False")

                # Delete Thread 2 and confirm only Thread 1 remains
                deleted = client2.post(
                    "/api/agents/chat/delete",
                    headers=self._headers(),
                    json={"agent_id": "codex", "thread_id": thr2_id},
                ).json()
                self.assertEqual([t["id"] for t in deleted["threads"]], [thr1_id])
        finally:
            if old_ov is None:
                os.environ.pop("OPTIFORGE_ACP_TEST_CMD", None)
            else:
                os.environ["OPTIFORGE_ACP_TEST_CMD"] = old_ov

    def test_engine_backend_provenance_across_health_session_and_agent_context(self):
        from workbench_v2.agent_bridge import build_optical_context

        optiland_app = create_app(
            self.engine,
            desktop_mode=True,
            engine_backend="optiland",
            output_root=self.output_root,
            token=self.token,
            registry_path=self.output_root / "agent-registry.json",
            model_cache_path=self.output_root / "acp-models-cache.json",
        )
        with TestClient(optiland_app) as client:
            h = client.get("/api/health", headers={"Host": "127.0.0.1:8765"}).json()
            s = client.get("/api/session", headers=self._headers()).json()
            self.assertEqual(h["engine"], "optiland")
            self.assertEqual(s["capabilities"]["engine_backend"], "optiland")

        opt_ctx = build_optical_context(
            {"active_project": "opt_test", "snapshot": None},
            None,
            None,
            engine_backend="optiland",
        )
        zmx_ctx = build_optical_context(
            {"active_project": "zmx_test", "snapshot": None},
            None,
            None,
            engine_backend="zemax",
        )
        self.assertIn("Optiland", opt_ctx)
        self.assertIn("Zemax OpticStudio", zmx_ctx)

    def test_hot_engine_switch_between_optiland_and_zemax(self):
        from unittest.mock import patch

        switch_engine = EngineWorker(registry={"zemax_design_workflow": lambda **_: {"status": "success"}}, native_enabled=True)
        try:
            app = create_app(
                switch_engine,
                desktop_mode=True,
                engine_backend="optiland",
                output_root=self.output_root,
                token=self.token,
                registry_path=self.output_root / "agent-registry.json",
                model_cache_path=self.output_root / "acp-models-cache.json",
            )
            with TestClient(app) as client:
                # 1. Unavailable Zemax is blocked cleanly (409) without disturbing Optiland
                with patch("core.zos_session.detect_zemax_installation", return_value={
                    "available": False, "pythonnet": False, "install_dir": None, "net_helper": None, "reason": "no clr",
                }):
                    st = client.get("/api/engine", headers=self._headers())
                    self.assertEqual(st.status_code, 200)
                    body = st.json()
                    self.assertEqual(body["engine_backend"], "optiland")
                    self.assertTrue(body["can_switch"])
                    z_item = next(e for e in body["engines"] if e["id"] == "zemax")
                    self.assertFalse(z_item["available"])

                    denied = client.post("/api/engine/switch", json={"engine": "zemax"}, headers=self._headers())
                    self.assertEqual(denied.status_code, 409)
                    self.assertEqual(denied.json()["code"], "ENGINE_UNAVAILABLE")
                    self.assertEqual(client.get("/api/health", headers={"Host": "127.0.0.1:8765"}).json()["engine"], "optiland")

                # 2. Available Zemax hot-swaps Optiland -> Zemax -> Optiland and broadcasts WS event
                with patch("core.zos_session.detect_zemax_installation", return_value={
                    "available": True, "pythonnet": True, "install_dir": r"C:\Zemax", "net_helper": r"C:\Zemax\ZOSAPI_NetHelper.dll", "reason": None,
                }):
                    with client.websocket_connect(
                        f"/ws/workbench?token={self.token}",
                        headers={"Host": "127.0.0.1:8765", "Origin": "http://127.0.0.1:8765"},
                    ) as ws:
                        hello = ws.receive_json()
                        self.assertEqual(hello["type"], "hello")
                        self.assertEqual(hello["capabilities"]["engine_backend"], "optiland")
                        self.assertTrue(hello["capabilities"]["engine_switch"])

                        r1 = client.post(
                            "/api/engine/switch",
                            json={"engine": "zemax", "preserve_model": False},
                            headers=self._headers(),
                        )
                        self.assertEqual(r1.status_code, 200)
                        d1 = r1.json()
                        self.assertTrue(d1["switched"])
                        self.assertEqual(d1["engine_backend"], "zemax")
                        self.assertEqual(d1["capabilities"]["engine_backend"], "zemax")
                        self.assertEqual(client.get("/api/health", headers={"Host": "127.0.0.1:8765"}).json()["engine"], "zemax")

                        # Drain WS until engine_switched arrives
                        seen_switched = None
                        for _ in range(5):
                            msg = ws.receive_json()
                            if msg.get("type") == "engine_switched":
                                seen_switched = msg
                                break
                        self.assertIsNotNone(seen_switched)
                        self.assertEqual(seen_switched["engine_backend"], "zemax")

                        # Switch back to built-in Optiland
                        r2 = client.post(
                            "/api/engine/switch",
                            json={"engine": "optiland", "preserve_model": False},
                            headers=self._headers(),
                        )
                        self.assertEqual(r2.status_code, 200)
                        d2 = r2.json()
                        self.assertTrue(d2["switched"])
                        self.assertEqual(d2["engine_backend"], "optiland")
                        self.assertEqual(client.get("/api/health", headers={"Host": "127.0.0.1:8765"}).json()["engine"], "optiland")
                        self.assertEqual(client.get("/api/session", headers=self._headers()).json()["capabilities"]["engine_backend"], "optiland")

            # 3. Demo mode disables engine switching (403)
            demo_app = create_app(
                switch_engine,
                desktop_mode=True,
                demo_mode=True,
                engine_backend="demo",
                output_root=self.output_root,
                token=self.token,
                registry_path=self.output_root / "agent-registry.json",
                model_cache_path=self.output_root / "acp-models-cache.json",
            )
            with TestClient(demo_app) as demo_client:
                s = demo_client.get("/api/session", headers=self._headers()).json()
                self.assertFalse(s["capabilities"]["engine_switch"])
                res = demo_client.post("/api/engine/switch", json={"engine": "optiland"}, headers=self._headers())
                self.assertEqual(res.status_code, 403)
                self.assertEqual(res.json()["code"], "ENGINE_SWITCH_DISABLED")
        finally:
            switch_engine.close()


if __name__ == "__main__":
    unittest.main()
