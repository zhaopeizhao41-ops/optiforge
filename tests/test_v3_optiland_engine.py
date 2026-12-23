"""End-to-end real tests for OptilandEngine on embedded core.optics_kernel (ZERO Zemax, ZERO Optiland mocking)."""

import math
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.diagnostics import run_diagnostics
from core.engines import OptilandEngine, UnsupportedCapabilityError
from core.engines.optiland_operands import make_skewed_thickness_distribution
from core.workbench_engine import EngineWorker
from core.workbench_snapshot import build_layout


def _cooke_prescription():
    return {
        "name": "CookeTriplet_50mm_F4_5",
        "aperture_type": "EPD",
        "aperture_value": 11.1111,
        "field_type": "Angle",
        "fields": [
            {"x": 0.0, "y": 0.0, "weight": 1.0},
            {"x": 0.0, "y": 14.0, "weight": 1.0},
            {"x": 0.0, "y": 20.0, "weight": 1.0},
        ],
        "wavelengths": [
            {"wavelength_um": 0.48613, "weight": 1.0},
            {"wavelength_um": 0.58756, "weight": 1.0},
            {"wavelength_um": 0.65627, "weight": 1.0},
        ],
        "primary_wavelength_index": 2,
        "ray_aiming": "Paraxial",
        "surfaces": [
            {"radius": float("inf"), "thickness": float("inf"), "material": "AIR"},
            {"radius": 22.01359, "thickness": 3.25896, "material": "N-SK16", "semi_diameter": 9.5, "comment": "L1"},
            {"radius": -435.76044, "thickness": 6.00755, "material": "AIR", "semi_diameter": 9.0},
            {"radius": -22.21328, "thickness": 1.8, "material": "N-F2", "semi_diameter": 6.0, "comment": "L2"},
            {"radius": 20.29192, "thickness": 4.75041, "material": "AIR", "semi_diameter": 6.0, "is_stop": True, "comment": "Stop"},
            {"radius": 79.68360, "thickness": 2.95208, "material": "N-SK16", "semi_diameter": 8.5, "comment": "L3"},
            {"radius": -18.39533, "thickness": 42.20778, "material": "AIR", "semi_diameter": 8.5},
            {"radius": float("inf"), "thickness": 0.0, "material": "AIR", "semi_diameter": 20.0},
        ],
    }


class OptilandEngineRealTests(unittest.TestCase):
    def setUp(self):
        self.engine = OptilandEngine(backend="numpy")

    def tearDown(self):
        self.engine.close()

    def test_agf_catalog_resolution_and_provenance(self):
        res = self.engine.apply_prescription(**_cooke_prescription(), allow_warnings=True)
        self.assertEqual(res["status"], "success")
        prov1 = res["material_provenance"][1]
        self.assertEqual(prov1["source"], "agf")
        self.assertIn("SK16", prov1["name"].upper())
        # Verify exact n_d for N-SK16 (~1.62041)
        n_d = float(self.engine.optic.surfaces[1].material_post.n(0.58756))
        self.assertAlmostEqual(n_d, 1.6204, delta=0.002)

    def test_prescription_preflight_gate_blocks_knife_edge(self):
        bad = _cooke_prescription()
        bad["surfaces"][1]["radius"] = 10.0
        bad["surfaces"][1]["thickness"] = 0.5
        bad["surfaces"][1]["semi_diameter"] = 9.5
        bad["surfaces"][2]["radius"] = -10.0
        res = self.engine.apply_prescription(**bad, allow_warnings=True)
        self.assertEqual(res["status"], "rejected")
        self.assertGreater(res["critical_count"], 0)
        # Engine optic must remain unmutated
        self.assertEqual(len(self.engine.optic.surfaces), 0)

    def test_snapshot_layout_and_diagnostics(self):
        self.engine.apply_prescription(**_cooke_prescription(), allow_warnings=True)
        snap = self.engine.get_snapshot()
        self.assertEqual(snap["connection"]["engine"], "optiland")
        self.assertEqual(snap["layout"]["status"], "ready")
        self.assertEqual(len(snap["layout"]["elements"]), 3)
        # Also run build_layout independently
        rebuilt = build_layout(snap["model"])
        self.assertEqual(rebuilt["status"], "ready")
        diag = run_diagnostics(snap)
        self.assertTrue(diag.passed)

    def test_real_ray_trace_contract(self):
        self.engine.apply_prescription(**_cooke_prescription(), allow_warnings=True)
        trace = self.engine.trace_rays({"fields": [1, 3], "wavelengths": [2], "pupil_count": 5, "pupil_axis": "Y"})
        self.assertEqual(trace["status"], "success")
        self.assertEqual(trace["engine"], "optiland")
        self.assertEqual(trace["counts"]["total"], 10)
        self.assertGreater(trace["counts"]["complete"], 0)
        for ray in trace["rays"]:
            self.assertGreaterEqual(len(ray["points"]), 2)
            for pt in ray["points"]:
                self.assertEqual(len(pt["xyz"]), 3)
                self.assertTrue(all(math.isfinite(c) for c in pt["xyz"]))

    def test_extended_analysis_suite(self):
        self.engine.apply_prescription(**_cooke_prescription(), allow_warnings=True)
        res = self.engine.run_analysis(
            analyses=[
                "wavefront",
                "spot",
                "mtf",
                "ray_fan",
                "field_curvature",
                "seidel",
                "huygens_psf",
                "chromatic_focal_shift",
                "through_focus_mtf",
                "footprint",
            ],
            fields=[1, 2, 3],
            max_frequency=60.0,
            wavefront_size=64,
            spot_rings=4,
            surface_index=1,
        )
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["engine"], "optiland")
        items = res["items"]
        self.assertIn("wavefront", items)
        self.assertIn("spot", items)
        self.assertIn("mtf", items)
        self.assertIn("validation_note", items["mtf"])
        self.assertIn("seidel", items)
        self.assertEqual(items["seidel"]["sign_convention"], "optiland_codev")
        for s_opt, s_zmx in zip(items["seidel"]["sum"], items["seidel"]["zemax_sign_equivalent"]):
            self.assertAlmostEqual(s_opt, -s_zmx, places=10)
        self.assertGreater(items["huygens_psf"]["fields"][0]["strehl"], 0.0)
        self.assertGreater(items["chromatic_focal_shift"]["max_focal_shift_mm"], 0.0)
        self.assertGreater(items["footprint"]["max_radius_mm"], 0.0)
        self.assertEqual(len(items["through_focus_mtf"]["focal_positions_mm"]), 3)

    def test_dls_optimization_with_custom_operands_and_history(self):
        rx = _cooke_prescription()
        # Perturb L1 front radius and back focus slightly so DLS has work to do
        rx["surfaces"][1]["radius"] = 28.0
        rx["surfaces"][6]["thickness"] = 44.5
        self.engine.apply_prescription(**rx, allow_warnings=True)

        opt_res = self.engine.optimize(
            variables="curvatures",
            criterion="spot",
            rings=3,
            arms=6,
            maxiter=25,
            target_efl=50.0,
            efl_weight=10.0,
            extra_operands=[
                {"type": "TTHI", "min_val": 10.0, "max_val": 40.0, "weight": 2.0, "input_data": {"surf1": 1, "surf2": 6}},
                {"type": "WFNO", "target": 4.5, "weight": 2.0, "input_data": {"Hx": 0.0, "Hy": 0.0}},
                {"type": "KAROW_Z", "min_val": 0.1, "weight": 1.0, "input_data": {"surface_number": 1}},
                {"type": "ET_CA_PLUS_1MM", "min_val": 0.7, "weight": 5.0, "input_data": {"surface_number": 1}},
            ],
        )
        self.assertEqual(opt_res["status"], "success")
        self.assertLess(opt_res["final_merit"], opt_res["initial_merit"])
        self.assertGreaterEqual(len(opt_res["history"]), 2)
        self.assertAlmostEqual(opt_res["paraxial"]["efl_mm"], 50.0, delta=0.5)

    def test_tolerancing_sensitivity_inverse_and_skewed_mc(self):
        import numpy as np

        dist = make_skewed_thickness_distribution(bias=0.75)
        rng = np.random.default_rng(123)
        samples = [dist.sample(rng, -0.05, 0.05) for _ in range(500)]
        self.assertTrue(all(-0.05 <= s <= 0.05 for s in samples))
        self.assertGreater(float(np.mean(samples)), 0.01)  # skewed positive

        self.engine.apply_prescription(**_cooke_prescription(), allow_warnings=True)
        tol_res = self.engine.run_tolerance(
            criterion="rms_spot_size",
            tolerance_table={"radius": 0.05, "thickness": 0.03},
            num_trials=8,
            seed=42,
            skewed_thickness=True,
            run_inverse=True,
        )
        self.assertEqual(tol_res["status"], "success")
        self.assertTrue(tol_res["skewed_thickness"])
        self.assertGreater(len(tol_res["inverse_sensitivity"]), 0)
        self.assertGreaterEqual(tol_res["yield_percent"], 0.0)
        self.assertLessEqual(tol_res["yield_percent"], 100.0)

    def test_zmx_and_json_io_with_capability_gate(self):
        self.engine.apply_prescription(**_cooke_prescription(), allow_warnings=True)
        efl_before = self.engine.get_system_data()["paraxial"]["efl_mm"]

        with tempfile.TemporaryDirectory(prefix="optiland-io-") as tmp:
            json_path = os.path.join(tmp, "cooke.json")
            zmx_path = os.path.join(tmp, "cooke.zmx")
            self.engine.save_file(json_path)
            self.engine.save_file(zmx_path)

            e2 = OptilandEngine()
            e2.load_file(json_path)
            self.assertAlmostEqual(e2.get_system_data()["paraxial"]["efl_mm"], efl_before, delta=1e-3)
            e2.load_file(zmx_path)
            self.assertAlmostEqual(e2.get_system_data()["paraxial"]["efl_mm"], efl_before, delta=0.05)
            e2.close()

            # Grating system now round-trips via OptiForge ZMX extensions (UTF-16 LE)
            e_grat = OptilandEngine()
            e_grat.apply_prescription(
                surfaces=[
                    {"radius": float("inf"), "thickness": float("inf"), "material": "AIR"},
                    {"radius": 70.0, "thickness": -30.0, "material": "MIRROR", "type": "DiffractionGrating", "semi_diameter": 12.0, "params": {"lines_per_um": 0.2, "order": 1}, "is_stop": True, "comment": "Grating"},
                    {"radius": float("inf"), "thickness": 0.0, "material": "AIR", "semi_diameter": 25.0},
                ],
                aperture_type="EPD",
                aperture_value=15.0,
                fields=[{"x": 0.0, "y": 0.0}],
                wavelengths=[{"wavelength_um": 0.587}],
                allow_warnings=True,
            )
            grat_zmx = os.path.join(tmp, "grating.zmx")
            e_grat.save_file(grat_zmx)
            with open(grat_zmx, "rb") as fh:
                self.assertEqual(fh.read(2), b"\xff\xfe")
            e_grat_re = OptilandEngine()
            e_grat_re.load_file(grat_zmx)
            self.assertEqual(e_grat_re.optic.surfaces[1].surface_type, "grating")
            self.assertAlmostEqual(float(e_grat_re.optic.surfaces[1].geometry.grating_period), 5.0, places=6)
            e_grat_re.close()
            e_grat.close()

            # Truly unsupported ZMX geometry (e.g., Biconic) must still be blocked cleanly
            e_bic = OptilandEngine()
            e_bic.apply_prescription(
                surfaces=[
                    {"radius": float("inf"), "thickness": float("inf"), "material": "AIR"},
                    {"radius": 50.0, "thickness": 5.0, "material": "N-BK7", "type": "Biconic", "semi_diameter": 12.0, "is_stop": True},
                    {"radius": float("inf"), "thickness": 95.0, "material": "AIR", "semi_diameter": 12.0},
                    {"radius": float("inf"), "thickness": 0.0, "material": "AIR", "semi_diameter": 10.0},
                ],
                aperture_type="EPD",
                aperture_value=15.0,
                fields=[{"x": 0.0, "y": 0.0}],
                wavelengths=[{"wavelength_um": 0.587}],
                allow_warnings=True,
            )
            with self.assertRaises(UnsupportedCapabilityError):
                e_bic.save_file(os.path.join(tmp, "biconic.zmx"))
            e_bic.close()

    def test_engine_worker_with_optiland_adapters(self):
        from tools import project_manager as pm

        with tempfile.TemporaryDirectory(prefix="optiforge-optiland-worker-") as tmp:
            with (
                patch.object(pm, "OUTPUT_BASE_DIR", tmp),
                patch.object(pm, "ACTIVE_PROJECT_FILE", os.path.join(tmp, ".active_project.json")),
                patch("core.zos_session.ZOSSession.get_instance", side_effect=AssertionError("Must not touch Zemax")),
            ):
                pm.set_active_project("v3_optiland_demo")
                registry, metadata_fn, trace_fn, analysis_fn = self.engine.build_workbench_adapters()
                worker = EngineWorker(registry, metadata=metadata_fn, trace=trace_fn, analysis=analysis_fn, native_enabled=True)
                try:
                    snap_init = worker.call("zemax_get_workbench_snapshot", source="test")
                    self.assertEqual(snap_init["status"], "success")
                    # Must block modeling before proposal confirmation
                    blocked = worker.call(
                        "zemax_apply_prescription",
                        _cooke_prescription(),
                        expected_context=worker.state.context(),
                        source="test",
                    )
                    self.assertEqual(blocked["code"], "PROPOSAL_NOT_CONFIRMED")

                    # Register and confirm proposal
                    reg = worker.call(
                        "zemax_register_design_proposal",
                        {
                            "project_name": "v3_optiland_demo",
                            "target_specs": {"efl_mm": "50"},
                            "initial_structure_source": "Cooke Triplet",
                            "optical_theory_analysis": "First-order 50mm F/4.5 Cooke Triplet.",
                            "glass_selection_rationale": "N-SK16 / N-F2",
                            "merit_function_strategy": "DLS+KKT",
                            "mechanical_constraints": "CT >= 1 mm",
                        },
                        expected_context=worker.state.context(),
                        source="test",
                    )
                    self.assertEqual(reg["status"], "success")
                    conf = worker.call(
                        "zemax_confirm_design_proposal",
                        {"user_confirmed_to_simulate": True},
                        expected_context=worker.state.context(),
                        source="test",
                    )
                    self.assertEqual(conf["status"], "success")

                    applied = worker.call(
                        "zemax_apply_prescription",
                        {**_cooke_prescription(), "allow_warnings": True},
                        expected_context=worker.state.context(),
                        source="test",
                    )
                    self.assertEqual(applied["status"], "success")

                    req_trace = worker.request_trace({"fields": [1, 3], "wavelengths": [2], "pupil_count": 3}, expected_context=worker.state.context(), source="ui")
                    self.assertEqual(req_trace["status"], "accepted")
                    trace_future = next(f for (k, _), (_, f) in worker.trace_pending.items() if k == req_trace["key"])
                    trace_env = trace_future.result(timeout=30)
                    self.assertEqual(trace_env["result"]["status"], "success")
                    snap_res = worker.call("zemax_get_workbench_snapshot", source="test")
                    self.assertEqual(snap_res["connection"]["engine"], "optiland")

                    suite = worker.call(
                        "zemax_run_analysis_suite",
                        {"analyses": ["wavefront", "spot", "mtf"], "sample_size": "128x128"},
                        expected_context=worker.state.context(),
                        source="test",
                    )
                    self.assertEqual(suite["status"], "success")
                    self.assertEqual(suite["config"], 1)
                    self.assertIn("worst_rms_spot_um", suite["headline"])
                finally:
                    worker.close()


if __name__ == "__main__":
    unittest.main()
