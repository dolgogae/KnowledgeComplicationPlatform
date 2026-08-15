#!/usr/bin/env python3.12
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from build_mcp_providers import PINS

_SHA256 = re.compile(r"[0-9a-f]{64}")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verified_updates(evidence: dict[str, Any]) -> dict[str, dict[str, Any]]:
    if evidence.get("schemaVersion") != 1:
        raise ValueError("unsupported MCP build evidence")
    if evidence.get("licenseSecurityReviewAttested") is not True:
        raise ValueError("license/security review attestation is required")
    raw_providers = evidence.get("providers")
    if not isinstance(raw_providers, list):
        raise TypeError("MCP build evidence providers must be a list")
    expected = {pin.provider_id: pin for pin in PINS}
    if {value.get("id") for value in raw_providers if isinstance(value, dict)} != set(
        expected
    ):
        raise ValueError("evidence must contain exactly obsidian-mcp and arrowhead")

    updates: dict[str, dict[str, Any]] = {}
    for raw in raw_providers:
        if not isinstance(raw, dict):
            raise TypeError("invalid provider build evidence")
        provider_id = raw.get("id")
        pin = expected[provider_id]
        if any(
            raw.get(field) != expected_value
            for field, expected_value in (
                ("version", pin.version),
                ("tag", pin.tag),
                ("tagObject", pin.tag_object),
                ("commit", pin.commit),
            )
        ):
            raise ValueError(f"source pin mismatch for {provider_id}")
        if (
            raw.get("checksumsComputed") is not True
            or raw.get("controlledSmokeTest") is not True
        ):
            raise ValueError(f"incomplete build verification for {provider_id}")
        artifacts = raw.get("artifacts")
        if not isinstance(artifacts, dict) or set(artifacts) != set(pin.binaries):
            raise ValueError(f"artifact set mismatch for {provider_id}")
        checked: dict[str, dict[str, str]] = {}
        for binary in pin.binaries:
            artifact = artifacts[binary]
            if not isinstance(artifact, dict):
                raise TypeError(f"invalid artifact evidence for {provider_id}/{binary}")
            locator = artifact.get("locator")
            digest = artifact.get("sha256")
            if (
                not isinstance(locator, str)
                or not isinstance(digest, str)
                or not _SHA256.fullmatch(digest)
            ):
                raise ValueError(
                    f"invalid artifact locator or checksum for {provider_id}/{binary}"
                )
            path = Path(locator)
            if not path.is_absolute() or path.is_symlink() or not path.is_file():
                raise ValueError(f"artifact is not a controlled regular file: {path}")
            if sha256(path) != digest:
                raise ValueError(f"artifact checksum mismatch: {path}")
            checked[binary] = {"locator": locator, "sha256": digest}
        updates[provider_id] = {
            "pin": pin,
            "artifacts": checked,
            "target": evidence.get("target"),
            "rustc": evidence.get("rustc"),
            "cargo": evidence.get("cargo"),
        }
    return updates


def apply_updates(
    lock: dict[str, Any], updates: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    result = copy.deepcopy(lock)
    providers = result.get("providers")
    if not isinstance(providers, list):
        raise TypeError("invalid mcp-lock providers")
    changed: set[str] = set()
    for provider in providers:
        if not isinstance(provider, dict) or provider.get("id") not in updates:
            continue
        provider_id = provider["id"]
        update = updates[provider_id]
        pin = update["pin"]
        artifacts = update["artifacts"]
        primary = artifacts[pin.binaries[0]]
        provider["tag"] = pin.tag
        provider["tagObject"] = pin.tag_object
        provider["commit"] = pin.commit
        provider["artifact"] = {
            "kind": "source-build",
            "locator": primary["locator"],
            "sha256": primary["sha256"],
            "npmIntegrity": None,
        }
        configuration = provider.setdefault("configuration", {})
        configuration["semanticMode"] = "disabled"
        configuration["buildTarget"] = update["target"]
        configuration["rustc"] = update["rustc"]
        configuration["cargo"] = update["cargo"]
        if provider_id == "arrowhead":
            configuration["daemonArtifact"] = artifacts["arrowheadd"]
        provider["verified"] = True
        provider["verificationRequired"] = False
        provider["verificationNote"] = (
            "Exact annotated tag and peeled commit verified; controlled source build checksum, "
            "smoke test, and license/security review attestation recorded."
        )
        changed.add(provider_id)
    if changed != set(updates):
        raise ValueError("mcp-lock is missing a provider from build evidence")
    if all(
        isinstance(provider, dict) and provider.get("verified") is True
        for provider in providers
    ):
        result["status"] = "verified"
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Verify build evidence and update mcp-lock.json."
    )
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--lock", type=Path, required=True)
    args = parser.parse_args()
    evidence = json.loads(args.evidence.read_text(encoding="utf-8"))
    original = json.loads(args.lock.read_text(encoding="utf-8"))
    updated = apply_updates(original, verified_updates(evidence))
    args.lock.write_text(json.dumps(updated, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
