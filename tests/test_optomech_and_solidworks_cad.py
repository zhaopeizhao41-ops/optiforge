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


class TestCaseDrivenOptomechGates(unittest.TestCase):
    """Offline regression gates codified from the Nikon 16x 5E5G optomechanical audit."""

    @staticmethod
    def _build_stepped_convex_concave_zmx(tight_clearance: bool = False) -> str:
        """Build a synthetic 3-element stepped-OD ZMX with ENPD/FOV/WAVM for ray-envelope audits."""
        # L1: biconvex (S1+, S2- -> BOTH convex, neither should receive flat-land cap)
        # L2: negative meniscus (S3-, S4- -> front concave gets cap, rear convex gets tangent cone)
        # Step down to smaller L3 (S5+, S6+ -> front convex, rear concave)
        l3_diam = "12.0" if tight_clearance else "12.8"
        l3_mema = "12.3" if tight_clearance else "14.5"
        return "\n".join([
            "VERS 241101",
            "ENPD 18.0",
            "WAVM 1 0.4861 1.0",
            "WAVM 2 0.5876 1.0",
            "WAVM 3 0.6563 1.0",
            "YFLN 0.0 3.0 6.0",
            "SURF 0",
            "CURV 0.0",
            "DISZ INF",
            "SURF 1",
            "CURV 0.018",
            "DISZ 7.5",
            "GLAS H-K9L",
            "DIAM 15.6",
            "MEMA 17.5",
            "SURF 2",
            "CURV -0.018",
            "DISZ 2.2",
            "DIAM 15.5",
            "MEMA 17.5",
            "SURF 3",
            "CURV -0.022",
            "DISZ 4.5",
            "GLAS H-ZF4A",
            "DIAM 15.0",
            "MEMA 17.2",
            "SURF 4",
            "CURV -0.008",
            "DISZ 4.0",
            "DIAM 15.0",
            "MEMA 17.2",
            "SURF 5",
            "CURV 0.025",
            "DISZ 5.0",
            "GLAS H-LAK53A",
            f"DIAM {l3_diam}",
            f"MEMA {l3_mema}",
            "SURF 6",
            "CURV 0.040",
            "DISZ 25.0",
            "DIAM 10.5",
            f"MEMA {l3_mema}",
            "SURF 7",
            "CURV 0.0",
            "DISZ 0.0",
            "DIAM 5.5",
        ])

    def test_concave_only_flat_land_and_convex_tangent_cone_seats(self):
        from tools.solidworks_assembly_tools import (
            _seat_profile_points,
            build_optomech_assembly_profiles,
            parse_zmx_sequential_spec,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            zmx_path = os.path.join(tmpdir, "stepped.zmx")
            with open(zmx_path, "w", encoding="utf-8") as fh:
                fh.write(self._build_stepped_convex_concave_zmx(tight_clearance=False))
            spec = parse_zmx_sequential_spec(zmx_path)

        elems = spec["elements_spec"]
        # L1 biconvex: c1 > 0, c2 < 0 -> NEITHER surface gets a flat-land cap
        self.assertGreater(elems[0]["c1"], 0.0)
        self.assertIsNone(elems[0]["cap1"])
        self.assertLess(elems[0]["c2"], 0.0)
        self.assertIsNone(elems[0]["cap2"])

        # L2 front is concave (c1 < 0) -> gets flat-land cap; rear is convex (c2 < 0) -> None
        self.assertLess(elems[1]["c1"], 0.0)
        self.assertIsNotNone(elems[1]["cap1"])
        self.assertLess(elems[1]["c2"], 0.0)
        self.assertIsNone(elems[1]["cap2"])

        # L3 front is convex (c1 > 0) -> None; rear is concave (c2 > 0) -> gets flat-land cap
        self.assertGreater(elems[2]["c1"], 0.0)
        self.assertIsNone(elems[2]["cap1"])
        self.assertGreater(elems[2]["c2"], 0.0)
        self.assertIsNotNone(elems[2]["cap2"])

        convex_seat = _seat_profile_points(0.0, 0.018, None, 15.8, 17.2, "front")
        concave_seat = _seat_profile_points(0.0, -0.022, 15.0, 15.8, 17.2, "front")
        self.assertEqual(convex_seat["seat_type"], "convex_tangent_cone")
        self.assertNotAlmostEqual(convex_seat["z_in"], convex_seat["z_od"], places=3)
        self.assertEqual(concave_seat["seat_type"], "concave_flat_land")
        self.assertAlmostEqual(concave_seat["z_in"], concave_seat["z_od"], places=6)

        prof = build_optomech_assembly_profiles(
            elements_spec=elems,
            ray_envelope=spec.get("ray_envelope"),
            min_ray_clearance_mm=0.25,
        )
        self.assertEqual(prof["meridional_grid_interferences"], [])

    def test_3d_ray_envelope_clearance_and_axial_anti_hangup_gates(self):
        from tools.solidworks_assembly_tools import (
            build_optomech_assembly_profiles,
            parse_zmx_sequential_spec,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            zmx_path = os.path.join(tmpdir, "stepped_clear.zmx")
            with open(zmx_path, "w", encoding="utf-8") as fh:
                fh.write(self._build_stepped_convex_concave_zmx(tight_clearance=False))
            spec = parse_zmx_sequential_spec(zmx_path)

        prof = build_optomech_assembly_profiles(
            elements_spec=spec["elements_spec"],
            ray_envelope=spec.get("ray_envelope"),
            min_ray_clearance_mm=0.25,
        )
        self.assertGreater(len(prof["ray_clearance_audit"]), 0)
        for row in prof["ray_clearance_audit"]:
            self.assertEqual(row["status"], "CLEAR")
            self.assertGreaterEqual(row["min_ray_clearance_mm"], 0.25)

        self.assertGreater(len(prof["axial_tolerance_audit"]), 0)
        for row in prof["axial_tolerance_audit"]:
            self.assertGreater(row["anti_hangup_clearance_mm"], 0.20)

        # Inflating the traced 3D ray-bundle envelope beyond spacer/retainer clearance must trigger the hard gate
        clipped_ray_env = dict(spec["ray_envelope"])
        clipped_ray_env["r_lut"] = [r + 4.0 for r in clipped_ray_env["r_lut"]]
        with self.assertRaises(ValueError):
            build_optomech_assembly_profiles(
                elements_spec=spec["elements_spec"],
                ray_envelope=clipped_ray_env,
                min_ray_clearance_mm=0.25,
            )

        # If the real project artifact exists on disk, verify its restored clear state too
        nikon_zmx = os.path.join(
            REPO_ROOT,
            "output",
            "nikon16x_5e5g_optomech_assembly_test",
            "nikon16x_5e5g_optomech_assembly_test.zmx",
        )
        if os.path.exists(nikon_zmx):
            nikon_spec = parse_zmx_sequential_spec(nikon_zmx)
            nikon_prof = build_optomech_assembly_profiles(
                elements_spec=nikon_spec["elements_spec"],
                ray_envelope=nikon_spec.get("ray_envelope"),
                min_ray_clearance_mm=0.25,
            )
            self.assertEqual(nikon_prof["meridional_grid_interferences"], [])
            for row in nikon_prof["ray_clearance_audit"]:
                self.assertEqual(row["status"], "CLEAR")
                self.assertGreaterEqual(row["min_ray_clearance_mm"], 0.40)
            for row in nikon_prof["axial_tolerance_audit"]:
                self.assertGreaterEqual(row["anti_hangup_clearance_mm"], 0.30)

    def test_zemax_rules_validates_mechanical_mounting_margin_and_rim_et(self):
        from domain.zemax_rules import OpticalRuleCheck

        checker = OpticalRuleCheck()
        # Case 1: Insufficient mechanical mounting margin (< 0.60 mm) -> WARNING
        res_margin = checker.validate_system({
            "efl": 45.0,
            "f_number": 2.25,
            "totr": 60.0,
            "surfaces": [
                {"index": 0, "radius": 0.0, "thickness": 1e10, "material": "", "semi_diameter": 10.0},
                {"index": 1, "radius": 52.0, "thickness": 9.0, "material": "H-FK61", "semi_diameter": 19.2, "mech_semi_diameter": 19.5},
                {"index": 2, "radius": -50.0, "thickness": 40.0, "material": "", "semi_diameter": 19.2, "mech_semi_diameter": 19.5},
                {"index": 3, "radius": 0.0, "thickness": 0.0, "material": "", "semi_diameter": 5.5},
            ],
        })
        margin_rules = [f for f in res_margin["findings"] if f.get("rule") == "Insufficient Mechanical Mounting Margin"]
        self.assertGreaterEqual(len(margin_rules), 1)
        self.assertEqual(margin_rules[0]["level"], "WARNING")

        # Case 2: Excessive mechanical OD causes negative edge thickness at mech rim -> CRITICAL
        res_rim = checker.validate_system({
            "efl": 45.0,
            "f_number": 2.25,
            "totr": 60.0,
            "surfaces": [
                {"index": 0, "radius": 0.0, "thickness": 1e10, "material": "", "semi_diameter": 10.0},
                {"index": 1, "radius": 30.0, "thickness": 3.5, "material": "H-FK61", "semi_diameter": 11.0, "mech_semi_diameter": 16.0},
                {"index": 2, "radius": -30.0, "thickness": 40.0, "material": "", "semi_diameter": 11.0, "mech_semi_diameter": 16.0},
                {"index": 3, "radius": 0.0, "thickness": 0.0, "material": "", "semi_diameter": 5.5},
            ],
        })
        self.assertGreater(res_rim["critical_count"], 0)
        self.assertTrue(any(f.get("level") == "CRITICAL" and f.get("surface") == 1 for f in res_rim["findings"]))


class TestBilingualPureStandardDrawings(unittest.TestCase):
    """Offline verification of pure single-standard separation (GB/T 13323 vs ISO 10110) and zh/en localization."""

    @staticmethod
    def _make_ascii_doublet_session():
        surfaces = [
            (0.0, float("inf"), "", 0.0, 0.0, "", False),
            (40.0, 6.0, "H-K9L", 11.0, 0.0, "AR", True),
            (-32.0, 2.5, "H-ZF4A", 11.0, 0.0, "", False),
            (-95.0, 3.0, "", 11.0, 0.0, "AR", False),
            (35.0, 5.0, "N-LAK9", 10.0, 0.0, "AR", False),
            (-48.0, 36.0, "", 10.0, 0.0, "AR", False),
            (0.0, 0.0, "", 3.5, 0.0, "", False),
        ]
        return _make_mock_session(surfaces, efl=50.0, expd=16.0)

    def test_four_standard_language_combinations(self):
        import re
        import ezdxf
        from tools.cad_export_tools import zemax_export_optical_drawing

        cjk_re = re.compile(r"[\u4e00-\u9fff]")
        combos = [
            ("GB/T 13323", "zh", "GB/T 13323-2009", "gbt13323_"),
            ("GB/T 13323", "en", "GB/T 13323-2009", "gbt13323_"),
            ("ISO 10110", "en", "ISO 10110", "iso10110_"),
            ("ISO 10110", "zh", "ISO 10110", "iso10110_"),
        ]
        for std, lang, expected_std, expected_prefix in combos:
            sess = self._make_ascii_doublet_session()
            with tempfile.TemporaryDirectory() as tmpdir, patch(
                "tools.cad_export_tools.ZOSSession.get_instance", return_value=sess
            ):
                out_dir = os.path.join(tmpdir, f"{std.replace('/', '_')}_{lang}")
                res = zemax_export_optical_drawing(
                    output_dir=out_dir,
                    project_name=None,
                    drawing_standard=std,
                    iso_tolerance_grade="Precision",
                    export_assembly=True,
                    generate_2d_plot=False,
                    export_dxf=True,
                    language=lang,
                )
                self.assertEqual(res["status"], "success", res.get("message"))
                self.assertEqual(res["standard"], expected_std)
                self.assertEqual(res["language"], lang)

                d0 = res["element_drawings"][0]
                asm = res["assembly_drawing"]
                files = os.listdir(out_dir)
                forbidden_prefix = "iso10110_" if expected_prefix == "gbt13323_" else "gbt13323_"
                self.assertTrue(any(f.startswith(expected_prefix) for f in files))
                self.assertFalse(any(f.startswith(forbidden_prefix) for f in files))

                if expected_prefix == "gbt13323_":
                    self.assertIn("gbt_markdown_file", d0)
                    self.assertNotIn("iso_markdown_file", d0)
                else:
                    self.assertIn("iso_markdown_file", d0)
                    self.assertNotIn("gbt_markdown_file", d0)

                el_texts = [e.dxf.text for e in ezdxf.readfile(d0["dxf_drawing_file"]).modelspace().query("TEXT")]
                asm_texts = [e.dxf.text for e in ezdxf.readfile(asm["assembly_dxf_file"]).modelspace().query("TEXT")]
                el_md = Path(d0["markdown_file"]).read_text(encoding="utf-8")
                asm_md = Path(asm["assembly_markdown_file"]).read_text(encoding="utf-8")

                # Blank Company / 单位 value box check
                unit_vals = [
                    e.dxf.text
                    for e in ezdxf.readfile(d0["dxf_drawing_file"]).modelspace().query("TEXT")
                    if 242.0 <= e.dxf.insert[0] <= 292.0 and 37.0 <= e.dxf.insert[1] <= 47.0
                ]
                self.assertEqual(unit_vals, [])

                if lang == "zh":
                    self.assertIn("旧底图总号", el_texts)
                    self.assertNotIn("日底图总号", el_texts)
                    self.assertIn("单位", el_texts)
                else:
                    self.assertIn("Prev. No.", el_texts)
                    self.assertIn("Company", el_texts)
                    for blob_name, blob in (
                        ("el_dxf", "\n".join(el_texts)),
                        ("asm_dxf", "\n".join(asm_texts)),
                        ("el_md", el_md),
                        ("asm_md", asm_md),
                    ):
                        m = cjk_re.search(blob)
                        self.assertIsNone(m, f"CJK character leaked in ({std}, en) {blob_name}: {blob[max(0, m.start()-15):m.end()+15] if m else ''}")

                if std == "ISO 10110":
                    self.assertIn("3(1/0.5)", el_texts)
                    self.assertFalse(any("3/1(0.5)" in t for t in el_texts))
                else:
                    all_blob = "\n".join(el_texts) + "\n" + el_md
                    for mil in ("60-40", "40-20", "20-10"):
                        self.assertNotIn(mil, all_blob)

    def test_validation_accepts_aliases_and_rejects_invalid_values(self):
        for std_ok in ("GB/T 13323-2009", "ISO 10110:2017", "iso10110", "gb"):
            self.assertIsNone(validate_arguments("zemax_export_optical_drawing", {"drawing_standard": std_ok, "language": "zh-CN"}))
        for lang_ok in ("zh", "zh-CN", "en", "en-US"):
            self.assertIsNone(validate_arguments("zemax_export_optical_drawing", {"language": lang_ok}))
        for grade_ok in ("Commercial", "Precision", "High-Precision"):
            self.assertIsNone(validate_arguments("zemax_export_optical_drawing", {"iso_tolerance_grade": grade_ok}))
            self.assertIsNone(validate_arguments("zemax_export_prescription_for_cad", {"tolerance_grade": grade_ok}))
            self.assertIsNone(validate_arguments("zemax_generate_barrel_assembly", {"tolerance_grade": grade_ok}))

        for bad_args in (
            {"language": "fr"},
            {"drawing_standard": "MIL-STD"},
            {"iso_tolerance_grade": "Ultra"},
        ):
            with self.assertRaises(ValueError):
                validate_arguments("zemax_export_optical_drawing", bad_args)
        with self.assertRaises(ValueError):
            validate_arguments("zemax_generate_barrel_assembly", {"tolerance_grade": "Ultra"})


class TestMechanicalStandardsUpgrades(unittest.TestCase):
    """Offline tests for Bayar athermalization, Yoder contact stress, ISO 286 fits, and mounts."""

    def test_bayar_elastomer_thickness_formula(self):
        res = compute_thermal_radial_clearance(
            od_mm=39.0,
            glass="N-BK7",
            barrel_material="6061-T6",
            elastomer_tce_ppm_per_k=270.0,
        )
        expected_te = 0.5 * 39.0 * (23.1 - 7.1) / (270.0 - 23.1)
        self.assertAlmostEqual(res["athermal_elastomer_thickness_mm"], expected_te, delta=0.005)

    def test_yoder_contact_stress_and_caf2_cone_recommendation(self):
        from tools.mechanical_tools import compute_retaining_preload_and_contact_stress

        res = compute_retaining_preload_and_contact_stress(
            od_mm=30.0,
            center_thickness_mm=6.0,
            radius_mm=50.0,
            glass="CaF2",
            barrel_material="6061-T6",
        )
        self.assertLess(res["tangent_contact_mpa"], res["sharp_contact_mpa"] / 3.0)
        self.assertEqual(res["recommended_seat_type"], "tangent_conical")
        self.assertGreater(res["retainer_torque_nm"], 0.0)

    def test_barrel_assembly_iso286_fits_and_mounts_and_profile_speed(self):
        import time
        from tools.mechanical_tools import zemax_generate_mount_interface

        sess = _make_meniscus_plus_doublet_session()
        expected_fits = {
            "Commercial": "H7/f7",
            "Precision": "H7/g6",
            "High-Precision": "H6/g5",
        }
        with patch("tools.mechanical_tools.ZOSSession.get_instance", return_value=sess):
            for grade, fit in expected_fits.items():
                res = zemax_generate_barrel_assembly(first_surface=2, last_surface=6, tolerance_grade=grade)
                self.assertEqual(res["status"], "success", res.get("message"))
                self.assertEqual(res["iso286_fit"], fit)
                self.assertTrue(all("seat_recommendation" in el for el in res["elements"]))

            for mnt in ("CS-mount", "M25x0.75", "M26x0.706", "M27x0.75", "M42x0.75", "M42x1"):
                mres = zemax_generate_mount_interface(mount_surface=6, interface_type=mnt)
                self.assertEqual(mres["status"], "success", mres.get("message"))
                self.assertIn("standard_family", mres)

        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.cad_export_tools.ZOSSession.get_instance", return_value=sess
        ):
            rx_path = os.path.join(tmp, "rx_hp.json")
            presc = zemax_export_prescription_for_cad(
                project_name=None,
                output_filepath=rx_path,
                allow_stepped_spacers=True,
                tolerance_grade="High-Precision",
            )
            self.assertEqual(presc["status"], "success", presc.get("message"))
            self.assertEqual(presc["barrel_specification"]["barrel_fit"], "H6/g5")
            self.assertIn("thread_spec", presc["retaining_ring"])
            self.assertIn("spanner_slots", presc["retaining_ring"])

        elements_spec = [
            {"name": "L1", "glass": "H-ZLAF50D", "zv1": 0.0, "c1": 0.02, "r_ca1": 10.5, "cap1": None, "zv2": 5.5, "c2": -0.01, "r_ca2": 10.5, "cap2": None, "r_od": 13.0},
            {"name": "L2", "glass": "H-FK61", "zv1": 11.0, "c1": 0.012, "r_ca1": 15.0, "cap1": None, "zv2": 18.0, "c2": -0.018, "r_ca2": 15.0, "cap2": None, "r_od": 19.5},
            {"name": "L3", "glass": "H-ZF4A", "zv1": 24.0, "c1": -0.025, "r_ca1": 12.0, "cap1": 12.0, "zv2": 28.0, "c2": 0.02, "r_ca2": 11.5, "cap2": 11.5, "r_od": 16.0},
            {"name": "L4", "glass": "H-K9L", "zv1": 34.0, "c1": 0.022, "r_ca1": 11.0, "cap1": None, "zv2": 39.5, "c2": -0.015, "r_ca2": 10.5, "cap2": None, "r_od": 14.0},
            {"name": "L5", "glass": "H-LAK9", "zv1": 45.0, "c1": 0.03, "r_ca1": 8.0, "cap1": None, "zv2": 49.0, "c2": 0.035, "r_ca2": 6.5, "cap2": 6.5, "r_od": 10.5},
        ]
        t0 = time.perf_counter()
        prof = build_optomech_assembly_profiles(elements_spec)
        dt = time.perf_counter() - t0
        self.assertEqual(len(prof["components"]), 12)
        self.assertLess(dt, 5.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
