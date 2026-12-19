# QueryService Backend Documentation

This documentation set covers the Huey backend service (`server/`), called **QueryService**. It is the API layer used by the frontend (or other clients) to fetch schema metadata, run OLAP-style queries, and generate exports.

## Documentation Map

- [API Reference](./api-reference.md)
- [Configuration Reference](./configuration-reference.md)
- [Troubleshooting and FAQ](./troubleshooting.md)
- [Architecture Walkthrough](../../server/docs/architecture.md)

## 1. Overview and Description

QueryService is a Python FastAPI service that runs analytical SQL against DuckDB and exposes HTTP endpoints for:

- Dataset discovery (`/api/v1/datasets`, `/api/v1/datasets/{dataset_id}`)
- Dataset schema discovery (`/api/v1/datasets/{dataset_id}/schema`)
- Distinct tuples, picklists, and aggregated cells (`/api/v1/datasets/{dataset_id}/query/*`)
- Async export jobs (submit via `/api/v1/datasets/{dataset_id}/exports`, then poll/list under `/api/v1/exports*`) with durable job state in SQLite
- Health probes (`/health/*`)

In the Huey architecture, this service is the backend execution layer behind the frontend query UI.

## 2. Purpose and Use Cases

Primary problems this service solves:

- Centralized query execution over configured datasets
- Safe, schema-aware SQL generation for frontend-driven analytics
- Async export generation for large result sets
- Standardized machine-readable error responses for integration

Typical users:

- Frontend/client engineers integrating analytics calls
- Backend/integration engineers consuming APIs from other services
- Ops/SRE teams deploying and operating the service

Typical workflows:

1. Discover datasets with `GET /api/v1/datasets` and inspect metadata with `GET /api/v1/datasets/{dataset_id}`.
2. Fetch the lightweight field list with `GET /api/v1/datasets/{dataset_id}/schema`.
3. Build interactive queries with `POST /api/v1/datasets/{dataset_id}/query/tuples`, `POST /api/v1/datasets/{dataset_id}/query/cells`, `POST /api/v1/datasets/{dataset_id}/query/members`.
4. Trigger async export with `POST /api/v1/datasets/{dataset_id}/exports`, poll with `GET /api/v1/exports/{export_id}`, then download from `GET /api/v1/exports/{export_id}/file`.

## 3. Installation and Setup

### Prerequisites

- Python `3.11+` (enforced at runtime)
- `pip`
- Optional: Docker
- Optional for S3 partition execution: AWS credentials + network access to S3

### Local setup

From repo root:

```bash
python3 -m venv .venv-server
./.venv-server/bin/pip install -r server/requirements.txt
```

Dataset configuration defaults to [`server/datasets_config/datasets.yaml`](../../server/datasets_config/datasets.yaml). Override via `QUERYSERVICE_DATASETS_CONFIG_PATH`.

Environment variables are loaded from `.env` in the working directory (optional).

For all environment variables and defaults, see [Configuration Reference](./configuration-reference.md).

### Generating dataset config from parquet files

Instead of writing `datasets.yaml` by hand, infer it from the files:

```bash
PYTHONPATH=. ./.venv-server/bin/python -m server inspect s3://bucket/risk/ > datasets.yaml
```

Each argument is a parquet file, a glob, or a directory/prefix (local or `s3://`, `https://`, ...). The command reads only file listings and one parquet footer per dataset.

- **Datasets**: the directories between the root and the first hive segment (`key=value`) name the dataset. `risk/trades/date=2026-03-01/x.parquet` is dataset `trades`; `risk/date=.../x.parquet` is one dataset named `risk`.
- **Field types**: taken from the last file in path order (the latest partition for ISO-dated layouts). Nested and binary columns are skipped and listed in the dataset `description`.
- **Roles**: floats and decimals are measures. Integers are measures unless the name ends in an identifier or calendar token (`id`, `code`, `key`, `year`, ...). Everything else, including hive keys, is a dimension.
- **Time filter**: a date/timestamp-typed hive key, otherwise a date/timestamp column with a date-like name (`date`, `cob`, `business_date`, `trade_date`, ...). Non-ISO keys such as `cob=20260301` get no time filter.

Review the output before use: roles and the time filter are heuristics. For `s3://` URIs the command tries the standard AWS credential chain.

### Local development vs production

- Local dev defaults to in-memory DuckDB when `QUERYSERVICE_DATA_DIR` is unset.
- Production should set explicit persistent paths for:
  - `QUERYSERVICE_DATA_DIR` (if you need persistent DuckDB database file)
  - `QUERYSERVICE_EXPORT_OUTPUT_DIR`
  - `QUERYSERVICE_EXPORT_DB_PATH`

## 4. Running the Server

### Serving parquet files without config

```bash
PYTHONPATH=. ./.venv-server/bin/python -m server serve /data/risk/
PYTHONPATH=. ./.venv-server/bin/python -m server serve s3://bucket/risk/ --host 0.0.0.0 --port 8000
```

`serve` infers datasets from the given files, globs or directories/prefixes (same rules as `inspect` above), prints what it found, and starts the API. No `datasets.yaml` is needed and the bundled example YAML is not loaded.

If the frontend has been built (`npm ci && npm run build`, which writes `dist/`), `serve` also hosts the pivot UI at `/`:

- The served datasets are listed in the **Datasources** tab at startup; no "Remote dataset" dialog is needed.
- A dataset with a date dimension opens scoped to its latest date. The **Date** control in the toolbar changes the date, sets a range (second field), or queries all dates (clear both).
- **Compare two dates**: with a single date set, the **vs** field takes a second date. Every measure with a numeric result then shows three columns: its value on the date, its value on the comparison date, and the change. Rows that exist on only one of the dates are kept. The comparison is off for a date range.
- The date scope is part of the page URL, so a copied link reopens the same dataset, query and date.
- The UI starts without waiting for DuckDB-WASM, which is loaded from a CDN. If the CDN is unreachable, served datasets still work; only local file loading is unavailable. The icon font is bundled.

Use `--ui-dir DIR` to serve a build from elsewhere, or `--no-ui` for the API only. Outside `serve`, set `QUERYSERVICE_UI_DIR`. The Docker image builds the frontend and serves it by default.

- **Overrides**: `--config datasets.yaml` overlays YAML entries on inferred ones by `dataset_id`. YAML keys win, so an entry with only `dataset_id` and `display_name` renames a dataset and keeps its inferred fields and source. YAML-only datasets are added.
- **Refresh**: inference is re-run every `QUERYSERVICE_SCHEMA_CACHE_TTL_SECONDS`, so new partitions and columns appear without a restart. If a refresh fails, the previous datasets stay available.
- **Date ranges**: a single-date request on an inferred dataset whose first hive key is the date column reads only that date directory (inference records this as `date_directories: true` on the source; a YAML source can set it too when every file sits under `<glob base>/<date column>=<date>/`). A date with no partition returns `404 PARTITION_NOT_FOUND`. Range requests scan the dataset glob and rely on DuckDB partition pruning, so gaps in the range are fine.
- **Datasets without a date column** are queried without `date_range`.
- **Binding**: the default host is `127.0.0.1`. Authentication is off unless configured, so set `QUERYSERVICE_AUTH_ENABLED` and `QUERYSERVICE_API_KEYS` before binding to `0.0.0.0`.
- **Remote storage**: the `httpfs` extension is installed only when a source is remote, so serving a local folder works offline.

The same behaviour is available without the command by setting `QUERYSERVICE_SOURCES` (comma-separated or JSON array) and starting the app as below.

### Demo dataset

```bash
PYTHONPATH=. ./.venv-server/bin/python -m server demo
```

`demo` writes a synthetic FRTB-shaped sensitivities dataset and serves it the same way as `serve` (same `--host`, `--port`, `--ui-dir`, `--no-ui` options).

- **Shape**: one row is the sensitivity of one trade to one risk factor on one date. Columns are `legal_entity`, `region`, `business_line`, `desk`, `book`, `trade_id`, `risk_class` (GIRR, CSR, EQ, COMM, FX), `risk_measure`, `bucket`, `risk_factor`, `tenor`, `sensitivity`, `risk_weight` and `weighted_sensitivity`, partitioned by `cob` (weekdays only).
- **Size**: `--rows-per-date` (default 200,000) and `--dates` (default 5). About 14 bytes per row on disk.
- **Location**: `--out DIR`, default `huey-frtb-demo` in the system temp directory. If the directory already holds the dataset, it is served as it is and nothing is written.
- **`--generate-only`** writes the data and exits.
- A row keeps its trade and risk factor from one date to the next and only the sensitivity moves, so day-over-day comparisons give small, plausible differences.
- Buckets and risk weights are indicative and the values are random. Do not read the totals as capital numbers.

### Development

From repo root:

```bash
./.venv-server/bin/uvicorn server.main:app --host 0.0.0.0 --port 8000
```

Or:

```bash
PYTHONPATH=. ./.venv-server/bin/python -m server.main
```

### Production

Container option:

```bash
docker build -f server/Dockerfile -t query-service .
docker run -p 8000:8000 \
  -e UVICORN_WORKERS=1 \
  query-service
```

Non-container option (example process manager pattern):

```bash
PYTHONPATH=. ./.venv-server/bin/uvicorn server.main:app --host 0.0.0.0 --port 8000 --workers 1
```

### Network and ports

- Default bind host: `0.0.0.0`
- Default port: `8000`
- CORS is controlled by `QUERYSERVICE_CORS_ORIGINS`

## 5. Usage and Integration Guide

### Authentication model

- Auth is disabled by default (`QUERYSERVICE_AUTH_ENABLED=false`)
- When enabled, clients must send `X-API-Key`
- Health endpoints remain accessible without API key

### Request and response metadata

- `X-Request-ID` can be supplied by clients and is echoed back in responses.
- `X-Client-Version` can be supplied by clients and is included in server logs.
- API responses include `X-API-Version: 1`.
- When rate limiting is enabled, API responses include `X-RateLimit-*` headers, and `429` responses include `Retry-After`.

### Request conventions

- Query requests include the dataset in the URL path; export submission uses `POST /api/v1/datasets/{dataset_id}/exports` with a body containing `date_range` and `query`
- `date_range` supports:
  - `{"type": "single", "date": "YYYY-MM-DD"}`
  - `{"type": "range", "start": "YYYY-MM-DD", "end": "YYYY-MM-DD"}`
- Date parsing is strict (real calendar dates only)

### Error handling conventions

Domain + validation errors use this envelope:

```json
{
  "code": "DATASET_NOT_FOUND",
  "message": "Dataset not found: trades_v1",
  "request_id": "...",
  "details": {"dataset_id": "trades_v1"}
}
```

Important API error codes:

- `DATASET_NOT_FOUND` (`404`)
- `DATASET_UNAVAILABLE` (`409`)
- `EXPORT_NOT_FOUND` (`404`)
- `EXPORT_NOT_READY` (`409`)
- `EXPORT_FILE_NOT_FOUND` (`404`)
- `TOO_MANY_EXPORTS` (`429`)
- `VALIDATION_ERROR` (`422`)
- `INTERNAL_ERROR` (`500`)

Notes:

- Auth failures return `401` using FastAPI `HTTPException` shape (`{"detail": ...}`)
- If rate limiting is enabled, `429` responses include `Retry-After`

## 6. API Documentation

See [API Reference](./api-reference.md) for full endpoint-by-endpoint request/response schemas, status codes, and examples.

Built-in interactive docs:

- `/api/v1/docs` (Swagger UI)
- `/api/v1/redoc`
- `/api/v1/openapi.json`

## 7. Examples and Recipes

### Recipe: start service + run a schema/query/export flow

Start service:

```bash
./.venv-server/bin/uvicorn server.main:app --host 0.0.0.0 --port 8000
```

Check schema:

```bash
curl 'http://localhost:8000/api/v1/datasets'
curl 'http://localhost:8000/api/v1/datasets/trades_v1'
curl 'http://localhost:8000/api/v1/datasets/trades_v1/schema'
```

Run tuples query:

```bash
curl -X POST 'http://localhost:8000/api/v1/datasets/trades_v1/query/tuples' \
  -H 'Content-Type: application/json' \
  -d '{
    "date_range": {"type": "single", "date": "2026-03-01"},
    "fields": [{"field": "symbol", "sort": "ASC"}],
    "paging": {"limit": 10, "offset": 0}
  }'
```

Create export (default format is parquet):

```bash
curl -X POST 'http://localhost:8000/api/v1/datasets/trades_v1/exports' \
  -H 'Content-Type: application/json' \
  -d '{
    "date_range": {"type": "single", "date": "2026-03-01"},
    "query": {
      "axes": {
        "rows": [{"field": "symbol"}],
        "measures": [{"field": "volume", "aggregation": "sum", "alias": "total_volume"}]
      },
      "max_rows": 1000
    }
  }'
```

Poll + download:

```bash
curl 'http://localhost:8000/api/v1/exports/<export_id>'
curl -OJ 'http://localhost:8000/api/v1/exports/<export_id>/file'
```

### Example environment profiles

Local:

```env
QUERYSERVICE_LOG_LEVEL=INFO
QUERYSERVICE_LOG_FORMAT=text
QUERYSERVICE_SEED_SAMPLE_DATA=true
```

Staging:

```env
QUERYSERVICE_LOG_FORMAT=json
QUERYSERVICE_AUTH_ENABLED=true
QUERYSERVICE_API_KEYS=staging-key-1,staging-key-2
QUERYSERVICE_RATE_LIMIT_ENABLED=true
QUERYSERVICE_DATA_DIR=/var/lib/queryservice/query.duckdb
QUERYSERVICE_EXPORT_OUTPUT_DIR=/var/lib/queryservice/exports
QUERYSERVICE_EXPORT_DB_PATH=/var/lib/queryservice/exports/jobs.db
```

Production baseline:

```env
QUERYSERVICE_LOG_FORMAT=json
QUERYSERVICE_AUTH_ENABLED=true
QUERYSERVICE_RATE_LIMIT_ENABLED=true
QUERYSERVICE_DUCKDB_THREADS=4
QUERYSERVICE_DUCKDB_MEMORY_LIMIT=8GB
QUERYSERVICE_DUCKDB_TEMP_DIRECTORY=/tmp/huey-duckdb-tmp
QUERYSERVICE_EXPORT_OUTPUT_DIR=/srv/queryservice/exports
QUERYSERVICE_EXPORT_DB_PATH=/srv/queryservice/exports/jobs.db
```

### Query cache tuning presets

Query caching is disabled by default. When enabled, the cache uses a weighted in-memory LRU (L1) with an optional SQLite-backed overflow (L2). The table below shows three practical starting points:

#### Very low memory (≤ 512 MB total process)

Use a small L1, rely on L2 for spillover, and disable cells caching. Raise the admission threshold to avoid caching results from fast queries that don't benefit.

```env
QUERYSERVICE_CACHE_ENABLED=true
QUERYSERVICE_CACHE_MAX_BYTES=8388608          # 8 MB L1
QUERYSERVICE_CACHE_MAX_ITEM_BYTES=524288      # 512 KB max per item
QUERYSERVICE_CACHE_TTL_SECONDS=60
QUERYSERVICE_CACHE_ADMISSION_MIN_DURATION_MS=50
QUERYSERVICE_CACHE_SQLITE_PATH=/tmp/huey-cache/l2.db
QUERYSERVICE_CACHE_SQLITE_MAX_BYTES=67108864  # 64 MB L2
QUERYSERVICE_DUCKDB_THREADS=1
QUERYSERVICE_DUCKDB_MEMORY_LIMIT=256MB
QUERYSERVICE_MAX_CONCURRENT_QUERIES=2
QUERYSERVICE_MAX_QUERY_QUEUE_DEPTH=4
```

#### Default balanced (1–4 GB available)

Suitable for most deployments. L1 holds frequent hot results; L2 extends cache lifetime to disk.

```env
QUERYSERVICE_CACHE_ENABLED=true
QUERYSERVICE_CACHE_MAX_BYTES=67108864         # 64 MB L1 (default)
QUERYSERVICE_CACHE_MAX_ITEM_BYTES=1048576     # 1 MB max per item (default)
QUERYSERVICE_CACHE_TTL_SECONDS=120            # 2 min TTL (default)
QUERYSERVICE_CACHE_ADMISSION_MIN_DURATION_MS=0
QUERYSERVICE_CACHE_SQLITE_PATH=/tmp/huey-cache/l2.db
QUERYSERVICE_CACHE_SQLITE_MAX_BYTES=268435456 # 256 MB L2 (default)
```

#### High-throughput (8+ GB available, many concurrent users)

Increase L1 budget, use a longer TTL, and raise concurrency to maximize hit rate for repeated analytics patterns.

```env
QUERYSERVICE_CACHE_ENABLED=true
QUERYSERVICE_CACHE_MAX_BYTES=536870912        # 512 MB L1
QUERYSERVICE_CACHE_MAX_ITEM_BYTES=4194304     # 4 MB max per item
QUERYSERVICE_CACHE_TTL_SECONDS=300            # 5 min TTL
QUERYSERVICE_CACHE_ADMISSION_MIN_DURATION_MS=0
QUERYSERVICE_CACHE_SQLITE_PATH=/var/lib/queryservice/cache/l2.db
QUERYSERVICE_CACHE_SQLITE_MAX_BYTES=2147483648  # 2 GB L2
QUERYSERVICE_DUCKDB_THREADS=8
QUERYSERVICE_DUCKDB_MEMORY_LIMIT=16GB
QUERYSERVICE_MAX_CONCURRENT_QUERIES=16
```

> **Note:** `QUERYSERVICE_CACHE_MAX_ITEM_BYTES` applies a per-item size cap. Items larger than this cap are never stored in L1 even if the total L1 budget would allow it. For cells queries, the effective cap is halved automatically (see architecture docs).

## 8. Operational Considerations

### Logging and monitoring

- JSON/text logging controlled by `QUERYSERVICE_LOG_FORMAT`
- Access logs include method/path/status/duration
- Query logs include endpoint-level timing and row counts
- Correlation IDs are supported through `X-Request-ID`

### Health checks

- `GET /health/liveness`: process is up
- `GET /health/readiness`: backend ready (DuckDB health check)

### Scaling and performance

- DuckDB tuning settings:
  - `QUERYSERVICE_DUCKDB_THREADS`
  - `QUERYSERVICE_DUCKDB_MEMORY_LIMIT`
  - `QUERYSERVICE_DUCKDB_TEMP_DIRECTORY`
  - `QUERYSERVICE_DUCKDB_ENABLE_OBJECT_CACHE`
- Keep total execution threads aligned with available CPU when using multiple workers
- Export capacity is bounded by `QUERYSERVICE_EXPORT_MAX_CONCURRENT`

### Backup/restore and retention

- Export job metadata is in SQLite (`QUERYSERVICE_EXPORT_DB_PATH`)
- Export artifacts are files in `QUERYSERVICE_EXPORT_OUTPUT_DIR`
- Completed/failed exports are marked expired and cleaned up after `QUERYSERVICE_EXPORT_TTL_SECONDS`
- If retention/compliance is strict, run external backup/retention controls on these paths

### Migrations

- No dedicated schema migration framework is currently used for the export SQLite DB
- Validate compatibility before manual DB schema changes

## 9. Security and Compliance

- API keys are configured via env (`QUERYSERVICE_API_KEYS`) when auth is enabled
- CORS is explicitly configured via `QUERYSERVICE_CORS_ORIGINS`
- TLS termination is expected to be handled by ingress/proxy (not built into app)
- Do not commit secrets to repo; provide via runtime environment/secret manager
- Review dataset content classification before enabling exports in regulated environments

## 10. Troubleshooting and FAQ

See [Troubleshooting and FAQ](./troubleshooting.md) for common failures and debugging commands.
