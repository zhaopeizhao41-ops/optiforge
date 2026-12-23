"""Extended Zemax AGF parsing (ED / TD / IT) and Optiland thermal/transmission support.

This module stays pure-Python at import time so its AGF parser, Edlen air
index, Schott dn/dT dispersion model, and internal-transmission helpers run in
any OptiForge environment. When the embedded optical kernel is
available, ``get_optiforge_agf_material_class()`` lazily creates and caches an
``AGFMaterial`` subclass (auto-registered in ``BaseMaterial._registry``) that
feeds ``optic_at_temperature()`` with authoritative AGF ``ED`` CTE and ``TD``
Schott dn/dT coefficients as well as ``IT`` extinction coefficients.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import os
from typing import Any, Callable, Optional, Sequence, Tuple

import numpy as np

AIR_REF_TEMP_C = 15.0
AIR_THERMAL_COEFF = 0.0034785

_OPTIFORGE_AGF_CLS = None


@dataclass
class ExtendedAGFGlass:
    """Extended AGF glass record including ED thermal expansion, TD dn/dT, and IT tables."""

    name: str
    formula: int
    coefficients: list[float] = field(default_factory=list)
    nd: Optional[float] = None
    vd: Optional[float] = None
    wavelength_range: Optional[Tuple[float, float]] = None
    catalog: Optional[str] = None
    comment: str = field(default="", repr=False)
    tce_low_ppm: Optional[float] = None
    tce_high_ppm: Optional[float] = None
    density_g_cm3: Optional[float] = None
    thermal_coeffs: Optional[Tuple[float, float, float, float, float, float]] = None
    ref_temp_c: float = 20.0
    transmission_points: list[Tuple[float, float, float]] = field(default_factory=list)

    @property
    def thermal_expansion_per_k(self) -> Optional[float]:
        """Linear CTE (-30..70 C) in 1/K, or None if unavailable."""
        if self.tce_low_ppm is None:
            return None
        return float(self.tce_low_ppm) * 1e-6

    @property
    def has_thermal_dispersion(self) -> bool:
        return bool(self.thermal_coeffs and any(abs(c) > 0.0 for c in self.thermal_coeffs))


def _read_agf_text(path: str) -> str:
    with open(path, "rb") as fh:
        raw = fh.read()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _parse_optional_floats(tokens: Sequence[str]) -> list[Optional[float]]:
    out: list[Optional[float]] = []
    for tok in tokens:
        cleaned = tok.strip()
        if not cleaned or cleaned in {"_", "-", "NA", "N/A"}:
            out.append(None)
            continue
        try:
            val = float(cleaned)
            out.append(val if math.isfinite(val) else None)
        except ValueError:
            out.append(None)
    return out


def _parse_floats(tokens: Sequence[str]) -> list[float]:
    return [v if v is not None else 0.0 for v in _parse_optional_floats(tokens)]


def read_agf_extended(path: str) -> dict[str, ExtendedAGFGlass]:
    """Read an AGF catalog including ``NM``, ``CD``, ``ED``, ``TD``, ``LD``, ``GC``, and ``IT``."""
    catalog = os.path.splitext(os.path.basename(path))[0]
    glasses: dict[str, ExtendedAGFGlass] = {}
    current: Optional[ExtendedAGFGlass] = None

    for line in _read_agf_text(path).splitlines():
        tokens = line.split()
        if not tokens:
            continue
        key = tokens[0].upper()
        if key == "NM" and len(tokens) >= 3:
            vals = _parse_optional_floats(tokens[2:6])
            formula_val = int(vals[0]) if vals[0] is not None else 1
            current = ExtendedAGFGlass(
                name=tokens[1],
                formula=formula_val,
                coefficients=[],
                nd=vals[2] if len(vals) > 2 else None,
                vd=vals[3] if len(vals) > 3 else None,
                catalog=catalog,
            )
            glasses[current.name] = current
        elif current is None:
            continue
        elif key == "CD":
            current.coefficients = _parse_floats(tokens[1:])
        elif key == "LD" and len(tokens) >= 3:
            low_high = _parse_optional_floats(tokens[1:3])
            if low_high[0] is not None and low_high[1] is not None:
                current.wavelength_range = (low_high[0], low_high[1])
        elif key == "GC":
            current.comment = line.strip()[2:].strip()
        elif key == "ED":
            ed_vals = _parse_optional_floats(tokens[1:4])
            if len(ed_vals) >= 1 and ed_vals[0] is not None:
                current.tce_low_ppm = ed_vals[0]
            if len(ed_vals) >= 2 and ed_vals[1] is not None:
                current.tce_high_ppm = ed_vals[1]
            if len(ed_vals) >= 3 and ed_vals[2] is not None:
                current.density_g_cm3 = ed_vals[2]
        elif key == "TD" and len(tokens) >= 7:
            td_vals = _parse_floats(tokens[1:8])
            current.thermal_coeffs = tuple(float(v) for v in td_vals[:6])  # type: ignore[assignment]
            if len(tokens) >= 8:
                ref_opt = _parse_optional_floats([tokens[7]])[0]
                if ref_opt is not None:
                    current.ref_temp_c = float(ref_opt)
        elif key == "IT" and len(tokens) >= 4:
            it_vals = _parse_optional_floats(tokens[1:4])
            if all(v is not None for v in it_vals) and it_vals[0] > 0 and it_vals[2] > 0:  # type: ignore[operator]
                current.transmission_points.append(
                    (float(it_vals[0]), float(it_vals[1]), float(it_vals[2]))  # type: ignore[arg-type]
                )

    for g in glasses.values():
        if g.transmission_points:
            g.transmission_points.sort(key=lambda pt: pt[0])
    return glasses


def edlen_air_index(wavelength_um: Any, temp_c: float, pressure_atm: float = 1.0) -> Any:
    """Variant of Edlen's air dispersion formula matching Optiland ``MaterialFile._nair``."""
    w2 = wavelength_um ** 2
    n_ref_minus_1 = (
        6432.8 + (2949810.0 * w2) / (146.0 * w2 - 1.0) + (25540.0 * w2) / (41.0 * w2 - 1.0)
    ) * 1e-8
    return 1.0 + (n_ref_minus_1 * float(pressure_atm)) / (
        1.0 + (float(temp_c) - AIR_REF_TEMP_C) * AIR_THERMAL_COEFF
    )


def schott_thermal_relative_index(
    base_n_fn: Callable[[Any], Any],
    wavelength_um: Any,
    temp_c: float,
    pressure_atm: float,
    thermal_coeffs: Sequence[float],
    ref_temp_c: float = 20.0,
) -> Any:
    """Apply Schott dn/dT dispersion and air-index correction to base relative refractive index."""
    n_air_ref = edlen_air_index(wavelength_um, ref_temp_c, 1.0)
    n_air_sys = edlen_air_index(wavelength_um, temp_c, pressure_atm)
    waverel = wavelength_um * n_air_sys / n_air_ref
    n_abs_ref = base_n_fn(waverel) * n_air_ref

    d0, d1, d2, e0, e1, ltk = (float(c) for c in thermal_coeffs[:6])
    delta_t = float(temp_c) - float(ref_temp_c)
    term1 = d0 + d1 * delta_t + d2 * (delta_t ** 2)
    term2 = (e0 + e1 * delta_t) / (wavelength_um ** 2 - ltk ** 2)
    dn_abs = ((n_abs_ref ** 2 - 1.0) / (2.0 * n_abs_ref)) * (term1 + term2) * delta_t
    n_abs_corr = n_abs_ref + dn_abs
    return n_abs_corr / n_air_sys


def extinction_k_from_it(
    wavelength_um: Any,
    transmission_points: Sequence[Tuple[float, float, float]],
) -> Any:
    """Compute dimensionless extinction coefficient ``k`` by interpolating AGF ``IT`` records."""
    if not transmission_points:
        return np.zeros_like(wavelength_um, dtype=float) if np.ndim(wavelength_um) > 0 else 0.0

    wls: list[float] = []
    ks: list[float] = []
    for wl_um, trans, thick_mm in sorted(transmission_points, key=lambda pt: pt[0]):
        if wl_um <= 0.0 or thick_mm <= 0.0:
            continue
        t_clamped = min(max(float(trans), 1e-12), 1.0)
        k_val = -float(wl_um) / (4.0 * math.pi * float(thick_mm) * 1000.0) * math.log(t_clamped)
        wls.append(float(wl_um))
        ks.append(max(0.0, k_val))

    if not wls:
        return np.zeros_like(wavelength_um, dtype=float) if np.ndim(wavelength_um) > 0 else 0.0

    wl_arr = np.asarray(wavelength_um, dtype=float)
    interp_vals = np.interp(wl_arr, np.asarray(wls, dtype=float), np.asarray(ks, dtype=float))
    return float(interp_vals) if np.ndim(wavelength_um) == 0 else interp_vals


def internal_transmission_at(
    wavelength_um: float,
    thickness_mm: float,
    transmission_points: Sequence[Tuple[float, float, float]],
) -> float:
    """Evaluate Beer-Lambert internal transmittance at ``thickness_mm`` from AGF ``IT`` table."""
    if thickness_mm <= 0.0 or not transmission_points:
        return 1.0
    k_val = float(extinction_k_from_it(float(wavelength_um), transmission_points))
    return float(math.exp(-4.0 * math.pi * k_val * float(thickness_mm) * 1000.0 / float(wavelength_um)))


def get_optiforge_agf_material_class():
    """Return lazily defined ``OptiForgeAGFMaterial`` subclass of ``optiland.materials.agf.AGFMaterial``."""
    global _OPTIFORGE_AGF_CLS
    if _OPTIFORGE_AGF_CLS is not None:
        return _OPTIFORGE_AGF_CLS

    import core.optics_kernel.backend as be
    from core.optics_kernel.materials.agf import AGFMaterial, evaluate_agf_formula

    class OptiForgeAGFMaterial(AGFMaterial):
        """AGFMaterial extended with OpticStudio ED (CTE), TD (Schott dn/dT), and IT (extinction)."""

        def __init__(
            self,
            name: str,
            formula: int,
            coefficients,
            catalog: Optional[str] = None,
            wavelength_range: Optional[Tuple[float, float]] = None,
            propagation_model=None,
            *,
            tce_low_ppm: Optional[float] = None,
            tce_high_ppm: Optional[float] = None,
            density_g_cm3: Optional[float] = None,
            thermal_coeffs: Optional[Sequence[float]] = None,
            ref_temp_c: float = 20.0,
            transmission_points: Optional[Sequence[Tuple[float, float, float]]] = None,
        ):
            self.tce_low_ppm = float(tce_low_ppm) if tce_low_ppm is not None else None
            self.tce_high_ppm = float(tce_high_ppm) if tce_high_ppm is not None else None
            self.density_g_cm3 = float(density_g_cm3) if density_g_cm3 is not None else None
            self.thermal_coeffs = (
                tuple(float(v) for v in thermal_coeffs[:6])
                if thermal_coeffs is not None and len(thermal_coeffs) >= 6
                else None
            )
            self.ref_temp_c = float(ref_temp_c)
            self.transmission_points = [
                (float(w), float(t), float(d)) for (w, t, d) in (transmission_points or [])
            ]
            super().__init__(
                name=name,
                formula=formula,
                coefficients=coefficients,
                catalog=catalog,
                wavelength_range=wavelength_range,
                propagation_model=propagation_model,
            )

        @classmethod
        def from_extended_glass(cls, glass: ExtendedAGFGlass) -> "OptiForgeAGFMaterial":
            return cls(
                glass.name,
                glass.formula,
                glass.coefficients,
                catalog=glass.catalog,
                wavelength_range=glass.wavelength_range,
                tce_low_ppm=glass.tce_low_ppm,
                tce_high_ppm=glass.tce_high_ppm,
                density_g_cm3=glass.density_g_cm3,
                thermal_coeffs=glass.thermal_coeffs,
                ref_temp_c=glass.ref_temp_c,
                transmission_points=glass.transmission_points,
            )

        @property
        def thermal_expansion(self) -> Optional[float]:
            if self.tce_low_ppm is None:
                return None
            return float(self.tce_low_ppm) * 1e-6

        def _cache_state(self) -> tuple | None:
            # Defined directly on OptiForgeAGFMaterial so MaterialAtConditions recognizes it.
            return self._state_key(
                (
                    self.formula,
                    self.coefficients,
                    self.thermal_coeffs,
                    self.ref_temp_c,
                    self.tce_low_ppm,
                    self.transmission_points,
                )
            )

        def _calculate_n(self, wavelength, temperature=None, pressure=None, **kwargs):
            if (
                temperature is not None
                and self.thermal_coeffs is not None
                and any(abs(c) > 0.0 for c in self.thermal_coeffs)
            ):
                wl = self._as_backend_array(wavelength)
                p_val = 1.0 if pressure is None else float(pressure)
                return schott_thermal_relative_index(
                    lambda w: evaluate_agf_formula(self.formula, self.coefficients, w),
                    wl,
                    float(temperature),
                    p_val,
                    self.thermal_coeffs,
                    self.ref_temp_c,
                )
            return super()._calculate_n(wavelength)

        def _calculate_k(self, wavelength, **kwargs):
            if self.transmission_points:
                wl_np = be.to_numpy(self._as_backend_array(wavelength))
                k_np = extinction_k_from_it(wl_np, self.transmission_points)
                if be.is_array_like(wavelength) and be.size(wavelength) > 1:
                    return be.asarray(k_np)
                return be.array(float(np.ravel(k_np)[0]))
            return super()._calculate_k(wavelength)

        def internal_transmission(self, wavelength_um: float, thickness_mm: float = 10.0) -> float:
            return internal_transmission_at(wavelength_um, thickness_mm, self.transmission_points)

        def to_dict(self):
            data = super().to_dict()
            data.update(
                {
                    "tce_low_ppm": self.tce_low_ppm,
                    "tce_high_ppm": self.tce_high_ppm,
                    "density_g_cm3": self.density_g_cm3,
                    "thermal_coeffs": list(self.thermal_coeffs) if self.thermal_coeffs else None,
                    "ref_temp_c": self.ref_temp_c,
                    "transmission_points": [list(pt) for pt in self.transmission_points],
                }
            )
            return data

        @classmethod
        def from_dict(cls, data):
            return cls(
                data["name"],
                data["formula"],
                data["coefficients"],
                catalog=data.get("catalog"),
                wavelength_range=data.get("wavelength_range"),
                tce_low_ppm=data.get("tce_low_ppm"),
                tce_high_ppm=data.get("tce_high_ppm"),
                density_g_cm3=data.get("density_g_cm3"),
                thermal_coeffs=data.get("thermal_coeffs"),
                ref_temp_c=data.get("ref_temp_c", 20.0),
                transmission_points=data.get("transmission_points"),
            )

    _OPTIFORGE_AGF_CLS = OptiForgeAGFMaterial
    return _OPTIFORGE_AGF_CLS


def make_optiforge_agf_material(glass: ExtendedAGFGlass):
    """Instantiate ``OptiForgeAGFMaterial`` from an ``ExtendedAGFGlass`` record."""
    cls = get_optiforge_agf_material_class()
    return cls.from_extended_glass(glass)
