"""MIT-safe external CLI sidecar adapter for Sculta (pure-Rust 3D CAD engine).

OptiForge does NOT vendor, link, or embed any Sculta (GPL-3.0) source code or
binaries. Instead, this module translates OptiForge's pure-Python optomechanical
meridional profiles and lens prescriptions into declarative Sculta-Pipe scripts
and invokes a separately installed standalone ``sculta`` / ``sculta-3d`` CLI
process strictly over stdin/stdout/files.
"""
from __future__ import annotations

import math
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any, Dict, List, Optional, Sequence, Tuple

SUPPORTED_SCULTA_FORMATS = frozenset({"STEP", "STL", "GLB", "OBJ", "3MF"})
_IDENT_RE = re.compile(r"[^A-Za-z0-9_]+")
_PART_LINE_RE = re.compile(
    r"^\s*-\s+(?P<name>[A-Za-z0-9_]+):\s+V=(?P<v>\d+)\s+F=(?P<f>\d+)\s+WT=(?P<wt>\S+)"
    r"\s+NM=(?P<nm>\d+)\s+B=(?P<b>\d+).*?vol=(?P<vol>[-0-9.eE+]+)"
)


def _safe_ident(name: str, fallback: str = "part") -> str:
    cleaned = _IDENT_RE.sub("_", str(name or "").strip()).strip("_").lower()
    if not cleaned:
        cleaned = fallback
    if cleaned[0].isdigit():
        cleaned = f"p_{cleaned}"
    return cleaned[:48]


def _fmt(val: float) -> str:
    v = float(val)
    if not math.isfinite(v):
        raise ValueError(f"Non-finite coordinate in Sculta geometry: {val!r}")
    if abs(v) < 1e-9:
        v = 0.0
    return f"{v:.6f}".rstrip("0").rstrip(".") or "0"


def _sph_sag(r_mm: float, curv: float) -> float:
    if abs(curv) <= 1e-12 or abs(r_mm) <= 1e-12:
        return 0.0
    arg = 1.0 - (curv * r_mm) ** 2
    if arg <= 1e-12:
        raise ValueError(f"Hemisphere limit exceeded at r={r_mm}, curv={curv}")
    return (curv * r_mm * r_mm) / (1.0 + math.sqrt(arg))


def _dedupe_rz(points: Sequence[Tuple[float, float]], *, close_ring: bool) -> List[Tuple[float, float]]:
    out: List[Tuple[float, float]] = []
    for r, z in points:
        rf, zf = max(0.0, float(r)), float(z)
        if not out or math.hypot(rf - out[-1][0], zf - out[-1][1]) > 1e-5:
            out.append((rf, zf))
    if close_ring and len(out) >= 3:
        if math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) > 1e-5:
            out.append(out[0])
    elif not close_ring and len(out) >= 2:
        if math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) <= 1e-5:
            out.pop()
    return out


def _lens_spec_to_rz_profile(spec: Dict[str, Any], arc_samples: int = 24) -> List[Tuple[float, float]]:
    """Sample a lens meridional profile [(r, z), ...] starting & ending on r=0."""
    zv1, c1 = float(spec["zv1"]), float(spec["c1"])
    zv2, c2 = float(spec["zv2"]), float(spec["c2"])
    r_od = float(spec["r_od"])
    r1_cap = spec.get("r1_cap")
    r2_cap = spec.get("r2_cap")
    n1 = max(2, arc_samples if abs(c1) > 1e-10 else 2)
    n2 = max(2, arc_samples if abs(c2) > 1e-10 else 2)

    pts: List[Tuple[float, float]] = []
    # Front face: r = 0 -> r_od
    r1_end = min(r_od, float(r1_cap)) if r1_cap is not None else r_od
    for i in range(n1 + 1):
        r = r1_end * i / n1
        pts.append((r, zv1 + _sph_sag(r, c1)))
    if r1_cap is not None and float(r1_cap) < r_od - 1e-5:
        pts.append((r_od, zv1 + _sph_sag(float(r1_cap), c1)))

    # Rear face: r = r_od -> 0
    r2_end = min(r_od, float(r2_cap)) if r2_cap is not None else r_od
    if r2_cap is not None and float(r2_cap) < r_od - 1e-5:
        pts.append((r_od, zv2 + _sph_sag(float(r2_cap), c2)))
    for i in range(n2, -1, -1):
        r = r2_end * i / n2
        pts.append((r, zv2 + _sph_sag(r, c2)))
    return _dedupe_rz(pts, close_ring=False)


def _component_to_rz_profile(comp: Dict[str, Any], arc_samples: int = 24) -> Tuple[List[Tuple[float, float]], bool]:
    """Return (rz_points, is_hollow_ring) for one optomech assembly component."""
    if comp.get("sw_lens_spec"):
        return _lens_spec_to_rz_profile(comp["sw_lens_spec"], arc_samples=arc_samples), False
    poly_zr = comp.get("poly_zr") or []
    if len(poly_zr) < 3:
        raise ValueError(f"Component {comp.get('name')!r} has fewer than 3 meridional vertices")
    rz = [(float(r), float(z)) for z, r in poly_zr]
    is_hollow = min(r for r, _ in rz) > 1e-4
    return _dedupe_rz(rz, close_ring=is_hollow), is_hollow


def _material_clause(comp: Dict[str, Any], idx: int) -> str:
    rgba = comp.get("color_rgba") or (0.6, 0.65, 0.72, 1.0)
    r, g, b = float(rgba[0]), float(rgba[1]), float(rgba[2])
    a = float(rgba[3]) if len(rgba) >= 4 else 1.0
    cat = str(comp.get("category") or "part").lower()
    mat_name = _safe_ident(f"mat_{cat}_{idx}")
    if cat == "lens":
        return f'mat("{mat_name}", color=({_fmt(r)},{_fmt(g)},{_fmt(b)}), roughness=0.08, alpha={_fmt(min(a, 0.88))})'
    if cat in {"retainer", "retaining_ring"}:
        return f'mat("{mat_name}", color=({_fmt(r)},{_fmt(g)},{_fmt(b)}), metallic=0.88, roughness=0.32)'
    return f'mat("{mat_name}", color=({_fmt(r)},{_fmt(g)},{_fmt(b)}), metallic=0.82, roughness=0.45)'


def build_sculta_assembly_script(
    components: Sequence[Dict[str, Any]],
    *,
    segs: int = 64,
    arc_samples: int = 20,
    spanner_slots: bool = False,
) -> Tuple[str, List[str]]:
    """Compile OptiForge optomech assembly components into a watertight Sculta-Pipe script."""
    segs_clamped = max(16, min(128, int(segs)))
    lines = ['units("mm")', "# Auto-generated by OptiForge Sculta sidecar adapter"]
    part_names: List[str] = []
    seen: set[str] = set()

    for idx, comp in enumerate(components, start=1):
        base = _safe_ident(str(comp.get("name") or f"part_{idx}"), f"part_{idx}")
        pname = base if base not in seen else f"{base}_{idx}"
        seen.add(pname)
        part_names.append(pname)

        rz_pts, _is_hollow = _component_to_rz_profile(comp, arc_samples=arc_samples)
        pts_literal = ", ".join(f"({_fmt(r)},{_fmt(z)})" for r, z in rz_pts)
        expr = f"revolve([{pts_literal}], segs={segs_clamped})"

        if spanner_slots and str(comp.get("category") or "").lower() in {"retainer", "retaining_ring"}:
            r_min = float(comp.get("r_min_mm", 0.0))
            r_max = float(comp.get("r_max_mm", 0.0))
            z_min = float(comp.get("z_min_mm", 0.0))
            z_max = float(comp.get("z_max_mm", 0.0))
            if r_max - r_min >= 1.2 and z_max - z_min >= 1.5:
                r_mid = 0.5 * (r_min + r_max)
                slot_w = min(2.0, 0.55 * (r_max - r_min))
                slot_d = min(1.2, 0.30 * (z_max - z_min))
                z_slot = z_min + 0.5 * slot_d
                expr += (
                    f" | cut(box({_fmt(r_max - r_min + 0.6)},{_fmt(slot_w)},{_fmt(slot_d + 0.4)}), at=({_fmt(r_mid)},0,{_fmt(z_slot)}))"
                    f" | cut(box({_fmt(r_max - r_min + 0.6)},{_fmt(slot_w)},{_fmt(slot_d + 0.4)}), at=({_fmt(-r_mid)},0,{_fmt(z_slot)}))"
                )

        expr += f" | {_material_clause(comp, idx)}"
        lines.append(f"{pname} = {expr}")

    return "\n".join(lines) + "\n", part_names


def find_sculta_command(*, allow_npx: bool = True) -> Optional[List[str]]:
    """Locate a standalone Sculta CLI invocation (native binary first, optional sculta-3d CLI)."""
    env_bin = str(os.environ.get("OPTIFORGE_SCULTA_BIN") or "").strip()
    if env_bin and Path(env_bin).is_file():
        return [env_bin]
    native = shutil.which("sculta")
    if native:
        return [native]
    user_bin = Path.home() / ".optiforge" / "bin" / ("sculta.exe" if os.name == "nt" else "sculta")
    if user_bin.is_file():
        return [str(user_bin)]
    sculta3d = shutil.which("sculta-3d")
    if sculta3d:
        return [sculta3d]
    if allow_npx:
        npx = shutil.which("npx")
        if npx:
            return [npx, "--yes", "sculta-3d"]
    return None


def _parse_sculta_stdout(stdout: str) -> Dict[str, Dict[str, Any]]:
    stats: Dict[str, Dict[str, Any]] = {}
    for line in (stdout or "").splitlines():
        m = _PART_LINE_RE.match(line)
        if m:
            stats[m.group("name")] = {
                "vertices": int(m.group("v")),
                "faces": int(m.group("f")),
                "watertight": m.group("wt") == "ok",
                "non_manifold": int(m.group("nm")),
                "boundary_edges": int(m.group("b")),
                "vol_mm3": float(m.group("vol")),
            }
    return stats


def run_sculta_eval(
    script_text: str,
    out_paths: Sequence[Path],
    *,
    script_path: Optional[Path] = None,
    render_path: Optional[Path] = None,
    draw_path: Optional[Path] = None,
    strict: bool = True,
    scene: bool = True,
    allow_npx: bool = True,
    timeout_s: float = 120.0,
) -> Dict[str, Any]:
    """Execute Sculta in an isolated external subprocess for one or more output formats."""
    cmd_prefix = find_sculta_command(allow_npx=allow_npx)
    if not cmd_prefix:
        raise RuntimeError(
            "Sculta CLI not found. Install the ~1.7 MB native `sculta` binary on PATH, "
            "set OPTIFORGE_SCULTA_BIN, or ensure Node.js `npx sculta-3d` is available."
        )
    if not out_paths:
        raise ValueError("At least one output path is required")

    target_script = Path(script_path) if script_path else Path(out_paths[0]).with_suffix(".sculta")
    target_script.parent.mkdir(parents=True, exist_ok=True)
    target_script.write_text(script_text, encoding="utf-8")

    last_stdout = ""
    produced: List[str] = []
    for idx, out_p in enumerate(out_paths):
        out_p = Path(out_p)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        argv = [*cmd_prefix, "eval"]
        if strict:
            argv.append("--strict")
        if scene:
            argv.append("--scene")
        argv.extend(["--out", str(out_p)])
        if idx == 0 and render_path is not None:
            Path(render_path).parent.mkdir(parents=True, exist_ok=True)
            argv.extend(["--render", str(render_path)])
        if idx == 0 and draw_path is not None:
            Path(draw_path).parent.mkdir(parents=True, exist_ok=True)
            argv.extend(["--draw", str(draw_path)])
        argv.append(str(target_script))

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            shell=False,
            creationflags=creationflags,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(f"Sculta eval failed (exit {proc.returncode}) for {out_p.name}: {detail[:600]}")
        if not out_p.is_file() or out_p.stat().st_size == 0:
            raise RuntimeError(f"Sculta produced no output file at {out_p}")
        last_stdout = proc.stdout
        produced.append(str(out_p))

    parts = _parse_sculta_stdout(last_stdout)
    non_wt = [k for k, v in parts.items() if not v["watertight"] or v["non_manifold"] > 0 or v["boundary_edges"] > 0]
    if strict and non_wt:
        raise RuntimeError(f"Sculta watertightness check failed for parts: {non_wt}")

    return {
        "engine": "sculta",
        "command": cmd_prefix[0],
        "script_path": str(target_script),
        "files": produced,
        "parts": parts,
        "watertight_all": not non_wt,
    }


def build_sculta_assembly_files(
    components: Sequence[Dict[str, Any]],
    step_path: Path,
    *,
    extra_formats: Sequence[str] = (),
    segs: int = 64,
    spanner_slots: bool = False,
    render_preview: bool = False,
    allow_npx: bool = True,
) -> Dict[str, Any]:
    """Generate a complete color-coded optomechanical 3D assembly via Sculta without SolidWorks."""
    from tools.cad_export_tools import sanitize_and_validate_step_file

    step_path = Path(step_path)
    script_text, part_names = build_sculta_assembly_script(
        components,
        segs=segs,
        spanner_slots=spanner_slots,
    )
    out_paths: List[Path] = [step_path]
    for fmt in extra_formats:
        ext = str(fmt).strip().lower().lstrip(".")
        if ext.upper() in SUPPORTED_SCULTA_FORMATS and ext != "step":
            out_paths.append(step_path.with_suffix(f".{ext}"))

    render_path = step_path.with_suffix(".png") if render_preview else None
    eval_res = run_sculta_eval(
        script_text,
        out_paths,
        script_path=step_path.with_suffix(".sculta"),
        render_path=render_path,
        strict=True,
        scene=True,
        allow_npx=allow_npx,
    )
    step_validation = sanitize_and_validate_step_file(str(step_path))
    if (
        int(step_validation.get("dangling_refs", 0)) > 0
        or int(step_validation.get("non_ascii_bytes_after", 0)) > 0
        or int(step_validation.get("manifold_solid_brep", 0)) < 1
    ):
        raise RuntimeError(f"Sculta STEP validation failed: {step_validation}")

    return {
        **eval_res,
        "expected_parts": len(part_names),
        "actual_parts": len(eval_res["parts"]),
        "step_validation": step_validation,
        "preview_png": str(render_path) if render_path and render_path.is_file() else None,
    }


def export_optical_system_via_sculta(
    surfaces: Sequence[Dict[str, Any]],
    filepath: str | Path,
    *,
    system_name: str = "OptiForgeSystem",
    od_source: str = "standard",
    segs: int = 64,
    allow_npx: bool = True,
) -> Dict[str, Any]:
    """Export sequential optical glass lenses via Sculta to STEP, STL, GLB, OBJ, or 3MF."""
    from core.cad.step_exporter import _GLASS_PALETTE, _extract_glass_components
    from tools.cad_export_tools import sanitize_and_validate_step_file

    target = Path(filepath)
    fmt = target.suffix.lstrip(".").upper()
    if fmt not in SUPPORTED_SCULTA_FORMATS:
        raise ValueError(f"Unsupported Sculta CAD format {fmt!r}; expected one of {sorted(SUPPORTED_SCULTA_FORMATS)}")

    glasses = _extract_glass_components(surfaces, od_source=od_source)
    if not glasses:
        raise ValueError("No refractive optical glass elements found to export")

    components: List[Dict[str, Any]] = []
    for idx, elem in enumerate(glasses, start=1):
        r1 = float(elem["r_front"])
        r2 = float(elem["r_rear"])
        c1 = 0.0 if (r1 == 0.0 or math.isinf(r1) or abs(r1) > 1e10) else 1.0 / r1
        c2 = 0.0 if (r2 == 0.0 or math.isinf(r2) or abs(r2) > 1e10) else 1.0 / r2
        rgb = _GLASS_PALETTE[(idx - 1) % len(_GLASS_PALETTE)]
        r_od = float(elem["r_od"])
        r_ca1 = float(elem["r_ca_front"])
        r_ca2 = float(elem["r_ca_rear"])
        components.append({
            "name": f"L{idx}_{elem['material']}",
            "category": "lens",
            "color_rgba": (*rgb, 0.85),
            "sw_lens_spec": {
                "zv1": float(elem["z_front"]),
                "c1": c1,
                "r1_cap": r_ca1 if (c1 < -1e-10 and r_ca1 < r_od - 0.1) else None,
                "zv2": float(elem["z_rear"]),
                "c2": c2,
                "r2_cap": r_ca2 if (c2 > 1e-10 and r_ca2 < r_od - 0.1) else None,
                "r_od": r_od,
            },
        })

    script_text, _ = build_sculta_assembly_script(components, segs=segs)
    res = run_sculta_eval(
        script_text,
        [target],
        script_path=target.with_suffix(".sculta"),
        strict=True,
        scene=True,
        allow_npx=allow_npx,
    )
    step_val = sanitize_and_validate_step_file(str(target)) if fmt == "STEP" else None
    return {
        "status": "success",
        "engine": "sculta",
        "system_name": system_name,
        "filepath": str(target),
        "file_type": fmt,
        "solid_count": len(components),
        "script_path": res["script_path"],
        "parts": res["parts"],
        "watertight_all": res["watertight_all"],
        **({"step_validation": step_val} if step_val is not None else {}),
    }
