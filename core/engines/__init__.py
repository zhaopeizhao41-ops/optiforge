"""Unified optical computation engine adapters for OptiForge."""

from core.engines.agf_thermal import (
    ExtendedAGFGlass,
    edlen_air_index,
    extinction_k_from_it,
    internal_transmission_at,
    read_agf_extended,
    schott_thermal_relative_index,
)
from core.engines.base import (
    BackendCapabilities,
    EngineError,
    OpticalEngine,
    UnsupportedCapabilityError,
)
from core.engines.optiland_engine import OptilandEngine
from core.engines.tolerance_bridge import (
    assert_single_standard_overrides,
    format_gbt13323_overrides,
    format_iso10110_overrides,
)
from core.engines.zemax_engine import ZemaxEngine
from core.engines.zmx_extensions import load_zemax_extended, save_zemax_extended
from core.engines.zos_session_adapter import (
    OptilandZOSSessionAdapter,
    SnapshotZOSSessionAdapter,
)

__all__ = [
    "BackendCapabilities",
    "EngineError",
    "ExtendedAGFGlass",
    "OpticalEngine",
    "OptilandEngine",
    "OptilandZOSSessionAdapter",
    "SnapshotZOSSessionAdapter",
    "UnsupportedCapabilityError",
    "ZemaxEngine",
    "assert_single_standard_overrides",
    "edlen_air_index",
    "extinction_k_from_it",
    "format_gbt13323_overrides",
    "format_iso10110_overrides",
    "internal_transmission_at",
    "load_zemax_extended",
    "read_agf_extended",
    "save_zemax_extended",
    "schott_thermal_relative_index",
]
