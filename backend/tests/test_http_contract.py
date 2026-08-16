from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

HTTP_METHODS = frozenset({"delete", "get", "patch", "post", "put"})
PARAMETER = re.compile(r"\{[^}]+\}")


def _path_shape(path: str) -> str:
    return PARAMETER.sub("{}", path)


def _contract_operations(document: dict[str, Any]) -> set[tuple[str, str]]:
    return {
        (method.upper(), _path_shape(f"/v1{path}"))
        for path, item in document["paths"].items()
        for method in item
        if method in HTTP_METHODS
    }


def _mounted_operations() -> set[tuple[str, str]]:
    application = create_app(settings=Settings(_env_file=None))
    return {
        (method.upper(), _path_shape(path))
        for path, item in application.openapi()["paths"].items()
        for method in item
        if method in HTTP_METHODS
    }


def test_every_openapi_operation_method_is_mounted() -> None:
    contract_path = Path(__file__).parents[2] / "packages" / "contracts" / "openapi.yaml"
    contract = yaml.safe_load(contract_path.read_text(encoding="utf-8"))

    missing = _contract_operations(contract) - _mounted_operations()

    assert missing == set()


def test_framework_404_uses_error_response_contract() -> None:
    client = TestClient(create_app(settings=Settings(_env_file=None)))

    response = client.get(
        "/v1/route-that-does-not-exist",
        headers={"X-Request-ID": "missing-route-404"},
    )

    assert response.status_code == 404
    assert response.headers["X-Request-ID"] == "missing-route-404"
    assert response.json() == {
        "error": {
            "code": "NOT_FOUND",
            "message": "Not Found",
            "requestId": "missing-route-404",
            "details": {},
        }
    }


def test_framework_405_keeps_status_and_allow_header() -> None:
    client = TestClient(create_app(settings=Settings(_env_file=None, demo_mode=True)))

    response = client.get(
        "/v1/auth/demo",
        headers={"X-Request-ID": "wrong-method-405"},
    )

    assert response.status_code == 405
    assert response.headers["Allow"] == "POST"
    assert response.headers["X-Request-ID"] == "wrong-method-405"
    assert response.json() == {
        "error": {
            "code": "BAD_REQUEST",
            "message": "Method Not Allowed",
            "requestId": "wrong-method-405",
            "details": {},
        }
    }


def test_request_validation_uses_error_response_contract() -> None:
    client = TestClient(create_app(settings=Settings(_env_file=None, demo_mode=True)))

    response = client.post(
        "/v1/auth/demo",
        headers={"X-Request-ID": "invalid-request-422"},
        json={},
    )

    payload = response.json()
    assert response.status_code == 422
    assert response.headers["X-Request-ID"] == "invalid-request-422"
    assert payload["error"]["code"] == "VALIDATION_ERROR"
    assert payload["error"]["message"] == "Request validation failed"
    assert payload["error"]["requestId"] == "invalid-request-422"
    assert payload["error"]["details"]["errors"]
