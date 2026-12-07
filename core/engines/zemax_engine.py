"""Zemax ZOS-API adapter implementing the unified OpticalEngine contract."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from core.engines.base import BackendCapabilities, OpticalEngine


class ZemaxEngine(OpticalEngine):
    """Thin lazy adapter around OptiForge's existing ZOS-API session and tools."""

    def __init__(self, opticstudio_path: Optional[str] = None):
        self._opticstudio_path = opticstudio_path
        self._caps = BackendCapabilities(
            engine="zemax",
            version="ZOS-API",
            backend="opticstudio-dotnet",
            supported_surface_types=(
                "Standard",
                "EvenAsphere",
                "OddAsphere",
                "Toroidal",
                "Biconic",
                "CoordinateBreak",
                "DiffractionGrating",
                "Paraxial",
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
                "huygens_psf",
            ),
            supported_zmx_surfaces=("*",),
            supports_optimization=True,
            supports_tolerancing=True,
            supports_gpu_autodiff=False,
            validation_notes=("Commercial reference engine (Ansys Zemax OpticStudio).",),
        )

    @property
    def capabilities(self) -> BackendCapabilities:
        return self._caps

    def _session(self):
        from core.zos_session import ZOSSession

        return ZOSSession.get_instance(self._opticstudio_path)

    def new_system(self, name: Optional[str] = None) -> Dict[str, Any]:
        from tools.system_tools import zemax_new_file

        return zemax_new_file()

    def load_file(self, filepath: str) -> Dict[str, Any]:
        from tools.system_tools import zemax_load_file

        return zemax_load_file(filepath)

    def save_file(self, filepath: str) -> Dict[str, Any]:
        from tools.system_tools import zemax_save_file

        return zemax_save_file(filepath)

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
        from tools.surface_tools import zemax_apply_prescription

        return zemax_apply_prescription(
            surfaces=surfaces,
            aperture_type=aperture_type,
            aperture_value=aperture_value,
            field_type=field_type,
            fields=fields,
            wavelengths=wavelengths,
            primary_wavelength_index=primary_wavelength_index,
            ray_aiming=ray_aiming,
            stop_surface=stop_surface,
            allow_warnings=allow_warnings,
        )

    def get_system_data(self) -> Dict[str, Any]:
        from tools.system_tools import zemax_get_system_data

        return zemax_get_system_data()

    def get_snapshot(self) -> Dict[str, Any]:
        from core.workbench_snapshot import capture_snapshot

        return capture_snapshot()

    def trace_rays(self, settings: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        from core.workbench_trace import settings_for, trace_native

        snap = self.get_snapshot()
        model = snap["model"]
        normalized = settings_for(model, settings)
        return trace_native(model, normalized)

    def run_analysis(
        self,
        analyses: Optional[List[str]] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        from tools.analysis_tools import zemax_run_analysis_suite

        return zemax_run_analysis_suite(analyses=analyses, **kwargs)

    def optimize(self, **kwargs: Any) -> Dict[str, Any]:
        from tools.optimization_tools import zemax_run_optimization

        return zemax_run_optimization(**kwargs)

    def run_tolerance(self, **kwargs: Any) -> Dict[str, Any]:
        from tools.tolerance_tools import zemax_run_tolerance_analysis

        return zemax_run_tolerance_analysis(**kwargs)

    def close(self) -> None:
        from core.zos_session import ZOSSession

        if ZOSSession._instance is not None:
            ZOSSession._instance.close()
