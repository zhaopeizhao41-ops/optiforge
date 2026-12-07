"""Offline M3 tests (runs in d:\\optiforge\\.venv without Optiland or Zemax)."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import ezdxf

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.cad import export_optical_system_to_step
from core.engines import (
    SnapshotZOSSessionAdapter,
    assert_single_standard_overrides,
    format_gbt13323_overrides,
    format_iso10110_overrides,
)
from core.engines.tolerance_bridge import (
    gbt_nd_class_to_delta_n,
    parse_arcmin,
    parse_iso_3,
    parse_symmetric_mm,
)
from core.zos_session import ZOSSession, zos_session_override
from tools.cad_export_tools import (
    audit_dxf_drawing_collisions,
    zemax_export_optical_drawing,
)


def _clean_singlet_snapshot():
    return {
        "model": {
            "name": "OfflineCleanSinglet",
            "settings": {
                "aperture_type": "EntrancePupilDiameter",
                "aperture_value": 18.0,
                "field_type": "Angle",
            },
            "wavelengths": [
                {"index": 1, "wavelength_um": 0.48613, "weight": 1.0, "is_primary": False},
                {"index": 2, "wavelength_um": 0.58756, "weight": 1.0, "is_primary": True},
                {"index": 3, "wavelength_um": 0.65627, "weight": 1.0, "is_primary": False},
            ],
            "fields": [
                {"index": 1, "x": 0.0, "y": 0.0, "weight": 1.0},
                {"index": 2, "x": 0.0, "y": 3.0, "weight": 1.0},
            ],
            "surfaces": [
                {"index": 0, "type": "Standard", "radius": float("inf"), "thickness": float("inf"), "material": "", "semi_diameter": 0.0},
                {"index": 1, "type": "Standard", "radius": 80.0, "thickness": 6.0, "material": "N-BK7", "semi_diameter": 12.0, "mechanical_semi_diameter": 14.0, "coating": "AR-VIS", "is_stop": True},
                {"index": 2, "type": "Standard", "radius": -80.0, "thickness": 76.0, "material": "", "semi_diameter": 12.0, "mechanical_semi_diameter": 14.0, "coating": "AR-VIS"},
                {"index": 3, "type": "Standard", "radius": float("inf"), "thickness": 0.0, "material": "", "semi_diameter": 6.0},
            ],
        }
    }


def _sample_doublet_snapshot():
    return {
        "model": {
            "name": "OfflineDoublet",
            "settings": {
                "aperture_type": "EntrancePupilDiameter",
                "aperture_value": 20.0,
                "field_type": "Angle",
            },
            "wavelengths": [
                {"index": 1, "wavelength_um": 0.48613, "weight": 1.0, "is_primary": False},
                {"index": 2, "wavelength_um": 0.58756, "weight": 1.0, "is_primary": True},
                {"index": 3, "wavelength_um": 0.65627, "weight": 1.0, "is_primary": False},
            ],
            "fields": [
                {"index": 1, "x": 0.0, "y": 0.0, "weight": 1.0},
                {"index": 2, "x": 0.0, "y": 3.0, "weight": 1.0},
            ],
            "surfaces": [
                {"index": 0, "type": "Standard", "radius": float("inf"), "thickness": float("inf"), "material": "", "semi_diameter": 0.0},
                {"index": 1, "type": "Standard", "radius": 61.5, "thickness": 6.0, "material": "N-BK7", "semi_diameter": 13.0, "mechanical_semi_diameter": 14.5, "coating": "AR-VIS", "is_stop": True},
                {"index": 2, "type": "Standard", "radius": -41.5, "thickness": 2.5, "material": "N-SF2", "semi_diameter": 13.0, "mechanical_semi_diameter": 14.5},
                {"index": 3, "type": "Standard", "radius": -168.0, "thickness": 95.3, "material": "", "semi_diameter": 13.0, "mechanical_semi_diameter": 14.5, "coating": "AR-VIS"},
                {"index": 4, "type": "Standard", "radius": float("inf"), "thickness": 0.0, "material": "", "semi_diameter": 6.0},
            ],
        }
    }


class OfflineM3Tests(unittest.TestCase):
    def test_snapshot_adapter_drives_untouched_drawing_exporter_without_zemax(self):
        from tools import project_manager as pm

        snap = _clean_singlet_snapshot()
        with tempfile.TemporaryDirectory(prefix="optiforge-m3-snap-") as tmp:
            with (
                patch.object(pm, "OUTPUT_BASE_DIR", tmp),
                patch.object(pm, "ACTIVE_PROJECT_FILE", os.path.join(tmp, ".active_project.json")),
                patch.object(ZOSSession, "_initialize", side_effect=AssertionError("Must never initialize ZOS")),
            ):
                pm.set_active_project("m3_snap_draw")
                adapter = SnapshotZOSSessionAdapter(snap)
                with zos_session_override(adapter):
                    self.assertIs(ZOSSession.get_instance(), adapter)
                    res_gb = zemax_export_optical_drawing(
                        drawing_standard="GB/T 13323",
                        language="zh",
                        od_source="model",
                        generate_2d_plot=False,
                    )
                    res_iso = zemax_export_optical_drawing(
                        drawing_standard="ISO 10110",
                        language="en",
                        od_source="model",
                        generate_2d_plot=False,
                        output_dir=os.path.join(tmp, "iso_out"),
                    )
                self.assertEqual(res_gb["status"], "success")
                self.assertEqual(res_iso["status"], "success")
                for dwg in res_gb["element_drawings"] + res_iso["element_drawings"]:
                    dxf_path = dwg["dxf_drawing_file"]
                    self.assertTrue(os.path.isfile(dxf_path))
                    audit = audit_dxf_drawing_collisions(dxf_path)
                    self.assertEqual(audit["issue_count"], 0, audit)
                    doc = ezdxf.readfile(dxf_path)
                    self.assertGreater(len(list(doc.modelspace())), 20)

    def test_pure_step_exporter_handles_doublet_concave_flat_land_and_asphere(self):
        with tempfile.TemporaryDirectory(prefix="optiforge-step-offline-") as tmp:
            # 1. Doublet -> 2 B-Reps
            p_dbl = os.path.join(tmp, "doublet.step")
            res_dbl = export_optical_system_to_step(
                _sample_doublet_snapshot()["model"]["surfaces"],
                p_dbl,
                system_name="OfflineDoublet",
                od_source="model",
                validate=True,
            )
            self.assertEqual(res_dbl["status"], "success")
            self.assertEqual(res_dbl["solid_count"], 2)
            self.assertEqual(res_dbl["validation"]["manifold_solid_brep"], 2)
            self.assertEqual(res_dbl["validation"]["closed_shell"], 2)
            self.assertEqual(res_dbl["validation"]["open_shell"], 0)
            self.assertEqual(res_dbl["validation"]["pure_white_color_count"], 0)

            # 2. Concave meniscus with flat land (front R=-45 < 0, CA=8 < OD=10; rear R=-30)
            p_conc = os.path.join(tmp, "concave_meniscus.step")
            conc_surfs = [
                {"index": 0, "radius": float("inf"), "thickness": float("inf"), "material": ""},
                {"index": 1, "radius": -45.0, "thickness": 5.0, "material": "N-BK7", "semi_diameter": 8.0, "mechanical_semi_diameter": 10.0},
                {"index": 2, "radius": -30.0, "thickness": 20.0, "material": "", "semi_diameter": 8.0, "mechanical_semi_diameter": 10.0},
                {"index": 3, "radius": float("inf"), "thickness": 0.0, "material": "", "semi_diameter": 4.0},
            ]
            res_conc = export_optical_system_to_step(conc_surfs, p_conc, od_source="model", validate=True)
            self.assertEqual(res_conc["solid_count"], 1)
            self.assertGreaterEqual(res_conc["validation"]["plane"], 1)

            # 3. EvenAsphere -> emits B_SPLINE_SURFACE_WITH_KNOTS
            p_asph = os.path.join(tmp, "asphere.step")
            asph_surfs = [
                {"index": 0, "radius": float("inf"), "thickness": float("inf"), "material": ""},
                {
                    "index": 1,
                    "radius": 25.84,
                    "conic": -0.7795,
                    "params": {"coefficients": [6.59e-5, 1.54e-6, 0.0]},
                    "thickness": 5.0,
                    "material": "N-BK7",
                    "semi_diameter": 10.0,
                },
                {"index": 2, "radius": float("inf"), "thickness": 46.5, "material": "", "semi_diameter": 10.0},
                {"index": 3, "radius": float("inf"), "thickness": 0.0, "material": "", "semi_diameter": 4.0},
            ]
            res_asph = export_optical_system_to_step(asph_surfs, p_asph, validate=True)
            self.assertEqual(res_asph["solid_count"], 1)
            self.assertIn("B_SPLINE_SURFACE_WITH_KNOTS", Path(p_asph).read_text(encoding="ascii"))

    def test_tolerance_bridge_parsers_and_single_standard_isolation(self):
        self.assertAlmostEqual(parse_arcmin("1'"), 1.0)
        self.assertAlmostEqual(parse_arcmin('30"'), 0.5)
        self.assertAlmostEqual(parse_symmetric_mm("±0.02"), 0.02)
        self.assertEqual(parse_iso_3("3(1/0.5)"), (3.0, 1.0))
        self.assertAlmostEqual(gbt_nd_class_to_delta_n("2C"), 0.0005)

        gb_ov = format_gbt13323_overrides(
            {"fringes": 2.0, "irregularity": 0.25, "tilt_arcmin": 0.5, "delta_nd": 0.0002, "ct_tol_mm": 0.015, "elements": {"1": {"ct_tol_mm": 0.015}}}
        )
        assert_single_standard_overrides("GB/T 13323", gb_ov)
        self.assertEqual(gb_ov["common"]["N"], "2")
        self.assertEqual(gb_ov["common"]["wedge_chi"], '30"')

        iso_ov = format_iso10110_overrides(
            {"fringes": 3.0, "irregularity": 0.5, "tilt_arcmin": 1.0, "delta_nd": 0.0005, "ct_tol_mm": 0.02}
        )
        assert_single_standard_overrides("ISO 10110", iso_ov)
        self.assertEqual(iso_ov["common"]["iso_3_val"], "3(0.5)")
        self.assertEqual(iso_ov["common"]["iso_4_val"], "1'")

        with self.assertRaises(ValueError):
            assert_single_standard_overrides("GB/T 13323", iso_ov)
        with self.assertRaises(ValueError):
            assert_single_standard_overrides("ISO 10110", gb_ov)


if __name__ == "__main__":
    unittest.main()
