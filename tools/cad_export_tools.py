"""
Zemax CAD Export & Optical Drawing Tools
Enables export of native 3D CAD files (STEP, IGES, SAT, STL) and ISO 10110 optical manufacturing drawings,
providing direct optomechanical linkage with SolidWorks MCP.
"""

import copy
import functools
import json
import math
import os
import re
from datetime import date
from typing import Any, Dict, List, Optional, Tuple, Union
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as patches
import numpy as np

# Configure Chinese/English typography for optical drawings
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "STSong", "Arial", "sans-serif"]
plt.rcParams["axes.unicode_minus"] = False

from core.zos_session import ZOSSession
from core.operation_guard import serialized_operation
from core.analysis_runner import close_tool, run_tool_bounded
from tools.mechanical_tools import (
    format_iso286_deviation_str,
    lookup_iso286_deviations_mm,
    validate_iso286_fit_notation,
)
from tools.project_manager import (
    get_project_dir,
    resolve_project_directory_path,
    resolve_project_file_path,
    get_active_project_name,
    set_active_project,
)

try:
    import ezdxf
    from ezdxf import bbox as ezdxf_bbox
    from ezdxf import units
    from ezdxf.enums import TextEntityAlignment
    from ezdxf.addons.drawing import RenderContext, Frontend
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend, to_matplotlib_path
    from ezdxf.addons.drawing.config import (
        Configuration,
        BackgroundPolicy,
        ColorPolicy,
        LineweightPolicy,
    )
    from matplotlib.patches import PathPatch
    EZDXF_AVAILABLE = True
except ImportError:
    ezdxf = None  # type: ignore[assignment]
    ezdxf_bbox = None  # type: ignore[assignment]
    MatplotlibBackend = object  # type: ignore[assignment,misc]
    to_matplotlib_path = None  # type: ignore[assignment]
    PathPatch = None  # type: ignore[assignment,misc]
    EZDXF_AVAILABLE = False


# Large assemblies with traced rays can take minutes; a stuck export must not hold the lock.
_CAD_EXPORT_TIMEOUT_S = 600.0


class _TrueTypeSafeMatplotlibBackend(MatplotlibBackend):
    """Disable detect_holes heuristics on TrueType text paths so nested CJK counters never fill solid black."""

    def __init__(self, ax: Any, *, adjust_figure: bool = True):
        super().__init__(ax, adjust_figure=adjust_figure)
        self._entity_stack: List[str] = []

    def enter_entity(self, entity: Any, properties: Any) -> None:
        self._entity_stack.append(str(entity.dxftype()))
        super().enter_entity(entity, properties)

    def exit_entity(self, entity: Any) -> None:
        super().exit_entity(entity)
        if self._entity_stack:
            self._entity_stack.pop()

    def draw_filled_paths(self, paths: Any, properties: Any) -> None:
        cur_type = self._entity_stack[-1] if self._entity_stack else ""
        use_detect_holes = cur_type not in ("TEXT", "MTEXT", "ATTRIB", "ATTDEF")
        try:
            patch = PathPatch(
                to_matplotlib_path(paths, detect_holes=use_detect_holes),
                color=properties.color,
                linewidth=0,
                fill=True,
                zorder=self._get_z(),
            )
        except ValueError:
            pass
        else:
            self.ax.add_patch(patch)


def _render_dxf_to_png(dxf_filepath: str, png_filepath: str, dpi: int = 300) -> bool:
    """
    Render a high-contrast monochrome CAD drawing preview from DXF modelspace
    using ezdxf's matplotlib backend, ensuring 1:1 fidelity with native DXF.
    """
    if not EZDXF_AVAILABLE or PathPatch is None or to_matplotlib_path is None:
        return False
    try:
        doc = ezdxf.readfile(dxf_filepath)
        msp = doc.modelspace()
        fig = plt.figure(figsize=(11.69, 8.27), dpi=dpi)
        ax = fig.add_axes([0.0, 0.0, 1.0, 1.0])
        ctx = RenderContext(doc)
        cfg = Configuration(
            background_policy=BackgroundPolicy.WHITE,
            color_policy=ColorPolicy.BLACK,
            lineweight_policy=LineweightPolicy.ABSOLUTE,
            min_lineweight=0.14,
            lineweight_scaling=1.85,
        )
        out = _TrueTypeSafeMatplotlibBackend(ax, adjust_figure=False)
        frontend = Frontend(ctx, out, config=cfg)
        frontend.draw_layout(msp, finalize=True)
        ax.set_xlim(-1.5, 298.5)
        ax.set_ylim(-1.5, 211.5)
        ax.set_aspect("equal")
        fig.savefig(png_filepath, dpi=dpi, facecolor="white", bbox_inches="tight", pad_inches=0.04)
        plt.close(fig)
        return True
    except Exception as e:
        print(f"Warning: Failed to render DXF to PNG ({e}), falling back to native matplotlib renderer.")
        return False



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
) -> Dict[str, Any]:
    """
    Export current Zemax optical design to a standard 3D CAD file (STEP, IGES, SAT, STL).
    Specially optimized for SolidWorks MCP linkage: exports solid bodies that can be directly
    opened and assembled in SolidWorks.

    Args:
        filepath: Destination file path. If None, saves to 'output/<project_name>/cad/<system_name>.<ext>'.
        project_name: Optional target project name to associate with this export.
        file_type: CAD format ('STEP', 'IGES', 'SAT', 'STL'). Default is 'STEP' (ISO 10303).
        surfaces_as_solids: If True, exports closed volumes as solid bodies (required for SolidWorks assembly).
        first_surface: First surface to export (1-based). Default is the first glass surface.
        last_surface: Last surface to export. Default is the image surface, or the surface where
            an immersion medium (water/oil) starts, so the liquid is not exported as a solid.
        export_dummy_surfaces: Whether to export zero-thickness dummy surfaces / stops.
        dummy_thickness: Virtual thickness assigned to dummy surfaces if exported.
        export_rays: If True, traces and exports marginal/chief ray geometry into the CAD file.
        num_rays: Number of rays across the pupil when export_rays is True.
        wavelength_index: Wavelength to trace (0 = all).
        field_index: Field to trace (0 = all).
        spline_segments: Number of spline segments for surface curve interpolation (default 32).
        tolerance: Chordal tolerance for NURBS / spline tessellation (mm).
    """
    session = ZOSSession.get_instance()
    sys = session.system
    zos = session.ZOSAPI

    num_surfs = sys.LDE.NumberOfSurfaces
    if num_surfs < 4:
        return {
            "status": "error",
            "message": "Optical system too simple for export (need at least one lens). Load a valid design with zemax_load_file.",
        }

    if project_name:
        set_active_project(project_name)
    active_proj = get_active_project_name()
    default_first, default_last = _default_cad_surface_range(sys)
    f_surf = int(first_surface) if first_surface is not None else default_first
    l_surf = int(last_surface) if last_surface is not None else default_last

    f_surf = max(1, min(f_surf, num_surfs))
    l_surf = max(f_surf, min(l_surf, num_surfs))

    ft_lower = file_type.strip().lower()
    ext_map = {
        "step": ".step",
        "stp": ".step",
        "iges": ".igs",
        "igs": ".igs",
        "sat": ".sat",
        "stl": ".stl",
    }
    target_ext = ext_map.get(ft_lower, ".step")

    ft_enum_map = {
        "step": zos.Tools.General.CADFileType.STEP,
        "stp": zos.Tools.General.CADFileType.STEP,
        "iges": zos.Tools.General.CADFileType.IGES,
        "igs": zos.Tools.General.CADFileType.IGES,
        "sat": zos.Tools.General.CADFileType.SAT,
        "stl": zos.Tools.General.CADFileType.STL,
    }
    cad_enum = ft_enum_map.get(ft_lower, zos.Tools.General.CADFileType.STEP)

    base_name = active_proj
    if session.current_filepath:
        base_name = os.path.splitext(os.path.basename(session.current_filepath))[0]
    target_path = resolve_project_file_path(
        filepath,
        default_filename=f"{base_name}{target_ext}",
        subfolder="cad",
        project_name=active_proj,
    )

    cad_tool = session.open_tool("OpenExportCAD")
    try:
        cad_tool.FileType = cad_enum
        cad_tool.SurfacesAsSolids = bool(surfaces_as_solids)
        cad_tool.FirstSurface = f_surf
        cad_tool.LastSurface = l_surf
        cad_tool.ExportDummySurfaces = bool(export_dummy_surfaces)
        if dummy_thickness > 0:
            cad_tool.DummyThickness = float(dummy_thickness)

        # Map SplineSegments enum safely
        if spline_segments <= 16:
            cad_tool.SplineSegments = zos.Tools.General.SplineSegmentsType.N_016
        elif spline_segments <= 32:
            cad_tool.SplineSegments = zos.Tools.General.SplineSegmentsType.N_032
        elif spline_segments <= 64:
            cad_tool.SplineSegments = zos.Tools.General.SplineSegmentsType.N_064
        elif spline_segments <= 128:
            cad_tool.SplineSegments = zos.Tools.General.SplineSegmentsType.N_128
        elif spline_segments <= 256:
            cad_tool.SplineSegments = zos.Tools.General.SplineSegmentsType.N_256
        else:
            cad_tool.SplineSegments = zos.Tools.General.SplineSegmentsType.N_512

        # Map CADToleranceType enum safely
        if tolerance >= 1e-4:
            cad_tool.Tolerance = zos.Tools.General.CADToleranceType.N_TenEMinus4
        elif tolerance >= 1e-5:
            cad_tool.Tolerance = zos.Tools.General.CADToleranceType.N_TenEMinus5
        elif tolerance >= 1e-6:
            cad_tool.Tolerance = zos.Tools.General.CADToleranceType.N_TenEMinus6
        else:
            cad_tool.Tolerance = zos.Tools.General.CADToleranceType.N_TenEMinus7

        if export_rays:
            cad_tool.NumberOfRays = int(num_rays)
            if wavelength_index > 0:
                cad_tool.Wavelength = int(wavelength_index)
            else:
                cad_tool.SetWavelengthAll()
            if field_index > 0:
                cad_tool.Field = int(field_index)
            else:
                cad_tool.SetFieldAll()
        else:
            cad_tool.NumberOfRays = 0

        cad_tool.OutputFileName = target_path
        if run_tool_bounded(cad_tool, _CAD_EXPORT_TIMEOUT_S):
            succeeded, error_msg = False, f"CAD 导出超过 {_CAD_EXPORT_TIMEOUT_S:g} s 未完成，已取消"
        else:
            succeeded = bool(cad_tool.Succeeded)
            error_msg = str(cad_tool.ErrorMessage) if cad_tool.ErrorMessage else None
    finally:
        close_tool(cad_tool)

    if not succeeded or not os.path.exists(target_path):
        return {
            "status": "error",
            "message": f"CAD Export failed: {error_msg or 'File was not generated.'}",
            "target_path": target_path,
        }

    cad_bodies = None
    if target_ext == ".step":
        cad_bodies = _postprocess_step(target_path, _cad_part_names(sys), base_name)
        geometry_count = cad_bodies["solids"] if surfaces_as_solids else cad_bodies["faces"]
        if geometry_count == 0:
            os.remove(target_path)
            return {
                "status": "error",
                "message": (
                    f"CAD export produced no {'solid bodies' if surfaces_as_solids else 'faces'} "
                    f"for surfaces {f_surf}-{l_surf}; the empty file was removed. "
                    "Check that the design is loaded and the surface range covers lens elements."
                ),
                "target_path": target_path,
            }

    file_size = os.path.getsize(target_path)

    # Prepare SolidWorks MCP linkage advice
    solidworks_command = {
        "action": "open_solidworks_document",
        "arguments": {
            "file_path": target_path,
            "doc_type": "assembly",
        },
    }

    return {
        "status": "success",
        "file_path": target_path,
        "format": file_type.upper(),
        "file_size_bytes": file_size,
        "surfaces_exported": {"first_surface": f_surf, "last_surface": l_surf},
        "surfaces_as_solids": surfaces_as_solids,
        "rays_included": export_rays,
        "cad_bodies": cad_bodies,
        "solidworks_mcp_linkage": {
            "recommended_tool": "open_solidworks_document",
            "example_call": solidworks_command,
            "notes": "File is ready to be opened in SolidWorks for lens barrel enclosure, retaining ring, and spacer design.",
        },
    }


NON_GLASS_MEDIA = {
    "", "air", "water", "h2o", "pure_water", "oil", "immersion_oil",
    "glycerol", "glycerin", "vacuum", "none"
}
# A reflective surface is not a refractive medium: it never starts or joins a lens element.
MIRROR_MEDIA = {"mirror"}


def _is_lens_medium(material: str) -> bool:
    key = material.strip().lower()
    return key not in NON_GLASS_MEDIA and key not in MIRROR_MEDIA


def _mechanical_semi_diameter(surface) -> float:
    """Lens-edge semi-diameter of a surface: the mechanical semi-diameter when the model
    defines one, otherwise the clear semi-diameter (older files, mocks)."""
    clear = float(surface.SemiDiameter)
    try:
        mech = float(surface.MechanicalSemiDiameter)
    except (AttributeError, TypeError, ValueError):
        return clear
    return mech if math.isfinite(mech) and mech > clear else clear


def _extract_lens_elements(sys) -> List[Dict[str, Any]]:
    """Helper to parse sequential LDE surfaces into discrete optical elements."""
    num_surfs = sys.LDE.NumberOfSurfaces
    elements = []
    i = 1
    elem_idx = 1

    while i < num_surfs:
        surf = sys.LDE.GetSurfaceAt(i)
        mat = str(surf.Material).strip()

        # If current surface has glass material, it is the front of an optical element
        if _is_lens_medium(mat):
            s_start = i
            # Look ahead for cemented interfaces or rear surface
            components = []
            cur_s = i
            while cur_s < num_surfs:
                s_obj = sys.LDE.GetSurfaceAt(cur_s)
                m = str(s_obj.Material).strip()
                r_front = float(s_obj.Radius)
                thick = float(s_obj.Thickness)
                sd_front = float(s_obj.SemiDiameter)
                msd_front = _mechanical_semi_diameter(s_obj)
                conic = float(s_obj.Conic)
                stype = str(s_obj.Type)

                next_s = cur_s + 1
                if next_s <= num_surfs:
                    s_rear_obj = sys.LDE.GetSurfaceAt(next_s)
                    r_rear = float(s_rear_obj.Radius)
                    sd_rear = float(s_rear_obj.SemiDiameter)
                    msd_rear = _mechanical_semi_diameter(s_rear_obj)
                    k_rear = float(s_rear_obj.Conic)
                    m_next = str(s_rear_obj.Material).strip()
                else:
                    r_rear = 0.0
                    sd_rear = sd_front
                    msd_rear = msd_front
                    k_rear = 0.0
                    m_next = ""

                components.append({
                    "surface_front": cur_s,
                    "surface_rear": next_s,
                    "material": m,
                    "thickness": thick,
                    "radius_front": r_front,
                    "radius_rear": r_rear,
                    "semi_diameter_front": sd_front,
                    "semi_diameter_rear": sd_rear,
                    "mech_semi_diameter_front": msd_front,
                    "mech_semi_diameter_rear": msd_rear,
                    "conic_front": conic,
                    "conic_rear": k_rear,
                    "surface_type": stype,
                })

                # If next surface has another glass, it's a cemented doublet/triplet
                if _is_lens_medium(m_next) and next_s < num_surfs:
                    cur_s = next_s
                else:
                    s_end = next_s
                    break

            elem_type = "single_lens"
            if len(components) == 2:
                elem_type = "cemented_doublet"
            elif len(components) > 2:
                elem_type = "cemented_multiplet"
            elif components[0]["radius_front"] == 0 and components[0]["radius_rear"] == 0:
                elem_type = "optical_window"

            # Compute element-level envelope
            max_sd = max(
                max(c["semi_diameter_front"], c["semi_diameter_rear"]) for c in components
            )
            total_ct = sum(c["thickness"] for c in components)

            elements.append({
                "element_index": elem_idx,
                "element_type": elem_type,
                "surface_start": s_start,
                "surface_end": s_end,
                "components": components,
                "max_semi_diameter": max_sd,
                "total_center_thickness": total_ct,
            })
            elem_idx += 1
            i = s_end
        else:
            i += 1

    return elements


IMMERSION_MEDIA = NON_GLASS_MEDIA - {"", "air", "vacuum", "none"}


def _default_cad_surface_range(sys) -> Tuple[int, int]:
    """First glass surface up to the start of an immersion medium (else the image).

    A water/oil gap exported as a solid clutters the CAD assembly and hides the
    working distance, so it is excluded unless last_surface is given explicitly.
    """
    num_surfs = int(sys.LDE.NumberOfSurfaces)
    materials = [str(sys.LDE.GetSurfaceAt(i).Material).strip().lower() for i in range(num_surfs)]
    first = next((i for i in range(1, num_surfs - 1) if materials[i] not in NON_GLASS_MEDIA), 1)
    last = next((i for i in range(first + 1, num_surfs - 1) if materials[i] in IMMERSION_MEDIA),
                num_surfs - 1)
    return first, last


def _step_name(text: str) -> str:
    """ASCII name without quotes, safe inside a STEP string and as a CAD file name."""
    return re.sub(r"[^A-Za-z0-9_.\-]+", "_", text).strip("_") or "part"


def _cad_part_names(sys) -> Dict[Tuple[int, int], str]:
    """Map the ZOS-API 'surfaces a,b' CAD bodies to lens-based part names."""
    names = {}
    for elem in _extract_lens_elements(sys):
        comps = elem["components"]
        tag = f"L{elem['element_index']:02d}"
        start, end = elem["surface_start"], elem["surface_end"]
        names[(start, end)] = f"{tag}_{'_'.join(c['material'] for c in comps)}_S{start}-{end}"
        if len(comps) > 1:
            for n, c in enumerate(comps):
                front, rear = c["surface_front"], c["surface_rear"]
                names[(front, rear)] = f"{tag}{chr(ord('a') + n)}_{c['material']}_S{front}-{rear}"
    for i in range(1, int(sys.LDE.NumberOfSurfaces) - 1):
        mat = str(sys.LDE.GetSurfaceAt(i).Material).strip()
        if mat.lower() in IMMERSION_MEDIA:
            names[(i, i + 1)] = f"MEDIUM_{mat.upper()}_S{i}-{i + 1}"
    return {key: _step_name(name) for key, name in names.items()}


_STEP_ENTITY = re.compile(r"^#(\d+)\s*=\s*([A-Z0-9_]+)\s*\((.*)\)\s*;\s*$")
_STEP_REF = re.compile(r"#(\d+)")
_STEP_SURFACES = re.compile(r"surfaces\s+(\d+)\s*,\s*(\d+)", re.IGNORECASE)
_STEP_PRODUCT_NAMES = re.compile(r"^(#\d+\s*=\s*PRODUCT\s*\()'(?:[^']|'')*'\s*,\s*'(?:[^']|'')*'")


def _postprocess_step(path: str, part_names: Dict[Tuple[int, int], str], base_name: str) -> Dict[str, Any]:
    """Count the exported geometry and name the anonymous ZOS-API products.

    ZOS-API writes every PRODUCT as '0', which SolidWorks shows as components
    0-1, 0-2, ... Each body is found via NAUO -> PRODUCT_DEFINITION ->
    formation -> PRODUCT and renamed after its lens element, then scrubbed to
    strict ISO-10303-21 7-bit ASCII with valid ISO-8601 timestamps.
    """
    with open(path, "r", encoding="latin-1", newline="") as fh:
        lines = fh.read().splitlines(keepends=True)

    text = "".join(lines)
    solids = len(re.findall(r"\b(?:MANIFOLD_SOLID_BREP|BREP_WITH_VOIDS)\s*\(", text))
    faces = len(re.findall(r"\b(?:ADVANCED_FACE|FACE_SURFACE)\s*\(", text))

    entities = {}  # id -> (line index, entity type, argument text)
    for idx, line in enumerate(lines):
        m = _STEP_ENTITY.match(line)
        if m:
            entities[m.group(1)] = (idx, m.group(2), m.group(3))

    def product_of(pd_id):
        for _ in range(2):  # PRODUCT_DEFINITION -> formation -> PRODUCT
            ent = entities.get(pd_id)
            ref = _STEP_REF.search(ent[2]) if ent else None
            if not ref:
                return None
            pd_id = ref.group(1)
        return pd_id if entities.get(pd_id, (0, ""))[1] == "PRODUCT" else None

    renames, parts = {}, []
    relating, related = set(), set()
    for _, etype, args in entities.values():
        refs = _STEP_REF.findall(args)
        if etype != "NEXT_ASSEMBLY_USAGE_OCCURRENCE" or len(refs) < 2:
            continue
        relating.add(refs[0])
        related.add(refs[1])
        surfaces = _STEP_SURFACES.search(args)
        product = product_of(refs[1])
        if surfaces and product and product not in renames:
            a, b = int(surfaces.group(1)), int(surfaces.group(2))
            renames[product] = part_names.get((a, b), f"S{a}-{b}")
            parts.append(renames[product])
    root_name = _step_name(base_name)
    for pd_id in relating - related:
        product = product_of(pd_id)
        if product and product not in renames:
            renames[product] = root_name
    # ZOS inserts a sub-assembly named after the .zmx file between root and lenses
    for pd_id in relating & related:
        product = product_of(pd_id)
        if product and product not in renames:
            renames[product] = f"{root_name}_lenses"

    for product, name in renames.items():
        idx = entities[product][0]
        lines[idx] = _STEP_PRODUCT_NAMES.sub(
            lambda m: f"{m.group(1)}'{name}','{name}'", lines[idx], count=1)
    if renames:
        with open(path, "w", encoding="latin-1", newline="") as fh:
            fh.writelines(lines)
    step_validation = sanitize_and_validate_step_file(path)
    return {
        "solids": solids,
        "faces": faces,
        "part_names": parts,
        "step_validation": step_validation,
    }


def sanitize_and_validate_step_file(
    step_path: Union[str, "os.PathLike[str]"],
    expected_breps: Optional[int] = None,
    require_ap214: bool = False,
    require_non_white_colors: bool = False,
    min_unique_colors: int = 1,
) -> Dict[str, Any]:
    """
    Scrub truncated multibyte locale literals, invalid ISO-8601 timezone offsets (e.g. '-16:00'),
    and leaked Windows Temp paths to enforce strict ISO-10303-21 Part 21 7-bit ASCII compliance,
    then validate entity-ID integrity, B-Rep closure, analytic spheres, and RGB colors.
    """
    from pathlib import Path

    p = Path(step_path)
    raw = p.read_bytes()
    non_ascii_before = sum(1 for b in raw if b > 127 or (b < 32 and b not in (9, 10, 13)))
    patched = raw

    def _clean_literal(m: re.Match) -> bytes:
        lit = m.group(0)
        if not any(b > 127 or (b < 32 and b not in (9, 10, 13)) for b in lit):
            return lit
        inner = lit[1:-1]
        ascii_chars = bytes(b for b in inner if 32 <= b <= 126)
        if not ascii_chars.strip():
            return b"'UNSPECIFIED'"
        return b"'" + ascii_chars + b"'"

    patched = re.sub(rb"'(?:''|[^'])*'", _clean_literal, patched)

    def _fix_tz(m: re.Match) -> bytes:
        prefix, sign, hh, mm = m.group(1), m.group(2), int(m.group(3)), int(m.group(4))
        if (sign == b"-" and hh > 12) or (sign == b"+" and hh > 14) or mm >= 60:
            return b"'" + prefix + b"+08:00'"
        return m.group(0)

    patched = re.sub(
        rb"'(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})([+-])(\d{2}):(\d{2})'",
        _fix_tz,
        patched,
    )

    patched = re.sub(
        rb"'[A-Za-z]:\\\\[^']*\\\\[Tt]emp\\\\[^']+\.[Ss][Tt][Ee]?[Pp]'",
        f"'{p.name}'".encode("ascii"),
        patched,
    )

    if any(b > 127 or (b < 32 and b not in (9, 10, 13)) for b in patched):
        patched = bytes(b for b in patched if b in (9, 10, 13) or (32 <= b <= 126))

    modified = patched != raw
    if modified:
        p.write_bytes(patched)

    final_raw = p.read_bytes()
    non_ascii_after = sum(1 for b in final_raw if b > 127 or (b < 32 and b not in (9, 10, 13)))
    text = final_raw.decode("ascii")
    final_raw.decode("utf-8")

    stripped = text.strip()
    if not stripped.startswith("ISO-10303-21;") or not stripped.endswith("END-ISO-10303-21;"):
        raise ValueError(f"STEP envelope malformed in {p.name}")
    if "DATA;" not in text or text.count("ENDSEC;") < 2:
        raise ValueError(f"STEP sections malformed in {p.name}")

    data_sec = text.split("DATA;", 1)[1].rsplit("ENDSEC;", 1)[0]
    data_no_strings = re.sub(r"'(?:''|[^'])*'", "''", data_sec)
    defs = set(re.findall(r"(?m)^\s*#(\d+)\s*=", data_no_strings))
    refs = set(re.findall(r"#(\d+)", data_no_strings))
    dangling = sorted(refs - defs, key=int)
    if dangling:
        raise ValueError(f"Dangling STEP entity IDs in {p.name}: {dangling[:10]}")

    m_schema = re.search(r"FILE_SCHEMA\s*\(\s*\(\s*'([^']+)'", text)
    schema = m_schema.group(1) if m_schema else "UNKNOWN"

    counts = {
        kw: len(re.findall(rf"\b{kw}\b", data_no_strings))
        for kw in (
            "MANIFOLD_SOLID_BREP",
            "BREP_WITH_VOIDS",
            "CLOSED_SHELL",
            "OPEN_SHELL",
            "SPHERICAL_SURFACE",
            "CONICAL_SURFACE",
            "CYLINDRICAL_SURFACE",
            "PLANE",
            "B_SPLINE_SURFACE",
        )
    }
    solid_breps = counts["MANIFOLD_SOLID_BREP"] + counts["BREP_WITH_VOIDS"]
    if expected_breps is not None:
        if solid_breps != expected_breps:
            raise ValueError(f"{p.name}: expected {expected_breps} solid B-Reps, got {solid_breps}")
        if counts["CLOSED_SHELL"] != expected_breps or counts["OPEN_SHELL"] != 0:
            raise ValueError(
                f"{p.name}: expected CLOSED_SHELL={expected_breps}/OPEN_SHELL=0, "
                f"got {counts['CLOSED_SHELL']}/{counts['OPEN_SHELL']}"
            )
    if require_ap214 and "AUTOMOTIVE_DESIGN" not in schema:
        raise ValueError(f"{p.name}: expected STEP AP214 AUTOMOTIVE_DESIGN, got {schema!r}")

    raw_colors = re.findall(
        r"COLOUR_RGB\s*\([^,]*,\s*([0-9.eE+-]+)\s*,\s*([0-9.eE+-]+)\s*,\s*([0-9.eE+-]+)\s*\)",
        data_no_strings,
    )
    parsed_colors = [(round(float(r), 3), round(float(g), 3), round(float(b), 3)) for r, g, b in raw_colors]
    pure_white_color_count = sum(1 for col in parsed_colors if col == (1.0, 1.0, 1.0))
    unique_non_white_colors = [list(col) for col in sorted({col for col in parsed_colors if col != (1.0, 1.0, 1.0)})]
    if require_non_white_colors:
        if pure_white_color_count != 0 or len(unique_non_white_colors) < min_unique_colors:
            raise ValueError(
                f"{p.name}: expected >= {min_unique_colors} non-white colors and 0 pure-white colors "
                f"(got white={pure_white_color_count}, unique={unique_non_white_colors})"
            )

    return {
        "path": str(p),
        "bytes": len(final_raw),
        "schema": schema,
        "sanitized_modified": modified,
        "non_ascii_bytes_before": non_ascii_before,
        "non_ascii_bytes_after": non_ascii_after,
        "entity_defs": len(defs),
        "dangling_refs": len(dangling),
        "manifold_solid_brep": counts["MANIFOLD_SOLID_BREP"],
        "closed_shell": counts["CLOSED_SHELL"],
        "open_shell": counts["OPEN_SHELL"],
        "spherical_surface": counts["SPHERICAL_SURFACE"],
        "conical_surface": counts["CONICAL_SURFACE"],
        "cylindrical_surface": counts["CYLINDRICAL_SURFACE"],
        "plane": counts["PLANE"],
        "b_spline_surface": counts["B_SPLINE_SURFACE"],
        "colour_rgb_total": len(parsed_colors),
        "pure_white_color_count": pure_white_color_count,
        "unique_non_white_colors": unique_non_white_colors,
    }


def _system_drawing_metadata(sys, zos, elements, image_surface: Optional[int] = None) -> Dict[str, Any]:
    """Read shared optical facts once; distances are not interchangeable.

    image_surface ends the drawn range early (a group in front of an intermediate image);
    the rear gap is then measured to that surface instead of the final image."""
    waves = sys.SystemData.Wavelengths
    wavelengths_nm = [float(waves.GetWavelength(i).Wavelength) * 1000.0
                      for i in range(1, int(waves.NumberOfWavelengths) + 1)]
    first = elements[0]["surface_start"]
    rear = elements[-1]["surface_end"]
    image = int(sys.LDE.NumberOfSurfaces) - 1
    if image_surface is not None:
        image = max(rear, min(image, int(image_surface)))

    def thickness_sum(start, end):
        values = [float(sys.LDE.GetSurfaceAt(i).Thickness) for i in range(start, end)]
        return sum(values) if all(math.isfinite(v) and abs(v) < 1e10 for v in values) else None

    track = float(sys.MFE.GetOperandValue(zos.Editors.MFE.MeritOperandType.TOTR, 0, 0, 0, 0, 0, 0, 0, 0))
    track = track if math.isfinite(track) else None

    # A thickness sum is a physical axial separation only in a centered,
    # forward-going system. Do not label folds/decenters as mechanical distances.
    centered = True
    for i in range(image):
        surface = sys.LDE.GetSurfaceAt(i)
        td = surface.TiltDecenterData
        transforms = [float(getattr(td, f"{side}Surface{kind}{axis}"))
                      for side in ("Before", "After")
                      for kind, axes in (("Decenter", "XY"), ("Tilt", "XYZ"))
                      for axis in axes]
        thickness = float(surface.Thickness)
        if (str(surface.Type) not in {"Standard", "EvenAspheric", "OddAspheric", "Paraxial"}
                or str(surface.Material).upper() == "MIRROR"
                or any(v != 0 for v in transforms) or thickness < 0
                or (i > 0 and not math.isfinite(thickness))):
            centered = False

    if image_surface is not None and centered:
        # a group drawn on its own: length from its first vertex to the end of the range
        group_track = thickness_sum(first, image)
        track = group_track if group_track is not None else track
    stack = thickness_sum(first, rear) if centered else None
    rear_gap = thickness_sum(rear, image) if centered else None
    object_t = float(sys.LDE.GetSurfaceAt(0).Thickness)
    infinite_object = object_t > 1e10
    wd = thickness_sum(0, first) if centered and not infinite_object else None
    wd_str = "Infinity (object at infinity)" if infinite_object else f"{wd:.4f}" if wd is not None else "Not determined"
    return {
        "drawing_date": date.today().strftime("%Y/%m/%d"),
        "wavelengths_nm": wavelengths_nm,
        "design_wavelengths": ", ".join(f"{w:g}" for w in wavelengths_nm) + " nm",
        "spectral_range": f"{min(wavelengths_nm):g} ~ {max(wavelengths_nm):g} nm" if wavelengths_nm else "Not specified",
        "total_track_length_mm": track,
        "lens_stack_length_mm": stack,
        "rear_image_gap_mm": rear_gap,
        "object_working_distance_mm": wd,
        "object_at_infinity": infinite_object,
        "distance_basis": "Centered sequential axial distances" if centered else "Mechanical distances not determined for this geometry",
        "totr_str": f"{track:.4f}" if track is not None else "Not determined",
        "stack_str": f"{stack:.4f}" if stack is not None else "Not determined",
        "rear_gap_str": f"{rear_gap:.4f}" if rear_gap is not None else "Not determined",
        "wd_str": wd_str,
    }


def _element_coating(sys, element) -> str:
    surfaces = range(element["surface_start"], element["surface_end"] + 1)
    return "; ".join(f"S{i}: {str(sys.LDE.GetSurfaceAt(i).Coating).strip() or 'Not specified'}"
                     for i in surfaces)


_COMMON_OPTICAL_GLASS_ND: Dict[str, float] = {
    # CDGM
    "H-K9L": 1.51680, "H-K9": 1.51680, "K9": 1.51630,
    "H-FK61": 1.49700, "H-FK71": 1.45650,
    "H-ZK9B": 1.62041, "H-BAK7": 1.56883,
    "H-LAK2": 1.67790, "H-LAK7A": 1.65160, "H-LAK53A": 1.73800,
    "H-LAF2": 1.74400, "H-LAF3B": 1.71700, "H-LAF50B": 1.77250,
    "H-ZLAF50D": 1.80400, "H-ZLAF68C": 1.81600,
    "H-ZBAF52": 1.65844,
    "H-F1": 1.60562, "H-F4": 1.61659,
    "H-ZF1": 1.64769, "H-ZF2": 1.67270, "H-ZF4A": 1.72825,
    "H-ZF6": 1.75520, "H-ZF7L": 1.80610, "H-ZF13": 1.78472,
    "H-ZF52": 1.84666, "H-ZF52A": 1.84666, "H-ZF62": 1.92286,
    "H-ZF73": 1.94595,
    # SCHOTT
    "N-BK7": 1.51680, "BK7": 1.51680, "N-PK52A": 1.49700,
    "N-BAK4": 1.56883, "N-SK16": 1.62041, "SK16": 1.62041,
    "N-BAF10": 1.67003, "BAF10": 1.67003,
    "N-LAK9": 1.69100, "N-LAF21": 1.78800, "N-LASF44": 1.80420,
    "N-F2": 1.62004, "F2": 1.62004,
    "N-SF2": 1.64769, "SF2": 1.64769,
    "N-SF5": 1.67270, "SF5": 1.67270,
    "N-SF6": 1.80518, "SF6": 1.80518,
    "N-SF10": 1.72825, "SF10": 1.72825,
    "N-SF11": 1.78472, "SF11": 1.78472,
    "N-SF57": 1.84666, "N-SF66": 1.92286,
    # OHARA
    "S-BSL7": 1.51633, "S-FPL51": 1.49700, "S-FPL53": 1.43875,
    "S-BAL35": 1.58913, "S-LAL14": 1.69680, "S-LAH64": 1.78800,
    "S-TIM2": 1.62004, "S-TIH6": 1.80518, "S-TIH53": 1.84666,
    # UV / IR / Crystals / Polymers
    "F_SILICA": 1.45846, "SILICA": 1.45846, "FSILICA": 1.45846,
    "JGS1": 1.45846, "JGS2": 1.45846,
    "CAF2": 1.43384, "MGFL2": 1.37770, "MGF2": 1.37770,
    "SAPPHIRE": 1.76820,
    "ZNSE": 2.67080, "ZNS": 2.29230, "GE": 4.00320, "SI": 3.42230,
    "PMMA": 1.49176, "POLYCARB": 1.58547, "COP": 1.53116, "ZEONEX": 1.53116,
}


def _lookup_material_nd(sys, zos, surf_idx: int, mat_name: str, primary_wave: int) -> Optional[float]:
    """Resolve refractive index n_d via ZOS-API INDX operand when available, else built-in table."""
    if not mat_name or not _is_lens_medium(mat_name):
        return 1.0
    try:
        val = float(
            sys.MFE.GetOperandValue(
                zos.Editors.MFE.MeritOperandType.INDX, int(surf_idx), int(primary_wave), 0, 0, 0, 0, 0, 0
            )
        )
        if 1.05 < val < 5.0 and math.isfinite(val):
            return val
    except Exception:
        pass
    norm = mat_name.strip().upper()
    norm_clean = re.sub(r"[^A-Z0-9\-]", "", norm)
    for candidate in (norm, norm_clean, norm_clean.lstrip("H-"), f"N-{norm_clean}"):
        if candidate in _COMMON_OPTICAL_GLASS_ND:
            return _COMMON_OPTICAL_GLASS_ND[candidate]
    return None


def _compute_element_paraxial_efl_bfl(
    sys, zos, element: Dict[str, Any], primary_wave: int
) -> Tuple[Optional[float], Optional[float]]:
    """Compute paraxial EFL (f) and rear vertex BFL (Sf) in air for a singlet or cemented group."""
    comps = element.get("components") or []
    if not comps:
        return None, None
    y = 1.0
    nu = 0.0
    n_prev = 1.0
    for comp in comps:
        n_glass = _lookup_material_nd(sys, zos, comp["surface_front"], comp["material"], primary_wave)
        if n_glass is None:
            return None, None
        r_f = float(comp["radius_front"])
        phi_f = (n_glass - n_prev) / r_f if (0.0 < abs(r_f) < 1e8) else 0.0
        nu -= y * phi_f
        y += float(comp["thickness"]) * (nu / n_glass)
        n_prev = n_glass
    r_r = float(comps[-1]["radius_rear"])
    phi_r = (1.0 - n_prev) / r_r if (0.0 < abs(r_r) < 1e8) else 0.0
    nu -= y * phi_r
    power = -nu
    if abs(power) < 1e-8 or not math.isfinite(power):
        return None, None
    efl = 1.0 / power
    bfl = y / power
    if abs(efl) > 1e6 or abs(bfl) > 1e6:
        return None, None
    return round(efl, 2), round(bfl, 2)


def _normalize_drawing_language(language: Optional[str] = "zh") -> str:
    """Normalize drawing output language to 'zh' or 'en' matching the Agent conversation language."""
    raw = (language or "zh").strip().lower().replace("_", "-")
    if raw in ("zh", "zh-cn", "zh-hans", "zh-tw", "zh-hant", "cn", "chinese", "中文"):
        return "zh"
    if raw in ("en", "en-us", "en-gb", "us", "uk", "english", "英文", "英语"):
        return "en"
    raise ValueError(f"Unsupported drawing language {language!r}; expected 'zh' or 'en'.")


def _normalize_drawing_standard(drawing_standard: Optional[str] = "GB/T 13323") -> str:
    """Normalize optical drawing standard strictly to 'GB/T 13323' or 'ISO 10110' (no mixing)."""
    raw = re.sub(r"[\s_\-:]+", "", (drawing_standard or "GB/T 13323").strip().lower())
    if raw in ("gb/t13323", "gb/t133232009", "gbt13323", "gbt133232009", "gb", "gbt"):
        return "GB/T 13323"
    if raw in ("iso10110", "iso", "iso101102017"):
        return "ISO 10110"
    raise ValueError(f"Unsupported drawing_standard {drawing_standard!r}; expected 'GB/T 13323' or 'ISO 10110'.")


_DRAWING_I18N: Dict[str, Dict[str, Any]] = {
    "zh": {
        "date": "日期",
        "sign": "签字",
        "orig_no": "底图总号",
        "prev_no": "旧底图总号",
        "media_no": "介质编号",
        "others": "其余",
        "up_headers": ["标记", "处数", "分区", "更改文件号", "签名", "年/月/日"],
        "role_design": "设计",
        "drawn_by": "(签名)",
        "drawing_date": "(年月日)",
        "std": "标准化",
        "std_by": "(签名)",
        "std_date": "(年月日)",
        "checked": "审核",
        "mfg": "工艺",
        "approved": "批准",
        "mat_hdr": "光学材料",
        "mat_hdr_mech": "材料",
        "asm_cat_hdr": "系统类别",
        "asm_cat_val": "光学系统总装",
        "stage": "阶段标记",
        "weight": "重量",
        "scale": "比例",
        "sheet": "共    张    第    张",
        "company": "单位",
        "title_hdr": "图样名称",
        "default_code": "(图样代号)",
        "default_table_code": "(图样代号)(存储代号)",
        "elem_part_fallback": "光学零件",
        "asm_fallback": "光学系统总装图",
        "asm_suffix": "总装图",
        "gbt_homog": "光学均匀性",
        "gbt_stress": "应力双折射",
        "gbt_absorb": "光学吸收系数",
        "gbt_striae": "条纹度",
        "gbt_bubbles": "气泡度",
        "gbt_subhdr": "对零件的要求",
        "iso_subhdr": "ISO 10110 零件要求",
        "iso_stress": "0/ 应力双折射",
        "iso_bubbles": "1/ 气泡度",
        "iso_inhomog": "2/ 均匀性与条纹",
        "iso_absorb": "光学吸收系数",
        "iso_lambda": "检验波长 λ",
        "iso_form": "3/ 面形",
        "iso_rms": "3/ RMS",
        "iso_cent": "4/ 中心误差",
        "iso_imp": "5/ 表面瑕疵",
        "iso_rq": "Rq 粗糙度",
        "asm_sys_hdr": "系统主要参数",
        "asm_efl": "有效焦距 f'",
        "asm_totr": "总轨长 TOTR",
        "asm_bfl": "后截距 BFL",
        "asm_fnum": "数值孔径 / F/#",
        "asm_wave": "工作波段",
        "asm_wd": "物方工作距",
        "asm_fov": "视场 FOV",
        "bom_cols": ["序号", "名称", "材料", "数量"],
        "bom_singlet": "单透镜 L{idx}",
        "bom_doublet": "双胶合组 G{idx}",
        "bom_multiplet": "胶合组 G{idx}",
        "bom_barrel": "镜筒及隔圈",
        "air_medium": "空气 (n=1.000)",
    },
    "en": {
        "date": "Date",
        "sign": "Sign",
        "orig_no": "Orig. No.",
        "prev_no": "Prev. No.",
        "media_no": "Media No.",
        "others": "OTHERS",
        "up_headers": ["Rev", "Qty", "Zone", "ECN No.", "Sign", "Date"],
        "role_design": "Design",
        "drawn_by": "(Sign)",
        "drawing_date": "(Date)",
        "std": "Std.",
        "std_by": "(Sign)",
        "std_date": "(Date)",
        "checked": "Check",
        "mfg": "Process",
        "approved": "Appr.",
        "mat_hdr": "Material",
        "mat_hdr_mech": "Material",
        "asm_cat_hdr": "Assembly",
        "asm_cat_val": "Optical Assembly",
        "stage": "Stage",
        "weight": "Mass",
        "scale": "Scale",
        "sheet": "Sheet    of    ",
        "company": "Company",
        "title_hdr": "Title",
        "default_code": "(Drawing No.)",
        "default_table_code": "(Drawing No.)(File No.)",
        "elem_part_fallback": "Optical Element",
        "asm_fallback": "Optical System Assembly",
        "asm_suffix": "Assembly",
        "gbt_homog": "Homogeneity",
        "gbt_stress": "Stress Biref.",
        "gbt_absorb": "Absorption",
        "gbt_striae": "Striae",
        "gbt_bubbles": "Bubbles",
        "gbt_subhdr": "Element Specs",
        "iso_subhdr": "ISO 10110 Specs",
        "iso_stress": "0/ Stress Biref.",
        "iso_bubbles": "1/ Bubbles",
        "iso_inhomog": "2/ Inhomog.&Striae",
        "iso_absorb": "Absorption",
        "iso_lambda": "Test λ",
        "iso_form": "3/ Form",
        "iso_rms": "3/ RMS",
        "iso_cent": "4/ Centration",
        "iso_imp": "5/ Imperfections",
        "iso_rq": "Rq Roughness",
        "asm_sys_hdr": "System Specs",
        "asm_efl": "EFL f'",
        "asm_totr": "TOTR",
        "asm_bfl": "BFL",
        "asm_fnum": "NA / F/#",
        "asm_wave": "Waveband",
        "asm_wd": "Obj. WD",
        "asm_fov": "FOV",
        "bom_cols": ["No.", "Part Name", "Material", "Qty"],
        "bom_singlet": "Singlet L{idx}",
        "bom_doublet": "Doublet G{idx}",
        "bom_multiplet": "Cemented G{idx}",
        "bom_barrel": "Barrel & Spacers",
        "air_medium": "Air (n=1.000)",
    },
}


def _format_coating_note(sys, element: Dict[str, Any], spectral_range: str, language: str = "zh") -> str:
    """Format optical coating specification in the requested drawing language ('zh' or 'en')."""
    lang = _normalize_drawing_language(language)
    s_start = int(element["surface_start"])
    s_end = int(element["surface_end"])
    has_range = bool(spectral_range and "Not" not in spectral_range)
    spec_txt = spectral_range.replace(" ", "") if (has_range and lang == "zh") else (
        spectral_range if has_range else ("工作波段" if lang == "zh" else "design waveband")
    )
    outer_coatings: List[str] = []
    for s_idx in (s_start, s_end):
        try:
            c = str(sys.LDE.GetSurfaceAt(s_idx).Coating).strip()
            if c and c.upper() != "NONE":
                outer_coatings.append(c)
        except Exception:
            pass
    unique_c = list(dict.fromkeys(outer_coatings))
    if lang == "en":
        if not unique_c:
            return f"Clear apertures broadband AR coated, T >= 99% @ {spec_txt}"
        joined = "/".join(unique_c)
        if any(k in joined.upper() for k in ("HR", "REFL", "MIRROR")):
            return f"Clear apertures HR coated ({joined}) @ {spec_txt}"
        if any(c.upper().startswith("I.") for c in unique_c):
            return f"Clear apertures coated ({joined}) per design spec @ {spec_txt}"
        return f"Clear apertures AR coated ({joined}), T >= 99% @ {spec_txt}"

    if not unique_c:
        return f"通光面镀宽带增透膜，透过率≥99%@{spec_txt}"
    joined = "/".join(unique_c)
    if any(k in joined.upper() for k in ("HR", "REFL", "MIRROR")):
        return f"通光面镀高反膜（{joined}）@{spec_txt}"
    if any(c.upper().startswith("I.") for c in unique_c):
        return f"通光面镀膜（{joined}），透过率满足设计要求@{spec_txt}"
    return f"通光面镀增透膜（{joined}），透过率≥99%@{spec_txt}"


def _format_chinese_coating_note(sys, element: Dict[str, Any], spectral_range: str) -> str:
    """Backward-compatible wrapper returning the Chinese optical coating note."""
    return _format_coating_note(sys, element, spectral_range, language="zh")


def _ring_dimensions(clear_aperture: float, outer_diameter: float) -> Dict[str, float]:
    """Conservative aperture envelope, with 0.1 radial clearance and 0.5 wall.

    This only checks aperture/fit geometry, not the traced beam through a finite
    thickness ring. Never enlarge the OD beyond its mating lens/bore to force fit.
    """
    if not all(math.isfinite(v) and v > 0 for v in (clear_aperture, outer_diameter)):
        raise ValueError("Ring aperture and OD must be finite and positive.")
    inner = math.ceil((clear_aperture + 0.2) * 100.0 - 1e-9) / 100.0
    wall = (outer_diameter - inner) / 2.0
    if wall < 0.5:
        raise ValueError(f"No supported ring fits: aperture={clear_aperture:g}, OD={outer_diameter:g}, required ID={inner:g} mm and radial wall >= 0.5 mm.")
    return {"inner_diameter_mm": inner, "outer_diameter_mm": outer_diameter,
            "aperture_envelope_mm": clear_aperture, "radial_wall_mm": round(wall, 4)}


def _calculate_sag(radius: float, conic: float, y: float) -> float:
    """Calculate exact surface sag z(y)."""
    if radius == 0.0 or abs(radius) > 1e10:
        return 0.0
    c = 1.0 / radius
    arg = 1.0 - (1.0 + conic) * (c**2) * (y**2)
    if arg < 0:
        return math.copysign(abs(radius), radius)
    return (c * y**2) / (1.0 + math.sqrt(arg))


def _mpl_draw_roughness_symbol(ax: Any, tip: Tuple[float, float], value_text: str, scale: float = 1.0):
    """Draw GB/T 131 surface roughness V symbol on a matplotlib Axes in mm coordinates."""
    x0, y0 = tip
    h_tri = 2.8 * scale
    dx_tri = h_tri / math.sqrt(3.0)
    h_tail = 5.8 * scale
    dx_tail = h_tail / math.sqrt(3.0)
    ax.plot([x0 - dx_tri, x0, x0 + dx_tail], [y0 + h_tri, y0, y0 + h_tail], color="#000000", linewidth=0.85)
    ax.plot([x0 - dx_tri, x0 + dx_tri], [y0 + h_tri, y0 + h_tri], color="#000000", linewidth=0.85)
    if value_text:
        ax.text(x0 - 0.1 * scale, y0 + h_tri + 0.5 * scale, value_text, fontsize=6.5 * scale, ha="center", va="bottom")


def _mpl_draw_arrow_head(ax: Any, tip: Tuple[float, float], direction: Tuple[float, float], size: float = 2.1):
    """Draw solid black CAD arrowhead in matplotlib mm coordinates."""
    dx, dy = direction
    length = math.hypot(dx, dy)
    if length < 1e-6:
        return
    ux, uy = dx / length, dy / length
    px, py = -uy, ux
    w = size * 0.35
    p_base = (tip[0] - ux * size, tip[1] - uy * size)
    tri = patches.Polygon(
        [tip, (p_base[0] + px * w, p_base[1] + py * w), (p_base[0] - px * w, p_base[1] - py * w)],
        closed=True, facecolor="#000000", edgecolor="#000000", linewidth=0.3
    )
    ax.add_patch(tri)


def _mpl_draw_gbt13323_sheet_and_title(ax: Any, drawing_data: Dict[str, Any], is_assembly: bool = False):
    """
    Draw shared A4 (297x210mm) sheet border, left filing strip, centering marks,
    general roughness '其余/OTHERS ▽ 0.05', and 180mm title block with blank Company/单位 cell.
    """
    lang = _normalize_drawing_language(drawing_data.get("language", "zh"))
    tr = _DRAWING_I18N[lang]

    ax.add_patch(patches.Rectangle((0.0, 0.0), 297.0, 210.0, fill=False, edgecolor="#333333", linewidth=0.55))
    ax.add_patch(patches.Rectangle((25.0, 5.0), 267.0, 200.0, fill=False, edgecolor="#000000", linewidth=1.45))

    # Centering marks
    ax.plot([148.5, 148.5], [210.0, 201.5], color="#000000", linewidth=1.2)
    ax.plot([148.5, 148.5], [0.0, 8.5], color="#000000", linewidth=1.2)
    ax.plot([21.0, 28.5], [105.0, 105.0], color="#000000", linewidth=1.2)
    ax.plot([297.0, 288.5], [105.0, 105.0], color="#000000", linewidth=1.2)

    # Left filing margin strip (X: 0..21)
    y_bands = [0.0, 7.0, 18.0, 24.0, 35.0, 41.0, 52.0, 58.0]
    ax.add_patch(patches.Rectangle((0.0, 0.0), 21.0, 58.0, fill=False, edgecolor="#000000", linewidth=0.7))
    for yb in y_bands[1:-1]:
        ax.plot([0.0, 21.0], [yb, yb], color="#000000", linewidth=0.65)
    ax.plot([10.5, 10.5], [0.0, 7.0], color="#000000", linewidth=0.65)
    ax.text(5.25, 3.5, tr["date"], fontsize=7.2, ha="center", va="center")
    ax.text(15.75, 3.5, tr["sign"], fontsize=7.2, ha="center", va="center")
    for lbl, (ya, yb) in [(tr["orig_no"], (18.0, 24.0)), (tr["prev_no"], (35.0, 41.0)), (tr["media_no"], (52.0, 58.0))]:
        ax.text(10.5, 0.5 * (ya + yb), lbl, fontsize=7.0 if lang == "zh" else 6.4, ha="center", va="center")

    # Top-right general roughness
    ax.text(275.5, 193.5, tr["others"], fontsize=9.2 if lang == "zh" else 8.0, ha="right", va="center")
    _mpl_draw_roughness_symbol(ax, (279.5, 191.2), "0.05", scale=1.25)

    # 180mm GB/T 10609.1 Title block (X: 112..292, Y: 5..54)
    tb_x0, tb_x1, tb_y0, tb_y1 = 112.0, 292.0, 5.0, 54.0
    x_mid, x_right = 204.0, 242.0
    ax.add_patch(patches.Rectangle((tb_x0, tb_y0), tb_x1 - tb_x0, tb_y1 - tb_y0, fill=False, edgecolor="#000000", linewidth=0.9))
    ax.plot([x_mid, x_mid], [tb_y0, tb_y1], color="#000000", linewidth=0.8)
    ax.plot([x_right, x_right], [tb_y0, tb_y1], color="#000000", linewidth=0.8)

    for r in range(1, 7):
        y_l = tb_y0 + r * 7.0
        ax.plot([tb_x0, x_mid], [y_l, y_l], color="#000000", linewidth=0.65)
    for xv in [122.0, 132.0, 142.0, 168.0, 186.0]:
        ax.plot([xv, xv], [33.0, tb_y1], color="#000000", linewidth=0.65)
    up_cols = [112.0, 122.0, 132.0, 142.0, 168.0, 186.0, 204.0]
    for i, hdr in enumerate(drawing_data.get("up_headers", tr["up_headers"])):
        ax.text(0.5 * (up_cols[i] + up_cols[i + 1]), 36.5, hdr, fontsize=6.6 if lang == "en" else 7.0, ha="center", va="center")

    lo_cols = [112.0, 124.0, 140.0, 156.0, 170.0, 187.0, 204.0]
    for xv in lo_cols[1:-1]:
        ax.plot([xv, xv], [tb_y0, 33.0], color="#000000", linewidth=0.65)
    sign_row = [drawing_data.get("role_design", tr["role_design"]), drawing_data.get("drawn_by", tr["drawn_by"]),
                drawing_data.get("drawing_date", tr["drawing_date"]), drawing_data.get("role_std", tr["std"]),
                drawing_data.get("std_by", tr["std_by"]), drawing_data.get("std_date", tr["std_date"])]
    for i, txt in enumerate(sign_row):
        if txt:
            ax.text(0.5 * (lo_cols[i] + lo_cols[i + 1]), 29.5, txt, fontsize=6.4 if lang == "en" else 7.0, ha="center", va="center")
    ax.text(0.5 * (lo_cols[0] + lo_cols[1]), 15.5, tr["checked"], fontsize=6.6 if lang == "en" else 7.0, ha="center", va="center")
    ax.text(0.5 * (lo_cols[0] + lo_cols[1]), 8.5, tr["mfg"], fontsize=6.2 if lang == "en" else 7.0, ha="center", va="center")
    ax.text(0.5 * (lo_cols[3] + lo_cols[4]), 8.5, tr["approved"], fontsize=6.4 if lang == "en" else 7.0, ha="center", va="center")

    # Middle block (X: 204..242)
    for yl in (12.0, 19.0, 26.0):
        ax.plot([x_mid, x_right], [yl, yl], color="#000000", linewidth=0.65)
    ax.text(223.0, 47.0, tr["asm_cat_hdr"] if is_assembly else tr["mat_hdr"], fontsize=8.0, ha="center", va="center")
    if is_assembly:
        ax.text(223.0, 36.0, drawing_data.get("assembly_category", tr["asm_cat_val"]), fontsize=7.6 if lang == "en" else 8.0, ha="center", va="center")
    else:
        raw_m = drawing_data.get("title_materials")
        mats = [m.strip() for m in re.split(r"[/\n,]+", str(drawing_data.get("material", "H-K9L"))) if m.strip()] if raw_m is None else list(raw_m)
        if len(mats) == 1:
            ax.text(223.0, 36.0, mats[0], fontsize=8.0, ha="center", va="center")
        else:
            for i, ml in enumerate(mats[:4]):
                ax.text(223.0, 40.0 - i * 4.8, str(ml), fontsize=7.4, ha="center", va="center")

    for xv in (222.0, 232.0):
        ax.plot([xv, xv], [12.0, 26.0], color="#000000", linewidth=0.65)
    for xv in (210.0, 216.0):
        ax.plot([xv, xv], [12.0, 19.0], color="#000000", linewidth=0.65)
    ax.text(213.0, 22.5, tr["stage"], fontsize=6.6, ha="center", va="center")
    ax.text(227.0, 22.5, tr["weight"], fontsize=6.6, ha="center", va="center")
    ax.text(237.0, 22.5, tr["scale"], fontsize=6.6, ha="center", va="center")
    sc_val = str(drawing_data.get("title_scale_str", "") or "").strip()
    if sc_val:
        ax.text(237.0, 15.5, sc_val, fontsize=6.5, ha="center", va="center")
    ax.text(223.0, 8.5, drawing_data.get("sheet_str", tr["sheet"]), fontsize=6.8, ha="center", va="center")

    # Right block (X: 242..292): company header strictly empty content
    ax.plot([x_right, tb_x1], [20.0, 20.0], color="#000000", linewidth=0.65)
    ax.plot([x_right, tb_x1], [37.0, 37.0], color="#000000", linewidth=0.65)
    ax.text(267.0, 49.5, tr["company"], fontsize=8.0, ha="center", va="center")
    ax.text(267.0, 33.8, tr["title_hdr"], fontsize=7.6, ha="center", va="center")

    od = float(drawing_data.get("od", 25.4))
    if drawing_data.get("title_name"):
        name_txt = str(drawing_data["title_name"])
    elif is_assembly:
        raw_name = str(drawing_data.get("drawing_name", tr["asm_fallback"]) or tr["asm_fallback"]).strip()
        name_txt = raw_name if (tr["asm_suffix"] in raw_name or "总装" in raw_name) else f"{raw_name} {tr['asm_suffix']}".strip()
    else:
        name_txt = str(drawing_data.get("drawing_name", f"\u03a6{od:.1f} {tr['elem_part_fallback']}")).replace("\n", " ")
    ax.text(267.0, 25.5, name_txt, fontsize=9.4 if len(name_txt) <= 14 else 7.2, ha="center", va="center")

    dwg_code = str(drawing_data.get("title_code", drawing_data.get("drawing_code", tr["default_code"])) or tr["default_code"])
    if dwg_code in ("OPT-00", "OPT-ASM"):
        dwg_code = tr["default_code"]
    ax.text(267.0, 12.5, dwg_code, fontsize=8.2, ha="center", va="center")


def _mpl_draw_glass_hatch(ax: Any, poly_pts: List[Tuple[float, float]], angle_deg: float, axis_y: float, keepout_pt: Optional[Tuple[float, float]] = None):
    """Draw sparse GB/T 13323 double-stroke hatching inside lens polygon on matplotlib Axes."""
    ys = [p[1] for p in poly_pts]
    half_span = 0.5 * (max(ys) - min(ys))
    if half_span < 2.0:
        return
    rad = math.radians(angle_deg)
    dx, dy = math.cos(rad), math.sin(rad)
    nx, ny = -dy, dx
    for frac in (-0.72, -0.25, 0.25, 0.72):
        y_probe = axis_y + frac * half_span
        spans = _clip_line_to_polygon((0.0, y_probe), (1.0, 0.0), poly_pts)
        if not spans:
            continue
        t0, t1 = max(spans, key=lambda iv: iv[1] - iv[0])
        if t1 - t0 < 1.2:
            continue
        cx, cy = 0.5 * (t0 + t1), y_probe
        if keepout_pt is not None and math.hypot(cx - keepout_pt[0], cy - keepout_pt[1]) < 3.5:
            continue
        for shift in (-0.4, 0.4):
            base = (cx + nx * shift, cy + ny * shift)
            for ct0, ct1 in _clip_line_to_polygon(base, (dx, dy), poly_pts):
                if ct0 <= 0.0 <= ct1 and (ct1 - ct0) >= 1.0:
                    hd = min(1.85, 0.34 * (ct1 - ct0))
                    ax.plot([base[0] - hd * dx, base[0] + hd * dx], [base[1] - hd * dy, base[1] + hd * dy], color="#222222", linewidth=0.55)
                    break


def _render_gbt13323_element_drawing(
    drawing_data: Dict[str, Any],
    output_png: str,
):
    """
    Matplotlib fallback renderer matching the element drawing layout in either
    'GB/T 13323' or 'ISO 10110' and in the user's language ('zh' or 'en').
    """
    lang = _normalize_drawing_language(drawing_data.get("language", "zh"))
    std = _normalize_drawing_standard(drawing_data.get("drawing_standard", "GB/T 13323"))
    tr = _DRAWING_I18N[lang]

    fig = plt.figure(figsize=(16.0, 11.31), dpi=240, facecolor="white")
    ax = fig.add_axes([0.0, 0.0, 1.0, 1.0])
    ax.set_xlim(-1.5, 298.5)
    ax.set_ylim(-1.5, 211.5)
    ax.set_aspect("equal")
    ax.axis("off")

    _mpl_draw_gbt13323_sheet_and_title(ax, drawing_data, is_assembly=False)

    # Top-left 17-row Optical Requirements Table (X: 25..94, Y: 205 down)
    x0, col1_w, col2_w = 25.0, 43.0, 26.0
    tbl_w = col1_w + col2_w
    row_hs = [7.5] + [5.4] * 7 + [5.5] + [5.4] * 8
    y_edges = [205.0]
    for rh in row_hs:
        y_edges.append(y_edges[-1] - rh)
    ax.add_patch(patches.Rectangle((x0, y_edges[-1]), tbl_w, 205.0 - y_edges[-1], fill=False, edgecolor="#000000", linewidth=0.75))
    for ye in y_edges[1:-1]:
        ax.plot([x0, x0 + tbl_w], [ye, ye], color="#000000", linewidth=0.6)
    ax.plot([x0 + col1_w, x0 + col1_w], [y_edges[8], y_edges[1]], color="#000000", linewidth=0.6)
    ax.plot([x0 + col1_w, x0 + col1_w], [y_edges[-1], y_edges[9]], color="#000000", linewidth=0.6)

    ax.text(x0 + 0.5 * tbl_w, 0.5 * (y_edges[0] + y_edges[1]), str(drawing_data.get("table_header_code", tr["default_table_code"])),
            fontsize=7.6, ha="center", va="center", rotation=180)
    efl_v = str(drawing_data.get("efl_str", "") or "").strip()
    bfl_v = str(drawing_data.get("bfl_str", "") or "").strip()
    d0_v = drawing_data.get("d0_str") or (f"{float(drawing_data.get('ca', 0.0)):g}mm" if float(drawing_data.get("ca", 0.0)) > 0 else "")
    if std == "ISO 10110":
        mat_rows = [
            (r"$\Delta n_d$", drawing_data.get("iso_dnd", "±0.0005")),
            (r"$\Delta \nu_d$", drawing_data.get("iso_dvd", "±0.5%")),
            (tr["iso_stress"], drawing_data.get("iso_0_val", "5 nm/cm")),
            (tr["iso_bubbles"], drawing_data.get("iso_1_val", "3×0.16")),
            (tr["iso_inhomog"], drawing_data.get("iso_2_val", "1; 2")),
            (tr["iso_absorb"], drawing_data.get("absorption", "")),
            (tr["iso_lambda"], drawing_data.get("iso_lambda_str", "632.8 nm")),
        ]
        sub_hdr = tr["iso_subhdr"]
        part_rows = [
            (tr["iso_form"], drawing_data.get("iso_3_val", "3(1/0.5)")),
            (tr["iso_rms"], drawing_data.get("iso_3_rms", "≤ 0.05 μm")),
            (tr["iso_cent"], drawing_data.get("iso_4_val", "1'")),
            (tr["iso_imp"], drawing_data.get("iso_5_val", "3×0.16; L1×0.01")),
            (tr["iso_rq"], drawing_data.get("iso_rq", "1.0 nm")),
            ("f", f"{efl_v}mm" if efl_v not in ("", "-") and not efl_v.endswith("mm") else efl_v),
            (r"$S_f$", f"{bfl_v}mm" if bfl_v not in ("", "-") and not bfl_v.endswith("mm") else bfl_v),
            (r"$D_0$", str(d0_v)),
        ]
    else:
        mat_rows = [
            (r"$\Delta n_d$", drawing_data.get("delta_nd", "2C")),
            (r"$\Delta(n_F-n_C)$", drawing_data.get("delta_nf_nc", "2C")),
            (tr["gbt_homog"], drawing_data.get("homogeneity", "")),
            (tr["gbt_stress"], drawing_data.get("stress_biref", "")),
            (tr["gbt_absorb"], drawing_data.get("absorption", "")),
            (tr["gbt_striae"], drawing_data.get("striae", "")),
            (tr["gbt_bubbles"], drawing_data.get("bubbles", "")),
        ]
        sub_hdr = tr["gbt_subhdr"]
        part_rows = [
            ("N", drawing_data.get("N", "3")),
            (r"$\Delta N$", drawing_data.get("delta_N", "0.3")),
            (r"$\Delta R$", drawing_data.get("delta_R", "A")),
            ("B", drawing_data.get("B", "IV")),
            (r"$\chi$", drawing_data.get("wedge_chi", "3'")),
            ("f", f"{efl_v}mm" if efl_v not in ("", "-") and not efl_v.endswith("mm") else efl_v),
            (r"$S_f$", f"{bfl_v}mm" if bfl_v not in ("", "-") and not bfl_v.endswith("mm") else bfl_v),
            (r"$D_0$", str(d0_v)),
        ]

    for idx, (lbl, val) in enumerate(mat_rows):
        ym = 0.5 * (y_edges[1 + idx] + y_edges[2 + idx])
        ax.text(x0 + 0.5 * col1_w, ym, lbl, fontsize=7.2 if lang == "en" else 7.5, ha="center", va="center")
        if val:
            ax.text(x0 + col1_w + 0.5 * col2_w, ym, str(val), fontsize=7.2, ha="center", va="center")

    ax.text(x0 + 0.5 * tbl_w, 0.5 * (y_edges[8] + y_edges[9]), sub_hdr, fontsize=7.6, ha="center", va="center")
    for idx, (lbl, val) in enumerate(part_rows):
        ym = 0.5 * (y_edges[9 + idx] + y_edges[10 + idx])
        ax.text(x0 + 0.5 * col1_w, ym, lbl, fontsize=7.2 if lang == "en" else 7.5, ha="center", va="center")
        if val:
            ax.text(x0 + col1_w + 0.5 * col2_w, ym, str(val), fontsize=7.0, ha="center", va="center")

    # Technical Notes (bottom-left)
    default_notes = (
        [
            "1. Use specified high-homogeneity optical glass;",
            "2. Unspecified chamfers 0.3x45 deg, no edge chips;",
            f"3. Reference wavelength: {drawing_data.get('design_wavelengths', '532 nm')}.",
        ]
        if lang == "en"
        else [
            "1、材料采用指定牌号优质光学玻璃；",
            "2、所有倒角 0.3×45°，棱边不得崩边；",
            f"3、设计波长：{drawing_data.get('design_wavelengths', '532nm')}。",
        ]
    )
    notes = drawing_data.get("custom_notes") or drawing_data.get("technical_notes") or default_notes
    cur_ny = 95.0
    for n in notes:
        for wl in _wrap_cad_note_line(n, max_units=27.0):
            ax.text(28.5, cur_ny, wl, fontsize=7.6, ha="left", va="top")
            cur_ny -= 4.4
        cur_ny -= 1.2

    # Lens Geometry & Dimensions
    elements = drawing_data.get("elements") or [{"index": 1, "r1": 50.0, "r2": -50.0, "t": 5.0, "k1": 0, "k2": 0, "material": "H-K9L"}]
    od = float(drawing_data.get("od", 25.4))
    od_tol = drawing_data.get("od_tolerance", "-0.05")
    half_od = od / 2.0
    total_axial = sum(float(e.get("t", 5.0)) + float(e.get("air_after", 0.0)) for e in elements)

    axis_y = float(drawing_data.get("axis_y", 132.0))
    scale = float(drawing_data.get("scale_override") or _pick_standard_scale(total_axial, od))
    x_origin = float(drawing_data.get("lens_center_x", 182.0)) - 0.5 * total_axial * scale
    ax.plot([max(100.0, x_origin - 28.0), min(286.0, x_origin + total_axial * scale + 38.0)], [axis_y, axis_y],
            color="#c62828", linestyle="-.", linewidth=0.75)

    cur_z = x_origin
    slices_m = []
    for idx, elem in enumerate(elements):
        r1 = float(elem.get("r1", 0.0))
        r2 = float(elem.get("r2", 0.0))
        r1d = float(elem.get("r1_draw", r1))
        r2d = float(elem.get("r2_draw", r2))
        ct = float(elem.get("t", 5.0))
        air_after = float(elem.get("air_after", 0.0))
        prev_air = (idx == 0) or (float(elements[idx - 1].get("air_after", 0.0)) > 1e-4)
        next_air = (idx == len(elements) - 1) or (air_after > 1e-4)

        poly, f_pts, r_pts, z_fn, z_rn = _build_lens_slice_polygon(
            cur_z, cur_z + ct * scale, r1d, r2d, float(elem.get("k1", 0.0)), float(elem.get("k2", 0.0)),
            half_od, scale, axis_y, chamfer_front=0.3 if prev_air else 0.0, chamfer_rear=0.3 if next_air else 0.0,
            polish_half_front=(float(elem["polish_dia_front"]) / 2.0 if elem.get("polish_dia_front") else None),
            polish_half_rear=(float(elem["polish_dia_rear"]) / 2.0 if elem.get("polish_dia_rear") else None),
        )
        ax.add_patch(patches.Polygon(poly, closed=True, facecolor="none", edgecolor="#000000", linewidth=1.1))
        xm = 0.5 * (cur_z + _calculate_sag(r1d, 0.0, 0.55 * half_od) * scale + cur_z + ct * scale + _calculate_sag(r2d, 0.0, 0.55 * half_od) * scale)
        ym = axis_y + 0.55 * half_od * scale
        _mpl_draw_glass_hatch(ax, poly, float(elem.get("hatch_angle", 45.0 if idx % 2 == 0 else 135.0)), axis_y, (xm, ym) if len(elements) > 1 else None)
        if len(elements) > 1:
            ax.text(xm, ym, str(elem.get("index", idx + 1)), fontsize=8.0, ha="center", va="center")

        y_d = axis_y - half_od * scale - (7.5 + (idx % 3) * 6.0)
        ax.plot([cur_z, cur_z], [axis_y, y_d - 2.0], color="#333333", linewidth=0.55)
        ax.plot([cur_z + ct * scale, cur_z + ct * scale], [axis_y, y_d - 2.0], color="#333333", linewidth=0.55)
        ax.plot([cur_z, cur_z + ct * scale], [y_d, y_d], color="#333333", linewidth=0.6)
        _mpl_draw_arrow_head(ax, (cur_z, y_d), (1.0, 0.0), 1.8)
        _mpl_draw_arrow_head(ax, (cur_z + ct * scale, y_d), (-1.0, 0.0), 1.8)
        ax.text(0.5 * (2 * cur_z + ct * scale), y_d + 1.0, f"{ct:g}{elem.get('t_tolerance', '±0.02')}", fontsize=7.0, ha="center", va="bottom")

        slices_m.append((cur_z, cur_z + ct * scale, f_pts, r_pts, r1, r2, z_fn, z_rn))
        cur_z += (ct + air_after) * scale

    _mpl_draw_roughness_symbol(ax, (0.5 * (slices_m[0][6] + slices_m[-1][7]), axis_y + half_od * scale), "1.6", 0.95)
    for si, (zf, zr, fp, rp, r1, r2, zfn, zrn) in enumerate(slices_m):
        pf = fp[int(len(fp) * 0.72)]
        ax.annotate(_format_gbt_radius(r1), xy=pf, xytext=(pf[0] - 18.0, pf[1] + 8.0),
                    arrowprops=dict(arrowstyle="->", color="black", lw=0.7), fontsize=7.2, ha="right")
        if si == len(slices_m) - 1:
            pr = rp[int(len(rp) * 0.28)]
            ax.annotate(_format_gbt_radius(r2), xy=pr, xytext=(pr[0] + 18.0, pr[1] - 8.0),
                        arrowprops=dict(arrowstyle="->", color="black", lw=0.7), fontsize=7.2, ha="left")

    x_od = max(s[7] for s in slices_m) + 14.0
    ax.plot([slices_m[-1][7], x_od + 2.0], [axis_y + half_od * scale, axis_y + half_od * scale], color="#333333", linewidth=0.55)
    ax.plot([slices_m[-1][7], x_od + 2.0], [axis_y - half_od * scale, axis_y - half_od * scale], color="#333333", linewidth=0.55)
    ax.plot([x_od, x_od], [axis_y - half_od * scale, axis_y + half_od * scale], color="#333333", linewidth=0.6)
    _mpl_draw_arrow_head(ax, (x_od, axis_y - half_od * scale), (0.0, -1.0), 2.0)
    _mpl_draw_arrow_head(ax, (x_od, axis_y + half_od * scale), (0.0, 1.0), 2.0)
    ax.text(x_od - 1.5, axis_y, f"{od:g}{od_tol}", fontsize=7.5, ha="right", va="center", rotation=90)

    fig.savefig(output_png, bbox_inches="tight", pad_inches=0.04, dpi=240)
    plt.close(fig)


def _render_gbt13323_assembly_drawing(
    drawing_data: Dict[str, Any],
    output_png: str,
):
    """Matplotlib fallback renderer for optical system assembly drawing ('zh' or 'en')."""
    lang = _normalize_drawing_language(drawing_data.get("language", "zh"))
    tr = _DRAWING_I18N[lang]

    fig = plt.figure(figsize=(16.0, 11.31), dpi=240, facecolor="white")
    ax = fig.add_axes([0.0, 0.0, 1.0, 1.0])
    ax.set_xlim(-1.5, 298.5)
    ax.set_ylim(-1.5, 211.5)
    ax.set_aspect("equal")
    ax.axis("off")

    _mpl_draw_gbt13323_sheet_and_title(ax, drawing_data, is_assembly=True)

    assembly_elements = drawing_data.get("assembly_elements", [])
    x0, tbl_w = 25.0, 69.0
    x_mid = x0 + 36.0
    sys_rows = [
        (tr["asm_wave"], drawing_data.get("spectral_range", "-")),
        (tr["asm_efl"], f"{drawing_data.get('efl_str', '-')}mm"),
        (tr["asm_totr"], f"{drawing_data.get('totr_str', '-')}mm"),
        (tr["asm_bfl"], f"{drawing_data.get('bfl_str', '-')}mm"),
        (tr["asm_wd"], "\u221e" if drawing_data.get("object_at_infinity") else drawing_data.get("wd_str", "-")),
        (tr["asm_fov"], drawing_data.get("fov_str", "-")),
    ]
    h_hdr, h_row = 8.5, 5.6
    y_bot = 205.0 - h_hdr - 6.0 - len(sys_rows) * h_row
    ax.add_patch(patches.Rectangle((x0, y_bot), tbl_w, 205.0 - y_bot, fill=False, edgecolor="#000000", linewidth=0.75))
    ax.plot([x0, x0 + tbl_w], [205.0 - h_hdr, 205.0 - h_hdr], color="#000000", linewidth=0.6)
    ax.text(x0 + 0.5 * tbl_w, 205.0 - 0.5 * h_hdr, str(drawing_data.get("table_header_code", tr["default_table_code"])),
            fontsize=7.6, ha="center", va="center", rotation=180)
    y_sub = 205.0 - h_hdr - 6.0
    ax.plot([x0, x0 + tbl_w], [y_sub, y_sub], color="#000000", linewidth=0.6)
    ax.text(x0 + 0.5 * tbl_w, 0.5 * (205.0 - h_hdr + y_sub), tr["asm_sys_hdr"], fontsize=7.6, ha="center", va="center")
    ax.plot([x_mid, x_mid], [y_bot, y_sub], color="#000000", linewidth=0.6)
    for i, (lbl, val) in enumerate(sys_rows):
        yr = y_sub - (i + 1) * h_row
        if i < len(sys_rows) - 1:
            ax.plot([x0, x0 + tbl_w], [yr, yr], color="#000000", linewidth=0.6)
        ax.text(0.5 * (x0 + x_mid), yr + 0.5 * h_row, lbl, fontsize=7.0, ha="center", va="center")
        ax.text(0.5 * (x_mid + x0 + tbl_w), yr + 0.5 * h_row, str(val), fontsize=7.0, ha="center", va="center")

    default_asm_notes = (
        [
            f"1. Waveband: {drawing_data.get('design_wavelengths', 'Not specified')};",
            f"2. TOTR = {drawing_data.get('totr_str', '-')}, lens stack = {drawing_data.get('stack_str', '-')};",
            "3. Optical element concentricity <= 0.005 mm; spacer parallelism <= 0.003 mm.",
        ]
        if lang == "en"
        else [
            f"1、工作波段：{drawing_data.get('design_wavelengths', '未指定')}；",
            f"2、总轨长 TOTR={drawing_data.get('totr_str', '-')}，镜组叠层={drawing_data.get('stack_str', '-')}；",
            "3、各透镜同轴度 ≤ 0.005，隔圈平行度 ≤ 0.003。",
        ]
    )
    notes = drawing_data.get("custom_notes") or drawing_data.get("technical_notes") or default_asm_notes
    cur_ny = 92.0
    for n in notes:
        for wl in _wrap_cad_note_line(n, max_units=27.0):
            ax.text(28.5, cur_ny, wl, fontsize=7.5, ha="left", va="top")
            cur_ny -= 4.4
        cur_ny -= 1.0

    if assembly_elements:
        max_od = max(float(e.get("od", 20.0)) for e in assembly_elements)
        total_axial = sum(float(e.get("ct", 5.0)) + float(e.get("air_after", 0.0)) for e in assembly_elements)
        axis_y = 132.0
        scale = _pick_standard_scale(total_axial, max_od, max_w=145.0, max_h=82.0)
        x_origin = 188.0 - 0.5 * total_axial * scale
        ax.plot([max(100.0, x_origin - 15.0), min(286.0, x_origin + total_axial * scale + 20.0)],
                [axis_y, axis_y], color="#c62828", linestyle="-.", linewidth=0.75)

        cur_z = x_origin
        comp_num = 1
        for elem_i, elem in enumerate(assembly_elements):
            half_od = float(elem.get("od", max_od)) / 2.0
            comps = elem.get("components", [])
            comp_z = cur_z
            for c_idx, comp in enumerate(comps):
                ct = float(comp.get("ct", 5.0))
                poly, _, _, _, _ = _build_lens_slice_polygon(
                    comp_z, comp_z + ct * scale, float(comp["r1"]), float(comp["r2"]),
                    float(comp.get("k1", 0.0)), float(comp.get("k2", 0.0)), half_od, scale, axis_y,
                    chamfer_front=0.25 if c_idx == 0 else 0.0, chamfer_rear=0.25 if c_idx == len(comps) - 1 else 0.0, n_pts=30,
                    polish_half_front=(float(comp["polish_dia_front"]) / 2.0 if comp.get("polish_dia_front") else None),
                    polish_half_rear=(float(comp["polish_dia_rear"]) / 2.0 if comp.get("polish_dia_rear") else None),
                )
                ax.add_patch(patches.Polygon(poly, closed=True, facecolor="none", edgecolor="#000000", linewidth=1.0))
                _mpl_draw_glass_hatch(ax, poly, 45.0 if comp_num % 2 == 1 else 135.0, axis_y)
                comp_num += 1
                comp_z += ct * scale
            cur_z = comp_z + float(elem.get("air_after", 0.0)) * scale

    fig.savefig(output_png, bbox_inches="tight", pad_inches=0.04, dpi=240)
    plt.close(fig)


def _write_gbt13323_element_markdown(dwg_data: Dict[str, Any], filepath: str):
    """Write pure GB/T 13323-2009 element manufacturing specification sheet in 'zh' or 'en'."""
    lang = _normalize_drawing_language(dwg_data.get("language", "zh"))
    elements = dwg_data.get("elements", [])
    notes = dwg_data.get("technical_notes", [])
    notes_txt = "\n".join(f"- {n}" for n in notes)

    if lang == "en":
        elems_table = "\n".join(
            f"| Lens {e['index']} | `{e['material']}` | `R1 = {e['r1']:.4f}` | `R2 = {e['r2']:.4f}` | `{e['t']:.4f}` ({e['t_tolerance']}) |"
            for e in elements
        )
        md = f"""# GB/T 13323-2009 Optical Element Specification
## Drawing Title: {dwg_data['drawing_name']} ({dwg_data['drawing_code']})

- **Standard**: GB/T 13323-2009 Optical Drawings, GB/T 903-2019 Colorless Optical Glass, GB/T 2831-2009, GB/T 1185-2006
- **Glass Material**: `{dwg_data['material']}`
- **Outer Diameter (OD)**: `Ø {dwg_data['od']:.2f} {dwg_data['od_tolerance']}`
- **Clear Aperture (CA)**: `Ø {dwg_data['ca']:.2f}`
- **Scale**: `{dwg_data['drawing_scale']}`
- **Design Wavelengths**: `{dwg_data.get('design_wavelengths', '-')}`
- **Coating**: `{dwg_data.get('coating', 'Not specified')}`

---

### 1. Optical Material & Element Tolerances (GB/T 13323 Schema)

| Symbol | Parameter | Tolerance / Value | Reference |
| :--- | :--- | :--- | :--- |
| **Δnd** | Refractive Index Deviation | `{dwg_data.get('delta_nd', '2C')}` | GB/T 903-2019 |
| **Δ(nF - nC)** | Mean Dispersion Deviation | `{dwg_data.get('delta_nf_nc', '2C')}` | GB/T 903-2019 |
| **Homogeneity** | Optical Homogeneity Grade | Grade `{dwg_data.get('homogeneity', '2')}` | GB/T 903-2019 |
| **Stress Biref.** | Optical Path Difference | Grade `{dwg_data.get('stress_biref', '1')}` | GB/T 903-2019 |
| **Striae** | Striae Grade | Grade `{dwg_data.get('striae', '1')}` | GB/T 903-2019 |
| **Bubbles** | Bubble & Inclusion Grade | Grade `{dwg_data.get('bubbles', '1')}` | GB/T 903-2019 |
| **N** | Newton Rings (Power) | `{dwg_data.get('N', '3')}` | GB/T 2831-2009 |
| **ΔN** | Irregularity Fringes | `{dwg_data.get('delta_N', '0.3')}` | GB/T 2831-2009 |
| **ΔR** | Test Plate Radius Fit | `{dwg_data.get('delta_R', 'A')}` | GB/T 2831-2009 |
| **B** | Surface Imperfection Grade | Grade `{dwg_data.get('B', 'IV')}` | GB/T 1185-2006 |
| **χ** | Centering Deviation Angle | `{dwg_data.get('wedge_chi', "1'")}` | GB/T 13323-2009 |
| **D0** | Effective Aperture | `Ø {dwg_data.get('ca_str', '-')}` | GB/T 13323-2009 |

---

### 2. Element Geometry

| Element | Glass | Front R1 (mm) | Rear R2 (mm) | Center Thickness CT (mm) |
| :--- | :--- | :--- | :--- | :--- |
{elems_table}

---

### 3. Technical Notes
{notes_txt}
"""
    else:
        elems_table = "\n".join(
            f"| 透镜 {e['index']} | `{e['material']}` | `R1 = {e['r1']:.4f}` | `R2 = {e['r2']:.4f}` | `{e['t']:.4f}` ({e['t_tolerance']}) |"
            for e in elements
        )
        md = f"""# GB/T 13323-2009 光学制图零件规范书
## 图样名称: {dwg_data['drawing_name']} ({dwg_data['drawing_code']})

- **标准规范**: GB/T 13323-2009《光学制图》、GB/T 903-2019《无色光学玻璃》、GB/T 2831-2009、GB/T 1185-2006
- **光学材料**: `{dwg_data['material']}`
- **机械外径 (OD)**: `Ø {dwg_data['od']:.2f} {dwg_data['od_tolerance']}`
- **有效通光孔径 (CA)**: `Ø {dwg_data['ca']:.2f}`
- **图纸比例**: `{dwg_data['drawing_scale']}`
- **设计波长**: `{dwg_data.get('design_wavelengths', '-')}`
- **镀膜**: `{dwg_data.get('coating', 'Not specified')}`

---

### 一、光学特性与对零件的要求表 (GB/T 13323 栏目)

| 项目代号 | 检验指标名称 | 设计公差等级 / 规定值 | 标准依据 |
| :--- | :--- | :--- | :--- |
| **Δnd** | 折射率允差 | `{dwg_data.get('delta_nd', '2C')}` | GB/T 903-2019 |
| **Δ(nF - nC)** | 色散系数允差 | `{dwg_data.get('delta_nf_nc', '2C')}` | GB/T 903-2019 |
| **光学均匀性** | 均匀性级别 | `{dwg_data.get('homogeneity', '2')}` 级 | GB/T 903-2019 |
| **应力双折射** | 光程差 | `{dwg_data.get('stress_biref', '1')}` 级 | GB/T 903-2019 |
| **条纹度** | 无条纹级别 | `{dwg_data.get('striae', '1')}` 级 | GB/T 903-2019 |
| **气泡度** | 气泡度类别 | `{dwg_data.get('bubbles', '1')}` 级 | GB/T 903-2019 |
| **N** | 光圈数 (球面度偏差) | `{dwg_data.get('N', '3')}` | GB/T 2831-2009 |
| **ΔN** | 局部光圈 (散光度) | `{dwg_data.get('delta_N', '0.3')}` | GB/T 2831-2009 |
| **ΔR** | 样板拟合允差 | `{dwg_data.get('delta_R', 'A')}` | GB/T 2831-2009 |
| **B** | 表面疵病级数 | `{dwg_data.get('B', 'IV')}` 级 | GB/T 1185-2006 |
| **χ** | 偏角差 (定心偏心) | `{dwg_data.get('wedge_chi', "1'")}` | GB/T 13323-2009 |
| **D0** | 有效孔径 | `Ø {dwg_data.get('ca_str', '-')}` | GB/T 13323-2009 |

---

### 二、元件几何构成参数

| 元件分片 | 材料牌号 | 前表面曲率 R1 | 后表面曲率 R2 | 中心厚度 CT |
| :--- | :--- | :--- | :--- | :--- |
{elems_table}

---

### 三、技术要求 (Technical Notes)
{notes_txt}
"""
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(md)


def _write_assembly_markdown_drawing(dwg_data: Dict[str, Any], filepath: str):
    """Write standardized optical system assembly specification sheet matching standard & language."""
    lang = _normalize_drawing_language(dwg_data.get("language", "zh"))
    std = _normalize_drawing_standard(dwg_data.get("drawing_standard", "GB/T 13323"))
    assembly_elements = dwg_data.get("assembly_elements", [])
    notes = dwg_data.get("custom_notes") or dwg_data.get("technical_notes", [])
    notes_txt = "\n".join(f"- {n}" for n in notes)

    std_hdr = (
        ("ISO 10110 光学系统总装规范书" if lang == "zh" else "ISO 10110 Optical System Assembly Specification")
        if std == "ISO 10110"
        else ("GB/T 13323-2009 光学系统总装配合图规范书" if lang == "zh" else "GB/T 13323-2009 Optical System Assembly Specification")
    )

    if lang == "en":
        elems_table = "\n".join(
            f"| Element {e['elem_index']} | {len(e['components'])}-element | `Ø {e['od']:.2f}` | `{e['ct']:.4f}` | `({e['air_after']:.4f})` |"
            for e in assembly_elements
        )
        md = f"""# {std_hdr}
## Title: {dwg_data['drawing_name']} ({dwg_data['drawing_code']})

- **Standard**: {std}
- **Effective Focal Length (EFL)**: `{dwg_data.get('efl_str', '-')}` mm
- **Numerical Aperture / F/#**: `{dwg_data.get('f_num_str', '-')}`
- **Spectral Band**: `{dwg_data.get('spectral_range', '-')}`
- **Design Wavelengths**: `{dwg_data.get('design_wavelengths', '-')}`
- **Object Working Distance**: `{dwg_data.get('wd_str', '-')}` mm
- **Total Track Length TOTR**: `{dwg_data.get('totr_str', '-')}` mm
- **Lens Stack Length**: `{dwg_data.get('stack_str', '-')}` mm
- **Rear Working Distance BFL**: `{dwg_data.get('rear_gap_str', '-')}` mm
- **Distance Basis**: `{dwg_data.get('distance_basis', '-')}`

---

### 1. System Tolerances & Alignment

| Metric | Specification |
| :--- | :--- |
| **Coaxiality / Concentricity** | `{dwg_data.get('concentricity', '< 0.005')}` mm |
| **Barrel Fit (ISO 286)** | `{dwg_data.get('barrel_fit', 'H7/g6')}` |
| **Axial Color** | `{dwg_data.get('axial_color', '-')}` |
| **Exit Pupil** | `{dwg_data.get('pupil_str', '-')}` |

---

### 2. Lens Group Mechanical Summary

| Group | Configuration | Outer Dia. OD | Glass Thickness CT | Air Gap After |
| :--- | :--- | :--- | :--- | :--- |
{elems_table}

---

### 3. Assembly Notes
{notes_txt}
"""
    else:
        elems_table = "\n".join(
            f"| 元件 {e['elem_index']} | {len(e['components'])} 片组 | `Ø {e['od']:.2f}` | `{e['ct']:.4f}` | `({e['air_after']:.4f})` |"
            for e in assembly_elements
        )
        md = f"""# {std_hdr}
## 图样名称: {dwg_data['drawing_name']} ({dwg_data['drawing_code']})

- **标准规范**: {std} 系统总图
- **有效焦距**: `{dwg_data.get('efl_str', '-')}` mm
- **数值孔径 NA**: `{dwg_data.get('na_str', '-')}`
- **工作谱段**: `{dwg_data.get('spectral_range', '-')}`
- **设计波长**: `{dwg_data.get('design_wavelengths', '-')}`
- **工作距离 WD**: `{dwg_data.get('wd_str', '-')}` mm
- **光学总长 TOTR (第一面至像面)**: `{dwg_data.get('totr_str', '-')}` mm
- **镜组轴向长度 (第一片前面至末片后面)**: `{dwg_data.get('stack_str', '-')}` mm
- **末片后表面至像面**: `{dwg_data.get('rear_gap_str', '-')}` mm
- **距离定义**: `{dwg_data.get('distance_basis', '-')}`

---

### 一、光学系统主要指标

| 参数项目 | 指标要求 |
| :--- | :--- |
| **波像差 RMS** | `{dwg_data.get('rms_wavefront', '-')}` |
| **轴向色差** | `{dwg_data.get('axial_color', '-')}` |
| **装配同轴度** | `{dwg_data.get('concentricity', '< 0.005')}` |
| **孔轴配合公差** | `{dwg_data.get('barrel_fit', 'H7/g6')}` |
| **出射光瞳** | `{dwg_data.get('pupil_str', '-')}` |

---

### 二、各透镜组机械与装配参数

| 组别 | 结构形式 | 机械外径 OD | 纯玻璃总厚度 CT | 组后空气间隔 |
| :--- | :--- | :--- | :--- | :--- |
{elems_table}

---

### 三、装配技术要求
{notes_txt}
"""
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(md)


def _write_element_markdown_drawing(spec: Dict[str, Any], filepath: str):
    """Write pure ISO 10110 optical element manufacturing specification sheet ('zh' or 'en')."""
    lang = _normalize_drawing_language(spec.get("language", "zh"))
    s1 = spec["surface_1"]
    s2 = spec["surface_2"]
    mat_tol = spec["material_tolerances"]

    if lang == "en":
        md_content = f"""# ISO 10110 Optical Element Drawing Specification
## Element {spec['element_index']} ({spec['element_type']})

- **Surfaces**: `{spec['surfaces']}`
- **Glass Material**: `{spec['material']}`
- **Tolerance Grade**: `{spec.get('tolerance_grade', 'Precision')}`
- **Design Wavelengths**: `{spec.get('design_wavelengths', '-')}`
- **Test Wavelength (λ)**: `{spec.get('iso_lambda_str', '632.8 nm')}`

---

### 1. Mechanical Dimensions & Fits (ISO 286)

| Feature | Nominal | Tolerance | Notes |
| :--- | :--- | :--- | :--- |
| **Outer Diameter (OD)** | `Ø {spec['mechanical_diameter_od_mm']:.3f} mm` | `{spec['diameter_tolerance']}` | Fits barrel {spec.get('barrel_fit', 'H7/g6')} |
| **Center Thickness (CT)** | `{spec['center_thickness_ct_mm']:.4f} mm` | `{spec['center_thickness_tolerance']}` | Measured on optical axis |
| **Edge Thickness (ET)** | `{spec['edge_thickness_et_mm']:.4f} mm` | `(Ref)` | Minimum rim support check |
| **Flat Land Width** | `{spec['flat_land_width_mm']:.3f} mm` | `(Ref)` | Spacer / retainer seat shoulder |
| **Protective Bevel** | `{spec['protective_chamfer_mm']}` | `+0.2 / 0 mm` | Edge chip protection |

---

### 2. Surface Specifications (ISO 10110-5 / -6 / -7 / -8)

| Surface | Radius R (mm) | Clear Aperture (CA) | Form 3/ | Centration 4/ | Imperfections 5/ | Roughness Rq |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **S1 (Front)** | `{s1['radius_r1_mm']}` | `Ø {s1['clear_aperture_ca1_mm']:.3f} mm` | `{s1['surface_form_iso3']}` | `{s1['centering_iso4']}` | `{s1['imperfection_iso5']}` | `{s1.get('roughness_rq', '1.0 nm')}` |
| **S2 (Rear)** | `{s2['radius_r2_mm']}` | `Ø {s2['clear_aperture_ca2_mm']:.3f} mm` | `{s2['surface_form_iso3']}` | `{s2['centering_iso4']}` | `{s2['imperfection_iso5']}` | `{s2.get('roughness_rq', '1.0 nm')}` |

---

### 3. Material Properties (ISO 10110-2 / -3 / -4)

- **0/ Stress Birefringence**: `{mat_tol['stress_birefringence_iso0']}`
- **1/ Bubbles & Inclusions**: `{mat_tol['bubbles_iso1']}`
- **2/ Inhomogeneity & Striae**: `{mat_tol['inhomogeneity_iso2']}`
- **Coating Specification**: `{spec['coating']}`
"""
    else:
        md_content = f"""# ISO 10110 光学零件制造图纸规格书
## 元件编号: 元件 {spec['element_index']} ({spec['element_type']})

- **表面范围**: `{spec['surfaces']}`
- **玻璃材料**: `{spec['material']}`
- **公差等级**: `{spec.get('tolerance_grade', 'Precision')}`
- **设计波长**: `{spec.get('design_wavelengths', '-')}`
- **干涉检验波长 (λ)**: `{spec.get('iso_lambda_str', '632.8 nm')}`

---

### 一、机械外形尺寸与配合 (ISO 286)

| 尺寸项目 | 公称值 | 制造公差 | 说明 |
| :--- | :--- | :--- | :--- |
| **机械外径 (OD)** | `Ø {spec['mechanical_diameter_od_mm']:.3f} mm` | `{spec['diameter_tolerance']}` | 镜筒配合 {spec.get('barrel_fit', 'H7/g6')} |
| **中心厚度 (CT)** | `{spec['center_thickness_ct_mm']:.4f} mm` | `{spec['center_thickness_tolerance']}` | 光轴中心实测 |
| **边缘厚度 (ET)** | `{spec['edge_thickness_et_mm']:.4f} mm` | 参考值 (Ref) | 杜绝刀口与崩边 |
| **平直安装台阶 (Flat Land)** | `宽 {spec['flat_land_width_mm']:.3f} mm` | 参考值 | 隔圈 / 压圈接触支撑 |
| **保护倒角** | `{spec['protective_chamfer_mm']}` | `+0.2 / 0 mm` | 防装配碰撞崩边 |

---

### 二、光学表面要求 (ISO 10110-5 / -6 / -7 / -8)

| 表面 | 曲率半径 R (mm) | 通光孔径 (CA) | 面形 3/ | 中心误差 4/ | 表面瑕疵 5/ | 粗糙度 Rq |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **S1 (前表面)** | `{s1['radius_r1_mm']}` | `Ø {s1['clear_aperture_ca1_mm']:.3f} mm` | `{s1['surface_form_iso3']}` | `{s1['centering_iso4']}` | `{s1['imperfection_iso5']}` | `{s1.get('roughness_rq', '1.0 nm')}` |
| **S2 (后表面)** | `{s2['radius_r2_mm']}` | `Ø {s2['clear_aperture_ca2_mm']:.3f} mm` | `{s2['surface_form_iso3']}` | `{s2['centering_iso4']}` | `{s2['imperfection_iso5']}` | `{s2.get('roughness_rq', '1.0 nm')}` |

---

### 三、材料内质公差 (ISO 10110-2 / -3 / -4)

- **0/ 应力双折射**: `{mat_tol['stress_birefringence_iso0']}`
- **1/ 气泡与杂质**: `{mat_tol['bubbles_iso1']}`
- **2/ 不均匀性与条纹**: `{mat_tol['inhomogeneity_iso2']}`
- **表面镀膜要求**: `{spec['coating']}`
"""
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(md_content)


_WIN_FONT_MAP: Optional[Dict[str, str]] = None


def _pick_cad_font(candidates: List[str], default: str = "simhei.ttf") -> str:
    """Return the first installed Windows font filename from candidates, else default (cached)."""
    global _WIN_FONT_MAP
    if _WIN_FONT_MAP is None:
        win_fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
        if os.path.isdir(win_fonts):
            _WIN_FONT_MAP = {f.lower(): f for f in os.listdir(win_fonts)}
        else:
            _WIN_FONT_MAP = {}
    for cand in candidates:
        hit = _WIN_FONT_MAP.get(cand.lower())
        if hit:
            return hit
    return default


@functools.lru_cache(maxsize=64)
def _get_ezdxf_font(font_name: str, height_q: float):
    """Cache parsed ezdxf font metrics across text measurements."""
    from ezdxf.fonts import fonts as _ez_fonts

    return _ez_fonts.make_font(font_name, height_q)


def _draw_dxf_roughness_symbol(
    msp: Any,
    tip: Tuple[float, float],
    value_text: str = "1.6",
    scale: float = 1.0,
    style: str = "GB_NUM",
    layer: str = "5_DIMENSION",
    text_layer: str = "6_TEXT",
):
    """
    Draw GB/T 131 basic surface roughness symbol (equilateral triangle V with extended
    right leg and roughness Ra value above the top bar, left of the tail).
    """
    x0, y0 = tip
    h_tri = 2.8 * scale
    dx_tri = h_tri / math.sqrt(3.0)
    h_tail = 5.8 * scale
    dx_tail = h_tail / math.sqrt(3.0)

    p_top_l = (x0 - dx_tri, y0 + h_tri)
    p_top_r = (x0 + dx_tri, y0 + h_tri)
    p_tail = (x0 + dx_tail, y0 + h_tail)

    msp.add_line((x0, y0), p_top_l, dxfattribs={"layer": layer, "color": 3})
    msp.add_line((x0, y0), p_tail, dxfattribs={"layer": layer, "color": 3})
    msp.add_line(p_top_l, p_top_r, dxfattribs={"layer": layer, "color": 3})

    if value_text:
        y_txt = y0 + h_tri + 0.70 * scale
        x_leg = x0 + (h_tri + 0.70 * scale) / math.sqrt(3.0)
        t = msp.add_text(
            value_text,
            dxfattribs={"height": 2.15 * scale, "style": style, "layer": text_layer},
        )
        t.set_placement((x_leg - 0.42 * scale, y_txt), align=TextEntityAlignment.BOTTOM_RIGHT)


def _draw_dxf_optical_surface_mark(
    msp: Any,
    center: Tuple[float, float],
    radius: float = 1.25,
    layer: str = "6_TEXT",
):
    """Draw optical polished surface symbol (circle with inscribed cross '+')."""
    cx, cy = center
    msp.add_circle(center=(cx, cy), radius=radius, dxfattribs={"layer": layer, "color": 7})
    msp.add_line((cx - radius, cy), (cx + radius, cy), dxfattribs={"layer": layer, "color": 7})
    msp.add_line((cx, cy - radius), (cx, cy + radius), dxfattribs={"layer": layer, "color": 7})


def _autocad_safe_text_width(text: str, height: float, width_factor: float = 1.0) -> float:
    """Conservative AutoCAD/SHX advance width preventing cell overflow even under txt.shx fallback."""
    if not text:
        return 0.0
    units = 0.0
    for ch in str(text):
        if ord(ch) > 127 and ch not in "°±×≥≤′Φ~":
            units += 1.15
        elif ch in "Φ±×≥≤°~":
            units += 0.92
        elif ch in "()-.′/: ":
            units += 0.62
        else:
            units += 0.88
    return units * float(height) * float(width_factor)


def _measure_dxf_text_width(text: str, height: float, style: str = "GB_NUM", language: str = "zh") -> float:
    """Measure rendered DXF text advance width using cached ezdxf font metrics with safe fallback."""
    if not text:
        return 0.0
    if EZDXF_AVAILABLE:
        try:
            if language == "en":
                font_name = _pick_cad_font(["arial.ttf", "calibri.ttf", "simhei.ttf"])
            else:
                font_name = (
                    _pick_cad_font(["STSONG.TTF", "stsong.ttf", "simhei.ttf", "Deng.ttf"])
                    if style in ("GB_SONG", "HZ_STYLE")
                    else _pick_cad_font(["arial.ttf", "ARIAL.TTF", "simhei.ttf", "Deng.ttf"])
                )
            return float(_get_ezdxf_font(font_name, round(float(height), 3)).text_width(text))
        except Exception:
            pass
    return _autocad_safe_text_width(text, height, 1.0)


def _draw_dxf_subscript_text(
    msp: Any,
    segments: List[Tuple[str, float, float]],
    anchor_x: float,
    anchor_y: float,
    base_height: float = 2.6,
    style: str = "GB_SONG",
    layer: str = "6_TEXT",
    center_block: bool = True,
    italic_chars: bool = False,
):
    """
    Render multi-segment text containing base, subscript, or superscript spans.
    Each segment is (text, rel_scale, dy_frac) relative to base_height.
    """
    widths: List[float] = []
    pads_l: List[float] = []
    for txt, rel_s, _ in segments:
        w = _measure_dxf_text_width(txt, base_height * rel_s, style)
        pad_l = base_height * 0.08 if rel_s < 0.85 else 0.0
        pad_r = base_height * 0.08 if rel_s < 0.85 else 0.0
        widths.append(w + pad_l + pad_r)
        pads_l.append(pad_l)

    total_w = sum(widths)
    cur_x = anchor_x - total_w / 2.0 if center_block else anchor_x
    for (txt, rel_s, dy_frac), seg_w, pad_l in zip(segments, widths, pads_l):
        if txt:
            attrs: Dict[str, Any] = {
                "height": base_height * rel_s,
                "style": style,
                "layer": layer,
            }
            if italic_chars and rel_s < 0.85:
                attrs["oblique"] = 12.0
            t = msp.add_text(txt, dxfattribs=attrs)
            t.set_placement(
                (cur_x + pad_l, anchor_y + base_height * dy_frac),
                align=TextEntityAlignment.MIDDLE_LEFT,
            )
        cur_x += seg_w


def _draw_dxf_center_cross(msp: Any, center: Tuple[float, float], half_size: float = 1.8):
    """Draw a tiny crosshair '+' at a radius center of curvature."""
    cx, cy = center
    msp.add_line((cx - half_size, cy), (cx + half_size, cy), dxfattribs={"layer": "5_DIMENSION", "color": 3})
    msp.add_line((cx, cy - half_size), (cx, cy + half_size), dxfattribs={"layer": "5_DIMENSION", "color": 3})


def _clip_line_to_polygon(
    p0: Tuple[float, float],
    direction: Tuple[float, float],
    poly_pts: List[Tuple[float, float]],
) -> List[Tuple[float, float]]:
    """Return sorted parameter intervals along line p(t) = p0 + t*direction inside poly_pts."""
    dx, dy = direction
    t_hits: List[float] = []
    n = len(poly_pts)
    for i in range(n):
        ax, ay = poly_pts[i]
        bx, by = poly_pts[(i + 1) % n]
        ex, ey = bx - ax, by - ay
        denom = dx * ey - dy * ex
        if abs(denom) < 1e-9:
            continue
        rx, ry = ax - p0[0], ay - p0[1]
        s = (rx * (-dy) + ry * dx) / denom
        if 0.0 <= s < 1.0:
            t = (rx * ey - ry * ex) / denom
            t_hits.append(t)
    t_hits.sort()
    return [(t_hits[k], t_hits[k + 1]) for k in range(0, len(t_hits) - 1, 2)]


def _draw_dxf_glass_hatch(
    msp: Any,
    poly_pts: List[Tuple[float, float]],
    angle_deg: float = 45.0,
    y_axis_paper: float = 132.0,
    keepout_pt: Optional[Tuple[float, float]] = None,
    keepout_r: float = 3.5,
):
    """
    Draw sparse GB/T 13323-2009 optical glass section pairs (// or \\ short double strokes)
    strictly clipped inside the glass polygon.
    """
    if len(poly_pts) < 3:
        return
    ys = [p[1] for p in poly_pts]
    y_min, y_max = min(ys), max(ys)
    half_span = (y_max - y_min) / 2.0
    if half_span < 2.0:
        return

    rad = math.radians(angle_deg)
    dx, dy = math.cos(rad), math.sin(rad)
    nx, ny = -dy, dx

    # Sample clean glass double-strokes across lower, axis, and upper zones (avoiding exact axis vertex y=0)
    sample_fracs = [-0.56, 0.02, 0.44]
    pair_gap = 0.65
    for frac in sample_fracs:
        y_probe = y_axis_paper + frac * half_span
        spans = _clip_line_to_polygon((0.0, y_probe), (1.0, 0.0), poly_pts)
        if not spans:
            continue
        t0, t1 = max(spans, key=lambda iv: iv[1] - iv[0])
        if t1 - t0 < 1.2:
            continue
        cx, cy = 0.5 * (t0 + t1), y_probe
        if keepout_pt is not None and math.hypot(cx - keepout_pt[0], cy - keepout_pt[1]) < keepout_r:
            continue

        for shift in (-pair_gap * 0.5, pair_gap * 0.5):
            base = (cx + nx * shift, cy + ny * shift)
            chord_spans = _clip_line_to_polygon(base, (dx, dy), poly_pts)
            for ct0, ct1 in chord_spans:
                if ct0 <= 0.0 <= ct1:
                    chord_len = ct1 - ct0
                    if chord_len < 1.0:
                        break
                    half_draw = min(1.50, 0.30 * chord_len)
                    p_a = (base[0] - half_draw * dx, base[1] - half_draw * dy)
                    p_b = (base[0] + half_draw * dx, base[1] + half_draw * dy)
                    msp.add_line(p_a, p_b, dxfattribs={"layer": "4_HATCH", "color": 4})
                    break


def _fit_cell_text_height(s: str, max_w_mm: float, default_h: float, min_h: float = 1.45) -> float:
    """Fit label height proportionally inside fixed table cell widths using AutoCAD-safe widths."""
    safe_per_mm = _autocad_safe_text_width(str(s), 1.0, 1.0)
    if safe_per_mm <= 1e-6:
        return default_h
    return max(min_h, min(default_h, max_w_mm / safe_per_mm))


def _add_dxf_fitted_cell_text(
    msp: Any,
    text: str,
    pos: Tuple[float, float],
    max_w_mm: float,
    default_h: float,
    style: str = "GB_NUM",
    min_h: float = 1.35,
    align: Any = None,
    rotation: float = 0.0,
) -> Any:
    """Place table cell text sized for both TrueType and AutoCAD SHX fallback, applying native DXF width factor if needed."""
    txt = str(text)
    h = _fit_cell_text_height(txt, max_w_mm, default_h, min_h=min_h)
    safe_w = max(_measure_dxf_text_width(txt, h, style), _autocad_safe_text_width(txt, h, 1.0))
    attrs: Dict[str, Any] = {"height": round(h, 3), "style": style, "layer": "6_TEXT"}
    if safe_w > max_w_mm and safe_w > 1e-6:
        attrs["width"] = max(0.58, round((max_w_mm / safe_w) * 0.97, 3))
    if abs(rotation) > 1e-6:
        attrs["rotation"] = rotation
    ent = msp.add_text(txt, dxfattribs=attrs)
    ent.set_placement(pos, align=TextEntityAlignment.MIDDLE_CENTER if align is None else align)
    return ent


def _setup_gbt13323_dxf_document(
    language: str = "zh",
    default_roughness: Optional[str] = None,
    drawing_kind: str = "optical",
) -> Tuple[Any, Any]:
    """
    Create an ISO A4 Landscape (297x210mm) DXF document formatted to the
    GB/T 13323 / GB/T 14689 optical or mechanical engineering drawing layout in 'zh' or 'en'.
    """
    lang = _normalize_drawing_language(language)
    tr = _DRAWING_I18N[lang]
    doc = ezdxf.new("R2010")
    doc.units = units.MM

    # Always use single-file .ttf fonts (never .ttc collections, which AutoCAD drops to wide txt.shx)
    if lang == "en":
        font_song = _pick_cad_font(["arial.ttf", "calibri.ttf", "simhei.ttf", "Deng.ttf"])
        font_num = _pick_cad_font(["arial.ttf", "calibri.ttf", "simhei.ttf", "Deng.ttf"])
    else:
        font_song = _pick_cad_font(["STSONG.TTF", "stsong.ttf", "simhei.ttf", "SIMHEI.TTF", "Deng.ttf"])
        font_num = _pick_cad_font(["arial.ttf", "ARIAL.TTF", "simhei.ttf", "SIMHEI.TTF", "Deng.ttf"])
    doc.styles.add("GB_SONG", font=font_song)
    doc.styles.add("GB_NUM", font=font_num)
    doc.styles.add("HZ_STYLE", font=font_song)

    if "CENTER" not in doc.linetypes:
        doc.linetypes.add("CENTER", pattern=[10.0, 7.0, -1.2, 0.4, -1.2], description="Center ____ . ____ .")

    doc.layers.add("0_FRAME", color=7, lineweight=50)
    doc.layers.add("1_TABLE", color=7, lineweight=20)
    doc.layers.add("2_CONTOUR", color=7, lineweight=50)
    doc.layers.add("3_AXIS", color=1, linetype="CENTER", lineweight=18)
    doc.layers.add("4_HATCH", color=4, lineweight=15)
    doc.layers.add("5_DIMENSION", color=3, lineweight=13)
    doc.layers.add("6_TEXT", color=7, lineweight=20)

    msp = doc.modelspace()

    # 1. Outer Sheet Border (297x210mm, thin border line)
    msp.add_lwpolyline(
        [(0.0, 0.0), (297.0, 0.0), (297.0, 210.0), (0.0, 210.0)],
        close=True,
        dxfattribs={"layer": "0_FRAME", "lineweight": 18},
    )

    # 2. Inner Drawing Frame (Left 25mm binding margin, Top/Right/Bottom 5mm)
    x_min, y_min = 25.0, 5.0
    x_max, y_max = 292.0, 205.0
    msp.add_lwpolyline(
        [(x_min, y_min), (x_max, y_min), (x_max, y_max), (x_min, y_max)],
        close=True,
        dxfattribs={"layer": "0_FRAME", "lineweight": 50},
    )

    # 3. Four Centering Marks crossing inner frame
    msp.add_line((148.5, 210.0), (148.5, 201.5), dxfattribs={"layer": "0_FRAME", "lineweight": 40})
    msp.add_line((148.5, 0.0), (148.5, 8.5), dxfattribs={"layer": "0_FRAME", "lineweight": 40})
    msp.add_line((21.0, 105.0), (28.5, 105.0), dxfattribs={"layer": "0_FRAME", "lineweight": 40})
    msp.add_line((297.0, 105.0), (288.5, 105.0), dxfattribs={"layer": "0_FRAME", "lineweight": 40})

    # 4. Left Filing Margin Boxes (X: 0 to 21mm, upright text bottom-up)
    fx0, fx1 = 0.0, 21.0
    y_bands = [0.0, 7.0, 18.0, 24.0, 35.0, 41.0, 52.0, 58.0]
    msp.add_lwpolyline([(fx0, y_bands[0]), (fx1, y_bands[0]), (fx1, y_bands[-1]), (fx0, y_bands[-1])],
                       close=True, dxfattribs={"layer": "1_TABLE"})
    for yb in y_bands[1:-1]:
        msp.add_line((fx0, yb), (fx1, yb), dxfattribs={"layer": "1_TABLE"})
    msp.add_line((10.5, 0.0), (10.5, 7.0), dxfattribs={"layer": "1_TABLE"})

    msp.add_text(tr["date"], dxfattribs={"height": _fit_cell_text_height(tr["date"], 8.8, 2.5, 1.6), "style": "GB_SONG", "layer": "6_TEXT"}).set_placement(
        (5.25, 3.5), align=TextEntityAlignment.MIDDLE_CENTER
    )
    msp.add_text(tr["sign"], dxfattribs={"height": _fit_cell_text_height(tr["sign"], 8.8, 2.5, 1.6), "style": "GB_SONG", "layer": "6_TEXT"}).set_placement(
        (15.75, 3.5), align=TextEntityAlignment.MIDDLE_CENTER
    )
    for label, (y_a, y_b) in [(tr["orig_no"], (18.0, 24.0)), (tr["prev_no"], (35.0, 41.0)), (tr["media_no"], (52.0, 58.0))]:
        h_lbl = _fit_cell_text_height(label, 18.5, 2.5, 1.6)
        msp.add_text(label, dxfattribs={"height": h_lbl, "style": "GB_SONG", "layer": "6_TEXT"}).set_placement(
            (10.5, 0.5 * (y_a + y_b)), align=TextEntityAlignment.MIDDLE_CENTER
        )

    # 5. Top-Right General Surface Roughness ("其余 / OTHERS ▽ 0.05" for optical, "3.2" for mechanical)
    rough_val = (
        str(default_roughness)
        if default_roughness is not None
        else ("3.2" if str(drawing_kind).lower() == "mechanical" else "0.05")
    )
    txt_qy = msp.add_text(tr["others"], dxfattribs={"height": 3.4 if lang == "zh" else 2.8, "style": "GB_SONG", "layer": "6_TEXT"})
    txt_qy.set_placement((275.5, 193.5), align=TextEntityAlignment.MIDDLE_RIGHT)
    _draw_dxf_roughness_symbol(msp, tip=(279.5, 191.2), value_text=rough_val, scale=1.25, style="GB_NUM")

    return doc, msp


def _draw_dxf_title_block(msp: Any, data: Dict[str, Any], is_assembly: bool = False):
    """
    Draw standard 180mm x 49mm GB/T 10609.1 Title Block (X: 112..292, Y: 5..54) in 'zh' or 'en'.
    CRITICAL POLICY: The '单位'/'Company' header is preserved for structure while its value area
    (X:242..292, Y:37..47) MUST ALWAYS remain completely empty.
    """
    lang = _normalize_drawing_language(data.get("language", "zh"))
    tr = _DRAWING_I18N[lang]

    tb_x0 = 112.0
    tb_x1 = 292.0
    tb_y0 = 5.0
    tb_y1 = 54.0
    row_h = 7.0

    x_mid_blk = 204.0
    x_right_blk = 242.0

    msp.add_lwpolyline(
        [(tb_x0, tb_y0), (tb_x1, tb_y0), (tb_x1, tb_y1), (tb_x0, tb_y1)],
        close=True,
        dxfattribs={"layer": "1_TABLE"},
    )
    msp.add_line((x_mid_blk, tb_y0), (x_mid_blk, tb_y1), dxfattribs={"layer": "1_TABLE"})
    msp.add_line((x_right_blk, tb_y0), (x_right_blk, tb_y1), dxfattribs={"layer": "1_TABLE"})

    # === LEFT BLOCK (X: 112..204, width 92mm, 7 rows x 7mm) ===
    for r in range(1, 7):
        y_line = tb_y0 + r * row_h
        msp.add_line((tb_x0, y_line), (x_mid_blk, y_line), dxfattribs={"layer": "1_TABLE"})

    up_cols = [112.0, 122.0, 132.0, 142.0, 168.0, 186.0, 204.0]
    for xv in up_cols[1:-1]:
        msp.add_line((xv, 33.0), (xv, tb_y1), dxfattribs={"layer": "1_TABLE"})

    for idx, hdr in enumerate(data.get("up_headers", tr["up_headers"])):
        cx = 0.5 * (up_cols[idx] + up_cols[idx + 1])
        col_w = up_cols[idx + 1] - up_cols[idx]
        h_hdr = _fit_cell_text_height(hdr, col_w - 1.4, 2.4, min_h=1.45)
        msp.add_text(
            hdr,
            dxfattribs={"height": h_hdr, "style": "GB_SONG", "layer": "6_TEXT"},
        ).set_placement((cx, 36.5), align=TextEntityAlignment.MIDDLE_CENTER)

    lo_cols = [112.0, 124.0, 140.0, 156.0, 170.0, 187.0, 204.0]
    for xv in lo_cols[1:-1]:
        msp.add_line((xv, tb_y0), (xv, 33.0), dxfattribs={"layer": "1_TABLE"})

    sign_row4 = [
        data.get("role_design", tr["role_design"]),
        data.get("drawn_by", tr["drawn_by"]),
        data.get("drawing_date", tr["drawing_date"]),
        data.get("role_std", tr["std"]),
        data.get("std_by", tr["std_by"]),
        data.get("std_date", tr["std_date"]),
    ]
    for idx, txt in enumerate(sign_row4):
        cx = 0.5 * (lo_cols[idx] + lo_cols[idx + 1])
        if txt:
            col_w = lo_cols[idx + 1] - lo_cols[idx]
            h_cell = _fit_cell_text_height(str(txt), col_w - 1.8, 2.4, min_h=1.45)
            msp.add_text(
                txt,
                dxfattribs={"height": h_cell, "style": "GB_SONG", "layer": "6_TEXT"},
            ).set_placement((cx, 29.5), align=TextEntityAlignment.MIDDLE_CENTER)

    msp.add_text(
        tr["checked"],
        dxfattribs={"height": _fit_cell_text_height(tr["checked"], 10.5, 2.4, 1.5), "style": "GB_SONG", "layer": "6_TEXT"},
    ).set_placement((0.5 * (lo_cols[0] + lo_cols[1]), 15.5), align=TextEntityAlignment.MIDDLE_CENTER)
    msp.add_text(
        tr["mfg"],
        dxfattribs={"height": _fit_cell_text_height(tr["mfg"], 10.5, 2.4, 1.5), "style": "GB_SONG", "layer": "6_TEXT"},
    ).set_placement((0.5 * (lo_cols[0] + lo_cols[1]), 8.5), align=TextEntityAlignment.MIDDLE_CENTER)
    msp.add_text(
        tr["approved"],
        dxfattribs={"height": _fit_cell_text_height(tr["approved"], 12.2, 2.4, 1.5), "style": "GB_SONG", "layer": "6_TEXT"},
    ).set_placement((0.5 * (lo_cols[3] + lo_cols[4]), 8.5), align=TextEntityAlignment.MIDDLE_CENTER)

    # === MIDDLE BLOCK (X: 204..242, width 38mm) ===
    for y_line in (12.0, 19.0, 26.0):
        msp.add_line((x_mid_blk, y_line), (x_right_blk, y_line), dxfattribs={"layer": "1_TABLE"})

    if data.get("mat_hdr_override"):
        mat_hdr = str(data["mat_hdr_override"])
    elif is_assembly:
        mat_hdr = tr["asm_cat_hdr"]
    elif str(data.get("drawing_kind", "optical")).lower() == "mechanical":
        mat_hdr = tr.get("mat_hdr_mech", tr["mat_hdr"])
    else:
        mat_hdr = tr["mat_hdr"]
    cx_mid = 0.5 * (x_mid_blk + x_right_blk)
    msp.add_text(
        mat_hdr,
        dxfattribs={"height": _fit_cell_text_height(mat_hdr, 34.0, 2.8, 1.8), "style": "GB_SONG", "layer": "6_TEXT"},
    ).set_placement((cx_mid, 47.0), align=TextEntityAlignment.MIDDLE_CENTER)

    if is_assembly:
        mat_lines = [data.get("assembly_category", tr["asm_cat_val"])]
    else:
        raw_mats = data.get("title_materials")
        if raw_mats is None:
            mat_str = str(data.get("material", "H-K9L"))
            mat_lines = [m.strip() for m in re.split(r"[/\n,]+", mat_str) if m.strip()]
        else:
            mat_lines = [str(m).strip() for m in raw_mats if str(m).strip()]

    n_mats = len(mat_lines)
    if n_mats == 1:
        h_m = _fit_cell_text_height(mat_lines[0], 34.0, 2.8, 1.7)
        msp.add_text(
            mat_lines[0],
            dxfattribs={"height": h_m, "style": "GB_SONG", "layer": "6_TEXT"},
        ).set_placement((cx_mid, 36.0), align=TextEntityAlignment.MIDDLE_CENTER)
    else:
        y_start_m = 40.0 if n_mats <= 3 else 41.5
        dy_m = 5.0 if n_mats <= 3 else 4.1
        for idx, ml in enumerate(mat_lines[:4]):
            h_m = _fit_cell_text_height(ml, 33.0, 2.6 if n_mats <= 3 else 2.1, 1.5)
            msp.add_text(
                ml,
                dxfattribs={"height": h_m, "style": "GB_SONG", "layer": "6_TEXT"},
            ).set_placement((cx_mid, y_start_m - idx * dy_m), align=TextEntityAlignment.MIDDLE_CENTER)

    x_wt = x_mid_blk + 18.0
    x_sc = x_wt + 10.0
    msp.add_line((x_wt, 12.0), (x_wt, 26.0), dxfattribs={"layer": "1_TABLE"})
    msp.add_line((x_sc, 12.0), (x_sc, 26.0), dxfattribs={"layer": "1_TABLE"})
    msp.add_line((x_mid_blk + 6.0, 12.0), (x_mid_blk + 6.0, 19.0), dxfattribs={"layer": "1_TABLE"})
    msp.add_line((x_mid_blk + 12.0, 12.0), (x_mid_blk + 12.0, 19.0), dxfattribs={"layer": "1_TABLE"})

    msp.add_text(tr["stage"], dxfattribs={"height": _fit_cell_text_height(tr["stage"], 16.2, 2.3, 1.5), "style": "GB_SONG", "layer": "6_TEXT"}).set_placement(
        (0.5 * (x_mid_blk + x_wt), 22.5), align=TextEntityAlignment.MIDDLE_CENTER
    )
    msp.add_text(tr["weight"], dxfattribs={"height": _fit_cell_text_height(tr["weight"], 8.5, 2.3, 1.5), "style": "GB_SONG", "layer": "6_TEXT"}).set_placement(
        (0.5 * (x_wt + x_sc), 22.5), align=TextEntityAlignment.MIDDLE_CENTER
    )
    msp.add_text(tr["scale"], dxfattribs={"height": _fit_cell_text_height(tr["scale"], 8.5, 2.3, 1.5), "style": "GB_SONG", "layer": "6_TEXT"}).set_placement(
        (0.5 * (x_sc + x_right_blk), 22.5), align=TextEntityAlignment.MIDDLE_CENTER
    )

    wt_val = str(data.get("weight_str", "") or "").strip()
    if wt_val and wt_val != "TBD":
        msp.add_text(wt_val, dxfattribs={"height": 2.0, "style": "GB_NUM", "layer": "6_TEXT"}).set_placement(
            (0.5 * (x_wt + x_sc), 15.5), align=TextEntityAlignment.MIDDLE_CENTER
        )
    sc_val = str(data.get("title_scale_str", "") or "").strip()
    if sc_val:
        msp.add_text(sc_val, dxfattribs={"height": 2.1, "style": "GB_NUM", "layer": "6_TEXT"}).set_placement(
            (0.5 * (x_sc + x_right_blk), 15.5), align=TextEntityAlignment.MIDDLE_CENTER
        )

    sheet_txt = data.get("sheet_str", tr["sheet"])
    msp.add_text(
        sheet_txt,
        dxfattribs={"height": _fit_cell_text_height(sheet_txt, 35.0, 2.4, 1.6), "style": "GB_SONG", "layer": "6_TEXT"},
    ).set_placement((cx_mid, 8.5), align=TextEntityAlignment.MIDDLE_CENTER)

    # === RIGHT BLOCK (X: 242..292, width 50mm, 3 tiers) ===
    msp.add_line((x_right_blk, 20.0), (tb_x1, 20.0), dxfattribs={"layer": "1_TABLE"})
    msp.add_line((x_right_blk, 37.0), (tb_x1, 37.0), dxfattribs={"layer": "1_TABLE"})
    cx_r = 0.5 * (x_right_blk + tb_x1)

    # Top cell (Y: 37..54): "单位"/"Company" header preserved, VALUE STRICTLY EMPTY
    msp.add_text(tr["company"], dxfattribs={"height": 2.7, "style": "GB_SONG", "layer": "6_TEXT"}).set_placement(
        (cx_r, 49.5), align=TextEntityAlignment.MIDDLE_CENTER
    )

    # Middle cell (Y: 20..37): Title
    msp.add_text(tr["title_hdr"], dxfattribs={"height": 2.55, "style": "GB_SONG", "layer": "6_TEXT"}).set_placement(
        (cx_r, 33.8), align=TextEntityAlignment.MIDDLE_CENTER
    )
    od = float(data.get("od", 25.4))
    if "title_name" in data and data["title_name"]:
        name_txt = str(data["title_name"])
    elif is_assembly:
        raw_name = str(data.get("drawing_name", tr["asm_fallback"]) or tr["asm_fallback"]).strip()
        name_txt = raw_name if (tr["asm_suffix"] in raw_name or "总装" in raw_name) else f"{raw_name}\n{tr['asm_suffix']}"
    else:
        name_txt = str(data.get("drawing_name", f"\u03a6{od:.1f} {tr['elem_part_fallback']}") or f"\u03a6{od:.1f} {tr['elem_part_fallback']}")

    name_lines = [ln.strip() for ln in name_txt.splitlines() if ln.strip()][:2] or [name_txt.strip()]
    if len(name_lines) == 1:
        _add_dxf_fitted_cell_text(msp, name_lines[0], (cx_r, 25.5), 45.5, 3.6, style="GB_SONG", min_h=1.9)
    else:
        for ln_txt, y_ln in zip(name_lines, (27.4, 22.4)):
            _add_dxf_fitted_cell_text(msp, ln_txt, (cx_r, y_ln), 45.5, 2.7, style="GB_SONG", min_h=1.65)

    dwg_code = str(data.get("title_code", data.get("drawing_code", tr["default_code"])) or tr["default_code"])
    if dwg_code in ("OPT-00", "OPT-ASM"):
        dwg_code = tr["default_code"]
    _add_dxf_fitted_cell_text(msp, dwg_code, (cx_r, 12.5), 45.5, 3.0, style="GB_NUM", min_h=1.7)


def _wrap_cad_note_line(note: str, max_units: float = 28.5) -> List[str]:
    """Wrap a Chinese/English mixed note cleanly on word/token boundaries."""
    no_line_start = set("，。；：、,.!?;:）)％%")
    tokens = re.findall(r"[A-Za-z0-9.\-_+/~≤≥±°℃Φ#]+|.", note)
    lines: List[str] = []
    cur = ""
    cur_u = 0.0
    for tok in tokens:
        if not cur and tok == " ":
            continue
        w = sum(1.0 if ord(ch) > 127 else 0.54 for ch in tok)
        if cur and (cur_u + w > max_units) and not (len(tok) == 1 and tok in no_line_start):
            lines.append(cur.rstrip())
            if tok == " ":
                cur = ""
                cur_u = 0.0
            else:
                cur = tok
                cur_u = w
        else:
            cur += tok
            cur_u += w
    if cur:
        lines.append(cur.rstrip())
    return lines or [""]


def _layout_technical_notes(
    notes: List[str],
    x: float = 28.5,
    y_top: float = 95.0,
    max_right_x: Optional[float] = None,
) -> Tuple[float, List[List[str]]]:
    """Text height and wrapped lines of the notes block.

    A short block keeps the template layout (2.75 mm text, wide lines above the title block).
    A block that would run down beside the title block (its top edge is Y=54, left edge X=112)
    or exceed an explicit max_right_x is re-wrapped to stay left of the limit."""
    def wrap(height: float, max_units: float) -> List[List[str]]:
        return [[ln for seg in note.split("\n") for ln in _wrap_cad_note_line(seg, max_units=max_units)] for note in notes]

    def block_height(height: float, wrapped: List[List[str]]) -> float:
        return sum(len(lines) * 1.6 * height + (1.2 / 2.75) * height for lines in wrapped)

    em_per_height = 1.47                      # paper width of one full-width character per mm of text height
    if max_right_x is None:
        wide = wrap(2.75, 28.5)
        if y_top - block_height(2.75, wide) >= 57.0:
            return 2.75, wide
    right_lim = 109.0 if max_right_x is None else min(109.0, float(max_right_x))
    for height in (2.75, 2.5, 2.3, 2.1, 1.9, 1.75):
        narrow = wrap(height, max(8.0, (right_lim - x) / (em_per_height * height)))
        if y_top - block_height(height, narrow) >= 8.0:
            return height, narrow
    return 1.75, narrow


def _draw_dxf_technical_notes(
    msp: Any,
    notes: List[str],
    x: float = 28.5,
    y_top: float = 95.0,
    max_right_x: Optional[float] = None,
):
    """Draw Chinese GB/T 13323 numbered technical notes in the bottom-left zone, clearing left centering tick."""
    if x < 31.5 and y_top >= 100.0:
        x = 31.5
    height, wrapped = _layout_technical_notes(notes, x=x, y_top=y_top, max_right_x=max_right_x)
    cur_y = y_top
    for lines in wrapped:
        for line in lines:
            msp.add_text(
                line,
                dxfattribs={"height": height, "style": "GB_SONG", "layer": "6_TEXT"},
            ).set_placement((x, cur_y), align=TextEntityAlignment.TOP_LEFT)
            cur_y -= 1.6 * height
        cur_y -= (1.2 / 2.75) * height



def _draw_dxf_arrow(
    msp: Any,
    tip: Tuple[float, float],
    direction: Tuple[float, float],
    size: float = 3.2,
    filled: bool = False,
) -> Tuple[float, float]:
    """Draw slender CAD closed-blank arrowhead at tip; hollow style keeps center spine to tip."""
    dx, dy = direction
    length = math.hypot(dx, dy)
    if length == 0:
        return tip
    ux, uy = dx / length, dy / length
    px, py = -uy, ux

    w = size * 0.21 if not filled else size * 0.34
    p_base = (tip[0] - ux * size, tip[1] - uy * size)
    p_left = (p_base[0] + px * w, p_base[1] + py * w)
    p_right = (p_base[0] - px * w, p_base[1] - py * w)

    if filled:
        msp.add_solid([tip, p_left, p_right], dxfattribs={"layer": "5_DIMENSION", "color": 3})
        return p_base
    msp.add_lwpolyline([tip, p_left, p_right], close=True, dxfattribs={"layer": "5_DIMENSION", "color": 3})
    return tip


def _draw_dxf_leader(
    msp: Any,
    tip: Tuple[float, float],
    angle_deg: float,
    length: float,
    shoulder_len: float,
    text_upper: str,
    text_lower: Optional[str] = None,
    arrow_size: float = 2.4,
):
    """Draw optical/mechanical leader with ezdxf-bbox-sized shoulder so text never overhangs."""
    rad = math.radians(angle_deg)
    p2 = (tip[0] + length * math.cos(rad), tip[1] + length * math.sin(rad))
    shoulder_sign = 1.0 if math.cos(rad) >= 0 else -1.0

    t_u = msp.add_text(text_upper, dxfattribs={"height": 2.4, "style": "HZ_STYLE", "layer": "6_TEXT"})
    t_u.set_placement((0.0, 0.0), align=TextEntityAlignment.BOTTOM_LEFT)
    if ezdxf_bbox is not None:
        eb_u = ezdxf_bbox.extents([t_u], fast=False)
        w_u = (eb_u.extmax.x - eb_u.extmin.x) if eb_u.has_data else _measure_dxf_text_width(text_upper, 2.4, "HZ_STYLE")
    else:
        w_u = _measure_dxf_text_width(text_upper, 2.4, "HZ_STYLE")

    t_l = None
    w_l = 0.0
    if text_lower:
        t_l = msp.add_text(text_lower, dxfattribs={"height": 2.0, "style": "HZ_STYLE", "layer": "6_TEXT"})
        t_l.set_placement((0.0, 0.0), align=TextEntityAlignment.BOTTOM_LEFT)
        if ezdxf_bbox is not None:
            eb_l = ezdxf_bbox.extents([t_l], fast=False)
            w_l = (eb_l.extmax.x - eb_l.extmin.x) if eb_l.has_data else _measure_dxf_text_width(text_lower, 2.0, "HZ_STYLE")
        else:
            w_l = _measure_dxf_text_width(text_lower, 2.0, "HZ_STYLE")

    sh_len = max(float(shoulder_len), 1.2 + max(w_u, w_l) + 1.6)
    p3 = (p2[0] + shoulder_sign * sh_len, p2[1])

    p_base = _draw_dxf_arrow(msp, tip, (-math.cos(rad), -math.sin(rad)), size=arrow_size)
    msp.add_line(p_base, p2, dxfattribs={"layer": "5_DIMENSION", "color": 3})
    msp.add_line(p2, p3, dxfattribs={"layer": "5_DIMENSION", "color": 3})

    if shoulder_sign > 0:
        t_u.set_placement((p2[0] + 1.2, p2[1] + 0.70), align=TextEntityAlignment.BOTTOM_LEFT)
        if t_l is not None:
            t_l.set_placement((p2[0] + 1.2, p2[1] - 0.70), align=TextEntityAlignment.TOP_LEFT)
    else:
        t_u.set_placement((p2[0] - 1.2 - w_u, p2[1] + 0.70), align=TextEntityAlignment.BOTTOM_LEFT)
        if t_l is not None:
            t_l.set_placement((p2[0] - 1.2 - w_l, p2[1] - 0.70), align=TextEntityAlignment.TOP_LEFT)


def _draw_dxf_balloon(msp: Any, center: Tuple[float, float], number: int, start_pt: Tuple[float, float]):
    """Draw component balloon circle with number and leader line."""
    r = 3.2
    msp.add_circle(center=center, radius=r, dxfattribs={"layer": "5_DIMENSION", "color": 3})
    t = msp.add_text(str(number), dxfattribs={"height": 2.8, "style": "HZ_STYLE", "layer": "6_TEXT"})
    t.set_placement(center, align=TextEntityAlignment.MIDDLE_CENTER)

    dx = center[0] - start_pt[0]
    dy = center[1] - start_pt[1]
    dist = math.hypot(dx, dy)
    if dist > r:
        ux, uy = dx / dist, dy / dist
        p_circ = (center[0] - ux * r, center[1] - uy * r)
        msp.add_line(start_pt, p_circ, dxfattribs={"layer": "5_DIMENSION", "color": 3})
        msp.add_circle(center=start_pt, radius=0.6, dxfattribs={"layer": "5_DIMENSION", "color": 3})


def _draw_dxf_linear_dimension(
    msp: Any,
    p1: Tuple[float, float],
    p2: Tuple[float, float],
    dim_offset: float,
    text: str,
    orientation: str = "horizontal",
):
    """
    Draw a clean, 100% CAD-compatible dimension line with extension lines, solid arrows, and text.
    orientation: 'horizontal' or 'vertical'.
    """
    if orientation == "horizontal":
        y_dim = p1[1] + dim_offset
        x_min = min(p1[0], p2[0])
        x_max = max(p1[0], p2[0])

        ext_overshoot = 2.0 if dim_offset > 0 else -2.0
        msp.add_line((x_min, p1[1]), (x_min, y_dim + ext_overshoot), dxfattribs={"layer": "5_DIMENSION", "color": 3})
        msp.add_line((x_max, p2[1]), (x_max, y_dim + ext_overshoot), dxfattribs={"layer": "5_DIMENSION", "color": 3})
        msp.add_line((x_min, y_dim), (x_max, y_dim), dxfattribs={"layer": "5_DIMENSION", "color": 3})

        span = x_max - x_min
        if span >= 8.0:
            _draw_dxf_arrow(msp, (x_min, y_dim), (-1.0, 0.0), size=2.2)
            _draw_dxf_arrow(msp, (x_max, y_dim), (1.0, 0.0), size=2.2)
            t = msp.add_text(text, dxfattribs={"height": 2.4, "style": "HZ_STYLE", "layer": "6_TEXT"})
            t.set_placement(((x_min + x_max) / 2.0, y_dim + 0.8), align=TextEntityAlignment.BOTTOM_CENTER)
        else:
            _draw_dxf_arrow(msp, (x_min, y_dim), (1.0, 0.0), size=2.0)
            _draw_dxf_arrow(msp, (x_max, y_dim), (-1.0, 0.0), size=2.0)
            msp.add_line((x_min - 3.5, y_dim), (x_min, y_dim), dxfattribs={"layer": "5_DIMENSION", "color": 3})
            msp.add_line((x_max, y_dim), (x_max + 3.5, y_dim), dxfattribs={"layer": "5_DIMENSION", "color": 3})
            t = msp.add_text(text, dxfattribs={"height": 2.1, "style": "HZ_STYLE", "layer": "6_TEXT"})
            t.set_placement(((x_min + x_max) / 2.0, y_dim + 0.8), align=TextEntityAlignment.BOTTOM_CENTER)

    else:  # vertical
        x_dim = p1[0] + dim_offset
        y_min = min(p1[1], p2[1])
        y_max = max(p1[1], p2[1])

        ext_overshoot = 2.0 if dim_offset > 0 else -2.0
        msp.add_line((p1[0], y_min), (x_dim + ext_overshoot, y_min), dxfattribs={"layer": "5_DIMENSION", "color": 3})
        msp.add_line((p2[0], y_max), (x_dim + ext_overshoot, y_max), dxfattribs={"layer": "5_DIMENSION", "color": 3})
        msp.add_line((x_dim, y_min), (x_dim, y_max), dxfattribs={"layer": "5_DIMENSION", "color": 3})

        v_span = y_max - y_min
        if v_span >= 8.0:
            _draw_dxf_arrow(msp, (x_dim, y_min), (0.0, -1.0), size=2.2)
            _draw_dxf_arrow(msp, (x_dim, y_max), (0.0, 1.0), size=2.2)
        else:
            _draw_dxf_arrow(msp, (x_dim, y_min), (0.0, 1.0), size=2.0)
            _draw_dxf_arrow(msp, (x_dim, y_max), (0.0, -1.0), size=2.0)
            msp.add_line((x_dim, y_min - 3.5), (x_dim, y_min), dxfattribs={"layer": "5_DIMENSION", "color": 3})
            msp.add_line((x_dim, y_max), (x_dim, y_max + 3.5), dxfattribs={"layer": "5_DIMENSION", "color": 3})

        t = msp.add_text(text, dxfattribs={"height": 2.5, "style": "HZ_STYLE", "layer": "6_TEXT", "rotation": 90.0})
        t.set_placement((x_dim - 1.2, (y_min + y_max) / 2.0), align=TextEntityAlignment.BOTTOM_CENTER)


def _draw_dxf_optical_table(msp: Any, data: Dict[str, Any], x_start: float = 25.0, y_top: float = 205.0):
    """
    Draw the fixed 17-row Optical Requirements & Tolerances table (X: 25..94) for either
    pure GB/T 13323-2009 or pure ISO 10110, localized in 'zh' or 'en'.
    """
    lang = _normalize_drawing_language(data.get("language", "zh"))
    std = _normalize_drawing_standard(data.get("drawing_standard", "GB/T 13323"))
    tr = _DRAWING_I18N[lang]

    col1_w = 43.0
    col2_w = 26.0
    tbl_w = col1_w + col2_w
    x_mid = x_start + col1_w
    x_end = x_start + tbl_w

    h_top_hdr = 7.5
    h_row = 5.4
    h_part_hdr = 5.5

    row_heights = [h_top_hdr] + [h_row] * 7 + [h_part_hdr] + [h_row] * 8
    y_edges = [y_top]
    for rh in row_heights:
        y_edges.append(y_edges[-1] - rh)
    y_bottom = y_edges[-1]

    msp.add_lwpolyline(
        [(x_start, y_bottom), (x_end, y_bottom), (x_end, y_top), (x_start, y_top)],
        close=True,
        dxfattribs={"layer": "1_TABLE"},
    )
    for yb in y_edges[1:-1]:
        msp.add_line((x_start, yb), (x_end, yb), dxfattribs={"layer": "1_TABLE"})

    msp.add_line((x_mid, y_edges[8]), (x_mid, y_edges[1]), dxfattribs={"layer": "1_TABLE"})
    msp.add_line((x_mid, y_bottom), (x_mid, y_edges[9]), dxfattribs={"layer": "1_TABLE"})

    cx_all = x_start + 0.5 * tbl_w
    cx_c1 = x_start + 0.5 * col1_w
    cx_c2 = x_mid + 0.5 * col2_w

    top_code = str(data.get("table_header_code", tr["default_table_code"]))
    h_tc = _fit_cell_text_height(top_code, tbl_w - 4.0, 2.9, min_h=1.8)
    msp.add_text(
        top_code,
        dxfattribs={"height": h_tc, "style": "GB_SONG", "layer": "6_TEXT", "rotation": 180.0},
    ).set_placement((cx_all, 0.5 * (y_edges[0] + y_edges[1])), align=TextEntityAlignment.MIDDLE_CENTER)

    efl_str = str(data.get("efl_str", "") or "").strip()
    if efl_str not in ("", "-") and not efl_str.endswith("mm"):
        efl_str = f"{efl_str}mm"
    bfl_str = str(data.get("bfl_str", "") or "").strip()
    if bfl_str not in ("", "-") and not bfl_str.endswith("mm"):
        bfl_str = f"{bfl_str}mm"
    if "d0_str" in data and data["d0_str"] is not None:
        d0_str = str(data["d0_str"]).strip()
    else:
        ca_val = float(data.get("ca", 0.0))
        d0_str = f"{ca_val:g}mm" if ca_val > 0 else ""

    if std == "ISO 10110":
        mat_rows: List[Tuple[Any, str]] = [
            ([("△ ", 1.0, 0.0), ("n", 1.0, 0.0), ("d", 0.72, -0.18)], data.get("iso_dnd", "±0.0005")),
            ([("△ ", 1.0, 0.0), ("ν", 1.0, 0.0), ("d", 0.72, -0.18)], data.get("iso_dvd", "±0.5%")),
            (tr["iso_stress"], data.get("iso_0_val", "5 nm/cm")),
            (tr["iso_bubbles"], data.get("iso_1_val", "3×0.16")),
            (tr["iso_inhomog"], data.get("iso_2_val", "1; 2")),
            (tr["iso_absorb"], data.get("absorption", "")),
            (tr["iso_lambda"], data.get("iso_lambda_str", "632.8 nm")),
        ]
        sub_hdr = tr["iso_subhdr"]
        part_rows: List[Tuple[Any, str, bool]] = [
            (tr["iso_form"], data.get("iso_3_val", "3(1/0.5)"), False),
            (tr["iso_rms"], data.get("iso_3_rms", "≤ 0.05 μm"), False),
            (tr["iso_cent"], data.get("iso_4_val", "1'"), False),
            (tr["iso_imp"], data.get("iso_5_val", "3×0.16; L1×0.01"), False),
            (tr["iso_rq"], data.get("iso_rq", "1.0 nm"), False),
            ("f", efl_str, True),
            ([("S", 1.0, 0.0), ("f", 0.72, -0.18)], bfl_str, False),
            ([("D", 1.0, 0.0), ("0", 0.72, -0.18)], d0_str, False),
        ]
    else:
        mat_rows = [
            ([("△ ", 1.0, 0.0), ("n", 1.0, 0.0), ("d", 0.72, -0.18)], data.get("delta_nd", "2C")),
            ([("△(", 1.0, 0.0), ("n", 1.0, 0.0), ("F", 0.68, -0.18), ("-n", 1.0, 0.0), ("C", 0.68, -0.18), (")", 1.0, 0.0)], data.get("delta_nf_nc", "2C")),
            (tr["gbt_homog"], data.get("homogeneity", "")),
            (tr["gbt_stress"], data.get("stress_biref", "")),
            (tr["gbt_absorb"], data.get("absorption", "")),
            (tr["gbt_striae"], data.get("striae", "")),
            (tr["gbt_bubbles"], data.get("bubbles", "")),
        ]
        sub_hdr = tr["gbt_subhdr"]
        part_rows = [
            ("N", data.get("N", "3"), True),
            ("△ N", data.get("delta_N", "0.3"), True),
            ("△ R", data.get("delta_R", "A"), True),
            ("B", data.get("B", "IV"), True),
            ("χ", data.get("wedge_chi", "3'"), True),
            ("f", efl_str, True),
            ([("S", 1.0, 0.0), ("f", 0.72, -0.18)], bfl_str, False),
            ([("D", 1.0, 0.0), ("0", 0.72, -0.18)], d0_str, False),
        ]

    for idx, (lbl, val) in enumerate(mat_rows):
        ym = 0.5 * (y_edges[1 + idx] + y_edges[2 + idx])
        if isinstance(lbl, list):
            _draw_dxf_subscript_text(msp, lbl, cx_c1, ym, base_height=2.55, style="GB_SONG", italic_chars=True)
        else:
            h_lbl = _fit_cell_text_height(lbl, col1_w - 3.0, 2.55, min_h=1.65)
            msp.add_text(lbl, dxfattribs={"height": h_lbl, "style": "GB_SONG", "layer": "6_TEXT"}).set_placement(
                (cx_c1, ym), align=TextEntityAlignment.MIDDLE_CENTER
            )
        if val:
            v_txt = str(val)
            v_h = _fit_cell_text_height(v_txt, col2_w - 2.2, 2.55, min_h=1.5)
            msp.add_text(v_txt, dxfattribs={"height": v_h, "style": "GB_SONG", "layer": "6_TEXT"}).set_placement(
                (cx_c2, ym), align=TextEntityAlignment.MIDDLE_CENTER
            )

    msp.add_text(
        sub_hdr,
        dxfattribs={"height": _fit_cell_text_height(sub_hdr, tbl_w - 4.0, 2.7, 1.8), "style": "GB_SONG", "layer": "6_TEXT"},
    ).set_placement((cx_all, 0.5 * (y_edges[8] + y_edges[9])), align=TextEntityAlignment.MIDDLE_CENTER)

    for idx, (lbl, val, is_oblique) in enumerate(part_rows):
        ym = 0.5 * (y_edges[9 + idx] + y_edges[10 + idx])
        if isinstance(lbl, list):
            _draw_dxf_subscript_text(msp, lbl, cx_c1, ym, base_height=2.55, style="GB_SONG", italic_chars=True)
        else:
            h_lbl = _fit_cell_text_height(lbl, col1_w - 3.0, 2.55, min_h=1.65)
            attrs: Dict[str, Any] = {"height": h_lbl, "style": "GB_SONG", "layer": "6_TEXT"}
            if is_oblique:
                attrs["oblique"] = 12.0
            msp.add_text(lbl, dxfattribs=attrs).set_placement((cx_c1, ym), align=TextEntityAlignment.MIDDLE_CENTER)
        if val:
            v_txt = str(val)
            v_h = _fit_cell_text_height(v_txt, col2_w - 2.2, 2.55, min_h=1.45)
            msp.add_text(v_txt, dxfattribs={"height": v_h, "style": "GB_SONG", "layer": "6_TEXT"}).set_placement(
                (cx_c2, ym), align=TextEntityAlignment.MIDDLE_CENTER
            )


def _draw_dxf_assembly_table(msp: Any, data: Dict[str, Any], x_start: float = 25.0, y_top: float = 205.0):
    """
    Draw top-left System & Optical BOM table for Optical System Assembly
    anchored flush to X=25.0..94.0, localized in 'zh' or 'en'.
    """
    lang = _normalize_drawing_language(data.get("language", "zh"))
    tr = _DRAWING_I18N[lang]

    tbl_w = 69.0
    x_end = x_start + tbl_w
    c1 = x_start + 7.5
    c2 = x_start + 32.0
    c3 = x_start + 61.5

    assembly_elements = data.get("assembly_elements", [])
    bom_labels = data.get("bom_labels") or []
    rows_bom: List[Tuple[str, str, str, str]] = []
    for i_elem, elem in enumerate(assembly_elements):
        e_idx = elem.get("elem_index", 1)
        comps = elem.get("components", [])
        mat_str = "/".join(c.get("material", "") for c in comps)
        if elem.get("bom_label"):
            desc = str(elem["bom_label"])
        elif i_elem < len(bom_labels) and bom_labels[i_elem]:
            desc = str(bom_labels[i_elem])
        elif len(comps) == 1:
            desc = tr["bom_singlet"].format(idx=e_idx)
        elif len(comps) == 2:
            desc = tr["bom_doublet"].format(idx=e_idx)
        else:
            desc = tr["bom_multiplet"].format(idx=e_idx)
        rows_bom.append((str(e_idx), desc, mat_str, "1"))

    if data.get("bom_show_barrel", True):
        barrel_mat = str(data.get("barrel_material") or "6061-T6")
        rows_bom.append((str(len(rows_bom) + 1), tr["bom_barrel"], barrel_mat, "1"))

    h_top_hdr = 8.5
    h_sub_hdr = 6.0
    h_sys_row = 5.5
    h_bom_row = 5.5

    def _fmt_mm(v: Any, digits: int = 2) -> str:
        s = str(v or "-").strip()
        if s in ("", "-", "Not determined"):
            return "-" if s in ("", "-") else s
        raw = s[:-2].strip() if s.endswith("mm") else s
        try:
            num = float(raw)
            return f"{num:.{digits}f}mm"
        except ValueError:
            return s if s.endswith("mm") else f"{s}mm"

    sys_params = [
        (tr["asm_efl"], _fmt_mm(data.get("efl_str", "-"), 2)),
        (tr["asm_totr"], _fmt_mm(data.get("totr_str", "-"), 2)),
        (tr["asm_bfl"], _fmt_mm(data.get("bfl_str", "-"), 2)),
        (tr["asm_fnum"], str(data.get("f_num_str", "-"))),
        (tr["asm_wave"], str(data.get("spectral_range", "-"))),
    ]

    y_cur = y_top
    y_e_tophdr = y_cur - h_top_hdr
    y_e_syshdr = y_e_tophdr - h_sub_hdr
    y_e_sys = y_e_syshdr - len(sys_params) * h_sys_row
    y_e_bomhdr = y_e_sys - h_sub_hdr
    y_e_bom = y_e_bomhdr - len(rows_bom) * h_bom_row

    msp.add_lwpolyline(
        [(x_start, y_e_bom), (x_end, y_e_bom), (x_end, y_top), (x_start, y_top)],
        close=True,
        dxfattribs={"layer": "1_TABLE"},
    )
    cx_all = x_start + 0.5 * tbl_w

    top_code = str(data.get("table_header_code", tr["default_table_code"]))
    msp.add_line((x_start, y_e_tophdr), (x_end, y_e_tophdr), dxfattribs={"layer": "1_TABLE"})
    msp.add_text(
        top_code,
        dxfattribs={"height": _fit_cell_text_height(top_code, tbl_w - 4.0, 2.9, 1.8), "style": "GB_SONG", "layer": "6_TEXT", "rotation": 180.0},
    ).set_placement((cx_all, 0.5 * (y_top + y_e_tophdr)), align=TextEntityAlignment.MIDDLE_CENTER)

    msp.add_line((x_start, y_e_syshdr), (x_end, y_e_syshdr), dxfattribs={"layer": "1_TABLE"})
    msp.add_text(tr["asm_sys_hdr"], dxfattribs={"height": 2.6, "style": "GB_SONG", "layer": "6_TEXT"}).set_placement(
        (cx_all, 0.5 * (y_e_tophdr + y_e_syshdr)), align=TextEntityAlignment.MIDDLE_CENTER
    )

    x_sys_mid = x_start + 33.0
    msp.add_line((x_sys_mid, y_e_sys), (x_sys_mid, y_e_syshdr), dxfattribs={"layer": "1_TABLE"})
    for idx, (p_lbl, p_val) in enumerate(sys_params):
        yr_top = y_e_syshdr - idx * h_sys_row
        yr_bot = yr_top - h_sys_row
        msp.add_line((x_start, yr_bot), (x_end, yr_bot), dxfattribs={"layer": "1_TABLE"})
        ym = 0.5 * (yr_top + yr_bot)
        _add_dxf_fitted_cell_text(
            msp, p_lbl, (0.5 * (x_start + x_sys_mid), ym), (x_sys_mid - x_start) - 2.2, 2.3, style="GB_SONG", min_h=1.50
        )
        _add_dxf_fitted_cell_text(
            msp, p_val, (0.5 * (x_sys_mid + x_end), ym), (x_end - x_sys_mid) - 2.2, 2.25, style="GB_NUM", min_h=1.45
        )

    msp.add_line((x_start, y_e_bomhdr), (x_end, y_e_bomhdr), dxfattribs={"layer": "1_TABLE"})
    msp.add_line((c1, y_e_bom), (c1, y_e_sys), dxfattribs={"layer": "1_TABLE"})
    msp.add_line((c2, y_e_bom), (c2, y_e_sys), dxfattribs={"layer": "1_TABLE"})
    msp.add_line((c3, y_e_bom), (c3, y_e_sys), dxfattribs={"layer": "1_TABLE"})
    ym_bh = 0.5 * (y_e_sys + y_e_bomhdr)
    for title, (xa, xb) in zip(tr["bom_cols"], [(x_start, c1), (c1, c2), (c2, c3), (c3, x_end)]):
        _add_dxf_fitted_cell_text(
            msp, title, (0.5 * (xa + xb), ym_bh), (xb - xa) - 1.4, 2.3, style="GB_SONG", min_h=1.45
        )

    for idx, (it, desc, mat, qty) in enumerate(rows_bom):
        yr_top = y_e_bomhdr - idx * h_bom_row
        yr_bot = yr_top - h_bom_row
        if idx < len(rows_bom) - 1:
            msp.add_line((x_start, yr_bot), (x_end, yr_bot), dxfattribs={"layer": "1_TABLE"})
        ym = 0.5 * (yr_top + yr_bot)
        _add_dxf_fitted_cell_text(msp, it, (0.5 * (x_start + c1), ym), (c1 - x_start) - 1.4, 2.2, style="GB_NUM", min_h=1.50)
        _add_dxf_fitted_cell_text(msp, desc, (0.5 * (c1 + c2), ym), (c2 - c1) - 1.8, 2.1, style="GB_SONG", min_h=1.40)
        _add_dxf_fitted_cell_text(msp, mat, (0.5 * (c2 + c3), ym), (c3 - c2) - 2.0, 2.1, style="GB_NUM", min_h=1.35)
        _add_dxf_fitted_cell_text(msp, qty, (0.5 * (c3 + x_end), ym), (x_end - c3) - 1.4, 2.2, style="GB_NUM", min_h=1.50)


def _draw_dxf_radial_dim_gbt(
    msp: Any,
    p_surf: Tuple[float, float],
    center_paper: Tuple[float, float],
    label: str,
    ext_past_surf: float = 0.0,
    center_dist_cap: float = 28.0,
    show_center_cross: bool = True,
    show_outer_cross: bool = False,
    arrow_from_center_side: bool = True,
    text_offset_t: float = 0.5,
    jog_spec: Optional[Dict[str, Any]] = None,
):
    """
    Draw GB/T 13323 radial dimension with straight or Z-jogged (foreshortened) ray
    aligned to curvature center, hollow CAD arrowhead stopping at base, '+' center mark,
    and upright unsigned R text.
    """
    vx = p_surf[0] - center_paper[0]
    vy = p_surf[1] - center_paper[1]
    dist = math.hypot(vx, vy)
    if dist < 1e-6:
        return
    ux, uy = vx / dist, vy / dist
    dx_c, dy_c = -ux, -uy  # points from surface toward true curvature center

    arrow_sz = 3.2
    txt_h = float(jog_spec.get("text_height", 2.65)) if jog_spec else 2.65
    if jog_spec:
        out_arm = float(jog_spec.get("out_arm", 0.0))
        arm1 = float(jog_spec.get("arm1", 26.0))
        zig_back = float(jog_spec.get("zig_back", -6.0))
        zig_perp = float(jog_spec.get("zig_perp", -3.2))
        arm2 = float(jog_spec.get("arm2", 14.0))
        nx, ny = -dy_c, dx_c

        if out_arm > 0.0:
            est_w = _measure_dxf_text_width(label, txt_h, "GB_NUM") + 4.5
            out_arm = max(out_arm, est_w)
            p_base = _draw_dxf_arrow(msp, p_surf, (dx_c, dy_c), size=arrow_sz)
            p_out = (p_surf[0] + ux * out_arm, p_surf[1] + uy * out_arm)
            msp.add_line(p_out, p_base, dxfattribs={"layer": "5_DIMENSION", "color": 3})
            start_in = p_surf
            p_txt_a, p_txt_b = p_out, p_base
            t_txt = float(jog_spec.get("text_t", 0.45))
        else:
            p_base = _draw_dxf_arrow(msp, p_surf, (ux, uy), size=arrow_sz)
            start_in = p_base
            p_txt_a = None
            p_txt_b = None
            t_txt = float(jog_spec.get("text_t", 0.65))

        p_j0 = (p_surf[0] + dx_c * arm1, p_surf[1] + dy_c * arm1)
        p_j1 = (p_j0[0] + dx_c * zig_back + nx * zig_perp, p_j0[1] + dy_c * zig_back + ny * zig_perp)
        p_cross = (p_j1[0] + dx_c * arm2, p_j1[1] + dy_c * arm2)

        msp.add_line(start_in, p_j0, dxfattribs={"layer": "5_DIMENSION", "color": 3})
        msp.add_line(p_j0, p_j1, dxfattribs={"layer": "5_DIMENSION", "color": 3})
        msp.add_line(p_j1, p_cross, dxfattribs={"layer": "5_DIMENSION", "color": 3})
        if show_center_cross:
            _draw_dxf_center_cross(msp, p_cross, half_size=1.8)

        if p_txt_a is None:
            on_seg = str(jog_spec.get("text_on_seg", "arm1"))
            if on_seg == "arm2":
                p_txt_a, p_txt_b = p_j1, p_cross
            else:
                p_txt_a, p_txt_b = p_surf, p_j0
        p_txt_base = (
            p_txt_a[0] + (p_txt_b[0] - p_txt_a[0]) * t_txt,
            p_txt_a[1] + (p_txt_b[1] - p_txt_a[1]) * t_txt,
        )
    else:
        use_dist = min(dist, center_dist_cap)
        p_cross = (p_surf[0] - ux * use_dist, p_surf[1] - uy * use_dist)
        p_outer = (p_surf[0] + ux * ext_past_surf, p_surf[1] + uy * ext_past_surf)

        arrow_dir = (ux, uy) if arrow_from_center_side else (-ux, -uy)
        p_base = _draw_dxf_arrow(msp, p_surf, arrow_dir, size=arrow_sz)

        if ext_past_surf > 0.5 and use_dist > 0.5:
            if arrow_from_center_side:
                msp.add_line(p_cross, p_base, dxfattribs={"layer": "5_DIMENSION", "color": 3})
                msp.add_line(p_surf, p_outer, dxfattribs={"layer": "5_DIMENSION", "color": 3})
            else:
                msp.add_line(p_cross, p_surf, dxfattribs={"layer": "5_DIMENSION", "color": 3})
                msp.add_line(p_base, p_outer, dxfattribs={"layer": "5_DIMENSION", "color": 3})
        elif ext_past_surf > 0.5:
            msp.add_line(p_base, p_outer, dxfattribs={"layer": "5_DIMENSION", "color": 3})
        else:
            msp.add_line(p_cross, p_base, dxfattribs={"layer": "5_DIMENSION", "color": 3})

        if show_center_cross and use_dist > 2.0:
            _draw_dxf_center_cross(msp, p_cross, half_size=1.8)
        if show_outer_cross and ext_past_surf > 2.0:
            _draw_dxf_center_cross(msp, p_outer, half_size=1.8)

        if ext_past_surf >= 10.0:
            p_txt_base = (p_surf[0] + ux * (ext_past_surf * text_offset_t), p_surf[1] + uy * (ext_past_surf * text_offset_t))
        else:
            t_pos = max(0.18, min(0.82, text_offset_t))
            p_txt_base = (
                p_cross[0] + (p_surf[0] - p_cross[0]) * t_pos,
                p_cross[1] + (p_surf[1] - p_cross[1]) * t_pos,
            )

    ang_deg = math.degrees(math.atan2(uy, ux))
    if ang_deg > 90.0:
        ang_deg -= 180.0
    elif ang_deg <= -90.0:
        ang_deg += 180.0

    ang_r = math.radians(ang_deg)
    tx_n, ty_n = -math.sin(ang_r), math.cos(ang_r)
    p_txt = (p_txt_base[0] + tx_n * 0.9, p_txt_base[1] + ty_n * 0.9)

    t = msp.add_text(
        label,
        dxfattribs={"height": txt_h, "style": "GB_NUM", "layer": "6_TEXT", "rotation": ang_deg},
    )
    t.set_placement(p_txt, align=TextEntityAlignment.BOTTOM_CENTER)


def _draw_dxf_chamfer_callout(
    msp: Any,
    tip: Tuple[float, float],
    angle_deg: float,
    stem_len: float,
    shoulder_len: float,
    prefix: str,
    tol_upper: str = "+0.2",
    tol_lower: str = "0",
    suffix: str = "\u00d745\u00b0",
    show_arrow: bool = False,
):
    """Draw chamfer leader with inline upper/lower tolerance stack (e.g. 8--0.3 +0.2/0 x45 deg)."""
    h_main = 2.65
    h_tol = 1.55

    w_pre = _measure_dxf_text_width(prefix, h_main, "GB_NUM")
    w_top = _measure_dxf_text_width(tol_upper, h_tol, "GB_NUM")
    w_bot = _measure_dxf_text_width(tol_lower, h_tol, "GB_NUM")
    w_tol = max(w_top, w_bot)
    w_suf = _measure_dxf_text_width(suffix, h_main, "GB_NUM")
    has_tol = bool(tol_upper or tol_lower)
    gap_pre = 0.12 if has_tol else 0.0
    gap_post = 0.15 if has_tol else 0.0
    tot_w = w_pre + gap_pre + w_tol + gap_post + w_suf

    rad = math.radians(angle_deg)
    p2 = (tip[0] + stem_len * math.cos(rad), tip[1] + stem_len * math.sin(rad))
    dir_sign = 1.0 if math.cos(rad) >= 0 else -1.0
    sh_use = max(shoulder_len, tot_w + 3.5)
    p3 = (p2[0] + dir_sign * sh_use, p2[1])

    start_pt = _draw_dxf_arrow(msp, tip, (-math.cos(rad), -math.sin(rad)), size=2.4) if show_arrow else tip
    msp.add_line(start_pt, p2, dxfattribs={"layer": "6_TEXT", "color": 7})
    msp.add_line(p2, p3, dxfattribs={"layer": "6_TEXT", "color": 7})

    cx = 0.5 * (p2[0] + p3[0])
    y_line = p2[1] + 0.75
    x_cur = cx - 0.5 * tot_w

    msp.add_text(prefix, dxfattribs={"height": h_main, "style": "GB_NUM", "layer": "6_TEXT"}).set_placement(
        (x_cur, y_line), align=TextEntityAlignment.BOTTOM_LEFT
    )
    x_cur += w_pre + gap_pre

    if has_tol:
        cx_tol = x_cur + 0.5 * w_tol
        if tol_upper:
            msp.add_text(tol_upper, dxfattribs={"height": h_tol, "style": "GB_NUM", "layer": "6_TEXT"}).set_placement(
                (cx_tol, y_line + 2.00), align=TextEntityAlignment.BOTTOM_CENTER
            )
        if tol_lower:
            x_low = cx_tol + (0.32 if (tol_upper.startswith("+") and len(tol_upper) > len(tol_lower)) else 0.0)
            msp.add_text(tol_lower, dxfattribs={"height": h_tol, "style": "GB_NUM", "layer": "6_TEXT"}).set_placement(
                (x_low, y_line - 0.10), align=TextEntityAlignment.BOTTOM_CENTER
            )
        x_cur += w_tol + gap_post

    msp.add_text(suffix, dxfattribs={"height": h_main, "style": "GB_NUM", "layer": "6_TEXT"}).set_placement(
        (x_cur, y_line), align=TextEntityAlignment.BOTTOM_LEFT
    )


def _draw_dxf_linear_dim_gbt(
    msp: Any,
    p1: Tuple[float, float],
    p2: Tuple[float, float],
    y_dim: float,
    text: str,
    shoulder_side: Optional[str] = None,
    shoulder_len: float = 13.0,
    shoulder_anchor_x: Optional[float] = None,
    internal_arrows: Optional[bool] = None,
    draw_ext1: bool = True,
    draw_ext2: bool = True,
    draw_span_line: bool = True,
    text_height: float = 2.65,
):
    """
    Draw horizontal linear dimension cleanly with extension lines from anchor points
    to y_dim, inside/outside hollow CAD arrows, optional shoulder extension, and zero 'mm' suffix.
    """
    if p1[0] <= p2[0]:
        xa, ya = p1
        xb, yb = p2
    else:
        xa, ya = p2
        xb, yb = p1

    overshoot = 2.2 if y_dim >= ya else -2.2
    if draw_ext1:
        msp.add_line((xa, ya), (xa, y_dim + overshoot), dxfattribs={"layer": "5_DIMENSION", "color": 3})
    if draw_ext2:
        msp.add_line((xb, yb), (xb, y_dim + overshoot), dxfattribs={"layer": "5_DIMENSION", "color": 3})

    span = xb - xa
    if internal_arrows is None:
        internal_arrows = span >= 12.5

    if internal_arrows:
        pa = _draw_dxf_arrow(msp, (xa, y_dim), (-1.0, 0.0), size=3.2)
        pb = _draw_dxf_arrow(msp, (xb, y_dim), (1.0, 0.0), size=3.2)
        if draw_span_line and pb[0] > pa[0]:
            msp.add_line(pa, pb, dxfattribs={"layer": "5_DIMENSION", "color": 3})
    else:
        if draw_span_line and span > 0.1:
            msp.add_line((xa, y_dim), (xb, y_dim), dxfattribs={"layer": "5_DIMENSION", "color": 3})
        pa = _draw_dxf_arrow(msp, (xa, y_dim), (1.0, 0.0), size=3.2)
        pb = _draw_dxf_arrow(msp, (xb, y_dim), (-1.0, 0.0), size=3.2)
        msp.add_line((xa - 4.8, y_dim), pa, dxfattribs={"layer": "5_DIMENSION", "color": 3})
        msp.add_line(pb, (xb + 4.8, y_dim), dxfattribs={"layer": "5_DIMENSION", "color": 3})

    txt_h = float(text_height)
    est_text_w = max(_measure_dxf_text_width(text, txt_h, "GB_NUM"), _autocad_safe_text_width(text, txt_h, 1.0))
    arrow_clear = 5.0 if not internal_arrows else 1.5
    sh_pad = 5.6 if not internal_arrows else 3.5
    if shoulder_side == "left":
        anchor_l = xa if shoulder_anchor_x is None else min(xa, shoulder_anchor_x)
        sh_eff = max(shoulder_len, est_text_w + sh_pad)
        x_end = anchor_l - sh_eff
        start_sh = (xa - 4.8) if not internal_arrows else xa
        if x_end < start_sh:
            msp.add_line((x_end, y_dim), (start_sh, y_dim), dxfattribs={"layer": "5_DIMENSION", "color": 3})
        cx_txt = min(anchor_l - arrow_clear - 0.5 * est_text_w, 0.5 * (x_end + min(anchor_l, start_sh)))
        msp.add_text(text, dxfattribs={"height": txt_h, "style": "GB_NUM", "layer": "6_TEXT"}).set_placement(
            (cx_txt, y_dim + 0.65), align=TextEntityAlignment.BOTTOM_CENTER
        )
    elif shoulder_side == "right":
        anchor_r = xb if shoulder_anchor_x is None else max(xb, shoulder_anchor_x)
        sh_eff = max(shoulder_len, est_text_w + sh_pad)
        x_end = anchor_r + sh_eff
        start_sh = (xb + 4.8) if not internal_arrows else xb
        if x_end > start_sh:
            msp.add_line((start_sh, y_dim), (x_end, y_dim), dxfattribs={"layer": "5_DIMENSION", "color": 3})
        cx_txt = max(anchor_r + arrow_clear + 0.5 * est_text_w, 0.5 * (max(anchor_r, start_sh) + x_end))
        msp.add_text(text, dxfattribs={"height": txt_h, "style": "GB_NUM", "layer": "6_TEXT"}).set_placement(
            (cx_txt, y_dim + 0.65), align=TextEntityAlignment.BOTTOM_CENTER
        )
    else:
        msp.add_text(text, dxfattribs={"height": txt_h, "style": "GB_NUM", "layer": "6_TEXT"}).set_placement(
            (0.5 * (xa + xb), y_dim + 0.65), align=TextEntityAlignment.BOTTOM_CENTER
        )


def _draw_dxf_vertical_od_dim(
    msp: Any,
    x_top: float,
    x_bot: float,
    y_bot: float,
    y_top: float,
    x_dim: float,
    od_main: str,
    od_tol: str = "-0.05",
):
    """Draw vertical OD dimension (rotated 90 deg, main number + deviation flanking axis cleanly)."""
    ext_over = 2.4 if x_dim >= max(x_top, x_bot) else -2.4
    msp.add_line((x_bot, y_bot), (x_dim + ext_over, y_bot), dxfattribs={"layer": "5_DIMENSION", "color": 3})
    msp.add_line((x_top, y_top), (x_dim + ext_over, y_top), dxfattribs={"layer": "5_DIMENSION", "color": 3})
    pb = _draw_dxf_arrow(msp, (x_dim, y_bot), (0.0, -1.0), size=3.4)
    pt = _draw_dxf_arrow(msp, (x_dim, y_top), (0.0, 1.0), size=3.4)
    msp.add_line(pb, pt, dxfattribs={"layer": "5_DIMENSION", "color": 3})

    y_lo, y_hi = min(y_bot, y_top), max(y_bot, y_top)
    span = y_hi - y_lo
    y_mid = 0.5 * (y_lo + y_hi)
    if od_tol:
        h_main = 2.75
        h_tol = 1.60
        w_main = max(_measure_dxf_text_width(od_main, h_main, "GB_NUM"), _autocad_safe_text_width(od_main, h_main))
        devs = [d.strip() for d in str(od_tol).split("/")] if "/" in str(od_tol) else [str(od_tol)]
        w_tol = max(
            max(_measure_dxf_text_width(dv, h_tol, "GB_NUM"), _autocad_safe_text_width(dv, h_tol))
            for dv in devs[:2]
        )
        if (
            span >= w_main + w_tol + 6.5
            and (y_mid - 1.2 - w_main >= y_lo + 0.8)
            and (y_mid + 1.2 + w_tol <= y_hi - 0.8)
        ):
            msp.add_text(
                od_main,
                dxfattribs={"height": h_main, "style": "GB_NUM", "layer": "6_TEXT", "rotation": 90.0},
            ).set_placement((x_dim - 1.0, y_mid - 1.2), align=TextEntityAlignment.RIGHT)
            # "upper/lower" (e.g. "0/-0.02") drawn as two stacked limit deviations with >= 1.65x line pitch
            for d_i, dev in enumerate(devs[:2]):
                x_dev = x_dim - 0.90 - (2.65 * (len(devs[:2]) - 1 - d_i))
                msp.add_text(
                    dev,
                    dxfattribs={"height": h_tol, "style": "GB_NUM", "layer": "6_TEXT", "rotation": 90.0},
                ).set_placement((x_dev, y_mid + 1.2), align=TextEntityAlignment.LEFT)
        else:
            # Tight span: center main label cleanly inside extension lines, place limit deviations above top arrow
            h_fit = 2.5 if span >= 22.0 else 2.3
            t_main = msp.add_text(
                od_main,
                dxfattribs={"height": h_fit, "style": "GB_NUM", "layer": "6_TEXT", "rotation": 90.0},
            )
            t_main.set_placement((x_dim - 0.95, y_mid), align=TextEntityAlignment.CENTER)
            if ezdxf_bbox is not None:
                eb_m = ezdxf_bbox.extents([t_main], fast=False)
                h_text = (eb_m.extmax.y - eb_m.extmin.y) if eb_m.has_data else _measure_dxf_text_width(od_main, h_fit, "GB_NUM")
            else:
                h_text = _measure_dxf_text_width(od_main, h_fit, "GB_NUM")
            max_inner = max(4.0, span - 1.4)
            if h_text > max_inner and h_text > 1e-6:
                t_main.dxf.height = max(1.60, h_fit * (max_inner / h_text))
                t_main.set_placement((x_dim - 0.95, y_mid), align=TextEntityAlignment.CENTER)
            h_tol_tight = 1.55
            w_tol_tight = max(
                max(_measure_dxf_text_width(dv, h_tol_tight, "GB_NUM"), _autocad_safe_text_width(dv, h_tol_tight))
                for dv in devs[:2]
            )
            msp.add_line((x_dim, y_hi), (x_dim, y_hi + w_tol_tight + 3.2), dxfattribs={"layer": "5_DIMENSION", "color": 3})
            for d_i, dev in enumerate(devs[:2]):
                x_dev = x_dim - 0.90 - (2.55 * (len(devs[:2]) - 1 - d_i))
                msp.add_text(
                    dev,
                    dxfattribs={"height": h_tol_tight, "style": "GB_NUM", "layer": "6_TEXT", "rotation": 90.0},
                ).set_placement((x_dev, y_hi + 1.8), align=TextEntityAlignment.LEFT)
    else:
        msp.add_text(
            od_main,
            dxfattribs={"height": 2.6, "style": "GB_NUM", "layer": "6_TEXT", "rotation": 90.0},
        ).set_placement((x_dim - 0.8, y_mid), align=TextEntityAlignment.BOTTOM_CENTER)


_GDT_SYMBOL_ALIASES: Dict[str, str] = {
    "CONCENTRIC": "CONCENTRIC",
    "COAXIAL": "CONCENTRIC",
    "◎": "CONCENTRIC",
    "⌖": "CONCENTRIC",
    "CYLINDRICITY": "CYLINDRICITY",
    "⌭": "CYLINDRICITY",
    "PARALLEL": "PARALLEL",
    "PARALLELISM": "PARALLEL",
    "∥": "PARALLEL",
    "PERPENDICULAR": "PERPENDICULAR",
    "PERPENDICULARITY": "PERPENDICULAR",
    "⊥": "PERPENDICULAR",
    "RUNOUT": "RUNOUT",
    "CIRCULAR_RUNOUT": "RUNOUT",
    "↗": "RUNOUT",
    "TOTAL_RUNOUT": "TOTAL_RUNOUT",
    "↗↗": "TOTAL_RUNOUT",
    "CIRCULARITY": "CIRCULARITY",
    "○": "CIRCULARITY",
    "FLATNESS": "FLATNESS",
    "⏥": "FLATNESS",
}
_GDT_DATUM_REQUIRED = {"CONCENTRIC", "PARALLEL", "PERPENDICULAR", "RUNOUT", "TOTAL_RUNOUT"}
_GDT_DATUM_FORBIDDEN = {"CYLINDRICITY", "CIRCULARITY", "FLATNESS"}


def _draw_dxf_gdt_frame(
    msp: Any,
    x_left: float,
    y_mid: float,
    symbol: str,
    tol: str,
    datum: Optional[str] = None,
    anchor_pt: Optional[Tuple[float, float]] = None,
    arrow_tip: bool = True,
    h: float = 4.8,
    w_sym: float = 5.4,
) -> Tuple[float, float, float, float]:
    """
    Draw GB/T 1182-2018 feature control frame with pure CAD vector characteristic symbols
    (font-independent; never emits unsupported Unicode like U+232D / U+2316 into DXF TEXT).
    Returns frame bounding box (x0, y0, x1, y1).
    """
    sym_key = _GDT_SYMBOL_ALIASES.get(str(symbol or "").strip().upper()) or _GDT_SYMBOL_ALIASES.get(
        str(symbol or "").strip()
    )
    if sym_key is None:
        raise ValueError(f"Unsupported GD&T symbol {symbol!r}.")
    datum_clean = str(datum).strip().upper() if datum is not None else ""
    if sym_key in _GDT_DATUM_REQUIRED and not datum_clean:
        raise ValueError(f"GB/T 1182 requires a datum reference for {sym_key}.")
    if sym_key in _GDT_DATUM_FORBIDDEN and datum_clean:
        raise ValueError(f"GB/T 1182 forbids a datum reference on form tolerance {sym_key}.")

    tol_clean = str(tol or "").replace("Ø", "Φ").strip()
    w_tol = max(13.0, _measure_dxf_text_width(tol_clean, 2.25, "GB_NUM") + 3.2)
    w_dat = 5.2 if datum_clean else 0.0
    w_all = w_sym + w_tol + w_dat
    y0, y1 = y_mid - 0.5 * h, y_mid + 0.5 * h

    msp.add_lwpolyline(
        [(x_left, y0), (x_left + w_all, y0), (x_left + w_all, y1), (x_left, y1)],
        close=True,
        dxfattribs={"layer": "5_DIMENSION", "color": 3},
    )
    msp.add_line((x_left + w_sym, y0), (x_left + w_sym, y1), dxfattribs={"layer": "5_DIMENSION", "color": 3})
    if datum_clean:
        msp.add_line(
            (x_left + w_sym + w_tol, y0),
            (x_left + w_sym + w_tol, y1),
            dxfattribs={"layer": "5_DIMENSION", "color": 3},
        )

    cx, cy = x_left + 0.5 * w_sym, y_mid
    slant_tan = math.tan(math.radians(60.0))

    if sym_key == "CONCENTRIC":
        msp.add_circle((cx, cy), 1.38, dxfattribs={"layer": "5_DIMENSION", "color": 3})
        msp.add_circle((cx, cy), 0.66, dxfattribs={"layer": "5_DIMENSION", "color": 3})
    elif sym_key == "CYLINDRICITY":
        msp.add_circle((cx, cy), 0.88, dxfattribs={"layer": "5_DIMENSION", "color": 3})
        dy_c = 1.32
        dx_c = dy_c / slant_tan
        for sgn in (-1.0, 1.0):
            x_off = sgn * 1.12
            msp.add_line(
                (cx + x_off - dx_c, cy - dy_c),
                (cx + x_off + dx_c, cy + dy_c),
                dxfattribs={"layer": "5_DIMENSION", "color": 3},
            )
    elif sym_key == "CIRCULARITY":
        msp.add_circle((cx, cy), 1.25, dxfattribs={"layer": "5_DIMENSION", "color": 3})
    elif sym_key == "FLATNESS":
        msp.add_lwpolyline(
            [(cx - 1.45, cy - 0.85), (cx + 0.55, cy - 0.85), (cx + 1.45, cy + 0.85), (cx - 0.55, cy + 0.85)],
            close=True,
            dxfattribs={"layer": "5_DIMENSION", "color": 3},
        )
    elif sym_key == "PARALLEL":
        dy_p = 1.32
        dx_p = dy_p / slant_tan
        for sgn in (-1.0, 1.0):
            x_off = sgn * 0.68
            msp.add_line(
                (cx + x_off - dx_p, cy - dy_p),
                (cx + x_off + dx_p, cy + dy_p),
                dxfattribs={"layer": "5_DIMENSION", "color": 3},
            )
    elif sym_key == "PERPENDICULAR":
        msp.add_line((cx - 1.35, cy - 1.20), (cx + 1.35, cy - 1.20), dxfattribs={"layer": "5_DIMENSION", "color": 3})
        msp.add_line((cx, cy - 1.20), (cx, cy + 1.30), dxfattribs={"layer": "5_DIMENSION", "color": 3})
    elif sym_key in ("RUNOUT", "TOTAL_RUNOUT"):
        def _draw_runout_arrow(p_start: Tuple[float, float], p_end: Tuple[float, float]) -> None:
            msp.add_line(p_start, p_end, dxfattribs={"layer": "5_DIMENSION", "color": 3})
            vx, vy = p_end[0] - p_start[0], p_end[1] - p_start[1]
            ang_a = math.atan2(vy, vx)
            barb_len = 0.85
            for b_off in (math.radians(155.0), math.radians(-155.0)):
                msp.add_line(
                    p_end,
                    (p_end[0] + barb_len * math.cos(ang_a + b_off), p_end[1] + barb_len * math.sin(ang_a + b_off)),
                    dxfattribs={"layer": "5_DIMENSION", "color": 3},
                )

        if sym_key == "RUNOUT":
            _draw_runout_arrow((cx - 0.80, cy - 1.25), (cx + 0.75, cy + 1.25))
        else:
            msp.add_line((cx - 1.35, cy - 1.25), (cx + 0.35, cy - 1.25), dxfattribs={"layer": "5_DIMENSION", "color": 3})
            _draw_runout_arrow((cx - 1.35, cy - 1.25), (cx - 0.15, cy + 1.25))
            _draw_runout_arrow((cx + 0.35, cy - 1.25), (cx + 1.55, cy + 1.25))

    msp.add_text(tol_clean, dxfattribs={"height": 2.25, "style": "GB_NUM", "layer": "6_TEXT"}).set_placement(
        (x_left + w_sym + 0.5 * w_tol, y_mid), align=TextEntityAlignment.MIDDLE_CENTER
    )
    if datum_clean:
        msp.add_text(datum_clean, dxfattribs={"height": 2.25, "style": "GB_NUM", "layer": "6_TEXT"}).set_placement(
            (x_left + w_sym + w_tol + 0.5 * w_dat, y_mid), align=TextEntityAlignment.MIDDLE_CENTER
        )

    if anchor_pt is not None:
        ax, ay = float(anchor_pt[0]), float(anchor_pt[1])
        if ax < x_left - 0.05:
            p_conn = (x_left, y_mid)
            p_elbow = (ax, y_mid)
        elif ax > x_left + w_all + 0.05:
            p_conn = (x_left + w_all, y_mid)
            p_elbow = (ax, y_mid)
        else:
            p_conn = (0.5 * (x_left + x_left + w_all), y1 if ay >= y_mid else y0)
            p_elbow = (p_conn[0], ay) if abs(ay - p_conn[1]) > 0.1 else p_conn

        if math.hypot(p_elbow[0] - p_conn[0], p_elbow[1] - p_conn[1]) > 0.05:
            msp.add_line(p_conn, p_elbow, dxfattribs={"layer": "5_DIMENSION", "color": 3})
            last_pt = p_elbow
        else:
            last_pt = p_conn
        dx_a, dy_a = ax - last_pt[0], ay - last_pt[1]
        if math.hypot(dx_a, dy_a) > 0.05:
            end_pt = _draw_dxf_arrow(msp, (ax, ay), (dx_a, dy_a), size=2.4) if arrow_tip else (ax, ay)
            msp.add_line(last_pt, end_pt, dxfattribs={"layer": "5_DIMENSION", "color": 3})

    return (x_left, y0, x_left + w_all, y1)


def _draw_dxf_datum_flag(
    msp: Any,
    tip: Tuple[float, float],
    letter: str,
    direction: str = "down",
    stem_len: float = 5.6,
    box_size: float = 4.5,
) -> Tuple[float, float, float, float]:
    """
    Draw GB/T 1182-2018 solid datum triangle + stem + square boxed letter in 4 directions
    ('up', 'down', 'left', 'right'). Returns datum square bbox (bx0, by0, bx1, by1).
    """
    d_norm = str(direction or "down").strip().lower()
    dirs = {"down": (0.0, -1.0), "up": (0.0, 1.0), "left": (-1.0, 0.0), "right": (1.0, 0.0)}
    if d_norm not in dirs:
        raise ValueError(f"Unsupported datum flag direction {direction!r}; expected one of {tuple(dirs)}.")
    let = str(letter or "").strip().upper()
    if not re.match(r"^[A-Z]$", let):
        raise ValueError(f"Datum letter must be a single uppercase A-Z, got {letter!r}.")

    ux, uy = dirs[d_norm]
    px, py = -uy, ux
    x, y = float(tip[0]), float(tip[1])
    tri_h = 2.1
    half_base = 1.3
    tri = [
        (x - px * half_base, y - py * half_base),
        (x + px * half_base, y + py * half_base),
        (x + ux * tri_h, y + uy * tri_h),
    ]
    h_t = msp.add_hatch(color=7, dxfattribs={"layer": "5_DIMENSION"})
    h_t.set_solid_fill(color=7)
    h_t.paths.add_polyline_path(tri, is_closed=True)

    p_apex = (x + ux * tri_h, y + uy * tri_h)
    p_stem_end = (x + ux * stem_len, y + uy * stem_len)
    msp.add_line(p_apex, p_stem_end, dxfattribs={"layer": "5_DIMENSION", "color": 3})

    bcx = p_stem_end[0] + ux * (0.5 * box_size)
    bcy = p_stem_end[1] + uy * (0.5 * box_size)
    half_b = 0.5 * box_size
    bx0, by0, bx1, by1 = bcx - half_b, bcy - half_b, bcx + half_b, bcy + half_b
    msp.add_lwpolyline(
        [(bx0, by0), (bx1, by0), (bx1, by1), (bx0, by1)],
        close=True,
        dxfattribs={"layer": "5_DIMENSION", "color": 3},
    )
    msp.add_text(let, dxfattribs={"height": 2.35, "style": "GB_NUM", "layer": "6_TEXT"}).set_placement(
        (bcx, bcy), align=TextEntityAlignment.MIDDLE_CENTER
    )
    return (bx0, by0, bx1, by1)


def _dxf_seg_intersects_box(
    p1: Tuple[float, float],
    p2: Tuple[float, float],
    bx0: float,
    by0: float,
    bx1: float,
    by1: float,
) -> bool:
    """Liang-Barsky 2D segment-vs-AABB intersection test."""
    x1, y1 = float(p1[0]), float(p1[1])
    x2, y2 = float(p2[0]), float(p2[1])
    if max(x1, x2) < bx0 or min(x1, x2) > bx1 or max(y1, y2) < by0 or min(y1, y2) > by1:
        return False
    dx, dy = x2 - x1, y2 - y1
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x1 - bx0), (dx, bx1 - x1), (-dy, y1 - by0), (dy, by1 - y1)):
        if abs(p) < 1e-12:
            if q < 0.0:
                return False
        else:
            r = q / p
            if p < 0.0:
                if r > t1:
                    return False
                if r > t0:
                    t0 = r
            else:
                if r < t0:
                    return False
                if r < t1:
                    t1 = r
    return t0 <= t1


def _postprocess_dxf_anti_collision(doc: Any) -> None:
    """
    Post-process DXF modelspace prior to save:
      1) Split horizontal 3_AXIS centerlines where 6_TEXT labels cross the centerline;
      2) Shift tilted radial R* labels colliding with 2_CONTOUR / 5_DIMENSION polylines
         along their ray direction and extend the matching radial dimension line.
    """
    if ezdxf_bbox is None:
        return
    msp = doc.modelspace()
    cache = ezdxf_bbox.Cache()

    # 1. Split horizontal 3_AXIS centerlines around intersecting 6_TEXT bounding boxes
    axis_lines = [
        e for e in list(msp)
        if e.dxftype() == "LINE"
        and e.dxf.layer == "3_AXIS"
        and abs(float(e.dxf.start.y) - float(e.dxf.end.y)) < 1e-4
        and abs(float(e.dxf.end.x) - float(e.dxf.start.x)) > 5.0
    ]
    if axis_lines:
        txt_boxes: List[Tuple[float, float, float, float]] = []
        for e in msp:
            if e.dxftype() in ("TEXT", "MTEXT") and e.dxf.layer == "6_TEXT":
                eb = ezdxf_bbox.extents([e], fast=False, cache=cache)
                if eb.has_data:
                    txt_boxes.append((eb.extmin.x - 1.0, eb.extmin.y - 0.4, eb.extmax.x + 1.0, eb.extmax.y + 0.4))
        for ax in axis_lines:
            ay = float(ax.dxf.start.y)
            ax0, ax1 = sorted((float(ax.dxf.start.x), float(ax.dxf.end.x)))
            cuts = [(bx0, bx1) for bx0, by0, bx1, by1 in txt_boxes if by0 <= ay <= by1 and bx1 > ax0 and bx0 < ax1]
            if not cuts:
                continue
            cuts.sort()
            merged: List[Tuple[float, float]] = []
            for c0, c1 in cuts:
                if merged and c0 <= merged[-1][1]:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], c1))
                else:
                    merged.append((c0, c1))
            segs_keep: List[Tuple[float, float]] = []
            cur = ax0
            for c0, c1 in merged:
                if c0 - cur > 1.0:
                    segs_keep.append((cur, min(c0, ax1)))
                cur = max(cur, c1)
            if ax1 - cur > 1.0:
                segs_keep.append((cur, ax1))
            attribs = {"layer": "3_AXIS", "color": getattr(ax.dxf, "color", 1)}
            msp.delete_entity(ax)
            for s0, s1 in segs_keep:
                msp.add_line((s0, ay), (s1, ay), dxfattribs=attribs)

    # 2. Shift any tilted radial R<radius> text whose bbox hits contour/arrowhead away along its ray
    obs_segs: List[Tuple[Tuple[float, float], Tuple[float, float]]] = []
    for e in msp:
        if e.dxftype() == "LWPOLYLINE" and e.dxf.layer in ("0_VISIBLE", "2_CONTOUR", "5_DIMENSION"):
            pts = [(float(p[0]), float(p[1])) for p in e.get_points()]
            if e.closed and len(pts) > 1:
                pts = pts + [pts[0]]
            for a, b in zip(pts, pts[1:]):
                obs_segs.append((a, b))

    for e in msp:
        if e.dxftype() != "TEXT" or e.dxf.layer != "6_TEXT":
            continue
        t = e.dxf.text.strip()
        rot = float(getattr(e.dxf, "rotation", 0.0))
        if not re.match(r"^R\d", t) or not (1.0 < abs(rot) < 89.0):
            continue
        eb = ezdxf_bbox.extents([e], fast=False, cache=cache)
        if not eb.has_data:
            continue
        hit_xs = [
            0.5 * (a[0] + b[0])
            for a, b in obs_segs
            if _dxf_seg_intersects_box(a, b, eb.extmin.x - 0.1, eb.extmin.y - 0.1, eb.extmax.x + 0.1, eb.extmax.y + 0.1)
        ]
        if not hit_xs:
            continue
        ux, uy = math.cos(math.radians(rot)), math.sin(math.radians(rot))
        if ux < 0.0:
            ux, uy = -ux, -uy
        align_mode, p_al, _ = e.get_placement()
        hit_cx = sum(hit_xs) / len(hit_xs)
        sgn = -1.0 if hit_cx >= float(p_al[0]) else 1.0
        shift = 6.2 * sgn
        new_x = float(p_al[0]) + shift * ux
        new_y = float(p_al[1]) + shift * uy
        e.set_placement((new_x, new_y), align=align_mode)
        for le in msp:
            if le.dxftype() != "LINE" or le.dxf.layer != "5_DIMENSION":
                continue
            sx, sy = float(le.dxf.start.x), float(le.dxf.start.y)
            ex, ey = float(le.dxf.end.x), float(le.dxf.end.y)
            llen = math.hypot(ex - sx, ey - sy)
            if llen < 6.0:
                continue
            lux, luy = (ex - sx) / llen, (ey - sy) / llen
            if abs(lux * ux + luy * uy) < 0.998:
                continue
            perp = abs((float(p_al[0]) - sx) * luy - (float(p_al[1]) - sy) * lux)
            if perp > 3.0:
                continue
            if sx <= ex:
                if new_x - 6.8 < sx:
                    le.dxf.start = (sx - 6.5 * ux, sy - 6.5 * uy, 0.0)
            else:
                if new_x - 6.8 < ex:
                    le.dxf.end = (ex - 6.5 * ux, ey - 6.5 * uy, 0.0)


_FORBIDDEN_DRAWING_CHATTER = (
    "已取消", "取消", "删除", "无用", "做法A", "做法B", "做法 A", "做法 B",
    "方案A", "方案B", "方案 A", "方案 B", "原方案", "原设计", "原图纸", "初版", "旧版",
    "无倒扣", "无轴向倒扣", "防卡滞", "消除锐角",
    "Drop-in", "drop-in", "Option A", "Option B", "Practice B", "Practices-B", "Practice-B",
    "cancelled", "canceled",
)


def audit_dxf_drawing_collisions(dxf_path: str) -> Dict[str, Any]:
    """
    Automated DXF geometry/annotation collision & production-blueprint purity gate checking:
      - leader_shoulder_overhang
      - contour_collision (0_VISIBLE / 2_CONTOUR)
      - table_collision (1_TABLE)
      - axis_cross (3_AXIS)
      - centering_tick_collision (left GB/T centering tick at X=28.5, Y=105)
      - invalid_hatch_angle
      - border_overflow
      - balloon_leader_cross
      - unprofessional_note_chatter
      - mechanical_optical_roughness
      - callout_dim_crossing
      - radius_leader_crossing
      - roughness_leader_collision
      - iso286_fit_deviation_mismatch
      - gdt_missing_datum_reference / gdt_unexpected_datum_on_form
      - gdt_missing_datum_flag / gdt_duplicate_datum_letter
      - gdt_table_view_mismatch
      - gdt_datum_attachment_invalid
      - mechanical_missing_cylindricity
      - axial_dimension_chain_unclosed / axial_dimension_chain_overconstrained
    """
    if not EZDXF_AVAILABLE or ezdxf is None or ezdxf_bbox is None:
        return {"status": "error", "file": os.path.basename(dxf_path), "issue_count": 1, "issues": [{"type": "dependency", "text": "", "detail": "ezdxf unavailable"}]}

    doc = ezdxf.readfile(dxf_path)
    msp = doc.modelspace()
    cache = ezdxf_bbox.Cache()

    texts: List[Tuple[str, str, Tuple[float, float, float, float], float]] = []
    cad_text_records: List[Tuple[str, str, Tuple[float, float, float, float], float, float]] = []
    segs_by_layer: Dict[str, List[Tuple[Tuple[float, float], Tuple[float, float]]]] = {}
    diag_leader_stems: List[Tuple[Tuple[float, float], Tuple[float, float], str]] = []
    horiz_cands: List[Tuple[Tuple[float, float], Tuple[float, float], str]] = []
    issues: List[Dict[str, Any]] = []

    # 0. AutoCAD font compatibility gate: forbid .ttc TrueType Collection styles (AutoCAD drops .ttc to wide txt.shx)
    for st in doc.styles:
        st_font = str(getattr(st.dxf, "font", "") or "").strip()
        if st_font.lower().endswith(".ttc"):
            issues.append({
                "type": "autocad_ttc_font",
                "text": str(st.dxf.name),
                "detail": f"DXF style {st.dxf.name!r} uses .ttc collection font {st_font!r}, unsupported in AutoCAD (falls back to wide txt.shx); use a single-file .ttf font",
            })

    def _add_seg(lay: str, p1: Tuple[float, float], p2: Tuple[float, float]) -> None:
        segs_by_layer.setdefault(lay, []).append((p1, p2))
        if lay in ("4_LEADER", "5_DIMENSION", "6_TEXT"):
            dx = abs(p2[0] - p1[0])
            dy = abs(p2[1] - p1[1])
            seg_len = math.hypot(dx, dy)
            if dy < 0.05 and dx >= 4.0:
                horiz_cands.append((p1, p2, lay))
            elif seg_len >= 4.0:
                ang = math.degrees(math.atan2(dy, dx))
                if 10.0 <= ang <= 80.0:
                    diag_leader_stems.append((p1, p2, lay))

    for e in msp:
        tp = e.dxftype()
        lay = str(getattr(e.dxf, "layer", ""))
        if tp in ("TEXT", "MTEXT"):
            raw = e.dxf.text if tp == "TEXT" else e.plain_text()
            if not raw.strip():
                continue
            eb = ezdxf_bbox.extents([e], fast=False, cache=cache)
            if eb.has_data:
                rot = float(getattr(e.dxf, "rotation", 0.0)) if tp == "TEXT" else 0.0
                box = (eb.extmin.x, eb.extmin.y, eb.extmax.x, eb.extmax.y)
                texts.append((raw, lay, box, rot))
                h_ent = float(getattr(e.dxf, "height", 2.0)) if tp == "TEXT" else float(getattr(e.dxf, "char_height", 2.0))
                w_fac = float(getattr(e.dxf, "width", 1.0)) if tp == "TEXT" else 1.0
                safe_w = _autocad_safe_text_width(raw, h_ent, w_fac)
                cx_e, cy_e = 0.5 * (box[0] + box[2]), 0.5 * (box[1] + box[3])
                if abs(rot % 180.0) <= 2.0:
                    hw = max(0.5 * (box[2] - box[0]), 0.5 * safe_w)
                    hh = max(0.5 * (box[3] - box[1]), 0.52 * h_ent)
                    cad_box = (cx_e - hw, cy_e - hh, cx_e + hw, cy_e + hh)
                elif abs((rot % 180.0) - 90.0) <= 2.0:
                    hh = max(0.5 * (box[3] - box[1]), 0.5 * safe_w)
                    hw = max(0.5 * (box[2] - box[0]), 0.58 * h_ent)
                    cad_box = (cx_e - hw, cy_e - hh, cx_e + hw, cy_e + hh)
                else:
                    cad_box = box
                cad_text_records.append((raw, lay, cad_box, rot, h_ent))
        elif tp == "LINE":
            _add_seg(lay, (float(e.dxf.start.x), float(e.dxf.start.y)), (float(e.dxf.end.x), float(e.dxf.end.y)))
        elif tp == "LWPOLYLINE":
            pts = [(float(p[0]), float(p[1])) for p in e.get_points()]
            if e.closed and len(pts) > 1:
                pts = pts + [pts[0]]
            for a, b in zip(pts, pts[1:]):
                _add_seg(lay, a, b)

    # Identify leader shoulders: all 4_LEADER horizontal segs + 5_DIMENSION/6_TEXT horizontal segs meeting a diagonal stem
    shoulders: List[Tuple[float, float, float]] = []
    for p1, p2, lay in horiz_cands:
        sx1, sx2 = sorted((p1[0], p2[0]))
        sy = 0.5 * (p1[1] + p2[1])
        if lay == "4_LEADER":
            shoulders.append((sx1, sx2, sy))
            continue
        connected = False
        for d1, d2, _ in diag_leader_stems:
            for ep in ((sx1, sy), (sx2, sy)):
                if math.hypot(d1[0] - ep[0], d1[1] - ep[1]) < 0.25 or math.hypot(d2[0] - ep[0], d2[1] - ep[1]) < 0.25:
                    connected = True
                    break
            if connected:
                break
        if connected:
            shoulders.append((sx1, sx2, sy))

    for idx_t, (raw, lay, (x1, y1, x2, y2), rot) in enumerate(texts):
        cx1, cy1, cx2, cy2 = cad_text_records[idx_t][2]
        # 1. Leader shoulder overhang
        if abs(rot) <= 1.0 and not (y1 > 190.0 and x1 > 270.0):
            for sx1, sx2, sy in shoulders:
                if (0.0 <= y1 - sy <= 2.2) or (0.0 <= sy - y2 <= 2.2):
                    if min(x2, sx2) - max(x1, sx1) > 2.0:
                        if x1 < sx1 - 0.6 or x2 > sx2 + 0.6:
                            issues.append({
                                "type": "leader_shoulder_overhang",
                                "text": raw,
                                "detail": f"x=[{x1:.2f},{x2:.2f}] overhangs shoulder [{sx1:.2f},{sx2:.2f}] at y={sy:.2f}",
                            })

        # 2. Contour collision (0_VISIBLE / 2_CONTOUR)
        for c_lay in ("0_VISIBLE", "2_CONTOUR"):
            for p1, p2 in segs_by_layer.get(c_lay, ()):
                if _dxf_seg_intersects_box(p1, p2, x1 - 0.05, y1 - 0.05, x2 + 0.05, y2 + 0.05):
                    issues.append({
                        "type": "contour_collision",
                        "text": raw,
                        "detail": f"intersects {c_lay} segment {p1}->{p2}",
                    })
                    break

        # 3. Table line crossing interior of 6_TEXT bbox (1_TABLE), checked under AutoCAD-safe text width
        if cx2 - cx1 > 0.5 and cy2 - cy1 > 0.5:
            for p1, p2 in segs_by_layer.get("1_TABLE", ()):
                if _dxf_seg_intersects_box(p1, p2, cx1 + 0.25, cy1 + 0.25, cx2 - 0.25, cy2 - 0.25):
                    issues.append({
                        "type": "table_collision",
                        "text": raw,
                        "detail": f"crosses 1_TABLE line {p1}->{p2} (AutoCAD-safe box [{cx1:.2f},{cx2:.2f}])",
                    })
                    break

        # 4. Centerline crossing interior of 6_TEXT bbox (3_AXIS)
        if x2 - x1 > 0.4 and y2 - y1 > 0.7:
            for p1, p2 in segs_by_layer.get("3_AXIS", ()):
                if _dxf_seg_intersects_box(p1, p2, x1 + 0.2, y1 + 0.35, x2 - 0.2, y2 - 0.35):
                    issues.append({
                        "type": "axis_cross",
                        "text": raw,
                        "detail": f"crossed by 3_AXIS centerline {p1}->{p2}",
                    })
                    break

        # 5. Left GB/T 14689 centering tick collision (X=28.5, Y=105)
        in_top_left_table = (x1 >= 23.0 and x2 <= 122.0 and y1 >= 115.0)
        if not in_top_left_table and x1 < 29.5 and y2 > 103.5 and y1 < 106.5:
            issues.append({
                "type": "centering_tick_collision",
                "text": raw,
                "detail": f"touches left centering tick x=[{x1:.2f},{x2:.2f}] y=[{y1:.2f},{y2:.2f}]",
            })

    # 5b. AutoCAD-safe text-vs-text overlap check (catches stacked rotated tolerances & crowded callouts)
    for i in range(len(cad_text_records)):
        r_a, lay_a, (ax1, ay1, ax2, ay2), rot_a, _ = cad_text_records[i]
        if lay_a != "6_TEXT":
            continue
        for j in range(i + 1, len(cad_text_records)):
            r_b, lay_b, (bx1, by1, bx2, by2), rot_b, _ = cad_text_records[j]
            if lay_b != "6_TEXT":
                continue
            ov_x = min(ax2, bx2) - max(ax1, bx1)
            ov_y = min(ay2, by2) - max(ay1, by1)
            if ov_x > 0.15 and ov_y > 0.15:
                issues.append({
                    "type": "text_text_overlap",
                    "text": f"{r_a} / {r_b}",
                    "detail": f"AutoCAD-safe text boxes overlap by ({ov_x:.2f} x {ov_y:.2f} mm)",
                })

    # 5c. Vertical 5_DIMENSION extension line crossing interior of horizontal dimension text
    vert_dim_exts = [
        (p1, p2)
        for p1, p2 in segs_by_layer.get("5_DIMENSION", ())
        if abs(p1[0] - p2[0]) < 0.05 and abs(p1[1] - p2[1]) >= 5.0
    ]
    for r_t, lay_t, (tx1, ty1, tx2, ty2), rot_t, _ in cad_text_records:
        if lay_t != "6_TEXT" or abs(rot_t % 180.0) > 2.0:
            continue
        if tx1 < 98.0 or ty1 < 56.0 or ty2 > 186.0:
            continue
        if tx2 - tx1 < 3.5:
            continue
        for p1, p2 in vert_dim_exts:
            if _dxf_seg_intersects_box(p1, p2, tx1 + 0.35, ty1 + 0.25, tx2 - 0.35, ty2 - 0.25):
                issues.append({
                    "type": "dim_extension_text_collision",
                    "text": r_t,
                    "detail": f"horizontal dim text [{tx1:.2f},{tx2:.2f}] crossed by vertical 5_DIMENSION line x={p1[0]:.2f}",
                })
                break

    # 6. Invalid ANSI31 hatch angle (passing raw 45/135 produces vertical 90° or horizontal 0° hatching)
    for e in msp:
        if e.dxftype() == "HATCH":
            pat_name = str(getattr(e.dxf, "pattern_name", "") or "").upper()
            if pat_name == "ANSI31":
                ang = float(getattr(e.dxf, "pattern_angle", 0.0))
                if abs((ang % 90.0) - 45.0) < 5.0:
                    issues.append({
                        "type": "invalid_hatch_angle",
                        "text": "ANSI31",
                        "detail": f"ANSI31 raw pattern angle={ang:.1f} renders illegal vertical/horizontal lines; use _draw_dxf_metal_hatch",
                    })

    # 6b. Frame right/top border overflow for 6_TEXT (inner frame X=25..292, Y=5..205)
    for raw, lay, (x1, y1, x2, y2), rot in texts:
        in_tb_title = (x1 >= 242.0 and y2 <= 54.0)
        x_lim = 291.9 if in_tb_title else 291.4
        if lay == "6_TEXT" and x1 >= 21.0 and (x2 > x_lim or y2 > 204.4):
            issues.append({
                "type": "border_overflow",
                "text": raw,
                "detail": f"text box [{x1:.2f},{y1:.2f},{x2:.2f},{y2:.2f}] crosses inner A4 frame [25..292, 5..205]",
            })

    # 7. Balloon leader crossings (leader vs leader OR leader crossing horizontal dimension span lines)
    def _proper_seg_intersect(a1: Tuple[float, float], a2: Tuple[float, float], b1: Tuple[float, float], b2: Tuple[float, float]) -> bool:
        ax, ay = a2[0] - a1[0], a2[1] - a1[1]
        bx, by = b2[0] - b1[0], b2[1] - b1[1]
        den = ax * by - ay * bx
        if abs(den) < 1e-9:
            return False
        dx, dy = b1[0] - a1[0], b1[1] - a1[1]
        t = (dx * by - dy * bx) / den
        u = (dx * ay - dy * ax) / den
        return (0.02 < t < 0.98) and (0.02 < u < 0.98)

    bal_circles: List[Tuple[Tuple[float, float], float]] = []
    dot_circles: List[Tuple[float, float]] = []
    dim_lines_5: List[Tuple[Tuple[float, float], Tuple[float, float]]] = []
    for e in msp:
        if str(getattr(e.dxf, "layer", "")) != "5_DIMENSION":
            continue
        if e.dxftype() == "CIRCLE":
            cc = (float(e.dxf.center.x), float(e.dxf.center.y))
            rr = float(e.dxf.radius)
            if 2.5 <= rr <= 3.6:
                bal_circles.append((cc, rr))
            elif 0.3 <= rr <= 0.9:
                dot_circles.append(cc)
        elif e.dxftype() == "LINE":
            dim_lines_5.append((
                (float(e.dxf.start.x), float(e.dxf.start.y)),
                (float(e.dxf.end.x), float(e.dxf.end.y)),
            ))

    bal_leaders: List[Tuple[Tuple[float, float], Tuple[float, float]]] = []
    other_horiz_dims: List[Tuple[Tuple[float, float], Tuple[float, float]]] = []
    for s_pt, e_pt in dim_lines_5:
        on_bal_s = any(abs(math.hypot(s_pt[0] - c[0], s_pt[1] - c[1]) - r) < 0.25 for c, r in bal_circles)
        on_bal_e = any(abs(math.hypot(e_pt[0] - c[0], e_pt[1] - c[1]) - r) < 0.25 for c, r in bal_circles)
        on_dot_s = any(math.hypot(s_pt[0] - d[0], s_pt[1] - d[1]) < 0.25 for d in dot_circles)
        on_dot_e = any(math.hypot(e_pt[0] - d[0], e_pt[1] - d[1]) < 0.25 for d in dot_circles)
        if (on_bal_s and on_dot_e) or (on_bal_e and on_dot_s):
            bal_leaders.append((s_pt, e_pt))
        elif abs(s_pt[1] - e_pt[1]) < 0.05 and abs(s_pt[0] - e_pt[0]) >= 6.0:
            other_horiz_dims.append((s_pt, e_pt))

    for i in range(len(bal_leaders)):
        for j in range(i + 1, len(bal_leaders)):
            if _proper_seg_intersect(bal_leaders[i][0], bal_leaders[i][1], bal_leaders[j][0], bal_leaders[j][1]):
                issues.append({
                    "type": "balloon_leader_cross",
                    "text": "balloon",
                    "detail": f"balloon leader {bal_leaders[i]} crosses {bal_leaders[j]}",
                })
        for hd in other_horiz_dims:
            if _proper_seg_intersect(bal_leaders[i][0], bal_leaders[i][1], hd[0], hd[1]):
                issues.append({
                    "type": "balloon_leader_cross",
                    "text": "balloon",
                    "detail": f"balloon leader {bal_leaders[i]} crosses dimension span line {hd}",
                })

    # 8. Production-blueprint hygiene: forbid canceled-feature/revision-history chatter
    for raw, _, _, _ in texts:
        for tok in _FORBIDDEN_DRAWING_CHATTER:
            if tok in raw:
                issues.append({
                    "type": "unprofessional_note_chatter",
                    "text": raw,
                    "detail": f"contains non-production revision/chatter token {tok!r}",
                })
                break

    # 9. Mechanical drawing template purity: forbid optical 0.05 roughness and "光学材料" header
    bname_upper = os.path.basename(dxf_path).upper()
    mech_keywords = ("主镜筒", "调心内框", "阶梯隔圈", "定心套筒", "前压圈", "后压圈", "机械总装", "6061-T6", "黄铜")
    is_mechanical_dwg = ("-M" in bname_upper) or any(
        any(kw in raw for kw in mech_keywords)
        for raw, _, (x1, y1, x2, y2), _ in texts
        if (x1 >= 200.0 and y2 <= 54.0) or y1 >= 188.0
    )
    if is_mechanical_dwg:
        for raw, _, (x1, y1, x2, y2), _ in texts:
            rs = raw.strip()
            if rs == "0.05" and x1 > 270.0 and y1 > 188.0:
                issues.append({
                    "type": "mechanical_optical_roughness",
                    "text": rs,
                    "detail": "mechanical drawing carries optical '0.05' top-right roughness instead of '3.2'",
                })
            elif rs == "光学材料":
                issues.append({
                    "type": "mechanical_optical_roughness",
                    "text": rs,
                    "detail": "mechanical part drawing carries '光学材料' title-block header instead of '材料'",
                })

    # 12. Local surface roughness symbols (identify first so we don't treat their 60-deg leg as a callout stem)
    rough_segs: List[Tuple[Tuple[float, float], Tuple[float, float]]] = []
    rough_text_boxes: List[Tuple[float, float, float, float]] = []
    cand_r = []
    for lay_r in ("5_DIMENSION", "6_TEXT"):
        for p1, p2 in segs_by_layer.get(lay_r, ()):
            llen = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
            if 1.5 <= llen <= 9.5:
                cand_r.append((p1, p2, llen))
    for p1, p2, l1 in cand_r:
        ang1 = math.degrees(math.atan2(p2[1] - p1[1], p2[0] - p1[0]))
        if not (112.0 <= ang1 <= 128.0):
            continue
        x0, y0 = p1
        if x0 > 270.0 and y0 > 188.0:
            continue
        # Look for matching ~60 deg extended right leg starting at the same tip (x0, y0)
        for q1, q2, l2 in cand_r:
            if math.hypot(q1[0] - x0, q1[1] - y0) < 0.25:
                ang2 = math.degrees(math.atan2(q2[1] - q1[1], q2[0] - q1[0]))
                if 52.0 <= ang2 <= 68.0 and l2 >= l1 * 1.3:
                    rough_segs.extend([(p1, p2), (q1, q2), (p2, (x0 + (p2[1] - y0) / math.sqrt(3.0), p2[1]))])
                    # Record actual Ra value text bbox if present near the top bar
                    for _, lay_t, (tx1, ty1, tx2, ty2), _ in texts:
                        if lay_t == "6_TEXT" and (x0 - 6.0 <= tx2 <= q2[0] + 2.0) and (p2[1] - 0.5 <= ty1 <= q2[1] + 2.5):
                            rough_text_boxes.append((tx1 - 0.3, ty1 - 0.2, tx2 + 0.3, ty2 + 0.2))
                    break

    rough_seg_set = set(rough_segs)

    # Identify diagonal callout leader stems connected to a horizontal shoulder (exclude roughness strokes)
    callout_stems: List[Tuple[Tuple[float, float], Tuple[float, float]]] = []
    for d1, d2, _ in diag_leader_stems:
        if (d1, d2) in rough_seg_set or (d2, d1) in rough_seg_set:
            continue
        if any(
            (math.hypot(d1[0] - ep[0], d1[1] - ep[1]) < 0.25 or math.hypot(d2[0] - ep[0], d2[1] - ep[1]) < 0.25)
            for sx1, sx2, sy in shoulders
            for ep in ((sx1, sy), (sx2, sy))
        ):
            callout_stems.append((d1, d2))

    # Linear dimension horizontal span lines (exclude leader shoulders & vertical-OD extension lines)
    linear_dim_spans = []
    for s_pt, e_pt in other_horiz_dims:
        hy = 0.5 * (s_pt[1] + e_pt[1])
        hx1, hx2 = sorted((s_pt[0], e_pt[0]))
        if any(
            abs(hy - sy) < 0.1 and min(hx2, sx2) - max(hx1, sx1) > 1.0
            for sx1, sx2, sy in shoulders
        ):
            continue
        has_dim_text_above = any(
            abs(rot) <= 1.0
            and lay == "6_TEXT"
            and (0.0 <= ty1 - hy <= 2.2)
            and min(hx2, tx2) - max(hx1, tx1) > 1.0
            for _, lay, (tx1, ty1, tx2, ty2), rot in texts
        )
        if has_dim_text_above:
            linear_dim_spans.append((s_pt, e_pt))

    # 10. Callout leader crossing horizontal linear dimension span lines
    for cs_a, cs_b in callout_stems:
        for ds_a, ds_b in linear_dim_spans:
            if _proper_seg_intersect(cs_a, cs_b, ds_a, ds_b):
                issues.append({
                    "type": "callout_dim_crossing",
                    "text": "leader",
                    "detail": f"callout stem {(cs_a, cs_b)} crosses linear dimension line {(ds_a, ds_b)}",
                })

    # 11. Slanted R<radius> radial dimension lines crossing each other
    rad_labels = [
        (idx, raw.strip(), (0.5 * (x1 + x2), 0.5 * (y1 + y2)), rot)
        for idx, (raw, _, (x1, y1, x2, y2), rot) in enumerate(texts)
        if re.match(r"^R\d", raw.strip()) and 1.0 < abs(rot) < 89.0
    ]
    rad_segs_by_label: Dict[int, List[Tuple[Tuple[float, float], Tuple[float, float]]]] = {}
    for s_pt, e_pt in dim_lines_5:
        llen = math.hypot(e_pt[0] - s_pt[0], e_pt[1] - s_pt[1])
        if llen < 6.0:
            continue
        lux, luy = (e_pt[0] - s_pt[0]) / llen, (e_pt[1] - s_pt[1]) / llen
        for l_idx, _, (cx, cy), rot in rad_labels:
            ux, uy = math.cos(math.radians(rot)), math.sin(math.radians(rot))
            if abs(lux * ux + luy * uy) < 0.992:
                continue
            perp = abs((cx - s_pt[0]) * luy - (cy - s_pt[1]) * lux)
            if perp <= 3.5:
                rad_segs_by_label.setdefault(l_idx, []).append((s_pt, e_pt))
                break

    rad_keys = sorted(rad_segs_by_label.keys())
    for i in range(len(rad_keys)):
        for j in range(i + 1, len(rad_keys)):
            for sa in rad_segs_by_label[rad_keys[i]]:
                for sb in rad_segs_by_label[rad_keys[j]]:
                    if _proper_seg_intersect(sa[0], sa[1], sb[0], sb[1]):
                        issues.append({
                            "type": "radius_leader_crossing",
                            "text": "R",
                            "detail": f"radial dimension lines {sa} and {sb} cross each other",
                        })

    # 12b. Local surface roughness symbols colliding with callout leader stems/shoulders

    for rs_a, rs_b in rough_segs:
        for cs_a, cs_b in callout_stems:
            if _proper_seg_intersect(rs_a, rs_b, cs_a, cs_b):
                issues.append({
                    "type": "roughness_leader_collision",
                    "text": "Ra",
                    "detail": f"roughness symbol stroke {(rs_a, rs_b)} crosses callout stem {(cs_a, cs_b)}",
                })
        for sx1, sx2, sy in shoulders:
            if _proper_seg_intersect(rs_a, rs_b, (sx1, sy), (sx2, sy)):
                issues.append({
                    "type": "roughness_leader_collision",
                    "text": "Ra",
                    "detail": f"roughness symbol stroke {(rs_a, rs_b)} crosses shoulder {((sx1, sy), (sx2, sy))}",
                })
    for rb in rough_text_boxes:
        for cs_a, cs_b in callout_stems:
            if _dxf_seg_intersects_box(cs_a, cs_b, *rb):
                issues.append({
                    "type": "roughness_leader_collision",
                    "text": "Ra",
                    "detail": f"callout stem {(cs_a, cs_b)} intrudes roughness value box {rb}",
                })

    # 13. ISO 286-2 fit-vs-deviation consistency (inline and rotated vertical OD/ID dimensions)
    fit_inline_re_a = re.compile(
        r"[ΦØ]\s*(\d+(?:\.\d+)?)\s*(H[5-8]|h[5-7]|g[56]|f[67])\s*[\(（]\s*([+-]?\d+(?:\.\d+)?)\s*/\s*([+-]?\d+(?:\.\d+)?)\s*[\)）]"
    )
    fit_inline_re_b = re.compile(
        r"[ΦØ]\s*(\d+(?:\.\d+)?)\s*[\(（]\s*([+-]?\d+(?:\.\d+)?)\s*/\s*([+-]?\d+(?:\.\d+)?)\s*[\)）]\s*[\(（]\s*(H[5-8]|h[5-7]|g[56]|f[67])(?![0-9A-Za-z])"
    )
    vert_fit_main_re = re.compile(r"^[ΦØ]\s*(\d+(?:\.\d+)?)\s+(H[5-8]|h[5-7]|g[56]|f[67])$")
    vert_dev_re = re.compile(r"^[+-]?\d+(?:\.\d+)?$")

    vert_dev_cands: List[Tuple[str, float, float, float, float, float]] = []
    for raw, lay, (tx1, ty1, tx2, ty2), rot in texts:
        rs = raw.strip()
        for m in fit_inline_re_a.finditer(rs):
            nom, fcls, u_s, l_s = float(m.group(1)), m.group(2), float(m.group(3)), float(m.group(4))
            try:
                chk = validate_iso286_fit_notation(nom, fcls, u_s, l_s)
                if not chk["valid"]:
                    issues.append({"type": "iso286_fit_deviation_mismatch", "text": rs, "detail": chk["detail"]})
            except ValueError:
                pass
        for m in fit_inline_re_b.finditer(rs):
            nom, u_s, l_s, fcls = float(m.group(1)), float(m.group(2)), float(m.group(3)), m.group(4)
            try:
                chk = validate_iso286_fit_notation(nom, fcls, u_s, l_s)
                if not chk["valid"]:
                    issues.append({"type": "iso286_fit_deviation_mismatch", "text": rs, "detail": chk["detail"]})
            except ValueError:
                pass
        if lay == "6_TEXT" and abs(abs(rot) - 90.0) < 2.0 and vert_dev_re.match(rs):
            vert_dev_cands.append((rs, tx1, ty1, tx2, ty2, 0.5 * (tx1 + tx2)))

    for raw, lay, (mx1, my1, mx2, my2), rot in texts:
        rs = raw.strip()
        if lay != "6_TEXT" or abs(abs(rot) - 90.0) >= 2.0:
            continue
        m_main = vert_fit_main_re.match(rs)
        if not m_main:
            continue
        nom, fcls = float(m_main.group(1)), m_main.group(2)
        near_devs = [
            d for d in vert_dev_cands
            if (mx1 - 4.5 <= d[5] <= mx2 + 4.0) and (my1 - 1.5 <= d[2] <= my2 + 28.0)
        ]
        best_pair = None
        best_dist = 1e9
        for i_d in range(len(near_devs)):
            for j_d in range(i_d + 1, len(near_devs)):
                da, db = near_devs[i_d], near_devs[j_d]
                if abs(da[2] - db[2]) <= 1.2 and 0.8 <= abs(da[5] - db[5]) <= 4.2:
                    dist_y = abs(0.5 * (da[2] + db[2]) - my2)
                    if dist_y < best_dist:
                        best_dist = dist_y
                        best_pair = (da, db) if da[5] <= db[5] else (db, da)
        if best_pair is not None:
            up_val, lo_val = float(best_pair[0][0]), float(best_pair[1][0])
            try:
                chk = validate_iso286_fit_notation(nom, fcls, up_val, lo_val)
                if not chk["valid"]:
                    issues.append({
                        "type": "iso286_fit_deviation_mismatch",
                        "text": f"{rs} ({best_pair[0][0]}/{best_pair[1][0]})",
                        "detail": chk["detail"],
                    })
            except ValueError:
                pass

    # 14. GB/T 1182 GD&T feature control frames & datum flag completeness / attachment / table sync
    dim_circles: List[Tuple[float, float, float]] = []
    dim_hatches_tri: List[Tuple[Tuple[float, float], Tuple[float, float]]] = []
    gdt_frames: List[Dict[str, Any]] = []
    datum_flags: List[Dict[str, Any]] = []
    raw_dim_lines: List[Tuple[Tuple[float, float], Tuple[float, float]]] = []
    raw_dim_polys: List[Tuple[List[Tuple[float, float]], bool]] = []

    for e in msp:
        if str(getattr(e.dxf, "layer", "")) != "5_DIMENSION":
            continue
        tp = e.dxftype()
        if tp == "CIRCLE":
            dim_circles.append((float(e.dxf.center.x), float(e.dxf.center.y), float(e.dxf.radius)))
        elif tp == "LINE":
            raw_dim_lines.append((
                (float(e.dxf.start.x), float(e.dxf.start.y)),
                (float(e.dxf.end.x), float(e.dxf.end.y)),
            ))
        elif tp == "LWPOLYLINE":
            pts = [(float(p[0]), float(p[1])) for p in e.get_points()]
            raw_dim_polys.append((pts, bool(e.closed)))
        elif tp == "HATCH":
            for path in e.paths:
                verts = getattr(path, "vertices", None)
                if verts and len(verts) == 3:
                    vpts = [(float(v[0]), float(v[1])) for v in verts]
                    # Solid datum triangle: identify base midpoint & apex by side lengths
                    lens = [
                        (math.hypot(vpts[1][0] - vpts[2][0], vpts[1][1] - vpts[2][1]), vpts[0], vpts[1], vpts[2]),
                        (math.hypot(vpts[0][0] - vpts[2][0], vpts[0][1] - vpts[2][1]), vpts[1], vpts[0], vpts[2]),
                        (math.hypot(vpts[0][0] - vpts[1][0], vpts[0][1] - vpts[1][1]), vpts[2], vpts[0], vpts[1]),
                    ]
                    lens.sort(key=lambda it: abs(it[0] - 2.6))
                    # All 3 edges are ~2.4..2.8; true base has the two equal legs meeting at apex
                    e_pairs = [
                        (abs(math.hypot(vpts[1][0] - vpts[0][0], vpts[1][1] - vpts[0][1]) - math.hypot(vpts[2][0] - vpts[0][0], vpts[2][1] - vpts[0][1])), vpts[0], vpts[1], vpts[2]),
                        (abs(math.hypot(vpts[0][0] - vpts[1][0], vpts[0][1] - vpts[1][1]) - math.hypot(vpts[2][0] - vpts[1][0], vpts[2][1] - vpts[1][1])), vpts[1], vpts[0], vpts[2]),
                        (abs(math.hypot(vpts[0][0] - vpts[2][0], vpts[0][1] - vpts[2][1]) - math.hypot(vpts[1][0] - vpts[2][0], vpts[1][1] - vpts[2][1])), vpts[2], vpts[0], vpts[1]),
                    ]
                    e_pairs.sort(key=lambda it: it[0])
                    _, apex, b1, b2 = e_pairs[0]
                    base_mid = (0.5 * (b1[0] + b2[0]), 0.5 * (b1[1] + b2[1]))
                    dim_hatches_tri.append((base_mid, apex))

    gdt_frame_boxes: List[Tuple[float, float, float, float]] = []
    for pts, is_closed in raw_dim_polys:
        if not is_closed or len(pts) < 4:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        fx0, fx1, fy0, fy1 = min(xs), max(xs), min(ys), max(ys)
        fw, fh = fx1 - fx0, fy1 - fy0
        uxs = {round(x, 2) for x in xs}
        uys = {round(y, 2) for y in ys}
        if len(uxs) != 2 or len(uys) != 2:
            continue

        # Detect GD&T frame
        if 3.5 <= fh <= 7.0 and fw >= 14.0:
            divs = sorted(
                0.5 * (p1[0] + p2[0])
                for p1, p2 in raw_dim_lines
                if abs(p1[0] - p2[0]) < 0.05
                and fx0 + 2.5 <= p1[0] <= fx1 - 2.5
                and abs(min(p1[1], p2[1]) - fy0) < 0.2
                and abs(max(p1[1], p2[1]) - fy1) < 0.2
            )
            if divs and (divs[0] - fx0) <= 7.5:
                gdt_frame_boxes.append((fx0, fy0, fx1, fy1))
                sx1 = divs[0]
                sym_type = "UNKNOWN"
                # 1. Text fallback inside symbol cell
                for raw, lay, (tx1, ty1, tx2, ty2), _ in texts:
                    tcx, tcy = 0.5 * (tx1 + tx2), 0.5 * (ty1 + ty2)
                    if fx0 - 0.2 <= tcx <= sx1 + 0.2 and fy0 - 0.2 <= tcy <= fy1 + 0.2:
                        rs_t = raw.strip()
                        if rs_t in _GDT_SYMBOL_ALIASES:
                            sym_type = _GDT_SYMBOL_ALIASES[rs_t]
                            break
                # 2. Vector primitive classifier inside symbol cell
                if sym_type == "UNKNOWN":
                    in_circ = [c for c in dim_circles if fx0 + 0.2 <= c[0] <= sx1 - 0.2 and fy0 + 0.2 <= c[1] <= fy1 - 0.2 and c[2] <= 2.2]
                    in_lines = [
                        (p1, p2)
                        for p1, p2 in raw_dim_lines
                        if fx0 + 0.15 <= min(p1[0], p2[0]) and max(p1[0], p2[0]) <= sx1 - 0.15
                        and fy0 + 0.15 <= min(p1[1], p2[1]) and max(p1[1], p2[1]) <= fy1 - 0.15
                    ]
                    in_polys = [
                        p_in for p_in, cl_in in raw_dim_polys
                        if cl_in and len(p_in) >= 4
                        and fx0 + 0.15 <= min(p[0] for p in p_in) and max(p[0] for p in p_in) <= sx1 - 0.15
                        and fy0 + 0.15 <= min(p[1] for p in p_in) and max(p[1] for p in p_in) <= fy1 - 0.15
                    ]
                    horiz_in = [l for l in in_lines if abs(l[0][1] - l[1][1]) < 0.25 and abs(l[0][0] - l[1][0]) >= 1.0]
                    vert_in = [l for l in in_lines if abs(l[0][0] - l[1][0]) < 0.25 and abs(l[0][1] - l[1][1]) >= 1.0]
                    slant_in = [
                        l for l in in_lines
                        if math.hypot(l[1][0] - l[0][0], l[1][1] - l[0][1]) >= 1.4
                        and 35.0 <= math.degrees(math.atan2(abs(l[1][1] - l[0][1]), abs(l[1][0] - l[0][0]))) <= 85.0
                    ]
                    barb_in = [l for l in in_lines if math.hypot(l[1][0] - l[0][0], l[1][1] - l[0][1]) < 1.2]
                    if len(in_circ) >= 2:
                        sym_type = "CONCENTRIC"
                    elif len(in_circ) == 1 and len(slant_in) >= 2:
                        sym_type = "CYLINDRICITY"
                    elif len(in_circ) == 1:
                        sym_type = "CIRCULARITY"
                    elif len(in_polys) >= 1:
                        sym_type = "FLATNESS"
                    elif len(horiz_in) >= 1 and len(vert_in) >= 1 and not slant_in:
                        sym_type = "PERPENDICULAR"
                    elif len(horiz_in) >= 1 and len(slant_in) >= 2:
                        sym_type = "TOTAL_RUNOUT"
                    elif len(slant_in) >= 2 and not barb_in:
                        sym_type = "PARALLEL"
                    elif len(slant_in) >= 1:
                        sym_type = "RUNOUT"

                datum_ref = ""
                if len(divs) >= 2:
                    dx0 = divs[1]
                    for raw, lay, (tx1, ty1, tx2, ty2), _ in texts:
                        tcx, tcy = 0.5 * (tx1 + tx2), 0.5 * (ty1 + ty2)
                        if dx0 - 0.2 <= tcx <= fx1 + 0.2 and fy0 - 0.2 <= tcy <= fy1 + 0.2:
                            datum_ref = raw.strip().upper()
                            break

                gdt_frames.append({
                    "sym": sym_type,
                    "datum": datum_ref,
                    "bbox": (fx0, fy0, fx1, fy1),
                })

                if sym_type in _GDT_DATUM_REQUIRED and not datum_ref:
                    issues.append({
                        "type": "gdt_missing_datum_reference",
                        "text": sym_type,
                        "detail": f"GD&T {sym_type} frame at ({fx0:.1f},{fy0:.1f}) lacks required datum reference",
                    })
                elif sym_type in _GDT_DATUM_FORBIDDEN and datum_ref:
                    issues.append({
                        "type": "gdt_unexpected_datum_on_form",
                        "text": f"{sym_type} {datum_ref}",
                        "detail": f"form tolerance {sym_type} must not reference datum {datum_ref!r}",
                    })

        # Detect datum square box
        elif 3.5 <= fw <= 6.5 and 3.5 <= fh <= 6.5 and abs(fw - fh) <= 0.6:
            enc_let = ""
            for raw, lay, (tx1, ty1, tx2, ty2), _ in texts:
                tcx, tcy = 0.5 * (tx1 + tx2), 0.5 * (ty1 + ty2)
                if fx0 <= tcx <= fx1 and fy0 <= tcy <= fy1 and re.match(r"^[A-Z]$", raw.strip()):
                    enc_let = raw.strip()
                    break
            if enc_let:
                bcx, bcy = 0.5 * (fx0 + fx1), 0.5 * (fy0 + fy1)
                mids = [(bcx, fy0), (bcx, fy1), (fx0, bcy), (fx1, bcy)]
                tip_xy: Optional[Tuple[float, float]] = None
                for p1, p2 in raw_dim_lines:
                    for ep, oth in ((p1, p2), (p2, p1)):
                        if any(math.hypot(ep[0] - mp[0], ep[1] - mp[1]) < 0.35 for mp in mids):
                            for bmid, apex in dim_hatches_tri:
                                if math.hypot(oth[0] - apex[0], oth[1] - apex[1]) < 0.65:
                                    tip_xy = bmid
                                    break
                        if tip_xy is not None:
                            break
                    if tip_xy is not None:
                        break
                dir_flag = "unknown"
                if tip_xy is not None:
                    vx, vy = bcx - tip_xy[0], bcy - tip_xy[1]
                    if abs(vy) >= abs(vx):
                        dir_flag = "up" if vy > 0 else "down"
                    else:
                        dir_flag = "right" if vx > 0 else "left"
                datum_flags.append({
                    "letter": enc_let,
                    "tip": tip_xy,
                    "direction": dir_flag,
                    "center": (bcx, bcy),
                })

    seen_datums: Dict[str, List[Dict[str, Any]]] = {}
    for df in datum_flags:
        seen_datums.setdefault(df["letter"], []).append(df)
    for let, lst in seen_datums.items():
        if len(lst) > 1:
            issues.append({
                "type": "gdt_duplicate_datum_letter",
                "text": let,
                "detail": f"datum letter {let!r} is defined {len(lst)} times on the same drawing",
            })

    for gf in gdt_frames:
        dref = gf["datum"]
        if dref and dref not in seen_datums:
            issues.append({
                "type": "gdt_missing_datum_flag",
                "text": f"{gf['sym']} {dref}",
                "detail": f"GD&T frame {gf['sym']} references datum {dref!r}, which has no datum triangle flag on drawing",
            })

    # Table-vs-view GD&T consistency on single mechanical part drawings with top-left parameter table
    is_mech_assembly = ("M00" in bname_upper) or any(
        any(tok in raw for tok in ("机械总装", "明细表")) for raw, _, _, _ in texts
    )
    if is_mechanical_dwg and not is_mech_assembly:
        table_texts = [raw.strip() for raw, _, (tx1, ty1, tx2, ty2), _ in texts if tx2 <= 115.0 and ty1 >= 105.0]
        if len(table_texts) >= 4:
            table_blob = " ".join(table_texts)
            view_syms = {gf["sym"] for gf in gdt_frames if gf["bbox"][0] > 105.0}
            checks_tv = [
                ("平行度", {"PARALLEL"}, "PARALLEL"),
                ("垂直度", {"PERPENDICULAR"}, "PERPENDICULAR"),
                ("跳动", {"RUNOUT", "TOTAL_RUNOUT"}, "RUNOUT"),
                ("同轴度", {"CONCENTRIC"}, "CONCENTRIC"),
                ("圆柱度", {"CYLINDRICITY"}, "CYLINDRICITY"),
            ]
            for kw, req_set, label_sym in checks_tv:
                if kw in table_blob and not (view_syms & req_set):
                    issues.append({
                        "type": "gdt_table_view_mismatch",
                        "text": kw,
                        "detail": f"parameter table specifies '{kw}' but no {label_sym} GD&T frame is drawn in view",
                    })

    # Datum attachment check: CONCENTRIC / RUNOUT / TOTAL_RUNOUT axis datums must sit collinearly on vertical OD/thread dim line
    vert_dia_dim_xs: List[float] = []
    vert_dia_texts = [
        (raw.strip(), (tx1, ty1, tx2, ty2))
        for raw, lay, (tx1, ty1, tx2, ty2), rot in texts
        if lay == "6_TEXT" and abs(abs(rot) - 90.0) < 2.0 and re.match(r"^(?:[ΦØ]|M\d)", raw.strip())
    ]
    for p1, p2 in raw_dim_lines:
        if abs(p1[0] - p2[0]) < 0.08 and abs(p1[1] - p2[1]) >= 8.0:
            vx = 0.5 * (p1[0] + p2[0])
            vy0, vy1 = min(p1[1], p2[1]), max(p1[1], p2[1])
            if any((vx - 6.0 <= tx1 <= vx + 2.5) and (vy0 - 2.0 <= 0.5 * (ty1 + ty2) <= vy1 + 2.0) for _, (tx1, ty1, tx2, ty2) in vert_dia_texts):
                vert_dia_dim_xs.append(vx)

    axis_datums_used = {gf["datum"] for gf in gdt_frames if gf["sym"] in ("CONCENTRIC", "RUNOUT", "TOTAL_RUNOUT") and gf["datum"]}
    plane_datums_used = {gf["datum"] for gf in gdt_frames if gf["sym"] == "PARALLEL" and gf["datum"]}
    overloaded = axis_datums_used & plane_datums_used
    for ov_d in sorted(overloaded):
        issues.append({
            "type": "gdt_datum_attachment_invalid",
            "text": ov_d,
            "detail": f"datum {ov_d!r} is overloaded for both cylindrical axis (CONCENTRIC/RUNOUT) and planar end face (PARALLEL); use distinct datum letters",
        })
    for ax_d in sorted(axis_datums_used):
        for df in seen_datums.get(ax_d, []):
            tip_d = df["tip"]
            if tip_d is None or df["direction"] not in ("up", "down") or not any(abs(tip_d[0] - vx) <= 0.9 for vx in vert_dia_dim_xs):
                issues.append({
                    "type": "gdt_datum_attachment_invalid",
                    "text": ax_d,
                    "detail": f"axis datum {ax_d!r} at {tip_d} (dir={df['direction']}) must sit collinearly on a vertical diameter/thread dimension line per GB/T 1182",
                })

    # 15. Mechanical single-part cylindricity gate (when precision ISO 286 cylindrical fit is shown in view)
    if is_mechanical_dwg and not is_mech_assembly:
        has_prec_fit_in_view = any(
            tx1 > 105.0 and re.search(r"[ΦØ]\s*\d+(?:\.\d+)?\s+(H[5-8]|h[5-7]|g[56]|f[67])\b", raw.strip())
            for raw, _, (tx1, ty1, tx2, ty2), _ in texts
        )
        if has_prec_fit_in_view:
            view_syms_all = {gf["sym"] for gf in gdt_frames if gf["bbox"][0] > 105.0}
            if "CYLINDRICITY" not in view_syms_all:
                issues.append({
                    "type": "mechanical_missing_cylindricity",
                    "text": "CYLINDRICITY",
                    "detail": "mechanical part with ISO 286 precision cylindrical fit lacks cylindricity tolerance frame in view",
                })

    # 16. Axial horizontal dimension chain closure & GB/T 4458.4 reference parentheses check
    if is_mechanical_dwg and not is_mech_assembly:
        hdim_val_re = re.compile(
            r"^([\(（]?)\s*(\d+(?:\.\d+)?)\s*(?:±\s*\d+(?:\.\d+)?)?\s*([\)）]?)(?:\s*[\(（]配磨[\)）])?$"
        )
        h_span_lines: Dict[float, List[Tuple[float, float]]] = {}
        v_ext_lines: List[Tuple[float, float, float]] = []
        for p1, p2 in raw_dim_lines:
            if abs(p1[1] - p2[1]) < 0.08 and abs(p1[0] - p2[0]) >= 3.0:
                ym_l = round(0.5 * (p1[1] + p2[1]), 2)
                # Exclude GD&T frame lines
                if not any(gx0 - 0.1 <= min(p1[0], p2[0]) and max(p1[0], p2[0]) <= gx1 + 0.1 and gy0 - 0.1 <= ym_l <= gy1 + 0.1 for gx0, gy0, gx1, gy1 in gdt_frame_boxes):
                    h_span_lines.setdefault(ym_l, []).append(tuple(sorted((p1[0], p2[0]))))
            elif abs(p1[0] - p2[0]) < 0.08 and abs(p1[1] - p2[1]) >= 4.0:
                vx = 0.5 * (p1[0] + p2[0])
                if not any(gx0 - 0.1 <= vx <= gx1 + 0.1 and gy0 - 0.1 <= min(p1[1], p2[1]) and max(p1[1], p2[1]) <= gy1 + 0.1 for gx0, gy0, gx1, gy1 in gdt_frame_boxes):
                    v_ext_lines.append((vx, min(p1[1], p2[1]), max(p1[1], p2[1])))

        hdims_parsed: List[Tuple[float, float, float, float, bool, str]] = []
        for raw, lay, (tx1, ty1, tx2, ty2), rot in texts:
            if lay != "6_TEXT" or abs(rot) > 1.0 or tx1 <= 105.0 or ty2 <= 54.0:
                continue
            if any(gx0 - 0.2 <= 0.5 * (tx1 + tx2) <= gx1 + 0.2 and gy0 - 0.2 <= 0.5 * (ty1 + ty2) <= gy1 + 0.2 for gx0, gy0, gx1, gy1 in gdt_frame_boxes):
                continue
            if any(math.hypot(0.5 * (tx1 + tx2) - bc[0], 0.5 * (ty1 + ty2) - bc[1]) <= br + 0.5 for bc, br in bal_circles):
                continue
            m_hv = hdim_val_re.match(raw.strip())
            if not m_hv:
                continue
            is_ref_d = bool(m_hv.group(1) and m_hv.group(3))
            val_d = float(m_hv.group(2))
            # Match horizontal dim line directly below text (y_dim in [ty1 - 1.8, ty1 - 0.1])
            best_yd = None
            best_dy = 1e9
            tcx = 0.5 * (tx1 + tx2)
            for yd, segs_y in h_span_lines.items():
                dy = ty1 - yd
                if 0.1 <= dy <= 1.8 and any(sa - 3.0 <= tcx <= sb + 3.0 for sa, sb in segs_y):
                    if dy < best_dy:
                        best_dy = dy
                        best_yd = yd
            if best_yd is None:
                continue
            # Collect vertical extension line x-coords crossing best_yd
            # Prefer extension lines that actually terminate at this tier (y_dim - 3.5 .. y_dim - 0.2)
            # so a narrow left/right-shouldered segment isn't mis-bracketed by a deeper tier's extensions.
            exts_raw = sorted(vx for vx, ey0, ey1 in v_ext_lines if ey0 - 0.3 <= best_yd <= ey1 + 0.3)
            exts_tier_raw = sorted(
                vx for vx, ey0, ey1 in v_ext_lines
                if ey0 - 0.3 <= best_yd <= ey1 + 0.3 and (best_yd - 3.5) <= ey0 <= (best_yd - 0.2)
            )
            exts_tier: List[float] = []
            for vx in exts_tier_raw:
                if not exts_tier or vx - exts_tier[-1] > 0.25:
                    exts_tier.append(vx)
            exts_y: List[float] = []
            for vx in exts_raw:
                if not exts_y or vx - exts_y[-1] > 0.25:
                    exts_y.append(vx)
            if len(exts_y) < 2:
                continue
            xa_d, xb_d = None, None
            if tcx < exts_y[0]:
                xa_d, xb_d = exts_y[0], exts_y[1]
            elif tcx > exts_y[-1]:
                xa_d, xb_d = exts_y[-2], exts_y[-1]
            else:
                use_exts = exts_tier if len(exts_tier) >= 2 else exts_y
                if tcx < use_exts[0]:
                    xa_d, xb_d = use_exts[0], use_exts[1]
                elif tcx > use_exts[-1]:
                    xa_d, xb_d = use_exts[-2], use_exts[-1]
                else:
                    for k_e in range(len(use_exts) - 1):
                        if use_exts[k_e] <= tcx <= use_exts[k_e + 1]:
                            xa_d, xb_d = use_exts[k_e], use_exts[k_e + 1]
                            break
            if xa_d is not None and xb_d is not None:
                hdims_parsed.append((xa_d, xb_d, best_yd, val_d, is_ref_d, raw.strip()))

        if len(hdims_parsed) >= 3:
            overall = max(hdims_parsed, key=lambda d: d[1] - d[0])
            o_xa, o_xb, _, o_val, o_ref, o_raw = overall
            o_span = o_xb - o_xa
            subs = [
                d for d in hdims_parsed
                if (d[1] - d[0]) < o_span - 1.0 and d[0] >= o_xa - 0.6 and d[1] <= o_xb + 0.6
            ]
            if len(subs) >= 2:
                subs.sort(key=lambda d: (d[0], d[1]))
                chain: List[Tuple[float, float, float, float, bool, str]] = []
                for sd in subs:
                    if not chain or sd[0] >= chain[-1][1] - 0.5:
                        chain.append(sd)
                if len(chain) >= 2:
                    touches_outer = abs(chain[0][0] - o_xa) <= 0.8 or abs(chain[-1][1] - o_xb) <= 0.8
                    if touches_outer:
                        seg_sum = sum(c[3] for c in chain)
                        if abs(seg_sum - o_val) > 0.05:
                            issues.append({
                                "type": "axial_dimension_chain_unclosed",
                                "text": f"{'+'.join(c[5] for c in chain)} != {o_raw}",
                                "detail": f"axial sub-segments sum to {seg_sum:.2f} mm vs overall {o_val:.2f} mm (diff {o_val - seg_sum:+.2f} mm)",
                            })
                        elif not o_ref and not any(c[4] for c in chain):
                            issues.append({
                                "type": "axial_dimension_chain_overconstrained",
                                "text": f"{'+'.join(c[5] for c in chain)} == {o_raw}",
                                "detail": "closed axial dimension chain lacks GB/T 4458.4 reference dimension parentheses '( )' on one segment",
                            })

    return {
        "status": "pass" if not issues else "fail",
        "file": os.path.basename(dxf_path),
        "issue_count": len(issues),
        "issues": issues,
    }


def _draw_dxf_metal_hatch(
    msp: Any,
    poly_pts: List[Tuple[float, float]],
    angle_deg: float = 45.0,
    scale: float = 1.4,
    color: int = 4,
) -> None:
    """Add ANSI31 section hatch compensating for ANSI31's built-in 45-degree baseline angle."""
    if len(poly_pts) < 3:
        return
    h = msp.add_hatch(color=color, dxfattribs={"layer": "4_HATCH"})
    h.set_pattern_fill("ANSI31", scale=float(scale), angle=(float(angle_deg) - 45.0) % 180.0)
    h.paths.add_polyline_path(poly_pts, is_closed=True)


def _clip_polygon_z_band(
    poly_zr: List[Tuple[float, float]],
    z_lo: float,
    z_hi: float,
) -> List[Tuple[float, float]]:
    """Sutherland-Hodgman clip a 2D (z, r) polygon to z in [z_lo, z_hi] for unhatched radial cutouts."""
    def _clip_halfplane(pts: List[Tuple[float, float]], is_min: bool, bound: float) -> List[Tuple[float, float]]:
        if not pts:
            return []
        out: List[Tuple[float, float]] = []

        def _inside(p: Tuple[float, float]) -> bool:
            return (p[0] >= bound - 1e-9) if is_min else (p[0] <= bound + 1e-9)

        def _intersect(a: Tuple[float, float], b: Tuple[float, float]) -> Tuple[float, float]:
            dz = b[0] - a[0]
            if abs(dz) < 1e-12:
                return (bound, a[1])
            t = (bound - a[0]) / dz
            return (bound, a[1] + t * (b[1] - a[1]))

        n = len(pts)
        for i in range(n):
            curr = pts[i]
            prev = pts[(i - 1) % n]
            c_in = _inside(curr)
            p_in = _inside(prev)
            if c_in:
                if not p_in:
                    out.append(_intersect(prev, curr))
                out.append(curr)
            elif p_in:
                out.append(_intersect(prev, curr))
        return out

    clipped = _clip_halfplane([(float(z), float(r)) for z, r in poly_zr], True, float(z_lo))
    clipped = _clip_halfplane(clipped, False, float(z_hi))
    if len(clipped) < 3:
        return []
    dedup: List[Tuple[float, float]] = []
    for pt in clipped:
        if not dedup or math.hypot(pt[0] - dedup[-1][0], pt[1] - dedup[-1][1]) > 1e-6:
            dedup.append(pt)
    if len(dedup) >= 2 and math.hypot(dedup[0][0] - dedup[-1][0], dedup[0][1] - dedup[-1][1]) <= 1e-6:
        dedup.pop()
    if len(dedup) < 3:
        return []
    area2 = sum(dedup[i][0] * dedup[(i + 1) % len(dedup)][1] - dedup[(i + 1) % len(dedup)][0] * dedup[i][1] for i in range(len(dedup)))
    return dedup if abs(area2) > 1e-5 else []


def _draw_dxf_section_cut_marks(
    msp: Any,
    x_cut: float,
    y_bot: float,
    y_top: float,
    label: str = "A",
    arrow_dir: str = "left",
    bar_len: float = 5.0,
) -> None:
    """Draw GB/T 4458.1 section cutting plane thick bars, projection arrows, and label letters."""
    dx_arr = -1.0 if str(arrow_dir).lower() == "left" else 1.0
    stem_len = 5.0
    y_top_bar0 = y_top + 1.2
    y_top_bar1 = y_top_bar0 + bar_len
    y_top_arr = y_top_bar0 + 0.72 * bar_len
    msp.add_lwpolyline([(x_cut, y_top_bar0), (x_cut, y_top_bar1)], dxfattribs={"layer": "2_CONTOUR", "lineweight": 50})
    p_tip_t = (x_cut + dx_arr * stem_len, y_top_arr)
    _draw_dxf_arrow(msp, (x_cut, y_top_arr), (-dx_arr, 0.0), size=2.6, filled=True)
    msp.add_line((x_cut, y_top_arr), p_tip_t, dxfattribs={"layer": "5_DIMENSION", "color": 3})
    msp.add_text(label, dxfattribs={"height": 3.0, "style": "GB_NUM", "layer": "6_TEXT"}).set_placement(
        (p_tip_t[0] + dx_arr * 2.2, y_top_arr), align=TextEntityAlignment.MIDDLE_CENTER
    )

    y_bot_bar0 = y_bot - 1.2
    y_bot_bar1 = y_bot_bar0 - bar_len
    y_bot_arr = y_bot_bar0 - 0.72 * bar_len
    msp.add_lwpolyline([(x_cut, y_bot_bar0), (x_cut, y_bot_bar1)], dxfattribs={"layer": "2_CONTOUR", "lineweight": 50})
    p_tip_b = (x_cut + dx_arr * stem_len, y_bot_arr)
    _draw_dxf_arrow(msp, (x_cut, y_bot_arr), (-dx_arr, 0.0), size=2.6, filled=True)
    msp.add_line((x_cut, y_bot_arr), p_tip_b, dxfattribs={"layer": "5_DIMENSION", "color": 3})
    msp.add_text(label, dxfattribs={"height": 3.0, "style": "GB_NUM", "layer": "6_TEXT"}).set_placement(
        (p_tip_b[0] + dx_arr * 2.2, y_bot_arr), align=TextEntityAlignment.MIDDLE_CENTER
    )


def _build_lens_slice_polygon(
    z_front: float,
    z_rear: float,
    r1_draw: float,
    r2_draw: float,
    k1: float,
    k2: float,
    half_od: float,
    scale: float,
    axis_y: float,
    chamfer_front: float = 0.3,
    chamfer_rear: float = 0.3,
    n_pts: int = 44,
    polish_half_front: Optional[float] = None,
    polish_half_rear: Optional[float] = None,
) -> Tuple[List[Tuple[float, float]], List[Tuple[float, float]], List[Tuple[float, float]], float, float]:
    """
    Build closed lens slice polygon from -half_od to +half_od with safe protective
    rim chamfers (suppressing chamfer bevel on concave overhangs to avoid rim spikes).
    A surface polished only to a diameter (polish_half_*) continues as a flat land,
    perpendicular to the axis, from that diameter out to the rim.
    Returns (poly, front_pts, rear_pts, z_f_nom_rim, z_r_nom_rim).
    """
    def _land(polish_half: Optional[float]) -> Optional[float]:
        if polish_half is None or not (0.0 < polish_half < half_od - 1e-6):
            return None
        return float(polish_half)

    land_f = _land(polish_half_front)
    land_r = _land(polish_half_rear)

    def _sag_front(y: float) -> float:
        return _calculate_sag(r1_draw, k1, min(abs(y), land_f) if land_f else y)

    def _sag_rear(y: float) -> float:
        return _calculate_sag(r2_draw, k2, min(abs(y), land_r) if land_r else y)

    def _heights(y_max: float, land: Optional[float]) -> List[float]:
        ys = [-y_max + (2.0 * y_max * i) / n_pts for i in range(n_pts + 1)]
        if land and land < y_max:
            ys = sorted(set(ys) | {-land, land})
        return ys

    sag_f_rim = _sag_front(half_od)
    sag_r_rim = _sag_rear(half_od)
    z_f_nom_rim = z_front + sag_f_rim * scale
    z_r_nom_rim = z_rear + sag_r_rim * scale

    cf = min(chamfer_front, half_od * 0.08) if chamfer_front > 0 else 0.0
    cr = min(chamfer_rear, half_od * 0.08) if chamfer_rear > 0 else 0.0
    # Concave rim overhangs (r1<0 left overhang or r2>0 right overhang) keep crisp corner intersection;
    # a flat land ends in a normal rim corner and keeps its protective chamfer.
    if r1_draw < -1e-6 and not land_f:
        cf = 0.0
    if r2_draw > 1e-6 and not land_r:
        cr = 0.0
    if z_r_nom_rim - z_f_nom_rim < (cf + cr + 0.15) * scale:
        cf = 0.0
        cr = 0.0

    y_f_max = half_od - cf
    y_r_max = half_od - cr

    front_pts: List[Tuple[float, float]] = []
    for y in _heights(y_f_max, land_f):
        front_pts.append((z_front + _sag_front(y) * scale, axis_y + y * scale))

    rear_pts: List[Tuple[float, float]] = []
    for y in reversed(_heights(y_r_max, land_r)):
        rear_pts.append((z_rear + _sag_rear(y) * scale, axis_y + y * scale))

    z_f_top_rim = max(z_f_nom_rim, front_pts[-1][0] + cf * scale) if cf > 0.0 else z_f_nom_rim
    z_r_top_rim = min(z_r_nom_rim, rear_pts[0][0] - cr * scale) if cr > 0.0 else z_r_nom_rim
    if z_r_top_rim <= z_f_top_rim + 0.05 * scale:
        z_f_top_rim = z_f_nom_rim
        z_r_top_rim = z_r_nom_rim

    poly: List[Tuple[float, float]] = []
    poly.extend(front_pts)
    poly.append((z_f_top_rim, axis_y + half_od * scale))
    poly.append((z_r_top_rim, axis_y + half_od * scale))
    poly.extend(rear_pts)
    poly.append((z_r_top_rim, axis_y - half_od * scale))
    poly.append((z_f_top_rim, axis_y - half_od * scale))

    return poly, front_pts, rear_pts, z_f_nom_rim, z_r_nom_rim


GBT14690_SCALES = (10.0, 5.0, 4.0, 2.5, 2.0, 1.0, 0.5, 0.4, 0.25, 0.2, 0.1)


def _pick_standard_scale(axial_span: float, od: float, max_w: float = 105.0, max_h: float = 82.0) -> float:
    """Largest GB/T 14690 scale at which the section fits the drawing viewport."""
    for s in GBT14690_SCALES:
        if axial_span * s <= max_w and od * s <= max_h:
            return s
    return GBT14690_SCALES[-1]


def _format_scale_ratio(scale: float) -> str:
    """'5:1', '2.5:1', '1:2' ... for a paper/real scale factor."""
    if scale >= 1.0:
        return f"{scale:g}:1"
    return f"1:{1.0 / scale:g}"


def _format_gbt_radius(r_val: float, custom_label: Optional[str] = None) -> str:
    """Format unsigned curvature radius label matching GB/T 13323 (no negative signs)."""
    if custom_label:
        return str(custom_label)
    if abs(r_val) < 1e-6 or abs(r_val) > 1e8:
        return "R\u221e"
    return f"R{abs(r_val):.3f}"


def _assign_auto_radial_configs(
    unique_surfs: List[Dict[str, Any]],
    axis_y: float,
    scale: float,
) -> None:
    """Populate eyepiece-grade parallel Z-jog radial specs for surfaces lacking manual jog_spec."""
    if not unique_surfs:
        return
    all_pts = [p for rec in unique_surfs for p in (rec.get("pts") or [])]
    if not all_pts:
        return
    x_lens_left = min(p[0] for p in all_pts)
    x_lens_right = max(p[0] for p in all_pts)

    # First pass: estimate signed curvature radius on paper and horizontal chord clearance
    enriched = []
    for idx, rec in enumerate(unique_surfs):
        cfg = rec.get("pos_cfg") or {}
        if cfg.get("jog_spec"):
            continue
        pts = rec.get("pts") or []
        if len(pts) < 3:
            continue
        p_edge = pts[-1]
        dx = p_edge[0] - float(rec["z_v"])
        dy = p_edge[1] - axis_y
        if abs(dx) < 1e-4:
            continue
        r_paper = (dx * dx + dy * dy) / (2.0 * dx)
        if abs(r_paper) > 1e6:
            continue
        # Center side: R < 0 -> center LEFT (-1); R > 0 -> center RIGHT (+1)
        center_on_left = r_paper < 0.0
        # Front convex surfaces (r_paper > 0 near front left) use eyepiece R89.540 style (out_arm left, jog right/inside)
        is_front_convex = (not center_on_left) and (float(rec["z_v"]) < 0.5 * (x_lens_left + x_lens_right)) and (idx < len(unique_surfs) - 1)
        side_key = "left" if (center_on_left or is_front_convex) else "right"
        enriched.append({
            "idx": idx,
            "rec": rec,
            "r_paper": r_paper,
            "abs_r": abs(r_paper),
            "center_on_left": center_on_left,
            "is_front_convex": is_front_convex,
            "side_key": side_key,
        })

    if not enriched:
        return

    # Assign vertical fracs per quadrant: larger |R| (flatter ray) sits further from axis so same-side rays diverge cleanly
    left_center = sorted([e for e in enriched if e["side_key"] == "left" and not e["is_front_convex"]], key=lambda e: -e["abs_r"])
    left_out = sorted([e for e in enriched if e["is_front_convex"]], key=lambda e: -e["abs_r"])
    right_center = sorted([e for e in enriched if e["side_key"] == "right"], key=lambda e: -e["abs_r"])

    # Assign upper-left slots [0.78, 0.64, ...] and lower-left slots [0.25, 0.36, ...]
    upper_slots = [0.78, 0.63, 0.52]
    lower_slots = [0.24, 0.36, 0.44]

    # Put front convex rays on lower-left by default when upper-left has center-left rays (mirrors eyepiece R89.540)
    if left_center:
        for k, e in enumerate(left_center):
            if k < 2:
                e["pts_frac"] = upper_slots[k]
            else:
                e["pts_frac"] = lower_slots[min(k - 2 + len(left_out), len(lower_slots) - 1)]
        for k, e in enumerate(left_out):
            e["pts_frac"] = lower_slots[min(k, len(lower_slots) - 1)]
    else:
        for k, e in enumerate(left_out):
            e["pts_frac"] = upper_slots[k] if k % 2 == 0 and k // 2 < len(upper_slots) else lower_slots[min(k // 2, len(lower_slots) - 1)]

    if len(right_center) >= 3:
        for k, e in enumerate(right_center):
            e["pts_frac"] = upper_slots[k] if k < 2 else lower_slots[min(k - 2, len(lower_slots) - 1)]
    elif len(right_center) == 2:
        right_center[0]["pts_frac"] = 0.77
        right_center[1]["pts_frac"] = 0.63
    elif len(right_center) == 1:
        right_center[0]["pts_frac"] = 0.24 if left_center else 0.76

    x_left_limit = 104.5
    x_right_limit = 281.0

    for e in enriched:
        rec = e["rec"]
        pts = rec["pts"]
        cfg_orig = rec.get("pos_cfg") or {}
        frac = float(cfg_orig["pts_frac"]) if cfg_orig.get("pts_frac") is not None else float(e["pts_frac"])
        p_hit = pts[max(0, min(len(pts) - 1, int(round(frac * (len(pts) - 1)))))]
        c_x = float(rec["z_v"]) + e["r_paper"]
        vx = p_hit[0] - c_x
        vy = p_hit[1] - axis_y
        d_c = math.hypot(vx, vy)
        ux, uy = vx / max(d_c, 1e-6), vy / max(d_c, 1e-6)
        r_label = str(rec.get("label") or "")
        txt_w = _measure_dxf_text_width(r_label, 2.55, "GB_NUM") + 3.5

        if e["is_front_convex"]:
            # Arrow sits on front curve pointing inward; text on open left out_arm; compact Z-jog + '+' toward right
            avail_left = max(10.0, p_hit[0] - x_left_limit)
            out_arm = min(max(txt_w + 3.5, 16.0), max(11.0, avail_left - 2.0))
            # Check horizontal room to next surface at similar y
            next_rec = unique_surfs[e["idx"] + 1] if e["idx"] + 1 < len(unique_surfs) else None
            glass_dx = 0.0
            if next_rec and next_rec.get("pts"):
                n_pts = next_rec["pts"]
                n_pt = min(n_pts, key=lambda p: abs(p[1] - p_hit[1]))
                glass_dx = n_pt[0] - p_hit[0]
            if glass_dx >= 17.5:
                arm1, zig_back, zig_perp, arm2 = 5.2, 3.0, 2.0, 4.8
            else:
                # Cross cleanly through thin glass into open right margin
                u_hx = max(abs(-ux), 0.35)
                d_right = max(8.0, (x_lens_right + 15.0 - p_hit[0]) / u_hx)
                max_right = max(18.0, (x_right_limit - p_hit[0]) / u_hx)
                arm1 = min(d_right, max(12.0, max_right - 10.0))
                zig_back = min(5.5, 0.45 * arm1)
                zig_perp = 2.4
                arm2 = max(6.5, min(14.0, max_right - arm1 + zig_back - 2.5))
            jog = {
                "out_arm": round(out_arm, 2),
                "arm1": round(arm1, 2),
                "zig_back": round(zig_back, 2),
                "zig_perp": round(zig_perp, 2),
                "arm2": round(arm2, 2),
                "text_t": 0.54,
                "text_on_seg": "out",
                "text_height": 2.55,
                "show_center_cross": True,
            }
        elif e["center_on_left"]:
            # Center-side (-ux, -uy) points LEFT into open space [104.5, x_lens_left]
            u_hx = max(abs(-ux), 0.35)
            d_clear = max(1.5, (p_hit[0] - (x_lens_left - 2.5)) / u_hx)
            max_reach = max(18.0, (p_hit[0] - x_left_limit) / u_hx)
            arm1 = min(d_clear + max(txt_w, 15.0), max(d_clear + 11.0, max_reach - 11.0))
            zig_back = min(8.5, max(4.2, 0.52 * min(arm1, 16.5)))
            arm2 = max(6.5, min(17.0, max_reach - arm1 + zig_back - 2.5))
            t_mid = (d_clear + arm1) * 0.5 / max(arm1, 1e-4)
            jog = {
                "out_arm": 0.0,
                "arm1": round(arm1, 2),
                "zig_back": round(zig_back, 2),
                "zig_perp": 2.7,
                "arm2": round(arm2, 2),
                "text_t": round(max(0.32, min(0.82, t_mid)), 3),
                "text_on_seg": "arm1",
                "text_height": 2.55,
                "show_center_cross": True,
            }
        else:
            # Center-side (-ux, -uy) points RIGHT past lens & vertical OD dim line into open space
            u_hx = max(abs(-ux), 0.35)
            d_clear = max(2.5, (x_lens_right + 14.5 - p_hit[0]) / u_hx)
            max_reach = max(22.0, (x_right_limit - p_hit[0]) / u_hx)
            arm1 = min(d_clear + max(txt_w, 15.0), max(d_clear + 11.0, max_reach - 11.0))
            zig_back = min(8.5, max(4.2, 0.52 * min(arm1, 16.5)))
            arm2 = max(6.5, min(17.0, max_reach - arm1 + zig_back - 2.5))
            t_mid = (d_clear + arm1) * 0.5 / max(arm1, 1e-4)
            jog = {
                "out_arm": 0.0,
                "arm1": round(arm1, 2),
                "zig_back": round(zig_back, 2),
                "zig_perp": 2.7,
                "arm2": round(arm2, 2),
                "text_t": round(max(0.32, min(0.82, t_mid)), 3),
                "text_on_seg": "arm1",
                "text_height": 2.55,
                "show_center_cross": True,
            }

        new_cfg = dict(rec.get("pos_cfg") or {})
        new_cfg["pts_frac"] = frac
        new_cfg["jog_spec"] = jog
        rec["pos_cfg"] = new_cfg


def _export_gbt13323_element_dxf(drawing_data: Dict[str, Any], filepath: str):
    """
    Export single optical element, cemented doublet/triplet, or multi-doublet component
    drawing using the structured A4 optical drawing layout in 'GB/T 13323' or 'ISO 10110'
    and in the requested language ('zh' or 'en').
    """
    lang = _normalize_drawing_language(drawing_data.get("language", "zh"))
    std = _normalize_drawing_standard(drawing_data.get("drawing_standard", "GB/T 13323"))
    doc, msp = _setup_gbt13323_dxf_document(language=lang)

    elements = drawing_data.get("elements", [])
    if not elements:
        elements = [{"index": 1, "r1": 50.0, "r2": -50.0, "t": 5.0, "k1": 0, "k2": 0, "material": "H-K9L"}]

    od = float(drawing_data.get("od", 25.4))
    od_tol = drawing_data.get("od_tolerance", "-0.05")
    half_od = od / 2.0
    total_axial_span = sum(float(e.get("t", 5.0)) + float(e.get("air_after", 0.0)) for e in elements)

    # Fit lens graphic generously into right/upper viewport (X: ~115..258, Y: ~64..195)
    axis_y = float(drawing_data.get("axis_y", 132.0))
    scale_override = drawing_data.get("scale_override")
    if scale_override is not None:
        scale = float(scale_override)
    elif str(drawing_data.get("scale_policy", "standard")).lower() == "fit":
        scale = min(105.0 / max(total_axial_span, 8.0), 82.0 / max(od, 8.0))
        scale = max(1.0, min(6.0, round(scale * 4.0) / 4.0))
    else:
        scale = _pick_standard_scale(total_axial_span, od)
    # The sheet states the scale that was really used (callers may blank it with title_scale_str="").
    drawing_data["drawing_scale"] = _format_scale_ratio(scale)
    if "title_scale_str" not in drawing_data:
        drawing_data["title_scale_str"] = drawing_data["drawing_scale"]

    # Draw Top-Left 17-row Optical Requirements Table
    _draw_dxf_optical_table(msp, drawing_data, x_start=25.0, y_top=205.0)

    # Draw Bottom-Right GB/T 10609.1 Title Block ('单位'/'Company' strictly blank)
    _draw_dxf_title_block(msp, drawing_data, is_assembly=False)

    # Draw Bottom-Left Numbered Technical Notes
    notes_list = drawing_data.get("custom_notes") or drawing_data.get("technical_notes")
    if not notes_list:
        mats_unique = []
        for el in elements:
            m_name = str(el.get("material", "H-K9L")).strip()
            if m_name and m_name not in mats_unique:
                mats_unique.append(m_name)
        mat_desc = (", " if lang == "en" else "、").join(mats_unique) if mats_unique else ("Optical Glass" if lang == "en" else "光学玻璃")
        coat_raw = str(drawing_data.get("coating", "Broadband AR" if lang == "en" else "增透膜") or ("Broadband AR" if lang == "en" else "增透膜")).strip()
        spec_wave = str(drawing_data.get("design_wavelengths", "532 nm" if lang == "en" else "532nm") or "532nm").strip()
        has_cement = any(
            idx < len(elements) - 1 and float(elements[idx].get("air_after", 0.0)) <= 1e-4
            for idx in range(len(elements))
        )
        if lang == "en":
            qual_clause = (
                f"surface imperfections {drawing_data.get('iso_5_val', '3×0.16; L1×0.01')} per ISO 10110-7."
                if std == "ISO 10110"
                else f"surface imperfection grade {drawing_data.get('B', 'IV')} (GB/T 1185-2006)."
            )
            notes_list = [
                f"1. Optical glass: {mat_desc};",
                "2. Cemented with optical epoxy/UV adhesive (0.01-0.02 mm);" if has_cement else "2. Unspecified chamfers 0.3x45 deg, free of edge chips;",
                f"3. Coating: {coat_raw}; {qual_clause}",
                f"4. Focal lengths referenced to {spec_wave}.",
            ]
        else:
            qual_clause = (
                f"表面瑕疵 {drawing_data.get('iso_5_val', '3×0.16; L1×0.01')}（ISO 10110-7）；"
                if std == "ISO 10110"
                else f"表面疵病 {drawing_data.get('B', 'IV')} 级（GB/T 1185-2006）；"
            )
            notes_list = [
                f"1、透镜采用{mat_desc}光学玻璃；",
                "2、胶合采用环氧树脂或光敏胶，胶层厚度 0.01~0.02mm；" if has_cement else "2、所有倒角均为0.3×45°，无崩边裂纹；",
                f"3、镀膜：{coat_raw}，{qual_clause}",
                f"4、焦距及后截距对应波长：{spec_wave}",
            ]

    _draw_dxf_technical_notes(msp, notes_list, x=28.5, y_top=95.0)

    # Place optical graphic horizontally centered inside open right area (X: 112..255)
    center_x = float(drawing_data.get("lens_center_x", 182.0))
    x_origin = center_x - 0.5 * total_axial_span * scale
    axis_x0 = max(100.0, x_origin - 28.0)
    axis_x1 = min(286.0, x_origin + total_axial_span * scale + 38.0)
    msp.add_line((axis_x0, axis_y), (axis_x1, axis_y), dxfattribs={"layer": "3_AXIS", "color": 1})

    # Pre-build slices and cemented groups
    slices: List[Dict[str, Any]] = []
    cur_z = x_origin
    n_elems = len(elements)
    for idx, elem in enumerate(elements):
        r1 = float(elem.get("r1", 0.0))
        r2 = float(elem.get("r2", 0.0))
        r1_draw = float(elem.get("r1_draw", r1))
        r2_draw = float(elem.get("r2_draw", r2))
        k1 = float(elem.get("k1", 0.0))
        k2 = float(elem.get("k2", 0.0))
        ct = float(elem.get("t", 5.0))
        air_after = float(elem.get("air_after", 0.0))
        elem_od = float(elem.get("od", od))
        elem_half_od = elem_od / 2.0

        prev_air = (idx == 0) or (float(elements[idx - 1].get("air_after", 0.0)) > 1e-4)
        next_air = (idx == n_elems - 1) or (air_after > 1e-4)

        z_front = cur_z
        z_rear = z_front + ct * scale
        default_chamfer = 0.2 if elem_od <= 12.0 else (0.5 if elem_od > 50.0 else 0.3)
        cf_val = float(elem["chamfer_front"]) if "chamfer_front" in elem else (default_chamfer if prev_air else 0.0)
        cr_val = float(elem["chamfer_rear"]) if "chamfer_rear" in elem else (default_chamfer if next_air else 0.0)
        poly, f_pts, r_pts, z_f_nom, z_r_nom = _build_lens_slice_polygon(
            z_front=z_front,
            z_rear=z_rear,
            r1_draw=r1_draw,
            r2_draw=r2_draw,
            k1=k1,
            k2=k2,
            half_od=elem_half_od,
            scale=scale,
            axis_y=axis_y,
            chamfer_front=cf_val,
            chamfer_rear=cr_val,
            polish_half_front=(float(elem["polish_dia_front"]) / 2.0 if elem.get("polish_dia_front") else None),
            polish_half_rear=(float(elem["polish_dia_rear"]) / 2.0 if elem.get("polish_dia_rear") else None),
        )

        # Element number position near upper flat rim clear of hatches and radial rays
        num_y_frac = float(elem.get("num_y_frac", 0.78))
        x_mid_upper = 0.5 * (z_front + _calculate_sag(r1_draw, k1, num_y_frac * elem_half_od) * scale
                             + z_rear + _calculate_sag(r2_draw, k2, num_y_frac * elem_half_od) * scale)
        y_num = axis_y + num_y_frac * elem_half_od * scale

        msp.add_lwpolyline(poly, close=True, dxfattribs={"layer": "2_CONTOUR"})
        hatch_ang = float(elem.get("hatch_angle", 45.0 if idx % 2 == 0 else 135.0))
        _draw_dxf_glass_hatch(
            msp,
            poly,
            angle_deg=hatch_ang,
            y_axis_paper=axis_y,
            keepout_pt=(x_mid_upper, y_num) if n_elems > 1 else None,
        )

        if n_elems > 1:
            msp.add_text(
                str(elem.get("index", idx + 1)),
                dxfattribs={"height": 2.9, "style": "GB_NUM", "layer": "6_TEXT"},
            ).set_placement((x_mid_upper, y_num), align=TextEntityAlignment.MIDDLE_CENTER)

        slices.append({
            "idx": idx,
            "elem": elem,
            "z_front": z_front,
            "z_rear": z_rear,
            "z_f_nom": z_f_nom,
            "z_r_nom": z_r_nom,
            "front_pts": f_pts,
            "rear_pts": r_pts,
            "r1": r1,
            "r2": r2,
            "r1_draw": r1_draw,
            "r2_draw": r2_draw,
            "ct": ct,
            "air_after": air_after,
            "half_od": elem_half_od,
            "prev_air": prev_air,
            "next_air": next_air,
            "chamfer_front": cf_val,
            "chamfer_rear": cr_val,
        })
        cur_z = z_rear + air_after * scale

    y_rim_top = axis_y + half_od * scale
    y_rim_bot = axis_y - half_od * scale

    # Air-surface polished marks (circle-cross) + rim roughness + top (ET) dimensions
    groups: List[List[Dict[str, Any]]] = []
    cur_grp: List[Dict[str, Any]] = []
    for s in slices:
        cur_grp.append(s)
        if s["next_air"]:
            groups.append(cur_grp)
            cur_grp = []

    for g_idx, grp in enumerate(groups):
        g_front = grp[0]
        g_rear = grp[-1]

        # '⊕' marks hugging outer upper air-glass edges cleanly
        f_pts_list = g_front["front_pts"]
        idx_f = int(len(f_pts_list) * float(g_front["elem"].get("mark_front_frac", 0.90)))
        p_f = f_pts_list[max(1, min(len(f_pts_list) - 2, idx_f))]
        if g_front["elem"].get("mark_front", True):
            _draw_dxf_optical_surface_mark(msp, (p_f[0] - 2.1, p_f[1] - 0.4), radius=1.22, layer="6_TEXT")

        r_pts_list = g_rear["rear_pts"]
        idx_r = int(len(r_pts_list) * float(g_rear["elem"].get("mark_rear_frac", 0.10)))
        p_r = r_pts_list[max(1, min(len(r_pts_list) - 2, idx_r))]
        if g_rear["elem"].get("mark_rear", True):
            _draw_dxf_optical_surface_mark(msp, (p_r[0] + 2.1, p_r[1] - 0.4), radius=1.22, layer="6_TEXT")

        # Rim roughness '▽ 1.6' seated centered on the widest flat top rim in the group
        rim_best = max(grp, key=lambda x: abs(x["z_r_nom"] - x["z_f_nom"]))
        z_rim_mid = 0.5 * (rim_best["z_f_nom"] + rim_best["z_r_nom"])
        _draw_dxf_roughness_symbol(
            msp, tip=(z_rim_mid, y_rim_top), value_text="1.6", scale=1.12, layer="6_TEXT", text_layer="6_TEXT"
        )

        # Reference edge thickness dimensions (ET) above each element in the group
        if len(grp) == 1:
            s = grp[0]
            et_cfg = s["elem"].get("et_dim_cfg") or {}
            et_val = s["elem"].get("display_et")
            if et_val is None:
                et_val = (s["z_r_nom"] - s["z_f_nom"]) / scale
            shoulder = et_cfg.get("shoulder_side", "left" if (g_idx == 0 and len(groups) > 1) else "right")
            if abs(s["z_r_nom"] - s["z_f_nom"]) >= 12.0 and "shoulder_side" not in et_cfg:
                shoulder = None
            _draw_dxf_linear_dim_gbt(
                msp,
                (s["z_f_nom"], y_rim_top),
                (s["z_r_nom"], y_rim_top),
                y_dim=y_rim_top + 8.2,
                text=f"({float(et_val):.3f})",
                shoulder_side=shoulder,
                shoulder_len=float(et_cfg.get("shoulder_len", 12.0)),
                internal_arrows=et_cfg.get("internal_arrows"),
                draw_span_line=bool(et_cfg.get("draw_span_line", True)),
            )
        else:
            # Multi-element cemented group: stagger ET reference dimensions outside group rims
            out_side = "left" if (g_idx == 0 and len(groups) > 1) else "right"
            for e_pos, s in enumerate(grp):
                et_cfg = s["elem"].get("et_dim_cfg") or {}
                et_val = s["elem"].get("display_et")
                if et_val is None:
                    et_val = (s["z_r_nom"] - s["z_f_nom"]) / scale
                default_tier = 1 if (e_pos == 0 if out_side == "left" else e_pos == len(grp) - 1) else 2
                tier = int(et_cfg.get("tier", default_tier))
                y_tier = y_rim_top + (8.2 if tier == 1 else 14.2)
                sh_side = et_cfg.get("shoulder_side", out_side)
                anchor_x = g_front["z_f_nom"] if sh_side == "left" else g_rear["z_r_nom"]
                _draw_dxf_linear_dim_gbt(
                    msp,
                    (s["z_f_nom"], y_rim_top),
                    (s["z_r_nom"], y_rim_top),
                    y_dim=y_tier,
                    text=f"({float(et_val):.3f})",
                    shoulder_side=sh_side,
                    shoulder_len=float(et_cfg.get("shoulder_len", 16.5)),
                    shoulder_anchor_x=anchor_x,
                    internal_arrows=et_cfg.get("internal_arrows"),
                    draw_span_line=bool(et_cfg.get("draw_span_line", True)),
                )

        # Protective chamfer callout placed cleanly above the staggered (ET) tiers
        chamfer_spec = next(
            (el_s["elem"].get("chamfer_callout") for el_s in grp if el_s["elem"].get("chamfer_callout")),
            None,
        )
        if chamfer_spec:
            tip_on = str(chamfer_spec.get("tip_on", "front"))
            tip_x = g_rear["z_r_nom"] if tip_on == "rear" else g_front["z_f_nom"]
            c_ang = float(chamfer_spec.get("angle", 52.0 if tip_on == "rear" else 115.0))
            _draw_dxf_chamfer_callout(
                msp,
                tip=(tip_x, y_rim_top),
                angle_deg=c_ang,
                stem_len=float(chamfer_spec.get("stem", 19.0)),
                shoulder_len=float(chamfer_spec.get("shoulder", 18.0)),
                prefix=str(chamfer_spec.get("prefix", "0.3")),
                tol_upper=str(chamfer_spec.get("tol_upper", "+0.2")),
                tol_lower=str(chamfer_spec.get("tol_lower", "0")),
                suffix=str(chamfer_spec.get("suffix", "\u00d745\u00b0")),
                show_arrow=bool(chamfer_spec.get("show_arrow", False)),
            )
        elif g_idx == len(groups) - 1:
            # count the outer rims with a chamfer: a cemented face (chamfer 0) has none
            rims = [(g["z_f_nom"], g_["chamfer_front"]) for g, g_ in ((gr[0], gr[0]) for gr in groups)]
            rims += [(g["z_r_nom"], g["chamfer_rear"]) for g in (gr[-1] for gr in groups)]
            sizes = [c for _, c in rims if c > 1e-9]
            if not sizes:
                continue
            bevel_count = len(sizes)
            bevel_txt = f"{max(sizes):g}"
            rear_has = g_rear["chamfer_rear"] > 1e-9
            _draw_dxf_chamfer_callout(
                msp,
                tip=((g_rear["z_r_nom"] if rear_has else g_front["z_f_nom"]), y_rim_top),
                angle_deg=60.0 if rear_has else 120.0,
                stem_len=24.0,
                shoulder_len=16.5,
                prefix=f"{bevel_count}--{bevel_txt}" if bevel_count > 1 else bevel_txt,
                tol_upper="+0.2",
                tol_lower="0",
                suffix="\u00d745\u00b0",
                show_arrow=False,
            )

    # Bottom Center Thickness & Air-Gap Dimensions (staggered rows from axis vertices, ZERO 'mm')
    dim_specs: List[Tuple[float, float, str, int, Dict[str, Any]]] = []
    for s in slices:
        ct = s["ct"]
        ct_tol = s["elem"].get("t_tolerance", "±0.02")
        ct_fmt = f"{ct:.2f}" if (s["elem"].get("t_decimals", 2) == 2 and ct % 1 != 0) else f"{ct:g}"
        dim_specs.append((
            s["z_front"],
            s["z_rear"],
            f"{ct_fmt}{ct_tol}",
            s["idx"],
            dict(s["elem"].get("ct_dim_cfg") or {}),
        ))
        if s["air_after"] > 1e-4 and s["idx"] < len(slices) - 1:
            air = s["air_after"]
            air_tol = s["elem"].get("air_tolerance", "±0.02")
            air_fmt = f"{air:g}"
            dim_specs.append((
                s["z_rear"],
                s["z_rear"] + air * scale,
                f"{air_fmt}{air_tol}",
                99,
                dict(s["elem"].get("air_dim_cfg") or {}),
            ))

    row_offsets = [7.5, 13.5, 19.5]
    for d_i, (za, zb, d_txt, s_idx, cfg_d) in enumerate(dim_specs):
        if s_idx == 99:
            lvl = int(cfg_d.get("tier", 2))
            y_d = y_rim_bot - row_offsets[max(0, min(2, lvl))]
            sh = cfg_d.get("shoulder_side", "right")
            sh_l = float(cfg_d.get("shoulder_len", 12.0))
        else:
            lvl = int(cfg_d.get("tier", d_i % 3))
            y_d = y_rim_bot - row_offsets[max(0, min(2, lvl))]
            default_sh = "left" if s_idx < 2 else "right"
            if "shoulder_side" in cfg_d:
                sh = cfg_d["shoulder_side"]
            else:
                sh = default_sh if abs(zb - za) < 18.0 else None
            sh_l = float(cfg_d.get("shoulder_len", 13.0))
        sh_anchor = slices[0]["z_front"] if cfg_d.get("anchor_first") else None
        _draw_dxf_linear_dim_gbt(
            msp,
            (za, axis_y),
            (zb, axis_y),
            y_dim=y_d,
            text=d_txt,
            shoulder_side=sh,
            shoulder_len=sh_l,
            shoulder_anchor_x=sh_anchor,
            internal_arrows=cfg_d.get("internal_arrows"),
        )

    # Right Vertical Outer Diameter Dimension (without 'mm')
    max_z_nom = max(s["z_r_nom"] for s in slices)
    max_z_all = max(pt[0] for s in slices for pt in s["rear_pts"])
    min_z_all = min(pt[0] for s in slices for pt in s["front_pts"])
    x_od_dim = max(max_z_nom, max_z_all) + 12.0

    # Polished diameter of a surface that ends in a flat land (dimensioned between the land corners)
    for s in slices:
        for side, key, z_v, r_d, k_d in (("front", "polish_dia_front", s["z_front"], s["r1_draw"], float(s["elem"].get("k1", 0.0))),
                                         ("rear", "polish_dia_rear", s["z_rear"], s["r2_draw"], float(s["elem"].get("k2", 0.0)))):
            p_dia = s["elem"].get(key)
            if not p_dia or float(p_dia) >= 2.0 * s["half_od"] - 1e-6:
                continue
            p_half = float(p_dia) / 2.0
            z_land = z_v + _calculate_sag(r_d, k_d, p_half) * scale
            if side == "rear":
                x_p = z_land + 5.5
                x_od_dim = max(x_od_dim, x_p + 9.5)
            else:
                x_p = z_land - 5.5
            _draw_dxf_vertical_od_dim(
                msp,
                x_top=z_land,
                x_bot=z_land,
                y_bot=axis_y - p_half * scale,
                y_top=axis_y + p_half * scale,
                x_dim=x_p,
                od_main="\u03a6" + f"{float(p_dia):g}",
                od_tol=str(s["elem"].get(key + "_tolerance", "")),
            )

    od_main_str = f"{drawing_data.get('od_prefix', '')}{od:g}"
    _draw_dxf_vertical_od_dim(
        msp,
        x_top=slices[-1]["z_r_nom"],
        x_bot=slices[-1]["z_r_nom"],
        y_bot=y_rim_bot,
        y_top=y_rim_top,
        x_dim=x_od_dim,
        od_main=od_main_str,
        od_tol=od_tol,
    )

    # Radial Curvature Leaders (all unsigned R values, '+' center marks along radial ray)
    surf_records: List[Dict[str, Any]] = []
    for s in slices:
        surf_records.append({
            "z_v": s["z_front"],
            "r_opt": s["r1"],
            "r_draw": s["r1_draw"],
            "pts": s["front_pts"],
            "label": _format_gbt_radius(s["r1"], s["elem"].get("r1_label")),
            "pos_cfg": s["elem"].get("r1_dim_cfg"),
        })
        if s["next_air"] or len(slices) > 1:
            surf_records.append({
                "z_v": s["z_rear"],
                "r_opt": s["r2"],
                "r_draw": s["r2_draw"],
                "pts": list(reversed(s["rear_pts"])),
                "label": _format_gbt_radius(s["r2"], s["elem"].get("r2_label")),
                "pos_cfg": s["elem"].get("r2_dim_cfg"),
            })

    # Deduplicate cemented interfaces while preserving every surface once
    unique_surfs: List[Dict[str, Any]] = []
    for rec in surf_records:
        if not unique_surfs or abs(rec["z_v"] - unique_surfs[-1]["z_v"]) > 1e-3:
            unique_surfs.append(rec)

    _assign_auto_radial_configs(unique_surfs, axis_y, scale)
    default_fracs = [0.76, 0.64, 0.24, 0.72, 0.34, 0.70, 0.28]
    for sr_idx, rec in enumerate(unique_surfs):
        cfg = rec["pos_cfg"] or {}
        pts = rec["pts"]
        frac = float(cfg.get("pts_frac", default_fracs[sr_idx % len(default_fracs)]))
        idx_hit = max(1, min(len(pts) - 2, int(round(frac * (len(pts) - 1)))))
        p_hit = pts[idx_hit]

        r_d = rec["r_draw"]
        if abs(r_d) < 1e-6 or abs(r_d) > 1e8:
            # Plano surface note
            ang = 140.0 if sr_idx == 0 else 40.0
            _draw_dxf_leader(msp, p_hit, ang, 10.0, 9.0, "R\u221e", None)
            continue

        c_paper = (rec["z_v"] + r_d * scale, axis_y)
        vx = p_hit[0] - c_paper[0]
        vy = p_hit[1] - c_paper[1]
        d_c = math.hypot(vx, vy)
        ux, uy = vx / max(d_c, 1e-6), vy / max(d_c, 1e-6)

        if cfg.get("jog_spec"):
            _draw_dxf_radial_dim_gbt(
                msp,
                p_hit,
                c_paper,
                rec["label"],
                show_center_cross=bool(cfg.get("show_center_cross", True)),
                jog_spec=cfg["jog_spec"],
            )
            continue

        # Direct radial ray outward into open whitespace cleanly without back-crossing glass
        dir_side = cfg.get("dir_side")
        if dir_side is None:
            on_left = sr_idx < len(unique_surfs) / 2.0
            dir_side = "left" if on_left else "right"

        want_left = (dir_side == "left")
        plus_u_goes_to_preferred = (want_left and ux < 0) or ((not want_left) and ux > 0)
        if plus_u_goes_to_preferred:
            if "ext_past_surf" in cfg:
                out_tail = float(cfg["ext_past_surf"])
                txt_t = float(cfg.get("text_offset_t", 0.56))
            elif (not want_left) and ux > 0.2:
                dx_past = max(24.0, x_od_dim - p_hit[0] + 18.0)
                out_tail = max(28.0, dx_past / ux)
                txt_t = float(cfg.get("text_offset_t", max(0.56, min(0.80, (x_od_dim - p_hit[0] + 10.5) / (out_tail * ux)))))
            elif want_left and (-ux) > 0.2:
                out_tail = max(28.0, (p_hit[0] - min_z_all + 22.0) / (-ux))
                txt_t = float(cfg.get("text_offset_t", 0.58))
            else:
                out_tail = 28.0
                txt_t = float(cfg.get("text_offset_t", 0.56))
            _draw_dxf_radial_dim_gbt(
                msp,
                p_hit,
                c_paper,
                rec["label"],
                ext_past_surf=out_tail,
                center_dist_cap=float(cfg.get("center_dist_cap", 0.0)),
                show_center_cross=bool(cfg.get("show_center_cross", False)),
                show_outer_cross=bool(cfg.get("show_outer_cross", False)),
                arrow_from_center_side=False,
                text_offset_t=txt_t,
            )
            continue

        if "center_dist_cap" in cfg:
            cap_dist = float(cfg["center_dist_cap"])
            txt_t = float(cfg.get("text_offset_t", 0.50))
        elif want_left and ux > 0.2:
            cap_dist = max(26.0, (p_hit[0] - min_z_all + 22.0) / ux)
            txt_t = float(cfg.get("text_offset_t", 0.28))
        elif (not want_left) and (-ux) > 0.2:
            cap_dist = max(26.0, (x_od_dim - p_hit[0] + 20.0) / (-ux))
            txt_t = float(cfg.get("text_offset_t", 0.26))
        else:
            cap_dist = 26.0
            txt_t = float(cfg.get("text_offset_t", 0.50))

        _draw_dxf_radial_dim_gbt(
            msp,
            p_hit,
            c_paper,
            rec["label"],
            ext_past_surf=float(cfg.get("ext_past_surf", 0.0)),
            center_dist_cap=cap_dist,
            show_center_cross=bool(cfg.get("show_center_cross", True)),
            show_outer_cross=bool(cfg.get("show_outer_cross", False)),
            arrow_from_center_side=bool(cfg.get("arrow_from_center_side", True)),
            text_offset_t=txt_t,
        )

    _postprocess_dxf_anti_collision(doc)
    doc.saveas(filepath)


def _export_gbt13323_assembly_dxf(drawing_data: Dict[str, Any], filepath: str):
    """
    Export optical system assembly drawing in the A4 landscape layout with blank '单位'/'Company' cell,
    unsigned dimensions, and sparse optical glass cross-section hatches ('zh' or 'en').
    """
    lang = _normalize_drawing_language(drawing_data.get("language", "zh"))
    doc, msp = _setup_gbt13323_dxf_document(language=lang)

    assembly_elements = drawing_data.get("assembly_elements", [])
    if not assembly_elements:
        doc.saveas(filepath)
        return

    max_od = max(float(e.get("od", 20.0)) for e in assembly_elements)
    total_track = sum(float(e.get("ct", 5.0)) + float(e.get("air_after", 0.0)) for e in assembly_elements)

    axis_y = 132.0
    if drawing_data.get("scale_override") is not None:
        scale = float(drawing_data["scale_override"])
    elif str(drawing_data.get("scale_policy", "standard")).lower() == "fit":
        scale = min(145.0 / max(total_track, 20.0), 82.0 / max(max_od, 10.0))
        scale = max(1.0, min(4.0, round(scale * 4.0) / 4.0))
    else:
        scale = _pick_standard_scale(total_track, max_od, max_w=145.0, max_h=82.0)
    drawing_data["drawing_scale"] = _format_scale_ratio(scale)
    if "title_scale_str" not in drawing_data:
        drawing_data["title_scale_str"] = drawing_data["drawing_scale"]

    # Draw Top-Left System Parameters + BOM Table
    _draw_dxf_assembly_table(msp, drawing_data, x_start=25.0, y_top=205.0)

    # Draw Bottom-Right GB/T 10609.1 Title Block ('单位'/'Company' blank)
    _draw_dxf_title_block(msp, drawing_data, is_assembly=True)

    # Draw Bottom-Left Notes positioned safely above title block (Y >= 58)
    spec_fallback = str(drawing_data.get("design_wavelengths") or ("Waveband" if lang == "en" else "工作波段"))
    default_notes = (
        [
            f"1. Waveband: {spec_fallback};",
            f"2. EFL f' = {drawing_data.get('efl_str', '-')} mm, BFL = {drawing_data.get('bfl_str', '-')} mm;",
            f"3. TOTR = {drawing_data.get('totr_str', '-')} mm, stack = {drawing_data.get('stack_str', '-')} mm;",
            f"4. Concentricity <= {drawing_data.get('coax_tol', '0.005')} mm; spacer parallelism <= {drawing_data.get('para_tol', '0.003')} mm;",
            "5. Stray-light blackening inside barrel; operating temperature: 20 +/- 2 deg C.",
        ]
        if lang == "en"
        else [
            f"1、工作波段：{spec_fallback}；",
            f"2、有效焦距 f'={drawing_data.get('efl_str', '-')}mm，后截距 BFL={drawing_data.get('bfl_str', '-')}mm；",
            f"3、总轨长 TOTR={drawing_data.get('totr_str', '-')}mm，镜组叠层 {drawing_data.get('stack_str', '-')}mm；",
            f"4、各镜片光轴同轴度 ≤ {drawing_data.get('coax_tol', '0.005')}mm，隔圈端面平行度 ≤ {drawing_data.get('para_tol', '0.003')}mm；",
            "5、镜筒内壁消光发黑处理，工作环境温度：20℃±2℃。",
        ]
    )
    notes_list = drawing_data.get("custom_notes") or drawing_data.get("technical_notes") or default_notes
    n_wrapped = sum(
        len(_wrap_cad_note_line(seg, max_units=28.5))
        for note in notes_list
        for seg in note.split("\n")
    )
    h_notes = n_wrapped * 4.4 + len(notes_list) * 1.2
    y_notes_top = max(92.0, min(116.0, 61.0 + h_notes))
    # Place centered assembly layout inside X: 105..282, Y: 72..195
    center_x = 188.0
    x_origin = center_x - 0.5 * total_track * scale
    _draw_dxf_technical_notes(msp, notes_list, x=28.5, y_top=y_notes_top, max_right_x=min(109.0, x_origin - 25.0))
    axis_x0 = max(100.0, x_origin - 15.0)
    axis_x1 = min(286.0, x_origin + total_track * scale + 20.0)
    msp.add_line((axis_x0, axis_y), (axis_x1, axis_y), dxfattribs={"layer": "3_AXIS", "color": 1})

    cur_z = x_origin
    comp_num = 1
    balloon_specs: List[Tuple[int, Any, float, float]] = []
    gap_specs: List[Tuple[int, float, float, float, str]] = []
    for elem_idx, elem in enumerate(assembly_elements):
        comps = elem.get("components", [])
        elem_od = float(elem.get("od", max_od))
        half_od = elem_od / 2.0
        air_after = float(elem.get("air_after", 0.0))

        comp_cur_z = cur_z
        elem_start_z = cur_z
        for c_idx, comp in enumerate(comps):
            r1 = float(comp.get("r1", 0.0))
            r2 = float(comp.get("r2", 0.0))
            k1 = float(comp.get("k1", 0.0))
            k2 = float(comp.get("k2", 0.0))
            ct = float(comp.get("ct", 5.0))

            z_front = comp_cur_z
            z_rear = z_front + ct * scale
            poly, _, _, _, _ = _build_lens_slice_polygon(
                z_front=z_front,
                z_rear=z_rear,
                r1_draw=r1,
                r2_draw=r2,
                k1=k1,
                k2=k2,
                half_od=half_od,
                scale=scale,
                axis_y=axis_y,
                chamfer_front=0.25 if c_idx == 0 else 0.0,
                chamfer_rear=0.25 if c_idx == len(comps) - 1 else 0.0,
                n_pts=32,
                polish_half_front=(float(comp["polish_dia_front"]) / 2.0 if comp.get("polish_dia_front") else None),
                polish_half_rear=(float(comp["polish_dia_rear"]) / 2.0 if comp.get("polish_dia_rear") else None),
            )

            # Place element label centered inside the actual curved slice at height y_loc
            # (using optical-axis vertex midpoint causes contour collisions on strongly curved menisci).
            x_lbl = 0.5 * (z_front + z_rear)
            y_lbl = axis_y + 0.55 * half_od * scale
            best_w = -1.0
            for frac in (0.55, 0.45, 0.65, 0.35, 0.25, 0.72):
                y_loc = frac * half_od
                x_f_y = z_front + _rim_sag(r1, k1, y_loc, comp.get("polish_dia_front")) * scale
                x_r_y = z_rear + _rim_sag(r2, k2, y_loc, comp.get("polish_dia_rear")) * scale
                w_y = x_r_y - x_f_y
                if w_y > best_w:
                    best_w = w_y
                    x_lbl = 0.5 * (x_f_y + x_r_y)
                    y_lbl = axis_y + y_loc * scale
                if frac == 0.55 and w_y >= 4.2:
                    break

            msp.add_lwpolyline(poly, close=True, dxfattribs={"layer": "2_CONTOUR"})
            _draw_dxf_glass_hatch(
                msp,
                poly,
                angle_deg=45.0 if comp_num % 2 == 1 else 135.0,
                y_axis_paper=axis_y,
                keepout_pt=(x_lbl, y_lbl),
            )
            msp.add_text(
                str(comp_num),
                dxfattribs={"height": 2.6, "style": "GB_NUM", "layer": "6_TEXT"},
            ).set_placement((x_lbl, y_lbl), align=TextEntityAlignment.MIDDLE_CENTER)

            comp_num += 1
            comp_cur_z = z_rear

        elem_end_z = comp_cur_z
        if comps:
            c_first = comps[0]
            c_last = comps[-1]
            z_rim_f = elem_start_z + _rim_sag(
                float(c_first.get("r1", 0.0)), float(c_first.get("k1", 0.0)), half_od, c_first.get("polish_dia_front")
            ) * scale
            z_rim_r = elem_end_z + _rim_sag(
                float(c_last.get("r2", 0.0)), float(c_last.get("k2", 0.0)), half_od, c_last.get("polish_dia_rear")
            ) * scale
            x_rim_mid = 0.5 * (z_rim_f + z_rim_r)
        else:
            x_rim_mid = 0.5 * (elem_start_z + elem_end_z)
        balloon_specs.append((elem_idx, elem.get("elem_index", elem_idx + 1), x_rim_mid, axis_y + half_od * scale))

        if air_after > 0.05 and elem_idx < len(assembly_elements) - 1:
            next_z = elem_end_z + air_after * scale
            gap_y = axis_y - max_od * scale * 0.5 - (8.0 + (elem_idx % 2) * 6.5)
            gap_tol = str(drawing_data.get("air_gap_tol", "\u00b10.02") or "")
            gap_txt = f"{air_after:.2f}{gap_tol}"
            gap_specs.append((elem_idx, elem_end_z, next_z, gap_y, gap_txt))

        cur_z = elem_end_z + air_after * scale

    tot_z0 = x_origin
    tot_z1 = cur_z

    # Place air-gap linear dimensions choosing non-crossing left/right shoulders against neighbor extension lines
    if gap_specs:
        ext_xs = sorted({tot_z0, tot_z1} | {gx for _, xa, xb, _, _ in gap_specs for gx in (xa, xb)})
        n_gaps = len(gap_specs)
        gap_txt_h = 2.35
        for g_pos, (elem_idx, xa, xb, gap_y, gap_txt) in enumerate(gap_specs):
            cad_w = max(_measure_dxf_text_width(gap_txt, gap_txt_h, "GB_NUM"), _autocad_safe_text_width(gap_txt, gap_txt_h, 1.0))
            if xb - xa >= cad_w + 4.5:
                sh_side: Optional[str] = None
                sh_anchor: Optional[float] = None
            else:
                right_next = [x for x in ext_xs if x > xb + 0.15]
                left_prev = [x for x in ext_xs if x < xa - 0.15]
                right_clr = (right_next[0] - xb) if right_next else 999.0
                left_clr = (xa - left_prev[-1]) if left_prev else 999.0
                need_clr = cad_w + 5.8
                if right_clr >= need_clr:
                    sh_side, sh_anchor = "right", None
                elif left_clr >= need_clr:
                    sh_side, sh_anchor = "left", None
                elif g_pos == 0:
                    sh_side, sh_anchor = "left", tot_z0
                elif g_pos == n_gaps - 1:
                    sh_side, sh_anchor = "right", tot_z1
                elif right_clr >= left_clr:
                    sh_side, sh_anchor = "right", (right_next[0] if right_next else None)
                else:
                    sh_side, sh_anchor = "left", (left_prev[-1] if left_prev else None)
            _draw_dxf_linear_dim_gbt(
                msp,
                (xa, axis_y),
                (xb, axis_y),
                y_dim=gap_y,
                text=gap_txt,
                shoulder_side=sh_side,
                shoulder_anchor_x=sh_anchor,
                text_height=gap_txt_h,
            )

    # Draw horizontally aligned component balloons (stagger only when adjacent centers < 8.5 mm)
    if balloon_specs:
        min_bx_gap = min(
            (abs(balloon_specs[i + 1][2] - balloon_specs[i][2]) for i in range(len(balloon_specs) - 1)),
            default=99.0,
        )
        base_balloon_y = axis_y + max_od * scale * 0.5 + 10.5
        for elem_idx, elem_num, x_anchor, y_anchor in balloon_specs:
            balloon_y = base_balloon_y if min_bx_gap >= 8.5 else (base_balloon_y + (elem_idx % 2) * 7.5)
            _draw_dxf_balloon(
                msp,
                (x_anchor, balloon_y),
                elem_num,
                (x_anchor, y_anchor),
            )

    tot_y = axis_y - max_od * scale * 0.5 - 22.0
    _draw_dxf_linear_dim_gbt(
        msp,
        (tot_z0, axis_y),
        (tot_z1, axis_y),
        y_dim=tot_y,
        text=f"{total_track:.2f}",
    )

    # Vertical outer-diameter dimension(s) matching eyepiece standard (reusing unified helper)
    if assembly_elements:
        od_tol = str(drawing_data.get("od_tolerance", "-0.05") or "")
        last_el = assembly_elements[-1]
        last_od = float(last_el.get("od", max_od))
        last_comp = last_el["components"][-1]
        od_pre = str(drawing_data.get("od_prefix", ""))
        last_sag = _rim_sag(float(last_comp["r2"]), float(last_comp.get("k2", 0.0)), 0.5 * last_od, last_comp.get("polish_dia_rear"))
        z_r_rim = tot_z1 + last_sag * scale
        x_od_r = min(281.0, max(tot_z1, z_r_rim) + 12.0)
        _draw_dxf_vertical_od_dim(
            msp, z_r_rim, z_r_rim,
            axis_y - 0.5 * last_od * scale, axis_y + 0.5 * last_od * scale,
            x_od_r, f"{od_pre}{last_od:g}", od_tol,
        )

        first_el = assembly_elements[0]
        first_od = float(first_el.get("od", max_od))
        if abs(first_od - last_od) > 0.2:
            first_comp = first_el["components"][0]
            first_sag = _rim_sag(float(first_comp["r1"]), float(first_comp.get("k1", 0.0)), 0.5 * first_od, first_comp.get("polish_dia_front"))
            z_f_rim = x_origin + first_sag * scale
            x_od_l = max(104.5, min(x_origin, z_f_rim) - 12.0)
            first_od_tol = str(first_el.get("od_tolerance") or drawing_data.get("first_od_tolerance") or od_tol)
            _draw_dxf_vertical_od_dim(
                msp, z_f_rim, z_f_rim,
                axis_y - 0.5 * first_od * scale, axis_y + 0.5 * first_od * scale,
                x_od_l, f"{od_pre}{first_od:g}", first_od_tol,
            )

    _postprocess_dxf_anti_collision(doc)
    doc.saveas(filepath)



def _element_outer_diameter(components: List[Dict[str, Any]], od_source: str = "standard") -> Tuple[float, float]:
    """(lens outer diameter, largest clear diameter) of an element.

    'standard': legacy rule, clear aperture + 2 mm rounded up to a stock diameter.
    'model'   : the mechanical semi-diameters of the lens file are the lens edge."""
    max_ca = max(max(2 * c["semi_diameter_front"], 2 * c["semi_diameter_rear"]) for c in components)
    if str(od_source).lower() == "model":
        mech = max(
            max(2 * c.get("mech_semi_diameter_front", c["semi_diameter_front"]),
                2 * c.get("mech_semi_diameter_rear", c["semi_diameter_rear"]))
            for c in components
        )
        return round(mech, 4), max_ca
    raw_od = max_ca + 2.0
    for std in (10.0, 12.0, 12.7, 15.0, 16.0, 20.0, 25.0, 25.4, 30.0, 38.1, 50.0, 50.8):
        if std >= raw_od:
            return std, max_ca
    return float(math.ceil(raw_od)), max_ca


def _flat_land_polish_diameters(comp: Dict[str, Any]) -> Dict[str, float]:
    """Polished diameters of concave faces whose clear semi-diameter is smaller than the
    lens edge: the sphere stops there and a flat land runs out to the rim."""
    out = {}
    for side, r_key, concave in (("front", "radius_front", lambda r: r < -1e-9), ("rear", "radius_rear", lambda r: r > 1e-9)):
        clear = float(comp[f"semi_diameter_{side}"])
        mech = float(comp.get(f"mech_semi_diameter_{side}", clear))
        if concave(float(comp[r_key])) and clear < mech - 0.05:
            out[f"polish_dia_{side}"] = round(2.0 * clear, 4)
    return out


def _rim_sag(radius: float, conic: float, half_od: float, polish_dia: Optional[float]) -> float:
    """Sag of a face at the lens rim; a flat land keeps the sag of its polished diameter."""
    y = min(half_od, float(polish_dia) / 2.0) if polish_dia else half_od
    return _calculate_sag(radius, conic, y)


def _resolve_drawing_overrides(overrides: Optional[Union[str, Dict[str, Any]]]) -> Dict[str, Any]:
    """Overrides come as a dict or as the path of a UTF-8 JSON file."""
    if overrides is None:
        return {}
    if isinstance(overrides, str):
        with open(overrides, "r", encoding="utf-8") as fh:
            overrides = json.load(fh)
    if not isinstance(overrides, dict):
        raise ValueError("overrides must be a dict or the path of a JSON file holding one.")
    return overrides


def _apply_drawing_overrides(dwg: Dict[str, Any], overrides: Dict[str, Any], key: str) -> Dict[str, Any]:
    """Merge 'common' and then the entry of this drawing into its data.

    overrides = {"common": {...}, "elements": {"1": {...}, "3a": {...}}, "assembly": {...}}
    A list under "elements" inside an entry updates the lens slices one by one; every
    other key replaces the generated value (tolerances, notes, names, layout hints ...)."""
    entry = overrides.get("assembly") if key == "assembly" else (overrides.get("elements") or {}).get(str(key))
    for src in (overrides.get("common"), entry):
        if not src:
            continue
        for k, v in src.items():
            if k == "elements" and isinstance(v, list):
                for sl, upd in zip(dwg.get("elements", []), v):
                    if upd:
                        sl.update(upd)
            else:
                dwg[k] = copy.deepcopy(v)
    return dwg


def zemax_export_optical_drawing(
    element_index: Optional[Union[int, str]] = None,
    output_dir: Optional[str] = None,
    project_name: Optional[str] = None,
    drawing_standard: str = "GB/T 13323",
    iso_tolerance_grade: str = "Precision",
    export_assembly: bool = True,
    generate_2d_plot: bool = True,
    export_dxf: bool = True,
    od_source: str = "standard",
    first_surface: Optional[int] = None,
    last_surface: Optional[int] = None,
    split_cemented: bool = False,
    overrides: Optional[Union[str, Dict[str, Any]]] = None,
    language: str = "zh",
) -> Dict[str, Any]:
    """
    Generate manufacturing-compliant optical engineering drawings under a single pure
    standard ('GB/T 13323' or 'ISO 10110', never mixed) and in the user's requested
    language ('zh' for Chinese or 'en' for English).
    """
    if str(od_source).lower() not in ("standard", "model"):
        return {"status": "error", "message": "od_source must be 'standard' or 'model'."}
    try:
        std_norm = _normalize_drawing_standard(drawing_standard)
        lang_norm = _normalize_drawing_language(language)
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    try:
        overrides = _resolve_drawing_overrides(overrides)
    except (OSError, ValueError) as exc:
        return {"status": "error", "message": f"Could not read overrides: {exc}"}

    session = ZOSSession.get_instance()
    sys = session.system

    num_surfs = sys.LDE.NumberOfSurfaces
    if num_surfs < 4:
        return {
            "status": "error",
            "message": "Optical system too simple for export (need at least one lens). Load a valid design with zemax_load_file.",
        }

    if project_name:
        set_active_project(project_name)
    active_proj = get_active_project_name()

    output_dir = resolve_project_directory_path(
        output_dir, subfolder="drawings", project_name=active_proj
    )

    elements = _extract_lens_elements(sys)
    if first_surface is not None or last_surface is not None:
        lo = int(first_surface) if first_surface is not None else 0
        hi = int(last_surface) if last_surface is not None else int(num_surfs)
        elements = [e for e in elements if e["surface_start"] >= lo and e["surface_end"] <= hi]
    if not elements:
        return {"status": "error", "message": "No optical lens elements found in the current system (or in the given surface range)."}

    metadata = _system_drawing_metadata(sys, session.ZOSAPI, elements, image_surface=last_surface)
    if metadata["lens_stack_length_mm"] is None:
        return {"status": "error", "message": "Axial drawings require a centered, forward-going sequential system; this geometry needs a separate mechanical layout."}

    tolerance_presets = {
        "commercial": {
            "iso_0_val": "10 nm/cm",
            "iso_1_val": "5\u00d70.25",
            "iso_2_val": "2; 3",
            "iso_3_val": "5(2)",
            "iso_3_rms": "\u2264 0.10 \u03bcm",
            "iso_4_val": "3'",
            "iso_5_val": "5\u00d70.4; L1\u00d70.04",
            "iso_rq": "2.0 nm",
            "iso_dnd": "\u00b10.001",
            "iso_dvd": "\u00b10.8%",
            "iso_0": "0/ 10 nm/cm",
            "iso_1": "1/ 5\u00d70.25",
            "iso_2": "2/ 2; 3",
            "iso_3": "3/ 5(2) (RMS \u2264 0.10 \u03bcm)",
            "iso_4": "4/ 3'",
            "iso_5": "5/ 5\u00d70.4; L1\u00d70.04",
            "barrel_fit": "H7/f7",
            "ct_tol": "\u00b10.10",
            "dia_tol": "-0.10",
            "radius_tol": "\u00b10.2%",
            "delta_nd": "3C", "delta_nf_nc": "3C", "homogeneity": "3", "stress_biref": "2",
            "striae": "2", "bubbles": "2", "N": "5", "delta_N": "1.0", "delta_R": "B",
            "B": "V", "wedge_chi": "3'"
        },
        "precision": {
            "iso_0_val": "5 nm/cm",
            "iso_1_val": "3\u00d70.16",
            "iso_2_val": "1; 2",
            "iso_3_val": "3(1/0.5)",
            "iso_3_rms": "\u2264 0.05 \u03bcm",
            "iso_4_val": "1'",
            "iso_5_val": "3\u00d70.16; L1\u00d70.01",
            "iso_rq": "1.0 nm",
            "iso_dnd": "\u00b10.0005",
            "iso_dvd": "\u00b10.5%",
            "iso_0": "0/ 5 nm/cm",
            "iso_1": "1/ 3\u00d70.16",
            "iso_2": "2/ 1; 2",
            "iso_3": "3/ 3(1/0.5) (RMS \u2264 0.05 \u03bcm)",
            "iso_4": "4/ 1'",
            "iso_5": "5/ 3\u00d70.16; L1\u00d70.01",
            "barrel_fit": "H7/g6",
            "ct_tol": "\u00b10.02",
            "dia_tol": "-0.05",
            "radius_tol": "\u00b10.1%",
            "delta_nd": "2C", "delta_nf_nc": "2C", "homogeneity": "2", "stress_biref": "1",
            "striae": "1", "bubbles": "1", "N": "3", "delta_N": "0.3", "delta_R": "A",
            "B": "IV", "wedge_chi": "1'"
        },
        "high-precision": {
            "iso_0_val": "2 nm/cm",
            "iso_1_val": "1\u00d70.10",
            "iso_2_val": "1; 1",
            "iso_3_val": "1(0.5/0.2)",
            "iso_3_rms": "\u2264 0.02 \u03bcm",
            "iso_4_val": "30\"",
            "iso_5_val": "1\u00d70.10; L1\u00d70.005",
            "iso_rq": "0.5 nm",
            "iso_dnd": "\u00b10.0002",
            "iso_dvd": "\u00b10.3%",
            "iso_0": "0/ 2 nm/cm",
            "iso_1": "1/ 1\u00d70.10",
            "iso_2": "2/ 1; 1",
            "iso_3": "3/ 1(0.5/0.2) (RMS \u2264 0.02 \u03bcm)",
            "iso_4": "4/ 30\"",
            "iso_5": "5/ 1\u00d70.10; L1\u00d70.005",
            "barrel_fit": "H6/g5",
            "ct_tol": "\u00b10.01",
            "dia_tol": "-0.02",
            "radius_tol": "\u00b10.05%",
            "delta_nd": "1A", "delta_nf_nc": "1A", "homogeneity": "1", "stress_biref": "1",
            "striae": "1", "bubbles": "1", "N": "2", "delta_N": "0.2", "delta_R": "A",
            "B": "III", "wedge_chi": "30\""
        },
    }
    tols = tolerance_presets.get(iso_tolerance_grade.lower(), tolerance_presets["precision"])

    # Determine targets
    is_assembly_only = str(element_index).lower() in ["assembly", "-1"]
    target_elements = [] if is_assembly_only else elements
    if element_index is not None and not is_assembly_only:
        filtered = [e for e in elements if e["element_index"] == int(element_index)]
        if not filtered:
            return {
                "status": "error",
                "message": f"Element {element_index} not found. System has {len(elements)} elements.",
            }
        target_elements = filtered

    generated_drawings = []

    def _emit_element_drawing(dwg: Dict[str, Any], tag: str, elem_obj: Dict[str, Any], elem_slices_ref: List[Dict[str, Any]]):
        """Write DXF / PNG / pure single-standard Markdown of one element (or split lens)."""
        png_path = os.path.join(output_dir, f"drawing_element_{tag}.png")
        dxf_path = os.path.join(output_dir, f"drawing_element_{tag}.dxf")
        png_rendered = False
        if export_dxf and EZDXF_AVAILABLE:
            try:
                _export_gbt13323_element_dxf(dwg, dxf_path)
                dwg["dxf_drawing_file"] = dxf_path
                if generate_2d_plot:
                    png_rendered = _render_dxf_to_png(dxf_path, png_path)
            except Exception as e:
                dwg["dxf_error"] = str(e)
        if generate_2d_plot and not png_rendered:
            _render_gbt13323_element_drawing(dwg, png_path)
        dwg["drawing_image_file"] = png_path

        if std_norm == "ISO 10110":
            iso_md_filepath = os.path.join(output_dir, f"iso10110_drawing_element_{tag}.md")
            comps_iso = elem_obj["components"]
            c0_i = comps_iso[0]
            cl_i = comps_iso[-1]
            od_i = float(dwg["od"])
            ca_i = float(dwg["ca"])
            iso_spec = {
                "language": lang_norm,
                "tolerance_grade": iso_tolerance_grade,
                "barrel_fit": tols["barrel_fit"],
                "iso_lambda_str": dwg.get("iso_lambda_str", "632.8 nm"),
                "design_wavelengths": dwg.get("design_wavelengths", "-"),
                "element_index": tag,
                "element_type": elem_obj["element_type"],
                "surfaces": f"S{elem_obj['surface_start']} - S{elem_obj['surface_end']}",
                "material": "/".join(c["material"] for c in comps_iso),
                "mechanical_diameter_od_mm": od_i,
                "diameter_tolerance": dwg.get("od_tolerance", tols["dia_tol"]),
                "center_thickness_ct_mm": round(elem_obj["total_center_thickness"], 4),
                "center_thickness_tolerance": tols["ct_tol"],
                "edge_thickness_et_mm": round(
                    elem_obj["total_center_thickness"]
                    - _rim_sag(c0_i["radius_front"], c0_i["conic_front"], od_i / 2.0, elem_slices_ref[0].get("polish_dia_front"))
                    + _rim_sag(cl_i["radius_rear"], cl_i["conic_rear"], od_i / 2.0, elem_slices_ref[-1].get("polish_dia_rear")),
                    4,
                ),
                "flat_land_width_mm": round((od_i - ca_i) / 2.0, 3),
                "protective_chamfer_mm": "0.3 x 45\u00b0",
                "surface_1": {
                    "radius_r1_mm": round(c0_i["radius_front"], 4) if c0_i["radius_front"] != 0 else "Plano (Infinity)",
                    "conic_k1": c0_i["conic_front"],
                    "clear_aperture_ca1_mm": round(2 * c0_i["semi_diameter_front"], 3),
                    "radius_tolerance": tols["radius_tol"],
                    "surface_form_iso3": tols["iso_3"],
                    "centering_iso4": tols["iso_4"],
                    "imperfection_iso5": tols["iso_5"],
                    "roughness_rq": tols["iso_rq"],
                },
                "surface_2": {
                    "radius_r2_mm": round(cl_i["radius_rear"], 4) if cl_i["radius_rear"] != 0 else "Plano (Infinity)",
                    "conic_k2": cl_i["conic_rear"],
                    "clear_aperture_ca2_mm": round(2 * cl_i["semi_diameter_rear"], 3),
                    "radius_tolerance": tols["radius_tol"],
                    "surface_form_iso3": tols["iso_3"],
                    "centering_iso4": tols["iso_4"],
                    "imperfection_iso5": tols["iso_5"],
                    "roughness_rq": tols["iso_rq"],
                },
                "material_tolerances": {
                    "stress_birefringence_iso0": tols["iso_0"],
                    "bubbles_iso1": tols["iso_1"],
                    "inhomogeneity_iso2": tols["iso_2"],
                },
                "coating": dwg["coating"],
            }
            _write_element_markdown_drawing(iso_spec, iso_md_filepath)
            dwg["markdown_file"] = iso_md_filepath
            dwg["iso_markdown_file"] = iso_md_filepath
        else:
            md_path = os.path.join(output_dir, f"gbt13323_drawing_element_{tag}.md")
            _write_gbt13323_element_markdown(dwg, md_path)
            dwg["markdown_file"] = md_path
            dwg["gbt_markdown_file"] = md_path

        compact = {
            "element_index": dwg["element_index"],
            "drawing_name": dwg["drawing_name"],
            "drawing_code": dwg["drawing_code"],
            "material": dwg["material"],
            "od": dwg["od"],
            "ca": dwg["ca"],
            "drawing_scale": dwg["drawing_scale"],
            "coating": dwg["coating"],
            "design_wavelengths": dwg["design_wavelengths"],
            "drawing_image_file": dwg["drawing_image_file"],
            "markdown_file": dwg["markdown_file"],
            "elements": dwg["elements"],
        }
        if "dxf_drawing_file" in dwg:
            compact["dxf_drawing_file"] = dwg["dxf_drawing_file"]
        if "dxf_error" in dwg:
            compact["dxf_error"] = dwg["dxf_error"]
        if "gbt_markdown_file" in dwg:
            compact["gbt_markdown_file"] = dwg["gbt_markdown_file"]
        if "iso_markdown_file" in dwg:
            compact["iso_markdown_file"] = dwg["iso_markdown_file"]
        generated_drawings.append(compact)

    # 1. Process Individual Elements
    for elem in target_elements:
        e_idx = elem["element_index"]
        e_type = elem["element_type"]
        components = elem["components"]

        mech_od, max_ca = _element_outer_diameter(components, od_source)
        model_od = str(od_source).lower() == "model"

        elem_slices = []
        for c_i, comp in enumerate(components):
            elem_slices.append({
                "index": c_i + 1,
                "r1": round(comp["radius_front"], 4),
                "r2": round(comp["radius_rear"], 4),
                "k1": comp["conic_front"],
                "k2": comp["conic_rear"],
                "t": round(comp["thickness"], 4),
                "t_tolerance": tols["ct_tol"],
                "material": comp["material"],
                **(_flat_land_polish_diameters(comp) if model_od else {}),
            })

        mat_str = "\n".join(c["material"] for c in components)
        if lang_norm == "en":
            type_names = {
                "single_lens": "Singlet",
                "cemented_doublet": "Doublet",
                "cemented_multiplet": "Triplet" if len(components) == 3 else f"{len(components)}-Element",
                "optical_window": "Window",
            }
            type_label = type_names.get(e_type, "Lens")
            dwg_elem_name = f"Optical Element\n{type_label} {e_idx}"
        else:
            type_names = {
                "single_lens": "单透镜",
                "cemented_doublet": "双胶合透镜组",
                "cemented_multiplet": "三胶合透镜组" if len(components) == 3 else f"{len(components)}胶合透镜组",
                "optical_window": "平晶/盖玻片",
            }
            type_label = type_names.get(e_type, "透镜元件")
            dwg_elem_name = f"光学元件\n{type_label} {e_idx}"

        primary_wave_idx = 1
        primary_wave_nm = ""
        try:
            zos_api = session.ZOSAPI
            waves_obj = sys.SystemData.Wavelengths
            for wi in range(1, int(waves_obj.NumberOfWavelengths) + 1):
                if waves_obj.GetWavelength(wi).IsPrimary:
                    primary_wave_idx = wi
                    primary_wave_nm = f"{float(waves_obj.GetWavelength(wi).Wavelength) * 1000.0:g}"
                    break
            if not primary_wave_nm and int(waves_obj.NumberOfWavelengths) >= 1:
                primary_wave_nm = f"{float(waves_obj.GetWavelength(1).Wavelength) * 1000.0:g}"
        except Exception:
            zos_api = None

        elem_efl, elem_bfl = _compute_element_paraxial_efl_bfl(sys, zos_api, elem, primary_wave_idx)
        efl_str_val = f"{elem_efl:.2f}" if elem_efl is not None else "-"
        bfl_str_val = f"{elem_bfl:.2f}" if elem_bfl is not None else "-"

        sep_mat = ", " if lang_norm == "en" else "、"
        mat_note = (
            sep_mat.join(f"L{ci + 1}: {c['material']}" for ci, c in enumerate(components))
            if len(components) > 1
            else components[0]["material"]
        )
        coat_desc = _format_coating_note(sys, elem, metadata["spectral_range"], language=lang_norm)
        if lang_norm == "en":
            wave_note = (
                f"5. EFL and BFL referenced to {primary_wave_nm} nm (band: {metadata['design_wavelengths']})."
                if primary_wave_nm
                else f"5. EFL and BFL referenced to {metadata['design_wavelengths']}."
            )
            if std_norm == "ISO 10110":
                elem_notes = [
                    f"1. Optical glass: {mat_note} per ISO 10110-2/-3/-4.",
                    "2. Edge bevels 0.3x45 deg max; no chips or cracks.",
                    "3. Optical cement 0.01-0.02 mm." if len(components) > 1 else f"3. Ground rim OD {tols['barrel_fit']} barrel fit.",
                    f"4. {coat_desc}; surface imperfections {tols['iso_5_val']} per ISO 10110-7.",
                    wave_note,
                ]
            else:
                elem_notes = [
                    f"1. Optical glass: {mat_note} (GB/T 903-2019).",
                    "2. Unspecified chamfers 0.3x45 deg; no edge chips.",
                    "3. Optical cement thickness 0.01-0.02 mm." if len(components) > 1 else "3. Fine-ground rim Ra <= 1.6.",
                    f"4. {coat_desc}; surface grade {tols['B']} (GB/T 1185-2006).",
                    wave_note,
                ]
        else:
            wave_note = (
                f"5、焦距及后截距对应波长：{primary_wave_nm}nm（设计波段：{metadata['design_wavelengths']}）。"
                if primary_wave_nm and primary_wave_nm in metadata["design_wavelengths"]
                else f"5、焦距及后截距对应设计波长：{metadata['design_wavelengths']}。"
            )
            if metadata.get("wavelengths_nm") and len(metadata["wavelengths_nm"]) > 1:
                wave_note = f"5、焦距及后截距对应波长：{primary_wave_nm or metadata['design_wavelengths']}nm（全波段：{metadata['design_wavelengths']}）。"
            if std_norm == "ISO 10110":
                elem_notes = [
                    f"1、材料采用指定牌号光学玻璃（{mat_note}），内质符合 ISO 10110-2/-3/-4；",
                    "2、未注倒角按图注执行，棱边不得崩边；",
                    "3、胶合采用环氧树脂或光敏胶，胶层厚度 0.01~0.02mm；" if len(components) > 1 else f"3、机械外圆磨削精加工，镜筒配合按 {tols['barrel_fit']}；",
                    f"4、{coat_desc}，表面瑕疵按 ISO 10110-7 取 {tols['iso_5_val']}；",
                    wave_note,
                ]
            else:
                elem_notes = [
                    f"1、材料采用指定牌号优质光学玻璃（{mat_note}）；",
                    "2、未注倒角按图注执行，棱边不得崩边；",
                    "3、胶合采用环氧树脂或光敏胶，胶层厚度 0.01~0.02mm；" if len(components) > 1 else "3、机械外圆磨砂加工，表面粗糙度 1.6；",
                    f"4、{coat_desc}，表面疵病 {tols['B']} 级（GB/T 1185-2006）；",
                    wave_note,
                ]

        dwg_data = {
            **metadata,
            "drawing_standard": std_norm,
            "language": lang_norm,
            "drawing_date": "",
            "element_index": e_idx,
            "drawing_name": dwg_elem_name,
            "drawing_code": f"OPT-{active_proj.upper()[:6]}-E{e_idx:02d}",
            "material": mat_str,
            "od": mech_od,
            "ca": round(max_ca, 2),
            "od_tolerance": tols["dia_tol"],
            "drawing_scale": "2:1",
            "delta_nd": tols["delta_nd"],
            "delta_nf_nc": tols["delta_nf_nc"],
            "homogeneity": tols["homogeneity"],
            "stress_biref": tols["stress_biref"],
            "striae": tols["striae"],
            "bubbles": tols["bubbles"],
            "N": tols["N"],
            "delta_N": tols["delta_N"],
            "delta_R": tols["delta_R"],
            "B": tols["B"],
            "wedge_chi": tols["wedge_chi"],
            "iso_dnd": tols["iso_dnd"],
            "iso_dvd": tols["iso_dvd"],
            "iso_0_val": tols["iso_0_val"],
            "iso_1_val": tols["iso_1_val"],
            "iso_2_val": tols["iso_2_val"],
            "iso_3_val": tols["iso_3_val"],
            "iso_3_rms": tols["iso_3_rms"],
            "iso_4_val": tols["iso_4_val"],
            "iso_5_val": tols["iso_5_val"],
            "iso_rq": tols["iso_rq"],
            "iso_lambda_str": "632.8 nm",
            "coating": _element_coating(sys, elem),
            "efl_str": efl_str_val,
            "bfl_str": bfl_str_val,
            "ca_str": f"{max_ca:.1f}",
            "technical_notes": elem_notes,
            "elements": elem_slices,
        }

        base_dwg_data = copy.deepcopy(dwg_data)          # before overrides: source of the split part drawings
        _apply_drawing_overrides(dwg_data, overrides, str(e_idx))
        _emit_element_drawing(dwg_data, str(e_idx), elem, dwg_data["elements"])

        # One part drawing per lens of a cemented group (each lens is polished on its own)
        if split_cemented and len(components) > 1:
            for c_i, comp in enumerate(components):
                tag = f"{e_idx}{chr(ord('a') + c_i)}"
                part = copy.deepcopy(base_dwg_data)
                sl = dict(part["elements"][c_i])
                sl.update({"index": 1, "mark_front": c_i == 0, "mark_rear": c_i == len(components) - 1})
                if c_i > 0:
                    sl["chamfer_front"] = 0.0
                if c_i < len(components) - 1:
                    sl["chamfer_rear"] = 0.0
                part_elem = {
                    "element_type": "single_lens",
                    "surface_start": comp["surface_front"],
                    "surface_end": comp["surface_rear"],
                    "total_center_thickness": comp["thickness"],
                    "components": [comp],
                }
                p_efl, p_bfl = _compute_element_paraxial_efl_bfl(sys, zos_api, part_elem, primary_wave_idx)
                part_ca = max(2 * comp["semi_diameter_front"], 2 * comp["semi_diameter_rear"])
                part_notes = list(part["technical_notes"])
                if lang_norm == "en":
                    part_notes[0] = f"1. Optical glass: {comp['material']};"
                    part_notes[2] = f"3. Sub-element {c_i + 1} of cemented group {e_idx}; unmarked face is cemented (uncoated)."
                    part_name = f"Optical Element\nSinglet {tag}"
                else:
                    part_notes[0] = f"1、材料采用指定牌号优质光学玻璃（{comp['material']}）；"
                    part_notes[2] = f"3、本件为胶合件 {e_idx} 的第 {c_i + 1} 片，无 ⊕ 标记的面为胶合面，不镀膜；"
                    part_name = f"光学元件\n单透镜 {tag}"
                part.update({
                    "element_index": tag,
                    "drawing_name": part_name,
                    "drawing_code": f"OPT-{active_proj.upper()[:6]}-E{e_idx:02d}{chr(ord('A') + c_i)}",
                    "material": comp["material"],
                    "ca": round(part_ca, 2),
                    "ca_str": f"{part_ca:.1f}",
                    "efl_str": f"{p_efl:.2f}" if p_efl is not None else "-",
                    "bfl_str": f"{p_bfl:.2f}" if p_bfl is not None else "-",
                    "technical_notes": part_notes,
                    "elements": [sl],
                })
                _apply_drawing_overrides(part, overrides, tag)
                _emit_element_drawing(part, tag, part_elem, part["elements"])

    # 2. Process System Assembly Drawing
    assembly_drawing_info = None
    if export_assembly or is_assembly_only:
        num_surfs = sys.LDE.NumberOfSurfaces
        assembly_elements = []
        for e_i, elem in enumerate(elements):
            s_end = elem["surface_end"]
            air_after = 0.0
            if e_i < len(elements) - 1 and s_end < num_surfs:
                for gap_index in range(s_end, elements[e_i + 1]["surface_start"]):
                    t_val = float(sys.LDE.GetSurfaceAt(gap_index).Thickness)
                    if math.isfinite(t_val) and abs(t_val) < 1e4:
                        air_after += t_val

            comps = []
            for comp in elem["components"]:
                comps.append({
                    "r1": round(comp["radius_front"], 4),
                    "r2": round(comp["radius_rear"], 4),
                    "k1": comp["conic_front"],
                    "k2": comp["conic_rear"],
                    "ct": round(comp["thickness"], 4),
                    "ca": round(max(2 * comp["semi_diameter_front"], 2 * comp["semi_diameter_rear"]), 2),
                    "material": comp["material"],
                    **(_flat_land_polish_diameters(comp) if str(od_source).lower() == "model" else {}),
                })

            mech_od = _element_outer_diameter(elem["components"], od_source)[0]

            assembly_elements.append({
                "elem_index": elem["element_index"],
                "components": comps,
                "od": mech_od,
                "ct": round(elem["total_center_thickness"], 4),
                "air_after": round(air_after, 4)
            })

        efl_str = "-"
        na_str = "-"
        fov_str = "-"
        pupil_str = "-"
        immersion_str = _DRAWING_I18N[lang_norm]["air_medium"]
        axial_color_str = "-"
        f_num_computed = "-"
        try:
            zos = session.ZOSAPI
            waves = sys.SystemData.Wavelengths
            primary_wave = next((i for i in range(1, int(waves.NumberOfWavelengths) + 1)
                                 if waves.GetWavelength(i).IsPrimary), 1)
            if first_surface is not None or last_surface is not None:
                efl_num = sys.MFE.GetOperandValue(zos.Editors.MFE.MeritOperandType.EFLY,
                                                  elements[0]["surface_start"], elements[-1]["surface_end"], 0, 0, 0, 0, 0, 0)
            else:
                efl_num = sys.MFE.GetOperandValue(zos.Editors.MFE.MeritOperandType.EFFL, 0, primary_wave, 0, 0, 0, 0, 0, 0)
            if abs(efl_num) > 0.001 and abs(efl_num) < 1e5:
                efl_str = f"{efl_num:.2f}"
        except Exception:
            efl_num = 0.0

        try:
            sd = sys.SystemData
            ap_type = str(sd.Aperture.ApertureType)
            ap_val = float(sd.Aperture.ApertureValue)
            if ((first_surface is not None or last_surface is not None) and "EntrancePupil" in ap_type
                    and ap_val > 0 and abs(efl_num) > 0.001):
                f_num_computed = f"F/{abs(efl_num) / ap_val:.2f}"
            elif ap_type == "ObjectSpaceNA":
                na_str = f"{ap_val:.2f}"
            elif ap_type == "ImageSpaceFNum" and ap_val > 0:
                f_num_computed = f"F/{ap_val:.2f}"
        except Exception:
            pass

        try:
            zos = session.ZOSAPI
            expd = sys.MFE.GetOperandValue(zos.Editors.MFE.MeritOperandType.EXPD, 0, 0, 0, 0, 0, 0, 0, 0)
            if 0.001 < abs(expd) < 1e5:
                pupil_str = f"\u03a6 {abs(expd):.2f} mm"
                if f_num_computed == "-" and na_str == "-" and abs(efl_num) > 0.001:
                    f_num_computed = f"F/{abs(efl_num / expd):.2f}"
            axcl = sys.MFE.GetOperandValue(zos.Editors.MFE.MeritOperandType.AXCL, 0, 0, 0, 0, 0, 0, 0, 0)
            if abs(axcl) < 1e3:
                axial_color_str = f"{abs(axcl) * 1000.0:.1f} \u03bcm"
        except Exception:
            pass

        try:
            flds = sys.SystemData.Fields
            max_f = max(
                math.hypot(float(flds.GetField(i).X), float(flds.GetField(i).Y))
                for i in range(1, int(flds.NumberOfFields) + 1)
            )
            if "Angle" in str(flds.GetFieldType()):
                fov_str = f"2\u03c9 = {2.0 * max_f:.2f}\u00b0"
            elif max_f > 0:
                fov_str = f"\u03a6 {2.0 * max_f:.2f} mm"
        except Exception:
            pass

        try:
            obj_mat = str(sys.LDE.GetSurfaceAt(0).Material).strip()
            if obj_mat:
                immersion_str = obj_mat
        except Exception:
            pass

        proj_clean = active_proj.replace("_", " ").title()
        dwg_name_title = f"{proj_clean}\n{(_DRAWING_I18N[lang_norm]['asm_fallback'])}"
        bfl_val = float(metadata.get("rear_image_gap_mm") or 0.0)
        bfl_str = f"{bfl_val:.2f}" if bfl_val > 0.001 else "-"
        grade_l = str(iso_tolerance_grade or "precision").lower()
        gap_tol_str = "\u00b10.01" if "high" in grade_l else ("\u00b10.05" if "comm" in grade_l else "\u00b10.02")
        coax_tol_str = "0.002" if "high" in grade_l else ("0.010" if "comm" in grade_l else "0.005")
        para_tol_str = "0.001" if "high" in grade_l else ("0.008" if "comm" in grade_l else "0.003")

        if lang_norm == "en":
            cent_note = (
                f"4. Cemented groups centered per ISO 10110-6 (4/ {tols['iso_4_val']});"
                if std_norm == "ISO 10110"
                else f"4. Cemented groups centered to wedge <= {tols['wedge_chi']};"
            )
            asm_notes = [
                f"1. Waveband: {metadata['spectral_range']}, {f_num_computed}, {fov_str};",
                f"2. EFL f' = {efl_str} mm, BFL = {bfl_str} mm;",
                f"3. Optical element concentricity <= {coax_tol_str} mm; spacer parallelism <= {para_tol_str} mm;",
                cent_note,
                "5. Matte-black internal barrel finish; operating temperature: 20 +/- 2 deg C.",
            ]
        else:
            cent_note = (
                f"4、胶合件定心按 ISO 10110-6（4/ {tols['iso_4_val']}）；"
                if std_norm == "ISO 10110"
                else f"4、胶合件须定心对中，偏角差 χ ≤ {tols['wedge_chi']}；"
            )
            asm_notes = [
                f"1、波段：{metadata['spectral_range']}，{f_num_computed}，{fov_str}；",
                f"2、焦距 f'={efl_str}mm，后截距 BFL={bfl_str}mm；",
                f"3、各镜片光轴同轴度 ≤ {coax_tol_str}mm，隔圈平行度 ≤ {para_tol_str}mm；",
                cent_note,
                "5、镜筒内壁消光发黑处理，工作温度：20℃±2℃。",
            ]

        asm_dwg_data = {
            **metadata,
            "drawing_standard": std_norm,
            "language": lang_norm,
            "drawing_date": "",
            "drawing_name": dwg_name_title,
            "drawing_code": f"ASM-{active_proj.upper()[:8]}-00",
            "drawing_scale": "2:1",
            "od": max(e["od"] for e in assembly_elements),
            "od_tolerance": tols["dia_tol"],
            "air_gap_tol": gap_tol_str,
            "coax_tol": coax_tol_str,
            "para_tol": para_tol_str,
            "na_str": na_str,
            "f_num_str": f"NA {na_str}" if na_str != "-" else f_num_computed,
            "efl_str": efl_str,
            "bfl_str": bfl_str,
            "fov_str": fov_str,
            "pupil_str": pupil_str,
            "immersion_str": immersion_str,
            "coverglass_str": "-",
            "rms_wavefront": "-",
            "axial_color": axial_color_str,
            "concentricity": f"< {coax_tol_str}",
            "barrel_fit": tols["barrel_fit"],
            "assembly_elements": assembly_elements,
            "technical_notes": asm_notes,
        }

        _apply_drawing_overrides(asm_dwg_data, overrides, "assembly")
        asm_png_path = os.path.join(output_dir, "drawing_assembly.png")
        asm_md_path = os.path.join(output_dir, "drawing_assembly.md")

        _write_assembly_markdown_drawing(asm_dwg_data, asm_md_path)
        asm_dxf_path = os.path.join(output_dir, "drawing_assembly.dxf")
        asm_png_rendered = False

        if export_dxf and EZDXF_AVAILABLE:
            try:
                _export_gbt13323_assembly_dxf(asm_dwg_data, asm_dxf_path)
                if generate_2d_plot:
                    asm_png_rendered = _render_dxf_to_png(asm_dxf_path, asm_png_path)
            except Exception as e:
                asm_dxf_path = f"error: {str(e)}"

        if generate_2d_plot and not asm_png_rendered:
            _render_gbt13323_assembly_drawing(asm_dwg_data, asm_png_path)

        assembly_drawing_info = {
            "assembly_markdown_file": asm_md_path,
            "assembly_image_file": asm_png_path,
            "assembly_dxf_file": asm_dxf_path,
            "total_track_length": metadata["total_track_length_mm"],
            "lens_stack_length_mm": metadata["lens_stack_length_mm"],
            "rear_image_gap_mm": metadata["rear_image_gap_mm"],
            "object_working_distance_mm": metadata["object_working_distance_mm"],
            "object_at_infinity": metadata["object_at_infinity"],
            "distance_basis": metadata["distance_basis"],
            "elements_count": len(assembly_elements),
        }

    return {
        "status": "success",
        "output_directory": output_dir,
        "standard": "ISO 10110" if std_norm == "ISO 10110" else "GB/T 13323-2009",
        "language": lang_norm,
        "tolerance_grade": iso_tolerance_grade,
        "barrel_fit": tols["barrel_fit"],
        "drawings_count": len(generated_drawings),
        "element_drawings": generated_drawings,
        "assembly_drawing": assembly_drawing_info,
    }


def zemax_export_prescription_for_cad(
    margin_mm: float = 2.0,
    output_filepath: Optional[str] = None,
    project_name: Optional[str] = None,
    barrel_radial_clearance_mm: float = 0.05,
    allow_stepped_spacers: bool = False,
    od_source: str = "standard",
    tolerance_grade: str = "Precision",
) -> Dict[str, Any]:
    """
    Opto-Mechanical Bridge Tool: Translates active prescription into clean SolidWorks payloads
    (stepped spacers opt-in, dual front/rear retaining ring ISO threads, smooth h6 barrel).
    """
    if isinstance(margin_mm, str) and output_filepath is None:
        output_filepath = margin_mm
        margin_mm = 2.0
    else:
        try:
            margin_mm = float(margin_mm)
        except (TypeError, ValueError):
            return {"status": "error", "message": "margin_mm must be finite and positive."}

    if not math.isfinite(margin_mm) or margin_mm <= 0:
        return {"status": "error", "message": "margin_mm must be finite and positive."}
    if not math.isfinite(barrel_radial_clearance_mm) or barrel_radial_clearance_mm < 0:
        return {"status": "error", "message": "barrel_radial_clearance_mm must be finite and nonnegative."}
    od_source_norm = str(od_source).lower().strip()
    if od_source_norm not in ("standard", "model"):
        return {"status": "error", "message": "od_source must be 'standard' or 'model'."}
    if not isinstance(allow_stepped_spacers, bool):
        return {"status": "error", "message": "allow_stepped_spacers must be boolean."}
    fit_map = {"commercial": ("Commercial", "H7/f7"), "precision": ("Precision", "H7/g6"), "high-precision": ("High-Precision", "H6/g5")}
    grade_key = str(tolerance_grade or "Precision").strip().lower()
    if grade_key not in fit_map:
        return {"status": "error", "message": "tolerance_grade must be 'Commercial', 'Precision', or 'High-Precision'."}
    grade_label, barrel_fit = fit_map[grade_key]

    session = ZOSSession.get_instance()
    sys = session.system

    num_surfs = sys.LDE.NumberOfSurfaces
    if num_surfs < 4:
        return {
            "status": "error",
            "message": "Optical system too simple for export (need at least one lens). Load a valid design with zemax_load_file.",
        }

    if project_name:
        set_active_project(project_name)
    active_proj = get_active_project_name()

    surfaces_data = []

    # 1. Extract raw surfaces compatible with build_system_from_prescription
    for s_idx in range(1, num_surfs):
        s_obj = sys.LDE.GetSurfaceAt(s_idx)
        r = float(s_obj.Radius)
        t = float(s_obj.Thickness)
        m = str(s_obj.Material).strip()
        sd = float(s_obj.SemiDiameter)

        surfaces_data.append({
            "surface": s_idx,
            "radius": 0.0 if (math.isinf(r) or abs(r) > 1e9) else round(r, 4),
            "thickness": 0.0 if (math.isinf(t) or abs(t) > 1e9) else round(t, 4),
            "material": m if m else "",
            "semi_diameter": round(sd, 4) if not math.isinf(sd) else 0.0,
            "is_stop": bool(s_obj.IsStop),
        })

    # 2. Extract discrete elements & compute air spacers
    elements = _extract_lens_elements(sys)
    if not elements:
        return {"status": "error", "message": "No optical lens elements found in the current system."}
    geometry = _system_drawing_metadata(sys, session.ZOSAPI, elements)
    if geometry["lens_stack_length_mm"] is None:
        return {"status": "error", "message": "Ring recommendations require a centered, forward-going sequential system."}

    spacers = []
    lens_parts = []

    for e in elements:
        s_start = e["surface_start"]
        s_end = e["surface_end"]

        # Compute max CA and recommended OD
        max_ca = 2.0 * e["max_semi_diameter"]
        if od_source_norm == "model":
            model_od, _ = _element_outer_diameter(e["components"], od_source="model")
            mech_od = round(model_od, 4) if model_od > max_ca + 1e-4 else math.ceil(max_ca + margin_mm)
        else:
            mech_od = math.ceil(max_ca + margin_mm)

        flat_lands = []
        for comp in e["components"]:
            fl = _flat_land_polish_diameters(comp)
            if fl:
                flat_lands.append({
                    "surface_front": comp["surface_front"],
                    "surface_rear": comp["surface_rear"],
                    **fl,
                })

        c_front_comp = e["components"][0]
        c_rear_comp = e["components"][-1]
        rf_val = float(c_front_comp["radius_front"])
        rr_val = float(c_rear_comp["radius_rear"])
        fl_first = _flat_land_polish_diameters(c_front_comp)
        fl_last = _flat_land_polish_diameters(c_rear_comp)

        def _shape_label(rad: float, is_front: bool, has_fl: bool) -> str:
            if rad == 0.0 or math.isinf(rad) or abs(rad) > 1e9:
                return "flat"
            if (is_front and rad < -1e-9) or (not is_front and rad > 1e-9):
                return "concave_flat_land" if has_fl else "concave_full"
            return "convex_tangent_seat"

        fit_bore_cls, fit_shaft_cls = barrel_fit.split("/")
        bore_nom_mm = round(mech_od + 2.0 * barrel_radial_clearance_mm, 3)
        try:
            bore_tol_str = format_iso286_deviation_str(mech_od, fit_bore_cls)
            shaft_tol_str = format_iso286_deviation_str(mech_od, fit_shaft_cls)
        except ValueError:
            bore_tol_str = ""
            shaft_tol_str = ""

        lens_parts.append({
            "element_index": e["element_index"],
            "element_type": e["element_type"],
            "surface_start": s_start,
            "surface_end": s_end,
            "material": "/".join(c["material"] for c in e["components"]),
            "center_thickness": round(e["total_center_thickness"], 4),
            "clear_aperture_mm": round(max_ca, 3),
            "recommended_od_mm": mech_od,
            "radial_mounting_margin_mm": round(0.5 * (mech_od - max_ca), 4),
            "front_surface_shape": _shape_label(rf_val, True, "polish_dia_front" in fl_first),
            "rear_surface_shape": _shape_label(rr_val, False, "polish_dia_rear" in fl_last),
            "recommended_barrel_bore_mm": bore_nom_mm,
            "iso286_bore_fit": fit_bore_cls,
            "iso286_shaft_fit": fit_shaft_cls,
            "bore_tolerance": bore_tol_str,
            "shaft_tolerance": shaft_tol_str,
            "concave_flat_lands": flat_lands,
        })

    # Find air gaps between elements for spacer rings
    for idx in range(len(elements) - 1):
        e1 = elements[idx]
        e2 = elements[idx + 1]

        gap_surf = e1["surface_end"]
        # Sum thickness between e1 end and e2 start
        air_gap_thickness = 0.0
        for s in range(gap_surf, e2["surface_start"]):
            t_val = float(sys.LDE.GetSurfaceAt(s).Thickness)
            if not math.isinf(t_val) and abs(t_val) < 1e9:
                air_gap_thickness += t_val

        od1 = lens_parts[idx]["recommended_od_mm"]
        od2 = lens_parts[idx + 1]["recommended_od_mm"]
        # Use the larger aperture and all intervening surfaces. The smaller
        # mating OD limits support/fit; enlarging it would cause interference.
        aperture_envelope = max(
            2.0 * e1["max_semi_diameter"], 2.0 * e2["max_semi_diameter"],
            *(2.0 * float(sys.LDE.GetSurfaceAt(s).SemiDiameter)
              for s in range(gap_surf, e2["surface_start"] + 1)))
        try:
            dimensions = _ring_dimensions(aperture_envelope, min(od1, od2))
            dimensions["spacer_type"] = "uniform"
            spacer_id = dimensions["inner_diameter_mm"]
            spacer_od = dimensions["outer_diameter_mm"]
        except ValueError as exc:
            if not allow_stepped_spacers:
                return {
                    "status": "error",
                    "message": (
                        f"Spacer {idx + 1}: {exc} "
                        "(pass allow_stepped_spacers=True for a two-diameter stepped spacer ring)"
                    ),
                }
            intervening_cas = [
                2.0 * float(sys.LDE.GetSurfaceAt(s).SemiDiameter)
                for s in range(gap_surf + 1, e2["surface_start"])
            ]
            ca_front_side = 2.0 * float(e1["components"][-1]["semi_diameter_rear"])
            ca_rear_side = 2.0 * float(e2["components"][0]["semi_diameter_front"])
            if intervening_cas:
                max_intervening = max(intervening_cas)
                if od1 >= od2:
                    ca_front_side = max(ca_front_side, max_intervening)
                else:
                    ca_rear_side = max(ca_rear_side, max_intervening)
            try:
                front_step = _ring_dimensions(ca_front_side, od1)
                rear_step = _ring_dimensions(ca_rear_side, od2)
            except ValueError as step_exc:
                return {"status": "error", "message": f"Stepped spacer {idx + 1}: {step_exc}"}
            spacer_id = min(front_step["inner_diameter_mm"], rear_step["inner_diameter_mm"])
            spacer_od = max(od1, od2)
            dimensions = {
                "spacer_type": "stepped",
                "inner_diameter_mm": spacer_id,
                "outer_diameter_mm": spacer_od,
                "aperture_envelope_mm": aperture_envelope,
                "radial_wall_mm": round(min(front_step["radial_wall_mm"], rear_step["radial_wall_mm"]), 4),
                "front_step": front_step,
                "rear_step": rear_step,
            }

        spacer_len = round(air_gap_thickness, 3)
        if spacer_len <= 0:
            return {"status": "error", "message": f"Spacer {idx + 1} has no positive axial space."}

        spacers.append({
            **dimensions,
            "spacer_index": idx + 1,
            "between_elements": f"Element {idx+1} -> Element {idx+2}",
            "inner_diameter_mm": spacer_id,
            "outer_diameter_mm": spacer_od,
            "length_mm": spacer_len,
            "solidworks_mcp_command": {
                "tool": "create_3d_lens_spacer",
                "arguments": {
                    "inner_diameter": spacer_id,
                    "outer_diameter": spacer_od,
                    "length": spacer_len,
                },
            },
        })

    # Recommended Dual Retaining Rings (front & rear internal threads only)
    front_od = lens_parts[0]["recommended_od_mm"]
    try:
        front_dimensions = _ring_dimensions(2.0 * elements[0]["max_semi_diameter"], front_od)
    except ValueError as exc:
        if not allow_stepped_spacers:
            return {"status": "error", "message": f"Retaining ring: {exc}"}
        front_ca_face = 2.0 * float(elements[0]["components"][0]["semi_diameter_front"])
        try:
            front_dimensions = _ring_dimensions(front_ca_face, front_od)
        except ValueError as fallback_exc:
            return {"status": "error", "message": f"Retaining ring: {fallback_exc}"}
    front_id = front_dimensions["inner_diameter_mm"]
    retaining_ring = {
        **front_dimensions,
        "outer_diameter_mm": front_od,
        "inner_diameter_mm": front_id,
        "thickness_mm": 2.5,
        "thread_spec": f"M{round(front_od)}x0.5-6H/6g",
        "spanner_slots": "2x 1.5mm x 1.0mm @ 180 deg",
        "solidworks_mcp_command": {
            "tool": "create_3d_retaining_ring",
            "arguments": {
                "outer_diameter": front_od,
                "inner_diameter": front_id,
                "thickness": 2.5,
            },
        },
    }

    rear_od = lens_parts[-1]["recommended_od_mm"]
    rear_ca = 2.0 * float(elements[-1]["components"][-1]["semi_diameter_rear"])
    try:
        rear_dimensions = _ring_dimensions(rear_ca, rear_od)
    except ValueError as exc:
        return {"status": "error", "message": f"Rear retaining ring: {exc}"}
    rear_id = rear_dimensions["inner_diameter_mm"]
    rear_retaining_ring = {
        **rear_dimensions,
        "outer_diameter_mm": rear_od,
        "inner_diameter_mm": rear_id,
        "thickness_mm": 2.0,
        "thread_spec": f"M{round(rear_od)}x0.5-6H/6g",
        "spanner_slots": "2x 1.5mm x 1.0mm @ 180 deg",
        "solidworks_mcp_command": {
            "tool": "create_3d_retaining_ring",
            "arguments": {
                "outer_diameter": rear_od,
                "inner_diameter": rear_id,
                "thickness": 2.0,
            },
        },
    }

    # Recommended Lens Barrel Stepped Bore (smooth h6 external cylinder, internal retainer threads only)
    max_barrel_od = max(lp["recommended_barrel_bore_mm"] for lp in lens_parts) + 4.0 if lens_parts else 30.0
    is_monotonic_drop_in = all(
        lens_parts[k]["recommended_od_mm"] >= lens_parts[k + 1]["recommended_od_mm"] - 1e-4
        for k in range(len(lens_parts) - 1)
    )
    rear_is_convex_tangent = bool(
        lens_parts and lens_parts[-1].get("rear_surface_shape") == "convex_tangent_seat"
    )
    rear_datum_shoulder = {
        "inner_diameter_mm": rear_id,
        "seat_outer_diameter_mm": round(rear_od - 0.70, 2),
        "corner_relief_undercut": (
            "DIN 509 Form E (0.20mm pure radial relief, no axial reverse hook)"
            if rear_is_convex_tangent
            else "DIN 509 Form F (0.20mm radial x 0.18mm axial)"
        ),
    }
    barrel_steps = [
        {
            "step_index": lp["element_index"],
            "bore_diameter_mm": lp["recommended_barrel_bore_mm"],
            "depth_mm": round(lp["center_thickness"] + 1.0, 2),
        }
        for lp in lens_parts
    ]

    payload = {
        "status": "success",
        "margin_mm": margin_mm,
        "od_source": od_source_norm,
        "allow_stepped_spacers": allow_stepped_spacers,
        "tolerance_grade": grade_label,
        "total_track_mm": round(geometry["total_track_length_mm"], 4) if geometry["total_track_length_mm"] is not None else None,
        "lens_stack_length_mm": geometry["lens_stack_length_mm"],
        "rear_image_gap_mm": geometry["rear_image_gap_mm"],
        "object_working_distance_mm": geometry["object_working_distance_mm"],
        "object_at_infinity": geometry["object_at_infinity"],
        "elements_count": len(lens_parts),
        "spacers_count": len(spacers),
        "ring_validation": {
            "basis": "Surface aperture envelope; centered coaxial placement",
            "radial_aperture_clearance_mm": 0.1,
            "minimum_radial_wall_mm": 0.5,
            "status": "aperture_and_fit_checked",
        },
        "solidworks_build_system_payload": {
            "surfaces": surfaces_data,
            "margin_mm": margin_mm,
        },
        "lens_elements": lens_parts,
        "spacing_rings": spacers,
        "retaining_ring": retaining_ring,
        "rear_retaining_ring": rear_retaining_ring,
        "barrel_specification": {
            "outer_diameter_mm": round(max_barrel_od, 2),
            "barrel_fit": barrel_fit,
            "tolerance_grade": grade_label,
            "external_mount_profile": "smooth_h6_clamping_cylinder",
            "external_threads": [],
            "retaining_ring_threads_only": True,
            "rear_retention_recommendation": "integral_barrel_shoulder" if is_monotonic_drop_in else "rear_retaining_ring",
            "rear_datum_shoulder": rear_datum_shoulder,
            "stepped_bores": barrel_steps,
        },
    }

    base_name = active_proj
    if session.current_filepath:
        base_name = os.path.splitext(os.path.basename(session.current_filepath))[0]

    target_path = resolve_project_file_path(
        output_filepath,
        default_filename=f"{base_name}_prescription.json",
        subfolder="optomech",
        project_name=active_proj,
    )

    with open(target_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)

    payload["saved_json_filepath"] = target_path
    return payload


def audit_matplotlib_figure_text_bounds(
    fig: Any,
    ax: Any,
    margin_px: float = 1.0,
) -> Dict[str, Any]:
    """
    Audit whether every visible Text/Annotation inside `ax` fits cleanly within
    the Axes plot bounding box in display pixels without border clipping.
    """
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    ax_bb = ax.get_window_extent(renderer=renderer)
    overflows: List[Dict[str, Any]] = []
    for txt in getattr(ax, "texts", []):
        if not txt.get_visible() or not str(txt.get_text()).strip():
            continue
        bb = txt.get_window_extent(renderer=renderer)
        sides = []
        if bb.x0 < ax_bb.x0 - margin_px:
            sides.append("left")
        if bb.x1 > ax_bb.x1 + margin_px:
            sides.append("right")
        if bb.y0 < ax_bb.y0 - margin_px:
            sides.append("bottom")
        if bb.y1 > ax_bb.y1 + margin_px:
            sides.append("top")
        if sides:
            overflows.append({
                "text": str(txt.get_text()).replace("\n", " "),
                "sides": sides,
                "dx_left": round(float(ax_bb.x0 - bb.x0), 2),
                "dx_right": round(float(bb.x1 - ax_bb.x1), 2),
                "dy_bottom": round(float(ax_bb.y0 - bb.y0), 2),
                "dy_top": round(float(bb.y1 - ax_bb.y1), 2),
            })
    for tbl in getattr(ax, "tables", []):
        for (r_i, c_i), cell in tbl.get_celld().items():
            if not cell.get_visible():
                continue
            txt_obj = cell.get_text()
            txt_str = str(txt_obj.get_text()).strip()
            if not txt_str or not txt_obj.get_visible():
                continue
            t_bb = txt_obj.get_window_extent(renderer=renderer)
            c_bb = cell.get_window_extent(renderer=renderer)
            sides = []
            if t_bb.x0 < c_bb.x0 - margin_px:
                sides.append("left")
            if t_bb.x1 > c_bb.x1 + margin_px:
                sides.append("right")
            if t_bb.y0 < c_bb.y0 - margin_px:
                sides.append("bottom")
            if t_bb.y1 > c_bb.y1 + margin_px:
                sides.append("top")
            if sides:
                overflows.append({
                    "kind": "table_cell",
                    "cell": [int(r_i), int(c_i)],
                    "text": txt_str.replace("\n", " "),
                    "sides": sides,
                    "dx_left": round(float(c_bb.x0 - t_bb.x0), 2),
                    "dx_right": round(float(t_bb.x1 - c_bb.x1), 2),
                    "dy_bottom": round(float(c_bb.y0 - t_bb.y0), 2),
                    "dy_top": round(float(t_bb.y1 - c_bb.y1), 2),
                })
    return {"passed": len(overflows) == 0, "overflow_count": len(overflows), "overflows": overflows}


def fit_annotations_inside_axes(
    fig: Any,
    ax: Any,
    pad_frac: float = 0.04,
    max_iters: int = 4,
) -> Dict[str, Any]:
    """
    Iteratively expand `ax` x/y data limits whenever any visible annotation
    overflows the axes bounding box in display space.
    """
    res = audit_matplotlib_figure_text_bounds(fig, ax)
    if res["passed"]:
        return res
    renderer = fig.canvas.get_renderer()
    ax_bb = ax.get_window_extent(renderer=renderer)
    for _ in range(max_iters):
        res = audit_matplotlib_figure_text_bounds(fig, ax)
        if res["passed"]:
            break
        x0, x1 = ax.get_xlim()
        y0, y1 = ax.get_ylim()
        span_x = x1 - x0
        span_y = y1 - y0
        ax_w = max(1.0, float(ax_bb.width))
        ax_h = max(1.0, float(ax_bb.height))
        add_l = max((ov["dx_left"] for ov in res["overflows"]), default=0.0)
        add_r = max((ov["dx_right"] for ov in res["overflows"]), default=0.0)
        add_b = max((ov["dy_bottom"] for ov in res["overflows"]), default=0.0)
        add_t = max((ov["dy_top"] for ov in res["overflows"]), default=0.0)
        if add_l > 0:
            x0 -= span_x * (add_l / ax_w + pad_frac)
        if add_r > 0:
            x1 += span_x * (add_r / ax_w + pad_frac)
        if add_b > 0:
            y0 -= span_y * (add_b / ax_h + pad_frac)
        if add_t > 0:
            y1 += span_y * (add_t / ax_h + pad_frac)
        ax.set_xlim(x0, x1)
        ax.set_ylim(y0, y1)
        fig.canvas.draw()
        ax_bb = ax.get_window_extent(renderer=renderer)
    return audit_matplotlib_figure_text_bounds(fig, ax)


for _name in ("zemax_export_cad", "zemax_export_optical_drawing", "zemax_export_prescription_for_cad"):
    globals()[_name] = serialized_operation(globals()[_name])
