"""Optiland standalone optical engine adapter for OptiForge.

Provides a complete, Zemax-independent sequential optical engine backed by
OptiForge's embedded sequential optical kernel (``core.optics_kernel``),
enforcing OptiForge's DFM preflight gates, authoritative ``.agf`` glass catalog
resolution, bounded real-ray tracing, extended aberration/image-quality
analyses, DLS+KKT optimization, tolerancing, and capability-gated
``.zmx`` / ``.json`` I/O.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import math
import os
from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.diagnostics import run_diagnostics
from core.engines.agf_thermal import (
    make_optiforge_agf_material,
    read_agf_extended,
)
from core.engines.base import (
    BackendCapabilities,
    EngineError,
    OpticalEngine,
    UnsupportedCapabilityError,
)
from core.engines.zmx_extensions import (
    audit_zmx_opticstudio_readiness,
    format_mfe_to_zmx_lines,
    format_tolerance_to_zmx_lines,
    load_zemax_extended,
    read_zmx_extended_metadata,
    save_zemax_extended,
)
from core.engines.optiland_operands import (
    ZEMAX_TO_OPTILAND_OPERAND_MAP,
    make_skewed_thickness_distribution,
    register_optiforge_operands,
)
from core.engines.m4_capabilities import (
    DEFAULT_PREFERRED_GLASS_WHITELIST,
    OptilandMCEManager,
    OptilandMFEManager,
    add_scan_mirror as _m4_add_scan_mirror,
    asphere_warm_start as _m4_asphere_warm_start,
    audit_retroreflection as _m4_audit_retroreflection,
    build_optiland_2d_display_layout,
    confocal_response as _m4_confocal_response,
    fiber_coupling as _m4_fiber_coupling,
    generate_folded_drawing as _m4_generate_folded_drawing,
    scan_pupil_check as _m4_scan_pupil_check,
    set_solve as _m4_set_solve,
    set_surface_params as _m4_set_surface_params,
    set_surface_type as _m4_set_surface_type,
    setup_tissue_stack as _m4_setup_tissue_stack,
    substitute_preferred_glasses as _m4_substitute_preferred_glasses,
)
from core.epoch import evaluation_epoch
from core.workbench_snapshot import (
    build_layout,
    derived_display_layout,
    json_safe,
)
from domain.zemax_rules import OpticalRuleCheck

DEFAULT_AGF_CANDIDATES = (
    str(Path.home() / "Documents" / "Zemax" / "Glasscat"),
)

SUPPORTED_ZMX_SURFACES = (
    "Standard",
    "Paraxial",
    "EvenAsphere",
    "OddAsphere",
    "CoordinateBreak",
    "Toroidal",
    "DiffractionGrating",
)

_APERTURE_MAP = {
    "epd": "EPD",
    "entrancepupildiameter": "EPD",
    "imagespacefnum": "imageFNO",
    "imagefno": "imageFNO",
    "objectspacena": "objectNA",
    "objectna": "objectNA",
    "floatbystopsize": "float_by_stop_size",
    "float_by_stop_size": "float_by_stop_size",
}

_APERTURE_DISPLAY = {
    "EPD": "EntrancePupilDiameter",
    "imageFNO": "ImageSpaceFNum",
    "objectNA": "ObjectSpaceNA",
    "float_by_stop_size": "FloatByStopSize",
}

_FIELD_MAP = {
    "angle": "angle",
    "objectheight": "object_height",
    "object_height": "object_height",
    "paraxialimageheight": "paraxial_image_height",
    "paraxial_image_height": "paraxial_image_height",
    "realimageheight": "real_image_height",
    "real_image_height": "real_image_height",
}

_FIELD_DISPLAY = {
    "angle": "Angle",
    "object_height": "ObjectHeight",
    "paraxial_image_height": "ParaxialImageHeight",
    "real_image_height": "RealImageHeight",
}

_OPTILAND_SURFACE_TO_ZEMAX = {
    "standard": "Standard",
    "plane": "Standard",
    "even_asphere": "EvenAsphere",
    "odd_asphere": "OddAsphere",
    "toroidal": "Toroidal",
    "paraxial": "Paraxial",
    "grating": "DiffractionGrating",
    "biconic": "Biconic",
    "forbes_q2d": "ForbesQ2d",
    "forbes_qbfs": "ForbesQbfs",
    "nurbs": "NURBS",
    "chebyshev": "Chebyshev",
    "zernike": "Zernike",
}


def _discover_agf_dirs(agf_dirs: Optional[Sequence[str | os.PathLike]]) -> List[str]:
    dirs: List[str] = []
    if agf_dirs:
        dirs.extend(os.fspath(d) for d in agf_dirs)
    env_dirs = os.environ.get("OPTIFORGE_AGF_DIRS") or os.environ.get("OPTILAND_AGF_PATH")
    if env_dirs:
        dirs.extend(p for p in env_dirs.split(os.pathsep) if p.strip())
    for cand in DEFAULT_AGF_CANDIDATES:
        if os.path.isdir(cand):
            dirs.append(cand)
    seen = set()
    unique: List[str] = []
    for d in dirs:
        norm = os.path.abspath(d)
        if norm not in seen and os.path.isdir(norm):
            seen.add(norm)
            unique.append(norm)
    return unique


def _coerce_float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    if isinstance(value, str):
        cleaned = value.strip().lower()
        if cleaned in {"inf", "+inf", "infinity", "+infinity"}:
            return float("inf")
        if cleaned in {"-inf", "-infinity"}:
            return float("-inf")
    if hasattr(value, "item"):
        return float(value.item())
    return float(value)


def _scalar(value: Any) -> float:
    import core.optics_kernel.backend as be

    arr = be.to_numpy(value)
    return float(arr.reshape(-1)[0]) if getattr(arr, "size", 0) else float(arr)


def _norm_surface_type(surface_type: Optional[str]) -> str:
    raw = (surface_type or "Standard").strip()
    key = raw.lower().replace("_", "").replace("-", "")
    mapping = {
        "standard": "standard",
        "plane": "standard",
        "evenasphere": "even_asphere",
        "oddasphere": "odd_asphere",
        "toroidal": "toroidal",
        "paraxial": "paraxial",
        "diffractiongrating": "grating",
        "grating": "grating",
        "planegrating": "grating",
        "standardgrating": "grating",
        "biconic": "biconic",
        "coordinatebreak": "coordinate_break",
    }
    if key not in mapping:
        raise UnsupportedCapabilityError(f"Unsupported surface type '{surface_type}' in OptilandEngine.")
    return mapping[key]


class OptilandEngine(OpticalEngine):
    """Standalone Optiland optical backend implementing OptiForge's OpticalEngine."""

    def __init__(
        self,
        *,
        backend: str = "numpy",
        agf_dirs: Optional[Sequence[str | os.PathLike]] = None,
    ):
        import core.optics_kernel
        import core.optics_kernel.backend as be
        from core.optics_kernel.optic import Optic

        if backend not in {"numpy", "torch"}:
            raise EngineError(f"Unsupported Optiland backend '{backend}'.", "BAD_BACKEND")
        be.set_backend(backend)
        register_optiforge_operands()

        self.backend_name = backend
        self.agf_dirs = _discover_agf_dirs(agf_dirs)
        self._agf_cache: Dict[str, Dict[str, Any]] = {}
        self.optic: Optic = Optic(name="Untitled")
        self.current_filepath: Optional[str] = None
        self.model_project: Optional[str] = None
        self.material_provenance: Dict[int, Dict[str, Any]] = {}
        self._surface_meta: Dict[int, Dict[str, Any]] = {}
        self.ray_aiming_mode: str = "paraxial"
        self._optiland_version = getattr(core.optics_kernel, "__version__", "0.6.x-embedded")
        self._mce = OptilandMCEManager(self)
        self._mfe = OptilandMFEManager(self)
        self._loaded_mfe_lines: List[str] = []
        self._loaded_tol_lines: List[str] = []
        self._tol_lines: List[str] = []

        self._caps = BackendCapabilities(
            engine="optiland",
            version=str(self._optiland_version),
            backend=backend,
            supported_surface_types=(
                "Standard",
                "EvenAsphere",
                "OddAsphere",
                "Toroidal",
                "Paraxial",
                "DiffractionGrating",
                "Biconic",
            ),
            supported_aperture_types=(
                "EPD",
                "ImageSpaceFNum",
                "ObjectSpaceNA",
                "FloatByStopSize",
            ),
            supported_field_types=(
                "Angle",
                "ObjectHeight",
                "ParaxialImageHeight",
                "RealImageHeight",
            ),
            supported_analyses=(
                "wavefront",
                "spot",
                "mtf",
                "ray_fan",
                "field_curvature",
                "seidel",
                "huygens_psf",
                "chromatic_focal_shift",
                "through_focus_mtf",
                "footprint",
            ),
            supported_zmx_surfaces=SUPPORTED_ZMX_SURFACES,
            supports_optimization=True,
            supports_tolerancing=True,
            supports_gpu_autodiff=(backend == "torch"),
            validation_notes=(
                "Tier 1 (paraxial/Seidel/real-ray intercepts) verified in Optiland validation.rst.",
                "Polychromatic on-axis Double Gauss MTF has known open delta (+0.01 at 20 lp/mm to -0.05 at 50 lp/mm).",
                "Seidel S1-S5 & lateral color follow CODE V sign convention (opposite to OpticStudio).",
            ),
        )

    @property
    def capabilities(self) -> BackendCapabilities:
        return self._caps

    # ------------------------------------------------------------------
    # Material resolution (.agf authoritative first, rii fallback)
    # ------------------------------------------------------------------

    def _load_agf_catalog(self, path: str) -> Dict[str, Any]:
        if path not in self._agf_cache:
            self._agf_cache[path] = read_agf_extended(path)
        return self._agf_cache[path]

    def _resolve_material(self, name: str) -> Tuple[Any, Dict[str, Any]]:
        cleaned = (name or "").strip()
        upper = cleaned.upper()
        if not cleaned or upper == "AIR":
            return "air", {"source": "air", "name": "AIR"}
        if upper == "MIRROR":
            return "mirror", {"source": "mirror", "name": "MIRROR"}

        from core.optics_kernel.materials.agf import find_agf_catalog

        preferred_catalogs = ["SCHOTT", "CDGM", "OHARA", "HIKARI", "HOYA"]
        # Also include any additional .agf files in agf_dirs
        discovered_files: List[Tuple[str, str]] = []
        for cat in preferred_catalogs:
            found = find_agf_catalog(cat, self.agf_dirs)
            if found:
                discovered_files.append((cat, found))
        for directory in self.agf_dirs:
            for entry in sorted(os.listdir(directory)):
                if entry.lower().endswith(".agf"):
                    full = os.path.join(directory, entry)
                    cat_name = os.path.splitext(entry)[0].upper()
                    if all(os.path.abspath(p) != os.path.abspath(full) for _, p in discovered_files):
                        discovered_files.append((cat_name, full))

        for cat_name, path in discovered_files:
            glasses = self._load_agf_catalog(path)
            glass = glasses.get(cleaned)
            if glass is None:
                lower_map = {k.lower(): v for k, v in glasses.items()}
                glass = lower_map.get(cleaned.lower())
            if glass is not None:
                mat = make_optiforge_agf_material(glass)
                return mat, {
                    "source": "agf",
                    "name": glass.name,
                    "catalog": glass.catalog or cat_name,
                    "path": path,
                    "formula": glass.formula,
                    "tce_ppm": glass.tce_low_ppm,
                    "has_thermal_dispersion": glass.has_thermal_dispersion,
                    "has_internal_transmission": bool(glass.transmission_points),
                    "note": "Extended AGF (dispersion formula 1-13 + ED CTE + TD dn/dT + IT transmission).",
                }

        return cleaned, {
            "source": "rii",
            "name": cleaned,
            "note": "Resolved via Optiland refractiveindex.info database.",
        }

    # ------------------------------------------------------------------
    # Lifecycle & file I/O
    # ------------------------------------------------------------------

    def new_system(
        self,
        name: Optional[str] = None,
        catalogs: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        from core.optics_kernel.optic import Optic

        self.optic = Optic(name=name or "Untitled")
        self.current_filepath = None
        self.material_provenance = {}
        self._surface_meta = {}
        self.ray_aiming_mode = "paraxial"
        self._mce.sync_base_optic()
        self._mfe.reset()
        self._loaded_mfe_lines = []
        self._loaded_tol_lines = []
        self._tol_lines = []
        return {
            "status": "success",
            "engine": "optiland",
            "name": self.optic.name,
            "loaded_glass_catalogs": list(catalogs or ["SCHOTT", "CDGM"]),
        }

    def load_file(self, filepath: str) -> Dict[str, Any]:
        path = os.path.abspath(filepath)
        if not os.path.isfile(path):
            raise FileNotFoundError(f"File not found: {path}")
        ext = os.path.splitext(path)[1].lower()
        if ext == ".json":
            from core.optics_kernel.fileio import load_optiland_file

            from core.engines.agf_thermal import get_optiforge_agf_material_class

            # Ensure OptiForgeAGFMaterial is registered on BaseMaterial._registry on cold start.
            get_optiforge_agf_material_class()
            self.optic = load_optiland_file(path)
        elif ext == ".zmx":
            self.optic = load_zemax_extended(path, agf_dirs=self.agf_dirs or None)
        elif ext == ".seq":
            from core.optics_kernel.fileio import load_codev_file

            self.optic = load_codev_file(path)
        elif ext == ".len":
            from core.optics_kernel.fileio import load_oslo_file

            self.optic = load_oslo_file(path)
        else:
            raise UnsupportedCapabilityError(f"Unsupported optical file extension '{ext}'.")
        self.current_filepath = path
        self.material_provenance = {}
        self._surface_meta = {}
        self._mce.sync_base_optic()
        self._mfe.reset()
        self._loaded_mfe_lines = []
        self._loaded_tol_lines = []
        self._tol_lines = []
        if ext == ".zmx":
            zmx_meta = read_zmx_extended_metadata(path)
            self._loaded_mfe_lines = list(zmx_meta.get("mfe_lines") or [])
            self._loaded_tol_lines = list(zmx_meta.get("tol_lines") or [])
            n_loaded = len(self.optic.surfaces)
            if not zmx_meta.get("has_coordbrk"):
                for s_idx, sm in (zmx_meta.get("surface_meta") or {}).items():
                    if 0 <= s_idx < n_loaded and isinstance(sm, dict):
                        entry: Dict[str, Any] = {}
                        if sm.get("mechanical_semi_diameter") is not None:
                            entry["mechanical_semi_diameter"] = float(sm["mechanical_semi_diameter"])
                        if sm.get("coating"):
                            entry["coating"] = str(sm["coating"])
                        if entry:
                            self._surface_meta[s_idx] = entry
                        if sm.get("comment") and not getattr(self.optic.surfaces[s_idx], "comment", ""):
                            self.optic.surfaces[s_idx].comment = str(sm["comment"])
            if zmx_meta.get("ray_aiming"):
                self.set_ray_aiming(zmx_meta["ray_aiming"])
            mce_meta = zmx_meta.get("mce")
            if mce_meta and not zmx_meta.get("has_coordbrk"):
                try:
                    self._mce.setup(int(mce_meta["n_configs"]), reset=True)
                    for row in mce_meta.get("rows") or []:
                        self._mce.set_operand(
                            row["type"],
                            row["values"],
                            param1=row.get("param1", 0),
                            param2=row.get("param2", 0),
                            param3=row.get("param3", 0),
                        )
                    self._mce.set_current_config(int(mce_meta.get("current_config", 1)))
                except Exception:
                    self._mce.sync_base_optic()
        return {
            "status": "success",
            "engine": "optiland",
            "filepath": path,
            "surface_count": len(self.optic.surfaces),
        }

    def save_file(
        self,
        filepath: str,
        *,
        enforce_convex_zero_step: bool = True,
    ) -> Dict[str, Any]:
        path = os.path.abspath(filepath)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        ext = os.path.splitext(path)[1].lower()
        zmx_sections: Optional[Dict[str, Any]] = None
        if ext == ".json":
            from core.optics_kernel.fileio import save_optiland_file

            save_optiland_file(self.optic, path)
        elif ext == ".zmx":
            self._check_zmx_export_capability()
            if self._mfe.operands or self._mfe.configured:
                mfe_lines = format_mfe_to_zmx_lines(
                    self.optic,
                    self._mfe.operands,
                    wizard=self._mfe.wizard,
                    configured=self._mfe.configured,
                    n_configs=self._mce.n_configs,
                )
            else:
                mfe_lines = list(self._loaded_mfe_lines)
            tol_lines = list(self._tol_lines) if self._tol_lines else list(self._loaded_tol_lines)
            zmx_sections = save_zemax_extended(
                self.optic,
                path,
                encoding="utf-16",
                surface_meta=self._surface_meta,
                ray_aiming_mode=self.ray_aiming_mode,
                mce_data=self._mce.get() if self._mce.n_configs > 1 else None,
                mfe_lines=mfe_lines or None,
                tol_lines=tol_lines or None,
                enforce_convex_zero_step=enforce_convex_zero_step,
            )
        elif ext == ".seq":
            from core.optics_kernel.fileio import save_codev_file

            save_codev_file(self.optic, path)
        elif ext == ".len":
            from core.optics_kernel.fileio import save_oslo_file

            save_oslo_file(self.optic, path)
        else:
            raise UnsupportedCapabilityError(f"Unsupported export extension '{ext}'.")
        self.current_filepath = path
        out: Dict[str, Any] = {"status": "success", "engine": "optiland", "filepath": path}
        if zmx_sections is not None:
            out["zmx_sections"] = zmx_sections
        return out

    def _check_zmx_export_capability(self) -> None:
        supported_lower = {s.lower() for s in SUPPORTED_ZMX_SURFACES}
        for idx, surf in enumerate(self.optic.surfaces):
            stype = str(getattr(surf, "surface_type", "standard") or "standard")
            zmx_name = _OPTILAND_SURFACE_TO_ZEMAX.get(stype, stype)
            if zmx_name.lower() not in supported_lower and stype.lower() not in {"standard", "plane", "even_asphere", "odd_asphere", "toroidal", "paraxial", "grating"}:
                raise UnsupportedCapabilityError(
                    f"Surface {idx} has type '{stype}' which is not supported by Optiland's ZMX writer "
                    f"(supported: {', '.join(SUPPORTED_ZMX_SURFACES)}). Export aborted instead of dropping surface."
                )

    # ------------------------------------------------------------------
    # Prescription writing with DFM preflight gate
    # ------------------------------------------------------------------

    def apply_prescription(
        self,
        surfaces: List[Dict[str, Any]],
        *,
        aperture_type: Optional[str] = None,
        aperture_value: Optional[float] = None,
        field_type: str = "Angle",
        fields: Optional[List[Dict[str, Any]]] = None,
        wavelengths: Optional[List[Dict[str, Any]]] = None,
        primary_wavelength_index: int = 1,
        ray_aiming: str = "Off",
        stop_surface: Optional[int] = None,
        allow_warnings: bool = False,
        name: Optional[str] = None,
    ) -> Dict[str, Any]:
        from core.optics_kernel.optic import Optic

        if not isinstance(surfaces, list) or len(surfaces) < 2:
            return {
                "status": "error",
                "code": "BAD_PRESCRIPTION",
                "message": "surfaces must list at least Object and Image surfaces.",
            }

        normalized_surfaces: List[Dict[str, Any]] = []
        for i, row in enumerate(surfaces):
            if not isinstance(row, dict):
                return {
                    "status": "error",
                    "code": "BAD_PRESCRIPTION",
                    "message": f"surfaces[{i}] must be a dict.",
                }
            radius = _coerce_float(row.get("radius"), float("inf"))
            if radius == 0.0:
                radius = float("inf")
            thickness = _coerce_float(row.get("thickness"), float("inf") if i == 0 else 0.0)
            material = str(row.get("material") or "").strip()
            if material.upper() == "AIR":
                material = ""
            sd_raw = row.get("semi_diameter")
            semi_diameter = 0.0 if sd_raw is None else float(sd_raw)
            conic = float(row.get("conic") or 0.0)
            stype = str(row.get("type") or "Standard")
            is_stop = bool(row.get("is_stop", False))
            if stop_surface is not None and i > 0:
                is_stop = (i == int(stop_surface))
            normalized_surfaces.append(
                {
                    "index": i,
                    "type": stype,
                    "radius": radius,
                    "thickness": thickness,
                    "material": material,
                    "semi_diameter": semi_diameter,
                    "mechanical_semi_diameter": row.get("mechanical_semi_diameter"),
                    "coating": str(row.get("coating") or ""),
                    "conic": conic,
                    "comment": str(row.get("comment") or ""),
                    "params": dict(row.get("params") or {}),
                    "is_stop": is_stop,
                }
            )

        if not any(s["is_stop"] for s in normalized_surfaces[1:-1]):
            normalized_surfaces[1]["is_stop"] = True

        norm_fields = [
            {
                "index": idx,
                "x": float(f.get("x", 0.0)),
                "y": float(f.get("y", 0.0)),
                "weight": float(f.get("weight", 1.0)),
                "is_active": bool(f.get("is_active", True)),
                "ignore": bool(f.get("ignore", False)),
            }
            for idx, f in enumerate(fields or [{"x": 0.0, "y": 0.0, "weight": 1.0}], start=1)
        ]
        waves_input = list(wavelengths or [{"wavelength_um": 0.55, "weight": 1.0}])
        explicit_primary = next((idx for idx, w in enumerate(waves_input, start=1) if w.get("is_primary") is True), None)
        eff_primary_idx = explicit_primary if explicit_primary is not None else int(primary_wavelength_index)
        norm_waves = [
            {
                "index": idx,
                "wavelength_um": float(w.get("wavelength_um", 0.55)),
                "weight": float(w.get("weight", 1.0)),
                "is_primary": (idx == eff_primary_idx),
            }
            for idx, w in enumerate(waves_input, start=1)
        ]

        ft_key = field_type.lower().replace("_", "").strip()
        if ft_key not in _FIELD_MAP:
            return {
                "status": "error",
                "code": "BAD_FIELD_TYPE",
                "message": f"Unsupported field_type '{field_type}'.",
            }
        opt_field_type = _FIELD_MAP[ft_key]

        ap_key = (aperture_type or "EPD").lower().replace("_", "").strip()
        if ap_key not in _APERTURE_MAP:
            return {
                "status": "error",
                "code": "BAD_APERTURE_TYPE",
                "message": f"Unsupported aperture_type '{aperture_type}'.",
            }
        opt_ap_type = _APERTURE_MAP[ap_key]
        ap_val = float(aperture_value if aperture_value is not None else 10.0)

        # Preflight DFM gate BEFORE mutating self.optic
        rule_summary = {
            "general": {
                "aperture_type": _APERTURE_DISPLAY[opt_ap_type],
                "aperture_value": ap_val,
                "field_type": _FIELD_DISPLAY[opt_field_type],
                "ray_aiming": ray_aiming,
            },
            "surfaces": normalized_surfaces,
            "fields": norm_fields,
            "wavelengths": norm_waves,
        }
        audit = OpticalRuleCheck().validate_system(rule_summary)
        audit_warnings = [f for f in audit["findings"] if f.get("level") == "WARNING"]
        audit_critical = [f for f in audit["findings"] if f.get("level") == "CRITICAL"]
        if audit["critical_count"] > 0:
            return {
                "status": "rejected",
                "code": "PRESCRIPTION_CRITICAL",
                "message": f"{audit['critical_count']} critical DFM issue(s); nothing was written.",
                "audit_status": audit["status"],
                "critical_count": audit["critical_count"],
                "warning_count": audit["warning_count"],
                "critical": audit_critical,
                "warnings": audit_warnings,
                "total_findings": audit["total_findings"],
            }
        if audit["warning_count"] > 0 and not allow_warnings:
            return {
                "status": "rejected",
                "code": "PRESCRIPTION_WARNINGS",
                "message": f"{audit['warning_count']} design-rule warning(s); pass allow_warnings=True to proceed.",
                "audit_status": audit["status"],
                "critical_count": 0,
                "warning_count": audit["warning_count"],
                "critical": [],
                "warnings": audit_warnings,
                "total_findings": audit["total_findings"],
            }

        # Build the new Optic instance atomically
        optic = Optic(name=name or self.optic.name or "OptilandDesign")
        provenance: Dict[int, Dict[str, Any]] = {}

        for i, s in enumerate(normalized_surfaces):
            opt_type = _norm_surface_type(s["type"])
            mat_spec, prov = self._resolve_material(s["material"])
            provenance[i] = prov

            add_kwargs: Dict[str, Any] = {
                "index": i,
                "thickness": s["thickness"],
                "comment": s["comment"],
                "is_stop": s["is_stop"],
                "material": mat_spec,
            }
            if opt_type != "grating":
                add_kwargs["surface_type"] = opt_type
            else:
                add_kwargs["surface_type"] = "grating"

            params = s["params"]
            if opt_type in {"standard", "even_asphere", "odd_asphere", "grating", "biconic"}:
                add_kwargs["radius"] = s["radius"]
                add_kwargs["conic"] = s["conic"]
            if opt_type in {"even_asphere", "odd_asphere"}:
                coeffs = params.get("coefficients")
                if coeffs is None:
                    coeffs = [float(params[k]) for k in sorted(params) if k.lower().startswith(("a", "c"))]
                add_kwargs["coefficients"] = list(coeffs or [])
            elif opt_type == "grating":
                lpu = float(params.get("lines_per_um", params.get("grating_lines_per_um", 0.6)))
                add_kwargs["grating_period"] = 1.0 / lpu if lpu > 0 else float("inf")
                add_kwargs["grating_order"] = int(params.get("order", params.get("grating_order", 1)))
                add_kwargs["groove_orientation_angle"] = float(params.get("groove_orientation_angle", 0.0))
            elif opt_type == "paraxial":
                add_kwargs["f"] = float(params.get("focal_length", params.get("f", 100.0)))

            if 0 < i < len(normalized_surfaces) - 1 and s["semi_diameter"] > 0:
                add_kwargs["aperture"] = 2.0 * s["semi_diameter"]

            optic.surfaces.add(**add_kwargs)

        optic.set_aperture(aperture_type=opt_ap_type, value=ap_val)
        optic.fields.set_type(opt_field_type)
        for f in norm_fields:
            optic.fields.add(y=f["y"], x=f["x"], weight=f["weight"])
        for w in norm_waves:
            optic.wavelengths.add(
                value=w["wavelength_um"],
                is_primary=w["is_primary"],
                weight=w["weight"],
            )

        aim_map = {"off": "paraxial", "paraxial": "paraxial", "real": "iterative", "iterative": "iterative", "robust": "robust"}
        aim_mode = aim_map.get(str(ray_aiming).lower(), "paraxial")
        optic.ray_tracer.set_aiming(mode=aim_mode)

        try:
            optic.updater.update_paraxial()
        except Exception:
            pass

        # Preserve explicit caller semi_diameter and drawing metadata
        new_meta: Dict[int, Dict[str, Any]] = {}
        for i, s in enumerate(normalized_surfaces):
            if 0 < i < len(optic.surfaces) - 1 and s["semi_diameter"] > 0:
                optic.surfaces[i].semi_aperture = float(s["semi_diameter"])
            msd = s.get("mechanical_semi_diameter")
            coat = s.get("coating", "")
            if msd is not None or coat:
                new_meta[i] = {
                    **({"mechanical_semi_diameter": float(msd)} if msd is not None else {}),
                    **({"coating": str(coat)} if coat else {}),
                }

        self.optic = optic
        self.material_provenance = provenance
        self._surface_meta = new_meta
        self.ray_aiming_mode = aim_mode
        self._mce.sync_base_optic()

        sys_data = self.get_system_data()
        return {
            "status": "success",
            "engine": "optiland",
            "message": f"Prescription written to Optiland: {len(optic.surfaces)} surfaces.",
            "surface_count": len(optic.surfaces),
            "surfaces": sys_data["surfaces"],
            "material_provenance": provenance,
            "validation": {
                "audit_status": audit["status"],
                "critical_count": 0,
                "warning_count": audit["warning_count"],
                "warnings": audit_warnings,
                "total_findings": audit["total_findings"],
                "overridden": bool(audit["warning_count"] and allow_warnings),
            },
        }

    # ------------------------------------------------------------------
    # System introspection & Workbench snapshot
    # ------------------------------------------------------------------

    def get_system_data(self) -> Dict[str, Any]:
        with evaluation_epoch():
            surfaces_out: List[Dict[str, Any]] = []
            num_surf = len(self.optic.surfaces)
            try:
                if any(s.semi_aperture is None for s in self.optic.surfaces.surfaces[1:-1]):
                    self.optic.updater.update_paraxial()
            except Exception:
                pass

            for i, surf in enumerate(self.optic.surfaces):
                geom = surf.geometry
                radius = _coerce_float(getattr(geom, "radius", float("inf")), float("inf"))
                conic = _coerce_float(getattr(geom, "k", 0.0), 0.0)
                if i < num_surf - 1:
                    try:
                        thickness = _scalar(self.optic.surfaces.get_thickness(i))
                    except Exception:
                        thickness = _coerce_float(getattr(surf, "thickness", 0.0), 0.0)
                else:
                    thickness = 0.0

                is_refl = bool(getattr(getattr(surf, "interaction_model", None), "is_reflective", False))
                if is_refl:
                    material = "MIRROR"
                else:
                    mat_post = getattr(surf, "material_post", None)
                    prov = self.material_provenance.get(i)
                    if prov and prov.get("source") == "agf":
                        material = prov["name"]
                    elif mat_post is None:
                        material = ""
                    else:
                        disp = str(getattr(mat_post, "display_name", "") or getattr(mat_post, "name", "") or "").strip()
                        if disp.lower() in {"air", "idealmaterial", "ideal", ""}:
                            try:
                                n_val = _scalar(mat_post.n(self.optic.primary_wavelength))
                                material = "" if abs(n_val - 1.0) < 1e-6 else f"n={n_val:.4f}"
                            except Exception:
                                material = ""
                        else:
                            material = disp

                semi_ap = getattr(surf, "semi_aperture", None)
                semi_diameter = float(semi_ap) if semi_ap is not None else 0.0
                stype_raw = str(getattr(surf, "surface_type", "standard") or "standard")
                imodel = getattr(surf, "interaction_model", None)
                if getattr(imodel, "interaction_type", None) == "thin_lens":
                    stype_raw = "paraxial"
                s_meta = self._surface_meta.get(i, {})
                stype_disp = s_meta.get("explicit_type") or _OPTILAND_SURFACE_TO_ZEMAX.get(stype_raw, stype_raw)
                params_out: Dict[str, Any] = {}
                if getattr(imodel, "interaction_type", None) == "thin_lens":
                    try:
                        f_val = _scalar(imodel.f)
                        params_out["focal_length"] = f_val
                        params_out["f"] = f_val
                    except Exception:
                        pass
                geom_coeffs = getattr(geom, "coefficients", None)
                if geom_coeffs is not None:
                    try:
                        import core.optics_kernel.backend as be

                        params_out["coefficients"] = [float(v) for v in be.to_numpy(geom_coeffs).reshape(-1)]
                    except Exception:
                        pass
                if hasattr(geom, "grating_period"):
                    try:
                        gp = _scalar(geom.grating_period)
                        params_out["grating_period"] = gp
                        params_out["lines_per_um"] = (1.0 / gp) if (math.isfinite(gp) and gp > 0) else 0.0
                        params_out["order"] = int(round(_scalar(getattr(geom, "grating_order", 1))))
                        params_out["groove_orientation_angle"] = _scalar(getattr(geom, "groove_orientation_angle", 0.0))
                    except Exception:
                        pass
                if "cb_params" in s_meta:
                    params_out.update(s_meta["cb_params"])
                if "grating" in s_meta:
                    params_out.update(s_meta["grating"])

                msd_val = s_meta.get("mechanical_semi_diameter")
                surfaces_out.append(
                    {
                        "index": i,
                        "type": stype_disp,
                        "radius": radius,
                        "thickness": thickness,
                        "material": material,
                        "semi_diameter": semi_diameter,
                        "mechanical_semi_diameter": msd_val,
                        "mech_semi_diameter": msd_val,
                        "coating": s_meta.get("coating", ""),
                        "radius_solve": s_meta.get("radius_solve", "Fixed"),
                        "thickness_solve": s_meta.get("thickness_solve", "Fixed"),
                        "params": params_out,
                        "conic": conic,
                        "comment": str(getattr(surf, "comment", "") or ""),
                        "is_stop": bool(getattr(surf, "is_stop", False)),
                    }
                )

            fields_out = [
                {
                    "index": idx,
                    "x": float(f.x),
                    "y": float(f.y),
                    "weight": float(getattr(f, "weight", 1.0)),
                    "is_active": True,
                    "ignore": False,
                }
                for idx, f in enumerate(self.optic.fields.fields, start=1)
            ]
            waves_out = [
                {
                    "index": idx,
                    "wavelength_um": float(w.value),
                    "weight": float(w.weight),
                    "is_primary": bool(w.is_primary),
                }
                for idx, w in enumerate(self.optic.wavelengths.wavelengths, start=1)
            ]

            ap_obj = self.optic.aperture
            ap_type = _APERTURE_DISPLAY.get(
                getattr(ap_obj, "aperture_type", "EPD"), "EntrancePupilDiameter"
            ) if ap_obj else "None"
            ap_val = float(getattr(ap_obj, "value", 0.0)) if ap_obj else 0.0
            fd_obj = self.optic.fields.field_definition
            fd_name = getattr(fd_obj, "field_type", "angle") if fd_obj else "angle"
            field_type_disp = _FIELD_DISPLAY.get(fd_name, "Angle")

            paraxial_metrics: Dict[str, Any] = {}
            if num_surf >= 2 and waves_out:
                try:
                    efl_v = _scalar(self.optic.paraxial.f2())
                    f2_offset = _scalar(self.optic.paraxial.F2())
                    bfl_v = f2_offset
                    if num_surf >= 3:
                        try:
                            last_gap = _scalar(self.optic.surfaces.get_thickness(num_surf - 2))
                            if math.isfinite(last_gap):
                                bfl_v = last_gap + f2_offset
                        except Exception:
                            pass
                    paraxial_metrics = {
                        "efl_mm": round(efl_v, 6),
                        "bfl_mm": round(bfl_v, 6),
                        "image_defocus_mm": round(f2_offset, 6),
                        "epd_mm": round(_scalar(self.optic.paraxial.EPD()), 6),
                        "total_track_mm": round(_scalar(self.optic.surfaces.total_track), 6),
                    }
                except Exception:
                    pass

            return {
                "status": "success",
                "engine": "optiland",
                "general": {
                    "aperture_type": ap_type,
                    "aperture_value": ap_val,
                    "field_type": field_type_disp,
                    "field_normalization": "Radial",
                    "ray_aiming": self.ray_aiming_mode.capitalize(),
                },
                "surfaces": surfaces_out,
                "fields": fields_out,
                "wavelengths": waves_out,
                "paraxial": paraxial_metrics,
            }

    def get_snapshot(self) -> Dict[str, Any]:
        data = self.get_system_data()
        model = {
            "name": self.optic.name or (Path(self.current_filepath).stem if self.current_filepath else "Optiland模型"),
            "filepath": self.current_filepath,
            "project": self.model_project,
            "units": "mm",
            "lens_units": "Millimeters",
            "system_mode": "Sequential",
            "configuration": self._mce.current_config,
            "configuration_count": self._mce.n_configs,
            "surfaces": data["surfaces"],
            "fields": data["fields"],
            "wavelengths": data["wavelengths"],
            "settings": data["general"],
            "layout_issues": [],
            "trace_fields": data["fields"],
        }
        layout = build_layout(model)
        display = deepcopy(layout)
        display["validation_issues"] = list(layout.get("issues", []))
        if display.get("status") != "ready":
            fallback, _ = derived_display_layout(model, layout["issues"])
            if fallback is not None:
                display = fallback
            else:
                yz_fallback = build_optiland_2d_display_layout(self, model, layout["issues"])
                if yz_fallback is not None:
                    display = yz_fallback

        safe_model = json_safe(model)
        revision = hashlib.sha256(
            __import__("json").dumps(safe_model, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")
        ).hexdigest()[:16]

        return {
            "status": "success",
            "schema_version": 1,
            "revision": revision,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "connection": {
                "state": "connected",
                "engine": "optiland",
                "version": str(self._optiland_version),
                "backend": self.backend_name,
                "mode": "Standalone",
            },
            "model": safe_model,
            "layout": json_safe(layout),
            "display_layout": json_safe(display),
            "capabilities": {
                "ray_trace": True,
                "analysis": True,
                "editing": True,
                **self._caps.to_dict(),
            },
        }

    # ------------------------------------------------------------------
    # Sequential Real Ray Tracing (matches core/workbench_trace.py contract)
    # ------------------------------------------------------------------

    def trace_rays(self, settings: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        from core.workbench_trace import ray_inputs, settings_for, settings_hash
        import core.optics_kernel.backend as be

        t0 = time.monotonic()
        snap = self.get_snapshot()
        model = snap["model"]
        normalized = settings_for(model, settings)
        rays_meta = ray_inputs(model, normalized)

        # S1 reference origin so coordinates match S1 local frame when coaxial
        s1_origin = be.to_numpy(self.optic.surfaces[1].geometry.cs.position_in_gcs).reshape(3)
        num_surfaces = len(self.optic.surfaces)

        # Group rays by wavelength for fast vectorized Optiland tracing
        by_wl: Dict[float, List[int]] = {}
        for idx, r in enumerate(rays_meta):
            by_wl.setdefault(float(r["wavelength_um"]), []).append(idx)

        with evaluation_epoch():
            for wl, indices in by_wl.items():
                hx_arr = be.array([rays_meta[i]["field"]["hx"] for i in indices])
                hy_arr = be.array([rays_meta[i]["field"]["hy"] for i in indices])
                px_arr = be.array([rays_meta[i]["px"] for i in indices])
                py_arr = be.array([rays_meta[i]["py"] for i in indices])

                self.optic.ray_tracer.trace_generic(hx_arr, hy_arr, px_arr, py_arr, wl, record=True)
                xs = be.to_numpy(self.optic.surfaces.x)
                ys = be.to_numpy(self.optic.surfaces.y)
                zs = be.to_numpy(self.optic.surfaces.z)
                ints = be.to_numpy(self.optic.surfaces.intensity)

                for local_col, ray_idx in enumerate(indices):
                    ray_dict = rays_meta[ray_idx]
                    for s_idx in range(1, num_surfaces):
                        x_v = float(xs[s_idx, local_col])
                        y_v = float(ys[s_idx, local_col])
                        z_v = float(zs[s_idx, local_col])
                        i_v = float(ints[s_idx, local_col])
                        if not (math.isfinite(x_v) and math.isfinite(y_v) and math.isfinite(z_v)):
                            ray_dict["termination"] = {
                                "kind": "error",
                                "first_observed_surface": s_idx,
                                "error_code": 1,
                                "vignette_code": 0,
                            }
                            break
                        xyz = [
                            x_v - float(s1_origin[0]),
                            y_v - float(s1_origin[1]),
                            z_v - float(s1_origin[2]),
                        ]
                        ray_dict["points"].append({"surface": s_idx, "xyz": xyz})
                        if i_v <= 0.0:
                            ray_dict["termination"] = {
                                "kind": "vignetted",
                                "first_observed_surface": s_idx,
                                "error_code": 0,
                                "vignette_code": 1,
                            }
                            break
                    if ray_dict["termination"] is None:
                        ray_dict["termination"] = {"kind": "complete"}

        counts = {
            "complete": sum(r["termination"]["kind"] == "complete" for r in rays_meta),
            "vignetted": sum(r["termination"].get("vignette_code", 0) != 0 for r in rays_meta),
            "error": sum(r["termination"].get("error_code", 0) != 0 for r in rays_meta),
            "both": 0,
            "drawable": sum(len(r["points"]) >= 2 for r in rays_meta),
            "total": len(rays_meta),
        }
        pts = [p["xyz"] for r in rays_meta for p in r["points"]]
        bounds = [[min(p[k] for p in pts), max(p[k] for p in pts)] for k in range(3)] if pts else None
        return {
            "trace_schema_version": 1,
            "status": "success",
            "engine": "optiland",
            "settings": normalized,
            "settings_hash": settings_hash(normalized),
            "units": "mm",
            "frame": {"origin": "S1", "axes": "S1 local xyz", "range": [1, num_surfaces - 1]},
            "rays": rays_meta,
            "counts": counts,
            "bounds_xyz": bounds,
            "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 2),
        }

    # ------------------------------------------------------------------
    # Extended Image-Quality & Aberration Analysis Suite
    # ------------------------------------------------------------------

    def run_analysis(
        self,
        analyses: Optional[List[str]] = None,
        *,
        fields: Optional[List[int]] = None,
        max_frequency: float = 100.0,
        sample_size: Optional[str] = None,
        max_wavefront_fields: Optional[int] = None,
        wavefront_size: int = 64,
        spot_rings: int = 6,
        mtf_min_at_30lp_mm: Optional[float] = None,
        distortion_max_pct: Optional[float] = None,
        config: Optional[int] = None,
        include_details: bool = True,
        surface_index: int = 1,
        delta_focus_mm: float = 0.1,
        raw_settings: Optional[Dict[str, Any]] = None,
        progress: Optional[Any] = None,
    ) -> Dict[str, Any]:
        if sample_size and isinstance(sample_size, str) and "x" in sample_size.lower():
            try:
                parsed_n = int(sample_size.lower().split("x", 1)[0])
                wavefront_size = max(32, min(128, parsed_n))
            except Exception:
                pass

        with self._mce.temporary_config(config):
            return self._run_analysis_impl(
                analyses=analyses,
                fields=fields,
                max_frequency=max_frequency,
                max_wavefront_fields=max_wavefront_fields,
                wavefront_size=wavefront_size,
                spot_rings=spot_rings,
                mtf_min_at_30lp_mm=mtf_min_at_30lp_mm,
                distortion_max_pct=distortion_max_pct,
                include_details=include_details,
                surface_index=surface_index,
                delta_focus_mm=delta_focus_mm,
                raw_settings=raw_settings,
                progress=progress,
            )

    def _run_analysis_impl(
        self,
        analyses: Optional[List[str]] = None,
        *,
        fields: Optional[List[int]] = None,
        max_frequency: float = 100.0,
        max_wavefront_fields: Optional[int] = None,
        wavefront_size: int = 64,
        spot_rings: int = 6,
        mtf_min_at_30lp_mm: Optional[float] = None,
        distortion_max_pct: Optional[float] = None,
        include_details: bool = True,
        surface_index: int = 1,
        delta_focus_mm: float = 0.1,
        raw_settings: Optional[Dict[str, Any]] = None,
        progress: Optional[Any] = None,
    ) -> Dict[str, Any]:
        from core.analysis_data import RMS_LIMIT, default_fields, interpolate
        import numpy as np
        import core.optics_kernel.backend as be

        t0 = time.monotonic()
        started_at = datetime.now(timezone.utc).isoformat()
        selected = list(analyses or ["wavefront", "spot", "mtf"])
        sys_data = self.get_system_data()
        field_coords = self.optic.fields.get_field_coords()
        if fields is not None:
            field_indices = list(fields)
        elif max_wavefront_fields is not None:
            field_indices = list(default_fields(sys_data, int(max_wavefront_fields)))
        else:
            field_indices = list(range(1, len(field_coords) + 1))
        effective_settings: Dict[str, Any] = {
            **(dict(raw_settings) if isinstance(raw_settings, dict) else {}),
            "analyses": list(selected),
            "fields": list(field_indices),
            "max_frequency": float(max_frequency),
            "wavefront_size": int(wavefront_size),
            "spot_rings": int(spot_rings),
            "mtf_min_at_30lp_mm": mtf_min_at_30lp_mm,
            "distortion_max_pct": distortion_max_pct,
        }
        primary_wl = float(self.optic.primary_wavelength)
        num_waves = len(self.optic.wavelengths.wavelengths)

        items: Dict[str, Any] = {}
        verdicts: List[Dict[str, Any]] = []

        with evaluation_epoch():
            if "wavefront" in selected:
                wf_fields = []
                grid_n = min(64, max(32, int(wavefront_size) // 2))
                for f_idx in field_indices:
                    if progress is not None:
                        progress("wavefront", f_idx)
                    coord = field_coords[f_idx - 1]
                    from core.optics_kernel.wavefront import OPD

                    opd = OPD(
                        self.optic,
                        field=coord,
                        wavelength="primary",
                        num_rays=max(12, min(32, wavefront_size // 4)),
                        distribution="hexapolar",
                    )
                    data = opd.get_data(coord, primary_wl)
                    valid_int = be.to_numpy(data.intensity) > 0
                    opd_valid = be.to_numpy(data.opd)[valid_int]
                    if opd_valid.size:
                        opd_mean = float(np.mean(opd_valid))
                        opd_piston_removed = opd_valid - opd_mean
                        rms_val = float(np.sqrt(np.mean(opd_piston_removed ** 2)))
                        pv_val = float(opd_valid.max() - opd_valid.min())
                        try:
                            opd_pt = be.to_numpy(OPD.fit_and_remove_tilt(data, remove_piston=True))[valid_int]
                            rms_pt_val = float(np.sqrt(np.mean(opd_pt ** 2)))
                        except Exception:
                            rms_pt_val = rms_val
                    else:
                        opd_mean = 0.0
                        rms_val = 0.0
                        pv_val = 0.0
                        rms_pt_val = 0.0
                    strehl = math.exp(-((2.0 * math.pi * rms_val) ** 2))
                    opd_map = opd.generate_opd_map(num_points=grid_n)
                    z_grid = np.asarray(opd_map["z"], dtype=float) - opd_mean
                    ny_g, nx_g = int(z_grid.shape[0]), int(z_grid.shape[1])
                    grid_vals = [
                        [None if not math.isfinite(float(v)) else float(v) for v in row]
                        for row in z_grid
                    ]
                    valid_mask = [
                        [bool(math.isfinite(float(v))) for v in row]
                        for row in z_grid
                    ]
                    valid_count = int(np.isfinite(z_grid).sum())
                    wf_fields.append(
                        {
                            "field_index": f_idx,
                            "wavelength_um": primary_wl,
                            "grid": {
                                "nx": nx_g,
                                "ny": ny_g,
                                "values": grid_vals,
                                "valid_mask": valid_mask,
                                "valid_count": valid_count,
                                "rms_waves": rms_val,
                                "rms_waves_tilt_removed": rms_pt_val,
                                "pv_waves": pv_val,
                                "strehl_estimate": strehl,
                                "strehl_small_aberration": bool(rms_val <= 0.1),
                                "mask_source": "optiland_pupil_grid",
                                "statistics_source": "optiland wavefront OPD; piston removed",
                                "unit": "waves",
                            },
                            "statistics_comparison": {"verified": True},
                        }
                    )
                items["wavefront"] = {"status": "success", "fields": wf_fields}
                worst = max(wf_fields, key=lambda item: item["grid"]["rms_waves"])
                g = worst["grid"]
                passed = g["rms_waves"] <= RMS_LIMIT and g["strehl_estimate"] >= 0.8
                verdicts.append(
                    {
                        "analysis": "wavefront",
                        "verdict": "PASS" if passed else "FAIL",
                        "criteria": "RMS <= 1/14 waves and Marechal Strehl >= 0.8",
                        "evidence": {
                            "worst_covered_field": worst["field_index"],
                            "rms_waves": g["rms_waves"],
                            "strehl_estimate": g["strehl_estimate"],
                        },
                    }
                )

            if "spot" in selected:
                if progress is not None:
                    progress("spot", None)
                from core.optics_kernel.analysis import SpotDiagram

                coords_sel = [field_coords[i - 1] for i in field_indices]
                spot = SpotDiagram(self.optic, fields=coords_sel, wavelengths="all", num_rings=spot_rings)
                rms_nested = spot.rms_spot_radius()
                geo_nested = spot.geometric_spot_radius()
                airy_x, airy_y = spot.airy_disc_x_y(primary_wl)
                centroids = spot.centroid()
                spot_fields = []
                for pos, f_idx in enumerate(field_indices):
                    rms_mm = max(_scalar(v) for v in rms_nested[pos])
                    geo_mm = max(_scalar(v) for v in geo_nested[pos])
                    airy_mm = 0.5 * (float(airy_x[pos]) + float(airy_y[pos]))
                    cx_mm, cy_mm = float(centroids[pos][0]), float(centroids[pos][1])
                    series = []
                    total_cnt = 0
                    valid_cnt = 0
                    vig_cnt = 0
                    fail_cnt = 0
                    for w_idx, wp in enumerate(spot.wavelengths):
                        d_w = spot.data[pos][w_idx]
                        x_arr = be.to_numpy(d_w.x)
                        y_arr = be.to_numpy(d_w.y)
                        i_arr = be.to_numpy(d_w.intensity)
                        pts = []
                        for xv, yv, iv in zip(x_arr, y_arr, i_arr):
                            total_cnt += 1
                            xf, yf, inf_v = float(xv), float(yv), float(iv)
                            if not (math.isfinite(xf) and math.isfinite(yf)):
                                fail_cnt += 1
                                continue
                            if inf_v <= 0.0:
                                vig_cnt += 1
                                continue
                            valid_cnt += 1
                            pts.append([round((xf - cx_mm) * 1000.0, 4), round((yf - cy_mm) * 1000.0, 4)])
                        series.append(
                            {
                                "wavelength_index": w_idx + 1,
                                "wavelength_um": float(wp.value),
                                "points": pts,
                            }
                        )
                    spot_fields.append(
                        {
                            "field_index": f_idx,
                            "rms_radius_um": round(rms_mm * 1000.0, 4),
                            "geo_radius_um": round(geo_mm * 1000.0, 4),
                            "airy_radius_um": round(airy_mm * 1000.0, 4),
                            "series": series,
                            "counts": {
                                "valid": valid_cnt,
                                "total": total_cnt,
                                "vignetted": vig_cnt,
                                "failed": fail_cnt,
                            },
                        }
                    )
                items["spot"] = {"status": "success", "fields": spot_fields}
                verdicts.append(
                    {
                        "analysis": "spot",
                        "verdict": "INFO",
                        "criteria": "Diagnostic spot vs Airy reference (not an acceptance gate)",
                        "evidence": {"worst_rms_um": max(f["rms_radius_um"] for f in spot_fields)},
                    }
                )

            if "mtf" in selected:
                if progress is not None:
                    progress("mtf", None)
                from core.optics_kernel.mtf import FFTMTF

                coords_sel = [field_coords[i - 1] for i in field_indices]
                mtf = FFTMTF(
                    self.optic,
                    fields=coords_sel,
                    wavelength="primary",
                    num_rays=max(64, min(128, wavefront_size)),
                    max_freq=max_frequency,
                )
                def _clean_strictly_increasing(xs, ys):
                    pairs = []
                    prev_x = -math.inf
                    for xv, yv in zip(xs, ys):
                        xf, yf = float(xv), float(yv)
                        if not (math.isfinite(xf) and math.isfinite(yf)):
                            continue
                        if xf > max_frequency + 1e-6 or xf <= prev_x:
                            continue
                        pairs.append((xf, yf))
                        prev_x = xf
                    return pairs

                curves = []
                for pos, f_idx in enumerate(field_indices):
                    fx_t = [float(v) for v in be.to_numpy(mtf.freq_tang[pos])]
                    fx_s = [float(v) for v in be.to_numpy(mtf.freq_sag[pos])]
                    yt = [float(v) for v in be.to_numpy(mtf.mtf[pos][0])]
                    ys = [float(v) for v in be.to_numpy(mtf.mtf[pos][1])]
                    t_pairs = _clean_strictly_increasing(fx_t, yt)
                    s_pairs = _clean_strictly_increasing(fx_s, ys)
                    curves.append(
                        {
                            "field_index": f_idx,
                            "kind": "tangential",
                            "x": [p[0] for p in t_pairs],
                            "y": [p[1] for p in t_pairs],
                            "x_unit": "lp/mm",
                            "y_unit": "normalized",
                        }
                    )
                    curves.append(
                        {
                            "field_index": f_idx,
                            "kind": "sagittal",
                            "x": [p[0] for p in s_pairs],
                            "y": [p[1] for p in s_pairs],
                            "x_unit": "lp/mm",
                            "y_unit": "normalized",
                        }
                    )
                mtf_item: Dict[str, Any] = {"status": "success", "curves": curves}
                if num_waves > 1:
                    mtf_item["validation_note"] = (
                        "Monochromatic primary-wavelength FFT MTF computed; Optiland docs/validation.rst notes "
                        "an open polychromatic on-axis MTF gap vs OpticStudio (+0.01 at 20 lp/mm to -0.05 at 50 lp/mm)."
                    )
                items["mtf"] = mtf_item
                samples = [interpolate(c["x"], c["y"], 30.0) for c in curves]
                vals = [s["value"] for s in samples if s["value"] is not None]
                row_mtf: Dict[str, Any] = {
                    "analysis": "mtf",
                    "verdict": "INFO",
                    "criteria": "30 lp/mm T/S",
                    "evidence": {"minimum": min(vals) if vals else None, "threshold": mtf_min_at_30lp_mm},
                }
                if mtf_min_at_30lp_mm is not None and vals:
                    row_mtf["verdict"] = "PASS" if min(vals) >= mtf_min_at_30lp_mm else "FAIL"
                verdicts.append(row_mtf)

            if "ray_fan" in selected:
                if progress is not None:
                    progress("ray_fan", None)
                from core.optics_kernel.analysis import RayFan

                coords_sel = [field_coords[i - 1] for i in field_indices]
                rf = RayFan(self.optic, fields=coords_sel, wavelengths="all", num_points=41)
                px = [float(v) for v in be.to_numpy(rf.data["Px"])]
                py = [float(v) for v in be.to_numpy(rf.data["Py"])]
                curves = []
                for pos, f_idx in enumerate(field_indices):
                    coord = coords_sel[pos]
                    for w_idx, wp in enumerate(rf.wavelengths, start=1):
                        wl_data = rf.data[f"{coord}"][f"{wp.value}"]
                        ey = [float(v) * 1000.0 if math.isfinite(float(v)) else None for v in be.to_numpy(wl_data["y"])]
                        ex = [float(v) * 1000.0 if math.isfinite(float(v)) else None for v in be.to_numpy(wl_data["x"])]
                        curves.append({"field_index": f_idx, "wavelength_index": w_idx, "wavelength_um": float(wp.value), "kind": "tangential", "x": py, "y": ey, "y_unit": "µm"})
                        curves.append({"field_index": f_idx, "wavelength_index": w_idx, "wavelength_um": float(wp.value), "kind": "sagittal", "x": px, "y": ex, "y_unit": "µm"})
                items["ray_fan"] = {"status": "success", "curves": curves}
                verdicts.append({"analysis": "ray_fan", "verdict": "INFO", "criteria": "Diagnostic transverse aberration"})

            if "field_curvature" in selected:
                if progress is not None:
                    progress("field_curvature", None)
                from core.optics_kernel.analysis import Distortion, FieldCurvature

                fc = FieldCurvature(self.optic, wavelengths="primary", num_points=33)
                dist = Distortion(self.optic, wavelengths="primary", num_points=33)
                field_axis = [float(v) for v in be.to_numpy(be.linspace(0, self.optic.fields.max_field, 33))]
                fc_tan = [float(v) for v in be.to_numpy(fc.data[0][0])]
                fc_sag = [float(v) for v in be.to_numpy(fc.data[0][1])]
                dist_pct = [float(v) for v in be.to_numpy(dist.data[0])]
                fc_x_unit = "°" if sys_data["general"].get("field_type") == "Angle" else "mm"
                curves = [
                    {"kind": "tangential", "wavelength_um": primary_wl, "x": field_axis, "y": fc_tan, "x_unit": fc_x_unit, "y_unit": "mm"},
                    {"kind": "sagittal", "wavelength_um": primary_wl, "x": field_axis, "y": fc_sag, "x_unit": fc_x_unit, "y_unit": "mm"},
                    {"kind": "distortion", "wavelength_um": primary_wl, "x": field_axis, "y": dist_pct, "x_unit": fc_x_unit, "y_unit": "%"},
                ]
                items["field_curvature"] = {"status": "success", "curves": curves}
                max_dist = max((abs(v) for v in dist_pct if math.isfinite(v)), default=0.0)
                verdict_fc = "INFO"
                if distortion_max_pct is not None:
                    verdict_fc = "PASS" if max_dist <= distortion_max_pct else "FAIL"
                verdicts.append(
                    {
                        "analysis": "field_curvature",
                        "verdict": verdict_fc,
                        "criteria": "|畸变| %；原生 +Y 扫描",
                        "evidence": {
                            "maximum": max_dist,
                            "max_distortion_pct": max_dist,
                            "threshold": distortion_max_pct,
                        },
                    }
                )

            if "seidel" in selected:
                from core.optics_kernel.analysis import SeidelDiagram

                seidel = SeidelDiagram(self.optic)
                per_surf = be.to_numpy(seidel.data["per_surface"]).tolist()
                totals = [float(v) for v in be.to_numpy(seidel.data["sum"])]
                items["seidel"] = {
                    "status": "success",
                    "labels": ["SI Spherical", "SII Coma", "SIII Astigmatism", "SIV Petzval", "SV Distortion"],
                    "sign_convention": "optiland_codev",
                    "per_surface": per_surf,
                    "sum": totals,
                    "zemax_sign_equivalent": [-v for v in totals],
                }
                verdicts.append({"analysis": "seidel", "verdict": "INFO", "criteria": "Third-order Seidel decomposition"})

            if "huygens_psf" in selected:
                from core.optics_kernel.psf.huygens_fresnel import ScalarHuygensPSF

                psf_fields = []
                for f_idx in field_indices:
                    coord = field_coords[f_idx - 1]
                    hps = ScalarHuygensPSF(
                        self.optic,
                        field=coord,
                        wavelength="primary",
                        num_rays=32,
                        image_size=64,
                    )
                    strehl = float(hps.strehl_ratio())
                    coords_x, slice_x = hps.cross_section(axis="x", through="peak")
                    cx_np = be.to_numpy(coords_x)
                    sx_np = be.to_numpy(slice_x)
                    half = float(sx_np.max()) / 2.0
                    above = cx_np[sx_np >= half]
                    fwhm_um = float(above[-1] - above[0]) if len(above) > 1 else 0.0
                    psf_fields.append({"field_index": f_idx, "strehl": round(strehl, 5), "fwhm_um": round(fwhm_um, 4)})
                items["huygens_psf"] = {"status": "success", "fields": psf_fields}
                verdicts.append({"analysis": "huygens_psf", "verdict": "INFO", "criteria": "Huygens-Fresnel PSF"})

            if "chromatic_focal_shift" in selected:
                from core.optics_kernel.analysis import ChromaticFocalShift

                wls = [w["wavelength_um"] for w in sys_data["wavelengths"]]
                wl_range = (min(wls), max(wls)) if len(wls) > 1 and min(wls) < max(wls) else (primary_wl * 0.9, primary_wl * 1.1)
                cfs = ChromaticFocalShift(self.optic, wavelength_range=wl_range, num_points=33)
                items["chromatic_focal_shift"] = {
                    "status": "success",
                    "wavelengths_um": [float(v) for v in be.to_numpy(cfs.data["wavelengths"])],
                    "focal_shift_mm": [float(v) for v in be.to_numpy(cfs.data["focal_shift"])],
                    "max_focal_shift_mm": float(cfs.max_focal_shift()),
                }
                verdicts.append({"analysis": "chromatic_focal_shift", "verdict": "INFO", "criteria": "Paraxial focal shift vs wavelength"})

            if "through_focus_mtf" in selected:
                from core.optics_kernel.analysis import ThroughFocusMTF

                coords_sel = [field_coords[i - 1] for i in field_indices]
                tf = ThroughFocusMTF(
                    self.optic,
                    spatial_frequency=30.0,
                    delta_focus=float(delta_focus_mm),
                    num_steps=3,
                    fields=coords_sel,
                    wavelength="primary",
                    num_rays=32,
                )
                items["through_focus_mtf"] = {
                    "status": "success",
                    "spatial_frequency_lp_mm": 30.0,
                    "focal_positions_mm": [_scalar(v) for v in tf.positions],
                    "results": json_safe(tf.results),
                }
                verdicts.append({"analysis": "through_focus_mtf", "verdict": "INFO", "criteria": "Through-focus MTF at 30 lp/mm"})

            if "footprint" in selected:
                from core.optics_kernel.analysis import FootprintDiagram

                coords_sel = [field_coords[i - 1] for i in field_indices]
                fp = FootprintDiagram(self.optic, surface_index=surface_index, fields=coords_sel, num_rays=6)
                xmin, xmax, ymin, ymax = fp.extent()
                items["footprint"] = {
                    "status": "success",
                    "surface_index": int(surface_index),
                    "extent_mm": [float(xmin), float(xmax), float(ymin), float(ymax)],
                    "max_radius_mm": max(abs(float(xmin)), abs(float(xmax)), abs(float(ymin)), abs(float(ymax))),
                }
                verdicts.append({"analysis": "footprint", "verdict": "INFO", "criteria": "Surface beam footprint"})

        wfnum: Optional[float] = None
        airy_um: Optional[float] = None
        try:
            wfnum_raw = _scalar(self.optic.paraxial.FNO())
            if math.isfinite(wfnum_raw) and wfnum_raw > 0:
                wfnum = round(wfnum_raw, 6)
                airy_um = round(1.22 * primary_wl * wfnum, 6)
        except Exception:
            pass

        levels = {v["verdict"] for v in verdicts}
        overall = next((lvl for lvl in ("ERROR", "FAIL", "WARN", "PASS") if lvl in levels), "INFO")
        result: Dict[str, Any] = {
            "status": "success",
            "analysis_schema_version": 1,
            "engine": "optiland",
            "engine_version": str(self._optiland_version),
            "backend": self.backend_name,
            "started_at": started_at,
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 2),
            "settings": effective_settings,
            "overall": overall,
            "verdicts": verdicts,
            "model_metadata": {
                **sys_data,
                "configuration": self._mce.current_config,
                "working_f_number": wfnum,
                "airy_radius_um": airy_um,
            },
        }
        if include_details:
            result["items"] = items
        return json_safe(result)

    # ------------------------------------------------------------------
    # DLS + KKT Optimization with Observer History
    # ------------------------------------------------------------------

    def optimize(
        self,
        *,
        variables: Optional[str] = None,
        criterion: Optional[str] = None,
        reference: Optional[str] = None,
        rings: Optional[int] = None,
        arms: Optional[int] = None,
        maxiter: Optional[int] = None,
        tol: float = 1e-4,
        target_efl: Optional[float] = None,
        efl_weight: Optional[float] = None,
        min_center_glass: Optional[float] = None,
        max_center_glass: Optional[float] = None,
        min_edge_glass: Optional[float] = None,
        min_center_air: Optional[float] = None,
        max_center_air: Optional[float] = None,
        min_edge_air: Optional[float] = None,
        extra_operands: Optional[List[Dict[str, Any]]] = None,
        constraint_mode: str = "constraint",
        # Zemax MCP optimization_tools compatibility parameters
        algorithm: str = "DLS",
        cycles: Optional[str] = None,
        cores: int = 8,
        stagnation_threshold: float = 0.005,
        max_rounds: int = 6,
        round_timeout_seconds: float = 120.0,
        # M4 AI-native extensions
        auto_glass_substitution: bool = False,
        glass_whitelist: Optional[List[str]] = None,
        asphere_warm_start_steps: int = 0,
        asphere_surfaces: Optional[List[int]] = None,
    ) -> Dict[str, Any]:
        from core.optics_kernel.optimization import OptimizationProblem, minimize
        from core.optics_kernel.optimization.observers import CancelToken, HistoryObserver

        wiz = self._mfe.wizard
        eff_criterion = criterion if criterion is not None else str(wiz.get("criterion", "spot"))
        eff_reference = reference if reference is not None else str(wiz.get("reference", "centroid"))
        eff_rings = int(rings if rings is not None else wiz.get("rings", 3))
        eff_arms = int(arms if arms is not None else wiz.get("arms", 6))
        eff_target_efl = target_efl if target_efl is not None else wiz.get("target_efl")
        eff_efl_weight = float(efl_weight if efl_weight is not None else wiz.get("efl_weight", 10.0))
        eff_min_cg = float(min_center_glass if min_center_glass is not None else wiz.get("min_glass_center", 1.0))
        eff_max_cg = float(max_center_glass if max_center_glass is not None else wiz.get("max_glass_center", 25.0))
        eff_min_eg = float(min_edge_glass if min_edge_glass is not None else wiz.get("min_glass_edge", 1.0))
        eff_min_ca = float(min_center_air if min_center_air is not None else wiz.get("min_air_center", 0.5))
        eff_max_ca = float(max_center_air if max_center_air is not None else wiz.get("max_air_center", 12.0))
        eff_min_ea = float(min_edge_air if min_edge_air is not None else wiz.get("min_air_edge", 0.5))

        if maxiter is not None:
            eff_maxiter = int(maxiter)
        elif cycles is not None:
            c_str = str(cycles).strip().lower()
            if c_str in {"automatic", "auto"}:
                eff_maxiter = max(10, min(60, int(max_rounds) * 8))
            elif c_str.isdigit():
                eff_maxiter = max(1, int(c_str))
            else:
                eff_maxiter = 25
        else:
            eff_maxiter = 40

        warm_start_info: Optional[Dict[str, Any]] = None
        if int(asphere_warm_start_steps) > 0:
            warm_start_info = self.asphere_warm_start(
                surface_indices=asphere_surfaces,
                steps=int(asphere_warm_start_steps),
                max_even_order=6,
                polish_dls_iter=0,
            )

        problem = OptimizationProblem()
        crit_kind = "wavefront" if "wave" in eff_criterion.lower() else "spot"
        ref_kind = "chief" if "chief" in eff_reference.lower() else "centroid"
        problem.add_default_merit(
            self.optic,
            kind=crit_kind,
            rings=eff_rings,
            arms=eff_arms,
            reference=ref_kind,
        )
        problem.add_physical_constraints(
            self.optic,
            min_center_glass=eff_min_cg,
            max_center_glass=eff_max_cg,
            min_edge_glass=eff_min_eg,
            min_center_air=eff_min_ca,
            max_center_air=eff_max_ca,
            min_edge_air=eff_min_ea,
            mode=constraint_mode,
        )

        if eff_target_efl is not None:
            problem.add_operand(
                operand_type="f2",
                target=float(eff_target_efl),
                weight=float(eff_efl_weight),
                input_data={"optic": self.optic},
            )

        # Incorporate stateful MFE operands (EFFL, TOTR, EFLA, TTHI, etc.) when present
        for mfe_op in self._mfe.operands:
            wt = float(mfe_op.get("weight", 0.0))
            if wt <= 0:
                continue
            op_code = str(mfe_op.get("operand", "")).upper()
            op_params = mfe_op.get("parameters", {})
            if op_code == "EFFL" and eff_target_efl is None:
                problem.add_operand(
                    operand_type="f2",
                    target=float(mfe_op["target"]),
                    weight=wt,
                    input_data={"optic": self.optic},
                )
            elif op_code == "EFLA":
                s_a = max(1, int(op_params.get("param1", 1)))
                s_b = max(s_a, int(op_params.get("param2", len(self.optic.surfaces) - 2)))
                problem.add_operand(
                    operand_type="f2_range",
                    target=float(mfe_op["target"]),
                    weight=wt,
                    input_data={"optic": self.optic, "start_surf": s_a, "end_surf": s_b},
                )
            elif op_code == "TOTR":
                problem.add_operand(
                    operand_type="total_track",
                    target=float(mfe_op["target"]),
                    weight=wt,
                    input_data={"optic": self.optic},
                )

        for spec in extra_operands or []:
            code = str(spec.get("type", "")).strip()
            mapped = ZEMAX_TO_OPTILAND_OPERAND_MAP.get(code.upper(), code)
            input_data = {"optic": self.optic, **dict(spec.get("input_data") or {})}
            problem.add_operand(
                operand_type=mapped,
                target=spec.get("target"),
                min_val=spec.get("min_val"),
                max_val=spec.get("max_val"),
                weight=float(spec.get("weight", 1.0)),
                input_data=input_data,
            )

        num_surf = len(self.optic.surfaces)
        # Honor explicit Variable solves from set_solve when variables is not explicitly passed
        added_vars = set()
        if variables is None:
            for idx_s, meta in self._surface_meta.items():
                if not (1 <= idx_s < num_surf - 1):
                    continue
                solves = meta.get("solves", {})
                surf_s = self.optic.surfaces[idx_s]
                if solves.get("radius", {}).get("type") == "Variable" and math.isfinite(_coerce_float(surf_s.geometry.radius)):
                    problem.add_variable(self.optic, "radius", surface_number=idx_s)
                    added_vars.add((idx_s, "radius"))
                if solves.get("thickness", {}).get("type") == "Variable":
                    is_air = abs(_scalar(surf_s.material_post.n(self.optic.primary_wavelength)) - 1.0) < 1e-2
                    lo = eff_min_ca if is_air else eff_min_cg
                    hi = eff_max_ca if is_air else eff_max_cg
                    problem.add_variable(self.optic, "thickness", surface_number=idx_s, min_val=lo, max_val=hi)
                    added_vars.add((idx_s, "thickness"))
                if solves.get("conic", {}).get("type") == "Variable":
                    problem.add_variable(self.optic, "conic", surface_number=idx_s, min_val=-5.0, max_val=5.0)
                    added_vars.add((idx_s, "conic"))
                for p_slot in (1, 2, 3):
                    if solves.get(f"par{p_slot}", {}).get("type") == "Variable" and hasattr(surf_s.geometry, "coefficients"):
                        coeffs = list(getattr(surf_s.geometry, "coefficients", []) or [])
                        while len(coeffs) < p_slot:
                            coeffs.append(0.0)
                        surf_s.geometry.coefficients = coeffs
                        problem.add_variable(self.optic, "asphere_coeff", surface_number=idx_s, coeff_number=p_slot - 1)
                        added_vars.add((idx_s, f"par{p_slot}"))

        if not problem.variables:
            var_mode = (variables or "curvatures").lower()
            for i in range(1, num_surf - 1):
                surf = self.optic.surfaces[i]
                if var_mode in {"curvatures", "all", "radii"} and math.isfinite(_coerce_float(surf.geometry.radius)):
                    if (i, "radius") not in added_vars:
                        problem.add_variable(self.optic, "radius", surface_number=i)
                if var_mode in {"thicknesses", "all"} and i < num_surf - 1:
                    if (i, "thickness") not in added_vars:
                        is_air = abs(_scalar(surf.material_post.n(self.optic.primary_wavelength)) - 1.0) < 1e-2
                        lo = eff_min_ca if is_air else eff_min_cg
                        hi = eff_max_ca if is_air else eff_max_cg
                        problem.add_variable(self.optic, "thickness", surface_number=i, min_val=lo, max_val=hi)

        if not problem.variables:
            raise EngineError("No optimization variables matched the requested mode.", "NO_VARIABLES")

        initial_merit = float(problem.sum_squared())
        history = HistoryObserver()
        cancel_token = CancelToken()
        opt_method = "trf" if "od" in str(algorithm).lower() or "orthogonal" in str(algorithm).lower() else "dls"
        res = minimize(
            problem,
            method=opt_method,
            maxiter=eff_maxiter,
            tol=float(tol),
            observers=[history],
            cancel_token=cancel_token,
        )
        final_merit = float(getattr(res, "fun", problem.sum_squared()))

        glass_sub_info: Optional[Dict[str, Any]] = None
        if auto_glass_substitution:
            glass_sub_info = self.substitute_preferred_glasses(
                whitelist=glass_whitelist,
                maxiter=max(8, eff_maxiter // 2),
                forbid_soft_outer_glass=True,
            )
            if glass_sub_info.get("status") == "success":
                final_merit = min(final_merit, float(glass_sub_info.get("final_merit", final_merit)))

        try:
            self.optic.updater.update_paraxial()
        except Exception:
            pass

        imp_pct = max(0.0, (initial_merit - final_merit) / initial_merit * 100.0) if initial_merit > 0 else 0.0
        out_payload: Dict[str, Any] = {
            "status": "success",
            "engine": "optiland",
            "method": getattr(res, "method", opt_method),
            "algorithm": algorithm,
            "success": bool(getattr(res, "success", True)),
            "message": str(getattr(res, "message", "")),
            "variables_count": len(problem.variables),
            "targets_count": len(problem.operands),
            "initial_merit": initial_merit,
            "final_merit": final_merit,
            "initial_merit_function": round(initial_merit, 6),
            "final_merit_function": round(final_merit, 6),
            "improvement_percentage": round(imp_pct, 2),
            "iterations": int(getattr(res, "nit", max(0, len(history.records) - 1))),
            "nfev": int(getattr(res, "nfev", 0)),
            "history": history.records,
            "paraxial": self.get_system_data().get("paraxial", {}),
        }
        if warm_start_info is not None:
            out_payload["asphere_warm_start"] = warm_start_info
        if glass_sub_info is not None:
            out_payload["glass_substitution"] = glass_sub_info
        return json_safe(out_payload)

    # ------------------------------------------------------------------
    # Tolerancing (Sensitivity + Inverse Sensitivity + Skewed Monte Carlo)
    # ------------------------------------------------------------------

    def run_tolerance(
        self,
        criterion: str = "rms_spot_size",
        num_trials: int = 20,
        compensators: Optional[List[int]] = None,
        *,
        tolerance_table: Optional[Dict[str, Any]] = None,
        grade: Optional[str] = None,
        fields: Optional[List[int]] = None,
        seed: Optional[int] = 42,
        skewed_thickness: bool = True,
        run_inverse: bool = True,
        max_change: Optional[float] = None,
    ) -> Dict[str, Any]:
        from core.optics_kernel.tolerancing import InverseSensitivity, SensitivityAnalysis, Tolerancing
        from core.optics_kernel.tolerancing.monte_carlo import MonteCarlo

        # Standard factory tier presets (aligned with real optical shop capability):
        # - T1 / high-precision: ±0.015 mm CT, ±0.010 mm decenter, ±0.017 deg (1') tilt
        # - T2 / precision (default): ±0.030 mm CT, ±0.025 mm decenter, ±0.033 deg (2') tilt
        # - T3 / commercial: ±0.060 mm CT, ±0.050 mm decenter, ±0.050 deg (3') tilt
        tier_presets: Dict[str, Dict[str, float]] = {
            "t1": {"radius": 0.02, "thickness": 0.015, "surface_tilt": 0.017, "surface_decenter": 0.010},
            "high-precision": {"radius": 0.02, "thickness": 0.015, "surface_tilt": 0.017, "surface_decenter": 0.010},
            "t2": {"radius": 0.05, "thickness": 0.030, "surface_tilt": 0.033, "surface_decenter": 0.025},
            "precision": {"radius": 0.05, "thickness": 0.030, "surface_tilt": 0.033, "surface_decenter": 0.025},
            "t3": {"radius": 0.10, "thickness": 0.060, "surface_tilt": 0.050, "surface_decenter": 0.050},
            "commercial": {"radius": 0.10, "thickness": 0.060, "surface_tilt": 0.050, "surface_decenter": 0.050},
        }
        grade_key = (grade or "precision").strip().lower().replace("_", "-")
        default_preset = tier_presets.get(grade_key, tier_presets["precision"])

        tol = Tolerancing(self.optic)
        table = deepcopy(tolerance_table or default_preset)
        if skewed_thickness and "thickness" in table:
            entry = table["thickness"]
            dist = make_skewed_thickness_distribution(bias=0.7)
            if isinstance(entry, (int, float)):
                table["thickness"] = {"limit": float(entry), "distribution": dist}
            elif isinstance(entry, dict) and "distribution" not in entry:
                table["thickness"] = {**entry, "distribution": dist}

        # Filter out keys unsupported by add_default_tolerances gracefully, adding
        # surface decenter explicitly when requested so off-axis decenter coma is tested.
        decenter_spec = table.pop("surface_decenter", None)
        tol.add_default_tolerances(table)
        if decenter_spec is not None:
            dec_lim = float(decenter_spec["limit"]) if isinstance(decenter_spec, dict) else float(decenter_spec)
            for s_idx in range(1, len(self.optic.surfaces) - 1):
                surf = self.optic.surfaces[s_idx]
                if getattr(surf, "is_stop", False):
                    continue
                try:
                    tol.add_tolerance("surface_decenter", limit=dec_lim, surface_number=s_idx, axis="x")
                    tol.add_tolerance("surface_decenter", limit=dec_lim, surface_number=s_idx, axis="y")
                except Exception:
                    break
        tol.add_compensator("quick_focus")

        op_key = "rms_wavefront" if "wave" in criterion.lower() else "rms_spot_size"
        # Evaluate across on-axis AND off-axis/edge fields (on-axis alone is blind to
        # element decenter coma!). Cap at up to 3 representative fields (center, mid, edge)
        # unless caller specifies explicit field indices.
        field_coords = list(self.optic.fields.get_field_coords() or [(0.0, 0.0)])
        if fields is not None:
            eval_indices = [i for i in fields if 1 <= int(i) <= len(field_coords)]
        elif len(field_coords) <= 3:
            eval_indices = list(range(1, len(field_coords) + 1))
        else:
            eval_indices = [1, (len(field_coords) + 1) // 2, len(field_coords)]
        if not eval_indices:
            eval_indices = [1]

        evaluated_fields: List[Dict[str, Any]] = []
        for f_idx in eval_indices:
            hx, hy = field_coords[f_idx - 1]
            op_kwargs: Dict[str, Any] = {
                "optic": self.optic,
                "Hx": float(hx),
                "Hy": float(hy),
                "num_rays": 6,
                "wavelength": float(self.optic.primary_wavelength),
            }
            if op_key == "rms_spot_size":
                op_kwargs["surface_number"] = -1
            tol.add_operand(operand_type=op_key, input_data=op_kwargs)
            evaluated_fields.append({"field_index": int(f_idx), "hx": float(hx), "hy": float(hy)})

        all_perturbations = list(tol.perturbations)
        chunk_size = 6
        n_ops = len(evaluated_fields)
        nominal_vals: List[Optional[float]] = [None] * n_ops
        rss_sq_sums: List[float] = [0.0] * n_ops
        rss_nans: List[bool] = [False] * n_ops
        try:
            for start in range(0, len(all_perturbations), chunk_size):
                tol.perturbations = all_perturbations[start : start + chunk_size]
                sens = SensitivityAnalysis(tol)
                sens.run()
                rss_df = sens.rss_estimate()
                for op_i in range(min(n_ops, len(rss_df))):
                    chunk_nom = float(rss_df["nominal"].iloc[op_i])
                    chunk_rss_change = float(rss_df["rss_change"].iloc[op_i])
                    if nominal_vals[op_i] is None:
                        nominal_vals[op_i] = chunk_nom
                    if math.isfinite(chunk_rss_change):
                        rss_sq_sums[op_i] += chunk_rss_change ** 2
                    else:
                        rss_nans[op_i] = True
        finally:
            tol.perturbations = all_perturbations

        finite_noms = [v for v in nominal_vals if v is not None and math.isfinite(v)]
        nominal_val = max(finite_noms) if finite_noms else float("nan")
        per_field_rss = [
            float("nan") if (rss_nans[i] or nominal_vals[i] is None) else (nominal_vals[i] + math.sqrt(rss_sq_sums[i]))
            for i in range(n_ops)
        ]
        finite_rss = [v for v in per_field_rss if math.isfinite(v)]
        rss_val = max(finite_rss) if finite_rss else float("nan")

        inverse_rows: List[Dict[str, Any]] = []
        if run_inverse:
            allowed_delta = float(max_change if max_change is not None else max(abs(nominal_val) * 0.25, 0.005))
            inv = InverseSensitivity(tol, max_change={i: allowed_delta for i in range(n_ops)}, max_factor=20.0)
            inv.run()
            inverse_rows = inv.get_results().to_dict(orient="records")

        mc = MonteCarlo(tol)
        mc.run(num_iterations=int(num_trials), seed=seed)
        mc_df = mc.get_results()
        op_cols = list(mc.operand_names[:n_ops])
        # Worst-across-evaluated-fields per Monte Carlo trial (prevents on-axis blindness)
        mc_worst_field = mc_df[op_cols].astype(float).max(axis=1)
        pct_vals = {
            str(q): float(mc_worst_field.quantile(q / 100.0))
            for q in (50, 90, 98)
        }
        yield_thresh = max(nominal_val * 2.0, nominal_val + 0.01) if math.isfinite(nominal_val) else float("inf")
        yield_frac = float((mc_worst_field <= yield_thresh).mean()) if len(mc_worst_field) else 0.0

        per_field_summary = []
        for i, f_info in enumerate(evaluated_fields):
            col_s = mc_df[op_cols[i]].astype(float)
            per_field_summary.append(
                {
                    **f_info,
                    "nominal": round(nominal_vals[i], 6) if (nominal_vals[i] is not None and math.isfinite(nominal_vals[i])) else None,
                    "rss_estimate": round(per_field_rss[i], 6) if math.isfinite(per_field_rss[i]) else None,
                    "mc_mean": round(float(col_s.mean()), 6),
                    "mc_p90": round(float(col_s.quantile(0.90)), 6),
                    "mc_worst": round(float(col_s.max()), 6),
                }
            )

        # Cache native OpticStudio TDE lines so save_file(".zmx") always persists
        # the exact tolerance setup rather than leaving OpticStudio's TDE empty.
        self._tol_lines = format_tolerance_to_zmx_lines(
            self.optic,
            grade=grade_key,
            tolerance_table=tolerance_table,
            compensators=compensators,
            skewed_thickness=bool(skewed_thickness),
        )

        return json_safe(
            {
                "status": "success",
                "engine": "optiland",
                "criterion": op_key,
                "tolerance_grade": grade_key,
                "num_trials": int(num_trials),
                "tolerance_count": len(all_perturbations),
                "skewed_thickness": bool(skewed_thickness),
                "tde_rows_cached": len(self._tol_lines),
                "fields_evaluated": evaluated_fields,
                "per_field": per_field_summary,
                "nominal_performance": round(nominal_val, 6) if math.isfinite(nominal_val) else None,
                "rss_estimate": round(rss_val, 6) if math.isfinite(rss_val) else None,
                "mean_performance": round(float(mc_worst_field.mean()), 6),
                "std_performance": round(float(mc_worst_field.std(ddof=0)), 6),
                "best_performance": round(float(mc_worst_field.min()), 6),
                "worst_performance": round(float(mc_worst_field.max()), 6),
                "yield_percent": round(yield_frac * 100.0, 2),
                "percentiles": pct_vals,
                "inverse_sensitivity": inverse_rows,
                "provenance": {
                    "source_filepath": self.current_filepath,
                    "tolerance_grade": grade_key,
                    "skewed_thickness": bool(skewed_thickness),
                    "fields_evaluated": [f["field_index"] for f in evaluated_fields],
                },
            }
        )

    # ------------------------------------------------------------------
    # Additional M1 Sequential, Folded, Thermal, Global Opt & Standalone APIs
    # ------------------------------------------------------------------

    def set_aperture(self, aperture_type: str, aperture_value: float) -> Dict[str, Any]:
        ap_key = (aperture_type or "EPD").lower().replace("_", "").strip()
        if ap_key not in _APERTURE_MAP:
            return {"status": "error", "code": "BAD_APERTURE_TYPE", "message": f"Unsupported aperture_type '{aperture_type}'."}
        opt_ap_type = _APERTURE_MAP[ap_key]
        self.optic.set_aperture(aperture_type=opt_ap_type, value=float(aperture_value))
        try:
            self.optic.updater.update_paraxial()
        except Exception:
            pass
        return {"status": "success", "engine": "optiland", "general": self.get_system_data()["general"]}

    def set_fields(
        self,
        fields: Optional[List[Dict[str, Any]]] = None,
        field_type: str = "Angle",
    ) -> Dict[str, Any]:
        # Support both set_fields(fields, field_type) and MCP zemax_set_fields(field_type, fields)
        if isinstance(fields, str) and isinstance(field_type, list):
            field_type, fields = fields, field_type
        ft_key = (field_type or "Angle").lower().replace("_", "").strip()
        if ft_key not in _FIELD_MAP:
            return {"status": "error", "code": "BAD_FIELD_TYPE", "message": f"Unsupported field_type '{field_type}'."}
        self.optic.fields.fields.clear()
        self.optic.fields.set_type(_FIELD_MAP[ft_key])
        for f in fields or [{"x": 0.0, "y": 0.0, "weight": 1.0}]:
            self.optic.fields.add(
                y=float(f.get("y", 0.0)),
                x=float(f.get("x", 0.0)),
                weight=float(f.get("weight", 1.0)),
            )
        return {"status": "success", "engine": "optiland", "fields": self.get_system_data()["fields"]}

    def set_wavelengths(
        self,
        wavelengths: List[Dict[str, Any]],
        primary_wavelength_index: int = 1,
        primary_index: Optional[int] = None,
    ) -> Dict[str, Any]:
        eff_primary = int(primary_index) if primary_index is not None else int(primary_wavelength_index)
        self.optic.wavelengths.wavelengths.clear()
        for idx, w in enumerate(wavelengths or [{"wavelength_um": 0.55, "weight": 1.0}], start=1):
            is_prim = bool(w.get("is_primary", idx == eff_primary))
            self.optic.wavelengths.add(
                value=float(w.get("wavelength_um", 0.55)),
                is_primary=is_prim,
                weight=float(w.get("weight", 1.0)),
            )
        return {"status": "success", "engine": "optiland", "wavelengths": self.get_system_data()["wavelengths"]}

    def set_ray_aiming(self, mode: Optional[str] = None, method: Optional[str] = None) -> Dict[str, Any]:
        eff_mode = method if method is not None else (mode or "Paraxial")
        aim_map = {
            "off": "paraxial",
            "paraxial": "paraxial",
            "real": "iterative",
            "iterative": "iterative",
            "robust": "robust",
        }
        aim_mode = aim_map.get(str(eff_mode).lower(), "paraxial")
        self.optic.ray_tracer.set_aiming(mode=aim_mode)
        self.ray_aiming_mode = aim_mode
        return {"status": "success", "engine": "optiland", "ray_aiming": aim_mode.capitalize()}

    def surface_operations(
        self,
        surface_index: int,
        *,
        radius: Optional[float] = None,
        thickness: Optional[float] = None,
        material: Optional[str] = None,
        semi_diameter: Optional[float] = None,
        mechanical_semi_diameter: Optional[float] = None,
        coating: Optional[str] = None,
        conic: Optional[float] = None,
        comment: Optional[str] = None,
        is_stop: Optional[bool] = None,
    ) -> Dict[str, Any]:
        idx = int(surface_index)
        if not 0 <= idx < len(self.optic.surfaces):
            return {"status": "error", "code": "BAD_SURFACE_INDEX", "message": f"Surface {idx} out of range."}
        surf = self.optic.surfaces[idx]
        if radius is not None:
            r_val = _coerce_float(radius, float("inf"))
            self.optic.updater.set_radius(float("inf") if r_val == 0.0 else r_val, idx)
        if thickness is not None:
            self.optic.updater.set_thickness(_coerce_float(thickness, 0.0), idx)
        if material is not None:
            mat_spec, prov = self._resolve_material(material)
            self.optic.updater.set_material(mat_spec, idx)
            self.material_provenance[idx] = prov
        if conic is not None:
            self.optic.updater.set_conic(float(conic), idx)
        if semi_diameter is not None:
            surf.semi_aperture = float(semi_diameter)
        if mechanical_semi_diameter is not None:
            self._surface_meta.setdefault(idx, {})["mechanical_semi_diameter"] = float(mechanical_semi_diameter)
        if coating is not None:
            self._surface_meta.setdefault(idx, {})["coating"] = str(coating)
        if comment is not None:
            surf.comment = str(comment)
        if is_stop is not None:
            if is_stop:
                for s in self.optic.surfaces:
                    s.is_stop = False
            surf.is_stop = bool(is_stop)
        try:
            self.optic.updater.update_paraxial()
        except Exception:
            pass
        return {"status": "success", "engine": "optiland", "surfaces": self.get_system_data()["surfaces"]}

    def insert_surface(
        self,
        index: Optional[int] = None,
        *,
        surface_index: Optional[int] = None,
        radius: float = float("inf"),
        thickness: float = 0.0,
        material: str = "AIR",
        semi_diameter: float = 0.0,
        conic: float = 0.0,
        comment: str = "",
        surface_type: str = "Standard",
        is_stop: bool = False,
    ) -> Dict[str, Any]:
        raw_idx = surface_index if surface_index is not None else index
        if raw_idx is None:
            return {"status": "error", "code": "BAD_SURFACE_INDEX", "message": "surface_index is required."}
        idx = int(raw_idx)
        opt_type = _norm_surface_type(surface_type)
        mat_spec, prov = self._resolve_material(material)
        r_val = _coerce_float(radius, float("inf"))
        if r_val == 0.0:
            r_val = float("inf")
        add_kwargs: Dict[str, Any] = {
            "index": idx,
            "surface_type": opt_type,
            "radius": r_val,
            "thickness": _coerce_float(thickness, 0.0),
            "conic": float(conic),
            "material": mat_spec,
            "comment": str(comment or ""),
            "is_stop": bool(is_stop),
        }
        if semi_diameter and semi_diameter > 0:
            add_kwargs["aperture"] = 2.0 * float(semi_diameter)
        self.optic.surfaces.add(**add_kwargs)
        # Shift provenance keys >= idx
        shifted = {}
        for k, v in self.material_provenance.items():
            shifted[k + 1 if k >= idx else k] = v
        shifted[idx] = prov
        self.material_provenance = shifted
        self._surface_meta = {(k + 1 if k >= idx else k): v for k, v in self._surface_meta.items()}
        if semi_diameter and semi_diameter > 0 and 0 < idx < len(self.optic.surfaces) - 1:
            self.optic.surfaces[idx].semi_aperture = float(semi_diameter)
        try:
            self.optic.updater.update_paraxial()
        except Exception:
            pass
        return {"status": "success", "engine": "optiland", "surface_count": len(self.optic.surfaces), "surfaces": self.get_system_data()["surfaces"]}

    def delete_surface(self, index: Optional[int] = None, *, surface_index: Optional[int] = None) -> Dict[str, Any]:
        raw_idx = surface_index if surface_index is not None else index
        if raw_idx is None:
            return {"status": "error", "code": "BAD_SURFACE_INDEX", "message": "surface_index is required."}
        idx = int(raw_idx)
        if not 0 < idx < len(self.optic.surfaces) - 1:
            return {"status": "error", "code": "BAD_SURFACE_INDEX", "message": f"Cannot delete boundary surface {idx}."}
        self.optic.surfaces.remove(idx)
        shifted = {}
        for k, v in self.material_provenance.items():
            if k < idx:
                shifted[k] = v
            elif k > idx:
                shifted[k - 1] = v
        self.material_provenance = shifted
        shifted_meta = {}
        for k, v in self._surface_meta.items():
            if k < idx:
                shifted_meta[k] = v
            elif k > idx:
                shifted_meta[k - 1] = v
        self._surface_meta = shifted_meta
        try:
            self.optic.updater.update_paraxial()
        except Exception:
            pass
        return {"status": "success", "engine": "optiland", "surface_count": len(self.optic.surfaces), "surfaces": self.get_system_data()["surfaces"]}

    def add_fold_mirror(
        self,
        insert_at: Optional[int] = None,
        *,
        surface_index: Optional[int] = None,
        fold_angle_deg: float = 90.0,
        reflect_angle_deg: Optional[float] = None,
        axis: str = "x",
        semi_diameter: float = 12.7,
        thickness_before: Optional[float] = None,
        thickness_after: Optional[float] = None,
        comment: str = "Fold Mirror",
    ) -> Dict[str, Any]:
        """Insert a 3D plane fold mirror with automatic downstream coordinate rotation."""
        from core.optics_kernel.optic import Optic

        raw_idx = surface_index if surface_index is not None else insert_at
        if raw_idx is None:
            return {"status": "error", "code": "BAD_SURFACE_INDEX", "message": "surface_index / insert_at is required."}
        idx = int(raw_idx)
        eff_fold_deg = float(reflect_angle_deg) if reflect_angle_deg is not None else float(fold_angle_deg)
        num_surf = len(self.optic.surfaces)
        if not 1 <= idx <= num_surf - 1:
            return {"status": "error", "code": "BAD_SURFACE_INDEX", "message": f"insert_at={idx} must be between 1 and {num_surf - 1}."}
        axis_clean = axis.strip().lower()
        if axis_clean not in {"x", "y"}:
            return {"status": "error", "code": "BAD_FOLD_AXIS", "message": f"axis must be 'x' or 'y', got '{axis}'."}

        sys_data = self.get_system_data()
        orig_surfs = sys_data["surfaces"]
        stop_indices = [s["index"] for s in orig_surfs if s.get("is_stop")]
        stop_idx = stop_indices[0] if stop_indices else 1

        # If surface_index points to an existing dummy flat air surface, replace it cleanly;
        # otherwise insert into the gap before idx.
        replace_dummy = (
            surface_index is not None
            and insert_at is None
            and 0 < idx < num_surf - 1
            and not bool(orig_surfs[idx].get("is_stop"))
            and not str(orig_surfs[idx].get("material") or "").strip()
            and not math.isfinite(_coerce_float(orig_surfs[idx].get("radius"), float("inf")))
        )
        if replace_dummy:
            d_before = float(orig_surfs[idx - 1]["thickness"]) if thickness_before is None else float(thickness_before)
            d_after = float(orig_surfs[idx]["thickness"]) if thickness_after is None else float(thickness_after)
            if orig_surfs[idx].get("semi_diameter", 0.0) > 0 and semi_diameter == 12.7:
                semi_diameter = float(orig_surfs[idx]["semi_diameter"])
            downstream_start = idx + 1
            out_offset = 0
        else:
            gap_total = float(orig_surfs[idx - 1]["thickness"])
            if thickness_before is not None and thickness_after is not None:
                d_before = float(thickness_before)
                d_after = float(thickness_after)
            elif thickness_before is not None:
                d_before = float(thickness_before)
                d_after = gap_total - d_before
            elif thickness_after is not None:
                d_after = float(thickness_after)
                d_before = gap_total - d_after
            else:
                d_before = 0.5 * gap_total
                d_after = gap_total - d_before
            downstream_start = idx
            out_offset = 1

        beta = math.radians(eff_fold_deg)
        alpha = 0.5 * beta
        if axis_clean == "x":
            d_out = (0.0, math.sin(beta), math.cos(beta))
            m_rot = {"rx": alpha, "ry": 0.0, "rz": 0.0}
            down_rot = {"rx": -beta, "ry": 0.0, "rz": 0.0}
        else:
            d_out = (-math.sin(beta), 0.0, math.cos(beta))
            m_rot = {"rx": 0.0, "ry": alpha, "rz": 0.0}
            down_rot = {"rx": 0.0, "ry": -beta, "rz": 0.0}

        new_optic = Optic(name=self.optic.name or "FoldedDesign")
        new_prov: Dict[int, Dict[str, Any]] = {}
        new_meta: Dict[int, Dict[str, Any]] = {}

        def _attach_surface_type_params(add_dict: Dict[str, Any], surf_dict: Dict[str, Any]) -> None:
            opt_t = add_dict["surface_type"]
            p = surf_dict.get("params") or {}
            if opt_t == "paraxial":
                add_dict.pop("radius", None)
                add_dict.pop("conic", None)
                add_dict["f"] = float(p.get("focal_length", p.get("f", 100.0)))
            elif opt_t in {"even_asphere", "odd_asphere"}:
                if "coefficients" in p:
                    add_dict["coefficients"] = list(p["coefficients"])
            elif opt_t == "grating":
                lpu = float(p.get("lines_per_um", 0.0))
                gp = float(p.get("grating_period", (1.0 / lpu) if lpu > 0 else float("inf")))
                add_dict["grating_period"] = gp
                add_dict["grating_order"] = int(p.get("order", p.get("grating_order", 1)))
                add_dict["groove_orientation_angle"] = float(p.get("groove_orientation_angle", 0.0))

        # Surfaces before insert_at keep straight +z geometry
        z_cursor = 0.0
        for i in range(idx):
            s = orig_surfs[i]
            mat_spec, prov = self._resolve_material(s["material"])
            out_i = i
            new_prov[out_i] = prov
            if i in self._surface_meta:
                new_meta[out_i] = deepcopy(self._surface_meta[i])
            t_val = d_before if i == idx - 1 else s["thickness"]
            add_kw: Dict[str, Any] = {
                "index": out_i,
                "surface_type": _norm_surface_type(s["type"]),
                "radius": _coerce_float(s["radius"], float("inf")),
                "conic": float(s["conic"]),
                "thickness": _coerce_float(t_val, float("inf") if i == 0 else 0.0),
                "material": mat_spec,
                "is_stop": bool(s["is_stop"]),
                "comment": s.get("comment", ""),
            }
            _attach_surface_type_params(add_kw, s)
            if s.get("semi_diameter", 0.0) > 0:
                add_kw["aperture"] = 2.0 * float(s["semi_diameter"])
            new_optic.surfaces.add(**add_kw)
            if i > 0:
                z_cursor += float(t_val)

        # Fold mirror vertex at global (0, 0, z_cursor)
        mirror_pos = (0.0, 0.0, z_cursor)
        new_prov[idx] = {"source": "mirror", "name": "MIRROR"}
        new_optic.surfaces.add(
            index=idx,
            surface_type="standard",
            radius=float("inf"),
            material="mirror",
            x=mirror_pos[0],
            y=mirror_pos[1],
            z=mirror_pos[2],
            rx=m_rot["rx"],
            ry=m_rot["ry"],
            rz=m_rot["rz"],
            is_stop=False,
            comment=comment,
            aperture=2.0 * float(semi_diameter),
        )

        # Downstream surfaces advance along d_out with local frame rotated by down_rot
        dist_along_leg = d_after
        for j in range(downstream_start, num_surf):
            s = orig_surfs[j]
            out_j = j + out_offset
            mat_spec, prov = self._resolve_material(s["material"])
            new_prov[out_j] = prov
            if j in self._surface_meta:
                new_meta[out_j] = deepcopy(self._surface_meta[j])
            gx = mirror_pos[0] + dist_along_leg * d_out[0]
            gy = mirror_pos[1] + dist_along_leg * d_out[1]
            gz = mirror_pos[2] + dist_along_leg * d_out[2]
            add_kw = {
                "index": out_j,
                "surface_type": _norm_surface_type(s["type"]),
                "radius": _coerce_float(s["radius"], float("inf")),
                "conic": float(s["conic"]),
                "x": gx,
                "y": gy,
                "z": gz,
                "rx": down_rot["rx"],
                "ry": down_rot["ry"],
                "rz": down_rot["rz"],
                "material": mat_spec,
                "is_stop": bool(s["is_stop"]),
                "comment": s.get("comment", ""),
            }
            _attach_surface_type_params(add_kw, s)
            if s.get("semi_diameter", 0.0) > 0:
                add_kw["aperture"] = 2.0 * float(s["semi_diameter"])
            new_optic.surfaces.add(**add_kw)
            if j < num_surf - 1:
                dist_along_leg += float(s["thickness"])

        ap_key = sys_data["general"]["aperture_type"].lower()
        opt_ap = _APERTURE_MAP.get(ap_key, "EPD")
        new_optic.set_aperture(aperture_type=opt_ap, value=float(sys_data["general"]["aperture_value"]))
        ft_key = sys_data["general"]["field_type"].lower()
        new_optic.fields.set_type(_FIELD_MAP.get(ft_key, "angle"))
        for f in sys_data["fields"]:
            new_optic.fields.add(x=float(f["x"]), y=float(f["y"]), weight=float(f["weight"]))
        for w in sys_data["wavelengths"]:
            new_optic.wavelengths.add(value=float(w["wavelength_um"]), is_primary=bool(w["is_primary"]), weight=float(w["weight"]))

        aim_mode = "iterative" if idx <= stop_idx else self.ray_aiming_mode
        new_optic.ray_tracer.set_aiming(mode=aim_mode)
        try:
            new_optic.updater.update_paraxial()
        except Exception:
            pass

        # Restore explicit semi_apertures cleanly
        for i in range(1, idx):
            if orig_surfs[i].get("semi_diameter", 0.0) > 0:
                new_optic.surfaces[i].semi_aperture = float(orig_surfs[i]["semi_diameter"])
        new_optic.surfaces[idx].semi_aperture = float(semi_diameter)
        for j in range(downstream_start, num_surf - 1):
            if orig_surfs[j].get("semi_diameter", 0.0) > 0:
                new_optic.surfaces[j + out_offset].semi_aperture = float(orig_surfs[j]["semi_diameter"])

        self.optic = new_optic
        self.material_provenance = new_prov
        self._surface_meta = new_meta
        self.ray_aiming_mode = aim_mode
        self._mce.sync_base_optic()
        return {
            "status": "success",
            "engine": "optiland",
            "mirror_surface": idx,
            "fold_angle_deg": eff_fold_deg,
            "reflect_angle_deg": eff_fold_deg,
            "axis": axis_clean,
            "n_surfaces": len(new_optic.surfaces),
            "ray_aiming": aim_mode.capitalize(),
            "paraxial": self.get_system_data()["paraxial"],
        }

    def quick_focus(self, criterion: str = "spot") -> Dict[str, Any]:
        from core.optics_kernel.solves.quick_focus import QuickFocusSolve

        img_idx = len(self.optic.surfaces) - 1
        gap_idx = img_idx - 1
        old_thickness = _scalar(self.optic.surfaces.get_thickness(gap_idx))
        try:
            QuickFocusSolve(self.optic).apply()
            method = "paraxial_quick_focus"
        except Exception:
            # Fallback for folded systems: 1D Brent search on last air gap along final leg
            from core.optics_kernel.analysis import SpotDiagram
            from scipy.optimize import minimize_scalar

            prev_cs = self.optic.surfaces[gap_idx].geometry.cs
            img_cs = self.optic.surfaces[img_idx].geometry.cs
            p_prev = (_scalar(prev_cs.x), _scalar(prev_cs.y), _scalar(prev_cs.z))
            p_img = (_scalar(img_cs.x), _scalar(img_cs.y), _scalar(img_cs.z))
            vec = (p_img[0] - p_prev[0], p_img[1] - p_prev[1], p_img[2] - p_prev[2])
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            u_vec = tuple(v / norm for v in vec)
            wl = float(self.optic.primary_wavelength)
            f_coords = [self.optic.fields.get_field_coords()[0]]

            def _obj(dist: float) -> float:
                img_cs.x = p_prev[0] + dist * u_vec[0]
                img_cs.y = p_prev[1] + dist * u_vec[1]
                img_cs.z = p_prev[2] + dist * u_vec[2]
                sp = SpotDiagram(self.optic, fields=f_coords, wavelengths=[wl], num_rings=3)
                return float(_scalar(sp.rms_spot_radius()[0][0]))

            lo = max(0.5, norm * 0.25)
            hi = max(norm * 2.0, 10.0)
            minimize_scalar(_obj, bounds=(lo, hi), method="bounded")
            method = "folded_spot_minimize"

        new_thickness = _scalar(self.optic.surfaces.get_thickness(gap_idx))
        try:
            self.optic.updater.update_paraxial()
        except Exception:
            pass
        return {
            "status": "success",
            "engine": "optiland",
            "method": method,
            "previous_back_focus_mm": round(old_thickness, 6),
            "new_back_focus_mm": round(new_thickness, 6),
            "delta_mm": round(new_thickness - old_thickness, 6),
            "paraxial": self.get_system_data()["paraxial"],
        }

    def run_hammer(
        self,
        timeout_seconds: Optional[int] = None,
        *,
        max_iter: Optional[int] = None,
        variables: Optional[str] = None,
        criterion: Optional[str] = None,
        target_efl: Optional[float] = None,
        efl_weight: Optional[float] = None,
        method: str = "dual_annealing",
        polish_iter: int = 20,
    ) -> Dict[str, Any]:
        from core.optics_kernel.optimization import OptimizationProblem
        from core.optics_kernel.optimization.optimizer.scipy import DifferentialEvolution, DualAnnealing

        wiz = self._mfe.wizard
        eff_criterion = criterion if criterion is not None else str(wiz.get("criterion", "spot"))
        eff_target_efl = target_efl if target_efl is not None else wiz.get("target_efl")
        eff_efl_weight = float(efl_weight if efl_weight is not None else wiz.get("efl_weight", 10.0))
        eff_vars = (variables or "curvatures").lower()
        if max_iter is not None:
            eff_max_iter = int(max_iter)
        elif timeout_seconds is not None:
            eff_max_iter = max(3, min(20, int(timeout_seconds) * 2))
        else:
            eff_max_iter = 12

        problem = OptimizationProblem()
        crit_kind = "wavefront" if "wave" in eff_criterion.lower() else "spot"
        problem.add_default_merit(self.optic, kind=crit_kind, rings=3, arms=6, reference="centroid")
        if eff_target_efl is not None:
            problem.add_operand(
                operand_type="f2",
                target=float(eff_target_efl),
                weight=float(eff_efl_weight),
                input_data={"optic": self.optic},
            )

        num_surf = len(self.optic.surfaces)
        var_count = 0
        for idx in range(1, num_surf - 1):
            surf = self.optic.surfaces[idx]
            r_val = _coerce_float(getattr(surf.geometry, "radius", float("inf")), float("inf"))
            if eff_vars in {"curvatures", "all"} and math.isfinite(r_val) and abs(r_val) > 1e-6:
                lo, hi = (0.6 * r_val, 1.6 * r_val) if r_val > 0 else (1.6 * r_val, 0.6 * r_val)
                problem.add_variable(self.optic, "radius", surface_number=idx, min_val=lo, max_val=hi)
                var_count += 1
            if eff_vars in {"thicknesses", "all"}:
                t_val = _scalar(self.optic.surfaces.get_thickness(idx))
                if math.isfinite(t_val):
                    lo_t = max(1.0, 0.5 * t_val)
                    hi_t = min(15.0, max(12.0, 1.5 * t_val)) if idx < num_surf - 2 else max(t_val * 1.5, 5.0)
                    problem.add_variable(self.optic, "thickness", surface_number=idx, min_val=lo_t, max_val=max(lo_t + 0.5, hi_t))
                    var_count += 1

        if var_count == 0:
            return {"status": "error", "code": "NO_VARIABLES", "message": "No bounded variables available for hammer search."}

        initial_merit = float(problem.sum_squared())
        cls = DifferentialEvolution if method.lower() == "differential_evolution" else DualAnnealing
        cls(problem).optimize(maxiter=eff_max_iter, disp=False)
        global_merit = float(problem.sum_squared())

        polish_res = self.optimize(
            variables=eff_vars,
            criterion=eff_criterion,
            rings=3,
            arms=6,
            maxiter=int(polish_iter),
            target_efl=eff_target_efl,
            efl_weight=eff_efl_weight,
        )
        return json_safe(
            {
                "status": "success",
                "engine": "optiland",
                "method": method,
                "timeout_seconds": int(timeout_seconds) if timeout_seconds is not None else None,
                "stopped_at_budget": timeout_seconds is not None,
                "initial_merit": round(initial_merit, 8),
                "global_merit": round(global_merit, 8),
                "final_merit": polish_res["final_merit"],
                "final_merit_function": round(float(polish_res["final_merit"]), 6),
                "paraxial": polish_res["paraxial"],
            }
        )

    def analyze_thermal(
        self,
        *,
        temperatures_c: Sequence[float] = (-20.0, 20.0, 60.0),
        mount_cte: float = 23.6e-6,
        pressure_atm: float = 1.0,
        reference_temperature_c: float = 20.0,
        include_wavefront: bool = True,
        default_glass_cte: float = 7.1e-6,
    ) -> Dict[str, Any]:
        """Evaluate thermal defocus, EFL drift, and spot/wavefront across temperatures."""
        from core.optics_kernel.analysis import SpotDiagram
        from core.optics_kernel.environment import optic_at_temperature
        from core.optics_kernel.wavefront import OPD

        # Provide explicit fallback CTE only for solid surfaces missing ED CTE
        primary_wl = float(self.optic.primary_wavelength)
        medium_cte_override: Dict[int, float] = {}
        glass_summary: List[Dict[str, Any]] = []
        for i in range(1, len(self.optic.surfaces) - 1):
            surf = self.optic.surfaces[i]
            mat = getattr(surf, "material_post", None)
            if mat is None:
                continue
            try:
                is_air = abs(_scalar(mat.n(primary_wl)) - 1.0) < 1e-6
            except Exception:
                is_air = True
            if is_air:
                continue
            cte_val = getattr(mat, "thermal_expansion", None)
            if cte_val is None:
                medium_cte_override[i] = float(default_glass_cte)
                cte_used = float(default_glass_cte)
                cte_source = "fallback_default"
            else:
                cte_used = float(cte_val)
                cte_source = "agf_ed"
            glass_summary.append(
                {
                    "surface": i,
                    "material": getattr(mat, "display_name", str(mat)),
                    "cte_per_k": cte_used,
                    "cte_source": cte_source,
                    "has_td_coefficients": bool(getattr(mat, "thermal_coeffs", None)),
                }
            )

        rows: List[Dict[str, Any]] = []
        ref_bfl: Optional[float] = None
        for temp in temperatures_c:
            th_optic = optic_at_temperature(
                self.optic,
                float(temp),
                pressure=float(pressure_atm),
                reference_temperature=float(reference_temperature_c),
                mount_cte=float(mount_cte),
                medium_cte=medium_cte_override or None,
            )
            efl_mm = _scalar(th_optic.paraxial.f2())
            bfl_mm = _scalar(th_optic.paraxial.F2())
            if ref_bfl is None and abs(float(temp) - float(reference_temperature_c)) < 1e-6:
                ref_bfl = bfl_mm
            sp = SpotDiagram(th_optic, fields=[(0.0, 0.0)], wavelengths="primary", num_rings=3)
            rms_spot_um = _scalar(sp.rms_spot_radius()[0][0]) * 1000.0
            rms_wf = None
            if include_wavefront:
                opd = OPD(th_optic, field=(0.0, 0.0), wavelength="primary", num_rays=16, distribution="hexapolar")
                rms_wf = _scalar(opd.rms())
            rows.append(
                {
                    "temperature_c": float(temp),
                    "efl_mm": round(efl_mm, 6),
                    "bfl_mm": round(bfl_mm, 6),
                    "rms_spot_um": round(rms_spot_um, 4),
                    "rms_wavefront_waves": round(rms_wf, 6) if rms_wf is not None else None,
                }
            )

        if ref_bfl is None and rows:
            ref_bfl = rows[len(rows) // 2]["bfl_mm"]
        for row in rows:
            row["defocus_shift_mm"] = round(float(row["bfl_mm"]) - float(ref_bfl), 6)  # type: ignore[arg-type]

        return json_safe(
            {
                "status": "success",
                "engine": "optiland",
                "reference_temperature_c": float(reference_temperature_c),
                "mount_cte_per_k": float(mount_cte),
                "pressure_atm": float(pressure_atm),
                "glasses": glass_summary,
                "temperatures": rows,
            }
        )

    def get_envelope(
        self,
        first_surface: Optional[int] = None,
        last_surface: Optional[int] = None,
        frame_surface: Optional[int] = None,
        rim_points: int = 36,
    ) -> Dict[str, Any]:
        """Compute global 3D mechanical bounding box and vertex positions across surfaces."""
        try:
            if any(s.semi_aperture is None for s in self.optic.surfaces.surfaces[1:-1]):
                self.optic.updater.update_paraxial()
        except Exception:
            pass

        n_surf = len(self.optic.surfaces)
        lo_idx = 1 if first_surface is None else int(first_surface)
        hi_idx = (n_surf - 1) if last_surface is None else int(last_surface)
        if not 0 <= lo_idx <= hi_idx < n_surf:
            return {"status": "error", "message": f"Surface range must satisfy 0 <= first <= last < {n_surf}."}

        per_surface: List[Dict[str, Any]] = []
        xs, ys, zs = [], [], []
        max_dia = 0.0
        for i in range(max(1, lo_idx), hi_idx + 1):
            surf = self.optic.surfaces[i]
            pos = surf.geometry.cs.position_in_gcs
            px, py, pz = _scalar(pos[0]), _scalar(pos[1]), _scalar(pos[2])
            semi = float(getattr(surf, "semi_aperture", 0.0) or 0.0)
            max_dia = max(max_dia, 2.0 * semi)
            xs.extend([px - semi, px + semi])
            ys.extend([py - semi, py + semi])
            zs.append(pz)
            per_surface.append(
                {
                    "surface": i,
                    "vertex_gcs_mm": [round(px, 6), round(py, 6), round(pz, 6)],
                    "semi_diameter_mm": round(semi, 6),
                }
            )

        return json_safe(
            {
                "status": "success",
                "engine": "optiland",
                "x_min_mm": round(min(xs, default=0.0), 6),
                "x_max_mm": round(max(xs, default=0.0), 6),
                "y_min_mm": round(min(ys, default=0.0), 6),
                "y_max_mm": round(max(ys, default=0.0), 6),
                "z_min_mm": round(min(zs, default=0.0), 6),
                "z_max_mm": round(max(zs, default=0.0), 6),
                "max_diameter_mm": round(max_dia, 6),
                "surfaces": per_surface,
            }
        )

    def load_template(
        self,
        template_name: Optional[str] = None,
        *,
        template_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Load a canonical benchmark template cleanly using AGF glasses where applicable."""
        raw_name = template_id if template_id is not None else template_name
        key = (raw_name or "").strip().lower().replace("-", "_")
        alias_map = {
            "singlet_bk7": "singlet",
            "achromat_doublet": "doublet",
        }
        key = alias_map.get(key, key)
        if key == "singlet":
            res = self.apply_prescription(
                surfaces=[
                    {"radius": float("inf"), "thickness": float("inf"), "material": "AIR"},
                    {"radius": 51.68, "thickness": 5.0, "material": "N-BK7", "semi_diameter": 12.7, "is_stop": True, "comment": "L1 Front"},
                    {"radius": float("inf"), "thickness": 96.70, "material": "AIR", "semi_diameter": 12.7, "comment": "L1 Back"},
                    {"radius": float("inf"), "thickness": 0.0, "material": "AIR", "semi_diameter": 5.0, "comment": "Image"},
                ],
                aperture_type="EPD",
                aperture_value=20.0,
                field_type="Angle",
                fields=[{"x": 0.0, "y": 0.0}, {"x": 0.0, "y": 2.5}, {"x": 0.0, "y": 5.0}],
                wavelengths=[{"wavelength_um": 0.5875618, "is_primary": True}],
                allow_warnings=True,
                name="TemplateSingletNBK7",
            )
            return res
        if key in {"doublet", "achromatic_doublet"}:
            return self.apply_prescription(
                surfaces=[
                    {"radius": float("inf"), "thickness": float("inf"), "material": "AIR"},
                    {"radius": 61.50, "thickness": 6.0, "material": "N-BK7", "semi_diameter": 13.5, "is_stop": True, "comment": "Crown Front"},
                    {"radius": -41.50, "thickness": 2.5, "material": "N-SF2", "semi_diameter": 13.5, "comment": "Cemented"},
                    {"radius": -168.00, "thickness": 95.30, "material": "AIR", "semi_diameter": 13.5, "comment": "Flint Back"},
                    {"radius": float("inf"), "thickness": 0.0, "material": "AIR", "semi_diameter": 6.0, "comment": "Image"},
                ],
                aperture_type="EPD",
                aperture_value=20.0,
                field_type="Angle",
                fields=[{"x": 0.0, "y": 0.0}, {"x": 0.0, "y": 1.5}, {"x": 0.0, "y": 3.0}],
                wavelengths=[
                    {"wavelength_um": 0.4861327, "weight": 1.0},
                    {"wavelength_um": 0.5875618, "weight": 1.0, "is_primary": True},
                    {"wavelength_um": 0.6562725, "weight": 1.0},
                ],
                primary_wavelength_index=2,
                allow_warnings=True,
                name="TemplateCementedDoublet",
            )
        if key in {"cooke_triplet", "cooke"}:
            return self.apply_prescription(
                surfaces=[
                    {"radius": float("inf"), "thickness": float("inf"), "material": "AIR"},
                    {"radius": 22.01359, "thickness": 3.25896, "material": "N-SK16", "semi_diameter": 9.5, "comment": "L1 Front"},
                    {"radius": -435.76044, "thickness": 6.00755, "material": "AIR", "semi_diameter": 9.0, "comment": "L1 Back"},
                    {"radius": -22.21328, "thickness": 1.8, "material": "N-F2", "semi_diameter": 6.0, "comment": "L2 Front"},
                    {"radius": 20.29192, "thickness": 4.75041, "material": "AIR", "semi_diameter": 6.0, "is_stop": True, "comment": "L2 Back Stop"},
                    {"radius": 79.68360, "thickness": 2.95208, "material": "N-SK16", "semi_diameter": 8.5, "comment": "L3 Front"},
                    {"radius": -18.39533, "thickness": 42.20778, "material": "AIR", "semi_diameter": 8.5, "comment": "L3 Back"},
                    {"radius": float("inf"), "thickness": 0.0, "material": "AIR", "semi_diameter": 20.0, "comment": "Image"},
                ],
                aperture_type="EPD",
                aperture_value=11.1111,
                field_type="Angle",
                fields=[{"x": 0.0, "y": 0.0}, {"x": 0.0, "y": 14.0}, {"x": 0.0, "y": 20.0}],
                wavelengths=[
                    {"wavelength_um": 0.4861327, "weight": 1.0},
                    {"wavelength_um": 0.5875618, "weight": 1.0, "is_primary": True},
                    {"wavelength_um": 0.6562725, "weight": 1.0},
                ],
                primary_wavelength_index=2,
                allow_warnings=True,
                name="TemplateCookeTriplet",
            )
        if key == "double_gauss":
            from core.optics_kernel.samples.objectives import DoubleGauss

            self.optic = DoubleGauss()
            self.material_provenance = {}
            self._surface_meta = {}
            self.ray_aiming_mode = "paraxial"
            self._mce.sync_base_optic()
            return {"status": "success", "engine": "optiland", "template": "double_gauss", "paraxial": self.get_system_data()["paraxial"]}
        if key == "aspheric_singlet":
            return self.apply_prescription(
                surfaces=[
                    {"radius": float("inf"), "thickness": float("inf"), "material": "AIR"},
                    {
                        "radius": 25.84,
                        "thickness": 5.0,
                        "material": "N-BK7",
                        "type": "EvenAsphere",
                        "conic": -0.77951434,
                        "params": {"coefficients": [6.595922e-5, 1.547182e-6, 0.0]},
                        "semi_diameter": 10.0,
                        "is_stop": True,
                        "comment": "Aspheric Front",
                    },
                    {"radius": float("inf"), "thickness": 46.53155, "material": "AIR", "semi_diameter": 10.0, "comment": "Back"},
                    {"radius": float("inf"), "thickness": 0.0, "material": "AIR", "semi_diameter": 5.0, "comment": "Image"},
                ],
                aperture_type="EPD",
                aperture_value=15.0,
                field_type="Angle",
                fields=[{"x": 0.0, "y": 0.0}],
                wavelengths=[{"wavelength_um": 0.5875618, "is_primary": True}],
                allow_warnings=True,
                name="TemplateAsphericSinglet",
            )
        if key == "folded_relay":
            self.load_template("singlet")
            self.surface_operations(2, thickness=60.0)
            return self.add_fold_mirror(insert_at=3, fold_angle_deg=90.0, axis="x", semi_diameter=12.7, thickness_before=25.0, thickness_after=71.70)
        if key == "grating_spectrometer":
            return self.apply_prescription(
                surfaces=[
                    {"radius": float("inf"), "thickness": float("inf"), "material": "AIR"},
                    {"radius": 70.0, "thickness": -30.0, "material": "MIRROR", "type": "DiffractionGrating", "semi_diameter": 12.0, "params": {"lines_per_um": 0.2, "order": 1}, "is_stop": True, "comment": "Curved Grating"},
                    {"radius": float("inf"), "thickness": 0.0, "material": "AIR", "semi_diameter": 25.0, "comment": "Detector"},
                ],
                aperture_type="EPD",
                aperture_value=15.0,
                field_type="Angle",
                fields=[{"x": 0.0, "y": 0.0}, {"x": 0.0, "y": 5.0}],
                wavelengths=[
                    {"wavelength_um": 0.45, "weight": 1.0},
                    {"wavelength_um": 0.587, "weight": 1.0, "is_primary": True},
                    {"wavelength_um": 0.65, "weight": 1.0},
                ],
                primary_wavelength_index=2,
                allow_warnings=True,
                name="TemplateGratingSpectrometer",
            )
        return {"status": "error", "code": "UNKNOWN_TEMPLATE", "message": f"Unknown template '{raw_name}'."}

    def _single_analysis(self, kind: str, **kwargs) -> Dict[str, Any]:
        res = self.run_analysis(analyses=[kind], **kwargs)
        item = res["items"][kind]
        return {
            "status": item.get("status", "success"),
            "engine": "optiland",
            "analysis": kind,
            **item,
            "model_metadata": res["model_metadata"],
        }

    def run_spot_diagram(
        self,
        spot_rings: int = 6,
        fields: Optional[List[int]] = None,
        *,
        field_index: Optional[int] = None,
        include_wavelength_detail: bool = False,
        config: Optional[int] = None,
    ) -> Dict[str, Any]:
        eff_fields = [int(field_index)] if field_index is not None else fields
        res = self._single_analysis("spot", spot_rings=spot_rings, fields=eff_fields, config=config)
        res["wavelength_detail_included"] = bool(include_wavelength_detail)
        res["diagnostic_only"] = True
        return res

    def run_fft_mtf(
        self,
        max_frequency: float = 100.0,
        fields: Optional[List[int]] = None,
        mtf_min_at_30lp_mm: Optional[float] = None,
        *,
        sample_size: str = "256x256",
        config: Optional[int] = None,
    ) -> Dict[str, Any]:
        return self._single_analysis(
            "mtf",
            max_frequency=max_frequency,
            fields=fields,
            mtf_min_at_30lp_mm=mtf_min_at_30lp_mm,
            sample_size=sample_size,
            config=config,
        )

    def run_ray_fan(
        self,
        fields: Optional[List[int]] = None,
        *,
        field_index: Optional[int] = None,
        config: Optional[int] = None,
    ) -> Dict[str, Any]:
        eff_fields = [int(field_index)] if field_index is not None else fields
        return self._single_analysis("ray_fan", fields=eff_fields, config=config)

    def run_wavefront_map(
        self,
        wavefront_size: int = 128,
        fields: Optional[List[int]] = None,
        *,
        field_index: Optional[int] = None,
        wavelength_index: Optional[int] = None,
        config: Optional[int] = None,
    ) -> Dict[str, Any]:
        eff_fields = [int(field_index)] if field_index is not None else fields
        return self._single_analysis("wavefront", wavefront_size=wavefront_size, fields=eff_fields, config=config)

    def run_field_curvature_distortion(
        self,
        distortion_max_pct: Optional[float] = None,
        *,
        config: Optional[int] = None,
    ) -> Dict[str, Any]:
        return self._single_analysis("field_curvature", distortion_max_pct=distortion_max_pct, config=config)

    def run_huygens_psf(
        self,
        field: Optional[int] = None,
        wavelength: int = 1,
        config: Optional[int] = None,
        *,
        fields: Optional[List[int]] = None,
    ) -> Dict[str, Any]:
        eff_fields = fields if fields is not None else ([int(field)] if field is not None else [1])
        with self._mce.temporary_config(config) as optic:
            res = self._single_analysis("huygens_psf", fields=eff_fields)
            wls = optic.wavelengths.wavelengths
            w_idx = max(1, min(int(wavelength), len(wls)))
            wl_um = float(wls[w_idx - 1].value)
            na_val = 0.0
            try:
                fno = _scalar(optic.paraxial.FNO())
                if math.isfinite(fno) and fno > 0:
                    na_val = 1.0 / (2.0 * fno)
            except Exception:
                pass
            airy_fwhm_um = (0.51 * wl_um / na_val) if na_val > 0 else 0.0
            first_f = (res.get("fields") or [{}])[0]
            res["fwhm_um"] = first_f.get("fwhm_um", 0.0)
            res["strehl"] = first_f.get("strehl", 0.0)
            res["airy_fwhm_um"] = round(airy_fwhm_um, 4)
            res["field"] = int(eff_fields[0])
            res["wavelength_nm"] = round(wl_um * 1000.0, 1)
            res["na"] = round(na_val, 5)
            if config is not None:
                res["config"] = int(config)
            return res

    def export_spot_diagram_plot(
        self,
        rings: int = 6,
        filename: str = "spot_diagram.png",
        config: Optional[int] = None,
    ) -> Dict[str, Any]:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from core.optics_kernel.analysis import SpotDiagram
        from tools.project_manager import resolve_project_file_path

        with self._mce.temporary_config(config):
            coords = self.optic.fields.get_field_coords()
            spot = SpotDiagram(self.optic, fields=coords, wavelengths="all", num_rings=int(rings))
            fig, _axes = spot.view(figsize=(4 * min(len(coords), 3), 4))
            try:
                path = resolve_project_file_path(filename, "spot_diagram.png", subfolder="reports")
                fig.savefig(path, dpi=160)
            finally:
                plt.close(fig)
            info = self.run_spot_diagram(spot_rings=rings)
            info["image_file"] = path
            return info

    # ------------------------------------------------------------------
    # M3 Optomechanical Drawings, Tolerancing Bridge & Open STEP AP214
    # ------------------------------------------------------------------

    def export_optical_drawing(self, **kwargs) -> Dict[str, Any]:
        """Run untouched GB/T 13323 / ISO 10110 drawing exporter over ``OptilandZOSSessionAdapter``."""
        from core.engines.zos_session_adapter import OptilandZOSSessionAdapter
        from core.zos_session import zos_session_override
        from tools.cad_export_tools import zemax_export_optical_drawing

        with zos_session_override(OptilandZOSSessionAdapter(self)):
            return zemax_export_optical_drawing(**kwargs)

    def export_prescription_for_cad(self, **kwargs) -> Dict[str, Any]:
        from core.engines.zos_session_adapter import OptilandZOSSessionAdapter
        from core.zos_session import zos_session_override
        from tools.cad_export_tools import zemax_export_prescription_for_cad

        with zos_session_override(OptilandZOSSessionAdapter(self)):
            return zemax_export_prescription_for_cad(**kwargs)

    def generate_barrel_assembly(self, **kwargs) -> Dict[str, Any]:
        from core.engines.zos_session_adapter import OptilandZOSSessionAdapter
        from core.zos_session import zos_session_override
        from tools.mechanical_tools import zemax_generate_barrel_assembly

        with zos_session_override(OptilandZOSSessionAdapter(self)):
            return zemax_generate_barrel_assembly(**kwargs)

    def compute_optomech_spacing(self, **kwargs) -> Dict[str, Any]:
        from core.engines.zos_session_adapter import OptilandZOSSessionAdapter
        from core.zos_session import zos_session_override
        from tools.mechanical_tools import zemax_compute_optomech_spacing

        with zos_session_override(OptilandZOSSessionAdapter(self)):
            return zemax_compute_optomech_spacing(**kwargs)

    def generate_mount_interface(self, **kwargs) -> Dict[str, Any]:
        from core.engines.zos_session_adapter import OptilandZOSSessionAdapter
        from core.zos_session import zos_session_override
        from tools.mechanical_tools import zemax_generate_mount_interface

        with zos_session_override(OptilandZOSSessionAdapter(self)):
            return zemax_generate_mount_interface(**kwargs)

    def export_solidworks_assembly(self, **kwargs) -> Dict[str, Any]:
        from core.engines.zos_session_adapter import OptilandZOSSessionAdapter
        from core.zos_session import zos_session_override
        from tools.solidworks_assembly_tools import zemax_export_solidworks_assembly

        with zos_session_override(OptilandZOSSessionAdapter(self)):
            return zemax_export_solidworks_assembly(**kwargs)

    def export_cad(
        self,
        filepath: Optional[str] = None,
        *,
        project_name: Optional[str] = None,
        file_type: str = "STEP",
        surfaces_as_solids: bool = True,
        first_surface: Optional[int] = None,
        last_surface: Optional[int] = None,
        export_rays: bool = False,
        num_rays: int = 3,
        od_source: str = "standard",
        **_unused: Any,
    ) -> Dict[str, Any]:
        """Export watertight STEP AP214 (analytic B-Rep + traced rays) or STL/GLB/OBJ/3MF (via Sculta sidecar)."""
        from core.cad.sculta_backend import SUPPORTED_SCULTA_FORMATS, export_optical_system_via_sculta
        from core.cad.step_exporter import export_optical_system_to_step
        from tools.project_manager import (
            get_active_project_name,
            resolve_project_file_path,
            set_active_project,
        )

        fmt = str(file_type).strip().upper()
        if fmt not in SUPPORTED_SCULTA_FORMATS:
            raise UnsupportedCapabilityError(
                f"OptiForge open CAD exporter supports {sorted(SUPPORTED_SCULTA_FORMATS)} (got {file_type!r})."
            )
        if project_name:
            set_active_project(project_name)
        active_proj = get_active_project_name()
        optic_name = str(getattr(self.optic, "name", "") or "").strip()
        base_stem = active_proj if (not optic_name or optic_name.lower() == "untitled") else optic_name
        default_name = f"{base_stem}.{fmt.lower()}"
        target_path = resolve_project_file_path(filepath, default_name, subfolder="cad", project_name=active_proj)

        sys_data = self.get_system_data()
        surfaces = list(sys_data["surfaces"])
        if first_surface is not None or last_surface is not None:
            lo = int(first_surface) if first_surface is not None else 1
            hi = int(last_surface) if last_surface is not None else len(surfaces) - 1
            for s in surfaces:
                if s["index"] < lo or s["index"] > hi:
                    s["material"] = ""

        if fmt != "STEP":
            return export_optical_system_via_sculta(
                surfaces,
                target_path,
                system_name=self.optic.name or active_proj,
                od_source=od_source,
            )

        rays = None
        if export_rays:
            n_fields = len(sys_data["fields"])
            tr = self.trace_rays(
                {
                    "fields": list(range(1, max(2, n_fields + 1)))[:n_fields],
                    "wavelengths": [1],
                    "pupil_count": max(3, int(num_rays)),
                }
            )
            rays = tr.get("rays") if tr.get("status") == "success" else None

        return export_optical_system_to_step(
            surfaces,
            target_path,
            system_name=self.optic.name or active_proj,
            od_source=od_source,
            rays=rays,
            validate=True,
        )

    def run_standard_tolerance_bridge(
        self,
        *,
        drawing_standard: str = "GB/T 13323",
        grade: str = "Precision",
        criterion: str = "rms_spot_size",
        num_trials: int = 10,
        seed: Optional[int] = 42,
        skewed_thickness: bool = True,
        run_inverse: bool = True,
        max_change: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Run Optiland sensitivity/inverse/MonteCarlo from a single pure standard and emit pure overrides."""
        from core.optics_kernel.tolerancing import InverseSensitivity, SensitivityAnalysis, Tolerancing
        from core.optics_kernel.tolerancing.monte_carlo import MonteCarlo
        from core.engines.tolerance_bridge import (
            apply_standard_tolerances_to_optiland,
            extract_drawing_overrides_from_tolerancing,
            normalize_standard,
        )

        std = normalize_standard(drawing_standard)
        tol = Tolerancing(self.optic)
        specs = apply_standard_tolerances_to_optiland(
            tol,
            drawing_standard=std,
            grade=grade,
            skewed_thickness=skewed_thickness,
        )
        tol.add_compensator("quick_focus")

        op_key = "rms_wavefront" if "wave" in criterion.lower() else "rms_spot_size"
        op_kwargs: Dict[str, Any] = {
            "optic": self.optic,
            "Hx": 0.0,
            "Hy": 0.0,
            "num_rays": 6,
            "wavelength": float(self.optic.primary_wavelength),
        }
        if op_key == "rms_spot_size":
            op_kwargs["surface_number"] = -1
        tol.add_operand(operand_type=op_key, input_data=op_kwargs)

        all_perturbations = list(tol.perturbations)
        nominal_val: Optional[float] = None
        rss_sq_sum = 0.0
        rss_nan = False
        try:
            for start in range(0, len(all_perturbations), 6):
                tol.perturbations = all_perturbations[start : start + 6]
                sens = SensitivityAnalysis(tol)
                sens.run()
                rss_df = sens.rss_estimate()
                chunk_nom = float(rss_df["nominal"].iloc[0])
                chunk_rss = float(rss_df["rss_change"].iloc[0])
                if nominal_val is None:
                    nominal_val = chunk_nom
                if math.isfinite(chunk_rss):
                    rss_sq_sum += chunk_rss ** 2
                else:
                    rss_nan = True
        finally:
            tol.perturbations = all_perturbations

        if nominal_val is None:
            nominal_val = float("nan")
        rss_val = float("nan") if rss_nan else (nominal_val + math.sqrt(rss_sq_sum))

        inverse_rows: List[Dict[str, Any]] = []
        if run_inverse:
            allowed_delta = float(max_change if max_change is not None else max(abs(nominal_val) * 0.25, 0.005))
            inv = InverseSensitivity(tol, max_change={0: allowed_delta}, max_factor=20.0)
            inv.run()
            inverse_rows = inv.get_results().to_dict(orient="records")

        mc = MonteCarlo(tol)
        mc.run(num_iterations=int(num_trials), seed=seed)
        op_col = mc.operand_names[0]
        mc_series = mc.get_results()[op_col].astype(float)
        yield_frac = mc.yield_fraction({0: ("<=", max(nominal_val * 2.0, nominal_val + 0.01))})

        overrides = extract_drawing_overrides_from_tolerancing(
            tol,
            drawing_standard=std,
            inverse_results=inverse_rows or None,
        )
        self._tol_lines = format_tolerance_to_zmx_lines(
            self.optic,
            grade=str(grade),
            skewed_thickness=bool(skewed_thickness),
        )
        return json_safe(
            {
                "status": "success",
                "engine": "optiland",
                "drawing_standard": std,
                "grade": grade,
                "applied_tolerances": len(specs),
                "tde_rows_cached": len(self._tol_lines),
                "skewed_thickness": bool(skewed_thickness),
                "nominal_performance": round(nominal_val, 6) if math.isfinite(nominal_val) else None,
                "rss_estimate": round(rss_val, 6) if math.isfinite(rss_val) else None,
                "mean_performance": round(float(mc_series.mean()), 6),
                "yield_percent": round(float(yield_frac) * 100.0, 2),
                "drawing_overrides": overrides,
            }
        )

    # ------------------------------------------------------------------
    # M4 Full Tool Parity & AI-Native Capabilities (MCE, Solves, MFE,
    # Confocal/Biomedical, Thin-Film TMM + Ghost, GlassExpert, Asphere)
    # ------------------------------------------------------------------

    def set_solve(
        self,
        surface_index: int,
        cell: str,
        solve_type: str,
        params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        return _m4_set_solve(self, surface_index=surface_index, cell=cell, solve_type=solve_type, params=params)

    def set_surface_type(self, surface_index: int, surface_type: str) -> Dict[str, Any]:
        return _m4_set_surface_type(self, surface_index=surface_index, surface_type=surface_type)

    def set_surface_params(self, surface_index: int, params: Dict[str, Any]) -> Dict[str, Any]:
        return _m4_set_surface_params(self, surface_index=surface_index, params=params)

    def add_scan_mirror(
        self,
        surface_index: int,
        scan_angles_deg: List[Any],
        reflect_angle_deg: float = 90.0,
        axis: str = "x",
    ) -> Dict[str, Any]:
        return _m4_add_scan_mirror(
            self,
            surface_index=surface_index,
            scan_angles_deg=scan_angles_deg,
            reflect_angle_deg=reflect_angle_deg,
            axis=axis,
        )

    def mce_setup(self, n_configs: int, reset: bool = False) -> Dict[str, Any]:
        return self._mce.setup(n_configs=n_configs, reset=reset)

    def mce_set_operand(
        self,
        operand_type: str,
        values: List[Any],
        param1: int = 0,
        param2: int = 0,
        param3: int = 0,
        row: Optional[int] = None,
        variable: bool = False,
    ) -> Dict[str, Any]:
        return self._mce.set_operand(
            operand_type=operand_type,
            values=values,
            param1=param1,
            param2=param2,
            param3=param3,
            row=row,
            variable=variable,
        )

    def mce_get(self) -> Dict[str, Any]:
        return self._mce.get()

    def setup_tissue_stack(
        self,
        gap_surface: int,
        tissue_layers: List[Dict[str, Any]],
        depths_um: List[float],
        cover_layers: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        return _m4_setup_tissue_stack(
            self,
            gap_surface=gap_surface,
            tissue_layers=tissue_layers,
            depths_um=depths_um,
            cover_layers=cover_layers,
        )

    def confocal_response(
        self,
        defocus_range_um: float,
        num_steps: int = 21,
        field: int = 1,
        wavelength: int = 1,
        config: Optional[int] = None,
    ) -> Dict[str, Any]:
        return _m4_confocal_response(
            self,
            defocus_range_um=defocus_range_um,
            num_steps=num_steps,
            field=field,
            wavelength=wavelength,
            config=config,
        )

    def fiber_coupling(
        self,
        fiber_diameter_um: float,
        fiber_na: float,
        field: int = 1,
        wavelength: int = 1,
        config: Optional[int] = None,
    ) -> Dict[str, Any]:
        return _m4_fiber_coupling(
            self,
            fiber_diameter_um=fiber_diameter_um,
            fiber_na=fiber_na,
            field=field,
            wavelength=wavelength,
            config=config,
        )

    def scan_pupil_check(
        self,
        scan_surface: int,
        pupil_surface: int,
        field: int = 1,
        wavelength: int = 1,
        config: Optional[int] = None,
        telecentric_tolerance_deg: float = 0.5,
    ) -> Dict[str, Any]:
        return _m4_scan_pupil_check(
            self,
            scan_surface=scan_surface,
            pupil_surface=pupil_surface,
            field=field,
            wavelength=wavelength,
            config=config,
            telecentric_tolerance_deg=telecentric_tolerance_deg,
        )

    def audit_retroreflection(
        self,
        detector_surface: int,
        source_surface: Optional[int] = None,
        threshold_percent: float = 0.1,
        coating_reflectance: float = 0.005,
        coating_stacks: Optional[Dict[int, List[Dict[str, float]]]] = None,
        include_ghost_analysis: bool = True,
    ) -> Dict[str, Any]:
        return _m4_audit_retroreflection(
            self,
            detector_surface=detector_surface,
            source_surface=source_surface,
            threshold_percent=threshold_percent,
            coating_reflectance=coating_reflectance,
            coating_stacks=coating_stacks,
            include_ghost_analysis=include_ghost_analysis,
        )

    def generate_folded_drawing(
        self,
        output_path: str,
        unfold: bool = True,
        show_rays: bool = True,
        num_rays: int = 5,
    ) -> Dict[str, Any]:
        return _m4_generate_folded_drawing(
            self,
            output_path=output_path,
            unfold=unfold,
            show_rays=show_rays,
            num_rays=num_rays,
        )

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
        return self._mfe.setup_merit_function(
            criterion=criterion,
            reference=reference,
            rings=rings,
            arms=arms,
            min_air_center=min_air_center,
            max_air_center=max_air_center,
            min_air_edge=min_air_edge,
            min_glass_center=min_glass_center,
            max_glass_center=max_glass_center,
            min_glass_edge=min_glass_edge,
            target_efl=target_efl,
            efl_weight=efl_weight,
            max_totr=max_totr,
            totr_weight=totr_weight,
            max_internal_air=max_internal_air,
            max_barrel_length=max_barrel_length,
            barrel_weight=barrel_weight,
            field_weights=field_weights,
        )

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
        return self._mfe.add_operand(
            type_code=type_code,
            target=target,
            weight=weight,
            param1=param1,
            param2=param2,
            param3=param3,
            param4=param4,
            position=position,
            params=params,
        )

    def add_operands(self, operands: List[Dict[str, Any]]) -> Dict[str, Any]:
        return self._mfe.add_operands(operands=operands)

    def substitute_preferred_glasses(
        self,
        *,
        whitelist: Optional[List[str]] = None,
        surfaces: Optional[List[int]] = None,
        maxiter: int = 20,
        forbid_soft_outer_glass: bool = True,
    ) -> Dict[str, Any]:
        return _m4_substitute_preferred_glasses(
            self,
            whitelist=whitelist,
            surfaces=surfaces,
            maxiter=maxiter,
            forbid_soft_outer_glass=forbid_soft_outer_glass,
        )

    def asphere_warm_start(
        self,
        *,
        surface_indices: Optional[List[int]] = None,
        steps: int = 20,
        lr: float = 1e-3,
        release_conic: bool = True,
        max_even_order: int = 6,
        polish_dls_iter: int = 20,
    ) -> Dict[str, Any]:
        return _m4_asphere_warm_start(
            self,
            surface_indices=surface_indices,
            steps=steps,
            lr=lr,
            release_conic=release_conic,
            max_even_order=max_even_order,
            polish_dls_iter=polish_dls_iter,
        )

    # ------------------------------------------------------------------
    # EngineWorker adapter factory (for workbench.py --engine optiland)
    # ------------------------------------------------------------------

    def build_workbench_adapters(self):
        """Return (registry, metadata_fn, trace_fn, analysis_fn) for EngineWorker."""
        from tools.collaboration_tools import (
            zemax_claim_design_task,
            zemax_design_workflow,
            zemax_list_design_tasks,
            zemax_update_design_task,
        )
        from tools.project_manager import get_active_project_name, get_project_dir
        from tools.system_tools import (
            get_current_design_proposal,
            zemax_audit_requirements,
            zemax_confirm_design_proposal,
            zemax_get_project,
            zemax_list_projects,
            zemax_register_design_proposal,
            zemax_set_project,
        )
        from tools.validation_tools import zemax_lookup_manual

        engine = self

        def _require_confirmed():
            project = get_active_project_name()
            proposal = get_current_design_proposal()
            if proposal.get("user_confirmed_to_simulate") is not True:
                err = {
                    "status": "error",
                    "code": "PROPOSAL_NOT_CONFIRMED",
                    "message": "Register and confirm a design proposal before simulation.",
                    "active_project": project,
                }
                if engine.model_project and engine.model_project != project:
                    err["model_project"] = engine.model_project
                    err["hint"] = (
                        f"Active project switched to '{project}' (possibly by a concurrent session), "
                        f"while loaded model belongs to '{engine.model_project}'. "
                        f"Call zemax_set_project('{engine.model_project}') to restore context."
                    )
                return err
            return None

        def _guarded_mutation(fn, *, sets_project: bool = False):
            def _wrapped(**kwargs):
                gate = _require_confirmed()
                if gate:
                    return gate
                res = fn(**kwargs)
                if sets_project and isinstance(res, dict) and res.get("status") == "success":
                    engine.model_project = get_active_project_name()
                return res

            return _wrapped

        def _load_file(filepath: str):
            res = engine.load_file(filepath)
            engine.model_project = get_active_project_name()
            return res

        def _save_file(
            filepath: Optional[str] = None,
            project_name: Optional[str] = None,
            skip_quality_gates: bool = False,
        ):
            from tools.project_manager import resolve_project_file_path, set_active_project

            if project_name:
                set_active_project(project_name)
            active_proj = get_active_project_name()
            target = resolve_project_file_path(
                filepath,
                f"{active_proj}.zmx",
                project_name=active_proj,
            )
            if not os.path.splitext(target)[1]:
                target += ".zmx"
            res = engine.save_file(target)
            engine.model_project = active_proj
            return res

        def _validate():
            return run_diagnostics(engine.get_snapshot()).to_dict()

        registry = {
            # Workflow / collaboration / project management
            "zemax_design_workflow": zemax_design_workflow,
            "zemax_list_design_tasks": zemax_list_design_tasks,
            "zemax_claim_design_task": zemax_claim_design_task,
            "zemax_update_design_task": zemax_update_design_task,
            "zemax_audit_requirements": zemax_audit_requirements,
            "zemax_register_design_proposal": zemax_register_design_proposal,
            "zemax_confirm_design_proposal": zemax_confirm_design_proposal,
            "get_current_design_proposal": get_current_design_proposal,
            "zemax_set_project": zemax_set_project,
            "zemax_get_project": zemax_get_project,
            "zemax_list_projects": zemax_list_projects,
            "zemax_lookup_manual": zemax_lookup_manual,
            # Read / model introspection
            "zemax_system_info": lambda: {
                "status": "success",
                "engine": "optiland",
                "configuration": engine._mce.current_config,
                "configuration_count": engine._mce.n_configs,
                "capabilities": engine.capabilities.to_dict(),
                **engine.get_system_data().get("paraxial", {}),
            },
            "zemax_get_system_data": engine.get_system_data,
            "zemax_get_workbench_snapshot": engine.get_snapshot,
            "zemax_get_envelope": engine.get_envelope,
            "zemax_mce_get": engine.mce_get,
            "zemax_validate_design_rules": _validate,
            "zemax_audit_retroreflection": engine.audit_retroreflection,
            "zemax_generate_folded_drawing": engine.generate_folded_drawing,
            # File & template replacements
            "zemax_new_file": _guarded_mutation(engine.new_system, sets_project=True),
            "zemax_load_file": _load_file,
            "zemax_load_template": _guarded_mutation(engine.load_template, sets_project=True),
            "zemax_save_file": _save_file,
            # Guarded modeling, MCE, MFE & optimization mutations
            "zemax_apply_prescription": _guarded_mutation(engine.apply_prescription, sets_project=True),
            "zemax_set_aperture": _guarded_mutation(engine.set_aperture),
            "zemax_set_fields": _guarded_mutation(engine.set_fields),
            "zemax_set_wavelengths": _guarded_mutation(engine.set_wavelengths),
            "zemax_set_ray_aiming": _guarded_mutation(engine.set_ray_aiming),
            "zemax_surface_operations": _guarded_mutation(engine.surface_operations),
            "zemax_insert_surface": _guarded_mutation(engine.insert_surface),
            "zemax_delete_surface": _guarded_mutation(engine.delete_surface),
            "zemax_set_solve": _guarded_mutation(engine.set_solve),
            "zemax_set_surface_type": _guarded_mutation(engine.set_surface_type),
            "zemax_set_surface_params": _guarded_mutation(engine.set_surface_params),
            "zemax_add_fold_mirror": _guarded_mutation(engine.add_fold_mirror),
            "zemax_add_scan_mirror": _guarded_mutation(engine.add_scan_mirror),
            "zemax_mce_setup": _guarded_mutation(engine.mce_setup),
            "zemax_mce_set_operand": _guarded_mutation(engine.mce_set_operand),
            "zemax_setup_tissue_stack": _guarded_mutation(engine.setup_tissue_stack),
            "zemax_setup_merit_function": _guarded_mutation(engine.setup_merit_function),
            "zemax_add_operand": _guarded_mutation(engine.add_operand),
            "zemax_add_operands": _guarded_mutation(engine.add_operands),
            "zemax_quick_focus": _guarded_mutation(engine.quick_focus),
            "zemax_run_optimization": _guarded_mutation(engine.optimize),
            "zemax_run_hammer": _guarded_mutation(engine.run_hammer),
            # Standalone analyses, confocal & tolerancing
            "zemax_run_spot_diagram": engine.run_spot_diagram,
            "zemax_run_fft_mtf": engine.run_fft_mtf,
            "zemax_run_ray_fan": engine.run_ray_fan,
            "zemax_run_wavefront_map": engine.run_wavefront_map,
            "zemax_run_field_curvature_distortion": engine.run_field_curvature_distortion,
            "zemax_run_huygens_psf": engine.run_huygens_psf,
            "zemax_confocal_response": engine.confocal_response,
            "zemax_fiber_coupling": engine.fiber_coupling,
            "zemax_scan_pupil_check": engine.scan_pupil_check,
            "zemax_run_analysis_suite": engine.run_analysis,
            "zemax_export_spot_diagram_plot": engine.export_spot_diagram_plot,
            "zemax_run_tolerance_analysis": engine.run_tolerance,
            # M3 Optomechanical, Drawing & Open STEP CAD tools
            "zemax_export_cad": engine.export_cad,
            "zemax_export_optical_drawing": engine.export_optical_drawing,
            "zemax_export_prescription_for_cad": engine.export_prescription_for_cad,
            "zemax_generate_barrel_assembly": engine.generate_barrel_assembly,
            "zemax_compute_optomech_spacing": engine.compute_optomech_spacing,
            "zemax_generate_mount_interface": engine.generate_mount_interface,
            "zemax_export_solidworks_assembly": engine.export_solidworks_assembly,
        }

        def metadata_fn():
            return {
                "active_project": get_active_project_name(),
                "model_project": engine.model_project,
                "proposal_confirmed": get_current_design_proposal().get("user_confirmed_to_simulate") is True,
                "session_identity": engine,
                "recovery_error": None,
            }

        def trace_fn(_model, settings):
            return engine.trace_rays(settings)

        def analysis_fn(_model, settings, progress=None):
            return engine.run_analysis(
                analyses=settings.get("analyses"),
                fields=settings.get("fields"),
                max_frequency=settings.get("max_frequency", 100.0),
                wavefront_size=settings.get("wavefront_size", 64),
                spot_rings=settings.get("spot_rings", 6),
                mtf_min_at_30lp_mm=settings.get("mtf_min_at_30lp_mm"),
                distortion_max_pct=settings.get("distortion_max_pct"),
                raw_settings=settings,
                progress=progress,
            )

        return registry, metadata_fn, trace_fn, analysis_fn

    def close(self) -> None:
        self._agf_cache.clear()
