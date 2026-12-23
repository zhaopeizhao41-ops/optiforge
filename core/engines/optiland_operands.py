"""OptiForge operand extensions and DFM tolerance distributions for Optiland.

Provides:
  1. 1:1 mapping from Zemax operand codes to Optiland metric names.
  2. ``register_optiforge_operands()`` registering the 6 missing Zemax operands
     (``TTHI``, ``WFNO``, ``DMVA``, ``STRH``, ``AXCL``, ``LACS``) plus 2
     OptiForge shop-floor DFM constraints (``KAROW_Z``, ``ET_CA_PLUS_1MM``).
  3. ``SkewedThicknessDistribution`` modeling asymmetric center-thickness
     distributions per ``AGENTS.md §C`` (optical shops leave glass thick
     for polishing/rework rather than risking undersize rejection).
"""

from __future__ import annotations

import math
from typing import Any, Dict

from domain.zemax_rules import OpticalRuleCheck

ZEMAX_TO_OPTILAND_OPERAND_MAP: Dict[str, str] = {
    # First-order
    "EFFL": "f2",
    "EFLA": "f2_range",
    "TOTR": "total_track",
    "EPDI": "EPD",
    "ENPZ": "EPL",
    "EXPP": "XPL",
    "PMAG": "magnification",
    "WFNO": "WFNO",
    # Ray / angle
    "RAID": "AOI",
    "REAY": "real_y_intercept_lcs",
    "REAX": "real_x_intercept_lcs",
    # Thickness / aperture
    "TTHI": "TTHI",
    "DMVA": "DMVA",
    "MNCA": "center_thickness",
    "MXCA": "center_thickness",
    "MNCG": "center_thickness",
    "MXCG": "center_thickness",
    "CTGT": "center_thickness",
    "CTLT": "center_thickness",
    "MNEA": "edge_thickness",
    "MXEA": "edge_thickness",
    "MNEG": "edge_thickness",
    "MXEG": "edge_thickness",
    "ETGT": "edge_thickness",
    "ETLT": "edge_thickness",
    # Seidel (note: Optiland uses CODE V / Hopkins sign opposite to OpticStudio)
    "SPHA": "TSC",
    "COMA": "SC",
    "ASTI": "CC",
    "FCUR": "PC",
    "DIST": "DC",
    "AXCL": "AXCL",
    "LACS": "LACS",
    # Image quality
    "MTFT": "mtf",
    "MTFS": "mtf",
    "OPDX": "OPD_difference",
    "STRH": "STRH",
    # DFM extensions
    "KAROW_Z": "KAROW_Z",
    "ET_CA_PLUS_1MM": "ET_CA_PLUS_1MM",
}

_RULES = OpticalRuleCheck()


def _to_float(val: Any) -> float:
    if hasattr(val, "item"):
        return float(val.item())
    return float(val)


def _ensure_semi_apertures(optic: Any) -> None:
    if any(
        s.semi_aperture is None
        for s in optic.surfaces.surfaces[1:-1]
    ):
        optic.updater.update_paraxial()


def _op_tthi(optic: Any, surf1: int, surf2: int):
    """Total axial thickness across surfaces [surf1, surf2-1] (or [surf1] if equal)."""
    import core.optics_kernel.backend as be

    start = int(surf1)
    end = int(surf2)
    if end <= start:
        return be.ravel(optic.surfaces.get_thickness(start))[0]
    total = be.array(0.0)
    for idx in range(start, end):
        total = total + be.ravel(optic.surfaces.get_thickness(idx))[0]
    return total


def _op_wfno(optic: Any, Hx: float = 0.0, Hy: float = 0.0, wavelength: str | float = "primary"):
    """Working F/# at (Hx, Hy) and wavelength."""
    from core.optics_kernel.utils import get_working_FNO, resolve_wavelength

    wl = resolve_wavelength(optic, wavelength)
    return get_working_FNO(optic, (float(Hx), float(Hy)), wl)


def _op_dmva(optic: Any, surface_number: int):
    """Surface semi-aperture (mm) matching Zemax DMVA."""
    import core.optics_kernel.backend as be

    _ensure_semi_apertures(optic)
    val = optic.surfaces[int(surface_number)].semi_aperture
    return be.array(0.0 if val is None else float(val))


def _op_strh(
    optic: Any,
    Hx: float = 0.0,
    Hy: float = 0.0,
    wavelength: str | float = "primary",
    num_rays: int = 64,
):
    """Strehl ratio via ScalarFFTPSF."""
    from core.optics_kernel.psf.fft import ScalarFFTPSF

    psf = ScalarFFTPSF(
        optic,
        field=(float(Hx), float(Hy)),
        wavelength=wavelength,
        num_rays=int(num_rays),
    )
    return psf.strehl_ratio()


def _op_axcl(optic: Any, wave1: int = 1, wave2: int = 2):
    """Paraxial axial focal shift between 1-based wavelengths wave1 and wave2."""
    import core.optics_kernel.backend as be

    wls = optic.wavelengths.wavelengths
    if len(wls) < 2:
        return be.array(0.0)
    wl1 = wls[int(wave1) - 1].value
    wl2 = wls[int(wave2) - 1].value
    y1, u1 = optic.paraxial.trace_generic(1.0, 0.0, -1.0, wl1)
    y2, u2 = optic.paraxial.trace_generic(1.0, 0.0, -1.0, wl2)
    f1 = -y1[-1] / u1[-1]
    f2 = -y2[-1] / u2[-1]
    return be.ravel(f2 - f1)[0]


def _op_lacs(optic: Any, wave1: int = 1, wave2: int = 2, Hx: float = 0.0, Hy: float = 1.0):
    """Lateral chromatic aberration (chief ray y difference on image plane) between two wavelengths."""
    import core.optics_kernel.backend as be

    wls = optic.wavelengths.wavelengths
    if len(wls) < 2:
        return be.array(0.0)
    wl1 = wls[int(wave1) - 1].value
    wl2 = wls[int(wave2) - 1].value
    r1 = optic.trace_generic(float(Hx), float(Hy), 0.0, 0.0, wl1)
    r2 = optic.trace_generic(float(Hx), float(Hy), 0.0, 0.0, wl2)
    return be.ravel(r2.y - r1.y)[0]


def _op_karow_z(optic: Any, surface_number: int):
    """Karow centering factor Z = |D1/R1 - D2/R2| for element starting at surface_number."""
    import core.optics_kernel.backend as be

    _ensure_semi_apertures(optic)
    idx = int(surface_number)
    s1 = optic.surfaces[idx]
    s2 = optic.surfaces[idx + 1]
    r1 = _to_float(s1.geometry.radius)
    r2 = _to_float(s2.geometry.radius)
    sd1 = float(s1.semi_aperture or 0.0)
    sd2 = float(s2.semi_aperture or 0.0)
    semi = max(sd1, sd2)
    d1 = 2.0 * (sd1 if sd1 > 0 else semi)
    d2 = 2.0 * (sd2 if sd2 > 0 else semi)
    return be.array(_RULES.karow_factor(d1, r1, d2, r2))


def _op_et_ca_plus_1mm(optic: Any, surface_number: int):
    """Edge thickness (mm) evaluated at (clear_aperture_diameter + 1 mm) / 2."""
    import core.optics_kernel.backend as be

    _ensure_semi_apertures(optic)
    idx = int(surface_number)
    s1 = optic.surfaces[idx]
    s2 = optic.surfaces[idx + 1]
    semi = max(float(s1.semi_aperture or 0.0), float(s2.semi_aperture or 0.0))
    y_blank = semi + 0.5
    sag1 = s1.geometry.sag(y=y_blank)
    sag2 = s2.geometry.sag(y=y_blank)
    ct = be.ravel(optic.surfaces.get_thickness(idx))[0]
    return ct - sag1 + sag2


def register_optiforge_operands() -> None:
    """Register OptiForge compatibility and DFM operands in Optiland's OperandRegistry."""
    from core.optics_kernel.optimization.operand.operand import operand_registry

    operands = {
        "TTHI": _op_tthi,
        "WFNO": _op_wfno,
        "DMVA": _op_dmva,
        "STRH": _op_strh,
        "AXCL": _op_axcl,
        "LACS": _op_lacs,
        "KAROW_Z": _op_karow_z,
        "ET_CA_PLUS_1MM": _op_et_ca_plus_1mm,
    }
    for name, fn in operands.items():
        operand_registry.register(name, fn, overwrite=True)


def make_skewed_thickness_distribution(bias: float = 0.7):
    """Return a SkewedThicknessDistribution instance (lazy Optiland import).

    In optical shops, center-thickness Monte Carlo distributions are skewed
    toward the positive (thicker) tolerance limit so blanks can be re-polished
    rather than scrapped (AGENTS.md §C).
    """
    from core.optics_kernel.tolerancing.distributions import Distribution
    import numpy as np

    if not 0.0 < bias < 1.0:
        raise ValueError(f"bias must be in (0, 1), got {bias}.")

    class SkewedThicknessDistribution(Distribution):
        """Asymmetric Beta distribution over [minus, plus] biased toward plus when bias > 0.5."""

        def __init__(self, skew_bias: float = bias, concentration: float = 6.0) -> None:
            self.skew_bias = float(skew_bias)
            self.concentration = float(concentration)
            self._alpha = self.skew_bias * self.concentration
            self._beta = (1.0 - self.skew_bias) * self.concentration

        def sample(self, rng: np.random.Generator, minus: float, plus: float) -> float:
            if math.isclose(minus, plus):
                return float(minus)
            u = float(rng.beta(self._alpha, self._beta))
            return float(minus + u * (plus - minus))

    return SkewedThicknessDistribution()
