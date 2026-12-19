"""Tests for serving datasets inferred from QUERYSERVICE_SOURCES."""

import json

import duckdb
import pytest
import yaml
from fastapi.testclient import TestClient

from server import datasets
from server.__main__ import main, summary_lines
from server.config import Settings, get_settings
from server.datasets import DatasetSourceConfig, merge_dataset_entries
from server.infer import infer_datasets
from server.models import DateRangeCompare, DateRangeRange, DateRangeSingle
from server.query_budget import reset_query_budget
from server.relation_builder import build_base_relation

API = "/api/v1/datasets"


def _write(path, sql):
    path.parent.mkdir(parents=True, exist_ok=True)
    duckdb.connect().execute(f"COPY ({sql}) TO '{path}' (FORMAT parquet)")


@pytest.fixture
def lake(tmp_path):
    """trades: hive-partitioned by date; positions: one flat file."""
    root = tmp_path / "risk"
    for day, qty in (("2026-03-02", 10), ("2026-03-03", 20), ("2026-03-05", 40)):
        _write(
            root / "trades" / f"date={day}" / "part-0.parquet",
            f"SELECT * FROM (VALUES ('rates', {qty}::BIGINT), ('fx', {qty + 1}::BIGINT)) t(desk, qty)",
        )
    _write(
        root / "positions" / "positions.parquet",
        "SELECT 'B1' AS book, 3.5::DOUBLE AS delta, DATE '2026-03-02' AS trade_date",
    )
    return root


@pytest.fixture
def serve(monkeypatch):
    """Point the app at parquet sources the way `python -m server serve` does."""

    def _serve(*uris, config_path=None):
        monkeypatch.setenv("QUERYSERVICE_SOURCES", json.dumps([str(u) for u in uris]))
        # The serve command exports this; registering it here restores it afterwards.
        monkeypatch.delenv("QUERYSERVICE_UI_DIR", raising=False)
        if config_path:
            monkeypatch.setenv("QUERYSERVICE_DATASETS_CONFIG_PATH", str(config_path))
        get_settings.cache_clear()
        datasets.reset_cache()

    yield _serve
    monkeypatch.undo()
    get_settings.cache_clear()
    reset_query_budget()
    datasets.reset_cache()


def _cells(client, dataset_id, rows, measure, date_range=None):
    body = {
        "axes": {
            "rows": [{"field": f} for f in rows],
            "columns": [],
            "measures": [{"field": measure, "aggregation": "SUM", "alias": "total"}],
        }
    }
    if date_range:
        body["date_range"] = date_range
    return client.post(f"{API}/{dataset_id}/query/cells", json=body)


def _totals(response, row_field):
    payload = response.json()
    names = [row[row_field] for row in payload["rows"]]
    return {names[cell["row"]]: cell["total"] for cell in payload["cells"]}


def test_sources_setting_accepts_csv_and_json():
    assert Settings(sources="a.parquet, s3://b/c/").source_list == ["a.parquet", "s3://b/c/"]
    assert Settings(sources='["a,b.parquet"]').source_list == ["a,b.parquet"]
    assert Settings().source_list == []


def test_discovery_lists_only_inferred_datasets(client: TestClient, serve, lake):
    serve(lake)

    items = client.get(API).json()["items"]
    detail = client.get(f"{API}/trades").json()

    assert [item["id"] for item in items] == ["positions", "trades"]
    assert detail["source_kind"] == "parquet_scan"
    assert detail["time_dimension"]["field"] == "date"
    assert detail["time_dimension"]["min"] == "2026-03-02"
    assert detail["time_dimension"]["max"] == "2026-03-05"


def test_cells_for_single_date_range_and_no_date(client: TestClient, serve, lake):
    serve(lake)

    single = _cells(client, "trades", ["desk"], "qty", {"type": "single", "date": "2026-03-03"})
    # The range spans 2026-03-04, which has no partition.
    ranged = _cells(
        client, "trades", ["desk"], "qty",
        {"type": "range", "start": "2026-03-02", "end": "2026-03-05"},
    )
    everything = _cells(client, "trades", ["desk"], "qty")

    assert _totals(single, "desk") == {"fx": 21, "rates": 20}
    assert _totals(ranged, "desk") == {"fx": 73, "rates": 70}
    assert _totals(everything, "desk") == {"fx": 73, "rates": 70}


def test_missing_partition_is_reported_as_not_found(client: TestClient, serve, lake):
    serve(lake)

    response = _cells(client, "trades", ["desk"], "qty", {"type": "single", "date": "2026-03-04"})

    assert response.status_code == 404
    assert response.json()["code"] == "PARTITION_NOT_FOUND"


def test_single_file_with_date_column_filters_by_date(client: TestClient, serve, lake):
    serve(lake / "positions" / "positions.parquet")

    hit = _cells(client, "positions", ["book"], "delta", {"type": "single", "date": "2026-03-02"})
    miss = _cells(client, "positions", ["book"], "delta", {"type": "single", "date": "2026-03-09"})

    assert _totals(hit, "book") == {"B1": 3.5}
    assert miss.status_code == 200
    assert miss.json()["cells"] == []


def test_tuples_and_members_work_on_inferred_dataset(client: TestClient, serve, lake):
    serve(lake)

    tuples = client.post(
        f"{API}/trades/query/tuples",
        json={"fields": [{"field": "desk"}], "paging": {"limit": 10, "offset": 0}},
    )
    members = client.post(f"{API}/trades/query/members", json={"field": "desk"})

    assert tuples.status_code == 200
    assert [item["value"] for item in members.json()["items"]] == ["fx", "rates"]


def test_single_date_narrows_glob_to_the_date_directory(serve, lake):
    serve(lake)

    single = build_base_relation("trades", DateRangeSingle(type="single", date="2026-03-03"), ["qty"])
    ranged = build_base_relation(
        "trades", DateRangeRange(type="range", start="2026-03-02", end="2026-03-03"), ["qty"]
    )

    assert single.params[0] == f"{lake}/trades/date=2026-03-03/**/*.parquet"
    assert ranged.params[0] == f"{lake}/trades/**/*.parquet"


def test_date_not_first_hive_key_keeps_full_glob(serve, tmp_path):
    root = tmp_path / "bydesk"
    _write(root / "desk=rates" / "date=2026-03-03" / "x.parquet", "SELECT 1::BIGINT AS qty")
    serve(root)

    relation = build_base_relation(
        "bydesk", DateRangeSingle(type="single", date="2026-03-03"), ["qty"]
    )

    assert relation.params[0] == f"{root}/**/*.parquet"


def test_yaml_overlays_inferred_entries_by_id(client: TestClient, serve, lake, tmp_path):
    config = tmp_path / "datasets.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "datasets": [
                    {"dataset_id": "trades", "display_name": "Desk Trades"},
                    {"dataset_id": "extra", "fields": [{"name": "x", "type": "string"}]},
                ]
            }
        )
    )
    serve(lake, config_path=config)

    items = {item["id"]: item for item in client.get(API).json()["items"]}

    assert set(items) == {"extra", "positions", "trades"}
    assert items["trades"]["display_name"] == "Desk Trades"
    # Fields and source still come from inference.
    assert items["trades"]["field_count"] == 3
    assert _cells(client, "trades", ["desk"], "qty").status_code == 200


def test_merge_dataset_entries_yaml_keys_win():
    inferred = [{"dataset_id": "a", "fields": [1], "source": {"uris": "x"}}]
    configured = [{"dataset_id": "a", "fields": [2]}, {"dataset_id": "b"}, "junk"]

    merged = merge_dataset_entries(inferred, configured)

    assert merged == [
        {"dataset_id": "a", "fields": [2], "source": {"uris": "x"}},
        {"dataset_id": "b"},
    ]


def test_failed_refresh_keeps_previous_entries(serve, lake, monkeypatch):
    serve(lake)
    monkeypatch.setenv("QUERYSERVICE_SCHEMA_CACHE_TTL_SECONDS", "0.001")
    get_settings.cache_clear()
    before = datasets.load_datasets_config()["datasets"]

    def _boom(_sources):
        raise OSError("storage unavailable")

    monkeypatch.setattr(datasets.infer, "infer_datasets", _boom)
    datasets._inferred_state["loaded_at"] = 0.0
    after = datasets.load_datasets_config()["datasets"]

    assert [e["dataset_id"] for e in after] == [e["dataset_id"] for e in before]


def test_new_partition_appears_after_refresh(serve, lake):
    serve(lake)
    assert datasets.get_time_dimension("trades")["max"] == "2026-03-05"

    _write(lake / "trades" / "date=2026-03-06" / "part-0.parquet", "SELECT 'fx' AS desk, 1::BIGINT AS qty")
    datasets.reset_cache()

    assert datasets.get_time_dimension("trades")["max"] == "2026-03-06"


def test_inferred_source_validates(serve, lake):
    serve(lake)

    source = datasets.get_dataset_source("trades")

    assert isinstance(source, DatasetSourceConfig)
    assert source.time_filter.column == "date"


def test_summary_lines():
    entries = [
        {
            "dataset_id": "trades",
            "fields": [{"name": "desk"}, {"name": "qty", "is_measure": True}],
            "source": {"partitions": [{"name": "date"}], "time_filter": {"column": "date"}},
            "time_dimension": {"field": "date", "min": "2026-03-02", "max": "2026-03-05"},
        },
        {"dataset_id": "flat", "fields": [{"name": "book"}], "source": {}},
    ]

    assert summary_lines(entries) == [
        "  trades: 1 dimensions; 1 measures; partitioned by date; 2026-03-02 to 2026-03-05",
        "  flat: 1 dimensions; 0 measures; no date filter",
    ]


def test_serve_command_prints_summary_and_starts_uvicorn(serve, lake, monkeypatch, capsys):
    serve(lake)  # registers env cleanup for the variables the command sets
    started = {}
    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: started.update(app=app, **kwargs))

    assert main(["serve", str(lake), "--port", "8123"]) == 0

    out = capsys.readouterr().out
    assert "Serving 2 dataset(s):" in out
    assert "trades: 2 dimensions; 1 measures; partitioned by date" in out
    assert started == {"app": "server.main:app", "host": "127.0.0.1", "port": 8123}


def test_serve_command_fails_fast_on_empty_path(serve, tmp_path, monkeypatch, capsys):
    serve(tmp_path)
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: pytest.fail("server should not start"))

    assert main(["serve", str(tmp_path / "missing")]) == 1
    assert "No parquet files found" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("sources", "expected_remote"),
    [
        ('["/data/risk"]', []),
        ('["/data/risk", "s3://bucket/risk/"]', ["s3://bucket/risk/"]),
    ],
)
def test_engine_loads_remote_support_only_for_remote_sources(monkeypatch, sources, expected_remote):
    from server import engine

    loaded = []
    monkeypatch.setenv("QUERYSERVICE_SOURCES", sources)
    monkeypatch.setenv("QUERYSERVICE_EXECUTION_MODE", "parquet_partitioned")
    get_settings.cache_clear()
    monkeypatch.setattr(engine.infer, "load_remote_support", lambda conn, uri: loaded.append(uri))

    manager = engine.DuckDBManager()
    manager.initialize()
    manager.shutdown()

    assert loaded == expected_remote


def test_mount_ui_serves_index_without_shadowing_api(tmp_path):
    from fastapi import FastAPI

    from server.main import mount_ui

    (tmp_path / "index.html").write_text("<html>pivot</html>")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    target = FastAPI()

    @target.get("/api/v1/datasets")
    def _datasets():
        return {"items": []}

    assert mount_ui(target, str(tmp_path)) is True
    ui = TestClient(target)

    assert "pivot" in ui.get("/").text
    assert ui.get("/assets/app.js").status_code == 200
    assert ui.get("/api/v1/datasets").json() == {"items": []}
    assert ui.get("/missing.js").status_code == 404


def test_mount_ui_skips_missing_or_unbuilt_directory(tmp_path):
    from fastapi import FastAPI

    from server.main import mount_ui

    assert mount_ui(FastAPI(), None) is False
    assert mount_ui(FastAPI(), str(tmp_path)) is False


def test_default_ui_dir_requires_a_built_frontend(tmp_path):
    from server.__main__ import default_ui_dir

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "index.html").write_text("source tree is not servable")
    assert default_ui_dir(tmp_path) is None

    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "index.html").write_text("built")
    assert default_ui_dir(tmp_path) == str(tmp_path / "dist")


@pytest.mark.parametrize(
    ("flags", "expect_ui"),
    [(["--ui-dir", "UI"], True), (["--ui-dir", "UI", "--no-ui"], False)],
)
def test_serve_command_ui_flags(serve, lake, tmp_path, monkeypatch, capsys, flags, expect_ui):
    import os

    serve(lake)
    monkeypatch.setenv("QUERYSERVICE_UI_DIR", "")
    (tmp_path / "index.html").write_text("built")
    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: None)
    argv = [str(tmp_path) if flag == "UI" else flag for flag in flags]

    assert main(["serve", str(lake), *argv]) == 0

    out = capsys.readouterr().out
    assert ("Pivot UI: http://127.0.0.1:8000/" in out) is expect_ui
    assert (os.environ.get("QUERYSERVICE_UI_DIR") == str(tmp_path)) is expect_ui


def test_cells_keep_the_group_of_a_null_dimension(serve, tmp_path, client):
    _write(
        tmp_path / "risk" / "trades" / "part-0.parquet",
        "SELECT * FROM (VALUES ('rates', 1::BIGINT), (NULL, 5::BIGINT), (NULL, 7::BIGINT)) t(desk, qty)",
    )
    serve(tmp_path / "risk")

    response = _cells(client, "trades", ["desk"], "qty")

    assert response.status_code == 200
    assert _totals(response, "desk") == {"rates": 1, None: 12}


def _compare_cells(client, dataset_id, date, compare_date, comparisons=(None, "prior", "change")):
    measures = [
        {"field": "qty", "aggregation": "sum", "alias": comparison or "current", "comparison": comparison}
        for comparison in comparisons
    ]
    body = {
        "date_range": {"type": "compare", "date": date, "compare_date": compare_date},
        "axes": {"rows": [{"field": "desk"}], "columns": [], "measures": measures},
    }
    return client.post(f"{API}/{dataset_id}/query/cells", json=body)


@pytest.fixture
def moving_lake(tmp_path):
    """Two dates: 'fx' moves, 'credit' is new on the later date, 'rates' is dropped."""
    root = tmp_path / "risk"
    _write(
        root / "trades" / "date=2026-03-02" / "part-0.parquet",
        "SELECT * FROM (VALUES ('rates', 10::BIGINT), ('fx', 11::BIGINT)) t(desk, qty)",
    )
    _write(
        root / "trades" / "date=2026-03-03" / "part-0.parquet",
        "SELECT * FROM (VALUES ('fx', 15::BIGINT), ('credit', 7::BIGINT)) t(desk, qty)",
    )
    _write(
        root / "trades" / "date=2026-03-04" / "part-0.parquet",
        "SELECT * FROM (VALUES ('fx', 99::BIGINT)) t(desk, qty)",
    )
    return root


def test_compare_returns_current_prior_and_change(client, serve, moving_lake):
    serve(moving_lake)

    response = _compare_cells(client, "trades", "2026-03-03", "2026-03-02")

    assert response.status_code == 200
    payload = response.json()
    desks = [row["desk"] for row in payload["rows"]]
    by_desk = {desks[cell["row"]]: cell for cell in payload["cells"]}
    # Headers are the union of both dates; a missing side counts as zero in the change.
    assert desks == ["credit", "fx", "rates"]
    assert (by_desk["fx"]["current"], by_desk["fx"]["prior"], by_desk["fx"]["change"]) == (15, 11, 4)
    assert (by_desk["credit"]["current"], by_desk["credit"]["prior"], by_desk["credit"]["change"]) == (7, None, 7)
    assert (by_desk["rates"]["current"], by_desk["rates"]["prior"], by_desk["rates"]["change"]) == (None, 10, -10)


def test_compare_reads_only_the_two_date_directories(serve, moving_lake):
    serve(moving_lake)
    compare = DateRangeCompare(type="compare", date="2026-03-04", compare_date="2026-03-02")

    relation = build_base_relation("trades", compare, ["desk", "qty", "date"])

    assert relation.params[:2] == [
        f"{moving_lake}/trades/date=2026-03-02/**/*.parquet",
        f"{moving_lake}/trades/date=2026-03-04/**/*.parquet",
    ]
    assert relation.params[2:] == ["2026-03-04", "2026-03-02"]
    assert '"date" IN (?, ?)' in relation.cte_sql


def test_compare_tuples_and_members_cover_both_dates(client, serve, moving_lake):
    serve(moving_lake)
    date_range = {"type": "compare", "date": "2026-03-03", "compare_date": "2026-03-02"}

    tuples = client.post(
        f"{API}/trades/query/tuples",
        json={"date_range": date_range, "fields": [{"field": "desk"}], "paging": {"limit": 10, "offset": 0}},
    )
    members = client.post(f"{API}/trades/query/members", json={"date_range": date_range, "field": "desk"})

    assert tuples.status_code == 200 and members.status_code == 200
    assert tuples.json()["paging"]["returned"] == 3
    assert len(members.json()["items"]) == 3


def test_compare_with_a_missing_date_is_partition_not_found(client, serve, moving_lake):
    serve(moving_lake)

    response = _compare_cells(client, "trades", "2026-03-03", "2026-03-01")

    assert response.status_code == 404
    assert response.json()["code"] == "PARTITION_NOT_FOUND"


def test_comparison_measure_needs_a_compare_date_range(client, serve, moving_lake):
    serve(moving_lake)
    body = {
        "date_range": {"type": "single", "date": "2026-03-03"},
        "axes": {
            "rows": [{"field": "desk"}],
            "columns": [],
            "measures": [{"field": "qty", "aggregation": "sum", "alias": "d", "comparison": "change"}],
        },
    }

    response = client.post(f"{API}/trades/query/cells", json=body)

    assert response.status_code == 422
    assert "comparison_requires_compare_date_range" in response.text


def test_compare_rejects_equal_dates_and_non_numeric_change(client, serve, moving_lake):
    serve(moving_lake)

    same = _compare_cells(client, "trades", "2026-03-03", "2026-03-03")
    body = {
        "date_range": {"type": "compare", "date": "2026-03-03", "compare_date": "2026-03-02"},
        "axes": {
            "rows": [],
            "columns": [],
            "measures": [{"field": "desk", "aggregation": "list", "alias": "d", "comparison": "change"}],
        },
    }
    listed = client.post(f"{API}/trades/query/cells", json=body)

    assert same.status_code == 422
    assert listed.status_code == 422
    assert "comparison_not_supported" in listed.text


def test_compare_on_a_dataset_without_a_date_column_is_rejected(client, serve, tmp_path):
    _write(tmp_path / "risk" / "flat" / "part-0.parquet", "SELECT 'a' AS desk, 1::BIGINT AS qty")
    serve(tmp_path / "risk")

    response = _compare_cells(client, "flat", "2026-03-03", "2026-03-02")

    assert response.status_code in (400, 422)


def test_configured_source_with_nested_date_directories_keeps_the_full_glob(client, serve, tmp_path):
    """Only inferred sources say their date directories are directly under the glob base."""
    root = tmp_path / "lake"
    _write(root / "v1" / "date=2026-03-02" / "p.parquet", "SELECT 'rates' AS desk, 20::BIGINT AS qty")
    config = tmp_path / "datasets.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "datasets": [
                    {
                        "dataset_id": "nested",
                        "fields": [
                            {"name": "desk", "type": "string", "is_dimension": True},
                            {"name": "qty", "type": "int64", "is_measure": True},
                            {"name": "date", "type": "date", "is_dimension": True},
                        ],
                        "source": {
                            "kind": "parquet_scan",
                            "uris": f"{root}/**/*.parquet",
                            "read_options": {"hive_partitioning": True},
                            "partitions": [{"name": "date", "role": "date", "type": "date"}],
                            "time_filter": {"column": "date", "type": "date"},
                        },
                    }
                ]
            }
        )
    )
    _write(tmp_path / "risk" / "other" / "part-0.parquet", "SELECT 'a' AS desk, 1::BIGINT AS qty")
    serve(tmp_path / "risk", config_path=config)

    response = _cells(client, "nested", ["desk"], "qty", {"type": "single", "date": "2026-03-02"})

    assert response.status_code == 200
    assert _totals(response, "desk") == {"rates": 20}


def test_inferred_source_marks_top_level_date_directories(serve, lake, tmp_path):
    serve(lake)
    assert datasets.get_dataset_source("trades").date_directories is True

    _write(tmp_path / "deep" / "v1" / "date=2026-03-02" / "p.parquet", "SELECT 1::BIGINT AS qty")
    (entry,) = infer_datasets([f"{tmp_path}/deep/**/*.parquet"])
    assert "date_directories" not in entry["source"]


def test_failed_first_inference_is_retried_on_the_next_call(serve, tmp_path):
    root = tmp_path / "late"
    root.mkdir()
    serve(root)
    assert datasets.load_datasets_config()["datasets"] == []

    _write(root / "trades" / "part-0.parquet", "SELECT 'a' AS desk, 1::BIGINT AS qty")

    assert [e["dataset_id"] for e in datasets.load_datasets_config()["datasets"]] == ["trades"]


def test_change_of_a_non_additive_aggregate_needs_both_sides(client, serve, moving_lake):
    serve(moving_lake)
    body = {
        "date_range": {"type": "compare", "date": "2026-03-03", "compare_date": "2026-03-02"},
        "axes": {
            "rows": [{"field": "desk"}],
            "columns": [],
            "measures": [{"field": "qty", "aggregation": "avg", "alias": "change", "comparison": "change"}],
        },
    }

    payload = client.post(f"{API}/trades/query/cells", json=body).json()

    desks = [row["desk"] for row in payload["rows"]]
    # desks present on one date only have no change, so their cells are absent
    assert {desks[cell["row"]]: cell["change"] for cell in payload["cells"]} == {"fx": 4}


def test_current_directory_source_is_named_after_the_directory(tmp_path, monkeypatch):
    _write(tmp_path / "book_risk" / "part-0.parquet", "SELECT 1::BIGINT AS qty")
    monkeypatch.chdir(tmp_path / "book_risk")

    (entry,) = infer_datasets(["."])

    assert entry["dataset_id"] == "book_risk"


def test_change_of_a_text_minimum_is_rejected(client, serve, moving_lake):
    serve(moving_lake)
    body = {
        "date_range": {"type": "compare", "date": "2026-03-03", "compare_date": "2026-03-02"},
        "axes": {
            "rows": [],
            "columns": [],
            "measures": [{"field": "desk", "aggregation": "min", "alias": "change", "comparison": "change"}],
        },
    }

    response = client.post(f"{API}/trades/query/cells", json=body)

    assert response.status_code in (400, 422)
    assert "change of min" in response.text
