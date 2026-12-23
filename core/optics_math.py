"""Shared analytical optical surface sagitta calculation (spherical, conic, even asphere)."""
from __future__ import annotations

import math
from typing import Literal, Sequence


def surface_sag(
    radius: float,
    r: float,
    conic: float = 0.0,
    asphere_coeffs: Sequence[float] = (),
    *,
    out_of_domain: Literal["zero", "radius", "clamp", "raise"] = "zero",
) -> float:
    """Signed sequential surface sagitta z(r) in native length units (positive for R > 0).

    ``asphere_coeffs`` are even-asphere terms ``[a4, a6, a8, ...]`` multiplying
    ``r^4, r^6, r^8, ...``.
    """
    radius_f, r_f, conic_f = float(radius), float(r), float(conic)
    if out_of_domain == "raise" and (not math.isfinite(conic_f) or not math.isfinite(r_f) or math.isnan(radius_f)):
        raise ValueError("曲面参数不是有效数值")
    r2 = r_f * r_f
    z = 0.0
    if radius_f != 0.0 and math.isfinite(radius_f):
        c = 1.0 / radius_f
        disc = 1.0 - (1.0 + conic_f) * (c * r_f) ** 2
        if out_of_domain == "raise":
            if disc < -1e-12:
                raise ValueError("通光口径超出此圆锥曲面的实数定义域")
        elif out_of_domain == "zero":
            if disc <= 0.0:
                return 0.0
        elif out_of_domain == "radius":
            if disc < 0.0:
                return math.copysign(abs(radius_f), radius_f)
        z = (c * r2) / (1.0 + math.sqrt(max(0.0, disc)))
    for idx, coef in enumerate(asphere_coeffs):
        if coef:
            z += float(coef) * (r2 ** (idx + 2))
    return z
