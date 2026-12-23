"""Read-only duck-typed ZOS-API session adapter for OptilandEngine and snapshots.

Allows existing mature OptiForge drawing, barrel, spacing, mount-interface, and
SolidWorks assembly tools (which read ``ZOSSession.get_instance().system``) to
run against an ``OptilandEngine`` or an engine-neutral ``PrescriptionSnapshot``
with zero modifications to those tools and zero Zemax OpticStudio calls.
"""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple


class _MeritOperandType:
    TOTR = "TOTR"
    INDX = "INDX"
    EFFL = "EFFL"
    EFLY = "EFLY"
    EXPD = "EXPD"
    AXCL = "AXCL"
    SSAG = "SSAG"


class _TiltDecenterProxy:
    def __init__(
        self,
        bx: float = 0.0,
        by: float = 0.0,
        tx: float = 0.0,
        ty: float = 0.0,
        tz: float = 0.0,
    ):
        self.BeforeSurfaceDecenterX = float(bx)
        self.BeforeSurfaceDecenterY = float(by)
        self.BeforeSurfaceTiltX = float(tx)
        self.BeforeSurfaceTiltY = float(ty)
        self.BeforeSurfaceTiltZ = float(tz)
        self.AfterSurfaceDecenterX = 0.0
        self.AfterSurfaceDecenterY = 0.0
        self.AfterSurfaceTiltX = 0.0
        self.AfterSurfaceTiltY = 0.0
        self.AfterSurfaceTiltZ = 0.0


def _map_zos_surface_type(raw_type: str) -> str:
    key = str(raw_type or "Standard").strip().lower().replace("_", "").replace("-", "")
    mapping = {
        "standard": "Standard",
        "plane": "Standard",
        "evenasphere": "EvenAspheric",
        "evenaspheric": "EvenAspheric",
        "oddasphere": "OddAspheric",
        "oddaspheric": "OddAspheric",
        "paraxial": "Paraxial",
        "toroidal": "Toroidal",
        "diffractiongrating": "DiffractionGrating",
        "grating": "DiffractionGrating",
        "biconic": "Biconic",
        "coordinatebreak": "CoordinateBreak",
    }
    return mapping.get(key, raw_type or "Standard")


class _SurfaceProxy:
    def __init__(self, row: Dict[str, Any], td: Optional[_TiltDecenterProxy] = None):
        r = float(row.get("radius", float("inf")))
        self.Radius = 0.0 if (r == 0.0 or math.isinf(r) or abs(r) > 1e10) else r
        t = float(row.get("thickness", 0.0))
        self.Thickness = float("inf") if math.isinf(t) else t
        mat = str(row.get("material") or "").strip()
        self.Material = "" if mat.upper() in {"AIR", "NONE"} else mat
        sd = float(row.get("semi_diameter", 0.0) or 0.0)
        self.SemiDiameter = sd
        msd = row.get("mechanical_semi_diameter")
        self.MechanicalSemiDiameter = float(msd) if msd is not None else sd
        self.Conic = float(row.get("conic", 0.0) or 0.0)
        self.Type = _map_zos_surface_type(str(row.get("type", "Standard")))
        self.TypeName = self.Type
        self.Coating = str(row.get("coating") or "")
        self.Comment = str(row.get("comment") or "")
        self.IsStop = bool(row.get("is_stop", False))
        self.TiltDecenterData = td or _TiltDecenterProxy()


class _LDEProxy:
    def __init__(self, surfaces: List[_SurfaceProxy]):
        self._surfaces = surfaces
        self.NumberOfSurfaces = len(surfaces)

    def GetSurfaceAt(self, index: int) -> _SurfaceProxy:
        return self._surfaces[int(index)]


class _WavelengthsProxy:
    def __init__(self, waves: List[Dict[str, Any]]):
        self._waves = [
            SimpleNamespace(
                Wavelength=float(w.get("wavelength_um", 0.5875618)),
                IsPrimary=bool(w.get("is_primary", False)),
                Weight=float(w.get("weight", 1.0)),
            )
            for w in waves
        ]
        if self._waves and not any(w.IsPrimary for w in self._waves):
            self._waves[0].IsPrimary = True
        self.NumberOfWavelengths = len(self._waves)

    def GetWavelength(self, index_1based: int):
        return self._waves[int(index_1based) - 1]


class _FieldsProxy:
    def __init__(self, fields: List[Dict[str, Any]], field_type: str):
        self._field_type = str(field_type or "Angle")
        self._fields = [
            SimpleNamespace(
                X=float(f.get("x", 0.0)),
                Y=float(f.get("y", 0.0)),
                Weight=float(f.get("weight", 1.0)),
            )
            for f in fields
        ]
        self.NumberOfFields = len(self._fields)

    def GetFieldType(self) -> str:
        return self._field_type

    def GetField(self, index_1based: int):
        return self._fields[int(index_1based) - 1]


class _SystemDataProxy:
    def __init__(self, sys_data: Dict[str, Any]):
        gen = sys_data.get("general") or sys_data.get("settings") or {}
        self.Aperture = SimpleNamespace(
            ApertureType=str(gen.get("aperture_type", "EntrancePupilDiameter")),
            ApertureValue=float(gen.get("aperture_value", 0.0) or 0.0),
        )
        self.Fields = _FieldsProxy(
            list(sys_data.get("fields") or [{"x": 0.0, "y": 0.0, "weight": 1.0}]),
            str(gen.get("field_type", "Angle")),
        )
        self.Wavelengths = _WavelengthsProxy(
            list(sys_data.get("wavelengths") or [{"wavelength_um": 0.5875618, "is_primary": True, "weight": 1.0}])
        )


def _scalar_val(val: Any) -> float:
    if hasattr(val, "item"):
        arr = val.reshape(-1) if hasattr(val, "reshape") else val
        if getattr(arr, "size", 1) >= 1:
            return float(arr[0]) if hasattr(arr, "__getitem__") else float(arr.item())
    if isinstance(val, (list, tuple)) and val:
        return _scalar_val(val[0])
    return float(val)


class _MFEProxy:
    def __init__(
        self,
        *,
        sys_data: Dict[str, Any],
        engine: Optional[Any] = None,
    ):
        self._sys_data = sys_data
        self._engine = engine
        self._waves = _WavelengthsProxy(
            list(sys_data.get("wavelengths") or [{"wavelength_um": 0.5875618, "is_primary": True}])
        )

    def GetOperandValue(
        self,
        op_type: Any,
        p1: int = 0,
        p2: int = 0,
        p3: int = 0,
        p4: int = 0,
        p5: int = 0,
        p6: int = 0,
        p7: int = 0,
        p8: int = 0,
    ) -> float:
        key = str(op_type).upper()
        if self._engine is not None:
            optic = self._engine.optic
            if key == "TOTR":
                return float(_scalar_val(optic.surfaces.total_track))
            if key == "INDX":
                surf_idx = int(p1)
                w_idx = max(1, int(p2) or 1)
                wl = float(self._waves.GetWavelength(w_idx).Wavelength)
                surf = optic.surfaces[surf_idx]
                mat = getattr(surf, "material_post", None)
                if mat is None:
                    return 1.0
                return float(_scalar_val(mat.n(wl)))
            if key == "EFFL":
                return float(_scalar_val(optic.paraxial.f2()))
            if key == "EFLY":
                try:
                    return float(_scalar_val(optic.paraxial.f2_range(int(p1), int(p2))))
                except Exception:
                    return float(_scalar_val(optic.paraxial.f2()))
            if key == "EXPD":
                try:
                    return float(_scalar_val(optic.paraxial.XPD()))
                except Exception:
                    return float(_scalar_val(optic.paraxial.EPD()))
            if key == "AXCL":
                if self._waves.NumberOfWavelengths < 2:
                    return 0.0
                from core.optics_kernel.analysis import ChromaticFocalShift

                wls = [self._waves.GetWavelength(i).Wavelength for i in range(1, self._waves.NumberOfWavelengths + 1)]
                lo, hi = min(wls), max(wls)
                if hi <= lo:
                    return 0.0
                cfs = ChromaticFocalShift(optic, wavelength_range=(lo, hi), num_points=25)
                return float(cfs.max_focal_shift())
            if key == "SSAG":
                idx = int(p1)
                if 0 <= idx < len(optic.surfaces):
                    return float(_scalar_val(optic.surfaces[idx].geometry.sag(x=float(p3), y=float(p4))))
                return 0.0
            return 0.0

        # Snapshot-only fallback
        surfs = self._sys_data.get("surfaces") or []
        parax = self._sys_data.get("paraxial") or {}
        if key == "TOTR":
            vals = [float(s.get("thickness", 0.0)) for s in surfs[1:-1]]
            return sum(vals) if all(math.isfinite(v) for v in vals) else float("nan")
        if key == "EFFL" or key == "EFLY":
            return float(parax.get("efl_mm", 0.0) or 0.0)
        if key == "EXPD":
            return float(parax.get("epd_mm", 0.0) or 0.0)
        if key == "INDX":
            return float("nan")
        if key == "SSAG":
            idx = int(p1)
            if not (0 <= idx < len(surfs)):
                return 0.0
            row = surfs[idx]
            r_xy = math.hypot(float(p3), float(p4))
            r2 = r_xy * r_xy
            radius = float(row.get("radius", 0.0) or 0.0)
            c = 0.0 if (radius == 0.0 or not math.isfinite(radius)) else (1.0 / radius)
            k = float(row.get("conic", 0.0) or 0.0)
            disc = 1.0 - (1.0 + k) * (c * c) * r2
            sag = 0.0 if c == 0.0 else (c * r2 / (1.0 + math.sqrt(max(0.0, disc))))
            params = row.get("params") or {}
            coeffs = params.get("coefficients") if isinstance(params, dict) else None
            if isinstance(coeffs, (list, tuple)):
                r_pow = r2
                for coeff in coeffs:
                    sag += float(coeff or 0.0) * r_pow
                    r_pow *= r2
            return float(sag)
        return 0.0


class _ZOSAPIProxy:
    Editors = SimpleNamespace(MFE=SimpleNamespace(MeritOperandType=_MeritOperandType))


class OptilandZOSSessionAdapter:
    """Read-only ZOS-API session adapter backed directly by ``OptilandEngine``."""

    def __init__(self, engine: Any):
        self._engine = engine
        sys_data = engine.get_system_data()
        surf_proxies: List[_SurfaceProxy] = []
        for idx, row in enumerate(sys_data["surfaces"]):
            td = _TiltDecenterProxy()
            try:
                cs = engine.optic.surfaces[idx].geometry.cs
                bx = float(_scalar_val(getattr(cs, "x", 0.0)))
                by = float(_scalar_val(getattr(cs, "y", 0.0)))
                tx = math.degrees(float(_scalar_val(getattr(cs, "rx", 0.0))))
                ty = math.degrees(float(_scalar_val(getattr(cs, "ry", 0.0))))
                tz = math.degrees(float(_scalar_val(getattr(cs, "rz", 0.0))))
                td = _TiltDecenterProxy(bx=bx, by=by, tx=tx, ty=ty, tz=tz)
            except Exception:
                pass
            surf_proxies.append(_SurfaceProxy(row, td=td))

        self.is_connected = True
        self.mode = "Optiland"
        self.current_filepath = engine.current_filepath
        self.model_project = engine.model_project
        self.ZOSAPI = _ZOSAPIProxy()
        self.system = SimpleNamespace(
            LDE=_LDEProxy(surf_proxies),
            SystemData=_SystemDataProxy(sys_data),
            MFE=_MFEProxy(sys_data=sys_data, engine=engine),
        )


class SnapshotZOSSessionAdapter:
    """Pure-Python read-only ZOS-API session adapter backed by snapshot/model dicts."""

    def __init__(self, snapshot_or_model: Dict[str, Any]):
        model = snapshot_or_model.get("model") if isinstance(snapshot_or_model.get("model"), dict) else snapshot_or_model
        sys_data = {
            "general": dict(model.get("settings") or model.get("general") or {}),
            "surfaces": list(model.get("surfaces") or []),
            "fields": list(model.get("fields") or []),
            "wavelengths": list(model.get("wavelengths") or []),
            "paraxial": dict(model.get("paraxial") or {}),
        }
        surf_proxies = [_SurfaceProxy(row) for row in sys_data["surfaces"]]
        self.is_connected = True
        self.mode = "Snapshot"
        self.current_filepath = model.get("filepath")
        self.model_project = model.get("project")
        self.ZOSAPI = _ZOSAPIProxy()
        self.system = SimpleNamespace(
            LDE=_LDEProxy(surf_proxies),
            SystemData=_SystemDataProxy(sys_data),
            MFE=_MFEProxy(sys_data=sys_data, engine=None),
        )
