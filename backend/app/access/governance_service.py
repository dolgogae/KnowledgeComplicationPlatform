from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Protocol

from app.access.errors import conflict, forbidden, not_found
from app.access.records import (
    AuditRecord,
    CompileJobRecord,
    GrantRecord,
    GroupRecord,
    MembershipRecord,
    UserRecord,
    VersionRecord,
)
from app.access.repository import InMemoryAccessRepository
from app.db.enums import CompileState, GrantState, MembershipRole, MembershipState
from app.schemas.group import ContributionRequest, GroupCreate, MembershipRequest


class GovernanceObserver(Protocol):
    """Synchronous bridge invoked before a governance response is returned."""

    def group_created(self, group: GroupRecord) -> None: ...

    def policy_changed(
        self,
        group: GroupRecord,
        changed_grants: tuple[GrantRecord, ...],
    ) -> None: ...


class GovernanceService:
    def __init__(
        self,
        repository: InMemoryAccessRepository,
        observer: GovernanceObserver | None = None,
    ) -> None:
        self.repository = repository
        self.observer = observer

    def _now(self) -> datetime:
        return datetime.now(UTC)

    def _group(self, slug: str) -> GroupRecord:
        group = self.repository.group_by_slug(slug)
        if group is None:
            raise not_found("Group Brain not found")
        return group

    def _require_owner(self, group: GroupRecord, actor: UserRecord) -> None:
        if group.owner_id != actor.id:
            raise forbidden("Only the Group Brain owner may perform this operation")

    def _audit(
        self,
        actor: UserRecord,
        group: GroupRecord,
        action: str,
        resource_type: str,
        resource_id: uuid.UUID,
        details: dict[str, object],
    ) -> None:
        self.repository.audit_events.append(
            AuditRecord(
                id=uuid.uuid4(),
                actor_user_id=actor.id,
                group_id=group.id,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                policy_epoch=group.policy_epoch,
                details=details,
                occurred_at=self._now(),
            )
        )

    def _bump_epoch(self, group: GroupRecord) -> int:
        group.policy_epoch += 1
        return group.policy_epoch

    def _input_checksum(self, group: GroupRecord, sequence: int, cause: str) -> str:
        active = sorted(str(item.vault_id) for item in self.repository.active_grants(group.id))
        material = f"{group.id}:{sequence}:{group.policy_epoch}:{cause}:{','.join(active)}"
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def _supersede_inflight(self, group: GroupRecord) -> None:
        """Invalidate work that already froze an older policy snapshot.

        A debounced QUEUED job has not consumed input yet and is safely refreshed
        by ``_enqueue_compile``. BUILDING and VALIDATING work is immutable and is
        therefore terminally superseded before replacement work is queued.
        """

        unsafe = {
            version.id
            for version in self.repository.versions.values()
            if version.group_id == group.id
            and version.policy_epoch != group.policy_epoch
            and version.state in {CompileState.BUILDING, CompileState.VALIDATING}
        }
        for version_id in unsafe:
            self.repository.versions[version_id].state = CompileState.SUPERSEDED
        for job in self.repository.compile_jobs.values():
            if job.version_id in unsafe and job.state in {
                CompileState.QUEUED,
                CompileState.BUILDING,
                CompileState.VALIDATING,
            }:
                job.state = CompileState.SUPERSEDED

    def _enqueue_compile(
        self,
        group: GroupRecord,
        cause: str,
        *,
        debounce_seconds: int = 30,
        force_new: bool = False,
    ) -> CompileJobRecord:
        now = self._now()
        queued = next(
            (
                job
                for job in self.repository.compile_jobs.values()
                if job.group_id == group.id and job.state is CompileState.QUEUED
            ),
            None,
        )
        if queued is not None and not force_new:
            version = self.repository.versions[queued.version_id]
            version.policy_epoch = group.policy_epoch
            version.input_checksum = self._input_checksum(group, version.sequence, cause)
            queued.available_at = max(
                queued.available_at, now + timedelta(seconds=debounce_seconds)
            )
            queued.deduplication_key = f"policy:{group.policy_epoch}"
            return queued

        sequence = 1 + max(
            (
                version.sequence
                for version in self.repository.versions.values()
                if version.group_id == group.id
            ),
            default=0,
        )
        version = VersionRecord(
            id=uuid.uuid4(),
            group_id=group.id,
            sequence=sequence,
            state=CompileState.QUEUED,
            policy_epoch=group.policy_epoch,
            input_checksum=self._input_checksum(group, sequence, cause),
            model_ids={
                "llm": "gpt-5.6-luna",
                "embedding": "text-embedding-3-small",
            },
            created_at=now,
        )
        job = CompileJobRecord(
            id=uuid.uuid4(),
            group_id=group.id,
            version_id=version.id,
            state=CompileState.QUEUED,
            attempt=0,
            available_at=now + timedelta(seconds=debounce_seconds),
            created_at=now,
            deduplication_key=f"policy:{group.policy_epoch}",
        )
        self.repository.versions[version.id] = version
        self.repository.compile_jobs[job.id] = job
        return job

    async def create_group(self, actor: UserRecord, payload: GroupCreate) -> GroupRecord:
        async with self.repository.transaction():
            if self.repository.group_by_slug(payload.slug) is not None:
                raise conflict("A Group Brain with this slug already exists")
            now = self._now()
            group = GroupRecord(
                id=uuid.uuid4(),
                slug=payload.slug,
                name=payload.name,
                description=payload.description,
                owner_id=actor.id,
                created_at=now,
            )
            membership = MembershipRecord(
                id=uuid.uuid4(),
                group_id=group.id,
                user_id=actor.id,
                role=MembershipRole.OWNER,
                state=MembershipState.ACTIVE,
                request_message="",
                created_at=now,
                decided_by_id=actor.id,
                decided_at=now,
            )
            self.repository.groups[group.id] = group
            self.repository.memberships[membership.id] = membership
            if self.observer is not None:
                self.observer.group_created(group)
            self._audit(actor, group, "group.created", "group_brain", group.id, {})
            return group

    async def list_public_groups(
        self, cursor: str | None, limit: int
    ) -> tuple[list[GroupRecord], str | None]:
        async with self.repository.transaction():
            groups = sorted(
                (group for group in self.repository.groups.values() if group.is_public),
                key=lambda item: item.slug,
            )
            if cursor is not None:
                groups = [group for group in groups if group.slug > cursor]
            page = groups[:limit]
            next_cursor = page[-1].slug if len(groups) > limit else None
            return page, next_cursor

    async def get_public_group(self, slug: str) -> GroupRecord:
        async with self.repository.transaction():
            group = self._group(slug)
            if not group.is_public:
                raise not_found("Group Brain not found")
            return group

    async def list_memberships(
        self,
        actor: UserRecord,
        slug: str,
        state: MembershipState | None,
    ) -> list[MembershipRecord]:
        async with self.repository.transaction():
            group = self._group(slug)
            self._require_owner(group, actor)
            return sorted(
                (
                    item
                    for item in self.repository.memberships.values()
                    if item.group_id == group.id and (state is None or item.state is state)
                ),
                key=lambda item: (item.created_at, str(item.id)),
            )

    async def request_membership(
        self, actor: UserRecord, slug: str, payload: MembershipRequest
    ) -> MembershipRecord:
        async with self.repository.transaction():
            group = self._group(slug)
            if not group.is_public:
                raise not_found("Group Brain not found")
            if self.repository.membership_for(group.id, actor.id) is not None:
                raise conflict("A membership already exists for this user")
            membership = MembershipRecord(
                id=uuid.uuid4(),
                group_id=group.id,
                user_id=actor.id,
                role=MembershipRole.MEMBER,
                state=MembershipState.PENDING,
                request_message=payload.message,
                created_at=self._now(),
            )
            self.repository.memberships[membership.id] = membership
            self._audit(
                actor,
                group,
                "membership.requested",
                "group_membership",
                membership.id,
                {"state": MembershipState.PENDING.value},
            )
            return membership

    async def change_membership(
        self,
        actor: UserRecord,
        slug: str,
        membership_id: uuid.UUID,
        action: str,
    ) -> MembershipRecord:
        async with self.repository.transaction():
            group = self._group(slug)
            self._require_owner(group, actor)
            membership = self.repository.memberships.get(membership_id)
            if membership is None or membership.group_id != group.id:
                raise not_found("Membership not found")
            if membership.role is MembershipRole.OWNER:
                raise conflict("The owner membership cannot be changed")

            previous = membership.state
            if action == "approve" and previous is MembershipState.PENDING:
                membership.state = MembershipState.ACTIVE
                visibility_changed = True
            elif action == "reject" and previous is MembershipState.PENDING:
                membership.state = MembershipState.REJECTED
                visibility_changed = False
            elif action == "revoke" and previous is MembershipState.ACTIVE:
                membership.state = MembershipState.REVOKED
                visibility_changed = True
            else:
                raise conflict(f"Cannot {action} a membership in state {previous.value}")

            now = self._now()
            membership.decided_by_id = actor.id
            membership.decided_at = now
            affected_grants: list[GrantRecord] = []
            if action == "revoke":
                affected_grants = [
                    grant
                    for grant in self.repository.grants.values()
                    if grant.membership_id == membership.id
                    and grant.state in {GrantState.PENDING, GrantState.ACTIVE, GrantState.PAUSED}
                ]
            had_visible_grant = any(grant.state is GrantState.ACTIVE for grant in affected_grants)
            if visibility_changed:
                epoch = self._bump_epoch(group)
                for grant in affected_grants:
                    grant.state = GrantState.REVOKED
                    grant.policy_epoch = epoch
                    grant.decided_by_id = actor.id
                    grant.decided_at = now
                self._supersede_inflight(group)
                if had_visible_grant or self.repository.active_grants(group.id):
                    self._enqueue_compile(group, f"membership-{action}")
                if self.observer is not None:
                    self.observer.policy_changed(group, tuple(affected_grants))
            audit_action = {
                "approve": "membership.approved",
                "reject": "membership.rejected",
                "revoke": "membership.revoked",
            }[action]
            self._audit(
                actor,
                group,
                audit_action,
                "group_membership",
                membership.id,
                {
                    "previousState": previous.value,
                    "state": membership.state.value,
                    "revokedGrantIds": [str(item.id) for item in affected_grants],
                },
            )
            return membership

    async def list_contributions(
        self,
        actor: UserRecord,
        slug: str,
        state: GrantState | None,
    ) -> list[GrantRecord]:
        async with self.repository.transaction():
            group = self._group(slug)
            self._require_owner(group, actor)
            return sorted(
                (
                    item
                    for item in self.repository.grants.values()
                    if item.group_id == group.id and (state is None or item.state is state)
                ),
                key=lambda item: (item.created_at, str(item.id)),
            )

    async def request_contribution(
        self, actor: UserRecord, slug: str, payload: ContributionRequest
    ) -> GrantRecord:
        async with self.repository.transaction():
            group = self._group(slug)
            membership = self.repository.membership_for(group.id, actor.id)
            if membership is None or membership.state is not MembershipState.ACTIVE:
                raise forbidden("An active membership is required to contribute")
            vault = self.repository.vaults.get(payload.vault_id)
            if vault is None or vault.owner_id != actor.id:
                raise not_found("Vault not found")
            if self.repository.grant_for(group.id, vault.id) is not None:
                raise conflict("This Vault already has a contribution grant")
            grant = GrantRecord(
                id=uuid.uuid4(),
                group_id=group.id,
                vault_id=vault.id,
                membership_id=membership.id,
                state=GrantState.PENDING,
                request_message=payload.message,
                policy_epoch=group.policy_epoch,
                created_at=self._now(),
            )
            self.repository.grants[grant.id] = grant
            self._audit(
                actor,
                group,
                "contribution.requested",
                "contribution_grant",
                grant.id,
                {"vaultId": str(vault.id), "state": GrantState.PENDING.value},
            )
            return grant

    async def change_contribution(
        self,
        actor: UserRecord,
        slug: str,
        grant_id: uuid.UUID,
        action: str,
    ) -> GrantRecord:
        async with self.repository.transaction():
            group = self._group(slug)
            self._require_owner(group, actor)
            grant = self.repository.grants.get(grant_id)
            if grant is None or grant.group_id != group.id:
                raise not_found("Contribution grant not found")
            previous = grant.state
            visibility_changed = False
            if action == "approve" and previous in {GrantState.PENDING, GrantState.PAUSED}:
                membership = self.repository.memberships.get(grant.membership_id)
                if membership is None or membership.state is not MembershipState.ACTIVE:
                    raise conflict("The contributor no longer has an active membership")
                grant.state = GrantState.ACTIVE
                visibility_changed = True
                grant.approved_revision_id = self.repository.vaults[grant.vault_id].head_revision_id
            elif action == "pause" and previous is GrantState.ACTIVE:
                grant.state = GrantState.PAUSED
                visibility_changed = True
            elif action == "revoke" and previous in {
                GrantState.PENDING,
                GrantState.ACTIVE,
                GrantState.PAUSED,
            }:
                grant.state = GrantState.REVOKED
                visibility_changed = previous is GrantState.ACTIVE
            else:
                raise conflict(f"Cannot {action} a contribution in state {previous.value}")

            if visibility_changed:
                grant.policy_epoch = self._bump_epoch(group)
                self._supersede_inflight(group)
                self._enqueue_compile(group, f"contribution-{action}")
            if self.observer is not None and (
                visibility_changed or grant.state in {GrantState.PAUSED, GrantState.REVOKED}
            ):
                self.observer.policy_changed(group, (grant,))
            now = self._now()
            grant.decided_by_id = actor.id
            grant.decided_at = now
            self._audit(
                actor,
                group,
                {
                    "approve": "contribution.approved",
                    "pause": "contribution.paused",
                    "revoke": "contribution.revoked",
                }[action],
                "contribution_grant",
                grant.id,
                {
                    "previousState": previous.value,
                    "state": grant.state.value,
                    "vaultId": str(grant.vault_id),
                    "denyOverlay": grant.state in {GrantState.PAUSED, GrantState.REVOKED},
                },
            )
            return grant

    async def list_versions(
        self, slug: str, cursor: str | None
    ) -> tuple[list[VersionRecord], str | None]:
        async with self.repository.transaction():
            group = self._group(slug)
            if not group.is_public:
                raise not_found("Group Brain not found")
            versions = sorted(
                (
                    version
                    for version in self.repository.versions.values()
                    if version.group_id == group.id
                ),
                key=lambda item: item.sequence,
                reverse=True,
            )
            if cursor is not None:
                try:
                    before = int(cursor)
                except ValueError as exc:
                    raise not_found("Version cursor is invalid") from exc
                versions = [version for version in versions if version.sequence < before]
            page = versions[:20]
            next_cursor = str(page[-1].sequence) if len(versions) > 20 else None
            return page, next_cursor

    async def retry_compile(
        self, actor: UserRecord, slug: str, version_id: uuid.UUID
    ) -> CompileJobRecord:
        async with self.repository.transaction():
            group = self._group(slug)
            self._require_owner(group, actor)
            version = self.repository.versions.get(version_id)
            if version is None or version.group_id != group.id:
                raise not_found("Group Brain version not found")
            if version.state is not CompileState.FAILED:
                raise conflict("Only a failed compile may be retried")
            job = self._enqueue_compile(
                group,
                f"retry:{version.id}",
                debounce_seconds=0,
                force_new=True,
            )
            self._audit(
                actor,
                group,
                "compile.retried",
                "group_brain_version",
                version.id,
                {"newVersionId": str(job.version_id), "compileJobId": str(job.id)},
            )
            return job
