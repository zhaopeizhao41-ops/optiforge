"""Structured diagnostic findings and reports (engine-neutral)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class Severity(str, Enum):
    """Diagnostic severity levels aligned with OptiForge quality gates."""

    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True)
class Diagnostic:
    """Single immutable finding emitted by an engine-neutral diagnostic check."""

    code: str
    severity: Severity
    gate: str
    message: str
    fix: str = ""
    surface_index: Optional[int] = None
    doc_ref: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity.value,
            "gate": self.gate,
            "message": self.message,
            "fix": self.fix,
            "surface_index": self.surface_index,
            "doc_ref": self.doc_ref,
        }


@dataclass
class DiagnosticReport:
    """Collection of diagnostics and backward-compatible quality-gate summary."""

    diagnostics: List[Diagnostic] = field(default_factory=list)
    gates_run: int = 0

    @property
    def critical(self) -> List[Diagnostic]:
        return [d for d in self.diagnostics if d.severity == Severity.CRITICAL]

    @property
    def warnings(self) -> List[Diagnostic]:
        return [d for d in self.diagnostics if d.severity == Severity.WARNING]

    @property
    def infos(self) -> List[Diagnostic]:
        return [d for d in self.diagnostics if d.severity == Severity.INFO]

    @property
    def passed(self) -> bool:
        return len(self.critical) == 0

    def to_dict(self, enforce_warnings: bool = False) -> Dict[str, Any]:
        issues = [d.message for d in self.critical]
        warnings = [d.message for d in self.warnings]
        infos = [d.message for d in self.infos]
        has_critical = len(issues) > 0
        has_warnings = len(warnings) > 0
        blocked = has_critical or (enforce_warnings and has_warnings)

        if blocked:
            message = (
                f"Design failed {len(issues)} critical check(s) and has "
                f"{len(warnings)} warning(s). Cannot save until fixed."
            )
        else:
            message = f"Design passed all {self.gates_run} quality gates" + (
                f" with {len(warnings)} warning(s)." if has_warnings else "."
            )

        return {
            "status": "error" if blocked else "success",
            "passed": not blocked,
            "issues": issues,
            "warnings": warnings,
            "infos": infos,
            "gates_run": self.gates_run,
            "message": message,
            "diagnostics": [d.to_dict() for d in self.diagnostics],
        }
