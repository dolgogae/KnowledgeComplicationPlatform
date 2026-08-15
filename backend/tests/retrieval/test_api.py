from __future__ import annotations

from dataclasses import replace

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.retrieval.conftest import SeededRetrieval


def test_public_explorer_evidence_and_query_routes(seeded: SeededRetrieval) -> None:
    app = create_app(
        settings=Settings(_env_file=None, demo_mode=True),
        retrieval_service=seeded.service,
    )
    with TestClient(app) as client:
        explorer = client.get("/v1/groups/on-prem-devops/explorer?topic=Java")
        evidence = client.get(f"/v1/groups/on-prem-devops/evidence/{seeded.alice_evidence}")
        query = client.post(
            "/v1/groups/on-prem-devops/query",
            json={"question": "Which Java?"},
        )

    assert explorer.status_code == 200
    assert explorer.json()["versionId"] == str(seeded.version_id)
    assert {claim["object"] for claim in explorer.json()["claims"]} == {"17", "21"}
    assert evidence.status_code == 200
    assert len(evidence.json()["snippet"]) == 500
    assert query.status_code == 200
    assert set(query.json()) >= {
        "versionId",
        "policyEpoch",
        "answer",
        "citations",
        "conflicts",
        "confidence",
        "scoreBreakdown",
        "freshness",
        "degradedEngines",
    }


def test_retrieval_errors_and_validation_use_public_envelope(seeded: SeededRetrieval) -> None:
    version = seeded.repository.versions[seeded.version_id]
    seeded.repository.versions[seeded.version_id] = replace(version, available=False)
    app = create_app(
        settings=Settings(_env_file=None),
        retrieval_service=seeded.service,
    )
    with TestClient(app) as client:
        gone = client.get(
            "/v1/groups/on-prem-devops/explorer",
            params={"versionId": str(seeded.version_id)},
        )
        invalid = client.post(
            "/v1/groups/on-prem-devops/query",
            json={"question": ""},
        )

    assert gone.status_code == 410
    assert gone.json()["error"]["code"] == "VERSION_GONE"
    assert gone.headers["x-request-id"] == gone.json()["error"]["requestId"]
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "VALIDATION_ERROR"
