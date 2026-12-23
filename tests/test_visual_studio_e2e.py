"""Full-flow live Visual Studio E2E verification & screenshot audit suite.

Boots the real hardened `workbench_v2.app.create_app` Starlette ASGI server
backed by OptiForge's embedded `OptilandEngine` (ZERO Zemax, ZERO SolidWorks),
generates real 2D DXF drawings (`ezdxf`) and real 3D optomechanical STEP/STL/GLB
assemblies (`sculta` sidecar), then drives real Chrome via Playwright through
every view, modal, security boundary, theme, and locale while checking for
console errors, HTTP failures, blank canvases, i18n leaks, and layout overflow.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
import re
import secrets
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SHOT_DIR_ENV = "OPTIFORGE_VISUAL_AUDIT_DIR"


def _chrome_available() -> bool:
    for p in (
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    ):
        if Path(p).is_file():
            return True
    return False


def _browser_channel() -> str:
    if Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe").is_file():
        return "chrome"
    return "msedge"


class _LiveStudioServer:
    def __init__(self, app, sock: socket.socket):
        self.app = app
        self.sock = sock
        self.port = sock.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self._config = uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning")
        self._server = uvicorn.Server(self._config)
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        asyncio.run(self._server.serve(sockets=[self.sock]))

    def start(self) -> None:
        self._thread.start()
        deadline = time.monotonic() + 15.0
        while not self._server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        if not self._server.started:
            raise RuntimeError("Live Studio server failed to start")

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=8.0)
        try:
            self.sock.close()
        except OSError:
            pass


def _populate_real_optiland_workspace(temp_root: Path):
    """Build a complete real Optiland project: model, rays, analysis, workflow, 2D DXF, 3D Sculta STEP."""
    from core import design_workflow as flow
    from core.cad.sculta_backend import find_sculta_command
    from core.engines import OptilandEngine
    from core.workbench_engine import EngineWorker
    from tools import project_manager as projects
    from tools.system_tools import zemax_register_design_proposal

    project = "e2e_doublet_studio"
    patches = [
        patch.object(projects, "OUTPUT_BASE_DIR", str(temp_root)),
        patch.object(projects, "ACTIVE_PROJECT_FILE", str(temp_root / ".active_project.json")),
        patch("core.zos_session.ZOSSession._initialize", side_effect=AssertionError("Zero Zemax allowed in E2E")),
    ]
    for p in patches:
        p.start()

    projects.set_active_project(project)
    optiland_eng = OptilandEngine(backend="numpy")
    registry, metadata_fn, trace_fn, analysis_fn = optiland_eng.build_workbench_adapters()
    worker = EngineWorker(
        registry,
        metadata=metadata_fn,
        trace=trace_fn,
        analysis=analysis_fn,
        native_enabled=True,
    )
    worker.state.publish(
        metadata={"active_project": project, "model_project": None, "proposal_confirmed": False},
        snapshot=None,
        validity="unavailable",
        context_valid=True,
        error=None,
    )

    def call_tool(name: str, args: dict | None = None):
        env = worker.call_envelope(name, args or {}, expected_context=worker.state.context(), source="e2e")
        return env["result"]

    def wf(action: str, payload: dict | None = None):
        args = {"action": action, "project_name": project}
        if action != "view":
            args.update(payload=payload or {}, expected_workflow=flow.view(project)["context"])
        res = call_tool("zemax_design_workflow", args)
        assert res.get("status") == "success", f"wf({action}) failed: {res}"
        return res

    # 1. Step 0-4 Collaborative Workflow
    specs = {
        "efl_mm": "100 mm",
        "f_number": "6.25",
        "fov_or_sensor": "全视场 8 deg",
        "wavelength_range": "486.1–656.3 nm（F-d-C）",
    }
    wf("save", {
        "system_type": "imaging_lens",
        "specs": specs,
        "sources": {k: "user" for k in specs},
        "user_prompt": "E2E Visual Studio audit: 100mm F/6.25 achromatic air-spaced doublet",
        "constraints": "Zero Zemax, zero SolidWorks full-stack verification.",
    })
    wf("audit", {})
    sub_res = wf("submit", {"request_id": "req_e2e", "kind": "initial_proposal", "user_text": "Propose achromatic doublet"})
    tasks = flow.task_list(project)["tasks"]
    task_row = next((t for t in tasks if t.get("request_id") == "req_e2e"), tasks[0] if tasks else sub_res.get("task"))
    assert task_row, f"No task created: submit={sub_res}, list={tasks}"
    claim = call_tool("zemax_claim_design_task", {
        "project_name": project,
        "request_id": task_row["request_id"],
        "version": task_row["version"],
        "worker_id": "e2e-agent",
        "lease_seconds": 600,
    })
    recognized = flow.view(project)["draft"]["audit"]["result"]["recognized_specs"]
    proposal = zemax_register_design_proposal(
        project_name=project,
        target_specs=recognized,
        initial_structure_source="Classical Fraunhofer air-spaced achromatic doublet (Kingslake)",
        optical_theory_analysis="N-BK7 crown + N-SF2 flint balances axial color and primary spherical aberration.",
        glass_selection_rationale="Preferred Schott N-BK7 + N-SF2 catalog pair.",
        merit_function_strategy="4-stage RMS Spot -> DFM bounds -> RMS Wavefront -> tolerancing.",
        mechanical_constraints="CT >= 3.5mm, ET >= 1.5mm, air gap 2.5mm.",
        internal_air_spacing_budget="2.5 mm <= 12.0 mm.",
        topology="Object -> L1 (N-BK7, Stop) -> Air 2.5mm -> L2 (N-SF2) -> Image",
        risks="None for E2E verification.",
        workflow_context=flow.view(project)["context"],
        task_claim={"request_id": task_row["request_id"], "version": claim["task"]["version"], "lease_token": claim["lease_token"]},
        structure_diagram={
            "schema_version": 1,
            "caption": "100mm F/6.25 Achromatic Doublet",
            "nodes": [
                {"kind": "object", "label": "Object (Inf)"},
                {"kind": "stop", "label": "Stop / L1 N-BK7"},
                {"kind": "lens_group", "label": "L2 N-SF2", "element_count": 1},
                {"kind": "image", "label": "Image Plane"},
            ],
        },
    )
    call_tool("zemax_update_design_task", {
        "project_name": project,
        "request_id": task_row["request_id"],
        "version": claim["task"]["version"],
        "lease_token": claim["lease_token"],
        "status": "completed",
        "result_proposal_hash": proposal["proposal_hash"],
    })
    wf("confirm", {"request_id": "handoff_e2e"})

    # 2. Apply real optical prescription via Embedded Optiland
    pres_res = call_tool("zemax_apply_prescription", {
        "surfaces": [
            {"index": 0, "radius": float("inf"), "thickness": float("inf")},
            {"index": 1, "radius": 65.0, "thickness": 5.5, "material": "N-BK7", "semi_diameter": 10.0, "is_stop": True, "comment": "L1 Front"},
            {"index": 2, "radius": -52.0, "thickness": 2.5, "semi_diameter": 10.0, "comment": "L1 Rear"},
            {"index": 3, "radius": -46.0, "thickness": 3.5, "material": "N-SF2", "semi_diameter": 9.5, "comment": "L2 Front"},
            {"index": 4, "radius": -180.0, "thickness": 90.0, "semi_diameter": 9.5, "comment": "L2 Rear"},
            {"index": 5, "radius": float("inf"), "thickness": 0.0, "semi_diameter": 12.0, "comment": "Image"},
        ],
        "aperture_type": "EPD",
        "aperture_value": 16.0,
        "fields": [{"x": 0.0, "y": 0.0, "weight": 1.0}, {"x": 0.0, "y": 2.5, "weight": 1.0}, {"x": 0.0, "y": 4.0, "weight": 1.0}],
        "wavelengths": [
            {"wavelength_um": 0.48613, "weight": 1.0},
            {"wavelength_um": 0.58756, "weight": 1.0},
            {"wavelength_um": 0.65627, "weight": 1.0},
        ],
        "allow_warnings": True,
        "name": "E2E_Doublet_100mm",
    })
    assert pres_res.get("status") == "success", f"Prescription failed: {pres_res}"

    # 3. Run real trace + real diffraction analysis synchronously via worker
    tr = worker.request_trace({"fields": [1, 2, 3], "wavelengths": [1, 2, 3], "pupil_count": 5}, expected_context=worker.state.context())
    assert tr.get("status") in {"accepted", "ready"}, f"Trace submit failed: {tr}"
    an = worker.request_analysis(
        {
            "analyses": ["mtf", "wavefront", "spot", "ray_fan", "field_curvature"],
            "fields": [1, 2, 3],
            "wavefront_size": 128,
            "spot_rings": 6,
            "max_frequency": 100,
            "mtf_min_at_30lp_mm": 0.3,
        },
        expected_context=worker.state.context(),
    )
    assert an.get("status") in {"accepted", "ready"}, f"Analysis submit failed: {an}"
    # Wait for trace & analysis completion
    tr_id = tr.get("result_id")
    an_id = an.get("result_id")
    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline:
        t_done = bool(tr_id and worker.state.get_trace(tr_id)) or tr.get("status") == "ready"
        a_done = bool(an_id and worker.state.get_analysis(an_id)) or an.get("status") == "ready"
        if t_done and a_done:
            break
        time.sleep(0.1)

    # 4. Export real 2D DXF drawings + 3D Optical STEP + 3D Sculta Optomech Assembly
    dwg = call_tool("zemax_export_optical_drawing", {
        "project_name": project,
        "drawing_standard": "GB/T 13323",
        "language": "zh",
    })
    assert dwg.get("status") == "success", f"2D DXF drawing failed: {dwg}"

    step_res = call_tool("zemax_export_cad", {
        "project_name": project,
        "file_type": "STEP",
        "export_rays": True,
    })
    assert step_res.get("status") == "success", f"Optical STEP export failed: {step_res}"

    if find_sculta_command() is not None:
        asm = optiland_eng.export_solidworks_assembly(
            project_name=project,
            cad_backend="sculta",
            extra_formats=("stl", "glb"),
            spanner_slots=True,
        )
        assert asm.get("status") == "success", f"Sculta assembly export failed: {asm}"

    # Create a decoy workbench_service dir inside temp_root to verify deliverables blocks it!
    svc_dir = temp_root / "workbench_service"
    svc_dir.mkdir(parents=True, exist_ok=True)
    (svc_dir / "service.json").write_text('{"token":"SECRET_CANARY"}', encoding="utf-8")

    return project, optiland_eng, worker, patches


class VisualStudioFullFlowE2ETest(unittest.TestCase):
    @unittest.skipUnless(_chrome_available(), "Local Chrome or Edge browser required for live Visual Studio E2E")
    def test_full_visual_studio_pipeline_and_security(self):
        from playwright.sync_api import sync_playwright
        from workbench_v2.app import create_app

        dist_dir = ROOT / "frontend" / "dist"
        self.assertTrue((dist_dir / "index.html").is_file(), "frontend/dist/index.html missing — run npm run build")

        shot_dir = Path(
            __import__("os").environ.get(SHOT_DIR_ENV)
            or (Path(tempfile.gettempdir()) / "optiforge-visual-e2e-shots")
        )
        shot_dir.mkdir(parents=True, exist_ok=True)

        temp_root = Path(tempfile.mkdtemp(prefix="optiforge-e2e-ws-"))
        project, optiland_eng, worker, patches = _populate_real_optiland_workspace(temp_root)

        token = secrets.token_urlsafe(32)
        bootstrap = secrets.token_urlsafe(32)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0))
        bound_port = sock.getsockname()[1]
        sock.setblocking(False)

        app = create_app(
            worker,
            dist=dist_dir,
            model_import=True,
            desktop_mode=False,
            demo_mode=False,
            engine_backend="optiland",
            optiland_engine=optiland_eng,
            output_root=temp_root,
            token=token,
            bootstrap_token=bootstrap,
            bound_port=bound_port,
            allow_shell=False,
            allow_dev_origin=False,
            service_file=temp_root / "workbench_service" / "service.json",
            registry_path=temp_root / "registry.json",
            model_cache_path=temp_root / "model_cache.json",
            chat_history_path=temp_root / "chat_history.json",
        )
        server = _LiveStudioServer(app, sock)
        server.start()

        console_errors: list[str] = []
        page_errors: list[str] = []
        unexpected_http: list[str] = []
        ws_urls: list[str] = []

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(channel=_browser_channel(), headless=True)
                try:
                    # --- CHECK 1: Unauthenticated Access Blocked ---
                    ctx_unauth = browser.new_context(viewport={"width": 1440, "height": 900})
                    pg_unauth = ctx_unauth.new_page()
                    unauth_statuses: list[tuple[str, int]] = []
                    pg_unauth.on("response", lambda r: unauth_statuses.append((r.url, r.status)))
                    pg_unauth.goto(server.url, wait_until="networkidle")
                    pg_unauth.wait_for_timeout(600)
                    session_403 = [s for u, s in unauth_statuses if "/api/session" in u]
                    self.assertIn(403, session_403, f"Unauthenticated /api/session must return 403, got {session_403}")
                    body_unauth = pg_unauth.inner_text("body")
                    self.assertIn("授权", body_unauth, f"Auth notice not displayed on unauthenticated page: {body_unauth[:300]}")
                    ctx_unauth.close()

                    # --- CHECK 2: Authenticated Session via #bootstrap= + Hash Strip + Cookie Persistence ---
                    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
                    page = ctx.new_page()
                    page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
                    page.on("pageerror", lambda err: page_errors.append(str(err)))
                    page.on("websocket", lambda ws: ws_urls.append(ws.url))
                    page.on(
                        "response",
                        lambda r: unexpected_http.append(f"{r.status} {r.url}")
                        if r.status >= 400
                        else None,
                    )

                    page.goto(f"{server.url}/#bootstrap={bootstrap}", wait_until="networkidle")
                    page.wait_for_selector('[data-studio-v2="true"]', timeout=10000)
                    page.wait_for_function(
                        "() => document.querySelector('[data-studio-v2]')?.getAttribute('data-model-revision') !== '0'",
                        timeout=10000,
                    )
                    # Verify #bootstrap= stripped immediately from address bar
                    self.assertNotIn("bootstrap=", page.url, f"Bootstrap token leaked in URL: {page.url}")

                    # Reload without hash -> HttpOnly cookie must keep session authenticated!
                    page.reload(wait_until="networkidle")
                    page.wait_for_function(
                        "() => document.querySelector('[data-studio-v2]')?.getAttribute('data-model-revision') !== '0'",
                        timeout=10000,
                    )
                    badge_text = page.locator('[data-testid="studio-engine-badge"]').inner_text().strip()
                    self.assertEqual(badge_text, "OPTILAND")

                    # --- CHECK 3: Layout 2D Light (Rays + LDE + Inspector + DFM) ---
                    page.keyboard.press("r")
                    page.wait_for_timeout(900)
                    svg_paths = page.evaluate("() => document.querySelectorAll('main svg path').length")
                    self.assertGreater(svg_paths, 8, f"Expected real 2D lens & ray SVG paths, got {svg_paths}")
                    # Click surface chip S1 / S3 to test interactive selection
                    s3_chip = page.locator("main button", has_text=re.compile(r"^S3\b")).first
                    if s3_chip.count():
                        s3_chip.click()
                        page.wait_for_timeout(200)
                    page.screenshot(path=str(shot_dir / "01_layout_2d_light.png"))

                    # --- CHECK 4: Layout 3D Dark ---
                    page.keyboard.press("3")
                    page.locator('[data-action="toggle-theme"]').click()
                    page.wait_for_timeout(700)
                    page.screenshot(path=str(shot_dir / "02_layout_3d_dark.png"))
                    has_3d_pixels = page.evaluate("""() => {
                        const canvases = Array.from(document.querySelectorAll('main canvas'));
                        return canvases.some(c => {
                            if (c.width < 100 || c.height < 100) return false;
                            const ctx = c.getContext('2d');
                            if (!ctx) return true;
                            const data = ctx.getImageData(0, 0, c.width, c.height).data;
                            let varied = 0;
                            const step = Math.max(16, Math.floor(data.length / 4000) * 4);
                            for (let i = 4; i < data.length; i += step) {
                                if (Math.abs(data[i] - data[0]) + Math.abs(data[i+1] - data[1]) + Math.abs(data[i+2] - data[2]) + Math.abs(data[i+3] - data[3]) > 20) varied++;
                            }
                            return varied > 10;
                        });
                    }""")
                    self.assertTrue(has_3d_pixels, "3D optical viewport canvas appears blank!")
                    # Restore Light & 2D
                    page.locator('[data-action="toggle-theme"]').click()
                    page.keyboard.press("3")
                    page.wait_for_timeout(250)

                    # --- CHECK 5: Analysis View (All Tabs + Pure Chinese Criteria) ---
                    page.locator('[data-nav-view="analysis"]').click()
                    page.wait_for_selector('[data-testid="analysis-engine-badge"]', timeout=8000)
                    self.assertEqual(page.locator('[data-testid="analysis-engine-badge"]').inner_text().strip(), "OPTILAND")
                    page.wait_for_timeout(400)
                    overview_txt = page.locator("main").inner_text()
                    self.assertNotIn("Diagnostic spot", overview_txt, "Untranslated English spot criteria in ZH mode!")
                    self.assertNotIn("Marechal Strehl", overview_txt, "Untranslated English wavefront criteria in ZH mode!")
                    self.assertNotIn("Diagnostic transverse", overview_txt, "Untranslated English ray_fan criteria in ZH mode!")
                    page.screenshot(path=str(shot_dir / "03_analysis_overview.png"))

                    # Click MTF tab
                    for tab_label, shot_name in [
                        (re.compile(r"^MTF$"), "04_analysis_mtf.png"),
                        (re.compile(r"点列|Spot"), None),
                        (re.compile(r"波前|Wavefront"), None),
                        (re.compile(r"光线扇|Ray Fan"), None),
                        (re.compile(r"场曲|Field"), None),
                        (re.compile(r"玻璃图|Glass"), "05_analysis_glass_map.png"),
                        (re.compile(r"近轴|Paraxial"), None),
                        (re.compile(r"历史|History"), None),
                    ]:
                        btn = page.locator("main button", has_text=tab_label).first
                        if btn.count():
                            btn.click()
                            page.wait_for_timeout(450)
                            if shot_name:
                                page.screenshot(path=str(shot_dir / shot_name))

                    # --- CHECK 6: 5-Stage Collaborative Workflow View ---
                    # Dismiss Analysis History modal if open
                    if page.locator("dialog[open]").count():
                        page.keyboard.press("Escape")
                        page.wait_for_timeout(200)
                        close_btn = page.locator("dialog[open] button", has_text=re.compile(r"关闭|Close|完成|Done")).first
                        if close_btn.count():
                            close_btn.click()
                            page.wait_for_timeout(200)
                    page.locator('[data-nav-view="workflow"]').click()
                    page.wait_for_timeout(600)
                    wf_text = page.locator("main").inner_text()
                    self.assertIn("e2e_doublet_studio", wf_text)
                    self.assertIn("基础曲率", wf_text)
                    page.screenshot(path=str(shot_dir / "06a_workflow_milestones.png"))
                    # Switch to Proposal sub-tab & verify Fraunhofer proposal + structure diagram
                    prop_tab = page.locator("main button", has_text=re.compile(r"^方案$|^Proposal$")).first
                    self.assertGreater(prop_tab.count(), 0)
                    prop_tab.click()
                    page.wait_for_timeout(450)
                    prop_text = page.locator("main").inner_text()
                    self.assertIn("Fraunhofer", prop_text)
                    page.screenshot(path=str(shot_dir / "06_workflow_stage.png"))

                    # --- CHECK 7: Deliverables (2D DXF + 3D Sculta STEP + MD + No workbench_service leak) ---
                    page.locator('[data-nav-view="deliverables"]').click()
                    page.wait_for_timeout(800)
                    deliv_text = page.locator("main").inner_text()
                    self.assertNotIn("workbench_service", deliv_text, "Internal workbench_service leaked into Deliverables UI!")
                    self.assertNotIn("SECRET_CANARY", deliv_text)

                    # Preview 2D DXF
                    dxf_btn = page.locator('main button[data-deliverable-file$="drawing_assembly.dxf"]').first
                    self.assertGreater(dxf_btn.count(), 0, f"Expected generated .dxf deliverable in Deliverables stage: {deliv_text[:400]}")
                    dxf_btn.click()
                    page.wait_for_timeout(1000)
                    page.screenshot(path=str(shot_dir / "07_deliverables_dxf.png"))

                    # Preview 3D STEP (prefer optomech assembly from Sculta!)
                    step_btn = page.locator('main button[data-deliverable-file$="optomech_assembly.step"]').first
                    if step_btn.count() == 0:
                        step_btn = page.locator('main button[data-deliverable-file$=".step"]').first
                    self.assertGreater(step_btn.count(), 0, f"Expected generated .step deliverable in Deliverables stage: {deliv_text[:400]}")
                    # Confirm extension badge stays unclipped on long filenames
                    self.assertIn(".step", step_btn.inner_text())
                    step_btn.click()
                    page.wait_for_timeout(1500)
                    page.screenshot(path=str(shot_dir / "08_deliverables_step_3d.png"))

                    # Preview 3D STL from Sculta if present
                    stl_btn = page.locator('main button[data-deliverable-file$=".stl"]').first
                    if stl_btn.count() > 0:
                        self.assertIn(".stl", stl_btn.inner_text())
                        stl_btn.click()
                        page.wait_for_timeout(900)
                        has_stl_pixels = page.evaluate("""() => {
                            const c = document.querySelector('main canvas');
                            if (!c || c.width < 100 || c.height < 100) return false;
                            const ctx = c.getContext('2d');
                            if (!ctx) return true;
                            const d = ctx.getImageData(0, 0, c.width, c.height).data;
                            let diff = 0;
                            const step = Math.max(16, Math.floor(d.length / 4000) * 4);
                            for (let i = 4; i < d.length; i += step) {
                                if (Math.abs(d[i]-d[0]) + Math.abs(d[i+1]-d[1]) + Math.abs(d[i+2]-d[2]) > 20) diff++;
                            }
                            return diff > 10;
                        }""")
                        self.assertTrue(has_stl_pixels, "Sculta STL 3D preview canvas appears blank!")

                    # Preview Markdown spec sheet
                    md_btn = page.locator('main button[data-deliverable-file$=".md"]').first
                    if md_btn.count() > 0:
                        md_btn.click()
                        page.wait_for_timeout(450)
                        self.assertGreater(len(page.locator("main").inner_text()), 80)

                    # --- CHECK 8: Agent Drawer Security Guardrails (No auto-connect, Terminal disabled, No custom CLI) ---
                    page.locator('[data-action="toggle-agent"]').click()
                    page.wait_for_timeout(500)
                    # Click Agents / 连接 tab -> verify custom CLI registration is disabled
                    agents_tab = page.locator("aside button", has_text=re.compile(r"连接|Agents")).first
                    if agents_tab.count():
                        agents_tab.click()
                        page.wait_for_timeout(350)
                        self.assertGreater(
                            page.locator('[data-testid="custom-cmd-disabled-notice"]').count(),
                            0,
                            "Expected custom ACP CLI command disabled notice when allow_shell=False!",
                        )
                    # Click Usage / 用量 tab -> verify clean render with zero errors
                    usage_tab = page.locator("aside button", has_text=re.compile(r"用量|Usage")).first
                    if usage_tab.count():
                        usage_tab.click()
                        page.wait_for_timeout(350)
                    # Click Terminal tab inside Agent Drawer
                    term_tab = page.locator("aside button", has_text=re.compile(r"终端|Terminal")).first
                    if term_tab.count():
                        term_tab.click()
                        page.wait_for_timeout(400)
                        term_txt = page.locator("aside").inner_text()
                        self.assertIn("--allow-shell", term_txt, f"Expected --allow-shell security guard notice, got: {term_txt[:300]}")
                    # Confirm NO /ws/terminal WebSocket was ever opened!
                    self.assertFalse(any("/ws/terminal" in u for u in ws_urls), f"/ws/terminal must stay closed when allow_shell=False: {ws_urls}")
                    page.screenshot(path=str(shot_dir / "09_agent_drawer_security.png"))
                    # Close Agent Drawer
                    page.locator('[data-action="toggle-agent"]').click()
                    page.wait_for_timeout(250)

                    # --- CHECK 9: Engine Switcher Popover + EN Locale + Command Palette + Shortcuts + Overflow ---
                    page.locator('[data-nav-view="layout"]').click()
                    page.wait_for_timeout(250)
                    page.locator('[data-action="toggle-engine-menu"]').click()
                    page.wait_for_selector('[data-testid="engine-switcher-popover"]', timeout=5000)
                    page.wait_for_timeout(350)
                    self.assertGreater(page.locator('[data-engine-option="optiland"]').count(), 0)
                    self.assertGreater(page.locator('[data-engine-option="zemax"]').count(), 0)
                    page.screenshot(path=str(shot_dir / "11_engine_switcher_popover.png"))
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(200)
                    self.assertEqual(page.locator('[data-testid="engine-switcher-popover"]').count(), 0)

                    page.locator('[data-action="toggle-locale"]').click()
                    page.wait_for_timeout(350)
                    # Open & close Shortcuts modal via '?'
                    page.keyboard.press("?")
                    page.wait_for_timeout(300)
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(200)
                    page.keyboard.press("Control+k")
                    page.wait_for_timeout(350)
                    page.screenshot(path=str(shot_dir / "10_command_palette_en.png"))
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(200)

                    # Check horizontal overflow and broken images
                    layout_audit = page.evaluate("""() => {
                        const overflowX = document.documentElement.scrollWidth > window.innerWidth + 2;
                        const brokenImgs = Array.from(document.querySelectorAll('img')).filter(i => i.complete && i.naturalWidth === 0).length;
                        const bodyText = document.body.innerText || '';
                        const leakedKeys = (bodyText.match(/\\b(?:nav|layout|analysis|workflow|agent|term|deliv|auth)\\.[a-z0-9_]+\\b/g) || []);
                        return { overflowX, brokenImgs, leakedKeys };
                    }""")
                    self.assertFalse(layout_audit["overflowX"], f"Horizontal overflow detected: {layout_audit}")
                    self.assertEqual(layout_audit["brokenImgs"], 0, f"Broken images detected: {layout_audit}")
                    self.assertEqual(layout_audit["leakedKeys"], [], f"Raw i18n keys leaked to UI: {layout_audit['leakedKeys']}")

                    ctx.close()
                finally:
                    browser.close()

            self.assertEqual(page_errors, [], f"Uncaught JS page errors: {page_errors}")
            self.assertEqual(console_errors, [], f"Browser console errors: {console_errors}")
            self.assertEqual(unexpected_http, [], f"Unexpected 4xx/5xx HTTP responses: {unexpected_http}")
        finally:
            server.stop()
            worker.close()
            optiland_eng.close()
            for p in reversed(patches):
                p.stop()
            __import__("shutil").rmtree(temp_root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
