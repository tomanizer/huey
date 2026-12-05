"""Shared test fixtures for backend tests."""

import os
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from server.config import get_settings
from server.datasets import load_sample_data
from server.engine import db_manager
from server.export_service import init_export_service
from server.export_store import ExportJobStore
from server.main import app


@pytest.fixture(autouse=True, scope="session")
def _tmp_export_dir(tmp_path_factory):
    """Override export paths to a writable temp directory for the test session.

    Prevents tests from writing to the production default (/data/exports) which
    may not exist or be writable in CI environments.
    """
    export_dir = tmp_path_factory.mktemp("exports")
    os.environ["QUERYSERVICE_EXPORT_OUTPUT_DIR"] = str(export_dir)
    os.environ["QUERYSERVICE_EXPORT_DB_PATH"] = str(export_dir / "jobs.db")
    get_settings.cache_clear()
    yield
    os.environ.pop("QUERYSERVICE_EXPORT_OUTPUT_DIR", None)
    os.environ.pop("QUERYSERVICE_EXPORT_DB_PATH", None)
    get_settings.cache_clear()


@pytest.fixture(autouse=True, scope="session")
def _init_test_db(_tmp_export_dir):
    """Initialize DuckDB and export service once for the entire test session."""
    db_manager.initialize()
    settings = get_settings()
    with patch("server.datasets.get_settings") as mock_settings:
        mock_settings.return_value = type("S", (), {
            "datasets_config_path": settings.datasets_config_path,
            "seed_sample_data": True,
        })()
        load_sample_data(db_manager)

    store = ExportJobStore(":memory:")
    store.initialize()
    init_export_service(store)

    yield

    store.close()
    db_manager.shutdown()


@pytest.fixture(autouse=True)
def _disable_auth(monkeypatch):
    """Disable authentication by default for tests."""
    monkeypatch.setenv("QUERYSERVICE_AUTH_ENABLED", "false")
    monkeypatch.setenv("QUERYSERVICE_EXECUTION_MODE", "sample_table")
    monkeypatch.delenv("QUERYSERVICE_S3_BUCKET", raising=False)
    monkeypatch.delenv("QUERYSERVICE_PARTITION_BASE_PATH", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def client() -> TestClient:
    """Shared TestClient for API tests."""
    return TestClient(app)


@pytest.fixture
def auth_client(monkeypatch) -> TestClient:
    """Client with authentication enabled and a known API key."""
    monkeypatch.setenv("QUERYSERVICE_AUTH_ENABLED", "true")
    monkeypatch.setenv("QUERYSERVICE_API_KEYS", "test-key-123")
    get_settings.cache_clear()
    return TestClient(app)


NAN_SYMBOL = "NANSKEW"
NAN_DATE = "2026-04-01"


@pytest.fixture
def nan_skewness_rows():
    """Add three identical trades so SKEWNESS(volume) returns NaN for that group in DuckDB."""
    from server.engine import db_manager

    for _ in range(3):
        db_manager.execute_sql(
            'INSERT INTO "trades_v1" ("date", "symbol", "volume") VALUES (?, ?, ?)',
            (NAN_DATE, NAN_SYMBOL, 500),
        )
    yield {"date": NAN_DATE, "symbol": NAN_SYMBOL}
    db_manager.execute_sql('DELETE FROM "trades_v1" WHERE "symbol" = ?', (NAN_SYMBOL,))
