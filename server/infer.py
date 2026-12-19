"""Infer dataset config entries from parquet files.

Turns a file, glob or directory/prefix URI into the same entry dicts that
``datasets.yaml`` holds (``dataset_id``, ``fields``, ``source``), so a dataset
can be served without hand-written config.

Layout rule: the directories between the root and the first hive segment
(``key=value``) name the dataset. So ``root/trades/date=2026-03-01/x.parquet``
is dataset ``trades`` partitioned by ``date``, and ``root/date=.../x.parquet``
is one dataset named after ``root``.
"""

from __future__ import annotations

import os
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

import duckdb
import yaml

_GLOB_CHARS = re.compile(r"[*?\[]")
_REMOTE_SCHEMES = ("s3://", "s3a://", "gs://", "gcs://", "r2://", "az://", "http://", "https://")
_S3_SCHEMES = ("s3://", "s3a://")

_INTEGER_TYPES = {
    "TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT",
    "UTINYINT", "USMALLINT", "UINTEGER", "UBIGINT", "UHUGEINT",
}
_FLOAT_TYPES = {"FLOAT", "REAL", "DOUBLE"}

# Last name token that marks an integer column as an identifier or calendar
# part rather than something to sum.
_INTEGER_DIMENSION_TOKENS = {
    "id", "ids", "code", "key", "num", "number", "no", "seq", "version",
    "year", "quarter", "month", "week", "day", "hour",
    "flag", "type", "status", "level", "rank", "bucket",
}
_TIME_NAMES = {
    "date", "dt", "day", "cob", "cob_date", "business_date", "as_of", "as_of_date",
    "asof", "asof_date", "trade_date", "report_date", "snapshot_date", "valuation_date",
}
_TIME_TYPES = {"date", "timestamp"}


@dataclass(frozen=True)
class Discovered:
    """One dataset found under a root: its id, glob, files and hive keys."""

    dataset_id: str
    uri: str
    files: tuple[str, ...]
    hive_keys: tuple[str, ...]


def is_remote(uri: str) -> bool:
    return uri.lower().startswith(_REMOTE_SCHEMES)


def _is_hive_segment(segment: str) -> bool:
    key, sep, _ = segment.partition("=")
    return bool(sep) and bool(key)


def _split_root(uri: str) -> tuple[str, str, bool]:
    """Return (root directory, listing pattern, is_directory) for a URI."""
    if _GLOB_CHARS.search(uri):
        segments = uri.split("/")
        first_glob = next(i for i, s in enumerate(segments) if _GLOB_CHARS.search(s))
        return "/".join(segments[:first_glob]), uri, False
    if uri.lower().endswith(".parquet"):
        return uri.rpartition("/")[0], uri, False
    root = uri.rstrip("/")
    return root, f"{root}/**/*.parquet", True


def _root_name(root: str, fallback: str = "dataset") -> str:
    if not is_remote(root):
        # "." and ".." are not usable dataset ids; name the directory they point at.
        root = os.path.abspath(root or ".").replace("\\", "/")
    name = root.rstrip("/").rpartition("/")[2]
    return name if name and not name.endswith(":") else fallback


def list_files(conn: duckdb.DuckDBPyConnection, pattern: str) -> list[str]:
    """List files matching a glob pattern (local or remote) via DuckDB."""
    rows = conn.execute("SELECT file FROM glob(?) ORDER BY file", [pattern]).fetchall()
    return [str(r[0]).replace("\\", "/") for r in rows]


def group_files(uri: str, files: list[str]) -> list[Discovered]:
    """Group listed files into datasets using the layout rule (pure)."""
    root, pattern, is_directory = _split_root(uri)
    root_name = _root_name(root)
    if not is_directory:
        dataset_id = root_name
        if not _GLOB_CHARS.search(uri):
            dataset_id = uri.rpartition("/")[2].rsplit(".", 1)[0]
        keys = _hive_keys(files[-1].split("/")[:-1]) if files else ()
        return [Discovered(dataset_id, pattern, tuple(files), keys)] if files else []

    groups: dict[str, list[str]] = defaultdict(list)
    prefix_len = len(root) + 1
    for path in files:
        # glob() may return a normalised path; fall back to the whole path then.
        rel = path[prefix_len:] if path.startswith(root + "/") else path.rpartition("/")[2]
        dirs = rel.split("/")[:-1]
        first_hive = next((i for i, s in enumerate(dirs) if _is_hive_segment(s)), len(dirs))
        groups["/".join(dirs[:first_hive])].append(path)

    found = []
    for prefix in sorted(groups):
        paths = sorted(groups[prefix])
        base = f"{root}/{prefix}" if prefix else root
        rel_dirs = paths[-1][len(base) + 1 :].split("/")[:-1]
        found.append(
            Discovered(
                dataset_id=prefix or root_name,
                uri=f"{base}/**/*.parquet",
                files=tuple(paths),
                hive_keys=_hive_keys(rel_dirs),
            )
        )
    return found


def _hive_keys(dirs: list[str]) -> tuple[str, ...]:
    return tuple(s.partition("=")[0] for s in dirs if _is_hive_segment(s))


def api_type(duckdb_type: str) -> str | None:
    """Map a DuckDB type name to the API field type; None if not pivotable."""
    t = duckdb_type.upper().strip()
    if t.endswith("]") or t.startswith(("STRUCT", "MAP", "UNION", "BLOB", "BIT")):
        return None
    if t in _INTEGER_TYPES:
        return "int64"
    if t in _FLOAT_TYPES or t.startswith(("DECIMAL", "NUMERIC")):
        return "float64"
    if t == "BOOLEAN":
        return "boolean"
    if t == "DATE":
        return "date"
    if t.startswith("TIMESTAMP"):
        return "timestamp"
    return "string"


def describe_file(conn: duckdb.DuckDBPyConnection, path: str) -> list[tuple[str, str]]:
    """Return (column, DuckDB type) pairs from one file's footer and hive path."""
    rows = conn.execute(
        "DESCRIBE SELECT * FROM read_parquet(?, hive_partitioning = true)", [path]
    ).fetchall()
    return [(str(r[0]), str(r[1])) for r in rows]


def _last_token(name: str) -> str:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name)
    tokens = [t for t in re.split(r"[^A-Za-z0-9]+", spaced) if t]
    return tokens[-1].lower() if tokens else ""


def is_measure(name: str, field_type: str, hive_keys: tuple[str, ...] = ()) -> bool:
    """Guess whether a field is something to aggregate rather than group by."""
    if name in hive_keys:
        return False
    if field_type == "float64":
        return True
    if field_type == "int64":
        return _last_token(name) not in _INTEGER_DIMENSION_TOKENS
    return False


def infer_fields(
    columns: list[tuple[str, str]], hive_keys: tuple[str, ...] = ()
) -> tuple[list[dict[str, Any]], list[str]]:
    """Return (field entries, skipped column names) for described columns."""
    fields: list[dict[str, Any]] = []
    skipped: list[str] = []
    for name, duckdb_type in columns:
        field_type = api_type(duckdb_type)
        if field_type is None:
            skipped.append(name)
            continue
        role = "is_measure" if is_measure(name, field_type, hive_keys) else "is_dimension"
        fields.append({"name": name, "type": field_type, role: True})
    return fields, skipped


def infer_time_field(
    fields: list[dict[str, Any]], hive_keys: tuple[str, ...] = ()
) -> dict[str, Any] | None:
    """Pick the field that a request's date_range should filter on, if any.

    A date/timestamp-typed hive key wins. A plain column is only chosen when
    its name also says so: guessing wrong here would silently scope queries on
    the wrong date. Keys that are not date-typed (e.g. ``cob=20260301``) are
    left out because the date_range filter cannot compare against them.
    """
    by_name = {f["name"]: f for f in fields}
    for key in hive_keys:
        field = by_name.get(key)
        if field and field["type"] in _TIME_TYPES:
            return field
    for field in fields:
        if field["name"].lower() in _TIME_NAMES and field["type"] in _TIME_TYPES:
            return field
    return None


def partition_values(files: tuple[str, ...], key: str) -> list[str]:
    """Return the sorted distinct values of a hive key across file paths."""
    prefix = f"{key}="
    values = {
        segment[len(prefix) :]
        for path in files
        for segment in path.split("/")[:-1]
        if segment.startswith(prefix)
    }
    return sorted(values)


def _dates_are_top_directories(found: Discovered, column: str) -> bool:
    """True if every file is under ``<uri base>/<column>=<value>/``."""
    suffix = "/**/*.parquet"
    if not found.uri.endswith(suffix):
        return False
    prefix = f"{found.uri[: -len(suffix)]}/{column}="
    return bool(found.files) and all(f.startswith(prefix) for f in found.files)


def to_entry(found: Discovered, columns: list[tuple[str, str]]) -> dict[str, Any]:
    """Build a datasets.yaml-shaped entry for a discovered dataset."""
    fields, skipped = infer_fields(columns, found.hive_keys)
    time_field = infer_time_field(fields, found.hive_keys)
    types = {f["name"]: f["type"] for f in fields}

    source: dict[str, Any] = {"kind": "parquet_scan", "uris": found.uri}
    read_options: dict[str, Any] = {}
    if found.hive_keys:
        read_options["hive_partitioning"] = True
    if len(found.files) > 1:
        read_options["union_by_name"] = True
    if read_options:
        source["read_options"] = read_options
    if found.hive_keys:
        source["partitions"] = [
            {
                "name": key,
                "role": "date" if time_field and time_field["name"] == key else "none",
                "type": types.get(key, "string"),
            }
            for key in found.hive_keys
        ]
    if time_field:
        source["time_filter"] = {"column": time_field["name"], "type": time_field["type"]}
        if time_field["type"] == "date" and _dates_are_top_directories(found, time_field["name"]):
            source["date_directories"] = True

    entry_time: dict[str, Any] = {}
    if time_field and time_field["name"] in found.hive_keys and time_field["type"] == "date":
        days = partition_values(found.files, time_field["name"])
        entry_time = {"time_dimension": {"field": time_field["name"], "min": days[0], "max": days[-1]}}

    description = f"Inferred from {len(found.files)} parquet file(s)"
    if skipped:
        description += f"; skipped nested/binary columns: {', '.join(skipped)}"
    return {
        "dataset_id": found.dataset_id,
        "display_name": found.dataset_id.rpartition("/")[2].replace("_", " ").title(),
        "description": description,
        "fields": fields,
        "source": source,
        **entry_time,
    }


def load_remote_support(conn: duckdb.DuckDBPyConnection, uri: str) -> None:
    conn.execute("INSTALL httpfs; LOAD httpfs;")
    if uri.lower().startswith(_S3_SCHEMES):
        # Best effort: pick up the standard AWS credential chain (env, profile,
        # instance role). Public buckets and explicit secrets work without it.
        try:
            conn.execute("INSTALL aws; LOAD aws;")
            conn.execute("CREATE OR REPLACE SECRET (TYPE s3, PROVIDER credential_chain)")
        except duckdb.Error:
            pass


def infer_datasets(
    uris: list[str], conn: duckdb.DuckDBPyConnection | None = None
) -> list[dict[str, Any]]:
    """Discover datasets under each URI and infer a config entry for each.

    The schema is read from the last file in path order, which is the latest
    partition for ISO-dated hive layouts.
    """
    own_conn = conn is None
    conn = conn or duckdb.connect()
    try:
        entries: dict[str, dict[str, Any]] = {}
        for uri in uris:
            if is_remote(uri):
                load_remote_support(conn, uri)
            _, pattern, _ = _split_root(uri)
            found = group_files(uri, list_files(conn, pattern))
            if not found:
                raise ValueError(f"No parquet files found at {uri}")
            for dataset in found:
                if dataset.dataset_id in entries:
                    raise ValueError(
                        f"Dataset id '{dataset.dataset_id}' found more than once; "
                        "serve the roots separately or define ids in datasets.yaml"
                    )
                columns = describe_file(conn, dataset.files[-1])
                entries[dataset.dataset_id] = to_entry(dataset, columns)
        return [entries[k] for k in sorted(entries)]
    finally:
        if own_conn:
            conn.close()


def to_yaml(entries: list[dict[str, Any]]) -> str:
    """Render entries as a datasets.yaml document."""
    return yaml.safe_dump({"datasets": entries}, sort_keys=False, default_flow_style=False)
