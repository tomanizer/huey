"""Unit tests for SQL query builder."""

import pytest
from pydantic import ValidationError

from server.errors import AggregationNotSupportedError, ValidationAppError
from server.models import (
    CellsQueryBody,
    DateRangeRange,
    DateRangeSingle,
    ExportQueryBody,
    PagingSpec,
    PicklistQueryBody,
    TupleFieldSpec,
    TupleFilter,
    TuplesQueryBody,
)
from server.query_builder import (
    build_cells_sql,
    build_export_sql,
    build_picklist_count_sql,
    build_picklist_sql,
    build_tuples_count_sql,
    build_tuples_sql,
)
from server.relation_builder import BaseRelation

SCHEMA_TYPES = {
    "date": "date",
    "symbol": "string",
    "volume": "int64",
    "price": "float64",
    "is_active": "boolean",
}
SCHEMA_FIELDS = set(SCHEMA_TYPES)
DR_SINGLE = DateRangeSingle(type="single", date="2026-03-01")
DR_RANGE = DateRangeRange(type="range", start="2026-03-01", end="2026-03-31")


@pytest.fixture(autouse=True)
def _mock_dataset_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    schema = {
        "fields": [
            {"name": name, "type": type_name}
            for name, type_name in SCHEMA_TYPES.items()
        ]
    }
    monkeypatch.setattr("server.query_builder.datasets.get_schema", lambda _dataset_id: schema)


class TestBuildTuplesSql:
    def test_basic_select(self) -> None:
        query = TuplesQueryBody(
            fields=[TupleFieldSpec(field="symbol")],
            paging=PagingSpec(limit=10, offset=0),
        )
        sql, params = build_tuples_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert '"symbol"' in sql
        assert "GROUP BY" in sql
        assert "LIMIT 10 OFFSET 0" in sql
        assert "2026-03-01" in params

    def test_date_range_filter(self) -> None:
        query = TuplesQueryBody(fields=[TupleFieldSpec(field="symbol")])
        sql, params = build_tuples_sql("trades_v1", query, DR_RANGE, SCHEMA_FIELDS)
        assert "BETWEEN ? AND ?" in sql
        assert "2026-03-01" in params
        assert "2026-03-31" in params

    def test_include_filter(self) -> None:
        query = TuplesQueryBody(
            fields=[TupleFieldSpec(field="symbol")],
            filters=[TupleFilter(field="symbol", operator="INCLUDE", values=["AAPL", "GOOG"])],
        )
        sql, params = build_tuples_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert '"symbol" IN (?, ?)' in sql
        assert "AAPL" in params
        assert "GOOG" in params

    def test_exclude_filter(self) -> None:
        query = TuplesQueryBody(
            fields=[TupleFieldSpec(field="symbol")],
            filters=[TupleFilter(field="symbol", operator="EXCLUDE", values=["TSLA"])],
        )
        sql, params = build_tuples_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert "NOT IN" in sql
        assert "TSLA" in params

    def test_like_filter(self) -> None:
        query = TuplesQueryBody(
            fields=[TupleFieldSpec(field="symbol")],
            filters=[TupleFilter(field="symbol", operator="like", values=["AA%"])],
        )
        sql, params = build_tuples_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert '"symbol" LIKE ?' in sql
        assert "AA%" in params

    def test_between_filter(self) -> None:
        query = TuplesQueryBody(
            fields=[TupleFieldSpec(field="volume")],
            filters=[TupleFilter(field="volume", operator="between", values=[1000, 2000])],
        )
        sql, params = build_tuples_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert '"volume" BETWEEN ? AND ?' in sql
        assert 1000 in params
        assert 2000 in params

    def test_between_filter_needs_two_values(self) -> None:
        with pytest.raises(ValidationError):
            TupleFilter(field="volume", operator="between", values=[1000])

    def test_sort_desc(self) -> None:
        query = TuplesQueryBody(fields=[TupleFieldSpec(field="symbol", sort="DESC")])
        sql, _ = build_tuples_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert "DESC" in sql

    def test_empty_fields(self) -> None:
        query = TuplesQueryBody(fields=[])
        sql, params = build_tuples_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert "FALSE" in sql

    def test_unknown_field_rejected(self) -> None:
        query = TuplesQueryBody(fields=[TupleFieldSpec(field="nonexistent")])
        with pytest.raises(ValidationAppError):
            build_tuples_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)

    def test_filter_on_unknown_field_rejected(self) -> None:
        query = TuplesQueryBody(
            fields=[TupleFieldSpec(field="symbol")],
            filters=[TupleFilter(field="unknown_col", operator="INCLUDE", values=["X"])],
        )
        with pytest.raises(ValidationAppError):
            build_tuples_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)

    def test_multiple_fields(self) -> None:
        query = TuplesQueryBody(
            fields=[TupleFieldSpec(field="date"), TupleFieldSpec(field="symbol")],
            paging=PagingSpec(limit=10, offset=0),
        )
        sql, _ = build_tuples_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert '"date"' in sql
        assert '"symbol"' in sql
        assert "COUNT(*) OVER()" in sql

    def test_date_clause_skipped_when_relation_disables_time_filter(self, monkeypatch: pytest.MonkeyPatch) -> None:
        query = TuplesQueryBody(fields=[TupleFieldSpec(field="symbol")])

        def _fake_base_relation(_dataset_id, _date_range, _required_columns):
            return BaseRelation(
                cte_sql="WITH base AS (SELECT \"symbol\" FROM read_parquet(?))",
                from_sql="base",
                params=["s3://bucket/data/*.parquet"],
                handles_date=False,
                requires_time_filter=False,
            )

        monkeypatch.setattr("server.query_builder.build_base_relation", _fake_base_relation)
        sql, params = build_tuples_sql("any_ds", query, DR_SINGLE, SCHEMA_FIELDS)
        assert '"date" =' not in sql
        assert params == ["s3://bucket/data/*.parquet"]


class TestBuildTuplesCountSql:
    def test_count_query(self) -> None:
        query = TuplesQueryBody(fields=[TupleFieldSpec(field="symbol")])
        sql, params = build_tuples_count_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert "COUNT(*)" in sql
        assert "GROUP BY" in sql

    def test_count_with_no_fields(self) -> None:
        query = TuplesQueryBody(fields=[])
        sql, params = build_tuples_count_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert sql == "SELECT 0"


class TestBuildCellsSql:
    def test_basic_aggregation(self) -> None:
        query = CellsQueryBody(
            axes={
                "rows": [{"field": "symbol"}],
                "columns": [],
                "measures": [{"field": "volume", "aggregation": "SUM", "alias": "total_volume"}],
            },
        )
        sql, params = build_cells_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert 'SUM("volume")' in sql
        assert '"total_volume"' in sql
        assert "GROUP BY" in sql

    def test_no_axes(self) -> None:
        query = CellsQueryBody(axes={})
        sql, _ = build_cells_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert "FALSE" in sql

    def test_with_filter(self) -> None:
        query = CellsQueryBody(
            axes={
                "rows": [{"field": "symbol"}],
                "columns": [],
                "measures": [{"field": "volume", "aggregation": "SUM", "alias": "sum_vol"}],
            },
            filters=[TupleFilter(field="symbol", operator="INCLUDE", values=["AAPL"])],
        )
        sql, params = build_cells_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert '"symbol" IN (?)' in sql
        assert "AAPL" in params

    def test_count_aggregation(self) -> None:
        query = CellsQueryBody(
            axes={
                "rows": [{"field": "symbol"}],
                "columns": [],
                "measures": [{"field": "volume", "aggregation": "COUNT", "alias": "count_vol"}],
            },
        )
        sql, _ = build_cells_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert 'COUNT("volume")' in sql

    def test_avg_aggregation(self) -> None:
        query = CellsQueryBody(
            axes={
                "rows": [{"field": "symbol"}],
                "columns": [],
                "measures": [{"field": "volume", "aggregation": "AVG", "alias": "avg_vol"}],
            },
        )
        sql, _ = build_cells_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert 'AVG("volume")' in sql

    def test_min_max_aggregation(self) -> None:
        query = CellsQueryBody(
            axes={
                "rows": [{"field": "symbol"}],
                "columns": [],
                "measures": [
                    {"field": "volume", "aggregation": "MIN", "alias": "min_vol"},
                    {"field": "volume", "aggregation": "MAX", "alias": "max_vol"},
                ],
            },
        )
        sql, _ = build_cells_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert 'MIN("volume")' in sql
        assert 'MAX("volume")' in sql

    @pytest.mark.parametrize(
        ("aggregation", "field", "sql_fragment"),
        [
            ("sum", "volume", 'SUM("volume")'),
            ("avg", "volume", 'AVG("volume")'),
            ("min", "symbol", 'MIN("symbol")'),
            ("max", "symbol", 'MAX("symbol")'),
            ("count", "symbol", 'COUNT("symbol")'),
            ("distinct_count", "symbol", 'COUNT(DISTINCT "symbol")'),
            ("median", "volume", 'MEDIAN("volume")'),
            ("mode", "symbol", 'MODE("symbol")'),
            ("stdev", "volume", 'STDDEV_SAMP("volume")'),
            ("variance", "volume", 'VAR_SAMP("volume")'),
            ("geomean", "volume", 'GEOMEAN("volume")'),
            ("entropy", "symbol", 'ENTROPY("symbol")'),
            ("kurtosis", "volume", 'KURTOSIS("volume")'),
            ("skewness", "volume", 'SKEWNESS("volume")'),
            ("mad", "volume", 'MAD("volume")'),
            ("and", "is_active", 'BOOL_AND("is_active")'),
            ("or", "is_active", 'BOOL_OR("is_active")'),
            ("count_if_true", "is_active", 'COUNT("is_active") FILTER (WHERE "is_active")'),
            ("count_if_false", "is_active", 'COUNT("is_active") FILTER (WHERE NOT "is_active")'),
            ("list", "symbol", 'LIST("symbol")'),
            ("unique_list", "symbol", 'LIST(DISTINCT "symbol" ORDER BY "symbol")'),
            ("first", "symbol", 'FIRST("symbol" ORDER BY "date")'),
            ("last", "symbol", 'LAST("symbol" ORDER BY "date")'),
        ],
    )
    def test_all_supported_aggregations_generate_sql(
        self, aggregation: str, field: str, sql_fragment: str
    ) -> None:
        measure = {"field": field, "aggregation": aggregation, "alias": f"{aggregation}_{field}"}
        if aggregation in ("first", "last"):
            measure["sort_by"] = "date"
        query = CellsQueryBody(
            axes={
                "rows": [{"field": "symbol"}],
                "columns": [],
                "measures": [measure],
            },
        )
        sql, _ = build_cells_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert sql_fragment in sql

    @pytest.mark.parametrize(
        ("aggregation", "field"),
        [
            ("sum", "symbol"),
            ("avg", "symbol"),
            ("stdev", "symbol"),
            ("variance", "symbol"),
            ("geomean", "symbol"),
            ("kurtosis", "symbol"),
            ("skewness", "symbol"),
            ("mad", "symbol"),
            ("and", "volume"),
            ("or", "volume"),
            ("count_if_true", "volume"),
            ("count_if_false", "volume"),
        ],
    )
    def test_incompatible_aggregations_raise(self, aggregation: str, field: str) -> None:
        query = CellsQueryBody(
            axes={
                "rows": [{"field": "symbol"}],
                "columns": [],
                "measures": [{"field": field, "aggregation": aggregation, "alias": "bad"}],
            },
        )
        with pytest.raises(AggregationNotSupportedError):
            build_cells_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)

    @pytest.mark.parametrize(
        "declared_type",
        [
            "int", "INT", "int4", "int8", "long", "short", "number", "NUMBER(10,2)",
            "double precision", "DOUBLE  PRECISION", "float4", "float8", "numeric",
            "decimal(18,2)", "bigint", "int64", "float64", "uint32",
        ],
    )
    def test_numeric_aggregation_accepts_declared_numeric_aliases(
        self, monkeypatch: pytest.MonkeyPatch, declared_type: str
    ) -> None:
        schema = {"fields": [{"name": "symbol", "type": "string"}, {"name": "amount", "type": declared_type}]}
        monkeypatch.setattr("server.query_builder.datasets.get_schema", lambda _dataset_id: schema)
        query = CellsQueryBody(
            axes={
                "rows": [{"field": "symbol"}],
                "columns": [],
                "measures": [{"field": "amount", "aggregation": "sum", "alias": "s"}],
            },
        )
        sql, _ = build_cells_sql("trades_v1", query, DR_SINGLE, {"symbol", "amount"})
        assert 'SUM("amount")' in sql

    @pytest.mark.parametrize("aggregation", ["sum", "avg", "stdev", "and", "count_if_true"])
    def test_untyped_field_skips_type_validation(
        self, monkeypatch: pytest.MonkeyPatch, aggregation: str
    ) -> None:
        """Fields without a declared type keep the pre-#427 behaviour: DuckDB decides."""
        schema = {"fields": [{"name": "symbol", "type": "string"}, {"name": "amount"}]}
        monkeypatch.setattr("server.query_builder.datasets.get_schema", lambda _dataset_id: schema)
        query = CellsQueryBody(
            axes={
                "rows": [{"field": "symbol"}],
                "columns": [],
                "measures": [{"field": "amount", "aggregation": aggregation, "alias": "m"}],
            },
        )
        sql, _ = build_cells_sql("trades_v1", query, DR_SINGLE, {"symbol", "amount"})
        assert '"amount"' in sql

    def test_first_last_unknown_sort_by_rejected(self) -> None:
        query = CellsQueryBody(
            axes={
                "rows": [{"field": "symbol"}],
                "columns": [],
                "measures": [{"field": "symbol", "aggregation": "first", "alias": "first_symbol", "sort_by": "missing"}],
            },
        )
        with pytest.raises(ValidationAppError):
            build_cells_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)

    def test_column_fields(self) -> None:
        query = CellsQueryBody(
            axes={
                "rows": [{"field": "date"}],
                "columns": [{"field": "symbol"}],
                "measures": [{"field": "volume", "aggregation": "SUM", "alias": "vol"}],
            },
        )
        sql, _ = build_cells_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert '"date"' in sql
        assert '"symbol"' in sql
        assert "GROUP BY" in sql

    def test_unknown_measure_field_rejected(self) -> None:
        query = CellsQueryBody(
            axes={
                "rows": [{"field": "symbol"}],
                "columns": [],
                "measures": [{"field": "nonexistent", "aggregation": "SUM", "alias": "x"}],
            },
        )
        with pytest.raises(ValidationAppError):
            build_cells_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)

    def test_windows_pushdown(self) -> None:
        query = CellsQueryBody(
            rows={"start_index": 1, "count": 2},
            columns={"start_index": 0, "count": 1},
            axes={
                "rows": [{"field": "symbol"}],
                "columns": [{"field": "date"}],
                "measures": [{"field": "volume", "aggregation": "SUM", "alias": "sum_vol"}],
            },
        )
        sql, _ = build_cells_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS, max_cells=50)
        assert "row_window" in sql
        assert "LIMIT 2 OFFSET 1" in sql
        assert "col_window" in sql
        assert "LIMIT 1" in sql
        assert "LIMIT 50" in sql


class TestBuildPicklistSql:
    def test_basic_distinct_with_counts(self) -> None:
        query = PicklistQueryBody(field="symbol", paging=PagingSpec(limit=50, offset=0))
        sql, params = build_picklist_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert '"symbol"' in sql
        assert "COUNT(*) AS value_count" in sql
        assert "LIMIT 50" in sql
        assert "COUNT(*) OVER()" in sql

    def test_search_wildcard(self) -> None:
        query = PicklistQueryBody(field="symbol", search="AA*")
        sql, params = build_picklist_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert "LIKE ?" in sql
        assert "AA%" in params

    def test_no_field(self) -> None:
        query = PicklistQueryBody(field=None)
        sql, _ = build_picklist_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert "FALSE" in sql

    def test_with_filter(self) -> None:
        query = PicklistQueryBody(
            field="symbol",
            filters=[TupleFilter(field="symbol", operator="exclude", values=["TSLA"])],
            paging=PagingSpec(limit=100, offset=0),
        )
        sql, params = build_picklist_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert "NOT IN" in sql
        assert "TSLA" in params

    @pytest.mark.parametrize(
        ("operator", "values", "sql_fragment"),
        [
            ("gt", [10], '> ?'),
            ("gte", [10], '>= ?'),
            ("lt", [10], '< ?'),
            ("lte", [10], '<= ?'),
            ("is_null", [], 'IS NULL'),
            ("not_null", [], 'IS NOT NULL'),
        ],
    )
    def test_extended_filter_operators(self, operator: str, values: list, sql_fragment: str) -> None:
        query = PicklistQueryBody(
            field="symbol",
            filters=[TupleFilter(field="volume", operator=operator, values=values)],
            paging=PagingSpec(limit=100, offset=0),
        )
        sql, _ = build_picklist_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert sql_fragment in sql


class TestBuildPicklistCountSql:
    def test_count_distinct(self) -> None:
        query = PicklistQueryBody(field="symbol")
        sql, _ = build_picklist_count_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert "COUNT(DISTINCT" in sql

    def test_no_field(self) -> None:
        query = PicklistQueryBody(field=None)
        sql, _ = build_picklist_count_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert sql == "SELECT 0"


class TestBuildExportSql:
    def test_basic_export_with_dimensions_and_measures(self) -> None:
        query = ExportQueryBody(
            axes={
                "rows": [{"field": "symbol"}],
                "measures": [{"field": "volume", "aggregation": "SUM", "alias": "total_volume"}],
            },
            max_rows=500,
        )
        sql, params, headers = build_export_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert '"symbol"' in sql
        assert 'SUM("volume")' in sql
        assert "GROUP BY" in sql
        assert "ORDER BY" in sql
        assert "LIMIT 500" in sql
        assert headers == ["symbol", "total_volume"]
        assert "2026-03-01" in params

    def test_date_range(self) -> None:
        query = ExportQueryBody(
            axes={"rows": [{"field": "symbol"}], "measures": []},
        )
        sql, params, headers = build_export_sql("trades_v1", query, DR_RANGE, SCHEMA_FIELDS)
        assert "BETWEEN ? AND ?" in sql
        assert "2026-03-01" in params
        assert "2026-03-31" in params

    def test_with_filter(self) -> None:
        query = ExportQueryBody(
            axes={
                "rows": [{"field": "symbol"}],
                "measures": [{"field": "volume", "aggregation": "SUM", "alias": "vol"}],
            },
            filters=[TupleFilter(field="symbol", operator="INCLUDE", values=["AAPL"])],
        )
        sql, params, _ = build_export_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert '"symbol" IN (?)' in sql
        assert "AAPL" in params

    def test_max_rows_at_upper_bound(self) -> None:
        query = ExportQueryBody(
            axes={"rows": [{"field": "symbol"}], "measures": []},
            max_rows=100000,
        )
        sql, _, _ = build_export_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert "LIMIT 100000" in sql

    def test_default_max_rows(self) -> None:
        query = ExportQueryBody(
            axes={"rows": [{"field": "symbol"}], "measures": []},
        )
        sql, _, _ = build_export_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert "LIMIT 10000" in sql

    def test_empty_axes_exports_all_columns(self) -> None:
        query = ExportQueryBody(axes={}, max_rows=100)
        sql, params, headers = build_export_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert "GROUP BY" not in sql
        assert "LIMIT 100" in sql
        assert set(headers) == SCHEMA_FIELDS

    def test_dimensions_only_no_group_by(self) -> None:
        query = ExportQueryBody(
            axes={"rows": [{"field": "symbol"}, {"field": "date"}], "measures": []},
        )
        sql, _, headers = build_export_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert "GROUP BY" not in sql
        assert headers == ["symbol", "date"]

    def test_row_and_column_fields(self) -> None:
        query = ExportQueryBody(
            axes={
                "rows": [{"field": "date"}],
                "columns": [{"field": "symbol"}],
                "measures": [{"field": "volume", "aggregation": "SUM", "alias": "vol"}],
            },
        )
        sql, _, headers = build_export_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
        assert '"date"' in sql
        assert '"symbol"' in sql
        assert "GROUP BY" in sql
        assert headers == ["date", "symbol", "vol"]

    def test_unknown_field_rejected(self) -> None:
        query = ExportQueryBody(
            axes={
                "rows": [{"field": "nonexistent"}],
                "measures": [{"field": "volume", "aggregation": "SUM", "alias": "vol"}],
            },
        )
        with pytest.raises(ValidationAppError):
            build_export_sql("trades_v1", query, DR_SINGLE, SCHEMA_FIELDS)
