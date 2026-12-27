"""Command line entry points for simulation and report regeneration."""

import argparse
from pathlib import Path
import sys

from .checks import evaluate
from .models import load_scenario
from .report import read_run, save_run, write_report
from .simulation import SimulatedProvider, collect_rack


def _workers(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("workers must be an integer") from exc
    if not 1 <= number <= 32:
        raise argparse.ArgumentTypeError("workers must be between 1 and 32")
    return number


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="gpu-rack-validate",
        description="Validate simulated GPU rack telemetry and generate an offline report.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="simulate a scenario and evaluate its policy")
    run.add_argument("--scenario", type=Path, required=True, help="scenario JSON file")
    run.add_argument("--output", type=Path, help="artifact directory, defaults to runs/<rack_id>")
    run.add_argument("--workers", type=_workers, default=4, help="parallel node workers, default 4")
    run.add_argument("--overwrite", action="store_true", help="replace known artifacts in the output directory")
    report = commands.add_parser("report", help="regenerate HTML from a saved run")
    report.add_argument("--input", type=Path, required=True, help="directory containing run.json and telemetry.jsonl")
    report.add_argument("--output", type=Path, help="HTML destination, defaults to <input>/report.html")
    args = parser.parse_args(argv)
    try:
        if args.command == "report":
            metadata, readings = read_run(args.input)
            destination = args.output or args.input / "report.html"
            write_report(destination, metadata, readings)
            print(f"Report written to {destination}")
            return 0
        scenario = load_scenario(args.scenario)
        destination = args.output or Path("runs") / scenario.rack_id
        if destination.exists() and any(destination.iterdir()) and not args.overwrite:
            raise ValueError(f"{destination} is not empty; choose another output or use --overwrite")
        readings = collect_rack(scenario, SimulatedProvider(), args.workers)
        checks = evaluate(scenario, readings)
        metadata = save_run(destination, scenario, readings, checks, args.workers, args.overwrite)
        summary = metadata["summary"]
        print(f'{scenario.rack_id}: {summary["status"].upper()} | '
              f'{summary["pass"]} passed, {summary["warn"]} warnings, {summary["fail"]} failed')
        print(f"Artifacts written to {destination}")
        return 1 if summary["status"] == "fail" else 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
