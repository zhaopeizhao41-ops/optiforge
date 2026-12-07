"""CLI & programmatic runner for the 7-benchmark cross-validation scorecard."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.cross_validation.benchmarks import run_all_benchmarks_internal


def run_all_benchmarks(compare_zemax: bool = False) -> Dict[str, Any]:
    """Run all 7 optical cross-validation benchmarks and return structured scorecard."""
    scorecard = run_all_benchmarks_internal()
    scorecard["zemax_live_comparison"] = "not_requested"
    if compare_zemax:
        try:
            from core.zos_session import ZOSSession

            session = ZOSSession.get_instance()
            connected = session.connect()
            scorecard["zemax_live_comparison"] = "connected" if connected else "unavailable"
        except Exception as exc:
            scorecard["zemax_live_comparison"] = f"error: {exc}"
    return scorecard


def main() -> int:
    parser = argparse.ArgumentParser(description="OptiForge v3 7-Benchmark Cross-Validation Runner")
    parser.add_argument("--compare-zemax", action="store_true", help="Opt-in live OpticStudio connection probe")
    args = parser.parse_args()
    scorecard = run_all_benchmarks(compare_zemax=args.compare_zemax)
    print(json.dumps(scorecard, ensure_ascii=False, indent=2))
    return 0 if scorecard["passed"] == scorecard["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
