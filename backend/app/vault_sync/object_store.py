from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path

from app.schemas.common import SHA256_RE, ErrorCode
from app.vault_sync.errors import VaultSyncError
from app.vault_sync.manifest import MAX_FILE_BYTES


class ContentAddressedObjectStore:
    """Immutable SHA-256 object storage using atomic same-filesystem renames."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def object_key(self, sha256: str) -> str:
        self._validate_digest(sha256)
        return f"{sha256[:2]}/{sha256}"

    def path_for(self, sha256: str) -> Path:
        return self.root / self.object_key(sha256)

    def has(self, sha256: str, expected_size: int | None = None) -> bool:
        path = self.path_for(sha256)
        try:
            stat = path.stat()
        except FileNotFoundError:
            return False
        return path.is_file() and (expected_size is None or stat.st_size == expected_size)

    def put_markdown(self, sha256: str, content: bytes, *, expected_size: int) -> bool:
        self._validate_digest(sha256)
        if len(content) > MAX_FILE_BYTES:
            raise VaultSyncError(
                ErrorCode.PAYLOAD_TOO_LARGE,
                "Markdown content exceeds the 2 MiB limit.",
                status_code=413,
            )
        if len(content) != expected_size:
            raise VaultSyncError(
                ErrorCode.BAD_REQUEST,
                "Uploaded content size does not match the manifest.",
                status_code=400,
                details={"expectedSize": expected_size, "actualSize": len(content)},
            )
        if b"\x00" in content:
            raise VaultSyncError(
                ErrorCode.BAD_REQUEST,
                "Markdown content may not contain NUL bytes.",
                status_code=400,
            )
        try:
            content.decode("utf-8", errors="strict")
        except UnicodeDecodeError as error:
            raise VaultSyncError(
                ErrorCode.BAD_REQUEST,
                "Markdown content must be valid UTF-8.",
                status_code=400,
            ) from error
        actual = hashlib.sha256(content).hexdigest()
        if actual != sha256:
            raise VaultSyncError(
                ErrorCode.BAD_REQUEST,
                "Uploaded content does not match the requested SHA-256.",
                status_code=400,
                details={"expectedSha256": sha256, "actualSha256": actual},
            )

        destination = self.path_for(sha256)
        if self.has(sha256, expected_size):
            return False
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(prefix=".upload-", dir=destination.parent)
        temporary = Path(temporary_name)
        try:
            os.chmod(temporary, 0o600)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, destination)
            self._fsync_directory(destination.parent)
        finally:
            temporary.unlink(missing_ok=True)
        return True

    @staticmethod
    def _validate_digest(sha256: str) -> None:
        if not SHA256_RE.fullmatch(sha256):
            raise ValueError("invalid SHA-256 object key")

    @staticmethod
    def _fsync_directory(directory: Path) -> None:
        descriptor = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
