from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from app.access.errors import bad_request, forbidden, unauthorized, unavailable
from app.access.github import GithubIdentity, GithubOAuthClient
from app.access.records import (
    OAuthStateRecord,
    PersonalTokenRecord,
    SessionRecord,
    UserRecord,
    VaultRecord,
)
from app.access.repository import InMemoryAccessRepository
from app.config import Settings

DEMO_PERSONAS = {
    "minji": "민지 (Owner)",
    "alice": "Alice (Contributor)",
    "bob": "Bob (Pending)",
    "guest": "Guest",
}
DEMO_NAMESPACE = uuid.UUID("d415cb2c-38e6-49cc-841f-e6bc07628ddc")


def hash_secret(secret: str) -> bytes:
    return hashlib.sha256(secret.encode("utf-8")).digest()


def safe_return_to(return_to: str) -> str:
    parsed = urlsplit(return_to)
    if not return_to.startswith("/") or return_to.startswith("//"):
        raise bad_request("returnTo must be a local absolute path")
    if parsed.scheme or parsed.netloc:
        raise bad_request("returnTo must be a local absolute path")
    return return_to


class AuthService:
    def __init__(
        self,
        repository: InMemoryAccessRepository,
        settings: Settings,
        github: GithubOAuthClient | None = None,
        demo_persona_hook: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self.repository = repository
        self.settings = settings
        self.github = github
        self.demo_persona_hook = demo_persona_hook

    def _now(self) -> datetime:
        return datetime.now(UTC)

    async def start_github(self, return_to: str) -> str:
        if self.github is None:
            raise unavailable("GitHub OAuth is disabled because credentials are not configured")
        target = safe_return_to(return_to)
        state = secrets.token_urlsafe(32)
        record = OAuthStateRecord(
            state_hash=hash_secret(state),
            return_to=target,
            expires_at=self._now() + timedelta(seconds=self.settings.oauth_state_ttl_seconds),
        )
        async with self.repository.transaction():
            self.repository.oauth_states[record.state_hash] = record
        return self.github.authorization_url(state)

    async def finish_github(self, code: str, state: str) -> tuple[UserRecord, str, datetime, str]:
        if self.github is None:
            raise unavailable("GitHub OAuth is disabled because credentials are not configured")
        state_hash = hash_secret(state)
        async with self.repository.transaction():
            record = self.repository.oauth_states.pop(state_hash, None)
            if record is None or record.expires_at <= self._now():
                raise bad_request("OAuth state is invalid or expired")
        identity = await self.github.exchange(code)
        user = await self._upsert_github_user(identity)
        raw, expires_at = await self.create_session(user.id)
        return user, raw, expires_at, record.return_to

    async def _upsert_github_user(self, identity: GithubIdentity) -> UserRecord:
        async with self.repository.transaction():
            user = self.repository.user_by_github_id(identity.github_id)
            if user is None:
                colliding_login = self.repository.user_by_login(identity.login)
                login = (
                    identity.login
                    if colliding_login is None
                    else f"{identity.login}-github-{identity.github_id}"
                )
                user = UserRecord(
                    id=uuid.uuid4(),
                    login=login,
                    display_name=identity.display_name,
                    avatar_url=identity.avatar_url,
                    github_id=identity.github_id,
                    created_at=self._now(),
                )
                self.repository.users[user.id] = user
            else:
                user.display_name = identity.display_name
                user.avatar_url = identity.avatar_url
            return user

    async def demo_login(self, username: str) -> tuple[UserRecord, str, datetime]:
        if not self.settings.demo_mode:
            raise forbidden("Demo authentication is disabled")
        await self.seed_demo_personas()
        user = self.repository.user_by_login(username)
        if user is None:
            raise unauthorized("Unknown demo persona")
        raw, expires_at = await self.create_session(user.id)
        return user, raw, expires_at

    async def seed_demo_personas(self) -> None:
        async with self.repository.transaction():
            now = self._now()
            for login, display_name in DEMO_PERSONAS.items():
                if self.repository.user_by_login(login) is not None:
                    continue
                user_id = uuid.uuid5(DEMO_NAMESPACE, f"user:{login}")
                self.repository.users[user_id] = UserRecord(
                    id=user_id,
                    login=login,
                    display_name=display_name,
                    created_at=now,
                    is_demo=True,
                )
                if login != "guest":
                    vault_id = uuid.uuid5(DEMO_NAMESPACE, f"vault:{login}")
                    self.repository.vaults[vault_id] = VaultRecord(
                        id=vault_id,
                        owner_id=user_id,
                        alias=f"{display_name} Vault",
                        created_at=now,
                    )
        if self.demo_persona_hook is not None:
            await self.demo_persona_hook()

    async def create_session(self, user_id: uuid.UUID) -> tuple[str, datetime]:
        now = self._now()
        expires_at = now + timedelta(seconds=self.settings.session_ttl_seconds)
        raw = f"gbs_{secrets.token_urlsafe(32)}"
        record = SessionRecord(
            id=uuid.uuid4(),
            user_id=user_id,
            token_hash=hash_secret(raw),
            created_at=now,
            expires_at=expires_at,
        )
        async with self.repository.transaction():
            self.repository.sessions[record.id] = record
        return raw, expires_at

    async def authenticate_session(self, raw: str | None) -> UserRecord:
        if not raw:
            raise unauthorized()
        digest = hash_secret(raw)
        now = self._now()
        async with self.repository.transaction():
            session = next(
                (
                    item
                    for item in self.repository.sessions.values()
                    if hmac.compare_digest(item.token_hash, digest)
                ),
                None,
            )
            if session is None or session.revoked_at is not None or session.expires_at <= now:
                raise unauthorized("Session is invalid or expired")
            user = self.repository.users.get(session.user_id)
            if user is None:
                raise unauthorized("Session user no longer exists")
            return user

    async def authenticate_bearer(self, raw: str | None) -> UserRecord:
        if not raw:
            raise unauthorized()
        digest = hash_secret(raw)
        now = self._now()
        async with self.repository.transaction():
            token = next(
                (
                    item
                    for item in self.repository.personal_tokens.values()
                    if hmac.compare_digest(item.token_hash, digest)
                ),
                None,
            )
            if token is None or token.revoked_at is not None:
                raise unauthorized("Personal API token is invalid")
            if token.expires_at is not None and token.expires_at <= now:
                raise unauthorized("Personal API token is expired")
            token.last_used_at = now
            user = self.repository.users.get(token.user_id)
            if user is None:
                raise unauthorized("Token user no longer exists")
            return user

    async def resolve_user_id(
        self, authorization: str | None, session_cookie: str | None
    ) -> uuid.UUID:
        if authorization is not None:
            scheme, separator, credential = authorization.partition(" ")
            if not separator or scheme.lower() != "bearer" or not credential:
                raise unauthorized("Authorization must use a Bearer token")
            return (await self.authenticate_bearer(credential)).id
        return (await self.authenticate_session(session_cookie)).id

    async def create_personal_token(
        self, user: UserRecord, name: str, expires_at: datetime | None
    ) -> tuple[PersonalTokenRecord, str]:
        now = self._now()
        if expires_at is not None:
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
            if expires_at <= now:
                raise bad_request("expiresAt must be in the future")
        raw = f"gbp_{secrets.token_urlsafe(36)}"
        record = PersonalTokenRecord(
            id=uuid.uuid4(),
            user_id=user.id,
            name=name,
            token_prefix=raw[:12],
            token_hash=hash_secret(raw),
            created_at=now,
            expires_at=expires_at,
        )
        async with self.repository.transaction():
            self.repository.personal_tokens[record.id] = record
        return record, raw
