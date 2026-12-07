"""Zero-dependency pure-Python ISO-10303-21 STEP AP214 optical B-Rep + ray exporter.

Generates watertight ``MANIFOLD_SOLID_BREP`` rotational optical solids
(``PLANE``, ``SPHERICAL_SURFACE``, ``CYLINDRICAL_SURFACE``, and
``B_SPLINE_SURFACE_WITH_KNOTS`` for conic/asphere faces), preserves concave-only
flat mounting lands without clipping convex faces, assigns distinct non-white
optical glass colors, optionally exports 3D traced ray ``POLYLINE`` curves, and
validates every exported file via ``sanitize_and_validate_step_file``.
"""

from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_GLASS_PALETTE: Tuple[Tuple[float, float, float], ...] = (
    (0.35, 0.72, 0.92),
    (0.88, 0.62, 0.28),
    (0.42, 0.80, 0.56),
    (0.68, 0.52, 0.88),
    (0.90, 0.45, 0.48),
    (0.28, 0.75, 0.78),
)

_RAY_PALETTE: Tuple[Tuple[float, float, float], ...] = (
    (0.92, 0.22, 0.22),
    (0.15, 0.72, 0.30),
    (0.18, 0.45, 0.92),
    (0.90, 0.55, 0.12),
    (0.68, 0.22, 0.82),
)

_NON_GLASS = {
    "",
    "air",
    "mirror",
    "water",
    "h2o",
    "pure_water",
    "oil",
    "immersion_oil",
    "glycerol",
    "glycerin",
    "vacuum",
    "none",
}


def _ascii(text: str) -> str:
    cleaned = "".join(ch if 32 <= ord(ch) <= 126 else "_" for ch in str(text or "OptiForge"))
    cleaned = cleaned.replace("'", "''").strip()
    return cleaned or "OptiForge"


def _fmt(val: float) -> str:
    v = 0.0 if abs(float(val)) < 1e-13 else float(val)
    s = f"{v:.9f}".rstrip("0").rstrip(".")
    return f"{s}." if "." not in s and "E" not in s and "e" not in s else s


def _sag_value(radius: float, conic: float, y: float, coeffs: Sequence[float] = ()) -> float:
    c = 0.0 if (radius == 0.0 or math.isinf(radius) or abs(radius) > 1e10) else (1.0 / float(radius))
    r2 = float(y) ** 2
    z = 0.0
    if c != 0.0:
        arg = 1.0 - (1.0 + float(conic)) * (c ** 2) * r2
        if arg <= 0.0:
            raise ValueError(f"Surface sag domain exceeded at r={y} (R={radius}, conic={conic}).")
        z = (c * r2) / (1.0 + math.sqrt(arg))
    for k_idx, coef in enumerate(coeffs):
        if coef:
            z += float(coef) * (r2 ** (k_idx + 2))
    return z


class _StepBuilder:
    def __init__(self, system_name: str = "OptiForgeSystem"):
        self.system_name = _ascii(system_name)
        self._entities: List[str] = []

    def add(self, body: str) -> int:
        eid = len(self._entities) + 1
        self._entities.append(f"#{eid}={body};")
        return eid

    def point(self, x: float, y: float, z: float, name: str = "") -> int:
        return self.add(f"CARTESIAN_POINT('{_ascii(name)}',({_fmt(x)},{_fmt(y)},{_fmt(z)}))")

    def direction(self, dx: float, dy: float, dz: float, name: str = "") -> int:
        norm = math.sqrt(dx * dx + dy * dy + dz * dz) or 1.0
        return self.add(f"DIRECTION('{_ascii(name)}',({_fmt(dx / norm)},{_fmt(dy / norm)},{_fmt(dz / norm)}))")

    def axis2(self, pt: int, z_dir: int, x_dir: int, name: str = "") -> int:
        return self.add(f"AXIS2_PLACEMENT_3D('{_ascii(name)}',#{pt},#{z_dir},#{x_dir})")

    def style_item(self, geom_eid: int, rgb: Tuple[float, float, float], name: str = "") -> int:
        col = self.add(f"COLOUR_RGB('{_ascii(name)}',{_fmt(rgb[0])},{_fmt(rgb[1])},{_fmt(rgb[2])})")
        fill_col = self.add(f"FILL_AREA_STYLE_COLOUR('',#{col})")
        fill = self.add(f"FILL_AREA_STYLE('',(#{fill_col}))")
        side = self.add(f"SURFACE_STYLE_FILL_AREA(#{fill})")
        usage = self.add(f"SURFACE_STYLE_USAGE(.BOTH.,#{side})")
        psa = self.add(f"PRESENTATION_STYLE_ASSIGNMENT((#{usage}))")
        return self.add(f"STYLED_ITEM('{_ascii(name)}',(#{psa}),#{geom_eid})")

    def curve_style_item(self, geom_eid: int, rgb: Tuple[float, float, float], name: str = "") -> int:
        col = self.add(f"COLOUR_RGB('{_ascii(name)}',{_fmt(rgb[0])},{_fmt(rgb[1])},{_fmt(rgb[2])})")
        cstyle = self.add(f"CURVE_STYLE('',#{col},POSITIVE_LENGTH_MEASURE(0.1),#{col})" if False else f"CURVE_STYLE('',$,POSITIVE_LENGTH_MEASURE(0.1),#{col})")
        # Use CURVE_STYLE with DRAUGHTING_PRE_DEFINED / FILL style or direct COLOUR_RGB reference cleanly
        psa = self.add(f"PRESENTATION_STYLE_ASSIGNMENT((#{cstyle}))")
        return self.add(f"STYLED_ITEM('{_ascii(name)}',(#{psa}),#{geom_eid})")

    def render(self, filename: str) -> str:
        header = "\n".join(
            [
                "ISO-10303-21;",
                "HEADER;",
                "FILE_DESCRIPTION(('OptiForge Optical System AP214'),'2;1');",
                f"FILE_NAME('{_ascii(filename)}','2026-12-07T00:00:00+08:00',('OptiForge'),('OptiForge'),'OptiForge AP214 Exporter','OptiForge','');",
                "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));",
                "ENDSEC;",
                "DATA;",
            ]
        )
        return "\n".join([header, *self._entities, "ENDSEC;", "END-ISO-10303-21;", ""])


def _emit_cubic_bspline_cap(
    sb: _StepBuilder,
    z_vertex: float,
    radius: float,
    conic: float,
    coeffs: Sequence[float],
    r_max: float,
    xp_dir: int,
    zp_dir: int,
) -> int:
    """Emit a bicubic B_SPLINE_SURFACE_WITH_KNOTS approximating a conic/asphere circular cap."""
    n_u = 7
    n_v = 9
    grid_pts: List[List[int]] = []
    for iu in range(n_u):
        u_frac = iu / (n_u - 1)
        r_val = u_frac * float(r_max)
        z_val = z_vertex + _sag_value(radius, conic, r_val, coeffs)
        row_pts: List[int] = []
        for iv in range(n_v):
            theta = (2.0 * math.pi * iv) / (n_v - 1)
            row_pts.append(sb.point(r_val * math.cos(theta), r_val * math.sin(theta), z_val))
        grid_pts.append(row_pts)

    rows_str = ",".join("(" + ",".join(f"#{pid}" for pid in row) + ")" for row in grid_pts)
    # Clamped cubic knots: deg=3, 4 interior steps -> mults (4,1,1,1,4) for u, (4,1,1,1,1,1,4) for v
    u_mults = "(4,1,1,1,4)"
    u_knots = "(0.,0.25,0.5,0.75,1.)"
    v_mults = "(4,1,1,1,1,1,4)"
    v_knots = "(0.,0.166666667,0.333333333,0.5,0.666666667,0.833333333,1.)"
    return sb.add(
        f"B_SPLINE_SURFACE_WITH_KNOTS('',3,3,({rows_str}),.UNSPECIFIED.,.F.,.T.,.F.,"
        f"{u_mults},{v_mults},{u_knots},{v_knots},.UNSPECIFIED.)"
    )


def _add_optical_face(
    sb: _StepBuilder,
    *,
    is_front: bool,
    z_vertex: float,
    radius: float,
    conic: float,
    coeffs: Sequence[float],
    r_ca: float,
    r_od: float,
    xp_dir: int,
    zp_dir: int,
    zm_dir: int,
) -> Tuple[int, List[int], float]:
    """Add front or rear optical face (plus concave-only flat land if applicable).

    Returns ``(outer_edge_curve_id, [face_ids], rim_z)``.
    """
    is_flat = (radius == 0.0 or math.isinf(radius) or abs(radius) > 1e10) and abs(conic) < 1e-12 and not any(abs(c) > 1e-18 for c in coeffs)
    is_concave = (radius < -1e-9) if is_front else (radius > 1e-9)
    has_flat_land = is_concave and (r_ca > 0.0) and (r_ca < r_od - 0.1)
    r_opt = r_ca if has_flat_land else r_od
    z_edge = z_vertex + _sag_value(radius, conic, r_opt, coeffs)

    # Circle edge at r_opt
    pt_opt_c = sb.point(0.0, 0.0, z_edge)
    ax_opt = sb.axis2(pt_opt_c, zp_dir, xp_dir)
    circ_opt = sb.add(f"CIRCLE('',#{ax_opt},{_fmt(r_opt)})")
    v_opt = sb.add(f"VERTEX_POINT('',#{sb.point(r_opt, 0.0, z_edge)})")
    ec_opt = sb.add(f"EDGE_CURVE('',#{v_opt},#{v_opt},#{circ_opt},.T.)")
    oe_opt = sb.add(f"ORIENTED_EDGE('',*,*,#{ec_opt},.T.)")
    loop_opt = sb.add(f"EDGE_LOOP('',(#{oe_opt}))")
    bound_opt = sb.add(f"FACE_OUTER_BOUND('',#{loop_opt},.T.)")

    if is_flat:
        norm_dir = zm_dir if is_front else zp_dir
        ax_plane = sb.axis2(sb.point(0.0, 0.0, z_vertex), norm_dir, xp_dir)
        surf_id = sb.add(f"PLANE('',#{ax_plane})")
        same_sense = ".T."
    elif abs(conic) < 1e-12 and not any(abs(c) > 1e-18 for c in coeffs):
        z_center = z_vertex + float(radius)
        ax_sph = sb.axis2(sb.point(0.0, 0.0, z_center), zp_dir, xp_dir)
        surf_id = sb.add(f"SPHERICAL_SURFACE('',#{ax_sph},{_fmt(abs(float(radius)))})")
        if is_front:
            same_sense = ".T." if radius > 0 else ".F."
        else:
            same_sense = ".T." if radius < 0 else ".F."
    else:
        surf_id = _emit_cubic_bspline_cap(sb, z_vertex, radius, conic, coeffs, r_opt, xp_dir, zp_dir)
        same_sense = ".F." if is_front else ".T."

    opt_face = sb.add(f"ADVANCED_FACE('',(#{bound_opt}),#{surf_id},{same_sense})")
    faces = [opt_face]

    if not has_flat_land:
        return ec_opt, faces, z_edge

    # Concave-only flat mounting land from r_ca out to r_od
    pt_od_c = sb.point(0.0, 0.0, z_edge)
    ax_od = sb.axis2(pt_od_c, zp_dir, xp_dir)
    circ_od = sb.add(f"CIRCLE('',#{ax_od},{_fmt(r_od)})")
    v_od = sb.add(f"VERTEX_POINT('',#{sb.point(r_od, 0.0, z_edge)})")
    ec_od = sb.add(f"EDGE_CURVE('',#{v_od},#{v_od},#{circ_od},.T.)")

    oe_outer = sb.add(f"ORIENTED_EDGE('',*,*,#{ec_od},.T.)")
    oe_inner = sb.add(f"ORIENTED_EDGE('',*,*,#{ec_opt},.F.)")
    loop_outer = sb.add(f"EDGE_LOOP('',(#{oe_outer}))")
    loop_inner = sb.add(f"EDGE_LOOP('',(#{oe_inner}))")
    b_outer = sb.add(f"FACE_OUTER_BOUND('',#{loop_outer},.T.)")
    b_inner = sb.add(f"FACE_BOUND('',#{loop_inner},.T.)")
    norm_land = zm_dir if is_front else zp_dir
    ax_land = sb.axis2(sb.point(0.0, 0.0, z_edge), norm_land, xp_dir)
    plane_land = sb.add(f"PLANE('',#{ax_land})")
    faces.append(sb.add(f"ADVANCED_FACE('',(#{b_outer},#{b_inner}),#{plane_land},.T.)"))
    return ec_od, faces, z_edge


def _add_lens_solid(
    sb: _StepBuilder,
    *,
    name: str,
    z_front: float,
    z_rear: float,
    r_front: float,
    k_front: float,
    coeffs_front: Sequence[float],
    r_rear: float,
    k_rear: float,
    coeffs_rear: Sequence[float],
    r_ca_front: float,
    r_ca_rear: float,
    r_od: float,
    xp_dir: int,
    zp_dir: int,
    zm_dir: int,
    rgb: Tuple[float, float, float],
) -> Tuple[int, int]:
    """Emit one closed ``MANIFOLD_SOLID_BREP`` lens solid + style item."""
    ec_f, faces_f, z_e1 = _add_optical_face(
        sb,
        is_front=True,
        z_vertex=z_front,
        radius=r_front,
        conic=k_front,
        coeffs=coeffs_front,
        r_ca=r_ca_front,
        r_od=r_od,
        xp_dir=xp_dir,
        zp_dir=zp_dir,
        zm_dir=zm_dir,
    )
    ec_r, faces_r, z_e2 = _add_optical_face(
        sb,
        is_front=False,
        z_vertex=z_rear,
        radius=r_rear,
        conic=k_rear,
        coeffs=coeffs_rear,
        r_ca=r_ca_rear,
        r_od=r_od,
        xp_dir=xp_dir,
        zp_dir=zp_dir,
        zm_dir=zm_dir,
    )
    if z_e2 <= z_e1 + 1e-6:
        raise ValueError(
            f"Lens '{name}' has non-positive edge thickness ({z_e2 - z_e1:.4f} mm) at r_od={r_od:.3f} mm."
        )

    # Cylindrical rim joining ec_f and ec_r
    p1 = sb.point(r_od, 0.0, z_e1)
    p2 = sb.point(r_od, 0.0, z_e2)
    v1 = sb.add(f"VERTEX_POINT('',#{p1})")
    v2 = sb.add(f"VERTEX_POINT('',#{p2})")
    seam_vec = sb.add(f"VECTOR('',#{zp_dir},1.)")
    seam_line = sb.add(f"LINE('',#{p1},#{seam_vec})")
    ec_seam = sb.add(f"EDGE_CURVE('',#{v1},#{v2},#{seam_line},.T.)")

    oe1 = sb.add(f"ORIENTED_EDGE('',*,*,#{ec_f},.T.)")
    oe2 = sb.add(f"ORIENTED_EDGE('',*,*,#{ec_seam},.T.)")
    oe3 = sb.add(f"ORIENTED_EDGE('',*,*,#{ec_r},.F.)")
    oe4 = sb.add(f"ORIENTED_EDGE('',*,*,#{ec_seam},.F.)")
    rim_loop = sb.add(f"EDGE_LOOP('',(#{oe1},#{oe2},#{oe3},#{oe4}))")
    rim_bound = sb.add(f"FACE_OUTER_BOUND('',#{rim_loop},.T.)")
    ax_cyl = sb.axis2(sb.point(0.0, 0.0, z_e1), zp_dir, xp_dir)
    cyl_surf = sb.add(f"CYLINDRICAL_SURFACE('',#{ax_cyl},{_fmt(r_od)})")
    rim_face = sb.add(f"ADVANCED_FACE('',(#{rim_bound}),#{cyl_surf},.T.)")

    all_faces = faces_f + [rim_face] + faces_r
    shell = sb.add("CLOSED_SHELL('',(" + ",".join(f"#{fid}" for fid in all_faces) + "))")
    solid = sb.add(f"MANIFOLD_SOLID_BREP('{_ascii(name)}',#{shell})")
    styled = sb.style_item(solid, rgb, name=name)
    return solid, styled


def _extract_glass_components(surfaces: Sequence[Dict[str, Any]], od_source: str = "standard") -> List[Dict[str, Any]]:
    comps: List[Dict[str, Any]] = []
    z_cursor = 0.0
    for idx in range(1, len(surfaces) - 1):
        s = surfaces[idx]
        mat = str(s.get("material") or "").strip()
        thick = float(s.get("thickness", 0.0) or 0.0)
        if mat.lower() not in _NON_GLASS and idx + 1 < len(surfaces):
            s_next = surfaces[idx + 1]
            sd_f = float(s.get("semi_diameter", 0.0) or 0.0)
            sd_r = float(s_next.get("semi_diameter", 0.0) or 0.0)
            msd_f = float(s.get("mechanical_semi_diameter") or sd_f)
            msd_r = float(s_next.get("mechanical_semi_diameter") or sd_r)
            if od_source == "model":
                r_od = max(sd_f, sd_r, msd_f, msd_r)
            else:
                r_od = max(sd_f, sd_r)
            if r_od <= 0.0:
                r_od = 10.0
            comps.append(
                {
                    "name": f"Lens_S{idx}_{mat}",
                    "material": mat,
                    "z_front": z_cursor,
                    "z_rear": z_cursor + thick,
                    "r_front": float(s.get("radius", float("inf"))),
                    "k_front": float(s.get("conic", 0.0) or 0.0),
                    "coeffs_front": list((s.get("params") or {}).get("coefficients") or ()),
                    "r_rear": float(s_next.get("radius", float("inf"))),
                    "k_rear": float(s_next.get("conic", 0.0) or 0.0),
                    "coeffs_rear": list((s_next.get("params") or {}).get("coefficients") or ()),
                    "r_ca_front": sd_f if sd_f > 0 else r_od,
                    "r_ca_rear": sd_r if sd_r > 0 else r_od,
                    "r_od": r_od,
                }
            )
        if math.isfinite(thick):
            z_cursor += thick
    return comps


def export_optical_system_to_step(
    surfaces: Sequence[Dict[str, Any]],
    filepath: str,
    *,
    system_name: str = "OptiForgeSystem",
    od_source: str = "standard",
    rays: Optional[Sequence[Dict[str, Any]]] = None,
    validate: bool = True,
) -> Dict[str, Any]:
    """Export sequential glass elements (and optional 3D traced rays) as strict STEP AP214."""
    from tools.cad_export_tools import sanitize_and_validate_step_file

    comps = _extract_glass_components(surfaces, od_source=od_source)
    if not comps:
        return {"status": "error", "code": "NO_GLASS_ELEMENTS", "message": "No refractive glass elements found to export."}

    out_path = Path(filepath).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    sb = _StepBuilder(system_name=system_name)
    app_ctx = sb.add("APPLICATION_CONTEXT('automotive design')")
    sb.add(f"APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2000,#{app_ctx})")
    prod_ctx = sb.add(f"PRODUCT_CONTEXT('',#{app_ctx},'mechanical')")
    prod = sb.add(f"PRODUCT('{_ascii(system_name)}','{_ascii(system_name)}','',(#{prod_ctx}))")
    pdf = sb.add(f"PRODUCT_DEFINITION_FORMATION('','',#{prod})")
    pdc = sb.add(f"PRODUCT_DEFINITION_CONTEXT('part definition',#{app_ctx},'design')")
    pd = sb.add(f"PRODUCT_DEFINITION('design','',#{pdf},#{pdc})")
    pds = sb.add(f"PRODUCT_DEFINITION_SHAPE('','',#{pd})")

    len_u = sb.add("(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.))")
    ang_u = sb.add("(NAMED_UNIT(*) PLANE_ANGLE_UNIT() SI_UNIT($,.RADIAN.))")
    sol_u = sb.add("(NAMED_UNIT(*) SOLID_ANGLE_UNIT() SI_UNIT($,.STERADIAN.))")
    unc = sb.add(f"UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-6),#{len_u},'distance_accuracy_value','confusion accuracy')")
    grc = sb.add(
        f"(GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#{unc})) "
        f"GLOBAL_UNIT_ASSIGNED_CONTEXT((#{len_u},#{ang_u},#{sol_u})) REPRESENTATION_CONTEXT('3D','optical'))"
    )

    p0 = sb.point(0.0, 0.0, 0.0, "origin")
    zp = sb.direction(0.0, 0.0, 1.0, "Z")
    zm = sb.direction(0.0, 0.0, -1.0, "-Z")
    xp = sb.direction(1.0, 0.0, 0.0, "X")
    origin_ax = sb.axis2(p0, zp, xp, "root_axis")

    solids: List[int] = []
    styled_items: List[int] = []
    for idx, comp in enumerate(comps):
        rgb = _GLASS_PALETTE[idx % len(_GLASS_PALETTE)]
        solid_id, styled_id = _add_lens_solid(
            sb,
            name=comp["name"],
            z_front=comp["z_front"],
            z_rear=comp["z_rear"],
            r_front=comp["r_front"],
            k_front=comp["k_front"],
            coeffs_front=comp["coeffs_front"],
            r_rear=comp["r_rear"],
            k_rear=comp["k_rear"],
            coeffs_rear=comp["coeffs_rear"],
            r_ca_front=comp["r_ca_front"],
            r_ca_rear=comp["r_ca_rear"],
            r_od=comp["r_od"],
            xp_dir=xp,
            zp_dir=zp,
            zm_dir=zm,
            rgb=rgb,
        )
        solids.append(solid_id)
        styled_items.append(styled_id)

    ray_count = 0
    geom_items = [origin_ax, *solids]
    if rays:
        poly_ids: List[int] = []
        for r_idx, ray in enumerate(rays):
            pts = ray.get("points") or []
            if len(pts) < 2:
                continue
            pt_eids = [sb.point(float(p["xyz"][0]), float(p["xyz"][1]), float(p["xyz"][2])) for p in pts]
            poly = sb.add(f"POLYLINE('Ray_{r_idx}',(" + ",".join(f"#{pid}" for pid in pt_eids) + "))")
            poly_ids.append(poly)
            ray_count += 1
        if poly_ids:
            gset = sb.add("GEOMETRIC_CURVE_SET('RayBundle',(" + ",".join(f"#{pid}" for pid in poly_ids) + "))")
            geom_items.append(gset)

    shape_repr = sb.add(
        f"ADVANCED_BREP_SHAPE_REPRESENTATION('{_ascii(system_name)}',("
        + ",".join(f"#{gid}" for gid in geom_items)
        + f"),#{grc})"
    )
    sb.add(f"SHAPE_DEFINITION_REPRESENTATION(#{pds},#{shape_repr})")
    sb.add(
        f"MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',("
        + ",".join(f"#{sid}" for sid in styled_items)
        + f"),#{grc})"
    )

    out_path.write_text(sb.render(out_path.name), encoding="ascii")

    validation = None
    if validate:
        validation = sanitize_and_validate_step_file(
            str(out_path),
            expected_breps=len(solids),
            require_ap214=True,
            require_non_white_colors=True,
            min_unique_colors=1,
        )

    return {
        "status": "success",
        "engine": "optiland_step",
        "filepath": str(out_path),
        "solid_count": len(solids),
        "ray_count": ray_count,
        "validation": validation,
    }
