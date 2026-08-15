from __future__ import annotations

import argparse
import os
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath


def _root(value: str, confirmation: str | None = None) -> Path:
    path = Path(value)
    if not path.is_absolute() or path.is_symlink() or not path.is_dir():
        raise ValueError("object root must be an existing absolute non-symlink directory")
    resolved = path.resolve(strict=True)
    if confirmation is not None and str(resolved) != confirmation:
        raise ValueError("object root does not match the explicit confirmation path")
    if resolved == Path(resolved.anchor):
        raise ValueError("filesystem root cannot be used as an object root")
    return resolved


def _safe_member(member: tarfile.TarInfo) -> None:
    path = PurePosixPath(member.name)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"unsafe archive path: {member.name}")
    if not (member.isdir() or member.isfile()):
        raise ValueError(f"unsupported archive member: {member.name}")


def export(root_value: str) -> None:
    root = _root(root_value)
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz") as archive:
        for child in sorted(root.iterdir(), key=lambda item: item.name):
            if child.is_symlink():
                raise ValueError(f"object volume contains a symlink: {child.name}")
            archive.add(child, arcname=child.name, recursive=True)


def restore(root_value: str, confirmation: str) -> None:
    root = _root(root_value, confirmation)
    staging = Path(tempfile.mkdtemp(prefix=".restore-", dir=root))
    try:
        with tarfile.open(fileobj=sys.stdin.buffer, mode="r|gz") as archive:
            for member in archive:
                _safe_member(member)
                archive.extract(member, staging, filter="data")

        for child in root.iterdir():
            if child == staging:
                continue
            if child.is_symlink() or child.is_file():
                child.unlink()
            elif child.is_dir():
                shutil.rmtree(child)
            else:
                raise ValueError(f"unsupported existing object entry: {child.name}")
        for child in sorted(staging.iterdir(), key=lambda item: item.name):
            os.replace(child, root / child.name)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    export_parser = subparsers.add_parser("export")
    export_parser.add_argument("root")
    restore_parser = subparsers.add_parser("restore")
    restore_parser.add_argument("root")
    restore_parser.add_argument("--confirm-path", required=True)
    arguments = parser.parse_args()

    if arguments.command == "export":
        export(arguments.root)
    else:
        restore(arguments.root, arguments.confirm_path)


if __name__ == "__main__":
    main()
