from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.mcp.errors import LockValidationError
from app.mcp.types import ProviderProcessConfig

_ENGINE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,79}$")
_FORBIDDEN_LAUNCHERS = {"npx", "bunx"}


@dataclass(frozen=True, slots=True)
class LockedProvider:
    engine: str
    version: str
    commit: str
    sha256: str


class McpLock:
    def __init__(self, providers: dict[str, LockedProvider]) -> None:
        self._providers = providers

    @classmethod
    def load(cls, path: Path) -> McpLock:
        try:
            raw: Any = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise LockValidationError(f"cannot read MCP lock {path}: {exc}") from exc
        if not isinstance(raw, dict) or raw.get("lockVersion") != 1:
            raise LockValidationError("unsupported MCP lock format")
        raw_providers = raw.get("providers")
        if not isinstance(raw_providers, list):
            raise LockValidationError("MCP lock providers must be a list")

        providers: dict[str, LockedProvider] = {}
        for value in raw_providers:
            if not isinstance(value, dict):
                raise LockValidationError("invalid MCP lock provider entry")
            engine = value.get("id")
            artifact = value.get("artifact")
            commit = value.get("commit")
            version = value.get("version")
            verified = value.get("verified")
            sha256 = artifact.get("sha256") if isinstance(artifact, dict) else None
            if not isinstance(engine, str) or not engine:
                raise LockValidationError("locked providers require id and version")
            if not isinstance(version, str) or not version:
                raise LockValidationError("locked providers require id and version")
            if verified is not True or not isinstance(commit, str) or not commit:
                # Keep unresolved foundation entries loadable but impossible to launch.
                continue
            if not isinstance(sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", sha256):
                raise LockValidationError(f"verified provider {engine} requires artifact sha256")
            if value.get("transport") != "stdio":
                raise LockValidationError(f"provider {engine} must use stdio transport")
            providers[engine] = LockedProvider(engine, version, commit, sha256)
        return cls(providers)

    def validate(self, config: ProviderProcessConfig) -> LockedProvider:
        if not _ENGINE_PATTERN.fullmatch(config.engine):
            raise LockValidationError("invalid provider engine identifier")
        if not config.argv or not all(isinstance(arg, str) and arg for arg in config.argv):
            raise LockValidationError("provider argv must be an explicit non-empty string tuple")
        if not Path(config.argv[0]).is_absolute():
            raise LockValidationError("provider executable argv[0] must be absolute")
        launcher = Path(config.argv[0]).name.lower()
        if launcher in _FORBIDDEN_LAUNCHERS or any(arg == "-y" for arg in config.argv):
            raise LockValidationError("runtime package launchers and npx -y are forbidden")
        if any(arg.lower() == "latest" or arg.lower().endswith("@latest") for arg in config.argv):
            raise LockValidationError("latest provider versions are forbidden")
        if config.max_stdout_bytes < 1 or config.max_stderr_bytes < 1 or config.max_results < 1:
            raise LockValidationError("provider output and result limits must be positive")

        locked = self._providers.get(config.engine)
        if locked is None:
            raise LockValidationError(f"provider {config.engine} is not verified in mcp-lock.json")
        if config.version != locked.version:
            raise LockValidationError(
                f"provider {config.engine} version {config.version} does not match {locked.version}"
            )

        artifact = config.artifact_path
        if not artifact.is_absolute():
            raise LockValidationError("provider artifact path must be absolute")
        try:
            if artifact.is_symlink() or not artifact.is_file():
                raise LockValidationError("provider artifact must be a regular non-symlink file")
            digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
        except OSError as exc:
            raise LockValidationError(f"cannot inspect provider artifact: {exc}") from exc
        if digest != locked.sha256:
            raise LockValidationError(f"provider {config.engine} artifact checksum mismatch")
        return locked


def repository_lock_path() -> Path:
    return Path(__file__).resolve().parents[3] / "mcp-lock.json"
