from __future__ import annotations

import hashlib
import io
import json
import subprocess
import sys
import tarfile
from pathlib import Path


def _run_object_tool(arguments: list[str], *, payload: bytes | None = None) -> bytes:
    completed = subprocess.run(
        [sys.executable, "-m", "app.ops.object_volume", *arguments],
        input=payload,
        capture_output=True,
        check=True,
    )
    return completed.stdout


def test_object_volume_export_and_staged_restore(tmp_path: Path) -> None:
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir()
    target.mkdir()
    (source / "aa").mkdir()
    (source / "aa" / "blob").write_bytes(b"immutable-content")
    (target / "obsolete").write_bytes(b"remove-me")

    archive = _run_object_tool(["export", str(source)])
    _run_object_tool(
        ["restore", str(target), "--confirm-path", str(target.resolve())],
        payload=archive,
    )

    assert not (target / "obsolete").exists()
    assert (target / "aa" / "blob").read_bytes() == b"immutable-content"


def _write_backup(directory: Path, object_archive: bytes) -> None:
    directory.mkdir()
    (directory / "database.dump").write_bytes(b"PGDMP\x01fixture")
    (directory / "objects.tar.gz").write_bytes(object_archive)
    (directory / "metadata.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "createdAt": "2026-08-15T00:00:00Z",
                "composeProject": "group-brain",
                "postgresDatabase": "group_brain",
            }
        ),
        encoding="utf-8",
    )
    lines = []
    for name in ("database.dump", "objects.tar.gz", "metadata.json"):
        checksum = hashlib.sha256((directory / name).read_bytes()).hexdigest()
        lines.append(f"{checksum}  {name}")
    (directory / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="ascii")


def test_release_backup_validator_accepts_safe_payload(tmp_path: Path) -> None:
    archive_stream = io.BytesIO()
    with tarfile.open(fileobj=archive_stream, mode="w:gz") as archive:
        content = b"blob"
        member = tarfile.TarInfo("aa/blob")
        member.size = len(content)
        archive.addfile(member, io.BytesIO(content))
    backup = (tmp_path / "backup").resolve()
    _write_backup(backup, archive_stream.getvalue())
    validator = Path(__file__).parents[2] / "scripts" / "validate_release_backup.py"

    completed = subprocess.run(
        [sys.executable, str(validator), str(backup)],
        capture_output=True,
        text=True,
        check=True,
    )

    assert "validated release backup" in completed.stdout


def test_release_backup_validator_rejects_archive_links(tmp_path: Path) -> None:
    archive_stream = io.BytesIO()
    with tarfile.open(fileobj=archive_stream, mode="w:gz") as archive:
        member = tarfile.TarInfo("escape")
        member.type = tarfile.SYMTYPE
        member.linkname = "../../outside"
        archive.addfile(member)
    backup = (tmp_path / "backup-with-link").resolve()
    _write_backup(backup, archive_stream.getvalue())
    validator = Path(__file__).parents[2] / "scripts" / "validate_release_backup.py"

    completed = subprocess.run(
        [sys.executable, str(validator), str(backup)],
        capture_output=True,
        text=True,
    )

    assert completed.returncode != 0
    assert "unsupported object archive member" in completed.stderr
