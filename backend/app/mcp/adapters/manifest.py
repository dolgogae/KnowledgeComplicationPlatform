from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from app.mcp.errors import ProviderProtocolError

MANIFEST_RELATIVE_PATH = Path(".group-brain/chunk-manifest.json")
MAX_MANIFEST_BYTES = 4 * 1024 * 1024


def normalize_manifest_path(value: str) -> str:
    if "\\" in value or len(value.encode("utf-8")) > 1_024 or any(ord(char) < 32 for char in value):
        raise ProviderProtocolError("provider path must use POSIX separators")
    path = PurePosixPath(value)
    if (
        not value
        or path.is_absolute()
        or path.suffix.casefold() != ".md"
        or any(part in {"", ".", ".."} or part.startswith(".") for part in path.parts)
    ):
        raise ProviderProtocolError("provider returned an unsafe Markdown path")
    return path.as_posix()


@dataclass(frozen=True, slots=True)
class ManifestChunk:
    chunk_id: uuid.UUID
    line_start: int
    line_end: int


@dataclass(frozen=True, slots=True)
class ManifestFile:
    path: str
    chunks: tuple[ManifestChunk, ...]


@dataclass(frozen=True, slots=True)
class ChunkManifest:
    group_version_id: uuid.UUID
    files: tuple[ManifestFile, ...]

    @classmethod
    def load(cls, workspace: Path, expected_version: uuid.UUID) -> ChunkManifest:
        path = workspace / MANIFEST_RELATIVE_PATH
        try:
            if path.is_symlink() or not path.is_file():
                raise ProviderProtocolError("provider workspace has no trusted chunk manifest")
            if path.stat().st_size > MAX_MANIFEST_BYTES:
                raise ProviderProtocolError("provider chunk manifest exceeds size limit")
            raw: Any = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ProviderProtocolError(f"cannot read provider chunk manifest: {exc}") from exc
        if not isinstance(raw, dict) or raw.get("manifestVersion") != 1:
            raise ProviderProtocolError("unsupported provider chunk manifest")
        try:
            group_version_id = uuid.UUID(str(raw["groupVersionId"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderProtocolError("chunk manifest has an invalid Group version") from exc
        if group_version_id != expected_version:
            raise ProviderProtocolError("chunk manifest belongs to another Group version")
        raw_files = raw.get("files")
        if not isinstance(raw_files, list):
            raise ProviderProtocolError("chunk manifest files must be a list")

        files: list[ManifestFile] = []
        seen_paths: set[str] = set()
        seen_chunks: set[uuid.UUID] = set()
        for raw_file in raw_files:
            if not isinstance(raw_file, dict) or not isinstance(raw_file.get("path"), str):
                raise ProviderProtocolError("chunk manifest file entry is invalid")
            normalized_path = normalize_manifest_path(raw_file["path"])
            if normalized_path in seen_paths:
                raise ProviderProtocolError("chunk manifest contains a duplicate path")
            seen_paths.add(normalized_path)
            raw_chunks = raw_file.get("chunks")
            if not isinstance(raw_chunks, list) or not raw_chunks:
                raise ProviderProtocolError("chunk manifest file requires chunk spans")
            chunks: list[ManifestChunk] = []
            for raw_chunk in raw_chunks:
                if not isinstance(raw_chunk, dict):
                    raise ProviderProtocolError("chunk manifest span is invalid")
                try:
                    chunk_id = uuid.UUID(str(raw_chunk["chunkId"]))
                    line_start = raw_chunk["lineStart"]
                    line_end = raw_chunk["lineEnd"]
                except (KeyError, TypeError, ValueError) as exc:
                    raise ProviderProtocolError("chunk manifest span is invalid") from exc
                if (
                    isinstance(line_start, bool)
                    or isinstance(line_end, bool)
                    or not isinstance(line_start, int)
                    or not isinstance(line_end, int)
                    or line_start < 1
                    or line_end < line_start
                    or chunk_id in seen_chunks
                ):
                    raise ProviderProtocolError("chunk manifest span is invalid")
                seen_chunks.add(chunk_id)
                chunks.append(ManifestChunk(chunk_id, line_start, line_end))
            files.append(
                ManifestFile(
                    normalized_path,
                    tuple(sorted(chunks, key=lambda item: (item.line_start, str(item.chunk_id)))),
                )
            )
        return cls(group_version_id, tuple(sorted(files, key=lambda item: item.path)))

    def chunks_for(self, raw_path: str, line: int | None = None) -> tuple[ManifestChunk, ...]:
        path = normalize_manifest_path(raw_path)
        entry = next((item for item in self.files if item.path == path), None)
        if entry is None:
            raise ProviderProtocolError("provider returned a path outside the chunk manifest")
        if line is None or line < 1:
            return entry.chunks
        matching = tuple(
            chunk for chunk in entry.chunks if chunk.line_start <= line <= chunk.line_end
        )
        return matching or entry.chunks
