"""Command line entry point for inspecting experiment bundles."""

from __future__ import annotations

import argparse
import sys

from .experiment import verify_experiment_bundle


def build_parser() -> argparse.ArgumentParser:
    """Build the parser for bundle verification commands."""
    parser = argparse.ArgumentParser(
        prog="regimeflow-experiment",
        description="Inspect and verify RegimeFlow experiment bundles.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    verify = subparsers.add_parser("verify", help="Verify a bundle's artifact checksums")
    verify.add_argument("bundle", help="Path to an experiment bundle directory")
    verify.add_argument(
        "--inputs",
        action="store_true",
        help="Also check local source files recorded in the manifest",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Verify a bundle and return 0 when valid or 1 when invalid or unreadable."""
    args = build_parser().parse_args(argv)
    try:
        problems = verify_experiment_bundle(args.bundle, verify_inputs=args.inputs)
        if problems:
            for problem in problems:
                print(f"ERROR: {problem}", file=sys.stderr)
            return 1
        print(f"Experiment bundle verified: {args.bundle}")
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
