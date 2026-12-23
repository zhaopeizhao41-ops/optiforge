"""Tests for MIT-safe Sculta Rust 3D CAD sidecar integration (script compiler + live E2E)."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from core.cad.sculta_backend import (
    build_sculta_assembly_files,
    build_sculta_assembly_script,
    find_sculta_command,
)
from core.engines import OptilandEngine
from tools.solidworks_assembly_tools import build_optomech_assembly_profiles


def _sample_cooke_elements():
    return [
        {
            "name": "L1",
            "material": "N-SK16",
            "zv1": 0.0,
            "c1": 1.0 / 22.0,
            "zv2": 4.0,
            "c2": -1.0 / 435.0,
            "r_ca1": 9.0,
            "r_ca2": 9.0,
            "r_od": 11.0,
        },
        {
            "name": "L2",
            "material": "N-F2",
            "zv1": 10.5,
            "c1": -1.0 / 22.2,
            "zv2": 13.0,
            "c2": 1.0 / 20.3,
            "r_ca1": 7.5,
            "r_ca2": 7.5,
            "r_od": 10.0,
        },
        {
            "name": "L3",
            "material": "N-SK16",
            "zv1": 19.0,
            "c1": 1.0 / 79.7,
            "zv2": 24.5,
            "c2": -1.0 / 18.4,
            "r_ca1": 8.5,
            "r_ca2": 8.5,
            "r_od": 10.0,
        },
    ]


class TestScultaCadBackend(unittest.TestCase):
    def test_script_compiler_from_optomech_profiles(self):
        cal = build_optomech_assembly_profiles(_sample_cooke_elements(), rear_retainer_mode="auto")
        script, names = build_sculta_assembly_script(cal["components"], segs=48, spanner_slots=True)
        self.assertTrue(script.startswith('units("mm")'))
        self.assertEqual(len(names), len(cal["components"]))
        self.assertIn("revolve([", script)
        self.assertIn("mat(", script)
        self.assertIn("cut(box(", script)

    def test_live_sculta_full_optomech_assembly_step_stl_glb(self):
        if find_sculta_command() is None:
            self.skipTest("Sculta CLI not installed on this machine")
        cal = build_optomech_assembly_profiles(_sample_cooke_elements(), rear_retainer_mode="auto")
        with tempfile.TemporaryDirectory(prefix="optiforge-sculta-") as tmp:
            step_path = Path(tmp) / "cooke_assembly.step"
            res = build_sculta_assembly_files(
                cal["components"],
                step_path=step_path,
                extra_formats=("stl", "glb"),
                segs=48,
                spanner_slots=True,
            )
            self.assertTrue(res["watertight_all"])
            self.assertEqual(res["actual_parts"], res["expected_parts"])
            self.assertEqual(res["step_validation"]["dangling_refs"], 0)
            self.assertEqual(res["step_validation"]["non_ascii_bytes_after"], 0)
            self.assertEqual(res["step_validation"]["manifold_solid_brep"], res["expected_parts"])
            self.assertEqual(res["step_validation"]["closed_shell"], res["expected_parts"])
            self.assertEqual(res["step_validation"]["colour_rgb_total"], res["expected_parts"])
            for ext in (".step", ".stl", ".glb", ".sculta"):
                p = step_path.with_suffix(ext)
                self.assertTrue(p.is_file(), f"Missing output {p}")
                self.assertGreater(p.stat().st_size, 200)

    def test_live_optiland_export_cad_stl_and_full_assembly_via_sculta(self):
        if find_sculta_command() is None:
            self.skipTest("Sculta CLI not installed on this machine")
        eng = OptilandEngine(backend="numpy")
        eng.apply_prescription(
            surfaces=[
                {"index": 0, "radius": float("inf"), "thickness": float("inf")},
                {"index": 1, "radius": 65.0, "thickness": 5.5, "material": "N-BK7", "semi_diameter": 10.0, "is_stop": True},
                {"index": 2, "radius": -52.0, "thickness": 2.5, "semi_diameter": 10.0},
                {"index": 3, "radius": -46.0, "thickness": 3.5, "material": "N-SF2", "semi_diameter": 9.5},
                {"index": 4, "radius": -180.0, "thickness": 90.0, "semi_diameter": 9.5},
                {"index": 5, "radius": float("inf"), "thickness": 0.0, "semi_diameter": 12.0},
            ],
            aperture_type="EPD",
            aperture_value=16.0,
            fields=[{"x": 0.0, "y": 0.0, "weight": 1.0}, {"x": 0.0, "y": 4.0, "weight": 1.0}],
            wavelengths=[
                {"wavelength": 0.48613, "weight": 1.0},
                {"wavelength": 0.58756, "weight": 1.0},
                {"wavelength": 0.65627, "weight": 1.0},
            ],
            allow_warnings=True,
        )
        with tempfile.TemporaryDirectory(prefix="optiforge-sculta-e2e-") as tmp:
            stl_path = Path(tmp) / "doublet.stl"
            res = eng.export_cad(filepath=str(stl_path), file_type="STL")
            self.assertEqual(res["status"], "success")
            self.assertEqual(res["engine"], "sculta")
            self.assertTrue(res["watertight_all"])
            self.assertEqual(res["solid_count"], 2)
            self.assertTrue(stl_path.is_file())
            self.assertGreater(stl_path.stat().st_size, 1000)

            asm = eng.export_solidworks_assembly(
                output_dir=tmp,
                cad_backend="sculta",
                extra_formats=("stl", "glb"),
                spanner_slots=True,
            )
            self.assertEqual(asm["status"], "success", f"Unexpected assembly response: {asm}")
            self.assertEqual(asm["cad_backend"], "sculta")
            self.assertTrue(asm["sculta"]["watertight_all"])
            self.assertEqual(asm["sculta"]["step_validation"]["dangling_refs"], 0)
            self.assertEqual(asm["sculta"]["step_validation"]["closed_shell"], asm["sculta"]["expected_parts"])
            self.assertEqual(len(asm["cad_files"]), 3)


if __name__ == "__main__":
    unittest.main()
