"""Offline tests for v3 evaluation epoch and engine-neutral diagnostics."""

import math
import os
import sys
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.diagnostics import Severity, run_diagnostics
from core.engines.agf_thermal import (
    edlen_air_index,
    extinction_k_from_it,
    internal_transmission_at,
    read_agf_extended,
    schott_thermal_relative_index,
)
from core.epoch import current_epoch, evaluation_epoch
from core.quality_gates import run_quality_gates_on_snapshot


def _valid_cooke_model():
    return {
        "settings": {
            "aperture_type": "EntrancePupilDiameter",
            "aperture_value": 10.0,
            "field_type": "Angle",
            "ray_aiming": "Off",
        },
        "wavelengths": [
            {"index": 1, "wavelength_um": 0.48613, "weight": 1.0, "is_primary": False},
            {"index": 2, "wavelength_um": 0.58756, "weight": 1.0, "is_primary": True},
            {"index": 3, "wavelength_um": 0.65627, "weight": 1.0, "is_primary": False},
        ],
        "fields": [
            {"index": 1, "x": 0.0, "y": 0.0, "weight": 1.0},
            {"index": 2, "x": 0.0, "y": 14.0, "weight": 1.0},
            {"index": 3, "x": 0.0, "y": 20.0, "weight": 1.0},
        ],
        "surfaces": [
            {"index": 0, "type": "Standard", "radius": float("inf"), "thickness": float("inf"), "material": "", "semi_diameter": 0.0, "comment": ""},
            {"index": 1, "type": "Standard", "radius": 22.01, "thickness": 3.26, "material": "N-SK16", "semi_diameter": 9.0, "comment": "L1 front"},
            {"index": 2, "type": "Standard", "radius": -435.76, "thickness": 6.01, "material": "", "semi_diameter": 9.0, "comment": "L1 rear"},
            {"index": 3, "type": "Standard", "radius": -22.21, "thickness": 2.0, "material": "N-F2", "semi_diameter": 5.5, "comment": "L2 front"},
            {"index": 4, "type": "Standard", "radius": 20.29, "thickness": 4.75, "material": "", "semi_diameter": 5.5, "is_stop": True, "comment": "Stop"},
            {"index": 5, "type": "Standard", "radius": 79.68, "thickness": 2.95, "material": "N-SK16", "semi_diameter": 8.0, "comment": "L3 front"},
            {"index": 6, "type": "Standard", "radius": -18.4, "thickness": 42.2, "material": "", "semi_diameter": 8.0, "comment": "L3 rear"},
            {"index": 7, "type": "Standard", "radius": float("inf"), "thickness": 0.0, "material": "", "semi_diameter": 18.0, "comment": "Image"},
        ],
    }


class EvaluationEpochTests(unittest.TestCase):
    def test_memoization_nested_reuse_and_exit_isolation(self):
        self.assertIsNone(current_epoch())
        owner = object()
        calls = 0

        def compute():
            nonlocal calls
            calls += 1
            return 42

        with evaluation_epoch() as outer:
            self.assertIs(current_epoch(), outer)
            v1 = outer.get_or_compute(owner, "efl", compute)
            with evaluation_epoch() as inner:
                self.assertIs(inner, outer)
                v2 = inner.get_or_compute(owner, "efl", compute)
            self.assertEqual(v1, 42)
            self.assertEqual(v2, 42)
            self.assertEqual(calls, 1)
            self.assertEqual(outer.misses, 1)
            self.assertEqual(outer.hits, 1)

        self.assertIsNone(current_epoch())


class DiagnosticsTests(unittest.TestCase):
    def test_valid_cooke_passes_with_zero_criticals(self):
        report = run_diagnostics(_valid_cooke_model())
        self.assertTrue(report.passed)
        self.assertEqual(len(report.critical), 0)
        self.assertEqual(report.gates_run, 8)

    def test_ofg001_zero_semi_diameter_is_critical(self):
        model = _valid_cooke_model()
        model["surfaces"][1]["semi_diameter"] = 0.0
        report = run_diagnostics(model)
        self.assertFalse(report.passed)
        codes = {d.code for d in report.critical}
        self.assertIn("OFG001", codes)

    def test_ofg002_mirror_comment_without_mirror_material(self):
        model = _valid_cooke_model()
        model["surfaces"][2]["comment"] = "Fold Mirror"
        model["surfaces"][2]["material"] = "N-BK7"
        report = run_diagnostics(model)
        self.assertIn("OFG002", {d.code for d in report.critical})

    def test_ofg003_fold_mirror_without_sign_flip_warns(self):
        model = _valid_cooke_model()
        model["surfaces"][2]["material"] = "MIRROR"
        model["surfaces"][2]["thickness"] = 10.0  # positive after 1 reflection -> wrong
        report = run_diagnostics(model)
        ofg003 = [d for d in report.warnings if d.code == "OFG003"]
        self.assertTrue(len(ofg003) >= 1)

    def test_ofg004_grating_comment_with_standard_surface(self):
        model = _valid_cooke_model()
        model["surfaces"][2]["comment"] = "Diffraction Grating"
        report = run_diagnostics(model)
        self.assertIn("OFG004", {d.code for d in report.critical})

    def test_ofg008_knife_edge_and_concentric_karow_warnings(self):
        model = _valid_cooke_model()
        # Make L1 a steep biconvex with negative ET -> critical knife-edge
        model["surfaces"][1]["radius"] = 12.0
        model["surfaces"][1]["thickness"] = 1.0
        model["surfaces"][1]["semi_diameter"] = 10.0
        model["surfaces"][2]["radius"] = -12.0
        report = run_diagnostics(model)
        self.assertFalse(report.passed)
        self.assertTrue(any(d.code == "OFG008" and d.severity == Severity.CRITICAL for d in report.diagnostics))

        # Concentric meniscus (R1=30, R2=28, CT=2.0 -> Karow Z small) -> warning
        model2 = _valid_cooke_model()
        model2["surfaces"][1]["radius"] = 30.0
        model2["surfaces"][1]["thickness"] = 2.0
        model2["surfaces"][1]["semi_diameter"] = 5.0
        model2["surfaces"][2]["radius"] = 28.0
        model2["surfaces"][2]["semi_diameter"] = 5.0
        report2 = run_diagnostics(model2)
        self.assertTrue(any(d.code == "OFG008" and d.severity == Severity.WARNING for d in report2.diagnostics))

    def test_quality_gates_on_snapshot_never_opens_zemax(self):
        with patch(
            "core.zos_session.ZOSSession.get_instance",
            side_effect=AssertionError("Snapshot gate must never open Zemax"),
        ):
            res = run_quality_gates_on_snapshot({"model": _valid_cooke_model()})
        self.assertEqual(res["status"], "success")
        self.assertTrue(res["passed"])
        self.assertEqual(res["gates_run"], 8)


class AGFThermalPureTests(unittest.TestCase):
    def test_synthetic_agf_parses_ed_td_it_and_models_thermal_transmission(self):
        agf_text = "\n".join(
            [
                "NM TESTGLASS 2 517642.25 1.5168 64.17 0 1",
                "GC Synthetic N-BK7 like glass",
                "ED 7.10 8.30 2.51 -0.0009 0",
                "CD 1.03961212 0.00600069867 0.231792344 0.0200179144 1.01046945 103.560653 0.0 0.0",
                "TD 1.86e-6 1.31e-8 -1.37e-11 4.34e-7 6.27e-10 0.17 20.0",
                "LD 0.30 2.50",
                "IT 0.35 0.92 25.0",
                "IT 0.587 0.993 25.0",
            ]
        )
        with tempfile.TemporaryDirectory(prefix="agf-pure-") as tmp:
            path = os.path.join(tmp, "SYNTH.agf")
            with open(path, "wb") as fh:
                fh.write(agf_text.encode("utf-16"))
            catalog = read_agf_extended(path)

        self.assertIn("TESTGLASS", catalog)
        g = catalog["TESTGLASS"]
        self.assertAlmostEqual(g.tce_low_ppm, 7.10, places=6)
        self.assertAlmostEqual(g.thermal_expansion_per_k, 7.10e-6, places=10)
        self.assertTrue(g.has_thermal_dispersion)
        self.assertAlmostEqual(g.ref_temp_c, 20.0, places=6)
        self.assertEqual(len(g.transmission_points), 2)

        def _sellmeier(wl):
            b1, c1, b2, c2, b3, c3 = g.coefficients[:6]
            w2 = wl * wl
            return math.sqrt(1.0 + b1 * w2 / (w2 - c1) + b2 * w2 / (w2 - c2) + b3 * w2 / (w2 - c3))

        n_20 = _sellmeier(0.5875618)
        n_60 = schott_thermal_relative_index(_sellmeier, 0.5875618, 60.0, 1.0, g.thermal_coeffs, g.ref_temp_c)
        self.assertGreater(abs(n_60 - n_20), 5e-5)
        self.assertGreater(edlen_air_index(0.5875618, 20.0, 1.0), 1.00025)

        k_587 = extinction_k_from_it(0.587, g.transmission_points)
        self.assertGreater(k_587, 0.0)
        t_25 = internal_transmission_at(0.587, 25.0, g.transmission_points)
        self.assertAlmostEqual(t_25, 0.993, places=6)
        t_10 = internal_transmission_at(0.587, 10.0, g.transmission_points)
        self.assertGreater(t_10, t_25)

    def test_real_local_glasscat_if_present(self):
        glass_dir = str(Path.home() / "Documents" / "Zemax" / "Glasscat")
        schott_path = os.path.join(glass_dir, "SCHOTT.AGF")
        cdgm_path = os.path.join(glass_dir, "CDGM.AGF")
        if os.path.isfile(schott_path):
            schott = read_agf_extended(schott_path)
            nbk7 = schott["N-BK7"]
            self.assertAlmostEqual(nbk7.tce_low_ppm, 7.1, places=3)
            self.assertTrue(nbk7.has_thermal_dispersion)
            self.assertGreater(len(nbk7.transmission_points), 5)
        if os.path.isfile(cdgm_path):
            cdgm = read_agf_extended(cdgm_path)
            hk9l = cdgm["H-K9L"]
            self.assertAlmostEqual(hk9l.tce_low_ppm, 7.6, places=3)
            self.assertTrue(hk9l.has_thermal_dispersion)
            self.assertGreater(len(hk9l.transmission_points), 5)


if __name__ == "__main__":
    unittest.main()
