"""Command line entry point: ``python -m server <command>``."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import duckdb

from server.infer import infer_datasets, to_yaml

_URI_HELP = "Parquet file, glob, or directory/prefix (local path or s3://, https://, ...)"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m server", description="QueryService tools")
    commands = parser.add_subparsers(dest="command", required=True)

    inspect = commands.add_parser(
        "inspect",
        help="Infer dataset config from parquet files and print it as datasets.yaml",
    )
    inspect.add_argument("uris", nargs="+", metavar="URI", help=_URI_HELP)

    serve = commands.add_parser(
        "serve",
        help="Serve parquet files as datasets, with config inferred from the files",
    )
    serve.add_argument("uris", nargs="+", metavar="URI", help=_URI_HELP)
    _add_serve_options(serve)

    demo = commands.add_parser(
        "demo",
        help="Generate a synthetic FRTB sensitivities dataset and serve it",
    )
    demo.add_argument(
        "--out",
        metavar="DIR",
        help="Where to write the data (default: a huey-frtb-demo directory in the temp dir). "
        "Data already there is served as it is.",
    )
    demo.add_argument("--rows-per-date", type=int, default=200_000, help="Rows per date (default: 200000)")
    demo.add_argument("--dates", type=int, default=5, help="Number of business dates (default: 5)")
    demo.add_argument("--generate-only", action="store_true", help="Write the data and exit")
    _add_serve_options(demo)
    return parser


def _add_serve_options(serve: argparse.ArgumentParser) -> None:
    serve.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    serve.add_argument("--port", type=int, default=8000, help="Port (default: 8000)")
    serve.add_argument(
        "--config",
        metavar="YAML",
        help="datasets.yaml whose entries override inferred ones by dataset_id",
    )
    serve.add_argument(
        "--ui-dir",
        metavar="DIR",
        help="Built frontend directory to serve at / (default: ./dist, from `npm run build`)",
    )
    serve.add_argument("--no-ui", action="store_true", help="Serve the API only")


def default_ui_dir(repo_root: Path) -> str | None:
    """Return the built frontend (``npm run build``) if present.

    The source tree is not an option: it relies on build-time imports.
    """
    dist = repo_root / "dist"
    return str(dist) if (dist / "index.html").is_file() else None


def summary_lines(entries: list[dict[str, Any]]) -> list[str]:
    """One line per dataset: id, field counts, partition keys and date range."""
    lines = []
    for entry in entries:
        fields = entry.get("fields", [])
        measures = sum(1 for f in fields if f.get("is_measure"))
        source = entry.get("source", {})
        keys = [p["name"] for p in source.get("partitions", [])]
        time_dimension = entry.get("time_dimension") or {}
        parts = [f"{len(fields) - measures} dimensions", f"{measures} measures"]
        if keys:
            parts.append(f"partitioned by {', '.join(keys)}")
        if time_dimension.get("min"):
            parts.append(f"{time_dimension['min']} to {time_dimension['max']}")
        elif "time_filter" not in source:
            parts.append("no date filter")
        lines.append(f"  {entry['dataset_id']}: {'; '.join(parts)}")
    return lines


def _serve(args: argparse.Namespace) -> int:
    # Settings are read from the environment by the app (and by any worker
    # process), so the command line is passed on that way.
    os.environ["QUERYSERVICE_SOURCES"] = json.dumps(args.uris)
    if args.config:
        os.environ["QUERYSERVICE_DATASETS_CONFIG_PATH"] = args.config
    ui_dir = (
        args.ui_dir
        or os.environ.get("QUERYSERVICE_UI_DIR")
        or default_ui_dir(Path(__file__).resolve().parent.parent)
    )
    if args.no_ui or not ui_dir:
        os.environ.pop("QUERYSERVICE_UI_DIR", None)
        ui_dir = None
    else:
        os.environ["QUERYSERVICE_UI_DIR"] = ui_dir

    from server import datasets
    from server.config import get_settings

    get_settings.cache_clear()
    datasets.reset_cache()
    # Infer once up front so a bad path fails here, not on the first request.
    infer_datasets(args.uris)
    entries = datasets.load_datasets_config()["datasets"]
    print(f"Serving {len(entries)} dataset(s):")
    print("\n".join(summary_lines(entries)))
    base_url = f"http://{args.host}:{args.port}"
    if ui_dir:
        print(f"Pivot UI: {base_url}/")
    elif not args.no_ui:
        print("Pivot UI: not built; run `npm run build` to serve it here")
    print(f"API docs: {base_url}/api/v1/docs")

    import uvicorn

    uvicorn.run("server.main:app", host=args.host, port=args.port)
    return 0


def _demo(args: argparse.Namespace) -> int:
    import tempfile

    from server import frtb_demo

    out_dir = Path(args.out or Path(tempfile.gettempdir()) / "huey-frtb-demo")
    if frtb_demo.has_data(out_dir):
        print(f"Using existing data in {out_dir}")
    else:
        print(f"Writing {args.rows_per_date:,} rows for each of {args.dates} dates to {out_dir}")
        frtb_demo.generate(out_dir, rows_per_date=args.rows_per_date, dates=args.dates)
    if args.generate_only:
        return 0
    args.uris = [str(out_dir)]
    return _serve(args)


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "inspect":
            sys.stdout.write(to_yaml(infer_datasets(args.uris)))
            return 0
        if args.command == "demo":
            return _demo(args)
        return _serve(args)
    except (ValueError, duckdb.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
