"""7-Benchmark optical cross-validation suite for OptiForge v3."""

from core.cross_validation.benchmarks import (
    BENCHMARK_SPECS,
    run_all_benchmarks_internal,
    run_benchmark,
)
from core.cross_validation.runner import run_all_benchmarks

__all__ = [
    "BENCHMARK_SPECS",
    "run_all_benchmarks",
    "run_all_benchmarks_internal",
    "run_benchmark",
]
