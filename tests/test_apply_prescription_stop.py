"""Offline regression test for ZOS-API IsStop handling in zemax_apply_prescription.

In real ZOS-API, assigning `surf.IsStop = False` on surfaces after `stop_index`
can shift the Stop surface away from `stop_index` (to `NumberOfSurfaces - 2`).
`zemax_apply_prescription` must only set `IsStop = True` on the target stop
surface and never write `IsStop = False` to other surfaces.
"""

import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.zos_session import zos_session_override
from tools.surface_tools import zemax_apply_prescription


class _FakeSurface:
    def __init__(self, idx, lde):
        self._idx = idx
        self._lde = lde
        self.Radius = 1e18
        self.Thickness = 0.0
        self.Material = ""
        self.SemiDiameter = 10.0
        self.MechanicalSemiDiameter = 11.0
        self.Conic = 0.0
        self.Comment = ""
        self.Type = "Standard"
        self.is_stop_writes = []

    @property
    def IsStop(self):
        return self._lde.stop_idx == self._idx

    @IsStop.setter
    def IsStop(self, value):
        self.is_stop_writes.append(bool(value))
        # Reproduce real ZOS-API quirk: writing IsStop=False on a non-stop surface
        # shifts stop toward the last non-image surface.
        if bool(value):
            self._lde.stop_idx = self._idx
        else:
            if 0 < self._idx < self._lde.NumberOfSurfaces - 1:
                self._lde.stop_idx = self._idx


class _FakeLDE:
    def __init__(self):
        self.stop_idx = 1
        self._surfaces = [_FakeSurface(i, self) for i in range(3)]

    @property
    def NumberOfSurfaces(self):
        return len(self._surfaces)

    def GetSurfaceAt(self, i):
        return self._surfaces[i]

    def InsertNewSurfaceAt(self, idx):
        s = _FakeSurface(idx, self)
        self._surfaces.insert(idx, s)
        for k, surf in enumerate(self._surfaces):
            surf._idx = k
        return s

    def RemoveSurfaceAt(self, idx):
        self._surfaces.pop(idx)
        for k, surf in enumerate(self._surfaces):
            surf._idx = k


class TestApplyPrescriptionStop(unittest.TestCase):
    def test_apply_prescription_sets_stop_without_false_writes(self):
        lde = _FakeLDE()
        sd = SimpleNamespace(
            RayAiming=SimpleNamespace(RayAiming="Off"),
            Aperture=SimpleNamespace(ApertureType="EntrancePupilDiameter", ApertureValue=4.0),
            Fields=SimpleNamespace(NumberOfFields=1),
            Wavelengths=SimpleNamespace(NumberOfWavelengths=1),
        )
        fake_session = SimpleNamespace(
            is_connected=True,
            model_project="unit_test_proj",
            current_filepath=None,
            last_recovery_file=None,
            system=SimpleNamespace(LDE=lde, SystemData=sd, CopySystem=lambda: SimpleNamespace(SaveAs=lambda p: True)),
            ZOSAPI=SimpleNamespace(),
            snapshot_recovery=lambda: None,
            save_recovery_snapshot=lambda: None,
        )

        surfaces = [
            {"radius": "inf", "thickness": "inf", "material": ""},
            {"radius": "inf", "thickness": 20.0, "material": "", "semi_diameter": 5.0, "is_stop": True},
            {"radius": 50.0, "thickness": 5.0, "material": "N-BK7", "semi_diameter": 15.0},
            {"radius": -50.0, "thickness": 40.0, "material": "", "semi_diameter": 15.0},
            {"radius": "inf", "thickness": 0.0, "material": ""},
        ]

        with patch("tools.project_manager.get_active_project_name", return_value="unit_test_proj"), \
             patch("tools.system_tools.get_current_design_proposal", return_value={"user_confirmed_to_simulate": True}), \
             patch("core.zos_session.ZOSSession._instance", fake_session), \
             zos_session_override(fake_session):
            res = zemax_apply_prescription(
                surfaces=surfaces,
                stop_surface=1,
                allow_warnings=True,
            )

        self.assertEqual(res.get("status"), "success", msg=str(res))
        self.assertEqual(lde.stop_idx, 1, msg=f"Expected stop at S1, got S{lde.stop_idx}")
        self.assertTrue(lde.GetSurfaceAt(1).IsStop)
        for i in range(lde.NumberOfSurfaces):
            self.assertNotIn(
                False,
                lde.GetSurfaceAt(i).is_stop_writes,
                msg=f"Surface {i} received forbidden IsStop=False write",
            )


if __name__ == "__main__":
    unittest.main()
