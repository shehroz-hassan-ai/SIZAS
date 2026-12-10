from collections.abc import Iterator

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.db.session import get_db
from app.main import app

client = TestClient(app)


def test_health_endpoint_returns_ok() -> None:
    engine = create_engine("sqlite://")
    factory = sessionmaker(bind=engine)

    def override_get_db() -> Iterator[Session]:
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        render_response = client.get("/health")
        assert render_response.status_code == 200
        assert render_response.json() == {"status": "ok"}

        response = client.get("/api/v1/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok", "database": "ok"}
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()
