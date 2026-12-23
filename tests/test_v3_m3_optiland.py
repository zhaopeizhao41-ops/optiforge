"""Optiland-backed M3 tests on embedded core.optics_kernel (ZERO Zemax, 0 skips)."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.engines import (
    OptilandEngine,
    SnapshotZOSSessionAdapter,
    assert_single_standard_overrides,
)
from core.workbench_effects import TOOL_EFFECTS
from core.zos_session import ZOSSession, zos_session_override
from tools.cad_export_tools import (
    sanitize_and_validate_step_file,
    zemax_export_optical_drawing,
)


class OptilandM3Tests(unittest.TestCase):
    def setUp(self):
        self.engine = OptilandEngine()

    def tearDown(self):
        self.engine.close()

    def test_drawing_equivalence_optiland_vs_snapshot_and_all_four_modes(self):
        from tools import project_manager as pm

        with tempfile.TemporaryDirectory(prefix="optiforge-m3-draw-eq-") as tmp:
            with (
                patch.object(pm, "OUTPUT_BASE_DIR", tmp),
                patch.object(pm, "ACTIVE_PROJECT_FILE", os.path.join(tmp, ".active_project.json")),
                patch.object(ZOSSession, "_initialize", side_effect=AssertionError("Must not open Zemax")),
            ):
                pm.set_active_project("m3_equiv")
                self.engine.apply_prescription(
                    surfaces=[
                        {"radius": float("inf"), "thickness": float("inf"), "material": "AIR"},
                        {"radius": 61.50, "thickness": 6.0, "material": "N-BK7", "semi_diameter": 13.0, "mechanical_semi_diameter": 14.5, "coating": "BBAR-400-700nm", "is_stop": True, "comment": "Crown"},
                        {"radius": -41.50, "thickness": 2.5, "material": "N-SF2", "semi_diameter": 13.0, "mechanical_semi_diameter": 14.5, "comment": "Cemented"},
                        {"radius": -168.00, "thickness": 95.30, "material": "AIR", "semi_diameter": 13.0, "mechanical_semi_diameter": 14.5, "coating": "BBAR-400-700nm", "comment": "Flint"},
                        {"radius": float("inf"), "thickness": 0.0, "material": "AIR", "semi_diameter": 6.0},
                    ],
                    aperture_type="EPD",
                    aperture_value=20.0,
                    field_type="Angle",
                    fields=[{"x": 0.0, "y": 0.0}, {"x": 0.0, "y": 3.0}],
                    wavelengths=[
                        {"wavelength_um": 0.4861327, "weight": 1.0},
                        {"wavelength_um": 0.5875618, "weight": 1.0, "is_primary": True},
                        {"wavelength_um": 0.6562725, "weight": 1.0},
                    ],
                    primary_wavelength_index=2,
                    allow_warnings=True,
                )

                for std, lang in (
                    ("GB/T 13323", "zh"),
                    ("GB/T 13323", "en"),
                    ("ISO 10110", "zh"),
                    ("ISO 10110", "en"),
                ):
                    dir_a = os.path.join(tmp, f"opt_{std[:2]}_{lang}")
                    res_a = self.engine.export_optical_drawing(
                        drawing_standard=std,
                        language=lang,
                        od_source="model",
                        export_dxf=False,
                        generate_2d_plot=False,
                        output_dir=dir_a,
                    )
                    self.assertEqual(res_a["status"], "success")
                    ed = res_a["element_drawings"][0]
                    self.assertEqual(float(ed["od"]), 29.0)
                    self.assertIn("BBAR-400-700nm", str(ed["coating"]))

                    if std == "GB/T 13323" and lang == "zh":
                        dir_b = os.path.join(tmp, "snap_eq")
                        snap = self.engine.get_snapshot()
                        with zos_session_override(SnapshotZOSSessionAdapter(snap)):
                            res_b = zemax_export_optical_drawing(
                                drawing_standard=std,
                                language=lang,
                                od_source="model",
                                export_dxf=False,
                                generate_2d_plot=False,
                                output_dir=dir_b,
                            )
                        ed_b = res_b["element_drawings"][0]
                        self.assertEqual(ed["od"], ed_b["od"])
                        self.assertEqual(ed["ca"], ed_b["ca"])
                        self.assertEqual(ed["coating"], ed_b["coating"])
                        self.assertEqual(ed["material"], ed_b["material"])
                        self.assertEqual(ed["elements"], ed_b["elements"])
                        self.assertEqual(
                            Path(ed["markdown_file"]).read_text(encoding="utf-8"),
                            Path(ed_b["markdown_file"]).read_text(encoding="utf-8"),
                        )

    def test_all_six_optomech_tools_and_open_step_with_rays(self):
        from tools import project_manager as pm

        with tempfile.TemporaryDirectory(prefix="optiforge-m3-tools-") as tmp:
            with (
                patch.object(pm, "OUTPUT_BASE_DIR", tmp),
                patch.object(pm, "ACTIVE_PROJECT_FILE", os.path.join(tmp, ".active_project.json")),
                patch.object(ZOSSession, "_initialize", side_effect=AssertionError("Must not open Zemax")),
            ):
                pm.set_active_project("m3_optomech")
                self.engine.load_template("cooke_triplet")

                rx_cad = self.engine.export_prescription_for_cad(allow_stepped_spacers=True)
                self.assertEqual(rx_cad["status"], "success")

                barrel = self.engine.generate_barrel_assembly()
                self.assertEqual(barrel["status"], "success")

                spacing = self.engine.compute_optomech_spacing(element_surfaces=[1, 3, 5])
                self.assertEqual(spacing["status"], "success")

                mount = self.engine.generate_mount_interface(mount_surface=6, interface_type="C-mount")
                self.assertEqual(mount["status"], "success")

                # Open STEP AP214 export with real traced rays (Cooke has 3 glass elements)
                step_res = self.engine.export_cad(export_rays=True, num_rays=3)
                self.assertEqual(step_res["status"], "success")
                self.assertEqual(step_res["solid_count"], 3)
                self.assertGreater(step_res["ray_count"], 0)
                val = sanitize_and_validate_step_file(
                    step_res["filepath"],
                    expected_breps=3,
                    require_ap214=True,
                    require_non_white_colors=True,
                )
                self.assertEqual(val["dangling_refs"], 0)
                self.assertIn("POLYLINE", Path(step_res["filepath"]).read_text(encoding="ascii"))

                # SolidWorks optomechanical meridional + 3D ray clearance audit on doublet
                self.engine.load_template("doublet")
                sw_dry = self.engine.export_solidworks_assembly(dry_run=True)
                self.assertEqual(sw_dry["status"], "success")
                self.assertEqual(sw_dry["components_count"], 3)

    def test_bidirectional_tolerance_bridge_gbt_and_iso_roundtrip(self):
        from tools import project_manager as pm

        with tempfile.TemporaryDirectory(prefix="optiforge-m3-tol-") as tmp:
            with (
                patch.object(pm, "OUTPUT_BASE_DIR", tmp),
                patch.object(pm, "ACTIVE_PROJECT_FILE", os.path.join(tmp, ".active_project.json")),
                patch.object(ZOSSession, "_initialize", side_effect=AssertionError("Must not open Zemax")),
            ):
                pm.set_active_project("m3_tol_bridge")
                self.engine.load_template("singlet")

                for std, lang in (("GB/T 13323", "zh"), ("ISO 10110", "en")):
                    tol_res = self.engine.run_standard_tolerance_bridge(
                        drawing_standard=std,
                        grade="Precision",
                        num_trials=6,
                        seed=42,
                        skewed_thickness=True,
                        run_inverse=True,
                    )
                    self.assertEqual(tol_res["status"], "success")
                    self.assertGreaterEqual(tol_res["applied_tolerances"], 6)
                    overrides = tol_res["drawing_overrides"]
                    assert_single_standard_overrides(std, overrides)

                    dwg_res = self.engine.export_optical_drawing(
                        drawing_standard=std,
                        language=lang,
                        overrides=overrides,
                        export_dxf=False,
                        generate_2d_plot=False,
                        output_dir=os.path.join(tmp, f"dwg_{std[:2]}"),
                    )
                    self.assertEqual(dwg_res["status"], "success")
                    ed = dwg_res["element_drawings"][0]
                    md_text = Path(ed["markdown_file"]).read_text(encoding="utf-8")
                    if std == "GB/T 13323":
                        self.assertIn("gbt_markdown_file", ed)
                        self.assertIn(f"`{overrides['common']['N']}`", md_text)
                    else:
                        self.assertIn("iso_markdown_file", ed)
                        self.assertIn("ISO 10110", md_text)
                        self.assertIn("3/", md_text)
                        self.assertIn("iso_3_val", overrides["common"])
                        self.assertGreater(len(overrides["common"]["iso_3_val"]), 2)

    def test_49_tools_registered_in_optiland_adapters(self):
        registry, _, _, _ = self.engine.build_workbench_adapters()
        self.assertGreaterEqual(len(registry), 49)
        self.assertTrue(set(registry).issubset(set(TOOL_EFFECTS)))


if __name__ == "__main__":
    unittest.main()
