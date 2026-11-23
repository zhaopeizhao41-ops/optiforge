"""
Offline unit tests for upgraded optomechanical engineering rules, mixed-OD stepped
spacers, thermal cold-pinch clearance checks, strict ASCII colored STEP AP214
validation, and SolidWorks 2025 assembly profile/ZMX builders.

All fixtures are synthetic lens prescriptions in temporary directories; no real
project outputs, private data, OpticStudio COM, or SolidWorks COM are required.
"""

import math
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.dont_write_bytecode = True
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import tools
from core.input_validation import validate_arguments
from core.workbench_effects import check_tool_coverage
from tests.test_gbt13323_drawing_template import _make_mock_session
from tools.cad_export_tools import (
    sanitize_and_validate_step_file,
    zemax_export_prescription_for_cad,
)
from tools.mechanical_tools import (
    compute_thermal_radial_clearance,
    zemax_compute_optomech_spacing,
    zemax_generate_barrel_assembly,
)
from tools.solidworks_assembly_tools import (
    build_optomech_assembly_profiles,
    eval_surf_z,
    exact_spherical_lens_volume_mm3,
    parse_zmx_sequential_spec,
    zemax_export_solidworks_assembly,
)


def _sample_zmx_text() -> str:
    return "\n".join([
        "VERS 230601 1 2",
        "UNIT MM X W X",
        "SURF 0",
        "  CURV 0.0",
        "  DISZ INFINITY",
        "  DIAM 0.0",
        "SURF 1",
        "  STOP",
        "  CURV 0.0",
        "  DISZ 6.0",
        "  DIAM 5.5",
        "SURF 2",
        "  CURV 0.025",
        "  DISZ 5.5",
        "  GLAS H-ZLAF50D",
        "  DIAM 11.5",
        "  MEMA 15.0",
        "SURF 3",
        "  CURV -0.02",
        "  DISZ 4.5",
        "  DIAM 11.5",
        "  MEMA 15.0",
        "SURF 4",
        "  CURV 0.03",
        "  DISZ 4.0",
        "  GLAS H-K9L",
        "  DIAM 9.0",
        "  MEMA 11.0",
        "SURF 5",
        "  CURV 0.035",
        "  DISZ 12.0",
        "  DIAM 7.5",
        "  MEMA 11.0",
        "SURF 6",
        "  CURV 0.0",
        "  DISZ 0.0",
        "  DIAM 2.0",
    ]) + "\n"


def _make_meniscus_plus_doublet_session():
    """Meniscus singlet (back SD > front SD) + air gap + cemented doublet with rear dimple."""
    surfaces = [
        (0.0, float("inf"), "", 0.0, 0.0, "", False),       # 0 object
        (0.0, 8.0, "", 5.0, 0.0, "", True),                 # 1 stop
        (30.0, 5.0, "H-K9L", 7.0, 0.0, "AR", False),        # 2 meniscus front SD=7
        (18.0, 5.0, "", 9.0, 0.0, "AR", False),             # 3 meniscus back SD=9
        (22.0, 8.0, "H-K9L", 12.0, 0.0, "AR", False),       # 4 doublet front
        (-18.0, 6.0, "H-ZF1", 12.0, 0.0, "", False),        # 5 cemented
        (18.0, 12.0, "", 9.0, 0.0, "AR", False),            # 6 dimple polish SD=9
        (0.0, 0.0, "", 2.0, 0.0, "", False),                # 7 image
    ]
    sess = _make_mock_session(surfaces, efl=24.0, expd=10.0)
    sess.current_filepath = None
    sess.system.LDE.GetSurfaceAt(6).MechanicalSemiDiameter = 14.0
    return sess


def _make_mixed_od_session(small_first: bool = True):
    """Mixed-OD refractive system (either small->large or large->small) with concave dimple."""
    if small_first:
        surfaces = [
            (0.0, float("inf"), "", 0.0, 0.0, "", False),
            (0.0, 10.0, "", 5.0, 0.0, "", True),
            (25.0, 5.0, "H-K9L", 7.0, 0.0, "AR", False),
            (12.0, 6.0, "", 7.0, 0.0, "AR", False),
            (22.0, 8.0, "H-K9L", 12.0, 0.0, "AR", False),
            (-18.0, 6.0, "H-ZF1", 12.0, 0.0, "", False),
            (18.0, 15.0, "", 9.0, 0.0, "AR", False),
            (0.0, 0.0, "", 2.0, 0.0, "", False),
        ]
        mechs = {2: 8.0, 3: 8.0, 4: 14.0, 5: 14.0, 6: 14.0}
    else:
        surfaces = [
            (0.0, float("inf"), "", 0.0, 0.0, "", False),
            (0.0, 10.0, "", 10.0, 0.0, "", True),
            (28.0, 8.0, "H-ZLAF50D", 12.0, 0.0, "AR", False),
            (-24.0, 6.0, "", 12.0, 0.0, "AR", False),
            (20.0, 5.0, "H-K9L", 7.0, 0.0, "AR", False),
            (16.0, 14.0, "", 5.5, 0.0, "AR", False),
            (0.0, 0.0, "", 2.0, 0.0, "", False),
        ]
        mechs = {2: 14.0, 3: 14.0, 4: 8.0, 5: 8.0}

    sess = _make_mock_session(surfaces, efl=22.0, expd=10.0)
    sess.current_filepath = None
    for idx, msd in mechs.items():
        sess.system.LDE.GetSurfaceAt(idx).MechanicalSemiDiameter = msd
    return sess


class TestMechanicalToolsUpgrade(unittest.TestCase):
    def test_thermal_radial_clearance_cold_pinch_and_safe_bore(self):
        pinch = compute_thermal_radial_clearance(39.0, "H-ZLAF50D", barrel_material="6061-T6")
        self.assertTrue(pinch["cold_pinch_risk"])
        self.assertLess(pinch["rad_clr_cold_min_um"], 0.0)
        self.assertGreaterEqual(pinch["recommended_bore_min_mm"], 39.014)
        self.assertTrue(pinch["recommended_rtv_bonding"])

        safe = compute_thermal_radial_clearance(
            39.0, "H-ZLAF50D", barrel_material="6061-T6", bore_min_mm=39.018
        )
        self.assertFalse(safe["cold_pinch_risk"])
        self.assertGreaterEqual(safe["rad_clr_cold_min_um"], 0.0)

    def test_meniscus_max_sd_bore_and_air_gap_spacers(self):
        sess = _make_meniscus_plus_doublet_session()
        with patch("tools.mechanical_tools.ZOSSession.get_instance", return_value=sess):
            res = zemax_generate_barrel_assembly(first_surface=2, last_surface=6)

        self.assertEqual(res["status"], "success")
        self.assertEqual(res["barrel_material"], "6061-T6")
        self.assertEqual(len(res["elements"]), 3)
        meniscus = res["elements"][0]
        self.assertEqual(meniscus["ca_mm"], 18.0)
        self.assertGreaterEqual(meniscus["seat_bore_mm"], 18.0)
        self.assertEqual([e["spacer_mm"] for e in res["elements"]], [5.0, 0.0, 0.0])
        self.assertTrue(all("thermal_clearance" in e for e in res["elements"]))

    def test_optomech_spacing_uses_max_sd(self):
        sess = _make_meniscus_plus_doublet_session()
        with patch("tools.mechanical_tools.ZOSSession.get_instance", return_value=sess):
            res = zemax_compute_optomech_spacing([2, 4, 6])

        self.assertEqual(res["status"], "success")
        self.assertEqual(res["elements"][0]["ca_mm"], 18.0)
        self.assertGreaterEqual(res["elements"][0]["bore_mm"], 18.0)


class TestStepSanitizerAndValidator(unittest.TestCase):
    def test_scrubs_corrupted_bytes_timezone_and_temp_paths(self):
        raw_step = (
            b"ISO-10303-21;\n"
            b"HEADER;\n"
            b"FILE_DESCRIPTION(('SolidWorks\xe6\x9c'),'2;1');\n"
            b"FILE_NAME('C:\\\\Users\\\\demo\\\\AppData\\\\Local\\\\Temp\\\\bad.STP',"
            b"'2026-11-24T12:00:00-16:00',(''),(''),'','','');\n"
            b"FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));\n"
            b"ENDSEC;\n"
            b"DATA;\n"
            b"#1=MANIFOLD_SOLID_BREP('Body1',#2);\n"
            b"#2=CLOSED_SHELL('',());\n"
            b"#3=COLOUR_RGB('',0.18,0.48,0.82);\n"
            b"ENDSEC;\n"
            b"END-ISO-10303-21;\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "test_clean.step"
            p.write_bytes(raw_step)
            res = sanitize_and_validate_step_file(
                p,
                expected_breps=1,
                require_ap214=True,
                require_non_white_colors=True,
                min_unique_colors=1,
            )
            self.assertTrue(res["sanitized_modified"])
            self.assertGreater(res["non_ascii_bytes_before"], 0)
            self.assertEqual(res["non_ascii_bytes_after"], 0)
            self.assertEqual(res["dangling_refs"], 0)
            self.assertEqual(res["pure_white_color_count"], 0)
            self.assertEqual(len(res["unique_non_white_colors"]), 1)

            cleaned = p.read_bytes().decode("ascii")
            self.assertIn("+08:00", cleaned)
            self.assertNotIn("-16:00", cleaned)
            self.assertNotIn("AppData\\\\Local\\\\Temp", cleaned)

    def test_rejects_dangling_entity_ref(self):
        bad_step = (
            "ISO-10303-21;\nHEADER;\n"
            "FILE_DESCRIPTION(('ok'),'2;1');\n"
            "FILE_NAME('ok.step','2026-11-24T12:00:00+08:00',(''),(''),'','','');\n"
            "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));\n"
            "ENDSEC;\nDATA;\n"
            "#1=MANIFOLD_SOLID_BREP('B',#999);\n"
            "ENDSEC;\nEND-ISO-10303-21;\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "dangling.step"
            p.write_text(bad_step, encoding="ascii")
            with self.assertRaises(ValueError):
                sanitize_and_validate_step_file(p)

    def test_rejects_pure_white_when_non_white_required(self):
        white_step = (
            "ISO-10303-21;\nHEADER;\n"
            "FILE_DESCRIPTION(('ok'),'2;1');\n"
            "FILE_NAME('ok.step','2026-11-24T12:00:00+08:00',(''),(''),'','','');\n"
            "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));\n"
            "ENDSEC;\nDATA;\n"
            "#1=MANIFOLD_SOLID_BREP('B',#2);\n"
            "#2=CLOSED_SHELL('',());\n"
            "#3=COLOUR_RGB('',1.,1.,1.);\n"
            "ENDSEC;\nEND-ISO-10303-21;\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "white.step"
            p.write_text(white_step, encoding="ascii")
            with self.assertRaises(ValueError):
                sanitize_and_validate_step_file(
                    p,
                    expected_breps=1,
                    require_ap214=True,
                    require_non_white_colors=True,
                )


class TestPrescriptionForCadUpgrades(unittest.TestCase):
    def test_mixed_od_requires_opt_in_and_supports_both_step_directions(self):
        for small_first in (True, False):
            sess = _make_mixed_od_session(small_first=small_first)
            with tempfile.TemporaryDirectory() as tmp, patch(
                "tools.cad_export_tools.ZOSSession.get_instance", return_value=sess
            ):
                rx_default = os.path.join(tmp, "default.json")
                res_err = zemax_export_prescription_for_cad(
                    project_name=None,
                    output_filepath=rx_default,
                )
                self.assertEqual(res_err["status"], "error")
                self.assertIn("Spacer", res_err["message"])

                rx_optin = os.path.join(tmp, "optin.json")
                res_ok = zemax_export_prescription_for_cad(
                    project_name=None,
                    output_filepath=rx_optin,
                    allow_stepped_spacers=True,
                    od_source="model",
                )
                self.assertEqual(res_ok["status"], "success", res_ok.get("message"))
                self.assertTrue(os.path.exists(rx_optin))
                sp = res_ok["spacing_rings"][0]
                self.assertEqual(sp["spacer_type"], "stepped")
                self.assertIn("front_step", sp)
                self.assertIn("rear_step", sp)
                self.assertEqual(res_ok["barrel_specification"]["external_threads"], [])
                self.assertTrue(res_ok["barrel_specification"]["retaining_ring_threads_only"])
                self.assertIn("rear_retaining_ring", res_ok)
                self.assertTrue(any(lp["concave_flat_lands"] for lp in res_ok["lens_elements"]))


class TestSolidWorksAssemblyToolsOffline(unittest.TestCase):
    def test_exact_spherical_lens_volume_matches_quadrature(self):
        cases = [
            # Biconvex
            {"zv1": 0.0, "c1": 0.025, "cap1": None, "zv2": 6.0, "c2": -0.02, "cap2": None, "r_od": 12.0},
            # Positive meniscus
            {"zv1": 0.0, "c1": 0.03, "cap1": None, "zv2": 5.0, "c2": 0.015, "cap2": None, "r_od": 10.0},
            # Biconcave with polished flat lands
            {"zv1": 2.0, "c1": -0.035, "cap1": 6.5, "zv2": 5.0, "c2": 0.025, "cap2": 7.0, "r_od": 10.0},
        ]
        for kw in cases:
            exact = exact_spherical_lens_volume_mm3(**kw)
            rs = np.linspace(0.0, kw["r_od"], 20001)
            dz = np.array([
                eval_surf_z(kw["zv2"], kw["c2"], float(r), kw["cap2"])
                - eval_surf_z(kw["zv1"], kw["c1"], float(r), kw["cap1"])
                for r in rs
            ])
            quad = float(np.trapezoid(2.0 * math.pi * rs * dz, rs))
            rel_err_pct = abs(exact - quad) / quad * 100.0
            self.assertLess(rel_err_pct, 1e-4, f"Volume mismatch for {kw}: exact={exact}, quad={quad}")

    def test_five_element_mixed_od_assembly_profile_and_self_audit(self):
        elements_spec = [
            {"name": "L1", "glass": "H-ZLAF50D", "zv1": 0.0, "c1": 0.02, "r_ca1": 10.5, "cap1": None, "zv2": 5.5, "c2": -0.01, "r_ca2": 10.5, "cap2": None, "r_od": 13.0},
            {"name": "L2", "glass": "H-FK61", "zv1": 11.0, "c1": 0.012, "r_ca1": 15.0, "cap1": None, "zv2": 18.0, "c2": -0.018, "r_ca2": 15.0, "cap2": None, "r_od": 19.5},
            {"name": "L3", "glass": "H-ZF4A", "zv1": 24.0, "c1": -0.025, "r_ca1": 12.0, "cap1": 12.0, "zv2": 28.0, "c2": 0.02, "r_ca2": 11.5, "cap2": 11.5, "r_od": 16.0},
            {"name": "L4", "glass": "H-K9L", "zv1": 34.0, "c1": 0.022, "r_ca1": 11.0, "cap1": None, "zv2": 39.5, "c2": -0.015, "r_ca2": 10.5, "cap2": None, "r_od": 14.0},
            {"name": "L5", "glass": "H-LAK9", "zv1": 45.0, "c1": 0.03, "r_ca1": 8.0, "cap1": None, "zv2": 49.0, "c2": 0.035, "r_ca2": 6.5, "cap2": 6.5, "r_od": 10.5},
        ]
        cal = build_optomech_assembly_profiles(elements_spec)
        self.assertEqual(len(cal["components"]), 12)
        self.assertEqual(cal["meridional_grid_interferences"], [])
        self.assertEqual(cal["barrel_envelope"]["external_threads"], [])
        self.assertTrue(cal["barrel_envelope"]["retaining_ring_threads_only"])
        self.assertEqual(len(cal["thermal_clearance_audit"]), 5)
        for comp in cal["components"]:
            rgb = tuple(round(float(x), 2) for x in comp["color_rgba"][:3])
            self.assertNotEqual(rgb, (1.0, 1.0, 1.0), f"Component {comp['name']} is pure white")

    def test_parse_zmx_utf8_and_utf16le_with_mema_and_flat_lands(self):
        text = _sample_zmx_text()
        with tempfile.TemporaryDirectory() as tmp:
            p_utf8 = Path(tmp) / "lens_u8.zmx"
            p_utf16 = Path(tmp) / "lens_u16.zmx"
            p_utf8.write_text(text, encoding="utf-8")
            p_utf16.write_bytes(text.encode("utf-16"))

            parsed_u8 = parse_zmx_sequential_spec(str(p_utf8))
            parsed_u16 = parse_zmx_sequential_spec(str(p_utf16))
            self.assertEqual(len(parsed_u8["elements_spec"]), 2)
            self.assertEqual(len(parsed_u16["elements_spec"]), 2)
            self.assertEqual(parsed_u8["elements_spec"][0]["r_od"], 15.0)
            self.assertEqual(parsed_u8["elements_spec"][1]["r_od"], 11.0)
            self.assertEqual(parsed_u8["elements_spec"][1]["cap2"], 7.5)
            self.assertEqual(parsed_u16["elements_spec"][0]["glass"], parsed_u8["elements_spec"][0]["glass"])
            self.assertEqual(parsed_u16["elements_spec"][1]["cap2"], 7.5)

    def test_export_solidworks_assembly_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            zmx_path = Path(tmp) / "synth_doublet.zmx"
            cad_dir = Path(tmp) / "cad_out"
            zmx_path.write_text(_sample_zmx_text(), encoding="utf-8")
            res = zemax_export_solidworks_assembly(
                output_dir=str(cad_dir),
                project_name=None,
                zmx_filepath=str(zmx_path),
                dry_run=True,
            )
            self.assertEqual(res["status"], "success")
            self.assertTrue(res["dry_run"])
            self.assertEqual(len(res["planned_files"]), 2)
            self.assertTrue(res["planned_files"][0].endswith(".SLDPRT"))
            self.assertTrue(res["planned_files"][1].endswith(".step"))
            self.assertEqual(res["meridional_grid_interferences"], 0)

    def test_input_validation_and_tool_coverage_contracts(self):
        self.assertIsNone(
            validate_arguments(
                "zemax_export_solidworks_assembly",
                {"barrel_wall_mm": 3.0, "retaining_ring_pitch_mm": 0.5, "dry_run": True},
            )
        )
        self.assertIsNone(
            validate_arguments(
                "zemax_export_prescription_for_cad",
                {"allow_stepped_spacers": True, "od_source": "model", "barrel_radial_clearance_mm": 0.05},
            )
        )
        with self.assertRaises(ValueError):
            validate_arguments("zemax_export_prescription_for_cad", {"od_source": "bogus"})
        with self.assertRaises(ValueError):
            validate_arguments("zemax_export_solidworks_assembly", {"barrel_wall_mm": 0.0})
        with self.assertRaises(ValueError):
            validate_arguments("zemax_export_solidworks_assembly", {"retaining_ring_pitch_mm": -0.2})

        self.assertIn("zemax_export_solidworks_assembly", tools.__all__)
        self.assertIsNone(check_tool_coverage(tools.__all__))


if __name__ == "__main__":
    unittest.main(verbosity=2)
