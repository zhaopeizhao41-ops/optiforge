"""
OptiForge - AI-native optical engineering platform over the Zemax ZOS-API.

OptiForge is more than an MCP transport: it is a design system that carries the
optics itself. On top of the ZOS-API it layers

  * a mandatory 5-stage closed-loop design SOP with a user approval gate,
  * executable quality gates that turn every observed failure into a rule,
  * fabrication rules the optical software will not tell you (centering, edge
    thickness, test-plate steepness, gratings and folds),
  * tolerance, CAD and optomechanical deliverables.

This module exposes that platform as MCP tools, resources and prompts, so any
MCP-compliant agent (Claude, Gemini, Antigravity, Codex, ...) can drive it.
"""

import json
import os
from pathlib import Path
import sys
import time
import urllib.request
from typing import Any, Dict, List, Literal, Optional
from pydantic import StrictInt, StrictStr

# Ensure project root is in path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mcp.server.mcpserver import Image, MCPServer
from core.workbench_control import WorkbenchControlClient, WorkbenchControlError, public_control_error
from core.workbench_desktop import desktop_diagnostics
from core.workbench_task_waiter import WorkbenchTaskWaiter

from tools import (
    zemax_system_info as _system_info,
    zemax_new_file as _new_file,
    zemax_load_file as _load_file,
    zemax_save_file as _save_file,
    zemax_get_system_data as _get_system_data,
    zemax_load_template as _load_template,
    zemax_register_design_proposal as _register_design_proposal,
    zemax_confirm_design_proposal as _confirm_design_proposal,
    get_current_design_proposal as _get_current_design_proposal,
    zemax_audit_requirements as _audit_requirements,
    zemax_set_project as _set_project,
    zemax_get_project as _get_project,
    zemax_list_projects as _list_projects,
    zemax_design_workflow as _design_workflow,
    zemax_list_design_tasks as _list_design_tasks,
    zemax_claim_design_task as _claim_design_task,
    zemax_update_design_task as _update_design_task,
    zemax_set_aperture as _set_aperture,
    zemax_set_fields as _set_fields,
    zemax_set_wavelengths as _set_wavelengths,
    zemax_set_ray_aiming as _set_ray_aiming,
    zemax_surface_operations as _surface_operations,
    zemax_insert_surface as _insert_surface,
    zemax_delete_surface as _delete_surface,
    zemax_set_solve as _set_solve,
    zemax_set_surface_type as _set_surface_type,
    zemax_set_surface_params as _set_surface_params,
    zemax_add_fold_mirror as _add_fold_mirror,
    zemax_add_scan_mirror as _add_scan_mirror,
    zemax_apply_prescription as _apply_prescription,
    zemax_mce_setup as _mce_setup,
    zemax_mce_set_operand as _mce_set_operand,
    zemax_mce_get as _mce_get,
    zemax_setup_tissue_stack as _setup_tissue_stack,
    zemax_get_envelope as _get_envelope,
    zemax_run_huygens_psf as _run_huygens_psf,
    zemax_confocal_response as _confocal_response,
    zemax_fiber_coupling as _fiber_coupling,
    zemax_scan_pupil_check as _scan_pupil_check,
    zemax_run_tolerance_analysis as _run_tolerance_analysis,
    zemax_audit_retroreflection as _audit_retroreflection,
    zemax_generate_folded_drawing as _generate_folded_drawing,
    zemax_generate_barrel_assembly as _generate_barrel_assembly,
    zemax_compute_optomech_spacing as _compute_optomech_spacing,
    zemax_generate_mount_interface as _generate_mount_interface,
    zemax_setup_merit_function as _setup_merit_function,
    zemax_add_operand as _add_operand,
    zemax_add_operands as _add_operands,
    zemax_quick_focus as _quick_focus,
    zemax_run_optimization as _run_optimization,
    zemax_run_hammer as _run_hammer,
    zemax_run_spot_diagram as _run_spot_diagram,
    zemax_run_fft_mtf as _run_fft_mtf,
    zemax_run_ray_fan as _run_ray_fan,
    zemax_run_wavefront_map as _run_wavefront_map,
    zemax_run_field_curvature_distortion as _run_field_curvature_distortion,
    zemax_run_analysis_suite as _run_analysis_suite,
    zemax_export_spot_diagram_plot as _export_spot_diagram_plot,
    zemax_validate_design_rules as _validate_design_rules,
    zemax_lookup_manual as _lookup_manual,
    zemax_export_cad as _export_cad,
    zemax_export_optical_drawing as _export_optical_drawing,
    zemax_export_prescription_for_cad as _export_prescription_for_cad,
    zemax_export_solidworks_assembly as _export_solidworks_assembly,
)
from domain.operand_kb import OPERAND_DATABASE
from domain.zemax_rules import OpticalRuleCheck
from tools.workbench_tools import zemax_get_workbench_snapshot as _get_workbench_snapshot
from core.workbench_client import loopback_connect_url, route_tool_aliases

# Opt-in shared execution; no automatic fallback to a different native session.
route_tool_aliases(globals())

PROGRESS_INITIAL_DELAY_S = 2.0
PROGRESS_INTERVAL_S = 2.5


def _workbench_progress_note(tool_name: str, elapsed_s: float) -> str:
    """Best-effort cached progress note from the running workbench; never touches ZOS-API."""
    elapsed_i = int(elapsed_s)
    default = f"正在执行 {tool_name}（已耗时 {elapsed_i}s）"
    url = os.environ.get("OPTIFORGE_SERVICE_URL")
    service_file = os.environ.get("OPTIFORGE_SERVICE_FILE")
    if not url or not service_file:
        return default
    try:
        credentials = json.loads(Path(service_file).read_text(encoding="utf-8"))
        token = credentials.get("token")
        if not token:
            return default
        request = urllib.request.Request(
            loopback_connect_url(url).rstrip("/") + "/api/state",
            headers={"X-OptiForge-Token": token},
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=2.0) as response:
            state = json.load(response)
        pending = (state.get("tasks") or {}).get("pending") or []
        running = next((t for t in pending if t.get("status") == "running"), None)
        if running:
            progress = running.get("progress")
            if isinstance(progress, dict) and progress.get("round"):
                r = progress.get("round")
                rounds = progress.get("rounds")
                mf = progress.get("merit_after")
                round_text = f"第 {r}/{rounds} 轮" if rounds else f"第 {r} 轮"
                mf_text = f"，MF {mf}" if mf is not None else ""
                return f"正在运行 {tool_name}：{round_text}{mf_text}（已耗时 {elapsed_i}s）"
            running_tool = running.get("tool")
            matched = running_tool == tool_name or (tool_name == "zemax_run_analysis_suite" and running_tool == "__analysis__")
            if running_tool and not matched:
                return f"正在排队执行 {tool_name}，等待 {running_tool} 完成（已耗时 {elapsed_i}s）"
        for summary in reversed(state.get("analysis_summary") or []):
            if summary.get("status") == "running" and summary.get("current_item"):
                item = summary.get("current_item")
                field = summary.get("current_field")
                field_text = f" F{field}" if field is not None else ""
                return f"正在运行 {tool_name}：{item}{field_text}（已耗时 {elapsed_i}s）"
    except Exception:
        pass
    return default


class _OptiForgeMCPServer(MCPServer):
    """Emit periodic MCP progress notifications while long tools run."""

    async def call_tool(
        self, name: str, arguments: dict[str, Any], context: Any = None
    ) -> Any:
        if context is None or getattr(context, "request_context", None) is None:
            return await super().call_tool(name, arguments, context)
        import anyio

        started = time.monotonic()
        result: Any = None
        caught: BaseException | None = None

        async def _heartbeat() -> None:
            await anyio.sleep(PROGRESS_INITIAL_DELAY_S)
            while True:
                elapsed = max(0.0, time.monotonic() - started)
                try:
                    note = await anyio.to_thread.run_sync(_workbench_progress_note, name, elapsed)
                except Exception:
                    note = f"正在执行 {name}（已耗时 {int(elapsed)}s）"
                try:
                    await context.report_progress(progress=float(round(elapsed, 1)), total=None, message=note)
                except Exception:
                    pass
                await anyio.sleep(PROGRESS_INTERVAL_S)

        async with anyio.create_task_group() as group:
            group.start_soon(_heartbeat)
            try:
                result = await super().call_tool(name, arguments, context)
            except BaseException as exc:
                caught = exc
            finally:
                group.cancel_scope.cancel()
        if caught is not None:
            raise caught
        return result

MANDATORY_WORKFLOW_INSTRUCTIONS = """
=== ZEMAX OPTICSTUDIO AUTONOMOUS OPTICAL DESIGN STANDARD OPERATING PROCEDURE (SOP) ===
⚠️ MANDATORY 5-STAGE CLOSED-LOOP PROTOCOL FOR ANY OPTICAL DESIGN OR MODELING TASK:

0. [STEP 0: SPECIFICATION COMPLETENESS AUDIT & INTERACTIVE REFINEMENT]
   - When a user proposes an initial design requirement, NEVER jump straight into searching or designing if specifications are vague or missing!
   - Call `zemax_audit_requirements` to inspect the completeness of input specifications (EFL, F/#, FOV/Sensor, Wavelengths, Pixel Pitch, TOTR, WD, Temperature).
   - If status is 'NEEDS_CLARIFICATION' (missing mandatory parameters), HALT IMMEDIATELY. Present the structured question list with recommended default values to the user.
   - Proactively dialogue with the user to refine and finalize all key parameters before proceeding.

1. [STEP 1: WEB SEARCH INITIAL STRUCTURE]
   - Once requirements are complete, use web search tools (patents, papers, optical handbooks like Smith, Kingslake, Fischer) to locate proven initial lens architectures matching specifications (EFL, F/#, FOV, wavelengths).
   - NEVER start modeling from arbitrary numbers or guesses.

2. [STEP 2: DEEP OPTICAL THINKING & SENIOR ABERRATION ANALYSIS]
   - Perform Gaussian first-order power distribution calculations (EPD = EFL / F#, optical invariant H = n*u*y, Phi = sum(phi_i)).
   - Analyze third-order Seidel aberration budget (spherical, coma, astigmatism, Petzval field curvature, distortion).
   - Formulate chromatic aberration correction pairs (crown-flint Abbe number relations sum(phi/V)=0, secondary spectrum).
   - Enforce physical feasibility rules (CT >= 1.0mm, ET >= 1.0mm, air clearance MNCA/MNEA >= 0.2mm).

2.1. [CRITICAL EXPERT RULE: STRICT INTERNAL AIR GAP & COMPACTNESS BUDGET]
   - NEVER allow internal air spaces between lens elements to blow up into empty voids (> 12~15mm)!
   - Understand the aberration cheat: optimizers expand air gaps to bypass Petzval field curvature and higher-order spherical aberration, creating unmountable, vibration-sensitive barrels with huge decenter sensitivity (delta = d * theta_tilt).
   - Constrain all internal air spaces with MXCA / CTLT <= 8.0 ~ 12.0 mm and bound barrel core stack length with TTHI <= 0.35 ~ 0.6 * EFL.
   - If image quality struggles under compact spacing, substitute higher-index glass (e.g. H-ZLaF50D / N-LASF44, n > 1.78) or split elements; DO NOT surrender to runaway air gaps!

2.2. [PREFERRED INDUSTRIAL GLASS CATALOG & PRODUCIBILITY]
   - Always choose glasses from CDGM and Schott Preferred Lists (H-K9L/N-BK7, H-ZF4A/N-SF11, H-LaK53A/N-LAK9, H-ZLaF50D/N-LAF21, H-FK61/N-PK52A).
   - Check acid resistance (SR), weathering resistance (CR), and thermal shock sensitivity. Never place soft or low-acid-resistance glasses on exposed external surfaces.

2.3. [SECONDARY SPECTRUM & ABNORMAL DISPERSION PLACEMENT]
   - When correcting secondary spectrum (APO), abnormal dispersion ED glass (H-FK61, CaF2) MUST be placed on the positive element with maximum axial marginal ray height (y) to maximize correction leverage without steep curvatures.

2.4. [DFM, TESTABILITY & ANGLE OF INCIDENCE (AOI) DESENSITIZATION]
   - Test plate fit rule: Surface radius must satisfy |R| >= 1.2 ~ 1.5 * Semi-Diameter to prevent untestable hyper-hemispherical bowls.
   - Desensitize tolerances by constraining max ray angle of incidence (RAID <= 30°~45°). If ray bending delta = I - I' is too large, split the element into two gentle elements.
   - Lens edge thickness must satisfy ET >= 1.2 ~ 1.5mm to eliminate knife edges and chipping. Flat land margin >= 1.0mm.

2.5. [ASPHERIC SURFACE DISCIPLINE]
   - Placement: Near stop/pupil to correct spherical/coma; far from stop/near image to correct field curvature/distortion.
   - Order Release: Start with conic constant k, then 4th order, then 6th order. Strictly FREEZE 8th+ order coefficients to prevent unmanufacturable mid-spatial frequency ripples and inflection points.

2.6. [PROGRESSIVE 4-STAGE OPTIMIZATION PIPELINE]
   - Stage 1: Freeze thicknesses, solve basic topology with RMS Spot.
   - Stage 2: Pre-embed hard boundaries (MNCA, MXCA, MNEA, TTHI, MNEG), release thicknesses under DLS.
   - Stage 3: Switch to RMS Wavefront (Centroid) as spot approaches 1.5x Airy disk; substitute catalog glasses.
   - Stage 4: Hammer optimization with doubled boundary weights + RAID desensitization.
   - RECORD EVERY STAGE: approving a proposal with `zemax_confirm_design_proposal` returns `model_handoff`
     (request_id, version, lease_token). Wrap each stage in `zemax_design_workflow(action='milestone_start')` and
     close it with `milestone_report` (archive_geometry=True plus the stage's quality_result_id), passing that
     handoff. Unrecorded runs never appear in the workbench stage view; optimization results carry
     `stage_record_hint` when no stage is open.
   - WORKBENCH: when connected, the workbench follows Agent work by itself (model -> design page, analysis ->
     analysis page, proposal/stages -> workflow page). If a result carries `workbench_connection`, tell the user
     the workbench is not showing this session.

2.7. [REFLECTIVE / FOLD / GRATING DISCIPLINE - NON-NEGOTIABLE]
   - FOLD MIRRORS: NEVER hand-build a fold from a bare CoordinateBreak tilt. A CB tilt only
     rotates the local axis; it does not reverse the beam. Use `zemax_add_fold_mirror` (or
     `zemax_add_scan_mirror` for a scanning mirror), which writes CB(theta) -> MIRROR ->
     CB(-theta) and NEGATES the thickness of every surface after the mirror. If you must edit
     a fold by hand, remember that a reflection reverses propagation: thicknesses (and radii)
     after the mirror are negative until the next reflection.
   - A plane fold mirror needs NO decenter. Decenter belongs only on a mirror used off-axis,
     and is a tolerance driver, so justify it explicitly.
   - GRATINGS: a surface disperses only when its Type is `DiffractionGrating`, with Par1 =
     lines/um and Par2 = order, and Material = MIRROR for a reflective grating. A Standard
     surface with "grating" in its Comment is a flat mirror: the .zmx saves fine and the
     detector shows one spot instead of a spectrum. OpticStudio does not model grating
     efficiency at all; state efficiency assumptions separately.
   - REFLECTIVE STOPS AND TILTED SYSTEMS: enable Ray Aiming (Real). With a CB at or before
     the stop the paraxial entrance pupil is simply the wrong pupil, and every field gets the
     wrong ray bundle without any error message.
   - Czerny-Turner: slit -> collimator -> grating -> focusing mirror -> detector. Check the
     Shafer coma-free condition on the two spherical mirrors before optimizing astigmatism
     away, and size the focusing focal length from the detector length, the groove spacing and
     the required spectral span - not the other way round.

2.8. [ACCEPTANCE CRITERIA & TOLERANCING DISCIPLINE]
   - JUDGE BY PHYSICS, NOT BY PICTURES: compare MTF / RMS wavefront error / Strehl against
     Rayleigh (lambda/4 P-V) and Marechal (lambda/14 RMS -> Strehl ~0.82; diffraction-limited
     Strehl >= 0.8). A geometric spot size compared against the Airy disk radius is a
     starting-point metric, never the acceptance criterion.
   - BOUNDARY OPERANDS ARE MANDATORY before trusting any optimization result: MNCT/MXCT and
     MNET for thickness, MNCG/MXCG and MNEG for glass, FTGT/FTLT for total track. An optimizer
     run without them produces a design that cannot be built.
   - TOLERANCE EVERY ELEMENT, then tighten only what the sensitivity analysis says is
     critical. Do not assign uniform tight tolerances: that is how a producible design becomes
     an expensive one. Reference classes (Avantier): diameter 100/25/6 um, center thickness
     200/50/10 um, radius 0.2%/0.1%, concentricity 0.1/0.05 mm for Class 1/2.
   - MONTE CARLO with compensators (back focus, image plane tilt) and enough trials for
     statistics. Center-thickness distributions from real grinding are skewed, not Gaussian:
     a symmetric tolerance assumption flatters the yield.
   - TOLERANCE STACK-UP FOLLOWS ASSEMBLY ORDER: tilt and decenter of a later element build on
     the errors of the earlier ones. Analyse the stack in the sequence the barrel is built.
   - SURFACE IRREGULARITY: state the model (50/50 or 100% astigmatism vs Zernike). Standard
     vs Fringe Zernike numbering is a classic silent error; say which one the numbers use.

3. [STEP 3: FORMULATE & REGISTER DESIGN PROPOSAL]
   - Call `zemax_register_design_proposal` to record and structure your optical design proposal.
   - Present the formatted proposal to the user for formal review.

4. [STEP 4: USER CONFIRMATION GATE - HALT & ASK]
   - HALT and explicitly ask the user whether they approve starting simulation in Zemax.
   - STRICT PROHIBITION: DO NOT invoke `zemax_new_file`, `zemax_load_template`, `zemax_surface_operations`, `zemax_setup_merit_function`, `zemax_run_optimization`, or `zemax_run_hammer` until the user explicitly gives authorization.
   - WHEN THE USER APPROVES: call `zemax_confirm_design_proposal(user_confirmed_to_simulate=True)` to release the gate, then proceed. Do NOT re-register the proposal. Every modeling tool returns `PROPOSAL_NOT_CONFIRMED` until this call is made, so a proposal registered in Step 3 alone will leave the workflow stalled.
   - WHEN THE USER REQUESTS CHANGES: return to Step 2, revise, and call `zemax_register_design_proposal` again (which re-arms the gate).
======================================================================================
"""

# MCP Apps (io.modelcontextprotocol/ui): hosts that support it render the view
# tool as an inline, read-only panel; every other host gets text + PNG as before.
from mcp.server.apps import Apps

WORKBENCH_VIEW_APP = "ui://optiforge/workbench-view.html"
_apps = Apps()
_apps.add_html_resource(
    WORKBENCH_VIEW_APP,
    (Path(__file__).resolve().parent / "core" / "mcp_apps" / "workbench_view.html").read_text(encoding="utf-8"),
    name="workbench_view_app", title="OptiForge 工作台视图",
    description="Read-only workbench panel: lens, stage convergence or analysis picture with key numbers.",
    prefers_border=True)


@_apps.tool(resource_uri=WORKBENCH_VIEW_APP)
def optiforge_workbench_view(service_instance_id: StrictStr,
                             view: Literal['layout', 'stages', 'analysis'] = 'layout',
                             project_name: Optional[StrictStr] = None) -> list[str | Image]:
    """Show the user what the workbench shows: a text summary plus a PNG picture.

    view=layout: current 2D lens section (+ cached real rays for this model, if any).
    view=stages: four optimization stages from their immutable archives (lens overlay,
      wavefront RMS / MTF@30 / spot RMS per stage). view=analysis: newest cached
      analysis (MTF curves, worst-field spot with Airy circle).
    Read-only: never runs a trace, analysis or native call, never changes approval.
    Pictures of archived or cached results are not an optical acceptance; spot vs
    Airy is diagnostic INFO. Get service_instance_id from optiforge_workbench_status.
    The summary includes workbench_url so the user can open the live page.
    Hosts with MCP Apps render it as an interactive read-only panel
    (ui://optiforge/workbench-view.html); others get the same text + PNG.
    """
    from core.workbench_view import ViewError, render
    try:
        client = WorkbenchControlClient.from_environment()
        summary, image = render(client, service_instance_id, view, project_name)
    except WorkbenchControlError as error:
        return [json.dumps(public_control_error(error), ensure_ascii=False, indent=2)]
    except ViewError as error:
        return [json.dumps({"status": "error", "code": error.code, "message": error.message}, ensure_ascii=False, indent=2)]
    text = json.dumps({"status": "success", **summary}, ensure_ascii=False, indent=2, default=str)
    return [text, Image(data=image, format="png")] if image else [text]


from contextlib import asynccontextmanager
from mcp.server.subscriptions import InMemorySubscriptionBus

# Workbench resource change notifications (subscriptions/listen) flow through this bus.
_resource_bus = InMemorySubscriptionBus()


@asynccontextmanager
async def _workbench_lifespan(_server):
    """Watch the configured workbench and publish resource updates; idle otherwise."""
    if not (os.environ.get("OPTIFORGE_SERVICE_URL") and os.environ.get("OPTIFORGE_SERVICE_FILE")):
        yield {}
        return
    import anyio
    from core.workbench_resources import ResourceWatcher
    async with anyio.create_task_group() as group:
        group.start_soon(ResourceWatcher(_resource_bus).run)
        try:
            yield {}
        finally:
            group.cancel_scope.cancel()


app = _OptiForgeMCPServer(
    name="optiforge",
    instructions=MANDATORY_WORKFLOW_INSTRUCTIONS,
    subscriptions=_resource_bus,
    lifespan=_workbench_lifespan,
    extensions=[_apps],
)



# ==============================================================================
# MCP Tools - System Management
# ==============================================================================

@app.tool()
def zemax_get_workbench_snapshot() -> str:
    """Read the active model and its supported YZ contours for the local workbench."""
    return json.dumps(_get_workbench_snapshot(), ensure_ascii=False, indent=2)


def _control_result(method, *args, **kwargs):
    try:
        client = WorkbenchControlClient.from_environment()
        value = getattr(client, method)(*args, **kwargs)
        return json.dumps(value, ensure_ascii=False, indent=2)
    except WorkbenchControlError as error:
        return json.dumps(public_control_error(error), ensure_ascii=False, indent=2)


@app.tool()
def optiforge_workbench_status() -> str:
    """Read the local workbench service and its online frontend sessions.

    Returns protocol, capabilities, context, each frontend's actual page, and
    bounded navigation command receipts. No token or filesystem path is returned.
    Works without a browser; reads the service through loopback HTTP.
    """
    return _control_result("status")


@app.tool()
def optiforge_workbench_desktop_diagnostics(service_instance_id: StrictStr,
                                           browser: Literal['Auto', 'Chrome', 'Edge'] = 'Auto') -> str:
    """Read profile-window candidates for the configured local service (Windows).

    This never verifies a window's current URL or binds a frontend to a HWND.
    URL binding is always unverified and window actions are unsupported. No path,
    command, title, token, raw collector output or raw HTTP error is returned.
    Does not start a service/browser or invoke optical operations.
    """
    return json.dumps(desktop_diagnostics(service_instance_id, browser), ensure_ascii=False, indent=2)


@app.tool()
def optiforge_workbench_events(service_instance_id: str, after_seq: int = 0, timeout_ms: int = 0) -> str:
    """Read existing task/model events from the workbench service.

    Reuses /api/events; after_seq is the event cursor and timeout_ms is 0..20000.
    Events are a stream the host must read/claim explicitly; this does not wake
    an arbitrary agent.
    """
    return _control_result("events", service_instance_id, after_seq, timeout_ms)


@app.tool()
def optiforge_workbench_wait_for_task(service_instance_id: StrictStr, project_name: StrictStr,
                                    after_seq: StrictInt = 0, timeout_ms: StrictInt = 20000) -> str:
    """Wait for existing design task candidates in the explicitly active project.

    The host must call this tool; it does not wake a host or claim/execute work.
    Returns ready/idle, pending task summaries, the exact workflow context and
    next_seq. Events are hints; timeout/reset always re-read current authority.
    timeout_ms is a strict integer 0..20000. Candidates are not optical
    authorization: re-read/list and atomically claim their current versions,
    then recheck proposal authorization and model identity before any handoff.
    Only the configured loopback service is read; there is no native fallback.
    """
    try:
        client = WorkbenchControlClient.from_environment()
        value = WorkbenchTaskWaiter(client).wait_for_task(
            service_instance_id, project_name, after_seq, timeout_ms)
        return json.dumps(value, ensure_ascii=False, indent=2)
    except WorkbenchControlError as error:
        return json.dumps(public_control_error(error), ensure_ascii=False, indent=2)


@app.tool()
def optiforge_workbench_navigate(service_instance_id: str, ui_session_id: str,
                                  page: str, request_id: str,
                                  focus: Optional[Dict[str, Any]] = None) -> str:
    """Request one online frontend session to switch page, optionally to a target.

    page is workflow/design/analysis. focus (optional) points inside the page:
    design {"surface": 3}; analysis {"tab": "overview|mtf|wavefront|spot|ray_fan|
    field_curvature", "field": 2}; workflow {"tab": "requirements|proposal|tasks|
    milestones", "stage": "stage_1".."stage_4"} (stage only with milestones).
    The receipt's actual_focus is what the browser really focused; a target the
    current model/result lacks is reported as partial with a reason. Returns accepted + command_id only; verify
    applied/rejected/expired through optiforge_workbench_status().commands.
    optiforge_workbench_events only carries existing task/model events and does
    not contain UI receipts. The service cannot ACK a command itself, and
    accepted is not success.
    """
    return _control_result("navigate", service_instance_id, ui_session_id, page, request_id, focus)


@app.tool()
def zemax_system_info() -> str:
    """
    Get current Zemax OpticStudio status, active license, primary system parameters,
    and first-order optical properties (EFL, F/#, EPD, TOTR).
    """
    res = _system_info()
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_audit_requirements(
    system_type: str = "imaging_lens",
    specs: Optional[Dict[str, Any]] = None,
    user_prompt: Optional[str] = None,
) -> str:
    """
    Step 0: Optical Requirements Specification (ORS) Audit & Clarification Tool.
    Examines input optical requirements against standard industry Optical Requirements
    Specifications (ORS) matrices, detects missing core/recommended parameters, and
    generates tailored clarification questions with sensible default recommendations.

    Call this tool FIRST whenever a user proposes an optical design or improvement task.
    If the status is 'NEEDS_CLARIFICATION', ask the user the returned clarification questions
    before searching initial structures or simulating.
    """
    res = _audit_requirements(system_type=system_type, specs=specs, user_prompt=user_prompt)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_register_design_proposal(
    project_name: str,
    target_specs: Dict[str, Any],
    initial_structure_source: str,
    optical_theory_analysis: str,
    glass_selection_rationale: str,
    merit_function_strategy: str,
    mechanical_constraints: Optional[str] = None,
    internal_air_spacing_budget: Optional[str] = None,
    user_confirmed_to_simulate: bool = False,
    workflow_context: Optional[Dict[str, Any]] = None,
    task_claim: Optional[Dict[str, Any]] = None,
    topology: Optional[str] = None,
    risks: Optional[str] = None,
    structure_diagram: Optional[Dict[str, Any]] = None,
) -> str:
    """
    Register, format, and audit a comprehensive optical design proposal before Zemax simulation.
    MANDATORY GATE:
    1. Search web for initial patent/literature baseline structures.
    2. Perform deep optical thinking (first-order power distribution, Seidel aberration budget, glass pairing).
    3. Output this structured proposal to the user for formal review.
    4. Explicitly obtain user confirmation before setting user_confirmed_to_simulate=True and launching simulation.

    structure_diagram (optional) is a non-proportional review diagram: labels only,
    no coordinates, rays or markup. It is validated as a whole before anything is
    written and never changes the confirmation gate. Omit it or pass None for
    older proposals; inside the object, optional fields must have their exact
    type and an explicit null is rejected.

        {"schema_version": 1,
         "nodes": [{"kind": "object", "label": "物方"},
                   {"kind": "lens_group", "label": "前组", "element_count": 2},
                   {"kind": "stop", "label": "光阑"},
                   {"kind": "image", "label": "像方"}],
         "caption": "optional text"}

    kind: object | lens_group | stop | mirror | grating | module | image.
    Rules: 2-24 nodes; first node object, last node image; at most one stop;
    element_count only on lens_group, integer 1-64; label <=80, note <=240,
    caption <=500 characters (Unicode code points). Invalid input is rejected
    before any project activation or file write.
    """
    res = _register_design_proposal(
        project_name=project_name,
        target_specs=target_specs,
        initial_structure_source=initial_structure_source,
        optical_theory_analysis=optical_theory_analysis,
        glass_selection_rationale=glass_selection_rationale,
        merit_function_strategy=merit_function_strategy,
        mechanical_constraints=mechanical_constraints,
        internal_air_spacing_budget=internal_air_spacing_budget,
        user_confirmed_to_simulate=user_confirmed_to_simulate,
        workflow_context=workflow_context, task_claim=task_claim, topology=topology, risks=risks,
        structure_diagram=structure_diagram,
    )
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_confirm_design_proposal(
    project_name: Optional[str] = None,
    user_confirmed_to_simulate: bool = True,
    workflow_context: Optional[Dict[str, Any]] = None,
) -> str:
    """
    Open (or close) the Step 4 confirmation gate on an already-registered design proposal.

    Call this ONLY after the user has reviewed the proposal and explicitly approved
    ("同意" / "开始仿真" / "proceed"). This is the supported way to release the gate — the
    proposal does not need to be re-registered. Pass user_confirmed_to_simulate=False to
    revoke a previous approval.
    """
    res = _confirm_design_proposal(
        project_name=project_name,
        user_confirmed_to_simulate=user_confirmed_to_simulate,
        workflow_context=workflow_context,
    )
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_design_workflow(action: str = 'view', project_name: Optional[str] = None,
        payload: Optional[Dict[str, Any]] = None, expected_workflow: Optional[Dict[str, Any]] = None) -> str:
    """Persistent native-independent project/requirements/proposal workflow.

    View first; use returned context as expected_workflow on writes.
    Actions: view, select ({create}), save ({system_type,specs,sources,user_prompt,constraints}),
    audit, submit ({request_id,kind,user_text,target?}), confirm ({request_id}), retry ({request_id,version}).
    Sources are user/recommended. Submit kinds: initial_proposal, proposal_revision, surface_question.
    confirm explicitly authorizes this exact proposal and queues a model handoff;
    invoke ONLY after explicit human approval. Pending != delivered to any host.
    milestone_start: {request_id,version,lease_token,stage_id,attempt_id,note};
    milestone_report: {request_id,version,lease_token,attempt_id,status,operation_ids,note,
    archive_geometry?,quality_result_id?}.
    archive_geometry defaults false; true preserves existing cached geometry for
    needs_review without new native observation or simulation.
    quality_result_id defaults null; an explicit existing analysis result_id computed
    after this stage started, on the reported model revision, is stored verbatim.
    Never picks the latest result or runs analysis; archiving is not a quality pass.
    milestone_artifact / milestone_quality_artifact: {source:{service_instance_id,project_name},
    artifact_id} read a persistent immutable artifact without a model or approval.
    Stages stage_1..stage_4 are explicit records, never automatic optical passes.
    Reports are needs_review/failed; they do not run native tools or grant approval.
    """
    return json.dumps(_design_workflow(action,project_name,payload,expected_workflow),ensure_ascii=False)


@app.tool()
def zemax_list_design_tasks(project_name: str, history: Optional[Dict[str, Any]] = None) -> str:
    """List current tasks, or explicitly read older terminal history.

    history: {source:{service_instance_id,project_name},limit?:1..50,cursor?:str}.
    History is read-only and requires the current trusted host source. Its cursor
    fixes an insertion boundary; refresh to discover later status changes.
    """
    return json.dumps(_list_design_tasks(project_name,history),ensure_ascii=False)


@app.tool()
def zemax_claim_design_task(project_name: str, request_id: str, version: int,
                            worker_id: str, lease_seconds: int = 300) -> str:
    """Atomically claim a pending task; token is returned only to the claimant.

    Task claim never grants optical simulation authority. Use the frozen specs
    for research, register a real proposal with workflow_context/task_claim,
    then report its proposal_hash. Expiry requires explicit retry, no auto replay.
    """
    return json.dumps(_claim_design_task(project_name,request_id,version,worker_id,lease_seconds),ensure_ascii=False)


@app.tool()
def zemax_update_design_task(project_name: str, request_id: str, version: int, lease_token: str,
                            status: str, result_text: str = '', result_proposal_hash: Optional[str] = None) -> str:
    """Report progress/completed/failed with exact claim version and lease token.

    Research completion requires the current proposal hash registered for this
    task. Explanation completion requires text. Does not auto-renew a lease.
    """
    return json.dumps(_update_design_task(project_name,request_id,version,lease_token,status,result_text,result_proposal_hash),ensure_ascii=False)


@app.tool()
def zemax_new_file(catalogs: Optional[List[str]] = None) -> str:
    """
    Create a clean, new sequential optical design in Zemax OpticStudio.
    Automatically enables standard optical glass catalogs (default: SCHOTT and CDGM).

    [SOP PREREQUISITE GATE]: Before creating a new design file for a design task,
    the agent MUST perform web search for initial structures, conduct deep optical thinking,
    present a structured design proposal for review, and receive explicit user authorization.
    """
    res = _new_file(catalogs=catalogs)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_load_file(filepath: str) -> str:
    """
    Load an existing Zemax .zos or .zmx optical design file from disk.
    filepath: Absolute path to the .zos or .zmx file.
    """
    res = _load_file(filepath)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_set_project(project_name: str, description: Optional[str] = None) -> str:
    """
    Set or create the active optical design project workspace.
    Initializes a dedicated isolated project directory structure under 'output/<project_name>/':
      output/<project_name>/
        ├── <project_name>.zmx / .zos  (Sequential optical model)
        ├── cad/                       (STEP, IGES, STL 3D models)
        ├── drawings/                  (ISO 10110 specs & 2D cross-section plots)
        ├── optomech/                  (SolidWorks bridge JSON payloads)
        └── reports/                   (Proposal, MTF, spot, analysis charts)

    All subsequent design saves, CAD models, ISO 10110 drawings, and optomechanical exports
    will be neatly isolated inside this project folder.
    """
    res = _set_project(project_name, description=description)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_get_project() -> str:
    """
    Get the currently active project workspace information, root path, and subdirectories.
    """
    res = _get_project()
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_list_projects() -> str:
    """
    List all optical design projects currently stored under the 'output/' directory.
    """
    res = _list_projects()
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_save_file(
    filepath: Optional[str] = None,
    project_name: Optional[str] = None,
) -> str:
    """
    Save the active optical design to disk in .zmx (classic ASCII) or .zos format.
    filepath: Destination path (e.g. 'output/<project_name>/<project_name>.zmx').
    project_name: Optional target project name to activate.
    If omitted, automatically saves into the active project folder 'output/<project_name>/<project_name>.zmx'.
    """
    res = _save_file(filepath, project_name=project_name)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_get_system_data() -> str:
    """
    Retrieve comprehensive data of the current optical system:
    All surface parameters (radius, thickness, material, semi-diameter, conic, comment, solves),
    fields list, wavelengths list, and aperture parameters.
    """
    res = _get_system_data()
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_load_template(template_id: str) -> str:
    """
    Instantiate a classic optical design template into Zemax.
    template_id: 'singlet_bk7', 'achromat_doublet', or 'cooke_triplet'.

    [SOP PREREQUISITE GATE]: Review proposal with user and receive confirmation before loading templates for a new design.
    """
    res = _load_template(template_id)
    return json.dumps(res, ensure_ascii=False, indent=2)


# ==============================================================================
# MCP Tools - Optical Setup
# ==============================================================================

@app.tool()
def zemax_set_aperture(aperture_type: str, aperture_value: float) -> str:
    """
    Set system aperture type and value.
    aperture_type: 'EPD' (Entrance Pupil Diameter), 'ImageSpaceFNum' (F-Number), 'ObjectSpaceNA' (Numerical Aperture), 'FloatByStopSize'.
    aperture_value: Aperture value (e.g. 25.0 for 25mm EPD, or 4.0 for F/4).
    """
    res = _set_aperture(aperture_type, aperture_value)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_set_fields(field_type: str, fields: List[Dict[str, float]]) -> str:
    """
    Configure optical fields of view.
    field_type: 'Angle' (degrees), 'ObjectHeight' (mm), 'ParaxialImageHeight' (mm), 'RealImageHeight' (mm).
    fields: List of field dicts, e.g. [{"x": 0.0, "y": 0.0, "weight": 1.0}, {"x": 0.0, "y": 14.0, "weight": 1.0}]
    """
    res = _set_fields(field_type, fields)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_set_wavelengths(wavelengths: List[Dict[str, float]], primary_index: int = 1) -> str:
    """
    Configure wavelengths in micrometers.
    wavelengths: List of dicts, e.g. [{"wavelength_um": 0.58756, "weight": 1.0}, {"wavelength_um": 0.48613, "weight": 1.0}].
    primary_index: 1-based index of primary wavelength (default: 1).
    """
    res = _set_wavelengths(wavelengths, primary_index)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_set_ray_aiming(method: str = "Off") -> str:
    """
    Set Ray Aiming mode.
    method: 'Off', 'Paraxial', or 'Real'.
    Required by Zemax manual when field angle > 20 degrees or optical speed / pupil aberrations are large.
    """
    res = _set_ray_aiming(method)
    return json.dumps(res, ensure_ascii=False, indent=2)


# ==============================================================================
# MCP Tools - Surface & Lens Data Editor (LDE)
# ==============================================================================

@app.tool()
def zemax_surface_operations(
    surface_index: int,
    radius: Optional[float] = None,
    thickness: Optional[float] = None,
    material: Optional[str] = None,
    semi_diameter: Optional[float] = None,
    mechanical_semi_diameter: Optional[float] = None,
    conic: Optional[float] = None,
    comment: Optional[str] = None,
    is_stop: Optional[bool] = None,
) -> str:
    """
    Modify parameters of an optical surface in the Lens Data Editor (LDE).
    surface_index: 0-based surface index (0 is Object, 1..N are lenses/mirrors, last is Image).
    radius: Curvature radius in mm (positive if center of curvature is towards image).
    thickness: Axial distance to next surface in mm.
    material: Glass name from catalog (e.g. 'N-BK7', 'N-SF11', 'H-K9L') or '' for air.
    semi_diameter: Clear aperture semi-diameter in mm.
    mechanical_semi_diameter: Mechanical outer semi-diameter (MEMA) in mm for optomechanical margin reservation.
    conic: Conic constant (0 for spherical, -1 for paraboloid).
    comment: Surface label/comment.
    is_stop: True to make this surface the optical Stop.

    [SOP PREREQUISITE GATE]: If constructing or altering a new design, prior web search,
    deep optical thinking, proposal review, and explicit user confirmation are required.
    """
    res = _surface_operations(
        surface_index=surface_index,
        radius=radius,
        thickness=thickness,
        material=material,
        semi_diameter=semi_diameter,
        mechanical_semi_diameter=mechanical_semi_diameter,
        conic=conic,
        comment=comment,
        is_stop=is_stop,
    )
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_insert_surface(surface_index: int) -> str:
    """
    Insert a new blank surface at the specified index in the LDE.
    surface_index: Target index (1 to N).
    """
    res = _insert_surface(surface_index)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_delete_surface(surface_index: int) -> str:
    """
    Remove an existing surface from the LDE.
    surface_index: Surface index to remove (cannot delete Object 0 or Image surface).
    """
    res = _delete_surface(surface_index)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_set_solve(
    surface_index: int,
    cell: str,
    solve_type: str,
    params: Optional[Dict[str, Any]] = None,
) -> str:
    """
    Configure a solve on a surface cell.
    surface_index: Surface index.
    cell: 'radius', 'thickness', or 'semidiameter'.
    solve_type: 'variable' (for optimization), 'fixed', 'fnumber', 'pickup', 'marginal_ray_angle', 'marginal_ray_height', 'edgethickness'.
    params: Optional dict of solve parameters (e.g. {"f_number": 5.0} or {"source_surface": 1, "scale": 1.0}).
    """
    res = _set_solve(surface_index, cell, solve_type, params)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_set_surface_type(surface_index: int, surface_type: str) -> str:
    """
    Change a surface type by ZOSAPI SurfaceType name: Standard, EvenAspheric, OddAsphere,
    CoordinateBreak, Toroidal, Paraxial, ... (case-insensitive).
    """
    return json.dumps(_set_surface_type(surface_index, surface_type), ensure_ascii=False, indent=2)


@app.tool()
def zemax_set_surface_params(surface_index: int, params: Dict[str, Any]) -> str:
    """
    Write LDE parameter columns. Keys: par1..par12, or aliases for the surface type:
    CoordinateBreak: decenter_x, decenter_y, tilt_x, tilt_y, tilt_z (deg), order (0/1);
    EvenAspheric: a2, a4, ..., a16;
    DiffractionGrating: lines_per_um (Par1), order (Par2) -- both are required for the grating
      to disperse anything, and Material must be MIRROR for a reflection grating.
    Example: {"tilt_x": 45, "order": 0}.
    """
    return json.dumps(_set_surface_params(surface_index, params), ensure_ascii=False, indent=2)


@app.tool()
def zemax_add_fold_mirror(surface_index: int, reflect_angle_deg: float = 90.0, axis: str = "x") -> str:
    """
    Turn a flat, air-spaced Standard dummy surface (not the stop) into a fold mirror: CB, MIRROR, CB.
    reflect_angle_deg: total beam deflection. axis: 'x' or 'y' (tilt axis). Adds 2 surfaces.
    """
    return json.dumps(_add_fold_mirror(surface_index, reflect_angle_deg, axis), ensure_ascii=False, indent=2)


@app.tool()
def zemax_add_scan_mirror(
    surface_index: int,
    scan_angles_deg: List[Any],
    reflect_angle_deg: float = 90.0,
    axis: str = "x",
) -> str:
    """
    Galvo / MEMS scan mirror: a fold mirror whose mechanical tilt changes per configuration.
    scan_angles_deg: one mechanical angle per configuration about the fold axis, e.g. [-0.5, 0, 0.5],
    or [fold, cross] pairs for a 2-axis MEMS, e.g. [[-0.5, 0], [0, 0.5]]. The beam moves ~2x the angle.
    A single-configuration system is expanded to one configuration per angle. Downstream optics keep
    the nominal fold axis (CB2 picks up CB1 with scale -1, offset 2*theta0).
    """
    res = _add_scan_mirror(surface_index, scan_angles_deg, reflect_angle_deg, axis)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_apply_prescription(
    surfaces: List[Dict[str, Any]],
    fields: Optional[List[Dict[str, Any]]] = None,
    field_type: Optional[str] = None,
    wavelengths: Optional[List[Dict[str, Any]]] = None,
    primary_wavelength_index: int = 1,
    aperture_type: Optional[str] = None,
    aperture_value: Optional[float] = None,
    ray_aiming: Optional[str] = None,
    stop_surface: Optional[int] = None,
    allow_warnings: bool = False,
) -> str:
    """
    PREFERRED WAY TO BUILD A MODEL: write the entire prescription in ONE call -- the whole
    surface table (Object to Image) plus fields, wavelengths, aperture, ray aiming and the
    stop -- under a single snapshot and a single gate check. Use this instead of looping
    zemax_surface_operations once per surface; that loop costs ~4 round trips per surface.

    The whole prescription is checked against the shared design rules BEFORE anything is
    written (glass center/edge thickness, internal air gap, barrel aspect ratio, surface
    steepness, near-flat sag, ray aiming). Any CRITICAL finding refuses the entire
    prescription and writes nothing, so an infeasible design never lands in the model.

    surfaces, in order, Object first and Image last. Each entry:
      radius (number, or 'flat'/'inf' for a plane; omit/null keeps the LDE's current value),
      thickness (mm; required for every surface except the Object; 0.0 for a dummy plane),
      material (glass name from the CDGM/Schott preferred list; omit, null or 'AIR' is air),
      semi_diameter (mm), mechanical_semi_diameter (optional MEMA mounting half-OD, mm),
      conic (float), comment (str),
      type ('Standard', 'EvenAspheric', 'CoordinateBreak', 'DiffractionGrating', ...),
      params (par1..par12, or the type's aliases -- see zemax_set_surface_params), is_stop (bool).
    fields: [{"x": .., "y": .., "weight": ..}] with field_type 'Angle', 'ObjectHeight',
      'ParaxialImageHeight' or 'RealImageHeight'. Omit both to leave fields untouched.
    wavelengths: [{"wavelength_um": .., "weight": ..}]; primary_wavelength_index is 1-based.
    aperture_type / aperture_value: 'EPD', 'ImageSpaceFNum', 'ObjectSpaceNA', 'FloatByStopSize'.
    ray_aiming: 'Off', 'Paraxial' or 'Real'. 'Real' is required when a CoordinateBreak sits at or
      before the stop, or when the field angle exceeds 20 degrees.
    stop_surface: 0-based index of the aperture stop, applied after the surfaces are written.
    allow_warnings: write despite WARNING-level findings. CRITICAL findings always refuse.

    Returns the written surface table and the residual WARNING list. If it returns
    status=rejected, fix the listed findings and call again -- nothing was written, so there is
    no recovery file and no cleanup to do.
    """
    res = _apply_prescription(
        surfaces, fields, field_type, wavelengths, primary_wavelength_index,
        aperture_type, aperture_value, ray_aiming, stop_surface, allow_warnings,
    )
    return json.dumps(res, ensure_ascii=False, indent=2)


# ==============================================================================
# MCP Tools - Multi-Configuration & Confocal
# ==============================================================================

@app.tool()
def zemax_mce_setup(n_configs: int, reset: bool = False) -> str:
    """
    Set the number of configurations (new ones copy the last). reset=True first clears all MCE rows
    and collapses to one configuration.
    """
    return json.dumps(_mce_setup(n_configs, reset), ensure_ascii=False, indent=2)


@app.tool()
def zemax_mce_set_operand(
    operand_type: str,
    values: List[Any],
    param1: int = 0,
    param2: int = 0,
    param3: int = 0,
    row: Optional[int] = None,
    variable: bool = False,
) -> str:
    """
    Write one MCE row. operand_type: THIC, CRVT, PRAM, GLSS, WAVE, APER, SDIA, XFIE, YFIE, ...
    param1..3: e.g. THIC param1=surface; PRAM param1=surface, param2=parameter column.
    values: one per configuration (GLSS takes glass names). Without row, a row with the same type and
    params is updated, otherwise a new one is added. variable=True makes every cell a variable.
    """
    res = _mce_set_operand(operand_type, values, param1, param2, param3, row, variable)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_mce_get() -> str:
    """Read every MCE row with its value in each configuration."""
    return json.dumps(_mce_get(), ensure_ascii=False, indent=2)


@app.tool()
def zemax_setup_tissue_stack(
    gap_surface: int,
    tissue_layers: List[Dict[str, Any]],
    depths_um: List[float],
    cover_layers: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """
    RCM sample stack: insert cover (window, gel) and tissue layers after the immersion gap and make
    one configuration per focus depth; the gap thickness is re-solved per depth (paraxial focus).
    gap_surface: immersion medium just before the image surface.
    Layer: {"n": 1.40, "vd": 55, "thickness_um": 15} or {"material": "N-BK7", "thickness_um": 170};
    n is the index at the primary wavelength and must come from the user (skin reference:
    Ding et al. 2006, Phys. Med. Biol. 51:1479). The last tissue layer may omit thickness_um.
    depths_um: focus depths below the tissue surface, e.g. [0, 50, 100, 200].
    """
    res = _setup_tissue_stack(gap_surface, tissue_layers, depths_um, cover_layers)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_get_envelope(
    first_surface: Optional[int] = None,
    last_surface: Optional[int] = None,
    frame_surface: Optional[int] = None,
    rim_points: int = 36,
) -> str:
    """
    Optical-train envelope for handpiece / Blender design: bounding box, max clear diameter, axial path
    length and per-surface vertex + axis. Uses vertices plus rim points with sag; skips coordinate
    breaks. Default surfaces 1..image-1; coordinates global or in frame_surface's local frame.
    """
    res = _get_envelope(first_surface, last_surface, frame_surface, rim_points)
    return json.dumps(res, ensure_ascii=False, indent=2)


# ==============================================================================
# MCP Tools - Confocal Evaluation (Phase 2)
# ==============================================================================

@app.tool()
def zemax_run_huygens_psf(
    field: int = 1,
    wavelength: int = 1,
    config: Optional[int] = None,
) -> str:
    """
    Run Huygens PSF analysis and compute lateral FWHM and Strehl ratio.
    Returns FWHM (μm), Strehl ratio, diffraction-limited Airy FWHM, wavelength, and NA.
    field: 1-based field number (default 1, on-axis).
    wavelength: 1-based wavelength number (default 1).
    config: Optional 1-based configuration number for multi-config systems.
    """
    res = _run_huygens_psf(field, wavelength, config)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_confocal_response(
    defocus_range_um: float,
    num_steps: int = 21,
    field: int = 1,
    wavelength: int = 1,
    config: Optional[int] = None,
) -> str:
    """
    Compute confocal axial response by scanning defocus and measuring peak PSF intensity.
    Returns defocus positions, intensity profile, and axial FWHM.
    defocus_range_um: Total defocus range (e.g., 20 for ±10 μm scan).
    num_steps: Number of defocus positions (default 21).
    field: 1-based field number (default 1, on-axis).
    wavelength: 1-based wavelength number (default 1).
    config: Optional 1-based configuration number for multi-config systems.
    """
    res = _confocal_response(defocus_range_um, num_steps, field, wavelength, config)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_fiber_coupling(
    fiber_diameter_um: float,
    fiber_na: float,
    field: int = 1,
    wavelength: int = 1,
    config: Optional[int] = None,
) -> str:
    """
    Compute fiber coupling efficiency from PSF overlap integral with fiber core aperture.
    Returns coupling efficiency (0-1), fiber parameters, and wavelength.
    fiber_diameter_um: Fiber core diameter in microns.
    fiber_na: Fiber numerical aperture.
    field: 1-based field number (default 1, on-axis).
    wavelength: 1-based wavelength number (default 1).
    config: Optional 1-based configuration number for multi-config systems.
    """
    res = _fiber_coupling(fiber_diameter_um, fiber_na, field, wavelength, config)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_scan_pupil_check(
    scan_surface: int,
    pupil_surface: int,
    field: int = 1,
    wavelength: int = 1,
    config: Optional[int] = None,
) -> str:
    """
    Verify scan mirror images to entrance pupil (telecentric relay check).
    Returns magnification, pupil position offset, chief ray angle, and telecentricity flag.
    scan_surface: 1-based surface index of scan mirror.
    pupil_surface: 1-based surface index of entrance pupil (stop or objective front).
    field: 1-based field number (default 1, on-axis).
    wavelength: 1-based wavelength number (default 1).
    config: Optional 1-based configuration number for multi-config systems.
    """
    res = _scan_pupil_check(scan_surface, pupil_surface, field, wavelength, config)
    return json.dumps(res, ensure_ascii=False, indent=2)


# ==============================================================================
# MCP Tools - Tolerance & Manufacturability (Phase 3)
# ==============================================================================

@app.tool()
def zemax_run_tolerance_analysis(
    criterion: str = "RMS_Spot",
    num_trials: int = 100,
    compensators: Optional[List[int]] = None,
) -> str:
    """
    Run inverse sensitivity tolerance analysis.
    Returns nominal/mean/std performance, and per-tolerance sensitivity contributions.
    criterion: Performance criterion ("RMS_Spot", "RMS_Wavefront", "MTF").
    num_trials: Number of Monte Carlo trials (default 100).
    compensators: Optional list of compensator surface indices.
    """
    res = _run_tolerance_analysis(criterion, num_trials, compensators)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_audit_retroreflection(
    detector_surface: int,
    source_surface: Optional[int] = None,
    threshold_percent: float = 0.1,
) -> str:
    """
    Audit retroreflection from surfaces back to source/detector (confocal pinhole leak).
    Returns total retroreflection percentage and list of problem surfaces.
    detector_surface: Surface index of detector/pinhole.
    source_surface: Optional source surface (default: object surface).
    threshold_percent: Report surfaces with >threshold% retroreflection (default 0.1%).
    """
    res = _audit_retroreflection(detector_surface, source_surface, threshold_percent)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_generate_folded_drawing(
    output_path: str,
    unfold: bool = True,
    show_rays: bool = True,
    num_rays: int = 5,
) -> str:
    """
    Generate folded optical system drawing (layout with fold mirrors).
    Returns output path, number of surfaces, and total optical path length.
    output_path: Output file path (PNG, PDF, or EMF).
    unfold: If True, generate unfolded (straightened) layout (default True).
    show_rays: Show ray traces in drawing (default True).
    num_rays: Number of rays to trace per field (default 5).
    """
    res = _generate_folded_drawing(output_path, unfold, show_rays, num_rays)
    return json.dumps(res, ensure_ascii=False, indent=2)


# ==============================================================================
# MCP Tools - Mechanical Structure Generation (Phase 4)
# ==============================================================================

@app.tool()
def zemax_generate_barrel_assembly(
    first_surface: int = 1,
    last_surface: Optional[int] = None,
    barrel_od_mm: Optional[float] = None,
    wall_thickness_mm: float = 3.0,
    flange_thickness_mm: float = 5.0,
    barrel_material: str = "6061-T6",
    tolerance_grade: str = "Precision",
) -> str:
    """
    Generate parametric barrel assembly with ISO 286 clearance fits (H7/f7, H7/g6, H6/g5),
    max(SD) bores, -10..+50 C thermal clearance & Bayar elastomer thickness, and Yoder axial contact stress.
    tolerance_grade: 'Commercial', 'Precision' (default), or 'High-Precision'.
    """
    res = _generate_barrel_assembly(
        first_surface,
        last_surface,
        barrel_od_mm,
        wall_thickness_mm,
        flange_thickness_mm,
        barrel_material,
        tolerance_grade=tolerance_grade,
    )
    return json.dumps(res, ensure_ascii=False, separators=(",", ":"))


@app.tool()
def zemax_compute_optomech_spacing(
    element_surfaces: List[int],
    target_clearance_mm: float = 0.5,
) -> str:
    """
    Compute per-element edge thickness, mounting clearance, and stress risk assessment.
    element_surfaces: Lens front surface indices.
    """
    res = _compute_optomech_spacing(element_surfaces, target_clearance_mm)
    return json.dumps(res, ensure_ascii=False, separators=(",", ":"))


@app.tool()
def zemax_generate_mount_interface(
    mount_surface: int,
    interface_type: str = "C-mount",
    back_focal_distance_mm: Optional[float] = None,
) -> str:
    """
    Generate standard optical mount interface specification with standard_family.
    interface_type: 'C-mount', 'CS-mount', 'SM1', 'SM2', 'RMS', 'M25x0.75', 'M26x0.706', 'M27x0.75', 'M32x0.75', 'M42x0.75', or 'M42x1'.
    """
    res = _generate_mount_interface(mount_surface, interface_type, back_focal_distance_mm)
    return json.dumps(res, ensure_ascii=False, separators=(",", ":"))


# ==============================================================================
# MCP Tools - Optimization & Merit Function
# ==============================================================================

@app.tool()
def zemax_setup_merit_function(
    criterion: str = "RMS_Spot",
    reference: str = "Centroid",
    rings: int = 4,
    arms: int = 6,
    min_air_center: float = 0.5,
    max_air_center: float = 12.0,
    min_air_edge: float = 0.5,
    min_glass_center: float = 2.0,
    max_glass_center: float = 25.0,
    min_glass_edge: float = 1.0,
    target_efl: Optional[float] = None,
    efl_weight: float = 10.0,
    max_totr: Optional[float] = None,
    totr_weight: float = 1.0,
    max_internal_air: float = 12.0,
    max_barrel_length: Optional[float] = None,
    barrel_weight: float = 20.0,
) -> str:
    """
    Build a standard Merit Function with strict manufacturing and optomechanical compactness controls.
    Automatically configures:
    - Gaussian Quadrature pupil integration (rings, arms)
    - Fabrication boundary constraints (MNCA/MXCA/MNEA for air, MNCG/MXCG/MNEG for glass)
    - Strict internal element-to-element air gap constraint (MXCA <= 12.0 mm) preventing runaway air spaces
    - Optional upper bounds max_barrel_length (TTHI) and max_totr (TOTR), enforced by OPLT.
      Lengths below these maxima incur no penalty; bounds and their weights must be finite and positive.
    - Optional first-order focal length equality target (EFFL).
    criterion: 'RMS_Spot' (for geometric aberrations) or 'RMS_Wavefront' (near diffraction limit).
    reference: 'Centroid' or 'ChiefRay'.

    [SOP PREREQUISITE GATE]: Requires user approval of the design proposal before setting up optimization.
    """
    res = _setup_merit_function(
        criterion=criterion,
        reference=reference,
        rings=rings,
        arms=arms,
        min_air_center=min_air_center,
        max_air_center=max_air_center,
        min_air_edge=min_air_edge,
        min_glass_center=min_glass_center,
        max_glass_center=max_glass_center,
        min_glass_edge=min_glass_edge,
        target_efl=target_efl,
        efl_weight=efl_weight,
        max_totr=max_totr,
        totr_weight=totr_weight,
        max_internal_air=max_internal_air,
        max_barrel_length=max_barrel_length,
        barrel_weight=barrel_weight,
    )
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_add_operand(
    type_code: str,
    target: float,
    weight: float,
    param1: int = 0,
    param2: int = 0,
    param3: int = 0,
    param4: int = 0,
    position: Optional[int] = None,
    params: Optional[Dict[str, float]] = None,
) -> str:
    """
    Insert a custom optimization operand into the Merit Function Editor (MFE).
    type_code: Zemax operand code (e.g. 'EFFL', 'TOTR', 'MNCA', 'MNCG', 'SPHA', 'COMA', 'ASTI', 'MTFT', 'REAY', 'FICL', 'CONF').
    target: Target numerical value.
    weight: Optimization penalty weight.
    param1..param4: Legacy integer shortcuts for the first four columns (written only when non-zero).
    params: Any of Param1..Param8 by name ('param5') or column header ('Hx', 'Hy', 'Px', 'Py');
            floats allowed, e.g. REAY {"param1": 12, "param2": 1, "Hy": 1.0, "Py": 0.7}.
    """
    res = _add_operand(
        type_code=type_code,
        target=target,
        weight=weight,
        param1=param1,
        param2=param2,
        param3=param3,
        param4=param4,
        position=position,
        params=params,
    )
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_add_operands(operands: List[Dict[str, Any]]) -> str:
    """
    PREFERRED WAY TO WRITE A BLOCK OF OPERANDS: insert many merit-function operands in one call,
    then recalculate the merit function once. Use this for the AGENTS.md barrier matrix
    (EFLA / REAA / REAY / RAID / MXCA / MNEG / MNEA ...) instead of calling zemax_add_operand
    once per row.

    Cost: each zemax_add_operand is its own model operation (its own model snapshot) and ends
    with a full merit-function ray trace. A 10-row matrix therefore pays 10 snapshots and 10
    full evaluations; this call pays one of each.

    operands: a list of objects, each with the same fields as zemax_add_operand:
      type_code (str, required)  -- 'REAY', 'EFLA', 'MXCA', ...
      target (float)             -- defaults to 0.0
      weight (float)             -- defaults to 0.0
      param1..param4 (int)       -- legacy shortcuts, written only when non-zero
      params (object)            -- any of Param1..Param8 by name or column header, e.g. {"Py": 1.0}
      position (int, optional)   -- insert at an absolute row instead of appending
    Example:
      [{"type_code": "EFLA", "target": 35.0, "weight": 100.0, "param1": 2, "param2": 6},
       {"type_code": "REAY", "target": 0.0, "weight": 500.0, "param1": 9, "params": {"Py": 1.0}}]

    Transactional: every operand code is validated before anything is written, so one bad code
    rejects the whole block with nothing inserted. If a row fails mid-write, the rows this call
    already added are removed and the result reports rolled_back.
    """
    res = _add_operands(operands=operands)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_quick_focus(
    criterion: str = "SpotSizeRadial",
    use_centroid: bool = True,
) -> str:
    """
    Run Quick Focus tool on the current optical system to adjust the back focal distance (thickness of last lens/air surface).
    criterion: 'SpotSizeRadial' or 'RMSWavefront'.
    """
    res = _quick_focus(criterion, use_centroid)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_run_optimization(
    algorithm: str = "DLS",
    cycles: str = "Automatic",
    cores: int = 8,
    stagnation_threshold: float = 0.005,
    max_rounds: int = 6,
    round_timeout_seconds: float = 120.0,
) -> str:
    """
    Run Local Optimization on the current optical system.
    algorithm: 'DLS' (Damped Least Squares) or 'OD' (Orthogonal Descent).
    cycles: 'Automatic', '1', '5', '10', '50'.
    stagnation_threshold: In 'Automatic' mode, stop when a 10-cycle round improves MF by less than this fraction (0.005 = 0.5%).
    max_rounds: In 'Automatic' mode, maximum number of 10-cycle rounds (1..50).
    round_timeout_seconds: Per-round wall-clock budget (default 120 s); the whole call is also capped
      at 900 s. On timeout the native optimizer is cancelled, the model is restored to the start of
      that round, and the call returns status "partial" with the rounds completed.

    [SOP PREREQUISITE GATE]: Optimization runs MUST be preceded by web search of initial structures,
    deep optical thinking, design proposal review, and explicit user approval.
    """
    res = _run_optimization(
        algorithm=algorithm,
        cycles=cycles,
        cores=cores,
        stagnation_threshold=stagnation_threshold,
        max_rounds=max_rounds,
        round_timeout_seconds=round_timeout_seconds,
    )
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_run_hammer(timeout_seconds: int = 10) -> str:
    """
    Run Hammer Optimization to search broader parameter space for alternative local minima.
    timeout_seconds: Duration before terminating Hammer search (default: 10s).

    [SOP PREREQUISITE GATE]: Requires explicit user authorization before running global/hammer optimization.
    """
    res = _run_hammer(timeout_seconds=timeout_seconds)
    return json.dumps(res, ensure_ascii=False, indent=2)


# ==============================================================================
# MCP Tools - Optical Performance Analysis
# ==============================================================================

@app.tool()
def zemax_run_spot_diagram(
    field_index: Optional[int] = None,
    include_wavelength_detail: bool = False,
    config: Optional[int] = None,
) -> str:
    """
    Run Standard Spot Diagram analysis across fields and wavelengths.
    Returns RMS spot radius, GEO maximum radius, Airy disk radius, and diffraction limit diagnosis.
    field_index: Optional 1-based field index (if omitted, reports all fields).
    include_wavelength_detail: also break the spot down per wavelength. Costs one extra full
      Apply() cycle per wavelength, so it is off by default; the polychromatic result answers the
      usual question. Turn it on only to find which wavelength is dragging a field down.
    config: Optional 1-based multi-configuration index to evaluate (restored afterwards).
    """
    res = _run_spot_diagram(
        field_index=field_index,
        include_wavelength_detail=include_wavelength_detail,
        config=config,
    )
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_run_fft_mtf(
    max_frequency: float = 100.0,
    sample_size: str = "256x256",
    config: Optional[int] = None,
) -> str:
    """
    Run Fast Fourier Transform Modulation Transfer Function (FFT MTF) analysis.
    Returns spatial frequency response and tangential/sagittal MTF values.
    max_frequency: Maximum spatial frequency in cycles/mm.
    sample_size: Pupil sampling density ('128x128', '256x256', '512x512').
    config: Optional 1-based multi-configuration index to evaluate (restored afterwards).
    """
    res = _run_fft_mtf(max_frequency=max_frequency, sample_size=sample_size, config=config)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_run_ray_fan(field_index: Optional[int] = None, config: Optional[int] = None) -> str:
    """
    Run Ray Fan analysis (transverse ray aberrations Ey vs Py and Ex vs Px).
    Examines spherical aberration, coma, and astigmatism signatures.
    field_index: 1-based field to evaluate; omit to evaluate all fields.
    config: Optional 1-based multi-configuration index to evaluate (restored afterwards).
    """
    res = _run_ray_fan(field_index=field_index, config=config)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_run_wavefront_map(field_index: int = 1, config: Optional[int] = None) -> str:
    """
    Run Wavefront Map analysis to evaluate optical path difference (OPD).
    Returns Peak-to-Valley (PV) error, RMS wavefront error (in waves), and estimated Strehl ratio.
    field_index: 1-based field to evaluate.
    config: Optional 1-based multi-configuration index to evaluate (restored afterwards).
    """
    res = _run_wavefront_map(field_index=field_index, config=config)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_run_field_curvature_distortion(config: Optional[int] = None) -> str:
    """
    Run Field Curvature and Distortion analysis.
    Evaluates tangential/sagittal focal shifts and percentage distortion across the field.
    config: Optional 1-based multi-configuration index to evaluate (restored afterwards).
    """
    res = _run_field_curvature_distortion(config=config)
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_run_analysis_suite(
    analyses: Optional[List[str]] = None,
    max_frequency: float = 100.0,
    sample_size: str = "256x256",
    max_wavefront_fields: int = 5,
    mtf_min_at_30lp_mm: Optional[float] = None,
    distortion_max_pct: Optional[float] = None,
    config: Optional[int] = None,
    include_details: bool = False,
) -> str:
    """
    PREFERRED WAY TO JUDGE IMAGE QUALITY: run the whole analysis battery in ONE call and get back a
    compact PASS/WARN/FAIL verdict table, instead of five raw analysis dumps you then have to
    interpret. Use this after every optimization round. Drop to the individual analysis tools only
    when a row FAILs and you need the numbers behind it.

    analyses: any of 'wavefront', 'spot', 'mtf', 'ray_fan', 'field_curvature'. Default: the first
      three, run in the order given.
    max_frequency / sample_size: passed through to the FFT MTF run.
    max_wavefront_fields: run on at most this many magnitude-spaced actual fields, including endpoints; the
      verdict is taken from the worst field. Bounds the suite's cost on a many-field system.
    mtf_min_at_30lp_mm: optional tangential/sagittal MTF floor at 30 lp/mm. Omit it and the MTF row
      is reported as INFO (raw numbers, no verdict) -- pass it when the spec sets an MTF target.
    distortion_max_pct: optional |distortion| limit; the field-curvature row FAILs above it.
    config: Optional 1-based multi-configuration index for the whole suite (restored afterwards).

    Rows are judged on the project acceptance criteria -- Marechal lambda/14 RMS wavefront,
    Strehl >= 0.8, Rayleigh lambda/4 P-V as reference -- NOT on the Airy disk. Spot radius versus
    Airy radius is reported as INFO: geometric spot size is not an acceptance criterion here, so
    do not read an INFO spot row as a failure.
    """
    res = _run_analysis_suite(
        analyses=analyses,
        max_frequency=max_frequency,
        sample_size=sample_size,
        max_wavefront_fields=max_wavefront_fields,
        mtf_min_at_30lp_mm=mtf_min_at_30lp_mm,
        distortion_max_pct=distortion_max_pct,
        config=config,
        include_details=include_details,
    )
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_export_spot_diagram_plot(
    rings: int = 12, filename: str = "spot_diagram.png", config: Optional[int] = None
) -> str:
    """
    Render a Zemax-style spot diagram PNG (all fields x wavelengths, Airy disk circle,
    chief-ray reference) from a Batch Ray Trace into the active project's reports/ folder.
    rings: Hexapolar pupil rings (ring k holds 6k rays; default 12 -> 469 rays per wavelength).
    filename: Output PNG file name.
    config: Optional 1-based multi-configuration index to trace (restored afterwards).
    """
    res = _export_spot_diagram_plot(rings=rings, filename=filename, config=config)
    return json.dumps(res, ensure_ascii=False, indent=2)


# ==============================================================================
# MCP Tools - Design Rules Validation & Manual Knowledge
# ==============================================================================

@app.tool()
def zemax_validate_design_rules() -> str:
    """
    Perform a complete optical manufacturing and design integrity audit on the current system
    based on the criteria set forth in the Zemax OpticStudio User Manual.
    
    Checks include:
    - Knife-edge / negative edge thickness (lens geometry self-intersection)
    - Minimum glass center thickness (polishing fracture risk)
    - Minimum glass edge thickness (mounting & beveling feasibility)
    - Minimum center & edge air clearance (element collision risk)
    - Element aspect ratio (rigidity check)
    - Diameter:center-thickness ratio (thin-blank polishing cost)
    - Karow centering factor |D1/R1 + D2/R2| (automated bell-chuck centering feasibility)
    - Concentric radii margin (centering feasibility for same-sign radii)
    - Hemispheric and near-flat surface forms (unmakeable / untestable shapes)
    - High-field / large NA Ray Aiming requirement
    - Ray aiming when a CoordinateBreak sits at or before the stop
    """
    res = _validate_design_rules()
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_lookup_manual(query: str) -> str:
    """
    Search the embedded Zemax OpticStudio Manual Knowledge Base for optimization operands,
    design rules, coordinate conventions, and aberration control principles.
    query: Keyword, operand code (e.g. 'EFFL', 'MNCA', 'SPHA', 'MTFT', 'Air', 'Glass').
    """
    res = _lookup_manual(query)
    return json.dumps(res, ensure_ascii=False, indent=2)


# ==============================================================================
# CAD Export & Optomechanical Integration Tools
# ==============================================================================

@app.tool()
def zemax_export_cad(
    filepath: Optional[str] = None,
    project_name: Optional[str] = None,
    file_type: str = "STEP",
    surfaces_as_solids: bool = True,
    first_surface: Optional[int] = None,
    last_surface: Optional[int] = None,
    export_dummy_surfaces: bool = False,
    dummy_thickness: float = 0.0,
    export_rays: bool = False,
    num_rays: int = 1,
    wavelength_index: int = 0,
    field_index: int = 0,
    spline_segments: int = 32,
    tolerance: float = 0.001,
) -> str:
    """
    Export the current Zemax optical design to a standard 3D CAD file (STEP, IGES, SAT, STL).
    Specially optimized for SolidWorks MCP linkage: exports solid bodies (surfaces_as_solids=True)
    that can be directly opened, measured, and assembled into lens barrels in SolidWorks.

    Args:
        filepath: Destination file path. If omitted, saves to 'output/<project_name>/cad/<system_name>.<ext>'.
        project_name: Optional target project name to associate with this export.
        file_type: CAD format ('STEP', 'IGES', 'SAT', 'STL'). Default is 'STEP' (ISO 10303).
        surfaces_as_solids: If True, exports closed volumes as solid bodies for SolidWorks.
        first_surface: First surface to export (1-based).
        last_surface: Last surface to export.
        export_dummy_surfaces: Whether to export zero-thickness dummy surfaces / stops.
        dummy_thickness: Virtual thickness assigned to dummy surfaces if exported.
        export_rays: If True, traces and exports ray geometry into the CAD model.
        num_rays: Number of rays across pupil when export_rays is True.
        wavelength_index: Wavelength to trace (0 = all).
        field_index: Field to trace (0 = all).
        spline_segments: Spline curve interpolation segments (16, 32, 64, 128, 256, 512).
        tolerance: Chordal tolerance for NURBS tessellation (mm).
    """
    res = _export_cad(
        filepath=filepath,
        project_name=project_name,
        file_type=file_type,
        surfaces_as_solids=surfaces_as_solids,
        first_surface=first_surface,
        last_surface=last_surface,
        export_dummy_surfaces=export_dummy_surfaces,
        dummy_thickness=dummy_thickness,
        export_rays=export_rays,
        num_rays=num_rays,
        wavelength_index=wavelength_index,
        field_index=field_index,
        spline_segments=spline_segments,
        tolerance=tolerance,
    )
    return json.dumps(res, ensure_ascii=False, indent=2)


@app.tool()
def zemax_export_optical_drawing(
    element_index: Optional[int] = None,
    output_dir: Optional[str] = None,
    project_name: Optional[str] = None,
    drawing_standard: str = "GB/T 13323",
    iso_tolerance_grade: str = "Precision",
    generate_2d_plot: bool = True,
    export_dxf: bool = True,
    od_source: str = "standard",
    first_surface: Optional[int] = None,
    last_surface: Optional[int] = None,
    split_cemented: bool = False,
    overrides_file: Optional[str] = None,
    language: str = "zh",
) -> str:
    """
    Export pure single-standard optical CAD drawings (DXF/PNG/MD) keeping the fixed A4 layout and
    blank '单位'/'Company' value cell.
    IMPORTANT: Choose ONE pure drawing_standard ('GB/T 13323' or 'ISO 10110', NEVER mixed),
    and set language ('zh' for Chinese or 'en' for English) to match the user's conversation language.
    Args:
        element_index: 1-based element index (omit for all elements + assembly).
        output_dir / project_name: Target folder/project.
        drawing_standard: Pure standard 'GB/T 13323' (default) or 'ISO 10110'.
        iso_tolerance_grade: 'Commercial', 'Precision' (default), or 'High-Precision'.
        generate_2d_plot / export_dxf: Export PNG and editable ezdxf DXF.
        od_source: 'standard' or 'model' (uses MechanicalSemiDiameter + concave flat land).
        first_surface / last_surface: Optional sub-group range; split_cemented splits cemented parts.
        overrides_file: Optional UTF-8 JSON {"common": {...}, "elements": {...}, "assembly": {...}}.
        language: 'zh' (default) or 'en' — match the user's input language.
    """
    res = _export_optical_drawing(
        element_index=element_index,
        output_dir=output_dir,
        project_name=project_name,
        drawing_standard=drawing_standard,
        iso_tolerance_grade=iso_tolerance_grade,
        generate_2d_plot=generate_2d_plot,
        export_dxf=export_dxf,
        od_source=od_source,
        first_surface=first_surface,
        last_surface=last_surface,
        split_cemented=split_cemented,
        overrides=overrides_file,
        language=language,
    )
    return json.dumps(res, ensure_ascii=False, separators=(",", ":"))


@app.tool()
def zemax_export_prescription_for_cad(
    margin_mm: float = 2.0,
    output_filepath: Optional[str] = None,
    project_name: Optional[str] = None,
    barrel_radial_clearance_mm: float = 0.05,
    allow_stepped_spacers: bool = False,
    od_source: str = "standard",
    tolerance_grade: str = "Precision",
) -> str:
    """
    Opto-Mechanical Bridge: exports SolidWorks MCP payloads for lenses, spacers, dual retaining rings
    (with thread_spec & spanner_slots), and smooth h6 barrel (ISO 286 fit by tolerance_grade).
    Args:
        margin_mm: Rim margin over 2*SD. output_filepath / project_name: Target path/project.
        barrel_radial_clearance_mm: Radial bore fit clearance. allow_stepped_spacers: Opt-in for mixed ODs.
        od_source: 'standard' or 'model'. tolerance_grade: 'Commercial', 'Precision', or 'High-Precision'.
    """
    res = _export_prescription_for_cad(
        margin_mm=margin_mm,
        output_filepath=output_filepath,
        project_name=project_name,
        barrel_radial_clearance_mm=barrel_radial_clearance_mm,
        allow_stepped_spacers=allow_stepped_spacers,
        od_source=od_source,
        tolerance_grade=tolerance_grade,
    )
    return json.dumps(res, ensure_ascii=False, separators=(",", ":"))


@app.tool()
def zemax_export_solidworks_assembly(
    output_dir: Optional[str] = None,
    project_name: Optional[str] = None,
    zmx_filepath: Optional[str] = None,
    barrel_wall_mm: float = 3.0,
    bore_radial_clearance_mm: float = 0.007,
    retaining_ring_pitch_mm: float = 0.5,
    dry_run: bool = False,
    sw_template_path: Optional[str] = None,
    rear_retainer_mode: str = "auto",
    first_surface: Optional[int] = None,
    last_surface: Optional[int] = None,
    split_cemented: bool = False,
) -> str:
    """
    Build color-coded optomechanical assembly (.SLDPRT + pure ASCII STEP AP214) in SolidWorks 2025:
    analytic Create3PointArc spheres, concave-only flat lands, convex tangent cones, 3D ray-envelope
    and axial anti-hangup gates, integral rear/front barrel datum shoulder for monotonic drop-in stacks
    (or dual retaining rings when bi-directional), optional subgroup surface range & split_cemented,
    and LoadFile4 round-trip check.
    """
    res = _export_solidworks_assembly(
        output_dir=output_dir,
        project_name=project_name,
        zmx_filepath=zmx_filepath,
        barrel_wall_mm=barrel_wall_mm,
        bore_radial_clearance_mm=bore_radial_clearance_mm,
        retaining_ring_pitch_mm=retaining_ring_pitch_mm,
        dry_run=dry_run,
        sw_template_path=sw_template_path,
        rear_retainer_mode=rear_retainer_mode,
        first_surface=first_surface,
        last_surface=last_surface,
        split_cemented=split_cemented,
    )
    return json.dumps(res, ensure_ascii=False, separators=(",", ":"))


# ==============================================================================
# MCP Resources
# ==============================================================================

@app.resource("zemax://system/current")
def get_current_system_resource() -> str:
    """Live snapshot of the current Zemax optical design configuration."""
    return json.dumps(_get_system_data(), ensure_ascii=False, indent=2)


@app.resource("zemax://rules/summary")
def get_optical_rules_resource() -> str:
    """Zemax Application Manual optical manufacturing standards and rule thresholds."""
    rules = {
        "glass_center_thickness": ">= 1.0 mm (prevent distortion and cracking during polishing)",
        "glass_edge_thickness": ">= 1.0 mm (prevent knife-edge chipping and permit beveling)",
        "air_center_thickness": ">= 0.1 mm (thermal expansion clearance)",
        "air_edge_thickness": ">= 0.5 mm (prevent surface collision at rim)",
        "aspect_ratio": "CT / Diameter >= 0.08 ~ 0.10 for thin lenses",
        "ray_aiming": "Required if semi-field angle >= 20 deg or entrance pupil is strongly aberrated",
        "diffraction_limit_criterion": "If RMS spot radius <= Airy disk radius (1.22 * lambda * F/#), switch optimization to RMS Wavefront Error",
        "strehl_ratio": ">= 0.80 satisfies Marechal diffraction-limited criterion",
    }
    return json.dumps(rules, ensure_ascii=False, indent=2)


@app.resource("zemax://operands/catalog")
def get_operands_catalog_resource() -> str:
    """Complete catalog of supported Zemax optimization operands."""
    return json.dumps(OPERAND_DATABASE, ensure_ascii=False, indent=2)


@app.resource("zemax://workflow/sop")
def get_workflow_sop_resource() -> str:
    """Mandatory 4-Stage Autonomous Optical Design SOP documentation."""
    return MANDATORY_WORKFLOW_INSTRUCTIONS.strip()


@app.resource("zemax://proposal/current")
def get_current_proposal_resource() -> str:
    """Currently registered optical design proposal in this session."""
    return json.dumps(_get_current_design_proposal(), ensure_ascii=False, indent=2)


@app.resource("zemax://manual/expert_compactness_guide")
def get_expert_compactness_guide_resource() -> str:
    """Optical Design Expert Manual: Element Air Spacing, Optomechanical Assembly & Compactness Guidelines."""
    manual_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "domain", "optical_expert_manual.md")
    if os.path.exists(manual_path):
        with open(manual_path, "r", encoding="utf-8") as f:
            return f.read()
    return "Expert manual file not found."


@app.resource("zemax://manual/expert_design_guide")
def get_expert_design_guide_resource() -> str:
    """Optical Design Expert Manual: Full Lifecycle System Design, Aberration Balancing, Glass Selection & DFM Standards."""
    manual_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "domain", "optical_expert_manual.md")
    if os.path.exists(manual_path):
        with open(manual_path, "r", encoding="utf-8") as f:
            return f.read()
    return "Expert manual file not found."


# Workbench resources: attach as context (@-mention) or subscribe for updates.
# Read-only; they mirror optiforge_workbench_status / optiforge_workbench_view.

@app.resource("optiforge://workbench/status", name="workbench_status", title="工作台状态",
              mime_type="application/json")
def workbench_status_resource() -> str:
    """Service, active project, current model, online pages, running work and pending design tasks."""
    from core.workbench_resources import status_resource
    return status_resource()


@app.resource("optiforge://workbench/model", name="workbench_model", title="当前模型与光路",
              mime_type="application/json")
def workbench_model_resource() -> str:
    """Current model surfaces, revision and cached ray trace summary (read-only)."""
    from core.workbench_resources import model_resource
    return model_resource()


@app.resource("optiforge://workbench/stages", name="workbench_stages", title="四阶段归档",
              mime_type="application/json")
def workbench_stages_resource() -> str:
    """Per-stage metrics read from immutable archives; archived is not accepted."""
    from core.workbench_resources import stages_resource
    return stages_resource()


@app.resource("optiforge://workbench/analysis", name="workbench_analysis", title="最近像质分析",
              mime_type="application/json")
def workbench_analysis_resource() -> str:
    """Newest cached analysis with its original verdicts and whether it is current."""
    from core.workbench_resources import analysis_resource
    return analysis_resource()


@app.resource("optiforge://workbench/layout.png", name="workbench_layout_png", title="光路截面图",
              mime_type="image/png")
def workbench_layout_png() -> bytes:
    """Current 2D lens section with cached real rays, as PNG."""
    from core.workbench_resources import picture
    return picture("layout")


@app.resource("optiforge://workbench/stages.png", name="workbench_stages_png", title="阶段收敛图",
              mime_type="image/png")
def workbench_stages_png() -> bytes:
    """Lens overlay and per-stage wavefront / MTF / spot charts, as PNG."""
    from core.workbench_resources import picture
    return picture("stages")


@app.resource("optiforge://workbench/analysis.png", name="workbench_analysis_png", title="像质分析图",
              mime_type="image/png")
def workbench_analysis_png() -> bytes:
    """MTF curves and worst-field spot of the newest cached analysis, as PNG."""
    from core.workbench_resources import picture
    return picture("analysis")


# ==============================================================================
# MCP Prompts
# ==============================================================================

@app.prompt("optical_design_workflow")
def optical_design_workflow_prompt(target_optical_task: str) -> str:
    """
    Standard Operating Procedure prompt guiding the AI agent through the mandatory
    5-stage optical design closed-loop protocol.
    """
    return (
        f"You are tasked with the following optical engineering design: {target_optical_task}\n\n"
        "MANDATORY 5-STAGE WORKFLOW:\n"
        "0. Specification Completeness Audit: Call `zemax_audit_requirements` to check if key parameters "
        "(EFL, F/#, FOV/Sensor, Wavelength, Pixel Pitch, TOTR, WD) are provided. If incomplete, HALT and "
        "interactively ask the user to clarify missing parameters with recommended defaults!\n"
        "1. Web Search Initial Structure: Search patent databases, literature, or optical handbooks (Smith, Kingslake) "
        "to find proven baseline configurations matching the target specs.\n"
        "2. Deep Optical Thinking: Calculate first-order Gaussian parameters (EPD, optical invariant), Seidel aberration "
        "budget, and crown-flint chromatic aberration balance under strict internal air gap (<= 12mm) constraints.\n"
        "3. Design Proposal Review: Call `zemax_register_design_proposal` and present the complete proposal to the user.\n"
        "4. User Confirmation Gate: HALT and ask the user for confirmation. DO NOT call Zemax simulation/optimization "
        "tools until explicit approval is granted."
    )


@app.prompt("optiforge_show_workbench")
def optiforge_show_workbench_prompt(view: str = "layout") -> str:
    """Show the local OptiForge workbench (lens / stages / analysis) inside this chat."""
    return (
        "Show me the OptiForge workbench in this conversation.\n"
        "1. Call `optiforge_workbench_status` and read `service_instance_id`, the active project and "
        "which page each online frontend shows.\n"
        f"2. Call `optiforge_workbench_view` with that service_instance_id and view=\"{view}\" "
        "(layout, stages or analysis). Display the returned picture and summarize it in a few lines, "
        "keeping the tool's verdicts exactly as returned (spot vs Airy is diagnostic INFO).\n"
        "3. Give me the `workbench_url` so I can open the live page. If a frontend is online and you point "
        "at something specific (a surface, an analysis tab and field, a stage), call "
        "`optiforge_workbench_navigate` with `focus` and tell me the receipt's actual_focus and reason.\n"
        "4. This view is read-only: do not run traces, analyses or modeling tools, and do not treat "
        "archived results as acceptance."
    )


@app.prompt("optiforge_pick_up_task")
def optiforge_pick_up_task_prompt() -> str:
    """Pick up the next request I submitted from the OptiForge workbench UI."""
    return (
        "Pick up the next task I submitted in the OptiForge workbench.\n"
        "1. Call `optiforge_workbench_status` for service_instance_id and the active project.\n"
        "2. Call `optiforge_workbench_wait_for_task` (timeout_ms up to 20000). If idle, tell me and stop.\n"
        "3. Re-read with `zemax_design_workflow(action=\"view\")` and `zemax_list_design_tasks`, then "
        "claim the exact current version with `zemax_claim_design_task`. Claiming is not optical approval.\n"
        "4. Follow the task kind: research tasks follow Steps 0-3 of the mandatory workflow and end with "
        "`zemax_register_design_proposal`; never confirm a proposal yourself. Model handoffs require a "
        "proposal I confirmed in the workbench; you MUST open every optimization stage with `milestone_start` and close it with `milestone_report` "
        "(archive_geometry and an explicit quality_result_id).\n"
        "5. After each meaningful step call `optiforge_workbench_view` so I can see the result here, and "
        "report progress with `zemax_update_design_task`."
    )


# ==============================================================================
# Server Entry Point
# ==============================================================================

def main():
    import sys
    # Configure stdout for utf-8 stdio communication
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    app.run(transport="stdio")


if __name__ == "__main__":
    main()
