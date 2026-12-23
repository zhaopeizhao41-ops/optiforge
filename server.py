"""
OptiForge - AI-native optical engineering platform over the Zemax ZOS-API & Optiland.

Exposes the 5-stage closed-loop optical design SOP, quality gates, fabrication
rules, analysis/optimization, tolerance, CAD and optomechanical deliverables as
MCP tools, resources and prompts.
"""

from contextlib import asynccontextmanager
import inspect
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Literal, Optional, get_type_hints
import urllib.request

_ROOT_DIR = Path(__file__).resolve().parent
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))

from core.runtime_bootstrap import (  # noqa: E402
    apply_cli_engine_args as _apply_cli_engine_args,
    ensure_mcp_runtime_paths,
)


def _ensure_mcp_runtime_paths() -> None:
    ensure_mcp_runtime_paths(_ROOT_DIR)


_ensure_mcp_runtime_paths()

if __name__ == "__main__":
    _apply_cli_engine_args(sys.argv[1:])

from mcp.server.apps import Apps  # noqa: E402
from mcp.server.mcpserver import Image, MCPServer  # noqa: E402
from mcp.server.subscriptions import InMemorySubscriptionBus  # noqa: E402
from pydantic import StrictInt, StrictStr  # noqa: E402

from core.workbench_client import loopback_connect_url, route_tool_aliases  # noqa: E402
from core.workbench_control import WorkbenchControlClient, WorkbenchControlError, public_control_error  # noqa: E402
from core.workbench_task_waiter import WorkbenchTaskWaiter  # noqa: E402
from domain.operand_kb import OPERAND_DATABASE  # noqa: E402
from domain.zemax_rules import OpticalRuleCheck  # noqa: E402, F401
import tools as _tools_mod  # noqa: E402
from tools.workbench_tools import zemax_get_workbench_snapshot as _get_workbench_snapshot  # noqa: E402

# Bind module-level `_<short>` tool aliases so route_tool_aliases(globals()) can re-target them.
_get_current_design_proposal = _tools_mod.get_current_design_proposal
_BOUND_TOOL_NAMES = (
    "zemax_system_info", "zemax_new_file", "zemax_load_file", "zemax_save_file",
    "zemax_get_system_data", "zemax_load_template", "zemax_register_design_proposal",
    "zemax_confirm_design_proposal", "zemax_audit_requirements", "zemax_set_project",
    "zemax_get_project", "zemax_list_projects", "zemax_design_workflow", "zemax_list_design_tasks",
    "zemax_claim_design_task", "zemax_update_design_task", "zemax_set_aperture", "zemax_set_fields",
    "zemax_set_wavelengths", "zemax_set_ray_aiming", "zemax_surface_operations",
    "zemax_insert_surface", "zemax_delete_surface", "zemax_set_solve", "zemax_set_surface_type",
    "zemax_set_surface_params", "zemax_add_fold_mirror", "zemax_add_scan_mirror",
    "zemax_apply_prescription", "zemax_mce_setup", "zemax_mce_set_operand", "zemax_mce_get",
    "zemax_setup_tissue_stack", "zemax_get_envelope", "zemax_run_huygens_psf",
    "zemax_confocal_response", "zemax_fiber_coupling", "zemax_scan_pupil_check",
    "zemax_run_tolerance_analysis", "zemax_audit_retroreflection", "zemax_generate_folded_drawing",
    "zemax_generate_barrel_assembly", "zemax_compute_optomech_spacing",
    "zemax_generate_mount_interface", "zemax_setup_merit_function", "zemax_add_operand",
    "zemax_add_operands", "zemax_quick_focus", "zemax_run_optimization", "zemax_run_hammer",
    "zemax_run_spot_diagram", "zemax_run_fft_mtf", "zemax_run_ray_fan", "zemax_run_wavefront_map",
    "zemax_run_field_curvature_distortion", "zemax_run_analysis_suite",
    "zemax_export_spot_diagram_plot", "zemax_validate_design_rules", "zemax_lookup_manual",
    "zemax_export_cad", "zemax_export_optical_drawing", "zemax_export_prescription_for_cad",
    "zemax_export_solidworks_assembly",
)
for _tname in _BOUND_TOOL_NAMES:
    globals()["_" + _tname[len("zemax_"):]] = getattr(_tools_mod, _tname)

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
        token = json.loads(Path(service_file).read_text(encoding="utf-8")).get("token")
        if not token:
            return default
        req = urllib.request.Request(
            loopback_connect_url(url).rstrip("/") + "/api/state",
            headers={"X-OptiForge-Token": token},
        )
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=2.0) as resp:
            state = json.load(resp)
        pending = (state.get("tasks") or {}).get("pending") or []
        running = next((t for t in pending if t.get("status") == "running"), None)
        if running:
            progress = running.get("progress")
            if isinstance(progress, dict) and progress.get("round"):
                r, rounds, mf = progress.get("round"), progress.get("rounds"), progress.get("merit_after")
                round_text = f"第 {r}/{rounds} 轮" if rounds else f"第 {r} 轮"
                mf_text = f"，MF {mf}" if mf is not None else ""
                return f"正在运行 {tool_name}：{round_text}{mf_text}（已耗时 {elapsed_i}s）"
            running_tool = running.get("tool")
            matched = running_tool == tool_name or (tool_name == "zemax_run_analysis_suite" and running_tool == "__analysis__")
            if running_tool and not matched:
                return f"正在排队执行 {tool_name}，等待 {running_tool} 完成（已耗时 {elapsed_i}s）"
        for summary in reversed(state.get("analysis_summary") or []):
            if summary.get("status") == "running" and summary.get("current_item"):
                field = summary.get("current_field")
                field_text = f" F{field}" if field is not None else ""
                return f"正在运行 {tool_name}：{summary['current_item']}{field_text}（已耗时 {elapsed_i}s）"
    except Exception:
        pass
    return default


class _OptiForgeMCPServer(MCPServer):
    """Emit periodic MCP progress notifications while long tools run."""

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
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

# MCP Apps (io.modelcontextprotocol/ui): inline read-only panel with text + PNG fallback.
WORKBENCH_VIEW_APP = "ui://optiforge/workbench-view.html"
_apps = Apps()
_apps.add_html_resource(
    WORKBENCH_VIEW_APP,
    (_ROOT_DIR / "core" / "mcp_apps" / "workbench_view.html").read_text(encoding="utf-8"),
    name="workbench_view_app",
    title="OptiForge 工作台视图",
    description="Read-only workbench panel: lens, stage convergence or analysis picture with key numbers.",
    prefers_border=True,
)


@_apps.tool(resource_uri=WORKBENCH_VIEW_APP)
def optiforge_workbench_view(
    service_instance_id: StrictStr,
    view: Literal["layout", "stages", "analysis"] = "layout",
    project_name: Optional[StrictStr] = None,
) -> list[str | Image]:
    """Show the user what the workbench shows: JSON summary + PNG picture (read-only).
    view: 'layout' (2D lens + cached rays), 'stages' (4 archived optimization stages), or
    'analysis' (newest cached MTF + worst-field spot). Never runs native calls or changes approval.
    Spot vs Airy is diagnostic INFO; get service_instance_id from optiforge_workbench_status.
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
# MCP Tools - Workbench Control
# ==============================================================================

def _control_result(method: str, *args: Any, **kwargs: Any) -> str:
    try:
        client = WorkbenchControlClient.from_environment()
        return json.dumps(getattr(client, method)(*args, **kwargs), ensure_ascii=False, indent=2)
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
def optiforge_workbench_events(service_instance_id: str, after_seq: int = 0, timeout_ms: int = 0) -> str:
    """Read existing task/model events from the workbench service.

    Reuses /api/events; after_seq is the event cursor and timeout_ms is 0..20000.
    Events are a stream the host must read/claim explicitly; this does not wake
    an arbitrary agent.
    """
    return _control_result("events", service_instance_id, after_seq, timeout_ms)


@app.tool()
def optiforge_workbench_wait_for_task(
    service_instance_id: StrictStr,
    project_name: StrictStr,
    after_seq: StrictInt = 0,
    timeout_ms: StrictInt = 20000,
) -> str:
    """Wait for pending design task candidates in the active project (timeout_ms 0..20000).
    Returns ready/idle, task summaries, workflow context, and next_seq. Candidates are hints, not
    authorization: re-read/list and claim current versions before executing.
    """
    try:
        client = WorkbenchControlClient.from_environment()
        value = WorkbenchTaskWaiter(client).wait_for_task(service_instance_id, project_name, after_seq, timeout_ms)
        return json.dumps(value, ensure_ascii=False, indent=2)
    except WorkbenchControlError as error:
        return json.dumps(public_control_error(error), ensure_ascii=False, indent=2)


@app.tool()
def optiforge_workbench_navigate(
    service_instance_id: str,
    ui_session_id: str,
    page: str,
    request_id: str,
    focus: Optional[Dict[str, Any]] = None,
) -> str:
    """Request an online frontend session to switch page ('workflow'|'design'|'analysis') with optional focus:
    design {"surface": 3}; analysis {"tab": "overview|mtf|wavefront|spot|ray_fan|field_curvature", "field": 2};
    workflow {"tab": "requirements|proposal|tasks|milestones", "stage": "stage_1".."stage_4"}.
    Returns accepted + command_id; check applied/rejected status via optiforge_workbench_status().commands.
    """
    return _control_result("navigate", service_instance_id, ui_session_id, page, request_id, focus)


# ==============================================================================
# MCP Tools - Optical Engine (Declarative Registration with Dynamic Alias Lookup)
# ==============================================================================

def _dump_tool_result(res: Any, mode: str) -> str:
    if mode == "plain":
        return json.dumps(res, ensure_ascii=False)
    if mode == "compact":
        return json.dumps(res, ensure_ascii=False, separators=(",", ":"))
    return json.dumps(res, ensure_ascii=False, indent=2)


def _register_zemax_tool(
    alias_name: str,
    description: str,
    *,
    mode: str = "indent",
    exclude: tuple[str, ...] = (),
    rename: Optional[Dict[str, str]] = None,
    annotations: Optional[Dict[str, Any]] = None,
) -> None:
    """Wrap a tools.* alias as an MCP tool with exact signature/schema and late globals() lookup."""
    base = inspect.unwrap(globals()[alias_name])
    tool_name = base.__name__
    rename_to_orig = dict(rename or {})
    orig_to_exposed = {orig: exposed for exposed, orig in rename_to_orig.items()}
    ann_overrides = dict(annotations or {})
    try:
        resolved_hints = get_type_hints(base)
    except Exception:
        resolved_hints = {}

    params = []
    wrapper_annotations: Dict[str, Any] = {}
    for p in inspect.signature(base).parameters.values():
        if p.name in exclude:
            continue
        exposed_name = orig_to_exposed.get(p.name, p.name)
        ann = ann_overrides.get(exposed_name, resolved_hints.get(p.name, p.annotation))
        params.append(inspect.Parameter(exposed_name, p.kind, default=p.default, annotation=ann))
        if ann is not inspect.Parameter.empty:
            wrapper_annotations[exposed_name] = ann
    sig = inspect.Signature(params, return_annotation=str)
    wrapper_annotations["return"] = str

    def _wrapper(*args: Any, **kwargs: Any) -> str:
        bound = sig.bind(*args, **kwargs)
        bound.apply_defaults()
        call_kwargs = {rename_to_orig.get(k, k): v for k, v in bound.arguments.items()}
        return _dump_tool_result(globals()[alias_name](**call_kwargs), mode)

    _wrapper.__name__ = tool_name
    _wrapper.__qualname__ = tool_name
    _wrapper.__doc__ = description
    _wrapper.__signature__ = sig  # type: ignore[attr-defined]
    _wrapper.__annotations__ = wrapper_annotations
    app.tool()(_wrapper)
    globals()[tool_name] = _wrapper


_CONFOCAL_FIELD_ANN: Dict[str, Any] = {"field": int, "wavelength": int, "config": Optional[int]}

_ZEMAX_TOOL_SPECS: List[tuple[str, str, Dict[str, Any]]] = [
    ("_get_workbench_snapshot", "Read the active model and its supported YZ contours for the local workbench.", {}),
    ("_system_info", "\nGet current Zemax OpticStudio status, active license, primary system parameters,\nand first-order optical properties (EFL, F/#, EPD, TOTR).\n", {}),
    ("_audit_requirements", "\nStep 0: Optical Requirements Specification (ORS) Audit & Clarification Tool.\nExamines input optical requirements against standard industry Optical Requirements\nSpecifications (ORS) matrices, detects missing core/recommended parameters, and\ngenerates tailored clarification questions with sensible default recommendations.\n\nCall this tool FIRST whenever a user proposes an optical design or improvement task.\nIf the status is 'NEEDS_CLARIFICATION', ask the user the returned clarification questions\nbefore searching initial structures or simulating.\n", {}),
    ("_register_design_proposal", '\nRegister, format, and audit an optical design proposal before Zemax simulation (Step 3 gate).\nRequires prior web/patent search and first-order + Seidel + glass pairing deduction; keep\nuser_confirmed_to_simulate=False on new task claims and await user gate approval.\nstructure_diagram (optional): {"schema_version": 1, "nodes": [{"kind": "object", "label": "物方"},\n{"kind": "lens_group", "label": "前组", "element_count": 2}, {"kind": "stop", "label": "光阑"},\n{"kind": "image", "label": "像方"}], "caption": "..."} with kind in object|lens_group|stop|mirror|grating|module|image.\n', {}),
    ("_confirm_design_proposal", '\nOpen (or close) the Step 4 confirmation gate on an already-registered design proposal.\n\nCall this ONLY after the user has reviewed the proposal and explicitly approved\n("同意" / "开始仿真" / "proceed"). This is the supported way to release the gate — the\nproposal does not need to be re-registered. Pass user_confirmed_to_simulate=False to\nrevoke a previous approval.\n', {}),
    ("_design_workflow", "Persistent project/requirements/proposal/milestone workflow (native-independent).\nView first and pass returned context as expected_workflow on writes.\nActions: view, select ({create}), save ({system_type,specs,sources,user_prompt,constraints}),\naudit, submit ({request_id,kind,user_text,target?}), confirm ({request_id}, ONLY after human approval),\nretry ({request_id,version}), milestone_start ({request_id,version,lease_token,stage_id,attempt_id,note}),\nmilestone_report ({request_id,version,lease_token,attempt_id,status,operation_ids,note,archive_geometry?,quality_result_id?}),\nmilestone_artifact / milestone_quality_artifact ({source:{service_instance_id,project_name},artifact_id}).\nSubmit kinds: initial_proposal | proposal_revision | surface_question. Stages: stage_1..stage_4.\n", {"mode": "plain"}),
    ("_list_design_tasks", "List current tasks, or explicitly read older terminal history.\n\nhistory: {source:{service_instance_id,project_name},limit?:1..50,cursor?:str}.\nHistory is read-only and requires the current trusted host source. Its cursor\nfixes an insertion boundary; refresh to discover later status changes.\n", {"mode": "plain"}),
    ("_claim_design_task", "Atomically claim a pending task; token is returned only to the claimant.\n\nTask claim never grants optical simulation authority. Use the frozen specs\nfor research, register a real proposal with workflow_context/task_claim,\nthen report its proposal_hash. Expiry requires explicit retry, no auto replay.\n", {"mode": "plain"}),
    ("_update_design_task", "Report progress/completed/failed with exact claim version and lease token.\n\nResearch completion requires the current proposal hash registered for this\ntask. Explanation completion requires text. Does not auto-renew a lease.\n", {"mode": "plain"}),
    ("_new_file", "\nCreate a clean, new sequential optical design in Zemax OpticStudio.\nAutomatically enables standard optical glass catalogs (default: SCHOTT and CDGM).\n\n[SOP PREREQUISITE GATE]: Before creating a new design file for a design task,\nthe agent MUST perform web search for initial structures, conduct deep optical thinking,\npresent a structured design proposal for review, and receive explicit user authorization.\n", {}),
    ("_load_file", "\nLoad an existing Zemax .zos or .zmx optical design file from disk.\nfilepath: Absolute path to the .zos or .zmx file.\n", {}),
    ("_set_project", "\nSet or create the active optical project workspace under 'output/<project_name>/' with isolated\ncad/, drawings/, optomech/, and reports/ subdirectories for all subsequent saves and exports.\n", {}),
    ("_get_project", "\nGet the currently active project workspace information, root path, and subdirectories.\n", {}),
    ("_list_projects", "\nList all optical design projects currently stored under the 'output/' directory.\n", {}),
    ("_save_file", "\nSave the active optical design to disk in .zmx (classic ASCII) or .zos format.\nfilepath: Destination path (e.g. 'output/<project_name>/<project_name>.zmx').\nproject_name: Optional target project name to activate.\nIf omitted, automatically saves into the active project folder 'output/<project_name>/<project_name>.zmx'.\n", {"exclude": ("skip_quality_gates",)}),
    ("_get_system_data", "\nRetrieve comprehensive data of the current optical system:\nAll surface parameters (radius, thickness, material, semi-diameter, conic, comment, solves),\nfields list, wavelengths list, and aperture parameters.\n", {}),
    ("_load_template", "\nInstantiate a classic optical design template into Zemax.\ntemplate_id: 'singlet_bk7', 'achromat_doublet', or 'cooke_triplet'.\n\n[SOP PREREQUISITE GATE]: Review proposal with user and receive confirmation before loading templates for a new design.\n", {}),
    ("_set_aperture", "\nSet system aperture type and value.\naperture_type: 'EPD' (Entrance Pupil Diameter), 'ImageSpaceFNum' (F-Number), 'ObjectSpaceNA' (Numerical Aperture), 'FloatByStopSize'.\naperture_value: Aperture value (e.g. 25.0 for 25mm EPD, or 4.0 for F/4).\n", {}),
    ("_set_fields", '\nConfigure optical fields of view.\nfield_type: \'Angle\' (degrees), \'ObjectHeight\' (mm), \'ParaxialImageHeight\' (mm), \'RealImageHeight\' (mm).\nfields: List of field dicts, e.g. [{"x": 0.0, "y": 0.0, "weight": 1.0}, {"x": 0.0, "y": 14.0, "weight": 1.0}]\n', {}),
    ("_set_wavelengths", '\nConfigure wavelengths in micrometers.\nwavelengths: List of dicts, e.g. [{"wavelength_um": 0.58756, "weight": 1.0}, {"wavelength_um": 0.48613, "weight": 1.0}].\nprimary_index: 1-based index of primary wavelength (default: 1).\n', {}),
    ("_set_ray_aiming", "\nSet Ray Aiming mode.\nmethod: 'Off', 'Paraxial', or 'Real'.\nRequired by Zemax manual when field angle > 20 degrees or optical speed / pupil aberrations are large.\n", {}),
    ("_surface_operations", "\nModify a single LDE surface (0=Object, 1..N=optics, last=Image; prefer zemax_apply_prescription for full tables).\nParameters: radius (mm), thickness (mm), material (glass name or '' for air), semi_diameter (mm),\nmechanical_semi_diameter (MEMA, mm), conic, comment, is_stop (bool). Requires confirmed proposal gate.\n", {}),
    ("_insert_surface", "\nInsert a new blank surface at the specified index in the LDE.\nsurface_index: Target index (1 to N).\n", {}),
    ("_delete_surface", "\nRemove an existing surface from the LDE.\nsurface_index: Surface index to remove (cannot delete Object 0 or Image surface).\n", {}),
    ("_set_solve", '\nConfigure a solve on a surface cell.\nsurface_index: Surface index.\ncell: \'radius\', \'thickness\', or \'semidiameter\'.\nsolve_type: \'variable\' (for optimization), \'fixed\', \'fnumber\', \'pickup\', \'marginal_ray_angle\', \'marginal_ray_height\', \'edgethickness\'.\nparams: Optional dict of solve parameters (e.g. {"f_number": 5.0} or {"source_surface": 1, "scale": 1.0}).\n', {}),
    ("_set_surface_type", "\nChange a surface type by ZOSAPI SurfaceType name: Standard, EvenAspheric, OddAsphere,\nCoordinateBreak, Toroidal, Paraxial, ... (case-insensitive).\n", {}),
    ("_set_surface_params", '\nWrite LDE parameter columns. Keys: par1..par12, or aliases for the surface type:\nCoordinateBreak: decenter_x, decenter_y, tilt_x, tilt_y, tilt_z (deg), order (0/1);\nEvenAspheric: a2, a4, ..., a16;\nDiffractionGrating: lines_per_um (Par1), order (Par2) -- both are required for the grating\n  to disperse anything, and Material must be MIRROR for a reflection grating.\nExample: {"tilt_x": 45, "order": 0}.\n', {}),
    ("_add_fold_mirror", "\nTurn a flat, air-spaced Standard dummy surface (not the stop) into a fold mirror: CB, MIRROR, CB.\nreflect_angle_deg: total beam deflection. axis: 'x' or 'y' (tilt axis). Adds 2 surfaces.\n", {}),
    ("_add_scan_mirror", "\nGalvo / MEMS scan mirror: a fold mirror whose mechanical tilt changes per configuration.\nscan_angles_deg: one mechanical angle per configuration about the fold axis, e.g. [-0.5, 0, 0.5],\nor [fold, cross] pairs for a 2-axis MEMS, e.g. [[-0.5, 0], [0, 0.5]]. The beam moves ~2x the angle.\nA single-configuration system is expanded to one configuration per angle. Downstream optics keep\nthe nominal fold axis (CB2 picks up CB1 with scale -1, offset 2*theta0).\n", {}),
    ("_apply_prescription", '\nPREFERRED WAY TO BUILD A MODEL: write the complete prescription (Object..Image surfaces, fields,\nwavelengths, aperture, ray aiming, stop) in ONE atomic call; pre-validates DFM rules and rejects\nCRITICAL violations cleanly before writing (allow_warnings=True allows WARNINGs).\nsurfaces: ordered list (Object..Image) of {radius (float|\'flat\'|\'inf\'), thickness (mm), material,\n  semi_diameter, mechanical_semi_diameter, conic, comment, type, params, is_stop}.\nfields: [{"x", "y", "weight"}] with field_type (\'Angle\'|\'ObjectHeight\'|\'ParaxialImageHeight\'|\'RealImageHeight\').\nwavelengths: [{"wavelength_um", "weight"}]; aperture_type: \'EPD\'|\'ImageSpaceFNum\'|\'ObjectSpaceNA\'|\'FloatByStopSize\';\nray_aiming: \'Off\'|\'Paraxial\'|\'Real\'; stop_surface: 0-based index.\n', {}),
    ("_mce_setup", "\nSet the number of configurations (new ones copy the last). reset=True first clears all MCE rows\nand collapses to one configuration.\n", {}),
    ("_mce_set_operand", "\nWrite one MCE row. operand_type: THIC, CRVT, PRAM, GLSS, WAVE, APER, SDIA, XFIE, YFIE, ...\nparam1..3: e.g. THIC param1=surface; PRAM param1=surface, param2=parameter column.\nvalues: one per configuration (GLSS takes glass names). Without row, a row with the same type and\nparams is updated, otherwise a new one is added. variable=True makes every cell a variable.\n", {"annotations": {"row": Optional[int]}}),
    ("_mce_get", "Read every MCE row with its value in each configuration.", {}),
    ("_setup_tissue_stack", '\nRCM sample stack: insert cover (window, gel) and tissue layers after the immersion gap and make\none configuration per focus depth; the gap thickness is re-solved per depth (paraxial focus).\ngap_surface: immersion medium just before the image surface.\nLayer: {"n": 1.40, "vd": 55, "thickness_um": 15} or {"material": "N-BK7", "thickness_um": 170};\nn is the index at the primary wavelength and must come from the user (skin reference:\nDing et al. 2006, Phys. Med. Biol. 51:1479). The last tissue layer may omit thickness_um.\ndepths_um: focus depths below the tissue surface, e.g. [0, 50, 100, 200].\n', {}),
    ("_get_envelope", "\nOptical-train envelope for handpiece / Blender design: bounding box, max clear diameter, axial path\nlength and per-surface vertex + axis. Uses vertices plus rim points with sag; skips coordinate\nbreaks. Default surfaces 1..image-1; coordinates global or in frame_surface's local frame.\n", {}),
    ("_run_huygens_psf", "\nRun Huygens PSF analysis and compute lateral FWHM and Strehl ratio.\nReturns FWHM (μm), Strehl ratio, diffraction-limited Airy FWHM, wavelength, and NA.\nfield: 1-based field number (default 1, on-axis).\nwavelength: 1-based wavelength number (default 1).\nconfig: Optional 1-based configuration number for multi-config systems.\n", {"annotations": _CONFOCAL_FIELD_ANN}),
    ("_confocal_response", "\nCompute confocal axial response by scanning defocus and measuring peak PSF intensity.\nReturns defocus positions, intensity profile, and axial FWHM.\ndefocus_range_um: Total defocus range (e.g., 20 for ±10 μm scan).\nnum_steps: Number of defocus positions (default 21).\nfield: 1-based field number (default 1, on-axis).\nwavelength: 1-based wavelength number (default 1).\nconfig: Optional 1-based configuration number for multi-config systems.\n", {"annotations": {"defocus_range_um": float, "num_steps": int, **_CONFOCAL_FIELD_ANN}}),
    ("_fiber_coupling", "\nCompute fiber coupling efficiency from PSF overlap integral with fiber core aperture.\nReturns coupling efficiency (0-1), fiber parameters, and wavelength.\nfiber_diameter_um: Fiber core diameter in microns.\nfiber_na: Fiber numerical aperture.\nfield: 1-based field number (default 1, on-axis).\nwavelength: 1-based wavelength number (default 1).\nconfig: Optional 1-based configuration number for multi-config systems.\n", {"annotations": {"fiber_diameter_um": float, "fiber_na": float, **_CONFOCAL_FIELD_ANN}}),
    ("_scan_pupil_check", "\nVerify scan mirror images to entrance pupil (telecentric relay check).\nReturns magnification, pupil position offset, chief ray angle, and telecentricity flag.\nscan_surface: 1-based surface index of scan mirror.\npupil_surface: 1-based surface index of entrance pupil (stop or objective front).\nfield: 1-based field number (default 1, on-axis).\nwavelength: 1-based wavelength number (default 1).\nconfig: Optional 1-based configuration number for multi-config systems.\n", {"exclude": ("telecentric_tolerance_deg",), "annotations": {"scan_surface": int, "pupil_surface": int, **_CONFOCAL_FIELD_ANN}}),
    ("_run_tolerance_analysis", '\nRun inverse sensitivity tolerance analysis.\nReturns nominal/mean/std performance, and per-tolerance sensitivity contributions.\ncriterion: Performance criterion ("RMS_Spot", "RMS_Wavefront", "MTF").\nnum_trials: Number of Monte Carlo trials (default 100).\ncompensators: Optional list of compensator surface indices.\n', {"annotations": {"criterion": str, "num_trials": int, "compensators": Optional[List[int]]}}),
    ("_audit_retroreflection", "\nAudit retroreflection from surfaces back to source/detector (confocal pinhole leak).\nReturns total retroreflection percentage and list of problem surfaces.\ndetector_surface: Surface index of detector/pinhole.\nsource_surface: Optional source surface (default: object surface).\nthreshold_percent: Report surfaces with >threshold% retroreflection (default 0.1%).\n", {"exclude": ("coating_reflectance",), "annotations": {"detector_surface": int, "source_surface": Optional[int], "threshold_percent": float}}),
    ("_generate_folded_drawing", "\nGenerate folded optical system drawing (layout with fold mirrors).\nReturns output path, number of surfaces, and total optical path length.\noutput_path: Output file path (PNG, PDF, or EMF).\nunfold: If True, generate unfolded (straightened) layout (default True).\nshow_rays: Show ray traces in drawing (default True).\nnum_rays: Number of rays to trace per field (default 5).\n", {"annotations": {"output_path": str, "unfold": bool, "show_rays": bool, "num_rays": int}}),
    ("_generate_barrel_assembly", "\nGenerate parametric barrel assembly with ISO 286 clearance fits (H7/f7, H7/g6, H6/g5),\nmax(SD) bores, -10..+50 C thermal clearance & Bayar elastomer thickness, and Yoder axial contact stress.\ntolerance_grade: 'Commercial', 'Precision' (default), or 'High-Precision'.\n", {"mode": "compact", "annotations": {"first_surface": int, "last_surface": Optional[int], "barrel_od_mm": Optional[float], "wall_thickness_mm": float, "flange_thickness_mm": float, "barrel_material": str, "tolerance_grade": str}}),
    ("_compute_optomech_spacing", "\nCompute per-element edge thickness, mounting clearance, and stress risk assessment.\nelement_surfaces: Lens front surface indices.\n", {"mode": "compact", "annotations": {"element_surfaces": List[int], "target_clearance_mm": float}}),
    ("_generate_mount_interface", "\nGenerate standard optical mount interface specification with standard_family.\ninterface_type: 'C-mount', 'CS-mount', 'SM1', 'SM2', 'RMS', 'M25x0.75', 'M26x0.706', 'M27x0.75', 'M32x0.75', 'M42x0.75', or 'M42x1'.\n", {"mode": "compact", "annotations": {"mount_surface": int, "interface_type": str, "back_focal_distance_mm": Optional[float]}}),
    ("_setup_merit_function", "\nBuild standard Merit Function with Gaussian Quadrature (rings, arms), fabrication & compactness\nbounds (MNCA/MXCA/MNEA for air with MXCA<=max_internal_air, MNCG/MXCG/MNEG for glass), and optional\nEFFL target, max_barrel_length (TTHI), and max_totr (TOTR).\ncriterion: 'RMS_Spot' or 'RMS_Wavefront'; reference: 'Centroid' or 'ChiefRay'. Requires confirmed proposal.\n", {"exclude": ("field_weights",)}),
    ("_add_operand", '\nInsert a custom optimization operand into the Merit Function Editor (MFE).\ntype_code: Zemax operand code (e.g. \'EFFL\', \'TOTR\', \'MNCA\', \'MNCG\', \'SPHA\', \'COMA\', \'ASTI\', \'MTFT\', \'REAY\', \'FICL\', \'CONF\').\ntarget: Target numerical value.\nweight: Optimization penalty weight.\nparam1..param4: Legacy integer shortcuts for the first four columns (written only when non-zero).\nparams: Any of Param1..Param8 by name (\'param5\') or column header (\'Hx\', \'Hy\', \'Px\', \'Py\');\n        floats allowed, e.g. REAY {"param1": 12, "param2": 1, "Hy": 1.0, "Py": 0.7}.\n', {}),
    ("_add_operands", "\nPREFERRED WAY TO WRITE OPERAND BLOCKS: insert multiple MFE operands in one transactional call\nand recalculate MF once (e.g. EFLA/REAA/REAY/RAID/MXCA/MNEG/MNEA barrier matrix).\nEach item in operands takes: type_code (str, required), target (float, default 0),\nweight (float, default 0), param1..param4 (int), params (dict of Param1..Param8 or Hx/Hy/Px/Py),\nand position (optional row index). Validates all codes upfront and rolls back on mid-write error.\n", {}),
    ("_quick_focus", "\nRun Quick Focus tool on the current optical system to adjust the back focal distance (thickness of last lens/air surface).\ncriterion: 'SpotSizeRadial' or 'RMSWavefront'.\n", {}),
    ("_run_optimization", "\nRun Local Optimization ('DLS' or 'OD'; cycles: 'Automatic'|'1'|'5'|'10'|'50').\nIn 'Automatic' mode, runs up to max_rounds of 10 cycles until improvement < stagnation_threshold,\nwith per-round round_timeout_seconds (default 120s, total cap 900s; restores round start on timeout).\nRequires confirmed proposal gate.\n", {}),
    ("_run_hammer", "\nRun Hammer Optimization to search broader parameter space for alternative local minima.\ntimeout_seconds: Duration before terminating Hammer search (default: 10s).\n\n[SOP PREREQUISITE GATE]: Requires explicit user authorization before running global/hammer optimization.\n", {}),
    ("_run_spot_diagram", "\nRun Standard Spot Diagram analysis across fields and wavelengths.\nReturns RMS spot radius, GEO maximum radius, Airy disk radius, and diffraction limit diagnosis.\nfield_index: Optional 1-based field index (if omitted, reports all fields).\ninclude_wavelength_detail: also break the spot down per wavelength. Costs one extra full\n  Apply() cycle per wavelength, so it is off by default; the polychromatic result answers the\n  usual question. Turn it on only to find which wavelength is dragging a field down.\nconfig: Optional 1-based multi-configuration index to evaluate (restored afterwards).\n", {}),
    ("_run_fft_mtf", "\nRun Fast Fourier Transform Modulation Transfer Function (FFT MTF) analysis.\nReturns spatial frequency response and tangential/sagittal MTF values.\nmax_frequency: Maximum spatial frequency in cycles/mm.\nsample_size: Pupil sampling density ('128x128', '256x256', '512x512').\nconfig: Optional 1-based multi-configuration index to evaluate (restored afterwards).\n", {}),
    ("_run_ray_fan", "\nRun Ray Fan analysis (transverse ray aberrations Ey vs Py and Ex vs Px).\nExamines spherical aberration, coma, and astigmatism signatures.\nfield_index: 1-based field to evaluate; omit to evaluate all fields.\nconfig: Optional 1-based multi-configuration index to evaluate (restored afterwards).\n", {}),
    ("_run_wavefront_map", "\nRun Wavefront Map analysis to evaluate optical path difference (OPD).\nReturns Peak-to-Valley (PV) error, RMS wavefront error (in waves), and estimated Strehl ratio.\nfield_index: 1-based field to evaluate.\nconfig: Optional 1-based multi-configuration index to evaluate (restored afterwards).\n", {}),
    ("_run_field_curvature_distortion", "\nRun Field Curvature and Distortion analysis.\nEvaluates tangential/sagittal focal shifts and percentage distortion across the field.\nconfig: Optional 1-based multi-configuration index to evaluate (restored afterwards).\n", {}),
    ("_run_analysis_suite", "\nPREFERRED WAY TO JUDGE IMAGE QUALITY: run the analysis battery in ONE call and return a\nPASS/WARN/FAIL verdict table.\nanalyses: subset of ['wavefront', 'spot', 'mtf', 'ray_fan', 'field_curvature'] (default first 3).\nmax_wavefront_fields: cap evaluated fields (worst-field verdict).\nmtf_min_at_30lp_mm: optional MTF@30lp/mm floor (INFO if omitted).\ndistortion_max_pct: optional |distortion|% ceiling.\nconfig: optional 1-based MCE config.\nAcceptance gates: Marechal RMS wavefront <= lambda/14 and Strehl >= 0.8 (plus MTF floor if set).\nGeometric spot vs Airy disk is always diagnostic INFO, never a FAIL gate.\n", {}),
    ("_export_spot_diagram_plot", "\nRender a Zemax-style spot diagram PNG (all fields x wavelengths, Airy disk circle,\nchief-ray reference) from a Batch Ray Trace into the active project's reports/ folder.\nrings: Hexapolar pupil rings (ring k holds 6k rays; default 12 -> 469 rays per wavelength).\nfilename: Output PNG file name.\nconfig: Optional 1-based multi-configuration index to trace (restored afterwards).\n", {}),
    ("_validate_design_rules", "\nAudit current system against DFM & optical integrity rules: negative/knife-edge ET, min glass\nCT/ET, min air center/edge clearance, aspect & D:CT ratios, Karow centering factor, concentric\nmargin, hemispheric/near-flat testability, and Real Ray Aiming for wide-FOV or tilted stops.\n", {}),
    ("_lookup_manual", "\nSearch the embedded Zemax OpticStudio Manual Knowledge Base for optimization operands,\ndesign rules, coordinate conventions, and aberration control principles.\nquery: Keyword, operand code (e.g. 'EFFL', 'MNCA', 'SPHA', 'MTFT', 'Air', 'Glass').\n", {}),
    ("_export_cad", "\nExport current Zemax optical design to 3D CAD ('STEP', 'IGES', 'SAT', 'STL'; default STEP solid\nbodies for SolidWorks). Defaults to 'output/<project_name>/cad/<system_name>.<ext>'.\nSupports optional surface range (first_surface..last_surface), dummy surfaces, and 3D ray export\n(export_rays, num_rays, wavelength_index=0 all, field_index=0 all, spline_segments, tolerance).\n", {}),
    ("_export_optical_drawing", "\nExport pure single-standard optical drawings (DXF/PNG/MD) in fixed A4 layout with blank Company cell.\nChoose ONE pure drawing_standard ('GB/T 13323' or 'ISO 10110', never mixed) and set language\n('zh' or 'en') matching the user's conversation. Supports element_index (omit for all + assembly),\niso_tolerance_grade ('Commercial'|'Precision'|'High-Precision'), od_source ('standard'|'model'),\nfirst_surface..last_surface, split_cemented, and overrides_file JSON path.\n", {"mode": "compact", "exclude": ("export_assembly",), "rename": {"overrides_file": "overrides"}, "annotations": {"element_index": Optional[int], "overrides_file": Optional[str]}}),
    ("_export_prescription_for_cad", "\nOpto-Mechanical Bridge: exports SolidWorks MCP payloads for lenses, spacers, dual retaining rings\n(with thread_spec & spanner_slots), and smooth h6 barrel (ISO 286 fit by tolerance_grade).\nArgs:\n    margin_mm: Rim margin over 2*SD. output_filepath / project_name: Target path/project.\n    barrel_radial_clearance_mm: Radial bore fit clearance. allow_stepped_spacers: Opt-in for mixed ODs.\n    od_source: 'standard' or 'model'. tolerance_grade: 'Commercial', 'Precision', or 'High-Precision'.\n", {"mode": "compact"}),
    ("_export_solidworks_assembly", "\nBuild color-coded optomechanical assembly (STEP AP214 + optional STL/GLB via Sculta Rust sidecar, or .SLDPRT + STEP via SolidWorks 2025):\nanalytic spheres, concave-only flat lands, convex tangent cones, 3D ray-envelope and axial anti-hangup gates,\nintegral rear/front barrel datum shoulder for monotonic drop-in stacks (or dual retaining rings when bi-directional),\noptional subgroup surface range, split_cemented, selectable barrel_material/min_ray_clearance_mm/ISO-286 fits,\ncad_backend ('auto'|'sculta'|'solidworks'), extra_formats, and spanner_slots.\n", {"mode": "compact"}),
]

for _alias, _doc, _opts in _ZEMAX_TOOL_SPECS:
    _register_zemax_tool(_alias, _doc, **_opts)


# ==============================================================================
# MCP Resources
# ==============================================================================

def _read_expert_manual() -> str:
    manual_path = _ROOT_DIR / "domain" / "optical_expert_manual.md"
    return manual_path.read_text(encoding="utf-8") if manual_path.is_file() else "Expert manual file not found."


@app.resource("zemax://system/current")
def get_current_system_resource() -> str:
    """Live snapshot of the current Zemax optical design configuration."""
    return json.dumps(_get_system_data(), ensure_ascii=False, indent=2)


@app.resource("zemax://rules/summary")
def get_optical_rules_resource() -> str:
    """Zemax Application Manual optical manufacturing standards and rule thresholds."""
    return json.dumps({
        "glass_center_thickness": ">= 1.0 mm (prevent distortion and cracking during polishing)",
        "glass_edge_thickness": ">= 1.0 mm (prevent knife-edge chipping and permit beveling)",
        "air_center_thickness": ">= 0.1 mm (thermal expansion clearance)",
        "air_edge_thickness": ">= 0.5 mm (prevent surface collision at rim)",
        "aspect_ratio": "CT / Diameter >= 0.08 ~ 0.10 for thin lenses",
        "ray_aiming": "Required if semi-field angle >= 20 deg or entrance pupil is strongly aberrated",
        "diffraction_limit_criterion": "If RMS spot radius <= Airy disk radius (1.22 * lambda * F/#), switch optimization to RMS Wavefront Error",
        "strehl_ratio": ">= 0.80 satisfies Marechal diffraction-limited criterion",
    }, ensure_ascii=False, indent=2)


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
    return _read_expert_manual()


@app.resource("zemax://manual/expert_design_guide")
def get_expert_design_guide_resource() -> str:
    """Optical Design Expert Manual: Full Lifecycle System Design, Aberration Balancing, Glass Selection & DFM Standards."""
    return _read_expert_manual()


def _register_workbench_resource(uri: str, fn_name: str, name: str, title: str, mime_type: str, doc: str, loader) -> None:
    def _handler():
        return loader()

    _handler.__name__ = fn_name
    _handler.__qualname__ = fn_name
    _handler.__doc__ = doc
    _handler.__annotations__ = {"return": bytes if mime_type == "image/png" else str}
    app.resource(uri, name=name, title=title, mime_type=mime_type)(_handler)
    globals()[fn_name] = _handler


def _wb_json_loader(attr: str):
    def _load() -> str:
        from core import workbench_resources
        return getattr(workbench_resources, attr)()
    return _load


def _wb_png_loader(kind: str):
    def _load() -> bytes:
        from core.workbench_resources import picture
        return picture(kind)
    return _load


for _uri, _fn_name, _res_name, _title, _mime, _doc, _loader in (
    ("optiforge://workbench/status", "workbench_status_resource", "workbench_status", "工作台状态", "application/json",
     "Service, active project, current model, online pages, running work and pending design tasks.", _wb_json_loader("status_resource")),
    ("optiforge://workbench/model", "workbench_model_resource", "workbench_model", "当前模型与光路", "application/json",
     "Current model surfaces, revision and cached ray trace summary (read-only).", _wb_json_loader("model_resource")),
    ("optiforge://workbench/stages", "workbench_stages_resource", "workbench_stages", "四阶段归档", "application/json",
     "Per-stage metrics read from immutable archives; archived is not accepted.", _wb_json_loader("stages_resource")),
    ("optiforge://workbench/analysis", "workbench_analysis_resource", "workbench_analysis", "最近像质分析", "application/json",
     "Newest cached analysis with its original verdicts and whether it is current.", _wb_json_loader("analysis_resource")),
    ("optiforge://workbench/layout.png", "workbench_layout_png", "workbench_layout_png", "光路截面图", "image/png",
     "Current 2D lens section with cached real rays, as PNG.", _wb_png_loader("layout")),
    ("optiforge://workbench/stages.png", "workbench_stages_png", "workbench_stages_png", "阶段收敛图", "image/png",
     "Lens overlay and per-stage wavefront / MTF / spot charts, as PNG.", _wb_png_loader("stages")),
    ("optiforge://workbench/analysis.png", "workbench_analysis_png", "workbench_analysis_png", "像质分析图", "image/png",
     "MTF curves and worst-field spot of the newest cached analysis, as PNG.", _wb_png_loader("analysis")),
):
    _register_workbench_resource(_uri, _fn_name, _res_name, _title, _mime, _doc, _loader)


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

def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    _apply_cli_engine_args(sys.argv[1:])
    mode = "workbench" if os.environ.get("OPTIFORGE_SERVICE_URL") else "standalone"
    engine_name = (os.environ.get("OPTIFORGE_ENGINE") or "optiland").strip().lower() or "optiland"
    print(f"[optiforge] mcp server: mode={mode}, engine={engine_name}", file=sys.stderr, flush=True)
    app.run(transport="stdio")


if __name__ == "__main__":
    main()
