"""Open-source Optical Design in Python"""

from __future__ import annotations

from core.optics_kernel.optimization.operand.operand import (
    operand_registry as operand_registry,
)
from core.optics_kernel.paraxial_path import (
    ParaxialDomainWarning as ParaxialDomainWarning,
)
from core.optics_kernel.paraxial_path import (
    UnsupportedParaxialGeometryError as UnsupportedParaxialGeometryError,
)
from core.optics_kernel.surfaces.factories.geometry_factory import (
    GeometryFactory as GeometryFactory,
)
from core.optics_kernel.surfaces.factories.interaction_model_factory import (
    InteractionModelFactory as InteractionModelFactory,
)
from core.optics_kernel.surfaces.factories.surface_factory import (
    SurfaceFactory as SurfaceFactory,
)
