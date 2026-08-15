from __future__ import annotations

import hashlib
import re
import shutil
import uuid
from pathlib import Path

from app.mcp.errors import ImmutableArtifactError, WorkspaceSecurityError

_ENGINE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,79}$")


def _has_symlink(root: Path) -> bool:
    return any(path.is_symlink() for path in (root, *root.rglob("*")))


def _contained(root: Path, candidate: Path, *, strict: bool) -> Path:
    try:
        resolved_root = root.resolve(strict=True)
        resolved_candidate = candidate.resolve(strict=strict)
        resolved_candidate.relative_to(resolved_root)
    except (OSError, ValueError) as exc:
        raise WorkspaceSecurityError(f"path escapes isolated workspace: {candidate}") from exc
    return resolved_candidate


class IsolatedWorkspaceManager:
    """Creates one provider-writable copy of an immutable approved snapshot."""

    def __init__(self, root: Path) -> None:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.root = root.resolve(strict=True)

    def prepare(self, group_version_id: uuid.UUID, engine: str, frozen_vault: Path) -> Path:
        if not _ENGINE_PATTERN.fullmatch(engine):
            raise WorkspaceSecurityError("invalid engine identifier")
        if frozen_vault.is_symlink():
            raise WorkspaceSecurityError("frozen Vault root cannot be a symlink")
        source = frozen_vault.resolve(strict=True)
        if not source.is_dir() or _has_symlink(source):
            raise WorkspaceSecurityError("frozen Vault must be a directory without symlinks")

        version_root = self.root / str(group_version_id)
        provider_root = version_root / engine
        vault_copy = provider_root / "vault"
        if provider_root.exists():
            raise ImmutableArtifactError(
                f"isolated artifact workspace already exists for {group_version_id}/{engine}"
            )
        provider_root.mkdir(parents=True, mode=0o700)
        try:
            shutil.copytree(source, vault_copy, symlinks=False)
        except Exception:
            shutil.rmtree(provider_root, ignore_errors=True)
            raise
        return vault_copy

    def workspace_for(self, group_version_id: uuid.UUID, engine: str) -> Path:
        if not _ENGINE_PATTERN.fullmatch(engine):
            raise WorkspaceSecurityError("invalid engine identifier")
        return self.root / str(group_version_id) / engine / "vault"

    def validate_artifact(self, workspace: Path, artifact: Path) -> Path:
        provider_root = workspace.parent
        resolved = _contained(provider_root, artifact, strict=True)
        if _has_symlink(artifact):
            raise WorkspaceSecurityError("artifact cannot contain symlinks")
        return resolved

    def checksum(self, artifact: Path) -> str:
        if artifact.is_file():
            return hashlib.sha256(artifact.read_bytes()).hexdigest()
        if not artifact.is_dir():
            raise WorkspaceSecurityError("artifact must be a file or directory")
        digest = hashlib.sha256()
        for path in sorted(artifact.rglob("*"), key=lambda item: item.as_posix()):
            if path.is_symlink():
                raise WorkspaceSecurityError("artifact cannot contain symlinks")
            if path.is_file():
                relative = path.relative_to(artifact).as_posix().encode()
                digest.update(len(relative).to_bytes(4, "big"))
                digest.update(relative)
                data = path.read_bytes()
                digest.update(len(data).to_bytes(8, "big"))
                digest.update(data)
        return digest.hexdigest()

    def destroy(self, workspace: Path) -> None:
        provider_root = workspace.parent
        _contained(self.root, provider_root, strict=True)
        if provider_root.parent == self.root.resolve(strict=True):
            raise WorkspaceSecurityError("refusing to destroy a version root")
        shutil.rmtree(provider_root)

    def discard(self, group_version_id: uuid.UUID, engine: str) -> None:
        """Remove only a known, incomplete provider workspace after build failure."""
        workspace = self.workspace_for(group_version_id, engine)
        if workspace.exists():
            self.destroy(workspace)
