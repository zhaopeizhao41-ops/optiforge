"""Engine-neutral declarative diagnostics package for OptiForge."""

from core.diagnostics.checks import CHECKS, SystemCheck, run_diagnostics
from core.diagnostics.report import Diagnostic, DiagnosticReport, Severity

__all__ = [
    "CHECKS",
    "Diagnostic",
    "DiagnosticReport",
    "Severity",
    "SystemCheck",
    "run_diagnostics",
]
