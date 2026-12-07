"""Engine-neutral optical backend protocol, capability declarations, and errors."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


class EngineError(RuntimeError):
    """Base error raised by optical backend implementations."""

    def __init__(self, message: str, code: str = "ENGINE_ERROR"):
        super().__init__(message)
        self.code = code


class UnsupportedCapabilityError(EngineError):
    """Raised when an operation or prescription feature exceeds backend scope."""

    def __init__(self, message: str):
        super().__init__(message, code="UNSUPPORTED_CAPABILITY")


@dataclass(frozen=True)
class BackendCapabilities:
    """Explicit runtime capabilities and validation boundaries of an engine."""

    engine: str
    version: str
    backend: str = "native"
    supported_surface_types: Tuple[str, ...] = ()
    supported_aperture_types: Tuple[str, ...] = ()
    supported_field_types: Tuple[str, ...] = ()
    supported_analyses: Tuple[str, ...] = ()
    supported_zmx_surfaces: Tuple[str, ...] = ()
    supports_optimization: bool = True
    supports_tolerancing: bool = False
    supports_gpu_autodiff: bool = False
    validation_notes: Tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "engine": self.engine,
            "version": self.version,
            "backend": self.backend,
            "supported_surface_types": list(self.supported_surface_types),
            "supported_aperture_types": list(self.supported_aperture_types),
            "supported_field_types": list(self.supported_field_types),
            "supported_analyses": list(self.supported_analyses),
            "supported_zmx_surfaces": list(self.supported_zmx_surfaces),
            "supports_optimization": self.supports_optimization,
            "supports_tolerancing": self.supports_tolerancing,
            "supports_gpu_autodiff": self.supports_gpu_autodiff,
            "validation_notes": list(self.validation_notes),
        }


class OpticalEngine(ABC):
    """Unified interface implemented by ZemaxEngine and OptilandEngine."""

    @property
    @abstractmethod
    def capabilities(self) -> BackendCapabilities:
        """Return explicit engine capabilities and validation boundaries."""

    @abstractmethod
    def new_system(self, name: Optional[str] = None) -> Dict[str, Any]:
        """Reset to a blank sequential system."""

    @abstractmethod
    def load_file(self, filepath: str) -> Dict[str, Any]:
        """Load an optical prescription file from disk."""

    @abstractmethod
    def save_file(self, filepath: str) -> Dict[str, Any]:
        """Save the active optical system to disk."""

    @abstractmethod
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
        """Validate DFM rules and write a complete optical prescription."""

    @abstractmethod
    def get_system_data(self) -> Dict[str, Any]:
        """Return normalized system tables (surfaces, fields, wavelengths, general)."""

    @abstractmethod
    def get_snapshot(self) -> Dict[str, Any]:
        """Return workbench-compatible snapshot with layout and capabilities."""

    @abstractmethod
    def trace_rays(self, settings: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Trace bounded sequential real rays for workbench/diagnostic consumption."""

    @abstractmethod
    def run_analysis(
        self,
        analyses: Optional[List[str]] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Run one or more image-quality/aberration analyses."""

    @abstractmethod
    def optimize(self, **kwargs: Any) -> Dict[str, Any]:
        """Run merit-function optimization."""

    @abstractmethod
    def run_tolerance(self, **kwargs: Any) -> Dict[str, Any]:
        """Run sensitivity, inverse sensitivity, and/or Monte Carlo tolerancing."""

    @abstractmethod
    def close(self) -> None:
        """Release backend resources cleanly."""
