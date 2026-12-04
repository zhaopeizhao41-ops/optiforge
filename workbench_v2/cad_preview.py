"""Safe, read-only CAD (DXF / STL / STEP) and tabular (CSV) preview extractors."""
from __future__ import annotations

import csv
import io
import math
import re
import struct
from pathlib import Path
from typing import Any

from workbench_v2.deliverables import DeliverableError, read_deliverable_file

MAX_DXF_ENTITIES = 12000
MAX_STL_TRIANGLES = 5000
MAX_STEP_POINTS = 3500
MAX_STEP_EDGES = 2400
MAX_CSV_ROWS = 400

_MTEXT_STACK_RE = re.compile(r"\\S([^;^/#]*)[\^/#]([^;]*);")
_MTEXT_CONTROL_RE = re.compile(r"\\[A-Za-z][^;]*;|\\[LlOoKk]|\{|\}")


def _replace_mtext_stack(match: re.Match[str]) -> str:
    top = match.group(1).strip()
    bot = match.group(2).strip()
    if top and bot:
        return f"{top}/{bot}"
    return top or bot


def _clean_dxf_text(raw: str, *, keep_newlines: bool = False) -> str:
    text = str(raw or "")
    text = text.replace("%%c", "Ø").replace("%%C", "Ø")
    text = text.replace("%%d", "°").replace("%%D", "°")
    text = text.replace("%%p", "±").replace("%%P", "±")
    text = re.sub(r"%%[uUoO]", "", text)
    text = _MTEXT_STACK_RE.sub(_replace_mtext_stack, text)
    text = text.replace("\\~", " ")
    if keep_newlines:
        text = text.replace("\\P", "\n").replace("\r\n", "\n").replace("\r", "\n")
        text = _MTEXT_CONTROL_RE.sub("", text)
        lines = [" ".join(line.split()) for line in text.split("\n")]
        return "\n".join(line for line in lines if line)
    text = text.replace("\\P", " ")
    text = _MTEXT_CONTROL_RE.sub(" ", text)
    return " ".join(text.split())


def _aci_to_hex(aci: int | None) -> str:
    try:
        from ezdxf.colors import aci2rgb
        if aci is not None and 1 <= int(aci) <= 255:
            r, g, b = aci2rgb(int(aci))
            return f"#{r:02x}{g:02x}{b:02x}"
    except Exception:
        pass
    return "#334155"


def _round_pt(x: float, y: float) -> list[float]:
    return [round(float(x), 4), round(float(y), 4)]


def _map_dxf_text_alignment(entity: Any) -> tuple[float, float, str, str, float | None, float, str]:
    """Resolve DXF TEXT anchor coordinates, Canvas-compatible alignment, rotation override, fit width, and fit mode."""
    halign_code = int(getattr(entity.dxf, "halign", 0) or 0)
    valign_code = int(getattr(entity.dxf, "valign", 0) or 0)
    valign = {
        0: "alphabetic",
        1: "bottom",
        2: "middle",
        3: "top",
    }.get(valign_code, "alphabetic")

    # DXF Aligned (3) and Fit (5) span from `insert` (left baseline) to `align_point` (right baseline).
    if halign_code in (3, 5):
        fit_mode = "aligned" if halign_code == 3 else "fit"
        p1 = entity.dxf.insert
        if entity.dxf.hasattr("align_point"):
            p2 = entity.dxf.align_point
            dx = float(p2.x) - float(p1.x)
            dy = float(p2.y) - float(p1.y)
            span = math.hypot(dx, dy)
            if span > 1e-6:
                rot_override = math.degrees(math.atan2(dy, dx))
                return (
                    (float(p1.x) + float(p2.x)) * 0.5,
                    (float(p1.y) + float(p2.y)) * 0.5,
                    "center",
                    valign,
                    rot_override,
                    span,
                    fit_mode,
                )
        return float(p1.x), float(p1.y), "left", valign, None, 0.0, ""

    use_align = (halign_code != 0 or valign_code != 0) and entity.dxf.hasattr("align_point")
    pos = entity.dxf.align_point if use_align else entity.dxf.insert

    halign = {
        0: "left",
        1: "center",
        2: "right",
        4: "center",
    }.get(halign_code, "left")

    if halign_code == 4 and valign_code == 0:
        valign = "middle"

    return float(pos.x), float(pos.y), halign, valign, None, 0.0, ""


def _map_mtext_alignment(entity: Any) -> tuple[str, str]:
    """Map DXF MTEXT attachment_point (1..9) into horizontal/vertical alignment."""
    ap = int(getattr(entity.dxf, "attachment_point", 1) or 1)
    halign = {1: "left", 2: "center", 3: "right", 4: "left", 5: "center", 6: "right", 7: "left", 8: "center", 9: "right"}.get(ap, "left")
    valign = {1: "top", 2: "top", 3: "top", 4: "middle", 5: "middle", 6: "middle", 7: "bottom", 8: "bottom", 9: "bottom"}.get(ap, "top")
    return halign, valign


def _sample_bulge_segment(p0: tuple[float, float], p1: tuple[float, float], bulge: float, steps: int = 12) -> list[list[float]]:
    """Sample a DXF polyline bulge arc between p0 and p1 into 2D points (excluding p0, including p1)."""
    if abs(bulge) < 1e-6:
        return [_round_pt(p1[0], p1[1])]
    try:
        from ezdxf.math import bulge_to_arc
        center, start_ang, end_ang, radius = bulge_to_arc(p0, p1, bulge)
        if not math.isfinite(radius) or radius <= 1e-9:
            return [_round_pt(p1[0], p1[1])]
        sweep = end_ang - start_ang
        if bulge > 0 and sweep < 0:
            sweep += 2.0 * math.pi
        elif bulge < 0 and sweep > 0:
            sweep -= 2.0 * math.pi
        n = max(4, min(steps, int(abs(sweep) / (math.pi / 12)) + 2))
        pts: list[list[float]] = []
        for k in range(1, n + 1):
            ang = start_ang + sweep * (k / n)
            pts.append(_round_pt(center[0] + radius * math.cos(ang), center[1] + radius * math.sin(ang)))
        return pts
    except Exception:
        return [_round_pt(p1[0], p1[1])]


def _flatten_ezdxf_path_loop(sub_path: Any, max_pts: int = 320) -> list[list[float]]:
    """Flatten a single ezdxf Path sub-loop with adaptive tolerance so micro & A4 hatches both look crisp."""
    ctrl = list(sub_path.control_vertices()) if hasattr(sub_path, "control_vertices") else []
    tol = 0.2
    if len(ctrl) >= 2:
        xs = [float(v.x) for v in ctrl if math.isfinite(v.x)]
        ys = [float(v.y) for v in ctrl if math.isfinite(v.y)]
        if xs and ys:
            diag = math.hypot(max(xs) - min(xs), max(ys) - min(ys))
            if diag > 1e-6:
                tol = max(0.015, min(0.35, diag / 240.0))
    pts = [_round_pt(v.x, v.y) for v in sub_path.flattening(tol) if math.isfinite(v.x) and math.isfinite(v.y)]
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts.pop()
    if len(pts) > max_pts:
        stride = max(1, math.ceil(len(pts) / max_pts))
        pts = pts[::stride]
    return pts


def _extract_hatch_loops(entity: Any) -> list[list[list[float]]]:
    """Extract separated closed boundary loops from a DXF HATCH entity using ezdxf native path helpers."""
    loops: list[list[list[float]]] = []
    paths = getattr(entity, "paths", None)
    if not paths:
        return loops

    # Preferred: ezdxf.path.from_hatch natively honors DXF CW/CCW ArcEdge, EllipseEdge, SplineEdge,
    # polyline bulges, edge stitching, and separated multi-loop island paths.
    try:
        from ezdxf import path as ezpath
        for ezp in ezpath.from_hatch(entity):
            sub_paths = list(ezp.sub_paths()) if getattr(ezp, "has_sub_paths", False) else [ezp]
            for sub in sub_paths:
                pts = _flatten_ezdxf_path_loop(sub)
                if len(pts) >= 3:
                    loops.append(pts)
        if loops:
            return loops
    except Exception:
        loops.clear()

    # Fallback manual parser if ezdxf.path fails on a malformed hatch
    for path in paths:
        pts: list[list[float]] = []
        ptype = type(path).__name__
        if ptype == "PolylinePath" and getattr(path, "vertices", None):
            verts = list(path.vertices)
            if len(verts) < 2:
                continue
            pts.append(_round_pt(verts[0][0], verts[0][1]))
            count = len(verts)
            seg_total = count if getattr(path, "is_closed", True) else count - 1
            for i in range(seg_total):
                v0 = verts[i]
                v1 = verts[(i + 1) % count]
                bulge = float(v0[2]) if len(v0) > 2 else 0.0
                pts.extend(_sample_bulge_segment((float(v0[0]), float(v0[1])), (float(v1[0]), float(v1[1])), bulge))
        elif ptype == "EdgePath" and getattr(path, "edges", None):
            for edge in path.edges:
                etype = type(edge).__name__
                if etype == "LineEdge":
                    s = edge.start
                    e = edge.end
                    if not pts:
                        pts.append(_round_pt(s[0], s[1]))
                    pts.append(_round_pt(e[0], e[1]))
                elif etype == "ArcEdge":
                    # Note: ezdxf normalizes ArcEdge start_angle/end_angle to CCW at load_tags();
                    # when ccw=False the arc traverses clockwise from end_angle down to start_angle.
                    cx, cy = float(edge.center[0]), float(edge.center[1])
                    r = float(edge.radius)
                    sa = float(edge.start_angle)
                    ea = float(edge.end_angle)
                    ccw = bool(getattr(edge, "ccw", True))
                    sweep = (ea - sa) % 360.0
                    if sweep <= 1e-6:
                        sweep = 360.0
                    n = max(6, min(28, int(sweep / 15.0) + 2))
                    for k in range(0 if not pts else 1, n + 1):
                        deg = (sa + sweep * (k / n)) if ccw else (ea - sweep * (k / n))
                        rad = math.radians(deg)
                        pts.append(_round_pt(cx + r * math.cos(rad), cy + r * math.sin(rad)))
                elif etype == "EllipseEdge":
                    try:
                        ell = edge.construction_tool()
                        epts = [_round_pt(v.x, v.y) for v in ell.flattening(0.2)]
                        if not bool(getattr(edge, "ccw", True)):
                            epts.reverse()
                        pts.extend(epts[1:] if pts and epts else epts)
                    except Exception:
                        continue
                elif etype == "SplineEdge":
                    cpts = list(getattr(edge, "fit_points", None) or getattr(edge, "control_points", None) or [])
                    for cp in cpts:
                        pts.append(_round_pt(cp[0], cp[1]))
        if len(pts) >= 3:
            loops.append(pts)
    return loops


def preview_dxf_bytes(data: bytes, *, max_entities: int = MAX_DXF_ENTITIES) -> dict[str, Any]:
    """Parse DXF bytes into bounded 2D vector primitives for Canvas blueprint rendering."""
    import ezdxf

    if not data:
        raise DeliverableError("DXF_EMPTY", "DXF 文件为空", 422)
    if b"\x00" in data[:512] and not data.startswith(b"AutoCAD Binary DXF"):
        raise DeliverableError(
            "DXF_ENCRYPTED_OR_BINARY",
            "检测到加密或非标准二进制文件，请先解密为标准 ASCII DXF 后再预览",
            422,
        )

    text: str | None = None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise DeliverableError("CAD_DECODE_FAILED", "无法解码 DXF 文件内容", 422)

    # ezdxf.read(StringIO) does not perform universal-newline translation; normalize CRLF/CR on Windows.
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    try:
        doc = ezdxf.read(io.StringIO(text))
    except Exception as exc:
        raise DeliverableError("DXF_PARSE_FAILED", f"DXF 解析失败: {exc}", 422) from exc

    msp = doc.modelspace()
    layer_colors: dict[str, str] = {}
    for layer in doc.layers:
        try:
            layer_colors[layer.dxf.name] = _aci_to_hex(getattr(layer.dxf, "color", 7))
        except Exception:
            layer_colors[layer.dxf.name] = "#334155"

    layer_index: dict[str, int] = {}
    layer_list: list[dict[str, Any]] = []

    def get_layer_idx(name: str) -> int:
        lname = str(name or "0")
        if lname not in layer_index:
            layer_index[lname] = len(layer_list)
            layer_list.append({
                "name": lname,
                "color": layer_colors.get(lname, "#334155"),
                "count": 0,
            })
        idx = layer_index[lname]
        layer_list[idx]["count"] += 1
        return idx

    lines: list[list[float | int]] = []
    polylines: list[dict[str, Any]] = []
    circles: list[list[float | int]] = []
    arcs: list[list[float | int]] = []
    hatches: list[dict[str, Any]] = []
    solids: list[dict[str, Any]] = []
    texts: list[dict[str, Any]] = []

    min_x, min_y = math.inf, math.inf
    max_x, max_y = -math.inf, -math.inf

    def expand(px: float, py: float) -> None:
        nonlocal min_x, min_y, max_x, max_y
        if not (math.isfinite(px) and math.isfinite(py)):
            return
        if px < min_x:
            min_x = px
        if py < min_y:
            min_y = py
        if px > max_x:
            max_x = px
        if py > max_y:
            max_y = py

    total_seen = 0
    truncated = False

    def visit(entity: Any, depth: int = 0) -> None:
        nonlocal total_seen, truncated
        if total_seen >= max_entities:
            truncated = True
            return

        etype = entity.dxftype()
        if etype in {"INSERT", "DIMENSION"} and depth < 3:
            try:
                for sub in entity.virtual_entities():
                    visit(sub, depth + 1)
                    if total_seen >= max_entities:
                        truncated = True
                        return
                return
            except Exception:
                return

        lname = getattr(entity.dxf, "layer", "0")
        try:
            if etype == "LINE":
                s = entity.dxf.start
                e = entity.dxf.end
                lidx = get_layer_idx(lname)
                lines.append([round(s.x, 4), round(s.y, 4), round(e.x, 4), round(e.y, 4), lidx])
                expand(s.x, s.y)
                expand(e.x, e.y)
                total_seen += 1
            elif etype == "LWPOLYLINE":
                if getattr(entity, "has_arc", False) and depth < 3:
                    for sub in entity.virtual_entities():
                        visit(sub, depth + 1)
                        if total_seen >= max_entities:
                            truncated = True
                            return
                    return
                pts = [[round(float(p[0]), 4), round(float(p[1]), 4)] for p in entity.get_points("xy")]
                if len(pts) >= 2:
                    lidx = get_layer_idx(lname)
                    for px, py in pts:
                        expand(px, py)
                    polylines.append({"layer": lidx, "closed": bool(entity.closed), "pts": pts})
                    total_seen += 1
            elif etype == "POLYLINE":
                pts = [[round(float(v.dxf.location.x), 4), round(float(v.dxf.location.y), 4)] for v in entity.vertices]
                if len(pts) >= 2:
                    lidx = get_layer_idx(lname)
                    for px, py in pts:
                        expand(px, py)
                    polylines.append({"layer": lidx, "closed": bool(entity.is_closed), "pts": pts})
                    total_seen += 1
            elif etype == "CIRCLE":
                c = entity.dxf.center
                r = float(entity.dxf.radius)
                if r > 0 and math.isfinite(r):
                    lidx = get_layer_idx(lname)
                    circles.append([round(c.x, 4), round(c.y, 4), round(r, 4), lidx])
                    expand(c.x - r, c.y - r)
                    expand(c.x + r, c.y + r)
                    total_seen += 1
            elif etype == "ARC":
                c = entity.dxf.center
                r = float(entity.dxf.radius)
                sa = float(entity.dxf.start_angle)
                ea = float(entity.dxf.end_angle)
                if r > 0 and math.isfinite(r):
                    lidx = get_layer_idx(lname)
                    arcs.append([round(c.x, 4), round(c.y, 4), round(r, 4), round(sa, 3), round(ea, 3), lidx])
                    for deg in (sa, ea, 0.0, 90.0, 180.0, 270.0):
                        sweep = (ea - sa) % 360.0 or 360.0
                        rel = (deg - sa) % 360.0
                        if deg in (sa, ea) or rel <= sweep:
                            rad = math.radians(deg)
                            expand(c.x + r * math.cos(rad), c.y + r * math.sin(rad))
                    total_seen += 1
            elif etype in {"SPLINE", "ELLIPSE"}:
                pts = [_round_pt(p.x, p.y) for p in entity.flattening(0.25)]
                if len(pts) >= 2:
                    lidx = get_layer_idx(lname)
                    for px, py in pts:
                        expand(px, py)
                    polylines.append({"layer": lidx, "closed": False, "pts": pts})
                    total_seen += 1
            elif etype == "HATCH":
                loops = _extract_hatch_loops(entity)
                if loops:
                    lidx = get_layer_idx(lname)
                    for loop in loops:
                        for px, py in loop:
                            expand(px, py)
                    pattern = str(getattr(entity.dxf, "pattern_name", "SOLID") or "SOLID")
                    solid_fill = bool(getattr(entity.dxf, "solid_fill", False)) or pattern.upper() == "SOLID"
                    raw_angle = getattr(entity.dxf, "pattern_angle", None)
                    angle = float(raw_angle) if raw_angle is not None else 0.0
                    if abs(angle) < 1e-6 and not solid_fill:
                        plines = getattr(getattr(entity, "pattern", None), "lines", None) or []
                        if plines:
                            angle = float(getattr(plines[0], "angle", 0.0) or 0.0)
                        elif pattern.upper().startswith("ANSI31"):
                            angle = 45.0
                    scale = float(getattr(entity.dxf, "pattern_scale", 1.0) or 1.0)
                    hatches.append({
                        "layer": lidx,
                        "pattern": pattern,
                        "solid": solid_fill,
                        "angle": round(angle, 2),
                        "scale": round(scale, 3),
                        "paths": loops,
                    })
                    total_seen += 1
            elif etype in {"SOLID", "TRACE"}:
                v0 = entity.dxf.vtx0
                v1 = entity.dxf.vtx1
                v2 = entity.dxf.vtx2
                v3 = entity.dxf.vtx3
                # DXF SOLID/TRACE stores quad corners in bowtie order: v0, v1, v3, v2
                raw_verts = [v0, v1, v2] if (v2.x == v3.x and v2.y == v3.y) else [v0, v1, v3, v2]
                pts = [_round_pt(v.x, v.y) for v in raw_verts]
                lidx = get_layer_idx(lname)
                for px, py in pts:
                    expand(px, py)
                solids.append({"layer": lidx, "pts": pts})
                total_seen += 1
            elif etype == "TEXT":
                content = _clean_dxf_text(entity.dxf.text)
                if content:
                    px, py, halign, valign, rot_override, fit_width, fit_mode = _map_dxf_text_alignment(entity)
                    h = float(getattr(entity.dxf, "height", 2.5) or 2.5)
                    rot = rot_override if rot_override is not None else float(getattr(entity.dxf, "rotation", 0.0) or 0.0)
                    wf = float(getattr(entity.dxf, "width", 1.0) or 1.0)
                    lidx = get_layer_idx(lname)
                    entry_tx: dict[str, Any] = {
                        "x": round(px, 4),
                        "y": round(py, 4),
                        "text": content[:140],
                        "height": round(h, 3),
                        "rotation": round(rot, 2),
                        "halign": halign,
                        "valign": valign,
                        "width_factor": round(max(0.35, min(2.5, wf)), 3),
                        "layer": lidx,
                    }
                    if fit_width > 0.0:
                        entry_tx["fit_width"] = round(fit_width, 3)
                        if fit_mode:
                            entry_tx["fit_mode"] = fit_mode
                    texts.append(entry_tx)
                    expand(px, py)
                    if fit_width > 0.0 and entity.dxf.hasattr("align_point"):
                        expand(float(entity.dxf.insert.x), float(entity.dxf.insert.y))
                        expand(float(entity.dxf.align_point.x), float(entity.dxf.align_point.y))
                    total_seen += 1
            elif etype == "MTEXT":
                # Read raw MTEXT payload before ezdxf.plain_text() so stacked tolerances (\S+0.05^-0.05;)
                # are preserved instead of mangled or stripped.
                raw_mt = getattr(entity, "text", None)
                if raw_mt is None and hasattr(entity, "plain_text"):
                    raw_mt = entity.plain_text()
                content = _clean_dxf_text(raw_mt or "", keep_newlines=True)
                if content:
                    pos = entity.dxf.insert
                    h = float(getattr(entity.dxf, "char_height", 2.5) or 2.5)
                    rot = float(getattr(entity.dxf, "rotation", 0.0) or 0.0)
                    halign, valign = _map_mtext_alignment(entity)
                    max_w = float(getattr(entity.dxf, "width", 0.0) or 0.0)
                    lidx = get_layer_idx(lname)
                    texts.append({
                        "x": round(pos.x, 4),
                        "y": round(pos.y, 4),
                        "text": content[:220],
                        "height": round(h, 3),
                        "rotation": round(rot, 2),
                        "halign": halign,
                        "valign": valign,
                        "max_width": round(max_w, 3) if max_w > 0 else 0.0,
                        "layer": lidx,
                    })
                    expand(pos.x, pos.y)
                    total_seen += 1
        except Exception:
            return

    for ent in msp:
        visit(ent)
        if total_seen >= max_entities:
            truncated = True
            break

    bounds = (
        [round(min_x, 4), round(min_y, 4), round(max_x, 4), round(max_y, 4)]
        if math.isfinite(min_x) and math.isfinite(max_x)
        else [0.0, 0.0, 100.0, 100.0]
    )
    return {
        "kind": "dxf_vector",
        "dxf_version": getattr(doc, "dxfversion", "AC1027"),
        "bounds": bounds,
        "layers": layer_list,
        "lines": lines,
        "polylines": polylines,
        "circles": circles,
        "arcs": arcs,
        "hatches": hatches,
        "solids": solids,
        "texts": texts,
        "entity_count": total_seen,
        "truncated": truncated,
    }


def _compute_tri_normal(v0: tuple[float, float, float], v1: tuple[float, float, float], v2: tuple[float, float, float]) -> list[float]:
    ux, uy, uz = v1[0] - v0[0], v1[1] - v0[1], v1[2] - v0[2]
    vx, vy, vz = v2[0] - v0[0], v2[1] - v0[1], v2[2] - v0[2]
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    mag = math.sqrt(nx * nx + ny * ny + nz * nz)
    if mag <= 1e-12:
        return [0.0, 0.0, 1.0]
    return [round(nx / mag, 4), round(ny / mag, 4), round(nz / mag, 4)]


def preview_stl_bytes(data: bytes, *, max_triangles: int = MAX_STL_TRIANGLES) -> dict[str, Any]:
    """Parse binary or ASCII STL bytes into a bounded triangle mesh for interactive 3D preview."""
    if len(data) < 15:
        raise DeliverableError("STL_INVALID", "STL 文件为空或格式无效", 422)

    is_binary = False
    binary_count = 0
    if len(data) >= 84:
        binary_count = struct.unpack_from("<I", data, 80)[0]
        if 84 + binary_count * 50 == len(data):
            is_binary = True

    triangles: list[list[float]] = []
    normals: list[list[float]] = []
    min_pt = [math.inf, math.inf, math.inf]
    max_pt = [-math.inf, -math.inf, -math.inf]
    signed_vol = 0.0

    def update_bounds(v: tuple[float, float, float]) -> None:
        for i in range(3):
            if v[i] < min_pt[i]:
                min_pt[i] = v[i]
            if v[i] > max_pt[i]:
                max_pt[i] = v[i]

    def signed_tet_vol(a: tuple[float, float, float], b: tuple[float, float, float], c: tuple[float, float, float]) -> float:
        return (
            a[0] * (b[1] * c[2] - b[2] * c[1])
            - a[1] * (b[0] * c[2] - b[2] * c[0])
            + a[2] * (b[0] * c[1] - b[1] * c[0])
        ) / 6.0

    total_tris = 0
    if is_binary:
        total_tris = binary_count
        stride = max(1, math.ceil(total_tris / max_triangles)) if total_tris > 0 else 1
        for i in range(total_tris):
            offset = 84 + i * 50
            vals = struct.unpack_from("<12f", data, offset)
            v0 = (vals[3], vals[4], vals[5])
            v1 = (vals[6], vals[7], vals[8])
            v2 = (vals[9], vals[10], vals[11])
            update_bounds(v0)
            update_bounds(v1)
            update_bounds(v2)
            signed_vol += signed_tet_vol(v0, v1, v2)
            if i % stride == 0 and len(triangles) < max_triangles:
                n = [vals[0], vals[1], vals[2]]
                if math.hypot(*n) < 1e-6:
                    n = _compute_tri_normal(v0, v1, v2)
                else:
                    n = [round(c, 4) for c in n]
                triangles.append([
                    round(v0[0], 4), round(v0[1], 4), round(v0[2], 4),
                    round(v1[0], 4), round(v1[1], 4), round(v1[2], 4),
                    round(v2[0], 4), round(v2[1], 4), round(v2[2], 4),
                ])
                normals.append(n)
    else:
        try:
            text = data.decode("utf-8", errors="replace")
        except Exception as exc:
            raise DeliverableError("STL_DECODE_FAILED", f"无法解码 ASCII STL: {exc}", 422) from exc
        verts: list[tuple[float, float, float]] = []
        raw_tris: list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]] = []
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.lower().startswith("vertex "):
                parts = stripped.split()
                if len(parts) >= 4:
                    try:
                        verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
                    except ValueError:
                        continue
                    if len(verts) == 3:
                        raw_tris.append((verts[0], verts[1], verts[2]))
                        verts = []
        total_tris = len(raw_tris)
        if total_tris == 0:
            raise DeliverableError("STL_EMPTY", "STL 文件中未找到三角面片", 422)
        stride = max(1, math.ceil(total_tris / max_triangles))
        for i, (v0, v1, v2) in enumerate(raw_tris):
            update_bounds(v0)
            update_bounds(v1)
            update_bounds(v2)
            signed_vol += signed_tet_vol(v0, v1, v2)
            if i % stride == 0 and len(triangles) < max_triangles:
                triangles.append([
                    round(v0[0], 4), round(v0[1], 4), round(v0[2], 4),
                    round(v1[0], 4), round(v1[1], 4), round(v1[2], 4),
                    round(v2[0], 4), round(v2[1], 4), round(v2[2], 4),
                ])
                normals.append(_compute_tri_normal(v0, v1, v2))

    if not all(math.isfinite(v) for v in min_pt):
        min_pt = [0.0, 0.0, 0.0]
        max_pt = [1.0, 1.0, 1.0]
    size = [round(max_pt[i] - min_pt[i], 4) for i in range(3)]
    return {
        "kind": "stl_mesh",
        "format": "binary" if is_binary else "ascii",
        "triangle_count": total_tris,
        "rendered_triangles": len(triangles),
        "decimated": len(triangles) < total_tris,
        "bounds": {
            "min": [round(v, 4) for v in min_pt],
            "max": [round(v, 4) for v in max_pt],
            "size": size,
        },
        "volume_estimate": round(abs(signed_vol), 4),
        "triangles": triangles,
        "normals": normals,
    }


_STEP_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_STEP_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
_STEP_STMT_RE = re.compile(r"#(\d+)\s*=\s*((?:'(?:''|[^'])*'|[^;'])+);", re.S)
_STEP_REF_RE = re.compile(r"#(\d+)")
_STEP_STR_RE = re.compile(r"'(?:''|[^'])*'")
_STEP_ENTITY_RE = re.compile(r"#\d+\s*=\s*([A-Z0-9_]+)\s*\(", re.S)
_STEP_PRODUCT_RE = re.compile(r"PRODUCT\s*\(\s*'([^']*)'\s*,\s*'([^']*)'", re.S)
_STEP_SOLID_RE = re.compile(r"MANIFOLD_SOLID_BREP\s*\(\s*'([^']*)'", re.S)
_STEP_SCHEMA_RE = re.compile(r"FILE_SCHEMA\s*\(\s*\(\s*'([^']*)'", re.S)
_STEP_FILENAME_RE = re.compile(r"FILE_NAME\s*\(\s*'([^']*)'\s*,\s*'([^']*)'", re.S)
_STEP_CP_RE = re.compile(
    rf"#(\d+)\s*=\s*CARTESIAN_POINT\s*\(\s*'[^']*'\s*,\s*\(\s*({_STEP_NUM})\s*,\s*({_STEP_NUM})\s*,\s*({_STEP_NUM})\s*\)\s*\)\s*;",
    re.S,
)
_STEP_DIR_RE = re.compile(
    rf"#(\d+)\s*=\s*DIRECTION\s*\(\s*'[^']*'\s*,\s*\(\s*({_STEP_NUM})\s*,\s*({_STEP_NUM})\s*,\s*({_STEP_NUM})\s*\)\s*\)\s*;",
    re.S,
)
_STEP_AXIS_RE = re.compile(
    r"#(\d+)\s*=\s*AXIS2_PLACEMENT_3D\s*\(\s*'[^']*'\s*,\s*#(\d+)\s*(?:,\s*(?:#(\d+)|\$)\s*)?(?:,\s*(?:#(\d+)|\$)\s*)?\)\s*;",
    re.S,
)
_STEP_CTO_3D_RE = re.compile(
    rf"#(\d+)\s*=\s*CARTESIAN_TRANSFORMATION_OPERATOR_3D\s*\(\s*(?:'(?:''|[^'])*'|\$)\s*,\s*(?:'(?:''|[^'])*'|\$)\s*,\s*(?:#(\d+)|\$)\s*,\s*(?:#(\d+)|\$)\s*,\s*#(\d+)\s*,\s*(?:({_STEP_NUM})|\$)\s*,\s*(?:#(\d+)|\$)\s*\)\s*;",
    re.S,
)
_STEP_VERTEX_RE = re.compile(r"#(\d+)\s*=\s*VERTEX_POINT\s*\(\s*'[^']*'\s*,\s*#(\d+)\s*\)\s*;", re.S)
_STEP_LINE_RE = re.compile(r"#(\d+)\s*=\s*LINE\s*\(\s*'[^']*'\s*,\s*#(\d+)\s*,\s*#\d+\s*\)\s*;", re.S)
_STEP_TRIMMED_RE = re.compile(r"#(\d+)\s*=\s*TRIMMED_CURVE\s*\(\s*'[^']*'\s*,\s*#(\d+)", re.S)
_STEP_EDGE_RE = re.compile(
    r"#(\d+)\s*=\s*EDGE_CURVE\s*\(\s*'[^']*'\s*,\s*#(\d+)\s*,\s*#(\d+)\s*,\s*#(\d+)\s*(?:,\s*\.(T|F)\.)?",
    re.S,
)
_STEP_CIRCLE_RE = re.compile(
    rf"#(\d+)\s*=\s*CIRCLE\s*\(\s*'[^']*'\s*,\s*#(\d+)\s*,\s*({_STEP_NUM})\s*\)\s*;",
    re.S,
)
_STEP_SPHERE_RE = re.compile(
    rf"#(\d+)\s*=\s*SPHERICAL_SURFACE\s*\(\s*'[^']*'\s*,\s*#(\d+)\s*,\s*({_STEP_NUM})\s*\)\s*;",
    re.S,
)
_STEP_COLOUR_RE = re.compile(
    rf"#(\d+)\s*=\s*COLOUR_RGB\s*\(\s*(?:'(?:''|[^'])*'|\$)\s*,\s*({_STEP_NUM})\s*,\s*({_STEP_NUM})\s*,\s*({_STEP_NUM})\s*\)\s*;",
    re.S,
)

_STEP_REP_TYPES = frozenset({
    "SHAPE_REPRESENTATION",
    "ADVANCED_BREP_SHAPE_REPRESENTATION",
    "MANIFOLD_SURFACE_SHAPE_REPRESENTATION",
    "FACETED_BREP_SHAPE_REPRESENTATION",
    "GEOMETRICALLY_BOUNDED_WIREFRAME_SHAPE_REPRESENTATION",
    "GEOMETRICALLY_BOUNDED_SURFACE_SHAPE_REPRESENTATION",
})
_STEP_GEOM_REP_TYPES = _STEP_REP_TYPES - {"SHAPE_REPRESENTATION"}
_STEP_SKIP_TRAVERSE_TYPES = frozenset({
    "AXIS2_PLACEMENT_3D",
    "AXIS1_PLACEMENT",
    "PLACEMENT",
    "CARTESIAN_TRANSFORMATION_OPERATOR",
    "CARTESIAN_TRANSFORMATION_OPERATOR_3D",
    "MAPPED_ITEM",
    "REPRESENTATION_MAP",
    "DIRECTION",
    "VECTOR",
    "CARTESIAN_POINT",
    "GEOMETRIC_REPRESENTATION_CONTEXT",
    "REPRESENTATION_CONTEXT",
})

_IDENTITY_MAT3 = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
_IDENTITY_XFORM = (_IDENTITY_MAT3, (0.0, 0.0, 0.0))


def _norm3(v: tuple[float, float, float]) -> tuple[float, float, float] | None:
    m = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if not math.isfinite(m) or m <= 1e-12:
        return None
    return (v[0] / m, v[1] / m, v[2] / m)


def _cross3(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _mat3_mul(
    a: tuple[tuple[float, float, float], ...],
    b: tuple[tuple[float, float, float], ...],
) -> tuple[tuple[float, float, float], ...]:
    return tuple(
        tuple(a[r][0] * b[0][c] + a[r][1] * b[1][c] + a[r][2] * b[2][c] for c in range(3))
        for r in range(3)
    )


def _mat3_transpose(a: tuple[tuple[float, float, float], ...]) -> tuple[tuple[float, float, float], ...]:
    return tuple(tuple(a[c][r] for c in range(3)) for r in range(3))


def _mat3_vec(m: tuple[tuple[float, float, float], ...], v: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
        m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
        m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
    )


def _compose_xform(
    parent: tuple[tuple[tuple[float, float, float], ...], tuple[float, float, float]],
    child: tuple[tuple[tuple[float, float, float], ...], tuple[float, float, float]],
) -> tuple[tuple[tuple[float, float, float], ...], tuple[float, float, float]]:
    rp, tp = parent
    rc, tc = child
    r = _mat3_mul(rp, rc)
    rtc = _mat3_vec(rp, tc)
    t = (tp[0] + rtc[0], tp[1] + rtc[1], tp[2] + rtc[2])
    return (r, t)


def _apply_xform_pt(
    xform: tuple[tuple[tuple[float, float, float], ...], tuple[float, float, float]],
    pt: tuple[float, float, float],
) -> tuple[float, float, float]:
    r, t = xform
    rv = _mat3_vec(r, pt)
    return (rv[0] + t[0], rv[1] + t[1], rv[2] + t[2])


def _axis_frame(
    axis_id: int,
    axis_map: dict[int, tuple[int, int | None, int | None]],
    cp_map: dict[int, tuple[float, float, float]],
    dir_map: dict[int, tuple[float, float, float]],
) -> tuple[tuple[tuple[float, float, float], ...], tuple[float, float, float]] | None:
    adef = axis_map.get(axis_id)
    if not adef:
        return None
    loc_id, z_id, x_id = adef
    origin = cp_map.get(loc_id)
    if origin is None:
        return None
    z_dir = dir_map.get(z_id) if z_id is not None else (0.0, 0.0, 1.0)
    if z_dir is None:
        z_dir = (0.0, 0.0, 1.0)
    x_dir = dir_map.get(x_id) if x_id is not None else None
    if x_dir is None:
        ref = (1.0, 0.0, 0.0) if abs(z_dir[0]) < 0.9 else (0.0, 1.0, 0.0)
        x_dir = _norm3(_cross3(z_dir, ref))
    if x_dir is None:
        return None
    y_dir = _norm3(_cross3(z_dir, x_dir))
    if y_dir is None:
        ref = (0.0, 1.0, 0.0) if abs(z_dir[1]) < 0.9 else (1.0, 0.0, 0.0)
        y_dir = _norm3(_cross3(z_dir, ref))
    if y_dir is None:
        return None
    x_dir = _norm3(_cross3(y_dir, z_dir))
    if x_dir is None:
        return None
    rot = (
        (x_dir[0], y_dir[0], z_dir[0]),
        (x_dir[1], y_dir[1], z_dir[1]),
        (x_dir[2], y_dir[2], z_dir[2]),
    )
    return (rot, origin)


def _dot3(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cto3d_xform(
    cto_id: int,
    cto_map: dict[int, tuple[int | None, int | None, int, float, int | None]],
    cp_map: dict[int, tuple[float, float, float]],
    dir_map: dict[int, tuple[float, float, float]],
) -> tuple[tuple[tuple[float, float, float], ...], tuple[float, float, float]]:
    """Compute affine transform from ISO 10303-42 CARTESIAN_TRANSFORMATION_OPERATOR_3D (supports scale & mirror)."""
    cdef = cto_map.get(cto_id)
    if not cdef:
        return _IDENTITY_XFORM
    ax1_id, ax2_id, loc_id, scale, ax3_id = cdef
    origin = cp_map.get(loc_id)
    if origin is None:
        return _IDENTITY_XFORM
    scl = float(scale) if (math.isfinite(scale) and abs(scale) > 1e-12) else 1.0

    u1 = dir_map.get(ax1_id) if ax1_id is not None else (1.0, 0.0, 0.0)
    if u1 is None:
        u1 = (1.0, 0.0, 0.0)

    raw_a2 = dir_map.get(ax2_id) if ax2_id is not None else None
    if raw_a2 is None:
        ref = (0.0, 1.0, 0.0) if abs(u1[1]) < 0.9 else (0.0, 0.0, 1.0)
        raw_a2 = ref
    proj2 = _dot3(raw_a2, u1)
    u2 = _norm3((raw_a2[0] - proj2 * u1[0], raw_a2[1] - proj2 * u1[1], raw_a2[2] - proj2 * u1[2]))
    if u2 is None:
        ref = (0.0, 1.0, 0.0) if abs(u1[1]) < 0.9 else (0.0, 0.0, 1.0)
        proj2 = _dot3(ref, u1)
        u2 = _norm3((ref[0] - proj2 * u1[0], ref[1] - proj2 * u1[1], ref[2] - proj2 * u1[2]))
    if u2 is None:
        return _IDENTITY_XFORM

    u3_rh = _norm3(_cross3(u1, u2))
    if u3_rh is None:
        return _IDENTITY_XFORM
    if ax3_id is not None and ax3_id in dir_map:
        raw_a3 = dir_map[ax3_id]
        # Preserve mirror/left-handed sign when axis3 opposes u1 x u2
        u3 = (-u3_rh[0], -u3_rh[1], -u3_rh[2]) if _dot3(raw_a3, u3_rh) < 0.0 else u3_rh
    else:
        u3 = u3_rh

    rot_scaled = (
        (u1[0] * scl, u2[0] * scl, u3[0] * scl),
        (u1[1] * scl, u2[1] * scl, u3[1] * scl),
        (u1[2] * scl, u2[2] * scl, u3[2] * scl),
    )
    return (rot_scaled, origin)


def _relative_axis_xform(
    src_axis: int,
    dst_axis: int,
    axis_map: dict[int, tuple[int, int | None, int | None]],
    cp_map: dict[int, tuple[float, float, float]],
    dir_map: dict[int, tuple[float, float, float]],
) -> tuple[tuple[tuple[float, float, float], ...], tuple[float, float, float]]:
    """Compute rigid transform mapping points from src_axis coordinates into dst_axis coordinates."""
    f_src = _axis_frame(src_axis, axis_map, cp_map, dir_map)
    f_dst = _axis_frame(dst_axis, axis_map, cp_map, dir_map)
    if f_src is None or f_dst is None:
        return _IDENTITY_XFORM
    r_src, o_src = f_src
    r_dst, o_dst = f_dst
    r_rel = _mat3_mul(r_dst, _mat3_transpose(r_src))
    ro_src = _mat3_vec(r_rel, o_src)
    t_rel = (o_dst[0] - ro_src[0], o_dst[1] - ro_src[1], o_dst[2] - ro_src[2])
    return (r_rel, t_rel)


def _is_nontrivial_xform(xform: tuple[tuple[tuple[float, float, float], ...], tuple[float, float, float]]) -> bool:
    r, t = xform
    if abs(t[0]) > 1e-6 or abs(t[1]) > 1e-6 or abs(t[2]) > 1e-6:
        return True
    for i in range(3):
        for j in range(3):
            expected = 1.0 if i == j else 0.0
            if abs(r[i][j] - expected) > 1e-6:
                return True
    return False


def _extract_step_refs_outside_strings(body: str) -> list[int]:
    cleaned = _STEP_STR_RE.sub("''", body)
    return [int(m.group(1)) for m in _STEP_REF_RE.finditer(cleaned)]


def _parse_step_entity_type_and_name(body: str) -> tuple[str, str]:
    stripped = body.lstrip()
    if stripped.startswith("("):
        return ("COMPLEX", "")
    m = re.match(r"([A-Z0-9_]+)\s*\(\s*(?:'((?:''|[^'])*)')?", stripped)
    if not m:
        return ("", "")
    return (m.group(1), (m.group(2) or "").replace("''", "'"))


def _detect_step_unit(text: str) -> str:
    if re.search(r"SI_UNIT\s*\(\s*\.MILLI\.\s*,\s*\.METRE\.\s*\)", text):
        return "mm"
    if re.search(r"CONVERSION_BASED_UNIT\s*\(\s*'INCH'", text, re.I):
        return "in"
    if re.search(r"SI_UNIT\s*\(\s*\$\s*,\s*\.METRE\.\s*\)", text):
        return "m"
    return "mm"


def preview_step_bytes(data: bytes, *, max_points: int = MAX_STEP_POINTS) -> dict[str, Any]:
    """Inspect ISO-10303-21 STEP metadata, 7-bit ASCII purity, hierarchical assemblies, and assembled 3D cloud."""
    ascii_pure = all(b < 128 for b in data)
    raw_text = data.decode("utf-8", errors="replace")
    if "ISO-10303-21" not in raw_text[:1024]:
        raise DeliverableError("STEP_INVALID", "文件缺少 ISO-10303-21 STEP 文件头", 422)

    text = _STEP_COMMENT_RE.sub(" ", raw_text)
    schema_match = _STEP_SCHEMA_RE.search(text[:16384])
    fname_match = _STEP_FILENAME_RE.search(text[:16384])
    schema = schema_match.group(1) if schema_match else "UNKNOWN"
    header_name = fname_match.group(1) if fname_match else ""
    header_timestamp = fname_match.group(2) if fname_match else ""
    unit_hint = _detect_step_unit(text)

    counts: dict[str, int] = {}
    for m in _STEP_ENTITY_RE.finditer(text):
        etype = m.group(1)
        counts[etype] = counts.get(etype, 0) + 1

    products: list[str] = []
    for m in _STEP_PRODUCT_RE.finditer(text):
        name = (m.group(2) or m.group(1) or "").strip()
        if name and name not in products:
            products.append(name)
            if len(products) >= 64:
                break

    solids: list[str] = []
    solid_name_by_id: dict[int, str] = {}
    for m in _STEP_SOLID_RE.finditer(text):
        name = m.group(1).strip() or f"Solid_{len(solids) + 1}"
        solids.append(name)
        if len(solids) >= 64:
            break

    # Build entity graph to exclude auxiliary placement / sphere curvature center points
    cp_map: dict[int, tuple[float, float, float]] = {}
    for m in _STEP_CP_RE.finditer(text):
        cid = int(m.group(1))
        x, y, z = float(m.group(2)), float(m.group(3)), float(m.group(4))
        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
            continue
        if abs(x) > 1e6 or abs(y) > 1e6 or abs(z) > 1e6:
            continue
        cp_map[cid] = (x, y, z)

    dir_map: dict[int, tuple[float, float, float]] = {}
    for m in _STEP_DIR_RE.finditer(text):
        did = int(m.group(1))
        vec = _norm3((float(m.group(2)), float(m.group(3)), float(m.group(4))))
        if vec is not None:
            dir_map[did] = vec

    axis_map: dict[int, tuple[int, int | None, int | None]] = {}
    axis_cp_ids: set[int] = set()
    for m in _STEP_AXIS_RE.finditer(text):
        aid = int(m.group(1))
        loc_id = int(m.group(2))
        z_id = int(m.group(3)) if m.group(3) else None
        x_id = int(m.group(4)) if m.group(4) else None
        axis_map[aid] = (loc_id, z_id, x_id)
        axis_cp_ids.add(loc_id)

    cto_map: dict[int, tuple[int | None, int | None, int, float, int | None]] = {}
    for m in _STEP_CTO_3D_RE.finditer(text):
        cid = int(m.group(1))
        ax1_id = int(m.group(2)) if m.group(2) else None
        ax2_id = int(m.group(3)) if m.group(3) else None
        loc_id = int(m.group(4))
        scl = float(m.group(5)) if m.group(5) else 1.0
        ax3_id = int(m.group(6)) if m.group(6) else None
        cto_map[cid] = (ax1_id, ax2_id, loc_id, scl, ax3_id)
        axis_cp_ids.add(loc_id)

    vertex_map: dict[int, int] = {}
    vertex_cp_ids: set[int] = set()
    for m in _STEP_VERTEX_RE.finditer(text):
        vid = int(m.group(1))
        cp_id = int(m.group(2))
        vertex_map[vid] = cp_id
        vertex_cp_ids.add(cp_id)

    line_cp_map: dict[int, int] = {int(m.group(1)): int(m.group(2)) for m in _STEP_LINE_RE.finditer(text)}
    trimmed_basis_ids: set[int] = {int(m.group(2)) for m in _STEP_TRIMMED_RE.finditer(text)}

    edge_geom_ids: set[int] = set()
    edge_curve_map: dict[int, tuple[int, int, int, bool]] = {}
    closed_circle_edges: list[tuple[int, int]] = []
    closed_circle_edge_by_eid: dict[int, tuple[int, int]] = {}
    for m in _STEP_EDGE_RE.finditer(text):
        eid_ec = int(m.group(1))
        v1, v2, geom_id = int(m.group(2)), int(m.group(3)), int(m.group(4))
        same_sense = (m.group(5) or "T") == "T"
        edge_geom_ids.add(geom_id)
        edge_curve_map[eid_ec] = (v1, v2, geom_id, same_sense)
        if v1 == v2:
            closed_circle_edges.append((v1, geom_id))
            closed_circle_edge_by_eid[eid_ec] = (v1, geom_id)

    circle_map: dict[int, tuple[int, float]] = {}
    for m in _STEP_CIRCLE_RE.finditer(text):
        radius = float(m.group(3))
        if math.isfinite(radius) and 0.0 < radius < 1e5:
            circle_map[int(m.group(1))] = (int(m.group(2)), radius)

    sphere_map: dict[int, tuple[int, float]] = {}
    for m in _STEP_SPHERE_RE.finditer(text):
        radius = float(m.group(3))
        if math.isfinite(radius) and 0.0 < radius < 1e5:
            sphere_map[int(m.group(1))] = (int(m.group(2)), radius)

    colour_rgb_map: dict[int, str] = {}
    for m in _STEP_COLOUR_RE.finditer(text):
        cid = int(m.group(1))
        r = max(0, min(255, round(float(m.group(2)) * 255.0)))
        g = max(0, min(255, round(float(m.group(3)) * 255.0)))
        b = max(0, min(255, round(float(m.group(4)) * 255.0)))
        colour_rgb_map[cid] = f"#{r:02x}{g:02x}{b:02x}"

    edge_only_line_cp_ids = {
        cp_id for lid, cp_id in line_cp_map.items()
        if lid in edge_geom_ids and lid not in trimmed_basis_ids
    }
    excluded_cp_ids = (axis_cp_ids | edge_only_line_cp_ids) - vertex_cp_ids
    geom_cp_ids = [cid for cid in cp_map if cid not in excluded_cp_ids]

    excluded_aux_points = len(cp_map) - len(geom_cp_ids)
    # Minimal synthetic STEP files may contain only bare CARTESIAN_POINTs or AXIS2 placements
    if not geom_cp_ids and cp_map:
        geom_cp_ids = list(cp_map.keys())
        excluded_aux_points = 0
    geom_cp_set = set(geom_cp_ids)

    # Parse statement-level STEP assembly graph (ITEM_DEFINED_TRANSFORMATION,
    # REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION, NEXT_ASSEMBLY_USAGE_OCCURRENCE)
    data_start = text.find("DATA;")
    data_section = text[data_start + 5:] if data_start >= 0 else text

    rep_info: dict[int, dict[str, Any]] = {}
    idt_map: dict[int, tuple[int, int]] = {}
    rep_map_table: dict[int, tuple[int, int]] = {}          # rep_map_id -> (origin_axis_id, mapped_rep_id)
    mapped_item_table: dict[int, tuple[str, int, int]] = {} # mapped_item_id -> (name, rep_map_id, target_id)
    rrwt_records: list[tuple[int, int, int, int]] = []      # (eid, rep1, rep2, xform_id)
    plain_srr_records: list[tuple[int, int]] = []           # (rep1, rep2)
    pds_to_def: dict[int, int] = {}
    sdr_pairs: list[tuple[int, int]] = []                   # (pds_id, rep_id)
    nauo_map: dict[int, tuple[str, int, int]] = {}          # nauo_id -> (name, parent_pd, child_pd)
    cdsr_map: dict[int, int] = {}                           # rrwt_eid -> pds_id
    entity_refs: dict[int, list[int]] = {}
    entity_type_map: dict[int, str] = {}
    oriented_edge_map: dict[int, int] = {}
    oriented_edge_sense: dict[int, bool] = {}
    edge_loop_map: dict[int, list[int]] = {}
    bound_loop_map: dict[int, int] = {}
    advanced_face_map: dict[int, tuple[list[int], int]] = {}
    advanced_face_sense: dict[int, bool] = {}
    cyl_map: dict[int, tuple[int, float]] = {}
    cone_map: dict[int, tuple[int, float, float]] = {}
    plane_map: dict[int, int] = {}
    closed_shell_map: dict[int, list[int]] = {}
    solid_defs: list[tuple[int, str, int]] = []
    styled_items: list[tuple[list[int], int]] = []
    style_refs: dict[int, list[int]] = {}

    has_assembly_keywords = (
        "ITEM_DEFINED_TRANSFORMATION" in data_section
        or "CARTESIAN_TRANSFORMATION_OPERATOR_3D" in data_section
        or "MAPPED_ITEM" in data_section
        or "SHAPE_REPRESENTATION" in data_section
        or "NEXT_ASSEMBLY_USAGE_OCCURRENCE" in data_section
    )
    has_brep_wireframe = bool(edge_curve_map) and (
        "MANIFOLD_SOLID_BREP" in data_section or "ADVANCED_FACE" in data_section or "CLOSED_SHELL" in data_section
    )

    def _trailing_flag_true(body_str: str) -> bool:
        tail = body_str.rsplit(",", 1)[-1].strip().upper()
        return tail.startswith(".T.")

    if has_assembly_keywords or has_brep_wireframe or colour_rgb_map:
        for m in _STEP_STMT_RE.finditer(data_section):
            eid = int(m.group(1))
            body = m.group(2)
            etype, ename = _parse_step_entity_type_and_name(body)
            entity_type_map[eid] = etype

            if etype == "MANIFOLD_SOLID_BREP":
                clean_sname = ename.strip() or f"Solid_{len(solid_name_by_id) + 1}"
                solid_name_by_id[eid] = clean_sname
                refs = _extract_step_refs_outside_strings(body)
                if refs:
                    solid_defs.append((eid, clean_sname, refs[0]))
            elif etype == "CLOSED_SHELL":
                refs = _extract_step_refs_outside_strings(body)
                if refs:
                    closed_shell_map[eid] = refs
            elif etype == "ADVANCED_FACE":
                refs = _extract_step_refs_outside_strings(body)
                if len(refs) >= 2:
                    advanced_face_map[eid] = (refs[:-1], refs[-1])
                    advanced_face_sense[eid] = _trailing_flag_true(body)
            elif etype in {"FACE_OUTER_BOUND", "FACE_BOUND"}:
                refs = _extract_step_refs_outside_strings(body)
                if refs:
                    bound_loop_map[eid] = refs[0]
            elif etype == "EDGE_LOOP":
                refs = _extract_step_refs_outside_strings(body)
                if refs:
                    edge_loop_map[eid] = refs
            elif etype == "ORIENTED_EDGE":
                refs = _extract_step_refs_outside_strings(body)
                if refs:
                    oriented_edge_map[eid] = refs[-1]
                    oriented_edge_sense[eid] = _trailing_flag_true(body)
            elif etype == "CYLINDRICAL_SURFACE":
                refs = _extract_step_refs_outside_strings(body)
                if refs:
                    try:
                        rad = float(body.rsplit(",", 1)[-1].strip().rstrip(")"))
                        if math.isfinite(rad) and 0.0 < rad < 1e5:
                            cyl_map[eid] = (refs[0], rad)
                    except ValueError:
                        pass
            elif etype == "CONICAL_SURFACE":
                refs = _extract_step_refs_outside_strings(body)
                parts = body.rsplit(",", 2)
                if refs and len(parts) == 3:
                    try:
                        r0 = float(parts[1].strip())
                        sa = float(parts[2].strip().rstrip(")"))
                        if math.isfinite(r0) and math.isfinite(sa) and r0 >= 0.0 and 0.0 < abs(sa) < math.pi * 0.499:
                            cone_map[eid] = (refs[0], r0, sa)
                    except ValueError:
                        pass
            elif etype == "PLANE":
                refs = _extract_step_refs_outside_strings(body)
                if refs:
                    plane_map[eid] = refs[0]
            elif etype == "STYLED_ITEM":
                refs = _extract_step_refs_outside_strings(body)
                if len(refs) >= 2:
                    styled_items.append((refs[:-1], refs[-1]))
            elif etype in {
                "PRESENTATION_STYLE_ASSIGNMENT",
                "SURFACE_STYLE_USAGE",
                "SURFACE_SIDE_STYLE",
                "SURFACE_STYLE_FILL_AREA",
                "FILL_AREA_STYLE",
                "FILL_AREA_STYLE_COLOUR",
                "CURVE_STYLE",
            }:
                refs = _extract_step_refs_outside_strings(body)
                if refs:
                    style_refs[eid] = refs

            if etype in _STEP_REP_TYPES:
                # Format: REP_TYPE('name', (#item1, #item2, ...), #context)
                cleaned_rep = _STEP_STR_RE.sub("''", body)
                m_items = re.search(r"\(\s*''\s*,\s*\(([^)]*)\)", cleaned_rep, re.S)
                items = [int(x) for x in _STEP_REF_RE.findall(m_items.group(1))] if m_items else []
                rep_info[eid] = {"type": etype, "name": ename.strip(), "items": items, "item_set": set(items)}
                continue
            if etype == "ITEM_DEFINED_TRANSFORMATION":
                refs = _extract_step_refs_outside_strings(body)
                if len(refs) >= 2:
                    idt_map[eid] = (refs[0], refs[1])
                continue
            if etype == "REPRESENTATION_MAP":
                refs = _extract_step_refs_outside_strings(body)
                if len(refs) >= 2:
                    rep_map_table[eid] = (refs[0], refs[1])
                continue
            if etype == "MAPPED_ITEM":
                refs = _extract_step_refs_outside_strings(body)
                if len(refs) >= 2:
                    mapped_item_table[eid] = (ename.strip(), refs[0], refs[1])
                continue
            if etype == "SHAPE_REPRESENTATION_RELATIONSHIP":
                refs = _extract_step_refs_outside_strings(body)
                if len(refs) >= 2:
                    plain_srr_records.append((refs[0], refs[1]))
                continue
            if etype == "PRODUCT_DEFINITION_SHAPE":
                refs = _extract_step_refs_outside_strings(body)
                if refs:
                    pds_to_def[eid] = refs[0]
                continue
            if etype == "SHAPE_DEFINITION_REPRESENTATION":
                refs = _extract_step_refs_outside_strings(body)
                if len(refs) >= 2:
                    sdr_pairs.append((refs[0], refs[1]))
                continue
            if etype == "NEXT_ASSEMBLY_USAGE_OCCURRENCE":
                refs = _extract_step_refs_outside_strings(body)
                if len(refs) >= 2:
                    m_names = re.findall(r"'((?:''|[^'])*)'", body)
                    occ_name = (m_names[1] if len(m_names) > 1 and m_names[1] else (m_names[0] if m_names else "")).replace("''", "'").strip()
                    nauo_map[eid] = (occ_name, refs[0], refs[1])
                continue
            if etype == "CONTEXT_DEPENDENT_SHAPE_REPRESENTATION":
                refs = _extract_step_refs_outside_strings(body)
                if len(refs) >= 2:
                    cdsr_map[refs[0]] = refs[1]
                continue
            if etype == "COMPLEX" and "REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION" in body:
                # Strip quoted strings first so '#' inside part names (e.g. 'Lens #1') never breaks ref matching
                cleaned_body = _STEP_STR_RE.sub("''", body)
                m_rr = re.search(r"REPRESENTATION_RELATIONSHIP\s*\([^)]*#(\d+)\s*,\s*#(\d+)\s*\)", cleaned_body, re.S)
                m_wt = re.search(r"REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION\s*\(\s*#(\d+)\s*\)", cleaned_body, re.S)
                if m_rr and m_wt:
                    rrwt_records.append((eid, int(m_rr.group(1)), int(m_rr.group(2)), int(m_wt.group(1))))
                continue

            if etype not in _STEP_SKIP_TRAVERSE_TYPES:
                refs = _extract_step_refs_outside_strings(body)
                if refs:
                    entity_refs[eid] = refs

    # Resolve hierarchical assembly DAG when transformations / representation links exist
    pd_to_reps: dict[int, set[int]] = {}
    for pds_id, rep_id in sdr_pairs:
        pd_id = pds_to_def.get(pds_id)
        if pd_id is not None:
            pd_to_reps.setdefault(pd_id, set()).add(rep_id)

    adj: dict[int, list[tuple[int, tuple[tuple[tuple[float, float, float], ...], tuple[float, float, float]], str]]] = {}
    child_reps: set[int] = set()
    assembly_transform_count = 0

    for r1, r2 in plain_srr_records:
        t1 = rep_info.get(r1, {}).get("type", "")
        t2 = rep_info.get(r2, {}).get("type", "")
        if t1 == "SHAPE_REPRESENTATION" and t2 in _STEP_GEOM_REP_TYPES:
            adj.setdefault(r1, []).append((r2, _IDENTITY_XFORM, ""))
            child_reps.add(r2)
        elif t2 == "SHAPE_REPRESENTATION" and t1 in _STEP_GEOM_REP_TYPES:
            adj.setdefault(r2, []).append((r1, _IDENTITY_XFORM, ""))
            child_reps.add(r1)
        elif r1 in rep_info and r2 in rep_info:
            adj.setdefault(r1, []).append((r2, _IDENTITY_XFORM, ""))
            child_reps.add(r2)

    for rrwt_eid, r1, r2, xform_id in rrwt_records:
        is_idt = xform_id in idt_map
        is_cto = xform_id in cto_map
        if not is_idt and not is_cto:
            continue
        # Default ISO 10303-43 convention: rep_1 is child component, rep_2 is parent assembly
        child_rep, parent_rep = r1, r2
        label = ""

        pds_id = cdsr_map.get(rrwt_eid)
        nauo_id = pds_to_def.get(pds_id) if pds_id is not None else None
        if nauo_id is not None and nauo_id in nauo_map:
            occ_name, parent_pd, child_pd = nauo_map[nauo_id]
            label = occ_name
            parent_pd_reps = pd_to_reps.get(parent_pd, set())
            child_pd_reps = pd_to_reps.get(child_pd, set())
            if r1 in parent_pd_reps and r2 in child_pd_reps:
                parent_rep, child_rep = r1, r2
            elif r2 in parent_pd_reps and r1 in child_pd_reps:
                parent_rep, child_rep = r2, r1

        if is_idt:
            a1, a2 = idt_map[xform_id]
            child_items = rep_info.get(child_rep, {}).get("item_set", set())
            parent_items = rep_info.get(parent_rep, {}).get("item_set", set())
            if a1 in child_items and a2 in parent_items:
                src_axis, dst_axis = a1, a2
            elif a2 in child_items and a1 in parent_items:
                src_axis, dst_axis = a2, a1
            else:
                src_axis, dst_axis = a1, a2
            rel_xform = _relative_axis_xform(src_axis, dst_axis, axis_map, cp_map, dir_map)
        else:
            rel_xform = _cto3d_xform(xform_id, cto_map, cp_map, dir_map)

        if _is_nontrivial_xform(rel_xform):
            assembly_transform_count += 1
        adj.setdefault(parent_rep, []).append((child_rep, rel_xform, label))
        child_reps.add(child_rep)

    # Support MAPPED_ITEM / REPRESENTATION_MAP instancing owned directly by a SHAPE_REPRESENTATION
    # (never touches presentation DRAUGHTING_MODEL maps which are outside rep_info).
    for parent_rid, info in rep_info.items():
        for item_id in info["items"]:
            mi = mapped_item_table.get(item_id)
            if not mi:
                continue
            mi_name, rmap_id, target_id = mi
            rmap = rep_map_table.get(rmap_id)
            if not rmap:
                continue
            origin_axis_id, mapped_rep_id = rmap
            if mapped_rep_id not in rep_info or mapped_rep_id == parent_rid:
                continue
            if target_id in cto_map:
                tgt_xform = _cto3d_xform(target_id, cto_map, cp_map, dir_map)
                # Map from origin_axis -> world -> target CTO
                f_src = _axis_frame(origin_axis_id, axis_map, cp_map, dir_map)
                if f_src is not None:
                    r_src, o_src = f_src
                    r_inv = _mat3_transpose(r_src)
                    ro_inv = _mat3_vec(r_inv, o_src)
                    src_inv = (r_inv, (-ro_inv[0], -ro_inv[1], -ro_inv[2]))
                    rel_xform = _compose_xform(tgt_xform, src_inv)
                else:
                    rel_xform = tgt_xform
            else:
                rel_xform = _relative_axis_xform(origin_axis_id, target_id, axis_map, cp_map, dir_map)
            if _is_nontrivial_xform(rel_xform):
                assembly_transform_count += 1
            adj.setdefault(parent_rid, []).append((mapped_rep_id, rel_xform, mi_name))
            child_reps.add(mapped_rep_id)

    # Collect geometry ownership per representation when assembly edges exist
    rep_geom_cache: dict[int, tuple[list[int], list[tuple[int, int]], list[str]]] = {}

    def get_rep_geometry(rid: int) -> tuple[list[int], list[tuple[int, int]], list[str]]:
        cached = rep_geom_cache.get(rid)
        if cached is not None:
            return cached
        info = rep_info.get(rid)
        if not info:
            res = ([], [], [])
            rep_geom_cache[rid] = res
            return res
        visited: set[int] = set()
        queue = list(info["items"])
        owned_cps: list[int] = []
        owned_cp_seen: set[int] = set()
        owned_circles: list[tuple[int, int]] = []
        owned_circle_seen: set[int] = set()
        owned_solids: list[str] = []
        while queue:
            cur = queue.pop()
            if cur in visited or cur in rep_info:
                continue
            visited.add(cur)
            if cur in geom_cp_set and cur not in owned_cp_seen:
                owned_cp_seen.add(cur)
                owned_cps.append(cur)
                continue
            if cur in closed_circle_edge_by_eid:
                vid, geom_id = closed_circle_edge_by_eid[cur]
                if geom_id not in owned_circle_seen:
                    owned_circle_seen.add(geom_id)
                    owned_circles.append((vid, geom_id))
            if cur in solid_name_by_id:
                owned_solids.append(solid_name_by_id[cur])
            if entity_type_map.get(cur) in _STEP_SKIP_TRAVERSE_TYPES:
                continue
            nxt = entity_refs.get(cur)
            if nxt:
                queue.extend(nxt)
        res = (owned_cps, owned_circles, owned_solids)
        rep_geom_cache[rid] = res
        return res

    raw_pts: list[list[float]] = []
    min_pt = [math.inf, math.inf, math.inf]
    max_pt = [-math.inf, -math.inf, -math.inf]

    def add_pt(x: float, y: float, z: float, local_bounds: tuple[list[float], list[float]] | None = None) -> None:
        for i, v in enumerate((x, y, z)):
            if v < min_pt[i]:
                min_pt[i] = v
            if v > max_pt[i]:
                max_pt[i] = v
            if local_bounds is not None:
                if v < local_bounds[0][i]:
                    local_bounds[0][i] = v
                if v > local_bounds[1][i]:
                    local_bounds[1][i] = v
        raw_pts.append([round(x, 4), round(y, 4), round(z, 4)])

    def emit_circle_ring(
        vid: int,
        geom_id: int,
        xform: tuple[tuple[tuple[float, float, float], ...], tuple[float, float, float]],
        local_bounds: tuple[list[float], list[float]] | None = None,
        ring_steps: int = 20,
    ) -> None:
        if geom_id not in circle_map:
            return
        axis_id, radius = circle_map[geom_id]
        axis_def = axis_map.get(axis_id)
        v_cp = cp_map.get(vertex_map.get(vid, -1))
        if not axis_def or v_cp is None:
            return
        loc_id, z_id, x_id = axis_def
        center = cp_map.get(loc_id)
        if center is None:
            return
        dist = math.sqrt((v_cp[0] - center[0]) ** 2 + (v_cp[1] - center[1]) ** 2 + (v_cp[2] - center[2]) ** 2)
        if abs(dist - radius) > max(0.05 * radius, 0.25):
            return
        z_dir = dir_map.get(z_id) if z_id is not None else (0.0, 0.0, 1.0)
        x_dir = dir_map.get(x_id) if x_id is not None else None
        if z_dir is None:
            return
        if x_dir is None:
            ref = (1.0, 0.0, 0.0) if abs(z_dir[0]) < 0.9 else (0.0, 1.0, 0.0)
            x_dir = _norm3(_cross3(z_dir, ref))
        if x_dir is None:
            return
        y_dir = _norm3(_cross3(z_dir, x_dir))
        if y_dir is None:
            return
        x_dir = _norm3(_cross3(y_dir, z_dir))
        if x_dir is None:
            return
        w_center = _apply_xform_pt(xform, center)
        w_x = _mat3_vec(xform[0], x_dir)
        w_y = _mat3_vec(xform[0], y_dir)
        steps = max(8, int(ring_steps))
        for k in range(steps):
            ang = (2.0 * math.pi * k) / steps
            ca, sa = math.cos(ang), math.sin(ang)
            px = w_center[0] + radius * (ca * w_x[0] + sa * w_y[0])
            py = w_center[1] + radius * (ca * w_x[1] + sa * w_y[1])
            pz = w_center[2] + radius * (ca * w_x[2] + sa * w_y[2])
            add_pt(px, py, pz, local_bounds)

    assemblies: list[dict[str, Any]] = []
    emitted_via_assembly = False
    placed_cp_ids: set[int] = set()

    if adj and rep_info:
        roots = [rid for rid in rep_info if rid not in child_reps and rid in adj]
        if not roots:
            roots = list(adj.keys())

        def traverse(
            rid: int,
            world_xform: tuple[tuple[tuple[float, float, float], ...], tuple[float, float, float]],
            label_stack: list[str],
            visited_path: set[int],
            depth: int,
        ) -> None:
            nonlocal emitted_via_assembly
            if depth > 16 or rid in visited_path:
                return
            next_visited = visited_path | {rid}
            owned_cps, owned_circles, owned_solids = get_rep_geometry(rid)
            if owned_cps or owned_circles:
                emitted_via_assembly = True
                lmin = [math.inf, math.inf, math.inf]
                lmax = [-math.inf, -math.inf, -math.inf]
                lbounds = (lmin, lmax)
                for cid in owned_cps:
                    placed_cp_ids.add(cid)
                    wx, wy, wz = _apply_xform_pt(world_xform, cp_map[cid])
                    add_pt(wx, wy, wz, lbounds)
                if owned_circles:
                    # Adaptive ring density guarantees later lenses in large assemblies still get full rim bounds
                    steps = 20 if len(raw_pts) < max_points * 2 else (12 if len(raw_pts) < max_points * 5 else 8)
                    for vid, geom_id in owned_circles[:120]:
                        emit_circle_ring(vid, geom_id, world_xform, lbounds, ring_steps=steps)
                comp_name = (
                    next((lb for lb in reversed(label_stack) if lb), "")
                    or rep_info.get(rid, {}).get("name", "")
                    or (owned_solids[0] if owned_solids else f"Component_{len(assemblies) + 1}")
                )
                if len(assemblies) < 64 and all(math.isfinite(v) for v in lmin):
                    assemblies.append({
                        "name": comp_name,
                        "solid_count": len(owned_solids),
                        "solids": owned_solids[:8],
                        "origin": [round(world_xform[1][0], 3), round(world_xform[1][1], 3), round(world_xform[1][2], 3)],
                        "bounds": {
                            "min": [round(v, 3) for v in lmin],
                            "max": [round(v, 3) for v in lmax],
                            "size": [round(lmax[i] - lmin[i], 3) for i in range(3)],
                        },
                    })
            for child_rid, rel_xform, edge_label in adj.get(rid, []):
                child_world = _compose_xform(world_xform, rel_xform)
                next_labels = label_stack + ([edge_label] if edge_label else [])
                traverse(child_rid, child_world, next_labels, next_visited, depth + 1)

        for root_id in roots:
            root_name = rep_info.get(root_id, {}).get("name", "")
            traverse(root_id, _IDENTITY_XFORM, [root_name] if root_name else [], set(), 0)

    if not emitted_via_assembly:
        for cid in geom_cp_ids:
            x, y, z = cp_map[cid]
            add_pt(x, y, z)
        if closed_circle_edges and len(raw_pts) < max_points * 3:
            seen_circles: set[int] = set()
            for vid, geom_id in closed_circle_edges:
                if geom_id in seen_circles:
                    continue
                seen_circles.add(geom_id)
                emit_circle_ring(vid, geom_id, _IDENTITY_XFORM)
    else:
        # Include any unplaced stray geometry CPs not referenced by a traversed representation
        for cid in geom_cp_ids:
            if cid not in placed_cp_ids:
                x, y, z = cp_map[cid]
                add_pt(x, y, z)

    # Extract true 3D B-Rep CAD wireframe (LINE + full/partial CIRCLE + SPHERICAL_SURFACE meridians)
    solid_xforms: dict[int, list[tuple[tuple[tuple[float, float, float], ...], tuple[float, float, float]]]] = {}
    if adj and rep_info:
        roots_wf = [rid for rid in rep_info if rid not in child_reps and rid in adj] or list(adj.keys())

        def _collect_solid_xforms(rid: int, wx: tuple[tuple[tuple[float, float, float], ...], tuple[float, float, float]], seen: set[int], depth: int) -> None:
            if depth > 16 or rid in seen:
                return
            nxt_seen = seen | {rid}
            info = rep_info.get(rid)
            if info:
                for it in info["items"]:
                    if it in solid_name_by_id:
                        solid_xforms.setdefault(it, []).append(wx)
            for child_rid, rel_x, _ in adj.get(rid, []):
                _collect_solid_xforms(child_rid, _compose_xform(wx, rel_x), nxt_seen, depth + 1)

        for r0 in roots_wf:
            _collect_solid_xforms(r0, _IDENTITY_XFORM, set(), 0)

    for rid, info in rep_info.items():
        if rid not in adj and rid not in child_reps:
            for it in info["items"]:
                if it in solid_name_by_id:
                    solid_xforms.setdefault(it, []).append(_IDENTITY_XFORM)

    def _resolve_style_color(start_ids: list[int]) -> str | None:
        stack = list(start_ids)
        seen: set[int] = set()
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            if cur in colour_rgb_map:
                return colour_rgb_map[cur]
            for nxt in style_refs.get(cur, ()):
                stack.append(nxt)
        return None

    face_to_solid: dict[int, int] = {}
    solid_to_idx: dict[int, int] = {}
    for s_idx, (sid, _sname, shell_id) in enumerate(solid_defs):
        solid_to_idx[sid] = s_idx
        for fid in closed_shell_map.get(shell_id, ()):
            face_to_solid[fid] = s_idx

    raw_solid_colors: dict[int, str] = {}
    for st_refs, tgt_id in styled_items:
        col = _resolve_style_color(st_refs)
        if not col:
            continue
        if tgt_id in solid_to_idx:
            raw_solid_colors.setdefault(solid_to_idx[tgt_id], col)
        elif tgt_id in face_to_solid:
            raw_solid_colors.setdefault(face_to_solid[tgt_id], col)

    fallback_palette = ["#4f81bd", "#c0504d", "#8064a2", "#9bbb59", "#4bacc6", "#f79646", "#64748b"]
    solid_colors: list[dict[str, Any]] = []
    wireframe_polylines: list[dict[str, Any]] = []
    solid_edge_counts: dict[int, int] = {}

    def _emit_wf_poly(pts_list: list[tuple[float, float, float]], s_idx: int, col: str, kind: str, closed: bool, wx) -> None:
        if len(pts_list) < 2:
            return
        transformed: list[list[float]] = []
        for pt in pts_list:
            tx, ty, tz = _apply_xform_pt(wx, pt)
            for i, v in enumerate((tx, ty, tz)):
                if v < min_pt[i]:
                    min_pt[i] = v
                if v > max_pt[i]:
                    max_pt[i] = v
            transformed.append([round(tx, 3), round(ty, 3), round(tz, 3)])
        wireframe_polylines.append({
            "pts": transformed,
            "solid": s_idx,
            "color": col,
            "kind": kind,
            "closed": closed,
        })
        solid_edge_counts[s_idx] = solid_edge_counts.get(s_idx, 0) + 1

    def _edge_pts(ec_id: int) -> tuple[list[tuple[float, float, float]], bool, str] | None:
        ec = edge_curve_map.get(ec_id)
        if not ec:
            return None
        v1, v2, geom_id, same_sense = ec
        p1 = cp_map.get(vertex_map.get(v1, -1))
        p2 = cp_map.get(vertex_map.get(v2, -1))
        if p1 is None or p2 is None:
            return None
        if geom_id in line_cp_map or geom_id not in circle_map:
            if math.sqrt((p2[0] - p1[0]) ** 2 + (p2[1] - p1[1]) ** 2 + (p2[2] - p1[2]) ** 2) <= 1e-6:
                return None
            return ([p1, p2], False, "line")

        axis_id, radius = circle_map[geom_id]
        axis_def = axis_map.get(axis_id)
        if not axis_def:
            return None
        c = cp_map.get(axis_def[0])
        if c is None:
            return None
        z_dir = dir_map.get(axis_def[1]) if axis_def[1] is not None else (0.0, 0.0, 1.0)
        if z_dir is None:
            return None
        x_dir = dir_map.get(axis_def[2]) if axis_def[2] is not None else None
        if x_dir is None:
            ref = (1.0, 0.0, 0.0) if abs(z_dir[0]) < 0.9 else (0.0, 1.0, 0.0)
            x_dir = _norm3(_cross3(z_dir, ref))
        if x_dir is None:
            return None
        y_dir = _norm3(_cross3(z_dir, x_dir))
        if y_dir is None:
            return None
        x_dir = _norm3(_cross3(y_dir, z_dir))
        if x_dir is None:
            return None

        if v1 == v2 or math.sqrt((p2[0] - p1[0]) ** 2 + (p2[1] - p1[1]) ** 2 + (p2[2] - p1[2]) ** 2) <= 1e-5:
            steps = 28
            ring = [
                (
                    c[0] + radius * (math.cos(2.0 * math.pi * k / steps) * x_dir[0] + math.sin(2.0 * math.pi * k / steps) * y_dir[0]),
                    c[1] + radius * (math.cos(2.0 * math.pi * k / steps) * x_dir[1] + math.sin(2.0 * math.pi * k / steps) * y_dir[1]),
                    c[2] + radius * (math.cos(2.0 * math.pi * k / steps) * x_dir[2] + math.sin(2.0 * math.pi * k / steps) * y_dir[2]),
                )
                for k in range(steps)
            ]
            return (ring, True, "circle")

        d1 = (p1[0] - c[0], p1[1] - c[1], p1[2] - c[2])
        d2 = (p2[0] - c[0], p2[1] - c[1], p2[2] - c[2])
        a1 = math.atan2(_dot3(d1, y_dir), _dot3(d1, x_dir))
        a2 = math.atan2(_dot3(d2, y_dir), _dot3(d2, x_dir))
        if same_sense:
            sweep = (a2 - a1) % (2.0 * math.pi)
            if sweep < 1e-4:
                sweep = 2.0 * math.pi
        else:
            sweep = -((a1 - a2) % (2.0 * math.pi))
            if abs(sweep) < 1e-4:
                sweep = -2.0 * math.pi
        steps = max(8, min(28, int(math.ceil(abs(sweep) / (math.pi / 14.0)))))
        arc = [
            (
                c[0] + radius * (math.cos(a1 + sweep * (k / steps)) * x_dir[0] + math.sin(a1 + sweep * (k / steps)) * y_dir[0]),
                c[1] + radius * (math.cos(a1 + sweep * (k / steps)) * x_dir[1] + math.sin(a1 + sweep * (k / steps)) * y_dir[1]),
                c[2] + radius * (math.cos(a1 + sweep * (k / steps)) * x_dir[2] + math.sin(a1 + sweep * (k / steps)) * y_dir[2]),
            )
            for k in range(steps + 1)
        ]
        return (arc, False, "circle")

    seen_solid_ec: set[tuple[int, int, int]] = set()
    edge_sources: list[tuple[int, str, list[int], list[Any]]] = []
    if solid_defs:
        for s_idx, (sid, sname, shell_id) in enumerate(solid_defs):
            fids = closed_shell_map.get(shell_id, [])
            xforms = solid_xforms.get(sid) or [_IDENTITY_XFORM]
            edge_sources.append((s_idx, sname, fids, xforms))
    elif edge_curve_map:
        # Standalone open shell / surface STEP without MANIFOLD_SOLID_BREP
        all_fids = list(advanced_face_map.keys())
        edge_sources.append((0, products[0] if products else "Shape", all_fids, [_IDENTITY_XFORM]))

    for s_idx, sname, fids, xforms in edge_sources:
        col = raw_solid_colors.get(s_idx, fallback_palette[s_idx % len(fallback_palette)])
        face_ecs: list[tuple[int, list[int]]] = []
        all_ecs: list[int] = []
        if fids:
            for fid in fids:
                fdef = advanced_face_map.get(fid)
                if not fdef:
                    continue
                b_ids, surf_id = fdef
                f_edge_ids: list[int] = []
                for bid in b_ids:
                    lid = bound_loop_map.get(bid)
                    if not lid:
                        continue
                    for oeid in edge_loop_map.get(lid, ()):
                        ec_id = oriented_edge_map.get(oeid)
                        if ec_id is not None:
                            f_edge_ids.append(ec_id)
                            all_ecs.append(ec_id)
                if surf_id in sphere_map and f_edge_ids:
                    face_ecs.append((surf_id, f_edge_ids))
        else:
            all_ecs = list(edge_curve_map.keys())

        for xf_i, wx in enumerate(xforms):
            for ec_id in all_ecs:
                if len(wireframe_polylines) >= MAX_STEP_EDGES:
                    break
                key = (s_idx, ec_id, xf_i)
                if key in seen_solid_ec:
                    continue
                seen_solid_ec.add(key)
                parsed_ec = _edge_pts(ec_id)
                if parsed_ec is None:
                    continue
                pts_e, is_closed, kind_e = parsed_ec
                _emit_wf_poly(pts_e, s_idx, col, kind_e, is_closed, wx)

        solid_colors.append({
            "index": s_idx,
            "name": sname,
            "color": col,
            "edge_count": solid_edge_counts.get(s_idx, 0),
        })

    # Analytic B-Rep face tessellation -> indexed shaded solid mesh (cylinder/cone/sphere/plane)
    MAX_STEP_TRIANGLES = 20000
    sm_verts: list[float] = []
    sm_norms: list[float] = []
    sm_tris: list[int] = []
    sm_solids: list[int] = []
    edge_cache_raw: dict[int, tuple[list[tuple[float, float, float]], bool, str] | None] = {}

    def _cached_edge(ec_id: int) -> tuple[list[tuple[float, float, float]], bool, str] | None:
        if ec_id not in edge_cache_raw:
            edge_cache_raw[ec_id] = _edge_pts(ec_id)
        return edge_cache_raw[ec_id]

    def _dist3(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
        return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)

    def _face_loops_and_edges(b_ids: list[int]) -> tuple[list[list[tuple[float, float, float]]], list[int]]:
        loops: list[list[tuple[float, float, float]]] = []
        f_ecs: list[int] = []
        for bid in b_ids:
            lid = bound_loop_map.get(bid)
            if not lid:
                continue
            loop_pts: list[tuple[float, float, float]] = []
            for oeid in edge_loop_map.get(lid, ()):
                ec_id = oriented_edge_map.get(oeid)
                if ec_id is None:
                    continue
                f_ecs.append(ec_id)
                ed = _cached_edge(ec_id)
                if not ed:
                    continue
                pts_raw, is_cl, _ = ed
                pts = list(pts_raw)
                if not oriented_edge_sense.get(oeid, True):
                    pts.reverse()
                if is_cl:
                    loop_pts.extend(pts)
                    continue
                if loop_pts and _dist3(loop_pts[-1], pts[0]) > _dist3(loop_pts[-1], pts[-1]) + 1e-4:
                    pts.reverse()
                for p in pts:
                    if not loop_pts or _dist3(loop_pts[-1], p) > 1e-5:
                        loop_pts.append(p)
            if len(loop_pts) >= 3 and _dist3(loop_pts[0], loop_pts[-1]) <= 1e-4:
                loop_pts.pop()
            if len(loop_pts) >= 3:
                loops.append(loop_pts)
        return loops, f_ecs

    def _axis_basis(axis_id: int):
        fr = _axis_frame(axis_id, axis_map, cp_map, dir_map)
        if fr is None:
            return None
        rot, org = fr
        u_ax = (rot[0][0], rot[1][0], rot[2][0])
        v_ax = (rot[0][1], rot[1][1], rot[2][1])
        z_ax = (rot[0][2], rot[1][2], rot[2][2])
        return org, u_ax, v_ax, z_ax

    def _theta_span(angles: list[float]) -> tuple[float, float]:
        if len(angles) < 3:
            return (0.0, 2.0 * math.pi)
        ang = sorted((a % (2.0 * math.pi)) for a in angles)
        max_gap = -1.0
        gap_i = 0
        for idx_a in range(len(ang)):
            nxt = ang[(idx_a + 1) % len(ang)]
            gap = (nxt - ang[idx_a]) if idx_a + 1 < len(ang) else (nxt + 2.0 * math.pi - ang[idx_a])
            if gap > max_gap:
                max_gap = gap
                gap_i = idx_a
        if max_gap < 0.28:
            return (0.0, 2.0 * math.pi)
        t_start = ang[(gap_i + 1) % len(ang)]
        span = 2.0 * math.pi - max_gap
        return (t_start, t_start + max(span, 1e-3))

    def _emit_tri(p0, p1, p2, n0, n1, n2, wx, s_idx: int) -> None:
        if len(sm_solids) >= MAX_STEP_TRIANGLES:
            return
        w0 = _apply_xform_pt(wx, p0)
        w1 = _apply_xform_pt(wx, p1)
        w2 = _apply_xform_pt(wx, p2)
        wn0 = _norm3(_mat3_vec(wx[0], n0)) or (0.0, 0.0, 1.0)
        wn1 = _norm3(_mat3_vec(wx[0], n1)) or wn0
        wn2 = _norm3(_mat3_vec(wx[0], n2)) or wn0
        e1 = (w1[0] - w0[0], w1[1] - w0[1], w1[2] - w0[2])
        e2 = (w2[0] - w0[0], w2[1] - w0[1], w2[2] - w0[2])
        fn = _cross3(e1, e2)
        if math.sqrt(fn[0] ** 2 + fn[1] ** 2 + fn[2] ** 2) <= 1e-10:
            return
        navg = (wn0[0] + wn1[0] + wn2[0], wn0[1] + wn1[1] + wn2[1], wn0[2] + wn1[2] + wn2[2])
        base = len(sm_verts) // 3
        if _dot3(fn, navg) < 0.0:
            pts_out = (w0, w2, w1)
            nrms_out = (wn0, wn2, wn1)
        else:
            pts_out = (w0, w1, w2)
            nrms_out = (wn0, wn1, wn2)
        for p in pts_out:
            sm_verts.extend((round(p[0], 4), round(p[1], 4), round(p[2], 4)))
        for n in nrms_out:
            sm_norms.extend((round(n[0], 3), round(n[1], 3), round(n[2], 3)))
        sm_tris.extend((base, base + 1, base + 2))
        sm_solids.append(s_idx)

    def _emit_quad_grid(grid_pts, grid_nrms, nh: int, nt: int, wx, s_idx: int) -> None:
        for i in range(nh):
            for j in range(nt):
                if len(sm_solids) >= MAX_STEP_TRIANGLES:
                    return
                p00, n00 = grid_pts[i][j], grid_nrms[i][j]
                p10, n10 = grid_pts[i + 1][j], grid_nrms[i + 1][j]
                p11, n11 = grid_pts[i + 1][j + 1], grid_nrms[i + 1][j + 1]
                p01, n01 = grid_pts[i][j + 1], grid_nrms[i][j + 1]
                if _dist3(p00, p11) > 1e-6:
                    if _dist3(p00, p10) > 1e-6 and _dist3(p10, p11) > 1e-6:
                        _emit_tri(p00, p10, p11, n00, n10, n11, wx, s_idx)
                    if _dist3(p00, p01) > 1e-6 and _dist3(p01, p11) > 1e-6:
                        _emit_tri(p00, p11, p01, n00, n11, n01, wx, s_idx)

    def _ray_poly_intersect_r(poly_uv: list[tuple[float, float]], cx: float, cy: float, dx: float, dy: float) -> float | None:
        best: float | None = None
        n_v = len(poly_uv)
        for k in range(n_v):
            ax, ay = poly_uv[k][0] - cx, poly_uv[k][1] - cy
            bx, by = poly_uv[(k + 1) % n_v][0] - cx, poly_uv[(k + 1) % n_v][1] - cy
            sx, sy = bx - ax, by - ay
            denom = dx * sy - dy * sx
            if abs(denom) <= 1e-10:
                continue
            t_ray = (ax * sy - ay * sx) / denom
            u_seg = (ax * dy - ay * dx) / denom
            if t_ray > 1e-6 and -1e-4 <= u_seg <= 1.0 + 1e-4:
                if best is None or t_ray < best:
                    best = t_ray
        return best

    def _tessellate_polygon_2d(poly_uv: list[tuple[float, float]]) -> list[tuple[int, int, int]]:
        n_v = len(poly_uv)
        if n_v < 3:
            return []
        area2 = sum(
            poly_uv[i][0] * poly_uv[(i + 1) % n_v][1] - poly_uv[(i + 1) % n_v][0] * poly_uv[i][1]
            for i in range(n_v)
        )
        idxs = list(range(n_v)) if area2 >= 0.0 else list(reversed(range(n_v)))
        tris_out: list[tuple[int, int, int]] = []
        guard = 0
        while len(idxs) > 3 and guard < n_v * n_v:
            guard += 1
            clipped = False
            m_len = len(idxs)
            for k in range(m_len):
                ia = idxs[(k - 1) % m_len]
                ib = idxs[k]
                ic = idxs[(k + 1) % m_len]
                ax, ay = poly_uv[ia]
                bx, by = poly_uv[ib]
                cx, cy = poly_uv[ic]
                if (bx - ax) * (cy - ay) - (by - ay) * (cx - ax) <= 1e-10:
                    continue
                inside = False
                for ot in idxs:
                    if ot in (ia, ib, ic):
                        continue
                    px, py = poly_uv[ot]
                    c1 = (bx - ax) * (py - ay) - (by - ay) * (px - ax)
                    c2 = (cx - bx) * (py - by) - (cy - by) * (px - bx)
                    c3 = (ax - cx) * (py - cy) - (ay - cy) * (px - cx)
                    if c1 >= -1e-9 and c2 >= -1e-9 and c3 >= -1e-9:
                        inside = True
                        break
                if not inside:
                    tris_out.append((ia, ib, ic))
                    del idxs[k]
                    clipped = True
                    break
            if not clipped:
                break
        if len(idxs) == 3:
            tris_out.append((idxs[0], idxs[1], idxs[2]))
        return tris_out

    for s_idx, _sname, fids, xforms in edge_sources:
        if not fids or len(sm_solids) >= MAX_STEP_TRIANGLES:
            continue
        for wx in xforms:
            for fid in fids:
                if len(sm_solids) >= MAX_STEP_TRIANGLES:
                    break
                fdef = advanced_face_map.get(fid)
                if not fdef:
                    continue
                b_ids, surf_id = fdef
                f_sense = advanced_face_sense.get(fid, True)
                loops, f_ecs = _face_loops_and_edges(b_ids)
                if not loops:
                    continue
                all_bnd_pts = [pt for lp in loops for pt in lp]

                if surf_id in cyl_map or surf_id in cone_map:
                    is_cone = surf_id in cone_map
                    if is_cone:
                        ax_id, r0, semi_ang = cone_map[surf_id]
                    else:
                        ax_id, r0 = cyl_map[surf_id]
                        semi_ang = 0.0
                    basis = _axis_basis(ax_id)
                    if not basis:
                        continue
                    org, u_ax, v_ax, z_ax = basis
                    hs: list[float] = []
                    angs: list[float] = []
                    r_actual: list[float] = []
                    for pt in all_bnd_pts:
                        dp = (pt[0] - org[0], pt[1] - org[1], pt[2] - org[2])
                        h = _dot3(dp, z_ax)
                        pu = _dot3(dp, u_ax)
                        pv = _dot3(dp, v_ax)
                        hs.append(h)
                        angs.append(math.atan2(pv, pu))
                        r_actual.append(math.hypot(pu, pv))
                    h_min, h_max = min(hs), max(hs)
                    if h_max - h_min <= 1e-5:
                        continue
                    t0, t1 = _theta_span(angs)
                    nh = max(1, min(5, int(math.ceil((h_max - h_min) / 8.0))))
                    nt = max(8, min(28, int(math.ceil(abs(t1 - t0) / (math.pi / 14.0)))))
                    sgn = 1.0
                    if is_cone:
                        ta = math.tan(semi_ang)
                        err_p = sum(abs(max(0.0, r0 + h * ta) - ra) for h, ra in zip(hs, r_actual))
                        err_m = sum(abs(max(0.0, r0 - h * ta) - ra) for h, ra in zip(hs, r_actual))
                        sgn = 1.0 if err_p <= err_m else -1.0
                    ta = math.tan(semi_ang) if is_cone else 0.0
                    ca, sa_abs = math.cos(semi_ang), math.sin(semi_ang)
                    ns_sign = 1.0 if f_sense else -1.0
                    g_pts, g_nrms = [], []
                    for i in range(nh + 1):
                        h = h_min + (h_max - h_min) * (i / nh)
                        rad_h = max(0.0, r0 + sgn * h * ta) if is_cone else r0
                        row_p, row_n = [], []
                        for j in range(nt + 1):
                            th = t0 + (t1 - t0) * (j / nt)
                            ct, st = math.cos(th), math.sin(th)
                            rdir = (ct * u_ax[0] + st * v_ax[0], ct * u_ax[1] + st * v_ax[1], ct * u_ax[2] + st * v_ax[2])
                            px = org[0] + h * z_ax[0] + rad_h * rdir[0]
                            py = org[1] + h * z_ax[1] + rad_h * rdir[1]
                            pz = org[2] + h * z_ax[2] + rad_h * rdir[2]
                            if is_cone:
                                nr = _norm3((
                                    ns_sign * (rdir[0] * ca - sgn * ta * ca * z_ax[0]),
                                    ns_sign * (rdir[1] * ca - sgn * ta * ca * z_ax[1]),
                                    ns_sign * (rdir[2] * ca - sgn * ta * ca * z_ax[2]),
                                )) or (ns_sign * rdir[0], ns_sign * rdir[1], ns_sign * rdir[2])
                            else:
                                nr = (ns_sign * rdir[0], ns_sign * rdir[1], ns_sign * rdir[2])
                            row_p.append((px, py, pz))
                            row_n.append(nr)
                        g_pts.append(row_p)
                        g_nrms.append(row_n)
                    _emit_quad_grid(g_pts, g_nrms, nh, nt, wx, s_idx)

                elif surf_id in sphere_map:
                    ax_id, r_sph = sphere_map[surf_id]
                    basis = _axis_basis(ax_id)
                    if not basis:
                        continue
                    c_sph = basis[0]
                    # Locate rim circle center(s) displaced from sphere center to determine spherical cap pole
                    rim_dirs: list[tuple[float, float, float]] = []
                    for ec_id in f_ecs:
                        ec = edge_curve_map.get(ec_id)
                        if not ec or ec[2] not in circle_map:
                            continue
                        c_ax = circle_map[ec[2]][0]
                        c_fr = axis_map.get(c_ax)
                        c_rim = cp_map.get(c_fr[0]) if c_fr else None
                        if c_rim and _dist3(c_rim, c_sph) > 1e-4:
                            rim_dirs.append((c_rim[0] - c_sph[0], c_rim[1] - c_sph[1], c_rim[2] - c_sph[2]))
                    if rim_dirs:
                        p_avg = (sum(v[0] for v in rim_dirs), sum(v[1] for v in rim_dirs), sum(v[2] for v in rim_dirs))
                    else:
                        p_avg = (
                            sum(pt[0] - c_sph[0] for pt in all_bnd_pts),
                            sum(pt[1] - c_sph[1] for pt in all_bnd_pts),
                            sum(pt[2] - c_sph[2] for pt in all_bnd_pts),
                        )
                    p_hat = _norm3(p_avg) or basis[3]
                    ref = (1.0, 0.0, 0.0) if abs(p_hat[0]) < 0.9 else (0.0, 1.0, 0.0)
                    u_s = _norm3(_cross3(p_hat, ref))
                    if not u_s:
                        continue
                    v_s = _norm3(_cross3(p_hat, u_s))
                    if not v_s:
                        continue
                    phis: list[float] = []
                    angs = []
                    for pt in all_bnd_pts:
                        dp = (pt[0] - c_sph[0], pt[1] - c_sph[1], pt[2] - c_sph[2])
                        cp_val = max(-1.0, min(1.0, _dot3(dp, p_hat) / max(r_sph, 1e-6)))
                        phis.append(math.acos(cp_val))
                        angs.append(math.atan2(_dot3(dp, v_s), _dot3(dp, u_s)))
                    phi_max = max(phis)
                    if phi_max < 1e-5:
                        continue
                    t0, t1 = _theta_span(angs)
                    n_phi = 7
                    nt = max(8, min(28, int(math.ceil(abs(t1 - t0) / (math.pi / 14.0)))))
                    ns_sign = 1.0 if f_sense else -1.0
                    g_pts, g_nrms = [], []
                    for i in range(n_phi + 1):
                        ph = phi_max * (i / n_phi)
                        cph, sph = math.cos(ph), math.sin(ph)
                        row_p, row_n = [], []
                        for j in range(nt + 1):
                            th = t0 + (t1 - t0) * (j / nt)
                            ct, st = math.cos(th), math.sin(th)
                            unit = (
                                cph * p_hat[0] + sph * (ct * u_s[0] + st * v_s[0]),
                                cph * p_hat[1] + sph * (ct * u_s[1] + st * v_s[1]),
                                cph * p_hat[2] + sph * (ct * u_s[2] + st * v_s[2]),
                            )
                            row_p.append((c_sph[0] + r_sph * unit[0], c_sph[1] + r_sph * unit[1], c_sph[2] + r_sph * unit[2]))
                            row_n.append((ns_sign * unit[0], ns_sign * unit[1], ns_sign * unit[2]))
                        g_pts.append(row_p)
                        g_nrms.append(row_n)
                    _emit_quad_grid(g_pts, g_nrms, n_phi, nt, wx, s_idx)

                elif surf_id in plane_map:
                    basis = _axis_basis(plane_map[surf_id])
                    if not basis:
                        continue
                    org, u_ax, v_ax, z_ax = basis
                    n_pl = z_ax if f_sense else (-z_ax[0], -z_ax[1], -z_ax[2])

                    def _to_uv(pt: tuple[float, float, float]) -> tuple[float, float]:
                        dp = (pt[0] - org[0], pt[1] - org[1], pt[2] - org[2])
                        return (_dot3(dp, u_ax), _dot3(dp, v_ax))

                    def _from_uv(uv: tuple[float, float]) -> tuple[float, float, float]:
                        return (
                            org[0] + uv[0] * u_ax[0] + uv[1] * v_ax[0],
                            org[1] + uv[0] * u_ax[1] + uv[1] * v_ax[1],
                            org[2] + uv[0] * u_ax[2] + uv[1] * v_ax[2],
                        )

                    uv_loops = [[_to_uv(pt) for pt in lp] for lp in loops]
                    if len(uv_loops) == 1:
                        lp0 = uv_loops[0]
                        for ia, ib, ic in _tessellate_polygon_2d(lp0):
                            _emit_tri(_from_uv(lp0[ia]), _from_uv(lp0[ib]), _from_uv(lp0[ic]), n_pl, n_pl, n_pl, wx, s_idx)
                    elif len(uv_loops) >= 2:
                        # Identify outer vs inner loop by enclosing bounding-box radius and connect cleanly at polar steps
                        def _poly_area_abs(lp_uv):
                            return abs(sum(lp_uv[k][0] * lp_uv[(k + 1) % len(lp_uv)][1] - lp_uv[(k + 1) % len(lp_uv)][0] * lp_uv[k][1] for k in range(len(lp_uv))))

                        uv_sorted = sorted(uv_loops, key=_poly_area_abs, reverse=True)
                        outer_uv, inner_uv = uv_sorted[0], uv_sorted[1]
                        cx = sum(p[0] for p in inner_uv) / len(inner_uv)
                        cy = sum(p[1] for p in inner_uv) / len(inner_uv)
                        n_ring = 40
                        ring_o, ring_i = [], []
                        for k in range(n_ring):
                            th = (2.0 * math.pi * k) / n_ring
                            dx, dy = math.cos(th), math.sin(th)
                            ro = _ray_poly_intersect_r(outer_uv, cx, cy, dx, dy)
                            ri = _ray_poly_intersect_r(inner_uv, cx, cy, dx, dy)
                            if ro is not None and ri is not None:
                                ring_o.append(_from_uv((cx + ro * dx, cy + ro * dy)))
                                ring_i.append(_from_uv((cx + ri * dx, cy + ri * dy)))
                        if len(ring_o) >= 6:
                            m_ring = len(ring_o)
                            for k in range(m_ring):
                                kn = (k + 1) % m_ring
                                _emit_tri(ring_o[k], ring_o[kn], ring_i[kn], n_pl, n_pl, n_pl, wx, s_idx)
                                _emit_tri(ring_o[k], ring_i[kn], ring_i[k], n_pl, n_pl, n_pl, wx, s_idx)

    solid_mesh = {
        "triangle_count": len(sm_solids),
        "verts": sm_verts,
        "norms": sm_norms,
        "tris": sm_tris,
        "tri_solids": sm_solids,
    } if sm_solids else None

    stride = max(1, math.ceil(len(raw_pts) / max_points)) if raw_pts else 1
    sampled = raw_pts[::stride][:max_points]

    if not all(math.isfinite(v) for v in min_pt):
        min_pt = [0.0, 0.0, 0.0]
        max_pt = [0.0, 0.0, 0.0]
    size = [round(max_pt[i] - min_pt[i], 4) for i in range(3)]
    top_entities = sorted(counts.items(), key=lambda kv: -kv[1])[:12]

    return {
        "kind": "step_info",
        "schema": schema,
        "header_name": header_name,
        "header_timestamp": header_timestamp,
        "unit_hint": unit_hint,
        "ascii_pure": ascii_pure,
        "products": products,
        "solids": solids,
        "solid_colors": solid_colors,
        "assemblies": assemblies,
        "assembly_transform_count": assembly_transform_count,
        "entity_total": sum(counts.values()),
        "solid_count": counts.get("MANIFOLD_SOLID_BREP", 0),
        "face_count": counts.get("ADVANCED_FACE", 0),
        "shell_count": counts.get("CLOSED_SHELL", 0),
        "excluded_aux_points": excluded_aux_points,
        "top_entities": [{"type": k, "count": v} for k, v in top_entities],
        "bounds": {
            "min": [round(v, 4) for v in min_pt],
            "max": [round(v, 4) for v in max_pt],
            "size": size,
        },
        "point_count": len(raw_pts),
        "points": sampled,
        "edge_count": len(wireframe_polylines),
        "wireframe_polylines": wireframe_polylines,
        "solid_mesh": solid_mesh,
    }


def preview_csv_bytes(data: bytes, *, max_rows: int = MAX_CSV_ROWS) -> dict[str, Any]:
    text = data.decode("utf-8-sig", errors="replace")
    reader = csv.reader(io.StringIO(text))
    rows_all = list(reader)
    if not rows_all:
        return {"kind": "csv_table", "headers": [], "rows": [], "total_rows": 0, "truncated": False}
    headers = rows_all[0]
    body = rows_all[1:]
    return {
        "kind": "csv_table",
        "headers": headers,
        "rows": body[:max_rows],
        "total_rows": len(body),
        "truncated": len(body) > max_rows,
    }


def preview_deliverable_payload(output_root: Path, project_name: str | None, rel_path: str) -> dict[str, Any]:
    """Safely read and extract structured CAD/CSV preview data for a project deliverable."""
    raw, _mime, _kind = read_deliverable_file(output_root, project_name, rel_path)
    ext = Path(rel_path).suffix.lower()
    if ext == ".dxf":
        payload = preview_dxf_bytes(raw)
    elif ext == ".stl":
        payload = preview_stl_bytes(raw)
    elif ext in {".step", ".stp"}:
        payload = preview_step_bytes(raw)
    elif ext == ".csv":
        payload = preview_csv_bytes(raw)
    else:
        raise DeliverableError("PREVIEW_UNSUPPORTED", f"暂不支持结构化预览 {ext or '未知'} 格式", 415)
    return {
        "status": "success",
        "project_name": project_name,
        "rel_path": rel_path,
        "extension": ext,
        "preview": payload,
    }
