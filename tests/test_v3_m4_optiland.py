"""OptiForge v3 Milestone M4 tests for OptilandEngine.

Verifies:
  1. 100% full tool coverage across ``tools.__all__`` (all 65 MCP tools registered
     in ``OptilandEngine.build_workbench_adapters()`` and aligned with ``TOOL_EFFECTS``).
  2. Multi-Configuration Editor (``zemax_mce_setup``, ``zemax_mce_set_operand``,
     ``zemax_mce_get``), galvo scan mirror (``zemax_add_scan_mirror``), and biomedical
     immersion tissue stack (``zemax_setup_tissue_stack``).
  3. Surface type conversion (``EvenAspheric``, ``DiffractionGrating``), parameter
     editing (``zemax_set_surface_params``), surface solves (``zemax_set_solve``),
     stateful Merit Function Editor (``zemax_setup_merit_function``,
     ``zemax_add_operand``, ``zemax_add_operands``), and MCP-signature optimization
     & Hammer execution.
  4. Confocal axial sectioning (``zemax_confocal_response``), Marcuse single-mode vs
     multimode fiber coupling (``zemax_fiber_coupling``), and telecentric scan pupil
     relay audit (``zemax_scan_pupil_check``).
  5. Multilayer thin-film Transfer Matrix Method (``ThinFilmStack``) + two-bounce
     ``GhostAnalysis`` retroreflection audit (``zemax_audit_retroreflection``),
     folded/unfolded layout drawing export (``zemax_generate_folded_drawing``),
     and Studio 2D YZ-projected ``display_layout`` fallback for aspheres & folded 3D mirrors.
  6. AI-native whitelist-constrained preferred glass substitution
     (``substitute_preferred_glasses``, forbidding soft fluorophosphate glass on
     exposed outer surfaces) and 6th-order-capped gradient / Adam asphere warm-start
     (``asphere_warm_start``, rejecting >= 8th order per AGENTS.md Step 2).
"""

from __future__ import annotations

from contextlib import contextmanager
import inspect
import os
import tempfile
import unittest
from unittest.mock import patch

import tools
from core.engines import (
    DEFAULT_PREFERRED_GLASS_WHITELIST,
    SOFT_OUTER_FORBIDDEN_GLASSES,
    OptilandEngine,
)
from core.workbench_effects import TOOL_EFFECTS, check_tool_coverage
from tools import project_manager as pm
from tools.system_tools import (
    zemax_confirm_design_proposal,
    zemax_register_design_proposal,
    zemax_set_project,
)


@contextmanager
def _isolated_authorized_project(project_name: str = "v3_m4_test"):
    """Run inside a temporary OUTPUT_BASE_DIR so output/ is never polluted."""
    with tempfile.TemporaryDirectory(prefix="optiforge-m4-test-") as tmpdir:
        with (
            patch.object(pm, "OUTPUT_BASE_DIR", tmpdir),
            patch.object(pm, "ACTIVE_PROJECT_FILE", os.path.join(tmpdir, ".active_project.json")),
        ):
            zemax_set_project(project_name)
            reg = zemax_register_design_proposal(
                project_name=project_name,
                target_specs={
                    "efl_mm": 100.0,
                    "f_number": 5.0,
                    "fov_deg": 10.0,
                    "wavelength_band": "Visible 486-656 nm",
                },
                initial_structure_source="US2627204 / Smith Modern Lens Design",
                optical_theory_analysis="Paraxial power allocation and Seidel balance.",
                glass_selection_rationale="Preferred Schott N-BK7 / N-SF2 / N-SK16.",
                merit_function_strategy="Stage 1-4 DLS+KKT with MXCA <= 12 mm.",
            )
            assert reg.get("status") == "success", reg
            conf = zemax_confirm_design_proposal(
                project_name=project_name,
                user_confirmed_to_simulate=True,
            )
            assert conf.get("status") == "success", conf
            yield tmpdir


class TestV3M4OptilandCapabilities(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = OptilandEngine(backend="numpy")

    def tearDown(self) -> None:
        self.engine.close()

    # ------------------------------------------------------------------
    # 1. 100% tools.__all__ coverage & signature / gate verification
    # ------------------------------------------------------------------
    def test_01_full_tool_parity_and_policy_alignment(self) -> None:
        registry, metadata_fn, trace_fn, analysis_fn = self.engine.build_workbench_adapters()
        expected = set(tools.__all__)
        actual = set(registry.keys())

        missing = expected - actual
        extra = actual - expected
        self.assertEqual(missing, set(), f"Tools missing from Optiland registry: {sorted(missing)}")
        self.assertEqual(extra, set(), f"Unexpected extra keys in Optiland registry: {sorted(extra)}")
        self.assertEqual(len(actual), 65)

        # Verify workbench scheduling policy covers all 65 registered tools
        check_tool_coverage(registry.keys())
        self.assertEqual(set(TOOL_EFFECTS.keys()), actual)

        # Verify every registered callable matches core positional/keyword argument names
        for name, tool_fn in registry.items():
            self.assertTrue(callable(tool_fn), f"{name} is not callable")
            ref_fn = getattr(tools, name)
            ref_sig = inspect.signature(ref_fn)
            reg_sig = inspect.signature(tool_fn)
            accepts_varkw = any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in reg_sig.parameters.values()
            )
            if not accepts_varkw:
                for p_name, p_obj in ref_sig.parameters.items():
                    if p_obj.kind in (
                        inspect.Parameter.POSITIONAL_OR_KEYWORD,
                        inspect.Parameter.KEYWORD_ONLY,
                    ):
                        self.assertIn(
                            p_name,
                            reg_sig.parameters,
                            f"Adapter for '{name}' is missing parameter '{p_name}'",
                        )

        self.assertIsInstance(metadata_fn(), dict)
        self.assertTrue(callable(trace_fn))
        self.assertTrue(callable(analysis_fn))

    # ------------------------------------------------------------------
    # 2. MCE, Scan Mirror & Biomedical Tissue Stack
    # ------------------------------------------------------------------
    def test_02_mce_scan_mirror_and_tissue_stack(self) -> None:
        with _isolated_authorized_project("v3_m4_mce_proj"):
            registry, _, _, _ = self.engine.build_workbench_adapters()

            registry["zemax_load_template"](template_id="singlet_bk7")
            r_setup = registry["zemax_mce_setup"](n_configs=3)
            self.assertEqual(r_setup["status"], "success")
            self.assertEqual(r_setup["n_configs"], 3)

            # Vary back-focal air gap across 3 configurations
            r_thic = registry["zemax_mce_set_operand"](
                operand_type="THIC",
                values=[95.0, 96.7, 98.5],
                param1=2,
            )
            self.assertEqual(r_thic["status"], "success")

            # Vary glass across configurations
            r_glss = registry["zemax_mce_set_operand"](
                operand_type="GLSS",
                values=["N-BK7", "N-SK16", "N-LAK9"],
                param1=1,
            )
            self.assertEqual(r_glss["status"], "success")

            mce_state = registry["zemax_mce_get"]()
            self.assertEqual(mce_state["status"], "success")
            self.assertEqual(mce_state["n_configs"], 3)
            self.assertEqual(len(mce_state["rows"]), 2)

            # Config-specific Huygens PSF evaluation leaves active config = 1
            psf_c2 = registry["zemax_run_huygens_psf"](field=1, wavelength=1, config=2)
            self.assertEqual(psf_c2["status"], "success")
            self.assertEqual(psf_c2["config"], 2)
            self.assertGreater(psf_c2["airy_fwhm_um"], 0.0)
            self.assertEqual(self.engine._mce.current_config, 1)

            # Scan mirror on a fresh singlet with an inserted dummy flat air surface
            registry["zemax_load_template"](template_id="singlet_bk7")
            registry["zemax_surface_operations"](surface_index=2, thickness=40.0)
            registry["zemax_insert_surface"](surface_index=3)
            registry["zemax_surface_operations"](surface_index=3, thickness=56.7, semi_diameter=12.7)
            scan_res = registry["zemax_add_scan_mirror"](
                surface_index=3,
                scan_angles_deg=[-3.0, 0.0, 3.0],
                reflect_angle_deg=90.0,
                axis="x",
            )
            self.assertEqual(scan_res["status"], "success")
            self.assertEqual(scan_res["n_configs"], 3)
            self.assertEqual(len(scan_res["mce_rows"]), 1)

            # Biomedical immersion tissue stack across 3 imaging depths (0, 50, 120 um)
            registry["zemax_load_template"](template_id="singlet_bk7")
            tissue_res = registry["zemax_setup_tissue_stack"](
                gap_surface=2,
                cover_layers=[{"material": "N-BK7", "thickness_um": 170.0}],
                tissue_layers=[
                    {"n": 1.40, "vd": 52.0, "thickness_um": 40.0},
                    {"n": 1.37, "vd": 55.0},
                ],
                depths_um=[0.0, 50.0, 120.0],
            )
            self.assertEqual(tissue_res["status"], "success", tissue_res)
            self.assertEqual(tissue_res["n_configs"], 3)
            gaps = [cfg["gap_mm"] for cfg in tissue_res["configs"]]
            self.assertTrue(all(g > 0 for g in gaps))
            # Deeper focus into higher-index tissue reduces required air working gap monotonically
            self.assertGreater(gaps[0], gaps[1])
            self.assertGreater(gaps[1], gaps[2])

    # ------------------------------------------------------------------
    # 3. Surface Types, Params, Solves, Stateful MFE & Optimization/Hammer
    # ------------------------------------------------------------------
    def test_03_surface_solves_types_mfe_and_optimization(self) -> None:
        with _isolated_authorized_project("v3_m4_mfe_proj"):
            registry, _, _, _ = self.engine.build_workbench_adapters()

            registry["zemax_load_template"](template_id="singlet_bk7")

            # Convert front surface to EvenAspheric and set 4th/6th order coefficients
            r_type = registry["zemax_set_surface_type"](surface_index=1, surface_type="EvenAspheric")
            self.assertEqual(r_type["status"], "success")
            self.assertEqual(r_type["type"], "EvenAspheric")

            r_params = registry["zemax_set_surface_params"](
                surface_index=1,
                params={"a4": -1.2e-6, "a6": 2.5e-10},
            )
            self.assertEqual(r_params["status"], "success")
            s1_data = registry["zemax_get_system_data"]()["surfaces"][1]
            self.assertEqual(s1_data["type"], "EvenAspheric")
            self.assertAlmostEqual(s1_data["params"]["coefficients"][1], -1.2e-6, places=12)

            # Test solves: Variable on R1 & conic, EdgeThickness, MarginalRayHeight
            self.assertEqual(
                registry["zemax_set_solve"](surface_index=1, cell="radius", solve_type="variable")["status"],
                "success",
            )
            self.assertEqual(
                registry["zemax_set_solve"](surface_index=1, cell="conic", solve_type="variable")["status"],
                "success",
            )
            r_mrh = registry["zemax_set_solve"](
                surface_index=2,
                cell="thickness",
                solve_type="marginal_ray_height",
                params={"height": 0.0},
            )
            self.assertEqual(r_mrh["status"], "success")

            # Setup Merit Function + single operand + transactional batch operands
            mf_res = registry["zemax_setup_merit_function"](
                criterion="RMS_Wavefront",
                target_efl=100.0,
                efl_weight=15.0,
                max_totr=130.0,
                max_barrel_length=10.0,
            )
            self.assertEqual(mf_res["status"], "success")

            op_res = registry["zemax_add_operand"](type_code="KAROW_Z", target=0.6, weight=1.0, param1=1)
            self.assertEqual(op_res["status"], "success")
            self.assertGreater(op_res["current_value"], 0.0)

            # Transactional rejection when any operand in batch is invalid
            bad_batch = registry["zemax_add_operands"](
                operands=[
                    {"type_code": "RAID", "target": 0.0, "weight": 1.0, "params": {"Surf": 1, "Hy": 1.0}},
                    {"type_code": "NOT_A_REAL_OPERAND", "target": 0.0, "weight": 1.0},
                ]
            )
            self.assertEqual(bad_batch["status"], "error")
            self.assertEqual(bad_batch["code"], "BAD_OPERAND_BATCH")

            good_batch = registry["zemax_add_operands"](
                operands=[
                    {"type_code": "RAID", "target": 0.0, "weight": 0.0, "params": {"Surf": 1, "Hy": 1.0}},
                    {"type_code": "ET_CA_PLUS_1MM", "target": 2.0, "weight": 0.0, "param1": 1},
                ]
            )
            self.assertEqual(good_batch["status"], "success")
            self.assertEqual(good_batch["inserted_count"], 2)

            # Run optimization using Zemax MCP parameters (algorithm="DLS", cycles="5")
            opt_res = registry["zemax_run_optimization"](algorithm="DLS", cycles="5")
            self.assertEqual(opt_res["status"], "success")
            self.assertLessEqual(opt_res["final_merit_function"], opt_res["initial_merit_function"] + 1e-6)

            # Run Hammer using Zemax MCP parameter (timeout_seconds=2)
            ham_res = registry["zemax_run_hammer"](timeout_seconds=2)
            self.assertEqual(ham_res["status"], "success")
            self.assertIn("final_merit_function", ham_res)

    # ------------------------------------------------------------------
    # 4. Confocal Response, Fiber Coupling & Telecentric Scan Pupil Check
    # ------------------------------------------------------------------
    def test_04_confocal_fiber_coupling_and_scan_pupil_check(self) -> None:
        self.engine.load_template("aspheric_singlet")

        conf = self.engine.confocal_response(defocus_range_um=1600.0, num_steps=13, field=1, wavelength=1)
        self.assertEqual(conf["status"], "success")
        self.assertEqual(len(conf["intensity"]), 13)
        # On-axis peak occurs near zero defocus and decays below half-maximum toward +/- 800 um
        mid_i = conf["intensity"][6]
        edge_i = min(conf["intensity"][0], conf["intensity"][-1])
        self.assertGreater(mid_i, edge_i)
        self.assertGreater(conf["fwhm_axial_um"], 0.0)

        # Single-mode fiber (V < 2.405) vs multimode fiber (V > 2.405)
        smf = self.engine.fiber_coupling(fiber_diameter_um=3.5, fiber_na=0.11)
        self.assertEqual(smf["status"], "success")
        self.assertEqual(smf["mode"], "single")
        self.assertLess(smf["v_number"], 2.405)
        self.assertGreater(smf["coupling_efficiency"], 0.05)
        self.assertLessEqual(smf["coupling_efficiency"], 1.0)

        mmf = self.engine.fiber_coupling(fiber_diameter_um=50.0, fiber_na=0.22)
        self.assertEqual(mmf["status"], "success")
        self.assertEqual(mmf["mode"], "multimode")
        self.assertGreater(mmf["v_number"], 2.405)
        self.assertGreater(mmf["coupling_efficiency"], smf["coupling_efficiency"])

        # 4f scan-relay pupil conjugation check (f_scan = 40 mm, f_tube = 80 mm -> M_pupil = -2.0)
        self.engine.apply_prescription(
            surfaces=[
                {"radius": float("inf"), "thickness": float("inf"), "material": "AIR"},
                {"radius": float("inf"), "thickness": 40.0, "material": "AIR", "semi_diameter": 4.0, "is_stop": True, "comment": "Galvo Stop"},
                {"radius": float("inf"), "thickness": 40.0, "material": "AIR", "type": "Paraxial", "params": {"f": 40.0}, "semi_diameter": 12.0, "comment": "Scan Lens"},
                {"radius": float("inf"), "thickness": 80.0, "material": "AIR", "semi_diameter": 10.0, "comment": "Intermediate Image"},
                {"radius": float("inf"), "thickness": 80.0, "material": "AIR", "type": "Paraxial", "params": {"f": 80.0}, "semi_diameter": 20.0, "comment": "Tube Lens"},
                {"radius": float("inf"), "thickness": 0.0, "material": "AIR", "semi_diameter": 10.0, "comment": "Objective BFP"},
            ],
            aperture_type="EPD",
            aperture_value=4.0,
            field_type="Angle",
            fields=[{"x": 0.0, "y": 0.0}, {"x": 0.0, "y": 4.0}],
            wavelengths=[{"wavelength_um": 0.55, "is_primary": True}],
            allow_warnings=True,
            name="Paraxial4fRelay",
        )
        # On-axis pupil check (chief ray angle = 0 deg, telecentric) + off-axis intermediate-image
        # telecentricity check (at surface 3 = intermediate image plane, chief ray angle = 0 deg)
        pupil_on_axis = self.engine.scan_pupil_check(scan_surface=1, pupil_surface=5, field=1)
        self.assertEqual(pupil_on_axis["status"], "success")
        self.assertAlmostEqual(abs(pupil_on_axis["magnification"]), 2.0, places=2)
        self.assertTrue(pupil_on_axis["is_telecentric"])

        iip_tele = self.engine.scan_pupil_check(scan_surface=1, pupil_surface=3, field=2)
        self.assertEqual(iip_tele["status"], "success")
        self.assertTrue(iip_tele["is_telecentric"])
        self.assertLessEqual(abs(iip_tele["chief_ray_angle_deg"]), 0.01)

    # ------------------------------------------------------------------
    # 5. Thin-Film TMM + Two-Bounce Ghost Audit, Folded Plot & 2D Display Layout
    # ------------------------------------------------------------------
    def test_05_thin_film_tmm_ghost_audit_and_2d_display_layout(self) -> None:
        self.engine.load_template("doublet")

        bare = self.engine.audit_retroreflection(detector_surface=4, threshold_percent=0.01)
        self.assertEqual(bare["status"], "success")
        self.assertIn("two_bounce_ghosts", bare)
        self.assertGreater(len(bare["two_bounce_ghosts"]), 0)

        # Apply quarter-wave MgF2 TMM coating on front surface and 4-layer BBAR on rear surface
        self.engine.surface_operations(1, coating="AR_MGF2")
        self.engine.surface_operations(3, coating="BBAR_4L")
        coated = self.engine.audit_retroreflection(detector_surface=4, threshold_percent=0.01)
        self.assertEqual(coated["status"], "success")
        self.assertLess(
            coated["total_retroreflection_percent"],
            bare["total_retroreflection_percent"] * 0.45,
        )
        models_used = {row["reflectance_model"] for row in coated["problem_surfaces"]}
        self.assertIn("thin_film_tmm", models_used)

        # Custom multilayer stack via coating_stacks parameter
        custom = self.engine.audit_retroreflection(
            detector_surface=4,
            threshold_percent=0.001,
            coating_stacks={1: [{"n": 1.38, "thickness_nm": 99.6, "name": "MgF2_QW"}]},
        )
        self.assertEqual(custom["status"], "success")

        # Folded system: export unfolded & folded 3D YZ drawings + verify 2D display_layout fallback
        self.engine.load_template("folded_relay")
        snap_folded = self.engine.get_snapshot()
        self.assertEqual(snap_folded["layout"]["status"], "unsupported")
        self.assertEqual(snap_folded["display_layout"]["status"], "ready")
        self.assertEqual(snap_folded["display_layout"]["source"], "optiland-3d-yz-projection")
        self.assertGreaterEqual(len(snap_folded["display_layout"]["surfaces"]), 4)

        self.engine.load_template("aspheric_singlet")
        snap_asph = self.engine.get_snapshot()
        self.assertEqual(snap_asph["display_layout"]["status"], "ready")

        self.engine.load_template("folded_relay")
        with tempfile.TemporaryDirectory() as tmpdir:
            p_unfold = os.path.join(tmpdir, "unfolded_layout.png")
            p_fold = os.path.join(tmpdir, "folded_layout.png")
            r_u = self.engine.generate_folded_drawing(p_unfold, unfold=True, show_rays=True)
            r_f = self.engine.generate_folded_drawing(p_fold, unfold=False, show_rays=True)
            self.assertEqual(r_u["status"], "success")
            self.assertEqual(r_f["status"], "success")
            self.assertTrue(os.path.isfile(p_unfold) and os.path.getsize(p_unfold) > 1024)
            self.assertTrue(os.path.isfile(p_fold) and os.path.getsize(p_fold) > 1024)

    # ------------------------------------------------------------------
    # 6. AI-Native Whitelist Glass Substitution & <= 6th-Order Asphere Warm-Start
    # ------------------------------------------------------------------
    def test_06_whitelist_glass_substitution_and_asphere_warm_start(self) -> None:
        # Suboptimal singlet with low-index/high-dispersion flint N-SF11 and polychromatic light:
        # whitelist substitution should upgrade to a lower-dispersion crown/lanthanum glass while
        # strictly forbidding soft fluorophosphate N-PK52A on the exposed outer lens!
        self.engine.apply_prescription(
            surfaces=[
                {"radius": float("inf"), "thickness": float("inf"), "material": "AIR"},
                {"radius": 65.0, "thickness": 5.0, "material": "N-SF11", "semi_diameter": 10.0, "is_stop": True, "comment": "Outer L1 Front"},
                {"radius": -220.0, "thickness": 80.0, "material": "AIR", "semi_diameter": 10.0, "comment": "Outer L1 Back"},
                {"radius": float("inf"), "thickness": 0.0, "material": "AIR", "semi_diameter": 6.0, "comment": "Image"},
            ],
            aperture_type="EPD",
            aperture_value=14.0,
            field_type="Angle",
            fields=[{"x": 0.0, "y": 0.0}, {"x": 0.0, "y": 2.0}],
            wavelengths=[
                {"wavelength_um": 0.4861327, "weight": 1.0},
                {"wavelength_um": 0.5875618, "weight": 1.0, "is_primary": True},
                {"wavelength_um": 0.6562725, "weight": 1.0},
            ],
            primary_wavelength_index=2,
            allow_warnings=True,
            name="SuboptimalFlintSinglet",
        )
        sub_res = self.engine.substitute_preferred_glasses(
            whitelist=["N-PK52A", "N-BK7", "N-LAK9", "N-SF11"],
            maxiter=15,
            forbid_soft_outer_glass=True,
        )
        self.assertEqual(sub_res["status"], "success")
        chosen_glass = sub_res["final_glasses"]["1"]
        self.assertNotIn(chosen_glass.upper(), SOFT_OUTER_FORBIDDEN_GLASSES)
        self.assertIn(chosen_glass, DEFAULT_PREFERRED_GLASS_WHITELIST)
        self.assertLess(sub_res["final_merit"], sub_res["initial_merit"])

        # Asphere warm-start discipline: 8th order MUST raise ValueError immediately per AGENTS.md
        self.engine.load_template("singlet")
        with self.assertRaises(ValueError):
            self.engine.asphere_warm_start(surface_indices=[1], max_even_order=8)

        # Valid 6th-order-capped Adam warm-start + DLS polish sharply reduces spherical wavefront error
        warm_res = self.engine.asphere_warm_start(
            surface_indices=[1],
            steps=10,
            lr=0.15,
            release_conic=True,
            max_even_order=6,
            polish_dls_iter=15,
        )
        self.assertEqual(warm_res["status"], "success")
        self.assertEqual(warm_res["max_even_order"], 6)
        self.assertLess(warm_res["final_merit"], warm_res["initial_merit"] * 0.5)
        coeffs = self.engine.optic.surfaces[1].geometry.coefficients
        self.assertLessEqual(len(coeffs), 3, "EvenAsphere coefficients must remain capped at <= 6th order (a2, a4, a6)")

    # ------------------------------------------------------------------
    # 7. Project-Scoped Save Path & CAD Naming Parity
    # ------------------------------------------------------------------
    def test_07_save_file_and_cad_default_project_paths(self) -> None:
        from tools.project_manager import get_project_dir

        with _isolated_authorized_project("v3_m4_save_paths"):
            registry, _, _, _ = self.engine.build_workbench_adapters()
            registry["zemax_load_template"](template_id="singlet_bk7")
            self.engine.optic.name = "Untitled"

            # Relative filepath must resolve inside project directory, not CWD
            res_rel = registry["zemax_save_file"](filepath="custom_rel.zmx")
            self.assertEqual(res_rel["status"], "success")
            expected_rel = os.path.join(get_project_dir("v3_m4_save_paths"), "custom_rel.zmx")
            self.assertEqual(os.path.normcase(res_rel["filepath"]), os.path.normcase(expected_rel))
            self.assertTrue(os.path.isfile(expected_rel))

            # Omitting filepath defaults to <project_name>.zmx inside project directory
            res_def = registry["zemax_save_file"]()
            self.assertEqual(res_def["status"], "success")
            expected_def = os.path.join(get_project_dir("v3_m4_save_paths"), "v3_m4_save_paths.zmx")
            self.assertEqual(os.path.normcase(res_def["filepath"]), os.path.normcase(expected_def))
            self.assertTrue(os.path.isfile(expected_def))

            # export_cad with optic.name == "Untitled" falls back to <project_name>.step
            res_cad = registry["zemax_export_cad"](export_rays=False)
            self.assertEqual(res_cad["status"], "success")
            expected_step = os.path.join(get_project_dir("v3_m4_save_paths"), "cad", "v3_m4_save_paths.step")
            self.assertEqual(os.path.normcase(res_cad["filepath"]), os.path.normcase(expected_step))
            self.assertTrue(os.path.isfile(expected_step))

            # Cold-start subprocess must deserialize OptiForgeAGFMaterial from saved .json cleanly
            json_path = os.path.join(get_project_dir("v3_m4_save_paths"), "v3_m4_save_paths.json")
            res_json = registry["zemax_save_file"](filepath="v3_m4_save_paths.json")
            self.assertEqual(res_json["status"], "success")
            import subprocess
            import sys
            probe = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "import sys; sys.path.insert(0, r'd:\\optiforge'); "
                        "from core.engines import OptilandEngine; "
                        "e = OptilandEngine(); "
                        f"r = e.load_file({json_path!r}); "
                        "assert r['status'] == 'success' and r['surface_count'] == 4, r; "
                        "e.close()"
                    ),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(probe.returncode, 0, probe.stderr or probe.stdout)

    # ------------------------------------------------------------------
    # 8. Headless Dual-Engine Routing (OPTIFORGE_ENGINE=optiland)
    # ------------------------------------------------------------------
    def test_08_standalone_optiland_mcp_routing(self) -> None:
        from unittest.mock import patch
        from core.workbench_client import route_tool_aliases
        from tools.system_tools import zemax_get_system_data, zemax_system_info

        namespace = {
            "_system_info": zemax_system_info,
            "_get_system_data": zemax_get_system_data,
        }
        with patch.dict(
            os.environ,
            {"OPTIFORGE_ENGINE": "optiland"},
            clear=False,
        ):
            os.environ.pop("OPTIFORGE_SERVICE_URL", None)
            route_tool_aliases(namespace)
        with patch(
            "core.zos_session.ZOSSession.get_instance",
            side_effect=AssertionError("ZOS-API must not be touched in optiland mode"),
        ):
            info = namespace["_system_info"]()
            sys_data = namespace["_get_system_data"]()
        self.assertEqual(info["status"], "success")
        self.assertEqual(info["engine"], "optiland")
        self.assertEqual(sys_data["status"], "success")
        self.assertEqual(sys_data["engine"], "optiland")


if __name__ == "__main__":
    unittest.main()
