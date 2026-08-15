from __future__ import annotations

import hashlib
import json
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence

from app.vault_sync.domain import FileDeltaRecord, ManifestFile

MANIFEST_VERSION = 1
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_REVISION_BYTES = 100 * 1024 * 1024


def utf8_sort_key(value: str) -> bytes:
    return value.encode("utf-8")


def validate_canonical_path(value: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError("path must be valid UTF-8") from error
    if unicodedata.normalize("NFC", value) != value:
        raise ValueError("path must be Unicode NFC normalized")
    if "\\" in value:
        raise ValueError("path must use POSIX separators")
    parts = value.split("/")
    if value.startswith("/") or not parts or any(part in {"", ".", ".."} for part in parts):
        raise ValueError("path must be a safe relative POSIX path")
    if any(part.startswith(".") for part in parts):
        raise ValueError("hidden paths and .obsidian are excluded")
    if not value.lower().endswith(".md"):
        raise ValueError("only Markdown files are supported")
    if "\x00" in value:
        raise ValueError("path may not contain NUL")
    return value


def validate_manifest(files: Sequence[ManifestFile]) -> int:
    paths = [file.path for file in files]
    if len(paths) != len(set(paths)):
        raise ValueError("manifest paths must be unique")
    for file in files:
        validate_canonical_path(file.path)
        if file.size < 0:
            raise ValueError("file size may not be negative")
        if file.size > MAX_FILE_BYTES:
            raise ValueError(f"{file.path} exceeds the 2 MiB Markdown limit")
    if paths != sorted(paths, key=utf8_sort_key):
        raise ValueError("manifest must be sorted by UTF-8 path bytes")
    sizes_by_hash: dict[str, int] = {}
    for file in files:
        previous_size = sizes_by_hash.setdefault(file.sha256, file.size)
        if previous_size != file.size:
            raise ValueError("entries with the same sha256 must have the same size")
    total_bytes = sum(file.size for file in files)
    if total_bytes > MAX_REVISION_BYTES:
        raise ValueError("vault revision exceeds 100 MiB")
    return total_bytes


def serialize_manifest(files: Sequence[ManifestFile]) -> bytes:
    document = {
        "version": MANIFEST_VERSION,
        "files": [
            {"path": file.path, "sha256": file.sha256, "size": file.size} for file in files
        ],
    }
    return json.dumps(
        document,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")


def manifest_sha256(files: Sequence[ManifestFile]) -> str:
    return hashlib.sha256(serialize_manifest(files)).hexdigest()


def sync_payload_sha256(
    base_revision_id: object,
    supplied_manifest_sha256: str,
    files: Sequence[ManifestFile],
) -> str:
    document = {
        "baseRevisionId": None if base_revision_id is None else str(base_revision_id),
        "manifestSha256": supplied_manifest_sha256,
        "files": [
            {"path": file.path, "sha256": file.sha256, "size": file.size} for file in files
        ],
    }
    encoded = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def diff_manifests(
    previous: Sequence[ManifestFile],
    current: Sequence[ManifestFile],
) -> tuple[FileDeltaRecord, ...]:
    previous_by_path = {entry.path: entry for entry in previous}
    current_by_path = {entry.path: entry for entry in current}
    previous_hash_count = Counter(entry.sha256 for entry in previous)
    current_hash_count = Counter(entry.sha256 for entry in current)
    removed = {
        entry.path: entry for entry in previous if entry.path not in current_by_path
    }
    added = {entry.path: entry for entry in current if entry.path not in previous_by_path}
    deltas: list[FileDeltaRecord] = []

    for entry in current:
        old = previous_by_path.get(entry.path)
        if old is not None and old.sha256 != entry.sha256:
            deltas.append(FileDeltaRecord(entry.path, None, "modify", entry.sha256))

    for new_path, entry in tuple(added.items()):
        if previous_hash_count[entry.sha256] != 1 or current_hash_count[entry.sha256] != 1:
            continue
        old = next(
            (candidate for candidate in removed.values() if candidate.sha256 == entry.sha256),
            None,
        )
        if old is None:
            continue
        deltas.append(FileDeltaRecord(new_path, old.path, "rename", entry.sha256))
        del added[new_path]
        del removed[old.path]

    deltas.extend(
        FileDeltaRecord(entry.path, None, "add", entry.sha256) for entry in added.values()
    )
    deltas.extend(FileDeltaRecord(entry.path, None, "delete", None) for entry in removed.values())
    return tuple(sorted(deltas, key=lambda item: (utf8_sort_key(item.path), item.kind)))


def unique_hashes(files: Iterable[ManifestFile]) -> tuple[str, ...]:
    return tuple(sorted({file.sha256 for file in files}))
