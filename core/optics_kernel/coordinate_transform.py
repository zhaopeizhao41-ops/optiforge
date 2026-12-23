"""Pure coordinate transformation helper (no VTK dependency)."""
from __future__ import annotations

import core.optics_kernel.backend as be
from core.optics_kernel.rays import RealRays


def transform(x, y, z, surface, is_global=True):
    if be.isscalar(x):
        x = be.array([x])
    if be.isscalar(y):
        y = be.array([y])
    if be.isscalar(z):
        z = be.array([z])
    t = be.zeros(x.shape[0])
    points = RealRays(x, y, z, t, t, t, t, t)
    if is_global:
        surface.geometry.localize(points)
    else:
        surface.geometry.globalize(points)
    return points.x, points.y, points.z
