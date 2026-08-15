from __future__ import annotations

import json
import uuid
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from app.mcp.errors import ProviderProtocolError, WorkspaceSecurityError

MANIFEST_RELATIVE_PATH = Path(".group-brain/chunks.json")


def normalize_vault_path(value: str) -> str:
    if not value or "\\" in value:
        raise ProviderProtocolError("provider returned an invalid Vault path")
    path = PurePosixPath(value.removeprefix("./"))
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ProviderProtocolError("provider returned an escaping Vault path")
    return path.as_posix()


@dataclass(frozen=True, slots=True)
class ManifestChunk:
    chunk_id: uuid.UUID
    path: str
    line_start: int
    line_end: int


class FrozenVaultChunkManifest:
    """Trusted path/line-to-canonical-chunk mapping shipped with a frozen Vault."""

    def __init__(self, vault_root: Path, chunks: tuple[ManifestChunk, ...]) -> None:
        self.vault_root = vault_root
        grouped: dict[str, list[ManifestChunk]] = defaultdict(list)
        for chunk in chunks:
            grouped[chunk.path].append(chunk)
        self._by_path = {
            path: tuple(sorted(values, key=lambda item: (item.line_start, str(item.chunk_id))))
            for path, values in grouped.items()
        }

    @classmethod
    def load(cls, vault_root: Path) -> FrozenVaultChunkManifest:
        root = vault_root.resolve(strict=True)
        path = root / MANIFEST_RELATIVE_PATH
        try:
            raw: Any = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ProviderProtocolError(
                f"frozen Vault chunk manifest is unavailable: {exc}"
            ) from exc
        if not isinstance(raw, dict) or raw.get("schemaVersion") != 1:
            raise ProviderProtocolError("unsupported frozen Vault chunk manifest")
        raw_chunks = raw.get("chunks")
        if not isinstance(raw_chunks, list) or not raw_chunks:
            raise ProviderProtocolError("frozen Vault chunk manifest has no chunks")

        chunks: list[ManifestChunk] = []
        seen: set[uuid.UUID] = set()
        for value in raw_chunks:
            if not isinstance(value, dict):
                raise ProviderProtocolError("invalid frozen Vault chunk entry")
            try:
                chunk_id = uuid.UUID(str(value["chunkId"]))
                relative = normalize_vault_path(str(value["path"]))
                line_start = int(value["lineStart"])
                line_end = int(value["lineEnd"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ProviderProtocolError("invalid frozen Vault chunk entry") from exc
            if chunk_id in seen or line_start < 1 or line_end < line_start:
                raise ProviderProtocolError("invalid or duplicate frozen Vault chunk entry")
            note_path = root / relative
            try:
                resolved = note_path.resolve(strict=True)
                resolved.relative_to(root)
            except (OSError, ValueError) as exc:
                raise WorkspaceSecurityError("manifest note escapes the frozen Vault") from exc
            if note_path.is_symlink() or not resolved.is_file() or resolved.suffix.lower() != ".md":
                raise WorkspaceSecurityError("manifest chunks must reference Markdown files")
            seen.add(chunk_id)
            chunks.append(ManifestChunk(chunk_id, relative, line_start, line_end))
        return cls(root, tuple(chunks))

    @property
    def chunk_count(self) -> int:
        return sum(len(chunks) for chunks in self._by_path.values())

    @property
    def note_count(self) -> int:
        return len(self._by_path)

    def resolve(self, path: str, lines: tuple[int, ...] = ()) -> tuple[ManifestChunk, ...]:
        normalized = normalize_vault_path(path)
        chunks = self._by_path.get(normalized)
        if chunks is None and not PurePosixPath(normalized).suffix:
            chunks = self._by_path.get(f"{normalized}.md")
        if chunks is None:
            return ()
        if not lines:
            return chunks
        selected = tuple(
            chunk
            for chunk in chunks
            if any(chunk.line_start <= line <= chunk.line_end for line in lines)
        )
        return selected or chunks[:1]
