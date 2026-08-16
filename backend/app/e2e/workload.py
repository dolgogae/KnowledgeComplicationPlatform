from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from app.vault_sync.domain import ManifestFile
from app.vault_sync.manifest import validate_manifest


@dataclass(frozen=True, slots=True)
class GeneratedVault:
    root: Path
    files: tuple[ManifestFile, ...]
    total_bytes: int


def generate_markdown_vault(
    root: Path,
    *,
    file_count: int = 500,
    total_bytes: int = 25 * 1024 * 1024,
) -> GeneratedVault:
    """Generate an exact-size Markdown workload under a caller-owned temporary path."""

    if file_count < 1 or total_bytes < file_count * 32:
        raise ValueError("workload must leave enough bytes for each Markdown header")
    root.mkdir(parents=True, exist_ok=False)
    base_size, remainder = divmod(total_bytes, file_count)
    manifest: list[ManifestFile] = []
    for index in range(file_count):
        path = f"notes/note-{index:04d}.md"
        target_size = base_size + (1 if index < remainder else 0)
        prefix = (
            f"# Generated note {index:04d}\n\nService {index:04d} requires Java 17.\n\n"
        ).encode()
        content = prefix + b"x" * (target_size - len(prefix))
        destination = root / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
        manifest.append(ManifestFile(path, hashlib.sha256(content).hexdigest(), len(content)))
    files = tuple(manifest)
    actual_total = validate_manifest(files)
    if actual_total != total_bytes:
        raise RuntimeError("generated Vault does not match requested byte size")
    return GeneratedVault(root, files, actual_total)
