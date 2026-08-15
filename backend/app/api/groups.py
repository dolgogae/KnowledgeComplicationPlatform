from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status

from app.access.governance_service import GovernanceService
from app.access.records import (
    CompileJobRecord,
    GrantRecord,
    GroupRecord,
    MembershipRecord,
    UserRecord,
    VersionRecord,
)
from app.api.dependencies import get_current_user, get_governance_service
from app.db.enums import GrantState, MembershipState
from app.schemas.common import UserSummary
from app.schemas.group import (
    CompileJobView,
    ContributionList,
    ContributionRequest,
    ContributionView,
    GroupCreate,
    GroupDetail,
    GroupList,
    GroupSummary,
    GroupVersionList,
    GroupVersionView,
    KnowledgeDna,
    MembershipList,
    MembershipRequest,
    MembershipView,
)
from app.schemas.vault import VaultView

router = APIRouter(prefix="/groups", tags=["Groups"])


def _version_view(version: VersionRecord) -> GroupVersionView:
    return GroupVersionView(
        id=version.id,
        group_id=version.group_id,
        sequence=version.sequence,
        state=version.state,
        policy_epoch=version.policy_epoch,
        input_checksum=version.input_checksum,
        model_ids=version.model_ids,
        prompt_version=version.prompt_version,
        chunker_version=version.chunker_version,
        scoring_version=version.scoring_version,
        health_score=version.health_score,
        degraded_engines=version.degraded_engines,
        created_at=version.created_at,
        ready_at=version.ready_at,
    )


def _group_summary(service: GovernanceService, group: GroupRecord) -> GroupSummary:
    live = (
        service.repository.versions.get(group.live_version_id)
        if group.live_version_id is not None
        else None
    )
    return GroupSummary(
        id=group.id,
        slug=group.slug,
        name=group.name,
        description=group.description,
        policy_epoch=group.policy_epoch,
        live_version=_version_view(live) if live is not None else None,
    )


def _group_detail(service: GovernanceService, group: GroupRecord) -> GroupDetail:
    owner = service.repository.users[group.owner_id]
    live = (
        service.repository.versions.get(group.live_version_id)
        if group.live_version_id is not None
        else None
    )
    dna = (
        KnowledgeDna.model_validate(live.knowledge_dna)
        if live and live.knowledge_dna
        else KnowledgeDna()
    )
    summary = _group_summary(service, group)
    return GroupDetail(
        **summary.model_dump(),
        owner=UserSummary(id=owner.id, login=owner.login, display_name=owner.display_name),
        knowledge_dna=dna,
    )


def _membership_view(
    service: GovernanceService, membership: MembershipRecord
) -> MembershipView:
    user = service.repository.users[membership.user_id]
    return MembershipView(
        id=membership.id,
        group_id=membership.group_id,
        user=UserSummary(id=user.id, login=user.login, display_name=user.display_name),
        role=membership.role,
        state=membership.state,
        created_at=membership.created_at,
        decided_at=membership.decided_at,
    )


def _contribution_view(service: GovernanceService, grant: GrantRecord) -> ContributionView:
    vault = service.repository.vaults[grant.vault_id]
    return ContributionView(
        id=grant.id,
        group_id=grant.group_id,
        vault=VaultView(
            id=vault.id,
            alias=vault.alias,
            head_revision_id=vault.head_revision_id,
            created_at=vault.created_at,
        ),
        state=grant.state,
        policy_epoch=grant.policy_epoch,
        created_at=grant.created_at,
        decided_at=grant.decided_at,
    )


def _compile_job_view(job: CompileJobRecord) -> CompileJobView:
    return CompileJobView(
        id=job.id,
        group_id=job.group_id,
        version_id=job.version_id,
        state=job.state,
        attempt=job.attempt,
        available_at=job.available_at,
        created_at=job.created_at,
    )


@router.get("", response_model=GroupList)
async def list_public_groups(
    service: Annotated[GovernanceService, Depends(get_governance_service)],
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> GroupList:
    groups, next_cursor = await service.list_public_groups(cursor, limit)
    return GroupList(
        items=[_group_summary(service, group) for group in groups],
        next_cursor=next_cursor,
    )


@router.post("", response_model=GroupDetail, status_code=status.HTTP_201_CREATED)
async def create_group(
    payload: GroupCreate,
    actor: Annotated[UserRecord, Depends(get_current_user)],
    service: Annotated[GovernanceService, Depends(get_governance_service)],
) -> GroupDetail:
    group = await service.create_group(actor, payload)
    return _group_detail(service, group)


@router.get("/{slug}", response_model=GroupDetail)
async def get_group(
    slug: str,
    service: Annotated[GovernanceService, Depends(get_governance_service)],
) -> GroupDetail:
    group = await service.get_public_group(slug)
    return _group_detail(service, group)


@router.get("/{slug}/memberships", response_model=MembershipList, tags=["Governance"])
async def list_memberships(
    slug: str,
    actor: Annotated[UserRecord, Depends(get_current_user)],
    service: Annotated[GovernanceService, Depends(get_governance_service)],
    state_filter: Annotated[MembershipState | None, Query(alias="state")] = None,
) -> MembershipList:
    memberships = await service.list_memberships(actor, slug, state_filter)
    return MembershipList(items=[_membership_view(service, item) for item in memberships])


@router.post(
    "/{slug}/memberships",
    response_model=MembershipView,
    status_code=status.HTTP_201_CREATED,
    tags=["Governance"],
)
async def request_membership(
    slug: str,
    payload: MembershipRequest,
    actor: Annotated[UserRecord, Depends(get_current_user)],
    service: Annotated[GovernanceService, Depends(get_governance_service)],
) -> MembershipView:
    membership = await service.request_membership(actor, slug, payload)
    return _membership_view(service, membership)


@router.post(
    "/{slug}/memberships/{membership_id}/{action}",
    response_model=MembershipView,
    tags=["Governance"],
)
async def change_membership_state(
    slug: str,
    membership_id: uuid.UUID,
    action: Literal["approve", "reject", "revoke"],
    actor: Annotated[UserRecord, Depends(get_current_user)],
    service: Annotated[GovernanceService, Depends(get_governance_service)],
) -> MembershipView:
    membership = await service.change_membership(actor, slug, membership_id, action)
    return _membership_view(service, membership)


@router.get("/{slug}/contributions", response_model=ContributionList, tags=["Governance"])
async def list_contributions(
    slug: str,
    actor: Annotated[UserRecord, Depends(get_current_user)],
    service: Annotated[GovernanceService, Depends(get_governance_service)],
    state_filter: Annotated[GrantState | None, Query(alias="state")] = None,
) -> ContributionList:
    grants = await service.list_contributions(actor, slug, state_filter)
    return ContributionList(items=[_contribution_view(service, item) for item in grants])


@router.post(
    "/{slug}/contributions",
    response_model=ContributionView,
    status_code=status.HTTP_201_CREATED,
    tags=["Governance"],
)
async def request_contribution(
    slug: str,
    payload: ContributionRequest,
    actor: Annotated[UserRecord, Depends(get_current_user)],
    service: Annotated[GovernanceService, Depends(get_governance_service)],
) -> ContributionView:
    grant = await service.request_contribution(actor, slug, payload)
    return _contribution_view(service, grant)


@router.post(
    "/{slug}/contributions/{grant_id}/{action}",
    response_model=ContributionView,
    tags=["Governance"],
)
async def change_contribution_state(
    slug: str,
    grant_id: uuid.UUID,
    action: Literal["approve", "pause", "revoke"],
    actor: Annotated[UserRecord, Depends(get_current_user)],
    service: Annotated[GovernanceService, Depends(get_governance_service)],
) -> ContributionView:
    grant = await service.change_contribution(actor, slug, grant_id, action)
    return _contribution_view(service, grant)


@router.get("/{slug}/versions", response_model=GroupVersionList, tags=["Governance"])
async def list_group_versions(
    slug: str,
    service: Annotated[GovernanceService, Depends(get_governance_service)],
    cursor: str | None = None,
) -> GroupVersionList:
    versions, next_cursor = await service.list_versions(slug, cursor)
    return GroupVersionList(
        items=[_version_view(version) for version in versions],
        next_cursor=next_cursor,
    )


@router.post(
    "/{slug}/versions/{version_id}/retry",
    response_model=CompileJobView,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["Governance"],
)
async def retry_group_compile(
    slug: str,
    version_id: uuid.UUID,
    actor: Annotated[UserRecord, Depends(get_current_user)],
    service: Annotated[GovernanceService, Depends(get_governance_service)],
) -> CompileJobView:
    job = await service.retry_compile(actor, slug, version_id)
    return _compile_job_view(job)
