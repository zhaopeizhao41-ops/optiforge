"""Test-only DXF geometry/collision and Matplotlib text-bounds audit helpers.

Moved out of ``tools/cad_export_tools.py`` to keep production drawing code lean
while preserving full regression coverage across optical and mechanical drawings.
"""
from __future__ import annotations

import math
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from tools.cad_export_tools import (
    EZDXF_AVAILABLE,
    _GDT_DATUM_FORBIDDEN,
    _GDT_DATUM_REQUIRED,
    _GDT_SYMBOL_ALIASES,
    _autocad_safe_text_width,
    _dxf_seg_intersects_box,
    ezdxf,
    ezdxf_bbox,
)
from tools.mechanical_tools import validate_iso286_fit_notation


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
      - radial_center_off_axis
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
                    w_eff = max(box[2] - box[0], safe_w)
                    hh = max(0.5 * (box[3] - box[1]), 0.52 * h_ent)
                    halign = int(getattr(e.dxf, "halign", 0)) if tp == "TEXT" else 0
                    if halign == 0:  # Left-aligned grows rightward from box[0]
                        cad_box = (box[0], cy_e - hh, box[0] + w_eff, cy_e + hh)
                    elif halign == 2:  # Right-aligned grows leftward from box[2]
                        cad_box = (box[2] - w_eff, cy_e - hh, box[2], cy_e + hh)
                    else:  # Center / Middle / Fit expands symmetrically
                        hw = 0.5 * w_eff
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

    # 11b. Spherical radius center crosses '+' must lie strictly on the optical axis (GB/T 4458.4)
    if rad_labels and not is_mechanical_dwg:
        axis_ys: List[Tuple[float, float]] = []
        for p1, p2 in segs_by_layer.get("3_AXIS", ()):
            if abs(p1[1] - p2[1]) < 0.05 and abs(p2[0] - p1[0]) >= 12.0:
                ym = 0.5 * (p1[1] + p2[1])
                if 65.0 <= ym <= 180.0 and max(p1[0], p2[0]) >= 105.0:
                    axis_ys.append((abs(p2[0] - p1[0]), ym))
        if axis_ys:
            # Longest horizontal 3_AXIS span defines the main optical axis y-coordinate
            y_opt_axis = max(axis_ys, key=lambda item: item[0])[1]
            h_cross_segs = [
                (0.5 * (s[0] + e[0]), 0.5 * (s[1] + e[1]), abs(e[0] - s[0]))
                for s, e in dim_lines_5
                if abs(s[1] - e[1]) < 0.05 and 2.4 <= abs(e[0] - s[0]) <= 4.4
            ]
            v_cross_segs = [
                (0.5 * (s[0] + e[0]), 0.5 * (s[1] + e[1]), abs(e[1] - s[1]))
                for s, e in dim_lines_5
                if abs(s[0] - e[0]) < 0.05 and 2.4 <= abs(e[1] - s[1]) <= 4.4
            ]
            for hx, hy, hl in h_cross_segs:
                for vx, vy, vl in v_cross_segs:
                    if abs(hx - vx) < 0.08 and abs(hy - vy) < 0.08 and abs(hl - vl) < 0.25:
                        if abs(hy - y_opt_axis) > 0.15:
                            issues.append({
                                "type": "radial_center_off_axis",
                                "text": "+",
                                "detail": (
                                    f"radius center cross ({hx:.2f}, {hy:.2f}) deviates from "
                                    f"optical axis y={y_opt_axis:.2f} by {abs(hy - y_opt_axis):.2f} mm"
                                ),
                            })
                        break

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

    # 17. CJK text rendered with a Latin-only font (prevents tofu boxes □□ in PNG/PDF)
    latin_only_fonts = {
        "arial.ttf", "calibri.ttf", "times.ttf", "cour.ttf", "tahoma.ttf",
        "verdana.ttf", "segoeui.ttf", "consola.ttf", "txt", "txt.shx",
    }
    style_fonts: Dict[str, str] = {}
    for st in doc.styles:
        style_fonts[str(st.dxf.name)] = os.path.basename(str(getattr(st.dxf, "font", "") or "")).lower()
    for e in msp:
        tp_f = e.dxftype()
        if tp_f not in ("TEXT", "MTEXT"):
            continue
        raw_f = (e.dxf.text if tp_f == "TEXT" else e.plain_text()).strip()
        if not raw_f or not any("\u4e00" <= ch <= "\u9fff" for ch in raw_f):
            continue
        st_name = str(getattr(e.dxf, "style", "Standard") or "Standard")
        font_base = style_fonts.get(st_name, "")
        if font_base in latin_only_fonts:
            issues.append({
                "type": "cjk_latin_only_font",
                "text": raw_f,
                "detail": f"CJK text uses style {st_name!r} ({font_base}) lacking CJK glyphs; use GB_SONG/HZ_STYLE",
            })

    return {
        "status": "pass" if not issues else "fail",
        "file": os.path.basename(dxf_path),
        "issue_count": len(issues),
        "issues": issues,
    }


def _audit_dxf_text_overlaps(dxf_path: str, margin_mm: float = 0.20) -> List[Dict[str, Any]]:
    """Pairwise 6_TEXT bounding-box overlap check on a DXF file (filtering <0.20mm font descent kerning
    and intentional compound subscript tokens inside the fixed optical-table label column)."""
    if not EZDXF_AVAILABLE or ezdxf is None or ezdxf_bbox is None:
        return []
    doc = ezdxf.readfile(dxf_path)
    msp = doc.modelspace()
    cache = ezdxf_bbox.Cache()
    boxes: List[Tuple[str, Tuple[float, float, float, float]]] = []
    for e in msp:
        if str(getattr(e.dxf, "layer", "")) != "6_TEXT":
            continue
        tp = e.dxftype()
        if tp not in ("TEXT", "MTEXT"):
            continue
        raw = (e.dxf.text if tp == "TEXT" else e.plain_text()).strip()
        if not raw:
            continue
        eb = ezdxf_bbox.extents([e], fast=False, cache=cache)
        if eb.has_data:
            boxes.append((raw, (float(eb.extmin.x), float(eb.extmin.y), float(eb.extmax.x), float(eb.extmax.y))))
    overlaps: List[Dict[str, Any]] = []
    for i in range(len(boxes)):
        t1, (ax1, ay1, ax2, ay2) = boxes[i]
        for j in range(i + 1, len(boxes)):
            t2, (bx1, by1, bx2, by2) = boxes[j]
            # Skip intentional compound subscript glyph pairs in optical-table col1 (X: 25..68, Y: 110..205)
            in_tbl_lbl = (ax1 >= 25.0 and ax2 <= 68.0 and bx1 >= 25.0 and bx2 <= 68.0 and ay1 >= 110.0 and by1 >= 110.0)
            if in_tbl_lbl and abs(0.5 * (ay1 + ay2) - 0.5 * (by1 + by2)) < 2.0 and len(t1) <= 3 and len(t2) <= 3:
                continue
            ix = min(ax2, bx2) - max(ax1, bx1)
            iy = min(ay2, by2) - max(ay1, by1)
            if ix > margin_mm and iy > margin_mm:
                overlaps.append({
                    "text_a": t1,
                    "text_b": t2,
                    "overlap_mm": [round(ix, 3), round(iy, 3)],
                })
    return overlaps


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
