"""Read-only DFM manufacturability rule audit over a published model snapshot."""
from __future__ import annotations

import math
from typing import Any

from core.workbench_snapshot import sag


def _is_air(surface: dict[str, Any]) -> bool:
    mat = str(surface.get("material") or "").strip().upper()
    return mat in {"", "AIR"}


def _is_mirror(surface: dict[str, Any]) -> bool:
    return str(surface.get("material") or "").strip().upper() == "MIRROR"


def _num(value: Any) -> float | None:
    if isinstance(value, str):
        low = value.strip().lower()
        if low in {"infinity", "+infinity", "inf"}:
            return math.inf
        if low in {"-infinity", "-inf"}:
            return -math.inf
    try:
        v = float(value)
        return None if math.isnan(v) else v
    except (TypeError, ValueError):
        return None


def _fmt_radius(value: float | None) -> str:
    if value is None:
        return "—"
    if math.isinf(value):
        return "∞" if value > 0 else "−∞"
    return f"{value:.3f}"


def _severity_rank(level: str) -> int:
    return {"pass": 0, "info": 0, "warn": 1, "critical": 2}.get(level, 0)


def _worst(levels: list[str]) -> str:
    best = "pass"
    for item in levels:
        if _severity_rank(item) > _severity_rank(best):
            best = item
    return best


def audit_snapshot_dfm(snapshot: dict[str, Any] | None, model_revision: int | None = None) -> dict[str, Any]:
    """Evaluate AGENTS.md & Edmund/Karow DFM rules purely from snapshot surfaces."""
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("model"), dict):
        return {"status": "unavailable", "message": "当前未载入模型，无法执行 DFM 红线检查"}

    model = snapshot["model"]
    surfaces = model.get("surfaces") or []
    if len(surfaces) < 3:
        return {"status": "unavailable", "message": "表面数量不足，无法评估光学元件与空气间隔"}

    units = str(model.get("units") or "mm")
    elements: list[dict[str, Any]] = []
    air_gaps: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []

    def add_finding(level: str, scope: str, rule: str, message: str) -> None:
        findings.append({"level": level, "scope": scope, "rule": rule, "message": message})

    elem_idx = 0
    for idx in range(1, len(surfaces) - 1):
        front = surfaces[idx]
        back = surfaces[idx + 1]
        mat = str(front.get("material") or "").strip()
        ct = _num(front.get("thickness"))
        r1 = _num(front.get("radius"))
        r2 = _num(back.get("radius"))
        k1 = _num(front.get("conic")) or 0.0
        k2 = _num(back.get("conic")) or 0.0
        sd1 = _num(front.get("semi_diameter"))
        sd2 = _num(back.get("semi_diameter"))
        msd1 = _num(front.get("mech_semi_diameter"))
        msd2 = _num(back.get("mech_semi_diameter"))

        if not _is_air(front) and not _is_mirror(front):
            elem_idx += 1
            scope = f"L{elem_idx} (S{front['index']}-S{back['index']})"
            levels: list[str] = []
            ca_semi = max((v for v in (sd1, sd2) if v is not None and math.isfinite(v) and v > 0), default=None)
            mech_cands = [v for v in (msd1, msd2) if v is not None and math.isfinite(v) and v > 0]
            mech_sd = max(mech_cands) if mech_cands else None
            diameter = 2.0 * ca_semi if ca_semi is not None else None

            if ct is None or not math.isfinite(ct) or ct <= 0:
                levels.append("critical")
                add_finding("critical", scope, "CT_NONPOSITIVE", f"中心厚度无效（CT={ct}）")
            elif ct < 1.0:
                levels.append("warn")
                add_finding("warn", scope, "CT_THIN", f"中心厚度 CT={ct:.3f} {units} < 1.0 {units}")

            if ct is not None and math.isfinite(ct) and diameter and diameter > 0 and ct > 0:
                ratio = diameter / ct
                if ratio > 15.0:
                    levels.append("warn")
                    add_finding("warn", scope, "ASPECT_RATIO", f"径厚比 D:CT={ratio:.1f}:1 > 15:1（抛光变形高风险）")
                elif ratio > 10.0:
                    add_finding("info", scope, "ASPECT_RATIO", f"径厚比 D:CT={ratio:.1f}:1 > 10:1（成本略升，原型可接受）")

            et_eval = None
            et_basis = None
            sag1_ca = None
            sag2_ca = None
            if r1 is not None and sd1 is not None and sd1 > 0:
                try:
                    sag1_ca = sag(r1, k1, sd1)
                except ValueError as err:
                    levels.append("critical")
                    add_finding("critical", f"S{front['index']}", "SAG_DOMAIN", str(err))
            if r2 is not None and sd2 is not None and sd2 > 0:
                try:
                    sag2_ca = sag(r2, k2, sd2)
                except ValueError as err:
                    levels.append("critical")
                    add_finding("critical", f"S{back['index']}", "SAG_DOMAIN", str(err))

            if ct is not None and math.isfinite(ct) and ca_semi is not None and r1 is not None and r2 is not None:
                use_mech = mech_sd is not None and mech_sd >= ca_semi - 1e-4
                rim_semi = mech_sd if use_mech else (ca_semi + 0.5)  # CA + 1 mm diameter -> +0.5 mm radius
                et_basis = "mech_od" if use_mech else "ca_plus_1mm"
                et_loc_label = "机械外径处" if et_basis == "mech_od" else "净口径+1mm 处"

                # Concave surfaces with smaller clear aperture use flat-land truncation; convex surfaces remain full-arc.
                y1_eval = sd1 if (r1 < -1e-9 and sd1 is not None and sd1 > 0 and sd1 < rim_semi - 0.05) else rim_semi
                y2_eval = sd2 if (r2 > 1e-9 and sd2 is not None and sd2 > 0 and sd2 < rim_semi - 0.05) else rim_semi
                try:
                    s1 = sag(r1, k1, y1_eval)
                    s2 = sag(r2, k2, y2_eval)
                    et_eval = ct + s2 - s1
                    if et_eval <= 0:
                        levels.append("critical")
                        add_finding("critical", scope, "ET_SELF_INTERSECT",
                                    f"{et_loc_label}边缘厚度 ET={et_eval:.3f} {units} ≤ 0（刀口/自交）")
                    elif et_eval < 0.7:
                        levels.append("critical")
                        add_finding("critical", scope, "ET_TOO_THIN",
                                    f"{et_loc_label}边缘厚度 ET={et_eval:.3f} {units} < 0.7 {units} 红线")
                    elif et_eval < 1.2:
                        levels.append("warn")
                        add_finding("warn", scope, "ET_MARGIN_LOW",
                                    f"{et_loc_label}边缘厚度 ET={et_eval:.3f} {units} < 1.2 {units} 推荐值")
                except ValueError as err:
                    levels.append("critical")
                    add_finding("critical", scope, "SAG_DOMAIN", str(err))

            # Karow centering factor Z = |D1/R1_shop + D2/R2_shop| = |D1/R1 - D2/R2| in Zemax sign
            karow_z = None
            if sd1 is not None and sd2 is not None and r1 is not None and r2 is not None:
                term1 = (2.0 * sd1 / r1) if (r1 != 0 and math.isfinite(r1)) else 0.0
                term2 = (-2.0 * sd2 / r2) if (r2 != 0 and math.isfinite(r2)) else 0.0
                karow_z = abs(term1 + term2)
                if karow_z < 0.56:
                    levels.append("warn")
                    add_finding("warn", scope, "KAROW_Z",
                                f"Karow 定心因子 Z={karow_z:.3f} < 0.56（需人工定心）")

            # Hemisphere / steep test plate & near-flat check
            for s_idx, r_val, s_sd, s_sag in (
                (front["index"], r1, sd1, sag1_ca),
                (back["index"], r2, sd2, sag2_ca),
            ):
                if r_val is None or r_val == 0 or math.isinf(r_val) or not s_sd or s_sd <= 0:
                    continue
                d_val = 2.0 * s_sd
                steepness = abs(r_val) / s_sd
                if steepness < 1.0:
                    levels.append("critical")
                    add_finding("critical", f"S{s_idx}", "HEMISPHERE",
                                f"|R|={abs(r_val):.3f} < 半口径（{s_sd:.3f}），超半球禁区（无法加工与样板检验）")
                elif steepness < 1.2:
                    levels.append("warn")
                    add_finding("warn", f"S{s_idx}", "STEEP_TEST_PLATE",
                                f"|R|={abs(r_val):.3f}，陡度比 |R|/y={steepness:.2f} < 1.2（样板检验与镀膜风险）")
                elif abs(r_val) <= 0.7 * d_val:
                    levels.append("warn")
                    add_finding("warn", f"S{s_idx}", "APPROACHING_HEMISPHERE",
                                f"|R|={abs(r_val):.3f} ≤ 0.7×D（{0.7*d_val:.3f}），陡度比 {steepness:.2f}，接近半球面（抛光成本偏高）")
                if s_sag is not None and 0 < abs(s_sag) <= 0.1:
                    levels.append("warn")
                    add_finding("warn", f"S{s_idx}", "NEAR_FLAT",
                                f"有限半径但矢高 |sag|={abs(s_sag)*1000:.1f} µm ≤ 100 µm（近平面样板风险）")

            status = _worst(levels)
            elements.append({
                "label": f"L{elem_idx}",
                "front_surface": front["index"],
                "back_surface": back["index"],
                "material": mat,
                "r1": _fmt_radius(r1),
                "r2": _fmt_radius(r2),
                "ct": round(ct, 4) if ct is not None and math.isfinite(ct) else None,
                "et_ca_plus_1mm": round(et_eval, 4) if et_eval is not None else None,
                "et_eval_basis": et_basis,
                "semi_diameter": round(ca_semi, 4) if ca_semi is not None else None,
                "karow_z": round(karow_z, 4) if karow_z is not None else None,
                "status": status,
            })
        elif _is_air(front) and idx < len(surfaces) - 2:
            # Internal air gap between surfaces (excluding BFL to image plane, checked separately as info)
            prev_is_glass = not _is_air(surfaces[idx - 1])
            next_is_glass = not _is_air(surfaces[idx + 1])
            if prev_is_glass and next_is_glass and ct is not None and math.isfinite(ct):
                gap_scope = f"Air S{front['index']}→S{back['index']}"
                gap_levels: list[str] = []
                if ct > 15.0:
                    gap_levels.append("critical")
                    add_finding("critical", gap_scope, "AIR_GAP_RUNAWAY",
                                f"内部空气间隔 {ct:.3f} {units} > 15.0 {units} 红线（防优化器逃逸）")
                elif ct > 12.0:
                    gap_levels.append("warn")
                    add_finding("warn", gap_scope, "AIR_GAP_LARGE",
                                f"内部空气间隔 {ct:.3f} {units} > 12.0 {units} 推荐上限")
                elif ct < 0.5:
                    gap_levels.append("warn")
                    add_finding("warn", gap_scope, "MNCA_SMALL",
                                f"中心空气间隔 {ct:.3f} {units} < 0.5 {units}")
                air_gaps.append({
                    "from_surface": front["index"],
                    "to_surface": back["index"],
                    "thickness": round(ct, 4),
                    "status": _worst(gap_levels),
                })

    summary = {"pass": 0, "warn": 0, "critical": 0}
    for item in elements + air_gaps:
        summary[item["status"]] = summary.get(item["status"], 0) + 1

    return {
        "status": "success",
        "model_name": model.get("name"),
        "model_revision": model_revision,
        "units": units,
        "overall": _worst([item["status"] for item in elements + air_gaps]),
        "summary": summary,
        "elements": elements,
        "air_gaps": air_gaps,
        "findings": findings,
    }
