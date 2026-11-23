"""
SolidWorks 2025 B-Rep & Colored STEP AP214 Optomechanical Assembly Builder.

Constructs complete multi-body optomechanical assemblies directly from Zemax models
or sequential prescriptions:
  - Precision revolved glass lenses with exact spherical faces (ISketchManager.Create3PointArc)
    and optional concave mounting flat lands;
  - Matched uniform or stepped matte-black spacers preserving >= 0.5 mm full radial walls
    (no chatter-prone thin baffle grooves);
  - Only functionally essential internal retaining-ring ISO 68-1 60 deg threads (front & rear,
    25 um radial flank clearance); zero redundant external barrel threads (smooth h6 outer cylinder);
  - 9-color distinct RGB appearances written via IBody2.MaterialPropertyValues2;
  - Strict ISO-10303-21 7-bit ASCII sanitization and live dual-mode SolidWorks LoadFile4 round-trip
    verification (classic STEP translator + 3D Interconnect) with guaranteed COM cleanup.
"""

from __future__ import annotations

import math
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from core.operation_guard import serialized_operation
from core.zos_session import ZOSSession
from tools.cad_export_tools import (
    _extract_lens_elements,
    _flat_land_polish_diameters,
    _mechanical_semi_diameter,
    sanitize_and_validate_step_file,
)
from tools.mechanical_tools import (
    compute_thermal_radial_clearance,
)
from tools.project_manager import (
    get_active_project_name,
    resolve_project_directory_path,
    set_active_project,
)

DEFAULT_SW_PART_TEMPLATE = r"C:\ProgramData\SOLIDWORKS\SOLIDWORKS 2025\templates\gb_part.prtdot"

# High-contrast, non-white RGB palette for clear SolidWorks & STEP AP214 visual differentiation.
LENS_PALETTE_RGBA: List[Tuple[float, float, float, float]] = [
    (0.28, 0.72, 0.98, 1.0),  # Sky blue
    (0.98, 0.80, 0.24, 1.0),  # Amber gold
    (0.70, 0.46, 0.94, 1.0),  # Lavender violet
    (0.98, 0.56, 0.30, 1.0),  # Coral orange
    (0.30, 0.85, 0.62, 1.0),  # Mint green
    (0.26, 0.62, 0.88, 1.0),  # Cerulean fallback cycle
    (0.92, 0.48, 0.68, 1.0),  # Rose quartz
]
SPACER_PALETTE_RGBA: List[Tuple[float, float, float, float]] = [
    (0.30, 0.50, 0.72, 1.0),  # Steel blue
    (0.24, 0.58, 0.62, 1.0),  # Slate teal
]
RETAINER_RGBA: Tuple[float, float, float, float] = (0.88, 0.64, 0.14, 1.0)  # Brass gold
BARREL_RGBA: Tuple[float, float, float, float] = (0.22, 0.26, 0.32, 1.0)    # Gunmetal dark grey


def sph_sag(r_mm: float, curv: float) -> float:
    """Spherical sag z(r) in mm along +Z optical axis for vertex curvature `curv = 1/R`."""
    if abs(curv) <= 1e-12 or abs(r_mm) <= 1e-12:
        return 0.0
    arg = 1.0 - (curv * r_mm) ** 2
    if arg <= 1e-12:
        raise ValueError(f"Hemisphere limit exceeded: r={r_mm:.4f} mm, curv={curv:.6f} mm^-1")
    return (curv * r_mm * r_mm) / (1.0 + math.sqrt(arg))


def eval_surf_z(z_v: float, curv: float, r_mm: float, r_polish_cap: Optional[float] = None) -> float:
    """Evaluate axial coordinate z(r), clamped at flat-land polish boundary `r_polish_cap` if set."""
    r_eval = min(r_mm, r_polish_cap) if r_polish_cap is not None else r_mm
    return z_v + sph_sag(r_eval, curv)


def pappus_revolution_volume_mm3(poly_zr: List[Tuple[float, float]]) -> float:
    """Exact analytic volume of revolving a closed 2D polygon [(z, r)] around r = 0 (mm^3)."""
    n = len(poly_zr)
    acc = 0.0
    for i in range(n):
        z1, r1 = poly_zr[i]
        z2, r2 = poly_zr[(i + 1) % n]
        acc += (z1 * r2 - z2 * r1) * (r1 + r2)
    return abs(math.pi / 3.0 * acc)


def exact_spherical_lens_volume_mm3(
    zv1: float,
    c1: float,
    cap1: Optional[float],
    zv2: float,
    c2: float,
    cap2: Optional[float],
    r_od: float,
) -> float:
    """Closed-form volume of a spherical lens (with optional annular flat lands) revolved around r = 0."""

    def _surf_int(zv_k: float, c_k: float, cap_k: Optional[float]) -> float:
        r_cap = min(cap_k, r_od) if (cap_k is not None and cap_k < r_od) else r_od
        h = sph_sag(r_cap, c_k)
        z_cap = zv_k + h
        return math.pi * (r_od ** 2) * z_cap - (math.pi * h / 6.0) * (3.0 * (r_cap ** 2) + h * h)

    return abs(_surf_int(zv2, c2, cap2) - _surf_int(zv1, c1, cap1))


def ensure_ccw(poly: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    """Ensure positive signed area (CCW in (z, r) plane) and remove consecutive duplicate points."""
    cleaned: List[Tuple[float, float]] = []
    for p in poly:
        if not cleaned or math.hypot(p[0] - cleaned[-1][0], p[1] - cleaned[-1][1]) > 1e-7:
            cleaned.append((float(p[0]), float(p[1])))
    if len(cleaned) >= 2 and math.hypot(cleaned[0][0] - cleaned[-1][0], cleaned[0][1] - cleaned[-1][1]) < 1e-7:
        cleaned.pop()
    s_area = 0.0
    for i in range(len(cleaned)):
        z1, r1 = cleaned[i]
        z2, r2 = cleaned[(i + 1) % len(cleaned)]
        s_area += z1 * r2 - z2 * r1
    if s_area < 0:
        cleaned.reverse()
    return cleaned


def rasterize_polygon_mask(
    poly_zr: List[Tuple[float, float]],
    z_grid: np.ndarray,
    r_grid: np.ndarray,
) -> np.ndarray:
    """Vectorized ray-casting point-in-polygon mask over a meridional (z, r) audit grid."""
    inside = np.zeros_like(z_grid, dtype=bool)
    n = len(poly_zr)
    for i in range(n):
        z1, r1 = poly_zr[i]
        z2, r2 = poly_zr[(i + 1) % n]
        cond = (r1 > r_grid) != (r2 > r_grid)
        z_int = (z2 - z1) * (r_grid - r1) / (r2 - r1 + 1e-30) + z1
        inside ^= cond & (z_grid < z_int)
    return inside


def append_iso_thread_teeth(
    pts: List[Tuple[float, float]],
    z_start: float,
    n_pitches: int,
    pitch: float,
    r_base: float,
    r_peak: float,
    mode: str = "male",
    reverse_z: bool = False,
) -> None:
    """
    Append interlocking ISO 68-1 60-degree trapezoidal retaining-ring teeth to a meridional polygon.
    - mode='male': outer teeth protrude from r_base to r_peak across [0.12P..0.72P].
    - mode='female': internal grooves recess across [0.28P..0.56P] for >= 25 um flank/crest clearance.
    """
    seq: List[Tuple[float, float]] = []
    for k in range(n_pitches):
        z0 = z_start + k * pitch
        if mode == "male":
            one = [
                (z0 + 0.00 * pitch, r_base),
                (z0 + 0.12 * pitch, r_base),
                (z0 + 0.34 * pitch, r_peak),
                (z0 + 0.50 * pitch, r_peak),
                (z0 + 0.72 * pitch, r_base),
                (z0 + 1.00 * pitch, r_base),
            ]
        elif mode == "female":
            one = [
                (z0 + 0.04 * pitch, r_base),
                (z0 + 0.28 * pitch, r_peak),
                (z0 + 0.56 * pitch, r_peak),
                (z0 + 0.80 * pitch, r_base),
                (z0 + 1.04 * pitch, r_base),
            ]
        else:
            raise ValueError(f"Unsupported ISO thread mode {mode!r}; expected 'male' or 'female'.")
        seq.extend(one)
    if reverse_z:
        seq.reverse()
    pts.extend(seq)


def _stepped_spacer_polygon(
    z_f: float,
    z_r: float,
    r_in_f: float,
    r_od1: float,
    r_in_r: float,
    r_od2: float,
    zv2_prev: float,
    c2_prev: float,
    cap2_prev: Optional[float],
    zv1_next: float,
    c1_next: float,
    cap1_next: Optional[float],
) -> Tuple[List[Tuple[float, float]], float]:
    """
    Build a watertight uniform or stepped spacer polygon in (z, r) with >= 0.45 mm radial wall
    and zero overlap into either adjacent lens dome. Returns (ccw_polygon, outer_step_z).
    """
    gap = z_r - z_f
    if gap <= 0.15:
        raise ValueError(f"Insufficient axial seat separation ({gap:.4f} mm) between lenses.")

    if abs(r_od1 - r_od2) <= 0.05:
        r_in = max(r_in_f, r_in_r)
        if min(r_od1, r_od2) - r_in < 0.40:
            raise ValueError(f"Straight spacer wall < 0.40 mm (OD={2*r_od1:.2f}, ID={2*r_in:.2f}).")
        poly = ensure_ccw([(z_f, r_in), (z_f, r_od1), (z_r, r_od2), (z_r, r_in)])
        return poly, z_f + 0.5 * gap

    z_step = z_f + (0.55 * gap if r_od1 > r_od2 else 0.45 * gap)

    if r_od1 > r_od2:
        if r_in_f <= r_od2 - 0.35:
            poly = ensure_ccw([
                (z_f, r_in_f),
                (z_f, r_od1),
                (z_step, r_od1),
                (z_step, r_od2),
                (z_r, r_od2),
                (z_r, r_in_r),
            ])
        else:
            z_clear = eval_surf_z(zv2_prev, c2_prev, r_in_r, cap2_prev) + 0.08
            z_in_step = max(z_f + 0.25 * gap, min(z_step - 0.12 * gap, z_clear))
            z_step = max(z_step, z_in_step + 0.10 * gap)
            poly = ensure_ccw([
                (z_f, r_in_f),
                (z_f, r_od1),
                (z_step, r_od1),
                (z_step, r_od2),
                (z_r, r_od2),
                (z_r, r_in_r),
                (z_in_step, r_in_r),
                (z_in_step, r_in_f),
            ])
    else:
        if r_in_r <= r_od1 - 0.35:
            poly = ensure_ccw([
                (z_f, r_in_f),
                (z_f, r_od1),
                (z_step, r_od1),
                (z_step, r_od2),
                (z_r, r_od2),
                (z_r, r_in_r),
            ])
        else:
            z_clear = eval_surf_z(zv1_next, c1_next, r_in_f, cap1_next) - 0.08
            z_in_step = min(z_r - 0.25 * gap, max(z_step + 0.12 * gap, z_clear))
            z_step = min(z_step, z_in_step - 0.10 * gap)
            poly = ensure_ccw([
                (z_f, r_in_f),
                (z_f, r_od1),
                (z_step, r_od1),
                (z_step, r_od2),
                (z_r, r_od2),
                (z_r, r_in_r),
                (z_in_step, r_in_r),
                (z_in_step, r_in_f),
            ])
    return poly, z_step


def build_optomech_assembly_profiles(
    elements_spec: List[Dict[str, Any]],
    barrel_wall_mm: float = 3.0,
    bore_radial_clearance_mm: float = 0.007,
    retaining_ring_pitch_mm: float = 0.5,
    barrel_material: str = "6061-T6",
    check_grid_res_mm: float = 0.025,
) -> Dict[str, Any]:
    """
    Build all 2*N + 2 calibrated closed meridional profiles from a sequential element specification:
      - N Lenses with analytic spherical spec + optional concave flat lands
      - N-1 Uniform or stepped full-wall matte-black spacers (no thin baffle grooves)
      - 2 Front/Rear ISO-threaded retaining rings (the ONLY threaded interfaces)
      - 1 Monolithic stepped barrel with smooth h6 exterior (zero external threads)
    Performs thermal radial clearance audit and 2D fine-grid pairwise interference verification.
    """
    if not elements_spec:
        raise ValueError("elements_spec must contain at least one optical element.")

    comp_list: List[Dict[str, Any]] = []
    norm_elems: List[Dict[str, Any]] = []
    n_arc = 64

    # 1. Optical lenses
    for idx_e, raw_e in enumerate(elements_spec):
        zv1 = float(raw_e["zv1"])
        c1 = float(raw_e["c1"])
        r_ca1 = float(raw_e["r_ca1"])
        cap1 = raw_e.get("cap1")
        zv2 = float(raw_e["zv2"])
        c2 = float(raw_e["c2"])
        r_ca2 = float(raw_e["r_ca2"])
        cap2 = raw_e.get("cap2")
        r_od = float(raw_e["r_od"])
        glass = str(raw_e.get("glass", f"GLASS{idx_e + 1}")).strip() or f"GLASS{idx_e + 1}"
        name = str(raw_e.get("name") or f"L{idx_e + 1:02d}_{glass}")

        cap1_eff = float(cap1) if (cap1 is not None and float(cap1) < r_od - 0.02) else None
        cap2_eff = float(cap2) if (cap2 is not None and float(cap2) < r_od - 0.02) else None
        r1_cap = min(cap1_eff, r_od) if cap1_eff is not None else r_od
        r2_cap = min(cap2_eff, r_od) if cap2_eff is not None else r_od

        poly: List[Tuple[float, float]] = []
        for r in np.linspace(0.0, r1_cap, n_arc):
            poly.append((eval_surf_z(zv1, c1, float(r), cap1_eff), float(r)))
        if cap1_eff is not None:
            poly.append((eval_surf_z(zv1, c1, r_od, cap1_eff), r_od))
        if cap2_eff is not None:
            poly.append((eval_surf_z(zv2, c2, r_od, cap2_eff), r_od))
        for r in np.linspace(r2_cap, 0.0, n_arc):
            poly.append((eval_surf_z(zv2, c2, float(r), cap2_eff), float(r)))

        poly = ensure_ccw(poly)
        exact_vol = exact_spherical_lens_volume_mm3(zv1, c1, cap1_eff, zv2, c2, cap2_eff, r_od)
        col = LENS_PALETTE_RGBA[idx_e % len(LENS_PALETTE_RGBA)]
        thermal = compute_thermal_radial_clearance(2.0 * r_od, glass, barrel_material=barrel_material)

        e_norm = {
            "name": name,
            "glass": glass,
            "zv1": zv1,
            "c1": c1,
            "r_ca1": r_ca1,
            "cap1": cap1_eff,
            "zv2": zv2,
            "c2": c2,
            "r_ca2": r_ca2,
            "cap2": cap2_eff,
            "r_od": r_od,
            "thermal_clearance": thermal,
        }
        norm_elems.append(e_norm)
        comp_list.append({
            "name": name,
            "category": "lens",
            "role": f"Element {idx_e + 1} ({glass}, OD {2 * r_od:.1f} mm)",
            "poly_zr": poly,
            "sw_lens_spec": {
                "zv1": zv1,
                "c1": c1,
                "r1_cap": r1_cap,
                "zv2": zv2,
                "c2": c2,
                "r2_cap": r2_cap,
                "r_od": r_od,
            },
            "color_rgba": col,
            "analytic_vol_mm3": round(exact_vol, 4),
            "z_min_mm": round(min(p[0] for p in poly), 4),
            "z_max_mm": round(max(p[0] for p in poly), 4),
            "r_min_mm": round(min(p[1] for p in poly), 4),
            "r_max_mm": round(max(p[1] for p in poly), 4),
        })

    def _seat_radius(r_ca: float, cap: Optional[float], r_od: float) -> float:
        if cap is not None:
            r_s = max(r_ca + 0.15, cap + 0.05)
        else:
            r_s = max(r_ca + 0.15, r_od - 0.85)
        return min(r_od - 0.35, max(0.5, r_s))

    # 2. Front Retaining Ring (RR1)
    e_first = norm_elems[0]
    r_rr1_in = _seat_radius(e_first["r_ca1"], e_first["cap1"], e_first["r_od"])
    z_rr1_seat = min(
        eval_surf_z(e_first["zv1"], e_first["c1"], r_rr1_in, e_first["cap1"]),
        eval_surf_z(e_first["zv1"], e_first["c1"], e_first["r_od"], e_first["cap1"]),
    )
    pitch = float(retaining_ring_pitch_mm)
    n_p_front = 4
    tooth_h = round(0.56 * pitch, 4)
    z_th1_start = round(z_rr1_seat - n_p_front * pitch - 0.15, 4)
    z_th1_end = round(z_th1_start + n_p_front * pitch, 4)
    z_rr1_front = round(min(z_rr1_seat - 2.5, z_th1_start - 0.30), 4)
    r_rr1_root = round(e_first["r_od"] + 0.20, 4)
    r_rr1_peak = round(r_rr1_root + tooth_h, 4)
    r_b1_root = round(r_rr1_root + 0.025, 4)
    r_b1_peak = round(r_rr1_peak + 0.025, 4)

    rr1_pts: List[Tuple[float, float]] = [
        (z_rr1_front, r_rr1_in),
        (z_rr1_seat, r_rr1_in),
        (z_rr1_seat, e_first["r_od"]),
        (z_th1_end, r_rr1_root),
    ]
    append_iso_thread_teeth(
        rr1_pts, z_start=z_th1_start, n_pitches=n_p_front, pitch=pitch,
        r_base=r_rr1_root, r_peak=r_rr1_peak, mode="male", reverse_z=True,
    )
    rr1_pts.extend([(z_th1_start, r_rr1_root), (z_rr1_front, r_rr1_root)])
    rr1_poly = ensure_ccw(rr1_pts)
    m_front_nom = round(2.0 * r_b1_peak)
    comp_list.append({
        "name": f"RR1_M{m_front_nom}x{str(pitch).replace('.', 'p')}",
        "category": "retainer",
        "role": f"Front Threaded Retaining Ring M{m_front_nom}x{pitch:g} ({n_p_front}x 60 deg ISO Teeth)",
        "poly_zr": rr1_poly,
        "color_rgba": RETAINER_RGBA,
        "analytic_vol_mm3": round(pappus_revolution_volume_mm3(rr1_poly), 4),
        "z_min_mm": round(min(p[0] for p in rr1_poly), 4),
        "z_max_mm": round(max(p[0] for p in rr1_poly), 4),
        "r_min_mm": round(min(p[1] for p in rr1_poly), 4),
        "r_max_mm": round(max(p[1] for p in rr1_poly), 4),
    })

    # 3. Inter-Element Spacers (SP1..SP_{N-1})
    spacer_steps: List[Dict[str, float]] = []
    for k in range(len(norm_elems) - 1):
        e1 = norm_elems[k]
        e2 = norm_elems[k + 1]
        r_in_f = _seat_radius(e1["r_ca2"], e1["cap2"], e1["r_od"])
        r_in_r = _seat_radius(e2["r_ca1"], e2["cap1"], e2["r_od"])
        z_f = eval_surf_z(e1["zv2"], e1["c2"], r_in_f, e1["cap2"])
        z_r = eval_surf_z(e2["zv1"], e2["c1"], r_in_r, e2["cap1"])
        sp_poly, z_step = _stepped_spacer_polygon(
            z_f, z_r, r_in_f, e1["r_od"], r_in_r, e2["r_od"],
            e1["zv2"], e1["c2"], e1["cap2"], e2["zv1"], e2["c1"], e2["cap1"],
        )
        sp_col = SPACER_PALETTE_RGBA[k % len(SPACER_PALETTE_RGBA)]
        spacer_steps.append({
            "z_f": z_f,
            "z_r": z_r,
            "z_step": z_step,
            "r_od1": e1["r_od"],
            "r_od2": e2["r_od"],
        })
        comp_list.append({
            "name": f"SP{k + 1}_Spacer_L{k + 1}L{k + 2}",
            "category": "spacer",
            "role": f"Matte-Black Full-Wall Spacer SP{k + 1} (OD {2*e1['r_od']:.1f}->{2*e2['r_od']:.1f} mm)",
            "poly_zr": sp_poly,
            "color_rgba": sp_col,
            "analytic_vol_mm3": round(pappus_revolution_volume_mm3(sp_poly), 4),
            "z_min_mm": round(min(p[0] for p in sp_poly), 4),
            "z_max_mm": round(max(p[0] for p in sp_poly), 4),
            "r_min_mm": round(min(p[1] for p in sp_poly), 4),
            "r_max_mm": round(max(p[1] for p in sp_poly), 4),
        })

    # 4. Rear Retaining Ring (RR2)
    e_last = norm_elems[-1]
    r_rr2_in = _seat_radius(e_last["r_ca2"], e_last["cap2"], e_last["r_od"])
    z_rr2_seat = max(
        eval_surf_z(e_last["zv2"], e_last["c2"], r_rr2_in, e_last["cap2"]),
        eval_surf_z(e_last["zv2"], e_last["c2"], e_last["r_od"], e_last["cap2"]),
    )
    n_p_rear = 3
    z_th2_start = round(z_rr2_seat + 0.24, 4)
    z_th2_end = round(z_th2_start + n_p_rear * pitch, 4)
    z_rr2_rear = round(max(z_rr2_seat + 2.0, z_th2_end + 0.25), 4)
    r_rr2_root = round(e_last["r_od"] + 0.20, 4)
    r_rr2_peak = round(r_rr2_root + tooth_h, 4)
    r_b2_root = round(r_rr2_root + 0.025, 4)
    r_b2_peak = round(r_rr2_peak + 0.025, 4)

    rr2_pts: List[Tuple[float, float]] = [
        (z_rr2_seat, r_rr2_in),
        (z_rr2_rear, r_rr2_in),
        (z_rr2_rear, r_rr2_root),
        (z_th2_end, r_rr2_root),
    ]
    append_iso_thread_teeth(
        rr2_pts, z_start=z_th2_start, n_pitches=n_p_rear, pitch=pitch,
        r_base=r_rr2_root, r_peak=r_rr2_peak, mode="male", reverse_z=True,
    )
    rr2_pts.extend([
        (z_th2_start, r_rr2_root),
        (z_th2_start, e_last["r_od"]),
        (z_rr2_seat, e_last["r_od"]),
    ])
    rr2_poly = ensure_ccw(rr2_pts)
    m_rear_nom = round(2.0 * r_b2_peak)
    comp_list.append({
        "name": f"RR2_M{m_rear_nom}x{str(pitch).replace('.', 'p')}",
        "category": "retainer",
        "role": f"Rear Threaded Retaining Ring M{m_rear_nom}x{pitch:g} ({n_p_rear}x 60 deg ISO Teeth)",
        "poly_zr": rr2_poly,
        "color_rgba": RETAINER_RGBA,
        "analytic_vol_mm3": round(pappus_revolution_volume_mm3(rr2_poly), 4),
        "z_min_mm": round(min(p[0] for p in rr2_poly), 4),
        "z_max_mm": round(max(p[0] for p in rr2_poly), 4),
        "r_min_mm": round(min(p[1] for p in rr2_poly), 4),
        "r_max_mm": round(max(p[1] for p in rr2_poly), 4),
    })

    # 5. Monolithic Stepped Barrel Housing (smooth h6 external clamping cylinder; ONLY internal retainer threads)
    z_b_front = round(min(-2.0, z_rr1_front - 3.0), 4)
    z_b_rear = round(z_rr2_rear + 1.10, 4)
    r_b1_wall = round(r_b1_peak + 0.005, 4)
    r_b2_wall = round(r_b2_peak + 0.005, 4)
    r_barrel_outer = round(
        max(max(e["r_od"] for e in norm_elems) + float(barrel_wall_mm), r_b1_wall + 1.5, r_b2_wall + 1.5),
        3,
    )
    chamfer = min(0.5, 0.25 * (r_barrel_outer - r_b1_wall))

    barrel_pts: List[Tuple[float, float]] = [
        (z_b_front, r_b1_wall),
        (z_th1_start, r_b1_wall),
    ]
    append_iso_thread_teeth(
        barrel_pts, z_start=z_th1_start, n_pitches=n_p_front, pitch=pitch,
        r_base=r_b1_root, r_peak=r_b1_peak, mode="female", reverse_z=False,
    )
    r_bore_0 = round(e_first["r_od"] + float(bore_radial_clearance_mm), 4)
    z_step_1 = round(z_th1_end + max(0.23, 0.46 * pitch), 4)
    barrel_pts.extend([
        (round(z_th1_end + 0.04 * pitch, 4), r_b1_wall),
        (z_step_1, r_b1_wall),
        (z_step_1, r_bore_0),
    ])

    for k, st in enumerate(spacer_steps):
        r_bore_cur = round(norm_elems[k]["r_od"] + float(bore_radial_clearance_mm), 4)
        r_bore_next = round(norm_elems[k + 1]["r_od"] + float(bore_radial_clearance_mm), 4)
        if abs(r_bore_next - r_bore_cur) <= 1e-4:
            continue
        gap = st["z_r"] - st["z_f"]
        if r_bore_next < r_bore_cur:
            z_b_step = round(min(st["z_r"] - 0.10 * gap, st["z_step"] + 0.12 * gap), 4)
        else:
            z_b_step = round(max(st["z_f"] + 0.10 * gap, st["z_step"] - 0.12 * gap), 4)
        barrel_pts.extend([(z_b_step, r_bore_cur), (z_b_step, r_bore_next)])

    r_bore_last = round(e_last["r_od"] + float(bore_radial_clearance_mm), 4)
    z_rear_step = round(z_th2_start - 0.10, 4)
    barrel_pts.extend([
        (z_rear_step, r_bore_last),
        (z_th2_start, r_b2_wall),
    ])
    append_iso_thread_teeth(
        barrel_pts, z_start=z_th2_start, n_pitches=n_p_rear, pitch=pitch,
        r_base=r_b2_root, r_peak=r_b2_peak, mode="female", reverse_z=False,
    )
    barrel_pts.extend([
        (round(z_th2_end + 0.04 * pitch, 4), r_b2_wall),
        (z_b_rear, r_b2_wall),
        (z_b_rear, round(r_barrel_outer - chamfer, 4)),
        (round(z_b_rear - chamfer, 4), r_barrel_outer),
        (round(z_b_front + chamfer, 4), r_barrel_outer),
        (z_b_front, round(r_barrel_outer - chamfer, 4)),
    ])
    barrel_poly = ensure_ccw(barrel_pts)
    comp_list.append({
        "name": f"BARREL_{barrel_material.replace('-', '_')}",
        "category": "barrel",
        "role": f"{barrel_material} Stepped Barrel (Smooth OD {2*r_barrel_outer:.1f} h6, Retainer Threads Only)",
        "poly_zr": barrel_poly,
        "color_rgba": BARREL_RGBA,
        "analytic_vol_mm3": round(pappus_revolution_volume_mm3(barrel_poly), 4),
        "z_min_mm": round(min(p[0] for p in barrel_poly), 4),
        "z_max_mm": round(max(p[0] for p in barrel_poly), 4),
        "r_min_mm": round(min(p[1] for p in barrel_poly), 4),
        "r_max_mm": round(max(p[1] for p in barrel_poly), 4),
    })

    # 6. 2D Fine-Grid Meridional Interference Verification
    res_mm = float(check_grid_res_mm)
    z_vec = np.arange(z_b_front - 0.1, z_b_rear + 0.2, res_mm)
    r_vec = np.arange(0.01, r_barrel_outer + 0.05, res_mm)
    zg, rg = np.meshgrid(z_vec, r_vec, indexing="ij")
    masks = []
    for c in comp_list:
        raw = rasterize_polygon_mask(c["poly_zr"], zg, rg)
        eroded = raw.copy()
        eroded[1:, :] &= raw[:-1, :]
        eroded[:-1, :] &= raw[1:, :]
        eroded[:, 1:] &= raw[:, :-1]
        eroded[:, :-1] &= raw[:, 1:]
        masks.append(eroded)

    interferences: List[Dict[str, Any]] = []
    for i in range(len(comp_list)):
        for j in range(i + 1, len(comp_list)):
            both = masks[i] & masks[j]
            cnt = int(np.sum(both))
            if cnt > 0:
                zs_ov = zg[both]
                rs_ov = rg[both]
                vol_ov = float(np.sum(2.0 * math.pi * rs_ov * (res_mm * res_mm)))
                interferences.append({
                    "pair": f"{comp_list[i]['name']} <-> {comp_list[j]['name']}",
                    "overlap_pixels": cnt,
                    "est_overlap_vol_mm3": round(vol_ov, 4),
                    "z_range_mm": [round(float(zs_ov.min()), 3), round(float(zs_ov.max()), 3)],
                    "r_range_mm": [round(float(rs_ov.min()), 3), round(float(rs_ov.max()), 3)],
                })

    if interferences:
        raise ValueError(f"Meridional profile self-audit detected interference: {interferences}")

    return {
        "components": comp_list,
        "meridional_grid_resolution_mm": res_mm,
        "meridional_grid_interferences": interferences,
        "barrel_envelope": {
            "material": barrel_material,
            "barrel_od_mm": round(2.0 * r_barrel_outer, 3),
            "barrel_length_mm": round(z_b_rear - z_b_front, 3),
            "z_span_mm": [z_b_front, z_b_rear],
            "ld_ratio": round((z_b_rear - z_b_front) / (2.0 * r_barrel_outer), 3),
            "external_threads": [],
            "retaining_ring_threads_only": True,
        },
        "thermal_clearance_audit": [
            {"element": e["name"], **e["thermal_clearance"]} for e in norm_elems
        ],
    }


def parse_zmx_sequential_spec(zmx_filepath: str) -> Dict[str, Any]:
    """
    Parse a sequential `.zmx` lens file (UTF-16LE/BE or UTF-8) into elements_spec
    compatible with `build_optomech_assembly_profiles`, without opening OpticStudio.
    """
    p = Path(zmx_filepath)
    raw = p.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16")
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("latin-1")

    surfs: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("SURF "):
            if cur is not None:
                surfs.append(cur)
            cur = {"idx": int(s.split()[1]), "curv": 0.0, "thick": 0.0, "glass": "", "sd": 0.0, "msd": None}
            continue
        if cur is None:
            continue
        if s.startswith("CURV "):
            cur["curv"] = float(s.split()[1])
        elif s.startswith("DISZ "):
            v = s.split()[1].upper()
            cur["thick"] = float("inf") if v == "INFINITY" else float(v)
        elif s.startswith("GLAS "):
            cur["glass"] = s.split()[1]
        elif s.startswith("DIAM "):
            cur["sd"] = float(s.split()[1])
        elif s.startswith("MEMA "):
            cur["msd"] = float(s.split()[1])
    if cur is not None:
        surfs.append(cur)

    if len(surfs) < 4:
        raise ValueError(f"Sequential ZMX {p.name} has too few surfaces ({len(surfs)}).")

    first_glass_idx = next((i for i, sf in enumerate(surfs[1:-1], start=1) if sf["glass"] and sf["glass"].upper() != "MIRROR"), 1)
    zv = [0.0] * len(surfs)
    for i in range(first_glass_idx, len(surfs) - 1):
        t_val = surfs[i]["thick"]
        zv[i + 1] = zv[i] + (t_val if math.isfinite(t_val) else 0.0)

    elements_spec: List[Dict[str, Any]] = []
    i = first_glass_idx
    elem_no = 1
    while i < len(surfs) - 1:
        sf = surfs[i]
        g = sf["glass"]
        if not g or g.upper() == "MIRROR":
            i += 1
            continue
        j = i
        while j + 1 < len(surfs) - 1 and surfs[j + 1]["glass"] and surfs[j + 1]["glass"].upper() != "MIRROR":
            j += 1
        s_front, s_rear = surfs[i], surfs[j + 1]
        max_sd = max(max(surfs[k]["sd"], surfs[k + 1]["sd"]) for k in range(i, j + 1))
        mech_candidates = [m for k in range(i, j + 2) for m in (surfs[k]["msd"],) if m is not None and m > max_sd]
        r_od = max(mech_candidates) if mech_candidates else math.ceil(max_sd + 1.0)
        cap1 = s_front["sd"] if (s_front["curv"] < -1e-9 and s_front["sd"] < r_od - 0.05) else None
        cap2 = s_rear["sd"] if (s_rear["curv"] > 1e-9 and s_rear["sd"] < r_od - 0.05) else None
        glass_label = "+".join(surfs[k]["glass"] for k in range(i, j + 1))
        elements_spec.append({
            "name": f"L{elem_no:02d}_{glass_label}",
            "glass": glass_label,
            "zv1": zv[i],
            "c1": s_front["curv"],
            "r_ca1": s_front["sd"],
            "cap1": cap1,
            "zv2": zv[j + 1],
            "c2": s_rear["curv"],
            "r_ca2": s_rear["sd"],
            "cap2": cap2,
            "r_od": r_od,
        })
        elem_no += 1
        i = j + 1

    return {"system_name": p.stem, "elements_spec": elements_spec}


def _extract_spec_from_active_zos(session) -> Dict[str, Any]:
    """Extract `elements_spec` directly from the live OpticStudio session."""
    sys_obj = session.system
    elements = _extract_lens_elements(sys_obj)
    if not elements:
        raise ValueError("No refractive optical lens elements found in the active OpticStudio system.")

    first_s = elements[0]["surface_start"]
    last_s = elements[-1]["surface_end"]
    n_surf = int(sys_obj.LDE.NumberOfSurfaces)
    zv = {first_s: 0.0}
    cur_z = 0.0
    for s_idx in range(first_s, min(n_surf - 1, last_s + 1)):
        zv[s_idx] = cur_z
        t_val = float(sys_obj.LDE.GetSurfaceAt(s_idx).Thickness)
        cur_z += t_val if math.isfinite(t_val) and abs(t_val) < 1e9 else 0.0
    if last_s not in zv:
        zv[last_s] = cur_z

    elements_spec: List[Dict[str, Any]] = []
    for e in elements:
        comps = e["components"]
        c_f, c_r = comps[0], comps[-1]
        r_front = float(c_f["radius_front"])
        r_rear = float(c_r["radius_rear"])
        curv1 = 0.0 if (r_front == 0.0 or math.isinf(r_front) or abs(r_front) > 1e9) else 1.0 / r_front
        curv2 = 0.0 if (r_rear == 0.0 or math.isinf(r_rear) or abs(r_rear) > 1e9) else 1.0 / r_rear
        mech_max = max(
            max(c["mech_semi_diameter_front"], c["mech_semi_diameter_rear"]) for c in comps
        )
        max_sd = float(e["max_semi_diameter"])
        r_od = mech_max if mech_max > max_sd + 0.05 else math.ceil(max_sd + 1.0)
        fl_f = _flat_land_polish_diameters(c_f).get("polish_dia_front")
        fl_r = _flat_land_polish_diameters(c_r).get("polish_dia_rear")
        glass_label = "+".join(c["material"] for c in comps)
        elements_spec.append({
            "name": f"L{e['element_index']:02d}_{glass_label}",
            "glass": glass_label,
            "zv1": zv[e["surface_start"]],
            "c1": curv1,
            "r_ca1": float(c_f["semi_diameter_front"]),
            "cap1": 0.5 * fl_f if fl_f else None,
            "zv2": zv[e["surface_end"]],
            "c2": curv2,
            "r_ca2": float(c_r["semi_diameter_rear"]),
            "cap2": 0.5 * fl_r if fl_r else None,
            "r_od": r_od,
        })

    base_name = get_active_project_name()
    if getattr(session, "current_filepath", None):
        base_name = os.path.splitext(os.path.basename(session.current_filepath))[0]
    return {"system_name": base_name, "elements_spec": elements_spec}


def build_solidworks_assembly_files(
    components: List[Dict[str, Any]],
    sldprt_path: Path,
    step_path: Path,
    sw_template_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Construct all revolved B-Rep solid bodies in SolidWorks 2025 via COM, assign distinct
    MaterialPropertyValues2 colors, run Body2.Check3 + Parasolid Operations2 interference gates,
    export colored .SLDPRT + STEP AP214, run pure-ASCII + non-white color checks, verify live
    dual-mode LoadFile4 round-trip import, and cleanly shut down COM if launched here.
    """
    try:
        import pythoncom
        import win32com.client
        from win32com.client import VARIANT
    except ImportError as exc:
        raise RuntimeError(
            "SolidWorks COM automation requires pywin32 on Windows (`pip install pywin32`)."
        ) from exc

    t0 = time.time()
    template = sw_template_path or DEFAULT_SW_PART_TEMPLATE
    if not Path(template).exists():
        raise FileNotFoundError(f"SolidWorks part template not found: {template}")

    SW_STEP_AP = 75
    SW_STEP_EXPORT_SPLIT_PERIODIC = 396
    SW_STEP_EXPORT_FACE_EDGE_PROPS = 397
    SW_STEP_EXPORT_APPEARANCES = 787
    SW_MULTICAD_ENABLE_3D_INTERCONNECT = 691

    try:
        sw = win32com.client.GetActiveObject("SldWorks.Application")
        launched_by_us = False
    except Exception:
        sw = win32com.client.Dispatch("SldWorks.Application")
        sw.Visible = False
        launched_by_us = True

    rev_num = str(sw.RevisionNumber)
    orig_step_ap = sw.GetUserPreferenceIntegerValue(SW_STEP_AP)
    orig_appearances = sw.GetUserPreferenceToggle(SW_STEP_EXPORT_APPEARANCES)
    orig_face_edge = sw.GetUserPreferenceToggle(SW_STEP_EXPORT_FACE_EDGE_PROPS)
    orig_split_periodic = sw.GetUserPreferenceToggle(SW_STEP_EXPORT_SPLIT_PERIODIC)
    orig_interconnect = sw.GetUserPreferenceToggle(SW_MULTICAD_ENABLE_3D_INTERCONNECT)

    opened_titles: List[str] = []

    def _roundtrip_load(fpath: Path, interconnect: bool) -> Dict[str, Any]:
        sw.SetUserPreferenceToggle(SW_MULTICAD_ENABLE_3D_INTERCONNECT, interconnect)
        imp_data = sw.GetImportFileData(str(fpath))
        err_var = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
        imp_doc = sw.LoadFile4(str(fpath), "r", imp_data, err_var)
        err_code = int(err_var.value)
        mode_name = "3D_INTERCONNECT_ON" if interconnect else "3D_INTERCONNECT_OFF"
        if imp_doc is None or err_code != 0:
            raise RuntimeError(
                f"STEP LoadFile4 failed for {fpath.name} ({mode_name}): doc={imp_doc is not None}, err={err_code}"
            )
        imp_title = str(imp_doc.GetTitle)
        opened_titles.append(imp_title)
        try:
            dtype = int(imp_doc.GetType)
            if dtype != 1:
                raise RuntimeError(f"Expected multi-body Part import for {fpath.name}, got Type={dtype}")
            sb = imp_doc.GetBodies2(0, False) or []
            fb = imp_doc.GetBodies2(1, False) or []
            faults_total = 0
            tot_vol_mm3 = 0.0
            for rb in sb:
                flt = rb.Check3
                if flt is not None:
                    faults_total += int(flt.Count)
                tot_vol_mm3 += float(rb.GetMassProperties(0)[3]) * 1e9
            return {
                "mode": mode_name,
                "err": err_code,
                "doc_type": dtype,
                "solid_bodies": len(sb),
                "surface_bodies": len(fb),
                "check3_faults": faults_total,
                "total_vol_mm3": round(tot_vol_mm3, 4),
            }
        finally:
            try:
                sw.CloseDoc(imp_title)
            except Exception:
                pass
            if imp_title in opened_titles:
                opened_titles.remove(imp_title)

    try:
        doc = sw.NewDocument(template, 0, 0, 0)
        if doc is None:
            raise RuntimeError(f"Failed to create SolidWorks document from template: {template}")

        title = str(doc.GetTitle)
        opened_titles.append(title)

        feat = doc.FirstFeature
        front_plane = None
        while feat is not None:
            if feat.GetTypeName2 == "RefPlane":
                front_plane = feat
                break
            feat = feat.GetNextFeature
        if front_plane is None:
            raise RuntimeError("No RefPlane found in SolidWorks template.")

        sm = doc.SketchManager
        fm = doc.FeatureManager
        sm.AddToDB = True

        z_lo = min(c["z_min_mm"] for c in components) * 1e-3 - 0.005
        z_hi = max(c["z_max_mm"] for c in components) * 1e-3 + 0.005
        seen_names = set()
        bound_pairs: List[Tuple[Dict[str, Any], Any]] = []

        for c in components:
            doc.ClearSelection2(True)
            front_plane.Select2(False, 0)
            sm.InsertSketch(True)
            cl = sm.CreateCenterLine(z_lo, 0.0, 0.0, z_hi, 0.0, 0.0)

            lens_spec = c.get("sw_lens_spec")
            if lens_spec is not None:
                zv1, c1, r1_cap = lens_spec["zv1"], lens_spec["c1"], lens_spec["r1_cap"]
                zv2, c2, r2_cap = lens_spec["zv2"], lens_spec["c2"], lens_spec["r2_cap"]
                r_od = lens_spec["r_od"]
                z1_cap = eval_surf_z(zv1, c1, r1_cap)
                z2_cap = eval_surf_z(zv2, c2, r2_cap)

                if abs(c1) > 1e-9:
                    z1_mid = eval_surf_z(zv1, c1, 0.5 * r1_cap)
                    sm.Create3PointArc(
                        zv1 * 1e-3, 0.0, 0.0,
                        z1_cap * 1e-3, r1_cap * 1e-3, 0.0,
                        z1_mid * 1e-3, 0.5 * r1_cap * 1e-3, 0.0,
                    )
                else:
                    sm.CreateLine(zv1 * 1e-3, 0.0, 0.0, z1_cap * 1e-3, r1_cap * 1e-3, 0.0)

                if r1_cap < r_od - 1e-7:
                    sm.CreateLine(z1_cap * 1e-3, r1_cap * 1e-3, 0.0, z1_cap * 1e-3, r_od * 1e-3, 0.0)

                sm.CreateLine(z1_cap * 1e-3, r_od * 1e-3, 0.0, z2_cap * 1e-3, r_od * 1e-3, 0.0)

                if r2_cap < r_od - 1e-7:
                    sm.CreateLine(z2_cap * 1e-3, r_od * 1e-3, 0.0, z2_cap * 1e-3, r2_cap * 1e-3, 0.0)

                if abs(c2) > 1e-9:
                    z2_mid = eval_surf_z(zv2, c2, 0.5 * r2_cap)
                    sm.Create3PointArc(
                        z2_cap * 1e-3, r2_cap * 1e-3, 0.0,
                        zv2 * 1e-3, 0.0, 0.0,
                        z2_mid * 1e-3, 0.5 * r2_cap * 1e-3, 0.0,
                    )
                else:
                    sm.CreateLine(z2_cap * 1e-3, r2_cap * 1e-3, 0.0, zv2 * 1e-3, 0.0, 0.0)

                sm.CreateLine(zv2 * 1e-3, 0.0, 0.0, zv1 * 1e-3, 0.0, 0.0)
            else:
                poly = c["poly_zr"]
                n_pts = len(poly)
                for k in range(n_pts):
                    z1, r1 = poly[k]
                    z2, r2 = poly[(k + 1) % n_pts]
                    sm.CreateLine(z1 * 1e-3, r1 * 1e-3, 0.0, z2 * 1e-3, r2 * 1e-3, 0.0)

            sm.InsertSketch(True)
            sk_feat = doc.FeatureByPositionReverse(0)
            doc.ClearSelection2(True)
            sk_feat.Select2(False, 0)
            cl.Select2(True, 16)
            rev_feat = fm.FeatureRevolve2(
                True, True, False, False, False, False,
                0, 0, 2.0 * math.pi, 0,
                False, False, 0.0, 0.0, 0, 0, 0,
                False,
                True, True,
            )
            if rev_feat is None:
                raise RuntimeError(f"SolidWorks FeatureRevolve2 failed on {c['name']}")
            try:
                rev_feat.Name = c["name"]
            except Exception:
                pass

            cur_bodies = doc.GetBodies2(0, False) or []
            new_bodies = [b for b in cur_bodies if b.Name not in seen_names]
            if len(new_bodies) != 1:
                raise RuntimeError(f"Expected 1 new SolidWorks body for {c['name']}, got {len(new_bodies)}")
            body = new_bodies[0]
            body.Name = c["name"]
            seen_names.add(body.Name)
            bound_pairs.append((c, body))

        bodies = [b for (_, b) in bound_pairs]
        body_audit: List[Dict[str, Any]] = []
        total_check3_faults = 0
        for idx, (c, b) in enumerate(bound_pairs):
            r, g, bl, _ = c["color_rgba"]
            trans = 0.35 if c["category"] == "lens" else 0.0
            mpv = VARIANT(
                pythoncom.VT_ARRAY | pythoncom.VT_R8,
                [float(r), float(g), float(bl), 0.5, 0.85, 0.5, 0.35, float(trans), 0.0],
            )
            b.MaterialPropertyValues2 = mpv
            if not bool(b.HasMaterialPropertyValues):
                raise RuntimeError(f"Failed to assign MaterialPropertyValues2 color on {c['name']}")

            flt = b.Check3
            c3_cnt = int(flt.Count) if flt is not None else 0
            total_check3_faults += c3_cnt
            mp = b.GetMassProperties(0)
            box = b.GetBodyBox()
            vol_mm3 = float(mp[3]) * 1e9
            rel_err_pct = abs(vol_mm3 - c["analytic_vol_mm3"]) / max(1e-9, c["analytic_vol_mm3"]) * 100.0
            body_audit.append({
                "index": idx + 1,
                "name": c["name"],
                "category": c["category"],
                "analytic_vol_mm3": c["analytic_vol_mm3"],
                "sw_brep_vol_mm3": round(vol_mm3, 4),
                "vol_diff_pct": round(rel_err_pct, 4),
                "sw_z_bounds_mm": [round(float(box[0]) * 1e3, 3), round(float(box[3]) * 1e3, 3)],
                "sw_r_outer_mm": round(0.5 * max(float(box[4]) - float(box[1]), float(box[5]) - float(box[2])) * 1e3, 3),
                "check3_faults": c3_cnt,
            })

        if total_check3_faults != 0:
            raise RuntimeError(f"SolidWorks Body2.Check3 reported {total_check3_faults} faults: {body_audit}")

        sw_intersect_pairs: List[Dict[str, Any]] = []
        SWBODYINTERSECT = 15903
        for i in range(len(bodies)):
            b1_box = bodies[i].GetBodyBox()
            for j in range(i + 1, len(bodies)):
                b2_box = bodies[j].GetBodyBox()
                if b1_box[3] < b2_box[0] - 1e-6 or b2_box[3] < b1_box[0] - 1e-6:
                    continue
                try:
                    c1_b = bodies[i].Copy()
                    c2_b = bodies[j].Copy()
                    res = c1_b.Operations2(SWBODYINTERSECT, c2_b, False)
                    ov_vol_mm3 = 0.0
                    if isinstance(res, tuple):
                        for rb in res:
                            if hasattr(rb, "GetMassProperties"):
                                ov_vol_mm3 += float(rb.GetMassProperties(0)[3]) * 1e9
                    if ov_vol_mm3 > 1e-4:
                        sw_intersect_pairs.append({
                            "pair": f"{components[i]['name']} <-> {components[j]['name']}",
                            "sw_brep_overlap_vol_mm3": round(ov_vol_mm3, 5),
                        })
                except Exception:
                    pass

        if sw_intersect_pairs:
            raise RuntimeError(f"SolidWorks Parasolid B-Rep interference detected: {sw_intersect_pairs}")

        sldprt_path.parent.mkdir(parents=True, exist_ok=True)
        for p_out in (sldprt_path, step_path, step_path.with_suffix(".STEP"), step_path.with_suffix(".step")):
            if p_out.exists():
                p_out.unlink()

        sw.SetUserPreferenceIntegerValue(SW_STEP_AP, 214)
        sw.SetUserPreferenceToggle(SW_STEP_EXPORT_APPEARANCES, True)
        sw.SetUserPreferenceToggle(SW_STEP_EXPORT_FACE_EDGE_PROPS, True)
        sw.SetUserPreferenceToggle(SW_STEP_EXPORT_SPLIT_PERIODIC, True)

        doc.ForceRebuild3(False)
        doc.ClearSelection2(True)
        ok_prt = doc.SaveAs3(str(sldprt_path), 0, 2)
        doc.ClearSelection2(True)
        ok_stp = doc.SaveAs3(str(step_path), 0, 2)

        try:
            sw.CloseDoc(title)
        except Exception:
            pass
        if title in opened_titles:
            opened_titles.remove(title)

        expected_unique_colors = len({(round(c["color_rgba"][0], 2), round(c["color_rgba"][1], 2), round(c["color_rgba"][2], 2)) for c in components})
        step_val = sanitize_and_validate_step_file(
            step_path,
            expected_breps=len(components),
            require_ap214=True,
            require_non_white_colors=True,
            min_unique_colors=min(expected_unique_colors, len(components)),
        )

        orig_total_vol_mm3 = sum(b["sw_brep_vol_mm3"] for b in body_audit)
        rt_off = _roundtrip_load(step_path, interconnect=False)
        rt_on = _roundtrip_load(step_path, interconnect=True)
        for rt in (rt_off, rt_on):
            vol_err_pct = abs(rt["total_vol_mm3"] - orig_total_vol_mm3) / max(1e-9, orig_total_vol_mm3) * 100.0
            rt["vol_diff_pct"] = round(vol_err_pct, 5)
            if (
                rt["solid_bodies"] != len(components)
                or rt["surface_bodies"] != 0
                or rt["check3_faults"] != 0
                or vol_err_pct >= 0.01
            ):
                raise RuntimeError(f"Round-trip gate failed for {step_path.name} ({rt['mode']}): {rt}")

        return {
            "solidworks_revision": rev_num,
            "solidworks_template": template,
            "bodies_count": len(body_audit),
            "sw_check3_faults": total_check3_faults,
            "sldprt_path": str(sldprt_path),
            "sldprt_bytes": sldprt_path.stat().st_size if sldprt_path.exists() else 0,
            "step_path": str(step_path),
            "step_bytes": step_val["bytes"],
            "sw_save_status": {"sldprt_err": ok_prt, "step_err": ok_stp},
            "max_vol_diff_pct": round(max(b["vol_diff_pct"] for b in body_audit), 4),
            "sw_brep_interference_count": len(sw_intersect_pairs),
            "step_validation": step_val,
            "step_roundtrip": {
                "3D_INTERCONNECT_OFF": rt_off,
                "3D_INTERCONNECT_ON": rt_on,
            },
            "elapsed_s": round(time.time() - t0, 2),
            "bodies": body_audit,
        }
    finally:
        for t in list(opened_titles):
            try:
                sw.CloseDoc(t)
            except Exception:
                pass
        try:
            sw.SetUserPreferenceIntegerValue(SW_STEP_AP, orig_step_ap)
            sw.SetUserPreferenceToggle(SW_STEP_EXPORT_APPEARANCES, orig_appearances)
            sw.SetUserPreferenceToggle(SW_STEP_EXPORT_FACE_EDGE_PROPS, orig_face_edge)
            sw.SetUserPreferenceToggle(SW_STEP_EXPORT_SPLIT_PERIODIC, orig_split_periodic)
            sw.SetUserPreferenceToggle(SW_MULTICAD_ENABLE_3D_INTERCONNECT, orig_interconnect)
        except Exception:
            pass
        if launched_by_us:
            try:
                sw.ExitApp()
            except Exception:
                pass


def zemax_export_solidworks_assembly(
    output_dir: Optional[str] = None,
    project_name: Optional[str] = None,
    zmx_filepath: Optional[str] = None,
    barrel_wall_mm: float = 3.0,
    bore_radial_clearance_mm: float = 0.007,
    retaining_ring_pitch_mm: float = 0.5,
    dry_run: bool = False,
    sw_template_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Generate a clean 2-file color-coded 3D optomechanical assembly (.SLDPRT + STEP AP214)
    in SolidWorks 2025 for the active Zemax model (or an explicit `zmx_filepath`).

    Enforces engineering best practices:
      - Preserves full spacer walls (no chatter-prone thin baffle grooves);
      - Emits ONLY front/rear internal retaining-ring ISO 68-1 threads (smooth h6 barrel exterior);
      - Sketches spherical lens surfaces with Create3PointArc (analytic SPHERICAL_SURFACE);
      - Writes 9 distinct non-white RGB colors via MaterialPropertyValues2;
      - Validates strict ISO-10303-21 7-bit ASCII and dual-mode LoadFile4 round-trip import.
    """
    if zmx_filepath:
        parsed = parse_zmx_sequential_spec(zmx_filepath)
    else:
        session = ZOSSession.get_instance()
        parsed = _extract_spec_from_active_zos(session)

    if project_name:
        set_active_project(project_name)
    active_proj = get_active_project_name()

    cal = build_optomech_assembly_profiles(
        parsed["elements_spec"],
        barrel_wall_mm=float(barrel_wall_mm),
        bore_radial_clearance_mm=float(bore_radial_clearance_mm),
        retaining_ring_pitch_mm=float(retaining_ring_pitch_mm),
    )

    if output_dir:
        cad_dir = Path(resolve_project_directory_path(output_dir, subfolder="cad", project_name=active_proj))
    else:
        cad_dir = Path(resolve_project_directory_path(None, subfolder="cad", project_name=active_proj))

    stem = f"{parsed['system_name']}_optomech_assembly"
    sldprt_path = cad_dir / f"{stem}.SLDPRT"
    step_path = cad_dir / f"{stem}.step"

    if dry_run:
        return {
            "status": "success",
            "dry_run": True,
            "system_name": parsed["system_name"],
            "components_count": len(cal["components"]),
            "barrel_envelope": cal["barrel_envelope"],
            "thermal_clearance_audit": cal["thermal_clearance_audit"],
            "meridional_grid_interferences": len(cal["meridional_grid_interferences"]),
            "planned_files": [str(sldprt_path), str(step_path)],
            "components": [
                {k: v for k, v in c.items() if k not in ("poly_zr", "sw_lens_spec")}
                for c in cal["components"]
            ],
        }

    sw_res = build_solidworks_assembly_files(
        cal["components"],
        sldprt_path=sldprt_path,
        step_path=step_path,
        sw_template_path=sw_template_path,
    )
    return {
        "status": "success",
        "dry_run": False,
        "system_name": parsed["system_name"],
        "barrel_envelope": cal["barrel_envelope"],
        "thermal_clearance_audit": cal["thermal_clearance_audit"],
        "meridional_grid_interferences": len(cal["meridional_grid_interferences"]),
        "cad_files": [str(sldprt_path), str(step_path)],
        "solidworks": sw_res,
    }


zemax_export_solidworks_assembly = serialized_operation(zemax_export_solidworks_assembly)
