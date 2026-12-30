"""Offline regression tests for GB/T 4458.4 radial curvature annotations,
thin-rim GB/T 131 roughness placement, ideal-coating translation, and lean
production technical notes in ``tools/cad_export_tools.py``.
"""

import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import ezdxf
import matplotlib

matplotlib.use("Agg")

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tests.dxf_audit_helpers import audit_dxf_drawing_collisions
from tests.test_gbt13323_drawing_template import _make_mock_session
from tools.cad_export_tools import (
    _draw_dxf_center_cross,
    _draw_dxf_radial_dim_gbt,
    _setup_gbt13323_dxf_document,
    zemax_export_optical_drawing,
)


def _thin_and_steep_test_session():
    """Synthetic multi-element system covering:
    - E1: steep negative meniscus with concave front flat land (short R1=-13.76, R2=-21.63, thin ET ~2.5 mm)
    - E2: thin biconvex + negative doublet (R1=+38.03 in-frame, R2=-57.41 Z-jog, R3=+84.45 Z-jog, I.995 AR)
    """
    surfaces = [
        (0.0, float("inf"), "", 0.0, 0.0, "", False),
        (0.0, 19.0, "", 4.0, 0.0, "", True),                       # 1 STOP
        (-13.76, 2.78, "H-K9L", 9.8, 0.0, "I.995", False),         # 2 E1 front deep concave (flat land CA=19.6, OD=26)
        (-21.63, 0.60, "", 13.0, 0.0, "I.995", False),             # 3 E1 rear convex
        (84.45, 3.20, "H-ZF4A", 17.0, 0.0, "I.995", False),        # 4 E2a front
        (38.03, 8.52, "H-FK61", 17.0, 0.0, "", False),             # 5 E2 cemented
        (-57.41, 20.04, "", 17.0, 0.0, "I.995", False),            # 6 E2b rear (thin ET ~1.93 mm)
        (0.0, 0.0, "", 8.0, 0.0, "", False),                       # 7 IMG
    ]
    sess = _make_mock_session(surfaces, efl=32.5, expd=8.0)
    lde = sess.system.LDE
    lde.GetSurfaceAt(2).MechanicalSemiDiameter = 13.0
    lde.GetSurfaceAt(3).MechanicalSemiDiameter = 13.0
    lde.GetSurfaceAt(4).MechanicalSemiDiameter = 17.0
    lde.GetSurfaceAt(5).MechanicalSemiDiameter = 17.0
    lde.GetSurfaceAt(6).MechanicalSemiDiameter = 17.0
    return sess


class TestDrawingRadialAndLeanNotes(unittest.TestCase):

    def test_radial_centers_on_axis_thin_rim_roughness_zero_collisions_and_lean_notes(self):
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.cad_export_tools.ZOSSession.get_instance",
            return_value=_thin_and_steep_test_session(),
        ):
            res = zemax_export_optical_drawing(
                output_dir=tmp,
                project_name="radial_lean_test",
                drawing_standard="GB/T 13323",
                iso_tolerance_grade="Precision",
                export_assembly=True,
                generate_2d_plot=False,
                export_dxf=True,
                od_source="model",
                split_cemented=True,
                language="zh",
            )
            self.assertEqual(res["status"], "success", msg=str(res))

            # Every exported element/doublet/split-singlet DXF must pass ALL collision & on-axis gates with 0 issues
            for dwg in res["element_drawings"]:
                dxf_path = dwg["dxf_drawing_file"]
                audit = audit_dxf_drawing_collisions(dxf_path)
                self.assertEqual(
                    audit["issue_count"],
                    0,
                    msg=f"Element {dwg['element_index']} ({os.path.basename(dxf_path)}) failed audit: {audit['issues']}",
                )

                # Lean notes check on real exported DXF text entities in the bottom-left notes region
                doc = ezdxf.readfile(dxf_path)
                note_texts = [
                    e.dxf.text.strip()
                    for e in doc.modelspace().query("TEXT")
                    if e.dxf.insert[0] < 112.0 and 12.0 <= e.dxf.insert[1] <= 102.0
                ]
                numbered_items = [t for t in note_texts if t[:2] in ("1、", "2、", "3、", "4、", "5、")]
                self.assertGreaterEqual(len(numbered_items), 2, msg=f"Missing notes in {dxf_path}: {note_texts}")
                self.assertLessEqual(len(numbered_items), 3, msg=f"Notes too verbose in {dxf_path}: {numbered_items}")
                joined = "\n".join(note_texts)
                self.assertNotIn("I.995", joined, msg=f"Raw Zemax coating code leaked into DXF notes: {joined}")
                self.assertNotIn("表面粗糙度 1.6", joined)
                self.assertNotIn("表面疵病", joined)
                self.assertNotIn("优质光学玻璃", joined)
                self.assertNotIn("环氧树脂", joined)
                self.assertIn("632.8", joined)

            # Verify assembly DXF passes audit and has lean <=3-line notes without redundant EFL/BFL repetition
            asm = res["assembly_drawing"]
            asm_audit = audit_dxf_drawing_collisions(asm["assembly_dxf_file"])
            self.assertEqual(asm_audit["issue_count"], 0, msg=f"Assembly audit failed: {asm_audit['issues']}")
            asm_doc = ezdxf.readfile(asm["assembly_dxf_file"])
            asm_note_texts = [
                e.dxf.text.strip()
                for e in asm_doc.modelspace().query("TEXT")
                if e.dxf.insert[0] < 112.0 and 12.0 <= e.dxf.insert[1] <= 102.0
            ]
            asm_numbered = [t for t in asm_note_texts if t[:2] in ("1、", "2、", "3、", "4、", "5、")]
            self.assertLessEqual(len(asm_numbered), 3, msg=f"Assembly notes too verbose: {asm_numbered}")
            asm_joined = "\n".join(asm_note_texts)
            self.assertNotIn("I.995", asm_joined)
            self.assertNotIn("后截距", asm_joined)

    def test_audit_catches_off_axis_radial_center_cross(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc, msp = _setup_gbt13323_dxf_document()
            axis_y = 128.0
            msp.add_line((115.0, axis_y), (265.0, axis_y), dxfattribs={"layer": "3_AXIS"})
            # Draw a slanted radial label and an intentionally floating off-axis '+' cross
            _draw_dxf_radial_dim_gbt(
                msp,
                p_surf=(190.0, 148.0),
                center_paper=(130.0, axis_y),
                label="R60.000",
                jog_spec={"straight": True, "target_cross": (130.0, axis_y), "show_center_cross": False},
            )
            _draw_dxf_center_cross(msp, (130.0, axis_y + 6.5), half_size=1.8)
            bad_dxf = os.path.join(tmp, "off_axis_center.dxf")
            doc.saveas(bad_dxf)

            audit = audit_dxf_drawing_collisions(bad_dxf)
            types = {it["type"] for it in audit["issues"]}
            self.assertIn("radial_center_off_axis", types, msg=f"Expected radial_center_off_axis, got: {audit['issues']}")


if __name__ == "__main__":
    unittest.main()
