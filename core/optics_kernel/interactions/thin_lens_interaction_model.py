"""Interaction model for a thin lens

This module implements the ThinLensInteractionModel class, which handles
ray interactions with a thin lens surface.

Kramer Harrison, 2025
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import core.optics_kernel.backend as be
from core.optics_kernel.interactions.base import BaseInteractionModel

if TYPE_CHECKING:
    # pragma: no cover
    from core.optics_kernel.coatings import BaseCoating
    from core.optics_kernel.scatter import BaseBSDF
    from core.optics_kernel.surfaces import Surface


class ThinLensInteractionModel(BaseInteractionModel):
    """Interaction model for a thin lens."""

    interaction_type = "thin_lens"

    def __init__(
        self,
        parent_surface: Surface | None,
        focal_length: float,
        is_reflective: bool,
        coating: BaseCoating | None = None,
        bsdf: BaseBSDF | None = None,
    ):
        super().__init__(
            parent_surface=parent_surface,
            is_reflective=is_reflective,
            coating=coating,
            bsdf=bsdf,
        )
        self.f = be.array(focal_length)

    def to_dict(self):
        """Returns a dictionary representation of the thin lens model."""
        data = super().to_dict()
        data["focal_length"] = self.f.item()
        return data

    def flip(self):
        """Flip the interaction model."""
        pass

    @staticmethod
    def _conjugate_relative_opl(
        x, y, L, M, N,
    ):
        """Return optical path relative to vertex (0, 0) for the best-fit homocentric
        spherical/planar wavefront matching ray directions (L, M, N) at z = 0.

        Matches Zemax PARAXIAL OPD Mode 0 (parabasal conjugate reference):
        - Collimated beam (kappa -> 0): L_c * x + M_c * y
        - Diverging beam (kappa * N > 0): +(R(x, y) - R(0, 0))
        - Converging beam (kappa * N < 0): -(R(x, y) - R(0, 0))
        This stays continuous through kappa = 0 and handles both +z and -z propagation.
        """
        n_abs = be.maximum(be.abs(N), 1e-12)
        n_signed = be.where(N >= 0, n_abs, -n_abs)
        ux = L / n_signed
        uy = M / n_signed

        xm = be.mean(x)
        ym = be.mean(y)
        dx = x - xm
        dy = y - ym
        denom = be.sum(dx * dx + dy * dy)
        denom_val = float(be.to_numpy(denom))
        if not (denom_val > 1e-18):
            return be.zeros_like(x)

        uxm = be.mean(ux)
        uym = be.mean(uy)
        kappa = be.sum(dx * (ux - uxm) + dy * (uy - uym)) / denom
        bx = uxm - kappa * xm
        by = uym - kappa * ym

        r_scale = be.sqrt(be.mean(x * x + y * y) + 1e-12)
        n_mean = be.mean(N)
        sgn_z = 1.0 if float(be.to_numpy(n_mean)) >= 0.0 else -1.0

        # Near-collimated limit: plane wave along average direction
        if float(be.to_numpy(be.abs(kappa) * r_scale)) < 1e-6:
            inv_norm = sgn_z / be.sqrt(bx * bx + by * by + 1.0)
            return (bx * inv_norm) * x + (by * inv_norm) * y

        z0 = -1.0 / kappa
        x0 = -bx / kappa
        y0 = -by / kappa
        r_xy = be.sqrt((x - x0) ** 2 + (y - y0) ** 2 + z0 * z0)
        r_00 = be.sqrt(x0 * x0 + y0 * y0 + z0 * z0)
        sign_div = 1.0 if float(be.to_numpy(kappa * n_mean)) > 0.0 else -1.0
        return sign_div * (r_xy - r_00)

    def interact_real_rays(self, rays):
        """Interacts the rays with the surface by either reflecting or refracting

        Adds conjugate-consistent optical path difference (matching Zemax PARAXIAL
        OPD Mode 0) so ideal thin lenses remain aberration-free across arbitrary
        finite/infinite conjugates and off-axis field angles while preserving any
        real aberrations carried by incoming rays.

        Args:
            rays: The rays.

        Returns:
            RealRays: The refracted rays.

        """
        n1, n2 = self._real_indices(rays)
        if self.is_reflective:
            n2 = n1
        # Capture this surface's incident direction, not a previous bend's.
        rays.normalize()
        rays.L0, rays.M0, rays.N0 = (
            be.copy(component) for component in (rays.L, rays.M, rays.N)
        )
        L_in, M_in, N_in = rays.L0, rays.M0, rays.N0

        L, M, N = [component / be.abs(rays.N) for component in (rays.L, rays.M, rays.N)]
        if not be.isinf(self.f):
            if self.is_reflective:
                # A mirror hit from behind (rays.N < 0) needs the mirrored
                # sign convention introduced in #514.
                f1 = f2 = -self.f * be.copysign(be.ones_like(rays.N), rays.N)
            else:
                # The power of a refracting thin lens does not depend on
                # which local side the beam enters: the transmission-side
                # sign of the outgoing N is handled by the where() below.
                f1 = self.f * n1
                f2 = self.f * n2
            L = L * f1 - rays.x
            M = M * f1 - rays.y
            N = be.where(rays.N > 0, f2, -f2)
            if self.f < 0:
                L = -L
                M = -M
                N = -N

        else:
            N *= n2 / n1

        if self.is_reflective:
            N = -N
        rays.L = L
        rays.M = M
        rays.N = N

        rays.normalize()

        # A zero-power lens adds no phase; inf - inf would destroy the OPD.
        if not be.isinf(self.f):
            if be.size(rays.x) >= 2:
                d_in = self._conjugate_relative_opl(rays.x, rays.y, L_in, M_in, N_in)
                d_out = self._conjugate_relative_opl(rays.x, rays.y, rays.L, rays.M, rays.N)
                rays.opd = rays.opd + n2 * d_out - n1 * d_in
            else:
                h2 = rays.x**2 + rays.y**2
                rays.opd = rays.opd + self.f - be.copysign(be.sqrt(h2 + self.f**2), self.f)

        # Transport the field once, from the incident to the outgoing direction.
        # Scatter must also act on the outgoing ray rather than be overwritten.
        return self._apply_coating_and_bsdf(rays, nx=0, ny=0, nz=1)

    def interact_paraxial_rays(self, rays):
        """Traces paraxial rays through the surface.

        Args:
            ParaxialRays: The paraxial rays to be traced.

        """
        n1 = self.material_pre.n(rays.w)
        if self.is_reflective:
            # reflect (derived from paraxial equations when n'=-n)
            rays.u = rays.y / (self.f * n1) - rays.u

        else:
            # surface power
            n2 = self.material_post.n(rays.w)

            # refract
            rays.u = 1 / n2 * (n1 * rays.u - rays.y / self.f)

        return rays
