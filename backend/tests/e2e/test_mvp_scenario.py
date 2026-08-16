from __future__ import annotations

import resource
import stat
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.compiler.domain import CompileInput, GrantSnapshot, VaultMarkdownFile
from app.compiler.pipeline import KnowledgeCompiler
from app.compiler.validation import validate_artifact
from app.e2e.scenario import (
    MCP_ENGINES,
    ScenarioReport,
    detect_and_dry_run_release_tools,
    run_scenario,
)
from app.e2e.workload import generate_markdown_vault
from app.vault_sync.manifest import MAX_FILE_BYTES, MAX_REVISION_BYTES


@pytest.fixture(scope="module")
def report(tmp_path_factory: pytest.TempPathFactory) -> ScenarioReport:
    return run_scenario(tmp_path_factory.mktemp("mvp-scenario"))


def test_fixed_seed_and_plugin_compatible_incremental_sync(report: ScenarioReport) -> None:
    assert report.passed
    assert report.personas == ("minji", "alice", "bob", "guest")
    assert report.group_name == "On-Prem DevOps Brain"
    assert report.seed_membership == {
        "alice": "ACTIVE",
        "bob": "PENDING",
        "guest": "PUBLIC",
    }
    assert report.initial_revision_count == 2
    assert not report.unchanged_revision_created
    assert report.unchanged_blob_delta == 0
    assert report.unchanged_compile_job_delta == 0
    assert report.incremental_required_hashes == 1
    assert report.incremental_delta == (("Upgrade/runtime.md", "modify"),)


def test_immutable_versions_conflict_citations_and_degraded_baseline(
    report: ScenarioReport,
) -> None:
    assert report.version_ids == (
        "df20f45f-5ce9-579f-8c3b-88bbdc184575",
        "756a57ee-c9cc-5db1-9851-7ad720acbeb2",
        "83c60f5f-ee3d-5e45-a6a3-54e400d6d68a",
    )
    assert report.immutable_checksums == (
        "81482c985698c890e9937c0d9cc562e9c75d50ff854fb07bee833491097bd855",
        "7ea04a3c5c2f1f1ac90db6f9dbbddaed9eb886842e33772483a3baaf3c2b6217",
    )
    assert report.conflict_objects == ("Java 17", "Java 21")
    assert report.cited_paragraphs > 0
    assert report.one_mcp_degraded == ("arrowhead",)
    assert set(report.all_mcp_degraded) == set(MCP_ENGINES)


def test_revocation_race_deny_overlay_and_public_personal_brain_denial(
    report: ScenarioReport,
) -> None:
    assert report.revocation_query_status == 409
    assert report.immediate_evidence_status == 404
    assert report.old_version_status == 410
    assert report.final_vault_aliases == ("Bob Operations Vault",)
    assert report.final_policy_epoch > 0


def test_in_memory_performance_smoke_is_lenient_for_shared_ci(report: ScenarioReport) -> None:
    assert report.warm_api_p95_ms < 2_000
    assert report.warm_retrieval_ms < 5_000


def test_generate_500_markdown_25_mib_without_repository_fixture(
    tmp_path: Path,
) -> None:
    started = time.perf_counter()
    workload = generate_markdown_vault(tmp_path / "generated")
    elapsed = time.perf_counter() - started

    assert len(workload.files) == 500
    assert workload.total_bytes == 25 * 1024 * 1024
    assert workload.total_bytes < MAX_REVISION_BYTES
    assert max(item.size for item in workload.files) < MAX_FILE_BYTES
    assert len({item.sha256 for item in workload.files}) == 500
    assert elapsed < 15


def test_compile_500_markdown_25_mib_through_canonical_pipeline(tmp_path: Path) -> None:
    workload = generate_markdown_vault(tmp_path / "compiled-workload")
    namespace = uuid.UUID("e38d7e72-5803-4535-82e7-25c63e39fb80")
    compiler = KnowledgeCompiler()
    files = tuple(
        VaultMarkdownFile(
            uuid.uuid5(namespace, item.path),
            item.path,
            (workload.root / item.path).read_text(encoding="utf-8"),
            item.sha256,
        )
        for item in workload.files
    )
    source = CompileInput(
        group_id=uuid.uuid5(namespace, "group"),
        policy_epoch=1,
        compiled_at=datetime(2026, 8, 16, tzinfo=UTC),
        grants=(
            GrantSnapshot(
                grant_id=uuid.uuid5(namespace, "grant"),
                vault_source_id=uuid.uuid5(namespace, "vault"),
                vault_alias="500-note workload",
                state="ACTIVE",
                revision_id=uuid.uuid5(namespace, "revision"),
                revision_at=datetime(2026, 8, 16, tzinfo=UTC),
                files=files,
                reliability=0.9,
            ),
        ),
        model_ids=compiler.model_ids,
    )

    started = time.perf_counter()
    artifact = compiler.compile(uuid.uuid5(namespace, "version"), source)
    elapsed = time.perf_counter() - started
    max_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    max_rss_bytes = max_rss if sys.platform == "darwin" else max_rss * 1_024

    validate_artifact(artifact, source)
    assert len(artifact.documents) == 500
    assert len(artifact.chunks) >= 500
    assert len(artifact.entities) == 500
    assert len(artifact.claims) == 500
    assert len(artifact.evidence) == 500
    assert len(artifact.graph_edges) == 2_000
    assert artifact.health.provenance_completeness == 1
    assert max_rss_bytes < 8 * 1_024**3
    assert elapsed < 300


def test_release_backup_restore_is_feature_detected_and_dry_run_only(
    report: ScenarioReport,
    tmp_path: Path,
) -> None:
    assert report.release_features.state in {"not-available", "passed"}

    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in ("backup.sh", "restore.sh"):
        script = scripts / name
        script.write_text(
            '#!/bin/sh\nset -eu\ntest "${1:-}" = "--dry-run"\n',
            encoding="utf-8",
        )
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
    detected = detect_and_dry_run_release_tools(tmp_path)

    assert detected.state == "passed"
    assert detected.backup_script == "scripts/backup.sh"
    assert detected.restore_script == "scripts/restore.sh"
