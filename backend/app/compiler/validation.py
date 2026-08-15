from __future__ import annotations

import math
import uuid

from app.compiler.domain import (
    CompiledArtifact,
    CompileInput,
    EvidencePolarity,
    canonical_checksum,
    sha256_text,
)
from app.compiler.markdown import normalize_text, normalize_with_line_map


class CompilationValidationError(ValueError):
    pass


def validate_artifact(artifact: CompiledArtifact, source: CompileInput) -> None:
    """Validate the activation invariants for a newly built immutable artifact."""

    if not artifact.baseline_valid:
        raise CompilationValidationError("PostgreSQL baseline artifact is invalid")
    if artifact.group_id != source.group_id or artifact.policy_epoch != source.policy_epoch:
        raise CompilationValidationError("artifact group or policy epoch does not match input")
    if artifact.input_checksum != source.input_checksum:
        raise CompilationValidationError("artifact input checksum does not match frozen input")
    if artifact.model_ids != source.model_ids:
        raise CompilationValidationError("artifact model identifiers do not match frozen input")
    if artifact.configuration_checksums != source.configuration_checksums:
        raise CompilationValidationError("artifact provider and calculation checksums are invalid")
    if (
        artifact.prompt_version != source.prompt_version
        or artifact.chunker_version != source.chunker_version
        or artifact.scoring_version != source.scoring_version
    ):
        raise CompilationValidationError("artifact calculation versions do not match input")

    allowed_grants = source.allowed_grant_ids
    documents = {document.id: document for document in artifact.documents}
    chunks = {chunk.id: chunk for chunk in artifact.chunks}
    claims = {claim.id: claim for claim in artifact.claims}
    entities = {entity.id: entity for entity in artifact.entities}
    evidence = {item.id: item for item in artifact.evidence}
    if len(documents) != len(artifact.documents) or len(chunks) != len(artifact.chunks):
        raise CompilationValidationError("canonical identifiers are not unique")

    for document in artifact.documents:
        if document.grant_id not in allowed_grants:
            raise CompilationValidationError("denied contribution was compiled")
        if not document.source_cluster_id or not document.content_sha256:
            raise CompilationValidationError("document checksum or source cluster is missing")
    for chunk in artifact.chunks:
        if chunk.document_id not in documents:
            raise CompilationValidationError("chunk references a foreign document")
        if chunk.line_start <= 0 or chunk.line_end < chunk.line_start:
            raise CompilationValidationError("chunk line provenance is invalid")
        if sha256_text(normalize_text(chunk.content)) != chunk.content_sha256:
            raise CompilationValidationError("chunk checksum does not match content")

    for item in artifact.evidence:
        claim_record = claims.get(item.claim_id)
        source_chunk = chunks.get(item.chunk_id)
        if claim_record is None or source_chunk is None:
            raise CompilationValidationError("evidence references foreign canonical rows")
        document = documents[source_chunk.document_id]
        if item.grant_id not in allowed_grants or item.grant_id != document.grant_id:
            raise CompilationValidationError("evidence grant provenance is invalid")
        if (
            item.vault_revision_id != document.revision_id
            or item.path != document.path
            or item.heading != source_chunk.heading
        ):
            raise CompilationValidationError("evidence source provenance is inconsistent")
        if item.line_start < source_chunk.line_start or item.line_end > source_chunk.line_end:
            raise CompilationValidationError("evidence line provenance leaves its source span")
        span = normalize_with_line_map(source_chunk.source_text, source_chunk.line_start)
        located = span.locate(item.quote)
        if located != (item.line_start, item.line_end) or not item.verified_quote:
            raise CompilationValidationError("evidence quote is absent from its source span")
        if item.quote_sha256 != sha256_text(normalize_text(item.quote)):
            raise CompilationValidationError("evidence quote checksum is invalid")
        if item.source_checksum != sha256_text(normalize_text(source_chunk.source_text)):
            raise CompilationValidationError("evidence source checksum is invalid")
        weights = (item.reliability, item.entailment, item.freshness, item.independence)
        if any(not math.isfinite(value) or not 0 <= value <= 1 for value in weights):
            raise CompilationValidationError("evidence contains an invalid weight")

    for claim in artifact.claims:
        if claim.subject_entity_id not in entities:
            raise CompilationValidationError("claim subject entity is missing")
        claim_evidence = [evidence.get(evidence_id) for evidence_id in claim.evidence_ids]
        if any(item is None for item in claim_evidence):
            raise CompilationValidationError("claim references unknown evidence")
        if not any(
            item is not None and item.stance == EvidencePolarity.SUPPORTS for item in claim_evidence
        ):
            raise CompilationValidationError("public claim has no valid supporting evidence")
        if not math.isclose(claim.confidence, claim.alpha / (claim.alpha + claim.beta)):
            raise CompilationValidationError("claim confidence does not match Bayesian parameters")

    conflict_ids: set[uuid.UUID] = set()
    for conflict in artifact.conflict_sets:
        if conflict.id in conflict_ids or len(conflict.claim_ids) < 2:
            raise CompilationValidationError("conflict membership is invalid")
        conflict_ids.add(conflict.id)
        members = [claims.get(claim_id) for claim_id in conflict.claim_ids]
        if any(member is None for member in members):
            raise CompilationValidationError("conflict references an unknown claim")
        objects = {member.normalized_object for member in members if member is not None}
        if len(objects) < 2:
            raise CompilationValidationError("conflict does not preserve opposing objects")
        if any(member is not None and member.conflict_set_id != conflict.id for member in members):
            raise CompilationValidationError("claim conflict back-reference is incomplete")

    graph_nodes = set(chunks) | set(claims) | set(entities)
    for edge in artifact.graph_edges:
        if edge.source_id not in graph_nodes or edge.target_id not in graph_nodes:
            raise CompilationValidationError("graph edge references a foreign node")
        if edge.weight < 0 or not math.isfinite(edge.weight):
            raise CompilationValidationError("graph edge weight is invalid")

    expected_checksums = {
        "documents": canonical_checksum(artifact.documents),
        "chunks": canonical_checksum(artifact.chunks),
        "entities": canonical_checksum(artifact.entities),
        "claims": canonical_checksum(artifact.claims),
        "evidence": canonical_checksum(artifact.evidence),
        "conflicts": canonical_checksum(artifact.conflict_sets),
        "graph": canonical_checksum(artifact.graph_edges),
        "knowledge_dna": canonical_checksum(artifact.knowledge_dna),
        "health": canonical_checksum(artifact.health),
    }
    if dict(artifact.canonical_checksums) != expected_checksums:
        raise CompilationValidationError("canonical row checksums are incomplete or invalid")

    probabilities = (
        artifact.health.provenance_completeness,
        artifact.health.extraction_coverage,
        artifact.health.source_diversity,
        artifact.health.freshness,
        artifact.health.consistency,
        artifact.health.score,
        artifact.knowledge_dna.conflict_ratio,
    )
    if any(not math.isfinite(value) or not 0 <= value <= 1 for value in probabilities):
        raise CompilationValidationError("health or Knowledge DNA contains invalid values")
    if artifact.knowledge_dna.top_topics and not math.isclose(
        sum(topic.share for topic in artifact.knowledge_dna.top_topics), 1.0, abs_tol=1e-9
    ):
        raise CompilationValidationError("Knowledge DNA topic shares do not sum to one")
