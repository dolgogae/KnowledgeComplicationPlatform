#!/usr/bin/env python3.12
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True, slots=True)
class SourcePin:
    provider_id: str
    version: str
    repository: str
    tag: str
    tag_object: str
    commit: str
    binaries: tuple[str, ...]


PINS = (
    SourcePin(
        "obsidian-mcp",
        "2.3.2",
        "https://github.com/lstpsche/obsidian-mcp",
        "v2.3.2",
        "a89817009cee7388bdeabf9ef5a8e8fb84726772",
        "be70c6cc6ca6d1602973aa25a915a0722c9727bd",
        ("obsidian-mcp",),
    ),
    SourcePin(
        "arrowhead",
        "0.11.6",
        "https://github.com/totocaster/arrowhead",
        "v0.11.6",
        "afcb15e92819338e6e30f7034918d94c1936886a",
        "a42d09ecb453d6c43bfae0c71de54e149fe48d79",
        ("arrowhead", "arrowheadd"),
    ),
)


def run(
    argv: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None
) -> str:
    completed = subprocess.run(
        argv,
        cwd=cwd,
        env=env,
        check=True,
        stdout=subprocess.PIPE,
        stderr=None,
        text=True,
    )
    return completed.stdout.strip()


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def checkout(pin: SourcePin, source: Path) -> None:
    if not source.exists():
        run(
            [
                "git",
                "clone",
                "--filter=blob:none",
                "--no-checkout",
                pin.repository,
                str(source),
            ]
        )
    origin = run(["git", "remote", "get-url", "origin"], cwd=source)
    if origin.removesuffix(".git") != pin.repository.removesuffix(".git"):
        raise RuntimeError(f"unexpected origin for {pin.provider_id}: {origin}")
    run(
        [
            "git",
            "fetch",
            "--force",
            "origin",
            f"refs/tags/{pin.tag}:refs/tags/{pin.tag}",
        ],
        cwd=source,
    )
    tag_object = run(["git", "rev-parse", pin.tag], cwd=source)
    commit = run(["git", "rev-parse", f"{pin.tag}^{{commit}}"], cwd=source)
    if tag_object != pin.tag_object or commit != pin.commit:
        raise RuntimeError(
            f"{pin.provider_id} tag mismatch: object={tag_object}, commit={commit}"
        )
    run(["git", "checkout", "--detach", pin.commit], cwd=source)


def build(pin: SourcePin, cache: Path, cargo: str) -> dict[str, object]:
    source = cache / "sources" / f"{pin.provider_id}-{pin.version}"
    source.parent.mkdir(parents=True, exist_ok=True)
    checkout(pin, source)
    target_dir = cache / "build" / f"{pin.provider_id}-{pin.version}"
    environment = dict(os.environ)
    environment.update(
        {
            "CARGO_INCREMENTAL": "0",
            "CARGO_TARGET_DIR": str(target_dir),
            "SOURCE_DATE_EPOCH": run(
                ["git", "show", "-s", "--format=%ct", pin.commit], cwd=source
            ),
        }
    )
    command = [cargo, "build", "--release", "--locked"]
    for binary in pin.binaries:
        command.extend(("--bin", binary))
    run(command, cwd=source, env=environment)

    install_dir = cache / "installed" / pin.provider_id / pin.version / "bin"
    install_dir.mkdir(parents=True, exist_ok=True)
    artifacts: dict[str, dict[str, str]] = {}
    for binary in pin.binaries:
        source_binary = target_dir / "release" / binary
        installed = install_dir / binary
        shutil.copy2(source_binary, installed)
        installed.chmod(0o555)
        run([str(installed), "--version"])
        artifacts[binary] = {"locator": str(installed), "sha256": sha256(installed)}
    return {
        "id": pin.provider_id,
        "version": pin.version,
        "tag": pin.tag,
        "tagObject": pin.tag_object,
        "commit": pin.commit,
        "artifacts": artifacts,
        "checksumsComputed": True,
        "controlledSmokeTest": True,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build pinned MCP providers into a controlled cache and emit lock evidence."
    )
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--attest-license-security-review",
        action="store_true",
        help="Attest that the manual license/security review required by mcp-lock.json is complete.",
    )
    args = parser.parse_args()
    cache = args.cache.resolve()
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    cargo = shutil.which("cargo")
    rustc = shutil.which("rustc")
    if cargo is None or rustc is None:
        raise SystemExit(
            "cargo and rustc are required; Arrowhead v0.11.6 requires Rust 1.88"
        )
    rustc_version = run([rustc, "--version", "--verbose"])
    host = next(
        (
            line.split(":", 1)[1].strip()
            for line in rustc_version.splitlines()
            if line.startswith("host:")
        ),
        "unknown",
    )
    providers = [build(pin, cache, cargo) for pin in PINS]
    output = {
        "schemaVersion": 1,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "target": host,
        "rustc": rustc_version.splitlines()[0],
        "cargo": run([cargo, "--version"]),
        "licenseSecurityReviewAttested": args.attest_license_security_review,
        "providers": providers,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    print(args.output)


if __name__ == "__main__":
    main()
