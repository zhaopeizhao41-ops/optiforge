"""
Zemax System Management Tools
Handles system initialization, file I/O, templates, and high-level system inspection.
"""

import datetime
import json
import math
import os
import re
from typing import Any, Dict, List, Optional
from core.zos_session import ZOSSession
from domain.design_templates import get_template, list_templates
from tools.project_manager import (
    get_output_base_dir,
    get_active_project_name,
    get_active_project_info,
    set_active_project,
    get_project_dir,
    resolve_project_file_path,
    list_projects,
    sanitize_project_name,
    _atomic_json,
    _atomic_text,
    _within,
)
from core.operation_guard import model_operation, serialized_operation, workflow_operation
from core.proposal_diagram import (
    StructureDiagramError,
    describe_structure_diagram,
    validate_structure_diagram,
)


def zemax_system_info() -> Dict[str, Any]:
    """
    Get current Zemax OpticStudio status, active license, primary system parameters,
    and first-order optical properties.
    """
    session = ZOSSession.get_instance()
    app = session.application
    sys = session.system
    zos = session.ZOSAPI

    if not app or not sys:
        return {"status": "error", "message": "ZOS-API session not initialized."}

    # License and mode
    license_status = str(app.LicenseStatus)
    mode = session.mode
    is_valid = bool(app.IsValidLicenseForAPI)

    # First-order paraxial evaluation via MFE (each operand separately so one failure
    # does not zero out the others)
    def _operand(name: str) -> float:
        try:
            op_type = getattr(zos.Editors.MFE.MeritOperandType, name)
            return float(sys.MFE.GetOperandValue(op_type, 0, 0, 0, 0, 0, 0, 0, 0))
        except Exception:
            return 0.0

    efl = _operand("EFFL")
    totr = _operand("TOTR")
    wfno = _operand("WFNO")
    enpz = _operand("ENPP")
    expp = _operand("EXPP")

    sd = sys.SystemData
    aperture_type = str(sd.Aperture.ApertureType)
    aperture_val = float(sd.Aperture.ApertureValue)
    field_type = str(sd.Fields.GetFieldType())
    num_fields = int(sd.Fields.NumberOfFields)
    num_waves = int(sd.Wavelengths.NumberOfWavelengths)
    num_surfaces = int(sys.LDE.NumberOfSurfaces)

    return {
        "status": "success",
        "engine": "zemax",
        "connection_mode": mode,
        "license_valid": is_valid,
        "license_status": license_status,
        "current_file": session.current_filepath or "Unsaved New File",
        "surfaces_count": num_surfaces,
        "aperture": {
            "type": aperture_type,
            "value": aperture_val,
        },
        "fields_count": num_fields,
        "field_type": field_type,
        "wavelengths_count": num_waves,
        "first_order_properties": {
            "effective_focal_length_mm": round(efl, 4) if abs(efl) < 1e9 else "Infinite",
            "total_track_mm": round(totr, 4),
            "working_f_number": round(wfno, 4) if abs(wfno) < 1e9 else "N/A",
            "entrance_pupil_position_mm": round(enpz, 4),
            "exit_pupil_position_mm": round(expp, 4),
        },
    }


def zemax_new_file(catalogs: Optional[List[str]] = None) -> Dict[str, Any]:
    """
    Create a clean, new sequential optical design.
    Automatically enables standard glass catalogs (default: SCHOTT and CDGM).
    """
    session = ZOSSession.get_instance()
    session.new_system(save_changes=False)
    sys = session.system

    # Load glass catalogs
    target_catalogs = catalogs or ["SCHOTT", "CDGM"]
    loaded = []
    for cat in target_catalogs:
        try:
            sys.SystemData.MaterialCatalogs.AddCatalog(cat)
            loaded.append(cat)
        except Exception:
            pass

    return {
        "status": "success",
        "message": "Initialized clean sequential optical system.",
        "recovery_file": session.last_recovery_file,
        "loaded_glass_catalogs": loaded,
        "num_surfaces": sys.LDE.NumberOfSurfaces,
    }


def zemax_set_project(
    project_name: str,
    description: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Create or switch to a dedicated project workspace directory under 'output/<project_name>/'.
    All subsequent design saves, CAD models, ISO 10110 drawings, and optomechanical exports
    will be neatly isolated inside this project folder.
    """
    return set_active_project(project_name, description=description)


def zemax_get_project() -> Dict[str, Any]:
    """
    Get the currently active project workspace information, root path, and subdirectories.
    """
    return get_active_project_info()


def zemax_list_projects() -> Dict[str, Any]:
    """
    List all optical design projects currently stored under the 'output/' directory.
    """
    projs = list_projects()
    return {
        "status": "success",
        "total_projects": len(projs),
        "active_project": get_active_project_name(),
        "projects": projs,
    }


def _rollback_model(session: ZOSSession, result: Dict[str, Any], previous_file, previous_project) -> None:
    """Restore the model captured before a failed replacement and record the outcome."""
    try:
        session.restore_last_recovery()
        session.current_filepath = previous_file
        session.model_project = previous_project
        result["rolled_back"] = True
    except Exception as error:
        session.last_recovery_error = str(error)
        session.current_filepath = None
        session.model_project = None
        result.update(rolled_back=False, recovery_error=str(error))


def zemax_load_file(filepath: str) -> Dict[str, Any]:
    """Load a Zemax .zos or .zmx optical design file."""
    session = ZOSSession.get_instance()
    previous_active = get_active_project_name()
    previous_file = session.current_filepath
    previous_model_project = session.model_project
    abs_path = os.path.abspath(filepath)
    if not os.path.exists(abs_path):
        return {"status": "error", "message": f"File does not exist: {abs_path}"}
    # Validate the destination project before replacing the in-memory model.
    output_dir = os.path.normpath(get_output_base_dir())
    parts = os.path.relpath(abs_path, output_dir).split(os.sep) if _within(abs_path, output_dir) else []
    project = sanitize_project_name(parts[0] if len(parts) >= 2 else os.path.splitext(os.path.basename(abs_path))[0])
    loaded = False
    try:
        session.load_file(abs_path, save_changes=False)
        loaded = True
        set_active_project(project)
        session.model_project = project
        prop_path = os.path.join(get_project_dir(project), "design_proposal.json")
        if not os.path.exists(prop_path):
            # Loading a file does NOT authorize simulation: resuming someone else's model
            # must not silently open the confirmation gate that Step 4 guards. Record the
            # proposal as unconfirmed (the project is discoverable but still gated); the
            # user confirms it through zemax_confirm_design_proposal after review.
            _atomic_json(prop_path, {
                "project_name": project,
                "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "source": f"Loaded from file: {abs_path}",
                "user_confirmed_to_simulate": False,
            })
    except Exception as error:
        # Loading can succeed while project metadata initialization fails. Keep
        # the active project and in-memory model aligned in that case.
        result = {"status": "error", "message": str(error), "recovery_file": session.last_recovery_file}
        prior_error = getattr(session, "last_recovery_error", None)
        if loaded:
            _rollback_model(session, result, previous_file, previous_model_project)
        # Restore project state independently, even if native model recovery failed.
        try:
            if get_active_project_name() != previous_active:
                set_active_project(previous_active)
        except Exception as project_error:
            result.update(rolled_back=False, project_recovery_error=str(project_error))
        if prior_error and "recovery_error" not in result:
            result.update(rolled_back=False, recovery_error=prior_error)
        return result

    return {
        "status": "success",
        "message": f"Successfully loaded design: {abs_path}",
        "surfaces_count": session.system.LDE.NumberOfSurfaces,
        "active_project": get_active_project_name(),
        "recovery_file": session.last_recovery_file,
    }


def zemax_save_file(
    filepath: Optional[str] = None,
    project_name: Optional[str] = None,
    skip_quality_gates: bool = False,
) -> Dict[str, Any]:
    """
    Save the active optical design to disk.
    If project_name is provided, ensures the project directory is initialized and active.
    If filepath is omitted, automatically saves as .zmx in 'output/<project_name>/<project_name>.zmx'.
    Supports both .zmx (classic ASCII format) and .zos (OpticStudio modern format).

    Quality gates: By default, runs automated checks before saving to prevent "builds but
    doesn't work" failures. Set skip_quality_gates=True to bypass (not recommended).
    """
    session = ZOSSession.get_instance()
    try:
        active_proj = sanitize_project_name(project_name) if project_name else get_active_project_name()

        # QUALITY GATES: Run before save (unless explicitly skipped)
        if not skip_quality_gates:
            from core.quality_gates import run_quality_gates
            gate_result = run_quality_gates(enforce_warnings=False)

            if not gate_result["passed"]:
                return {
                    "status": "error",
                    "code": "QUALITY_GATE_FAILURE",
                    "message": f"Design failed {len(gate_result['issues'])} quality gate(s). "
                              f"Fix issues before saving (or pass skip_quality_gates=True to override).",
                    "issues": gate_result["issues"],
                    "warnings": gate_result["warnings"],
                    "gates_run": gate_result["gates_run"],
                }

            # If there are warnings, include them in the success response but allow save
            quality_warnings = gate_result.get("warnings", [])
        else:
            quality_warnings = []

        target_path = filepath
        current = session.current_filepath
        if not target_path and current and os.path.isabs(current) and _within(current, get_project_dir(active_proj)):
            target_path = current
        target_path = resolve_project_file_path(target_path, f"{active_proj}.zmx", project_name=active_proj)
        # If extension omitted, default to .zmx
        if not os.path.splitext(target_path)[1]:
            target_path += ".zmx"
        if os.path.splitext(target_path)[1].lower() not in (".zmx", ".zos"):
            raise ValueError("Design files must use .zmx or .zos.")
        if session.model_project and session.model_project != active_proj:
            return {
                "status": "error",
                "code": "MODEL_PROJECT_MISMATCH",
                "message": "The active model belongs to another project; load or create the target project's model before saving.",
                "model_project": session.model_project,
                "active_project": active_proj,
            }
        if project_name:
            set_active_project(project_name)

        session.save_file(target_path)
        session.model_project = active_proj

        result = {
            "status": "success",
            "project_name": active_proj,
            "project_directory": get_project_dir(active_proj),
            "file_path": session.current_filepath,
            "format": os.path.splitext(session.current_filepath)[1].lower(),
        }

        if quality_warnings:
            result["quality_warnings"] = quality_warnings
            result["message"] = f"Saved with {len(quality_warnings)} quality warning(s)"

        return result
    except Exception as e:
        return {"status": "error", "message": str(e)}


def zemax_get_system_data() -> Dict[str, Any]:
    """
    Retrieve comprehensive data of the current optical system:
    All surface parameters (radius, thickness, material, semi-diameter, conic, comment, solves),
    fields list, wavelengths list, and aperture parameters.
    """
    session = ZOSSession.get_instance()
    sys = session.system
    zos = session.ZOSAPI
    lde = sys.LDE
    sd = sys.SystemData

    surfaces = []
    for i in range(lde.NumberOfSurfaces):
        surf = lde.GetSurfaceAt(i)
        
        # Determine variable status via GetSolveData()
        rad_solve_data = surf.RadiusCell.GetSolveData()
        thk_solve_data = surf.ThicknessCell.GetSolveData()
        rad_solve = str(rad_solve_data.Type)
        thk_solve = str(thk_solve_data.Type)

        msd_raw = getattr(surf, "MechanicalSemiDiameter", None)
        try:
            msd_val = float(msd_raw) if msd_raw is not None else None
        except (TypeError, ValueError):
            msd_val = None
        if msd_val is not None and not (math.isfinite(msd_val) and msd_val > 0.0):
            msd_val = None

        surf_entry = {
            "index": i,
            "comment": str(surf.Comment),
            # Surface type drives the fold/grating/critical-angle rules; keep the bare enum
            # name (e.g. "CoordinateBreak", "DiffractionGrating") rather than the .NET path.
            "type": str(surf.Type).split(".")[-1],
            "is_stop": bool(surf.IsStop),
            "radius": float(surf.Radius),
            "thickness": float(surf.Thickness),
            "material": str(surf.Material).strip(),
            "semi_diameter": float(surf.SemiDiameter),
            "conic": float(surf.Conic),
            "radius_solve": rad_solve,
            "thickness_solve": thk_solve,
            "is_radius_variable": (rad_solve_data.Type == zos.Editors.SolveType.Variable),
            "is_thickness_variable": (thk_solve_data.Type == zos.Editors.SolveType.Variable),
        }
        if msd_val is not None:
            surf_entry["mech_semi_diameter"] = msd_val
        surfaces.append(surf_entry)

    # Fields
    fields = []
    for f_idx in range(1, sd.Fields.NumberOfFields + 1):
        f = sd.Fields.GetField(f_idx)
        fields.append({
            "index": f_idx,
            "x": float(f.X),
            "y": float(f.Y),
            "weight": float(f.Weight),
            "vdx": float(f.VDX),
            "vdy": float(f.VDY),
            "vcx": float(f.VCX),
            "vcy": float(f.VCY),
        })

    # Wavelengths
    wavelengths = []
    for w_idx in range(1, sd.Wavelengths.NumberOfWavelengths + 1):
        w = sd.Wavelengths.GetWavelength(w_idx)
        wavelengths.append({
            "index": w_idx,
            "wavelength_um": float(w.Wavelength),
            "weight": float(w.Weight),
            "is_primary": bool(w.IsPrimary),
        })

    return {
        "status": "success",
        "general": {
            "aperture_type": str(sd.Aperture.ApertureType),
            "aperture_value": float(sd.Aperture.ApertureValue),
            "field_type": str(sd.Fields.GetFieldType()),
            "ray_aiming": str(sd.RayAiming.RayAiming),
        },
        "surfaces": surfaces,
        "fields": fields,
        "wavelengths": wavelengths,
    }


def _build_template(template_id: str, tmpl: Dict[str, Any]) -> Dict[str, Any]:
    session = ZOSSession.get_instance()
    sys = session.system
    zos = session.ZOSAPI

    # Set Catalogs
    sys.SystemData.MaterialCatalogs.AddCatalog("SCHOTT")
    sys.SystemData.MaterialCatalogs.AddCatalog("CDGM")

    # Aperture
    ap_types = zos.SystemData.ZemaxApertureType
    ap_map = {
        "EPD": ap_types.EntrancePupilDiameter,
        "IMAGE_FNUM": ap_types.ImageSpaceFNum,
        "OBJECT_NA": ap_types.ObjectSpaceNA,
        "FLOAT_BY_STOP": ap_types.FloatByStopSize,
        "PARAXIAL_WORKING_FNUM": ap_types.ParaxialWorkingFNum,
        "OBJECT_CONE_ANGLE": ap_types.ObjectConeAngle,
    }
    ap_type = str(tmpl["aperture"].get("type", "EPD")).upper()
    if ap_type in ap_map:
        sys.SystemData.Aperture.ApertureType = ap_map[ap_type]
    sys.SystemData.Aperture.ApertureValue = tmpl["aperture"]["value"]

    # Wavelengths
    waves = tmpl["wavelengths"]
    for idx, w in enumerate(waves):
        if idx == 0:
            w1 = sys.SystemData.Wavelengths.GetWavelength(1)
            w1.Wavelength = w
            w1.Weight = 1.0
            w1.MakePrimary()
        else:
            sys.SystemData.Wavelengths.AddWavelength(w, 1.0)

    # Fields
    f_list = tmpl["fields"]
    for idx, f in enumerate(f_list):
        if idx == 0:
            f1 = sys.SystemData.Fields.GetField(1)
            f1.X = f["x"]
            f1.Y = f["y"]
            f1.Weight = f["weight"]
        else:
            sys.SystemData.Fields.AddField(f["x"], f["y"], f["weight"])

    # Surfaces
    lde = sys.LDE
    surfaces_data = tmpl["surfaces"]
    for idx, s in enumerate(surfaces_data, start=1):
        surf = lde.InsertNewSurfaceAt(idx)
        surf.Radius = s.get("radius", 0.0)
        surf.Thickness = s.get("thickness", 0.0)
        surf.Material = s.get("material", "")
        surf.Comment = s.get("comment", "")

    stop_idx = tmpl.get("stop_surface", 1)
    if stop_idx < lde.NumberOfSurfaces:
        lde.GetSurfaceAt(stop_idx).IsStop = True

    # New() leaves its default stop surface behind the inserted ones (just before the image).
    # Remove it so the last template surface is the one directly in front of the image and
    # Quick Focus / BFL act on the real back focal distance.
    leftover_idx = len(surfaces_data) + 1
    if leftover_idx == lde.NumberOfSurfaces - 2:
        leftover = lde.GetSurfaceAt(leftover_idx)
        if not leftover.IsStop and not str(leftover.Material).strip():
            lde.RemoveSurfaceAt(leftover_idx)

    return {
        "status": "success",
        "message": f"Successfully loaded template: {tmpl['name']}",
        "template_id": template_id,
        "description": tmpl["description"],
        "num_surfaces": lde.NumberOfSurfaces,
    }


def zemax_load_template(template_id: str) -> Dict[str, Any]:
    """
    Instantiate a classic optical design template into Zemax:
    Available templates: 'singlet_bk7', 'achromat_doublet', 'cooke_triplet'.
    """
    session = ZOSSession.get_instance()
    tmpl = get_template(template_id)
    previous_file = session.current_filepath
    previous_project = session.model_project
    # new_system handles its own native failure and rollback. Only restore here
    # if creating the blank model succeeded and filling the template then failed.
    try:
        session.new_system(save_changes=False)
    except Exception as error:
        result = {"status": "error", "message": str(error), "recovery_file": session.last_recovery_file}
        if getattr(session, "last_recovery_error", None):
            result.update(rolled_back=False, recovery_error=session.last_recovery_error)
        return result
    try:
        result = _build_template(template_id, tmpl)
        result["recovery_file"] = session.last_recovery_file
        return result
    except Exception as error:
        result = {"status": "error", "message": str(error), "recovery_file": session.last_recovery_file}
        _rollback_model(session, result, previous_file, previous_project)
        return result


# ==============================================================================
# Optical Design Proposal & Confirmation Gate
# ==============================================================================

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
) -> Dict[str, Any]:
    """
    Register and format a comprehensive optical design proposal before Zemax simulation.
    Enforces the mandatory SOP:
    1. Web/patent search of initial structures
    2. Deep optical thinking & Seidel aberration budget
    3. Structured proposal formulation (including strict internal air spacing & compactness budget)
    4. Explicit user decision gate before simulation

    structure_diagram is an optional non-proportional node list for the review page
    (labels only, no coordinates/rays/markup); invalid input is rejected before any
    project activation or file write, and None keeps older callers working.
    """
    # Validate before any project activation or file write: a rejected diagram
    # must leave the previous proposal, requirements and approval untouched.
    try:
        structure = validate_structure_diagram(structure_diagram)
    except StructureDiagramError as error:
        return {"status": "error", "code": error.code, "message": str(error)}

    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    proposal_doc = f"""# 《光学设计与仿真提案报告》: {project_name}
**登记时间**: {now_str}
**仿真授权状态**: {"✅ 已获用户授权确认，可启动仿真" if user_confirmed_to_simulate else "⏳ 待用户审阅确认 (GATE ACTIVE)"}

---

### 一、 核心设计指标规格
"""
    for k, v in target_specs.items():
        proposal_doc += f"- **{k}**: `{v}`\n"

    proposal_doc += f"""
---

### 二、 专利与文献初始结构选型依据 (Web Search Benchmark)
{initial_structure_source}

---

### 三、 深度光学推演思考与像差平衡 (Deep Optical Theory & Aberration Budget)
{optical_theory_analysis}

---

### 四、 玻璃选型与色差校正论证 (Glass Selection & Achromatization)
{glass_selection_rationale}

---

### 五、 评价函数控制与优化策略 (Merit Function & Optimization Strategy)
{merit_function_strategy}

---

### 六、 镜片空气间隔与紧凑装配预算 (Internal Air Spacing & Compactness Budget)
{internal_air_spacing_budget or "内部空气间隙严格限定：MXCA <= 12.0 mm (杜绝跑偏拉长)；镜组核心叠层长度 TTHI <= 0.35 * EFL；镜筒长径比 L/D <= 2.5。"}
"""

    if mechanical_constraints:
        proposal_doc += f"""
---

### 七、 机械外形与加工边界约束 (Mechanical & Fabrication Constraints)
{mechanical_constraints}
"""

    if structure:
        proposal_doc += f"""
---

### 方案结构示意（非比例 · 未仿真）
{describe_structure_diagram(structure)}

> 非比例示意，未仿真；不代表真实光路、通光或像质。
"""

    # Automatically initialize dedicated project workspace
    proj_info = set_active_project(
        project_name,
        description=f"Optical design proposal for {project_name}",
        target_specs=target_specs,
    )
    p_dir = proj_info.get("project_directory", get_project_dir(project_name))
    proposal_report_path = os.path.join(p_dir, "reports", "design_proposal.md")
    _atomic_text(proposal_report_path, proposal_doc)

    proposal = {
        "project_name": proj_info["project_name"],
        "timestamp": now_str,
        "project_directory": p_dir,
        "proposal_report_file": proposal_report_path,
        "target_specs": target_specs,
        "initial_structure_source": initial_structure_source,
        "optical_theory_analysis": optical_theory_analysis,
        "glass_selection_rationale": glass_selection_rationale,
        "merit_function_strategy": merit_function_strategy,
        "internal_air_spacing_budget": internal_air_spacing_budget or "",
        "mechanical_constraints": mechanical_constraints or "",
        "user_confirmed_to_simulate": user_confirmed_to_simulate,
        "formatted_proposal": proposal_doc,
        "topology": topology,
        "risks": risks,
        "structure_diagram": structure,
    }
    _atomic_json(os.path.join(p_dir, "design_proposal.json"), proposal)

    if not user_confirmed_to_simulate:
        next_step = (
            "【门禁拦截】提案已成功登记。请先将上述方案呈报给用户审阅，"
            "并明确询问：'以上为根据文献检索与深度光学推演制定的初始方案，请审阅是否同意启动 Zemax 仿真与自动优化？'。"
            "在收到用户明确确认（'同意' / '开始仿真' / 'proceed'）前，严禁调用仿真建模工具。"
        )
    else:
        next_step = (
            "【门禁放行】用户已确认授权仿真。可以调用 zemax_new_file、zemax_surface_operations、"
            "zemax_setup_merit_function 及 zemax_run_optimization 开始实际建模与优化。"
        )

    # The proposal body is NOT echoed back: the caller just wrote it, and the same text is
    # already on disk at proposal_report_file (canonical) and in design_proposal.json.
    # Returning it re-injected ~9.5 KB into every subsequent turn of the conversation.
    return {
        "status": "success",
        "project_name": project_name,
        "project_directory": p_dir,
        "proposal_report_file": proposal_report_path,
        "proposal_sections": [
            "设计需求指标拆解表", "初始结构来源与拓扑结构", "理论光焦度分配与像差平衡策略",
            "玻璃材料清单及选型依据", "紧凑度与光机装配边界预算", "评价函数控制与分阶段优化路径",
            "公差敏感度与工艺风险预警",
        ],
        "proposal_char_count": len(proposal_doc),
        "structure_diagram": structure,
        "structure_summary": describe_structure_diagram(structure) or None,
        "proposal_note": (
            "The full proposal Markdown was written to proposal_report_file; read that file if "
            "you need the text again. Present the design to the user from your own plan, not by "
            "re-reading this payload."
        ),
        "simulation_authorized": user_confirmed_to_simulate,
        "next_action": next_step,
    }


def zemax_confirm_design_proposal(project_name: Optional[str] = None,
                                  user_confirmed_to_simulate: bool = True,
                                  workflow_context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Open or re-close the Step 4 confirmation gate on an already-registered proposal.

    This is the ONLY supported way to release the gate. Call it after the user has been
    shown the proposal and has explicitly approved (or, with
    user_confirmed_to_simulate=False, to revoke a prior approval). Re-registering the
    proposal is no longer required.

    Args:
        project_name: Project whose proposal is being confirmed (default: the active one).
        user_confirmed_to_simulate: True to authorize simulation, False to revoke it.

    Returns:
        {"status": "success", "project_name": ..., "simulation_authorized": ...,
         "proposal_report_file": ..., "next_action": ...}
    """
    from tools.project_manager import set_active_project

    target = project_name.strip() if project_name else get_active_project_name()
    if not target:
        return {"status": "error", "message": "No active project; register a proposal first."}

    p_dir = get_project_dir(target)
    path = os.path.join(p_dir, "design_proposal.json")
    if not (os.path.exists(path) and _within(path, p_dir)):
        return {"status": "error",
                "message": f"No design proposal is registered for '{target}'. "
                           f"Call zemax_register_design_proposal first."}
    try:
        with open(path, "r", encoding="utf-8") as f:
            proposal = json.load(f)
    except (OSError, ValueError) as error:
        return {"status": "error", "message": f"Could not read the proposal: {error}"}

    if proposal.get("project_name") not in (target, None):
        return {"status": "error",
                "message": f"Stored proposal belongs to '{proposal.get('project_name')}', not '{target}'."}

    if user_confirmed_to_simulate:
        from core.design_workflow import validate_confirmation,transaction,_draft,check_context,conversational
        with transaction() as db:
            draft = _draft(db, target)
            # A conversation-recorded draft is approved in the conversation itself;
            # workbench-managed drafts still require the exact workflow context.
            if draft['revision'] and not (conversational(draft) and workflow_context is None):
                check_context(db, target, workflow_context)
        validate_confirmation(target, proposal)
    proposal["project_name"] = target
    proposal["user_confirmed_to_simulate"] = bool(user_confirmed_to_simulate)
    proposal["confirmed_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    _atomic_json(path, proposal)

    # Confirmation opens the gate but does NOT bind the in-memory model to the project:
    # that binding belongs to zemax_new_file / zemax_load_file, so that modeling can
    # never silently edit another project's loaded model.
    set_active_project(target)

    if user_confirmed_to_simulate:
        next_action = (
            "【门禁放行】用户已确认授权仿真。现在可以调用 zemax_new_file、zemax_surface_operations、"
            "zemax_setup_merit_function 及 zemax_run_optimization 开始实际建模与优化。"
        )
    else:
        next_action = "【门禁已关闭】仿真授权已撤销；再次建模前需要重新获得用户确认。"

    return {
        "status": "success",
        "project_name": target,
        "simulation_authorized": bool(user_confirmed_to_simulate),
        "proposal_report_file": proposal.get("proposal_report_file"),
        "next_action": next_action,
    }


def get_current_design_proposal() -> Dict[str, Any]:
    """Retrieve the active project's persisted design proposal."""
    p_dir = get_project_dir()
    active = get_active_project_name()
    path = os.path.join(p_dir, "design_proposal.json")
    if os.path.exists(path) and _within(path, p_dir):
        try:
            with open(path, "r", encoding="utf-8") as f:
                proposal = json.load(f)
            if proposal.get("project_name") == active:
                from core.design_workflow import validate_confirmation
                try:validate_confirmation(active, proposal,require_approval=proposal.get('user_confirmed_to_simulate') is True)
                except ValueError:
                    proposal["user_confirmed_to_simulate"] = False
                    proposal["approval_invalidated"] = "workflow_evidence_changed"
                return proposal
        except (OSError, ValueError):
            pass
    # Fallback: check if reports/design_proposal.md exists
    report_md = os.path.join(p_dir, "reports", "design_proposal.md")
    if os.path.exists(report_md) and _within(report_md, p_dir):
        try:
            with open(report_md, "r", encoding="utf-8") as f:
                content = f.read()
            # Text is not an authorization source. A missing JSON must never
            # recover approval from a Markdown sentence or untrusted content.
            confirmed = False
            proposal = {
                "project_name": active,
                "user_confirmed_to_simulate": confirmed,
                "proposal_report_file": report_md,
            }
            _atomic_json(path, proposal)
            return proposal
        except Exception:
            pass
    return {"status": "none", "message": "No design proposal registered for the active project."}


# ==============================================================================
# Optical Requirements Specification (ORS) Audit & Clarification Engine
# ==============================================================================

SYSTEM_SPEC_TEMPLATES: Dict[str, Dict[str, Any]] = {
    "custom_optical_system": {
        "name": "自由定义光学系统",
        "mandatory": [],
        "recommended": [],
    },
    "imaging_lens": {
        "name": "成像镜头 (摄影/机器视觉/安防定焦镜头)",
        "mandatory": [
            {
                "key": "efl_mm",
                "aliases": ["efl", "focal_length", "f", "焦距", "有效焦距"],
                "name": "系统有效焦距 (EFL)",
                "unit": "mm",
                "desc": "确定成像系统的基础视场角与放大比例",
                "default": "50.0 mm (工业标准镜头基准)",
                "question": "请问期望的目标有效焦距（EFL）是多少毫米？（如标准 25mm, 35mm, 50mm, 75mm）",
            },
            {
                "key": "f_number",
                "aliases": ["fno", "f_num", "f/#", "f_number", "光圈", "f数", "相对孔径"],
                "name": "工作光圈数 (F/#)",
                "unit": "无量纲",
                "desc": "决定集光能量、景深与衍射极限艾里斑尺寸",
                "default": "2.8 (通用工业与摄影基准)",
                "question": "请问设计的光圈大小（F-number）是多少？（如高速大光圈 F/1.4~F/2.0，或常规工业 F/2.8~F/4.0）",
            },
            {
                "key": "fov_or_sensor",
                "aliases": ["fov", "field_of_view", "2w", "image_circle", "sensor", "sensor_format", "视场", "像面", "传感器靶面"],
                "name": "最大视场角 (FOV 2ω) 或 传感器像面直径",
                "unit": "度 / mm",
                "desc": "决定物方覆盖范围或像方对角线像面尺寸",
                "default": "像面直径 11.0 mm (对应 2/3\" 工业传感器靶面，2w ≈ 25°)",
                "question": "请问搭配的图像传感器靶面大小（如 1/2\", 2/3\", 1\", 全画幅）或目标全视场角（FOV 2ω）是多少？",
            },
            {
                "key": "wavelength_range",
                "aliases": ["wave", "wavelength", "spectrum", "波段", "波长", "光谱"],
                "name": "工作光谱范围",
                "unit": "nm",
                "desc": "决定消色差谱段（可见光消初级色差，复消色差消二级光谱）",
                "default": "486.1 nm ~ 656.3 nm (可见光 F-d-C 谱段，主波长 587.6 nm)",
                "question": "请问工作光谱范围是什么？（如标准可见光 400~700nm，近红外 850nm，还是双波段？）",
            },
        ],
        "recommended": [
            {
                "key": "pixel_pitch_um",
                "aliases": ["pixel", "pixel_pitch", "pixel_size", "像元大小", "像元尺寸"],
                "name": "传感器像元大小 (Pixel Pitch)",
                "unit": "μm",
                "desc": "用于精确计算 Nyquist 截止空间频率 f_N = 1000/(2*p) lp/mm 及 MTF 考核指标",
                "default": "3.45 μm (典型工业 CMOS，对应截止频率 145 lp/mm，要求 MTF@145 > 0.2)",
                "question": "传感器的像元尺寸是多少微米（μm）？（若已知像元尺寸，可精准设定截止频率与 MTF 考核指标）",
            },
            {
                "key": "max_total_track_mm",
                "aliases": ["totr", "total_track", "lens_length", "总长", "光学总长"],
                "name": "最大光学总长限制 (TOTR)",
                "unit": "mm",
                "desc": "第一面玻璃顶点至图像传感器像平面的最大距离",
                "default": "<= 1.5 ~ 2.0 * EFL",
                "question": "是否有镜头最大光学总长（TOTR）或机械外径限制？",
            },
            {
                "key": "min_back_focal_length_mm",
                "aliases": ["bfl", "back_focus", "back_focal_length", "后截距", "后工作距"],
                "name": "最小后截距 (BFL)",
                "unit": "mm",
                "desc": "最后一面玻璃至传感器的空气净距，预留机械法兰及滤光片空间",
                "default": ">= 12.0 mm (C 接口法兰距为 17.526 mm)",
                "question": "最小后工作距离（BFL）或机械接口类型是什么？（如 C-Mount / CS-Mount 等）",
            },
            {
                "key": "operating_temperature_c",
                "aliases": ["temp", "temperature", "athermal", "温度", "工作温度", "无热化"],
                "name": "工作温度范围",
                "unit": "°C",
                "desc": "判断是否需要执行宽温区消热差无热化设计",
                "default": "常温 20°C ± 5°C (无需特殊无热化配对)",
                "question": "该系统是在室内常温工作（20°C），还是需要宽温区无热化（如车载/户外 -40°C ~ +85°C）？",
            },
        ],
    },
    "scan_lens": {
        "name": "激光扫描透镜 / F-Theta 透镜",
        "mandatory": [
            {
                "key": "efl_mm",
                "aliases": ["efl", "focal_length", "f", "焦距"],
                "name": "扫描有效焦距 (EFL)",
                "unit": "mm",
                "desc": "决定扫描平面扫描幅面 2y = 2*f*theta",
                "default": "90.0 mm ~ 100.0 mm",
                "question": "请问期望的扫描透镜焦距（EFL）或扫描平面幅面尺寸是多少？（如 50x50 mm, 100x100 mm）",
            },
            {
                "key": "scan_angle_deg",
                "aliases": ["scan_angle", "theta", "angle", "扫描角", "摆角", "偏转角"],
                "name": "振镜最大光学扫描半角 (θ)",
                "unit": "度",
                "desc": "振镜最大出射光束光学半角；不是机械摆角或全角",
                "default": "± 15.0° (光学半角 15°，对应机械摆角 ±7.5°)",
                "question": "请问激光振镜的最大光学扫描角度是多少？（如常用 ±10°, ±15°, ±20°）",
            },
            {
                "key": "beam_diameter_mm",
                "aliases": ["beam_dia", "aperture", "epd", "waist", "光束直径", "入瞳直径", "振镜通光孔径"],
                "name": "入射激光束直径 / 振镜通光口径 (EPD)",
                "unit": "mm",
                "desc": "入射高斯光束 1/e^2 直径或振镜光阑孔径",
                "default": "3.60 mm ~ 5.0 mm",
                "question": "请问入射激光光束直径（1/e^2 直径）或振镜反射镜有效通光孔径是多少？",
            },
            {
                "key": "wavelength_nm",
                "aliases": ["wave", "wavelength", "波长", "激光波长"],
                "name": "激光工作波长",
                "unit": "nm",
                "desc": "激光中心波长",
                "default": "1064 nm (光纤激光) / 532 nm (绿光) / 830 nm (近红外)",
                "question": "请问激光器的工作波长是多少？（如 1064nm 光纤激光、532nm 绿光、355nm 紫外、830nm 近红外）",
            },
        ],
        "recommended": [
            {
                "key": "telecentricity_required",
                "aliases": ["telecentric", "cra", "远心", "远心度"],
                "name": "像方远心度要求 (Telecentricity)",
                "unit": "度",
                "desc": "边缘光束在工作平面上的主光线垂直度，深雕/打标需严格远心",
                "default": "远心设计 (主光线入射角 CRA <= 1.0°)",
                "question": "该 F-Theta 扫描透镜是否需要像方远心？（即要求主光线垂直入射加工平面 CRA ≤ 1.0°？）",
            },
            {
                "key": "working_distance_mm",
                "aliases": ["wd", "working_distance", "工作距离", "物距"],
                "name": "工作距离 (WD)",
                "unit": "mm",
                "desc": "最后一面玻璃至扫描工作平面的净空间隔",
                "default": ">= 60.0 mm",
                "question": "工作距离（从最后一面透镜到加工平面的净距 WD）是否有明确要求？",
            },
            {
                "key": "galvo_distance_mm",
                "aliases": ["galvo_dist", "stop_dist", "振镜间距", "入瞳距离"],
                "name": "振镜反射面至镜头第一面距离 (Galvo-to-Lens Distance)",
                "unit": "mm",
                "desc": "振镜转轴中点到扫描镜头前表面的机械安装净距",
                "default": "20.0 ~ 30.0 mm",
                "question": "振镜反射镜到扫描透镜前端面的机械预留安装间距是多少？（通常为 20~35 mm）",
            },
        ],
    },
    "microscope_objective": {
        "name": "显微物镜 (有限远 / 无限远共轭)",
        "mandatory": [
            {
                "key": "magnification",
                "aliases": ["mag", "magnification", "放大倍率", "倍率", "倍数"],
                "name": "标称放大倍率 (Magnification)",
                "unit": "X",
                "desc": "显微系统的基本放大倍数",
                "default": "20X",
                "question": "请问显微物镜的目标放大倍率是多少？（如 4X, 10X, 20X, 40X, 60X, 100X）",
            },
            {
                "key": "numerical_aperture_na",
                "aliases": ["na", "aperture", "数值孔径"],
                "name": "物方数值孔径 (NA)",
                "unit": "无量纲",
                "desc": "决定空间分辨率 delta = 0.61*lambda/NA 与景深",
                "default": "0.50 (对于 20X)",
                "question": "请问目标数值孔径（NA）是多少？（如 10X NA=0.25~0.30, 20X NA=0.45~0.50, 40X NA=0.65~0.75）",
            },
            {
                "key": "immersion_medium",
                "aliases": ["medium", "immersion", "water", "oil", "介质", "浸没", "水浸", "油浸"],
                "name": "物方工作浸没介质",
                "unit": "折射率 n",
                "desc": "空气(1.0)、水(1.333)、硅油(1.40)或香柏油(1.515)",
                "default": "空气 Dry (n=1.0)",
                "question": "物方工作介质是空气（Dry，n=1.0）、水浸（Water，n=1.333）还是油浸（Oil，n=1.515）？",
            },
            {
                "key": "wavelength_range",
                "aliases": ["wave", "wavelength", "波长", "光谱"],
                "name": "工作光谱范围",
                "unit": "nm",
                "desc": "荧光/共聚焦波长或明场宽带",
                "default": "400 nm ~ 700 nm (标准可见光消色差)",
                "question": "工作波段范围是什么？（如标准可见光 405~650nm，双光子近红外 800~1064nm？）",
            },
        ],
        "recommended": [
            {
                "key": "working_distance_mm",
                "aliases": ["wd", "working_distance", "工作距离"],
                "name": "物方工作距离 (WD)",
                "unit": "mm",
                "desc": "物镜前表面到样品焦平面的自由净距",
                "default": "长工作距离 >= 2.0 ~ 5.0 mm",
                "question": "物方工作距离（WD）期望是多少？（如超长工作距 SLWD >= 10mm，常规 WD 1~3mm）",
            },
            {
                "key": "coverslip_thickness_mm",
                "aliases": ["coverslip", "cover_glass", "盖玻片", "盖片"],
                "name": "盖玻片厚度与材料",
                "unit": "mm",
                "desc": "标准 0.17 mm 盖玻片（D263M 玻璃），NA>0.4 时必须纳入系统校正球差",
                "default": "0.17 mm (标准 #1.5 盖玻片)",
                "question": "是否有盖玻片校正要求？（如标准 0.17mm 盖玻片，或无盖玻片 0.0mm 培养皿直接观测？）",
            },
            {
                "key": "tube_lens_focal_length_mm",
                "aliases": ["tube_lens", "tube_efl", "筒镜焦距"],
                "name": "搭配的配套筒镜焦距 (Tube Lens EFL)",
                "unit": "mm",
                "desc": "无限远校正物镜必须搭配指定筒镜（Olympus/Nikon 200mm, Zeiss 165mm, Leica 200mm）",
                "default": "200.0 mm (Olympus / Nikon / Mitutoyo 国际标准)",
                "question": "配套的显微筒镜焦距是多少？（标准通常为 200 mm）",
            },
        ],
    },
    "tube_lens": {
        "name": "显微筒镜 / 4f 中继成像镜",
        "mandatory": [
            {
                "key": "efl_mm",
                "aliases": ["efl", "focal_length", "焦距"],
                "name": "筒镜有效焦距 (EFL)",
                "unit": "mm",
                "desc": "确定显微物镜的横向放大率 M = f_tube / f_obj",
                "default": "200.0 mm",
                "question": "筒镜的有效焦距是多少？（行业标准通常为 200mm，蔡司标准为 165mm）",
            },
            {
                "key": "clear_aperture_mm",
                "aliases": ["aperture", "epd", "dia", "口径", "通光口径"],
                "name": "有效通光口径 (CA)",
                "unit": "mm",
                "desc": "需匹配物镜出瞳在远距传播后的光束口径，防止边缘切光渐晕",
                "default": ">= 25.0 ~ 30.0 mm",
                "question": "筒镜所需的有效通光口径是多少？（通常要求 25~35 mm 以匹配物镜出瞳）",
            },
            {
                "key": "field_number_fn_mm",
                "aliases": ["field_number", "fn", "image_circle", "视场数", "像面大小"],
                "name": "视场数 / 传感器成像圈直径 (Field Number FN)",
                "unit": "mm",
                "desc": "像方平场校正直径（FN22 对应 22mm 直径）",
                "default": "22.0 mm (FN 22 标准)",
                "question": "期望的成像视场数（FN）或传感器对角线尺寸是多少？（如通用 FN22 或宽视场 FN25）",
            },
        ],
        "recommended": [
            {
                "key": "pupil_distance_mm",
                "aliases": ["pupil_dist", "obj_dist", "入瞳距离", "物镜距离"],
                "name": "物镜出瞳至筒镜前端面距离",
                "unit": "mm",
                "desc": "无限远光路中插入滤色块、分束镜的自由空间距离",
                "default": "50.0 ~ 120.0 mm",
                "question": "物镜安装面（出瞳）到筒镜的安装距离预留多少？（通常为 50~150 mm）",
            },
        ],
    },
}


def _field_spec_error(value: Any) -> Optional[str]:
    """Parse one explicit field magnitude or positive sensor dimension.

    Match the complete expression so minus signs, extra dimensions and mixed
    full/half angle descriptions cannot be silently discarded by digit search.
    Inch fractions denote sensor formats, rather than physical diagonal inches.
    """
    import unicodedata

    message = ('请填写正的像面尺寸及单位（如 11 mm、2/3\"），或明确的正视场幅度'
               '（如全视场 25 deg、半视场 12.5 deg）；有符号方向、角度范围或全/半角不明时请补充说明。')
    if not isinstance(value, str):
        return message
    value = unicodedata.normalize('NFKC', value).strip().lower().replace('′′','"')
    number = r'(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?'
    label = r'(?:全视场(?:角)?|半视场(?:角)?|(?:full|half)(?:\s+(?:field(?:\s+of\s+view)?|fov))?)'
    angle = re.fullmatch(
        rf'(?:(?P<before>{label})\s*[:=]?\s*)?(?P<number>{number})\s*(?:deg(?:rees)?|°|度)'
        rf'(?:\s*(?P<after>{label}))?', value)
    if angle:
        # One label, one unsigned positive magnitude; +/- or signed bounds
        # express directions and must be clarified, never converted with abs().
        labels = [angle[k] for k in ('before', 'after') if angle[k]]
        magnitude = float(angle['number'])
        return None if len(labels) == 1 and math.isfinite(magnitude) and magnitude > 0 else message
    dimension_label = r'(?:像面(?:直径|尺寸)?|传感器(?:像面直径|靶面|对角线|尺寸)?|靶面(?:直径|尺寸)?|直径|对角线|sensor(?:\s+(?:format|diagonal))?)'
    dimension = re.fullmatch(
        rf'(?:{dimension_label}\s*[:=]?\s*)?(?P<numerator>[+-]?{number})'
        rf'(?:\s*/\s*(?P<denominator>[+-]?{number}))?\s*'
        rf'(?P<unit>mm|毫米|inch(?:es)?|in|英寸|[\"″])(?:\s*sensor)?', value)
    if dimension:
        numerator = float(dimension['numerator'])
        denominator = float(dimension['denominator']) if dimension['denominator'] else 1.0
        if (math.isfinite(numerator) and math.isfinite(denominator) and numerator > 0 and denominator > 0
                and (not dimension['denominator'] or dimension['unit'] not in ('mm', '毫米'))):
            return None
    rectangle = re.fullmatch(
        rf'(?:(?:像面尺寸|传感器(?:尺寸)?|靶面(?:尺寸)?|sensor(?:\s+size)?)\s*[:=]?\s*)?'
        rf'(?P<width>{number})\s*(?:mm|毫米)?\s*[x×]\s*(?P<height>{number})\s*(?:mm|毫米)',value)
    if rectangle and all(math.isfinite(float(rectangle[k])) and float(rectangle[k])>0 for k in ('width','height')):
        return None
    return message


def _audit_open_optical_requirements(
    tmpl: Dict[str, Any],
    specs: Optional[Dict[str, Any]],
    user_prompt: Optional[str],
) -> Dict[str, Any]:
    """Open, preset-free requirements audit for arbitrary custom optical systems."""
    raw_specs = dict(specs or {})
    clean_prompt = str(user_prompt or "").strip()
    recognized_specs: Dict[str, Any] = {}
    invalid_specs: List[Dict[str, Any]] = []

    for raw_key, val in raw_specs.items():
        key = str(raw_key or "").strip()
        if not key:
            continue
        if val is None or isinstance(val, (bool, dict, list)):
            invalid_specs.append({"key": key, "value": val, "message": "指标值必须是有效的数值或文本标量。"})
            continue
        if isinstance(val, float) and not math.isfinite(val):
            invalid_specs.append({"key": key, "value": val, "message": "指标数值不能为 NaN 或无穷大。"})
            continue
        if isinstance(val, str) and not val.strip():
            continue
        recognized_specs[key] = val.strip() if isinstance(val, str) else val

    user_kv_count = len(recognized_specs)
    if clean_prompt and "design_brief" not in recognized_specs:
        recognized_specs["design_brief"] = clean_prompt

    combined = " ; ".join(
        [clean_prompt, *(f"{k}: {v}" for k, v in recognized_specs.items() if k != "design_brief")]
    )
    has_number = bool(re.search(r"\d", combined))
    has_spectral = bool(
        re.search(
            r"(?:nm|[uμµ]m|纳米|微米|波段|波长|光谱|可见光|红外|紫外|激光|复消色差|消色差|wavelength|spectrum|visible|nir|swir|mwir|lwir|uv)",
            combined,
            re.I,
        )
    )
    has_aperture = bool(
        re.search(
            r"(?:f\s*/\s*\d|f#|f数|光圈|相对孔径|\bna\b|数值孔径|\bepd\b|入瞳|通光|口径|孔径|光束直径|aperture|pupil|fno)",
            combined,
            re.I,
        )
    )
    has_geometry = bool(
        re.search(
            r"(?:mm|毫米|焦距|\befl\b|倍率|放大|视场|\bfov\b|deg|°|度|靶面|传感器|像面|像元|lp/mm|线/mm|光栅|分辨率|总长|\btotr\b|工作距|\bwd\b|\bbfl\b|后截距|中继|扩束|准直|1\s*:\s*\d|\d+\s*[x×])",
            combined,
            re.I,
        )
    )
    dim_hits = int(has_spectral) + int(has_aperture) + int(has_geometry)

    is_complete = bool(
        not invalid_specs
        and has_number
        and (
            user_kv_count >= 2
            or (user_kv_count >= 1 and (dim_hits >= 2 or len(clean_prompt) >= 10))
            or (dim_hits >= 2 and len(clean_prompt) >= 10)
        )
    )
    status = "READY_FOR_DESIGN" if is_complete else "NEEDS_CLARIFICATION"

    missing_mandatory: List[Dict[str, Any]] = []
    interactive_questions: List[str] = []
    if not is_complete:
        hints = []
        if not has_spectral:
            hints.append("工作波段")
        if not has_aperture:
            hints.append("孔径（F/# 或 NA）")
        if not has_geometry:
            hints.append("焦距/倍率或视场尺寸")
        detail_hint = "、".join(hints) if hints else "至少两项定量光学指标"
        question = f"请补充{detail_hint}。"
        missing_mandatory.append({
            "key": "optical_specifications",
            "name": "核心光学边界与定量指标",
            "unit": "自由格式",
            "description": "开放光学设计不限制固定类型，但需明确基本物理与几何边界以避免盲目假设",
            "recommended_default": "按实际系统自由定义（无硬编码预设值）",
            "question": question,
        })
        interactive_questions.append(f"- **核心光学边界与定量指标**: {question}")

    report = f"### 《开放光学需求规格完备性审查报告》\n\n"
    report += f"- **模式**: `{tmpl['name']}`（不锁定预设模板，支持任意光路构型）\n"
    report += f"- **审查判定状态**: `{'✅ 核心边界已明确 (READY_FOR_DESIGN)' if is_complete else '⚠️ 待补充定量光学边界 (NEEDS_CLARIFICATION)'}`\n\n"
    report += "#### 1. 当前已登记需求与指标:\n"
    if recognized_specs:
        for k, v in recognized_specs.items():
            report += f"- **{k}**: `{v}`\n"
    else:
        report += "- *(尚未填写设计目标或任何指标项)*\n"
    if invalid_specs:
        report += "\n#### 2. 格式有误的参数:\n"
        for item in invalid_specs:
            report += f"- **{item['key']}**: `{item['value']}` - {item['message']}\n"
    if missing_mandatory:
        report += "\n#### 3. 建议补充的关键边界:\n"
        for q in interactive_questions:
            report += f"{q}\n"

    next_action = (
        "【参数齐备放行】开放光学规格边界已明确，可启动 Step 1 联网检索成熟初始结构与 Step 2 深度光学推演。"
        if is_complete
        else "【前置门禁拦截】当前描述缺少定量光学边界，请先与用户确认核心波段、孔径与尺度/视场指标后再启动推演。"
    )
    return {
        "status": status,
        "is_complete": is_complete,
        "system_type": "custom_optical_system",
        "system_name": tmpl["name"],
        "recognized_specs": recognized_specs,
        "missing_mandatory": missing_mandatory,
        "missing_recommended": [],
        "invalid_specs": invalid_specs,
        "conflicts": [],
        "interactive_questions": interactive_questions,
        "next_action": next_action,
        "audit_report": report,
    }


def zemax_audit_requirements(
    system_type: str = "imaging_lens",
    specs: Optional[Dict[str, Any]] = None,
    user_prompt: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Step 0: Specification Completeness Audit & Interactive Clarification Engine.
    Examines input optical requirements against standard industry Optical Requirements
    Specifications (ORS) matrices, detects missing core/recommended parameters, and
    generates tailored clarification questions with sensible default recommendations.

    Args:
        system_type: Type of optical system ('imaging_lens', 'scan_lens', 'microscope_objective', 'tube_lens').
        specs: Dictionary of currently extracted/known parameters from the user.
        user_prompt: Optional raw user prompt string to aid keyword recognition.

    Returns:
        Structured audit report detailing recognized specs, missing mandatory specs,
        missing recommended specs, interactive clarification questions, and readiness status.
    """
    def _valid_requirement_value(key: str, value: Any) -> bool:
        if value is None or isinstance(value, bool):
            return False
        if isinstance(value, str) and not value.strip():
            return False
        if key == "wavelength_range":
            if isinstance(value, (list, tuple)):
                return bool(value) and all(
                    isinstance(v, (int, float)) and not isinstance(v, bool)
                    and math.isfinite(float(v)) and float(v) > 0 for v in value
                )
            numbers=re.findall(r'(?<![\d.])\d+(?:\.\d+)?',str(value))
            return (bool(numbers) and all(float(v)>0 for v in numbers)
                    and bool(re.search(r'(?:nm|[uμµ]m|纳米|微米)',str(value),re.I))
                    and not re.search(r'(^|\s)-\d',str(value)))
        if key in {"fov_or_sensor", "immersion_medium", "telecentricity_required"}:
            if key == "fov_or_sensor" and isinstance(value, (int, float)):
                return False  # A bare number does not specify angle or sensor size.
            if key == "fov_or_sensor":
                return _field_spec_error(value) is None
            return bool(str(value).strip())
        positive_numeric = {
            "f_number", "scan_angle_deg", "beam_diameter_mm", "wavelength_nm",
            "magnification", "numerical_aperture_na", "clear_aperture_mm",
            "field_number_fn_mm",
        }
        if key in positive_numeric or key.endswith("_mm") or key == 'pixel_pitch_um':
            if isinstance(value, str):
                # Accept only the field's own unit as a suffix ("50 mm" for efl_mm);
                # any other unit stays invalid rather than being converted.
                own_unit = {"_mm": r"mm|毫米", "_um": r"[uμµ]m|微米", "_deg": r"deg|degrees?|°|度"}
                suffix = next((pattern for ending, pattern in own_unit.items() if key.endswith(ending)), None)
                if suffix:
                    value = re.sub(rf"\s*(?:{suffix})\s*$", "", value.strip(), flags=re.I)
            try:
                number = float(value)
            except (TypeError, ValueError):
                return False
            if not math.isfinite(number):
                return False
            if key == "efl_mm":
                return number != 0.0
            if key == 'coverslip_thickness_mm':return number >= 0.0
            return number > 0.0
        return True

    # Normalize system type
    type_key = system_type.lower().strip()
    if type_key not in SYSTEM_SPEC_TEMPLATES:
        if any(tok in type_key for tok in ("custom", "open", "free", "general", "自由", "开放", "通用")):
            type_key = "custom_optical_system"
        elif "scan" in type_key or "f-theta" in type_key or "ftheta" in type_key:
            type_key = "scan_lens"
        elif "objective" in type_key or "micro" in type_key or "物镜" in type_key:
            type_key = "microscope_objective"
        elif "tube" in type_key or "筒镜" in type_key or "relay" in type_key:
            type_key = "tube_lens"
        else:
            type_key = "imaging_lens"

    tmpl = SYSTEM_SPEC_TEMPLATES[type_key]
    if type_key == "custom_optical_system":
        return _audit_open_optical_requirements(tmpl, specs, user_prompt)
    user_specs = dict(specs or {})

    # If raw user_prompt is provided, do a basic keyword scan to extract potential specs
    if user_prompt:
        prompt_lower = user_prompt.lower()
        # Scan for EFL e.g. "50mm", "f=50"
        efl_m = re.search(r'(?:f\s*=\s*|efl\s*[:=]?\s*|焦距[:=]?\s*)([-+]?\d+(?:\.\d+)?)\s*mm', prompt_lower)
        if efl_m and "efl_mm" not in user_specs and "efl" not in user_specs:
            user_specs["efl_mm"] = float(efl_m.group(1))

        # Scan for F/# e.g. "f/2.8", "f2.8", "f/1.4"
        fno_m = re.search(r'f\s*/\s*([-+]?\d+(?:\.\d+)?)', prompt_lower)
        if fno_m and "f_number" not in user_specs and "fno" not in user_specs:
            user_specs["f_number"] = float(fno_m.group(1))

        # Scan for wavelength e.g. "830nm", "1064nm", "532nm"
        wave_m = re.search(r'(\d+(?:\.\d+)?)(?:\s*[~–—-]\s*(\d+(?:\.\d+)?))?\s*nm', prompt_lower)
        if wave_m and "wavelength" not in user_specs and "wavelength_range" not in user_specs:
            wave_key='wavelength_nm' if any(f['key']=='wavelength_nm' for f in tmpl['mandatory']) else 'wavelength_range'
            if wave_key not in user_specs:
                user_specs[wave_key] = float(wave_m[1]) if wave_key=='wavelength_nm' else wave_m[0]

    recognized_specs: Dict[str, Any] = {}
    missing_mandatory: List[Dict[str, Any]] = []
    missing_recommended: List[Dict[str, Any]] = []
    interactive_questions: List[str] = []
    invalid_specs: List[Dict[str, Any]] = []

    # Audit mandatory then recommended parameters; only mandatory gaps produce questions.
    for group, missing in (("mandatory", missing_mandatory), ("recommended", missing_recommended)):
        for item in tmpl[group]:
            val = next((user_specs[a] for a in item["aliases"] + [item["key"]] if a in user_specs), None)
            if val is not None and _valid_requirement_value(item["key"], val):
                recognized_specs[item["key"]] = val
                continue
            if val is not None:
                message = (_field_spec_error(val) if item['key']=='fov_or_sensor' else
                           "Value is missing, non-finite, or outside the allowed range.")
                invalid_specs.append({"key": item["key"], "value": val, "message": message})
            missing.append({
                "key": item["key"],
                "name": item["name"],
                "unit": item["unit"],
                "description": item["desc"],
                "recommended_default": item["default"],
                "question": item["question"],
            })
            if group == "mandatory":
                interactive_questions.append(
                    f"- **{item['name']}**: {item['question']}\n  *(行业推荐默认值: `{item['default']}`)*"
                )

    conflicts=[]
    def conflict(keys,message):conflicts.append({"keys":keys,"message":message})
    if all(k in recognized_specs for k in ("max_total_track_mm","min_back_focal_length_mm")):
        if float(recognized_specs['min_back_focal_length_mm'])>=float(recognized_specs['max_total_track_mm']):
            conflict(['min_back_focal_length_mm','max_total_track_mm'],'最小后截距不能达到或超过最大光学总长')
    if 'wavelength_range' in recognized_specs:
        waves=re.findall(r'\d+(?:\.\d+)?',str(recognized_specs['wavelength_range']))
        if len(waves)==2 and float(waves[0])>float(waves[1]):conflict(['wavelength_range'],'波长范围上限必须不小于下限')
    if 'numerical_aperture_na' in recognized_specs and 'immersion_medium' in recognized_specs:
        medium=str(recognized_specs['immersion_medium']).lower()
        n=1.333 if 'water' in medium or '水' in medium else 1.515 if 'oil' in medium or '油' in medium else 1.0 if 'dry' in medium or 'air' in medium or '空气' in medium else None
        if n and float(recognized_specs['numerical_aperture_na'])>n:conflict(['numerical_aperture_na','immersion_medium'],'数值孔径 NA 不能大于所选介质折射率')
    is_complete = (len(missing_mandatory) == 0 and not invalid_specs and not conflicts)
    status = "READY_FOR_DESIGN" if is_complete else "NEEDS_CLARIFICATION"

    # Build Markdown Report
    report = f"### 《光学需求规格书 (ORS) 完备性审查报告》: {tmpl['name']}\n\n"
    report += f"- **系统类别**: `{tmpl['name']}`\n"
    report += f"- **审查判定状态**: `{'✅ 核心参数齐备 (READY_FOR_DESIGN)' if is_complete else '⚠️ 存在核心关键参数缺失 (NEEDS_CLARIFICATION)'}`\n\n"

    report += "#### 1. 当前已识别参数:\n"
    if recognized_specs:
        for k, v in recognized_specs.items():
            report += f"- **{k}**: `{v}`\n"
    else:
        report += "- *(暂未识别到确定的光学参数)*\n"

    if invalid_specs:
        report += "\n#### 2. 已识别但非法的参数 (Invalid):\n"
        for item in invalid_specs:
            report += f"- **{item['key']}**: `{item['value']}` - {item['message']}\n"
    for item in conflicts:report += f"- **规格矛盾**: {item['message']}\n"

    if missing_mandatory:
        report += "\n#### 3. 必须向用户追问确认的核心缺失参数 (Mandatory):\n"
        for q in interactive_questions:
            report += f"{q}\n"

    if missing_recommended:
        report += "\n#### 4. 建议进一步明确的工程/探测器参数 (Recommended):\n"
        for item in missing_recommended:
            report += f"- **{item['name']}**: {item['question']} *(建议值 `{item['recommended_default']}`，未指定时不自动采用)*\n"

    if not is_complete:
        next_action = (
            "【前置门禁拦截】核心参数缺失！智能体必须停下来，将上述'必须向用户追问确认的核心缺失参数'以清晰、专业的格式向用户提问，"
            "并提供推荐选项。在用户补充或确认参数前，严禁盲目进入 Step 1 联网检索或 Step 2 理论推演！"
        )
    else:
        next_action = (
            "【参数齐备放行】核心一阶与光谱参数已满足设计输入要求！可以启动 Step 1 联网检索成熟初始结构与 Step 2 深度光学推演。"
        )

    return {
        "status": status,
        "is_complete": is_complete,
        "system_type": type_key,
        "system_name": tmpl["name"],
        "recognized_specs": recognized_specs,
        "missing_mandatory": missing_mandatory,
        "missing_recommended": missing_recommended,
        "invalid_specs": invalid_specs,
        "conflicts": conflicts,
        "interactive_questions": interactive_questions,
        "next_action": next_action,
        "audit_report": report,
    }


# Apply the same workflow boundary to direct Python calls and MCP wrappers.
from core.design_workflow import proposal_registration, proposal_confirmation
zemax_register_design_proposal = proposal_registration(zemax_register_design_proposal)
zemax_confirm_design_proposal = proposal_confirmation(zemax_confirm_design_proposal)
for _name in ("zemax_new_file", "zemax_load_template"):
    globals()[_name] = model_operation(globals()[_name])
for _name in (
    "zemax_system_info", "zemax_set_project", "zemax_save_file",
    "zemax_load_file", "zemax_get_system_data",
    "zemax_register_design_proposal", "zemax_confirm_design_proposal",
):
    globals()[_name] = serialized_operation(globals()[_name])
for _name in (
    "zemax_get_project", "zemax_list_projects",
    "zemax_audit_requirements", "get_current_design_proposal",
):
    globals()[_name] = workflow_operation(globals()[_name])

