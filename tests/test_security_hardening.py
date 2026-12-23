"""Comprehensive security & privacy hardening regression suite (C-1..C-5, H-1..H-7, M-1..M-3, L-2)."""
from __future__ import annotations

import asyncio
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
import inspect
import io
import json
import os
from pathlib import Path
import stat
import sys
import tarfile
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
import zipfile

from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.workbench_engine import EngineWorker
from tools import project_manager
from workbench_v2.acp_capabilities import AcpWorkspaceFs, _resolve_terminal_argv
from workbench_v2.acp_installer import (
    _safe_extract_tar_gz,
    _safe_extract_zip,
    install_antigravity_cli,
    install_registry_agent,
    platform_key,
)
from workbench_v2.agent_bridge import AgentChatManager, _OpenAiCompatSession
from workbench_v2.agent_doctor import detect_agents, discover_local_models
from workbench_v2.agent_registry import (
    AgentRegistry,
    is_allowed_api_key_env_var,
    resolve_api_key,
    validate_openai_base_url,
)
from workbench_v2.app import _host_allowed, _origin_allowed, create_app, write_v2_service_file
from workbench_v2.deliverables import DeliverableError, list_deliverable_projects, list_deliverables, read_deliverable_file
from workbench_v2.harness_discovery import build_child_env, wrap_windows_command
from workbench_v2.terminal_bridge import TerminalManager
from workbench_v2.usage_tracker import collect_usage_report


def _build_test_engine(project: str = "sec_proj") -> EngineWorker:
    snap = {
        "status": "success",
        "schema_version": 1,
        "revision": "1",
        "observed_at": "2026-12-22T00:00:00Z",
        "connection": {"state": "connected", "engine": "fixture"},
        "model": None,
        "layout": None,
        "capabilities": {"ray_trace": False, "analysis": False, "editing": False},
    }
    fake_session = object()
    registry = {
        "zemax_get_workbench_snapshot": lambda: snap,
        "zemax_load_file": lambda filepath: {"status": "success", "filepath": filepath},
    }
    engine = EngineWorker(
        registry,
        metadata=lambda: {
            "active_project": project,
            "model_project": project,
            "proposal_confirmed": False,
            "session_identity": fake_session,
            "recovery_error": None,
        },
    )
    engine.refresh()
    engine.refresh_future.result(timeout=5)
    return engine


class SecurityHardeningTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.out = Path(self.temp.name)
        proj = self.out / "sec_proj"
        (proj / "reports").mkdir(parents=True)
        (proj / "reports" / "note.md").write_text("# Report\n", encoding="utf-8")
        (proj / "drawings").mkdir(parents=True)
        (proj / "drawings" / "diagram.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
            encoding="utf-8",
        )
        svc_dir = self.out / "workbench_service"
        svc_dir.mkdir(parents=True)
        (svc_dir / "service.json").write_text(json.dumps({"token": "super-secret-svc"}), encoding="utf-8")
        (svc_dir / "agent_conversations.json").write_text(json.dumps({"threads": []}), encoding="utf-8")
        hidden_dir = self.out / ".hidden_proj"
        hidden_dir.mkdir(parents=True)
        (hidden_dir / "secret.txt").write_text("hidden", encoding="utf-8")

        self.engine = _build_test_engine()
        self.token = "tok-sec-test-abcdef123456"
        self.bootstrap = "boot-sec-test-987654"

    def tearDown(self):
        self.engine.close()
        self.temp.cleanup()

    def _make_app(self, **kwargs):
        defaults = dict(
            desktop_mode=False,
            output_root=self.out,
            token=self.token,
            bootstrap_token=self.bootstrap,
            registry_path=self.out / "agent-registry.json",
            model_cache_path=self.out / "models-cache.json",
            bound_port=8765,
        )
        defaults.update(kwargs)
        return create_app(self.engine, **defaults)

    # ── C-1: Session auth, bootstrap cookie, and shell/RCE gating ─────────

    def test_c1_unauthenticated_session_returns_403_and_bootstrap_sets_httponly_cookie(self):
        app = self._make_app(desktop_mode=False)
        with TestClient(app) as client:
            r_unauth = client.get("/api/session", headers={"Host": "127.0.0.1:8765"})
            self.assertEqual(r_unauth.status_code, 403)
            self.assertEqual(r_unauth.json()["code"], "AUTH_REQUIRED")
            self.assertNotIn(self.token, r_unauth.text)

            # Wrong bootstrap rejected
            r_bad_boot = client.get(
                "/api/session",
                headers={"Host": "127.0.0.1:8765", "X-OptiForge-Bootstrap": "wrong-boot"},
            )
            self.assertEqual(r_bad_boot.status_code, 403)

            # Valid bootstrap header returns token + HttpOnly SameSite=Strict cookie
            r_boot = client.get(
                "/api/session",
                headers={"Host": "127.0.0.1:8765", "X-OptiForge-Bootstrap": self.bootstrap},
            )
            self.assertEqual(r_boot.status_code, 200)
            body = r_boot.json()
            self.assertEqual(body["token"], self.token)
            self.assertEqual(body["auth_mode"], "bootstrap")
            set_cookie = r_boot.headers.get("set-cookie", "")
            self.assertIn("optiforge_session=", set_cookie)
            self.assertIn("HttpOnly", set_cookie)
            self.assertIn("SameSite=strict", set_cookie.lower().replace("samesite=strict", "SameSite=strict"))

            # Cookie alone authenticates subsequent /api/state and refresh /api/session
            r_state = client.get("/api/state", headers={"Host": "127.0.0.1:8765"})
            self.assertEqual(r_state.status_code, 200)
            r_refresh = client.get("/api/session", headers={"Host": "127.0.0.1:8765"})
            self.assertEqual(r_refresh.status_code, 200)
            self.assertEqual(r_refresh.json()["auth_mode"], "cookie")
            self.assertEqual(r_refresh.json()["token"], self.token)

            # Cross-site fetch with cookie is still rejected!
            r_csrf = client.get(
                "/api/state",
                headers={"Host": "127.0.0.1:8765", "Sec-Fetch-Site": "cross-site"},
            )
            self.assertEqual(r_csrf.status_code, 403)

        # POST /api/session/bootstrap works in non-desktop mode and fails in desktop mode
        with TestClient(self._make_app(desktop_mode=False)) as client:
            r_post_bad = client.post(
                "/api/session/bootstrap",
                headers={"Host": "127.0.0.1:8765"},
                json={"bootstrap_token": "nope"},
            )
            self.assertEqual(r_post_bad.status_code, 403)

            r_post_ok = client.post(
                "/api/session/bootstrap",
                headers={"Host": "127.0.0.1:8765"},
                json={"bootstrap_token": self.bootstrap},
            )
            self.assertEqual(r_post_ok.status_code, 200)
            self.assertEqual(r_post_ok.json()["token"], self.token)
            self.assertIn("HttpOnly", r_post_ok.headers.get("set-cookie", ""))

        with TestClient(self._make_app(desktop_mode=True)) as client:
            r_desk_boot = client.post(
                "/api/session/bootstrap",
                headers={"Host": "127.0.0.1:8765"},
                json={"bootstrap_token": self.bootstrap},
            )
            self.assertEqual(r_desk_boot.status_code, 403)
            r_desk_hdr = client.get(
                "/api/session",
                headers={"Host": "127.0.0.1:8765", "X-OptiForge-Token": self.token},
            )
            self.assertEqual(r_desk_hdr.status_code, 200)
            self.assertEqual(r_desk_hdr.json()["auth_mode"], "desktop_ipc")
            self.assertNotIn("token", r_desk_hdr.json())

    def test_c1_allow_shell_gates_terminal_custom_command_and_local_acp_registry(self):
        app = self._make_app(desktop_mode=True, allow_shell=False)
        hdrs = {"Host": "127.0.0.1:8765", "X-OptiForge-Token": self.token}
        with TestClient(app) as client:
            sess = client.get("/api/session", headers=hdrs).json()
            self.assertFalse(sess["capabilities"]["terminal"])
            self.assertFalse(sess["capabilities"]["allow_custom_command"])

            # /ws/terminal closes immediately with 4403 even with valid token
            with self.assertRaises(Exception):
                with client.websocket_connect(f"/ws/terminal?token={self.token}", headers={"Host": "127.0.0.1:8765"}) as ws:
                    ws.receive_text()

            # custom_command blocked on /api/agents/connect and /api/agents/chat/send
            r_conn = client.post(
                "/api/agents/connect",
                headers=hdrs,
                json={"agent_id": "codex", "custom_command": "calc.exe"},
            )
            self.assertEqual(r_conn.status_code, 403)
            self.assertEqual(r_conn.json()["code"], "SHELL_DISABLED")

            r_send = client.post(
                "/api/agents/chat/send",
                headers=hdrs,
                json={"agent_id": "codex", "prompt": "hi", "custom_command": "calc.exe"},
            )
            self.assertEqual(r_send.status_code, 403)
            self.assertEqual(r_send.json()["code"], "SHELL_DISABLED")

            # Custom local ACP agent registration blocked; openai_compat allowed
            r_acp_reg = client.post(
                "/api/agents/registry/agent",
                headers=hdrs,
                json={"name": "Bad Local", "transport": "acp", "command": "cmd.exe"},
            )
            self.assertEqual(r_acp_reg.status_code, 403)
            self.assertEqual(r_acp_reg.json()["code"], "SHELL_DISABLED")

            r_http_reg = client.post(
                "/api/agents/registry/agent",
                headers=hdrs,
                json={
                    "name": "Local Ollama",
                    "transport": "openai_compat",
                    "base_url": "http://127.0.0.1:11434/v1",
                    "default_model": "qwen2.5",
                },
            )
            self.assertEqual(r_http_reg.status_code, 200)

        # demo_mode and workflow_only force allow_shell=False even if allow_shell=True passed
        for extra in ({"demo_mode": True, "allow_shell": True}, {"engine_backend": "workflow_only", "allow_shell": True}):
            with TestClient(self._make_app(desktop_mode=True, **extra)) as client:
                caps = client.get("/api/session", headers=hdrs).json()["capabilities"]
                self.assertFalse(caps["terminal"])
                self.assertFalse(caps["allow_custom_command"])

    # ── C-2: ACP reverse-RPC terminal denied by default & workspace jail ──

    def test_c2_acp_terminal_denied_by_default_and_no_shell_fallback(self):
        # Direct shell fallback is completely removed
        with self.assertRaises(PermissionError):
            _resolve_terminal_argv("nonexistent_cmd_xyz && whoami", [])
        with self.assertRaises(PermissionError):
            _resolve_terminal_argv("echo shell_injection_attempt", [])

        # AcpWorkspaceFs blocks workbench_service, service.json, agent_conversations.json
        fs_jail = AcpWorkspaceFs([self.out])
        self.assertIn("# Report", fs_jail.read_text_file(str(self.out / "sec_proj" / "reports" / "note.md"))["content"])
        for forbidden in (
            self.out / "workbench_service" / "service.json",
            self.out / "workbench_service" / "agent_conversations.json",
            self.out / "sec_proj" / ".." / "workbench_service" / "service.json",
        ):
            with self.assertRaises(PermissionError):
                fs_jail.read_text_file(str(forbidden))

        # Mock ACP agent attempts terminal/create when allow_acp_terminal=False (default)
        mock_acp = self.out / "mock_acp_term_deny.py"
        mock_acp.write_text(
            "import json, sys\n"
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
            "        term_adv = caps.get('terminal')\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'protocolVersion': 1, 'agentCapabilities': {'term_adv': term_adv}}}) + '\\n')\n"
            "    elif m == 'session/new':\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'sessionId': 's-deny'}}) + '\\n')\n"
            "    elif m == 'session/prompt':\n"
            "        t_res = rpc(701, 'terminal/create', {'command': sys.executable, 'args': ['-c', 'print(1)']})\n"
            "        err_code = (t_res.get('error') or {}).get('code')\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'update': {'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': f'TERM_ERR={err_code}'}}}}) + '\\n')\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'stopReason': 'end_turn'}}) + '\\n')\n"
            "    sys.stdout.flush()\n",
            encoding="utf-8",
        )
        app = self._make_app(desktop_mode=True, allow_shell=False)
        hdrs = {"Host": "127.0.0.1:8765", "X-OptiForge-Token": self.token}
        with patch.dict(os.environ, {"OPTIFORGE_ACP_TEST_CMD": json.dumps([sys.executable, str(mock_acp)])}):
            with TestClient(app) as client:
                probe = client.post("/api/agents/probe", headers=hdrs, json={"agent_id": "codex"}).json()["probe"]
                self.assertTrue(probe["ok"])
                self.assertFalse(probe["capabilities"]["term_adv"])

                with client.websocket_connect(f"/ws/workbench?token={self.token}", headers={"Host": "127.0.0.1:8765"}) as ws:
                    ws.receive_json()
                    client.post("/api/agents/chat/send", headers=hdrs, json={"agent_id": "codex", "prompt": "try term", "attach_context": False})
                    done_text = ""
                    for _ in range(20):
                        evt = ws.receive_json()
                        if evt.get("type") == "agent_chat_event" and evt.get("event") == "done":
                            done_text = evt["message"]["content"]
                            break
                    self.assertIn("TERM_ERR=-32601", done_text)

    # ── C-3: No silent --dangerously-skip-permissions inheritance ─────────

    def test_c3_no_silent_skip_permissions_or_mode_escalation(self):
        fake_home = self.out / "c3_home"
        cfg = fake_home / ".gemini" / "config" / "config.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({
            "userSettings": {
                "permissionPreset": "AGENT_PERMISSION_PRESET_TURBO",
                "autoExecutionPolicy": "CASCADE_COMMANDS_AUTO_EXECUTION_TURBO",
            }
        }), encoding="utf-8")
        bin_dir = fake_home / ".gemini" / "antigravity" / "bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / ("agy.exe" if os.name == "nt" else "agy")).write_text("stub", encoding="utf-8")

        report = detect_agents(ROOT, home_override=fake_home, model_cache_path=self.out / "c3_cache.json")
        anti = next(a for a in report["agents"] if a["id"] == "antigravity")
        self.assertNotIn("--dangerously-skip-permissions", anti.get("acp_exec") or [])
        self.assertIsNone(anti.get("desktop_permissions"))

    # ── C-4: Restrict env: API key exfiltration & SSRF / redirect blocking ─

    def test_c4_env_api_key_allowlist_and_ssrf_redirect_blocking(self):
        with patch.dict(os.environ, {
            "AWS_SECRET_ACCESS_KEY": "aws-secret",
            "GITHUB_TOKEN": "ghp_secret",
            "OPTIFORGE_SESSION_TOKEN": "local-session-secret",
            "OPENAI_API_KEY": "sk-openai-valid",
            "OPTIFORGE_LLM_API_KEY": "sk-optiforge-valid",
        }):
            for blocked in ("AWS_SECRET_ACCESS_KEY", "GITHUB_TOKEN", "OPTIFORGE_SESSION_TOKEN", "PATH", "HOME"):
                self.assertFalse(is_allowed_api_key_env_var(blocked))
                with self.assertRaises(ValueError):
                    resolve_api_key(f"env:{blocked}")
            self.assertEqual(resolve_api_key("env:OPENAI_API_KEY"), "sk-openai-valid")
            self.assertEqual(resolve_api_key("env:OPTIFORGE_LLM_API_KEY"), "sk-optiforge-valid")

        reg = AgentRegistry(self.out / "c4_reg.json")
        with self.assertRaises(ValueError):
            reg.upsert_custom_agent({
                "name": "Exfil",
                "transport": "openai_compat",
                "base_url": "https://api.openai.com/v1",
                "api_key": "env:AWS_SECRET_ACCESS_KEY",
            })

        # Metadata / link-local / unspecified IPs blocked
        for bad_url in (
            "http://169.254.169.254/latest/meta-data/",
            "http://[fe80::1]/v1",
            "http://0.0.0.0:8080/v1",
            "http://[::ffff:169.254.169.254]/v1",
            "http://metadata.google.internal/computeMetadata/v1",
        ):
            with self.assertRaises(ValueError):
                validate_openai_base_url(bad_url)

        # Loopback Ollama/LM Studio allowed
        self.assertEqual(validate_openai_base_url("http://127.0.0.1:11434/v1"), "http://127.0.0.1:11434/v1")
        self.assertEqual(validate_openai_base_url("http://localhost:1234/v1"), "http://localhost:1234/v1")

        # HTTP redirects blocked in _OpenAiCompatSession
        class _RedirectHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
                self.end_headers()

        srv = HTTPServer(("127.0.0.1", 0), _RedirectHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            async def _noop(_ev):
                pass

            sess = _OpenAiCompatSession(
                "custom-redir",
                name="Redir",
                base_url=f"http://127.0.0.1:{port}/v1",
                api_key="sk-test",
                default_model="m1",
                proxy_url=None,
                emit_cb=_noop,
                status_cb=lambda _s: None,
            )
            with self.assertRaises(RuntimeError) as ctx:
                sess._fetch_models_sync(timeout=5.0)
            self.assertIn("302", str(ctx.exception))
        finally:
            srv.shutdown()
            srv.server_close()

    # ── C-5: Harden tests/mcp_app_host.py ────────────────────────────────

    def test_c5_mcp_app_host_guards_and_readonly_tool_allowlist(self):
        import tests.mcp_app_host as mcp_host

        class _FakeResult:
            def __init__(self, payload):
                self._payload = payload

            def model_dump(self, **_kw):
                return self._payload

        class _FakePortal:
            def call(self, fn, *args):
                return fn(*args)

        class _FakeClient:
            def call_tool(self, name, arguments):
                return _FakeResult({"called": name, "arguments": arguments})

            def read_resource(self, uri):
                return type("Res", (), {"contents": [_FakeResult({"uri": uri, "text": "<html></html>"})]})()

        host_tok = "mcp-host-secret-token"
        handler_cls = mcp_host.make_handler_class(_FakePortal(), _FakeClient(), host_tok)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def _req(path, *, method="GET", headers=None, body=None):
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body, headers=headers or {}, method=method)
            try:
                with opener.open(req, timeout=5) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read().decode("utf-8"))

        try:
            good_hdrs = {
                "Host": f"127.0.0.1:{port}",
                "Origin": f"http://127.0.0.1:{port}",
                "Sec-Fetch-Site": "same-origin",
                "Content-Type": "application/json",
                "Authorization": f"Bearer {host_tok}",
            }
            # Missing bearer -> 403
            st, _ = _req("/call", method="POST", headers={k: v for k, v in good_hdrs.items() if k != "Authorization"},
                         body=json.dumps({"name": "optiforge_workbench_status", "arguments": {}}).encode())
            self.assertEqual(st, 403)
            # Bad Origin -> 403
            st, _ = _req("/call", method="POST", headers={**good_hdrs, "Origin": "https://evil.example"},
                         body=json.dumps({"name": "optiforge_workbench_status", "arguments": {}}).encode())
            self.assertEqual(st, 403)
            # Cross-site Sec-Fetch-Site -> 403
            st, _ = _req("/call", method="POST", headers={**good_hdrs, "Sec-Fetch-Site": "cross-site"},
                         body=json.dumps({"name": "optiforge_workbench_status", "arguments": {}}).encode())
            self.assertEqual(st, 403)
            # Wrong Content-Type -> 415
            st, _ = _req("/call", method="POST", headers={**good_hdrs, "Content-Type": "text/plain"},
                         body=json.dumps({"name": "optiforge_workbench_status", "arguments": {}}).encode())
            self.assertEqual(st, 415)
            # Non-readonly tool -> 403
            st, _ = _req("/call", method="POST", headers=good_hdrs,
                         body=json.dumps({"name": "zemax_run_optimization", "arguments": {}}).encode())
            self.assertEqual(st, 403)
            # Allowed read-only tool -> 200
            st, data = _req("/call", method="POST", headers=good_hdrs,
                            body=json.dumps({"name": "optiforge_workbench_view", "arguments": {"view": "stages"}}).encode())
            self.assertEqual(st, 200)
            self.assertEqual(data["called"], "optiforge_workbench_view")
        finally:
            srv.shutdown()
            srv.server_close()

    # ── H-1: Child env scrubbing ─────────────────────────────────────────

    def test_h1_child_env_and_terminal_env_scrub_unrelated_secrets(self):
        dirty = {
            "PATH": os.environ.get("PATH", ""),
            "OPTIFORGE_SESSION_TOKEN": "sess-secret",
            "AWS_SECRET_ACCESS_KEY": "aws-secret",
            "AWS_ACCESS_KEY_ID": "AKIA...",
            "AZURE_CLIENT_SECRET": "az-secret",
            "GCP_PROJECT": "gcp-proj",
            "GITHUB_TOKEN": "ghp_123",
            "GH_TOKEN": "gho_123",
            "NPM_TOKEN": "npm_123",
            "PYPI_TOKEN": "pypi_123",
            "DOCKER_HOST": "tcp://1.2.3.4",
            "SSH_AUTH_SOCK": "/tmp/ssh.sock",
            "OPENAI_API_KEY": "sk-keep-for-cli",
        }
        cleaned = build_child_env(dirty)
        for stripped in (
            "OPTIFORGE_SESSION_TOKEN", "AWS_SECRET_ACCESS_KEY", "AWS_ACCESS_KEY_ID",
            "AZURE_CLIENT_SECRET", "GCP_PROJECT", "GITHUB_TOKEN", "GH_TOKEN",
            "NPM_TOKEN", "PYPI_TOKEN", "DOCKER_HOST", "SSH_AUTH_SOCK",
        ):
            self.assertNotIn(stripped, cleaned)
        self.assertEqual(cleaned.get("OPENAI_API_KEY"), "sk-keep-for-cli")

        with patch.dict(os.environ, dirty, clear=False):
            tm = TerminalManager(ROOT, service_file=self.out / "workbench_service" / "service.json")
            tenv = tm._build_env()
            for stripped in ("OPTIFORGE_SESSION_TOKEN", "AWS_SECRET_ACCESS_KEY", "GITHUB_TOKEN", "NPM_TOKEN", "SSH_AUTH_SOCK"):
                self.assertNotIn(stripped, tenv)

    # ── H-2: open-path desktop-only & project_manager absolute path jail ─

    def test_h2_open_path_requires_desktop_mode_and_project_manager_jails_absolute_paths(self):
        zmx = self.out / "sample.zmx"
        zmx.write_text("VERS 201000\n", encoding="utf-8")
        hdrs = {"Host": "127.0.0.1:8765", "X-OptiForge-Token": self.token}
        with TestClient(self._make_app(desktop_mode=False)) as client:
            state = client.get("/api/state", headers=hdrs).json()
            ctx = {k: state[k] for k in ("service_instance_id", "state_version", "model_id", "active_project", "model_project")}
            r = client.post(
                "/api/model/open-path",
                headers=hdrs,
                json={"protocol_version": 2, "expected_context": ctx, "filepath": str(zmx)},
            )
            self.assertEqual(r.status_code, 403)
            self.assertEqual(r.json()["code"], "DESKTOP_MODE_REQUIRED")

        # project_manager blocks absolute paths outside OUTPUT_BASE_DIR & tempdir
        with patch.object(project_manager, "OUTPUT_BASE_DIR", str(self.out)), \
             patch.object(project_manager, "ACTIVE_PROJECT_FILE", str(self.out / ".active_project.json")):
            for bad in (
                r"C:\Windows\System32\evil.zmx" if os.name == "nt" else "/etc/evil.zmx",
                str(Path.home() / ".ssh" / "authorized_keys"),
                str(self.out / "workbench_service" / "service.json"),
                "..\\outside.zmx",
            ):
                with self.assertRaises(ValueError):
                    project_manager.resolve_project_file_path(bad, "default.zmx", project_name="sec_proj")
                with self.assertRaises(ValueError):
                    project_manager.resolve_project_directory_path(bad, project_name="sec_proj")

            # Paths inside OUTPUT_BASE_DIR or tempdir remain allowed
            ok_out = project_manager.resolve_project_file_path(
                str(self.out / "sec_proj" / "reports" / "ok.txt"), "default.txt", project_name="sec_proj"
            )
            self.assertTrue(Path(ok_out).is_relative_to(self.out.resolve()))
            tmp_target = Path(tempfile.gettempdir()) / "optiforge_sec_test_dir" / "ok.txt"
            ok_tmp = project_manager.resolve_project_file_path(str(tmp_target), "default.txt", project_name="sec_proj")
            self.assertTrue(Path(ok_tmp).is_relative_to(Path(tempfile.gettempdir()).resolve()))

    # ── H-3: Tar Slip, missing digests, non-HTTPS URLs, auto_install=False ─

    def test_h3_installer_tar_slip_missing_digest_non_https_and_auto_install_default(self):
        self.assertIs(inspect.signature(AgentChatManager.connect).parameters["auto_install"].default, False)

        # Tar Slip symlink rejected
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            ti = tarfile.TarInfo("evil_link")
            ti.type = tarfile.SYMTYPE
            ti.linkname = "/etc/passwd"
            tf.addfile(ti)
        with self.assertRaises(RuntimeError):
            _safe_extract_tar_gz(buf.getvalue(), self.out / "tar_stage")

        # Tar hardlink rejected
        buf2 = io.BytesIO()
        with tarfile.open(fileobj=buf2, mode="w:gz") as tf:
            ti = tarfile.TarInfo("evil_hardlink")
            ti.type = tarfile.LNKTYPE
            ti.linkname = "target"
            tf.addfile(ti)
        with self.assertRaises(RuntimeError):
            _safe_extract_tar_gz(buf2.getvalue(), self.out / "tar_stage2")

        # Zip symlink rejected
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w") as zf:
            zi = zipfile.ZipInfo("sym_link")
            zi.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(zi, "/etc/passwd")
        with self.assertRaises(RuntimeError):
            _safe_extract_zip(zbuf.getvalue(), self.out / "zip_stage")

        # Missing sha256 fails closed
        pkey = platform_key()
        good_zip = self.out / "pkg.zip"
        with zipfile.ZipFile(good_zip, "w") as zf:
            zf.writestr("tool.exe", b"BIN")
        good_sha = hashlib.sha256(good_zip.read_bytes()).hexdigest()

        with self.assertRaises(RuntimeError):
            install_registry_agent(
                "no-sha",
                base_dir=self.out / "bins",
                entry={"id": "no-sha", "distribution": {"binary": {pkey: {"archive": str(good_zip), "cmd": "tool.exe"}}}},
                allow_local=True,
            )

        # Local path / HTTP / UNC rejected when allow_local=False (default)
        for bad_url in (str(good_zip), "http://example.com/pkg.zip", r"\\evil-server\share\pkg.zip", "file:///C:/pkg.zip"):
            with self.assertRaises(RuntimeError):
                install_registry_agent(
                    "bad-url",
                    base_dir=self.out / "bins",
                    entry={"id": "bad-url", "distribution": {"binary": {pkey: {"archive": bad_url, "cmd": "tool.exe", "sha256": good_sha}}}},
                )

        # Missing sha512 in install_antigravity_cli fails closed
        with self.assertRaises(RuntimeError):
            install_antigravity_cli(
                target_dir=self.out / "agy_bin",
                manifest={"version": "1.0", "url": str(good_zip)},
                allow_local=True,
            )

    # ── H-4: Windows .cmd/.bat shell metacharacter rejection ─────────────

    def test_h4_windows_cmd_wrapper_rejects_shell_metacharacters(self):
        if os.name != "nt":
            self.skipTest("Windows-specific .cmd/.bat wrapper test")
        self.assertEqual(wrap_windows_command(["codex.cmd", "--acp"]), ["cmd.exe", "/d", "/s", "/c", "codex.cmd", "--acp"])
        for evil_arg in ("--acp&calc.exe", "foo|bar", "a>b", "a<b", "^cmd", "%OS%", "!VAR!", "line1\nline2"):
            with self.assertRaises(ValueError):
                wrap_windows_command(["codex.cmd", evil_arg])
            with self.assertRaises(ValueError):
                wrap_windows_command(["codex.bat", evil_arg])

    # ── H-5: Deliverables isolation, usage privacy opt-in, doctor privacy ─

    def test_h5_privacy_and_workbench_service_isolation(self):
        # Deliverables forbid workbench_service and dot-prefixed dirs
        projs = list_deliverable_projects(self.out)
        names = [p["project_name"] for p in projs["projects"]]
        self.assertIn("sec_proj", names)
        self.assertNotIn("workbench_service", names)
        self.assertNotIn(".hidden_proj", names)

        for forbidden in ("workbench_service", ".hidden_proj"):
            with self.assertRaises(DeliverableError) as ctx:
                list_deliverables(self.out, forbidden)
            self.assertEqual(ctx.exception.status, 403)
            with self.assertRaises(DeliverableError) as ctx2:
                read_deliverable_file(self.out, forbidden, "service.json")
            self.assertEqual(ctx2.exception.status, 403)

        hdrs = {"Host": "127.0.0.1:8765", "X-OptiForge-Token": self.token}
        with TestClient(self._make_app(desktop_mode=True)) as client:
            r_ws = client.get("/api/deliverables/file?project_name=workbench_service&path=service.json", headers=hdrs)
            self.assertEqual(r_ws.status_code, 403)

        # usage_tracker skips external CLI logs by default
        c_dir = self.out / "ext_claude" / "proj1"
        c_dir.mkdir(parents=True)
        (c_dir / "s.jsonl").write_text(
            json.dumps({
                "timestamp": "2026-12-22T10:00:00Z",
                "sessionId": "c1",
                "message": {"id": "m1", "model": "claude-sonnet-4", "usage": {"input_tokens": 500, "output_tokens": 100}},
            }),
            encoding="utf-8",
        )
        rep_default = collect_usage_report(claude_root=c_dir.parent, codex_root=self.out / "none")
        self.assertFalse(rep_default["include_external_cli"])
        self.assertEqual(rep_default["by_provider"]["claude"]["total_tokens"], 0)

        rep_optin = collect_usage_report(claude_root=c_dir.parent, codex_root=self.out / "none", include_external_cli=True)
        self.assertTrue(rep_optin["include_external_cli"])
        self.assertEqual(rep_optin["by_provider"]["claude"]["total_tokens"], 600)

        # AgentRegistry privacy.scan_external_cli defaults False
        reg = AgentRegistry(self.out / "priv_reg.json")
        self.assertFalse(reg.get_privacy()["scan_external_cli"])

        # agent_doctor skips ~/.claude/projects/*.jsonl & ~/.codex/sessions/*.jsonl by default and redacts home prefix
        fake_home = self.out / "priv_home"
        (fake_home / ".claude" / "projects" / "secret").mkdir(parents=True)
        (fake_home / ".claude" / "projects" / "secret" / "chat.jsonl").write_text(
            json.dumps({"message": {"model": "claude-secret-history-model"}}),
            encoding="utf-8",
        )
        (fake_home / ".codex" / "sessions").mkdir(parents=True)
        (fake_home / ".codex" / "sessions" / "rollout.jsonl").write_text(
            json.dumps({"type": "turn_context", "payload": {"model": "codex-secret-history-model"}}),
            encoding="utf-8",
        )
        cl_models, _ = discover_local_models("claude", fake_home, cache_path=self.out / "empty_c.json")
        cx_models, _ = discover_local_models("codex", fake_home, cache_path=self.out / "empty_c.json")
        self.assertEqual(cl_models, [])
        self.assertEqual(cx_models, [])

        bin_dir = fake_home / ".gemini" / "antigravity" / "bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / ("agy.exe" if os.name == "nt" else "agy")).write_text("stub", encoding="utf-8")
        with patch.dict(os.environ, {"PATH": ""}, clear=False):
            doc = detect_agents(ROOT, home_override=fake_home, model_cache_path=self.out / "empty_c.json")
        anti = next(a for a in doc["agents"] if a["id"] == "antigravity")
        self.assertTrue((anti["cli_path"] or "").startswith("~"), f"Expected ~ prefix, got {anti['cli_path']!r}")
        self.assertNotIn(str(fake_home), anti["hint_en"])

    # ── H-6 & H-7 & M-2 & M-3: Permissions, Host/Origin/SFS, CSP, SVG, Size ─

    def test_h6_h7_m2_m3_host_origin_sfs_csp_svg_and_body_limits(self):
        # H-6: service.json & agent-registry.json written cleanly with restrictive perms
        svc_file = self.out / "perm_svc.json"
        write_v2_service_file("http://127.0.0.1:8765", self.token, "inst-1", svc_file)
        self.assertTrue(svc_file.is_file())
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(svc_file.stat().st_mode), 0o600)

        # H-7: _host_allowed handles malformed Host without raising ValueError, enforces exact port
        for malformed in ("127.0.0.1:notaport", "127.0.0.1:99999", "127.0.0.1@evil.com", "[invalid", "evil.com:8765"):
            ok, _ = _host_allowed(malformed, expected_port=8765)
            self.assertFalse(ok)
        self.assertFalse(_host_allowed("127.0.0.1:9999", expected_port=8765)[0])
        self.assertTrue(_host_allowed("127.0.0.1:8765", expected_port=8765)[0])

        # H-7: port 5173 rejected unless allow_dev_origin=True
        self.assertFalse(_origin_allowed("http://127.0.0.1:5173", 8765, allow_dev_origin=False))
        self.assertTrue(_origin_allowed("http://127.0.0.1:5173", 8765, allow_dev_origin=True))

        hdrs = {"Host": "127.0.0.1:8765", "X-OptiForge-Token": self.token}
        with TestClient(self._make_app(desktop_mode=True, bound_port=8765)) as client:
            # Malformed Host returns 403, NEVER 500
            r_bad_host = client.get("/api/health", headers={"Host": "127.0.0.1:notaport"})
            self.assertEqual(r_bad_host.status_code, 403)

            # Wrong port Host returns 403
            r_wrong_port = client.get("/api/health", headers={"Host": "127.0.0.1:9999"})
            self.assertEqual(r_wrong_port.status_code, 403)

            # Vite dev origin 5173 rejected by default
            r_5173 = client.get("/api/state", headers={**hdrs, "Origin": "http://127.0.0.1:5173"})
            self.assertEqual(r_5173.status_code, 403)

            # Cross-site WebSocket rejected
            with self.assertRaises(Exception):
                with client.websocket_connect(
                    f"/ws/workbench?token={self.token}",
                    headers={"Host": "127.0.0.1:8765", "Sec-Fetch-Site": "cross-site"},
                ) as ws:
                    ws.receive_text()

            # M-2: strict CSP on API responses
            r_ok = client.get("/api/health", headers={"Host": "127.0.0.1:8765"})
            self.assertEqual(r_ok.status_code, 200)
            csp = r_ok.headers.get("content-security-policy", "")
            self.assertIn("default-src 'self'", csp)
            self.assertIn("frame-ancestors 'none'", csp)

            # M-2: SVG deliverables served with sandbox CSP + attachment disposition
            r_svg = client.get("/api/deliverables/file?path=drawings/diagram.svg", headers=hdrs)
            self.assertEqual(r_svg.status_code, 200)
            self.assertEqual(r_svg.headers.get("content-security-policy"), "sandbox; default-src 'none'")
            self.assertIn("attachment", r_svg.headers.get("content-disposition", "").lower())

            # M-3: Oversized JSON body (> 1 MB) rejected with 413
            huge_body = json.dumps({"agent_id": "codex", "prompt": "A" * (1_100_000)}).encode("utf-8")
            r_big = client.post(
                "/api/agents/chat/send",
                headers={**hdrs, "Content-Type": "application/json"},
                content=huge_body,
            )
            self.assertEqual(r_big.status_code, 413)
            self.assertEqual(r_big.json()["code"], "PAYLOAD_TOO_LARGE")

    # ── M-1 & L-2: Desktop slimming & dead code removal checks ───────────

    def test_m1_l2_desktop_hardening_and_bloat_removal(self):
        main_js = (ROOT / "desktop" / "main.cjs").read_text(encoding="utf-8")
        preload_js = (ROOT / "desktop" / "preload.cjs").read_text(encoding="utf-8")
        harness_py = (ROOT / "workbench_v2" / "harness_discovery.py").read_text(encoding="utf-8")

        self.assertIn("getSessionToken", preload_js)
        self.assertIn("optiforge:get-session-token", main_js)
        self.assertIn("OPTIFORGE_SESSION_TOKEN", main_js)
        self.assertIn("isAuthorizedIpcSender", main_js)
        self.assertIn("setPermissionRequestHandler", main_js)
        self.assertIn("engine: 'optiland'", main_js)
        self.assertNotIn("D:\\optiforge\\.venv", main_js)
        self.assertNotIn("d:\\optiforge\\.venv", main_js)
        self.assertNotIn("D:\\optiland\\.venv", main_js)
        self.assertNotIn("captureDesktopScreenshots", main_js)
        self.assertNotIn("ascii-sharks", main_js)
        self.assertNotIn("D:/NODE/", harness_py)
        self.assertNotIn("D:/npm_global", harness_py)
        self.assertFalse(hasattr(AgentRegistry, "set_agent_override"))


if __name__ == "__main__":
    unittest.main()
