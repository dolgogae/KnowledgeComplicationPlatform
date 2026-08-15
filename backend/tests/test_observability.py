from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import Settings
from app.main import create_app


def test_request_id_is_preserved_on_success_and_contract_error() -> None:
    client = TestClient(create_app(settings=Settings(_env_file=None)))

    healthy = client.get("/healthz", headers={"X-Request-ID": "release-check-42"})
    invalid = client.post(
        "/v1/auth/demo",
        headers={"X-Request-ID": "release-check-error"},
        json={},
    )

    assert healthy.headers["X-Request-ID"] == "release-check-42"
    assert invalid.headers["X-Request-ID"] == "release-check-error"
    assert invalid.json()["error"]["requestId"] == "release-check-error"


def test_invalid_request_id_is_replaced_and_metrics_are_prometheus_compatible() -> None:
    client = TestClient(create_app(settings=Settings(_env_file=None)))

    response = client.get("/healthz", headers={"X-Request-ID": "contains spaces"})
    metrics = client.get("/metrics")

    uuid.UUID(response.headers["X-Request-ID"])
    assert metrics.status_code == 200
    assert metrics.headers["content-type"].startswith("text/plain")
    assert "# TYPE kcp_http_requests_total counter" in metrics.text
    assert 'kcp_http_requests_total{method="GET",route="/healthz",status="200"} 1' in metrics.text
    assert "kcp_http_request_duration_seconds_sum" in metrics.text


def test_secret_files_are_loaded_without_exposing_empty_optional_values(tmp_path: Path) -> None:
    database = tmp_path / "database_url"
    github_id = tmp_path / "github_client_id"
    github_secret = tmp_path / "github_client_secret"
    openai = tmp_path / "openai_api_key"
    database.write_text("postgresql+asyncpg://user:secret@db/group_brain\n", encoding="utf-8")
    github_id.write_text("client-id\n", encoding="utf-8")
    github_secret.write_text("client-secret\n", encoding="utf-8")
    openai.write_text("openai-secret\n", encoding="utf-8")

    settings = Settings(
        _env_file=None,
        database_url_file=database,
        github_client_id_file=github_id,
        github_client_secret_file=github_secret,
        openai_api_key_file=openai,
        ai_provider="openai",
    )

    assert settings.database_url.endswith("@db/group_brain")
    assert settings.github_client_id == "client-id"
    assert settings.github_client_secret == "client-secret"
    assert settings.openai_api_key is not None
    assert settings.openai_api_key.get_secret_value() == "openai-secret"


@pytest.mark.parametrize(
    ("field", "value"),
    [("demo_mode", True), ("session_cookie_secure", False), ("compile_concurrency", 2)],
)
def test_production_security_invariants_cannot_be_disabled(field: str, value: object) -> None:
    arguments: dict[str, object] = {"_env_file": None, "environment": "production"}
    arguments[field] = value

    with pytest.raises(ValidationError):
        Settings(**arguments)  # type: ignore[arg-type]
