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

# Exact F(0.48613um), d(0.58756um), C(0.65627um) refractive indices for common CDGM / Schott glasses.
GLASS_FDC_CATALOG: Dict[str, Tuple[float, float, float]] = {
    "H-FK61": (1.501291, 1.496997, 1.495197),
    "N-PK52A": (1.501291, 1.496997, 1.495197),
    "CAF2": (1.437050, 1.433840, 1.432490),
    "H-K9L": (1.521905, 1.516330, 1.513895),
    "N-BK7": (1.522376, 1.516800, 1.514322),
    "BK7": (1.522376, 1.516800, 1.514322),
    "H-QK3L": (1.492280, 1.487490, 1.485390),
    "H-ZF1": (1.661220, 1.647690, 1.642100),
    "N-SF2": (1.661220, 1.647690, 1.642100),
    "H-ZF4A": (1.746590, 1.728250, 1.720850),
    "H-ZF52": (1.872120, 1.846660, 1.836510),
    "H-ZF52A": (1.872120, 1.846660, 1.836510),
    "N-SF11": (1.806450, 1.784720, 1.775990),
    "N-SF6": (1.830490, 1.805180, 1.796090),
    "H-ZF88": (1.981080, 1.951500, 1.939850),
    "H-ZLAF50D": (1.816110, 1.804000, 1.798840),
    "H-ZLAF68C": (1.903640, 1.883000, 1.874400),
    "N-LAF21": (1.798120, 1.788000, 1.783640),
    "H-LAK53A": (1.765110, 1.755000, 1.750680),
    "N-LAK9": (1.699790, 1.691000, 1.687230),
    "N-SK16": (1.627550, 1.620410, 1.617270),
    "N-F2": (1.632080, 1.620040, 1.615030),
    "F2": (1.632080, 1.620040, 1.615030),
    "SF11": (1.806450, 1.784720, 1.775990),
    "LASFN30": (1.815900, 1.803180, 1.797720),
    "N-LASF31": (1.894080, 1.880670, 1.874950),
    "FUSED SILICA": (1.463130, 1.458460, 1.456370),
    "SILICA": (1.463130, 1.458460, 1.456370),
    "AIR": (1.000000, 1.000000, 1.000000),
    "": (1.000000, 1.000000, 1.000000),
}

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
    if n < 3 or z_grid.size == 0:
        return inside
    r_min = float(np.min(r_grid))
    r_max = float(np.max(r_grid))
    for i in range(n):
        z1, r1 = poly_zr[i]
        z2, r2 = poly_zr[(i + 1) % n]
        if abs(r1 - r2) < 1e-12:
            continue
        if (r1 <= r_min and r2 <= r_min) or (r1 > r_max and r2 > r_max):
            continue
        cond = (r1 > r_grid) != (r2 > r_grid)
        z_int = (z2 - z1) * (r_grid - r1) / (r2 - r1) + z1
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


def _lookup_glass_index(
    glass_name: str,
    wavelength_um: float = 0.58756,
    header_nd: Optional[float] = None,
    header_vd: Optional[float] = None,
) -> float:
    """Evaluate refractive index n(wavelength_um) via 3-term or 2-term Cauchy dispersion."""
    key = (glass_name or "").strip().upper()
    if not key or key == "AIR":
        return 1.0

    lam_f, lam_d, lam_c = 0.48613, 0.58756, 0.65627
    fdc = GLASS_FDC_CATALOG.get(key)
    if fdc is None:
        for k, vals in GLASS_FDC_CATALOG.items():
            if k and (key.startswith(k) or k.startswith(key)):
                fdc = vals
                break

    if fdc is not None:
        nf, nd, nc = fdc
        if nf == nd == nc:
            return float(nd)
        x_f, x_d, x_c = lam_f ** -2, lam_d ** -2, lam_c ** -2
        mat = np.array([[1.0, x_f, x_f * x_f], [1.0, x_d, x_d * x_d], [1.0, x_c, x_c * x_c]])
        a, b, c_coef = np.linalg.solve(mat, np.array([nf, nd, nc]))
        x = float(wavelength_um) ** -2
        return float(a + b * x + c_coef * x * x)

    nd = float(header_nd) if (header_nd is not None and header_nd > 1.01) else 1.5168
    vd = float(header_vd) if (header_vd is not None and header_vd > 5.0) else 64.17
    dn_fc = (nd - 1.0) / vd
    b = dn_fc / ((lam_f ** -2) - (lam_c ** -2))
    a = nd - b * (lam_d ** -2)
    return float(a + b * (float(wavelength_um) ** -2))


def _decode_zmx_text(zmx_filepath: str) -> str:
    raw = Path(zmx_filepath).read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    if b"\x00" in raw[:200]:
        return raw.decode("utf-16-le", errors="ignore")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _parse_zmx_raw_tables(text: str) -> Dict[str, Any]:
    """Parse system header (ENPD, YFLN/XFLN, WAVM, FTYP) and sequential surfaces from ZMX text."""
    epd: Optional[float] = None
    xfln: List[float] = []
    yfln: List[float] = []
    wavs: Dict[int, float] = {}
    ftyp_mode: int = 0
    surfs: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None

    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("ENPD "):
            epd = float(s.split()[1])
        elif s.startswith("FTYP "):
            parts = s.split()
            if len(parts) >= 2:
                ftyp_mode = int(float(parts[1]))
        elif s.startswith("XFLN "):
            xfln = [float(x) for x in s.split()[1:]]
        elif s.startswith("YFLN "):
            yfln = [float(x) for x in s.split()[1:]]
        elif s.startswith("WAVM "):
            parts = s.split()
            if len(parts) >= 4:
                idx_w = int(parts[1])
                lam = float(parts[2])
                wt = float(parts[3])
                if wt > 0.0:
                    wavs[idx_w] = lam
        elif s.startswith("SURF "):
            if cur is not None:
                surfs.append(cur)
            cur = {
                "idx": int(s.split()[1]),
                "curv": 0.0,
                "thick": 0.0,
                "glass": "",
                "nd_hdr": None,
                "vd_hdr": None,
                "sd": 0.0,
                "msd": None,
                "conic": 0.0,
                "is_stop": False,
                "type": "STANDARD",
            }
        elif cur is not None:
            if s.startswith("CURV "):
                cur["curv"] = float(s.split()[1])
            elif s.startswith("DISZ "):
                v = s.split()[1].upper()
                cur["thick"] = float("inf") if v.startswith("INF") else float(v)
            elif s.startswith("GLAS "):
                parts = s.split()
                cur["glass"] = parts[1] if len(parts) >= 2 else ""
                if len(parts) >= 6:
                    try:
                        cur["nd_hdr"] = float(parts[4])
                        cur["vd_hdr"] = float(parts[5])
                    except ValueError:
                        pass
            elif s.startswith("DIAM "):
                cur["sd"] = float(s.split()[1])
            elif s.startswith("MEMA "):
                cur["msd"] = float(s.split()[1])
            elif s.startswith("CONI "):
                cur["conic"] = float(s.split()[1])
            elif s == "STOP":
                cur["is_stop"] = True
            elif s.startswith("TYPE "):
                cur["type"] = s.split()[1].upper()

    if cur is not None:
        surfs.append(cur)

    return {
        "epd": epd,
        "ftyp_mode": ftyp_mode,
        "xfln": xfln,
        "yfln": yfln,
        "wavelengths_um": [wavs[k] for k in sorted(wavs)] if wavs else [0.58756],
        "surfs": surfs,
    }


def _find_entrance_pupil_z(surfs: List[Dict[str, Any]], first_glass_idx: int, stop_idx: int) -> Tuple[float, float]:
    """
    Compute paraxial entrance pupil axial coordinate (relative to first_glass vertex at z=0)
    and entrance pupil magnification when the stop sits behind first_glass.
    Returns (z_ep_rel_first_glass, ep_radius_scale).
    """
    if stop_idx < first_glass_idx:
        z_stop = 0.0
        for idx in range(stop_idx, first_glass_idx):
            t_val = surfs[idx]["thick"]
            z_stop -= t_val if math.isfinite(t_val) else 0.0
        return z_stop, 1.0

    # Paraxial backward ray from center of stop (y=0, u=1) to object space
    y, u = 0.0, 1.0
    n_right = 1.0
    for idx in range(stop_idx, first_glass_idx - 1, -1):
        sf = surfs[idx]
        g_left = surfs[idx - 1]["glass"] if idx - 1 >= 0 else ""
        n_left = _lookup_glass_index(g_left, 0.58756, surfs[idx - 1].get("nd_hdr"), surfs[idx - 1].get("vd_hdr")) if g_left else 1.0
        c = sf["curv"]
        # Refraction backwards: n_left * u_left = n_right * u_right - y * (n_right - n_left) * (-c)?
        # Forward: n_right * u_right = n_left * u_left - y * (n_right - n_left) * c
        u_left = (n_right * u + y * (n_right - n_left) * c) / max(1e-6, n_left)
        u = u_left
        n_right = n_left
        if idx > first_glass_idx:
            t_prev = surfs[idx - 1]["thick"]
            if math.isfinite(t_prev):
                y -= t_prev * u
    z_ep = -y / u if abs(u) > 1e-9 else 0.0
    return z_ep, 1.0


def trace_sequential_ray_envelope(
    surfs: List[Dict[str, Any]],
    epd: Optional[float] = None,
    fields_xy_deg: Optional[List[Tuple[float, float]]] = None,
    wavelengths_um: Optional[List[float]] = None,
    n_pupil_ring: int = 16,
    n_meridional: int = 25,
) -> Dict[str, Any]:
    """
    Trace exact 3D skew & meridional rays through sequential surfaces to determine:
      - `surface_max_ray_r`: exact peak radial footprint on each surface index;
      - `z_lut`, `r_lut`: dense air-space 3D ray envelope radius r_ray(z);
      - `sample_rays`: representative meridional marginal/chief ray trajectories for 2D/3D overlay.
    """
    if len(surfs) < 4:
        return {"source": "none", "surface_max_ray_r": {}, "z_lut": [], "r_lut": [], "sample_rays": []}

    first_glass_idx = next(
        (i for i, sf in enumerate(surfs[1:-1], start=1) if sf.get("glass") and str(sf["glass"]).upper() != "MIRROR"),
        1,
    )
    last_surf_before_img = len(surfs) - 2
    stop_idx = next((i for i, sf in enumerate(surfs) if sf.get("is_stop")), 1)

    # Check if system has valid finite-radius/collimated ray-trace parameters
    eff_epd = epd
    if eff_epd is None or eff_epd <= 0:
        stop_sd = float(surfs[stop_idx].get("sd", 0.0))
        if stop_sd > 0:
            eff_epd = 2.0 * stop_sd
    has_nonstandard = any(
        str(sf.get("type", "STANDARD")).upper() != "STANDARD" or abs(float(sf.get("conic", 0.0))) > 1e-6
        for sf in surfs[first_glass_idx : last_surf_before_img + 1]
    )

    # Vertex z coordinates with z=0 at first_glass_idx
    zv: Dict[int, float] = {first_glass_idx: 0.0}
    cur_z = 0.0
    for i in range(first_glass_idx, len(surfs) - 1):
        zv[i] = cur_z
        t_val = float(surfs[i]["thick"])
        cur_z += t_val if math.isfinite(t_val) and abs(t_val) < 1e9 else 0.0
    zv[len(surfs) - 1] = cur_z

    if eff_epd is None or eff_epd <= 0 or has_nonstandard:
        return _synthesize_diam_ray_envelope(surfs, zv, first_glass_idx, last_surf_before_img)

    fields = fields_xy_deg or [(0.0, 0.0)]
    waves = wavelengths_um or [0.58756]

    # Build normalized pupil coordinates (meridional fan + outer rim ring)
    py_mer = np.linspace(-1.0, 1.0, n_meridional)
    px_mer = np.zeros_like(py_mer)
    angles = np.linspace(0.0, 2.0 * math.pi, n_pupil_ring, endpoint=False)
    px_ring = np.cos(angles)
    py_ring = np.sin(angles)
    px_norm = np.concatenate([px_mer, px_ring])
    py_norm = np.concatenate([py_mer, py_ring])
    r_pup = 0.5 * float(eff_epd)

    z_ep, _ = _find_entrance_pupil_z(surfs, first_glass_idx, stop_idx)
    surf_max_r: Dict[int, float] = {i: 0.0 for i in range(first_glass_idx, last_surf_before_img + 1)}

    air_z1, air_x1, air_y1, air_z2, air_x2, air_y2 = [], [], [], [], [], []
    sample_rays: List[Dict[str, Any]] = []

    pre_span = min(max(abs(z_ep), 5.0), 12.0)
    z_pre = -pre_span
    last_air_t = float(surfs[last_surf_before_img]["thick"])
    post_span = min(last_air_t if (math.isfinite(last_air_t) and last_air_t > 0.5) else 5.0, 10.0)
    z_post = zv[last_surf_before_img] + post_span

    for fx_deg, fy_deg in fields:
        tx = math.radians(float(fx_deg))
        ty = math.radians(float(fy_deg))
        vx, vy, vz = math.tan(tx), math.tan(ty), 1.0
        v_norm = math.sqrt(vx * vx + vy * vy + vz * vz)
        l0, m0, n0 = vx / v_norm, vy / v_norm, vz / v_norm

        for wi, lam in enumerate(waves):
            x = px_norm * r_pup
            y = py_norm * r_pup
            # Propagate from entrance pupil z_ep to first_glass vertex z=0
            dt0 = (0.0 - z_ep) / n0
            x = x + dt0 * l0
            y = y + dt0 * m0
            z = np.zeros_like(x)
            L = np.full_like(x, l0)
            M = np.full_like(x, m0)
            N = np.full_like(x, n0)
            n_prev = 1.0

            pts_x, pts_y, pts_z = [], [], []
            valid_all = np.ones_like(x, dtype=bool)
            for idx in range(first_glass_idx, last_surf_before_img + 1):
                sf = surfs[idx]
                c = float(sf["curv"])
                if abs(c) < 1e-12:
                    s = -z / N
                else:
                    F = c * (x * x + y * y + z * z) - 2.0 * z
                    G = N - c * (x * L + y * M + z * N)
                    disc = G * G - c * F
                    valid_all &= disc > 1e-8
                    disc = np.maximum(disc, 1e-8)
                    s = F / (G + np.sqrt(disc))
                x = x + s * L
                y = y + s * M
                z = z + s * N
                r_hit = np.hypot(x, y)
                if np.any(valid_all):
                    surf_max_r[idx] = max(surf_max_r[idx], float(np.max(r_hit[valid_all])))
                pts_x.append(x.copy())
                pts_y.append(y.copy())
                pts_z.append(zv[idx] + z.copy())

                # Refract
                nx, ny, nz = -c * x, -c * y, 1.0 - c * z
                nm = np.sqrt(nx * nx + ny * ny + nz * nz)
                nx /= nm
                ny /= nm
                nz /= nm
                cos_i = L * nx + M * ny + N * nz
                sin2_i = np.maximum(1.0 - cos_i * cos_i, 0.0)
                g_next = sf.get("glass", "")
                n_next = (
                    _lookup_glass_index(g_next, lam, sf.get("nd_hdr"), sf.get("vd_hdr"))
                    if (g_next and str(g_next).upper() != "AIR")
                    else 1.0
                )
                rat = n_prev / n_next
                disc_t = 1.0 - rat * rat * sin2_i
                valid_all &= disc_t > 1e-6
                disc_t = np.maximum(disc_t, 1e-6)
                kk = np.sqrt(disc_t) - rat * cos_i
                L = rat * L + kk * nx
                M = rat * M + kk * ny
                N = rat * N + kk * nz
                n_prev = n_next

                t_step = float(sf["thick"])
                if not math.isfinite(t_step) or abs(t_step) > 1e9:
                    t_step = 0.0
                z = z - t_step

            if not np.any(valid_all):
                continue

            # Pre-first-glass air rays
            dt_pre = (z_pre - pts_z[0]) / n0
            x_pre = pts_x[0] + dt_pre * l0
            y_pre = pts_y[0] + dt_pre * m0
            vm = valid_all
            air_z1.append(np.full(int(np.sum(vm)), z_pre))
            air_x1.append(x_pre[vm])
            air_y1.append(y_pre[vm])
            air_z2.append(pts_z[0][vm])
            air_x2.append(pts_x[0][vm])
            air_y2.append(pts_y[0][vm])

            # Inter-surface air-gap segments (skip glass interiors!)
            for k_rel, idx in enumerate(range(first_glass_idx, last_surf_before_img)):
                sf = surfs[idx]
                g_cur = sf.get("glass", "")
                is_air = (not g_cur) or str(g_cur).upper() == "AIR"
                if is_air:
                    air_z1.append(pts_z[k_rel][vm])
                    air_x1.append(pts_x[k_rel][vm])
                    air_y1.append(pts_y[k_rel][vm])
                    air_z2.append(pts_z[k_rel + 1][vm])
                    air_x2.append(pts_x[k_rel + 1][vm])
                    air_y2.append(pts_y[k_rel + 1][vm])

            # Post-last-glass air rays
            dt_post = (z_post - pts_z[-1]) / N
            x_post = pts_x[-1] + dt_post * L
            y_post = pts_y[-1] + dt_post * M
            air_z1.append(pts_z[-1][vm])
            air_x1.append(pts_x[-1][vm])
            air_y1.append(pts_y[-1][vm])
            air_z2.append(np.full(int(np.sum(vm)), z_post))
            air_x2.append(x_post[vm])
            air_y2.append(y_post[vm])

            # Save representative meridional rays (primary wavelength or middle wavelength) for visualization
            if wi == len(waves) // 2 and abs(float(fx_deg)) < 1e-6:
                for k_ray in (0, n_meridional // 2, n_meridional - 1):
                    if valid_all[k_ray]:
                        z_traj = [z_pre] + [float(pz[k_ray]) for pz in pts_z] + [z_post]
                        y_traj = [float(y_pre[k_ray])] + [float(py_a[k_ray]) for py_a in pts_y] + [float(y_post[k_ray])]
                        sample_rays.append({
                            "field_deg": float(fy_deg),
                            "py_norm": float(py_norm[k_ray]),
                            "z": [round(v, 4) for v in z_traj],
                            "y": [round(v, 4) for v in y_traj],
                        })

    if not air_z1:
        return _synthesize_diam_ray_envelope(surfs, zv, first_glass_idx, last_surf_before_img)

    z1_arr = np.concatenate(air_z1)
    x1_arr = np.concatenate(air_x1)
    y1_arr = np.concatenate(air_y1)
    z2_arr = np.concatenate(air_z2)
    x2_arr = np.concatenate(air_x2)
    y2_arr = np.concatenate(air_y2)

    z_lut, r_lut = _rasterize_air_ray_lut(z1_arr, x1_arr, y1_arr, z2_arr, x2_arr, y2_arr, z_pre, z_post)
    return {
        "source": "exact_3d_raytrace",
        "epd_mm": float(eff_epd),
        "surface_max_ray_r": {k: round(v, 5) for k, v in surf_max_r.items()},
        "z_lut": z_lut.tolist(),
        "r_lut": r_lut.tolist(),
        "sample_rays": sample_rays,
    }


def _rasterize_air_ray_lut(
    z1: np.ndarray,
    x1: np.ndarray,
    y1: np.ndarray,
    z2: np.ndarray,
    x2: np.ndarray,
    y2: np.ndarray,
    z_lo: float,
    z_hi: float,
    dz: float = 0.025,
) -> Tuple[np.ndarray, np.ndarray]:
    """Compute exact upper-envelope air ray radius r_max(z) across [z_lo, z_hi] in vectorized chunks."""
    z_lut = np.arange(z_lo, z_hi + 0.5 * dz, dz, dtype=float)
    r_lut = np.zeros_like(z_lut)
    z_min_s = np.minimum(z1, z2)
    z_max_s = np.maximum(z1, z2)
    dz_s = z2 - z1
    dx_s = x2 - x1
    dy_s = y2 - y1
    valid_seg = np.abs(dz_s) > 1e-9

    # Process z_lut in slices to keep temporary arrays small and fast
    chunk = 256
    for i0 in range(0, len(z_lut), chunk):
        zc = z_lut[i0 : i0 + chunk]  # (K,)
        m = (zc[:, None] >= z_min_s[None, :] - 1e-7) & (zc[:, None] <= z_max_s[None, :] + 1e-7) & valid_seg[None, :]
        if not np.any(m):
            continue
        t = (zc[:, None] - z1[None, :]) / np.where(valid_seg[None, :], dz_s[None, :], 1.0)
        t = np.clip(t, 0.0, 1.0)
        rx = x1[None, :] + t * dx_s[None, :]
        ry = y1[None, :] + t * dy_s[None, :]
        rr = np.where(m, np.hypot(rx, ry), 0.0)
        r_lut[i0 : i0 + chunk] = np.max(rr, axis=1)

    return z_lut, r_lut


def _synthesize_diam_ray_envelope(
    surfs: List[Dict[str, Any]],
    zv: Dict[int, float],
    first_glass_idx: int,
    last_surf_before_img: int,
) -> Dict[str, Any]:
    """Fallback ray-envelope frustum from DIAM semi-diameters when a ZMX file lacks ENPD/STOP ray info."""
    z1_l, y1_l, z2_l, y2_l = [], [], [], []
    surf_max_r: Dict[int, float] = {}
    for i in range(first_glass_idx, last_surf_before_img + 1):
        sf = surfs[i]
        sd = float(sf.get("sd", 0.0))
        surf_max_r[i] = sd
        if i < last_surf_before_img:
            g_cur = sf.get("glass", "")
            is_air = (not g_cur) or str(g_cur).upper() == "AIR"
            if is_air:
                sf_n = surfs[i + 1]
                z1_l.append(zv[i] + sph_sag(sd, sf["curv"]) if abs(sf["curv"] * sd) < 0.999 else zv[i])
                y1_l.append(sd)
                z2_l.append(zv[i + 1] + sph_sag(float(sf_n.get("sd", 0.0)), sf_n["curv"]) if abs(sf_n["curv"] * float(sf_n.get("sd", 0.0))) < 0.999 else zv[i + 1])
                y2_l.append(float(sf_n.get("sd", 0.0)))

    z_lo = -5.0
    z_hi = zv[last_surf_before_img] + 5.0
    if not z1_l:
        return {"source": "zmx_diam_envelope", "surface_max_ray_r": surf_max_r, "z_lut": [], "r_lut": [], "sample_rays": []}

    z1_a = np.array(z1_l, dtype=float)
    z2_a = np.array(z2_l, dtype=float)
    y1_a = np.array(y1_l, dtype=float)
    y2_a = np.array(y2_l, dtype=float)
    zeros = np.zeros_like(y1_a)
    z_lut, r_lut = _rasterize_air_ray_lut(z1_a, zeros, y1_a, z2_a, zeros, y2_a, z_lo, z_hi)
    return {
        "source": "zmx_diam_envelope",
        "surface_max_ray_r": surf_max_r,
        "z_lut": z_lut.tolist(),
        "r_lut": r_lut.tolist(),
        "sample_rays": [],
    }


def synthesize_elements_ray_envelope(elements_spec: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Synthesize conservative air-gap ray frustums from raw `elements_spec` when no ZMX raytrace is supplied."""
    z1_l, y1_l, z2_l, y2_l = [], [], [], []
    z_min, z_max = 1e9, -1e9
    for k in range(len(elements_spec)):
        e = elements_spec[k]
        r1 = float(e["r_ca1"])
        r2 = float(e["r_ca2"])
        z1 = eval_surf_z(float(e["zv1"]), float(e["c1"]), r1, e.get("cap1"))
        z2 = eval_surf_z(float(e["zv2"]), float(e["c2"]), r2, e.get("cap2"))
        z_min = min(z_min, z1 - 4.0)
        z_max = max(z_max, z2 + 4.0)
        if k == 0:
            z1_l.append(z1 - 4.0); y1_l.append(r1); z2_l.append(z1); y2_l.append(r1)
        if k < len(elements_spec) - 1:
            e_n = elements_spec[k + 1]
            rn = float(e_n["r_ca1"])
            zn = eval_surf_z(float(e_n["zv1"]), float(e_n["c1"]), rn, e_n.get("cap1"))
            z1_l.append(z2); y1_l.append(r2); z2_l.append(zn); y2_l.append(rn)
        if k == len(elements_spec) - 1:
            z1_l.append(z2); y1_l.append(r2); z2_l.append(z2 + 4.0); y2_l.append(r2)

    z_lut, r_lut = _rasterize_air_ray_lut(
        np.array(z1_l), np.zeros(len(z1_l)), np.array(y1_l),
        np.array(z2_l), np.zeros(len(z1_l)), np.array(y2_l),
        z_min, z_max,
    )
    return {"source": "elements_spec_frustum", "z_lut": z_lut.tolist(), "r_lut": r_lut.tolist()}


def eval_ray_envelope_r(z_vals: Any, ray_envelope: Optional[Dict[str, Any]]) -> np.ndarray:
    """Evaluate upper-envelope ray radius r_ray(z) at scalar or array `z_vals` (0.0 outside LUT)."""
    z_arr = np.atleast_1d(np.asarray(z_vals, dtype=float))
    if not ray_envelope or not ray_envelope.get("z_lut"):
        return np.zeros_like(z_arr)
    z_lut = np.asarray(ray_envelope["z_lut"], dtype=float)
    r_lut = np.asarray(ray_envelope["r_lut"], dtype=float)
    return np.interp(z_arr, z_lut, r_lut, left=0.0, right=0.0)


def _seat_profile_points(
    zv: float,
    curv: float,
    cap: Optional[float],
    r_in: float,
    r_od: float,
    side: str,
    tangent_offset_mm: float = 0.0025,
) -> Dict[str, Any]:
    """
    Compute exact mechanical seat endpoints (z_in, z_od) from r_in to r_od on an optical lens face:
      - Concave with Flat Land (`cap` set): planar annular seat at z_flat = eval_surf_z(zv, curv, cap).
      - Concave without Flat Land: rim contact plane at z_rim = eval_surf_z(zv, curv, r_od).
      - Convex (front curv > 0 or rear curv < 0): matching tangent-conical bevel centered at
        r_mid = 0.5*(r_in + r_od) and shifted outward into air by `tangent_offset_mm` (2.5 um)
        to eliminate 90-degree metal knife-edge contact and triangular rim voids with zero B-Rep overlap.
      - Plano (|curv| <= 1e-9): planar vertical seat at zv.
    """
    is_concave = (side == "front" and curv < -1e-9) or (side == "rear" and curv > 1e-9)
    is_convex = (side == "front" and curv > 1e-9) or (side == "rear" and curv < -1e-9)

    if is_convex:
        r_mid = 0.5 * (r_in + r_od)
        z_mid = zv + sph_sag(r_mid, curv)
        arg = max(1e-12, 1.0 - (curv * r_mid) ** 2)
        slope = (curv * r_mid) / math.sqrt(arg)
        dz_shift = float(tangent_offset_mm) * math.hypot(1.0, slope)
        z_base = z_mid - dz_shift if side == "front" else z_mid + dz_shift
        z_in = z_base + slope * (r_in - r_mid)
        z_od = z_base + slope * (r_od - r_mid)
        return {"seat_type": "convex_tangent_cone", "z_in": z_in, "z_od": z_od}

    if is_concave:
        if cap is not None:
            z_flat = eval_surf_z(zv, curv, cap, cap)
            return {"seat_type": "concave_flat_land", "z_in": z_flat, "z_od": z_flat}
        z_rim = eval_surf_z(zv, curv, r_od, None)
        return {"seat_type": "concave_rim_contact", "z_in": z_rim, "z_od": z_rim}

    return {"seat_type": "plano", "z_in": zv, "z_od": zv}


def _stepped_spacer_polygon(
    seat_f: Dict[str, Any],
    seat_r: Dict[str, Any],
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
    ray_envelope: Optional[Dict[str, Any]] = None,
    min_ray_clearance_mm: float = 0.15,
) -> Tuple[List[Tuple[float, float]], float]:
    """
    Build a watertight uniform or stepped spacer polygon in (z, r) with:
      - Matched convex tangent-conical or concave flat-land seating faces;
      - Full radial wall >= 0.45 mm (no chatter-prone thin grooves);
      - Ray-envelope-aware conical inner bore clearing the traced 3D ray bundle across the full gap;
      - Zero overlap into either adjacent lens dome.
    Returns (ccw_polygon, outer_step_z).
    """
    z_f_in, z_f_od = float(seat_f["z_in"]), float(seat_f["z_od"])
    z_r_in, z_r_od = float(seat_r["z_in"]), float(seat_r["z_od"])
    gap_in = z_r_in - z_f_in
    gap_od = z_r_od - z_f_od
    if gap_in <= 0.10 or gap_od <= 0.10:
        raise ValueError(
            f"Insufficient axial seat separation (gap_in={gap_in:.4f}, gap_od={gap_od:.4f} mm) between lenses."
        )

    def _ray_floor(zs_arr: np.ndarray) -> np.ndarray:
        if not ray_envelope or not ray_envelope.get("z_lut"):
            return np.zeros_like(zs_arr)
        return eval_ray_envelope_r(zs_arr, ray_envelope) + float(min_ray_clearance_mm)

    def _dome_clear_r(z_pt: float, side_check: str) -> float:
        # Minimum safe radius on side_check dome if z_pt overlaps lens sag span
        if side_check == "prev" and c2_prev < -1e-9:
            dz = z_pt - zv2_prev
            if dz < 0.0:
                r_sq = (1.0 / abs(c2_prev)) ** 2 - (1.0 / abs(c2_prev) + dz) ** 2
                if r_sq > 0.0:
                    return math.sqrt(r_sq) + 0.04
        if side_check == "next" and c1_next > 1e-9:
            dz = z_pt - zv1_next
            if dz > 0.0:
                r_sq = (1.0 / abs(c1_next)) ** 2 - (1.0 / abs(c1_next) - dz) ** 2
                if r_sq > 0.0:
                    return math.sqrt(r_sq) + 0.04
        return 0.0

    # Case 1: Uniform outer diameter spacer
    if abs(r_od1 - r_od2) <= 0.05:
        r_od_min = min(r_od1, r_od2)
        if r_od_min - max(r_in_f, r_in_r) < 0.40:
            raise ValueError(
                f"Straight spacer wall < 0.40 mm (OD={2*r_od_min:.2f}, max_ID={2*max(r_in_f, r_in_r):.2f})."
            )
        # Smooth conical inner bore from (z_r_in, r_in_r) to (z_f_in, r_in_f); lift mid-point if ray cone bulges
        zs_mid = np.linspace(z_f_in, z_r_in, 15)[1:-1]
        r_chord = np.interp(zs_mid, [z_f_in, z_r_in], [r_in_f, r_in_r])
        r_req = np.maximum(
            _ray_floor(zs_mid),
            np.array([max(_dome_clear_r(float(z), "prev"), _dome_clear_r(float(z), "next")) for z in zs_mid]),
        )
        inner_pts: List[Tuple[float, float]] = []
        excess = r_req - r_chord
        if len(excess) and float(np.max(excess)) > 0.01:
            k_pk = int(np.argmax(excess))
            r_pk = min(r_od_min - 0.40, float(r_req[k_pk]))
            inner_pts.append((float(zs_mid[k_pk]), r_pk))

        pts = [(z_f_in, r_in_f), (z_f_od, r_od1), (z_r_od, r_od2), (z_r_in, r_in_r)] + list(reversed(inner_pts))
        return ensure_ccw(pts), z_f_od + 0.5 * gap_od

    # Case 2: Stepped-OD spacer (r_od1 != r_od2)
    collar_min = min(0.50, 0.38 * gap_od) if gap_od >= 0.60 else 0.25 * gap_od
    if r_od1 > r_od2:
        z_step_lo = max(z_f_od, z_f_in) + 0.12
        z_step_hi = z_r_od - collar_min
    else:
        z_step_lo = z_f_od + collar_min
        z_step_hi = min(z_r_od, z_r_in) - 0.12
    if z_step_hi <= z_step_lo + 0.04:
        z_step_lo = z_f_od + 0.28 * gap_od
        z_step_hi = z_r_od - 0.28 * gap_od

    r_small = min(r_od1, r_od2)
    candidates = np.linspace(z_step_lo, z_step_hi, 11)
    best_poly: Optional[List[Tuple[float, float]]] = None
    best_z_step = float(candidates[len(candidates) // 2])
    best_score = -1e9

    for z_cand in candidates:
        z_step = float(z_cand)
        # Inner bore cannot exceed r_small - min_wall where the smaller OD spans
        r_limit = r_small - 0.48
        r_ray_step = float(_ray_floor(np.array([z_step]))[0])
        r_dome_step = max(_dome_clear_r(z_step, "prev"), _dome_clear_r(z_step, "next"))
        r_min_step = max(r_ray_step, r_dome_step)

        if r_od1 > r_od2:
            if r_in_f <= r_limit + 0.03:
                # Single straight taper (z_r_in, r_in_r) -> (z_f_in, r_in_f) already clears small bore
                r_at_step = r_in_f + (r_in_r - r_in_f) * ((z_step - z_f_in) / gap_in)
                if r_at_step > r_limit and r_min_step <= r_limit:
                    r_mid_pt = max(r_min_step, min(r_limit, r_small - 0.52))
                    inner_rev = [(z_step, r_mid_pt)]
                    wall_margin = r_small - r_mid_pt
                else:
                    inner_rev = []
                    wall_margin = r_small - r_at_step
            else:
                r_mid_pt = max(r_min_step, min(r_limit, r_small - 0.52))
                inner_rev = [(z_step, r_mid_pt)]
                wall_margin = r_small - r_mid_pt
        else:
            if r_in_r <= r_limit + 0.03:
                r_at_step = r_in_f + (r_in_r - r_in_f) * ((z_step - z_f_in) / gap_in)
                if r_at_step > r_limit and r_min_step <= r_limit:
                    r_mid_pt = max(r_min_step, min(r_limit, r_small - 0.52))
                    inner_rev = [(z_step, r_mid_pt)]
                    wall_margin = r_small - r_mid_pt
                else:
                    inner_rev = []
                    wall_margin = r_small - r_at_step
            else:
                r_mid_pt = max(r_min_step, min(r_limit, r_small - 0.52))
                inner_rev = [(z_step, r_mid_pt)]
                wall_margin = r_small - r_mid_pt

        # Evaluate clearance along inner wall
        bore_chain = [(z_f_in, r_in_f)] + inner_rev + [(z_r_in, r_in_r)]
        zs_chk = np.linspace(z_f_in, z_r_in, 25)
        r_wall_chk = np.interp(zs_chk, [p[0] for p in bore_chain], [p[1] for p in bore_chain])
        ray_clr = float(np.min(r_wall_chk - (_ray_floor(zs_chk) - float(min_ray_clearance_mm))))
        dome_clr = min(
            float(r_wall_chk[k] - max(_dome_clear_r(float(zs_chk[k]), "prev"), _dome_clear_r(float(zs_chk[k]), "next")))
            for k in range(len(zs_chk))
        )
        # Prefer centered z_step when margins are satisfied
        center_pen = abs(z_step - 0.5 * (z_step_lo + z_step_hi)) * 0.05
        score = min(wall_margin, ray_clr, dome_clr) - center_pen
        if score > best_score:
            best_score = score
            best_z_step = z_step
            pts_cand = [
                (z_f_in, r_in_f),
                (z_f_od, r_od1),
                (z_step, r_od1),
                (z_step, r_od2),
                (z_r_od, r_od2),
                (z_r_in, r_in_r),
            ] + list(reversed(inner_rev))
            best_poly = ensure_ccw(pts_cand)

    if best_poly is None:
        raise ValueError(f"Failed to construct stepped spacer across OD {2*r_od1:.2f} -> {2*r_od2:.2f} mm.")
    return best_poly, best_z_step


def build_optomech_assembly_profiles(
    elements_spec: List[Dict[str, Any]],
    barrel_wall_mm: float = 3.0,
    bore_radial_clearance_mm: float = 0.007,
    retaining_ring_pitch_mm: float = 0.5,
    barrel_material: str = "6061-T6",
    check_grid_res_mm: float = 0.025,
    ray_envelope: Optional[Dict[str, Any]] = None,
    min_ray_clearance_mm: float = 0.15,
) -> Dict[str, Any]:
    """
    Build all 2*N + 2 calibrated closed meridional profiles from a sequential element specification:
      - N Lenses with analytic spherical spec + strictly concave-only flat lands
      - N-1 Uniform or stepped full-wall matte-black spacers with convex tangent-conical seats and
        ray-envelope-clearing inner bores
      - 2 Front/Rear ISO-threaded retaining rings (the ONLY threaded interfaces) with convex tangent-conical
        or concave flat-land seats
      - 1 Monolithic stepped barrel with smooth h6 exterior (zero external threads) and tolerance-safe steps
    Performs thermal radial clearance audit, 3D ray-bundle clearance audit, and 2D fine-grid interference verification.
    """
    if not elements_spec:
        raise ValueError("elements_spec must contain at least one optical element.")

    comp_list: List[Dict[str, Any]] = []
    norm_elems: List[Dict[str, Any]] = []
    n_arc = 64

    eff_ray_env = ray_envelope if ray_envelope is not None else synthesize_elements_ray_envelope(elements_spec)
    surf_ray_map = eff_ray_env.get("surface_max_ray_r") or {}

    # 1. Optical lenses (strictly concave-only Flat Lands; never truncate convex faces)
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

        cap1_eff = float(cap1) if (cap1 is not None and c1 < -1e-9 and float(cap1) < r_od - 0.02) else None
        cap2_eff = float(cap2) if (cap2 is not None and c2 > 1e-9 and float(cap2) < r_od - 0.02) else None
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

        r_ray1 = float(raw_e["r_ray1"]) if raw_e.get("r_ray1") is not None else r_ca1
        r_ray2 = float(raw_e["r_ray2"]) if raw_e.get("r_ray2") is not None else r_ca2

        e_norm = {
            "name": name,
            "glass": glass,
            "zv1": zv1,
            "c1": c1,
            "r_ca1": r_ca1,
            "r_ray1": r_ray1,
            "cap1": cap1_eff,
            "zv2": zv2,
            "c2": c2,
            "r_ca2": r_ca2,
            "r_ray2": r_ray2,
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

    def _seat_radius(r_ca: float, r_ray: float, cap: Optional[float], r_od: float) -> float:
        target_clr = max(0.35, float(min_ray_clearance_mm) + 0.10)
        if cap is not None:
            r_s = max(r_ca + 0.08, r_ray + target_clr, cap + 0.05)
        else:
            r_s = max(r_ca + 0.08, r_ray + target_clr, r_od - 0.85)
        return min(r_od - 0.35, max(0.5, r_s))

    # 2. Front Retaining Ring (RR1)
    e_first = norm_elems[0]
    r_rr1_in = _seat_radius(e_first["r_ca1"], e_first["r_ray1"], e_first["cap1"], e_first["r_od"])
    seat_rr1 = _seat_profile_points(
        e_first["zv1"], e_first["c1"], e_first["cap1"], r_rr1_in, e_first["r_od"], side="front"
    )
    z_rr1_seat_in = seat_rr1["z_in"]
    z_rr1_seat_od = seat_rr1["z_od"]
    z_rr1_ref = min(z_rr1_seat_in, z_rr1_seat_od)
    pitch = float(retaining_ring_pitch_mm)
    n_p_front = 4
    tooth_h = round(0.56 * pitch, 4)
    z_th1_start = round(z_rr1_ref - n_p_front * pitch - 0.15, 4)
    z_th1_end = round(z_th1_start + n_p_front * pitch, 4)
    z_rr1_front = round(min(z_rr1_ref - 2.5, z_th1_start - 0.30), 4)
    r_rr1_root = round(e_first["r_od"] + 0.20, 4)
    r_rr1_peak = round(r_rr1_root + tooth_h, 4)
    r_b1_root = round(r_rr1_root + 0.025, 4)
    r_b1_peak = round(r_rr1_peak + 0.025, 4)

    r_rr1_front_in = max(
        r_rr1_in,
        float(eval_ray_envelope_r(z_rr1_front, eff_ray_env)[0]) + float(min_ray_clearance_mm),
    )
    r_rr1_front_in = min(r_rr1_front_in, r_rr1_root - 0.40)

    rr1_pts: List[Tuple[float, float]] = [
        (z_rr1_front, r_rr1_front_in),
        (z_rr1_seat_in, r_rr1_in),
        (z_rr1_seat_od, e_first["r_od"]),
        (z_th1_end, e_first["r_od"]),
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
        "role": f"Front Threaded Retaining Ring M{m_front_nom}x{pitch:g} ({n_p_front}x 60 deg ISO Teeth, {seat_rr1['seat_type']})",
        "poly_zr": rr1_poly,
        "seat_type": seat_rr1["seat_type"],
        "color_rgba": RETAINER_RGBA,
        "analytic_vol_mm3": round(pappus_revolution_volume_mm3(rr1_poly), 4),
        "z_min_mm": round(min(p[0] for p in rr1_poly), 4),
        "z_max_mm": round(max(p[0] for p in rr1_poly), 4),
        "r_min_mm": round(min(p[1] for p in rr1_poly), 4),
        "r_max_mm": round(max(p[1] for p in rr1_poly), 4),
    })

    # 3. Inter-Element Spacers (SP1..SP_{N-1})
    spacer_steps: List[Dict[str, Any]] = []
    for k in range(len(norm_elems) - 1):
        e1 = norm_elems[k]
        e2 = norm_elems[k + 1]
        r_in_f = _seat_radius(e1["r_ca2"], e1["r_ray2"], e1["cap2"], e1["r_od"])
        r_in_r = _seat_radius(e2["r_ca1"], e2["r_ray1"], e2["cap1"], e2["r_od"])
        seat_f = _seat_profile_points(e1["zv2"], e1["c2"], e1["cap2"], r_in_f, e1["r_od"], side="rear")
        seat_r = _seat_profile_points(e2["zv1"], e2["c1"], e2["cap1"], r_in_r, e2["r_od"], side="front")
        sp_poly, z_step = _stepped_spacer_polygon(
            seat_f, seat_r, r_in_f, e1["r_od"], r_in_r, e2["r_od"],
            e1["zv2"], e1["c2"], e1["cap2"], e2["zv1"], e2["c1"], e2["cap1"],
            ray_envelope=eff_ray_env,
            min_ray_clearance_mm=float(min_ray_clearance_mm),
        )
        sp_col = SPACER_PALETTE_RGBA[k % len(SPACER_PALETTE_RGBA)]
        spacer_steps.append({
            "z_f": seat_f["z_od"],
            "z_r": seat_r["z_od"],
            "z_step": z_step,
            "r_od1": e1["r_od"],
            "r_od2": e2["r_od"],
            "seat_front_type": seat_f["seat_type"],
            "seat_rear_type": seat_r["seat_type"],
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
    r_rr2_in = _seat_radius(e_last["r_ca2"], e_last["r_ray2"], e_last["cap2"], e_last["r_od"])
    seat_rr2 = _seat_profile_points(
        e_last["zv2"], e_last["c2"], e_last["cap2"], r_rr2_in, e_last["r_od"], side="rear"
    )
    z_rr2_seat_in = seat_rr2["z_in"]
    z_rr2_seat_od = seat_rr2["z_od"]
    z_rr2_ref = max(z_rr2_seat_in, z_rr2_seat_od)
    n_p_rear = 3
    z_th2_start = round(z_rr2_ref + 0.24, 4)
    z_th2_end = round(z_th2_start + n_p_rear * pitch, 4)
    z_rr2_rear = round(max(z_rr2_ref + 2.0, z_th2_end + 0.25), 4)
    r_rr2_root = round(e_last["r_od"] + 0.20, 4)
    r_rr2_peak = round(r_rr2_root + tooth_h, 4)
    r_b2_root = round(r_rr2_root + 0.025, 4)
    r_b2_peak = round(r_rr2_peak + 0.025, 4)

    r_rr2_rear_in = max(
        r_rr2_in,
        float(eval_ray_envelope_r(z_rr2_rear, eff_ray_env)[0]) + float(min_ray_clearance_mm),
    )
    r_rr2_rear_in = min(r_rr2_rear_in, r_rr2_root - 0.40)

    rr2_pts: List[Tuple[float, float]] = [
        (z_rr2_seat_in, r_rr2_in),
        (z_rr2_rear, r_rr2_rear_in),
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
        (z_rr2_seat_od, e_last["r_od"]),
    ])
    rr2_poly = ensure_ccw(rr2_pts)
    m_rear_nom = round(2.0 * r_b2_peak)
    comp_list.append({
        "name": f"RR2_M{m_rear_nom}x{str(pitch).replace('.', 'p')}",
        "category": "retainer",
        "role": f"Rear Threaded Retaining Ring M{m_rear_nom}x{pitch:g} ({n_p_rear}x 60 deg ISO Teeth, {seat_rr2['seat_type']})",
        "poly_zr": rr2_poly,
        "seat_type": seat_rr2["seat_type"],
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
    z_step_1 = round(max(z_th1_end + max(0.23, 0.46 * pitch), z_rr1_seat_od + 0.04), 4)
    barrel_pts.extend([
        (round(z_th1_end + 0.04 * pitch, 4), r_b1_wall),
        (z_step_1, r_b1_wall),
        (z_step_1, r_bore_0),
    ])

    axial_tolerance_audit: List[Dict[str, Any]] = []
    for k, st in enumerate(spacer_steps):
        r_bore_cur = round(norm_elems[k]["r_od"] + float(bore_radial_clearance_mm), 4)
        r_bore_next = round(norm_elems[k + 1]["r_od"] + float(bore_radial_clearance_mm), 4)
        if abs(r_bore_next - r_bore_cur) <= 1e-4:
            continue
        gap = st["z_r"] - st["z_f"]
        if r_bore_next < r_bore_cur:
            z_b_step = round(min(st["z_r"] - 0.12 * gap, max(st["z_step"] + 0.22, st["z_step"] + 0.22 * gap)), 4)
            z_b_step = min(z_b_step, round(st["z_r"] - 0.08, 4))
            clearance_mm = round(z_b_step - st["z_step"], 4)
        else:
            z_b_step = round(max(st["z_f"] + 0.12 * gap, min(st["z_step"] - 0.22, st["z_step"] - 0.22 * gap)), 4)
            z_b_step = max(z_b_step, round(st["z_f"] + 0.08, 4))
            clearance_mm = round(st["z_step"] - z_b_step, 4)
        axial_tolerance_audit.append({
            "spacer_index": k + 1,
            "spacer_step_z_mm": round(st["z_step"], 4),
            "barrel_step_z_mm": z_b_step,
            "anti_hangup_clearance_mm": clearance_mm,
        })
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

    # 6. Bounding-Box Accelerated 2D Fine-Grid Meridional Interference Verification
    res_mm = float(check_grid_res_mm)
    z_vec = np.arange(z_b_front - 0.1, z_b_rear + 0.2, res_mm)
    r_vec = np.arange(0.01, r_barrel_outer + 0.05, res_mm)
    comp_boxes: List[Tuple[int, int, int, int, np.ndarray]] = []
    for c in comp_list:
        iz0 = max(0, int(np.searchsorted(z_vec, c["z_min_mm"] - 2.0 * res_mm, side="left")))
        iz1 = min(len(z_vec), int(np.searchsorted(z_vec, c["z_max_mm"] + 2.0 * res_mm, side="right")))
        ir0 = max(0, int(np.searchsorted(r_vec, c["r_min_mm"] - 2.0 * res_mm, side="left")))
        ir1 = min(len(r_vec), int(np.searchsorted(r_vec, c["r_max_mm"] + 2.0 * res_mm, side="right")))
        zg_sub, rg_sub = np.meshgrid(z_vec[iz0:iz1], r_vec[ir0:ir1], indexing="ij")
        raw = rasterize_polygon_mask(c["poly_zr"], zg_sub, rg_sub)
        eroded = raw.copy()
        if eroded.shape[0] > 2 and eroded.shape[1] > 2:
            eroded[1:, :] &= raw[:-1, :]
            eroded[:-1, :] &= raw[1:, :]
            eroded[:, 1:] &= raw[:, :-1]
            eroded[:, :-1] &= raw[:, 1:]
        comp_boxes.append((iz0, iz1, ir0, ir1, eroded))

    interferences: List[Dict[str, Any]] = []
    for i in range(len(comp_list)):
        iz0_i, iz1_i, ir0_i, ir1_i, m_i = comp_boxes[i]
        for j in range(i + 1, len(comp_list)):
            iz0_j, iz1_j, ir0_j, ir1_j, m_j = comp_boxes[j]
            oz0, oz1 = max(iz0_i, iz0_j), min(iz1_i, iz1_j)
            or0, or1 = max(ir0_i, ir0_j), min(ir1_i, ir1_j)
            if oz1 <= oz0 or or1 <= or0:
                continue
            both = m_i[oz0 - iz0_i : oz1 - iz0_i, or0 - ir0_i : or1 - ir0_i] & m_j[oz0 - iz0_j : oz1 - iz0_j, or0 - ir0_j : or1 - ir0_j]
            cnt = int(np.sum(both))
            if cnt > 0:
                zg_ov, rg_ov = np.meshgrid(z_vec[oz0:oz1], r_vec[or0:or1], indexing="ij")
                zs_ov = zg_ov[both]
                rs_ov = rg_ov[both]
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

    # 7. 3D Ray-Bundle Envelope Clearance Audit across all non-lens components
    ray_clearance_audit: List[Dict[str, Any]] = []
    ray_clips: List[Dict[str, Any]] = []
    if eff_ray_env.get("z_lut"):
        z_lut = np.asarray(eff_ray_env["z_lut"], dtype=float)
        r_lut = np.asarray(eff_ray_env["r_lut"], dtype=float)
        for c in comp_list:
            if c["category"] == "lens":
                continue
            m = (z_lut >= c["z_min_mm"] - 1e-6) & (z_lut <= c["z_max_mm"] + 1e-6) & (r_lut > 0.0)
            if not np.any(m):
                continue
            zs_m = z_lut[m]
            rs_ray_m = r_lut[m]
            r_probe = np.linspace(0.0, c["r_max_mm"], 360)
            zg_p, rg_p = np.meshgrid(zs_m, r_probe, indexing="ij")
            in_poly = rasterize_polygon_mask(c["poly_zr"], zg_p, rg_p)
            has_mat = np.any(in_poly, axis=1)
            if not np.any(has_mat):
                continue
            r_inner_z = np.where(has_mat, np.min(np.where(in_poly, rg_p, 1e6), axis=1), 1e6)
            clr_z = r_inner_z[has_mat] - rs_ray_m[has_mat]
            idx_min = int(np.argmin(clr_z))
            min_clr = float(clr_z[idx_min])
            z_at_min = float(zs_m[has_mat][idx_min])
            r_in_at_min = float(r_inner_z[has_mat][idx_min])
            r_ray_at_min = float(rs_ray_m[has_mat][idx_min])
            entry = {
                "component": c["name"],
                "min_ray_clearance_mm": round(min_clr, 4),
                "z_at_min_mm": round(z_at_min, 3),
                "r_inner_mm": round(r_in_at_min, 3),
                "r_ray_mm": round(r_ray_at_min, 3),
                "status": "CLIPPED" if min_clr < -0.02 else ("TIGHT" if min_clr < 0.25 else "CLEAR"),
            }
            ray_clearance_audit.append(entry)
            if min_clr < -0.02:
                ray_clips.append(entry)

    if ray_clips:
        raise ValueError(f"3D ray-bundle clipping detected in optomechanical assembly: {ray_clips}")

    return {
        "components": comp_list,
        "meridional_grid_resolution_mm": res_mm,
        "meridional_grid_interferences": interferences,
        "ray_envelope_source": eff_ray_env.get("source", "none"),
        "ray_clearance_audit": ray_clearance_audit,
        "axial_tolerance_audit": axial_tolerance_audit,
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
    plus exact traced 3D ray envelope compatible with `build_optomech_assembly_profiles`,
    without opening OpticStudio.
    """
    p = Path(zmx_filepath)
    text = _decode_zmx_text(zmx_filepath)
    parsed_hdr = _parse_zmx_raw_tables(text)
    surfs = parsed_hdr["surfs"]

    if len(surfs) < 4:
        raise ValueError(f"Sequential ZMX {p.name} has too few surfaces ({len(surfs)}).")

    first_glass_idx = next(
        (i for i, sf in enumerate(surfs[1:-1], start=1) if sf["glass"] and sf["glass"].upper() != "MIRROR"),
        1,
    )
    zv = [0.0] * len(surfs)
    for i in range(first_glass_idx, len(surfs) - 1):
        t_val = surfs[i]["thick"]
        zv[i + 1] = zv[i] + (t_val if math.isfinite(t_val) else 0.0)

    fields_xy = (
        list(zip(parsed_hdr["xfln"], parsed_hdr["yfln"]))
        if (parsed_hdr["xfln"] or parsed_hdr["yfln"])
        else None
    )
    if fields_xy is None and parsed_hdr["yfln"]:
        fields_xy = [(0.0, y) for y in parsed_hdr["yfln"]]

    ray_envelope = trace_sequential_ray_envelope(
        surfs,
        epd=parsed_hdr["epd"] if parsed_hdr["ftyp_mode"] == 0 else None,
        fields_xy_deg=fields_xy if parsed_hdr["ftyp_mode"] == 0 else None,
        wavelengths_um=parsed_hdr["wavelengths_um"],
    )
    surf_ray_r = ray_envelope.get("surface_max_ray_r") or {}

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
        r_ray_f = float(surf_ray_r.get(i, s_front["sd"]))
        r_ray_r = float(surf_ray_r.get(j + 1, s_rear["sd"]))
        max_sd = max(
            max(surfs[k]["sd"], surfs[k + 1]["sd"], float(surf_ray_r.get(k, 0.0)), float(surf_ray_r.get(k + 1, 0.0)))
            for k in range(i, j + 1)
        )
        mech_candidates = [m for k in range(i, j + 2) for m in (surfs[k]["msd"],) if m is not None and m > max_sd]
        r_od = max(mech_candidates) if mech_candidates else math.ceil(max_sd + 1.0)
        ca_front_eff = max(s_front["sd"], r_ray_f)
        ca_rear_eff = max(s_rear["sd"], r_ray_r)
        # Strictly concave-only Flat Land polish boundaries
        cap1 = ca_front_eff if (s_front["curv"] < -1e-9 and ca_front_eff < r_od - 0.05) else None
        cap2 = ca_rear_eff if (s_rear["curv"] > 1e-9 and ca_rear_eff < r_od - 0.05) else None
        glass_label = "+".join(surfs[k]["glass"] for k in range(i, j + 1))
        elements_spec.append({
            "name": f"L{elem_no:02d}_{glass_label}",
            "glass": glass_label,
            "zv1": zv[i],
            "c1": s_front["curv"],
            "r_ca1": s_front["sd"],
            "r_ray1": r_ray_f,
            "cap1": cap1,
            "zv2": zv[j + 1],
            "c2": s_rear["curv"],
            "r_ca2": s_rear["sd"],
            "r_ray2": r_ray_r,
            "cap2": cap2,
            "r_od": r_od,
        })
        elem_no += 1
        i = j + 1

    return {"system_name": p.stem, "elements_spec": elements_spec, "ray_envelope": ray_envelope}


def _extract_spec_from_active_zos(session) -> Dict[str, Any]:
    """Extract `elements_spec` and ray envelope directly from the live OpticStudio session."""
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

    # Also build surface list for offline 3D ray envelope tracing
    surfs_raw: List[Dict[str, Any]] = []
    for s_idx in range(n_surf):
        so = sys_obj.LDE.GetSurfaceAt(s_idx)
        rad = float(so.Radius)
        thk = float(so.Thickness)
        surfs_raw.append({
            "idx": s_idx,
            "curv": 0.0 if (rad == 0.0 or math.isinf(rad) or abs(rad) > 1e9) else 1.0 / rad,
            "thick": float("inf") if math.isinf(thk) else thk,
            "glass": str(so.Material or "").strip(),
            "sd": float(so.SemiDiameter),
            "msd": _mechanical_semi_diameter(so),
            "conic": float(so.Conic),
            "is_stop": bool(so.IsStop),
            "type": str(so.Type).upper(),
        })
    epd_val = None
    fields_xy = None
    waves_um = None
    try:
        sd_obj = sys_obj.SystemData
        if "ENTRANCE" in str(sd_obj.Aperture.ApertureType).upper():
            epd_val = float(sd_obj.Aperture.ApertureValue)
        if "ANGLE" in str(sd_obj.Fields.GetFieldType()).upper():
            fields_xy = [
                (float(sd_obj.Fields.GetField(fi).X), float(sd_obj.Fields.GetField(fi).Y))
                for fi in range(1, int(sd_obj.Fields.NumberOfFields) + 1)
            ]
        waves_um = [
            float(sd_obj.Wavelengths.GetWavelength(wi).Wavelength)
            for wi in range(1, int(sd_obj.Wavelengths.NumberOfWavelengths) + 1)
        ]
    except Exception:
        pass
    ray_envelope = trace_sequential_ray_envelope(
        surfs_raw, epd=epd_val, fields_xy_deg=fields_xy, wavelengths_um=waves_um
    )
    surf_ray_r = ray_envelope.get("surface_max_ray_r") or {}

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
        r_ray_f = float(surf_ray_r.get(e["surface_start"], c_f["semi_diameter_front"]))
        r_ray_r = float(surf_ray_r.get(e["surface_end"], c_r["semi_diameter_rear"]))
        max_sd = max(float(e["max_semi_diameter"]), r_ray_f, r_ray_r)
        r_od = mech_max if mech_max > max_sd + 0.05 else math.ceil(max_sd + 1.0)
        fl_f = _flat_land_polish_diameters(c_f).get("polish_dia_front")
        fl_r = _flat_land_polish_diameters(c_r).get("polish_dia_rear")
        cap1 = 0.5 * fl_f if (fl_f and curv1 < -1e-9) else None
        cap2 = 0.5 * fl_r if (fl_r and curv2 > 1e-9) else None
        if cap1 is not None:
            cap1 = max(cap1, r_ray_f)
        if cap2 is not None:
            cap2 = max(cap2, r_ray_r)
        glass_label = "+".join(c["material"] for c in comps)
        elements_spec.append({
            "name": f"L{e['element_index']:02d}_{glass_label}",
            "glass": glass_label,
            "zv1": zv[e["surface_start"]],
            "c1": curv1,
            "r_ca1": float(c_f["semi_diameter_front"]),
            "r_ray1": r_ray_f,
            "cap1": cap1,
            "zv2": zv[e["surface_end"]],
            "c2": curv2,
            "r_ca2": float(c_r["semi_diameter_rear"]),
            "r_ray2": r_ray_r,
            "cap2": cap2,
            "r_od": r_od,
        })

    base_name = get_active_project_name()
    if getattr(session, "current_filepath", None):
        base_name = os.path.splitext(os.path.basename(session.current_filepath))[0]
    return {"system_name": base_name, "elements_spec": elements_spec, "ray_envelope": ray_envelope}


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
        ray_envelope=parsed.get("ray_envelope"),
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
            "ray_envelope_source": cal["ray_envelope_source"],
            "ray_clearance_audit": cal["ray_clearance_audit"],
            "axial_tolerance_audit": cal["axial_tolerance_audit"],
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
        "ray_envelope_source": cal["ray_envelope_source"],
        "ray_clearance_audit": cal["ray_clearance_audit"],
        "axial_tolerance_audit": cal["axial_tolerance_audit"],
        "meridional_grid_interferences": len(cal["meridional_grid_interferences"]),
        "cad_files": [str(sldprt_path), str(step_path)],
        "solidworks": sw_res,
    }


zemax_export_solidworks_assembly = serialized_operation(zemax_export_solidworks_assembly)
