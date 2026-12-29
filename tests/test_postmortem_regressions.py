"""Offline regression tests locking fixes derived from real multi-project audits.

Covers:
1. ThinLensInteractionModel conjugate-consistent OPD for off-axis finite/collimated beams.
2. OptilandEngine piston-removed wavefront RMS & wavelength_index signature compatibility.
3. OpticStudio 231205 ZMX export (VERS 231205, native MCE MNUM/THIC, MEMA, COAT, RAIM, WAVM weights)
   and round-trip reload.
4. OptilandEngine.add_fold_mirror preserving Paraxial and EvenAsphere surface parameters.
5. DFM rule hardening in both domain/zemax_rules.py and core/diagnostics/checks.py:
   - Plano-parallel filter/window exempt from Karow bell-chuck warning
   - Rear surface steepness / hyper-hemisphere detection
   - Continuous-convex-sphere mechanical-OD (zero convex step) edge thickness gate
   - Mechanical-OD internal air edge clearance gate
6. Multi-field factory-tier tolerancing (T1/T2/T3) with surface decenter and provenance.
7. CJK-safe DXF text style auto-upgrade preventing tofu boxes across table/dimension helpers.
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.diagnostics import run_diagnostics
from core.engines.optiland_engine import OptilandEngine
from core.proposal_diagram import StructureDiagramError, validate_structure_diagram
from domain.zemax_rules import OpticalRuleCheck, validate_optical_design


class PostmortemRegressionTests(unittest.TestCase):
    def test_thin_lens_off_axis_finite_to_collimated_opd_and_mtf(self):
        """Ideal Paraxial objective + tube lens must stay aberration-free off-axis (no 700-wave blowup)."""
        eng = OptilandEngine()
        res = eng.apply_prescription(
            surfaces=[
                {"radius": float("inf"), "thickness": 12.5, "material": "AIR", "comment": "Specimen"},
                {
                    "type": "Paraxial",
                    "radius": float("inf"),
                    "thickness": 80.0,
                    "material": "AIR",
                    "semi_diameter": 10.0,
                    "is_stop": True,
                    "params": {"focal_length": 12.5},
                    "comment": "Ideal 16X Objective",
                },
                {
                    "type": "Paraxial",
                    "radius": float("inf"),
                    "thickness": 50.0,
                    "material": "AIR",
                    "semi_diameter": 25.0,
                    "params": {"focal_length": 50.0},
                    "comment": "Ideal Tube Lens",
                },
                {"radius": float("inf"), "thickness": 0.0, "material": "AIR", "semi_diameter": 10.0, "comment": "Image"},
            ],
            aperture_type="FloatByStopSize",
            aperture_value=20.0,
            field_type="ObjectHeight",
            fields=[{"x": 0.0, "y": 0.0}, {"x": 0.0, "y": 0.625}, {"x": 0.0, "y": 1.25}],
            wavelengths=[{"wavelength_um": 0.58756, "is_primary": True}],
            ray_aiming="Real",
            allow_warnings=True,
        )
        self.assertEqual(res["status"], "success", res)

        suite = eng.run_analysis(analyses=["wavefront", "mtf"], max_frequency=100.0)
        for fld in suite["items"]["wavefront"]["fields"]:
            rms = fld["grid"]["rms_waves"]
            self.assertLess(rms, 1e-3, f"Off-axis ideal paraxial relay RMS blew up: {rms} waves")

        mtf30_vals = [
            float(np.interp(30.0, c["x"], c["y"]))
            for c in suite["items"]["mtf"]["curves"]
            if c["x"]
        ]
        self.assertTrue(mtf30_vals)
        self.assertGreater(min(mtf30_vals), 0.90, f"Ideal paraxial relay MTF@30 collapsed: {mtf30_vals}")

    def test_wavefront_analysis_removes_piston_and_accepts_wavelength_index(self):
        """Piston-removed RMS must satisfy 0 <= rms <= pv/2 and wavelength_index kwarg must work."""
        eng = OptilandEngine()
        eng.load_template("singlet")
        # Deliberately defocus slightly so chief-ray-referenced OPD has large non-zero mean (piston)
        eng.surface_operations(2, thickness=96.0)
        res = eng.run_analysis(analyses=["wavefront"], wavefront_size=64)
        for fld in res["items"]["wavefront"]["fields"]:
            g = fld["grid"]
            self.assertGreaterEqual(g["rms_waves"], 0.0)
            self.assertLessEqual(
                g["rms_waves"],
                0.5 * g["pv_waves"] + 1e-6,
                f"RMS ({g['rms_waves']}) > PV/2 ({0.5 * g['pv_waves']}): piston was not removed!",
            )
            self.assertIn("rms_waves_tilt_removed", g)

        wf_single = eng.run_wavefront_map(field_index=1, wavelength_index=1, wavefront_size=64)
        self.assertEqual(wf_single["status"], "success")

    def test_zmx_export_vers_231205_native_mce_mema_raim_roundtrip(self):
        """Exported .zmx must use OpticStudio 231205 header and preserve MCE/MEMA/COAT/RAIM/weights."""
        eng = OptilandEngine()
        res = eng.apply_prescription(
            surfaces=[
                {"radius": float("inf"), "thickness": float("inf"), "material": "AIR", "comment": "Obj"},
                {"radius": float("inf"), "thickness": 100.0, "material": "AIR", "semi_diameter": 10.0, "is_stop": True, "comment": "Remote Stop"},
                {"radius": 62.0, "thickness": 6.5, "material": "N-BK7", "semi_diameter": 18.0, "mechanical_semi_diameter": 20.0, "coating": "AR", "comment": "L1 Front"},
                {"radius": -95.0, "thickness": 72.0, "material": "AIR", "semi_diameter": 18.0, "mechanical_semi_diameter": 20.0, "coating": "AR", "comment": "L1 Rear"},
                {"radius": float("inf"), "thickness": 0.0, "material": "AIR", "semi_diameter": 10.0, "comment": "Image"},
            ],
            aperture_type="EPD",
            aperture_value=20.0,
            field_type="Angle",
            fields=[{"x": 0.0, "y": 0.0}, {"x": 0.0, "y": 5.0}],
            wavelengths=[
                {"wavelength_um": 0.48613, "weight": 1.0},
                {"wavelength_um": 0.58756, "weight": 2.0, "is_primary": True},
                {"wavelength_um": 0.65627, "weight": 1.0},
            ],
            primary_wavelength_index=2,
            ray_aiming="Real",
            allow_warnings=True,
            name="MC_Roundtrip_Test",
        )
        self.assertEqual(res["status"], "success", res)
        eng.mce_setup(n_configs=3, reset=True)
        op_res = eng.mce_set_operand("THIC", [100.0, 95.0, 90.0], param1=1)
        self.assertEqual(op_res["status"], "success", op_res)

        with tempfile.TemporaryDirectory() as tmp:
            zmx_path = os.path.join(tmp, "mc_231205.zmx")
            save_res = eng.save_file(zmx_path)
            self.assertEqual(save_res["status"], "success")

            text = Path(zmx_path).read_text(encoding="utf-16")
            lines = text.splitlines()
            self.assertTrue(lines[0].startswith("VERS 231205"), f"Unexpected header: {lines[0]}")
            self.assertNotIn("VERS 240000", lines[0])
            self.assertIn("RAIM 0 2", text)
            self.assertIn("MNUM 3 1", text)
            self.assertIn("MEMA ", text)
            self.assertIn("COAT AR", text)
            self.assertIn("COMM L1 Front", text)
            self.assertTrue(any(ln.startswith("WAVM 2 ") and ln.endswith(" 2") for ln in lines))

            eng2 = OptilandEngine()
            ld_res = eng2.load_file(zmx_path)
            self.assertEqual(ld_res["status"], "success")
            self.assertEqual(eng2._mce.n_configs, 3)
            self.assertEqual(eng2.ray_aiming_mode, "iterative")
            self.assertAlmostEqual(eng2._surface_meta[2]["mechanical_semi_diameter"], 20.0, places=3)
            self.assertEqual(eng2._surface_meta[2]["coating"], "AR")
            mce_got = eng2.mce_get()
            self.assertEqual(mce_got["rows"][0]["values"], [100.0, 95.0, 90.0])

    def test_add_fold_mirror_preserves_paraxial_and_asphere(self):
        """add_fold_mirror must preserve Paraxial focal_length and EvenAsphere coefficients."""
        eng = OptilandEngine()
        res = eng.apply_prescription(
            surfaces=[
                {"radius": float("inf"), "thickness": 12.5, "material": "AIR", "comment": "Obj"},
                {
                    "type": "Paraxial",
                    "radius": float("inf"),
                    "thickness": 68.0,
                    "material": "AIR",
                    "semi_diameter": 10.0,
                    "is_stop": True,
                    "params": {"focal_length": 12.5},
                    "comment": "Ideal Obj",
                },
                {"radius": float("inf"), "thickness": 32.0, "material": "AIR", "semi_diameter": 25.0, "comment": "Fold Dummy"},
                {
                    "type": "EvenAsphere",
                    "radius": 50.0,
                    "thickness": 10.0,
                    "material": "N-BK7",
                    "conic": -0.5,
                    "params": {"coefficients": [1e-6, 0.0]},
                    "semi_diameter": 20.0,
                    "mechanical_semi_diameter": 22.0,
                },
                {"radius": -100.0, "thickness": 60.0, "material": "AIR", "semi_diameter": 20.0, "mechanical_semi_diameter": 22.0},
                {"radius": float("inf"), "thickness": 0.0, "material": "AIR", "semi_diameter": 10.0},
            ],
            aperture_type="FloatByStopSize",
            aperture_value=20.0,
            field_type="ObjectHeight",
            fields=[{"x": 0.0, "y": 0.0}, {"x": 0.0, "y": 1.25}],
            wavelengths=[{"wavelength_um": 0.58756, "is_primary": True}],
            allow_warnings=True,
        )
        self.assertEqual(res["status"], "success", res)
        fold_res = eng.add_fold_mirror(surface_index=2, reflect_angle_deg=90.0, axis="x")
        self.assertEqual(fold_res["status"], "success", fold_res)
        # Ensure Paraxial focal length and EvenAsphere coefficients survived the fold
        sys_data = eng.get_system_data()
        self.assertEqual(sys_data["surfaces"][1]["type"], "Paraxial")
        self.assertAlmostEqual(sys_data["surfaces"][1]["params"]["focal_length"], 12.5, places=6)
        self.assertAlmostEqual(sys_data["surfaces"][3]["params"]["coefficients"][0], 1e-6, places=10)
        self.assertAlmostEqual(sys_data["surfaces"][3]["mech_semi_diameter"], 22.0, places=3)

        suite = eng.run_analysis(analyses=["wavefront", "spot", "mtf"], max_frequency=100.0)
        self.assertEqual(suite["status"], "success")
        self.assertEqual(len(suite["items"]["spot"]["fields"]), 2)

    def test_dfm_rules_plano_plate_rear_steepness_convex_nostep_and_air_od(self):
        """Verify plano-plate Karow exemption, rear steepness, convex full-OD ET, and air-OD gates."""
        # 1. Plano-parallel filter (R1=inf, R2=inf) should NOT trigger Karow warning
        plano_model = {
            "general": {"field_type": "Angle", "ray_aiming": "Off"},
            "fields": [{"x": 0.0, "y": 0.0}],
            "wavelengths": [{"wavelength_um": 0.58756, "is_primary": True}],
            "surfaces": [
                {"index": 0, "type": "Standard", "radius": float("inf"), "thickness": float("inf"), "material": "", "semi_diameter": 0.0},
                {"index": 1, "type": "Standard", "radius": float("inf"), "thickness": 2.0, "material": "F_SILICA", "semi_diameter": 9.0, "mech_semi_diameter": 10.5, "is_stop": True},
                {"index": 2, "type": "Standard", "radius": float("inf"), "thickness": 5.0, "material": "", "semi_diameter": 9.0, "mech_semi_diameter": 10.5},
                {"index": 3, "type": "Standard", "radius": float("inf"), "thickness": 0.0, "material": "", "semi_diameter": 5.0},
            ],
        }
        rule_res = validate_optical_design(plano_model)
        self.assertEqual(rule_res["critical_count"], 0)
        self.assertFalse(any("Karow" in f["rule"] for f in rule_res["findings"]), rule_res["findings"])
        diag_res = run_diagnostics(plano_model).to_dict()
        self.assertFalse(any("Karow" in w for w in diag_res["warnings"]), diag_res["warnings"])

        # 2. Hyper-hemispherical REAR concave surface (R2 = 11.0 < semi=12.0) must be caught as CRITICAL
        rear_steep_model = {
            "general": {"field_type": "Angle", "ray_aiming": "Off"},
            "fields": [{"x": 0.0, "y": 0.0}],
            "wavelengths": [{"wavelength_um": 0.58756, "is_primary": True}],
            "surfaces": [
                {"index": 0, "type": "Standard", "radius": float("inf"), "thickness": float("inf"), "material": "", "semi_diameter": 0.0},
                {"index": 1, "type": "Standard", "radius": 40.0, "thickness": 6.0, "material": "N-BK7", "semi_diameter": 12.0, "is_stop": True},
                {"index": 2, "type": "Standard", "radius": 11.0, "thickness": 40.0, "material": "", "semi_diameter": 12.0},
                {"index": 3, "type": "Standard", "radius": float("inf"), "thickness": 0.0, "material": "", "semi_diameter": 5.0},
            ],
        }
        rear_res = OpticalRuleCheck().validate_system(rear_steep_model)
        self.assertGreaterEqual(rear_res["critical_count"], 1)
        self.assertTrue(
            any(f["surface"] == 2 and "Hyper-Hemispherical" in f["rule"] for f in rear_res["findings"]),
            rear_res["findings"],
        )

        # 3. Convex lens whose continuous sphere collapses at MEMA (would force prohibited convex step)
        convex_collapse_model = {
            "general": {"field_type": "Angle", "ray_aiming": "Off"},
            "fields": [{"x": 0.0, "y": 0.0}],
            "wavelengths": [{"wavelength_um": 0.58756, "is_primary": True}],
            "surfaces": [
                {"index": 0, "type": "Standard", "radius": float("inf"), "thickness": float("inf"), "material": "", "semi_diameter": 0.0},
                {"index": 1, "type": "Standard", "radius": 30.0, "thickness": 4.2, "material": "N-BK7", "semi_diameter": 10.0, "mechanical_semi_diameter": 15.0, "is_stop": True},
                {"index": 2, "type": "Standard", "radius": -30.0, "thickness": 40.0, "material": "", "semi_diameter": 10.0, "mechanical_semi_diameter": 15.0},
                {"index": 3, "type": "Standard", "radius": float("inf"), "thickness": 0.0, "material": "", "semi_diameter": 5.0},
            ],
        }
        # At CA (r=10): sag1=1.716, sag2=-1.716 -> ET=0.768 > 0. At MEMA (r=15): sag1=4.019 -> ET=-3.838 <= 0!
        cvx_rule = validate_optical_design(convex_collapse_model)
        self.assertGreaterEqual(cvx_rule["critical_count"], 1, cvx_rule["findings"])
        cvx_diag = run_diagnostics(convex_collapse_model).to_dict()
        self.assertFalse(cvx_diag["passed"], cvx_diag)

        # 4. Internal air gap colliding at mechanical OD while positive at CA
        air_od_clash_model = {
            "general": {"field_type": "Angle", "ray_aiming": "Off"},
            "fields": [{"x": 0.0, "y": 0.0}],
            "wavelengths": [{"wavelength_um": 0.58756, "is_primary": True}],
            "surfaces": [
                {"index": 0, "type": "Standard", "radius": float("inf"), "thickness": float("inf"), "material": "", "semi_diameter": 0.0},
                {"index": 1, "type": "Standard", "radius": 60.0, "thickness": 8.0, "material": "N-BK7", "semi_diameter": 15.0, "mech_semi_diameter": 18.0, "is_stop": True},
                {"index": 2, "type": "Standard", "radius": -40.0, "thickness": 2.0, "material": "", "semi_diameter": 15.0, "mech_semi_diameter": 18.0},
                {"index": 3, "type": "Standard", "radius": 40.0, "thickness": 8.0, "material": "N-SF11", "semi_diameter": 15.0, "mech_semi_diameter": 18.0},
                {"index": 4, "type": "Standard", "radius": float("inf"), "thickness": 40.0, "material": "", "semi_diameter": 15.0, "mech_semi_diameter": 18.0},
                {"index": 5, "type": "Standard", "radius": float("inf"), "thickness": 0.0, "material": "", "semi_diameter": 5.0},
            ],
        }
        # Surface 2 (R=-40 convex rear) & Surface 3 (R=+40 convex front): gap=2.0 -> rims bulge inward!
        # Wait: sag(-40, 18) = -4.28, sag(+40, 18) = +4.28 -> air_edge = 2 - (-4.28) + 4.28 > 0 (convex facing convex opens up).
        # Concave-facing-concave or convex-nested-in-concave narrows at OD: R1=+40 (concave rear) -> flat land, R2=-30?
        # Use R1=-100 (convex rear) vs R2=-25 (steep concave front) -> no, steep convex front vs flat rear:
        # Surface 2 R1=+200, Surface 3 R2=-35 (concave front): air_edge = t - sag(+200, y) + sag(-35, y) shrinks!
        air_od_clash_model["surfaces"][2]["radius"] = -200.0
        air_od_clash_model["surfaces"][2]["thickness"] = 1.5
        air_od_clash_model["surfaces"][3]["radius"] = -28.0
        # Wait: R2=-28 is concave front, so ya=18 (R1=-200 convex rear), yb=15 (concave front flat land at CA=15):
        # sag(-200, 18) = -0.81, sag(-28, 15) = -4.36 -> air_edge_od = 1.5 - (-0.81) + (-4.36) = -2.05 <= 0!
        air_res = validate_optical_design(air_od_clash_model)
        self.assertTrue(
            any("Air Gap Rim Collision" in f["rule"] for f in air_res["findings"]),
            air_res["findings"],
        )

    def test_multifield_factory_tier_tolerance_includes_decenter_and_provenance(self):
        """Tolerancing must cover off-axis fields, surface_decenter, and provenance metadata."""
        eng = OptilandEngine()
        eng.load_template("doublet")
        res = eng.run_tolerance(criterion="rms_spot_size", num_trials=6, grade="T2", run_inverse=False)
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["tolerance_grade"], "t2")
        self.assertEqual(len(res["per_field"]), 3)
        self.assertGreater(res["tolerance_count"], 11)  # includes surface_decenter perturbations
        self.assertIn("provenance", res)
        self.assertEqual(res["provenance"]["fields_evaluated"], [1, 2, 3])

    def test_proposal_diagram_errors_carry_actionable_schema_hints(self):
        with self.assertRaises(StructureDiagramError) as ctx1:
            validate_structure_diagram({"schema_version": 1, "nodes": ["object", "image"]})
        self.assertIn("lens_group", str(ctx1.exception))
        with self.assertRaises(StructureDiagramError) as ctx2:
            validate_structure_diagram({
                "schema_version": 1,
                "nodes": [
                    {"kind": "object", "label": "物方"},
                    {"kind": "module", "label": "滤光片", "element_count": 1},
                    {"kind": "image", "label": "像方"},
                ],
            })
        self.assertIn("note", str(ctx2.exception))

    def test_cjk_safe_dxf_style_prevents_tofu_boxes_in_helpers(self):
        import ezdxf
        from tests.dxf_audit_helpers import audit_dxf_drawing_collisions
        from tools.cad_export_tools import (
            _add_dxf_fitted_cell_text,
            _cjk_safe_dxf_style,
            _dxf_centered_text,
            _setup_gbt13323_dxf_document,
        )

        self.assertEqual(_cjk_safe_dxf_style("铝合金 6061-T6", "GB_NUM"), "GB_SONG")
        self.assertEqual(_cjk_safe_dxf_style("全周0.3", "GB_NUM"), "GB_SONG")
        self.assertEqual(_cjk_safe_dxf_style("12.50±0.02", "GB_NUM"), "GB_NUM")

        with tempfile.TemporaryDirectory() as tmp:
            doc, msp = _setup_gbt13323_dxf_document(language="zh", drawing_kind="mechanical")
            _add_dxf_fitted_cell_text(msp, "铝合金 6061-T6", (120.0, 120.0), 30.0, 2.2, style="GB_NUM")
            _dxf_centered_text(msp, "全周倒角 0.3", (120.0, 100.0), 2.4, style="GB_NUM")
            out_dxf = os.path.join(tmp, "cjk_safe_check.dxf")
            doc.saveas(out_dxf)
            audit = audit_dxf_drawing_collisions(out_dxf)
            self.assertFalse(
                any(i["type"] == "cjk_latin_only_font" for i in audit["issues"]),
                audit["issues"],
            )

    def test_zmx_export_enforces_convex_zero_step_and_preserves_concave_flat_land(self):
        """Exported .zmx must promote convex DIAM->MEMA (zero OpticStudio step) while keeping concave flat land."""
        from core.engines.zmx_extensions import audit_zmx_opticstudio_readiness

        eng = OptilandEngine()
        res = eng.apply_prescription(
            surfaces=[
                {"radius": float("inf"), "thickness": float("inf"), "material": "AIR"},
                {"radius": float("inf"), "thickness": 40.0, "material": "AIR", "semi_diameter": 10.0, "is_stop": True},
                # L1 biconvex: both faces convex (R1>0, R2<0) with DIAM < MEMA
                {"radius": 65.0, "thickness": 7.5, "material": "N-BK7", "semi_diameter": 18.0, "mechanical_semi_diameter": 20.0, "comment": "L1 Front"},
                {"radius": -130.0, "thickness": 3.0, "material": "AIR", "semi_diameter": 17.8, "mechanical_semi_diameter": 20.0, "comment": "L1 Rear"},
                # L2 negative meniscus: front convex (R1>0), rear concave (R2>0) with flat land (DIAM=11.3 < MEMA=15.0)
                {"radius": 32.0, "thickness": 7.5, "material": "N-SF11", "semi_diameter": 13.5, "mechanical_semi_diameter": 15.0, "comment": "L2 Front"},
                {"radius": 16.0, "thickness": 45.0, "material": "AIR", "semi_diameter": 11.3, "mechanical_semi_diameter": 15.0, "comment": "L2 Rear Concave"},
                {"radius": float("inf"), "thickness": 0.0, "material": "AIR", "semi_diameter": 6.0},
            ],
            aperture_type="EPD",
            aperture_value=20.0,
            field_type="Angle",
            fields=[{"x": 0.0, "y": 0.0}, {"x": 0.0, "y": 4.0}],
            wavelengths=[{"wavelength_um": 0.58756, "is_primary": True}],
            allow_warnings=True,
        )
        self.assertEqual(res["status"], "success", res)

        with tempfile.TemporaryDirectory() as tmp:
            zmx_path = os.path.join(tmp, "zero_step.zmx")
            sv = eng.save_file(zmx_path)
            self.assertEqual(sv["status"], "success")
            # Surfaces 2, 3, 4 are convex and must be promoted; surface 5 is concave and must stay DIAM=11.3 < MEMA=15.0
            self.assertEqual(sorted(sv["zmx_sections"]["convex_zero_step_surfaces"]), [2, 3, 4])

            text = Path(zmx_path).read_text(encoding="utf-16")
            self.assertIn("[CA_r=18.00]", text)
            self.assertIn("DIAM 2.0000000000000000E+01 1 0 0 1", text)
            # Concave rear surface 5 retains DIAM 11.3 and MEMA 15.0
            surf5_block = text.split("SURF 5")[1].split("SURF 6")[0]
            self.assertIn("DIAM 1.1300000000000001E+01", surf5_block)
            self.assertIn("MEMA 1.5000000000000000E+01", surf5_block)

            audit = audit_zmx_opticstudio_readiness(zmx_path)
            self.assertEqual(audit["convex_step_surfaces"], [])
            self.assertTrue(audit["version_compatible"])

            # Verify audit catches convex steps when enforce_convex_zero_step=False
            bad_path = os.path.join(tmp, "with_step.zmx")
            eng.save_file(bad_path, enforce_convex_zero_step=False)
            bad_audit = audit_zmx_opticstudio_readiness(bad_path)
            self.assertEqual(sorted(bad_audit["convex_step_surfaces"]), [2, 3, 4])
            self.assertFalse(bad_audit["passed"])

    def test_zmx_export_writes_and_roundtrips_native_mfe_and_tde(self):
        """save_file('.zmx') must serialize native OpticStudio MFE + TDE + MCE in order and preserve them on reload."""
        from core.engines.zmx_extensions import audit_zmx_opticstudio_readiness

        eng = OptilandEngine()
        eng.load_template("doublet")
        mfe_res = eng.setup_merit_function(
            criterion="RMS_Spot",
            rings=3,
            arms=6,
            target_efl=100.0,
            efl_weight=10.0,
            max_totr=140.0,
            totr_weight=5.0,
        )
        self.assertEqual(mfe_res["status"], "success", mfe_res)
        # Include an Optiland-only pseudo-operand to ensure safe BLNK serialization (no illegal Zemax operand)
        eng.add_operand("KAROW_Z", target=0.56, weight=2.0, param1=1)
        tol_res = eng.run_tolerance(criterion="rms_spot_size", num_trials=4, grade="T3", run_inverse=False)
        self.assertEqual(tol_res["status"], "success", tol_res)
        self.assertGreater(tol_res["tde_rows_cached"], 10)
        eng.mce_setup(n_configs=2, reset=True)
        eng.mce_set_operand("THIC", [4.0, 5.0], param1=1)

        with tempfile.TemporaryDirectory() as tmp:
            zmx1 = os.path.join(tmp, "full_editors.zmx")
            sv1 = eng.save_file(zmx1)
            self.assertGreater(sv1["zmx_sections"]["mfe_rows"], 10)
            self.assertGreater(sv1["zmx_sections"]["tde_rows"], 10)
            self.assertEqual(sv1["zmx_sections"]["mce_configs"], 2)

            audit1 = audit_zmx_opticstudio_readiness(zmx1)
            self.assertTrue(audit1["passed"], audit1)
            self.assertTrue(audit1["has_mfe"])
            self.assertTrue(audit1["has_tde"])
            self.assertTrue(audit1["has_mce"])

            text1 = Path(zmx1).read_text(encoding="utf-16")
            self.assertIn("EFFL 0 ", text1)
            self.assertIn("OPLT 2 ", text1)
            self.assertIn("BLNK [OptiForge] KAROW_Z", text1)
            self.assertIn("DMFS 0 0", text1)
            self.assertIn("TOL COMP ", text1)
            self.assertIn("TOL TFRN ", text1)
            self.assertIn("TOL TEDX ", text1)
            self.assertIn("TOL TIND ", text1)
            # Enforce OpticStudio canonical section ordering: SURF -> MFE -> TDE -> MCE
            self.assertLess(text1.index("EFFL 0 "), text1.index("TOL COMP "))
            self.assertLess(text1.index("TOL COMP "), text1.index("MNUM 2 1"))

            # Round-trip reload + re-save MUST preserve existing MFE and TDE without wiping them
            eng2 = OptilandEngine()
            eng2.load_file(zmx1)
            zmx2 = os.path.join(tmp, "roundtrip_editors.zmx")
            sv2 = eng2.save_file(zmx2)
            self.assertEqual(sv2["zmx_sections"]["mfe_rows"], sv1["zmx_sections"]["mfe_rows"])
            self.assertEqual(sv2["zmx_sections"]["tde_rows"], sv1["zmx_sections"]["tde_rows"])
            audit2 = audit_zmx_opticstudio_readiness(zmx2)
            self.assertTrue(audit2["passed"], audit2)

    def test_ofg008_uses_per_face_diameter_for_rear_concave_steepness(self):
        """Rear concave surface with smaller flat-land DIAM must be judged by its own diameter, not front OD."""
        # Matches v2p2 L4: front R1=30.92 @ sd=15.0 (D=30), rear concave R2=16.0 @ sd=11.3 (D=22.6 -> 16.0/22.6=0.708 > 0.70)
        ok_meniscus = {
            "general": {"field_type": "Angle", "ray_aiming": "Off"},
            "fields": [{"x": 0.0, "y": 0.0}],
            "wavelengths": [{"wavelength_um": 0.58756, "is_primary": True}],
            "surfaces": [
                {"index": 0, "type": "Standard", "radius": float("inf"), "thickness": float("inf"), "material": "", "semi_diameter": 0.0},
                {"index": 1, "type": "Standard", "radius": 30.92, "thickness": 7.5, "material": "N-SF11", "semi_diameter": 15.0, "mech_semi_diameter": 15.0, "is_stop": True},
                {"index": 2, "type": "Standard", "radius": 16.00, "thickness": 35.0, "material": "", "semi_diameter": 11.3, "mech_semi_diameter": 15.0},
                {"index": 3, "type": "Standard", "radius": float("inf"), "thickness": 0.0, "material": "", "semi_diameter": 5.0},
            ],
        }
        diag_ok = run_diagnostics(ok_meniscus).to_dict()
        self.assertFalse(
            any("hemispheric bowl" in w for w in diag_ok["warnings"]),
            f"False hemispheric bowl warning on rear concave with flat land: {diag_ok['warnings']}",
        )

        # Truly steep rear concave: R2=13.89 @ sd=10.1 (D=20.2 -> 13.89/20.2=0.688 <= 0.70) MUST still warn
        steep_meniscus = {
            **ok_meniscus,
            "surfaces": [
                ok_meniscus["surfaces"][0],
                ok_meniscus["surfaces"][1],
                {"index": 2, "type": "Standard", "radius": 13.89, "thickness": 35.0, "material": "", "semi_diameter": 10.1, "mech_semi_diameter": 15.0},
                ok_meniscus["surfaces"][3],
            ],
        }
        diag_steep = run_diagnostics(steep_meniscus).to_dict()
        self.assertTrue(
            any("rear face" in w and "hemispheric bowl" in w for w in diag_steep["warnings"]),
            diag_steep["warnings"],
        )


if __name__ == "__main__":
    unittest.main()
