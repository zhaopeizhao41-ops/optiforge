"""OptiForge Zemax (.zmx) interoperability extensions for Optiland.

Adds:
1. ``DiffractionGratingSurfaceHandler`` (``DGRATING`` <-> ``grating``) registered via
   ``core.optics_kernel.fileio.zemax.surfaces``.
2. ``ExtendedOpticToZemaxConverter`` and ``ExtendedZemaxToOpticConverter`` supporting
   reflective & transmissive diffraction gratings (flat and curved, straight and CB-folded).
3. ``save_zemax_extended`` defaulting to UTF-16 LE encoding (OpticStudio standard) and
   ``load_zemax_extended`` upgrading resolved ``AGFMaterial`` instances to
   ``OptiForgeAGFMaterial`` (preserving ``ED`` CTE, ``TD`` Schott dn/dT, and ``IT`` data).
"""

from __future__ import annotations

import math
from typing import Any, ClassVar, Optional, Sequence

from core.engines.agf_thermal import (
    get_optiforge_agf_material_class,
    make_optiforge_agf_material,
    read_agf_extended,
)

_REGISTERED = False


def register_zmx_grating_handler() -> None:
    """Idempotently register the Zemax ``DGRATING`` surface handler with Optiland."""
    global _REGISTERED
    import core.optics_kernel.backend as be
    from core.optics_kernel.fileio.zemax import surfaces as zmx_surfaces

    if _REGISTERED and "DGRATING" in zmx_surfaces._REGISTRY:
        return
    if "DGRATING" in zmx_surfaces._REGISTRY:
        _REGISTERED = True
        return

    @zmx_surfaces.register
    class DiffractionGratingSurfaceHandler(zmx_surfaces.BaseSurfaceHandler):
        """Handler for Zemax ``DGRATING`` (Diffraction Grating) surfaces."""

        zemax_type: ClassVar[str] = "DGRATING"
        optiland_type: ClassVar[str] = "grating"

        def parse(self, raw: dict[str, Any]) -> dict[str, Any]:
            lpu = float(raw.get("param_0", 0.0))
            period = (1.0 / lpu) if lpu > 0.0 else float("inf")
            order = int(round(float(raw.get("param_1", 0.0))))
            return {
                "surface_type": self.optiland_type,
                "radius": raw.get("radius", float("inf")),
                "conic": raw.get("conic", 0.0),
                "grating_period": period,
                "grating_order": order,
                "groove_orientation_angle": 0.0,
            }

        def format(self, surface: Any) -> dict[str, Any]:
            geom = surface.geometry
            period_arr = be.to_numpy(getattr(geom, "grating_period", float("inf")))
            order_arr = be.to_numpy(getattr(geom, "grating_order", 0))
            period = float(period_arr.reshape(-1)[0])
            order = float(order_arr.reshape(-1)[0])
            lpu = (1.0 / period) if math.isfinite(period) and period > 0.0 else 0.0
            radius_val = float(getattr(geom, "radius", float("inf")))
            curv = 0.0 if (math.isinf(radius_val) or radius_val == 0.0) else (1.0 / radius_val)
            return {
                "TYPE": self.zemax_type,
                "CURV": curv,
                "CONI": float(getattr(geom, "k", 0.0)),
                "PARM_1": lpu,
                "PARM_2": order,
            }

    _REGISTERED = True


def _apply_convex_zero_step_policy(model: Any) -> list[int]:
    """Ensure convex optical faces export with ``DIAM == MEMA`` (and fixed flag)
    so Ansys Zemax OpticStudio renders continuous spheres with zero flat step.

    OpticStudio draws a perpendicular flat radial step between ``DIAM`` (+ Chip Zone)
    and ``MEMA``. On concave faces that step models a legitimate flat mounting land;
    on convex faces it creates a prohibited broken-sphere step. Promoting convex
    ``DIAM`` to ``MEMA`` (when geometrically valid, ``|CURV| * MEMA < 1``) while
    recording the original clear semi-diameter in ``COMM`` preserves full optical
    traceability and guarantees zero convex steps in OpticStudio 2D/3D layouts.
    """
    promoted: list[int] = []
    indices = sorted(model.surfaces.keys())
    if not indices:
        return promoted

    # Track propagation direction across mirrors so folded systems (-z) work identically.
    prop_sign_at: dict[int, float] = {}
    sign = 1.0
    for idx in indices:
        prop_sign_at[idx] = sign
        glas = model.surfaces[idx].get("GLAS")
        if isinstance(glas, dict) and str(glas.get("name", "")).upper() == "MIRROR":
            sign *= -1.0

    def _is_glass(raw: dict[str, Any]) -> bool:
        glas = raw.get("GLAS")
        if not isinstance(glas, dict):
            return False
        name = str(glas.get("name", "")).strip().upper()
        return bool(name and name not in {"AIR", "MIRROR"})

    def _promote_if_convex(s_idx: int, is_convex: bool) -> None:
        if not is_convex or s_idx not in model.surfaces:
            return
        raw_s = model.surfaces[s_idx]
        mema = raw_s.get("MEMA")
        diam = raw_s.get("DIAM")
        if mema is None or diam is None:
            return
        mema_f = float(mema)
        diam_f = float(diam)
        if mema_f <= 0.0:
            return
        curv_f = abs(float(raw_s.get("CURV", 0.0) or 0.0))
        if curv_f > 0.0 and curv_f * mema_f >= 1.0 - 1e-6:
            return
        if mema_f > diam_f + 1e-4:
            comm = str(raw_s.get("COMM") or "").strip()
            if "CA" not in comm.upper():
                ca_note = f"[CA_r={diam_f:.2f}]"
                raw_s["COMM"] = f"{comm} {ca_note}".strip() if comm else ca_note
            raw_s["DIAM"] = mema_f
            raw_s["DIAM_FIXED"] = True
            promoted.append(s_idx)
        elif abs(mema_f - diam_f) <= 1e-4:
            # Lock DIAM with solve flag=1 so OpticStudio doesn't auto-shrink DIAM
            # back to the ray footprint and re-create a convex step on update.
            raw_s["DIAM_FIXED"] = True

    for pos, idx in enumerate(indices[:-1]):
        raw = model.surfaces[idx]
        if not _is_glass(raw):
            continue
        p_sign = prop_sign_at[idx]
        curv_f = float(raw.get("CURV", 0.0) or 0.0)
        _promote_if_convex(idx, curv_f * p_sign > 1e-9)

        next_idx = indices[pos + 1]
        raw_next = model.surfaces[next_idx]
        if not _is_glass(raw_next):
            curv_r = float(raw_next.get("CURV", 0.0) or 0.0)
            _promote_if_convex(next_idx, curv_r * p_sign < -1e-9)

    return promoted


_NATIVE_MFE_CODES = {
    "BLNK", "DMFS", "CONF", "EFFL", "EFLY", "EFLA", "TOTR", "TTHI",
    "EPDI", "EXPD", "WFNO", "PMAG", "INDX", "SSAG",
    "CTGT", "CTLT", "MNCG", "MXCG", "MNCA", "MXCA",
    "ETGT", "ETLT", "MNEG", "MNEA",
    "REAY", "REAA", "RAID", "SPHA", "COMA", "ASTI", "FCUR", "DIST", "DIMX",
    "STRH", "AXCL", "LACS", "OPLT", "OPGT", "OPEQ",
    "MTFT", "MTFS", "OPDX", "TRAC",
}


def _fmt_mfe_num(val: float) -> str:
    if abs(val) < 1e-15:
        return "0"
    if abs(val - round(val)) < 1e-12 and abs(val) < 1e9:
        return str(int(round(val)))
    return f"{val:.12g}"


def format_mfe_to_zmx_lines(
    optic: Any,
    operands: Sequence[dict[str, Any]] | None = None,
    *,
    wizard: Optional[dict[str, Any]] = None,
    configured: bool = False,
    n_configs: int = 1,
) -> list[str]:
    """Serialize Optiland MFE operands & wizard settings to native OpticStudio MFE lines."""
    ops = list(operands or [])
    if not ops and not configured:
        return []

    lines: list[str] = []
    # Determine primary wavelength 1-based index
    pwav_1idx = 1
    try:
        for i, w in enumerate(optic.wavelengths.wavelengths, start=1):
            if getattr(w, "is_primary", False):
                pwav_1idx = i
                break
    except Exception:
        pwav_1idx = 1

    # Emit explicit user/wizard operands FIRST so 1-indexed OPLT/OPGT/OPEQ row references match!
    for op in ops:
        code = str(op.get("operand") or op.get("type_code") or "").upper().strip()
        if not code:
            continue
        tgt = float(op.get("target", 0.0) or 0.0)
        wt = float(op.get("weight", 0.0) or 0.0)
        params = dict(op.get("parameters") or {})
        p1 = int(round(float(params.get("param1", 0) or 0)))
        p2 = int(round(float(params.get("param2", 0) or 0)))
        p3 = float(params.get("hx", params.get("param3", 0.0)) or 0.0)
        p4 = float(params.get("hy", params.get("param4", 0.0)) or 0.0)
        p5 = float(params.get("px", params.get("param5", 0.0)) or 0.0)
        p6 = float(params.get("py", params.get("param6", 0.0)) or 0.0)

        if code == "BLNK":
            note = str(op.get("comment") or params.get("comment") or "").strip()
            lines.append(f"BLNK {note}".rstrip())
        elif code not in _NATIVE_MFE_CODES:
            lines.append(
                f"BLNK [OptiForge] {code} p1={p1} p2={p2} target={_fmt_mfe_num(tgt)} weight={_fmt_mfe_num(wt)}"
            )
        elif code == "EFFL":
            wave_i = p2 if p2 >= 1 else pwav_1idx
            lines.append(f"EFFL 0 {wave_i} 0 0 0 0 {_fmt_mfe_num(tgt)} {_fmt_mfe_num(wt)} 0 0")
        elif code in {"MNCG", "MXCG", "MNEG", "MNCA", "MXCA", "MNEA"}:
            s2 = p2 if p2 >= p1 and p2 > 0 else p1
            lines.append(f"{code} {p1} {s2} 0 0 0 0 {_fmt_mfe_num(tgt)} {_fmt_mfe_num(wt)} 0 0")
        elif code in {"REAY", "REAA", "RAID"}:
            wave_i = p2 if p2 >= 1 else pwav_1idx
            lines.append(
                f"{code} {p1} {wave_i} {_fmt_mfe_num(p3)} {_fmt_mfe_num(p4)} "
                f"{_fmt_mfe_num(p5)} {_fmt_mfe_num(p6)} {_fmt_mfe_num(tgt)} {_fmt_mfe_num(wt)} 0 0"
            )
        elif code in {"OPLT", "OPGT", "OPEQ"}:
            lines.append(f"{code} {p1} 0 0 0 0 0 {_fmt_mfe_num(tgt)} {_fmt_mfe_num(wt)} 0 0")
        elif code == "CONF":
            lines.append(f"CONF {max(1, p1)} 0 0 0 0 0 0 0 0 0")
        else:
            lines.append(
                f"{code} {p1} {p2} {_fmt_mfe_num(p3)} {_fmt_mfe_num(p4)} "
                f"{_fmt_mfe_num(p5)} {_fmt_mfe_num(p6)} {_fmt_mfe_num(tgt)} {_fmt_mfe_num(wt)} 0 0"
            )

    if configured and isinstance(wizard, dict):
        crit = str(wizard.get("criterion", "RMS_Spot"))
        rings = max(1, min(int(wizard.get("rings", 3) or 3), 6))
        arms = max(2, int(wizard.get("arms", 6) or 6))
        lines.append("DMFS 0 0 0 0 0 0 0 0 0 0")
        lines.append(f"BLNK OptiForge Default Merit Function ({crit}, rings={rings}, arms={arms})")

        # Boundary constraints across internal surfaces
        n_surf = len(optic.surfaces)
        if n_surf >= 3:
            s_first, s_last = 1, n_surf - 2
            min_g_ct = float(wizard.get("min_glass_center", 1.0) or 1.0)
            max_g_ct = float(wizard.get("max_glass_center", 25.0) or 25.0)
            min_g_et = float(wizard.get("min_glass_edge", 1.0) or 1.0)
            min_a_ct = float(wizard.get("min_air_center", 0.5) or 0.5)
            max_a_ct = float(wizard.get("max_internal_air", wizard.get("max_air_center", 12.0)) or 12.0)
            min_a_et = float(wizard.get("min_air_edge", 0.5) or 0.5)
            lines.append(f"MNCG {s_first} {s_last} 0 0 0 0 {_fmt_mfe_num(min_g_ct)} 1 0 0")
            lines.append(f"MXCG {s_first} {s_last} 0 0 0 0 {_fmt_mfe_num(max_g_ct)} 1 0 0")
            lines.append(f"MNEG {s_first} {s_last} 0 0 0 0 {_fmt_mfe_num(min_g_et)} 1 0 0")
            lines.append(f"MNCA {s_first} {s_last} 0 0 0 0 {_fmt_mfe_num(min_a_ct)} 1 0 0")
            lines.append(f"MXCA {s_first} {s_last} 0 0 0 0 {_fmt_mfe_num(max_a_ct)} 1 0 0")
            lines.append(f"MNEA {s_first} {s_last} 0 0 0 0 {_fmt_mfe_num(min_a_et)} 1 0 0")

        # Compact Gauss-quadrature ray/OPD merit block so OpticStudio has live image-quality rows
        op_code = "OPDX" if "wave" in crit.lower() else "TRAC"
        try:
            field_coords = list(optic.fields.get_field_coords() or [(0.0, 0.0)])
        except Exception:
            field_coords = [(0.0, 0.0)]
        try:
            wl_list = list(optic.wavelengths.wavelengths)
        except Exception:
            wl_list = []
        n_wls = max(1, len(wl_list))
        wl_weights = [float(getattr(w, "weight", 1.0) or 1.0) for w in wl_list] if wl_list else [1.0]
        wl_sum = sum(wl_weights) or 1.0
        ring_radii = [(k + 0.5) / rings for k in range(rings)]
        n_cfg = max(1, int(n_configs or 1))
        for cfg_i in range(1, n_cfg + 1):
            if n_cfg > 1:
                lines.append(f"CONF {cfg_i} 0 0 0 0 0 0 0 0 0")
            for f_i, (hx, hy) in enumerate(field_coords, start=1):
                for w_i in range(1, n_wls + 1):
                    w_norm = (wl_weights[w_i - 1] / wl_sum) / max(1, len(field_coords) * rings)
                    for r_p in ring_radii:
                        lines.append(
                            f"{op_code} 0 {w_i} {_fmt_mfe_num(float(hx))} {_fmt_mfe_num(float(hy))} "
                            f"0 {_fmt_mfe_num(r_p)} 0 {_fmt_mfe_num(round(w_norm, 6))} 0 0"
                        )

    return lines


def format_tolerance_to_zmx_lines(
    optic: Any,
    *,
    grade: str = "precision",
    tolerance_table: Optional[dict[str, Any]] = None,
    compensators: Optional[Sequence[int]] = None,
    skewed_thickness: bool = True,
) -> list[str]:
    """Generate native OpticStudio 231205 Tolerance Data Editor (``TOL``/``TCMM``) lines."""
    from core.optics_kernel.fileio.common import WL_D, compute_abbe_number, is_air

    grade_key = (grade or "precision").strip().lower().replace("_", "-")
    presets: dict[str, dict[str, float]] = {
        "t1": {"frn": 2.0, "irr": 0.5, "ct": 0.015, "air": 0.015, "dec": 0.010, "tilt": 0.017, "wedge": 0.017, "dn": 0.0003, "dvd_pct": 0.3},
        "high-precision": {"frn": 2.0, "irr": 0.5, "ct": 0.015, "air": 0.015, "dec": 0.010, "tilt": 0.017, "wedge": 0.017, "dn": 0.0003, "dvd_pct": 0.3},
        "t2": {"frn": 3.0, "irr": 0.5, "ct": 0.030, "air": 0.030, "dec": 0.025, "tilt": 0.033, "wedge": 0.033, "dn": 0.0005, "dvd_pct": 0.5},
        "precision": {"frn": 3.0, "irr": 0.5, "ct": 0.030, "air": 0.030, "dec": 0.025, "tilt": 0.033, "wedge": 0.033, "dn": 0.0005, "dvd_pct": 0.5},
        "t3": {"frn": 5.0, "irr": 1.0, "ct": 0.060, "air": 0.050, "dec": 0.050, "tilt": 0.050, "wedge": 0.050, "dn": 0.0005, "dvd_pct": 0.5},
        "commercial": {"frn": 5.0, "irr": 1.0, "ct": 0.060, "air": 0.050, "dec": 0.050, "tilt": 0.050, "wedge": 0.050, "dn": 0.0005, "dvd_pct": 0.5},
    }
    cfg = dict(presets.get(grade_key, presets["precision"]))

    def _extract_limit(val: Any) -> Optional[float]:
        if isinstance(val, (int, float)):
            return abs(float(val))
        if isinstance(val, dict) and "limit" in val:
            return abs(float(val["limit"]))
        return None

    if isinstance(tolerance_table, dict):
        if (v := _extract_limit(tolerance_table.get("thickness"))) is not None:
            cfg["ct"] = v
            cfg["air"] = min(cfg["air"], v) if v < cfg["air"] else v
        if (v := _extract_limit(tolerance_table.get("surface_decenter"))) is not None:
            cfg["dec"] = v
        if (v := _extract_limit(tolerance_table.get("surface_tilt"))) is not None:
            cfg["tilt"] = v
            cfg["wedge"] = v
        if (v := _extract_limit(tolerance_table.get("fringes"))) is not None:
            cfg["frn"] = v
        if (v := _extract_limit(tolerance_table.get("irregularity"))) is not None:
            cfg["irr"] = v

    def _tol_line(code: str, p1: int, p2: int, lo: float, hi: float) -> str:
        return f"TOL {code:<4s} {p1:3d} {p2:3d} {lo:.16E} {hi:.16E}   0 0 0 0 0"

    n_surf = len(optic.surfaces)
    if n_surf < 3:
        return []

    comp_surfs = [int(c) for c in (compensators or []) if 1 <= int(c) <= n_surf - 2]
    if not comp_surfs:
        comp_surfs = [n_surf - 2]

    lines: list[str] = []
    for cs in comp_surfs:
        lines.append(_tol_line("COMP", cs, 0, -1.0, 1.0))
    lines.append(
        f"TCMM OptiForge Auto-Exported TDE (Grade={grade_key}, SkewedCT={bool(skewed_thickness)})"
    )
    lines.append(_tol_line("TWAV", 0, 0, 0.6328, 0.0))
    lines.append("TCMM He-Ne 632.8nm Test Wavelength")

    # Classify glass elements and active optical surfaces
    glass_elements: list[tuple[int, int, Any]] = []
    optical_surfs: set[int] = set()
    for idx in range(1, n_surf - 1):
        surf = optic.surfaces[idx]
        mat = getattr(surf, "material_post", None)
        is_refl = getattr(getattr(surf, "interaction_model", None), "is_reflective", False)
        if is_refl:
            optical_surfs.add(idx)
            continue
        if mat is not None and not is_air(mat):
            glass_elements.append((idx, idx + 1, mat))
            optical_surfs.add(idx)
            if idx + 1 < n_surf - 1:
                optical_surfs.add(idx + 1)

    # Power (TFRN) & Irregularity (TIRR)
    for s_idx in sorted(optical_surfs):
        lines.append(_tol_line("TFRN", s_idx, 0, -cfg["frn"], cfg["frn"]))
    for s_idx in sorted(optical_surfs):
        lines.append(_tol_line("TIRR", s_idx, 0, -cfg["irr"], cfg["irr"]))

    # Thickness (TTHI) for glass elements and internal air gaps
    first_opt = min(optical_surfs) if optical_surfs else 1
    last_opt = max(optical_surfs) if optical_surfs else n_surf - 2
    glass_starts = {g[0] for g in glass_elements}
    for s_idx in range(first_opt, last_opt):
        if s_idx in comp_surfs:
            continue
        lim = cfg["ct"] if s_idx in glass_starts else cfg["air"]
        lines.append(_tol_line("TTHI", s_idx, s_idx, -lim, lim))

    # Element decenter (TEDX/TEDY) & tilt (TETX/TETY) + rear surface wedge (TSTX/TSTY)
    for s_front, s_rear, _ in glass_elements:
        if s_rear >= n_surf - 1:
            continue
        lines.append(_tol_line("TEDX", s_front, s_rear, -cfg["dec"], cfg["dec"]))
        lines.append(_tol_line("TEDY", s_front, s_rear, -cfg["dec"], cfg["dec"]))
        lines.append(_tol_line("TETX", s_front, s_rear, -cfg["tilt"], cfg["tilt"]))
        lines.append(_tol_line("TETY", s_front, s_rear, -cfg["tilt"], cfg["tilt"]))
        lines.append(_tol_line("TSTX", s_rear, 0, -cfg["wedge"], cfg["wedge"]))
        lines.append(_tol_line("TSTY", s_rear, 0, -cfg["wedge"], cfg["wedge"]))

    # Glass refractive index (TIND) & Abbe number (TABB)
    for s_front, _, mat in glass_elements:
        lines.append(_tol_line("TIND", s_front, 0, -cfg["dn"], cfg["dn"]))
        try:
            _, vd = compute_abbe_number(mat, WL_D)
            if math.isfinite(vd) and vd > 1.0:
                dvd = vd * (cfg["dvd_pct"] / 100.0)
                lines.append(_tol_line("TABB", s_front, 0, -dvd, dvd))
        except Exception:
            pass

    return lines


def save_zemax_extended(
    optic: Any,
    filepath: str,
    *,
    encoding: str = "utf-16",
    surface_meta: Optional[dict[int, dict[str, Any]]] = None,
    ray_aiming_mode: Optional[str] = None,
    mce_data: Optional[dict[str, Any]] = None,
    mfe_lines: Optional[Sequence[str]] = None,
    tol_lines: Optional[Sequence[str]] = None,
    version_header: Optional[str] = None,
    enforce_convex_zero_step: bool = True,
) -> dict[str, Any]:
    """Export an Optiland ``Optic`` to ``.zmx`` with ``DGRATING``, ``VERS 231205``,
    zero-convex-step ``DIAM/MEMA`` policy, ``COAT``/``RAIM``, native Merit Function
    (MFE), native Tolerance Data Editor (TDE ``TOL``/``TCMM``), and Multi-Configuration
    Editor (``MNUM``) support.
    """
    register_zmx_grating_handler()
    from core.optics_kernel.fileio.zemax.writer.encoder import ZemaxFileEncoder
    from core.optics_kernel.fileio.zemax.writer.formatter import OpticToZemaxConverter

    class ExtendedOpticToZemaxConverter(OpticToZemaxConverter):
        def _resolve_geometry_type(self, surface: Any, output_idx: int) -> str:
            stype = getattr(surface, "surface_type", None)
            geom_str = str(surface.geometry)
            if stype == "grating" or geom_str in {"PlanarGrating", "StandardGrating"}:
                return "grating"
            return super()._resolve_geometry_type(surface, output_idx)

    model = ExtendedOpticToZemaxConverter(optic).convert()
    if version_header:
        model.version_header = str(version_header)
    if ray_aiming_mode:
        model.ray_aiming = str(ray_aiming_mode)
    if surface_meta:
        # Map Optiland surface indices onto encoded model surface indices when no
        # synthetic COORDBRK expansion shifted them.
        if len(model.surfaces) == len(optic.surfaces):
            for idx, meta in surface_meta.items():
                if idx in model.surfaces and isinstance(meta, dict):
                    if meta.get("mechanical_semi_diameter") is not None:
                        model.surfaces[idx]["MEMA"] = float(meta["mechanical_semi_diameter"])
                    if meta.get("coating"):
                        model.surfaces[idx]["COAT"] = str(meta["coating"])

    promoted_convex: list[int] = []
    if enforce_convex_zero_step:
        promoted_convex = _apply_convex_zero_step_policy(model)

    if mfe_lines:
        model.mfe_lines = [str(ln) for ln in mfe_lines if str(ln).strip()]
    if tol_lines:
        model.tol_lines = [str(ln) for ln in tol_lines if str(ln).strip()]
    if mce_data and int(mce_data.get("n_configs", 1) or 1) > 1:
        # Preserve MCE rows when surface indexing matches directly
        if len(model.surfaces) == len(optic.surfaces):
            model.mce_data = mce_data

    lines = ZemaxFileEncoder(model).encode()
    with open(filepath, "w", encoding=encoding) as fh:
        fh.write("\r\n".join(lines) + "\r\n")

    return {
        "convex_zero_step_surfaces": promoted_convex,
        "mfe_rows": len(model.mfe_lines or []),
        "tde_rows": len(model.tol_lines or []),
        "mce_configs": int(mce_data.get("n_configs", 1)) if (model.mce_data and isinstance(mce_data, dict)) else 1,
    }


def read_zmx_extended_metadata(filepath: str) -> dict[str, Any]:
    """Extract OpticStudio metadata not captured by core Optiland's ZMX reader:
    ``MEMA``, ``COAT``, ``COMM``, ``RAIM``, native ``MFE`` rows, native ``TDE``
    (``TOL``/``TCMM``) rows, and native ``MNUM`` MCE blocks.
    """
    try:
        with open(filepath, "rb") as fh:
            raw = fh.read()
    except OSError:
        return {"surface_meta": {}, "ray_aiming": None, "mce": None, "mfe_lines": [], "tol_lines": []}
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16", errors="replace")
    else:
        text = raw.decode("latin-1", errors="replace")

    surface_meta: dict[int, dict[str, Any]] = {}
    ray_aiming: Optional[str] = None
    cur_surf: Optional[int] = None
    has_coordbrk = False
    mce_n_configs = 1
    mce_active = 1
    mce_by_key: dict[tuple[str, int, int, int], dict[int, Any]] = {}
    mfe_lines: list[str] = []
    tol_lines: list[str] = []
    in_mce = False
    in_mfe = False
    in_tde = False

    _MCE_CODES = {"THIC", "CRVT", "RADI", "CONI", "SDIA", "GLSS", "APER", "WAVE", "XFIE", "YFIE", "PRAM", "TEMP"}
    _SURF_KEYS = {
        "SURF", "SSID", "COMM", "TYPE", "FIMP", "STOP", "CURV", "HIDE", "MIRR", "SLAB",
        "DISZ", "GLAS", "VDSZ", "DIAM", "MEMA", "POPS", "FLAP", "CLAP", "OBSC", "SQAP",
        "SQOB", "ELAP", "ELOB", "SPID", "OBDC", "COAT", "CONI", "PARM", "SCBD", "XDAT",
        "PZUP", "SCAT", "TOFF",
    }

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        is_indented = raw_line[:1] in {" ", "\t"}
        parts = line.split()
        cmd = parts[0].upper()

        if cmd == "SURF" and len(parts) >= 2:
            in_mce = False
            in_mfe = False
            in_tde = False
            try:
                cur_surf = int(parts[1])
            except ValueError:
                cur_surf = None
            continue
        if cmd == "MNUM" and len(parts) >= 2:
            in_mce = True
            in_mfe = False
            in_tde = False
            cur_surf = None
            try:
                mce_n_configs = int(parts[1])
                mce_active = int(parts[2]) if len(parts) >= 3 else 1
            except ValueError:
                mce_n_configs = 1
            continue
        if cmd in {"TOL", "TCMM"} and not is_indented:
            in_tde = True
            in_mfe = False
            in_mce = False
            cur_surf = None
            tol_lines.append(line)
            continue

        if in_mce:
            if cmd in _MCE_CODES and len(parts) >= 4:
                try:
                    p1 = int(parts[1])
                    cfg = int(parts[2])
                    p2 = int(parts[5]) if len(parts) >= 6 else 0
                    p3 = int(parts[6]) if len(parts) >= 7 else 0
                    if cmd == "GLSS":
                        val_str = ""
                        q1 = line.find('"')
                        q2 = line.rfind('"')
                        if q1 >= 0 and q2 > q1:
                            val_str = line[q1 + 1 : q2]
                        val: Any = val_str
                    else:
                        val = float(parts[3])
                    mce_by_key.setdefault((cmd, p1, p2, p3), {})[cfg] = val
                except ValueError:
                    pass
            continue

        if in_tde:
            if cmd in {"TOL", "TCMM"}:
                tol_lines.append(line)
            continue

        if cmd == "TYPE" and len(parts) >= 2 and parts[1].upper() == "COORDBRK":
            has_coordbrk = True
        elif cmd == "RAIM" and len(parts) >= 3:
            mode_code = parts[2]
            if mode_code == "2":
                ray_aiming = "iterative"
            elif mode_code == "1":
                ray_aiming = "paraxial"

        if cur_surf is not None:
            # Once we encounter a non-indented non-surface operand after SURF blocks,
            # OpticStudio's Merit Function Editor (MFE) block has begun.
            if not is_indented and cmd not in _SURF_KEYS:
                in_mfe = True
                cur_surf = None
                mfe_lines.append(line)
                continue
            if cmd == "MEMA" and len(parts) >= 2:
                try:
                    val_m = float(parts[1])
                    if val_m > 0:
                        surface_meta.setdefault(cur_surf, {})["mechanical_semi_diameter"] = val_m
                except ValueError:
                    pass
            elif cmd == "COAT" and len(parts) >= 2:
                surface_meta.setdefault(cur_surf, {})["coating"] = line[len(parts[0]):].strip()
            elif cmd == "COMM":
                comm_txt = line[len(parts[0]):].strip()
                if comm_txt:
                    surface_meta.setdefault(cur_surf, {})["comment"] = comm_txt
        elif in_mfe:
            mfe_lines.append(line)

    # Filter out lone empty OpticStudio placeholder "TOL TOFF ..."
    if len(tol_lines) == 1 and tol_lines[0].upper().startswith("TOL TOFF"):
        tol_lines = []

    mce_out: Optional[dict[str, Any]] = None
    if mce_n_configs > 1 and mce_by_key:
        rows = []
        for (code, p1, p2, p3), cfg_map in mce_by_key.items():
            if len(cfg_map) == mce_n_configs:
                rows.append({
                    "type": code,
                    "param1": p1,
                    "param2": p2,
                    "param3": p3,
                    "values": [cfg_map[c] for c in range(1, mce_n_configs + 1)],
                })
        if rows:
            mce_out = {
                "n_configs": mce_n_configs,
                "current_config": mce_active,
                "rows": rows,
            }

    return {
        "surface_meta": surface_meta,
        "ray_aiming": ray_aiming,
        "mce": mce_out,
        "mfe_lines": mfe_lines,
        "tol_lines": tol_lines,
        "has_coordbrk": has_coordbrk,
    }


def audit_zmx_opticstudio_readiness(filepath: str) -> dict[str, Any]:
    """Audit an exported ``.zmx`` file for OpticStudio 2024 R1.00 production readiness:
    1. ``VERS`` <= 231205 (prevents 'created by newer version' popup);
    2. Zero convex flat steps (all convex glass faces must satisfy ``DIAM == MEMA``);
    3. Non-empty native MFE block;
    4. Non-empty native TDE (``TOL``) block;
    5. Clean UTF-16 LE / CRLF formatting.
    """
    with open(filepath, "rb") as fh:
        raw = fh.read()
    is_utf16 = raw.startswith((b"\xff\xfe", b"\xfe\xff"))
    text = raw.decode("utf-16", errors="replace") if is_utf16 else raw.decode("latin-1", errors="replace")
    lines = text.splitlines()
    vers_line = lines[0].strip() if lines else ""
    vers_num = 0
    if vers_line.upper().startswith("VERS "):
        try:
            vers_num = int(vers_line.split()[1])
        except (ValueError, IndexError):
            vers_num = 0

    # Parse surfaces for convex-step audit
    surfs: dict[int, dict[str, Any]] = {}
    cur: Optional[int] = None
    for raw_ln in lines:
        ln = raw_ln.strip()
        if not ln:
            continue
        parts = ln.split()
        cmd = parts[0].upper()
        if cmd == "SURF" and len(parts) >= 2:
            try:
                cur = int(parts[1])
                surfs[cur] = {"curv": 0.0, "diam": None, "mema": None, "glas": ""}
            except ValueError:
                cur = None
        elif cur is not None:
            if cmd == "CURV" and len(parts) >= 2:
                try:
                    surfs[cur]["curv"] = float(parts[1])
                except ValueError:
                    pass
            elif cmd == "DIAM" and len(parts) >= 2:
                try:
                    surfs[cur]["diam"] = float(parts[1])
                except ValueError:
                    pass
            elif cmd == "MEMA" and len(parts) >= 2:
                try:
                    surfs[cur]["mema"] = float(parts[1])
                except ValueError:
                    pass
            elif cmd == "GLAS" and len(parts) >= 2:
                surfs[cur]["glas"] = parts[1].upper()
            elif cmd in {"MNUM", "TOL", "TCMM", "BLNK", "EFFL", "DMFS"} and raw_ln[:1] not in {" ", "\t"}:
                cur = None

    convex_step_surfaces: list[int] = []
    prop_sign = 1.0
    sorted_idx = sorted(surfs.keys())
    sign_at: dict[int, float] = {}
    for s_i in sorted_idx:
        sign_at[s_i] = prop_sign
        if surfs[s_i]["glas"] == "MIRROR":
            prop_sign *= -1.0

    for pos, s_i in enumerate(sorted_idx[:-1]):
        g = surfs[s_i]["glas"]
        if not g or g in {"AIR", "MIRROR"}:
            continue
        ps = sign_at[s_i]
        # Front convex
        if surfs[s_i]["curv"] * ps > 1e-9:
            d, m = surfs[s_i]["diam"], surfs[s_i]["mema"]
            if d is not None and m is not None and m > d + 0.05:
                convex_step_surfaces.append(s_i)
        # Rear convex (exiting glass to air)
        nxt = sorted_idx[pos + 1]
        gn = surfs[nxt]["glas"]
        if not gn or gn in {"AIR", "MIRROR"}:
            if surfs[nxt]["curv"] * ps < -1e-9:
                d, m = surfs[nxt]["diam"], surfs[nxt]["mema"]
                if d is not None and m is not None and m > d + 0.05:
                    convex_step_surfaces.append(nxt)

    meta = read_zmx_extended_metadata(filepath)
    has_mfe = len(meta.get("mfe_lines") or []) > 0
    has_tde = any(ln.upper().startswith("TOL ") for ln in (meta.get("tol_lines") or []))
    has_mce = meta.get("mce") is not None
    crlf_clean = ("\r\n" in text) and ("\n" not in text.replace("\r\n", ""))

    issues: list[str] = []
    if vers_num <= 0 or vers_num > 231205:
        issues.append(f"Incompatible VERS header '{vers_line}' (expected <= 231205 for OpticStudio 2024 R1).")
    if convex_step_surfaces:
        issues.append(
            f"Convex surface(s) {convex_step_surfaces} have DIAM < MEMA (causes OpticStudio flat step)."
        )
    if not has_mfe:
        issues.append("Merit Function Editor (MFE) block is empty.")
    if not has_tde:
        issues.append("Tolerance Data Editor (TDE) block is empty.")

    return {
        "passed": len(issues) == 0,
        "version_header": vers_line,
        "version_compatible": 0 < vers_num <= 231205,
        "is_utf16": is_utf16,
        "crlf_clean": crlf_clean,
        "convex_step_surfaces": convex_step_surfaces,
        "has_mfe": has_mfe,
        "mfe_rows": len(meta.get("mfe_lines") or []),
        "has_tde": has_tde,
        "tde_rows": len(meta.get("tol_lines") or []),
        "has_mce": has_mce,
        "issues": issues,
    }


def _upgrade_optic_agf_materials(optic: Any, agf_dirs: Optional[Sequence[str]]) -> None:
    """Upgrade parsed ``AGFMaterial`` instances on an Optic with ED/TD/IT data from local AGFs."""
    if not agf_dirs:
        return
    from core.optics_kernel.materials.agf import AGFMaterial, find_agf_catalog

    optiforge_agf_cls = get_optiforge_agf_material_class()
    catalog_cache: dict[str, dict[str, Any]] = {}
    instance_cache: dict[tuple[str, str], Any] = {}

    for idx in range(len(optic.surfaces) - 1):
        surf = optic.surfaces[idx]
        mat = getattr(surf, "material_post", None)
        if not isinstance(mat, AGFMaterial) or isinstance(mat, optiforge_agf_cls):
            continue
        catalog = getattr(mat, "catalog", None)
        if not catalog:
            continue
        cat_key = catalog.lower()
        if cat_key not in catalog_cache:
            cat_path = find_agf_catalog(catalog, list(agf_dirs))
            if cat_path:
                glasses = read_agf_extended(cat_path)
                catalog_cache[cat_key] = {k.lower(): v for k, v in glasses.items()}
            else:
                catalog_cache[cat_key] = {}

        ext_glass = catalog_cache[cat_key].get(mat.name.lower())
        if ext_glass is None:
            continue
        cache_key = (cat_key, ext_glass.name.lower())
        if cache_key not in instance_cache:
            instance_cache[cache_key] = make_optiforge_agf_material(ext_glass)
        optic.updater.set_material(instance_cache[cache_key], idx)


def load_zemax_extended(filepath: str, *, agf_dirs: Optional[Sequence[str]] = None) -> Any:
    """Load a Zemax ``.zmx`` file with ``DGRATING`` support and extended AGF thermal/IT data."""
    register_zmx_grating_handler()
    import core.optics_kernel.backend as be
    from core.optics_kernel.coordinate_system import CoordinateSystem
    from core.optics_kernel.fileio.zemax.reader.converter import ZemaxToOpticConverter

    class ExtendedZemaxToOpticConverter(ZemaxToOpticConverter):
        def _configure_surface_coefficients(self, data: dict[str, Any]) -> list[float] | None:
            if data.get("type") == "dgrating":
                return None
            return super()._configure_surface_coefficients(data)

        def _configure_surface(self, index: int, data: dict[str, Any]) -> None:
            if data.get("type") != "dgrating":
                super()._configure_surface(index, data)
                return
            lpu = float(data.get("param_0", 0.0))
            period = (1.0 / lpu) if lpu > 0.0 else float("inf")
            order = int(round(float(data.get("param_1", 0.0))))
            surface_params: dict[str, Any] = {
                "index": index,
                "surface_type": "grating",
                "radius": data.get("radius", float("inf")),
                "conic": data.get("conic", 0.0),
                "thickness": data.get("thickness"),
                "is_stop": data.get("is_stop", False),
                "material": data.get("material"),
                "grating_period": period,
                "grating_order": order,
                "groove_orientation_angle": 0.0,
            }
            if data.get("aperture") is not None:
                surface_params["aperture"] = data["aperture"]
            self.optic.surfaces.add(**surface_params)

        def _add_surface_with_current_cs(self, surf: dict[str, Any], surf_idx: int) -> None:
            if surf.get("type") != "dgrating":
                super()._add_surface_with_current_cs(surf, surf_idx)
                return
            translation, _ = self.current_cs.get_effective_transform()
            rx_, ry_, rz_ = self.current_cs.get_effective_rotation_euler()
            lpu = float(surf.get("param_0", 0.0))
            period = (1.0 / lpu) if lpu > 0.0 else float("inf")
            order = int(round(float(surf.get("param_1", 0.0))))
            surface_params: dict[str, Any] = {
                "index": surf_idx,
                "surface_type": "grating",
                "radius": surf.get("radius", float("inf")),
                "conic": surf.get("conic", 0.0),
                "is_stop": surf.get("is_stop", False),
                "material": surf.get("material"),
                "grating_period": period,
                "grating_order": order,
                "groove_orientation_angle": 0.0,
            }
            if surf.get("aperture") is not None:
                surface_params["aperture"] = surf["aperture"]

            thickness = surf.get("thickness", 0.0)
            if be.isinf(float(thickness)):
                surface_params["thickness"] = thickness
                surface_params.update({"rx": float(rx_), "ry": float(ry_), "rz": float(rz_)})
            else:
                surface_params.update(
                    {
                        "x": float(translation[0]),
                        "y": float(translation[1]),
                        "z": float(translation[2]),
                        "rx": float(rx_),
                        "ry": float(ry_),
                        "rz": float(rz_),
                    }
                )
            self.optic.surfaces.add(**surface_params)

            dt = surf.get("thickness", 0.0)
            if not be.isinf(dt):
                self.current_cs = CoordinateSystem(
                    x=0.0,
                    y=0.0,
                    z=dt,
                    reference_cs=self.current_cs,
                )

    optic = ExtendedZemaxToOpticConverter({}, agf_dirs=list(agf_dirs) if agf_dirs else None).read(filepath)
    _upgrade_optic_agf_materials(optic, agf_dirs)
    return optic
