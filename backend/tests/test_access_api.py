from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from app.access.github import GithubIdentity
from app.access.repository import InMemoryAccessRepository
from app.config import Settings
from app.db.enums import CompileState, GrantState, MembershipState
from app.main import create_app


@dataclass
class FakeGithub:
    exchanges: int = 0

    def authorization_url(self, state: str) -> str:
        return f"https://github.test/authorize?state={state}"

    async def exchange(self, code: str) -> GithubIdentity:
        self.exchanges += 1
        assert code == "valid-code"
        return GithubIdentity(42, "octocat", "The Octocat", "https://example.test/avatar")


@pytest.fixture
def repository() -> InMemoryAccessRepository:
    return InMemoryAccessRepository()


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        demo_mode=True,
        session_cookie_secure=True,
        web_base_url="https://brain.test",
    )


@pytest.fixture
def client(
    repository: InMemoryAccessRepository, settings: Settings
) -> Iterator[TestClient]:
    with TestClient(create_app(settings=settings, repository=repository)) as test_client:
        yield test_client


def login(client: TestClient, username: str) -> str:
    response = client.post("/v1/auth/demo", json={"username": username})
    assert response.status_code == 200, response.text
    token = response.cookies.get("gb_session")
    assert token is not None
    return token


def auth(cookie: str) -> dict[str, str]:
    return {"cookie": f"gb_session={cookie}"}


def create_group(client: TestClient, owner_cookie: str) -> dict[str, object]:
    response = client.post(
        "/v1/groups",
        headers=auth(owner_cookie),
        json={
            "slug": "on-prem-devops",
            "name": "On-Prem DevOps Brain",
            "description": "운영 근거 지도",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_demo_is_disabled_by_default_and_errors_follow_contract(
    repository: InMemoryAccessRepository,
) -> None:
    app = create_app(settings=Settings(_env_file=None, demo_mode=False), repository=repository)
    with TestClient(app) as client:
        response = client.post("/v1/auth/demo", json={"username": "minji"})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"
    assert response.json()["error"]["requestId"]
    assert repository.users == {}


def test_demo_session_cookie_is_opaque_secure_and_http_only(
    client: TestClient, repository: InMemoryAccessRepository
) -> None:
    response = client.post("/v1/auth/demo", json={"username": "minji"})

    raw = response.cookies.get("gb_session")
    assert raw is not None and raw.startswith("gbs_")
    set_cookie = response.headers["set-cookie"]
    assert "HttpOnly" in set_cookie
    assert "Secure" in set_cookie
    assert "SameSite=lax" in set_cookie
    assert all(raw.encode() != item.token_hash for item in repository.sessions.values())
    assert any(
        item.token_hash == hashlib.sha256(raw.encode()).digest()
        for item in repository.sessions.values()
    )


def test_personal_token_is_returned_once_and_only_hash_is_stored(
    client: TestClient, repository: InMemoryAccessRepository
) -> None:
    cookie = login(client, "alice")

    response = client.post(
        "/v1/personal-tokens",
        headers=auth(cookie),
        json={"name": "Obsidian desktop"},
    )

    assert response.status_code == 201, response.text
    raw = response.json()["token"]
    stored = next(iter(repository.personal_tokens.values()))
    assert raw.startswith("gbp_")
    assert stored.token_prefix == response.json()["tokenPrefix"]
    assert stored.token_hash == hashlib.sha256(raw.encode()).digest()
    assert raw.encode() != stored.token_hash

    bearer_request = client.post(
        "/v1/groups",
        headers={"authorization": f"Bearer {raw}"},
        json={"slug": "token-created", "name": "Token Created Group"},
    )
    assert bearer_request.status_code == 201


def test_github_oauth_disabled_is_honest_and_state_is_one_time(
    repository: InMemoryAccessRepository, settings: Settings
) -> None:
    disabled = create_app(settings=settings, repository=repository)
    with TestClient(disabled) as disabled_client:
        response = disabled_client.get("/v1/auth/github/start", follow_redirects=False)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"

    github = FakeGithub()
    app = create_app(settings=settings, repository=InMemoryAccessRepository(), github=github)
    with TestClient(app) as oauth_client:
        started = oauth_client.get(
            "/v1/auth/github/start?returnTo=/groups/on-prem-devops",
            follow_redirects=False,
        )
        state = parse_qs(urlsplit(started.headers["location"]).query)["state"][0]
        callback = oauth_client.get(
            f"/v1/auth/github/callback?code=valid-code&state={state}",
            follow_redirects=False,
        )
        replay = oauth_client.get(
            f"/v1/auth/github/callback?code=valid-code&state={state}",
            follow_redirects=False,
        )

    assert callback.status_code == 302
    assert callback.headers["location"] == "https://brain.test/groups/on-prem-devops"
    assert "Secure" in callback.headers["set-cookie"]
    assert replay.status_code == 400
    assert github.exchanges == 1


def test_github_return_to_rejects_open_redirect(
    repository: InMemoryAccessRepository, settings: Settings
) -> None:
    app = create_app(settings=settings, repository=repository, github=FakeGithub())
    with TestClient(app) as oauth_client:
        response = oauth_client.get(
            "/v1/auth/github/start?returnTo=//attacker.test", follow_redirects=False
        )
    assert response.status_code == 400


def test_public_directory_and_owner_permissions(client: TestClient) -> None:
    minji = login(client, "minji")
    alice = login(client, "alice")
    group = create_group(client, minji)

    public = client.get("/v1/groups")
    forbidden = client.get(
        "/v1/groups/on-prem-devops/memberships",
        headers=auth(alice),
    )

    assert public.status_code == 200
    assert public.json()["items"][0]["id"] == group["id"]
    assert forbidden.status_code == 403


def test_membership_state_machine_and_epoch_only_follow_visibility(
    client: TestClient, repository: InMemoryAccessRepository
) -> None:
    minji = login(client, "minji")
    alice = login(client, "alice")
    bob = login(client, "bob")
    create_group(client, minji)

    pending = client.post(
        "/v1/groups/on-prem-devops/memberships",
        headers=auth(alice),
        json={"message": "Java 운영 자료를 기여합니다."},
    )
    membership_id = pending.json()["id"]
    assert pending.json()["state"] == "PENDING"
    assert client.get("/v1/groups/on-prem-devops").json()["policyEpoch"] == 0

    denied = client.post(
        f"/v1/groups/on-prem-devops/memberships/{membership_id}/approve",
        headers=auth(bob),
    )
    approved = client.post(
        f"/v1/groups/on-prem-devops/memberships/{membership_id}/approve",
        headers=auth(minji),
    )
    duplicate = client.post(
        f"/v1/groups/on-prem-devops/memberships/{membership_id}/approve",
        headers=auth(minji),
    )

    assert denied.status_code == 403
    assert approved.status_code == 200
    assert approved.json()["state"] == "ACTIVE"
    assert duplicate.status_code == 409
    group = repository.group_by_slug("on-prem-devops")
    assert group is not None and group.policy_epoch == 1

    bob_pending = client.post(
        "/v1/groups/on-prem-devops/memberships",
        headers=auth(bob),
        json={},
    )
    rejected = client.post(
        f"/v1/groups/on-prem-devops/memberships/{bob_pending.json()['id']}/reject",
        headers=auth(minji),
    )
    assert rejected.json()["state"] == "REJECTED"
    assert group.policy_epoch == 1
    assert [event.policy_epoch for event in repository.audit_events] == sorted(
        event.policy_epoch for event in repository.audit_events
    )


def test_pending_contribution_is_ineligible_then_pause_is_immediate_deny_overlay(
    client: TestClient, repository: InMemoryAccessRepository
) -> None:
    minji = login(client, "minji")
    alice = login(client, "alice")
    create_group(client, minji)
    membership = client.post(
        "/v1/groups/on-prem-devops/memberships", headers=auth(alice), json={}
    ).json()
    client.post(
        f"/v1/groups/on-prem-devops/memberships/{membership['id']}/approve",
        headers=auth(minji),
    )
    alice_user = repository.user_by_login("alice")
    assert alice_user is not None
    alice_vault = next(
        vault for vault in repository.vaults.values() if vault.owner_id == alice_user.id
    )

    requested = client.post(
        "/v1/groups/on-prem-devops/contributions",
        headers=auth(alice),
        json={"vaultId": str(alice_vault.id), "message": "검증된 런북"},
    )
    grant_id = uuid.UUID(requested.json()["id"])
    group = repository.group_by_slug("on-prem-devops")
    assert group is not None
    assert repository.eligible_grants(group.id) == []
    assert len(repository.compile_jobs) == 0

    approved = client.post(
        f"/v1/groups/on-prem-devops/contributions/{grant_id}/approve",
        headers=auth(minji),
    )
    first_epoch = group.policy_epoch
    paused = client.post(
        f"/v1/groups/on-prem-devops/contributions/{grant_id}/pause",
        headers=auth(minji),
    )

    assert approved.json()["state"] == "ACTIVE"
    assert paused.json()["state"] == "PAUSED"
    assert group.policy_epoch == first_epoch + 1
    assert repository.eligible_grants(group.id) == []
    assert alice_vault.id in repository.denied_vault_ids(group.id)
    assert len(repository.compile_jobs) == 1
    queued_version = next(iter(repository.versions.values()))
    assert queued_version.policy_epoch == group.policy_epoch

    before_revoke = group.policy_epoch
    revoked = client.post(
        f"/v1/groups/on-prem-devops/contributions/{grant_id}/revoke",
        headers=auth(minji),
    )
    assert revoked.json()["state"] == "REVOKED"
    assert group.policy_epoch == before_revoke
    assert len(repository.compile_jobs) == 1
    assert repository.grants[grant_id].state is GrantState.REVOKED


def test_membership_revoke_cascades_grant_and_queues_one_compile(
    client: TestClient, repository: InMemoryAccessRepository
) -> None:
    minji = login(client, "minji")
    alice = login(client, "alice")
    create_group(client, minji)
    membership = client.post(
        "/v1/groups/on-prem-devops/memberships", headers=auth(alice), json={}
    ).json()
    client.post(
        f"/v1/groups/on-prem-devops/memberships/{membership['id']}/approve",
        headers=auth(minji),
    )
    alice_user = repository.user_by_login("alice")
    assert alice_user is not None
    vault = next(item for item in repository.vaults.values() if item.owner_id == alice_user.id)
    grant = client.post(
        "/v1/groups/on-prem-devops/contributions",
        headers=auth(alice),
        json={"vaultId": str(vault.id)},
    ).json()
    client.post(
        f"/v1/groups/on-prem-devops/contributions/{grant['id']}/approve",
        headers=auth(minji),
    )

    revoked = client.post(
        f"/v1/groups/on-prem-devops/memberships/{membership['id']}/revoke",
        headers=auth(minji),
    )

    group = repository.group_by_slug("on-prem-devops")
    assert group is not None
    assert revoked.json()["state"] == "REVOKED"
    assert repository.grants[uuid.UUID(grant["id"])].state is GrantState.REVOKED
    assert vault.id in repository.denied_vault_ids(group.id)
    assert len(repository.compile_jobs) == 1


def test_failed_compile_retry_creates_a_new_immutable_version(
    client: TestClient, repository: InMemoryAccessRepository
) -> None:
    minji = login(client, "minji")
    alice = login(client, "alice")
    create_group(client, minji)
    membership = client.post(
        "/v1/groups/on-prem-devops/memberships", headers=auth(alice), json={}
    ).json()
    client.post(
        f"/v1/groups/on-prem-devops/memberships/{membership['id']}/approve",
        headers=auth(minji),
    )
    alice_user = repository.user_by_login("alice")
    assert alice_user is not None
    vault = next(item for item in repository.vaults.values() if item.owner_id == alice_user.id)
    grant = client.post(
        "/v1/groups/on-prem-devops/contributions",
        headers=auth(alice),
        json={"vaultId": str(vault.id)},
    ).json()
    client.post(
        f"/v1/groups/on-prem-devops/contributions/{grant['id']}/approve",
        headers=auth(minji),
    )
    original = next(iter(repository.versions.values()))
    original_checksum = original.input_checksum
    original.state = CompileState.FAILED
    next(iter(repository.compile_jobs.values())).state = CompileState.FAILED

    retried = client.post(
        f"/v1/groups/on-prem-devops/versions/{original.id}/retry",
        headers=auth(minji),
    )
    history = client.get("/v1/groups/on-prem-devops/versions")

    assert retried.status_code == 202, retried.text
    assert uuid.UUID(retried.json()["versionId"]) != original.id
    assert original.input_checksum == original_checksum
    assert [item["sequence"] for item in history.json()["items"]] == [2, 1]
    assert repository.versions[uuid.UUID(retried.json()["versionId"])].state is CompileState.QUEUED


def test_membership_filter_uses_contract_query_name(client: TestClient) -> None:
    minji = login(client, "minji")
    alice = login(client, "alice")
    create_group(client, minji)
    client.post("/v1/groups/on-prem-devops/memberships", headers=auth(alice), json={})

    response = client.get(
        "/v1/groups/on-prem-devops/memberships?state=PENDING",
        headers=auth(minji),
    )

    assert response.status_code == 200
    assert len(response.json()["items"]) == 1
    assert response.json()["items"][0]["state"] == MembershipState.PENDING.value
