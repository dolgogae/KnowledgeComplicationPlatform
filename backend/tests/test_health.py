from collections.abc import Awaitable, Callable

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import app, create_app


def test_health() -> None:
    response = TestClient(app).get("/healthz")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "group-brain-api",
        "environment": "development",
    }


def _readiness_check(error: Exception | None = None) -> Callable[[], Awaitable[None]]:
    async def check() -> None:
        if error is not None:
            raise error

    return check


def test_ready_requires_database_and_current_migration() -> None:
    client = TestClient(
        create_app(
            settings=Settings(_env_file=None),
            readiness_check=_readiness_check(),
        )
    )

    response = client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "service": "group-brain-api",
        "database": "ready",
    }


def test_ready_fails_closed_without_exposing_database_error() -> None:
    client = TestClient(
        create_app(
            settings=Settings(_env_file=None),
            readiness_check=_readiness_check(RuntimeError("postgresql://user:secret@db")),
        )
    )

    response = client.get("/readyz")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "service": "group-brain-api",
        "database": "unavailable_or_unmigrated",
    }
    assert "secret" not in response.text
