# Backend performance benchmarks

## One-command runner

```bash
python scripts/backend_benchmark_runner.py \
  --base-url http://127.0.0.1:8000 \
  --output-dir artifacts/benchmarks/latest
```

This runs benchmark workloads for:
- `POST /api/v1/datasets/{dataset_id}/query/tuples`
- `POST /api/v1/datasets/{dataset_id}/query/cells`
- `POST /api/v1/datasets/{dataset_id}/query/picklist`
- `POST /api/v1/exports`

Outputs:
- `benchmark-report.json` (machine-readable full report)
- `benchmark-report.csv` (tabular KPIs)
- `benchmark-summary.md` (human summary)

## KPI definitions

- **p50/p95/p99 latency**: request duration percentiles in milliseconds.
- **throughput (rps)**: total requests per endpoint divided by run duration.
- **bytes scanned**: aggregated `x-bytes-scanned` response header when provided.
- **peak RSS**: runner process max resident memory (KB).
- **spill volume**: aggregated `x-spill-bytes` response header when provided.
- **timeout/error rate**: `(timeouts + errors) / total requests`.

Thresholds are configured in `server/benchmarks/thresholds.json`.
Current mode is `warn` to support non-blocking trend tracking.

## Synthetic data guidance (50GB/date target)

1. Start with small fixtures to validate correctness and artifact generation.
2. Scale rows to hit approximately 50GB per date partition while keeping the same field cardinality shape as production.
3. Keep at least one high-cardinality dimension (for tuples/picklist) and one heavy aggregation workload (for cells/export).
4. Run the same benchmark command with fixed `--workers` and `--requests-per-endpoint` for comparable trend lines.

`trades_v1` is the default sample dataset used by existing backend tests. For larger-scale runs, point `--dataset-id` to your synthetic 50GB/date dataset. `python -m server demo --generate-only` writes one of any size; see the FRTB benchmark below.

## FRTB benchmark (cold and warm)

`scripts/frtb_benchmark.py` measures the queries of a pivot session on the synthetic FRTB sensitivities dataset (see "Demo dataset" in `docs/server/README.md`). It starts the server itself.

```bash
PYTHONPATH=. python -m server demo --out /data/frtb --rows-per-date 100000000 --dates 5 --generate-only
PYTHONPATH=. python scripts/frtb_benchmark.py --data /data/frtb --drop-page-cache
```

- **Cold**: the first request to a new server process. With `--drop-page-cache` (Linux, root) the OS file cache is emptied first, so the request reads from disk.
- **Warm**: the same request repeated on that server, one at a time. The result cache is off, so every request runs in DuckDB.
- **Concurrent**: `--users N` clients (default 4) each run the one-date queries in turn.
- Output: `frtb-benchmark.json` and `frtb-benchmark.md` in `--output-dir` (default `artifacts/benchmarks/frtb`).

### Results, December 2026

Machine: 4 CPUs, 16 GB RAM, local disk, DuckDB threads at the default (4). Times are in milliseconds. Local files only: object storage was not measured.

**100 million rows per date, 5 dates (1.4 GB per date on disk, 7.1 GB in total)**

| Query | Cold | Warm p50 | Warm p95 |
|---|---:|---:|---:|
| Desk by risk class, one date | 1,646 | 1,055 | 1,306 |
| Book by risk class, one desk, one date | 297 | 231 | 244 |
| Bucket by tenor, GIRR, one date | 1,712 | 1,439 | 1,648 |
| Risk factor, one book, one date | 54 | 34 | 36 |
| Desk and book by risk class and measure, one date | 2,376 | 1,867 | 2,258 |
| Row headers: 50 trades of one book, one date | 33 | 15 | 17 |
| Filter list: risk factors matching a search | 47 | 17 | 19 |
| Desk by date, 5 dates (500M rows) | 5,752 | 3,815 | 4,461 |
| Risk class by date, 5 dates (500M rows) | 4,958 | 4,115 | 4,604 |

With 4 concurrent users on the one-date queries: p50 941 ms, p95 6,083 ms, 1.8 requests per second.

**1 billion rows in one date (14.9 GB on disk, about the size of RAM)**

| Query | Cold | Warm p50 | Warm p95 |
|---|---:|---:|---:|
| Desk by risk class | 11,185 | 8,234 | 8,368 |
| Book by risk class, one desk | 2,251 | 1,947 | 2,045 |
| Bucket by tenor, GIRR | 18,374 | 12,644 | 13,814 |
| Risk factor, one book | 258 | 222 | 267 |
| Desk and book by risk class and measure | 19,171 | 15,663 | 15,893 |
| Row headers: 50 trades of one book | 135 | 95 | 101 |
| Filter list: risk factors matching a search | 224 | 112 | 113 |

Warm numbers at this size are from 3 repeats.

### What the numbers say

- **Whole-date aggregates scale with rows.** A full scan aggregates about 100 to 130 million rows per second on 4 cores. Ten times the rows takes about eight times as long.
- **Selective queries stay fast.** The data is clustered by book, so a filter on one book or desk skips most row groups: 0.2 s for one book out of a billion rows. Data that is not clustered by the filtered column will not see this.
- **Cold is close to warm.** The work is CPU bound. Reading from local disk adds 20 to 50 percent to the first request.
- **A 50 GB date is not interactive on this machine.** At about 15 bytes per row, 50 GB is over 3 billion rows, so a whole-date pivot would take around 30 seconds on 4 cores. Getting that under a few seconds needs more cores, a pre-aggregated rollup, or both.
- **Each cells request still runs three scans**: one per axis for the headers and totals, and one for the aggregate. The two header scans read one column each and cost about a third of the request for an unfiltered pivot.

This benchmark found that the cells query scanned the source once more for each axis even when the requested window held the whole axis. With that removed, the one-date pivots at 100 million rows went from 2.5 s to 1.1 s (desk by risk class), 2.0 s to 0.23 s (book by risk class for one desk) and 5.3 s to 1.4 s (bucket by tenor).

## Baseline tracking

- Initial baseline placeholder: `server/benchmarks/baseline_metrics.json`
- Nightly snapshots: workflow artifact `backend-benchmark-artifacts`
