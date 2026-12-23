"""Offline regression tests for rectangular flat optical plate / dichroic mirror
pure GB/T 13323-2009 & ISO 10110 engineering drawings (`export_optical_plate_drawing`).
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

import ezdxf
import matplotlib

matplotlib.use("Agg")

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tools.cad_export_tools import export_optical_plate_drawing


class OpticalPlateDrawingTests(unittest.TestCase):
    def test_dichroic_plate_gbt13323_zh_zero_collisions(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            res = export_optical_plate_drawing(
                output_dir=tmp_dir,
                drawing_code="DM745-01",
                drawing_name="45° 长波通二向色镜\n(745LP · 38×52×3)",
                length_mm=52.0,
                width_mm=38.0,
                thickness_mm=3.0,
                ca_length_mm=48.0,
                ca_width_mm=34.0,
                material="JGS1",
                n_fringe="1",
                delta_n_fringe="0.25",
                surface_defect_b="III",
                parallelism_arcsec=30.0,
                drawing_standard="GB/T 13323",
                language="zh",
                export_pdf=True,
            )
            self.assertEqual(res["status"], "success")
            self.assertTrue(res["passed_all_gates"])
            self.assertEqual(res["collision_audit"]["issue_count"], 0, res["collision_audit"]["issues"])
            self.assertEqual(res["text_overlaps"], [])
            self.assertTrue(os.path.isfile(res["dxf_file"]))
            self.assertTrue(os.path.isfile(res["png_file"]))
            self.assertTrue(os.path.isfile(res["pdf_file"]))
            self.assertTrue(os.path.isfile(res["markdown_file"]))
            self.assertTrue(12.5 <= res["mass_g"] <= 13.5)

            doc = ezdxf.readfile(res["dxf_file"])
            texts = [
                (e.dxf.text if e.dxftype() == "TEXT" else e.plain_text()).strip()
                for e in doc.modelspace()
                if e.dxftype() in ("TEXT", "MTEXT")
            ]
            self.assertIn("∞", texts)
            self.assertNotIn("∞mm", texts)
            self.assertNotIn("—mm", texts)
            self.assertIn("JGS1", texts)
            self.assertIn("DM745-01", texts)

            with open(res["markdown_file"], "r", encoding="utf-8") as mf:
                md_text = mf.read()
            self.assertIn("GB/T 13323-2009", md_text)
            self.assertNotIn("ISO 10110", md_text)
            self.assertNotIn("MIL-PRF", md_text)

    def test_optical_plate_iso10110_en_zero_collisions(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            res = export_optical_plate_drawing(
                output_dir=tmp_dir,
                drawing_code="BS-50",
                drawing_name="45 deg Dichroic Plate\n(38x52x3.0 UVFS)",
                length_mm=52.0,
                width_mm=38.0,
                thickness_mm=3.0,
                ca_length_mm=48.0,
                ca_width_mm=34.0,
                material="UVFS",
                s1_label="S1 Dichroic",
                s2_label="S2 AR Coat",
                arrow_label="Arrow to S1",
                drawing_standard="ISO 10110",
                language="en",
                export_pdf=False,
            )
            self.assertEqual(res["status"], "success")
            self.assertTrue(res["passed_all_gates"])
            self.assertEqual(res["collision_audit"]["issue_count"], 0, res["collision_audit"]["issues"])
            self.assertEqual(res["text_overlaps"], [])
            self.assertTrue(os.path.isfile(res["dxf_file"]))

    def test_optical_plate_invalid_ca_rejected(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            with self.assertRaises(ValueError):
                export_optical_plate_drawing(
                    output_dir=tmp_dir,
                    length_mm=50.0,
                    width_mm=38.0,
                    ca_length_mm=50.0,
                    ca_width_mm=34.0,
                )


if __name__ == "__main__":
    unittest.main()
