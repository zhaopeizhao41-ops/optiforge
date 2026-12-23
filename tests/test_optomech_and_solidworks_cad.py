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

    def test_full_sphere_diam_equals_mema_and_shallow_step_guard(self):
        from domain.zemax_rules import OpticalRuleCheck
        from tools.solidworks_assembly_tools import parse_zmx_sequential_spec

        # 1. Shallow concave face (R=+250 mm, step < 0.12 mm) + convex DIAM == MEMA must keep full sphere (cap=None, no OD inflation)
        zmx_shallow = "\n".join([
            "VERS 241101",
            "ENPD 16.0",
            "WAVM 1 0.5876 1.0",
            "YFLN 0.0 4.0",
            "SURF 0",
            "CURV 0.0",
            "DISZ INF",
            "SURF 1",
            "STOP",
            "CURV 0.0",
            "DISZ 30.0",
            "DIAM 8.0",
            "SURF 2",
            "CURV 0.020",
            "DISZ 6.0",
            "GLAS H-K9L",
            "DIAM 15.0",
            "MEMA 15.0",
            "SURF 3",
            "CURV 0.004",
            "DISZ 35.0",
            "DIAM 13.0",
            "MEMA 15.0",
            "SURF 4",
            "CURV 0.0",
            "DISZ 0.0",
            "DIAM 4.0",
        ])
        with tempfile.TemporaryDirectory() as tmpdir:
            p = os.path.join(tmpdir, "shallow.zmx")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(zmx_shallow)
            spec = parse_zmx_sequential_spec(p)
        el = spec["elements_spec"][0]
        self.assertEqual(el["r_od"], 15.0)
        self.assertIsNone(el["cap1"])
        self.assertIsNone(el["cap2"])
        self.assertLess(el["r_ca1"], el["r_od"])

        # 2. Convex surface with semi_diameter == mech_semi_diameter should not emit false insufficient-margin warning
        checker = OpticalRuleCheck()
        res_ok = checker.validate_system({
            "efl": 45.0,
            "f_number": 2.25,
            "totr": 60.0,
            "surfaces": [
                {"index": 0, "radius": 0.0, "thickness": 1e10, "material": "", "semi_diameter": 10.0},
                {"index": 1, "radius": 52.0, "thickness": 9.0, "material": "H-FK61", "semi_diameter": 19.5, "mech_semi_diameter": 19.5},
                {"index": 2, "radius": -50.0, "thickness": 40.0, "material": "", "semi_diameter": 19.5, "mech_semi_diameter": 19.5},
                {"index": 3, "radius": 0.0, "thickness": 0.0, "material": "", "semi_diameter": 5.5},
            ],
        })
        self.assertFalse(any(f.get("rule") == "Insufficient Mechanical Mounting Margin" for f in res_ok["findings"]))

    def test_integral_rear_barrel_shoulder_vs_bidirectional_retainer(self):
        from tools.solidworks_assembly_tools import (
            build_optomech_assembly_profiles,
            parse_zmx_sequential_spec,
        )

        # 1. Monotonic OD stack with shallow full-arc rear surface (c2 > 0, cap2=None)
        zmx_monotonic = "\n".join([
            "VERS 241101",
            "ENPD 16.0",
            "WAVM 1 0.5876 1.0",
            "YFLN 0.0 4.0",
            "SURF 0",
            "CURV 0.0",
            "DISZ INF",
            "SURF 1",
            "STOP",
            "CURV 0.0",
            "DISZ 30.0",
            "DIAM 8.0",
            "SURF 2",
            "CURV 0.020",
            "DISZ 7.0",
            "GLAS H-K9L",
            "DIAM 14.0",
            "MEMA 16.0",
            "SURF 3",
            "CURV -0.015",
            "DISZ 3.0",
            "DIAM 13.5",
            "MEMA 16.0",
            "SURF 4",
            "CURV 0.025",
            "DISZ 5.0",
            "GLAS H-LAK53A",
            "DIAM 9.5",
            "MEMA 11.5",
            "SURF 5",
            "CURV 0.004",
            "DISZ 25.0",
            "DIAM 9.0",
            "MEMA 11.5",
            "SURF 6",
            "CURV 0.0",
            "DISZ 0.0",
            "DIAM 4.0",
        ])
        with tempfile.TemporaryDirectory() as tmpdir:
            p_mono = os.path.join(tmpdir, "mono.zmx")
            with open(p_mono, "w", encoding="utf-8") as fh:
                fh.write(zmx_monotonic)
            spec = parse_zmx_sequential_spec(p_mono)

        # auto selects integral_shoulder -> 2*2 + 1 = 5 components, 0 RR2, undercut clears rear rim
        prof_auto = build_optomech_assembly_profiles(
            spec["elements_spec"],
            ray_envelope=spec.get("ray_envelope"),
            min_ray_clearance_mm=0.25,
            check_grid_res_mm=0.015,
        )
        self.assertEqual(len(prof_auto["components"]), 5)
        self.assertEqual(prof_auto["barrel_envelope"]["rear_retention_mode"], "integral_shoulder")
        self.assertEqual(prof_auto["barrel_envelope"]["retaining_ring_count"], 1)
        retainers = [c for c in prof_auto["components"] if c["category"] == "retainer"]
        self.assertEqual(len(retainers), 1)
        self.assertTrue(retainers[0]["name"].startswith("RR1_"))
        sh = prof_auto["barrel_envelope"]["rear_datum_shoulder"]
        self.assertIsNotNone(sh)
        self.assertEqual(sh["seat_type"], "integral_shoulder_matched_cone")
        self.assertGreater(sh["undercut_z_span_mm"][1], spec["components"][-1]["z_max_mm"] if "components" in spec else sh["z_seat_od_mm"])
        self.assertEqual(prof_auto["meridional_grid_interferences"], [])
        barrel_rc = [r for r in prof_auto["ray_clearance_audit"] if r["component"].startswith("BARREL_")][0]
        self.assertEqual(barrel_rc["status"], "CLEAR")
        self.assertGreaterEqual(barrel_rc["min_ray_clearance_mm"], 0.25)

        # explicit threaded_retainer -> 2*2 + 2 = 6 components with RR2
        prof_rr2 = build_optomech_assembly_profiles(
            spec["elements_spec"],
            ray_envelope=spec.get("ray_envelope"),
            min_ray_clearance_mm=0.25,
            rear_retainer_mode="threaded_retainer",
        )
        self.assertEqual(len(prof_rr2["components"]), 6)
        self.assertEqual(prof_rr2["barrel_envelope"]["rear_retention_mode"], "threaded_retainer")
        self.assertEqual(prof_rr2["barrel_envelope"]["retaining_ring_count"], 2)
        self.assertIsNone(prof_rr2["barrel_envelope"]["rear_datum_shoulder"])

        # 2. Non-monotonic bulged stack (L1=13.0 < L2=19.5 > L3=10.5) must fall back to threaded_retainer
        bulged_elems = [
            {"name": "L1", "glass": "H-ZLAF50D", "zv1": 0.0, "c1": 0.02, "r_ca1": 10.5, "cap1": None, "zv2": 5.5, "c2": -0.01, "r_ca2": 10.5, "cap2": None, "r_od": 13.0},
            {"name": "L2", "glass": "H-FK61", "zv1": 11.0, "c1": 0.012, "r_ca1": 15.0, "cap1": None, "zv2": 18.0, "c2": -0.018, "r_ca2": 15.0, "cap2": None, "r_od": 19.5},
            {"name": "L3", "glass": "H-LAK9", "zv1": 24.0, "c1": 0.025, "r_ca1": 8.0, "cap1": None, "zv2": 28.0, "c2": -0.015, "r_ca2": 7.5, "cap2": None, "r_od": 10.5},
        ]
        prof_bulged = build_optomech_assembly_profiles(bulged_elems)
        self.assertEqual(prof_bulged["barrel_envelope"]["rear_retention_mode"], "threaded_retainer")
        self.assertEqual(len(prof_bulged["components"]), 8)
        with self.assertRaises(ValueError):
            build_optomech_assembly_profiles(bulged_elems, rear_retainer_mode="integral_shoulder")

        # 3. Real Nikon 5E5G artifact on disk auto-selects 11-body integral rear shoulder
        nikon_zmx = os.path.join(
            REPO_ROOT,
            "output",
            "nikon16x_5e5g_optomech_assembly_test",
            "nikon16x_5e5g_optomech_assembly_test.zmx",
        )
        if os.path.exists(nikon_zmx):
            nspec = parse_zmx_sequential_spec(nikon_zmx)
            nprof = build_optomech_assembly_profiles(
                nspec["elements_spec"],
                ray_envelope=nspec.get("ray_envelope"),
                min_ray_clearance_mm=0.25,
                check_grid_res_mm=0.015,
            )
            self.assertEqual(len(nprof["components"]), 11)
            self.assertEqual(nprof["barrel_envelope"]["rear_retention_mode"], "integral_shoulder")
            self.assertEqual(nprof["barrel_envelope"]["retaining_ring_count"], 1)
            self.assertEqual(nprof["meridional_grid_interferences"], [])
            for row in nprof["ray_clearance_audit"]:
                self.assertEqual(row["status"], "CLEAR")

        # 4. Validation contract for rear_retainer_mode
        self.assertIsNone(validate_arguments("zemax_export_solidworks_assembly", {"rear_retainer_mode": "integral_shoulder"}))
        with self.assertRaises(ValueError):
            validate_arguments("zemax_export_solidworks_assembly", {"rear_retainer_mode": "bogus"})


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


class TestSubgroupAndRearDropinUpgrades(unittest.TestCase):
    """Offline regression gates codified from nikon16x_830nm_scan_relay_v5 optomechanical refactoring."""

    @staticmethod
    def _build_two_group_relay_with_paraxial_zmx() -> str:
        # Synthetic two-group relay (SL S2..S8 + TL S10..S12 + trailing PARAXIAL S14)
        return "\n".join([
            "VERS 231205",
            "ENPD 4.0",
            "FTYP 0 0 2 3 0 0 0 2",
            "XFLN 0.0 0.0",
            "YFLN 0.0 8.0",
            "WAVM 1 0.81 1",
            "WAVM 2 0.83 2",
            "WAVM 3 0.85 1",
            "WAVM 4 0.55 1",
            "WAVM 5 0.55 1",
            "SURF 0",
            "CURV 0.0",
            "DISZ INF",
            "SURF 1",
            "STOP",
            "CURV 0.0",
            "DISZ 18.0",
            "DIAM 2.5",
            "SURF 2",
            "CURV 0.0459",
            "DISZ 5.2",
            "GLAS H-ZF10",
            "DIAM 6.5",
            "MEMA 6.5",
            "SURF 3",
            "CURV 0.0859",
            "DISZ 5.1",
            "DIAM 6.5",
            "MEMA 6.5",
            "SURF 4",
            "CURV 0.0358",
            "DISZ 10.0",
            "GLAS H-ZPK1A",
            "DIAM 9.25",
            "MEMA 9.25",
            "SURF 5",
            "CURV -0.0621",
            "DISZ 0.6",
            "DIAM 9.25",
            "MEMA 9.25",
            "SURF 6",
            "CURV 0.0602",
            "DISZ 8.2",
            "GLAS H-ZK9B",
            "DIAM 9.25",
            "MEMA 9.25",
            "SURF 7",
            "CURV -0.0735",
            "DISZ 7.7",
            "GLAS S-NBH58",
            "DIAM 9.25",
            "MEMA 9.25",
            "SURF 8",
            "CURV 0.0796",
            "DISZ 6.0",
            "DIAM 5.25",
            "MEMA 9.25",
            "SURF 9",
            "CURV 0.0",
            "DISZ 90.0",
            "DIAM 3.5",
            "SURF 10",
            "CURV 0.0069",
            "DISZ 17.3",
            "GLAS H-ZF12",
            "DIAM 16.0",
            "MEMA 16.0",
            "SURF 11",
            "CURV 0.0204",
            "DISZ 7.0",
            "GLAS H-BAK4",
            "DIAM 16.0",
            "MEMA 16.0",
            "SURF 12",
            "CURV -0.0169",
            "DISZ 90.0",
            "DIAM 16.0",
            "MEMA 16.0",
            "SURF 13",
            "CURV 0.0",
            "DISZ 1.0",
            "DIAM 10.0",
            "SURF 14",
            "TYPE PARAXIAL",
            "CURV 0.0",
            "DISZ 12.5",
            "DIAM 10.0",
            "SURF 15",
            "CURV 0.0",
            "DISZ 0.0",
            "DIAM 0.5",
        ]) + "\n"

    def test_ftyp_wavelength_filter_mema_preservation_and_trailing_paraxial(self):
        from tools.solidworks_assembly_tools import _parse_zmx_raw_tables

        txt = self._build_two_group_relay_with_paraxial_zmx()
        hdr = _parse_zmx_raw_tables(txt)
        self.assertEqual(hdr["wavelengths_um"], [0.81, 0.83, 0.85])
        self.assertEqual(hdr["yfln"], [0.0, 8.0])

        with tempfile.TemporaryDirectory() as tmp:
            zp = Path(tmp) / "relay.zmx"
            zp.write_text(txt, encoding="utf-8")

            # Full system trace ignores trailing PARAXIAL and preserves exact MEMA ODs (6.5, 9.25, 9.25, 16.0)
            spec_all = parse_zmx_sequential_spec(str(zp))
            self.assertEqual(spec_all["ray_envelope"]["source"], "exact_3d_raytrace")
            self.assertEqual([e["r_od"] for e in spec_all["elements_spec"]], [6.5, 9.25, 9.25, 16.0])

            # SL subgroup (S2..S9) with split_cemented=True -> 4 glass bodies, 2 spacers, integral_front_shoulder + RR2
            spec_sl = parse_zmx_sequential_spec(str(zp), first_surface=2, last_surface=9, split_cemented=True)
            self.assertEqual(spec_sl["ray_envelope"]["source"], "exact_3d_raytrace")
            self.assertEqual(len(spec_sl["elements_spec"]), 4)
            self.assertEqual([e["r_od"] for e in spec_sl["elements_spec"]], [6.5, 9.25, 9.25, 9.25])
            self.assertTrue(spec_sl["elements_spec"][2]["cemented_after"])
            self.assertFalse(spec_sl["elements_spec"][3]["cemented_after"])

            prof_sl = build_optomech_assembly_profiles(
                spec_sl["elements_spec"],
                ray_envelope=spec_sl["ray_envelope"],
                min_ray_clearance_mm=0.25,
                check_grid_res_mm=0.015,
            )
            self.assertEqual(prof_sl["meridional_grid_interferences"], [])
            self.assertEqual(prof_sl["barrel_envelope"]["rear_retention_mode"], "integral_front_shoulder")
            self.assertEqual(prof_sl["barrel_envelope"]["retaining_ring_count"], 1)
            self.assertIsNotNone(prof_sl["barrel_envelope"]["front_datum_shoulder"])
            self.assertEqual(prof_sl["barrel_envelope"]["external_threads"], [])
            spacers = [c for c in prof_sl["components"] if c["category"] == "spacer"]
            self.assertEqual(len(spacers), 2)
            retainers = [c for c in prof_sl["components"] if c["category"] == "retainer"]
            self.assertEqual(len(retainers), 1)
            self.assertTrue(retainers[0]["name"].startswith("RR2_"))

            # TL subgroup (S10..S13) with split_cemented=True -> 2 glass bodies, 0 spacers, integral_shoulder + RR1
            spec_tl = parse_zmx_sequential_spec(str(zp), first_surface=10, last_surface=13, split_cemented=True)
            self.assertEqual(spec_tl["ray_envelope"]["source"], "exact_3d_raytrace")
            self.assertEqual(len(spec_tl["elements_spec"]), 2)
            self.assertAlmostEqual(spec_tl["elements_spec"][0]["zv1"], 0.0, places=5)
            prof_tl = build_optomech_assembly_profiles(
                spec_tl["elements_spec"],
                ray_envelope=spec_tl["ray_envelope"],
                min_ray_clearance_mm=0.25,
                check_grid_res_mm=0.015,
            )
            self.assertEqual(prof_tl["meridional_grid_interferences"], [])
            self.assertEqual([c for c in prof_tl["components"] if c["category"] == "spacer"], [])
            self.assertEqual(prof_tl["barrel_envelope"]["rear_retention_mode"], "integral_shoulder")

            # Validation accepts new parameters
            self.assertIsNone(
                validate_arguments(
                    "zemax_export_solidworks_assembly",
                    {"rear_retainer_mode": "integral_front_shoulder", "first_surface": 2, "last_surface": 7, "split_cemented": True},
                )
            )

    def test_tangent_cone_form_e_no_reverse_hook_and_gbt3_thread_undercuts(self):
        from tools.solidworks_assembly_tools import (
            build_optomech_assembly_profiles,
            parse_zmx_sequential_spec,
        )

        txt = self._build_two_group_relay_with_paraxial_zmx()
        with tempfile.TemporaryDirectory() as tmp:
            zp = Path(tmp) / "relay.zmx"
            zp.write_text(txt, encoding="utf-8")

            # SL subgroup (S2..S9): rear drop-in, convex L1 front -> Form E pure radial relief + rear GB/T 3 undercut
            spec_sl = parse_zmx_sequential_spec(str(zp), first_surface=2, last_surface=9, split_cemented=True)
            prof_sl = build_optomech_assembly_profiles(
                spec_sl["elements_spec"],
                ray_envelope=spec_sl["ray_envelope"],
                min_ray_clearance_mm=0.25,
                check_grid_res_mm=0.015,
            )
            self.assertEqual(prof_sl["meridional_grid_interferences"], [])
            env_sl = prof_sl["barrel_envelope"]
            self.assertFalse(env_sl["radial_set_screws_on_glass"])
            f_sh = env_sl["front_datum_shoulder"]
            self.assertEqual(f_sh["undercut_form"], "DIN_509_Form_E_radial")
            self.assertFalse(f_sh["axial_reentrant_hook"])
            self.assertAlmostEqual(f_sh["undercut_z_span_mm"][0], f_sh["z_seat_od_mm"], places=4)
            r_uc_sl = env_sl["rear_thread_undercut"]
            self.assertEqual(r_uc_sl["standard"], "GB/T 3")
            self.assertGreaterEqual(r_uc_sl["width_mm"], 1.25)

            # TL subgroup (S10..S13): front drop-in, convex rear S12 -> Form E pure radial relief + front GB/T 3 undercut
            spec_tl = parse_zmx_sequential_spec(str(zp), first_surface=10, last_surface=13, split_cemented=True)
            prof_tl = build_optomech_assembly_profiles(
                spec_tl["elements_spec"],
                ray_envelope=spec_tl["ray_envelope"],
                min_ray_clearance_mm=0.25,
                check_grid_res_mm=0.015,
            )
            self.assertEqual(prof_tl["meridional_grid_interferences"], [])
            env_tl = prof_tl["barrel_envelope"]
            self.assertFalse(env_tl["radial_set_screws_on_glass"])
            r_sh = env_tl["rear_datum_shoulder"]
            self.assertEqual(r_sh["undercut_form"], "DIN_509_Form_E_radial")
            self.assertFalse(r_sh["axial_reentrant_hook"])
            self.assertAlmostEqual(r_sh["undercut_z_span_mm"][1], r_sh["z_seat_od_mm"], places=4)
            f_uc_tl = env_tl["front_thread_undercut"]
            self.assertEqual(f_uc_tl["standard"], "GB/T 3")
            self.assertGreaterEqual(f_uc_tl["width_mm"], 1.25)

    def test_dxf_smart_leader_vertical_dim_and_collision_audit_gate(self):
        import ezdxf
        from ezdxf import bbox as ezbbox
        from ezdxf.enums import TextEntityAlignment
        from tests.dxf_audit_helpers import audit_dxf_drawing_collisions
        from tools.cad_export_tools import (
            _draw_dxf_balloon,
            _draw_dxf_leader,
            _draw_dxf_metal_hatch,
            _draw_dxf_technical_notes,
            _draw_dxf_vertical_od_dim,
            _postprocess_dxf_anti_collision,
            _render_dxf_to_png,
            _setup_gbt13323_dxf_document,
        )

        with tempfile.TemporaryDirectory() as tmp:
            # 1. Synthetic bad DXF reproducing all 8 defect types -> must FAIL
            bad_path = os.path.join(tmp, "bad_defects.dxf")
            doc_b, msp_b = _setup_gbt13323_dxf_document(language="zh")
            # Defect A: short 8mm shoulder with long Chinese text
            msp_b.add_line((150.0, 120.0), (140.0, 130.0), dxfattribs={"layer": "4_LEADER"})
            msp_b.add_line((140.0, 130.0), (132.0, 130.0), dxfattribs={"layer": "4_LEADER"})
            msp_b.add_text("S2 切向锥面 Φ11.3~12.1", dxfattribs={"height": 2.4, "style": "HZ_STYLE", "layer": "6_TEXT"}).set_placement(
                (139.0, 130.7), align=TextEntityAlignment.BOTTOM_RIGHT
            )
            # Defect B: text crossing 0_VISIBLE contour
            msp_b.add_line((180.0, 140.0), (210.0, 140.0), dxfattribs={"layer": "0_VISIBLE"})
            msp_b.add_text("Φ22.000", dxfattribs={"height": 2.5, "style": "GB_NUM", "layer": "6_TEXT"}).set_placement(
                (190.0, 139.0), align=TextEntityAlignment.BOTTOM_LEFT
            )
            # Defect C: text crossing 1_TABLE border
            msp_b.add_line((100.0, 160.0), (100.0, 195.0), dxfattribs={"layer": "1_TABLE"})
            msp_b.add_text("DIN 509 越界文本", dxfattribs={"height": 2.5, "style": "HZ_STYLE", "layer": "6_TEXT"}).set_placement(
                (94.0, 175.0), align=TextEntityAlignment.BOTTOM_LEFT
            )
            # Defect D: 3_AXIS centerline crossing horizontal text
            msp_b.add_line((130.0, 90.0), (200.0, 90.0), dxfattribs={"layer": "3_AXIS"})
            msp_b.add_text("Φ11.4", dxfattribs={"height": 2.5, "style": "GB_NUM", "layer": "6_TEXT"}).set_placement(
                (160.0, 89.0), align=TextEntityAlignment.BOTTOM_LEFT
            )
            # Defect E: note touching left centering tick at X=28.5, Y=105.0
            msp_b.add_text("1、压圈锁紧", dxfattribs={"height": 2.5, "style": "HZ_STYLE", "layer": "6_TEXT"}).set_placement(
                (28.0, 105.0), align=TextEntityAlignment.MIDDLE_LEFT
            )
            # Defect F: illegal ANSI31 hatch angle=45.0 (renders vertical 90 deg lines)
            h_bad = msp_b.add_hatch(color=4, dxfattribs={"layer": "4_HATCH"})
            h_bad.set_pattern_fill("ANSI31", scale=1.4, angle=45.0)
            h_bad.paths.add_polyline_path([(220.0, 160.0), (240.0, 160.0), (240.0, 170.0), (220.0, 170.0)], is_closed=True)
            # Defect G: crossing balloon leaders + crossing horizontal dimension span line
            msp_b.add_line((130.0, 75.0), (190.0, 75.0), dxfattribs={"layer": "5_DIMENSION", "color": 3})
            _draw_dxf_balloon(msp_b, (150.0, 68.0), 1, (170.0, 85.0))
            _draw_dxf_balloon(msp_b, (170.0, 68.0), 2, (150.0, 85.0))
            # Defect H: non-production revision/chatter note
            msp_b.add_text("已取消 L1 无用径向胶孔（做法B）", dxfattribs={"height": 2.5, "style": "HZ_STYLE", "layer": "6_TEXT"}).set_placement(
                (40.0, 75.0), align=TextEntityAlignment.BOTTOM_LEFT
            )
            doc_b.saveas(bad_path)
            res_bad = audit_dxf_drawing_collisions(bad_path)
            self.assertEqual(res_bad["status"], "fail")
            found_types = {it["type"] for it in res_bad["issues"]}
            self.assertEqual(
                found_types,
                {
                    "leader_shoulder_overhang",
                    "contour_collision",
                    "table_collision",
                    "axis_cross",
                    "centering_tick_collision",
                    "invalid_hatch_angle",
                    "balloon_leader_cross",
                    "unprofessional_note_chatter",
                },
            )

            # 2. Clean DXF using upgraded helpers + anti-collision postprocessor -> must PASS
            clean_path = os.path.join(tmp, "clean.dxf")
            doc_c, msp_c = _setup_gbt13323_dxf_document(language="zh")
            _draw_dxf_leader(
                msp_c,
                tip=(160.0, 125.0),
                angle_deg=235.0,
                length=16.0,
                shoulder_len=8.0,
                text_upper="S2 切向锥面 Φ11.3~12.1",
                text_lower="DIN 509 E型槽 Φ13.36",
            )
            _draw_dxf_vertical_od_dim(
                msp_c,
                x_top=165.0,
                x_bot=165.0,
                y_bot=120.0,
                y_top=134.0,
                x_dim=155.0,
                od_main="Φ13.012 H6",
                od_tol="+0.011/0",
            )
            _draw_dxf_technical_notes(msp_c, ["1、全部锐边倒钝；", "2、内孔一次装夹车削。"], x=28.5, y_top=108.0)
            _draw_dxf_metal_hatch(msp_c, [(220.0, 160.0), (240.0, 160.0), (240.0, 170.0), (220.0, 170.0)], angle_deg=45.0, scale=1.5)
            msp_c.add_line((140.0, 72.0), (210.0, 72.0), dxfattribs={"layer": "5_DIMENSION", "color": 3})
            _draw_dxf_balloon(msp_c, (150.0, 82.0), 1, (150.0, 95.0))
            _draw_dxf_balloon(msp_c, (170.0, 82.0), 2, (170.0, 95.0))
            msp_c.add_line((140.0, 88.0), (220.0, 88.0), dxfattribs={"layer": "3_AXIS"})
            msp_c.add_text("Φ11.4", dxfattribs={"height": 2.5, "style": "GB_NUM", "layer": "6_TEXT"}).set_placement(
                (175.0, 87.0), align=TextEntityAlignment.BOTTOM_LEFT
            )
            _postprocess_dxf_anti_collision(doc_c)
            doc_c.saveas(clean_path)

            res_clean = audit_dxf_drawing_collisions(clean_path)
            self.assertEqual(res_clean["issue_count"], 0, msg=res_clean["issues"])
            self.assertEqual(res_clean["status"], "pass")

            # Verify TrueTypeSafe rendering renders "配" without filled black counter
            import numpy as np
            from PIL import Image
            glyph_dxf = os.path.join(tmp, "glyph_pei.dxf")
            glyph_png = os.path.join(tmp, "glyph_pei.png")
            doc_g = ezdxf.new("R2010")
            doc_g.styles.add("GB_SONG", font="STSONG.TTF")
            doc_g.modelspace().add_text("配", dxfattribs={"height": 20.0, "style": "GB_SONG", "layer": "0"}).set_placement(
                (148.0, 105.0), align=TextEntityAlignment.MIDDLE_CENTER
            )
            doc_g.saveas(glyph_dxf)
            self.assertTrue(_render_dxf_to_png(glyph_dxf, glyph_png, dpi=150))
            arr = np.asarray(Image.open(glyph_png).convert("L"))
            dark = arr < 128
            ys, xs = np.where(dark)
            self.assertGreater(len(ys), 50)
            crop = dark[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
            # Upper-left "酉" interior box should stay mostly open white (< 0.45 ink density)
            h_c, w_c = crop.shape
            you_inner = crop[int(0.20 * h_c) : int(0.65 * h_c), int(0.10 * w_c) : int(0.45 * w_c)]
            self.assertLess(float(you_inner.mean()), 0.45)

            # Verify tight-span vertical dim separated tolerance above y_top=134.0
            for ent in doc_c.modelspace():
                if ent.dxftype() == "TEXT":
                    eb = ezbbox.extents([ent], fast=False)
                    if ent.dxf.text == "Φ13.012 H6":
                        self.assertGreaterEqual(eb.extmin.y, 120.0)
                        self.assertLessEqual(eb.extmax.y, 134.0)
                    elif ent.dxf.text == "+0.011":
                        self.assertGreater(eb.extmin.y, 134.0)

        # 3. Regression sweep over delivered optomech project drawings (if present)
        for proj_dxfs in (
            Path(REPO_ROOT) / "output" / "nikon16x_830nm_scan_relay_v5_optomech" / "drawings",
            Path(REPO_ROOT) / "output" / "nikon16x_5e5g_optomech_assembly_test" / "drawings",
        ):
            if proj_dxfs.is_dir():
                for dp in sorted(proj_dxfs.glob("*/*.dxf")):
                    res = audit_dxf_drawing_collisions(str(dp))
                    self.assertEqual(res["issue_count"], 0, msg=f"{proj_dxfs.parent.name}/{dp.name}: {res['issues']}")

    def test_mechanical_drawing_template_and_extended_collision_gates(self):
        from ezdxf.enums import TextEntityAlignment
        from tests.dxf_audit_helpers import audit_dxf_drawing_collisions
        from tools.cad_export_tools import (
            _draw_dxf_leader,
            _draw_dxf_linear_dim_gbt,
            _draw_dxf_radial_dim_gbt,
            _draw_dxf_roughness_symbol,
            _draw_dxf_title_block,
            _setup_gbt13323_dxf_document,
        )

        with tempfile.TemporaryDirectory() as tmp:
            # 1. Clean mechanical drawing uses Ra 3.2 and '材料' header -> PASS
            mech_ok = os.path.join(tmp, "SL20-M99.dxf")
            doc_ok, msp_ok = _setup_gbt13323_dxf_document(language="zh", drawing_kind="mechanical")
            _draw_dxf_title_block(
                msp_ok,
                {
                    "title_name": "测试压圈",
                    "title_code": "SL20-M99",
                    "material": "6061-T6",
                    "drawing_kind": "mechanical",
                },
                is_assembly=False,
            )
            doc_ok.saveas(mech_ok)
            texts_ok = [e.dxf.text for e in msp_ok if e.dxftype() == "TEXT"]
            self.assertIn("3.2", texts_ok)
            self.assertIn("材料", texts_ok)
            self.assertNotIn("光学材料", texts_ok)
            res_ok = audit_dxf_drawing_collisions(mech_ok)
            self.assertEqual(res_ok["issue_count"], 0, msg=res_ok["issues"])

            # 2. Bad mechanical DXF with optical '0.05', '光学材料', callout/dim crossing,
            #    crossing R* lines, and roughness/leader collision -> FAIL all 4 new gates
            mech_bad = os.path.join(tmp, "SL20-M98.dxf")
            doc_b, msp_b = _setup_gbt13323_dxf_document(language="zh", drawing_kind="optical")
            _draw_dxf_title_block(
                msp_b,
                {"title_name": "SL20 主镜筒", "title_code": "SL20-M98", "material": "6061-T6"},
                is_assembly=False,
            )
            _draw_dxf_linear_dim_gbt(msp_b, (130.0, 140.0), (190.0, 140.0), y_dim=155.0, text="60.00")
            _draw_dxf_leader(msp_b, tip=(160.0, 140.0), angle_deg=70.0, length=26.0, shoulder_len=14.0, text_upper="4×M2.5")
            _draw_dxf_roughness_symbol(msp_b, tip=(164.0, 142.0), value_text="1.6", scale=1.1, text_layer="6_TEXT")
            _draw_dxf_radial_dim_gbt(msp_b, (150.0, 120.0), (195.0, 105.0), "R45.000", ext_past_surf=0.0, center_dist_cap=40.0)
            _draw_dxf_radial_dim_gbt(msp_b, (150.0, 105.0), (195.0, 125.0), "R42.000", ext_past_surf=0.0, center_dist_cap=40.0)
            doc_b.saveas(mech_bad)
            res_b = audit_dxf_drawing_collisions(mech_bad)
            self.assertEqual(res_b["status"], "fail")
            types_b = {it["type"] for it in res_b["issues"]}
            self.assertTrue(
                {
                    "mechanical_optical_roughness",
                    "callout_dim_crossing",
                    "radius_leader_crossing",
                    "roughness_leader_collision",
                }.issubset(types_b),
                msg=res_b["issues"],
            )

    def test_cots_set_screw_profiles_and_matplotlib_text_bounds(self):
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from tools.solidworks_assembly_tools import build_cots_set_screw_profiles, rasterize_polygon_mask
        from tests.dxf_audit_helpers import (
            audit_matplotlib_figure_text_bounds,
            fit_annotations_inside_axes,
        )

        # 1. COTS validation & physical thread + socket profile check
        with self.assertRaises(ValueError):
            build_cots_set_screw_profiles("M2.5", 4.2, r_in_mm=10.753, barrel_r_in_mm=11.0, barrel_r_out_mm=15.0)
        prof = build_cots_set_screw_profiles(
            "M2.5", 4.0, r_in_mm=10.753, barrel_r_in_mm=11.000, barrel_r_out_mm=15.000, clearance_mm=0.025
        )
        self.assertEqual(prof["pitch_mm"], 0.45)
        self.assertEqual(prof["hex_s_mm"], 1.3)
        self.assertFalse(prof["protrudes_past_od"])
        self.assertAlmostEqual(prof["recess_mm"], 0.247, places=3)
        # Verify male screw polygon has zero overlap outside female cut polygon in [11.0, 15.0]
        ug, rg = np.meshgrid(np.linspace(10.90, 14.80, 260), np.linspace(0.01, 1.32, 160), indexing="ij")
        m_screw = rasterize_polygon_mask(prof["screw_poly_ur"], ug, rg)
        m_cut = rasterize_polygon_mask(prof["hole_cut_poly_ur"], ug, rg)
        m_wall = ug >= 11.02
        self.assertTrue(np.any(m_screw & m_wall))
        # Inside barrel wall, every point of the male screw must be inside the female cut cavity
        self.assertFalse(np.any(m_screw & m_wall & (~m_cut)))

        # 2. Matplotlib text bounds audit & auto-fit helper
        fig, ax = plt.subplots(figsize=(6, 3), dpi=100)
        ax.set_xlim(0.0, 10.0)
        ax.set_ylim(0.0, 10.0)
        ax.annotate("溢出边界文本测试", xy=(1.0, 5.0), xytext=(-4.5, 11.5),
                    arrowprops=dict(arrowstyle="->"))
        bad_chk = audit_matplotlib_figure_text_bounds(fig, ax)
        self.assertFalse(bad_chk["passed"])
        fit_chk = fit_annotations_inside_axes(fig, ax, pad_frac=0.05)
        self.assertTrue(fit_chk["passed"], msg=fit_chk)
        plt.close(fig)

        # 3. Verify delivered RFQ PDF is vendor-neutral and free of custom pitch M2.5x0.35
        rfq_pdf = Path(REPO_ROOT) / "output" / "nikon16x_830nm_scan_relay_v5_optomech" / "rfq" / "RFQ_SL20_TL100_v5_optomech.pdf"
        if rfq_pdf.is_file():
            import pypdf
            full_txt = "\n".join(p.extract_text() or "" for p in pypdf.PdfReader(str(rfq_pdf)).pages)
            self.assertNotIn("创思致烨", full_txt)
            self.assertNotIn("BTMT", full_txt)
            self.assertNotIn("M2.5×0.35", full_txt)
            self.assertIn("GB/T 77", full_txt)

    def test_meridional_polygon_gate_m32_mount_and_table_text_audit(self):
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from tests.dxf_audit_helpers import audit_matplotlib_figure_text_bounds
        from tools.mechanical_tools import zemax_generate_mount_interface
        from tools.solidworks_assembly_tools import (
            assert_valid_meridional_polygon,
            build_solidworks_assembly_files,
            pappus_revolution_volume_mm3,
            simplify_collinear_vertices,
            validate_meridional_polygon,
        )

        # 1a. Exact 08_Black_Tip_Cone vertex-on-edge pinch AND near-zero-thickness pinch -> must fail
        pinched_tip = [
            (66.805, 5.500),
            (66.805, 7.500),
            (67.500, 7.500),
            (72.000, 3.000),
            (72.000, 2.400),
            (69.500, 2.400),
            (69.500, 5.500),
        ]
        res_pinch = validate_meridional_polygon(pinched_tip, name="08_Black_Tip_Cone_bad")
        self.assertFalse(res_pinch["valid"])
        self.assertTrue(
            {"self_intersection", "zero_thickness_pinch"} & {it["type"] for it in res_pinch["issues"]},
            msg=res_pinch["issues"],
        )
        with self.assertRaises(ValueError):
            assert_valid_meridional_polygon(pinched_tip, name="08_Black_Tip_Cone_bad")

        near_pinch = [
            (66.805, 5.500),
            (66.805, 7.500),
            (67.500, 7.500),
            (72.000, 3.000),
            (72.000, 2.400),
            (69.500, 2.400),
            (69.500, 5.4995),
        ]
        res_near = validate_meridional_polygon(near_pinch, name="08_Black_Tip_Cone_near_pinch")
        self.assertFalse(res_near["valid"])
        self.assertIn("zero_thickness_pinch", {it["type"] for it in res_near["issues"]})

        # 1b. build_solidworks_assembly_files rejects pinched polygon offline before COM launch
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                build_solidworks_assembly_files(
                    [{"name": "bad_tip", "category": "tip_black", "poly_zr": pinched_tip, "color_rgba": (0.12, 0.13, 0.16, 1.0), "analytic_vol_mm3": 100.0}],
                    Path(tmp) / "bad.SLDPRT",
                    Path(tmp) / "bad.step",
                )

        # 1c. Bow-tie self-intersection and negative radius
        bowtie = [(0.0, 2.0), (5.0, 6.0), (5.0, 2.0), (0.0, 6.0)]
        res_bow = validate_meridional_polygon(bowtie, name="bowtie")
        self.assertFalse(res_bow["valid"])
        self.assertIn("self_intersection", {it["type"] for it in res_bow["issues"]})

        neg_r = [(0.0, -0.5), (5.0, 2.0), (5.0, 4.0), (0.0, 4.0)]
        res_neg = validate_meridional_polygon(neg_r, name="neg_r")
        self.assertFalse(res_neg["valid"])
        self.assertIn("negative_radius", {it["type"] for it in res_neg["issues"]})

        # 1d. Fixed tip cone + collinear simplification
        fixed_tip = [
            (66.805, 5.500),
            (66.805, 7.500),
            (67.500, 7.500),
            (72.000, 3.000),
            (72.000, 2.400),
            (69.500, 2.400),
            (67.500, 5.500),
        ]
        res_ok = assert_valid_meridional_polygon(fixed_tip, name="08_Black_Tip_Cone_ok")
        self.assertTrue(res_ok["valid"])
        self.assertEqual(res_ok["issues"], [])

        with_collinear = [
            (66.805, 5.500),
            (66.805, 7.500),
            (67.500, 7.500),
            (71.850, 3.150),
            (72.000, 3.000),
            (72.000, 2.400),
            (69.500, 2.400),
            (67.500, 5.500),
        ]
        simplified = simplify_collinear_vertices(with_collinear)
        self.assertEqual(len(simplified), len(fixed_tip))
        self.assertAlmostEqual(
            pappus_revolution_volume_mm3(with_collinear),
            pappus_revolution_volume_mm3(simplified),
            places=6,
        )

        # 2. M32x0.75 mount interface (Nikon CFI75)
        sess = _make_meniscus_plus_doublet_session()
        with patch("tools.mechanical_tools.ZOSSession.get_instance", return_value=sess):
            m32 = zemax_generate_mount_interface(mount_surface=6, interface_type="M32x0.75")
        self.assertEqual(m32["status"], "success")
        self.assertEqual(m32["thread_spec"], "M32x0.75 ISO 68-1")
        self.assertEqual(m32["mount_od_mm"], 35.0)
        self.assertIn("CFI75", m32["standard_family"])

        # 3. Matplotlib bold sans-serif priority & table-cell overflow audit
        self.assertEqual(plt.rcParams["font.sans-serif"][0], "Microsoft YaHei")
        fig, ax = plt.subplots(figsize=(5.5, 2.5), dpi=120)
        ax.axis("off")
        tbl_bad = ax.table(
            cellText=[["入瞳(后光阑)口径", "Ø20.00 mm", "Ø20.000 mm (2·NA·f)", "0.000", "PASS"]],
            colLabels=["项目", "标称", "实测", "偏差", "判定"],
            loc="center",
            cellLoc="center",
        )
        tbl_bad.auto_set_font_size(False)
        tbl_bad.set_fontsize(10.0)
        chk_bad = audit_matplotlib_figure_text_bounds(fig, ax)
        self.assertFalse(chk_bad["passed"])
        self.assertTrue(any(o.get("kind") == "table_cell" for o in chk_bad["overflows"]))
        plt.close(fig)

        fig2, ax2 = plt.subplots(figsize=(8.0, 2.5), dpi=120)
        ax2.axis("off")
        tbl_ok = ax2.table(
            cellText=[["入瞳(后光阑)口径", "Ø20.00 mm", "Ø20.000 mm (2·NA·f)", "0.000", "PASS"]],
            colLabels=["项目", "标称", "实测", "偏差", "判定"],
            colWidths=[0.24, 0.18, 0.34, 0.12, 0.12],
            loc="center",
            cellLoc="center",
        )
        tbl_ok.auto_set_font_size(False)
        tbl_ok.set_fontsize(8.5)
        chk_ok = audit_matplotlib_figure_text_bounds(fig2, ax2)
        self.assertTrue(chk_ok["passed"], msg=chk_ok)
        plt.close(fig2)

    def test_sw2025_com_transform_refplane_polarity_and_y_axis_bounds(self):
        from unittest.mock import MagicMock
        from tools.solidworks_assembly_tools import (
            SW_REFPLANE_DISTANCE,
            SW_REFPLANE_OPTION_FLIP,
            aabb_boxes_overlap,
            create_sw_offset_ref_plane,
            decode_sw_math_transform,
            extract_body_axis_bounds_mm,
            model_mm_to_sketch_m,
            resolve_sw_feature_flip_dir,
            sketch_normal_in_model,
        )

        # 1. Verify SolidWorks 2025 RefPlane flip constant is 256 (not 2 = Parallel)
        self.assertEqual(SW_REFPLANE_DISTANCE, 8)
        self.assertEqual(SW_REFPLANE_OPTION_FLIP, 256)
        self.assertNotEqual(SW_REFPLANE_OPTION_FLIP, 2)

        # 2. Verify pure-NumPy ArrayData transforms using real SW 2025 captured matrices
        top_offset_25mm = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, -1.0, 0.0, 0.0, 0.0, -0.025, 1.0, 0.0, 0.0, 0.0]
        R, T, scale = decode_sw_math_transform(top_offset_25mm)
        self.assertEqual(scale, 1.0)
        self.assertAlmostEqual(float(T[2]), -0.025, places=6)
        sx, sy, sz = model_mm_to_sketch_m(top_offset_25mm, 12.0, 25.0, -5.0)
        self.assertAlmostEqual(sx, 0.012, places=6)
        self.assertAlmostEqual(sy, 0.005, places=6)
        self.assertAlmostEqual(sz, 0.0, places=6)

        mirror_135_arr = [-0.70710678, 0.0, -0.70710678, 0.0, 1.0, 0.0, 0.70710678, 0.0, -0.70710678, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]
        n_m = sketch_normal_in_model(mirror_135_arr)
        self.assertAlmostEqual(float(n_m[0]), -math.sqrt(0.5), places=6)
        self.assertAlmostEqual(float(n_m[1]), 0.0, places=6)
        self.assertAlmostEqual(float(n_m[2]), -math.sqrt(0.5), places=6)
        _, _, sz_m = model_mm_to_sketch_m(mirror_135_arr, 4.25, 20.0, -4.25)
        self.assertAlmostEqual(sz_m, 0.0, places=6)

        # 3. Verify FeatureExtrusion2 vs FeatureCut4 opposite polarity & perpendicular guard
        self.assertFalse(resolve_sw_feature_flip_dir((0.0, 0.0, 1.0), (0.0, 0.0, 1.0), "extrude"))
        self.assertTrue(resolve_sw_feature_flip_dir((0.0, 0.0, 1.0), (0.0, 0.0, -1.0), "extrude"))
        self.assertTrue(resolve_sw_feature_flip_dir((0.0, 0.0, 1.0), (0.0, 0.0, 1.0), "cut"))
        self.assertFalse(resolve_sw_feature_flip_dir((0.0, 0.0, 1.0), (0.0, 0.0, -1.0), "cut"))
        with self.assertRaises(ValueError):
            resolve_sw_feature_flip_dir((0.0, 0.0, 1.0), (1.0, 0.0, 0.0), "cut")
        with self.assertRaises(ValueError):
            resolve_sw_feature_flip_dir((0.0, 0.0, 1.0), (0.0, 0.0, 1.0), "revolve")

        # 4. Offline mock test of create_sw_offset_ref_plane:
        #    - First attempt (flag 0) creates Y=+75mm (wrong side for target Y=-75mm) -> deleted
        #    - Second attempt (flag 256) creates Y=-75mm -> accepted
        #    - Closing empty sketch returns RefPlane (not ProfileFeature), so EditDelete must NOT delete the valid RefPlane
        rp_wrong = MagicMock(Name="rp_wrong", GetTypeName2="RefPlane")
        rp_right = MagicMock(Name="rp_right", GetTypeName2="RefPlane")
        created_rps = []
        insert_calls = []

        class _FakeSk:
            def __init__(self, arr):
                self.ModelToSketchTransform = MagicMock(ArrayData=arr)

        class _FakeDoc:
            def __init__(self):
                self.SketchManager = MagicMock()
                self.SketchManager.ActiveSketch = None
                self.deleted = []
                self._selected = None

            def ClearSelection2(self, *_):
                self._selected = None

            def FeatureByPositionReverse(self, _):
                return created_rps[-1]

            def EditDelete(self):
                self.deleted.append(self._selected)

        fake_doc = _FakeDoc()
        base_plane = MagicMock()

        def _fake_insert_ref_plane(constraint, dist, *_):
            insert_calls.append((constraint, dist))
            if constraint == SW_REFPLANE_DISTANCE:
                rp_wrong.Select2 = lambda *a: setattr(fake_doc, "_selected", rp_wrong)
                created_rps.append(rp_wrong)
                return rp_wrong
            if constraint == (SW_REFPLANE_DISTANCE | SW_REFPLANE_OPTION_FLIP):
                rp_right.Select2 = lambda *a: setattr(fake_doc, "_selected", rp_right)
                created_rps.append(rp_right)
                return rp_right
            return None

        fake_fm = MagicMock()
        fake_fm.InsertRefPlane.side_effect = _fake_insert_ref_plane
        sk_state = {"open": False}

        def _fake_insert_sketch(_):
            sk_state["open"] = not sk_state["open"]
            if sk_state["open"]:
                tz = -0.075 if created_rps[-1] is rp_wrong else 0.075
                fake_doc.SketchManager.ActiveSketch = _FakeSk(
                    [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, -1.0, 0.0, 0.0, 0.0, tz, 1.0, 0.0, 0.0, 0.0]
                )

        fake_doc.SketchManager.InsertSketch.side_effect = _fake_insert_sketch
        res_rp = create_sw_offset_ref_plane(
            fake_doc, fake_fm, base_plane, 75.0, (0.0, -75.0, 0.0), "Focal_Plane_WD3mm"
        )
        self.assertIs(res_rp, rp_right)
        self.assertEqual(res_rp.Name, "Focal_Plane_WD3mm")
        self.assertEqual(insert_calls, [(8, 0.075), (8 | 256, 0.075)])
        self.assertEqual(fake_doc.deleted, [rp_wrong])

        # 5. Verify extract_body_axis_bounds_mm (x vs y) and 3-axis aabb_boxes_overlap
        bx = (-0.011, -0.0575, -0.011, 0.011, -0.0065, 0.011)
        zb_y, r_y = extract_body_axis_bounds_mm(bx, revolution_axis="y")
        self.assertEqual(zb_y, [6.5, 57.5])
        self.assertEqual(r_y, 11.0)
        zb_x, r_x = extract_body_axis_bounds_mm((0.0065, -0.011, -0.011, 0.0575, 0.011, 0.011), revolution_axis="x")
        self.assertEqual(zb_x, [6.5, 57.5])
        self.assertEqual(r_x, 11.0)

        self.assertTrue(aabb_boxes_overlap((0, 0, 0, 1, 1, 1), (0.5, 0.5, 0.5, 2, 2, 2)))
        self.assertFalse(aabb_boxes_overlap((0, 0, 0, 1, 1, 1), (1.1, 0, 0, 2, 1, 1)))
        self.assertFalse(aabb_boxes_overlap((0, 0, 0, 1, 1, 1), (0, 1.1, 0, 1, 2, 1)))
        self.assertFalse(aabb_boxes_overlap((0, 0, 0, 1, 1, 1), (0, 0, 1.1, 1, 1, 2)))

    def test_iso286_lookup_and_dynamic_thermal_clearance(self):
        from tools.mechanical_tools import (
            compute_thermal_radial_clearance,
            format_iso286_deviation_str,
            lookup_iso286_deviations_mm,
            validate_iso286_fit_notation,
        )

        # 1. Spot check ISO 286-2:2010 bands (including >30~50 mm g5 vs g6 fix)
        self.assertEqual(lookup_iso286_deviations_mm(13.0, "g5"), (-0.006, -0.014))
        self.assertEqual(lookup_iso286_deviations_mm(18.5, "g5"), (-0.007, -0.016))
        self.assertEqual(lookup_iso286_deviations_mm(22.0, "g6"), (-0.007, -0.020))
        self.assertEqual(lookup_iso286_deviations_mm(31.0, "g5"), (-0.009, -0.020))
        self.assertEqual(lookup_iso286_deviations_mm(39.0, "g5"), (-0.009, -0.020))
        self.assertEqual(lookup_iso286_deviations_mm(32.0, "g6"), (-0.009, -0.025))
        self.assertEqual(lookup_iso286_deviations_mm(30.0, "h6"), (0.0, -0.013))
        self.assertEqual(lookup_iso286_deviations_mm(45.0, "h6"), (0.0, -0.016))
        self.assertEqual(lookup_iso286_deviations_mm(39.0, "H6"), (0.016, 0.0))
        self.assertEqual(lookup_iso286_deviations_mm(22.0, "H7"), (0.021, 0.0))
        self.assertEqual(format_iso286_deviation_str(39.0, "g5"), "-0.009/-0.020")
        self.assertEqual(format_iso286_deviation_str(45.0, "h6"), "0/-0.016")

        # 2. Reject stale >30~50 mm g5 = -0.009/-0.025 typo; accept -0.009/-0.020
        bad_chk = validate_iso286_fit_notation(39.0, "g5", -0.009, -0.025)
        self.assertFalse(bad_chk["valid"])
        good_chk = validate_iso286_fit_notation(39.0, "g5", -0.009, -0.020)
        self.assertTrue(good_chk["valid"])

        # 3. Dynamic thermal clearance resolution vs explicit override compatibility
        dyn = compute_thermal_radial_clearance(
            od_mm=39.0,
            glass="H-FK61",
            barrel_material="6061-T6",
            bore_min_mm=39.014,
            bore_max_mm=39.030,
            fit_class_bore="H6",
            fit_class_shaft="g5",
        )
        self.assertEqual(dyn["shaft_tol_str"], "-0.009/-0.020")
        self.assertAlmostEqual(dyn["rad_clr_ref_min_um"], 11.5, places=2)
        self.assertAlmostEqual(dyn["rad_clr_ref_max_um"], 25.0, places=2)
        self.assertFalse(dyn["cold_pinch_risk"])

        ov = compute_thermal_radial_clearance(
            od_mm=39.0,
            glass="H-FK61",
            barrel_material="6061-T6",
            bore_min_mm=39.014,
            bore_max_mm=39.030,
            od_tol_upper_mm=-0.007,
            od_tol_lower_mm=-0.020,
        )
        self.assertAlmostEqual(ov["rad_clr_ref_min_um"], 10.5, places=2)

    def test_gdt_vector_primitives_and_mechanical_review_audit_gates(self):
        from ezdxf.enums import TextEntityAlignment
        from tests.dxf_audit_helpers import audit_dxf_drawing_collisions
        from tools.cad_export_tools import (
            _draw_dxf_datum_flag,
            _draw_dxf_gdt_frame,
            _draw_dxf_linear_dim_gbt,
            _draw_dxf_title_block,
            _draw_dxf_vertical_od_dim,
            _setup_gbt13323_dxf_document,
        )

        # 1. GD&T vector primitive guards (datum requirements)
        doc_tmp, msp_tmp = _setup_gbt13323_dxf_document(language="zh", drawing_kind="mechanical")
        with self.assertRaises(ValueError):
            _draw_dxf_gdt_frame(msp_tmp, 120.0, 120.0, "PARALLEL", "0.002", datum=None)
        with self.assertRaises(ValueError):
            _draw_dxf_gdt_frame(msp_tmp, 120.0, 120.0, "CONCENTRIC", "Φ0.003", datum="")
        with self.assertRaises(ValueError):
            _draw_dxf_gdt_frame(msp_tmp, 120.0, 120.0, "PERPENDICULAR", "0.005", datum=None)
        with self.assertRaises(ValueError):
            _draw_dxf_gdt_frame(msp_tmp, 120.0, 120.0, "RUNOUT", "0.005", datum=None)
        with self.assertRaises(ValueError):
            _draw_dxf_gdt_frame(msp_tmp, 120.0, 120.0, "CYLINDRICITY", "0.004", datum="A")

        def _base_mech_doc(code: str):
            d, m = _setup_gbt13323_dxf_document(language="zh", drawing_kind="mechanical")
            _draw_dxf_title_block(
                m,
                {"title_name": "测试件", "title_code": code, "material": "6061-T6", "drawing_kind": "mechanical"},
                is_assembly=False,
            )
            return d, m

        with tempfile.TemporaryDirectory() as tmp:
            # 2. iso286_fit_deviation_mismatch + mechanical_missing_cylindricity
            p_iso_bad = os.path.join(tmp, "T-M01.dxf")
            d1, m1 = _base_mech_doc("T-M01")
            _draw_dxf_vertical_od_dim(m1, 200.0, 200.0, 110.0, 170.0, 212.0, "Φ39.00 g5", "-0.009/-0.025")
            d1.saveas(p_iso_bad)
            types_1 = {i["type"] for i in audit_dxf_drawing_collisions(p_iso_bad)["issues"]}
            self.assertIn("iso286_fit_deviation_mismatch", types_1)
            self.assertIn("mechanical_missing_cylindricity", types_1)

            # 3. Duplicate datum letter + invalid concentricity datum attachment + table/view mismatch
            p_gdt_bad = os.path.join(tmp, "T-M02.dxf")
            d2, m2 = _base_mech_doc("T-M02")
            _draw_dxf_vertical_od_dim(m2, 200.0, 200.0, 110.0, 170.0, 212.0, "Φ39.00 g5", "-0.009/-0.020")
            # Bare contour datum placement (nowhere near Φ dim line) + duplicate 'A'
            _draw_dxf_datum_flag(m2, (165.0, 110.0), "A", direction="down")
            _draw_dxf_datum_flag(m2, (190.0, 170.0), "A", direction="up")
            _draw_dxf_gdt_frame(m2, 130.0, 118.0, "CONCENTRIC", "Φ0.005", "A", anchor_pt=(155.0, 120.0))
            _draw_dxf_gdt_frame(m2, 175.0, 182.0, "CYLINDRICITY", "0.004", None, anchor_pt=(180.0, 170.0))
            m2.add_text("外螺纹", dxfattribs={"height": 2.1, "style": "HZ_STYLE", "layer": "6_TEXT"}).set_placement(
                (30.0, 195.0), align=TextEntityAlignment.MIDDLE_LEFT
            )
            m2.add_text("M40×0.5-6g", dxfattribs={"height": 2.1, "style": "HZ_STYLE", "layer": "6_TEXT"}).set_placement(
                (55.0, 195.0), align=TextEntityAlignment.MIDDLE_LEFT
            )
            m2.add_text("端面跳动", dxfattribs={"height": 2.1, "style": "HZ_STYLE", "layer": "6_TEXT"}).set_placement(
                (30.0, 185.0), align=TextEntityAlignment.MIDDLE_LEFT
            )
            m2.add_text("≤ 0.005（对中径）", dxfattribs={"height": 2.1, "style": "HZ_STYLE", "layer": "6_TEXT"}).set_placement(
                (55.0, 185.0), align=TextEntityAlignment.MIDDLE_LEFT
            )
            d2.saveas(p_gdt_bad)
            types_2 = {i["type"] for i in audit_dxf_drawing_collisions(p_gdt_bad)["issues"]}
            self.assertIn("gdt_duplicate_datum_letter", types_2)
            self.assertIn("gdt_datum_attachment_invalid", types_2)
            self.assertIn("gdt_table_view_mismatch", types_2)

            # 4. Axial chain unclosed & overconstrained vs clean closed chain with left-shouldered '(4.63)'
            p_ax_bad = os.path.join(tmp, "T-M03.dxf")
            d3, m3 = _base_mech_doc("T-M03")
            _draw_dxf_linear_dim_gbt(m3, (140.0, 110.0), (170.0, 110.0), y_dim=98.0, text="8.30", shoulder_side=None)
            _draw_dxf_linear_dim_gbt(m3, (170.0, 110.0), (200.0, 110.0), y_dim=98.0, text="30.25", shoulder_side=None)
            _draw_dxf_linear_dim_gbt(m3, (140.0, 110.0), (210.0, 110.0), y_dim=85.0, text="42.00")
            d3.saveas(p_ax_bad)
            types_3 = {i["type"] for i in audit_dxf_drawing_collisions(p_ax_bad)["issues"]}
            self.assertIn("axial_dimension_chain_unclosed", types_3)

            p_ax_over = os.path.join(tmp, "T-M04.dxf")
            d4, m4 = _base_mech_doc("T-M04")
            _draw_dxf_linear_dim_gbt(m4, (140.0, 110.0), (170.0, 110.0), y_dim=98.0, text="8.30", shoulder_side=None)
            _draw_dxf_linear_dim_gbt(m4, (170.0, 110.0), (200.0, 110.0), y_dim=98.0, text="30.25", shoulder_side=None)
            _draw_dxf_linear_dim_gbt(m4, (200.0, 110.0), (210.0, 110.0), y_dim=91.0, text="3.45", shoulder_side="right", shoulder_len=10.0)
            _draw_dxf_linear_dim_gbt(m4, (140.0, 110.0), (210.0, 110.0), y_dim=83.0, text="42.00")
            d4.saveas(p_ax_over)
            types_4 = {i["type"] for i in audit_dxf_drawing_collisions(p_ax_over)["issues"]}
            self.assertIn("axial_dimension_chain_overconstrained", types_4)

            p_clean = os.path.join(tmp, "T-M05.dxf")
            d5, m5 = _base_mech_doc("T-M05")
            _draw_dxf_vertical_od_dim(m5, 228.0, 228.0, 110.0, 170.0, 240.0, "Φ45.000 h6", "0/-0.016")
            _draw_dxf_vertical_od_dim(m5, 144.0, 144.0, 114.0, 166.0, 134.0, "Φ39.014 H6", "+0.016/0")
            _draw_dxf_datum_flag(m5, (240.0, 110.0), "A", direction="down")
            _draw_dxf_gdt_frame(m5, 110.0, 107.0, "CONCENTRIC", "Φ0.005", "A", anchor_pt=(134.0, 114.0))
            _draw_dxf_gdt_frame(m5, 195.0, 183.0, "CYLINDRICITY", "0.004", None, anchor_pt=(205.0, 170.0))
            _draw_dxf_linear_dim_gbt(m5, (144.0, 110.0), (200.0, 110.0), y_dim=98.0, text="35.36", shoulder_side=None)
            _draw_dxf_linear_dim_gbt(m5, (200.0, 110.0), (220.0, 110.0), y_dim=98.0, text="12.54", shoulder_side=None)
            _draw_dxf_linear_dim_gbt(m5, (220.0, 110.0), (228.0, 110.0), y_dim=91.0, text="(4.63)", shoulder_side="left", shoulder_len=10.0)
            _draw_dxf_linear_dim_gbt(m5, (144.0, 110.0), (228.0, 110.0), y_dim=82.0, text="52.53")
            d5.saveas(p_clean)
            res_clean = audit_dxf_drawing_collisions(p_clean)
            self.assertEqual(res_clean["issue_count"], 0, msg=f"Unexpected clean issues: {res_clean['issues']}")


class TestMeniscusAndSteppedSpacerRegressions(unittest.TestCase):
    """Offline regression locks for negative-meniscus concentricity, H-LAF50B catalog, stepped-spacer wall/anti-hangup, and AutoCAD-fidelity DXF."""

    def test_negative_meniscus_concentricity_margin_uses_minus_ct(self):
        from domain.zemax_rules import OpticalRuleCheck

        rules = OpticalRuleCheck()
        self.assertAlmostEqual(rules.concentricity_margin(100.0, 95.0, 3.0), 2.0, places=9)
        self.assertAlmostEqual(rules.concentricity_margin(-100.0, -103.0, 3.0), 0.0, places=9)
        self.assertAlmostEqual(rules.concentricity_margin(-95.0, -100.0, 3.0), 2.0, places=9)
        self.assertAlmostEqual(rules.concentricity_margin(-12.0, -15.5, 3.0), 0.5, places=6)
        self.assertEqual(rules.concentricity_margin(100.0, -100.0, 5.0), float("inf"))

    def test_hlaf50b_catalog_index_cte_and_stepped_spacer_walls(self):
        from tools.mechanical_tools import GLASS_TCE_PPM_PER_K, GLASS_ELASTIC_PROPS
        from tools.solidworks_assembly_tools import (
            GLASS_FDC_CATALOG,
            build_optomech_assembly_profiles,
            trace_sequential_ray_envelope,
        )

        self.assertIn("H-LAF50B", GLASS_FDC_CATALOG)
        self.assertAlmostEqual(GLASS_FDC_CATALOG["H-LAF50B"][1], 1.772500, places=5)
        self.assertIn("H-LAF50B", GLASS_TCE_PPM_PER_K)
        self.assertAlmostEqual(GLASS_TCE_PPM_PER_K["H-LAF50B"], 5.8, places=2)
        self.assertIn("H-LAF50B", GLASS_ELASTIC_PROPS)

        # Verify exact 3D sequential ray envelope with synthetic H-LAF50B rear-drop-in stack
        # does NOT fall back to N-BK7 (1.5168)
        raw_surfs = [
            {"idx": 0, "is_stop": False, "curv": 0.0, "thick": float("inf"), "glass": "", "sd": 0.0, "msd": None, "conic": 0.0, "type": "STANDARD"},
            {"idx": 1, "is_stop": True, "curv": 0.0, "thick": 10.0, "glass": "", "sd": 1.10, "msd": 1.10, "conic": 0.0, "type": "STANDARD"},
            {"idx": 2, "is_stop": False, "curv": -1.0 / 13.0, "thick": 3.20, "glass": "H-K9L", "sd": 8.0, "msd": 11.0, "conic": 0.0, "type": "STANDARD"},
            {"idx": 3, "is_stop": False, "curv": -1.0 / 18.0, "thick": 0.60, "glass": "", "sd": 11.0, "msd": 11.0, "conic": 0.0, "type": "STANDARD"},
            {"idx": 4, "is_stop": False, "curv": -1.0 / 140.0, "thick": 5.00, "glass": "H-LAF50B", "sd": 15.0, "msd": 15.0, "conic": 0.0, "type": "STANDARD"},
            {"idx": 5, "is_stop": False, "curv": -1.0 / 31.0, "thick": 0.60, "glass": "", "sd": 15.0, "msd": 15.0, "conic": 0.0, "type": "STANDARD"},
            {"idx": 6, "is_stop": False, "curv": 1.0 / 320.0, "thick": 3.50, "glass": "H-ZF4A", "sd": 18.0, "msd": 18.0, "conic": 0.0, "type": "STANDARD"},
            {"idx": 7, "is_stop": False, "curv": 1.0 / 60.0, "thick": 8.50, "glass": "H-FK61", "sd": 18.0, "msd": 18.0, "conic": 0.0, "type": "STANDARD"},
            {"idx": 8, "is_stop": False, "curv": -1.0 / 44.0, "thick": 0.60, "glass": "", "sd": 18.0, "msd": 18.0, "conic": 0.0, "type": "STANDARD"},
            {"idx": 9, "is_stop": False, "curv": 1.0 / 62.0, "thick": 9.40, "glass": "H-LAF50B", "sd": 20.0, "msd": 20.0, "conic": 0.0, "type": "STANDARD"},
            {"idx": 10, "is_stop": False, "curv": -1.0 / 49.0, "thick": 3.90, "glass": "H-ZF4A", "sd": 20.0, "msd": 20.0, "conic": 0.0, "type": "STANDARD"},
            {"idx": 11, "is_stop": False, "curv": 1.0 / 61.0, "thick": 0.80, "glass": "", "sd": 20.0, "msd": 20.0, "conic": 0.0, "type": "STANDARD"},
            {"idx": 12, "is_stop": False, "curv": 1.0 / 45.0, "thick": 4.50, "glass": "H-K9L", "sd": 20.0, "msd": 20.0, "conic": 0.0, "type": "STANDARD"},
            {"idx": 13, "is_stop": False, "curv": 1.0 / 73.0, "thick": 20.00, "glass": "", "sd": 20.0, "msd": 20.0, "conic": 0.0, "type": "STANDARD"},
            {"idx": 14, "is_stop": False, "curv": 0.0, "thick": 0.0, "glass": "", "sd": 20.6, "msd": 20.6, "conic": 0.0, "type": "STANDARD"},
        ]
        ray_env = trace_sequential_ray_envelope(
            raw_surfs,
            epd=2.20,
            fields_xy_deg=[(0.0, 0.0), (0.0, 20.0), (0.0, 30.0), (0.0, 38.0)],
            wavelengths_um=[0.4358, 0.4861, 0.5876, 0.6563],
            first_surface=2,
            last_surface=13,
        )
        # With true H-LAF50B (nd=1.7725), S12/S13 ray height stays <= 19.3 mm (vs >25 mm if N-BK7 fallback occurred)
        self.assertLess(ray_env["surface_max_ray_r"][12], 19.3)
        self.assertLess(ray_env["surface_max_ray_r"][13], 19.3)

        # Synthetic 7-element 5-group monotonically increasing OD (22/30/36/40/40) rear drop-in stack
        smap = ray_env["surface_max_ray_r"]
        elems = [
            {"name": "L01_H-K9L", "glass": "H-K9L", "zv1": 0.0, "c1": -1.0 / 13.0, "r_ca1": 8.0, "r_ray1": smap[2], "cap1": 8.0, "zv2": 3.20, "c2": -1.0 / 18.0, "r_ca2": 11.0, "r_ray2": smap[3], "cap2": None, "r_od": 11.0},
            {"name": "L02_H-LAF50B", "glass": "H-LAF50B", "zv1": 3.80, "c1": -1.0 / 140.0, "r_ca1": 15.0, "r_ray1": smap[4], "cap1": None, "zv2": 8.80, "c2": -1.0 / 31.0, "r_ca2": 15.0, "r_ray2": smap[5], "cap2": None, "r_od": 15.0},
            {"name": "L03_H-ZF4A", "glass": "H-ZF4A", "zv1": 9.40, "c1": 1.0 / 320.0, "r_ca1": 18.0, "r_ray1": smap[6], "cap1": None, "zv2": 12.90, "c2": 1.0 / 60.0, "r_ca2": 18.0, "r_ray2": smap[7], "cap2": None, "r_od": 18.0, "cemented_after": True},
            {"name": "L04_H-FK61", "glass": "H-FK61", "zv1": 12.90, "c1": 1.0 / 60.0, "r_ca1": 18.0, "r_ray1": smap[7], "cap1": None, "zv2": 21.40, "c2": -1.0 / 44.0, "r_ca2": 18.0, "r_ray2": smap[8], "cap2": None, "r_od": 18.0},
            {"name": "L05_H-LAF50B", "glass": "H-LAF50B", "zv1": 22.00, "c1": 1.0 / 62.0, "r_ca1": 20.0, "r_ray1": smap[9], "cap1": None, "zv2": 31.40, "c2": -1.0 / 49.0, "r_ca2": 20.0, "r_ray2": smap[10], "cap2": None, "r_od": 20.0, "cemented_after": True},
            {"name": "L06_H-ZF4A", "glass": "H-ZF4A", "zv1": 31.40, "c1": -1.0 / 49.0, "r_ca1": 20.0, "r_ray1": smap[10], "cap1": None, "zv2": 35.30, "c2": 1.0 / 61.0, "r_ca2": 20.0, "r_ray2": smap[11], "cap2": None, "r_od": 20.0},
            {"name": "L07_H-K9L", "glass": "H-K9L", "zv1": 36.10, "c1": 1.0 / 45.0, "r_ca1": 20.0, "r_ray1": smap[12], "cap1": None, "zv2": 40.60, "c2": 1.0 / 73.0, "r_ca2": 20.0, "r_ray2": smap[13], "cap2": None, "r_od": 20.0},
        ]
        cal = build_optomech_assembly_profiles(
            elems,
            barrel_wall_mm=3.0,
            bore_radial_clearance_mm=0.009,
            retaining_ring_pitch_mm=0.5,
            barrel_material="416SS",
            ray_envelope=ray_env,
            min_ray_clearance_mm=0.25,
            rear_retainer_mode="auto",
            fit_class_bore="H7",
            fit_class_shaft="g6",
        )
        self.assertEqual(len(cal["meridional_grid_interferences"]), 0)
        self.assertEqual(cal["barrel_envelope"]["rear_retention_mode"], "integral_front_shoulder")
        self.assertEqual(len(cal["components"]), 13)
        self.assertFalse(any(t["cold_pinch_risk"] for t in cal["thermal_clearance_audit"]))
        for rc in cal["ray_clearance_audit"]:
            self.assertEqual(rc["status"], "CLEAR", msg=f"Tight/clipped ray clearance on {rc}")
        for ax in cal["axial_tolerance_audit"]:
            self.assertGreaterEqual(ax["anti_hangup_clearance_mm"], 0.25, msg=f"Tight anti-hangup on {ax}")
        # Verify every stepped spacer maintains >= 0.45 mm radial wall at its step z
        for comp in cal["components"]:
            if comp["category"] == "spacer":
                poly = comp["poly_zr"]
                r_by_z = {}
                for z, r in poly:
                    r_by_z.setdefault(round(z, 3), []).append(r)
                for z_key, rs in r_by_z.items():
                    if len(rs) >= 3:
                        rs_sorted = sorted(rs)
                        self.assertGreaterEqual(
                            rs_sorted[1] - rs_sorted[0],
                            0.45,
                            msg=f"Thin wall at z={z_key} on {comp['name']}: {rs_sorted}",
                        )
        # Verify input validation accepts new SolidWorks assembly parameters
        self.assertIsNone(
            validate_arguments(
                "zemax_export_solidworks_assembly",
                {
                    "barrel_material": "416SS",
                    "min_ray_clearance_mm": 0.25,
                    "fit_class_bore": "H7",
                    "fit_class_shaft": "g6",
                },
            )
        )
        with self.assertRaises(ValueError):
            validate_arguments("zemax_export_solidworks_assembly", {"min_ray_clearance_mm": -0.1})

    def test_meniscus_assembly_dxf_zero_contour_collision_and_custom_md_notes(self):
        from tools.cad_export_tools import (
            _export_gbt13323_assembly_dxf,
            _write_assembly_markdown_drawing,
            audit_dxf_drawing_collisions,
        )

        asm_data = {
            "drawing_standard": "GB/T 13323",
            "language": "zh",
            "drawing_name": "测试弯月总装图",
            "drawing_code": "ASM-TEST-00",
            "efl_str": "32.00",
            "totr_str": "70.00",
            "bfl_str": "20.00",
            "f_num_str": "F/3.0",
            "spectral_range": "435.8 ~ 656.3 nm",
            "od_prefix": "Φ",
            "od_tolerance": "-0.009/-0.025",
            "first_od_tolerance": "-0.007/-0.020",
            "air_gap_tol": "±0.03",
            "barrel_material": "416SS",
            "bom_labels": ["单透镜 L1", "单透镜 L2"],
            "custom_notes": ["1、自定义测试技术要求一；", "2、外径 Φ22/30。"],
            "assembly_elements": [
                {
                    "elem_index": 1,
                    "od": 22.0,
                    "ct": 3.20,
                    "air_after": 0.60,
                    "components": [
                        {"r1": -13.0, "r2": -18.0, "ct": 3.20, "material": "H-K9L", "polish_dia_front": 16.0}
                    ],
                },
                {
                    "elem_index": 2,
                    "od": 30.0,
                    "ct": 5.00,
                    "air_after": 0.0,
                    "components": [
                        {"r1": -140.0, "r2": -31.0, "ct": 5.00, "material": "H-LAF50B"}
                    ],
                },
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            dxf_path = os.path.join(tmp, "asm_meniscus.dxf")
            md_path = os.path.join(tmp, "asm_meniscus.md")
            _export_gbt13323_assembly_dxf(asm_data, dxf_path)
            _write_assembly_markdown_drawing(asm_data, md_path)
            audit = audit_dxf_drawing_collisions(dxf_path)
            self.assertEqual(audit["status"], "pass", msg=f"Meniscus assembly collisions: {audit['issues']}")
            self.assertEqual(audit["issue_count"], 0)
            md_text = Path(md_path).read_text(encoding="utf-8")
            self.assertIn("自定义测试技术要求一", md_text)

    def test_autocad_fidelity_dxf_gates_and_five_group_assembly(self):
        import ezdxf
        from ezdxf.enums import TextEntityAlignment
        from tools.cad_export_tools import (
            _export_gbt13323_assembly_dxf,
            audit_dxf_drawing_collisions,
        )

        # 1. Clean 5-group multi-doublet assembly with long table strings, stacked OD deviations, and 4 narrow air gaps
        asm_data = {
            "drawing_standard": "GB/T 13323",
            "language": "zh",
            "drawing_name": "五组复合球面物镜\n光学总装配图",
            "drawing_code": "ASM-SYNC-00",
            "efl_str": "32.00",
            "totr_str": "70.50",
            "bfl_str": "20.00",
            "f_num_str": "F/2.9(20x)~F/14.5(1x)",
            "spectral_range": "435.834 ~ 656.273 nm",
            "od_prefix": "Φ",
            "od_tolerance": "-0.009/-0.025",
            "first_od_tolerance": "-0.007/-0.020",
            "air_gap_tol": "±0.03",
            "barrel_material": "416SS",
            "bom_labels": ["单透镜 L1", "单透镜 L2", "双胶合 L3+L4", "双胶合 L5+L6", "单透镜 L7"],
            "custom_notes": [
                "1、工作波段：435.8~656.3nm，焦距 f'=32.00mm；",
                "2、面形精度：N=3，ΔN=0.5，中心厚与气隙±0.03mm；",
                "3、外径 Φ22/30/36/40/40 后装直通；",
            ],
            "assembly_elements": [
                {"elem_index": 1, "od": 22.0, "ct": 3.20, "air_after": 0.60, "components": [{"r1": -13.0, "r2": -18.0, "ct": 3.20, "material": "H-K9L", "polish_dia_front": 16.0}]},
                {"elem_index": 2, "od": 30.0, "ct": 5.00, "air_after": 0.60, "components": [{"r1": -140.0, "r2": -31.0, "ct": 5.00, "material": "H-LAF50B"}]},
                {"elem_index": 3, "od": 36.0, "ct": 12.00, "air_after": 0.60, "components": [{"r1": 320.0, "r2": 60.0, "ct": 3.50, "material": "H-ZF4A"}, {"r1": 60.0, "r2": -44.0, "ct": 8.50, "material": "H-FK61"}]},
                {"elem_index": 4, "od": 40.0, "ct": 13.30, "air_after": 0.80, "components": [{"r1": 62.0, "r2": -49.0, "ct": 9.40, "material": "H-LAF50B"}, {"r1": -49.0, "r2": 61.0, "ct": 3.90, "material": "H-ZF4A"}]},
                {"elem_index": 5, "od": 40.0, "ct": 4.50, "air_after": 0.0, "components": [{"r1": 45.0, "r2": 73.0, "ct": 4.50, "material": "H-K9L"}]},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            dxf_ok = os.path.join(tmp, "asm_5grp_clean.dxf")
            _export_gbt13323_assembly_dxf(asm_data, dxf_ok)
            doc_ok = ezdxf.readfile(dxf_ok)
            for st in doc_ok.styles:
                self.assertFalse(str(st.dxf.font).lower().endswith(".ttc"), msg=f"TTC style found: {st.dxf.name}={st.dxf.font}")
            audit_ok = audit_dxf_drawing_collisions(dxf_ok)
            self.assertEqual(audit_ok["status"], "pass", msg=f"AutoCAD-fidelity audit failed: {audit_ok['issues']}")
            self.assertEqual(audit_ok["issue_count"], 0)

            # 2. Verify new AutoCAD-fidelity gates catch .ttc fonts, stacked text overlap, and ext-line crossings
            dxf_bad = os.path.join(tmp, "asm_bad_autocad.dxf")
            doc_b = ezdxf.new("R2010")
            doc_b.styles.add("BAD_TTC", font="msyhl.ttc")
            msp_b = doc_b.modelspace()
            msp_b.add_text("-0.007", dxfattribs={"height": 1.85, "rotation": 90.0, "layer": "6_TEXT"}).set_placement(
                (120.0, 133.0), align=TextEntityAlignment.LEFT
            )
            msp_b.add_text("-0.020", dxfattribs={"height": 1.85, "rotation": 90.0, "layer": "6_TEXT"}).set_placement(
                (121.6, 133.0), align=TextEntityAlignment.LEFT
            )
            msp_b.add_text("0.60±0.03", dxfattribs={"height": 2.6, "layer": "6_TEXT"}).set_placement(
                (160.0, 84.0), align=TextEntityAlignment.BOTTOM_CENTER
            )
            msp_b.add_line((160.0, 120.0), (160.0, 75.0), dxfattribs={"layer": "5_DIMENSION"})
            doc_b.saveas(dxf_bad)
            bad_types = {it["type"] for it in audit_dxf_drawing_collisions(dxf_bad)["issues"]}
            self.assertIn("autocad_ttc_font", bad_types)
            self.assertIn("text_text_overlap", bad_types)
            self.assertIn("dim_extension_text_collision", bad_types)


if __name__ == "__main__":
    unittest.main(verbosity=2)
