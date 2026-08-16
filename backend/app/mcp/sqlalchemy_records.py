from __future__ import annotations

import uuid
from collections.abc import Mapping
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.enums import EngineArtifactState
from app.db.models import EngineArtifact
from app.mcp.errors import ImmutableArtifactError
from app.mcp.types import ArtifactReference


class SqlAlchemyEngineArtifactRepository:
    """Transaction-scoped immutable EngineArtifact persistence."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def begin(self, group_version_id: uuid.UUID, engine: str) -> None:
        existing = await self.session.scalar(
            select(EngineArtifact.id).where(
                EngineArtifact.group_version_id == group_version_id,
                EngineArtifact.engine == engine,
            )
        )
        if existing is not None:
            raise ImmutableArtifactError(f"artifact record already exists for {engine}")
        self.session.add(
            EngineArtifact(
                id=uuid.uuid4(),
                group_version_id=group_version_id,
                engine=engine,
                state=EngineArtifactState.BUILDING,
                build_metadata={},
            )
        )
        await self.session.flush()

    async def ready(self, artifact: ArtifactReference) -> None:
        row = await self._building(artifact.group_version_id, artifact.engine)
        row.state = EngineArtifactState.READY
        row.checksum = artifact.checksum
        row.location = str(artifact.location)
        row.build_metadata = dict(artifact.metadata)
        await self.session.flush()

    async def failed(self, group_version_id: uuid.UUID, engine: str, detail: str) -> None:
        row = await self._building(group_version_id, engine)
        row.state = EngineArtifactState.FAILED
        row.build_metadata = {"failureDetail": detail[:2_000]}
        await self.session.flush()

    async def destroyed(self, group_version_id: uuid.UUID, engine: str) -> None:
        row = await self.session.scalar(
            select(EngineArtifact)
            .where(
                EngineArtifact.group_version_id == group_version_id,
                EngineArtifact.engine == engine,
            )
            .with_for_update()
        )
        if row is None or row.state is not EngineArtifactState.READY:
            raise ImmutableArtifactError("only a ready artifact can be destroyed")
        row.state = EngineArtifactState.DESTROYED
        await self.session.flush()

    async def _building(self, group_version_id: uuid.UUID, engine: str) -> EngineArtifact:
        row = await self.session.scalar(
            select(EngineArtifact)
            .where(
                EngineArtifact.group_version_id == group_version_id,
                EngineArtifact.engine == engine,
            )
            .with_for_update()
        )
        if row is None or row.state is not EngineArtifactState.BUILDING:
            raise ImmutableArtifactError("terminal artifact record cannot be modified")
        return row


class SqlAlchemyArtifactResolver:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def for_version(self, version_id: uuid.UUID) -> Mapping[str, ArtifactReference]:
        rows = (
            await self.session.scalars(
                select(EngineArtifact).where(
                    EngineArtifact.group_version_id == version_id,
                    EngineArtifact.state == EngineArtifactState.READY,
                )
            )
        ).all()
        resolved: dict[str, ArtifactReference] = {}
        for row in rows:
            if row.location is None or row.checksum is None:
                continue
            resolved[row.engine] = ArtifactReference(
                group_version_id=version_id,
                engine=row.engine,
                location=Path(row.location),
                checksum=row.checksum,
                metadata=row.build_metadata,
            )
        return resolved


class TransactionalEngineArtifactRepository:
    """Kernel repository whose external provider calls never hold a DB transaction."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.session_factory = session_factory

    async def begin(self, group_version_id: uuid.UUID, engine: str) -> None:
        async with self.session_factory() as session, session.begin():
            await SqlAlchemyEngineArtifactRepository(session).begin(group_version_id, engine)

    async def ready(self, artifact: ArtifactReference) -> None:
        async with self.session_factory() as session, session.begin():
            await SqlAlchemyEngineArtifactRepository(session).ready(artifact)

    async def failed(self, group_version_id: uuid.UUID, engine: str, detail: str) -> None:
        async with self.session_factory() as session, session.begin():
            await SqlAlchemyEngineArtifactRepository(session).failed(
                group_version_id, engine, detail
            )

    async def destroyed(self, group_version_id: uuid.UUID, engine: str) -> None:
        async with self.session_factory() as session, session.begin():
            await SqlAlchemyEngineArtifactRepository(session).destroyed(group_version_id, engine)

    async def ensure_failed(self, group_version_id: uuid.UUID, engine: str, detail: str) -> None:
        async with self.session_factory() as session, session.begin():
            row = await session.scalar(
                select(EngineArtifact)
                .where(
                    EngineArtifact.group_version_id == group_version_id,
                    EngineArtifact.engine == engine,
                )
                .with_for_update()
            )
            if row is None:
                session.add(
                    EngineArtifact(
                        id=uuid.uuid4(),
                        group_version_id=group_version_id,
                        engine=engine,
                        state=EngineArtifactState.FAILED,
                        build_metadata={"failureDetail": detail[:2_000]},
                    )
                )
            elif row.state is EngineArtifactState.BUILDING:
                row.state = EngineArtifactState.FAILED
                row.build_metadata = {"failureDetail": detail[:2_000]}


class TransactionalArtifactResolver:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.session_factory = session_factory

    async def for_version(self, version_id: uuid.UUID) -> Mapping[str, ArtifactReference]:
        async with self.session_factory() as session:
            return await SqlAlchemyArtifactResolver(session).for_version(version_id)
