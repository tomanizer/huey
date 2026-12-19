"""Tests for the synthetic FRTB dataset and the demo command."""

import datetime as dt

import duckdb
import pytest

from server import datasets, frtb_demo
from server.__main__ import main
from server.config import get_settings
from server.infer import infer_datasets


def _scan(root):
    return f"read_parquet('{root}/**/*.parquet', hive_partitioning = true)"


@pytest.fixture(scope="module")
def dataset(tmp_path_factory):
    out = tmp_path_factory.mktemp("frtb")
    return frtb_demo.generate(out, rows_per_date=6000, dates=3, rows_per_file=2500)


def test_business_dates_skip_weekends():
    assert frtb_demo.business_dates(dt.date(2026, 1, 9), 3) == [
        dt.date(2026, 1, 9),
        dt.date(2026, 1, 12),
        dt.date(2026, 1, 13),
    ]


def test_lookups_are_consistent():
    books = frtb_demo.books()
    assert [row[0] for row in books] == list(range(len(books)))
    assert len({row[5] for row in books}) == len(books)

    factors = frtb_demo.risk_factors()
    by_class = {}
    for risk_class, rf_idx, *_ in factors:
        by_class.setdefault(risk_class, []).append(rf_idx)
    assert set(by_class) == {"GIRR", "CSR", "EQ", "COMM", "FX"}
    assert all(idx == list(range(len(idx))) for idx in by_class.values())


def test_generate_layout_and_row_counts(dataset):
    files = sorted(str(p.relative_to(dataset)) for p in dataset.rglob("*.parquet"))
    assert files[:3] == [
        "cob=2026-01-05/part-0000.parquet",
        "cob=2026-01-05/part-0001.parquet",
        "cob=2026-01-05/part-0002.parquet",
    ]
    counts = duckdb.sql(f"SELECT cob, count(*) FROM {_scan(dataset)} GROUP BY cob ORDER BY cob").fetchall()
    assert counts == [(dt.date(2026, 1, 5), 6000), (dt.date(2026, 1, 6), 6000), (dt.date(2026, 1, 7), 6000)]


def test_generate_hierarchy_and_values(dataset):
    scan = _scan(dataset)
    one_parent, nulls, classes, mismatched = duckdb.sql(
        f"""
        SELECT
            (SELECT max(n) FROM (SELECT count(DISTINCT desk) AS n FROM {scan} GROUP BY book)),
            (SELECT count(*) FROM {scan} WHERE sensitivity IS NULL OR bucket IS NULL OR risk_factor IS NULL),
            (SELECT count(DISTINCT risk_class) FROM {scan}),
            (SELECT count(*) FROM {scan} WHERE abs(weighted_sensitivity - sensitivity * risk_weight) > 0.011)
        """
    ).fetchone()
    assert one_parent == 1
    assert nulls == 0
    assert classes == 5
    assert mismatched == 0
    # Tenors exist only where the risk factor has a term structure.
    tenor_classes = duckdb.sql(f"SELECT DISTINCT risk_class FROM {scan} WHERE tenor IS NOT NULL").fetchall()
    assert {row[0] for row in tenor_classes} == {"GIRR", "CSR"}


def test_rows_keep_their_trade_between_dates_and_values_move(dataset):
    def day(cob):
        return duckdb.sql(
            f"SELECT trade_id, risk_factor, sensitivity FROM read_parquet('{dataset}/cob={cob}/part-0000.parquet')"
        ).fetchall()

    first, second = day("2026-01-05"), day("2026-01-06")
    assert [row[:2] for row in first] == [row[:2] for row in second]
    assert [row[2] for row in first] != [row[2] for row in second]


def test_generate_is_deterministic(dataset, tmp_path):
    again = frtb_demo.generate(tmp_path, rows_per_date=6000, dates=3, rows_per_file=2500)
    checksum = "SELECT sum(hash(trade_id, risk_factor, sensitivity, cob)) FROM {}"
    assert duckdb.sql(checksum.format(_scan(again))).fetchone() == duckdb.sql(checksum.format(_scan(dataset))).fetchone()


def test_generate_rejects_non_positive_sizes(tmp_path):
    with pytest.raises(ValueError):
        frtb_demo.generate(tmp_path, rows_per_date=0)


def test_inference_finds_the_date_partition_and_measures(dataset):
    (entry,) = infer_datasets([str(dataset.parent)])
    assert entry["dataset_id"] == "frtb_sensitivities"
    assert entry["time_dimension"] == {"field": "cob", "min": "2026-01-05", "max": "2026-01-07"}
    measures = [f["name"] for f in entry["fields"] if f.get("is_measure")]
    assert measures == ["sensitivity", "risk_weight", "weighted_sensitivity"]


@pytest.fixture
def clean_serve_env(monkeypatch):
    # The command sets these; monkeypatch restores them afterwards.
    monkeypatch.setenv("QUERYSERVICE_SOURCES", "")
    monkeypatch.setenv("QUERYSERVICE_UI_DIR", "")
    yield
    monkeypatch.undo()
    get_settings.cache_clear()
    datasets.reset_cache()


def test_demo_command_generates_then_reuses_and_serves(clean_serve_env, tmp_path, monkeypatch, capsys):
    started = {}
    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: started.update(kwargs))
    out_dir = tmp_path / "demo"
    args = ["demo", "--out", str(out_dir), "--rows-per-date", "500", "--dates", "2"]

    assert main([*args, "--generate-only"]) == 0
    assert frtb_demo.has_data(out_dir)
    assert started == {}
    assert "Writing 500 rows for each of 2 dates" in capsys.readouterr().out

    assert main([*args, "--no-ui", "--port", "8124"]) == 0
    out = capsys.readouterr().out
    assert "Using existing data" in out
    assert "frtb_sensitivities: 12 dimensions; 3 measures; partitioned by cob; 2026-01-05 to 2026-01-06" in out
    assert started == {"host": "127.0.0.1", "port": 8124}
