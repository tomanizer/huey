#!/usr/bin/env python3
"""Cold and warm latency of pivot queries on the synthetic FRTB dataset.

Generate the data first, then run from the repo root::

    PYTHONPATH=. python -m server demo --out /data/frtb --rows-per-date 100000000 --dates 5 --generate-only
    PYTHONPATH=. python scripts/frtb_benchmark.py --data /data/frtb --output-dir artifacts/benchmarks/frtb

For each query a new server process is started, so nothing is held in the
process: this first request is the *cold* number. With ``--drop-page-cache``
(Linux, root) the OS file cache is emptied as well, so the cold request also
reads from disk. The same query is then repeated on that server for the
*warm* numbers. The query result cache is off, so every request runs in DuckDB.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import duckdb

DATASET_ID = "frtb_sensitivities"
MEASURE = {"field": "weighted_sensitivity", "aggregation": "sum", "alias": "weighted_sensitivity"}


def _cells(rows: list[str], columns: list[str], filters: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "axes": {
            "rows": [{"field": name} for name in rows],
            "columns": [{"field": name} for name in columns],
            "measures": [MEASURE],
        },
        "filters": filters or [],
    }


def _include(field: str, *values: str) -> dict[str, Any]:
    return {"field": field, "operator": "include", "values": list(values)}


def workloads(dates: list[str]) -> list[dict[str, Any]]:
    """Queries a risk manager's pivot session would send, as (name, endpoint, body)."""
    latest = {"type": "single", "date": dates[-1]}
    week = {"type": "range", "start": dates[max(0, len(dates) - 5)], "end": dates[-1]}
    every = {"type": "range", "start": dates[0], "end": dates[-1]}
    specs = [
        ("Desk by risk class, one date", "cells", _cells(["desk"], ["risk_class"]), latest),
        ("Book by risk class, one desk, one date", "cells",
         _cells(["book"], ["risk_class"], [_include("desk", "G10 Rates")]), latest),
        ("Bucket by tenor, GIRR, one date", "cells",
         _cells(["bucket"], ["tenor"], [_include("risk_class", "GIRR")]), latest),
        ("Risk factor, one book, one date", "cells",
         _cells(["risk_factor"], [], [_include("book", "IC-EMEA-01")]), latest),
        ("Desk and book by risk class and measure, one date", "cells",
         _cells(["desk", "book"], ["risk_class", "risk_measure"]), latest),
        ("Row headers: 50 trades of one book, one date", "tuples",
         {"fields": [{"field": "trade_id"}], "filters": [_include("book", "IC-EMEA-01")],
          "paging": {"limit": 50, "offset": 0}}, latest),
        ("Filter list: risk factors matching 'ISSUER 01'", "members",
         {"field": "risk_factor", "search": "ISSUER 01", "paging": {"limit": 100, "offset": 0}}, latest),
        ("Desk by date, last 5 dates", "cells", _cells(["desk"], ["cob"]), week),
        ("Risk class by date, all dates", "cells", _cells(["risk_class"], ["cob"]), every),
    ]
    return [
        {"name": name, "path": f"/api/v1/datasets/{DATASET_ID}/query/{endpoint}", "body": {**body, "date_range": dr}}
        for name, endpoint, body, dr in specs
    ]


def post(base_url: str, workload: dict[str, Any], timeout: float) -> float:
    """Send one request and return its latency in milliseconds."""
    request = urllib.request.Request(
        base_url + workload["path"],
        data=json.dumps(workload["body"]).encode(),
        headers={"Content-Type": "application/json"},
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            response.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"{workload['name']}: HTTP {exc.code} {exc.read()[:300]!r}") from exc
    return (time.perf_counter() - started) * 1000.0


def percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round((len(ordered) - 1) * q))]


def start_server(data: Path, port: int) -> subprocess.Popen:
    process = subprocess.Popen(
        [sys.executable, "-m", "server", "serve", str(data), "--no-ui", "--port", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/datasets", timeout=2):
                return process
        except OSError:
            if process.poll() is not None:
                break
            time.sleep(0.2)
    process.kill()
    raise RuntimeError("server did not start")


def drop_page_cache() -> bool:
    try:
        os.sync()
        Path("/proc/sys/vm/drop_caches").write_text("3\n")
        return True
    except OSError:
        return False


def data_stats(data: Path) -> dict[str, Any]:
    files = sorted((data / DATASET_ID).glob("cob=*/*.parquet"))
    dates = sorted({f.parent.name.split("=", 1)[1] for f in files})
    latest = [str(f) for f in files if f.parent.name.endswith(dates[-1])]
    rows_latest = duckdb.sql(f"SELECT count(*) FROM read_parquet({latest!r})").fetchone()[0]
    return {
        "dates": dates,
        "files": len(files),
        "bytes_on_disk": sum(f.stat().st_size for f in files),
        "bytes_latest_date": sum(Path(f).stat().st_size for f in latest),
        "rows_latest_date": rows_latest,
    }


def measure(data: Path, workload: dict[str, Any], port: int, repeats: int, drop: bool, timeout: float) -> dict:
    dropped = drop_page_cache() if drop else False
    server = start_server(data, port)
    try:
        base_url = f"http://127.0.0.1:{port}"
        cold = post(base_url, workload, timeout)
        warm = [post(base_url, workload, timeout) for _ in range(repeats)]
    finally:
        server.terminate()
        server.wait()
    return {
        "name": workload["name"],
        "cold_ms": cold,
        "page_cache_dropped": dropped,
        "warm_p50_ms": statistics.median(warm),
        "warm_p95_ms": percentile(warm, 0.95),
        "warm_max_ms": max(warm),
    }


def measure_concurrent(data: Path, mix: list[dict[str, Any]], port: int, users: int, rounds: int, timeout: float) -> dict:
    """Warm latency with ``users`` clients, each running the one-date queries in turn."""
    server = start_server(data, port)
    try:
        base_url = f"http://127.0.0.1:{port}"
        for workload in mix:
            post(base_url, workload, timeout)

        def session(_: int) -> list[float]:
            return [post(base_url, workload, timeout) for _ in range(rounds) for workload in mix]

        started = time.perf_counter()
        with ThreadPoolExecutor(max_workers=users) as pool:
            latencies = [ms for result in pool.map(session, range(users)) for ms in result]
        elapsed = time.perf_counter() - started
    finally:
        server.terminate()
        server.wait()
    return {
        "users": users,
        "requests": len(latencies),
        "p50_ms": statistics.median(latencies),
        "p95_ms": percentile(latencies, 0.95),
        "requests_per_second": len(latencies) / elapsed,
    }


def to_markdown(report: dict[str, Any]) -> str:
    stats, machine = report["data"], report["machine"]
    lines = [
        "# FRTB benchmark",
        "",
        f"- Data: {stats['rows_latest_date']:,} rows per date, {len(stats['dates'])} dates, "
        f"{stats['files']} files, {stats['bytes_on_disk'] / 1e9:.1f} GB on disk "
        f"({stats['bytes_latest_date'] / 1e9:.2f} GB per date, zstd parquet)",
        f"- Machine: {machine['cpu_count']} CPUs, {machine['memory_gb']:.0f} GB RAM, {machine['platform']}",
        f"- Cold: first request to a new server process, OS file cache "
        f"{'emptied' if report['page_cache_dropped'] else 'not emptied'}",
        f"- Warm: {report['repeats']} repeats of the same request, one at a time, result cache off",
        "",
        "| Query | Cold ms | Warm p50 ms | Warm p95 ms |",
        "|---|---:|---:|---:|",
    ]
    lines += [
        f"| {r['name']} | {r['cold_ms']:,.0f} | {r['warm_p50_ms']:,.0f} | {r['warm_p95_ms']:,.0f} |"
        for r in report["results"]
    ]
    concurrent = report.get("concurrent")
    if concurrent:
        lines += [
            "",
            f"With {concurrent['users']} concurrent users running the one-date queries "
            f"({concurrent['requests']} requests): p50 {concurrent['p50_ms']:,.0f} ms, "
            f"p95 {concurrent['p95_ms']:,.0f} ms, {concurrent['requests_per_second']:.1f} requests per second.",
        ]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--data", required=True, help="Directory written by `python -m server demo --out`")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--repeats", type=int, default=20, help="Warm requests per query (default: 20)")
    parser.add_argument("--users", type=int, default=4, help="Concurrent users; 0 skips that run (default: 4)")
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument("--drop-page-cache", action="store_true", help="Empty the OS file cache before each query")
    parser.add_argument("--output-dir", default="artifacts/benchmarks/frtb")
    args = parser.parse_args()

    data = Path(args.data)
    stats = data_stats(data)
    results = []
    for workload in workloads(stats["dates"]):
        result = measure(data, workload, args.port, args.repeats, args.drop_page_cache, args.timeout)
        print(f"{result['name']}: cold {result['cold_ms']:.0f} ms, warm p95 {result['warm_p95_ms']:.0f} ms", flush=True)
        results.append(result)
    report = {
        "data": stats,
        "machine": {
            "cpu_count": os.cpu_count(),
            "memory_gb": os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1e9,
            "platform": platform.platform(),
            "duckdb": duckdb.__version__,
        },
        "repeats": args.repeats,
        "page_cache_dropped": all(r["page_cache_dropped"] for r in results),
        "results": results,
    }
    if args.users > 0:
        mix = [w for w in workloads(stats["dates"]) if w["body"]["date_range"]["type"] == "single"]
        report["concurrent"] = measure_concurrent(data, mix, args.port, args.users, 3, args.timeout)

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "frtb-benchmark.json").write_text(json.dumps(report, indent=2))
    (output_dir / "frtb-benchmark.md").write_text(to_markdown(report))
    print(to_markdown(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
