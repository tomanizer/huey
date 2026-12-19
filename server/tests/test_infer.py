"""Tests for parquet dataset inference and the inspect command."""

import duckdb
import pytest
import yaml

from server import infer
from server.__main__ import main
from server.datasets import DatasetSourceConfig

_ROW = (
    "SELECT 'AAPL' AS symbol, 42::BIGINT AS trade_id, 100::BIGINT AS quantity, "
    "1.5::DOUBLE AS price, 12.25::DECIMAL(18,2) AS notional, true AS is_buy, "
    "DATE '2030-01-01' AS maturity_date, TIMESTAMP '2026-03-01 10:00:00' AS executed_at, "
    "[1, 2] AS tags"
)


def _write(path, sql=_ROW):
    path.parent.mkdir(parents=True, exist_ok=True)
    duckdb.connect().execute(f"COPY ({sql}) TO '{path}' (FORMAT parquet)")


def _by_id(entries):
    return {e["dataset_id"]: e for e in entries}


def _fields(entry):
    return {f["name"]: f for f in entry["fields"]}


@pytest.fixture
def lake(tmp_path):
    """Two datasets under one root: hive-partitioned trades and flat positions."""
    root = tmp_path / "risk"
    for day in ("2026-03-01", "2026-03-02"):
        _write(root / "trades" / f"date={day}" / "desk=rates" / "part-0.parquet")
    _write(root / "positions" / "a.parquet", "SELECT 'B1' AS book, 3.5::DOUBLE AS delta")
    return root


def test_directory_children_become_datasets(lake):
    entries = _by_id(infer.infer_datasets([str(lake)]))

    assert set(entries) == {"positions", "trades"}
    trades = entries["trades"]["source"]
    assert trades["uris"] == f"{lake}/trades/**/*.parquet"
    assert trades["read_options"] == {"hive_partitioning": True, "union_by_name": True}
    assert trades["partitions"] == [
        {"name": "date", "role": "date", "type": "date"},
        {"name": "desk", "role": "none", "type": "string"},
    ]
    assert trades["time_filter"] == {"column": "date", "type": "date"}
    positions = entries["positions"]["source"]
    assert positions == {"kind": "parquet_scan", "uris": f"{lake}/positions/**/*.parquet"}


def test_hive_root_is_one_dataset_named_after_root(tmp_path):
    root = tmp_path / "sensitivities"
    _write(root / "cob=2026-03-01" / "x.parquet")

    (entry,) = infer.infer_datasets([f"{root}/"])

    assert entry["dataset_id"] == "sensitivities"
    assert entry["source"]["time_filter"] == {"column": "cob", "type": "date"}


def test_single_file_and_glob_inputs(tmp_path):
    _write(tmp_path / "data" / "one.parquet")
    _write(tmp_path / "data" / "two.parquet")

    (single,) = infer.infer_datasets([str(tmp_path / "data" / "one.parquet")])
    (globbed,) = infer.infer_datasets([str(tmp_path / "data" / "*.parquet")])

    assert single["dataset_id"] == "one"
    assert "read_options" not in single["source"]
    assert globbed["dataset_id"] == "data"
    assert globbed["source"]["uris"] == str(tmp_path / "data" / "*.parquet")
    assert globbed["source"]["read_options"] == {"union_by_name": True}


def test_field_types_and_roles(lake):
    fields = _fields(_by_id(infer.infer_datasets([str(lake)]))["trades"])

    assert {n: f["type"] for n, f in fields.items()} == {
        "symbol": "string",
        "trade_id": "int64",
        "quantity": "int64",
        "price": "float64",
        "notional": "float64",
        "is_buy": "boolean",
        "maturity_date": "date",
        "executed_at": "timestamp",
        "date": "date",
        "desk": "string",
    }
    measures = {n for n, f in fields.items() if f.get("is_measure")}
    assert measures == {"quantity", "price", "notional"}
    assert all(f.get("is_dimension") for n, f in fields.items() if n not in measures)


def test_nested_columns_are_skipped_and_reported(lake):
    trades = _by_id(infer.infer_datasets([str(lake)]))["trades"]

    assert "tags" not in _fields(trades)
    assert "skipped nested/binary columns: tags" in trades["description"]


@pytest.mark.parametrize(
    ("name", "field_type", "expected"),
    [
        ("tradeId", "int64", False),
        ("book_code", "int64", False),
        ("fiscal_year", "int64", False),
        ("volume", "int64", True),
        ("paid", "int64", True),
        ("pnl", "float64", True),
        ("symbol", "string", False),
    ],
)
def test_is_measure(name, field_type, expected):
    assert infer.is_measure(name, field_type) is expected


def test_time_field_ignores_unrelated_date_columns():
    fields = [
        {"name": "maturity_date", "type": "date"},
        {"name": "date", "type": "string"},
    ]

    assert infer.infer_time_field(fields) is None
    assert infer.infer_time_field(fields, hive_keys=("date",)) is None
    assert infer.infer_time_field(fields, hive_keys=("maturity_date",))["name"] == "maturity_date"
    assert infer.infer_time_field([{"name": "trade_date", "type": "date"}])["name"] == "trade_date"


def test_compact_hive_date_key_gets_no_time_filter(tmp_path):
    root = tmp_path / "eod"
    _write(root / "cob=20260301" / "x.parquet", "SELECT 1.0::DOUBLE AS pv")

    (entry,) = infer.infer_datasets([str(root)])

    # DuckDB reads 20260301 as an integer, which a date_range cannot filter.
    assert "time_filter" not in entry["source"]
    assert entry["source"]["partitions"] == [{"name": "cob", "role": "none", "type": "int64"}]


def test_group_files_is_pure_and_handles_remote_uris():
    files = [
        "s3://bucket/risk/condat_a/date=2026-03-01/part-0.parquet",
        "s3://bucket/risk/condat_a/date=2026-03-02/part-0.parquet",
        "s3://bucket/risk/v1/condat_b/part-0.parquet",
    ]

    found = infer.group_files("s3://bucket/risk/", files)

    assert [(d.dataset_id, d.uri, d.hive_keys) for d in found] == [
        ("condat_a", "s3://bucket/risk/condat_a/**/*.parquet", ("date",)),
        ("v1/condat_b", "s3://bucket/risk/v1/condat_b/**/*.parquet", ()),
    ]
    assert infer.group_files("s3://bucket", ["s3://bucket/x.parquet"])[0].dataset_id == "bucket"


def test_entries_validate_against_source_config_and_are_queryable(lake):
    for entry in infer.infer_datasets([str(lake)]):
        source = DatasetSourceConfig.model_validate(entry["source"])
        names = ", ".join(f'"{f["name"]}"' for f in entry["fields"])
        hive = source.read_options.hive_partitioning is True
        rows = duckdb.connect().execute(
            f"SELECT {names} FROM read_parquet(?, hive_partitioning = {hive}, union_by_name = true)",
            [source.uris],
        ).fetchall()
        assert rows


def test_no_files_and_duplicate_ids_raise(tmp_path, lake):
    with pytest.raises(ValueError, match="No parquet files found"):
        infer.infer_datasets([str(tmp_path / "empty")])
    with pytest.raises(ValueError, match="found more than once"):
        infer.infer_datasets([str(lake), str(lake)])


def test_inspect_command_prints_loadable_yaml(lake, capsys):
    assert main(["inspect", str(lake)]) == 0

    config = yaml.safe_load(capsys.readouterr().out)
    assert [d["dataset_id"] for d in config["datasets"]] == ["positions", "trades"]


def test_inspect_command_reports_errors(tmp_path, capsys):
    assert main(["inspect", str(tmp_path / "missing")]) == 1
    assert "No parquet files found" in capsys.readouterr().err
