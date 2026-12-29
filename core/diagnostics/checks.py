"""Engine-neutral declarative diagnostic checks operating on prescription snapshots.

Inspired by Optiland's MIT-licensed ``optiland.diagnostics`` pattern: every check is a
pure, read-only function taking a normalized optical model dict and returning zero or
more ``Diagnostic`` objects. Constants and manufacturing formulas come directly from
``domain.zemax_rules.OpticalRuleCheck`` so rules never drift across engines.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, List

from core.diagnostics.report import Diagnostic, DiagnosticReport, Severity
from core.epoch import evaluation_epoch
from core.optics_math import surface_sag
from domain.zemax_rules import OpticalRuleCheck

SystemCheck = Callable[[Dict[str, Any]], List[Diagnostic]]

_RULES = OpticalRuleCheck()
_GRATING_SURFACE_TYPES = {"DiffractionGrating", "PlaneGrating", "StandardGrating"}


def _f(value: Any) -> float:
    if isinstance(value, str):
        cleaned = value.strip().lower()
        if cleaned in {"inf", "+inf", "infinity", "+infinity"}:
            return float("inf")
        if cleaned in {"-inf", "-infinity"}:
            return float("-inf")
    try:
        out = float(value)
    except (TypeError, ValueError):
        return float("nan")
    return out


def _finite(value: Any) -> float:
    out = _f(value)
    return out if math.isfinite(out) else float("nan")


def _normalize_model(snapshot_or_model: Dict[str, Any]) -> Dict[str, Any]:
    if "model" in snapshot_or_model and isinstance(snapshot_or_model["model"], dict):
        return snapshot_or_model["model"]
    return snapshot_or_model


def check_aperture_blockage(model: Dict[str, Any]) -> List[Diagnostic]:
    """OFG001: No interior physical optical surface may have semi-diameter < 0.01."""
    surfaces = model.get("surfaces") or []
    findings: List[Diagnostic] = []
    for pos, surf in enumerate(surfaces):
        if pos == 0 or pos == len(surfaces) - 1:
            continue
        idx = int(surf.get("index", pos))
        surf_type = str(surf.get("type", "Standard")).split(".")[-1]
        if surf_type in ("CoordinateBreak", "Null"):
            continue
        sd = _f(surf.get("semi_diameter", 0.0))
        if not math.isfinite(sd) or sd < 0.01:
            comment = str(surf.get("comment") or "unnamed")
            findings.append(
                Diagnostic(
                    code="OFG001",
                    severity=Severity.CRITICAL,
                    gate="aperture_blockage",
                    surface_index=idx,
                    message=(
                        f"Surface {idx} ({comment}, type={surf_type}) has "
                        f"SemiDiameter={sd:.4f} -> will block all rays."
                    ),
                    fix=f"Set semi_diameter > 0 on surface {idx} or enable automatic aperture sizing.",
                )
            )
    return findings


def check_mirror_material(model: Dict[str, Any]) -> List[Diagnostic]:
    """OFG002: Reflective comment surfaces must use Material='MIRROR'."""
    surfaces = model.get("surfaces") or []
    findings: List[Diagnostic] = []
    for pos, surf in enumerate(surfaces):
        if pos == 0 or pos == len(surfaces) - 1:
            continue
        idx = int(surf.get("index", pos))
        comment = str(surf.get("comment") or "")
        comment_lower = comment.lower()
        material = str(surf.get("material") or "").strip().upper()
        if any(kw in comment_lower for kw in ("mirror", "reflect")):
            if material not in ("MIRROR", ""):
                findings.append(
                    Diagnostic(
                        code="OFG002",
                        severity=Severity.CRITICAL,
                        gate="mirror_material",
                        surface_index=idx,
                        message=(
                            f"Surface {idx} ({comment}) is labeled as reflective but "
                            f"Material={material} (not MIRROR). Rays will refract instead of reflect."
                        ),
                        fix=f"Set material='MIRROR' on surface {idx}.",
                    )
                )
    return findings


def check_fold_sign_consistency(model: Dict[str, Any]) -> List[Diagnostic]:
    """OFG003: Thickness signs must flip after every reflecting surface."""
    surfaces = model.get("surfaces") or []
    findings: List[Diagnostic] = []
    reflected = False
    for pos, surf in enumerate(surfaces):
        if pos == 0:
            continue
        idx = int(surf.get("index", pos))
        surf_type = str(surf.get("type", "Standard")).split(".")[-1]
        material = str(surf.get("material") or "").strip().upper()
        is_mirror = material == "MIRROR" or "Mirror" in surf_type
        if is_mirror:
            reflected = not reflected
        thickness = _finite(surf.get("thickness"))
        if not math.isfinite(thickness) or thickness == 0.0:
            continue
        comment = str(surf.get("comment") or surf_type)
        if reflected and thickness > 0:
            findings.append(
                Diagnostic(
                    code="OFG003",
                    severity=Severity.WARNING,
                    gate="fold_sign_consistency",
                    surface_index=idx,
                    message=(
                        f"Surface {idx} ({comment}) has thickness {thickness:+.3f} after a "
                        f"reflection: the beam has reversed, so sequential thickness must be negative."
                    ),
                    fix=f"Negate thickness on surface {idx} or rebuild using fold-mirror tool.",
                )
            )
        elif not reflected and thickness < 0:
            findings.append(
                Diagnostic(
                    code="OFG003",
                    severity=Severity.WARNING,
                    gate="fold_sign_consistency",
                    surface_index=idx,
                    message=(
                        f"Surface {idx} ({comment}) has negative thickness {thickness:+.3f} "
                        f"with no preceding mirror."
                    ),
                    fix=f"Verify mirror material/sign parity before surface {idx}.",
                )
            )
    return findings


def check_grating_surface(model: Dict[str, Any]) -> List[Diagnostic]:
    """OFG004: Surfaces described as a grating must be modeled as a grating type."""
    surfaces = model.get("surfaces") or []
    findings: List[Diagnostic] = []
    for pos, surf in enumerate(surfaces):
        if pos == 0 or pos == len(surfaces) - 1:
            continue
        idx = int(surf.get("index", pos))
        comment = str(surf.get("comment") or "")
        if "grating" not in comment.lower() and "diffract" not in comment.lower():
            continue
        surf_type = str(surf.get("type", "Standard")).split(".")[-1]
        if surf_type not in _GRATING_SURFACE_TYPES and "Grating" not in surf_type:
            findings.append(
                Diagnostic(
                    code="OFG004",
                    severity=Severity.CRITICAL,
                    gate="grating_surface",
                    surface_index=idx,
                    message=(
                        f"Surface {idx} ({comment}) is described as a grating but its Type is "
                        f"{surf_type}, so it produces zero dispersion."
                    ),
                    fix=f"Set surface {idx} type to DiffractionGrating / PlaneGrating with lines/um and order.",
                )
            )
    return findings


def check_system_aperture(model: Dict[str, Any]) -> List[Diagnostic]:
    """OFG005: System aperture must be defined and positive (unless FloatByStopSize)."""
    settings = model.get("settings") or model.get("general") or {}
    ap_type = str(settings.get("aperture_type") or "").split(".")[-1]
    ap_val = _finite(settings.get("aperture_value"))
    if ap_type == "FloatByStopSize":
        return []
    if not ap_type or ap_type == "None" or not math.isfinite(ap_val) or ap_val <= 0:
        return [
            Diagnostic(
                code="OFG005",
                severity=Severity.CRITICAL,
                gate="system_aperture",
                message="System aperture is not set or non-positive. Raytrace cannot proceed.",
                fix="Define EPD, ImageSpaceFNum, ObjectSpaceNA, or FloatByStopSize with positive aperture.",
            )
        ]
    return []


def check_wavelengths_defined(model: Dict[str, Any]) -> List[Diagnostic]:
    """OFG006: At least one positive wavelength must be defined."""
    waves = model.get("wavelengths") or []
    if not waves:
        return [
            Diagnostic(
                code="OFG006",
                severity=Severity.CRITICAL,
                gate="wavelengths_defined",
                message="No wavelengths defined. At least one wavelength is required for raytrace.",
                fix="Set at least one wavelength (e.g. 0.55 um, weight=1.0).",
            )
        ]
    for w in waves:
        val = _finite(w.get("wavelength_um"))
        if not math.isfinite(val) or val <= 0:
            return [
                Diagnostic(
                    code="OFG006",
                    severity=Severity.CRITICAL,
                    gate="wavelengths_defined",
                    message=f"Invalid wavelength entry: {w}.",
                    fix="Ensure all wavelength_um values are finite and positive.",
                )
            ]
    return []


def check_image_surface_thickness(model: Dict[str, Any]) -> List[Diagnostic]:
    """OFG007: Image surface thickness should be 0 when finite and fixed."""
    surfaces = model.get("surfaces") or []
    if len(surfaces) < 2:
        return []
    img = surfaces[-1]
    idx = int(img.get("index", len(surfaces) - 1))
    thickness = _finite(img.get("thickness"))
    solve = str(img.get("thickness_solve") or "Fixed")
    if math.isfinite(thickness) and abs(thickness) > 0.001 and solve == "Fixed":
        return [
            Diagnostic(
                code="OFG007",
                severity=Severity.WARNING,
                gate="image_surface_thickness",
                surface_index=idx,
                message=(
                    f"Image surface (#{idx}) has non-zero thickness ({thickness:.4f}). "
                    f"Should be 0 for a final image plane."
                ),
                fix=f"Set thickness=0.0 on image surface #{idx}.",
            )
        ]
    return []


def check_manufacturability(model: Dict[str, Any]) -> List[Diagnostic]:
    """OFG008: Shop-floor DFM checks (knife-edge, CA+1mm ET, Karow Z, concentricity, hemisphere, near-flat, D:CT)."""
    surfaces = model.get("surfaces") or []
    findings: List[Diagnostic] = []
    for pos in range(1, len(surfaces) - 1):
        surf = surfaces[pos]
        nxt = surfaces[pos + 1]
        idx = int(surf.get("index", pos))
        material = str(surf.get("material") or "").strip()
        if not material or material.upper() in {"AIR", "MIRROR"}:
            continue

        r1 = _f(surf.get("radius"))
        r2 = _f(nxt.get("radius"))
        ct = _finite(surf.get("thickness"))
        sd1 = _finite(surf.get("semi_diameter"))
        sd2 = _finite(nxt.get("semi_diameter"))
        semi = max(sd1 if math.isfinite(sd1) else 0.0, sd2 if math.isfinite(sd2) else 0.0)
        if semi <= 0 or not math.isfinite(ct):
            continue
        dia = 2.0 * semi

        # Knife-edge / sag crossover at clear aperture
        et_clear = ct - surface_sag(r1, semi) + (surface_sag(r2, semi) if math.isfinite(r2) else 0.0)
        if et_clear <= 0.0:
            findings.append(
                Diagnostic(
                    code="OFG008",
                    severity=Severity.CRITICAL,
                    gate="manufacturability",
                    surface_index=idx,
                    message=(
                        f"Surface {idx} ({material}) has non-positive edge thickness "
                        f"({et_clear:.3f} mm <= 0) at clear aperture r={semi:.2f} mm (knife-edge / self-intersection)."
                    ),
                    fix="Increase center thickness or reduce surface curvature / semi-diameter.",
                )
            )
            continue

        # Edge thickness at (CA + 1 mm) blank diameter
        semi_prime = semi + 0.5
        et_blank = ct - surface_sag(r1, semi_prime) + (surface_sag(r2, semi_prime) if math.isfinite(r2) else 0.0)
        if et_blank < _RULES.MIN_EDGE_THICKNESS_MM:
            findings.append(
                Diagnostic(
                    code="OFG008",
                    severity=Severity.WARNING,
                    gate="manufacturability",
                    surface_index=idx,
                    message=(
                        f"Surface {idx} ({material}) edge thickness {et_blank:.2f} mm at the "
                        f"{2 * semi_prime:.1f} mm (CA + 1 mm) diameter is below {_RULES.MIN_EDGE_THICKNESS_MM} mm."
                    ),
                    fix="Increase center thickness or flatten the sag.",
                )
            )

        # Full mechanical-OD (MEMA) continuous-convex-sphere check: convex faces must NEVER
        # be truncated with a flat step ("凸面严禁破面做台阶"), so sag must stay valid and ET > 0 at MEMA.
        msd1 = _finite(surf.get("mech_semi_diameter") if surf.get("mech_semi_diameter") is not None else surf.get("mechanical_semi_diameter"))
        msd2 = _finite(nxt.get("mech_semi_diameter") if nxt.get("mech_semi_diameter") is not None else nxt.get("mechanical_semi_diameter"))
        mech_cands = [v for v in (msd1, msd2) if math.isfinite(v) and v > 0]
        mech_sd: Optional[float] = max(mech_cands) if mech_cands else None
        if mech_sd is not None:
            y_f_rim = sd1 if (math.isfinite(sd1) and sd1 > 0 and r1 < -1e-9 and sd1 < mech_sd - 0.05) else mech_sd
            y_r_rim = sd2 if (math.isfinite(sd2) and sd2 > 0 and r2 > 1e-9 and sd2 < mech_sd - 0.05) else mech_sd
            f_over = math.isfinite(r1) and r1 != 0 and abs(y_f_rim) >= abs(r1)
            r_over = math.isfinite(r2) and r2 != 0 and abs(y_r_rim) >= abs(r2)
            if f_over or r_over:
                findings.append(
                    Diagnostic(
                        code="OFG008",
                        severity=Severity.CRITICAL,
                        gate="manufacturability",
                        surface_index=idx,
                        message=(
                            f"Surface {idx} ({material}) curvature exceeds hemisphere at mechanical OD "
                            f"(r={mech_sd:.2f} mm), which would force a prohibited convex step or untestable bowl."
                        ),
                        fix="Increase |R| > mechanical semi-diameter or reduce mechanical OD.",
                    )
                )
            elif mech_sd >= semi - 1e-4:
                et_mech = ct - surface_sag(r1, y_f_rim) + (surface_sag(r2, y_r_rim) if math.isfinite(r2) else 0.0)
                if et_mech <= 0.0:
                    findings.append(
                        Diagnostic(
                            code="OFG008",
                            severity=Severity.CRITICAL,
                            gate="manufacturability",
                            surface_index=idx,
                            message=(
                                f"Surface {idx} ({material}) continuous-sphere edge thickness at mechanical OD "
                                f"(r={mech_sd:.2f} mm) is {et_mech:.3f} mm <= 0 (would force prohibited convex step)."
                            ),
                            fix="Increase center thickness or flatten the convex radii so full-OD ET >= 1.2 mm without a convex step.",
                        )
                    )
                elif et_mech < _RULES.MIN_EDGE_THICKNESS_MM:
                    findings.append(
                        Diagnostic(
                            code="OFG008",
                            severity=Severity.WARNING,
                            gate="manufacturability",
                            surface_index=idx,
                            message=(
                                f"Surface {idx} ({material}) continuous-sphere edge thickness at mechanical OD "
                                f"(r={mech_sd:.2f} mm) is {et_mech:.2f} mm < {_RULES.MIN_EDGE_THICKNESS_MM} mm."
                            ),
                            fix="Increase center thickness so full-OD ET >= 1.2 mm with zero convex flat-land step.",
                        )
                    )

        # Karow centering factor Z = |D1/R1 - D2/R2| (applies to powered spherical lenses only;
        # plano-parallel windows/filters have R1=R2=inf and are lapped flat, not bell-chuck centered).
        is_plano_plate = (not math.isfinite(r1) or abs(r1) < 1e-9) and (not math.isfinite(r2) or abs(r2) < 1e-9)
        if not is_plano_plate:
            d1 = 2.0 * (sd1 if (math.isfinite(sd1) and sd1 > 0) else semi)
            d2 = 2.0 * (sd2 if (math.isfinite(sd2) and sd2 > 0) else semi)
            karow = _RULES.karow_factor(d1, r1, d2, r2)
            if karow < _RULES.KAROW_SELF_CENTER_MIN:
                findings.append(
                    Diagnostic(
                        code="OFG008",
                        severity=Severity.WARNING,
                        gate="manufacturability",
                        surface_index=idx,
                        message=(
                            f"Surface {idx} ({material}) Karow factor Z = |D1/R1 - D2/R2| = {karow:.2f} < "
                            f"{_RULES.KAROW_SELF_CENTER_MIN}: cannot self-center in a bell chuck."
                        ),
                        fix="Bend the element away from concentric radii or split the power.",
                    )
                )

        # Concentricity margin for same-sign radii
        margin = _RULES.concentricity_margin(r1, r2, ct)
        if margin < _RULES.CONCENTRICITY_MIN_MM:
            findings.append(
                Diagnostic(
                    code="OFG008",
                    severity=Severity.WARNING,
                    gate="manufacturability",
                    surface_index=idx,
                    message=(
                        f"Surface {idx} ({material}) concentricity margin |R1 - R2 -/+ CT| = "
                        f"{margin:.2f} mm < {_RULES.CONCENTRICITY_MIN_MM} mm."
                    ),
                    fix="Make the same-sign radii less concentric.",
                )
            )

        # Flag OpticStudio convex-step risk when a convex face has MEMA > DIAM without Chip Zone
        if mech_sd is not None and mech_sd > 0:
            for lbl, r_face, sd_face, is_convex in (
                ("front", r1, sd1, math.isfinite(r1) and r1 > 1e-9),
                ("rear", r2, sd2, math.isfinite(r2) and r2 < -1e-9),
            ):
                if is_convex and math.isfinite(sd_face) and sd_face > 0 and mech_sd > sd_face + 0.05:
                    findings.append(
                        Diagnostic(
                            code="OFG008",
                            severity=Severity.INFO,
                            gate="manufacturability",
                            surface_index=idx if lbl == "front" else idx + 1,
                            message=(
                                f"Surface {idx if lbl == 'front' else idx + 1} ({material}, {lbl} convex face) "
                                f"has DIAM={sd_face:.2f} mm < MEMA={mech_sd:.2f} mm: OpticStudio renders a flat "
                                f"radial step between DIAM and MEMA on convex faces unless DIAM==MEMA (or Chip Zone "
                                f"equals MEMA-DIAM). OptiForge .zmx export auto-promotes convex DIAM to MEMA by default."
                            ),
                            fix="Set DIAM == MEMA == OD/2 on convex faces (keep CA in comment/drawing); reserve DIAM < MEMA for concave flat lands only.",
                        )
                    )

        # Hemispheric and near-flat forms (evaluate each face against its own clear diameter!)
        for label, radius, face_sd_raw in (("front", r1, sd1), ("rear", r2, sd2)):
            if not math.isfinite(radius) or radius == 0:
                continue
            face_sd = face_sd_raw if (math.isfinite(face_sd_raw) and face_sd_raw > 0) else semi
            face_dia = 2.0 * face_sd
            if abs(radius) <= 0.7 * face_dia:
                findings.append(
                    Diagnostic(
                        code="OFG008",
                        severity=Severity.WARNING,
                        gate="manufacturability",
                        surface_index=idx,
                        message=(
                            f"Surface {idx} ({material}, {label} face) |R| = {abs(radius):.2f} mm <= "
                            f"0.7 x diameter ({face_dia:.2f} mm): hemispheric bowl."
                        ),
                        fix="Increase |R| or split the element.",
                    )
                )
            else:
                sag_mm = abs(surface_sag(radius, face_sd))
                if 0 < sag_mm * 1000.0 <= _RULES.NEAR_FLAT_SAG_UM:
                    findings.append(
                        Diagnostic(
                            code="OFG008",
                            severity=Severity.WARNING,
                            gate="manufacturability",
                            surface_index=idx,
                            message=(
                                f"Surface {idx} ({material}, {label} face) sag {sag_mm * 1000:.1f} um <= "
                                f"{_RULES.NEAR_FLAT_SAG_UM:.0f} um: near-flat cannot be verified on a test plate."
                            ),
                            fix="Make the surface flat (R=inf) or give it measurable curvature.",
                        )
                    )

        # D:CT aspect ratio
        if ct > 0 and (dia / ct) > _RULES.DIA_CT_INFO:
            findings.append(
                Diagnostic(
                    code="OFG008",
                    severity=Severity.WARNING,
                    gate="manufacturability",
                    surface_index=idx,
                    message=(
                        f"Surface {idx} ({material}) diameter:center-thickness ratio {dia / ct:.1f}:1 "
                        f"exceeds {_RULES.DIA_CT_INFO:.0f}:1."
                    ),
                    fix="Thicken the element or reduce clear diameter.",
                )
            )

    return findings


CHECKS: List[SystemCheck] = [
    check_aperture_blockage,
    check_mirror_material,
    check_fold_sign_consistency,
    check_grating_surface,
    check_system_aperture,
    check_wavelengths_defined,
    check_image_surface_thickness,
    check_manufacturability,
]


def run_diagnostics(snapshot_or_model: Dict[str, Any]) -> DiagnosticReport:
    """Run all declarative engine-neutral checks inside an evaluation epoch."""
    model = _normalize_model(snapshot_or_model)
    diagnostics: List[Diagnostic] = []
    with evaluation_epoch():
        for check_fn in CHECKS:
            try:
                diagnostics.extend(check_fn(model))
            except Exception as exc:  # pragma: no cover - defensive gate isolation
                diagnostics.append(
                    Diagnostic(
                        code="OFG999",
                        severity=Severity.WARNING,
                        gate=getattr(check_fn, "__name__", "unknown"),
                        message=f"Diagnostic check failed to run: {exc}",
                    )
                )
    return DiagnosticReport(diagnostics=diagnostics, gates_run=len(CHECKS))
