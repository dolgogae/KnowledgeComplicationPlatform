from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import PurePosixPath

from pydantic import Field, field_validator, model_validator

from app.db.enums import SyncSessionState
from app.schemas.common import ApiModel, SHA256_RE

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_REVISION_BYTES = 100 * 1024 * 1024


class VaultCreate(ApiModel):
    alias: str = Field(min_length=1, max_length=80)


class VaultView(ApiModel):
    id: uuid.UUID
    alias: str
    head_revision_id: uuid.UUID | None = None
    created_at: datetime


class FileManifestEntry(ApiModel):
    path: str = Field(min_length=1)
    sha256: str
    size: int = Field(ge=0, le=MAX_FILE_BYTES)

    @field_validator("sha256")
    @classmethod
    def valid_sha256(cls, value: str) -> str:
        if not SHA256_RE.fullmatch(value):
            raise ValueError("sha256 must contain 64 lowercase hexadecimal characters")
        return value

    @field_validator("path")
    @classmethod
    def markdown_path_only(cls, value: str) -> str:
        path = PurePosixPath(value)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("path must be relative and may not traverse parents")
        if any(part.startswith(".") for part in path.parts):
            raise ValueError("hidden paths and .obsidian are excluded")
        if path.suffix.lower() != ".md":
            raise ValueError("only Markdown files are supported")
        return value


class SyncSessionCreate(ApiModel):
    base_revision_id: uuid.UUID | None = None
    manifest_sha256: str
    files: list[FileManifestEntry]

    @field_validator("manifest_sha256")
    @classmethod
    def valid_manifest_sha256(cls, value: str) -> str:
        if not SHA256_RE.fullmatch(value):
            raise ValueError("manifestSha256 must contain 64 lowercase hexadecimal characters")
        return value

    @model_validator(mode="after")
    def validate_manifest(self) -> "SyncSessionCreate":
        paths = [item.path for item in self.files]
        if len(paths) != len(set(paths)):
            raise ValueError("manifest paths must be unique")
        if paths != sorted(paths):
            raise ValueError("manifest must be sorted by path")
        if sum(item.size for item in self.files) > MAX_REVISION_BYTES:
            raise ValueError("vault revision exceeds 100 MiB")
        return self


class FileDelta(ApiModel):
    path: str
    previous_path: str | None = None
    kind: str
    sha256: str | None = None


class SyncSessionView(ApiModel):
    id: uuid.UUID
    vault_id: uuid.UUID
    state: SyncSessionState
    manifest_sha256: str
    required_hashes: list[str]
    delta: list[FileDelta]
    expires_at: datetime


class VaultRevisionView(ApiModel):
    id: uuid.UUID
    vault_id: uuid.UUID
    parent_revision_id: uuid.UUID | None = None
    manifest_sha256: str
    file_count: int = Field(ge=0)
    total_bytes: int = Field(ge=0, le=MAX_REVISION_BYTES)
    created_at: datetime


class VaultHead(ApiModel):
    vault_id: uuid.UUID
    revision: VaultRevisionView | None


class SyncCommitResult(ApiModel):
    created: bool
    revision: VaultRevisionView
    compile_queued: bool
