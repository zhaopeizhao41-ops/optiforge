"""OptiForge Zemax (.zmx) interoperability extensions for Optiland.

Adds:
1. ``DiffractionGratingSurfaceHandler`` (``DGRATING`` <-> ``grating``) registered via
   ``core.optics_kernel.fileio.zemax.surfaces``.
2. ``ExtendedOpticToZemaxConverter`` and ``ExtendedZemaxToOpticConverter`` supporting
   reflective & transmissive diffraction gratings (flat and curved, straight and CB-folded).
3. ``save_zemax_extended`` defaulting to UTF-16 LE encoding (OpticStudio standard) and
   ``load_zemax_extended`` upgrading resolved ``AGFMaterial`` instances to
   ``OptiForgeAGFMaterial`` (preserving ``ED`` CTE, ``TD`` Schott dn/dT, and ``IT`` data).
"""

from __future__ import annotations

import math
from typing import Any, ClassVar, Optional, Sequence

from core.engines.agf_thermal import (
    get_optiforge_agf_material_class,
    make_optiforge_agf_material,
    read_agf_extended,
)

_REGISTERED = False


def register_zmx_grating_handler() -> None:
    """Idempotently register the Zemax ``DGRATING`` surface handler with Optiland."""
    global _REGISTERED
    import core.optics_kernel.backend as be
    from core.optics_kernel.fileio.zemax import surfaces as zmx_surfaces

    if _REGISTERED and "DGRATING" in zmx_surfaces._REGISTRY:
        return
    if "DGRATING" in zmx_surfaces._REGISTRY:
        _REGISTERED = True
        return

    @zmx_surfaces.register
    class DiffractionGratingSurfaceHandler(zmx_surfaces.BaseSurfaceHandler):
        """Handler for Zemax ``DGRATING`` (Diffraction Grating) surfaces."""

        zemax_type: ClassVar[str] = "DGRATING"
        optiland_type: ClassVar[str] = "grating"

        def parse(self, raw: dict[str, Any]) -> dict[str, Any]:
            lpu = float(raw.get("param_0", 0.0))
            period = (1.0 / lpu) if lpu > 0.0 else float("inf")
            order = int(round(float(raw.get("param_1", 0.0))))
            return {
                "surface_type": self.optiland_type,
                "radius": raw.get("radius", float("inf")),
                "conic": raw.get("conic", 0.0),
                "grating_period": period,
                "grating_order": order,
                "groove_orientation_angle": 0.0,
            }

        def format(self, surface: Any) -> dict[str, Any]:
            geom = surface.geometry
            period_arr = be.to_numpy(getattr(geom, "grating_period", float("inf")))
            order_arr = be.to_numpy(getattr(geom, "grating_order", 0))
            period = float(period_arr.reshape(-1)[0])
            order = float(order_arr.reshape(-1)[0])
            lpu = (1.0 / period) if math.isfinite(period) and period > 0.0 else 0.0
            radius_val = float(getattr(geom, "radius", float("inf")))
            curv = 0.0 if (math.isinf(radius_val) or radius_val == 0.0) else (1.0 / radius_val)
            return {
                "TYPE": self.zemax_type,
                "CURV": curv,
                "CONI": float(getattr(geom, "k", 0.0)),
                "PARM_1": lpu,
                "PARM_2": order,
            }

    _REGISTERED = True


def save_zemax_extended(optic: Any, filepath: str, *, encoding: str = "utf-16") -> None:
    """Export an Optiland ``Optic`` to ``.zmx`` with ``DGRATING`` support and UTF-16 LE default."""
    register_zmx_grating_handler()
    from core.optics_kernel.fileio.zemax.writer.encoder import ZemaxFileEncoder
    from core.optics_kernel.fileio.zemax.writer.formatter import OpticToZemaxConverter

    class ExtendedOpticToZemaxConverter(OpticToZemaxConverter):
        def _resolve_geometry_type(self, surface: Any, output_idx: int) -> str:
            stype = getattr(surface, "surface_type", None)
            geom_str = str(surface.geometry)
            if stype == "grating" or geom_str in {"PlanarGrating", "StandardGrating"}:
                return "grating"
            return super()._resolve_geometry_type(surface, output_idx)

    model = ExtendedOpticToZemaxConverter(optic).convert()
    lines = ZemaxFileEncoder(model).encode()
    with open(filepath, "w", encoding=encoding) as fh:
        fh.write("\n".join(lines))


def _upgrade_optic_agf_materials(optic: Any, agf_dirs: Optional[Sequence[str]]) -> None:
    """Upgrade parsed ``AGFMaterial`` instances on an Optic with ED/TD/IT data from local AGFs."""
    if not agf_dirs:
        return
    from core.optics_kernel.materials.agf import AGFMaterial, find_agf_catalog

    optiforge_agf_cls = get_optiforge_agf_material_class()
    catalog_cache: dict[str, dict[str, Any]] = {}
    instance_cache: dict[tuple[str, str], Any] = {}

    for idx in range(len(optic.surfaces) - 1):
        surf = optic.surfaces[idx]
        mat = getattr(surf, "material_post", None)
        if not isinstance(mat, AGFMaterial) or isinstance(mat, optiforge_agf_cls):
            continue
        catalog = getattr(mat, "catalog", None)
        if not catalog:
            continue
        cat_key = catalog.lower()
        if cat_key not in catalog_cache:
            cat_path = find_agf_catalog(catalog, list(agf_dirs))
            if cat_path:
                glasses = read_agf_extended(cat_path)
                catalog_cache[cat_key] = {k.lower(): v for k, v in glasses.items()}
            else:
                catalog_cache[cat_key] = {}

        ext_glass = catalog_cache[cat_key].get(mat.name.lower())
        if ext_glass is None:
            continue
        cache_key = (cat_key, ext_glass.name.lower())
        if cache_key not in instance_cache:
            instance_cache[cache_key] = make_optiforge_agf_material(ext_glass)
        optic.updater.set_material(instance_cache[cache_key], idx)


def load_zemax_extended(filepath: str, *, agf_dirs: Optional[Sequence[str]] = None) -> Any:
    """Load a Zemax ``.zmx`` file with ``DGRATING`` support and extended AGF thermal/IT data."""
    register_zmx_grating_handler()
    import core.optics_kernel.backend as be
    from core.optics_kernel.coordinate_system import CoordinateSystem
    from core.optics_kernel.fileio.zemax.reader.converter import ZemaxToOpticConverter

    class ExtendedZemaxToOpticConverter(ZemaxToOpticConverter):
        def _configure_surface_coefficients(self, data: dict[str, Any]) -> list[float] | None:
            if data.get("type") == "dgrating":
                return None
            return super()._configure_surface_coefficients(data)

        def _configure_surface(self, index: int, data: dict[str, Any]) -> None:
            if data.get("type") != "dgrating":
                super()._configure_surface(index, data)
                return
            lpu = float(data.get("param_0", 0.0))
            period = (1.0 / lpu) if lpu > 0.0 else float("inf")
            order = int(round(float(data.get("param_1", 0.0))))
            surface_params: dict[str, Any] = {
                "index": index,
                "surface_type": "grating",
                "radius": data.get("radius", float("inf")),
                "conic": data.get("conic", 0.0),
                "thickness": data.get("thickness"),
                "is_stop": data.get("is_stop", False),
                "material": data.get("material"),
                "grating_period": period,
                "grating_order": order,
                "groove_orientation_angle": 0.0,
            }
            if data.get("aperture") is not None:
                surface_params["aperture"] = data["aperture"]
            self.optic.surfaces.add(**surface_params)

        def _add_surface_with_current_cs(self, surf: dict[str, Any], surf_idx: int) -> None:
            if surf.get("type") != "dgrating":
                super()._add_surface_with_current_cs(surf, surf_idx)
                return
            translation, _ = self.current_cs.get_effective_transform()
            rx_, ry_, rz_ = self.current_cs.get_effective_rotation_euler()
            lpu = float(surf.get("param_0", 0.0))
            period = (1.0 / lpu) if lpu > 0.0 else float("inf")
            order = int(round(float(surf.get("param_1", 0.0))))
            surface_params: dict[str, Any] = {
                "index": surf_idx,
                "surface_type": "grating",
                "radius": surf.get("radius", float("inf")),
                "conic": surf.get("conic", 0.0),
                "is_stop": surf.get("is_stop", False),
                "material": surf.get("material"),
                "grating_period": period,
                "grating_order": order,
                "groove_orientation_angle": 0.0,
            }
            if surf.get("aperture") is not None:
                surface_params["aperture"] = surf["aperture"]

            thickness = surf.get("thickness", 0.0)
            if be.isinf(float(thickness)):
                surface_params["thickness"] = thickness
                surface_params.update({"rx": float(rx_), "ry": float(ry_), "rz": float(rz_)})
            else:
                surface_params.update(
                    {
                        "x": float(translation[0]),
                        "y": float(translation[1]),
                        "z": float(translation[2]),
                        "rx": float(rx_),
                        "ry": float(ry_),
                        "rz": float(rz_),
                    }
                )
            self.optic.surfaces.add(**surface_params)

            dt = surf.get("thickness", 0.0)
            if not be.isinf(dt):
                self.current_cs = CoordinateSystem(
                    x=0.0,
                    y=0.0,
                    z=dt,
                    reference_cs=self.current_cs,
                )

    optic = ExtendedZemaxToOpticConverter({}, agf_dirs=list(agf_dirs) if agf_dirs else None).read(filepath)
    _upgrade_optic_agf_materials(optic, agf_dirs)
    return optic
