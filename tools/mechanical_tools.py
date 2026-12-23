"""
Mechanical structure generation and assembly tools for optical systems.
Includes barrel generation, optomechanical spacing calculation, and mounting interface design.

These tools encode the manufacturability rules the design specification mandates:
  * Flat land margin >= 1.0 mm beyond the clear aperture (the ground flat that a lens
    seat actually rests on).
  * Outer diameters snapped to the standard diamond-turning series (Phi 16 / 25.4 / 30 mm).
  * Edge thickness (ET) >= 1.2 mm to eliminate knife edges and chipping.
  * Barrel core stack length-to-diameter ratio L/D <= 2.5 for a rigid, mountable handpiece.
"""

import math
from typing import Any, Dict, List, Optional, Tuple

from core.zos_session import ZOSSession
from core.operation_guard import serialized_operation
from core.operands import _operand

# Flat land ground outside the clear aperture (mm) before the seat diameter.
FLAT_LAND_MM = 1.0
# Standard outer diameter series (mm) used by diamond-turned lens barrels.
STANDARD_OD_SERIES_MM = (16.0, 25.4, 30.0)
# Minimum acceptable edge thickness (mm).
MIN_EDGE_THICKNESS_MM = 1.2
# Maximum acceptable barrel length / diameter ratio.
MAX_LD_RATIO = 2.5

# Linear thermal expansion coefficients alpha (ppm/K = 1e-6 / K) at -30..+70 C
BARREL_TCE_PPM_PER_K: Dict[str, float] = {
    "6061-T6": 23.1,
    "6061": 23.1,
    "ALUMINUM": 23.1,
    "7075-T6": 23.6,
    "416SS": 10.5,
    "303SS": 17.3,
    "BRASS": 19.0,
    "TI-6AL-4V": 8.6,
    "TITANIUM": 8.6,
    "INVAR36": 1.2,
    "INVAR": 1.2,
}

GLASS_TCE_PPM_PER_K: Dict[str, float] = {
    "H-FK61": 13.1,
    "N-PK52A": 13.0,
    "CAF2": 18.9,
    "H-K9L": 7.5,
    "N-BK7": 7.1,
    "H-ZF4A": 9.3,
    "N-SF11": 8.5,
    "N-SF2": 8.4,
    "H-ZF52": 8.8,
    "H-ZF88": 8.9,
    "H-ZLAF50D": 6.2,
    "H-LAF50B": 5.8,
    "H-ZLAF68C": 5.9,
    "N-LAF21": 6.2,
    "H-LAK53A": 6.1,
    "N-LAK9": 6.6,
    "N-SK16": 6.3,
    "N-F2": 8.0,
    "H-ZF10": 9.1,
    "H-ZPK1A": 9.9,
    "H-ZK9B": 6.2,
    "S-NBH58": 7.4,
    "H-ZF12": 8.4,
    "H-BAK4": 6.1,
    "FUSED SILICA": 0.55,
    "SILICA": 0.55,
    "H-QK3L": 7.9,
}


# ISO 286-2 clearance fit pairs matched to optical tolerance grade
ISO286_BARREL_FITS: Dict[str, str] = {
    "commercial": "H7/f7",
    "precision": "H7/g6",
    "high-precision": "H6/g5",
}

# ISO 286-2:2010 / GB/T 1800.2-2020 size bands (lo < d <= hi, mm) and tables in micrometres
ISO286_SIZE_BANDS: Tuple[Tuple[float, float], ...] = (
    (0.0, 3.0),
    (3.0, 6.0),
    (6.0, 10.0),
    (10.0, 18.0),
    (18.0, 30.0),
    (30.0, 50.0),
    (50.0, 80.0),
    (80.0, 120.0),
    (120.0, 180.0),
    (180.0, 250.0),
    (250.0, 315.0),
    (315.0, 400.0),
    (400.0, 500.0),
)

ISO286_IT_UM: Dict[int, Tuple[int, ...]] = {
    5: (4, 5, 6, 8, 9, 11, 13, 15, 18, 20, 23, 25, 27),
    6: (6, 8, 9, 11, 13, 16, 19, 22, 25, 29, 32, 36, 40),
    7: (10, 12, 15, 18, 21, 25, 30, 35, 40, 46, 52, 57, 63),
    8: (14, 18, 22, 27, 33, 39, 46, 54, 63, 72, 81, 89, 97),
}

ISO286_SHAFT_ES_UM: Dict[str, Tuple[int, ...]] = {
    "h": (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    "g": (-2, -4, -5, -6, -7, -9, -10, -12, -14, -15, -17, -18, -20),
    "f": (-6, -10, -13, -16, -20, -25, -30, -36, -43, -50, -56, -62, -68),
}

_SUPPORTED_ISO286_CLASSES = {"H5", "H6", "H7", "H8", "h5", "h6", "h7", "g5", "g6", "f6", "f7"}


def _iso286_band_index(nominal_mm: float) -> int:
    d = float(nominal_mm)
    if not (math.isfinite(d) and 0.0 < d <= 500.0):
        raise ValueError(f"ISO 286-2 nominal_mm must be in (0, 500], got {nominal_mm!r}.")
    for idx, (lo, hi) in enumerate(ISO286_SIZE_BANDS):
        if lo < d <= hi:
            return idx
    raise ValueError(f"Nominal size {nominal_mm!r} mm outside ISO 286-2 bands.")


def lookup_iso286_deviations_mm(nominal_mm: float, fit_class: str) -> Tuple[float, float]:
    """Return (upper_mm, lower_mm) limit deviations per ISO 286-2:2010 / GB/T 1800.2-2020."""
    cls = str(fit_class or "").strip()
    if cls not in _SUPPORTED_ISO286_CLASSES:
        raise ValueError(
            f"Unsupported ISO 286-2 fit class {fit_class!r}; supported: {sorted(_SUPPORTED_ISO286_CLASSES)}."
        )
    idx = _iso286_band_index(nominal_mm)
    letter = cls[0]
    grade = int(cls[1:])
    it_um = ISO286_IT_UM[grade][idx]
    if letter == "H":
        return (round(it_um * 1e-3, 6), 0.0)
    es_um = ISO286_SHAFT_ES_UM[letter][idx]
    ei_um = es_um - it_um
    return (round(es_um * 1e-3, 6), round(ei_um * 1e-3, 6))


def _fmt_iso_dev_num(val_mm: float) -> str:
    if abs(val_mm) < 5e-7:
        return "0"
    return f"{val_mm:+.3f}"


def format_iso286_deviation_str(nominal_mm: float, fit_class: str) -> str:
    """Format ISO 286-2 deviations as 'upper/lower' per GB/T 4458.5 (e.g. '-0.009/-0.020', '+0.016/0')."""
    up, lo = lookup_iso286_deviations_mm(nominal_mm, fit_class)
    return f"{_fmt_iso_dev_num(up)}/{_fmt_iso_dev_num(lo)}"


def validate_iso286_fit_notation(
    nominal_mm: float,
    fit_class: str,
    upper_mm: float,
    lower_mm: float,
    tol_mm: float = 0.0005,
) -> Dict[str, Any]:
    """Validate an explicit (upper_mm, lower_mm) deviation pair against ISO 286-2."""
    exp_up, exp_lo = lookup_iso286_deviations_mm(nominal_mm, fit_class)
    exp_str = format_iso286_deviation_str(nominal_mm, fit_class)
    ok = abs(float(upper_mm) - exp_up) <= tol_mm and abs(float(lower_mm) - exp_lo) <= tol_mm
    detail = (
        "ok"
        if ok
        else (
            f"Φ{float(nominal_mm):.2f} {fit_class} expected {exp_str} mm per ISO 286-2, "
            f"got {_fmt_iso_dev_num(float(upper_mm))}/{_fmt_iso_dev_num(float(lower_mm))} mm"
        )
    )
    return {
        "valid": ok,
        "expected_upper_mm": exp_up,
        "expected_lower_mm": exp_lo,
        "expected_str": exp_str,
        "detail": detail,
    }

# Elastic modulus E (GPa), Poisson's ratio nu, density (g/cm^3), and conservative axial contact limit (MPa)
GLASS_ELASTIC_PROPS: Dict[str, Tuple[float, float, float, float]] = {
    "H-K9L": (82.0, 0.206, 2.51, 50.0),
    "N-BK7": (82.0, 0.206, 2.51, 50.0),
    "H-FK61": (74.0, 0.290, 3.63, 30.0),
    "N-PK52A": (71.0, 0.290, 3.70, 30.0),
    "CAF2": (75.8, 0.260, 3.18, 25.0),
    "MGF2": (138.0, 0.270, 3.18, 25.0),
    "H-ZF4A": (60.0, 0.230, 4.49, 45.0),
    "N-SF11": (66.0, 0.237, 4.74, 45.0),
    "H-ZLAF50D": (111.0, 0.280, 4.55, 50.0),
    "H-LAF50B": (107.0, 0.280, 4.30, 50.0),
    "N-LAF21": (108.0, 0.270, 4.34, 50.0),
    "H-LAK53A": (109.0, 0.280, 4.13, 50.0),
    "H-LAK9": (110.0, 0.275, 3.51, 50.0),
    "H-ZF10": (66.0, 0.235, 2.92, 45.0),
    "H-ZPK1A": (73.0, 0.275, 3.61, 35.0),
    "H-ZK9B": (84.0, 0.250, 3.58, 45.0),
    "S-NBH58": (98.0, 0.245, 3.33, 45.0),
    "H-ZF12": (62.0, 0.238, 3.17, 45.0),
    "H-BAK4": (78.0, 0.240, 2.90, 50.0),
    "FUSED SILICA": (72.7, 0.160, 2.20, 65.0),
    "SILICA": (72.7, 0.160, 2.20, 65.0),
    "ZNSE": (67.2, 0.280, 5.27, 20.0),
    "ZNS": (74.5, 0.280, 4.09, 25.0),
}

BARREL_ELASTIC_PROPS: Dict[str, Tuple[float, float]] = {
    "6061-T6": (68.9, 0.33),
    "6061": (68.9, 0.33),
    "ALUMINUM": (68.9, 0.33),
    "7075-T6": (71.7, 0.33),
    "416SS": (200.0, 0.28),
    "303SS": (193.0, 0.28),
    "BRASS": (100.0, 0.34),
    "TI-6AL-4V": (113.8, 0.34),
    "TITANIUM": (113.8, 0.34),
    "INVAR36": (141.0, 0.26),
    "INVAR": (141.0, 0.26),
}


def _lookup_table_entry(name: str, table: Dict[str, Any], default: Any) -> Tuple[Any, str]:
    key = (name or "").strip().upper()
    if key in table:
        return table[key], "catalog"
    if key:
        for k, val in table.items():
            if key.startswith(k) or k.startswith(key):
                return val, "catalog_prefix"
    return default, "estimated_default"


def _lookup_tce_ppm(name: str, table: Dict[str, float], default: float) -> Tuple[float, str]:
    return _lookup_table_entry(name, table, default)


def compute_thermal_radial_clearance(
    od_mm: float,
    glass: str,
    barrel_material: str = "6061-T6",
    bore_min_mm: Optional[float] = None,
    bore_max_mm: Optional[float] = None,
    od_tol_upper_mm: Optional[float] = None,
    od_tol_lower_mm: Optional[float] = None,
    t_ref_c: float = 20.0,
    t_min_c: float = -10.0,
    t_max_c: float = 50.0,
    elastomer_tce_ppm_per_k: float = 270.0,
    fit_class_bore: str = "H6",
    fit_class_shaft: str = "g5",
) -> Dict[str, Any]:
    """
    Evaluate radial lens-to-barrel thermal clearance across [t_min_c, t_max_c]
    and compute Mete Bayar's (1981) passive athermal elastomer radial thickness.
    """
    od = float(od_mm)
    if not (math.isfinite(od) and od > 0):
        raise ValueError("od_mm must be finite and positive.")
    if not (math.isfinite(t_min_c) and math.isfinite(t_ref_c) and math.isfinite(t_max_c)):
        raise ValueError("Temperatures must be finite.")
    if not (t_min_c <= t_ref_c <= t_max_c):
        raise ValueError("Must satisfy t_min_c <= t_ref_c <= t_max_c.")

    alpha_g, g_src = _lookup_tce_ppm(glass, GLASS_TCE_PPM_PER_K, 7.5)
    alpha_b, b_src = _lookup_tce_ppm(barrel_material, BARREL_TCE_PPM_PER_K, 23.1)

    b_min = float(od) if bore_min_mm is None else float(bore_min_mm)
    if bore_max_mm is None:
        if 0.0 < od <= 500.0 and fit_class_bore in _SUPPORTED_ISO286_CLASSES:
            bore_es, bore_ei = lookup_iso286_deviations_mm(od, fit_class_bore)
            default_span = bore_es - bore_ei
        else:
            default_span = 0.016 if od > 30.0 else 0.013
        b_max = b_min + default_span
    else:
        b_max = float(bore_max_mm)

    if od_tol_upper_mm is None or od_tol_lower_mm is None:
        if 0.0 < od <= 500.0 and fit_class_shaft in _SUPPORTED_ISO286_CLASSES:
            def_up, def_lo = lookup_iso286_deviations_mm(od, fit_class_shaft)
        else:
            def_up, def_lo = (-0.009, -0.025)
        eff_od_up = def_up if od_tol_upper_mm is None else float(od_tol_upper_mm)
        eff_od_lo = def_lo if od_tol_lower_mm is None else float(od_tol_lower_mm)
    else:
        eff_od_up = float(od_tol_upper_mm)
        eff_od_lo = float(od_tol_lower_mm)

    od_max = od + eff_od_up
    od_min = od + eff_od_lo

    clr_ref_min_um = 0.5 * (b_min - od_max) * 1000.0
    clr_ref_max_um = 0.5 * (b_max - od_min) * 1000.0

    r_nom = 0.5 * od
    d_r_cold_um = (alpha_b - alpha_g) * r_nom * (t_ref_c - t_min_c) * 1e-3
    d_r_hot_um = (alpha_b - alpha_g) * r_nom * (t_max_c - t_ref_c) * 1e-3

    clr_cold_min_um = clr_ref_min_um - d_r_cold_um
    clr_hot_max_um = clr_ref_max_um + d_r_hot_um

    cold_pinch_risk = clr_cold_min_um <= 0.0
    hot_pinch_risk = (clr_ref_min_um + d_r_hot_um) <= 0.0
    safe_margin_um = max(0.0, d_r_cold_um + 1.5, -d_r_hot_um + 1.5)
    rec_bore_min = max(od, math.ceil((od_max + 2.0 * safe_margin_um * 1e-3) * 1000.0) / 1000.0)

    # Bayar (1981) passive radial athermalization thickness:
    # t_e = D * (alpha_M - alpha_G) / (2 * (alpha_E - alpha_M))
    alpha_e = float(elastomer_tce_ppm_per_k)
    bayar_t_mm: Optional[float] = None
    if alpha_b > alpha_g and alpha_e > alpha_b:
        bayar_raw = 0.5 * od * (alpha_b - alpha_g) / (alpha_e - alpha_b)
        bayar_t_mm = round(max(0.15, bayar_raw), 3)

    return {
        "glass": glass,
        "glass_tce_ppm_per_k": alpha_g,
        "glass_tce_source": g_src,
        "barrel_material": barrel_material,
        "barrel_tce_ppm_per_k": alpha_b,
        "barrel_tce_source": b_src,
        "fit_class_bore": fit_class_bore,
        "fit_class_shaft": fit_class_shaft,
        "shaft_tol_str": f"{_fmt_iso_dev_num(eff_od_up)}/{_fmt_iso_dev_num(eff_od_lo)}",
        "bore_tol_str": f"{_fmt_iso_dev_num(b_max - od)}/{_fmt_iso_dev_num(b_min - od)}",
        "bore_min_mm": round(b_min, 4),
        "bore_max_mm": round(b_max, 4),
        "rad_clr_ref_min_um": round(clr_ref_min_um, 2),
        "rad_clr_ref_max_um": round(clr_ref_max_um, 2),
        "cold_shrink_diff_um": round(d_r_cold_um, 2),
        "rad_clr_cold_min_um": round(clr_cold_min_um, 2),
        "rad_clr_hot_max_um": round(clr_hot_max_um, 2),
        "cold_pinch_risk": cold_pinch_risk or hot_pinch_risk,
        "recommended_bore_min_mm": round(rec_bore_min, 4),
        "recommended_rtv_bonding": clr_hot_max_um > 25.0 or (cold_pinch_risk and alpha_b > alpha_g),
        "athermal_elastomer_thickness_mm": bayar_t_mm,
    }


def compute_retaining_preload_and_contact_stress(
    od_mm: float,
    center_thickness_mm: float,
    radius_mm: float,
    glass: str,
    barrel_material: str = "6061-T6",
    seat_type: str = "auto",
    shock_g: float = 20.0,
    pitch_mm: float = 0.5,
    preload_n: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Compute retaining-ring axial preload (W = shock_g * m * g), Yoder/Roark Hertzian contact
    stress (sharp-corner vs tangent-conical interface), and Vukobratovich tightening torque.
    """
    od = float(od_mm)
    ct = max(0.5, float(center_thickness_mm))
    r_surf = float(radius_mm)
    if not (math.isfinite(od) and od > 0):
        raise ValueError("od_mm must be finite and positive.")

    (e_g_gpa, nu_g, rho_g_cm3, allow_mpa), _ = _lookup_table_entry(glass, GLASS_ELASTIC_PROPS, (75.0, 0.24, 3.0, 45.0))
    (e_m_gpa, nu_m), _ = _lookup_table_entry(barrel_material, BARREL_ELASTIC_PROPS, (68.9, 0.33))

    vol_cm3 = math.pi * ((0.5 * od) ** 2) * ct * 1e-3
    mass_kg = vol_cm3 * rho_g_cm3 * 1e-3
    p_total_n = max(5.0, float(shock_g) * mass_kg * 9.80665) if preload_n is None else max(0.5, float(preload_n))

    d_contact = max(1.0, od - 1.2)
    line_load_n_per_mm = p_total_n / (math.pi * d_contact)

    e_g_mpa = e_g_gpa * 1000.0
    e_m_mpa = e_m_gpa * 1000.0
    inv_e_star = (1.0 - nu_g * nu_g) / e_g_mpa + (1.0 - nu_m * nu_m) / e_m_mpa
    k2 = 1.0 / math.sqrt(math.pi * inv_e_star)

    is_plano = (not math.isfinite(r_surf)) or abs(r_surf) < 1e-6 or abs(r_surf) > 1e6
    k_lens = 0.0 if is_plano else (1.0 / max(1.0, abs(r_surf)))
    # Sharp corner bevel tip assumed ~0.05 mm; tangent conical interface matches local slope (1/r_corner -> 0)
    k_sharp = 20.0 + k_lens
    k_tangent = max(0.01, k_lens)

    sharp_mpa = round(0.798 * k2 * math.sqrt(line_load_n_per_mm * k_sharp), 2)
    tangent_mpa = round(0.798 * k2 * math.sqrt(line_load_n_per_mm * k_tangent), 2)
    torque_nm = round(0.20 * p_total_n * (od * 1e-3), 4)

    g_upper = (glass or "").strip().upper()
    brittle = any(tag in g_upper for tag in ("CAF2", "H-FK61", "N-PK52", "MGF2", "ZNSE", "ZNS"))
    req_seat = (seat_type or "auto").strip().lower()
    if req_seat in ("flat_land", "tangent_conical", "sharp_corner"):
        rec_seat = req_seat
    elif is_plano:
        rec_seat = "flat_land"
    elif brittle or sharp_mpa > allow_mpa:
        rec_seat = "tangent_conical"
    else:
        rec_seat = "sharp_corner_or_tangent"

    return {
        "glass": glass,
        "allowable_contact_mpa": allow_mpa,
        "estimated_mass_g": round(mass_kg * 1000.0, 2),
        "min_preload_n": round(p_total_n, 2),
        "line_load_n_per_mm": round(line_load_n_per_mm, 3),
        "k2_mpa_sqrt": round(k2, 2),
        "sharp_contact_mpa": sharp_mpa,
        "tangent_contact_mpa": tangent_mpa,
        "retainer_torque_nm": torque_nm,
        "pitch_mm": float(pitch_mm),
        "recommended_seat_type": rec_seat,
    }


def _surface_kind(surf) -> str:
    """Classify a surface as a lens front, a mirror, a coordinate break, or inert (air/blank)."""
    type_name = str(surf.TypeName).upper()
    if "COORDINATE" in type_name or "COORDBRK" in type_name:
        return "coordinate_break"
    if "MIRROR" in type_name or "MIRROR" in str(surf.Material).upper():
        return "mirror"
    if str(surf.Material).strip() == "":
        return "air"
    return "glass"


def _edge_thickness_mm(session, front: int, back: int) -> Optional[float]:
    """Edge thickness of the piece between `front` and `back`, evaluated at the smaller
    of the two semi-diameters: ET = CT + sag(back) - sag(front)."""
    lde = session.system.LDE
    s_front, s_back = lde.GetSurfaceAt(front), lde.GetSurfaceAt(back)
    ct = float(s_front.Thickness)
    if not (ct > 0):
        return None
    r = min(float(s_front.SemiDiameter), float(s_back.SemiDiameter))
    if not (r > 0):
        return None
    try:
        sag_front = _operand(session, "SSAG", front, 0.0, r, 0.0)
        sag_back = _operand(session, "SSAG", back, 0.0, r, 0.0)
    except Exception:
        return None
    return ct + sag_back - sag_front


def _standard_od(required_mm: float) -> float:
    """Smallest standard barrel OD at or above `required_mm`; rounded up when beyond the series."""
    for od in STANDARD_OD_SERIES_MM:
        if od >= required_mm - 1e-9:
            return od
    import math

    return math.ceil(required_mm)


def _surface_mechanical_sd(surf) -> Optional[float]:
    """Return MechanicalSemiDiameter if defined, finite, and larger than SemiDiameter."""
    try:
        clear = float(surf.SemiDiameter)
        mech = float(surf.MechanicalSemiDiameter)
    except (AttributeError, TypeError, ValueError):
        return None
    return mech if (math.isfinite(mech) and mech > clear) else None


def _collect_elements(session, first_surface: int, last_surface: int) -> List[Dict[str, Any]]:
    """Every refractive glass piece between the two surfaces, treated as front/back pair.

    `last_surface` is the last surface *before the image*, so a glass front at that index
    still pairs with its back surface at `last_surface + 1`; requiring `back <= last_surface`
    would drop the final element of the stack (and the only element of a singlet).
    """
    lde = session.system.LDE
    n_surf = int(lde.NumberOfSurfaces)
    elements: List[Dict[str, Any]] = []
    for i in range(first_surface, last_surface + 1):
        surf = lde.GetSurfaceAt(i)
        if _surface_kind(surf) != "glass":
            continue
        back = i + 1
        if back >= n_surf:
            continue
        back_surf = lde.GetSurfaceAt(back)
        front_sd = float(surf.SemiDiameter)
        back_sd = float(back_surf.SemiDiameter)
        ca = max(front_sd, back_sd) * 2.0
        if not (ca > 0):
            continue
        mech_sds = [m for m in (_surface_mechanical_sd(surf), _surface_mechanical_sd(back_surf)) if m is not None]
        mech_od = round(max(mech_sds) * 2.0, 4) if mech_sds else None
        elements.append({
            "front_surface": i,
            "back_surface": back,
            "radius_front": float(surf.Radius),
            "ca_mm": ca,
            "front_ca_mm": round(front_sd * 2.0, 4),
            "rear_ca_mm": round(back_sd * 2.0, 4),
            "mechanical_od_mm": mech_od,
            "center_thickness_mm": float(surf.Thickness),
            "edge_thickness_mm": _edge_thickness_mm(session, i, back),
            "material": str(surf.Material),
        })
    return elements


def zemax_generate_barrel_assembly(
    first_surface=1,
    last_surface=None,
    barrel_od_mm=None,
    wall_thickness_mm=3.0,
    flange_thickness_mm=5.0,
    barrel_material="6061-T6",
    tolerance_grade="Precision",
):
    """Generate a parametric barrel assembly for a lens stack.

    Uses max(front_SD, rear_SD) for meniscus-safe seat bores, sums true air gaps to the
    next lens front surface, audits cold/hot thermal clearance (plus Bayar elastomer thickness),
    applies ISO 286 clearance fits, and screens Yoder axial Hertzian contact stress.
    """
    grade_key = str(tolerance_grade or "Precision").strip().lower()
    if grade_key not in ISO286_BARREL_FITS:
        return {"status": "error", "message": "tolerance_grade must be 'Commercial', 'Precision', or 'High-Precision'."}
    iso_fit = ISO286_BARREL_FITS[grade_key]
    grade_label = {"commercial": "Commercial", "precision": "Precision", "high-precision": "High-Precision"}[grade_key]

    session = ZOSSession.get_instance()
    system = session.system

    if last_surface is None:
        last_surface = system.LDE.NumberOfSurfaces - 2

    pieces = _collect_elements(session, first_surface, last_surface)
    if not pieces:
        return {"status": "error",
                "message": f"No refractive glass elements between surfaces {first_surface} and {last_surface}."}

    warnings: List[str] = []
    elements: List[Dict[str, Any]] = []
    max_seat_od = 0.0
    bare_length = 0.0

    for idx, piece in enumerate(pieces):
        front, back = piece["front_surface"], piece["back_surface"]
        # True air gap up to the next refractive lens front surface (cemented interfaces have next_front == back -> 0.0)
        spacer = 0.0
        if idx < len(pieces) - 1:
            next_front = pieces[idx + 1]["front_surface"]
            for gap_idx in range(back, next_front):
                t_gap = float(system.LDE.GetSurfaceAt(gap_idx).Thickness)
                if math.isfinite(t_gap) and t_gap > 0 and abs(t_gap) < 1e9:
                    spacer += t_gap

        mech_od = piece.get("mechanical_od_mm") or 0.0
        seat_bore = max(mech_od, piece["ca_mm"] + 2.0 * FLAT_LAND_MM)
        seat_od = seat_bore + 2.0 * wall_thickness_mm
        max_seat_od = max(max_seat_od, seat_od)
        bare_length += piece["center_thickness_mm"] + spacer

        fit_bore, fit_shaft = iso_fit.split("/")
        thermal = compute_thermal_radial_clearance(
            od_mm=seat_bore,
            glass=piece["material"],
            barrel_material=barrel_material,
            fit_class_bore=fit_bore,
            fit_class_shaft=fit_shaft,
        )
        if thermal["cold_pinch_risk"]:
            warnings.append(
                f"Surface {front}-{back} ({piece['material']}): standard {iso_fit} fit risks cold pinch at -10 C "
                f"({thermal['rad_clr_cold_min_um']:+.2f} um in {barrel_material}); bias min bore >= "
                f"{thermal['recommended_bore_min_mm']:.3f} mm with 3x120 deg RTV elastomeric pads."
            )

        stress_info = compute_retaining_preload_and_contact_stress(
            od_mm=seat_bore,
            center_thickness_mm=piece["center_thickness_mm"],
            radius_mm=piece.get("radius_front", 0.0),
            glass=piece["material"],
            barrel_material=barrel_material,
        )
        if stress_info["sharp_contact_mpa"] > stress_info["allowable_contact_mpa"]:
            warnings.append(
                f"Surface {front}-{back} ({piece['material']}): sharp-corner seat contact stress "
                f"{stress_info['sharp_contact_mpa']:.1f} MPa exceeds {stress_info['allowable_contact_mpa']:.0f} MPa limit; "
                f"use {stress_info['recommended_seat_type']} seat ({stress_info['tangent_contact_mpa']:.1f} MPa)."
            )

        et = piece["edge_thickness_mm"]
        if et is not None and et < MIN_EDGE_THICKNESS_MM:
            warnings.append(
                f"Surface {front}-{back}: edge thickness {et:.3f} mm is below the "
                f"{MIN_EDGE_THICKNESS_MM} mm floor (knife-edge / chipping risk)."
            )

        elements.append({
            "front_surface": front,
            "back_surface": back,
            "material": piece["material"],
            "ca_mm": round(piece["ca_mm"], 3),
            "seat_bore_mm": round(seat_bore, 3),
            "seat_od_mm": round(seat_od, 3),
            "iso286_bore_tol": thermal["bore_tol_str"],
            "iso286_shaft_tol": thermal["shaft_tol_str"],
            "center_thickness_mm": round(piece["center_thickness_mm"], 3),
            "edge_thickness_mm": round(et, 3) if et is not None else None,
            "spacer_mm": round(spacer, 3),
            "thermal_clearance": thermal,
            "seat_recommendation": {
                "recommended_seat_type": stress_info["recommended_seat_type"],
                "min_preload_n": stress_info["min_preload_n"],
                "sharp_contact_mpa": stress_info["sharp_contact_mpa"],
                "tangent_contact_mpa": stress_info["tangent_contact_mpa"],
            },
        })

    auto_od = _standard_od(max_seat_od)
    barrel_od = float(barrel_od_mm) if barrel_od_mm is not None else auto_od
    if barrel_od_mm is not None and barrel_od < max_seat_od - 1e-9:
        warnings.append(
            f"Requested barrel OD {barrel_od:.3f} mm is smaller than the required seat "
            f"diameter {max_seat_od:.3f} mm; the bore will interfere."
        )
    if barrel_od_mm is None and auto_od > STANDARD_OD_SERIES_MM[-1]:
        warnings.append(
            f"Required seat diameter {max_seat_od:.3f} mm exceeds the standard OD series "
            f"{STANDARD_OD_SERIES_MM}; a custom outer diameter was used."
        )

    bare_length += flange_thickness_mm
    ld_ratio = bare_length / barrel_od if barrel_od > 0 else 0.0
    if ld_ratio > MAX_LD_RATIO:
        warnings.append(
            f"Barrel length/diameter ratio {ld_ratio:.2f} exceeds the {MAX_LD_RATIO} "
            f"limit (the barrel becomes flexure-sensitive)."
        )

    return {
        "status": "success",
        "barrel_material": barrel_material,
        "tolerance_grade": grade_label,
        "iso286_fit": iso_fit,
        "barrel_od_mm": round(barrel_od, 3),
        "barrel_od_source": "standard_series" if barrel_od_mm is None else "user",
        "barrel_length_mm": round(bare_length, 3),
        "ld_ratio": round(ld_ratio, 3),
        "wall_thickness_mm": wall_thickness_mm,
        "flange_thickness_mm": flange_thickness_mm,
        "flat_land_mm": FLAT_LAND_MM,
        "elements": elements,
        "num_elements": len(elements),
        "warnings": warnings,
    }


zemax_generate_barrel_assembly = serialized_operation(zemax_generate_barrel_assembly)


def zemax_compute_optomech_spacing(element_surfaces, target_clearance_mm=0.5):
    """Compute optomechanical spacing requirements for lens elements.

    Uses max(front_SD, rear_SD) for clear aperture and bore sizing, while edge
    thickness is evaluated from real surface sag at min(front_SD, rear_SD).

    Args:
        element_surfaces: List of lens element FRONT surface indices.
        target_clearance_mm: Target radial clearance between the lens land and the
            bore (default 0.5 mm on diameter).

    Returns:
        {"status": "success", "elements": [{front_surface, back_surface, ca_mm,
         bore_mm, edge_thickness_mm, stress_risk}, ...], "warnings": [...]}
    """
    session = ZOSSession.get_instance()
    system = session.system
    lde = system.LDE
    last = int(lde.NumberOfSurfaces) - 1

    elements: List[Dict[str, Any]] = []
    warnings: List[str] = []

    for surf_idx in element_surfaces:
        if not 0 < surf_idx < last:
            warnings.append(f"Surface {surf_idx} is outside the model; skipped.")
            continue
        surf = lde.GetSurfaceAt(surf_idx)
        if _surface_kind(surf) != "glass":
            warnings.append(f"Surface {surf_idx} carries no glass material; skipped.")
            continue
        back = surf_idx + 1
        back_surf = lde.GetSurfaceAt(back)
        ca_mm = max(float(surf.SemiDiameter), float(back_surf.SemiDiameter)) * 2.0
        mech_sds = [m for m in (_surface_mechanical_sd(surf), _surface_mechanical_sd(back_surf)) if m is not None]
        mech_od = max(mech_sds) * 2.0 if mech_sds else 0.0
        bore_mm = max(mech_od, ca_mm + 2.0 * FLAT_LAND_MM)
        et = _edge_thickness_mm(session, surf_idx, back)

        if et is None:
            stress_risk = "unknown"
            warnings.append(f"Surface {surf_idx}-{back}: edge thickness could not be solved.")
        elif et < MIN_EDGE_THICKNESS_MM:
            stress_risk = "high"
            warnings.append(
                f"Surface {surf_idx}-{back}: edge thickness {et:.3f} mm is below "
                f"{MIN_EDGE_THICKNESS_MM} mm."
            )
        elif et < 2.0:
            stress_risk = "medium"
        else:
            stress_risk = "low"

        elements.append({
            "front_surface": surf_idx,
            "back_surface": back,
            "material": str(surf.Material),
            "ca_mm": round(ca_mm, 3),
            "bore_mm": round(bore_mm, 3),
            "edge_thickness_mm": round(et, 3) if et is not None else None,
            "stress_risk": stress_risk,
        })

    return {
        "status": "success",
        "target_clearance_mm": target_clearance_mm,
        "flat_land_mm": FLAT_LAND_MM,
        "elements": elements,
        "warnings": warnings,
    }


zemax_compute_optomech_spacing = serialized_operation(zemax_compute_optomech_spacing)


def zemax_generate_mount_interface(mount_surface, interface_type="C-mount",
                                   back_focal_distance_mm=None):
    """Generate a standard mount interface specification (C-mount, SM1, etc.).

    Args:
        mount_surface: Surface where the mount attaches.
        interface_type: Mount standard ("C-mount", "CS-mount", "SM1", "SM2", "RMS",
            "M25x0.75", "M26x0.706", "M27x0.75", "M32x0.75", "M42x0.75", "M42x1").
        back_focal_distance_mm: Optional back focal distance constraint.

    Returns:
        {"status": "success", "interface_type": ..., "thread_spec": ...,
         "flange_distance_mm": ..., "back_focal_distance_mm": ...}
    """
    system = ZOSSession.get_instance().system

    # Standard mount specifications
    mount_specs = {
        "C-mount": {
            "thread": "1 inch 32 TPI",
            "flange_distance_mm": 17.526,
            "od_mm": 25.4,
            "standard_family": "C-mount (ANSI/SMPE)",
        },
        "CS-mount": {
            "thread": "1 inch 32 TPI",
            "flange_distance_mm": 12.526,
            "od_mm": 25.4,
            "standard_family": "CS-mount",
        },
        "SM1": {
            "thread": "1.035 inch-40 TPI",
            "flange_distance_mm": None,
            "od_mm": 30.0,
            "standard_family": "Thorlabs SM1",
        },
        "SM2": {
            "thread": "2.035 inch-40 TPI",
            "flange_distance_mm": None,
            "od_mm": 55.0,
            "standard_family": "Thorlabs SM2",
        },
        "RMS": {
            "thread": "0.800 inch-36 TPI (20.32mm)",
            "flange_distance_mm": None,
            "od_mm": 20.32,
            "standard_family": "ISO 8038 / RMS",
        },
        "M25x0.75": {
            "thread": "M25x0.75 ISO 68-1",
            "flange_distance_mm": None,
            "od_mm": 32.0,
            "standard_family": "Microscope M25 (Nikon/Leica)",
        },
        "M26x0.706": {
            "thread": "M26x0.706 (36 TPI)",
            "flange_distance_mm": None,
            "od_mm": 34.0,
            "standard_family": "Microscope M26 (Mitutoyo)",
        },
        "M27x0.75": {
            "thread": "M27x0.75 ISO 68-1",
            "flange_distance_mm": None,
            "od_mm": 34.0,
            "standard_family": "Microscope W27/M27 (Zeiss)",
        },
        "M32x0.75": {
            "thread": "M32x0.75 ISO 68-1",
            "flange_distance_mm": None,
            "od_mm": 35.0,
            "standard_family": "Microscope M32 (Nikon CFI75 / Large-Aperture Objective)",
        },
        "M42x0.75": {
            "thread": "M42x0.75 ISO 68-1",
            "flange_distance_mm": 55.0,
            "od_mm": 50.0,
            "standard_family": "T2-mount",
        },
        "M42x1": {
            "thread": "M42x1.0 ISO 68-1",
            "flange_distance_mm": 45.46,
            "od_mm": 50.0,
            "standard_family": "M42x1 Camera Flange",
        },
    }

    if interface_type not in mount_specs:
        return {
            "status": "error",
            "message": f"Unknown interface type: {interface_type}. Available: {list(mount_specs.keys())}",
        }

    spec = mount_specs[interface_type]
    n_surf = int(system.LDE.NumberOfSurfaces)

    if not 0 <= mount_surface < n_surf:
        return {"status": "error",
                "message": f"mount_surface {mount_surface} is outside the model (0..{n_surf - 1})."}

    # Compute back focal distance if not provided
    if back_focal_distance_mm is None:
        # Distance from the mount surface to the image surface
        bfd = 0.0
        for i in range(mount_surface, n_surf - 1):
            bfd += float(system.LDE.GetSurfaceAt(i).Thickness)
        back_focal_distance_mm = bfd

    result = {
        "status": "success",
        "interface_type": interface_type,
        "standard_family": spec["standard_family"],
        "thread_spec": spec["thread"],
        "flange_distance_mm": spec["flange_distance_mm"],
        "mount_od_mm": spec["od_mm"],
        "back_focal_distance_mm": round(float(back_focal_distance_mm), 3),
        "mount_surface": mount_surface,
    }
    flange = spec["flange_distance_mm"]
    if flange is not None and abs(float(back_focal_distance_mm) - flange) > 1e-3:
        result["note"] = (
            f"The computed back focal distance {float(back_focal_distance_mm):.3f} mm does not "
            f"match the {interface_type} flange distance {flange} mm; a spacing ring of "
            f"{abs(float(back_focal_distance_mm) - flange):.3f} mm is required."
        )
    return result


zemax_generate_mount_interface = serialized_operation(zemax_generate_mount_interface)
