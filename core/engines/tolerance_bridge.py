"""Pure-standard bidirectional tolerance bridge (GB/T 13323 and ISO 10110).

Strictly enforces single-standard isolation per call: GB/T 13323 drawings
receive GB/T-only keys (N, delta_N, wedge_chi, delta_nd, ...), and ISO 10110
drawings receive ISO-only keys (iso_3_val, iso_4_val, iso_dnd, ...).
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

GBT13323_GRADES: Dict[str, Dict[str, str]] = {
    "commercial": {
        "N": "5",
        "delta_N": "1.0",
        "delta_R": "B",
        "B": "V",
        "wedge_chi": "3'",
        "ct_tol": "±0.10",
        "dia_tol": "-0.10",
        "radius_tol": "±0.2%",
        "delta_nd": "3C",
        "delta_nf_nc": "3C",
    },
    "precision": {
        "N": "3",
        "delta_N": "0.3",
        "delta_R": "A",
        "B": "IV",
        "wedge_chi": "1'",
        "ct_tol": "±0.02",
        "dia_tol": "-0.05",
        "radius_tol": "±0.1%",
        "delta_nd": "2C",
        "delta_nf_nc": "2C",
    },
    "high-precision": {
        "N": "2",
        "delta_N": "0.2",
        "delta_R": "A",
        "B": "III",
        "wedge_chi": "30\"",
        "ct_tol": "±0.01",
        "dia_tol": "-0.02",
        "radius_tol": "±0.05%",
        "delta_nd": "1A",
        "delta_nf_nc": "1A",
    },
}

ISO10110_GRADES: Dict[str, Dict[str, str]] = {
    "commercial": {
        "iso_0_val": "10 nm/cm",
        "iso_1_val": "5×0.25",
        "iso_2_val": "2; 3",
        "iso_3_val": "5(2)",
        "iso_4_val": "3'",
        "iso_5_val": "5×0.4; L1×0.04",
        "ct_tol": "±0.10",
        "dia_tol": "-0.10",
        "radius_tol": "±0.2%",
        "iso_dnd": "±0.001",
        "iso_dvd": "±0.8%",
    },
    "precision": {
        "iso_0_val": "5 nm/cm",
        "iso_1_val": "3×0.16",
        "iso_2_val": "1; 2",
        "iso_3_val": "3(1/0.5)",
        "iso_4_val": "1'",
        "iso_5_val": "3×0.16; L1×0.01",
        "ct_tol": "±0.02",
        "dia_tol": "-0.05",
        "radius_tol": "±0.1%",
        "iso_dnd": "±0.0005",
        "iso_dvd": "±0.5%",
    },
    "high-precision": {
        "iso_0_val": "2 nm/cm",
        "iso_1_val": "1×0.10",
        "iso_2_val": "1; 1",
        "iso_3_val": "1(0.5/0.2)",
        "iso_4_val": "30\"",
        "iso_5_val": "1×0.10; L1×0.005",
        "ct_tol": "±0.01",
        "dia_tol": "-0.02",
        "radius_tol": "±0.05%",
        "iso_dnd": "±0.0002",
        "iso_dvd": "±0.3%",
    },
}

GBT_ONLY_KEYS = frozenset(
    {"N", "delta_N", "delta_R", "B", "wedge_chi", "delta_nd", "delta_nf_nc", "homogeneity", "stress_biref", "striae", "bubbles"}
)
ISO_ONLY_KEYS = frozenset(
    {"iso_0_val", "iso_1_val", "iso_2_val", "iso_3_val", "iso_3_rms", "iso_4_val", "iso_5_val", "iso_rq", "iso_dnd", "iso_dvd"}
)

DEFAULT_TEST_WAVELENGTH_UM = 0.54607


def normalize_standard(drawing_standard: Optional[str] = "GB/T 13323") -> str:
    raw = re.sub(r"[\s_\-:]+", "", (drawing_standard or "GB/T 13323").strip().lower())
    if raw in {"gb/t13323", "gb/t133232009", "gbt13323", "gbt133232009", "gb", "gbt"}:
        return "GB/T 13323"
    if raw in {"iso10110", "iso", "iso101102017"}:
        return "ISO 10110"
    raise ValueError(f"Unsupported drawing_standard {drawing_standard!r}; expected 'GB/T 13323' or 'ISO 10110'.")


def normalize_grade(grade: Optional[str] = "Precision") -> str:
    raw = (grade or "precision").strip().lower().replace("_", "-")
    if "high" in raw:
        return "high-precision"
    if "comm" in raw:
        return "commercial"
    return "precision"


def parse_arcmin(text: str) -> float:
    """Parse arc-minute/arc-second string such as ``1'`` or ``30\"`` into arc-minutes."""
    s = str(text).strip()
    if s.endswith("\"") or s.endswith("″"):
        return abs(float(s[:-1].strip())) / 60.0
    if s.endswith("'") or s.endswith("′"):
        return abs(float(s[:-1].strip()))
    return abs(float(s))


def parse_symmetric_mm(text: Any) -> float:
    """Parse tolerance strings like ``±0.02`` or ``0.02`` into a positive float."""
    if isinstance(text, (int, float)):
        return abs(float(text))
    s = str(text).strip().replace("±", "").replace("+-", "")
    return abs(float(s))


def parse_iso_3(text: str) -> Tuple[float, float]:
    """Parse ISO 10110-5 form code ``A(B/C)`` or ``A(B)`` into ``(A, B)`` fringes."""
    s = str(text).strip()
    m = re.match(r"^\s*([0-9.]+)\s*(?:\(\s*([0-9.]+))?", s)
    if not m:
        return (3.0, 0.5)
    a_val = float(m.group(1))
    b_val = float(m.group(2)) if m.group(2) else max(a_val * 0.25, 0.1)
    return (a_val, b_val)


def gbt_nd_class_to_delta_n(code: str) -> float:
    prefix = str(code or "2C").strip()[0]
    return {"1": 0.0002, "2": 0.0005, "3": 0.0010, "4": 0.0020}.get(prefix, 0.0005)


def delta_n_to_gbt_nd_class(delta_n: float) -> str:
    val = abs(float(delta_n))
    if val <= 0.00025:
        return "1A"
    if val <= 0.0006:
        return "2C"
    return "3C"


def format_arcmin(arcmin: float) -> str:
    val = abs(float(arcmin))
    if val < 0.75:
        sec = max(5, round(val * 60.0))
        return f'{sec}"'
    return f"{round(val, 2):g}'"


def _strip_empty(d: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in d.items() if v is not None}


def assert_single_standard_overrides(standard: str, overrides: Dict[str, Any]) -> None:
    """Raise ``ValueError`` if ``overrides`` mixes GB/T 13323 and ISO 10110 keys."""
    std = normalize_standard(standard)
    forbidden = ISO_ONLY_KEYS if std == "GB/T 13323" else GBT_ONLY_KEYS

    def _walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k in forbidden:
                    raise ValueError(
                        f"Cross-standard leakage detected: key {k!r} at {path}.{k} is forbidden under {std}."
                    )
                _walk(v, f"{path}.{k}")
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                _walk(item, f"{path}[{idx}]")

    _walk(overrides, "overrides")


def format_gbt13323_overrides(limits: Dict[str, Any]) -> Dict[str, Any]:
    """Build strictly isolated GB/T 13323 drawing overrides compatible with ``_apply_drawing_overrides``."""
    common: Dict[str, Any] = {}
    if limits.get("fringes") is not None:
        common["N"] = f"{round(float(limits['fringes']), 2):g}"
    if limits.get("irregularity") is not None:
        common["delta_N"] = f"{round(float(limits['irregularity']), 2):g}"
    if limits.get("tilt_arcmin") is not None:
        common["wedge_chi"] = format_arcmin(float(limits["tilt_arcmin"]))
    if limits.get("delta_nd") is not None:
        common["delta_nd"] = delta_n_to_gbt_nd_class(float(limits["delta_nd"]))
        common["delta_nf_nc"] = common["delta_nd"]
    if limits.get("ct_tol_mm") is not None:
        common["ct_tol"] = f"±{abs(float(limits['ct_tol_mm'])):.3f}".rstrip("0").rstrip(".")
        if common["ct_tol"] == "±0":
            common["ct_tol"] = "±0.01"

    elem_overrides: Dict[str, Any] = {}
    for elem_key, elem_val in (limits.get("elements") or {}).items():
        if elem_val.get("ct_tol_mm") is not None:
            ct_str = f"±{abs(float(elem_val['ct_tol_mm'])):.3f}".rstrip("0").rstrip(".")
            elem_overrides[str(elem_key)] = {"elements": [{"ct_tol": ct_str}]}

    out = _strip_empty({"common": common or None, "elements": elem_overrides or None})
    assert_single_standard_overrides("GB/T 13323", out)
    return out


def format_iso10110_overrides(limits: Dict[str, Any]) -> Dict[str, Any]:
    """Build strictly isolated ISO 10110 drawing overrides compatible with ``_apply_drawing_overrides``."""
    common: Dict[str, Any] = {}
    if limits.get("fringes") is not None or limits.get("irregularity") is not None:
        a = round(float(limits.get("fringes") or 3.0), 2)
        b = round(float(limits.get("irregularity") or 0.5), 2)
        common["iso_3_val"] = f"{a:g}({b:g})"
    if limits.get("tilt_arcmin") is not None:
        common["iso_4_val"] = format_arcmin(float(limits["tilt_arcmin"]))
    if limits.get("delta_nd") is not None:
        common["iso_dnd"] = f"±{abs(float(limits['delta_nd'])):.4f}".rstrip("0").rstrip(".")
    if limits.get("ct_tol_mm") is not None:
        common["ct_tol"] = f"±{abs(float(limits['ct_tol_mm'])):.3f}".rstrip("0").rstrip(".")

    elem_overrides: Dict[str, Any] = {}
    for elem_key, elem_val in (limits.get("elements") or {}).items():
        if elem_val.get("ct_tol_mm") is not None:
            ct_str = f"±{abs(float(elem_val['ct_tol_mm'])):.3f}".rstrip("0").rstrip(".")
            elem_overrides[str(elem_key)] = {"elements": [{"ct_tol": ct_str}]}

    out = _strip_empty({"common": common or None, "elements": elem_overrides or None})
    assert_single_standard_overrides("ISO 10110", out)
    return out


def apply_standard_tolerances_to_optiland(
    tolerancing: Any,
    *,
    drawing_standard: str = "GB/T 13323",
    grade: str = "Precision",
    skewed_thickness: bool = True,
    adjust_thickness: bool = True,
    test_wavelength_um: float = DEFAULT_TEST_WAVELENGTH_UM,
) -> List[Dict[str, Any]]:
    """Populate an Optiland ``Tolerancing`` instance from a single standard grade table."""
    from core.engines.optiland_operands import make_skewed_thickness_distribution

    std = normalize_standard(drawing_standard)
    grade_key = normalize_grade(grade)

    if std == "GB/T 13323":
        preset = GBT13323_GRADES[grade_key]
        sag_fr = abs(float(preset["N"]))
        irreg_fr = abs(float(preset["delta_N"]))
        tilt_deg = parse_arcmin(preset["wedge_chi"]) / 60.0
        ct_mm = parse_symmetric_mm(preset["ct_tol"])
        dn = gbt_nd_class_to_delta_n(preset["delta_nd"])
    else:
        preset = ISO10110_GRADES[grade_key]
        sag_fr, irreg_fr = parse_iso_3(preset["iso_3_val"])
        tilt_deg = parse_arcmin(preset["iso_4_val"]) / 60.0
        ct_mm = parse_symmetric_mm(preset["ct_tol"])
        dn = parse_symmetric_mm(preset["iso_dnd"])

    surfaces = tolerancing.optic.surfaces
    primary_wl = float(tolerancing.optic.primary_wavelength)
    thick_dist = make_skewed_thickness_distribution(bias=0.7) if skewed_thickness else "normal"
    added_specs: List[Dict[str, Any]] = []

    refractive_surfs: List[int] = []
    solid_elements: List[Tuple[int, int]] = []
    first_s: Optional[int] = None
    for idx in range(1, surfaces.num_surfaces - 1):
        surf = surfaces[idx]
        n_pre = float(surf.material_pre.n(primary_wl))
        n_post = float(surf.material_post.n(primary_wl))
        is_refl = bool(getattr(surf.interaction_model, "is_reflective", False))
        if is_refl or abs(n_pre - n_post) > 1e-12:
            refractive_surfs.append(idx)
        in_glass = abs(n_post - 1.0) > 1e-9
        if in_glass and first_s is None:
            first_s = idx
        elif not in_glass and first_s is not None:
            solid_elements.append((first_s, idx))
            first_s = None

    for s_idx in refractive_surfs:
        tolerancing.add_tolerance(
            "fringes",
            limit=sag_fr,
            surface_number=s_idx,
            test_wavelength=float(test_wavelength_um),
        )
        added_specs.append({"type": "fringes", "surface": s_idx, "limit": sag_fr, "standard": std})

        tolerancing.add_tolerance(
            "irregularity",
            limit=irreg_fr,
            kind="B",
            surface_number=s_idx,
            test_wavelength=float(test_wavelength_um),
        )
        added_specs.append({"type": "irregularity", "surface": s_idx, "limit": irreg_fr, "standard": std})

        for axis in ("x", "y"):
            tolerancing.add_tolerance("surface_tilt", limit=tilt_deg, surface_number=s_idx, axis=axis)
        added_specs.append({"type": "surface_tilt", "surface": s_idx, "limit_deg": tilt_deg, "standard": std})

    for elem_idx, (s_start, s_end) in enumerate(solid_elements, start=1):
        tolerancing.add_tolerance(
            "thickness",
            limit=ct_mm,
            distribution=thick_dist,
            surface_number=s_start,
            adjust=s_end if adjust_thickness else None,
        )
        added_specs.append({"type": "thickness", "element": elem_idx, "surface": s_start, "limit_mm": ct_mm, "standard": std})

        tolerancing.add_tolerance("index", limit=dn, surface_number=s_start)
        added_specs.append({"type": "index", "element": elem_idx, "surface": s_start, "limit": dn, "standard": std})

    return added_specs


def extract_drawing_overrides_from_tolerancing(
    tolerancing: Any,
    *,
    drawing_standard: str = "GB/T 13323",
    inverse_results: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Extract pure single-standard drawing overrides from Optiland ``Tolerancing`` or inverse results."""
    std = normalize_standard(drawing_standard)
    from core.optics_kernel.tolerancing.types.irregularity import IrregularityTolerance
    from core.optics_kernel.tolerancing.types.material import IndexTolerance
    from core.optics_kernel.tolerancing.types.surface import (
        FringesTolerance,
        SurfaceTiltTolerance,
        ThicknessTolerance,
    )

    # Identify glass surface -> 1-based optical element index
    surfaces = tolerancing.optic.surfaces
    primary_wl = float(tolerancing.optic.primary_wavelength)
    elem_map: Dict[int, int] = {}
    elem_idx = 0
    in_glass_run = False
    for idx in range(1, surfaces.num_surfaces - 1):
        n_post = float(surfaces[idx].material_post.n(primary_wl))
        is_glass = abs(n_post - 1.0) > 1e-9
        if is_glass and not in_glass_run:
            elem_idx += 1
            elem_map[idx] = elem_idx
            in_glass_run = True
        elif not is_glass:
            in_glass_run = False

    fringes_vals: List[float] = []
    irreg_vals: List[float] = []
    tilt_arcmin_vals: List[float] = []
    dn_vals: List[float] = []
    ct_vals: List[float] = []
    per_elem_ct: Dict[int, float] = {}

    inv_list = list(inverse_results or [])
    for pos, tol_item in enumerate(tolerancing.perturbations):
        ttype = getattr(tol_item, "type", None)
        if ttype is None:
            continue
        minus, plus = tol_item.limits
        if pos < len(inv_list):
            row = inv_list[pos]
            if row.get("inverse_minus") is not None and row.get("inverse_plus") is not None:
                mag = min(abs(float(row["inverse_minus"])), abs(float(row["inverse_plus"])))
            else:
                mag = max(abs(float(minus)), abs(float(plus)))
        else:
            mag = max(abs(float(minus)), abs(float(plus)))

        if isinstance(ttype, FringesTolerance):
            fringes_vals.append(mag)
        elif isinstance(ttype, IrregularityTolerance):
            irreg_vals.append(mag)
        elif isinstance(ttype, SurfaceTiltTolerance):
            tilt_arcmin_vals.append(mag * 60.0)
        elif isinstance(ttype, IndexTolerance):
            dn_vals.append(mag)
        elif isinstance(ttype, ThicknessTolerance):
            ct_vals.append(mag)
            s_num = getattr(ttype, "surface_number", None)
            if s_num in elem_map:
                e_id = elem_map[s_num]
                per_elem_ct[e_id] = min(per_elem_ct.get(e_id, mag), mag)

    summary = {
        "fringes": min(fringes_vals) if fringes_vals else None,
        "irregularity": min(irreg_vals) if irreg_vals else None,
        "tilt_arcmin": min(tilt_arcmin_vals) if tilt_arcmin_vals else None,
        "delta_nd": min(dn_vals) if dn_vals else None,
        "ct_tol_mm": min(ct_vals) if ct_vals else None,
        "elements": {str(k): {"ct_tol_mm": v} for k, v in per_elem_ct.items()},
    }
    if std == "GB/T 13323":
        return format_gbt13323_overrides(summary)
    return format_iso10110_overrides(summary)
