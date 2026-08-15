#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import re
import tarfile
from pathlib import Path, PurePosixPath

EXPECTED_FILES = frozenset({"database.dump", "objects.tar.gz", "metadata.json"})
CHECKSUM_LINE = re.compile(r"^([a-f0-9]{64})  ([A-Za-z0-9._-]+)$")


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            result.update(block)
    return result.hexdigest()


def safe_directory(value: str) -> Path:
    supplied = Path(value)
    if not supplied.is_absolute() or supplied.is_symlink() or not supplied.is_dir():
        raise ValueError(
            "backup directory must be an existing absolute non-symlink directory"
        )
    resolved = supplied.resolve(strict=True)
    if supplied != resolved or resolved == Path(resolved.anchor):
        raise ValueError(
            "backup directory must be normalized and cannot be a filesystem root"
        )
    return resolved


def validate_checksums(directory: Path) -> None:
    checksum_file = directory / "SHA256SUMS"
    if not checksum_file.is_file() or checksum_file.is_symlink():
        raise ValueError("missing regular SHA256SUMS file")
    recorded: dict[str, str] = {}
    for line in checksum_file.read_text(encoding="ascii").splitlines():
        match = CHECKSUM_LINE.fullmatch(line)
        if match is None or match.group(2) in recorded:
            raise ValueError("invalid SHA256SUMS entry")
        recorded[match.group(2)] = match.group(1)
    if recorded.keys() != EXPECTED_FILES:
        raise ValueError("SHA256SUMS must cover exactly the release backup payload")
    for name, expected in recorded.items():
        path = directory / name
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"backup member must be a regular file: {name}")
        if digest(path) != expected:
            raise ValueError(f"checksum mismatch: {name}")


def validate_metadata(directory: Path) -> None:
    metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
    if metadata.get("schemaVersion") != 1:
        raise ValueError("unsupported backup metadata schema")
    if metadata.get("composeProject") != "group-brain":
        raise ValueError("unexpected Compose project in backup")
    if not isinstance(metadata.get("createdAt"), str):
        raise TypeError("backup creation timestamp is missing")


def validate_database(directory: Path) -> None:
    with (directory / "database.dump").open("rb") as stream:
        if stream.read(5) != b"PGDMP":
            raise ValueError("database.dump is not PostgreSQL custom format")


def validate_objects(directory: Path) -> None:
    with tarfile.open(directory / "objects.tar.gz", mode="r:gz") as archive:
        for member in archive:
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError(f"unsafe object archive path: {member.name}")
            if not (member.isdir() or member.isfile()):
                raise ValueError(f"unsupported object archive member: {member.name}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Validate a Group Brain release backup."
    )
    parser.add_argument("backup_directory")
    arguments = parser.parse_args()
    directory = safe_directory(arguments.backup_directory)
    validate_checksums(directory)
    validate_metadata(directory)
    validate_database(directory)
    validate_objects(directory)
    print(f"validated release backup: {directory}")


if __name__ == "__main__":
    main()
