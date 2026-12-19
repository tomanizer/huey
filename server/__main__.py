"""Command line entry point: ``python -m server <command>``."""

from __future__ import annotations

import argparse
import sys

import duckdb

from server.infer import infer_datasets, to_yaml


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m server", description="QueryService tools")
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser(
        "inspect",
        help="Infer dataset config from parquet files and print it as datasets.yaml",
    )
    inspect.add_argument(
        "uris",
        nargs="+",
        metavar="URI",
        help="Parquet file, glob, or directory/prefix (local path or s3://, https://, ...)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "inspect":
        try:
            entries = infer_datasets(args.uris)
        except (ValueError, duckdb.Error) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        sys.stdout.write(to_yaml(entries))
    return 0


if __name__ == "__main__":
    sys.exit(main())
