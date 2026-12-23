"""M2 7-Benchmark cross-validation & M1 full parity tests (embedded core.optics_kernel)."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.engines import OptilandEngine
from core.engines.agf_thermal import get_optiforge_agf_material_class
from core.workbench_effects import TOOL_EFFECTS
from core.workbench_engine import EngineWorker
from core.cross_validation import BENCHMARK_SPECS, run_all_benchmarks


class CrossValidationTests(unittest.TestCase):
    def test_all_seven_benchmarks_pass(self):
        with patch("core.zos_session.ZOSSession.get_instance", side_effect=AssertionError("Must not call Zemax")):
            scorecard = run_all_benchmarks(compare_zemax=False)
        self.assertEqual(scorecard["total"], len(BENCHMARK_SPECS))
        self.assertEqual(scorecard["passed"], 7, scorecard)
        self.assertEqual(scorecard["status"], "success")
        self.assertEqual(scorecard["zemax_live_comparison"], "not_requested")

    def test_extended_agf_thermal_material_in_optic_at_temperature_and_json(self):
        from core.optics_kernel.environment import optic_at_temperature
        from core.optics_kernel.fileio import load_optiland_file, save_optiland_file
        from core.optics_kernel.materials import MaterialAtConditions

        eng = OptilandEngine()
        try:
            eng.load_template("singlet")
            mat = eng.optic.surfaces[1].material_post
            cls = get_optiforge_agf_material_class()
            self.assertIsInstance(mat, cls)
            self.assertAlmostEqual(mat.thermal_expansion, 7.1e-6, places=10)
            self.assertGreater(float(mat.k(0.587)), 0.0)
            self.assertAlmostEqual(mat.internal_transmission(0.5875618, 25.0), 0.996, delta=0.01)

            cond = MaterialAtConditions(mat, temperature=60.0, pressure=1.0)
            self.assertIsNotNone(cond._cache_state())
            n_20 = float(mat.n(0.5875618))
            n_60 = float(cond.n(0.5875618))
            self.assertNotAlmostEqual(n_20, n_60, places=6)

            hot = optic_at_temperature(eng.optic, 60.0, mount_cte=23.6e-6)
            efl_20 = float(eng.optic.paraxial.f2())
            efl_60 = float(hot.paraxial.f2())
            self.assertNotAlmostEqual(efl_20, efl_60, places=4)

            with tempfile.TemporaryDirectory(prefix="optiland-agf-json-") as tmp:
                jpath = os.path.join(tmp, "singlet_agf.json")
                save_optiland_file(eng.optic, jpath)
                reloaded = load_optiland_file(jpath)
                mat_re = reloaded.surfaces[1].material_post
                self.assertIsInstance(mat_re, cls)
                self.assertAlmostEqual(mat_re.thermal_expansion, 7.1e-6, places=10)
        finally:
            eng.close()

    def test_m1_remaining_sequential_methods_quick_focus_hammer_and_plot(self):
        from tools import project_manager as pm

        with tempfile.TemporaryDirectory(prefix="optiforge-m1-parity-") as tmp:
            with patch.object(pm, "OUTPUT_BASE_DIR", tmp), patch.object(
                pm, "ACTIVE_PROJECT_FILE", os.path.join(tmp, ".active_project.json")
            ):
                pm.set_active_project("v3_m1_parity")
                eng = OptilandEngine()
                try:
                    eng.load_template("singlet")
                    # Mutate radius, insert & delete dummy surface, adjust aperture/fields/wavelengths
                    eng.set_aperture("EPD", 18.0)
                    eng.set_fields([{"x": 0.0, "y": 0.0}, {"x": 0.0, "y": 4.0}], "Angle")
                    eng.set_wavelengths([{"wavelength_um": 0.5875618, "is_primary": True}])
                    eng.set_ray_aiming("Iterative")
                    ins = eng.insert_surface(2, radius=float("inf"), thickness=2.0, material="AIR", semi_diameter=12.7)
                    self.assertEqual(ins["surface_count"], 5)
                    dele = eng.delete_surface(2)
                    self.assertEqual(dele["surface_count"], 4)

                    # Perturb focus then quick_focus recovers
                    eng.surface_operations(2, thickness=115.0)
                    qf = eng.quick_focus()
                    self.assertEqual(qf["status"], "success")
                    self.assertLess(abs(qf["new_back_focus_mm"] - 96.7), 2.5)

                    # Global hammer + polish keeps EFL close to 90mm target
                    eng.set_fields([{"x": 0.0, "y": 0.0}, {"x": 0.0, "y": 2.0}], "Angle")
                    ham = eng.run_hammer(max_iter=4, variables="all", target_efl=90.0, polish_iter=8)
                    self.assertEqual(ham["status"], "success")
                    self.assertAlmostEqual(ham["paraxial"]["efl_mm"], 90.0, delta=1.5)

                    # Standalone analyses & spot plot export
                    self.assertEqual(eng.run_spot_diagram()["status"], "success")
                    self.assertEqual(eng.run_fft_mtf()["status"], "success")
                    self.assertEqual(eng.run_ray_fan()["status"], "success")
                    self.assertEqual(eng.run_wavefront_map(wavefront_size=64)["status"], "success")
                    self.assertEqual(eng.run_field_curvature_distortion()["status"], "success")
                    self.assertEqual(eng.run_huygens_psf()["status"], "success")
                    plot_res = eng.export_spot_diagram_plot(rings=3, filename="check_spot.png")
                    self.assertEqual(plot_res["status"], "success")
                    self.assertTrue(os.path.isfile(plot_res["image_file"]))
                finally:
                    eng.close()

    def test_expanded_40_plus_worker_registry_and_proposal_gate(self):
        from tools import project_manager as pm

        with tempfile.TemporaryDirectory(prefix="optiforge-40plus-") as tmp:
            with patch.object(pm, "OUTPUT_BASE_DIR", tmp), patch.object(
                pm, "ACTIVE_PROJECT_FILE", os.path.join(tmp, ".active_project.json")
            ), patch("core.zos_session.ZOSSession.get_instance", side_effect=AssertionError("Must not call Zemax")):
                pm.set_active_project("v3_40_tools")
                eng = OptilandEngine()
                registry, metadata_fn, trace_fn, analysis_fn = eng.build_workbench_adapters()
                self.assertGreaterEqual(len(registry), 40)
                self.assertTrue(set(registry).issubset(set(TOOL_EFFECTS)))

                worker = EngineWorker(registry, metadata=metadata_fn, trace=trace_fn, analysis=analysis_fn, native_enabled=True)
                try:
                    self.assertEqual(worker.call("zemax_get_workbench_snapshot", source="test")["status"], "success")
                    # Proposal gate must block replacement & mutation tools before confirmation
                    blk = worker.call(
                        "zemax_load_template",
                        {"template_name": "doublet"},
                        expected_context=worker.state.context(),
                        source="test",
                    )
                    self.assertEqual(blk["code"], "PROPOSAL_NOT_CONFIRMED")

                    reg = worker.call(
                        "zemax_register_design_proposal",
                        {
                            "project_name": "v3_40_tools",
                            "target_specs": {"efl_mm": "100"},
                            "initial_structure_source": "Achromatic Doublet",
                            "optical_theory_analysis": "F-d-C doublet.",
                            "glass_selection_rationale": "N-BK7 / N-SF2",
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

                    loaded = worker.call(
                        "zemax_load_template",
                        {"template_name": "doublet"},
                        expected_context=worker.state.context(),
                        source="test",
                    )
                    self.assertEqual(loaded["status"], "success")
                    env = worker.call("zemax_get_envelope", {}, expected_context=worker.state.context(), source="test")
                    self.assertEqual(env["status"], "success")
                    self.assertGreater(env["z_max_mm"], 80.0)
                    spot = worker.call("zemax_run_spot_diagram", {"spot_rings": 3}, expected_context=worker.state.context(), source="test")
                    self.assertEqual(spot["status"], "success")
                    diag = worker.call("zemax_validate_design_rules", {}, expected_context=worker.state.context(), source="test")
                    self.assertEqual(diag["status"], "success")
                finally:
                    worker.close()
                    eng.close()


if __name__ == "__main__":
    unittest.main()
