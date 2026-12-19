"""Synthetic FRTB-shaped sensitivities, for demos and benchmarks.

One row is the sensitivity of one trade to one risk factor on one close of
business date. The layout is hive partitioned by date::

    {out}/frtb_sensitivities/cob=2026-01-02/part-0000.parquet

The shape follows the FRTB standardised approach (risk class, bucket, risk
factor, tenor, risk measure) under a legal entity / business line / desk /
book hierarchy. Buckets and risk weights are indicative. The numbers are
random: this is test data, not a capital calculation.

Generation is deterministic for a given set of arguments. Every value is a
hash of the row number, so files can be written in any order and in parallel.
"""

from __future__ import annotations

import datetime as dt
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import duckdb

DATASET_ID = "frtb_sensitivities"

# (business_line, desk, primary risk class, number of books)
_DESKS = [
    ("Rates", "G10 Rates", "GIRR", 14),
    ("Rates", "EM Rates", "GIRR", 8),
    ("Rates", "Inflation", "GIRR", 4),
    ("Credit", "IG Credit", "CSR", 10),
    ("Credit", "HY Credit", "CSR", 6),
    ("Credit", "EM Credit", "CSR", 5),
    ("Equities", "Cash Equities", "EQ", 9),
    ("Equities", "Equity Derivatives", "EQ", 12),
    ("FX", "G10 FX", "FX", 7),
    ("FX", "EM FX", "FX", 5),
    ("Commodities", "Energy", "COMM", 6),
    ("Commodities", "Metals", "COMM", 4),
]
_ENTITIES = [("Bank plc", "EMEA"), ("Bank Securities LLC", "AMER"), ("Bank Asia Ltd", "APAC")]

_GIRR_CCYS = ["USD", "EUR", "GBP", "JPY", "CHF", "AUD", "CAD", "SEK", "BRL", "MXN", "ZAR", "INR"]
_TENORS = ["0.25y", "0.5y", "1y", "2y", "3y", "5y", "10y", "15y", "20y", "30y"]
_GIRR_WEIGHTS = [0.017, 0.017, 0.016, 0.013, 0.012, 0.011, 0.011, 0.011, 0.011, 0.011]
_CSR_TENORS = ["0.5y", "1y", "3y", "5y", "10y"]
# (bucket, risk weight, number of issuers)
_CSR_BUCKETS = [
    ("1 - IG sovereigns", 0.005, 40),
    ("2 - IG local government", 0.01, 30),
    ("3 - IG financials", 0.05, 220),
    ("4 - IG basic materials, energy", 0.03, 160),
    ("5 - IG consumer goods", 0.03, 180),
    ("6 - IG technology, telecoms", 0.02, 140),
    ("7 - IG health care, utilities", 0.015, 130),
    ("9 - HY sovereigns", 0.02, 30),
    ("11 - HY financials", 0.12, 110),
    ("12 - HY basic materials, energy", 0.07, 120),
    ("13 - HY consumer goods", 0.085, 130),
    ("14 - HY technology, telecoms", 0.055, 90),
]
_EQ_BUCKETS = [
    ("1 - Large cap EM consumer, utilities", 0.55, 150),
    ("2 - Large cap EM telecoms, industrials", 0.60, 150),
    ("3 - Large cap EM materials, energy", 0.45, 120),
    ("4 - Large cap EM financials, technology", 0.55, 180),
    ("5 - Large cap advanced consumer, utilities", 0.30, 420),
    ("6 - Large cap advanced telecoms, industrials", 0.35, 380),
    ("7 - Large cap advanced materials, energy", 0.40, 260),
    ("8 - Large cap advanced financials, technology", 0.50, 520),
    ("9 - Small cap EM", 0.70, 300),
    ("10 - Small cap advanced", 0.50, 700),
    ("12 - Large cap advanced indices", 0.15, 25),
]
_COMM_BUCKETS = [
    ("1 - Energy, solid combustibles", 0.30, ["Coal API2", "Coal Newcastle"]),
    ("2 - Energy, liquid combustibles", 0.35, ["WTI", "Brent", "Gasoil", "RBOB", "Heating Oil"]),
    ("3 - Energy, electricity and carbon", 0.60, ["EUA", "German Power", "PJM Power", "UK Power"]),
    ("5 - Gaseous combustibles", 0.45, ["Henry Hub", "TTF", "NBP", "JKM"]),
    ("6 - Precious metals", 0.20, ["Gold", "Silver", "Platinum", "Palladium"]),
    ("7 - Non-precious metals", 0.40, ["Copper", "Aluminium", "Nickel", "Zinc", "Iron Ore"]),
    ("8 - Grains and oilseed", 0.35, ["Corn", "Wheat", "Soybeans"]),
]
_FX_CCYS = ["EUR", "GBP", "JPY", "CHF", "AUD", "CAD", "SEK", "NOK", "BRL", "MXN", "ZAR", "INR", "CNH", "KRW"]


def books() -> list[tuple[Any, ...]]:
    """Rows of (book_idx, legal_entity, region, business_line, desk, book, risk_class)."""
    rows = []
    for business_line, desk, risk_class, count in _DESKS:
        code = "".join(word[0] for word in desk.split()).upper()
        for n in range(count):
            entity, region = _ENTITIES[(len(rows) + n) % len(_ENTITIES)]
            rows.append((business_line, desk, f"{code}-{region}-{n + 1:02d}", risk_class, entity, region))
    # Interleave desks, so that the largest books are not all in one desk.
    rows.sort(key=lambda row: (int(row[2][-2:]), row[1]))
    return [
        (idx, entity, region, business_line, desk, book, risk_class)
        for idx, (business_line, desk, book, risk_class, entity, region) in enumerate(rows)
    ]


def risk_factors() -> list[tuple[Any, ...]]:
    """Rows of (risk_class, rf_idx, bucket, risk_factor, tenor, risk_weight).

    ``rf_idx`` counts from zero within each risk class.
    """
    by_class: dict[str, list[tuple[Any, ...]]] = {"GIRR": [], "CSR": [], "EQ": [], "COMM": [], "FX": []}
    for ccy in _GIRR_CCYS:
        for tenor, weight in zip(_TENORS, _GIRR_WEIGHTS, strict=True):
            by_class["GIRR"].append((ccy, f"{ccy} swap curve", tenor, weight))
    issuer = 0
    for bucket, weight, count in _CSR_BUCKETS:
        for _ in range(count):
            issuer += 1
            for tenor in _CSR_TENORS:
                by_class["CSR"].append((bucket, f"ISSUER {issuer:04d}", tenor, weight))
    name = 0
    for bucket, weight, count in _EQ_BUCKETS:
        for _ in range(count):
            name += 1
            by_class["EQ"].append((bucket, f"EQ {name:04d}", None, weight))
    for bucket, weight, names in _COMM_BUCKETS:
        for commodity in names:
            by_class["COMM"].append((bucket, commodity, None, weight))
    for ccy in _FX_CCYS:
        by_class["FX"].append((f"{ccy}/USD", f"{ccy}/USD", None, 0.15))
    return [
        (risk_class, idx, *row)
        for risk_class, rows in by_class.items()
        for idx, row in enumerate(rows)
    ]


def business_dates(start: dt.date, count: int) -> list[dt.date]:
    """Return ``count`` weekdays from ``start`` onwards."""
    dates = []
    day = start
    while len(dates) < count:
        if day.weekday() < 5:
            dates.append(day)
        day += dt.timedelta(days=1)
    return dates


def _uniform(salt: int) -> str:
    """SQL for a uniform [0, 1) value that depends on the row number ``i``."""
    return f"(hash(i, {salt}) % 1000003 / 1000003.0)"


def rows_sql(first_row: int, last_row: int, total_rows: int, day_number: int, seed: int) -> str:
    """SQL that yields rows ``first_row`` to ``last_row - 1`` for one date.

    Rows are clustered by book, as a per-book risk feed would write them.
    A row keeps its trade and risk factor from one date to the next, and only
    the sensitivity moves, so day-over-day differences are meaningful.
    """
    u = [_uniform(seed * 100 + k) for k in range(8)]
    day_salt = seed * 100 + 50 + day_number
    day_move = f"(CAST(hash(i, {day_salt}) % 2001 AS INTEGER) - 1000) / 1000.0"
    desk_move = f"(CAST(hash(b.desk, {day_salt}) % 2001 AS INTEGER) - 1000) / 1000.0"
    return f"""
        WITH numbered AS (
            SELECT
                i,
                CAST(floor(nb.n * pow((i + 0.5) / {total_rows}, 1.6)) AS INTEGER) AS book_idx,
                {u[0]} AS u_class, {u[1]} AS u_rf, {u[2]} AS u_measure, {u[3]} AS u_trade,
                {u[4]} AS u_size, {u[5]} AS u_sign, {u[6]} AS u_cross
            FROM range({first_row}, {last_row}) t(i), (SELECT count(*) AS n FROM frtb_books) nb
        ),
        classed AS (
            SELECT
                n.*, b.legal_entity, b.region, b.business_line, b.desk, b.book,
                -- Most of a book's risk is in its own class, with some FX and GIRR on every desk.
                CASE WHEN u_class < 0.80 THEN b.risk_class WHEN u_class < 0.92 THEN 'FX' ELSE 'GIRR' END AS risk_class,
                {desk_move} AS desk_move
            FROM numbered n JOIN frtb_books b USING (book_idx)
        ),
        keyed AS (
            SELECT c.*, CAST(floor(s.n * pow(c.u_rf, 1.5)) AS INTEGER) AS rf_idx,
                (CASE WHEN c.u_sign < 0.5 + 0.2 * (CAST(hash(c.book) % 3 AS INTEGER) - 1) THEN 1 ELSE -1 END)
                * exp(4 + 9 * c.u_size)
                * (1 + 0.03 * {day_move} + 0.05 * c.desk_move) AS amount
            FROM classed c JOIN frtb_class_sizes s USING (risk_class)
        )
        SELECT
            k.legal_entity, k.region, k.business_line, k.desk, k.book,
            'T' || k.book_idx || '-' || CAST(floor(pow(k.u_trade, 2) * greatest({total_rows} / 2000, 50)) AS BIGINT)
                AS trade_id,
            k.risk_class,
            CASE WHEN k.u_measure < 0.80 THEN 'delta' WHEN k.u_measure < 0.95 THEN 'vega' ELSE 'curvature' END
                AS risk_measure,
            rf.bucket, rf.risk_factor, rf.tenor,
            round(k.amount, 2) AS sensitivity,
            CAST(rf.risk_weight AS DOUBLE) AS risk_weight,
            round(k.amount * rf.risk_weight, 2) AS weighted_sensitivity
        FROM keyed k JOIN frtb_risk_factors rf USING (risk_class, rf_idx)
        ORDER BY k.i
    """


def _literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    return repr(value)


def _create_lookup(conn: duckdb.DuckDBPyConnection, name: str, columns: str, rows: list[tuple[Any, ...]]) -> None:
    values = ", ".join("(" + ", ".join(_literal(v) for v in row) + ")" for row in rows)
    conn.execute(f"CREATE OR REPLACE TABLE {name} AS SELECT * FROM (VALUES {values}) t({columns})")


def _register_lookups(conn: duckdb.DuckDBPyConnection) -> None:
    _create_lookup(
        conn, "frtb_books", "book_idx, legal_entity, region, business_line, desk, book, risk_class", books()
    )
    _create_lookup(
        conn, "frtb_risk_factors", "risk_class, rf_idx, bucket, risk_factor, tenor, risk_weight", risk_factors()
    )
    conn.execute(
        "CREATE OR REPLACE TABLE frtb_class_sizes AS "
        "SELECT risk_class, count(*) AS n FROM frtb_risk_factors GROUP BY risk_class"
    )


def _write_file(conn: duckdb.DuckDBPyConnection, sql: str, target: Path) -> None:
    path = str(target).replace("'", "''")
    conn.cursor().execute(f"COPY ({sql}) TO '{path}' (FORMAT parquet, COMPRESSION zstd)")


def generate(
    out_dir: str | Path,
    rows_per_date: int = 200_000,
    dates: int = 5,
    start: dt.date = dt.date(2026, 1, 5),
    rows_per_file: int = 5_000_000,
    seed: int = 1,
    workers: int | None = None,
) -> Path:
    """Write the dataset under ``out_dir`` and return the dataset directory."""
    if rows_per_date < 1 or dates < 1 or rows_per_file < 1:
        raise ValueError("rows_per_date, dates and rows_per_file must be positive")
    conn = duckdb.connect()
    conn.execute("SET enable_progress_bar = false")
    _register_lookups(conn)
    root = Path(out_dir) / DATASET_ID
    jobs = []
    for day_number, day in enumerate(business_dates(start, dates)):
        day_dir = root / f"cob={day.isoformat()}"
        day_dir.mkdir(parents=True, exist_ok=True)
        for part, first_row in enumerate(range(0, rows_per_date, rows_per_file)):
            last_row = min(first_row + rows_per_file, rows_per_date)
            sql = rows_sql(first_row, last_row, rows_per_date, day_number, seed)
            jobs.append((sql, day_dir / f"part-{part:04d}.parquet"))
    # Writing one file is mostly single threaded, so write several at a time.
    with ThreadPoolExecutor(max_workers=workers or os.cpu_count() or 1) as pool:
        list(pool.map(lambda job: _write_file(conn, *job), jobs))
    return root


def has_data(out_dir: str | Path) -> bool:
    """True if ``out_dir`` already holds a generated dataset."""
    return any((Path(out_dir) / DATASET_ID).glob("cob=*/*.parquet"))
