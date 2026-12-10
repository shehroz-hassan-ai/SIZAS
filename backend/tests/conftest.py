import os
import sys
from pathlib import Path

import pytest
from sqlalchemy.exc import ArgumentError
from sqlalchemy.engine import make_url

backend_root = Path(__file__).resolve().parents[1]
if str(backend_root) not in sys.path:
    sys.path.append(str(backend_root))


@pytest.fixture(autouse=True)
def isolate_application_lifespan_from_configured_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.config import Settings

    test_settings = Settings(
        database_url=None,
        google_client_id="test-client.apps.googleusercontent.com",
        google_client_secret="test-google-client-secret",
        allowed_origins="http://localhost:3000",
    )
    monkeypatch.setattr("app.main.get_settings", lambda: test_settings)
    monkeypatch.setattr("app.main.dispose_database_engine", lambda: None)


@pytest.fixture
def postgres_test_url() -> str:
    database_url = os.environ.get("SIZAS_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set SIZAS_TEST_DATABASE_URL to run PostgreSQL integration tests.")
    try:
        url = make_url(database_url)
    except ArgumentError:
        pytest.fail("SIZAS_TEST_DATABASE_URL is invalid.", pytrace=False)
    if (
        url.drivername not in {"postgres", "postgresql", "postgresql+psycopg"}
        or not url.database
        or not url.database.casefold().endswith("_test")
    ):
        pytest.fail(
            "PostgreSQL integration tests require a dedicated database ending in _test.",
            pytrace=False,
        )
    return database_url
