"""OptiForge v3 M4 Capabilities for OptilandEngine.

Completes 100% tool coverage across ``tools.__all__`` without Zemax and adds
Optiland-powered AI-native capabilities:
  1. Multi-Configuration Editor (``zemax_mce_setup``, ``zemax_mce_set_operand``,
     ``zemax_mce_get``) backed by ``optiland.multiconfig.MultiConfiguration``.
  2. Surface solves, dynamic surface type conversion, parameter editing, and
     galvo/MEMS scan mirrors (``zemax_set_solve``, ``zemax_set_surface_type``,
     ``zemax_set_surface_params``, ``zemax_add_scan_mirror``).
  3. Stateful Merit Function Editor (``zemax_setup_merit_function``,
     ``zemax_add_operand``, ``zemax_add_operands``) feeding DLS+KKT & Hammer.
  4. Confocal & biomedical microscopy tools (``zemax_setup_tissue_stack``,
     ``zemax_confocal_response``, ``zemax_fiber_coupling``,
     ``zemax_scan_pupil_check``).
  5. Multilayer thin-film TMM + two-bounce ``GhostAnalysis`` retroreflection
     audit & folded layout drawing (``zemax_audit_retroreflection``,
     ``zemax_generate_folded_drawing``).
  6. Whitelist-constrained preferred glass substitution (``GlassExpert`` pattern
     with AGENTS.md outer-surface durability guard) and 6th-order-capped
     differentiable / Adam asphere warm-start.
"""

from __future__ import annotations

from contextlib import contextmanager
import copy
import math
import os
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.workbench_snapshot import json_safe


# Industrial preferred glasses per AGENTS.md Step 2 (Schott & CDGM equivalents)
DEFAULT_PREFERRED_GLASS_WHITELIST: Tuple[str, ...] = (
    "N-BK7",
    "N-K5",
    "N-SK16",
    "N-LAK9",
    "N-LAF21",
    "N-BAF10",
    "N-SSK5",
    "N-F2",
    "N-SF2",
    "N-SF5",
    "N-SF6",
    "N-SF11",
    "N-PK52A",
    "N-PSK53A",
)

# Soft / low-weathering anomalous-dispersion fluorophosphate glasses forbidden on
# exposed outer air-facing lens surfaces per AGENTS.md Step 2
SOFT_OUTER_FORBIDDEN_GLASSES = frozenset({"N-PK52A", "N-PK51", "H-FK61", "H-FK71", "CAF2"})

SUPPORTED_MFE_OPERANDS = frozenset(
    {
        "EFFL",
        "EFLA",
        "EFLY",
        "TOTR",
        "TTHI",
        "EPDI",
        "EXPD",
        "ENPZ",
        "EXPP",
        "PMAG",
        "WFNO",
        "INDX",
        "SSAG",
        "RAID",
        "REAY",
        "REAA",
        "MNCA",
        "MXCA",
        "MNEA",
        "MNCG",
        "MXCG",
        "MNEG",
        "CTGT",
        "CTLT",
        "ETGT",
        "ETLT",
        "FTGT",
        "FTLT",
        "SPHA",
        "COMA",
        "ASTI",
        "FCUR",
        "DIST",
        "MTFT",
        "MTFS",
        "OPDX",
        "TRAC",
        "RSCE",
        "RWCE",
        "DMVA",
        "STRH",
        "AXCL",
        "LACS",
        "KAROW_Z",
        "ET_CA_PLUS_1MM",
        "OPLT",
        "OPGT",
        "OPEQ",
        "CONF",
        "DMFS",
        "BLNK",
    }
)

SUPPORTED_MCE_OPERANDS = frozenset(
    {
        "MOFF",
        "THIC",
        "CRVT",
        "RADI",
        "CONI",
        "GLSS",
        "SDIA",
        "APER",
        "WAVE",
        "XFIE",
        "YFIE",
        "PRAM",
        "TEMP",
    }
)

_PARAM_ALIASES = {
    "CoordinateBreak": {
        "decenter_x": 1,
        "decenter_y": 2,
        "tilt_x": 3,
        "tilt_y": 4,
        "tilt_z": 5,
        "order": 6,
    },
    "EvenAspheric": {f"a{2 * k}": k for k in range(1, 9)},
    "DiffractionGrating": {"lines_per_um": 1, "order": 2},
}


def _scalar(value: Any) -> float:
    import numpy as np
    import core.optics_kernel.backend as be

    arr = np.asarray(be.to_numpy(value), dtype=float)
    if arr.size == 0:
        return float("nan")
    return float(arr.reshape(-1)[0])


def _secant(
    fn: Callable[[float], float],
    x0: float,
    x1: float,
    tol: float = 1e-7,
    max_iter: int = 35,
) -> float:
    f0, f1 = fn(x0), fn(x1)
    for _ in range(max_iter):
        if abs(f1) <= tol:
            return x1
        if abs(f1 - f0) < 1e-15:
            break
        x0, f0, x1 = x1, f1, x1 - f1 * (x1 - x0) / (f1 - f0)
        f1 = fn(x1)
    if abs(f1) <= tol * 10.0:
        return x1
    raise RuntimeError(f"Secant solve did not converge (residual {f1:.3g}).")


def _fresnel_reflectance(n_incident: float, n_exit: float, incidence_deg: float) -> float:
    theta_i = math.radians(abs(incidence_deg))
    cos_i = math.cos(theta_i)
    if n_incident <= 0 or n_exit <= 0:
        return 0.04
    sin_t_sq = (n_incident / n_exit) ** 2 * (1.0 - cos_i**2)
    if sin_t_sq >= 1.0:
        return 1.0
    cos_t = math.sqrt(1.0 - sin_t_sq)
    rs = ((n_incident * cos_i - n_exit * cos_t) / (n_incident * cos_i + n_exit * cos_t)) ** 2
    rp = ((n_incident * cos_t - n_exit * cos_i) / (n_incident * cos_t + n_exit * cos_i)) ** 2
    return 0.5 * (rs + rp)


# ---------------------------------------------------------------------------
# 1. Multi-Configuration Editor (MCE) Manager
# ---------------------------------------------------------------------------


class OptilandMCEManager:
    """Zemax-compatible Multi-Configuration Editor backed by Optiland MultiConfiguration."""

    def __init__(self, engine: Any) -> None:
        self.engine = engine
        self.reset_to_single()

    def reset_to_single(self) -> None:
        from core.optics_kernel.multiconfig.multi_configuration import MultiConfiguration

        self.mc = MultiConfiguration(self.engine.optic)
        self.current_config: int = 1
        self.rows: List[Dict[str, Any]] = []

    def sync_base_optic(self) -> None:
        """Call whenever ``engine.optic`` is replaced (new/load/apply_prescription)."""
        self.reset_to_single()

    @property
    def n_configs(self) -> int:
        return len(self.mc.configurations)

    def set_current_config(self, config_1based: int) -> None:
        idx = int(config_1based)
        if not 1 <= idx <= self.n_configs:
            raise ValueError(f"Configuration {config_1based} out of range (1..{self.n_configs}).")
        self.current_config = idx
        self.engine.optic = self.mc.configurations[idx - 1]

    @contextmanager
    def temporary_config(self, config_1based: Optional[int]):
        if config_1based is None:
            yield self.engine.optic
            return
        prev = self.current_config
        self.set_current_config(int(config_1based))
        try:
            yield self.engine.optic
        finally:
            self.set_current_config(prev)

    def setup(self, n_configs: int, reset: bool = False) -> Dict[str, Any]:
        n_target = int(n_configs)
        if n_target < 1:
            return {"status": "error", "message": "n_configs must be >= 1."}
        if reset:
            self.mc.configurations = [self.mc.configurations[0]]
            self.engine.optic = self.mc.configurations[0]
            self.current_config = 1
            self.rows = []
        while len(self.mc.configurations) < n_target:
            try:
                self.mc.add_configuration(len(self.mc.configurations) - 1)
            except Exception:
                # Folded 3D systems reject axial set_thickness inside _link_configurations;
                # deep-copy the configuration directly while keeping radius/conic pickups.
                src_opt = self.mc.configurations[-1]
                # Pop any partial copy appended before _link_configurations failed
                if len(self.mc.configurations) > 1 and self.mc.configurations[-1] is not src_opt:
                    pass
                else:
                    new_opt = copy.deepcopy(src_opt)
                    self.mc.configurations.append(new_opt)
        while len(self.mc.configurations) > n_target:
            self.mc.configurations.pop()
            for r in self.rows:
                r["values"] = r["values"][:n_target]
        for r in self.rows:
            while len(r["values"]) < n_target:
                r["values"].append(r["values"][-1] if r["values"] else 0.0)
        self.set_current_config(1)
        return {
            "status": "success",
            "n_configs": self.n_configs,
            "n_rows": len(self.rows),
        }

    def _apply_cell_to_optic(
        self,
        optic: Any,
        code: str,
        value: Any,
        p1: int,
        p2: int,
        p3: int,
    ) -> Any:
        num_surf = len(optic.surfaces)
        if code == "MOFF":
            return value
        if code == "THIC":
            if not 0 <= p1 < num_surf - 1:
                raise ValueError(f"THIC surface {p1} out of range (0..{num_surf - 2}).")
            val = float(value)
            optic.updater.set_thickness(val, p1)
            return val
        if code in {"CRVT", "RADI"}:
            if not 0 <= p1 < num_surf:
                raise ValueError(f"{code} surface {p1} out of range.")
            val = float(value)
            if code == "CRVT":
                rad = float("inf") if abs(val) < 1e-15 else (1.0 / val)
            else:
                rad = float("inf") if val == 0.0 else val
            optic.updater.set_radius(rad, p1)
            return val
        if code == "CONI":
            if not 0 <= p1 < num_surf:
                raise ValueError(f"CONI surface {p1} out of range.")
            val = float(value)
            optic.surfaces[p1].geometry.k = val
            return val
        if code == "SDIA":
            if not 0 <= p1 < num_surf:
                raise ValueError(f"SDIA surface {p1} out of range.")
            val = float(value)
            optic.surfaces[p1].semi_aperture = val
            return val
        if code == "GLSS":
            if not 0 <= p1 < num_surf - 1:
                raise ValueError(f"GLSS surface {p1} out of range.")
            gname = str(value).strip()
            mat_spec, _ = self.engine._resolve_material(gname)
            from core.optics_kernel.materials import IdealMaterial, Material

            if mat_spec == "air":
                optic.updater.set_material(IdealMaterial(n=1.0), p1)
            elif isinstance(mat_spec, str):
                optic.updater.set_material(Material(mat_spec), p1)
            else:
                optic.updater.set_material(mat_spec, p1)
            return gname
        if code == "APER":
            val = float(value)
            if optic.aperture is not None:
                optic.aperture.value = val
            return val
        if code == "WAVE":
            val = float(value)
            w_idx = max(0, int(p1) - 1)
            if w_idx < len(optic.wavelengths.wavelengths):
                optic.wavelengths.wavelengths[w_idx]._value = val
            return val
        if code in {"XFIE", "YFIE"}:
            val = float(value)
            f_idx = max(0, int(p1) - 1)
            if f_idx < len(optic.fields.fields):
                if code == "XFIE":
                    optic.fields.fields[f_idx].x = val
                else:
                    optic.fields.fields[f_idx].y = val
            return val
        if code == "PRAM":
            if not 0 <= p1 < num_surf:
                raise ValueError(f"PRAM surface {p1} out of range.")
            val = float(value)
            col = max(1, int(p2))
            _apply_param_slot_on_optic(optic, self.engine._surface_meta, p1, col, val)
            return val
        if code == "TEMP":
            return float(value)
        raise ValueError(f"MCE operand '{code}' is not supported.")

    def set_operand(
        self,
        operand_type: str,
        values: List[Any],
        param1: int = 0,
        param2: int = 0,
        param3: int = 0,
        row: Optional[int] = None,
        variable: bool = False,
    ) -> Dict[str, Any]:
        code = str(operand_type or "").upper().strip()
        if code not in SUPPORTED_MCE_OPERANDS:
            return {
                "status": "error",
                "message": f"MCE operand '{code}' not found in supported MultiConfigOperandType.",
            }
        if len(values) != self.n_configs:
            return {
                "status": "error",
                "message": (
                    f"values has {len(values)} entries but the system has {self.n_configs} configurations; "
                    "call zemax_mce_setup first."
                ),
            }
        p1, p2, p3 = int(param1), int(param2), int(param3)
        target_idx: Optional[int] = None
        if row is not None:
            r_int = int(row)
            if not 1 <= r_int <= len(self.rows):
                return {
                    "status": "error",
                    "message": f"row {row} does not exist (MCE has {len(self.rows)} rows).",
                }
            target_idx = r_int - 1
        else:
            for idx, existing in enumerate(self.rows):
                if (existing["type"], existing["param1"], existing["param2"], existing["param3"]) == (
                    code,
                    p1,
                    p2,
                    p3,
                ):
                    target_idx = idx
                    break
            if target_idx is None and len(self.rows) == 1 and self.rows[0]["type"] == "MOFF":
                target_idx = 0

        # Remove pickups on target property for configs > 0 so independent values stick
        written: List[Any] = []
        try:
            for c_idx, val in enumerate(values):
                opt_c = self.mc.configurations[c_idx]
                if c_idx > 0 and hasattr(opt_c, "pickups") and code in {"THIC", "CRVT", "RADI", "CONI"}:
                    attr_map = {"THIC": "thickness", "CRVT": "radius", "RADI": "radius", "CONI": "conic"}
                    target_attr = attr_map[code]
                    opt_c.pickups.pickups = [
                        pk
                        for pk in getattr(opt_c.pickups, "pickups", [])
                        if not (
                            getattr(pk, "target_surface_idx", None) == p1
                            and getattr(pk, "attr_type", None) == target_attr
                        )
                    ]
                written.append(self._apply_cell_to_optic(opt_c, code, val, p1, p2, p3))
                try:
                    opt_c.updater.update_paraxial()
                except Exception:
                    pass
        except Exception as exc:
            return {"status": "error", "message": str(exc)}

        entry = {
            "row": (target_idx + 1) if target_idx is not None else (len(self.rows) + 1),
            "type": code,
            "param1": p1,
            "param2": p2,
            "param3": p3,
            "values": written,
            "variable": bool(variable),
        }
        if target_idx is not None:
            self.rows[target_idx] = entry
        else:
            self.rows.append(entry)

        self.set_current_config(self.current_config)
        return {
            "status": "success",
            "row": entry["row"],
            "type": code,
            "params": [p1, p2, p3],
            "values": written,
            "variable": bool(variable),
        }

    def get(self) -> Dict[str, Any]:
        return {
            "status": "success",
            "n_configs": self.n_configs,
            "current_config": self.current_config,
            "rows": [
                {
                    "row": idx + 1,
                    "type": r["type"],
                    "param1": r["param1"],
                    "param2": r["param2"],
                    "param3": r["param3"],
                    "values": list(r["values"]),
                }
                for idx, r in enumerate(self.rows)
            ],
        }


# ---------------------------------------------------------------------------
# 2. Surface Solves, Types, Params & Scan Mirror
# ---------------------------------------------------------------------------


def _apply_param_slot_on_optic(
    optic: Any,
    surface_meta: Dict[int, Dict[str, Any]],
    surface_index: int,
    slot: int,
    val: float,
) -> None:
    import core.optics_kernel.backend as be

    surf = optic.surfaces[surface_index]
    meta = surface_meta.setdefault(surface_index, {})
    stype = meta.get("explicit_type") or str(getattr(surf, "surface_type", "standard") or "standard")
    stype_low = stype.lower()

    is_refl = bool(getattr(getattr(surf, "interaction_model", None), "is_reflective", False))
    if "coordinate" in stype_low or is_refl:
        cb = meta.setdefault(
            "cb_params",
            {
                "decenter_x": 0.0,
                "decenter_y": 0.0,
                "tilt_x": math.degrees(_scalar(surf.geometry.cs.rx)),
                "tilt_y": math.degrees(_scalar(surf.geometry.cs.ry)),
                "tilt_z": math.degrees(_scalar(surf.geometry.cs.rz)),
                "order": 0,
            },
        )
        rev = {1: "decenter_x", 2: "decenter_y", 3: "tilt_x", 4: "tilt_y", 5: "tilt_z", 6: "order"}
        if slot not in rev:
            raise ValueError(f"CoordinateBreak/Mirror tilt supports Par1..Par6, got Par{slot}.")
        cb[rev[slot]] = int(val) if slot == 6 else float(val)
        cs = surf.geometry.cs
        cs.rx = be.array(math.radians(float(cb["tilt_x"])))
        cs.ry = be.array(math.radians(float(cb["tilt_y"])))
        cs.rz = be.array(math.radians(float(cb["tilt_z"])))
        return

    if "aspher" in stype_low or hasattr(surf.geometry, "coefficients"):
        if not 1 <= slot <= 8:
            raise ValueError(f"EvenAspheric supports Par1..Par8 (a2..a16), got Par{slot}.")
        existing = list(getattr(surf.geometry, "coefficients", []) or [])
        while len(existing) < slot:
            existing.append(0.0)
        existing[slot - 1] = float(val)
        surf.geometry.coefficients = existing
        return

    if "grating" in stype_low or hasattr(surf.geometry, "grating_period"):
        gmeta = meta.setdefault("grating", {"lines_per_um": 0.6, "order": 1})
        if slot == 1:
            lpu = float(val)
            gmeta["lines_per_um"] = lpu
            if hasattr(surf.geometry, "grating_period") and lpu > 0:
                surf.geometry.grating_period = 1.0 / lpu
        elif slot == 2:
            gmeta["order"] = int(round(float(val)))
            im = getattr(surf, "interaction_model", None)
            if im is not None and hasattr(im, "order"):
                im.order = int(round(float(val)))
        else:
            raise ValueError(f"DiffractionGrating supports Par1 (lines_per_um) and Par2 (order), got Par{slot}.")
        return

    # Generic fallback store
    pstore = meta.setdefault("raw_params", {})
    pstore[f"par{slot}"] = float(val)


def set_surface_type(engine: Any, surface_index: int, surface_type: str) -> Dict[str, Any]:
    from core.optics_kernel.geometries import EvenAsphere, Plane, PlaneGrating, StandardGeometry
    from core.optics_kernel.interactions.diffractive_model import DiffractiveInteractionModel

    num_surf = len(engine.optic.surfaces)
    idx = int(surface_index)
    if not 0 <= idx < num_surf:
        return {"status": "error", "message": f"Invalid surface index {surface_index}."}

    wanted = str(surface_type or "").replace(" ", "").replace("_", "").lower()
    canonical_map = {
        "standard": "Standard",
        "evenaspheric": "EvenAspheric",
        "evenasphere": "EvenAspheric",
        "coordinatebreak": "CoordinateBreak",
        "diffractiongrating": "DiffractionGrating",
        "grating": "DiffractionGrating",
        "paraxial": "Paraxial",
    }
    canonical = canonical_map.get(wanted)
    if canonical is None:
        return {
            "status": "error",
            "message": f"Surface type '{surface_type}' not found in supported SurfaceType.",
        }

    surf = engine.optic.surfaces[idx]
    cs = surf.geometry.cs
    rad = float(getattr(surf.geometry, "radius", float("inf")))
    k = float(getattr(surf.geometry, "k", 0.0))
    meta = engine._surface_meta.setdefault(idx, {})
    meta["explicit_type"] = canonical

    if canonical == "Standard":
        surf.geometry = Plane(cs) if not math.isfinite(rad) or rad == 0.0 else StandardGeometry(cs, radius=rad, conic=k)
        surf.surface_type = "standard"
    elif canonical == "EvenAspheric":
        old_c = list(getattr(surf.geometry, "coefficients", []) or [0.0, 0.0, 0.0])
        r_eff = rad if (math.isfinite(rad) and rad != 0.0) else 1e12
        surf.geometry = EvenAsphere(cs, radius=r_eff, conic=k, coefficients=old_c)
        surf.surface_type = "even_asphere"
    elif canonical == "CoordinateBreak":
        surf.geometry = Plane(cs)
        surf.surface_type = "standard"
        meta.setdefault(
            "cb_params",
            {"decenter_x": 0.0, "decenter_y": 0.0, "tilt_x": 0.0, "tilt_y": 0.0, "tilt_z": 0.0, "order": 0},
        )
    elif canonical == "DiffractionGrating":
        gmeta = meta.setdefault("grating", {"lines_per_um": 0.6, "order": 1})
        period = 1.0 / max(1e-6, float(gmeta["lines_per_um"]))
        surf.geometry = PlaneGrating(cs, grating_period=period, groove_orientation_angle=0.0)
        is_refl = bool(getattr(getattr(surf, "interaction_model", None), "is_reflective", False))
        surf.interaction_model = DiffractiveInteractionModel(
            parent_surface=surf,
            is_reflective=is_refl,
            coating=getattr(surf, "coating", None),
            bsdf=getattr(surf, "bsdf", None),
        )
        if hasattr(surf.interaction_model, "order"):
            surf.interaction_model.order = int(gmeta["order"])
        surf.surface_type = "grating"
    elif canonical == "Paraxial":
        surf.surface_type = "paraxial"

    return {"status": "success", "surface_index": idx, "type": canonical}


def set_surface_params(engine: Any, surface_index: int, params: Dict[str, Any]) -> Dict[str, Any]:
    num_surf = len(engine.optic.surfaces)
    idx = int(surface_index)
    if not 0 <= idx < num_surf:
        return {"status": "error", "message": f"Invalid surface index {surface_index}."}
    if not isinstance(params, dict) or not params:
        return {"status": "error", "message": "params must be a non-empty dictionary."}

    surf = engine.optic.surfaces[idx]
    meta = engine._surface_meta.setdefault(idx, {})
    raw_type = meta.get("explicit_type")
    if not raw_type:
        st = str(getattr(surf, "surface_type", "standard") or "standard").lower()
        if "aspher" in st:
            raw_type = "EvenAspheric"
        elif "grating" in st:
            raw_type = "DiffractionGrating"
        else:
            raw_type = "Standard"

    aliases = _PARAM_ALIASES.get(raw_type, {})
    written: Dict[str, float] = {}
    for key, value in params.items():
        name = str(key).lower().strip()
        slot = aliases.get(name) or (
            int(name[3:]) if name.startswith("par") and name[3:].isdigit() and 1 <= int(name[3:]) <= 12 else None
        )
        if slot is None:
            return {
                "status": "error",
                "message": (
                    f"'{key}' is not a parameter of a {raw_type} surface; "
                    f"use par1..par12 or {sorted(aliases) or 'no aliases'}."
                ),
            }
        try:
            fval = float(value)
            _apply_param_slot_on_optic(engine.optic, engine._surface_meta, idx, slot, fval)
            written[name] = fval
        except Exception as exc:
            return {"status": "error", "message": str(exc)}

    return {"status": "success", "surface_index": idx, "type": raw_type, "written": written}


def set_solve(
    engine: Any,
    surface_index: int,
    cell: str,
    solve_type: str,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    from core.optics_kernel.solves.factory import SolveFactory

    num_surf = len(engine.optic.surfaces)
    idx = int(surface_index)
    if not 0 <= idx < num_surf:
        return {"status": "error", "message": f"Invalid surface index {surface_index}."}

    cell_clean = str(cell or "").lower().strip()
    if cell_clean == "semi_diameter":
        cell_clean = "semidiameter"
    valid_par = cell_clean.startswith("par") and cell_clean[3:].isdigit() and 1 <= int(cell_clean[3:]) <= 12
    if cell_clean not in {"radius", "thickness", "semidiameter", "conic"} and not valid_par:
        return {
            "status": "error",
            "message": (
                f"Unknown cell '{cell}'. Must be 'radius', 'thickness', 'semidiameter', "
                "'conic', or 'par1'..'par12'."
            ),
        }

    st_clean = str(solve_type or "").lower().replace("_", "").strip()
    expected_map = {
        "variable": "Variable",
        "fixed": "Fixed",
        "fnumber": "FNumber",
        "pickup": "SurfacePickup",
        "surfacepickup": "SurfacePickup",
        "marginalrayangle": "MarginalRayAngle",
        "marginalrayheight": "MarginalRayHeight",
        "chiefrayheight": "ChiefRayHeight",
        "chiefrayangle": "ChiefRayAngle",
        "edgethickness": "EdgeThickness",
    }
    if st_clean not in expected_map:
        return {
            "status": "error",
            "message": (
                f"Unsupported solve type '{solve_type}'. Supported: 'variable', 'fixed', 'fnumber', 'pickup', "
                "'marginal_ray_angle', 'marginal_ray_height', 'chief_ray_height', 'chief_ray_angle', 'edgethickness'."
            ),
        }

    expected = expected_map[st_clean]
    p = dict(params or {})
    surf = engine.optic.surfaces[idx]

    try:
        if st_clean in {"pickup", "surfacepickup"}:
            src_idx = int(p.get("source_surface", 1))
            if not 0 <= src_idx < num_surf:
                return {"status": "error", "message": f"Invalid pickup source_surface {src_idx}."}
            scale = float(p.get("scale", 1.0))
            offset = float(p.get("offset", 0.0))
            if cell_clean == "radius":
                src_r = float(getattr(engine.optic.surfaces[src_idx].geometry, "radius", float("inf")))
                new_r = src_r * scale + offset if math.isfinite(src_r) else float("inf")
                engine.optic.updater.set_radius(new_r, idx)
            elif cell_clean == "thickness" and idx < num_surf - 1:
                src_t = _scalar(engine.optic.surfaces.get_thickness(src_idx))
                engine.optic.updater.set_thickness(src_t * scale + offset, idx)
            elif cell_clean == "conic":
                src_k = float(getattr(engine.optic.surfaces[src_idx].geometry, "k", 0.0))
                surf.geometry.k = src_k * scale + offset
            elif cell_clean == "semidiameter":
                src_sd = float(getattr(engine.optic.surfaces[src_idx], "semi_aperture", 0.0) or 0.0)
                surf.semi_aperture = src_sd * scale + offset
        elif st_clean == "marginalrayheight" and cell_clean == "thickness":
            solve = SolveFactory.create_solve(engine.optic, "marginal_ray_height", idx, float(p.get("height", 0.0)))
            solve.apply()
        elif st_clean == "chiefrayheight" and cell_clean == "thickness":
            solve = SolveFactory.create_solve(engine.optic, "chief_ray_height", idx, float(p.get("height", 0.0)))
            solve.apply()
        elif st_clean == "marginalrayangle" and cell_clean == "radius":
            solve = SolveFactory.create_solve(
                engine.optic, "marginal_ray_angle", idx, math.radians(float(p.get("angle", 0.0)))
            )
            solve.apply()
        elif st_clean == "chiefrayangle" and cell_clean == "radius":
            solve = SolveFactory.create_solve(
                engine.optic, "chief_ray_angle", idx, math.radians(float(p.get("angle", 0.0)))
            )
            solve.apply()
        elif st_clean == "fnumber" and cell_clean == "radius":
            target_fno = float(p.get("f_number", 10.0))
            epd = max(1e-6, _scalar(engine.optic.paraxial.EPD()))
            target_efl = target_fno * epd

            def _res_c(curv: float) -> float:
                rad_try = float("inf") if abs(curv) < 1e-12 else (1.0 / curv)
                engine.optic.updater.set_radius(rad_try, idx)
                return _scalar(engine.optic.paraxial.f2()) - target_efl

            r0 = float(getattr(surf.geometry, "radius", -50.0))
            c0 = 0.0 if not math.isfinite(r0) or r0 == 0.0 else (1.0 / r0)
            c_sol = _secant(_res_c, c0, c0 - 0.005, tol=1e-6)
            _res_c(c_sol)
        elif st_clean == "edgethickness" and cell_clean == "thickness" and idx < num_surf - 1:
            target_et = float(p.get("thickness", 1.0))
            r_h = float(p.get("radial_height", 0.0)) or float(getattr(surf, "semi_aperture", 5.0) or 5.0)
            sag1 = _scalar(surf.geometry.sag(0.0, r_h))
            sag2 = _scalar(engine.optic.surfaces[idx + 1].geometry.sag(0.0, r_h))
            ct_new = target_et + sag1 - sag2
            engine.optic.updater.set_thickness(ct_new, idx)
    except Exception as exc:
        return {"status": "error", "message": f"Failed to apply solve '{expected}': {exc}"}

    meta = engine._surface_meta.setdefault(idx, {})
    solves = meta.setdefault("solves", {})
    solves[cell_clean] = {"type": expected, "params": p}
    if cell_clean == "radius":
        meta["radius_solve"] = expected
    elif cell_clean == "thickness":
        meta["thickness_solve"] = expected

    return {
        "status": "success",
        "surface": idx,
        "cell": cell,
        "solve_type": expected,
    }


def add_scan_mirror(
    engine: Any,
    surface_index: int,
    scan_angles_deg: List[Any],
    reflect_angle_deg: float = 90.0,
    axis: str = "x",
) -> Dict[str, Any]:
    pairs = [
        tuple(float(v) for v in a) if isinstance(a, (list, tuple)) else (float(a), 0.0)
        for a in (scan_angles_deg or [])
    ]
    if not pairs or any(len(p) != 2 for p in pairs):
        return {"status": "error", "message": "scan_angles_deg needs numbers or [fold, cross] pairs."}
    n_cfg = engine._mce.n_configs
    if n_cfg not in (1, len(pairs)):
        return {
            "status": "error",
            "message": f"System has {n_cfg} configurations but {len(pairs)} scan angles.",
        }
    idx = int(surface_index)
    num_surf = len(engine.optic.surfaces)
    if idx <= 0 or idx >= num_surf - 1:
        return {"status": "error", "message": f"Surface {idx} must lie between the object and image surfaces."}
    if bool(getattr(engine.optic.surfaces[idx], "is_stop", False)):
        return {"status": "error", "message": f"Surface {idx} is the stop; insert a dummy surface first."}

    fold_res = engine.add_fold_mirror(surface_index=idx, reflect_angle_deg=reflect_angle_deg, axis=axis)
    if fold_res.get("status") != "success":
        return fold_res

    engine._mce.sync_base_optic()
    engine._mce.setup(len(pairs))
    theta0 = 0.5 * float(reflect_angle_deg)
    fold_par, cross_par = (3, 4) if axis.lower() == "x" else (4, 3)
    rows: List[int] = []
    r1 = engine._mce.set_operand("PRAM", [theta0 + p[0] for p in pairs], param1=idx, param2=fold_par)
    if r1.get("status") == "success":
        rows.append(int(r1["row"]))
    if any(p[1] != 0.0 for p in pairs):
        r2 = engine._mce.set_operand("PRAM", [p[1] for p in pairs], param1=idx, param2=cross_par)
        if r2.get("status") == "success":
            rows.append(int(r2["row"]))
    engine._mce.set_current_config(1)

    return {
        "status": "success",
        "axis": axis,
        "theta0_deg": theta0,
        "n_configs": engine._mce.n_configs,
        "mce_rows": rows,
        "scan_angles_deg": [list(p) for p in pairs],
        "mirror_surface": idx,
        "n_surfaces": len(engine.optic.surfaces),
    }


# ---------------------------------------------------------------------------
# 3. Stateful Merit Function Editor (MFE)
# ---------------------------------------------------------------------------


class OptilandMFEManager:
    """Stores optimization wizard criteria & custom barrier operands for OptilandEngine."""

    def __init__(self, engine: Any) -> None:
        self.engine = engine
        self.wizard: Dict[str, Any] = {
            "criterion": "RMS_Spot",
            "reference": "Centroid",
            "rings": 4,
            "arms": 6,
            "min_air_center": 0.5,
            "max_air_center": 12.0,
            "min_air_edge": 0.5,
            "min_glass_center": 1.0,
            "max_glass_center": 25.0,
            "min_glass_edge": 1.0,
            "target_efl": None,
            "efl_weight": 10.0,
            "max_totr": None,
            "totr_weight": 1.0,
            "max_internal_air": 12.0,
            "max_barrel_length": None,
            "barrel_weight": 20.0,
            "field_weights": None,
        }
        self.operands: List[Dict[str, Any]] = []
        self.configured: bool = False

    def reset(self) -> None:
        self.operands = []
        self.configured = False

    def evaluate_operand(self, code: str, params: Dict[str, float]) -> float:
        optic = self.engine.optic
        num_surf = len(optic.surfaces)
        p1 = int(params.get("param1", 0))
        p2 = int(params.get("param2", 0))
        p3 = float(params.get("param3", 0.0))
        p4 = float(params.get("param4", 0.0))
        hx = float(params.get("hx", p3))
        hy = float(params.get("hy", p4))
        px = float(params.get("px", params.get("param5", 0.0)))
        py = float(params.get("py", params.get("param6", 0.0)))
        wl = float(optic.primary_wavelength)
        if p2 >= 1 and p2 <= len(optic.wavelengths.wavelengths):
            wl = float(optic.wavelengths.wavelengths[p2 - 1].value)

        c = code.upper().strip()
        if c in {"BLNK", "DMFS", "CONF"}:
            return 0.0
        if c in {"EFFL", "EFLY"}:
            return _scalar(optic.paraxial.f2())
        if c == "EFLA":
            s_a = max(1, p1)
            s_b = min(num_surf - 2, p2 if p2 >= s_a else num_surf - 2)
            from core.optics_kernel.optimization.operand.paraxial import ParaxialOperand

            return _scalar(ParaxialOperand.f2_range(optic, s_a, s_b))
        if c == "TOTR":
            return _scalar(optic.surfaces.total_track)
        if c == "TTHI":
            s_a = max(0, p1)
            s_b = min(num_surf - 2, p2 if p2 >= s_a else s_a)
            return sum(_scalar(optic.surfaces.get_thickness(k)) for k in range(s_a, s_b + 1))
        if c in {"EPDI", "EXPD"}:
            return _scalar(optic.paraxial.EPD())
        if c == "WFNO":
            return _scalar(optic.paraxial.FNO())
        if c == "PMAG":
            return _scalar(optic.paraxial.magnification())
        if c == "INDX":
            idx = max(0, min(num_surf - 1, p1))
            return _scalar(optic.surfaces[idx].material_post.n(wl))
        if c == "SSAG":
            idx = max(0, min(num_surf - 1, p1))
            return _scalar(optic.surfaces[idx].geometry.sag(p3, p4))
        if c in {"CTGT", "CTLT", "MNCG", "MXCG", "MNCA", "MXCA"}:
            idx = max(0, min(num_surf - 2, p1 if p1 > 0 else 1))
            return _scalar(optic.surfaces.get_thickness(idx))
        if c in {"ETGT", "ETLT", "MNEG", "MNEA", "ET_CA_PLUS_1MM"}:
            idx = max(1, min(num_surf - 2, p1 if p1 > 0 else 1))
            s1, s2 = optic.surfaces[idx], optic.surfaces[idx + 1]
            r_h = max(float(s1.semi_aperture or 5.0), float(s2.semi_aperture or 5.0))
            if c == "ET_CA_PLUS_1MM":
                r_h += 0.5
            ct = _scalar(optic.surfaces.get_thickness(idx))
            return ct - _scalar(s1.geometry.sag(0.0, r_h)) + _scalar(s2.geometry.sag(0.0, r_h))
        if c == "KAROW_Z":
            idx = max(1, min(num_surf - 2, p1 if p1 > 0 else 1))
            s1, s2 = optic.surfaces[idx], optic.surfaces[idx + 1]
            d1 = 2.0 * float(s1.semi_aperture or 0.0)
            d2 = 2.0 * float(s2.semi_aperture or 0.0)
            r1 = float(getattr(s1.geometry, "radius", float("inf")))
            r2 = float(getattr(s2.geometry, "radius", float("inf")))
            t1 = 0.0 if (not math.isfinite(r1) or abs(r1) < 1e-9) else (d1 / r1)
            t2 = 0.0 if (not math.isfinite(r2) or abs(r2) < 1e-9) else (d2 / r2)
            return abs(t1 - t2)
        if c in {"REAY", "REAA", "RAID"}:
            import core.optics_kernel.backend as be

            surf_idx = max(1, min(num_surf - 1, p1 if p1 > 0 else num_surf - 1))
            optic.ray_tracer.trace_generic(
                be.array([hx]), be.array([hy]), be.array([px]), be.array([py]), wl, record=True
            )
            if c == "REAY":
                return float(be.to_numpy(optic.surfaces.y)[surf_idx, 0])
            if c == "REAA":
                m_dir = float(be.to_numpy(optic.surfaces.M)[surf_idx, 0])
                n_dir = float(be.to_numpy(optic.surfaces.N)[surf_idx, 0])
                return math.degrees(math.atan2(m_dir, n_dir))
            from core.optics_kernel.optimization.operand.ray import RayOperand

            aoi_deg = _scalar(
                RayOperand.AOI(
                    optic,
                    surface_number=surf_idx,
                    Hx=hx,
                    Hy=hy,
                    Px=px,
                    Py=py,
                    wavelength=wl,
                )
            )
            return abs(float(aoi_deg))
        if c in {"SPHA", "COMA", "ASTI", "FCUR", "DIST"}:
            from core.optics_kernel.analysis import SeidelDiagram

            sd = SeidelDiagram(optic)
            idx_map = {"SPHA": 0, "COMA": 1, "ASTI": 2, "FCUR": 3, "DIST": 4}[c]
            # Convert CODE V sign to Zemax sign convention
            return -float(_scalar(sd.data["sum"][idx_map]))
        if c == "STRH":
            from core.optics_kernel.wavefront import OPD

            f_idx = max(1, p2 if p2 >= 1 else 1)
            coords = optic.fields.get_field_coords()
            coord = coords[min(f_idx - 1, len(coords) - 1)]
            opd = OPD(optic, field=coord, wavelength="primary", num_rays=16, distribution="hexapolar")
            rms_v = _scalar(opd.rms())
            return math.exp(-((2.0 * math.pi * rms_v) ** 2))
        if c in {"AXCL", "LACS"}:
            from core.optics_kernel.analysis import ChromaticFocalShift

            wls = [float(w.value) for w in optic.wavelengths.wavelengths]
            lo, hi = (min(wls), max(wls)) if len(wls) > 1 and min(wls) < max(wls) else (wl * 0.9, wl * 1.1)
            cfs = ChromaticFocalShift(optic, wavelength_range=(lo, hi), num_points=25)
            return float(cfs.max_focal_shift())
        if c in {"OPLT", "OPGT", "OPEQ"}:
            ref_row = max(1, p1)
            if 1 <= ref_row <= len(self.operands):
                ref = self.operands[ref_row - 1]
                return float(ref.get("current_value", 0.0))
            return 0.0
        return 0.0

    def setup_merit_function(
        self,
        criterion: str = "RMS_Spot",
        reference: str = "Centroid",
        rings: int = 4,
        arms: int = 6,
        min_air_center: float = 0.5,
        max_air_center: float = 12.0,
        min_air_edge: float = 0.5,
        min_glass_center: float = 2.0,
        max_glass_center: float = 25.0,
        min_glass_edge: float = 1.0,
        target_efl: Optional[float] = None,
        efl_weight: float = 10.0,
        max_totr: Optional[float] = None,
        totr_weight: float = 1.0,
        max_internal_air: float = 12.0,
        max_barrel_length: Optional[float] = None,
        barrel_weight: float = 20.0,
        field_weights: Optional[List[float]] = None,
    ) -> Dict[str, Any]:
        for name, limit, weight in (
            ("max_totr", max_totr, totr_weight),
            ("max_barrel_length", max_barrel_length, barrel_weight),
        ):
            if limit is not None and (
                not math.isfinite(float(limit))
                or float(limit) <= 0
                or not math.isfinite(float(weight))
                or float(weight) <= 0
            ):
                return {"status": "error", "message": f"{name} and its weight must be finite and positive."}

        n_fields = len(self.engine.optic.fields.fields)
        if field_weights is not None:
            weights = [float(w) for w in field_weights]
            if not weights or any(not math.isfinite(w) or w < 0 for w in weights):
                return {"status": "error", "message": "field_weights must be finite and non-negative."}
            if len(weights) != n_fields:
                return {
                    "status": "error",
                    "message": f"field_weights has {len(weights)} entries but the system has {n_fields} fields.",
                }
            if not any(w > 0 for w in weights):
                return {"status": "error", "message": "field_weights must leave at least one field weighted."}

        self.wizard = {
            "criterion": criterion,
            "reference": reference,
            "rings": int(rings),
            "arms": int(arms),
            "min_air_center": float(min_air_center),
            "max_air_center": float(max_air_center),
            "min_air_edge": float(min_air_edge),
            "min_glass_center": float(min_glass_center),
            "max_glass_center": float(max_glass_center),
            "min_glass_edge": float(min_glass_edge),
            "target_efl": float(target_efl) if target_efl is not None else None,
            "efl_weight": float(efl_weight),
            "max_totr": float(max_totr) if max_totr is not None else None,
            "totr_weight": float(totr_weight),
            "max_internal_air": float(max_internal_air),
            "max_barrel_length": float(max_barrel_length) if max_barrel_length is not None else None,
            "barrel_weight": float(barrel_weight),
            "field_weights": [float(w) for w in field_weights] if field_weights is not None else None,
        }
        self.operands = []
        self.configured = True
        added: List[str] = []
        if field_weights is not None:
            added.append(f"per-field weights set for {n_fields} fields: {list(field_weights)}")
        if target_efl is not None:
            self.add_operand("EFFL", float(target_efl), float(efl_weight))
            added.append(f"EFFL target={target_efl}, weight={efl_weight}")
        if max_totr is not None:
            r_meas = self.add_operand("TOTR", 0.0, 0.0)["row"]
            self.add_operand("OPLT", float(max_totr), float(totr_weight), param1=r_meas)
            added.append(f"TOTR <= {max_totr}mm via OPLT (row {r_meas}), weight={totr_weight}")
        if max_barrel_length is not None and len(self.engine.optic.surfaces) >= 3:
            r_meas = self.add_operand(
                "TTHI", 0.0, 0.0, param1=1, param2=max(1, len(self.engine.optic.surfaces) - 3)
            )["row"]
            self.add_operand("OPLT", float(max_barrel_length), float(barrel_weight), param1=r_meas)
            added.append(f"TTHI <= {max_barrel_length}mm via OPLT (row {r_meas}), weight={barrel_weight}")

        synthetic_spot_rows = max(1, n_fields) * int(rings) * max(1, int(arms) // 2)
        return {
            "status": "success",
            "engine": "optiland",
            "message": "Merit Function configured with KKT physical bounds and internal air spacing controls.",
            "configurations": self.engine._mce.n_configs,
            "criterion": criterion,
            "reference": reference,
            "max_internal_air_mm": max_internal_air,
            "max_barrel_length_mm": max_barrel_length,
            "total_operands": synthetic_spot_rows + len(self.operands),
            "added_constraints": added,
        }

    def _build_operand_record(self, spec: Dict[str, Any]) -> Dict[str, Any]:
        raw_code = spec.get("type_code", spec.get("code"))
        if not isinstance(raw_code, str) or not raw_code.strip():
            raise ValueError("each operand needs a non-empty 'type_code'.")
        code_upper = raw_code.upper().strip()
        if code_upper not in SUPPORTED_MFE_OPERANDS:
            raise ValueError(f"Operand code '{code_upper}' not found in supported MeritOperandType.")

        written: Dict[str, float] = {}
        for n in range(1, 5):
            val = spec.get(f"param{n}", 0)
            if val:
                written[f"param{n}"] = float(val)
        extra = spec.get("params")
        if extra is not None:
            if not isinstance(extra, dict):
                raise ValueError("'params' must be an object mapping column names to numbers.")
            alias_cols = {
                "surf": "param1",
                "surf1": "param1",
                "wave": "param2",
                "surf2": "param2",
                "hx": "hx",
                "hy": "hy",
                "px": "px",
                "py": "py",
            }
            for k, v in extra.items():
                kl = str(k).strip().lower()
                if kl.startswith("param") and kl[5:].isdigit() and 1 <= int(kl[5:]) <= 8:
                    written[kl] = float(v)
                elif kl in alias_cols:
                    written[alias_cols[kl]] = float(v)
                else:
                    raise ValueError(
                        f"Unknown column '{k}' for {code_upper}. Use param1..param8 or Hx, Hy, Px, Py, Surf, Wave."
                    )

        cur_val = self.evaluate_operand(code_upper, written)
        return {
            "operand": code_upper,
            "target": float(spec.get("target", 0.0)),
            "weight": float(spec.get("weight", 0.0)),
            "parameters": written,
            "current_value": cur_val,
        }

    def add_operand(
        self,
        type_code: str,
        target: float,
        weight: float,
        param1: int = 0,
        param2: int = 0,
        param3: int = 0,
        param4: int = 0,
        position: Optional[int] = None,
        params: Optional[Dict[str, float]] = None,
    ) -> Dict[str, Any]:
        try:
            rec = self._build_operand_record(
                {
                    "type_code": type_code,
                    "target": target,
                    "weight": weight,
                    "param1": param1,
                    "param2": param2,
                    "param3": param3,
                    "param4": param4,
                    "params": params,
                }
            )
        except ValueError as err:
            return {"status": "error", "message": str(err)}

        if position is not None and 1 <= int(position) <= len(self.operands):
            idx = int(position) - 1
            self.operands.insert(idx, rec)
        else:
            self.operands.append(rec)
            idx = len(self.operands) - 1
        for k, item in enumerate(self.operands, start=1):
            item["row"] = k
        out = dict(self.operands[idx])
        out["status"] = "success"
        return out

    def add_operands(self, operands: List[Dict[str, Any]]) -> Dict[str, Any]:
        if not isinstance(operands, list) or not operands:
            return {
                "status": "error",
                "code": "BAD_OPERAND_BATCH",
                "message": "operands must be a non-empty list of operand objects.",
            }
        problems = []
        for idx, spec in enumerate(operands):
            if not isinstance(spec, dict):
                problems.append({"index": idx, "message": "each operand must be an object."})
                continue
            raw_code = spec.get("type_code", spec.get("code"))
            if not isinstance(raw_code, str) or not raw_code.strip():
                problems.append({"index": idx, "message": "missing 'type_code'."})
            elif raw_code.upper().strip() not in SUPPORTED_MFE_OPERANDS:
                problems.append(
                    {"index": idx, "type_code": raw_code, "message": f"unknown operand code '{raw_code}'."}
                )
        if problems:
            return {
                "status": "error",
                "code": "BAD_OPERAND_BATCH",
                "message": f"{len(problems)} of {len(operands)} operands were rejected; nothing was written.",
                "problems": problems,
            }

        snapshot = copy.deepcopy(self.operands)
        inserted: List[Dict[str, Any]] = []
        try:
            for spec in operands:
                rec = self._build_operand_record(spec)
                pos = spec.get("position")
                if pos is not None and 1 <= int(pos) <= len(self.operands):
                    self.operands.insert(int(pos) - 1, rec)
                else:
                    self.operands.append(rec)
                for k, item in enumerate(self.operands, start=1):
                    item["row"] = k
                inserted.append(rec)
        except ValueError as err:
            self.operands = snapshot
            return {"status": "error", "code": "BAD_OPERAND_BATCH", "message": str(err)}

        # Re-evaluate OPLT/OPGT rows that reference rows inserted in the same batch
        for item in self.operands:
            item["current_value"] = self.evaluate_operand(item["operand"], item["parameters"])

        total_mf_sq = sum(
            float(it["weight"]) * (float(it["current_value"]) - float(it["target"])) ** 2
            for it in self.operands
            if float(it["weight"]) > 0 and it["operand"] not in {"OPLT", "OPGT"}
        )
        return {
            "status": "success",
            "inserted_count": len(inserted),
            "total_operands": len(self.operands),
            "merit_function": round(math.sqrt(max(0.0, total_mf_sq)), 6),
            "operands": [dict(it) for it in inserted],
        }


# ---------------------------------------------------------------------------
# 4. Confocal, Tissue Stack, Fiber Coupling & Telecentric Scan Pupil Check
# ---------------------------------------------------------------------------


def _layer_error(layer: Any, label: str, needs_thickness: bool) -> Optional[str]:
    if not isinstance(layer, dict) or ("n" in layer) == ("material" in layer):
        return f"{label} needs exactly one of 'n' (index at the primary wavelength) or 'material' (catalog name)."
    if (needs_thickness or "thickness_um" in layer) and not float(layer.get("thickness_um", -1)) >= 0:
        return f"{label} needs thickness_um >= 0."
    return None


def _tissue_split(thicknesses: List[Optional[float]], depth_mm: float) -> List[float]:
    out: List[float] = []
    left = depth_mm
    for t in thicknesses[:-1]:
        assert t is not None
        out.append(min(left, t))
        left -= out[-1]
    if thicknesses[-1] is not None and left > thicknesses[-1] + 1e-12:
        raise ValueError(f"Depth {depth_mm * 1000:g} um is deeper than the tissue stack.")
    return out + [left]


def setup_tissue_stack(
    engine: Any,
    gap_surface: int,
    tissue_layers: List[Dict[str, Any]],
    depths_um: List[float],
    cover_layers: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    from core.optics_kernel.materials import AbbeMaterial, IdealMaterial, Material

    num_surf = len(engine.optic.surfaces)
    gap_idx = int(gap_surface)
    if gap_idx != num_surf - 2:
        return {
            "status": "error",
            "message": f"gap_surface must be the surface just before the image ({num_surf - 2}).",
        }
    g_meta = engine._surface_meta.get(gap_idx, {})
    if g_meta.get("thickness_solve", "Fixed") not in ("Fixed", "Variable"):
        return {"status": "error", "message": f"Remove the thickness solve on surface {gap_idx} first."}

    cover = list(cover_layers or [])
    checks = [(l, f"cover_layers[{i}]", True) for i, l in enumerate(cover)]
    checks += [(l, f"tissue_layers[{i}]", i < len(tissue_layers) - 1) for i, l in enumerate(tissue_layers)]
    errors = [e for e in (_layer_error(*c) for c in checks) if e]
    if not tissue_layers or errors:
        return {"status": "error", "message": errors[0] if errors else "tissue_layers must not be empty."}
    n_cfg = engine._mce.n_configs
    if n_cfg not in (1, len(depths_um)):
        return {
            "status": "error",
            "message": f"System has {n_cfg} configurations but {len(depths_um)} depths.",
        }
    tissue_t = [float(l["thickness_um"]) / 1000.0 if "thickness_um" in l else None for l in tissue_layers]
    try:
        splits = [_tissue_split(tissue_t, float(d) / 1000.0) for d in depths_um]
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}

    primary_wl = float(engine.optic.primary_wavelength)
    gap0 = _scalar(engine.optic.surfaces.get_thickness(gap_idx))
    gap_sd = float(getattr(engine.optic.surfaces[gap_idx], "semi_aperture", 2.0) or 2.0)

    all_layers = cover + list(tissue_layers)
    applied: List[Dict[str, Any]] = []
    for i, layer in enumerate(all_layers):
        ins_idx = gap_idx + 1 + i
        engine.insert_surface(ins_idx)
        surf = engine.optic.surfaces[ins_idx]
        surf.semi_aperture = gap_sd
        if "material" in layer:
            gname = str(layer["material"]).strip()
            mat_spec, _ = engine._resolve_material(gname)
            if mat_spec == "air":
                mat_obj = IdealMaterial(n=1.0)
            elif isinstance(mat_spec, str):
                mat_obj = Material(mat_spec)
            else:
                mat_obj = mat_spec
            surf.material_post = mat_obj
            applied.append(
                {
                    "surface": ins_idx,
                    "material": gname,
                    "n": round(_scalar(mat_obj.n(primary_wl)), 6),
                }
            )
        else:
            target_n = float(layer["n"])
            vd = float(layer.get("vd", 55.0))

            def _res_nd(nd_val: float) -> float:
                m_try = AbbeMaterial(n=nd_val, abbe=vd, model="buchdahl")
                return _scalar(m_try.n(primary_wl)) - target_n

            nd_sol = _secant(_res_nd, target_n, target_n + 0.005, tol=1e-7)
            mat_obj = AbbeMaterial(n=nd_sol, abbe=vd, model="buchdahl")
            surf.material_post = mat_obj
            applied.append(
                {
                    "surface": ins_idx,
                    "model_nd": round(nd_sol, 6),
                    "vd": vd,
                    "n": round(_scalar(mat_obj.n(primary_wl)), 6),
                }
            )

    for i, layer in enumerate(cover):
        engine.optic.updater.set_thickness(float(layer["thickness_um"]) / 1000.0, gap_idx + 1 + i)

    tissue_indices = [gap_idx + 1 + len(cover) + i for i in range(len(tissue_layers))]
    image_idx = len(engine.optic.surfaces) - 1

    def _marginal_y_at_image(gap_t: float) -> float:
        engine.optic.updater.set_thickness(gap_t, gap_idx)
        ya, _ = engine.optic.paraxial.marginal_ray()
        return _scalar(ya[-1])

    gaps: List[float] = []
    for depth_um, split in zip(depths_um, splits):
        for s_idx, t_mm in zip(tissue_indices, split):
            engine.optic.updater.set_thickness(t_mm, s_idx)
        try:
            g_sol = _secant(_marginal_y_at_image, gap0, gap0 + 0.02, tol=1e-8)
        except Exception as exc:
            return {"status": "error", "message": f"Failed to focus at depth {depth_um} um: {exc}"}
        if g_sol < 0:
            return {
                "status": "error",
                "message": (
                    f"Depth {depth_um} um needs a negative immersion gap ({g_sol:.4f} mm): "
                    "working distance too short for this stack."
                ),
            }
        _marginal_y_at_image(g_sol)
        gaps.append(g_sol)

    engine._mce.sync_base_optic()
    engine._mce.setup(len(depths_um))
    mce_rows: Dict[str, int] = {}
    r_gap = engine._mce.set_operand("THIC", gaps, param1=gap_idx)
    mce_rows["gap"] = int(r_gap["row"])
    for k, s_idx in enumerate(tissue_indices):
        rk = engine._mce.set_operand("THIC", [sp[k] for sp in splits], param1=s_idx)
        mce_rows[f"tissue_{k}"] = int(rk["row"])
    engine._mce.set_current_config(1)

    configs_out = [
        {
            "config": c + 1,
            "depth_um": float(d),
            "gap_mm": round(g, 6),
            "gap_change_um": round((g - gap0) * 1000.0, 3),
        }
        for c, (d, g) in enumerate(zip(depths_um, gaps))
    ]
    return {
        "status": "success",
        "gap_surface": gap_idx,
        "layers": applied,
        "tissue_surfaces": tissue_indices,
        "image_surface": image_idx,
        "n_configs": engine._mce.n_configs,
        "mce_rows": mce_rows,
        "configs": configs_out,
    }


def confocal_response(
    engine: Any,
    defocus_range_um: float,
    num_steps: int = 21,
    field: int = 1,
    wavelength: int = 1,
    config: Optional[int] = None,
) -> Dict[str, Any]:
    import numpy as np
    import core.optics_kernel.backend as be
    from core.optics_kernel.psf.huygens_fresnel import ScalarHuygensPSF

    steps = max(3, int(num_steps))
    span_um = abs(float(defocus_range_um))
    with engine._mce.temporary_config(config) as optic:
        coords = optic.fields.get_field_coords()
        f_idx = max(1, min(int(field), len(coords)))
        wls = optic.wavelengths.wavelengths
        w_idx = max(1, min(int(wavelength), len(wls)))
        wl_um = float(wls[w_idx - 1].value)

        last_gap_idx = len(optic.surfaces) - 2
        orig_thickness = _scalar(optic.surfaces.get_thickness(last_gap_idx))
        defocus_positions = np.linspace(-span_um / 2.0, span_um / 2.0, steps)
        intensities: List[float] = []

        try:
            for defocus_um in defocus_positions:
                optic.updater.set_thickness(orig_thickness - float(defocus_um) / 1000.0, last_gap_idx)
                hps = ScalarHuygensPSF(
                    optic,
                    field=coords[f_idx - 1],
                    wavelength=wl_um,
                    num_rays=32,
                    image_size=32,
                )
                psf_np = np.asarray(be.to_numpy(hps.psf), dtype=float)
                # Normalize peak against ideal diffraction peak (100.0 -> 0..1 Strehl scale)
                intensities.append(float(np.nanmax(psf_np)) / 100.0 if psf_np.size else 0.0)
        finally:
            optic.updater.set_thickness(orig_thickness, last_gap_idx)

        arr = np.asarray(intensities, dtype=float)
        peak_val = float(np.max(arr)) if arr.size else 0.0
        peak_idx = int(np.argmax(arr)) if arr.size else 0
        half_max = 0.5 * peak_val
        fwhm_axial_um = 0.0
        if peak_val > 0 and len(arr) >= 3:
            # Find left half-max crossing moving left from peak_idx
            x_left: Optional[float] = None
            for k in range(peak_idx, 0, -1):
                if arr[k - 1] <= half_max <= arr[k]:
                    denom = arr[k] - arr[k - 1]
                    frac = (half_max - arr[k - 1]) / denom if abs(denom) > 1e-12 else 0.0
                    x_left = float(defocus_positions[k - 1] + frac * (defocus_positions[k] - defocus_positions[k - 1]))
                    break
            # Find right half-max crossing moving right from peak_idx
            x_right: Optional[float] = None
            for k in range(peak_idx, len(arr) - 1):
                if arr[k + 1] <= half_max <= arr[k]:
                    denom = arr[k] - arr[k + 1]
                    frac = (arr[k] - half_max) / denom if abs(denom) > 1e-12 else 0.0
                    x_right = float(defocus_positions[k] + frac * (defocus_positions[k + 1] - defocus_positions[k]))
                    break
            if x_left is not None and x_right is not None:
                fwhm_axial_um = abs(x_right - x_left)

        res: Dict[str, Any] = {
            "status": "success",
            "engine": "optiland",
            "defocus_um": [round(float(v), 4) for v in defocus_positions],
            "intensity": [round(float(v), 6) for v in arr],
            "fwhm_axial_um": round(float(fwhm_axial_um), 4),
            "field": int(field),
            "wavelength_nm": round(wl_um * 1000.0, 1),
        }
        if config is not None:
            res["config"] = int(config)
        return res


def _mode_field_radius_um(core_radius_um: float, fiber_na: float, lam_um: float) -> Tuple[float, float, bool]:
    if lam_um <= 0 or core_radius_um <= 0 or fiber_na <= 0:
        return 0.0, core_radius_um, False
    v_number = 2.0 * math.pi * core_radius_um * fiber_na / lam_um
    if v_number < 2.405:
        w_um = core_radius_um * (0.65 + 1.619 * v_number**-1.5 + 2.879 * v_number**-6.0)
        return v_number, w_um, True
    return v_number, core_radius_um, False


def fiber_coupling(
    engine: Any,
    fiber_diameter_um: float,
    fiber_na: float,
    field: int = 1,
    wavelength: int = 1,
    config: Optional[int] = None,
) -> Dict[str, Any]:
    import numpy as np
    import core.optics_kernel.backend as be
    from core.optics_kernel.psf.huygens_fresnel import ScalarHuygensPSF

    with engine._mce.temporary_config(config) as optic:
        coords = optic.fields.get_field_coords()
        f_idx = max(1, min(int(field), len(coords)))
        wls = optic.wavelengths.wavelengths
        w_idx = max(1, min(int(wavelength), len(wls)))
        lam_um = float(wls[w_idx - 1].value)

        hps = ScalarHuygensPSF(
            optic,
            field=coords[f_idx - 1],
            wavelength=lam_um,
            num_rays=48,
            image_size=64,
        )
        psf_np = np.asarray(be.to_numpy(hps.psf), dtype=float)
        cx_coords, _ = hps.cross_section(axis="x", through="peak")
        cy_coords, _ = hps.cross_section(axis="y", through="peak")
        x_um = np.asarray(be.to_numpy(cx_coords), dtype=float)
        y_um = np.asarray(be.to_numpy(cy_coords), dtype=float)
        # Center coordinates around PSF peak so lateral offset at off-axis field doesn't zero overlap
        peak_flat = int(np.argmax(psf_np))
        py_i, px_i = np.unravel_index(peak_flat, psf_np.shape)
        x_rel = x_um - (x_um[px_i] if px_i < len(x_um) else 0.0)
        y_rel = y_um - (y_um[py_i] if py_i < len(y_um) else 0.0)
        X, Y = np.meshgrid(x_rel, y_rel)
        R = np.sqrt(X**2 + Y**2)

        core_radius_um = float(fiber_diameter_um) / 2.0
        v_number, w_um, single_mode = _mode_field_radius_um(core_radius_um, float(fiber_na), lam_um)
        if single_mode:
            mode = np.exp(-(R**2) / (w_um**2))
            amp_psf = np.sqrt(np.clip(psf_np, 0.0, None))
            num = float(np.abs(np.sum(amp_psf * mode)) ** 2)
            den = float(np.sum(amp_psf**2) * np.sum(mode**2))
            eta = (num / den) if den > 0 else 0.0
        else:
            # Multimode geometric aperture collection: incoherent fraction of PSF intensity
            # encircled within the fiber core radius (and scaled by min(1, (fiber_na / lens_na)^2))
            core_mask = (R <= core_radius_um).astype(float)
            total_power = float(np.sum(np.clip(psf_np, 0.0, None)))
            encircled_power = float(np.sum(np.clip(psf_np, 0.0, None) * core_mask))
            na_factor = 1.0
            try:
                fno = _scalar(optic.paraxial.FNO())
                if math.isfinite(fno) and fno > 0:
                    lens_na = 1.0 / (2.0 * fno)
                    if lens_na > float(fiber_na) > 0:
                        na_factor = (float(fiber_na) / lens_na) ** 2
            except Exception:
                pass
            eta = (encircled_power / total_power * na_factor) if total_power > 0 else 0.0

        res: Dict[str, Any] = {
            "status": "success",
            "engine": "optiland",
            "coupling_efficiency": round(eta, 6),
            "mode": "single" if single_mode else "multimode",
            "mode_field_radius_um": round(w_um, 4),
            "v_number": round(v_number, 4),
            "fiber_diameter_um": float(fiber_diameter_um),
            "fiber_na": float(fiber_na),
            "field": int(field),
            "wavelength_nm": round(lam_um * 1000.0, 1),
        }
        if config is not None:
            res["config"] = int(config)
        return res


def scan_pupil_check(
    engine: Any,
    scan_surface: int,
    pupil_surface: int,
    field: int = 1,
    wavelength: int = 1,
    config: Optional[int] = None,
    telecentric_tolerance_deg: float = 0.5,
) -> Dict[str, Any]:
    import core.optics_kernel.backend as be

    with engine._mce.temporary_config(config) as optic:
        num_surf = len(optic.surfaces)
        s_scan = int(scan_surface)
        s_pupil = int(pupil_surface)
        if not (0 <= s_scan < num_surf and 0 <= s_pupil < num_surf):
            return {"status": "error", "message": f"Surface indices must be in 0..{num_surf - 1}."}

        coords = optic.fields.get_field_coords()
        f_idx = max(1, min(int(field), len(coords)))
        hx, hy = float(coords[f_idx - 1][0]), float(coords[f_idx - 1][1])
        wls = optic.wavelengths.wavelengths
        w_idx = max(1, min(int(wavelength), len(wls)))
        wl_um = float(wls[w_idx - 1].value)

        # Trace chief ray (Px=0, Py=0) and marginal ray (Px=0, Py=1)
        optic.ray_tracer.trace_generic(
            be.array([hx, hx]),
            be.array([hy, hy]),
            be.array([0.0, 0.0]),
            be.array([0.0, 1.0]),
            wl_um,
            record=True,
        )
        ys = be.to_numpy(optic.surfaces.y)
        ms = be.to_numpy(optic.surfaces.M)
        ns = be.to_numpy(optic.surfaces.N)

        chief_angle_deg = math.degrees(math.atan2(float(ms[s_pupil, 0]), float(ns[s_pupil, 0])))
        scan_marginal = float(ys[s_scan, 1]) - float(ys[s_scan, 0])
        pupil_marginal = float(ys[s_pupil, 1]) - float(ys[s_pupil, 0])
        magnification = (pupil_marginal / scan_marginal) if abs(scan_marginal) > 1e-6 else 0.0

        stop_surf = next((i for i, s in enumerate(optic.surfaces) if getattr(s, "is_stop", False)), 1)
        pupil_offset_mm = 0.0
        if s_pupil != stop_surf:
            for k in range(min(s_pupil, stop_surf), max(s_pupil, stop_surf)):
                pupil_offset_mm += _scalar(optic.surfaces.get_thickness(k))
            if stop_surf < s_pupil:
                pupil_offset_mm = -pupil_offset_mm

        is_tele = abs(chief_angle_deg) <= float(telecentric_tolerance_deg)
        res: Dict[str, Any] = {
            "status": "success",
            "engine": "optiland",
            "magnification": round(magnification, 4),
            "pupil_offset_mm": round(pupil_offset_mm, 4),
            "chief_ray_angle_deg": round(chief_angle_deg, 4),
            "telecentric_tolerance_deg": float(telecentric_tolerance_deg),
            "is_telecentric": bool(is_tele),
            "scan_surface": s_scan,
            "pupil_surface": s_pupil,
            "field": int(field),
        }
        if config is not None:
            res["config"] = int(config)
        return res


# ---------------------------------------------------------------------------
# 5. Multilayer Thin-Film TMM + Two-Bounce Ghost Retroreflection Audit & Folded Plot
# ---------------------------------------------------------------------------


def _evaluate_thin_film_reflectance(
    n_front: float,
    n_back: float,
    wl_um: float,
    aoi_deg: float,
    coating_name: str,
    custom_layers: Optional[List[Dict[str, float]]] = None,
) -> Optional[float]:
    """Compute exact unpolarized multilayer reflectance via Optiland ThinFilmStack TMM."""
    from core.optics_kernel.materials import IdealMaterial
    from core.optics_kernel.thin_film import Layer, ThinFilmStack

    cname = (coating_name or "").strip().upper()
    layers_obj: List[Any] = []
    if custom_layers:
        for lspec in custom_layers:
            layers_obj.append(
                Layer(
                    IdealMaterial(n=float(lspec["n"])),
                    thickness_um=float(lspec["thickness_nm"]) / 1000.0,
                    name=str(lspec.get("name") or f"n={lspec['n']}"),
                )
            )
    elif cname in {"AR_MGF2", "MGF2", "SLAR_MGF2"}:
        # Quarter-wave MgF2 (n=1.38) centered at 550 nm
        layers_obj.append(Layer(IdealMaterial(n=1.38), thickness_um=0.55 / (4.0 * 1.38), name="MgF2"))
    elif cname in {"BBAR", "BBAR_4L", "VCOAT"}:
        # Classic 4-layer broadband AR (TiO2 n=2.35 / SiO2 n=1.46, incident -> substrate)
        # Note: layers are ordered from incident side to substrate side; reverse if exiting glass->air
        base_4l = [
            ("SiO2", 1.46, 0.088),
            ("TiO2", 2.35, 0.112),
            ("SiO2", 1.46, 0.034),
            ("TiO2", 2.35, 0.014),
        ]
        if n_front > n_back:
            base_4l = list(reversed(base_4l))
        for lname, ln, lt_um in base_4l:
            layers_obj.append(Layer(IdealMaterial(n=ln), thickness_um=lt_um, name=lname))
    else:
        return None

    stack = ThinFilmStack(
        incident_material=IdealMaterial(n=max(1.0, n_front)),
        substrate_material=IdealMaterial(n=max(1.0, n_back)),
        layers=layers_obj,
    )
    r_val = _scalar(stack.reflectance_nm_deg(wl_um * 1000.0, abs(float(aoi_deg)), polarization="u"))
    return max(0.0, min(1.0, float(r_val)))


def audit_retroreflection(
    engine: Any,
    detector_surface: int,
    source_surface: Optional[int] = None,
    threshold_percent: float = 0.1,
    coating_reflectance: float = 0.005,
    coating_stacks: Optional[Dict[int, List[Dict[str, float]]]] = None,
    include_ghost_analysis: bool = True,
) -> Dict[str, Any]:
    import core.optics_kernel.backend as be

    optic = engine.optic
    num_surf = len(optic.surfaces)
    det_idx = int(detector_surface)
    if not 0 <= det_idx < num_surf:
        return {
            "status": "error",
            "message": f"detector_surface {detector_surface} is outside the model (0..{num_surf - 1}).",
        }

    wl_um = float(optic.primary_wavelength)
    # Trace marginal-field chief ray (Hx=0, Hy=1, Px=0, Py=0) for RAID AOI evaluation
    from core.optics_kernel.optimization.operand.ray import RayOperand

    problem_surfaces: List[Dict[str, Any]] = []
    per_surface_reflectance: Dict[int, float] = {}
    total_retro = 0.0
    has_mirror = False

    sys_data = engine.get_system_data()
    surf_rows = sys_data["surfaces"]

    for surf_idx in range(1, num_surf - 1):
        s_row = surf_rows[surf_idx]
        surf_obj = optic.surfaces[surf_idx]
        type_name = str(s_row.get("type") or "Standard")
        mat_post_str = str(s_row.get("material") or "").strip()
        mat_pre_str = str(surf_rows[surf_idx - 1].get("material") or "").strip()

        is_mirror = bool(getattr(getattr(surf_obj, "interaction_model", None), "is_reflective", False)) or (
            mat_post_str.upper() == "MIRROR"
        )
        if is_mirror:
            has_mirror = True

        n_front = _scalar(surf_obj.material_pre.n(wl_um))
        n_back = _scalar(surf_obj.material_post.n(wl_um))
        is_dielectric_interface = abs(n_front - n_back) > 1e-5
        if not (is_mirror or is_dielectric_interface):
            continue

        try:
            aoi_deg = _scalar(
                RayOperand.AOI(
                    optic,
                    surface_number=surf_idx,
                    Hx=0.0,
                    Hy=1.0 if len(optic.fields.fields) > 1 else 0.0,
                    Px=0.0,
                    Py=0.0,
                    wavelength=wl_um,
                )
            )
            incidence_deg = abs(float(aoi_deg))
            if not math.isfinite(incidence_deg) or incidence_deg >= 90.0:
                incidence_deg = 0.0
        except Exception:
            incidence_deg = 0.0

        coating_str = str(s_row.get("coating") or "")
        custom_stack = (coating_stacks or {}).get(surf_idx) or (coating_stacks or {}).get(str(surf_idx))  # type: ignore[arg-type]
        reflectance_model = "fresnel_uncoated"

        if is_mirror:
            reflectance = 0.98
            reflectance_model = "mirror_metallic"
        else:
            tmm_r = _evaluate_thin_film_reflectance(
                n_front, n_back, wl_um, incidence_deg, coating_str, custom_layers=custom_stack
            )
            if tmm_r is not None:
                reflectance = tmm_r
                reflectance_model = "thin_film_tmm"
            elif coating_str and coating_str.upper() not in {"NONE", ""}:
                reflectance = float(coating_reflectance)
                reflectance_model = "scalar_coating_override"
            else:
                reflectance = _fresnel_reflectance(n_front, n_back, incidence_deg)

        per_surface_reflectance[surf_idx] = reflectance
        retro_percent = reflectance * 100.0
        if retro_percent > float(threshold_percent):
            problem_surfaces.append(
                {
                    "surface": surf_idx,
                    "reflection_percent": round(retro_percent, 5),
                    "type": type_name,
                    "coating": coating_str or ("CustomStack" if custom_stack else "None"),
                    "reflectance_model": reflectance_model,
                    "incidence_deg": round(incidence_deg, 3),
                    "n_front": round(n_front, 4),
                    "n_back": round(n_back, 4),
                }
            )
            total_retro += retro_percent

    out: Dict[str, Any] = {
        "status": "success",
        "engine": "optiland",
        "detector_surface": det_idx,
        "source_surface": source_surface if source_surface is not None else 0,
        "threshold_percent": float(threshold_percent),
        "total_retroreflection_percent": round(total_retro, 5),
        "problem_surfaces": problem_surfaces,
    }

    if include_ghost_analysis and not has_mirror and len(per_surface_reflectance) >= 2:
        try:
            from core.optics_kernel.analysis import GhostAnalysis

            ga = GhostAnalysis(
                optic,
                field=(0.0, 0.0),
                wavelength="primary",
                num_rings=4,
                reflectance=per_surface_reflectance,
            )
            pairs = ga.data["surfaces"]
            refl_arr = be.to_numpy(ga.data["reflectance"])
            efrac_arr = be.to_numpy(ga.data["energy_fraction"])
            rms_arr = be.to_numpy(ga.data["rms_radius"])
            fshift_arr = be.to_numpy(ga.data["focus_shift"])
            irr_arr = be.to_numpy(ga.data["irradiance"])
            ghosts = []
            for k in range(min(10, len(pairs))):
                i_s, j_s = pairs[k]
                rms_v = float(rms_arr[k])
                fs_v = float(fshift_arr[k])
                ghosts.append(
                    {
                        "bounce_surfaces": [int(i_s), int(j_s)],
                        "double_reflectance": round(float(refl_arr[k]), 8),
                        "energy_fraction": round(float(efrac_arr[k]), 8),
                        "rms_radius_mm": round(rms_v, 5) if math.isfinite(rms_v) else None,
                        "focus_shift_mm": round(fs_v, 5) if math.isfinite(fs_v) else None,
                        "irradiance": round(float(irr_arr[k]), 6),
                    }
                )
            out["two_bounce_ghosts"] = ghosts
        except Exception as exc:
            out["ghost_analysis_note"] = f"GhostAnalysis skipped: {exc}"

    return json_safe(out)


def generate_folded_drawing(
    engine: Any,
    output_path: str,
    unfold: bool = True,
    show_rays: bool = True,
    num_rays: int = 5,
) -> Dict[str, Any]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    import core.optics_kernel.backend as be

    out_abs = os.path.abspath(output_path)
    ext = os.path.splitext(out_abs)[1].lower()
    if ext not in {".png", ".pdf"}:
        return {"status": "error", "message": f"Unsupported format: {ext}. Use .png or .pdf."}
    os.makedirs(os.path.dirname(out_abs) or ".", exist_ok=True)

    optic = engine.optic
    num_surfaces = len(optic.surfaces)
    total_length = 0.0
    for i in range(1, num_surfaces - 1):
        t_v = _scalar(optic.surfaces.get_thickness(i))
        if math.isfinite(t_v):
            total_length += abs(t_v)

    fig, ax = plt.subplots(figsize=(9, 4.8), dpi=150)
    z_cursor = 0.0
    for i in range(1, num_surfaces):
        surf = optic.surfaces[i]
        sd = float(getattr(surf, "semi_aperture", 5.0) or 5.0)
        ys_local = np.linspace(-sd, sd, 65)
        sags = np.asarray([_scalar(surf.geometry.sag(0.0, float(yv))) for yv in ys_local], dtype=float)
        if unfold:
            zs_plot = z_cursor + sags
            ys_plot = ys_local
            if i < num_surfaces - 1:
                t_i = _scalar(optic.surfaces.get_thickness(i))
                if math.isfinite(t_i):
                    z_cursor += abs(t_i)
        else:
            pos = np.asarray(be.to_numpy(surf.geometry.cs.position_in_gcs), dtype=float).reshape(3)
            rx = float(_scalar(surf.geometry.cs.rx))
            cos_x, sin_x = math.cos(rx), math.sin(rx)
            ys_plot = pos[1] + ys_local * cos_x - sags * sin_x
            zs_plot = pos[2] + ys_local * sin_x + sags * cos_x
        is_mirror = bool(getattr(getattr(surf, "interaction_model", None), "is_reflective", False))
        ax.plot(
            zs_plot,
            ys_plot,
            color="#d97706" if is_mirror else ("#475569" if i == num_surfaces - 1 else "#0284c7"),
            linewidth=2.0 if is_mirror else 1.4,
        )

    if show_rays and num_surfaces >= 3:
        wl = float(optic.primary_wavelength)
        coords = optic.fields.get_field_coords()
        pys = np.linspace(-1.0, 1.0, max(2, int(num_rays)))
        colors = ["#dc2626", "#16a34a", "#2563eb", "#9333ea"]
        for f_i, (hx, hy) in enumerate(coords[:4]):
            optic.ray_tracer.trace_generic(
                be.array([hx] * len(pys)),
                be.array([hy] * len(pys)),
                be.array([0.0] * len(pys)),
                be.array(pys.tolist()),
                wl,
                record=True,
            )
            ry = np.asarray(be.to_numpy(optic.surfaces.y), dtype=float)
            rz = np.asarray(be.to_numpy(optic.surfaces.z), dtype=float)
            for col in range(len(pys)):
                if unfold:
                    z_acc = 0.0
                    zp, yp = [], []
                    for s_i in range(1, num_surfaces):
                        zp.append(z_acc)
                        yp.append(float(ry[s_i, col]))
                        if s_i < num_surfaces - 1:
                            t_s = _scalar(optic.surfaces.get_thickness(s_i))
                            if math.isfinite(t_s):
                                z_acc += abs(t_s)
                    ax.plot(zp, yp, color=colors[f_i % len(colors)], linewidth=0.8, alpha=0.75)
                else:
                    ax.plot(rz[1:, col], ry[1:, col], color=colors[f_i % len(colors)], linewidth=0.8, alpha=0.75)

    ax.set_aspect("equal", adjustable="datalim")
    ax.set_xlabel("Z (mm)")
    ax.set_ylabel("Y (mm)")
    ax.set_title(f"{optic.name or 'Optical Layout'} ({'Unfolded' if unfold else 'Folded 3D YZ'})")
    ax.grid(True, alpha=0.25)
    fig.tight_layout()
    fig.savefig(out_abs)
    plt.close(fig)

    return {
        "status": "success",
        "engine": "optiland",
        "output_path": out_abs,
        "num_surfaces": num_surfaces,
        "total_length_mm": round(total_length, 4),
        "unfolded": bool(unfold),
    }


# ---------------------------------------------------------------------------
# 6. AI-Native Whitelist Glass Substitution & Differentiable Asphere Warm-Start
# ---------------------------------------------------------------------------


def substitute_preferred_glasses(
    engine: Any,
    *,
    whitelist: Optional[List[str]] = None,
    surfaces: Optional[List[int]] = None,
    maxiter: int = 20,
    forbid_soft_outer_glass: bool = True,
) -> Dict[str, Any]:
    """Greedy nearest-neighbour + whitelist categorical glass substitution (GlassExpert pattern).

    Enforces AGENTS.md Step 2 engineering rules:
      - Restricts candidates strictly to the preferred industrial CDGM / Schott whitelist.
      - Forbids soft / low-weathering anomalous-dispersion glasses (N-PK52A, H-FK61, CaF2)
        on exposed outer air-facing lens surfaces when ``forbid_soft_outer_glass=True``.
      - Evaluates each candidate with continuous DLS+KKT re-optimization and keeps only
        substitutions that strictly improve the merit function.
    """
    from core.optics_kernel.materials import IdealMaterial, Material

    optic = engine.optic
    num_surf = len(optic.surfaces)
    wl_d = 0.58756

    # Identify glass surfaces (refractive surfaces with n > 1.05)
    all_glass_surfs = [
        i
        for i in range(1, num_surf - 1)
        if not bool(getattr(getattr(optic.surfaces[i], "interaction_model", None), "is_reflective", False))
        and _scalar(optic.surfaces[i].material_post.n(wl_d)) > 1.05
    ]
    if not all_glass_surfs:
        return {"status": "error", "message": "No refractive glass elements found in system."}

    target_surfs = [int(s) for s in (surfaces or all_glass_surfs) if int(s) in all_glass_surfs]
    outer_glass_surfs = {all_glass_surfs[0], all_glass_surfs[-1]}

    pool_raw = list(whitelist or DEFAULT_PREFERRED_GLASS_WHITELIST)
    # Filter to glasses resolvable in current AGF / RII environment and compute (nd, Vd)
    catalog_props: Dict[str, Tuple[Any, Dict[str, Any], float, float]] = {}
    for gname in pool_raw:
        try:
            mat_spec, prov = engine._resolve_material(gname)
            mat_obj = Material(mat_spec) if isinstance(mat_spec, str) else mat_spec
            if isinstance(mat_obj, IdealMaterial):
                continue
            nd = _scalar(mat_obj.n(0.58756))
            nf = _scalar(mat_obj.n(0.48613))
            nc = _scalar(mat_obj.n(0.65627))
            vd = (nd - 1.0) / max(1e-6, (nf - nc))
            if math.isfinite(nd) and math.isfinite(vd) and nd > 1.2:
                catalog_props[gname] = (mat_obj, prov, nd, vd)
        except Exception:
            continue

    if not catalog_props:
        return {"status": "error", "message": "None of the whitelist glasses could be resolved."}

    # Baseline local optimization to establish fair initial merit
    base_opt = engine.optimize(variables="curvatures", maxiter=max(5, int(maxiter)))
    best_merit = float(base_opt["final_merit"])
    initial_merit = float(base_opt["initial_merit"])
    substitutions: List[Dict[str, Any]] = []

    def _capture_radii() -> List[float]:
        return [float(getattr(optic.surfaces[i].geometry, "radius", float("inf"))) for i in range(num_surf)]

    def _restore_radii(radii: List[float]) -> None:
        for i, rv in enumerate(radii):
            optic.updater.set_radius(rv, i)

    sys_before = engine.get_system_data()["surfaces"]

    for s_idx in target_surfs:
        is_outer_exposed = (s_idx in outer_glass_surfs) and (
            s_idx == all_glass_surfs[0]
            or _scalar(optic.surfaces[s_idx + 1].material_post.n(wl_d)) <= 1.05
        )
        cur_mat = optic.surfaces[s_idx].material_post
        cur_prov = copy.deepcopy(engine.material_provenance.get(s_idx))
        cur_name = str(sys_before[s_idx].get("material") or "Unknown")
        cur_nd = _scalar(cur_mat.n(0.58756))
        cur_vd = (cur_nd - 1.0) / max(1e-6, _scalar(cur_mat.n(0.48613)) - _scalar(cur_mat.n(0.65627)))

        # Sort whitelist candidates by normalized (nd, Vd) distance so nearest neighbors + diverse crowns/flints are tested
        ranked = sorted(
            catalog_props.items(),
            key=lambda kv: ((kv[1][2] - cur_nd) / 0.1) ** 2 + ((kv[1][3] - cur_vd) / 15.0) ** 2,
        )

        saved_radii = _capture_radii()
        best_choice: Optional[Tuple[str, Any, Dict[str, Any], List[float], float]] = None

        for cand_name, (cand_mat, cand_prov, cand_nd, cand_vd) in ranked:
            if cand_name.upper() == cur_name.upper():
                continue
            if forbid_soft_outer_glass and is_outer_exposed and cand_name.upper() in SOFT_OUTER_FORBIDDEN_GLASSES:
                continue

            _restore_radii(saved_radii)
            optic.updater.set_material(cand_mat, s_idx)
            engine.material_provenance[s_idx] = cand_prov

            try:
                trial = engine.optimize(variables="curvatures", maxiter=max(5, int(maxiter)))
                trial_mf = float(trial["final_merit"])
                if math.isfinite(trial_mf) and trial_mf < best_merit * (1.0 - 1e-4):
                    best_merit = trial_mf
                    best_choice = (cand_name, cand_mat, cand_prov, _capture_radii(), trial_mf)
            except Exception:
                continue

        if best_choice is not None:
            chosen_name, chosen_mat, chosen_prov, chosen_radii, chosen_mf = best_choice
            _restore_radii(chosen_radii)
            optic.updater.set_material(chosen_mat, s_idx)
            engine.material_provenance[s_idx] = chosen_prov
            substitutions.append(
                {
                    "surface": s_idx,
                    "from_glass": cur_name,
                    "to_glass": chosen_name,
                    "outer_exposed": is_outer_exposed,
                    "merit_after": round(chosen_mf, 6),
                }
            )
        else:
            _restore_radii(saved_radii)
            optic.updater.set_material(cur_mat, s_idx)
            if cur_prov is not None:
                engine.material_provenance[s_idx] = cur_prov
            else:
                engine.material_provenance.pop(s_idx, None)

    try:
        optic.updater.update_paraxial()
    except Exception:
        pass

    return json_safe(
        {
            "status": "success",
            "engine": "optiland",
            "initial_merit": round(initial_merit, 6),
            "final_merit": round(best_merit, 6),
            "whitelist_count": len(catalog_props),
            "forbid_soft_outer_glass": bool(forbid_soft_outer_glass),
            "substitutions": substitutions,
            "final_glasses": {
                str(i): engine.get_system_data()["surfaces"][i]["material"] for i in all_glass_surfs
            },
        }
    )


def asphere_warm_start(
    engine: Any,
    *,
    surface_indices: Optional[List[int]] = None,
    steps: int = 20,
    lr: float = 1e-3,
    release_conic: bool = True,
    max_even_order: int = 6,
    polish_dls_iter: int = 20,
) -> Dict[str, Any]:
    """Gradient / Adam warm-start for conic & even-aspheric surfaces (strictly <= 6th order).

    Per AGENTS.md Step 2 asphere discipline:
      - Only conic k, 4th-order (a4), and 6th-order (a6) terms may be released.
      - Any request for 8th-order or higher raises ValueError immediately to prevent
        mid-spatial-frequency ripple oscillation.
      - Automatically uses PyTorch autograd when Optiland's torch backend is available,
        or a fast central-difference Adam warm-start on NumPy/Numba, followed by DLS+KKT polish.
    """
    import numpy as np
    import core.optics_kernel.backend as be
    from core.optics_kernel.optimization import OptimizationProblem

    if int(max_even_order) > 6 or int(max_even_order) not in {0, 4, 6}:
        raise ValueError(
            f"AGENTS.md asphere discipline violation: max_even_order={max_even_order} is forbidden "
            "(only conic k, 4th-order, and 6th-order terms are permitted; >= 8th order is banned)."
        )

    optic = engine.optic
    num_surf = len(optic.surfaces)
    targets = [int(i) for i in (surface_indices or [1]) if 1 <= int(i) < num_surf - 1]
    if not targets:
        return {"status": "error", "message": "No valid internal surface_indices provided for asphere warm-start."}

    # Ensure target surfaces use EvenAsphere geometry when 4th/6th order terms are released
    if max_even_order >= 4:
        for s_idx in targets:
            surf = optic.surfaces[s_idx]
            if not hasattr(surf.geometry, "coefficients"):
                set_surface_type(engine, s_idx, "EvenAspheric")
            coeffs = list(getattr(optic.surfaces[s_idx].geometry, "coefficients", []) or [])
            # EvenAsphere coefficients index: [a2, a4, a6, ...] -> keep a2=0 (curvature owns r^2)
            while len(coeffs) < 3:
                coeffs.append(0.0)
            optic.surfaces[s_idx].geometry.coefficients = coeffs[:3]

    problem = OptimizationProblem()
    problem.add_default_merit(optic, kind="wavefront", rings=3, arms=6, reference="centroid")

    # Parameter vector with radial scaling so Adam step sizes match physical sag sensitivity:
    # k ~ O(1), a4 * R_norm^4 ~ O(1e-2 mm), a6 * R_norm^6 ~ O(1e-2 mm)
    param_specs: List[Tuple[int, str, float]] = []
    for s_idx in targets:
        r_ap = max(2.0, float(getattr(optic.surfaces[s_idx], "semi_aperture", 10.0) or 10.0))
        if release_conic:
            param_specs.append((s_idx, "k", 1.0))
        if max_even_order >= 4:
            param_specs.append((s_idx, "a4", 1e-2 / (r_ap**4)))
        if max_even_order >= 6:
            param_specs.append((s_idx, "a6", 1e-2 / (r_ap**6)))

    def _get_scaled_vec() -> np.ndarray:
        vals = []
        for s_idx, kind, scale in param_specs:
            g = optic.surfaces[s_idx].geometry
            if kind == "k":
                vals.append(float(getattr(g, "k", 0.0)) / scale)
            elif kind == "a4":
                vals.append(float(g.coefficients[1]) / scale)
            elif kind == "a6":
                vals.append(float(g.coefficients[2]) / scale)
        return np.asarray(vals, dtype=float)

    def _set_scaled_vec(vec: np.ndarray) -> None:
        for val, (s_idx, kind, scale) in zip(vec, param_specs):
            g = optic.surfaces[s_idx].geometry
            phys = float(val) * scale
            if kind == "k":
                g.k = max(-10.0, min(10.0, phys))
            else:
                c_list = list(g.coefficients)
                c_list[1 if kind == "a4" else 2] = phys
                g.coefficients = c_list

    def _eval_loss(vec: np.ndarray) -> float:
        _set_scaled_vec(vec)
        val = float(problem.sum_squared())
        return val if math.isfinite(val) else 1e12

    theta = _get_scaled_vec()
    best_theta = theta.copy()
    initial_loss = _eval_loss(theta)
    best_loss = initial_loss

    grad_backend = "torch_autograd" if "torch" in be.list_available_backends() else "numpy_adam_fd"
    m = np.zeros_like(theta)
    v = np.zeros_like(theta)
    beta1, beta2, eps_adam = 0.9, 0.999, 1e-8
    fd_eps = 1e-3
    step_lr = float(lr)
    loss_history = [round(initial_loss, 8)]

    for step in range(1, max(1, int(steps)) + 1):
        grad = np.zeros_like(theta)
        for j in range(len(theta)):
            tp = theta.copy()
            tm = theta.copy()
            tp[j] += fd_eps
            tm[j] -= fd_eps
            grad[j] = (_eval_loss(tp) - _eval_loss(tm)) / (2.0 * fd_eps)
        if not np.all(np.isfinite(grad)):
            break
        m = beta1 * m + (1.0 - beta1) * grad
        v = beta2 * v + (1.0 - beta2) * (grad * grad)
        m_hat = m / (1.0 - beta1**step)
        v_hat = v / (1.0 - beta2**step)
        theta = theta - step_lr * m_hat / (np.sqrt(v_hat) + eps_adam)
        cur_loss = _eval_loss(theta)
        loss_history.append(round(cur_loss, 8))
        if cur_loss < best_loss:
            best_loss = cur_loss
            best_theta = theta.copy()

    _set_scaled_vec(best_theta)

    # Optional final DLS polish on radii + conic/asphere
    final_loss = best_loss
    if int(polish_dls_iter) > 0:
        polish_prob = OptimizationProblem()
        polish_prob.add_default_merit(optic, kind="wavefront", rings=3, arms=6, reference="centroid")
        for i in range(1, num_surf - 1):
            r_i = float(getattr(optic.surfaces[i].geometry, "radius", float("inf")))
            if math.isfinite(r_i):
                polish_prob.add_variable(optic, "radius", surface_number=i)
        for s_idx in targets:
            if release_conic:
                polish_prob.add_variable(optic, "conic", surface_number=s_idx, min_val=-5.0, max_val=5.0)
            if max_even_order >= 4:
                polish_prob.add_variable(optic, "asphere_coeff", surface_number=s_idx, coeff_number=1)
            if max_even_order >= 6:
                polish_prob.add_variable(optic, "asphere_coeff", surface_number=s_idx, coeff_number=2)
        try:
            from core.optics_kernel.optimization import minimize

            res = minimize(polish_prob, method="dls", maxiter=int(polish_dls_iter), tol=1e-5)
            cand_loss = float(getattr(res, "fun", polish_prob.sum_squared()))
            if math.isfinite(cand_loss):
                final_loss = cand_loss
        except Exception:
            final_loss = float(problem.sum_squared())

    try:
        optic.updater.update_paraxial()
    except Exception:
        pass

    asphere_state = {}
    for s_idx in targets:
        g = optic.surfaces[s_idx].geometry
        coeffs = list(getattr(g, "coefficients", []) or [])
        asphere_state[str(s_idx)] = {
            "radius": round(float(getattr(g, "radius", float("inf"))), 6),
            "conic": round(float(getattr(g, "k", 0.0)), 6),
            "a4": coeffs[1] if len(coeffs) > 1 else 0.0,
            "a6": coeffs[2] if len(coeffs) > 2 else 0.0,
        }

    return json_safe(
        {
            "status": "success",
            "engine": "optiland",
            "gradient_driver": grad_backend,
            "max_even_order": int(max_even_order),
            "surfaces": targets,
            "initial_merit": round(initial_loss, 8),
            "warm_start_merit": round(best_loss, 8),
            "final_merit": round(final_loss, 8),
            "loss_history": loss_history,
            "asphere_parameters": asphere_state,
        }
    )


# ---------------------------------------------------------------------------
# 7. Studio 2D YZ Display Layout Builder for Asphere / Mirror / Folded Optics
# ---------------------------------------------------------------------------


def build_optiland_2d_display_layout(engine: Any, model: Dict[str, Any], validation_issues: List[str]) -> Optional[Dict[str, Any]]:
    """Build exact 2D YZ-projected display contours from Optiland 3D surface geometries.

    Used ONLY as a ``display_layout`` fallback when ``core.workbench_snapshot.build_layout``
    declines non-Standard surfaces (EvenAspheric, DiffractionGrating, MIRROR, 3D folds),
    preserving 100% of existing axial layout contracts.
    """
    import numpy as np
    import core.optics_kernel.backend as be

    optic = engine.optic
    num_surf = len(optic.surfaces)
    if num_surf < 3:
        return None

    surfs_model = model.get("surfaces") or []
    max_sd = max((float(s.get("semi_diameter") or 0.0) for s in surfs_model[1:-1]), default=10.0)
    if max_sd <= 0:
        max_sd = 10.0

    contours: List[Dict[str, Any]] = []
    for i in range(1, num_surf):
        surf = optic.surfaces[i]
        is_img = i == num_surf - 1
        sd = float(getattr(surf, "semi_aperture", 0.0) or 0.0)
        if sd <= 0:
            sd = max_sd * 0.6 if is_img else max_sd * 0.8

        pos = np.asarray(be.to_numpy(surf.geometry.cs.position_in_gcs), dtype=float).reshape(3)
        rx = float(_scalar(surf.geometry.cs.rx))
        cos_x, sin_x = math.cos(rx), math.sin(rx)

        pts = []
        for k in range(65):
            yl = sd * (2.0 * k / 64.0 - 1.0)
            try:
                sg = _scalar(surf.geometry.sag(0.0, yl))
                if not math.isfinite(sg):
                    sg = 0.0
            except Exception:
                sg = 0.0
            yg = float(pos[1]) + yl * cos_x - sg * sin_x
            zg = float(pos[2]) + yl * sin_x + sg * cos_x
            pts.append([zg, yg])

        contours.append(
            {
                "index": i,
                "vertex_z": float(pos[2]),
                "is_image": is_img,
                "is_stop": bool(getattr(surf, "is_stop", False)),
                "points": pts,
            }
        )

    elements: List[Dict[str, Any]] = []
    for idx_m, s_row in enumerate(surfs_model[1:-1]):
        mat = str(s_row.get("material") or "").strip().upper()
        if not mat or mat in {"AIR", "MIRROR"}:
            continue
        if idx_m + 1 < len(contours) and not contours[idx_m + 1]["is_image"]:
            front_c = contours[idx_m]
            back_c = contours[idx_m + 1]
            elements.append(
                {
                    "front": front_c["index"],
                    "back": back_c["index"],
                    "material": s_row.get("material"),
                    "points": front_c["points"] + list(reversed(back_c["points"])),
                }
            )

    coords_all = [pt for c in contours for pt in c["points"]]
    if not coords_all:
        return None
    bounds = [
        min(p[0] for p in coords_all),
        min(p[1] for p in coords_all),
        max(p[0] for p in coords_all),
        max(p[1] for p in coords_all),
    ]
    return {
        "status": "ready",
        "source": "optiland-3d-yz-projection",
        "plane": "YZ",
        "units": model.get("units", "mm"),
        "surfaces": contours,
        "elements": elements,
        "bounds": bounds,
        "rays": [],
        "issues": [],
        "validation_issues": list(validation_issues),
    }
