from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.dependencies import get_current_user_id, get_vault_sync_service
from app.main import app
from app.vault_sync.domain import ManifestFile
from app.vault_sync.manifest import manifest_sha256
from app.vault_sync.object_store import ContentAddressedObjectStore
from app.vault_sync.repository import InMemoryVaultRepository
from app.vault_sync.service import VaultSyncService


def test_http_contract_mounts_routes_and_returns_plugin_shaped_payload(tmp_path: Path) -> None:
    owner_id = uuid.UUID(int=1)
    repository = InMemoryVaultRepository()
    service = VaultSyncService(
        repository,
        ContentAddressedObjectStore(tmp_path / "objects"),
        clock=lambda: datetime(2026, 8, 15, tzinfo=UTC),
    )
    app.dependency_overrides[get_current_user_id] = lambda: owner_id
    app.dependency_overrides[get_vault_sync_service] = lambda: service
    body = "안전한 Markdown".encode()
    content_hash = hashlib.sha256(body).hexdigest()
    files = (ManifestFile("note.md", content_hash, len(body)),)
    payload = {
        "baseRevisionId": None,
        "manifestSha256": manifest_sha256(files),
        "files": [{"path": "note.md", "sha256": content_hash, "size": len(body)}],
    }
    try:
        with TestClient(app) as client:
            created = client.post("/v1/vaults", json={"alias": "API Vault"})
            assert created.status_code == 201
            vault_id = created.json()["id"]
            assert client.get(f"/v1/vaults/{vault_id}/head").json() == {
                "vaultId": vault_id,
                "revision": None,
            }

            opened = client.post(
                f"/v1/vaults/{vault_id}/sync-sessions",
                json=payload,
                headers={"Idempotency-Key": "http-vector"},
            )
            assert opened.status_code == 201
            session = opened.json()
            assert session["requiredHashes"] == [content_hash]
            replayed = client.post(
                f"/v1/vaults/{vault_id}/sync-sessions",
                json=payload,
                headers={"Idempotency-Key": "http-vector"},
            )
            assert replayed.status_code == 200
            assert replayed.json()["id"] == session["id"]

            uploaded = client.put(
                f"/v1/sync-sessions/{session['id']}/files/{content_hash}",
                content=body,
                headers={"Content-Type": "text/markdown; charset=utf-8"},
            )
            assert uploaded.status_code == 204
            committed = client.post(f"/v1/sync-sessions/{session['id']}/commit")
            assert committed.status_code == 200
            assert committed.json()["created"] is True
            assert committed.json()["revision"]["manifestSha256"] == payload["manifestSha256"]
    finally:
        app.dependency_overrides.clear()


def test_http_domain_errors_use_public_error_envelope(tmp_path: Path) -> None:
    owner_id = uuid.UUID(int=2)
    service = VaultSyncService(
        InMemoryVaultRepository(),
        ContentAddressedObjectStore(tmp_path / "objects"),
    )
    app.dependency_overrides[get_current_user_id] = lambda: owner_id
    app.dependency_overrides[get_vault_sync_service] = lambda: service
    try:
        with TestClient(app) as client:
            response = client.get(f"/v1/vaults/{uuid.UUID(int=999)}/head")
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "NOT_FOUND"
        assert response.json()["error"]["requestId"]
        assert response.headers["x-request-id"] == response.json()["error"]["requestId"]
    finally:
        app.dependency_overrides.clear()
