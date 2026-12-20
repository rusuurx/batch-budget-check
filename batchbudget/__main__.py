"""Command-line entry point."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__, evaluate, load_plan, PlanError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="batch-budget-check",
        description="Estimate a planned batch offline and reject over-budget manifests.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="validate and estimate a manifest")
    check.add_argument("manifest", type=Path)
    check.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    args = parser.parse_args(argv)
    try:
        result = evaluate(load_plan(args.manifest))
    except PlanError as exc:
        print(f"Invalid plan: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        currency = result["currency"]
        for key, label in (
            ("budget", "Budget"),
            ("reserve", "Reserve"),
            ("planned_total", "Initial attempts + reserve"),
            ("max_estimate", "All allowed attempts + reserve"),
            ("headroom", "Remaining planned headroom"),
        ):
            print(f"{label}: {result[key]} {currency}")
        print("Jobs (all allowed attempts, excluding reserve):")
        for job in result["jobs"]:
            print(f"  {job['id']}: {job['max_estimate']} {currency}")
        print(f"Status: {result['status']}")
        print("Estimate only; no provider-side spend enforcement.")
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
