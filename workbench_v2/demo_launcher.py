"""Simulated 4-stage optical demo setup for Workbench v2 (never opens Zemax)."""
from __future__ import annotations

from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class SimulatedDemoSession:
    """Runs tests/demo_optics.py in an isolated temp directory without Zemax."""

    def __init__(self):
        tests_dir = str(ROOT / "tests")
        if tests_dir not in sys.path:
            sys.path.insert(0, tests_dir)
        import demo_optics as optics
        from tools import project_manager as projects
        from tools.collaboration_tools import (
            zemax_claim_design_task,
            zemax_design_workflow,
            zemax_list_design_tasks,
            zemax_update_design_task,
        )
        from tools.system_tools import get_current_design_proposal
        from core.workbench_engine import EngineWorker

        self.optics = optics
        self.projects = projects
        self.project = "演示_cooke_triplet"
        self.temp = Path(tempfile.mkdtemp(prefix="optiforge-v2-demo-"))
        self.patches = [
            patch.object(projects, "OUTPUT_BASE_DIR", str(self.temp)),
            patch.object(projects, "ACTIVE_PROJECT_FILE", str(self.temp / ".active_project.json")),
            patch("core.zos_session.ZOSSession.get_instance",
                  side_effect=AssertionError("演示服务禁止打开原生 Zemax")),
        ]
        for item in self.patches:
            item.start()

        projects.set_active_project(self.project)
        self.model = optics.cooke_model(self.project)
        self._session = object()

        def mutate(variables="curvatures", iterations=10):
            return optics.optimize(self.model, variables, iterations)

        registry = {
            "zemax_design_workflow": zemax_design_workflow,
            "zemax_claim_design_task": zemax_claim_design_task,
            "zemax_update_design_task": zemax_update_design_task,
            "zemax_list_design_tasks": zemax_list_design_tasks,
            "zemax_get_workbench_snapshot": lambda: optics.snapshot(self.model),
            "zemax_run_optimization": mutate,
            "zemax_load_file": lambda filepath: {"status": "success"},
            "zemax_get_project": lambda: {"status": "success", "project_name": self.project},
            "get_current_design_proposal": get_current_design_proposal,
        }
        self.engine = EngineWorker(
            registry,
            metadata=lambda: {
                "active_project": projects.get_active_project_name(),
                "model_project": self.project,
                "proposal_confirmed": get_current_design_proposal().get("user_confirmed_to_simulate") is True,
                "session_identity": self._session,
                "recovery_error": None,
            },
            trace=optics.trace_adapter,
            analysis=optics.analysis_adapter,
        )
        self.service_file = self.temp / "service.json"

    def populate(self) -> None:
        from core import design_workflow as flow
        from tools.system_tools import zemax_register_design_proposal

        def call(name, args=None):
            return self.engine.call_envelope(name, args or {}, expected_context=self.engine.state.context(), source="demo")["result"]

        def wf(action, payload=None):
            args = {"action": action, "project_name": self.project}
            if action != "view":
                args.update(payload=payload or {}, expected_workflow=flow.view(self.project)["context"])
            return call("zemax_design_workflow", args)

        def task(req_id):
            return next(t for t in flow.task_list(self.project)["tasks"] if t["request_id"] == req_id)

        specs = {
            "efl_mm": "50 mm",
            "f_number": "4.5",
            "fov_or_sensor": "全视场 40 deg",
            "wavelength_range": "486.1–656.3 nm（F-d-C）",
        }
        wf("save", {
            "system_type": "imaging_lens",
            "specs": specs,
            "sources": {k: "user" for k in specs},
            "user_prompt": "演示：经典 Cooke 三片式物镜（SIMULATED 测试数据）",
            "constraints": "演示模式：所有光学计算均为 Python 模拟，未打开 Zemax。",
        })
        wf("audit", {})
        wf("submit", {"request_id": "research", "kind": "initial_proposal", "user_text": "演示：请提出初始三片式结构（SIMULATED）"})

        claim = call("zemax_claim_design_task", {
            "project_name": self.project, "request_id": "research",
            "version": task("research")["version"], "worker_id": "demo-agent", "lease_seconds": 900,
        })
        recognized = flow.view(self.project)["draft"]["audit"]["result"]["recognized_specs"]
        facts = self.optics.describe(self.model)
        proposal = zemax_register_design_proposal(
            project_name=self.project,
            target_specs=recognized,
            initial_structure_source="演示：仓库模板 cooke_triplet；Kingslake《Lens Design Fundamentals》三片式（SIMULATED）。",
            optical_theory_analysis=f"SIMULATED 近轴：EFL {facts['efl_mm']:.2f} mm，工作 F/# {facts['working_f_number']:.2f}。",
            glass_selection_rationale="N-SK16 与 N-F2 冕火石组合校正初级色差（SIMULATED）。",
            merit_function_strategy="四阶段优化：曲率 -> 厚度与边界 -> 波前复核 -> 深度寻优（SIMULATED）。",
            mechanical_constraints="CT ≥ 1.5 mm，空气间隔 0.5–12.0 mm。",
            internal_air_spacing_budget="单段空气间隔 ≤ 12 mm（SIMULATED）。",
            topology="物方 → L1 正 → L2 负（光阑）→ L3 正 → 像面",
            risks="演示数据：未执行公差分析。",
            workflow_context=flow.view(self.project)["context"],
            task_claim={"request_id": "research", "version": claim["task"]["version"], "lease_token": claim["lease_token"]},
            structure_diagram={
                "schema_version": 1,
                "caption": "SIMULATED 演示结构示意",
                "nodes": [
                    {"kind": "object", "label": "物方"},
                    {"kind": "lens_group", "label": "L1 正透镜", "element_count": 1},
                    {"kind": "lens_group", "label": "L2 负透镜", "element_count": 1},
                    {"kind": "stop", "label": "光阑"},
                    {"kind": "lens_group", "label": "L3 正透镜", "element_count": 1},
                    {"kind": "image", "label": "像面"},
                ],
            },
        )
        call("zemax_update_design_task", {
            "project_name": self.project, "request_id": "research",
            "version": claim["task"]["version"], "lease_token": claim["lease_token"],
            "status": "completed", "result_proposal_hash": proposal["proposal_hash"],
        })
        wf("confirm", {"request_id": "handoff"})
        handoff = task("handoff")
        claim_h = call("zemax_claim_design_task", {
            "project_name": self.project, "request_id": handoff["request_id"],
            "version": handoff["version"], "worker_id": "demo-optical-agent", "lease_seconds": 3600,
        })
        token = claim_h["lease_token"]
        call("zemax_get_workbench_snapshot")
        analysis_settings = {
            "analyses": ["mtf", "wavefront", "spot", "ray_fan", "field_curvature"],
            "fields": [1, 2, 3],
            "wavefront_size": 128,
            "spot_rings": 6,
            "max_frequency": 100,
            "mtf_min_at_30lp_mm": 0.3,
        }
        stages = [
            ("stage_1", "curvatures", 15, "冻结厚度，曲率搜索基础拓扑（SIMULATED）"),
            ("stage_2", "all", 25, "释放厚度并预埋边界（SIMULATED）"),
            ("stage_3", "all", 15, "切换波前复核（SIMULATED）"),
            ("stage_4", "curvatures", 10, "深度寻优收尾（SIMULATED）"),
        ]
        for idx, (stage_id, variables, iterations, note) in enumerate(stages, 1):
            wf("milestone_start", {
                "request_id": "handoff", "version": task("handoff")["version"],
                "lease_token": token, "stage_id": stage_id, "attempt_id": f"attempt-{idx}", "note": note,
            })
            op = self.engine.call_envelope(
                "zemax_run_optimization", {"variables": variables, "iterations": iterations},
                expected_context=self.engine.state.context(), source="demo",
            )
            acc = self.engine.request_analysis(analysis_settings, expected_context=self.engine.state.context(), source="demo")
            if acc.get("status") != "accepted" or acc.get("key") not in self.engine.analysis_pending:
                raise RuntimeError(f"Demo analysis request rejected at {stage_id}: {acc}")
            res = self.engine.analysis_pending[acc["key"]][1].result(timeout=120)["result"]
            wf("milestone_report", {
                "request_id": "handoff", "version": task("handoff")["version"],
                "lease_token": token, "attempt_id": f"attempt-{idx}", "status": "needs_review",
                "operation_ids": [op["operation_id"]], "archive_geometry": True,
                "quality_result_id": res["result_id"], "note": f"{op['result']['message']}（SIMULATED）",
            })

        # Pre-seed one trace so initial 2D layout displays rays immediately in demo mode
        trace_acc = self.engine.request_trace(
            {"fields": [1, 2, 3], "wavelengths": [1], "pupil_count": 5},
            expected_context=self.engine.state.context(), source="demo",
        )
        if trace_acc.get("status") == "accepted":
            fut = next(
                (v[1] for k, v in self.engine.trace_pending.items()
                 if (k[0] if isinstance(k, tuple) else k) == trace_acc["key"]),
                None,
            )
            if fut is not None:
                fut.result(timeout=60)

        # Write sample deliverables in temp workspace (Markdown, CSV, DXF drawing, STL 3D solid)
        reports_dir = self.temp / self.project / "reports"
        drawings_dir = self.temp / self.project / "drawings"
        cad_dir = self.temp / self.project / "cad"
        reports_dir.mkdir(parents=True, exist_ok=True)
        drawings_dir.mkdir(parents=True, exist_ok=True)
        cad_dir.mkdir(parents=True, exist_ok=True)
        (reports_dir / "demo_summary.md").write_text(
            "# Cooke Triplet SIMULATED 演示报告\n\n"
            "- 本文件位于隔离临时目录，不触碰真实 `output/`。\n"
            "- 四阶段曲线与光路均由 Python 模拟追迹生成，仅供工作台交互验证。\n",
            encoding="utf-8",
        )
        csv_lines = ["Surface,Comment,Type,Radius,Thickness,Material,SemiDiameter,Conic"]
        for s in self.model.get("surfaces", []):
            csv_lines.append(
                f"S{s['index']},{s.get('comment', '')},{s.get('type', 'Standard')},"
                f"{s.get('radius')},{s.get('thickness')},{s.get('material') or 'AIR'},"
                f"{round(float(s.get('semi_diameter', 0.0)), 4)},{s.get('conic', 0.0)}"
            )
        (reports_dir / "cooke_prescription.csv").write_text("\n".join(csv_lines) + "\n", encoding="utf-8")
        self._write_demo_dxf(drawings_dir / "cooke_L1_gbt13323.dxf")
        self._write_demo_stl(cad_dir / "cooke_L1_solid.stl")
        self._write_demo_step(cad_dir / "cooke_L1_assembly.step")

    def _write_demo_dxf(self, path: Path) -> None:
        """Create a clean GB/T 13323-inspired demo DXF blueprint for L1 with aligned title block and glass hatch."""
        import math
        try:
            import ezdxf
            from ezdxf.enums import TextEntityAlignment
        except Exception:
            return
        doc = ezdxf.new("R2010")
        doc.layers.add("1_FRAME", color=7)
        doc.layers.add("2_CONTOUR", color=7)
        doc.layers.add("3_AXIS", color=1)
        doc.layers.add("4_DIM", color=3)
        doc.layers.add("5_TEXT", color=5)
        doc.layers.add("6_HATCH", color=8)
        msp = doc.modelspace()
        # A4 landscape frame (297 x 210 mm)
        msp.add_lwpolyline([(0, 0), (297, 0), (297, 210), (0, 210)], close=True, dxfattribs={"layer": "1_FRAME"})
        msp.add_lwpolyline([(25, 5), (292, 5), (292, 205), (25, 205)], close=True, dxfattribs={"layer": "1_FRAME"})
        # Title block (full-width header cell + two lower cells)
        msp.add_lwpolyline([(168, 5), (292, 5), (292, 42), (168, 42)], close=True, dxfattribs={"layer": "1_FRAME"})
        msp.add_line((168, 24), (292, 24), dxfattribs={"layer": "1_FRAME"})
        msp.add_line((230, 5), (230, 24), dxfattribs={"layer": "1_FRAME"})
        msp.add_text(
            "Cooke L1 (N-SK16) SIMULATED",
            dxfattribs={"layer": "5_TEXT", "height": 3.8},
        ).set_placement((230, 33), align=TextEntityAlignment.MIDDLE_CENTER)
        msp.add_text(
            "GB/T 13323-2009 · 4:1",
            dxfattribs={"layer": "5_TEXT", "height": 2.6},
        ).set_placement((199, 14.5), align=TextEntityAlignment.MIDDLE_CENTER)
        msp.add_text(
            "N-SK16  nd=1.6204  Vd=60.3",
            dxfattribs={"layer": "5_TEXT", "height": 2.4},
        ).set_placement((261, 14.5), align=TextEntityAlignment.MIDDLE_CENTER)
        # Scaled lens cross-section centered at (110, 115)
        cx, cy, scale = 110.0, 115.0, 4.0
        s1 = self.model["surfaces"][1]
        s2 = self.model["surfaces"][2]
        r1 = float(s1["radius"])
        r2 = float(s2["radius"])
        ct = float(s1["thickness"])
        sd = max(float(s1["semi_diameter"]), float(s2["semi_diameter"]), 8.0)

        def _sag(r: float, y: float) -> float:
            if not math.isfinite(r) or r == 0:
                return 0.0
            k = (y / r) ** 2
            return (y * y / r) / (1.0 + math.sqrt(max(0.0, 1.0 - k)))

        front_pts = []
        back_pts = []
        for i in range(41):
            y = -sd + (2.0 * sd * i) / 40.0
            z1 = _sag(r1, y)
            z2 = ct + _sag(r2, y)
            front_pts.append((cx + (z1 - ct * 0.5) * scale, cy + y * scale))
            back_pts.append((cx + (z2 - ct * 0.5) * scale, cy + y * scale))
        profile_loop = front_pts + list(reversed(back_pts))
        msp.add_lwpolyline(profile_loop, close=True, dxfattribs={"layer": "2_CONTOUR"})
        # Optical glass cross-section hatch (45 deg)
        hatch = msp.add_hatch(dxfattribs={"layer": "6_HATCH"})
        hatch.set_pattern_fill("ANSI31", scale=1.2, angle=45.0)
        hatch.paths.add_polyline_path(profile_loop, is_closed=True)
        # Front-view circle on right
        msp.add_circle((215, 115), sd * scale, dxfattribs={"layer": "2_CONTOUR"})
        msp.add_circle((215, 115), (sd - 0.6) * scale, dxfattribs={"layer": "4_DIM"})
        # Optical & radial axes
        msp.add_line((cx - 35, cy), (cx + 42, cy), dxfattribs={"layer": "3_AXIS"})
        msp.add_line((215 - sd * scale - 10, cy), (215 + sd * scale + 10, cy), dxfattribs={"layer": "3_AXIS"})
        msp.add_line((215, cy - sd * scale - 10), (215, cy + sd * scale + 10), dxfattribs={"layer": "3_AXIS"})
        # Key dimension callouts (aligned)
        msp.add_text(f"R1 = {r1:.2f} mm", dxfattribs={"layer": "4_DIM", "height": 3.2}).set_placement((95, 158), align=TextEntityAlignment.MIDDLE_RIGHT)
        msp.add_text(f"R2 = {r2:.2f} mm", dxfattribs={"layer": "4_DIM", "height": 3.2}).set_placement((125, 158), align=TextEntityAlignment.MIDDLE_LEFT)
        msp.add_text(f"CT = {ct:.2f} +-0.05", dxfattribs={"layer": "4_DIM", "height": 3.2}).set_placement((110, 62), align=TextEntityAlignment.MIDDLE_CENTER)
        msp.add_text(f"OD = {2*sd:.2f} h6", dxfattribs={"layer": "4_DIM", "height": 3.2}).set_placement((215, 166), align=TextEntityAlignment.MIDDLE_CENTER)
        doc.saveas(str(path))

    def _write_demo_step(self, path: Path) -> None:
        """Create a pure 7-bit ASCII ISO-10303-21 AP214 STEP sample of demo L1 for STEP preview verification."""
        import math

        s1 = self.model["surfaces"][1]
        s2 = self.model["surfaces"][2]
        r1 = float(s1["radius"])
        r2 = float(s2["radius"])
        ct = float(s1["thickness"])
        sd = max(float(s1["semi_diameter"]), float(s2["semi_diameter"]), 8.0)

        def _sag(r: float, y: float) -> float:
            if not math.isfinite(r) or r == 0:
                return 0.0
            k = (y / r) ** 2
            return (y * y / r) / (1.0 + math.sqrt(max(0.0, 1.0 - k)))

        lines = [
            "ISO-10303-21;",
            "HEADER;",
            "FILE_DESCRIPTION(('OptiForge Demo Cooke L1 Lens Solid'),'2;1');",
            "FILE_NAME('cooke_L1_assembly.step','2026-12-03T00:00:00',('OptiForge'),('OptiForge'),'','OptiForge Demo','');",
            "FILE_SCHEMA(('AUTOMOTIVE_DESIGN'));",
            "ENDSEC;",
            "DATA;",
            "#1=PRODUCT('Cooke_L1_N-SK16','Cooke_L1_N-SK16','',(#2));",
            "#2=PRODUCT_CONTEXT('',#3,'mechanical');",
            "#3=APPLICATION_CONTEXT('automotive design');",
            "#4=SI_UNIT(.MILLI.,.METRE.);",
            "#5=MANIFOLD_SOLID_BREP('Cooke_L1_Solid',#6);",
            "#6=CLOSED_SHELL('',(#7));",
            "#7=ADVANCED_FACE('',(),#8,.T.);",
            "#8=SPHERICAL_SURFACE('',#10,22.0);",
            # Curvature center placement far along +Z (must be excluded from geometry bounds!)
            f"#9=CARTESIAN_POINT('R1_Center',(0.,0.,{r1:.4f}));",
            "#10=AXIS2_PLACEMENT_3D('Sphere_CSYS',#9,#11,#12);",
            "#11=DIRECTION('',(0.,0.,1.));",
            "#12=DIRECTION('',(1.,0.,0.));",
        ]
        eid = 20
        for r_idx, frac in enumerate((0.25, 0.55, 0.82, 1.0)):
            rad = sd * frac
            zf = _sag(r1, rad)
            zb = ct + _sag(r2, rad)
            n_ang = 24
            for k in range(n_ang):
                ang = (2.0 * math.pi * k) / n_ang
                x = rad * math.cos(ang)
                y = rad * math.sin(ang)
                lines.append(f"#{eid}=CARTESIAN_POINT('',({x:.4f},{y:.4f},{zf:.4f}));")
                lines.append(f"#{eid + 1}=VERTEX_POINT('',#{eid});")
                eid += 2
                lines.append(f"#{eid}=CARTESIAN_POINT('',({x:.4f},{y:.4f},{zb:.4f}));")
                lines.append(f"#{eid + 1}=VERTEX_POINT('',#{eid});")
                eid += 2
        lines.extend(["ENDSEC;", "END-ISO-10303-21;"])
        path.write_text("\n".join(lines) + "\n", encoding="ascii")

    def _write_demo_stl(self, path: Path) -> None:
        """Create a revolved binary STL solid of demo lens L1 for 3D CAD viewer verification."""
        import math
        import struct

        s1 = self.model["surfaces"][1]
        s2 = self.model["surfaces"][2]
        r1 = float(s1["radius"])
        r2 = float(s2["radius"])
        ct = float(s1["thickness"])
        sd = max(float(s1["semi_diameter"]), float(s2["semi_diameter"]), 8.0)

        def _sag(r: float, y: float) -> float:
            if not math.isfinite(r) or r == 0:
                return 0.0
            k = (y / r) ** 2
            return (y * y / r) / (1.0 + math.sqrt(max(0.0, 1.0 - k)))

        n_seg = 32
        n_rad = 8
        tris = []

        def add_quad(a, b, c, d):
            tris.append((a, b, c))
            tris.append((a, c, d))

        for j in range(n_seg):
            a0 = 2.0 * math.pi * j / n_seg
            a1 = 2.0 * math.pi * (j + 1) / n_seg
            c0, sn0 = math.cos(a0), math.sin(a0)
            c1, sn1 = math.cos(a1), math.sin(a1)
            # Front dome rings
            for i in range(n_rad):
                y0 = sd * i / n_rad
                y1 = sd * (i + 1) / n_rad
                z0, z1 = _sag(r1, y0), _sag(r1, y1)
                p00 = (y0 * c0, y0 * sn0, z0)
                p10 = (y1 * c0, y1 * sn0, z1)
                p11 = (y1 * c1, y1 * sn1, z1)
                p01 = (y0 * c1, y0 * sn1, z0)
                if i == 0:
                    tris.append((p00, p11, p10))
                else:
                    add_quad(p00, p01, p11, p10)
            # Back dome rings
            for i in range(n_rad):
                y0 = sd * i / n_rad
                y1 = sd * (i + 1) / n_rad
                z0, z1 = ct + _sag(r2, y0), ct + _sag(r2, y1)
                p00 = (y0 * c0, y0 * sn0, z0)
                p10 = (y1 * c0, y1 * sn0, z1)
                p11 = (y1 * c1, y1 * sn1, z1)
                p01 = (y0 * c1, y0 * sn1, z0)
                if i == 0:
                    tris.append((p00, p10, p11))
                else:
                    add_quad(p00, p10, p11, p01)
            # Cylindrical outer rim
            zf = _sag(r1, sd)
            zb = ct + _sag(r2, sd)
            add_quad(
                (sd * c0, sd * sn0, zf),
                (sd * c1, sd * sn1, zf),
                (sd * c1, sd * sn1, zb),
                (sd * c0, sd * sn0, zb),
            )

        header = b"OptiForge Demo Cooke L1 Lens Solid".ljust(80, b" ")
        buf = bytearray(header)
        buf.extend(struct.pack("<I", len(tris)))
        for v0, v1, v2 in tris:
            ux, uy, uz = v1[0] - v0[0], v1[1] - v0[1], v1[2] - v0[2]
            vx, vy, vz = v2[0] - v0[0], v2[1] - v0[1], v2[2] - v0[2]
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            mag = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            buf.extend(struct.pack(
                "<12fH",
                nx / mag, ny / mag, nz / mag,
                v0[0], v0[1], v0[2],
                v1[0], v1[1], v1[2],
                v2[0], v2[1], v2[2],
                0,
            ))
        path.write_bytes(bytes(buf))

    def cleanup(self) -> None:
        for item in reversed(self.patches):
            item.stop()
        shutil.rmtree(self.temp, ignore_errors=True)
