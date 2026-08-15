from __future__ import annotations

import unicodedata

import pytest

from app.vault_sync.domain import ManifestFile
from app.vault_sync.manifest import diff_manifests, manifest_sha256, validate_canonical_path


def file(path: str, digest: str, size: int = 1) -> ManifestFile:
    return ManifestFile(path, digest * 64, size)


def test_manifest_matches_the_plugin_canonical_compatibility_vector() -> None:
    files = (
        ManifestFile("A.md", "0" * 64, 0),
        ManifestFile("notes/é.md", "a" * 64, 7),
        ManifestFile("한글/개요.md", "f" * 64, 12),
    )
    assert manifest_sha256(files) == (
        "8718de54035347a491b761037f263e505221ec3c9fd9d33ceddbb6f019639958"
    )


@pytest.mark.parametrize(
    "path",
    [
        "/absolute.md",
        "parent/../secret.md",
        "notes\\windows.md",
        ".obsidian/config.md",
        "notes/.hidden.md",
        "image.png",
        "double//slash.md",
    ],
)
def test_rejects_non_posix_hidden_and_non_markdown_paths(path: str) -> None:
    with pytest.raises(ValueError):
        validate_canonical_path(path)


def test_requires_nfc_instead_of_silently_changing_manifest_bytes() -> None:
    decomposed = unicodedata.normalize("NFD", "notes/é.md")
    assert decomposed != "notes/é.md"
    with pytest.raises(ValueError, match="NFC"):
        validate_canonical_path(decomposed)


def test_unique_hash_move_is_rename_but_ambiguous_move_is_add_delete() -> None:
    digest = "a"
    renamed = diff_manifests((file("old.md", digest),), (file("folder/new.md", digest),))
    assert [(item.kind, item.path, item.previous_path) for item in renamed] == [
        ("rename", "folder/new.md", "old.md")
    ]

    ambiguous = diff_manifests(
        (file("old-a.md", digest), file("old-b.md", digest)),
        (file("new.md", digest), file("old-b.md", digest)),
    )
    assert [(item.kind, item.path) for item in ambiguous] == [
        ("add", "new.md"),
        ("delete", "old-a.md"),
    ]
